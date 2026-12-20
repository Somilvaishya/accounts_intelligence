"""Refuse IMS actions, uploads and re-links that would break a claimed bill.

Once a bill is claimed, its supplier document must stay linked to it and Accepted in IMS: Rejected, Pending
or No Action would leave ITC claimed in GSTR-3B for a document the recipient has not accepted. This applies
to original invoices and to debit and credit notes (classification B2B and CDNR); amendments (B2BA, CDNRA)
are checked through the credit-note declaration instead, since the portal itself lets them stay pending.
An IMS action is also refused for an IMS period whose GSTR-3B is already filed. Unlinking a claimed bill's
document, or linking it elsewhere, is refused too: India Compliance resets an unlinked document's IMS
action to No Action, which the next upload would send to the portal.

The guard sits where India Compliance changes these: GST Invoice Management System and Purchase
Reconciliation Tool (update_action, link_documents, unlink_documents, through override_doctype_class) and
sending actions to the portal (save_invoices, reset_invoices and sync_with_gstn_and_reupload, through
override_whitelisted_methods). A refusal stops the whole call; nothing is written or sent. Each refusal is
kept in the GST Log even though the request itself is rolled back.
"""

import importlib
from typing import Any

import frappe
from frappe import _
from india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system import (
	GSTInvoiceManagementSystem,
)
from india_compliance.gst_india.doctype.purchase_reconciliation_tool.purchase_reconciliation_tool import (
	PurchaseReconciliationTool,
)

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register, stamps

IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"
INWARD = "GST Inward Supply"
GUARDED_CLASSIFICATIONS = frozenset({"B2B", "CDNR"})
BREAKING_ACTIONS = frozenset({"Rejected", "Pending", "No Action"})


class LinkGuard:
	"""Refuse unlinking or re-linking a claimed bill's supplier document (mixed into both tools).

	The buttons call these methods through Frappe's run_doc_method, which passes the request's arguments as one
	positional dict whenever the method has a parameter named `args`. So no method here takes *args or **kwargs:
	each has exactly India Compliance's parameters.
	"""

	@frappe.whitelist()
	def link_documents(self, purchase_invoice_name, inward_supply_name, link_doctype):
		"""India Compliance's link of a bill to a supplier document, refused when it would break a claimed bill.

		A claimed bill's supplier document must stay linked to it: linking that document elsewhere is refused
		(the refusal is kept in the GST Log). Otherwise India Compliance's own link_documents runs unchanged.
		"""
		# India Compliance's own write check, first: a reader never reaches the guard or its GST Log row
		frappe.has_permission(self.doctype, "write", throw=True)
		if gst.enabled():
			_refuse(link_refusals(purchase_invoice_name, inward_supply_name, link_doctype), _("link"))
		return super().link_documents(purchase_invoice_name, inward_supply_name, link_doctype)

	@frappe.whitelist()
	def unlink_documents(self, data, exclude_from_reconciliation=False):
		"""India Compliance's unlink of bills and supplier documents, refused for a claimed bill's document.

		Unlinking resets the document's IMS action to No Action, which the next upload would send to the
		portal, so it is refused for a claimed bill (the refusal is kept in the GST Log). Otherwise India
		Compliance's own unlink_documents runs unchanged.
		"""
		frappe.has_permission(self.doctype, "write", throw=True)
		if gst.enabled():
			_refuse(unlink_refusals(data), _("unlink"))
		return super().unlink_documents(data, exclude_from_reconciliation)


class GuardedIMS(LinkGuard, GSTInvoiceManagementSystem):
	@frappe.whitelist()
	def update_action(self, invoice_names, action, declared_overrides=None):
		"""India Compliance's IMS action on supplier documents, refused where it would break claimed ITC.

		Rejected, Pending or No Action is refused for a claimed bill's document (B2B, CDNR), and any action
		for an IMS period whose GSTR-3B is filed; the refusal is kept in the GST Log. An action that goes
		through is logged in the GST Log as a person's decision (the autopilot never uploads it as its own).
		Nothing reaches the portal here: the upload is save_invoices.
		"""
		frappe.has_permission(self.doctype, "write", throw=True)
		names = frappe.parse_json(invoice_names) if isinstance(invoice_names, str) else invoice_names
		names = list(names or [])
		if gst.enabled():
			_refuse(_page_refusals(names, action, self.get("period")), action)
		result = super().update_action(invoice_names, action, declared_overrides)
		if gst.enabled() and names and not getattr(frappe.local, "ai_gst_ims_act", False):
			# a decision on India Compliance's own IMS page: in the GST Log like ims.act's (the autopilot reads it as a
			# person's: it never uploads it as its own)
			register.log("IMS", INWARD, names, message=_("IMS action {0} (India Compliance's IMS page)").format(action))
		return result


