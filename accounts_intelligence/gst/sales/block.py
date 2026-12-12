"""Sales documents cannot change a filed GSTR-1 (spec round 2, section 5).

While GST control is on, a Sales Invoice (credit and debit notes are Sales Invoices too) of one of the company's
GSTINs whose posting date falls in a GSTR-1 period India Compliance shows as Filed — from the start period; a
quarterly filer's whole quarter is filed with its last month, and a B2B document of month 1 or 2 with that month's
IFF (India Compliance's GSTR-1 log of the month, filed) — cannot be submitted or cancelled, nor changed
after submit in a GST-relevant way (posting date, customer GSTIN, place of supply, items' taxable values, tax
amounts or HSN, taxes). There is no role that may: the fix is a document in the current period, which the next
GSTR-1 carries. India Compliance's own "restrict changes after GSTR-1" setting is independent of this.

Each refusal is kept in the GST Log even though the request itself is rolled back (as ims_guard does).
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register
from accounts_intelligence.gst.sales import filed_gstr1

VERBS = {"submit": "submitted", "cancel": "cancelled", "update": "changed"}


def refusal(doc, action: str) -> str | None:
	"""Why doc cannot be submitted / cancelled / changed (action), or None."""
	if not gst.enabled() or doc.get("is_opening") == "Yes":
		return None
	gstin = doc.get("company_gstin")
	if not gstin or not doc.get("posting_date") or gstin not in gst.company_gstins(gst.site_company()):
		return None
	month = periods.period_of(doc.posting_date)
	if periods.key(month) < periods.key(gst.start_period()):
		return None
	period = periods.return_period(gstin, month)
	filed = filed_gstr1(gstin)
	# round 3, R9: a quarterly filer's IFF is India Compliance's GSTR-1 log of month 1 or 2 of the quarter (filed through
	# its GSTR-1 tool); it carries the month's B2B documents only (to a GSTIN), B2C ones go in the quarter's GSTR-1
	iff = period != month and month in filed and bool(doc.get("billing_address_gstin"))
	if period not in filed and not iff:
		return None
	on = filed[period] if period in filed else filed[month]
	when = f" on {on.strftime('%d %b %Y')}" if on else ""
	fix = (
		_("Issue a credit note in the current period instead; the next GSTR-1 carries it.")
		if action == "cancel"
		else _("Book it in the current period; the next GSTR-1 carries it.")
	)
	if period not in filed:
		return _("IFF {0} of {1} was filed{2}: {3} dated {4}, a B2B document the IFF carries, cannot be {5} in it. {6}").format(
			month, gstin, when, doc.name, getdate(doc.posting_date).strftime("%d %b %Y"), _(VERBS[action]), fix
		)
	return _("GSTR-1 {0} of {1} was filed{2}: {3} dated {4} cannot be {5} in it. {6}").format(
		period, gstin, when, doc.name, getdate(doc.posting_date).strftime("%d %b %Y"), _(VERBS[action]), fix
	)


def _refuse(doc, action: str, reason: str):
	from accounts_intelligence.gst import ims_guard

	entry = {
		"action": "Blocked",
		"doctype": doc.doctype,
		"names": [],
		"refused": {doc.name: reason},
		"message": _("Sales Invoice {0} refused: its GSTR-1 is filed").format(action),
	}
	register.log(entry["action"], entry["doctype"], entry["names"], refused=entry["refused"], message=entry["message"])
	# The refusal rolls the request back, and the row above with it; write it again after the rollback.
	frappe.db.after_rollback.add(lambda: ims_guard._log_after_rollback(entry))
	frappe.throw(reason, title=_("Refused: GSTR-1 is filed"))


def before_submit(doc, method=None):
	if reason := refusal(doc, "submit"):
		_refuse(doc, "submit", reason)


def before_cancel(doc, method=None):
	if reason := refusal(doc, "cancel"):
		_refuse(doc, "cancel", reason)


def _signature(doc) -> tuple:
	"""What GSTR-1 reads of the invoice."""
	return (
		str(getdate(doc.get("posting_date"))) if doc.get("posting_date") else None,
		doc.get("company_gstin"),
		doc.get("billing_address_gstin") or None,
		doc.get("place_of_supply") or None,
		tuple(
			(
				item.get("item_code"),
				(item.get("gst_hsn_code") or "").replace(" ", ""),
				flt(item.get("taxable_value"), 2),
				*(flt(item.get(f), 2) for f in ("igst_amount", "cgst_amount", "sgst_amount", "cess_amount",
												 "cess_non_advol_amount")),
			)
			for item in doc.get("items") or []
		),  # fmt: skip
		tuple((tax.get("account_head"), flt(tax.get("tax_amount"), 2)) for tax in doc.get("taxes") or []),
	)


def before_update_after_submit(doc, method=None):
	before = doc.get_doc_before_save()
	if before is not None and _signature(before) == _signature(doc):
		return
	# a changed posting date is judged in both its old and its new period
	for target in (before, doc) if before is not None else (doc,):
		if reason := refusal(target, "update"):
			_refuse(doc, "update", reason)
