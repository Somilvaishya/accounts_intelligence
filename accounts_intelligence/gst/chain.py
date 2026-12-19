"""The claim chain: what must be true before a bill's ITC can be claimed in a GSTR-3B period P.

For a registered B2B bill (spec section 5.2):
	1. Matched: a GST Inward Supply row (the supplier's document) is linked to the bill.
	2. IMS decided: the document is Accepted in IMS (No Action is not a decision), or it never was in IMS
	   but is in GSTR-2B.
	3. Portal confirms: the action is uploaded (the portal's value equals ours), or the document is in a
	   downloaded GSTR-2B.
	4. In 2B by P: the document is in GSTR-2B with ITC available, of P or an earlier period.
Imports, ISD and SEZ / UIN / overseas-goods bills need steps 1 and 4 only; reverse-charge bills need no
portal document. A document Rejected or Pending in IMS (here or on the portal) blocks any claim.

The earliest period a bill is claimed in without a reason is the later of its posting period and its
GSTR-2B period. A later period needs a defer reason other than "Awaiting portal" (goods arrived later,
Rule 37 paid, dispute settled): ITC may be taken later, up to the Section 16(4) date.

Every refusal names the step, the document and what to do first. This module only reads; the register
(register.py), the bill hooks and the IMS guards call it before they write.
"""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods

INWARD_FIELDS = (
	"name",
	"link_name",
	"bill_no",
	"bill_date",
	"supplier_gstin",
	"classification",
	"doc_type",
	"ims_action",
	"previous_ims_action",
	"is_downloaded_from_2b",
	"is_downloaded_from_ims",
	"return_period_2b",
	"itc_availability",
	"igst",
	"cgst",
	"sgst",
	"cess",
)
BLOCKING_IMS = ("Rejected", "Pending")
TWO_B_CLASSES = frozenset({bills.RD_SEZ, bills.IMPORTS, bills.ISD})
RCM_CLASSES = frozenset({bills.RCM_IMPORT_SERVICE, bills.RCM_REGISTERED, bills.RCM_UNREGISTERED})


def inward_for(doctype: str, names) -> dict[str, frappe._dict]:
	"""The supplier document linked to each bill. With more than one, the one in GSTR-2B wins."""
	names = list(names or [])
	if not names:
		return {}
	rows = frappe.get_all(
		"GST Inward Supply",
		filters={"link_doctype": doctype, "link_name": ["in", names]},
		fields=list(INWARD_FIELDS),
		order_by="is_downloaded_from_2b desc, creation desc",
	)
	result = {}
	for row in rows:
		result.setdefault(row.link_name, row)
	return result


def is_locked(gstin: str, period: str) -> bool:
	"""No claim may go into or out of a locked period: every period before the GST start period, and every
	period whose filed GSTR-3B tied out with the register or whose gap was explained (tieout.py)."""
	if periods.key(period) < periods.key(gst.start_period()):
		return True
	from accounts_intelligence.gst import tieout

	return bool(gstin) and periods.return_period(gstin, period) in tieout.locked_periods(gstin)


def _doc(inward) -> str:
	return inward.get("bill_no") or inward.get("name")


def _rp(bill, period: str | None) -> str | None:
	return periods.return_period(bill.get("company_gstin"), period) if period else None


def steps(doctype: str, bill, inward, period: str) -> list[dict]:
	"""Steps 1-4 for the bill against period P, each with ok and why."""
	if not inward:
		missing = "No supplier document is linked."
		return [
			{
				"step": 1,
				"ok": False,
				"why": f"{bill.name} is not matched to any supplier document. Match it on IMS & matching first.",
			},
			{"step": 2, "ok": False, "why": missing},
			{"step": 3, "ok": False, "why": missing},
			{"step": 4, "ok": False, "why": missing},
		]

	doc = _doc(inward)
	ims = inward.get("ims_action")
	portal = inward.get("previous_ims_action")
	in_2b = bool(inward.get("is_downloaded_from_2b"))
	in_ims = bool(inward.get("is_downloaded_from_ims"))

	decided = ims == "Accepted" or (not in_ims and in_2b)
	confirmed = in_2b or (ims == "Accepted" and portal == "Accepted")
	return [
		{"step": 1, "ok": True, "why": f"Matched to supplier document {doc}."},
		{
			"step": 2,
			"ok": decided,
			"why": f"{doc} is {ims or 'not in IMS'} in IMS."
			+ ("" if decided else f" Accept {doc} in IMS first."),
		},
		{
			"step": 3,
			"ok": confirmed,
			"why": (
				f"{doc} is in GSTR-2B." if in_2b else f"The portal shows {portal or 'No Action'} for {doc}."
			)
			+ ("" if confirmed else f" Upload the IMS action for {doc}, then download IMS again."),
		},
		_step_4(bill, inward, period),
	]