class GuardedPRT(LinkGuard, PurchaseReconciliationTool):
	pass


def _page_refusals(names, action: str, page_period: str | None) -> dict[str, str]:
	"""ims_refusals for India Compliance's IMS page, at the period it shows; a document Pending on the portal past that
	period's filed GSTR-3B is checked at its own period instead (ims.ims_period: the next return not filed), as our
	pages do."""
	from accounts_intelligence.gst import ims

	if not page_period or not names:
		return ims_refusals(names, action, page_period)
	rows = frappe.get_all(
		"GST Inward Supply", filters={"name": ["in", names]},
		fields=["name", "company_gstin", "return_period_2b", "previous_ims_action"],
	)  # fmt: skip
	moved = {r.name: ims.ims_period(r.company_gstin, r) for r in rows if ims.carried_over(r.company_gstin, r, page_period)}
	refusals = ims_refusals([n for n in names if n not in moved], action, page_period)
	for name, period in moved.items():
		refusals.update(ims_refusals([name], action, period))
	return refusals


def ims_refusals(inward_names, action: str, ims_period: str | None = None) -> dict[str, str]:
	"""{GST Inward Supply name: reason} for the documents whose IMS action cannot become action."""
	if not inward_names:
		return {}
	rows = _inward_rows({"name": ["in", list(inward_names)]})
	refusals = {}
	if ims_period:
		filed = {}
		for row in rows:
			if row.company_gstin not in filed:
				# India Compliance's IMS period is a month: a quarterly filer's month counts in its quarter's return
				period = periods.return_period(row.company_gstin, ims_period) if periods.is_valid(ims_period) else ims_period
				filed[row.company_gstin] = period if periods.is_filed(row.company_gstin, period) else None
			if filed[row.company_gstin]:
				refusals[row.name] = _(
					"{0}: GSTR-3B {1} is already filed for {2}; choose an open IMS period."
				).format(row.bill_no or row.name, filed[row.company_gstin], row.company_gstin)
	if action in BREAKING_ACTIONS:
		claimed = _claimed((row.link_doctype, row.link_name) for row in rows)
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


def unlink_refusals(data) -> dict[str, str]:
	"""Refusals for unlinking rows (India Compliance's {inward_supply_name, purchase_invoice_name,
	purchase_doctype} shape) whose bill is claimed."""
	rows = frappe.parse_json(data) if isinstance(data, str) else (data or [])
	pairs = [
		(row.get("purchase_doctype"), row.get("purchase_invoice_name"), row.get("inward_supply_name"))
		for row in rows
		if row.get("inward_supply_name") and row.get("purchase_invoice_name")
	]
	claimed = _claimed((doctype, name) for doctype, name, _inward in pairs)
	return {
		inward: _("{0} is claimed in {1}. Unclaim {0} first, then unlink its supplier document.").format(
			name, claimed[(doctype, name)]
		)
		for doctype, name, inward in pairs
		if (doctype, name) in claimed
	}


def link_refusals(purchase_invoice_name, inward_supply_name, link_doctype) -> dict[str, str]:
	"""Refusals for linking a document to a bill when that would unlink a claimed bill's document: the
	document's current bill, or the target bill's current document."""
	if not (purchase_invoice_name and inward_supply_name and link_doctype):
		return {}
	affected = set()
	current = frappe.db.get_value("GST Inward Supply", inward_supply_name, ["link_doctype", "link_name"])
	if current and current[1] and (current[0], current[1]) != (link_doctype, purchase_invoice_name):
		affected.add((current[0], current[1]))
	if frappe.db.exists(
		"GST Inward Supply",
		{
			"link_doctype": link_doctype,
			"link_name": purchase_invoice_name,
			"name": ["!=", inward_supply_name],
		},
	):
		affected.add((link_doctype, purchase_invoice_name))
	claimed = _claimed(affected)
	return {
		f"{doctype}:{name}": _(
			"{0} is claimed in {1}. Unclaim {0} first, then change the link of its supplier " "document."
		).format(name, period)
		for (doctype, name), period in claimed.items()
	}


