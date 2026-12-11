"""GST journal entries cannot change a locked GSTR-3B period (spec round 2, section 5).

While GST control is on, a Journal Entry of the site's company with a row on any GST account (India Compliance's
get_all_gst_accounts) cannot be submitted or cancelled when its posting date falls in a GSTR-3B period that is
locked (tied out or its gap explained: round 1's GST Period, tieout.locked_periods) for its Company GSTIN — a
quarterly filer's whole quarter with its last month — or, when it has no Company GSTIN, for any GSTIN of the
company (it cannot be told which return it changes). Periods before the start period are not judged. "Reopen" on
the period lifts the block; tying it out again locks it again. There is no role that may.

Each refusal is kept in the GST Log even though the request itself is rolled back (as the sales block does).
"""

import frappe
from frappe import _
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register, tieout

VERBS = {"submit": "submitted", "cancel": "cancelled"}


def _touches_gst(doc) -> bool:
	from india_compliance.gst_india.utils import get_all_gst_accounts

	accounts = set(get_all_gst_accounts(doc.company))
	return any(row.get("account") in accounts for row in doc.get("accounts") or [])


def refusal(doc, action: str) -> str | None:
	"""Why the journal entry cannot be submitted / cancelled (action), or None."""
	if not gst.enabled() or not doc.get("posting_date") or not doc.get("company"):
		return None
	if doc.company != gst.site_company() or not _touches_gst(doc):
		return None
	month = periods.period_of(doc.posting_date)
	if periods.key(month) < periods.key(gst.start_period()):
		return None
	gstin = doc.get("company_gstin")
	gstins = [gstin] if gstin else gst.company_gstins(doc.company)
	locked = [(g, periods.return_period(g, month)) for g in gstins]
	locked = [(g, p) for g, p in locked if p in tieout.locked_periods(g)]
	if not locked:
		return None
	dated = getdate(doc.posting_date).strftime("%d %b %Y")
	verb = _(VERBS[action])
	if gstin:
		_g, period = locked[0]
		return _(
			"GSTR-3B {0} of {1} is locked (tied out with the filed return, or its gap explained): journal entry {2} "
			"dated {3} touches GST accounts and cannot be {4} in it. Reopen the period first (GSTR-3B page), or date "
			"the entry in an open period."
		).format(period, gstin, doc.name, dated, verb)
	which = ", ".join(f"{p} of {g}" for g, p in locked)
	return _(
		"Journal entry {0} dated {1} touches GST accounts but has no Company GSTIN, and GSTR-3B {2} is locked: it "
		"cannot be {3}. Set the Company GSTIN (the GSTIN whose books it changes); if that period is locked, reopen it "
		"first."
	).format(doc.name, dated, which, verb)


def _refuse(doc, action: str, reason: str):
	from accounts_intelligence.gst import ims_guard

	entry = {
		"action": "Blocked",
		"doctype": doc.doctype,
		"names": [],
		"refused": {doc.name: reason},
		"message": _("Journal Entry {0} refused: its GSTR-3B period is locked").format(action),
	}
	register.log(entry["action"], entry["doctype"], entry["names"], refused=entry["refused"], message=entry["message"])
	# The refusal rolls the request back, and the row above with it; write it again after the rollback.
	frappe.db.after_rollback.add(lambda: ims_guard._log_after_rollback(entry))
	frappe.throw(reason, title=_("Refused: GSTR-3B period is locked"))


def before_submit(doc, method=None):
	if reason := refusal(doc, "submit"):
		_refuse(doc, "submit", reason)


def before_cancel(doc, method=None):
	if reason := refusal(doc, "cancel"):
		_refuse(doc, "cancel", reason)