def _step_4(bill, inward, period: str) -> dict:
	doc = _doc(inward)
	if not inward.get("is_downloaded_from_2b") or not inward.get("return_period_2b"):
		return {
			"step": 4,
			"ok": False,
			"why": f"{doc} is not in any downloaded GSTR-2B. Download GSTR-2B (regenerate it if the IMS "
			"action was uploaded after it was generated).",
		}
	if inward.get("itc_availability") == "No":
		return {
			"step": 4,
			"ok": False,
			"why": f"GSTR-2B says ITC is not available for {doc}. It cannot be claimed.",
		}
	in_2b = _rp(bill, inward.return_period_2b)
	if periods.key(in_2b) > periods.key(period):
		return {
			"step": 4,
			"ok": False,
			"why": f"{doc} is in GSTR-2B of {inward.return_period_2b}, after {period}. Claim it in {in_2b} or later.",
		}
	earliest = max(in_2b, _rp(bill, periods.period_of(bill.posting_date)), key=periods.key)
	reason = bill.get("ai_itc_defer_reason")
	if periods.key(period) > periods.key(earliest) and (not reason or reason == gst.AWAITING_PORTAL):
		return {
			"step": 4,
			"ok": False,
			"why": f"{bill.name} would be claimed in {period}, later than {earliest} (its GSTR-2B and posting "
			f"period). Set a defer reason other than {gst.AWAITING_PORTAL} first.",
		}
	return {"step": 4, "ok": True, "why": f"{doc} is in GSTR-2B of {inward.return_period_2b}."}


def claim_refusal(doctype: str, bill, inward, period: str) -> str | None:
	"""Why the bill cannot be claimed in period now (spec B1), or None when it can."""
	name = bill.name
	if not periods.is_valid(period):
		return f"{period or 'An empty value'} is not a valid GSTR-3B period (MMYYYY)."
	gstin = bill.get("company_gstin")
	if is_locked(gstin, period):
		if periods.key(period) < periods.key(gst.start_period()):
			return f"GSTR-3B {period} is locked (before the GST start period {gst.start_period()}). Claim {name} in an open period."
		return (
			f"GSTR-3B {period} is locked: it is filed and tied out with the register (or its gap explained). "
			f"Claim {name} in an open period, or reopen {period} on the GSTR-3B page first."
		)
	# A quarterly filer's open return is the current quarter's period (its last month), even mid-quarter.
	latest = periods.return_period(gstin, periods.latest_open_period())
	if periods.key(period) > periods.key(latest):
		return f"{period} is in the future. Claim {name} in {latest} or earlier."
	quarter = periods.return_period(gstin, period)
	if quarter != period:
		return f"{gstin} files GSTR-3B quarterly: claim {name} in the quarter's period {quarter}."
	if bill.get("docstatus") == 0:
		return f"Submit {name} first, then claim it."
	if bill.get("docstatus") == 2:
		return f"{name} is cancelled; a cancelled bill cannot be claimed."
	if bill.get("ai_itc_status") == gst.STATUS_CLAIMED:
		return f"{name} is already claimed in {bill.get('ai_itc_claimed_in')}. Unclaim it first."
	cls = bill.get("cls")
	if cls not in bills.CLAIMABLE:
		return f"{name} is {cls}: no ITC to claim."

	posted = _rp(bill, periods.period_of(bill.posting_date))
	if periods.key(period) < periods.key(posted):
		return f"{name} is posted in {periods.period_of(bill.posting_date)}; it cannot be claimed in an earlier period ({period})."

	if inward:
		here, portal = inward.get("ims_action"), inward.get("previous_ims_action")
		if here in BLOCKING_IMS:
			return (
				f"Step 2: supplier document {_doc(inward)} for {name} is {here} in IMS. "
				f"Accept it in IMS and upload, then claim {name}."
			)
		if portal in BLOCKING_IMS:
			# decided here already: what is left is the upload (step 3), not a decision (owner 2026-12-19)
			return (
				f"Step 3: supplier document {_doc(inward)} for {name} is {here or 'No Action'} here, {portal} on the "
				f"portal. Upload the IMS action, then download IMS again and claim {name}."
			)

	if cls == bills.RD_B2B:
		for step in steps(doctype, bill, inward, period):
			if not step["ok"]:
				return f"Step {step['step']}: {step['why']}"
	elif cls in TWO_B_CLASSES:
		if not inward:
			return f"Step 4: {name} is not matched to any GSTR-2B document. Download GSTR-2B and reconcile first."
		step = _step_4(bill, inward, period)
		if not step["ok"]:
			return f"Step 4: {step['why']}"

	if not bill.get("is_return"):
		# Section 16(4) runs from the financial year of the invoice, not of the day it was booked.
		invoice_date = periods.invoice_date(bill)
		deadline = periods.deadline_16_4(invoice_date)
		last = periods.last_claim_period_16_4(invoice_date)
		filed_on = periods.filing_date(gstin, period)
		too_late = filed_on > deadline if filed_on else periods.today() > deadline
		if too_late or periods.key(period) > periods.key(last):
			return (
				f"{name} is past its Section 16(4) limit: ITC on it can only be taken in a GSTR-3B filed by "
				f"{deadline.strftime('%d %b %Y')} (period {last} at the latest)."
			)
	return None