def _inward_rows(filters):
	return frappe.get_all(
		"GST Inward Supply",
		filters=filters,
		fields=["name", "bill_no", "company_gstin", "classification", "link_doctype", "link_name"],
	)


def _claimed(pairs) -> dict[tuple, str]:
	"""{(doctype, name): claimed period} for the bills among pairs that are claimed."""
	by_doctype = {}
	for doctype, name in pairs:
		if doctype in gst.DOCTYPES and name:
			by_doctype.setdefault(doctype, set()).add(name)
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
	entry = {
		"action": "Blocked",
		"doctype": "GST Inward Supply",
		"names": [],
		"refused": refusals,
		"message": _("IMS {0} refused").format(action),
	}
	register.log(
		entry["action"], entry["doctype"], entry["names"], refused=refusals, message=entry["message"]
	)
	# The refusal rolls the request back, and the row above with it; write it again after the rollback.
	frappe.db.after_rollback.add(lambda: _log_after_rollback(entry))
	frappe.throw(
		"<br>".join(frappe.utils.escape_html(reason) for reason in refusals.values()),
		title=_("Refused: it would break claimed ITC"),
	)


def _log_after_rollback(entry):
	try:
		register.log(
			entry["action"],
			entry["doctype"],
			entry["names"],
			refused=entry["refused"],
			message=entry["message"],
		)
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="Accounts Intelligence: could not keep a GST block log row", defer_insert=True)


def _check_upload_permission():
	"""India Compliance's own checks, first, so refusals never tell a user without IMS rights anything."""
	frappe.has_permission("GST Invoice Management System", "write", throw=True)
	frappe.has_permission("GST Return Log", "write", throw=True)


def _guard_upload(company_gstin: str):
	_check_upload_permission()
	if gst.enabled():
		_refuse(upload_refusals(company_gstin), _("upload"))


def _ic():
	return importlib.import_module(IC_IMS)


def _call_ic(method: str, company_gstin: str, kwargs: dict):
	"""India Compliance's own method with company_gstin and, of the rest, only what it takes (frappe.call matches its
	signature). Frappe hands a whitelisted function taking **kwargs the whole form_dict, cmd included; India
	Compliance's upload methods take company_gstin alone (a TypeError on every click, fresh review 2026-12-13)."""
	return frappe.call(getattr(_ic(), method), company_gstin=company_gstin, **kwargs)


def _drop_remarks_of_acceptances(company_gstin: str):
	"""Clear the remark of each document India Compliance's save sends as Accepted. India Compliance sends a remark
	with any action; the portal takes one only with Pending or Rejected and refuses the document otherwise (IMSSAV0028
	"Remarks can be added for Pending or Rejected records only"), so a document kept Pending with a remark and then
	accepted was refused at every upload (owner 2026-12-19). A remark the portal itself holds (is_remarks_blocked)
	is not sent, so it is kept."""
	if not gst.enabled():
		return
	names = [
		r.name
		for r in _ic_inward().get_for_save(company_gstin)
		if r.ims_action == "Accepted" and r.remarks and not r.is_remarks_blocked
	]
	if names:
		frappe.db.set_value("GST Inward Supply", {"name": ["in", names]}, "remarks", None, update_modified=False)


def _ic_inward():
	from india_compliance.gst_india.doctype.gst_invoice_management_system import InwardSupply

	return InwardSupply()


def _sending(company_gstin: str, kind: str) -> list[str]:
	"""The documents India Compliance's save (or reset) sends now (its own lists)."""
	if not gst.enabled():
		return []
	from india_compliance.gst_india.doctype.gst_invoice_management_system import InwardSupply

	rows = InwardSupply().get_for_save(company_gstin) if kind == "save" else InwardSupply().get_for_reset(company_gstin)
	return sorted({r.name for r in rows})


def ic_requests(company_gstin: str) -> dict[str, frappe._dict]:
	"""India Compliance's IMS upload requests of the GSTIN ({GSTR Action name: row}): each save or reset it sent, with
	its token, request id and — once someone read the portal's answer (ims.check_uploads) — status."""
	parent = f"IMS-ALL-{company_gstin}"
	if not frappe.db.exists("GST Return Log", parent):
		return {}
	return {
		r.name: r
		for r in frappe.get_all(
			"GSTR Action",
			filters={"parenttype": "GST Return Log", "parent": parent, "request_type": ["in", ["save", "reset"]],
					 "token": ["is", "set"]},
			fields=["name", "request_type", "token", "request_id", "status", "creation_time"],
			order_by="creation_time asc, idx asc",
		)
	}  # fmt: skip


