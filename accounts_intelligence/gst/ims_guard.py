"""Refuse IMS actions and uploads that would break a claimed bill.

Once a bill is claimed, its supplier document must stay Accepted in IMS: Rejected, Pending or No Action
would leave ITC claimed in GSTR-3B for a document the recipient has not accepted. This applies to
original invoices and to debit and credit notes (classification B2B and CDNR); amendments (B2BA, CDNRA)
are checked through the credit-note declaration instead, since the portal itself lets them stay pending.
An IMS action is also refused for an IMS period whose GSTR-3B is already filed.

The guard sits at the two places India Compliance changes IMS actions: saving an action
(GST Invoice Management System.update_action, through override_doctype_class) and sending actions to the
portal (save_invoices, reset_invoices and sync_with_gstn_and_reupload, through
override_whitelisted_methods). A refusal stops the whole call; nothing is written or sent.
"""

import importlib

import frappe
from frappe import _
from india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system import (
	GSTInvoiceManagementSystem,
)

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register

IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"
GUARDED_CLASSIFICATIONS = frozenset({"B2B", "CDNR"})
BREAKING_ACTIONS = frozenset({"Rejected", "Pending", "No Action"})


class GuardedIMS(GSTInvoiceManagementSystem):
	@frappe.whitelist()
	def update_action(self, invoice_names, action, declared_overrides=None):
		if gst.enabled():
			names = frappe.parse_json(invoice_names) if isinstance(invoice_names, str) else invoice_names
			_refuse(ims_refusals(list(names or []), action, self.get("period")), action)
		return super().update_action(invoice_names, action, declared_overrides)


def ims_refusals(inward_names, action: str, ims_period: str | None = None) -> dict[str, str]:
	"""{GST Inward Supply name: reason} for the documents whose IMS action cannot become action."""
	if not inward_names:
		return {}
	rows = frappe.get_all(
		"GST Inward Supply",
		filters={"name": ["in", list(inward_names)]},
		fields=["name", "bill_no", "company_gstin", "classification", "link_doctype", "link_name"],
	)
	refusals = {}
	if ims_period:
		filed = {}
		for row in rows:
			if row.company_gstin not in filed:
				filed[row.company_gstin] = periods.is_filed(row.company_gstin, ims_period)
			if filed[row.company_gstin]:
				refusals[row.name] = _("{0}: GSTR-3B {1} is already filed for {2}; choose an open IMS period.").format(
					row.bill_no or row.name, ims_period, row.company_gstin
				)
	if action in BREAKING_ACTIONS:
		claimed = _claimed(rows)
		for row in rows:
			key = (row.link_doctype, row.link_name)
			if row.classification in GUARDED_CLASSIFICATIONS and key in claimed:
				refusals.setdefault(
					row.name,
					_("{0} is linked to {1}, claimed in {2}. Unclaim {1} first, then mark it {3}.").format(
						row.bill_no or row.name, row.link_name, claimed[key], action
					),
				)
	return refusals


def _claimed(rows) -> dict[tuple, str]:
	"""{(doctype, name): claimed period} for the linked bills that are claimed."""
	by_doctype = {}
	for row in rows:
		if row.link_doctype in gst.DOCTYPES and row.link_name:
			by_doctype.setdefault(row.link_doctype, set()).add(row.link_name)
	result = {}
	for doctype, names in by_doctype.items():
		for bill in frappe.get_all(
			doctype,
			filters={"name": ["in", list(names)], "ai_itc_status": gst.STATUS_CLAIMED},
			fields=["name", "ai_itc_claimed_in"],
		):
			result[(doctype, bill.name)] = bill.ai_itc_claimed_in
	return result


def upload_refusals(company_gstin: str) -> dict[str, str]:
	"""Refusals for every IMS action of the GSTIN that is waiting to be sent to the portal."""
	from india_compliance.gst_india.doctype.gst_invoice_management_system import InwardSupply

	pending = InwardSupply().get_for_save(company_gstin) + InwardSupply().get_for_reset(company_gstin)
	by_action = {}
	for row in pending:
		by_action.setdefault(row.ims_action, []).append(row.name)
	refusals = {}
	for action, names in by_action.items():
		refusals.update(ims_refusals(names, action))
	return refusals


def _refuse(refusals: dict, action: str):
	if not refusals:
		return
	register.log("Blocked", "GST Inward Supply", [], refused=refusals, message=_("IMS {0} refused").format(action))
	frappe.throw(
		"<br>".join(frappe.utils.escape_html(reason) for reason in refusals.values()),
		title=_("IMS action refused: it would break claimed ITC"),
	)


def _guard_upload(company_gstin: str):
	if gst.enabled():
		_refuse(upload_refusals(company_gstin), _("upload"))


def _ic():
	return importlib.import_module(IC_IMS)


@frappe.whitelist()
def save_invoices(company_gstin: str):
	_guard_upload(company_gstin)
	return _ic().save_invoices(company_gstin)


@frappe.whitelist()
def reset_invoices(company_gstin: str):
	_guard_upload(company_gstin)
	return _ic().reset_invoices(company_gstin)


@frappe.whitelist()
def sync_with_gstn_and_reupload(company_gstin: str):
	_guard_upload(company_gstin)
	return _ic().sync_with_gstn_and_reupload(company_gstin)