def earliest_period(bill, inward) -> str:
	"""The first GSTR-3B period the bill can be claimed in without a defer reason: the later of its posting
	period and its document's GSTR-2B period (quarter ends for a quarterly filer)."""
	gstin = bill.get("company_gstin")
	earliest = periods.return_period(gstin, periods.period_of(bill.get("posting_date")))
	if inward and inward.get("is_downloaded_from_2b") and inward.get("return_period_2b"):
		earliest = max(earliest, periods.return_period(gstin, inward.return_period_2b), key=periods.key)
	return earliest


def late_period(bill, inward) -> str:
	"""Where a bill missed in a filed return is claimed late: the first open GSTR-3B period (neither filed nor
	locked) from its earliest period on, up to the open return (a quarterly filer's quarter ends only)."""
	gstin = bill.get("company_gstin")
	latest = periods.return_period(gstin, periods.latest_open_period())
	period = earliest_period(bill, inward)
	while periods.key(period) < periods.key(latest):
		if not periods.is_filed(gstin, period) and not is_locked(gstin, period):
			return period
		period = periods.return_period(gstin, periods.shift(period, 1))
	return latest


def late_closed(gstin: str, period: str) -> bool:
	"""late_period found no open return: the one it gives (the open return) is filed or locked."""
	return periods.is_filed(gstin, period) or is_locked(gstin, period)


def late_refusal(doctype: str, bill, inward, period: str) -> str | None:
	"""Why the bill cannot be claimed late in period (late_period's answer), or None when it can. A return that
	is filed or locked was filed without the bill: claiming into it would put the bill in a return it is not in."""
	if late_closed(bill.get("company_gstin"), period):
		return (
			f"No open GSTR-3B return to claim {bill.name} late in: every return up to {period} is filed. "
			"Claim it in the next return once that period opens."
		)
	return claim_refusal(doctype, late_row(bill), inward, period)


def late_row(bill):
	"""The bill as a late claim sees it: with the defer reason "Missed in an earlier return" when it has none
	(or only "Awaiting portal"), the reason that allows a claim later than its earliest period."""
	late = frappe._dict(bill)
	if (bill.get("ai_itc_defer_reason") or gst.AWAITING_PORTAL) == gst.AWAITING_PORTAL:
		late.ai_itc_defer_reason = gst.MISSED_EARLIER
	return late


def unclaim_refusal(bill) -> str | None:
	"""Why the bill's claim cannot be taken back, or None when it can."""
	if bill.get("ai_itc_status") != gst.STATUS_CLAIMED:
		return f"{bill.name} is not claimed."
	claimed_in = bill.get("ai_itc_claimed_in")
	if claimed_in and is_locked(bill.get("company_gstin"), claimed_in):
		return f"{bill.name} is claimed in {claimed_in}, which is locked. Its claim cannot be changed."
	return None