def _uploaded(company_gstin, result, names=(), before=None):
	"""After India Compliance's upload call: only an answer the portal took (no error returned: India Compliance's OTP
	handler returns the portal's refusal instead of raising) stamps the GSTIN's last upload and logs what was sent — a
	GST Log row naming the documents and India Compliance's request (the autopilot reads it as a person's upload of
	them; its own it logs itself)."""
	if not gst.enabled() or (isinstance(result, dict) and result.get("error_type")):
		return result
	stamps.stamp(company_gstin, "last_ims_upload")
	from accounts_intelligence.gst import follow

	follow.soon(company_gstin)  # the portal's answer read every 10 s, then the GSTIN's IMS downloaded
	if names:
		requests = [r.request_id for key, r in ic_requests(company_gstin).items() if key not in (before or {})]
		register.log(
			"IMS", INWARD, list(names), message=f"{company_gstin}: {len(names)} IMS action(s) uploaded to the portal",
			details={"kind": "upload", "gstin": company_gstin, "requests": requests},
		)  # fmt: skip
	return result


@frappe.whitelist(methods=["POST"])
def save_invoices(company_gstin: str, **kwargs: Any) -> dict | None:
	"""Upload the GSTIN's waiting IMS actions to the GST portal, unless one would break a claimed bill.

	Replaces India Compliance's save_invoices (override_whitelisted_methods), so its IMS page goes through
	this guard. Needs India Compliance's write rights on GST Invoice Management System and GST Return Log.
	A refusal sends nothing and is kept in the GST Log. Reaches the GST portal: call it only on the user's
	explicit yes.

	company_gstin: one of the company's own GSTINs. Anything else a request sends (cmd and the like) reaches India
	Compliance only where its own method takes it.

	Returns India Compliance's answer: None once the portal took it, or {"error_type": "otp_requested" |
	"invalid_otp", ...} when the GSTIN must log in with an OTP first. An upload the portal took stamps the
	GSTIN's last IMS upload and logs the documents sent.
	"""
	_guard_upload(company_gstin)
	_drop_remarks_of_acceptances(company_gstin)
	names, before = _sending(company_gstin, "save"), ic_requests(company_gstin)
	return _uploaded(company_gstin, _call_ic("save_invoices", company_gstin, kwargs), names, before)


@frappe.whitelist(methods=["POST"])
def reset_invoices(company_gstin: str, **kwargs: Any) -> dict | None:
	"""Send the GSTIN's IMS resets to the GST portal, unless one would break a claimed bill.

	Replaces India Compliance's reset_invoices (override_whitelisted_methods). Needs India Compliance's write
	rights on GST Invoice Management System and GST Return Log. A refusal sends nothing and is kept in the GST
	Log. Reaches the GST portal: only on the user's explicit yes.

	company_gstin: one of the company's own GSTINs. Anything else a request sends (cmd and the like) reaches India
	Compliance only where its own method takes it.

	Returns India Compliance's answer: None once the portal took it, or {"error_type": "otp_requested" |
	"invalid_otp", ...} when the GSTIN must log in with an OTP first.
	"""
	_guard_upload(company_gstin)
	names, before = _sending(company_gstin, "reset"), ic_requests(company_gstin)
	return _uploaded(company_gstin, _call_ic("reset_invoices", company_gstin, kwargs), names, before)


@frappe.whitelist(methods=["POST"])
def sync_with_gstn_and_reupload(company_gstin: str, **kwargs: Any) -> dict | None:
	"""Queue India Compliance's IMS re-download and re-upload, unless it would break a claimed bill.

	Replaces India Compliance's sync_with_gstn_and_reupload (override_whitelisted_methods), the way out of a
	failed IMS upload. Needs India Compliance's write rights and a live portal session. A refusal sends
	nothing and is kept in the GST Log. Reaches the GST portal: only on the user's explicit yes.

	company_gstin: one of the company's own GSTINs. Anything else a request sends (cmd and the like) reaches India
	Compliance only where its own method takes it.

	Returns None once queued, or {"error_type": "otp_requested" | "invalid_otp", ...} when the GSTIN must log
	in with an OTP first.
	"""
	_guard_upload(company_gstin)
	_drop_remarks_of_acceptances(company_gstin)
	return _call_ic("sync_with_gstn_and_reupload", company_gstin, kwargs)
