"""ITC reversals the law requires (spec round 2, sections 2.7, 4 V1–V4 and 9; area "reversal"):

	Rule 37    claimed bill not paid 180 days after the invoice date: the unpaid share reversed, reclaimed on payment
	           (rule37.py; V1, V2)
	Rule 37A   supplier's GSTR-3B for the invoice's period not furnished by 30 September after the year the credit was
	           availed in: reversed by 30 November, reclaimed when the supplier files (rule37a.py; V3)
	Rule 42/43 common credit against the exempt share of turnover, monthly, trued up after the year (rule42.py; V4)
	17(5)      India Compliance books blocked credit itself; shown next to the filed 4(B)(1) (view.py)

Each reversal is booked through Accounts Intelligence as a draft "Reversal Of ITC" journal entry tied to rows of the
reversal register (Accounts Intelligence GST Reversal, book.py); the user submits it, and its submit and cancel move
the rows' status. A reclaim is a "Reclaim of ITC Reversal" journal entry on the same rows.
"""

from frappe.utils import flt

from accounts_intelligence.gst.periods import once, remembered

DOCTYPE = "Accounts Intelligence GST Reversal"
HEADS = ("igst", "cgst", "sgst", "cess")
AREA = "reversal"

RULE_37, RULE_37A, RULE_42, RULE_43 = "Rule 37", "Rule 37A", "Rule 42", "Rule 43"
RULES = (RULE_37, RULE_37A, RULE_42, RULE_43)
RULE_17_5 = "17(5)"

DRAFT, REVERSED, RECLAIM_DUE, RECLAIMED, CANCELLED = "Draft", "Reversed", "Reclaim due", "Reclaimed", "Cancelled"
# A row whose reversal stands (its journal entry draft or submitted, not cancelled): the bill is not due again.
LIVE = (DRAFT, REVERSED, RECLAIM_DUE, RECLAIMED)

# India Compliance's Journal Entry voucher types and Reversal Type (ineligibility_reason) options: rules 42 and 43 go
# to GSTR-3B 4(B)(1), everything else to 4(B)(2); reclaims to 4(A)(5) and 4(D)(1).
REVERSAL_VOUCHER = "Reversal Of ITC"
RECLAIM_VOUCHER = "Reclaim of ITC Reversal"
REASON_RULES = "As per rules 42 & 43 of CGST Rules"
REASON_OTHERS = "Others"

# What the reversals view calls each state of a reversal.
DUE, BOOKED, STATE_RECLAIM_DUE, STATE_RECLAIMED = "due", "booked", "reclaim due", "reclaimed"


def zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def heads(values) -> dict:
	return {h: flt((values or {}).get(h), 2) for h in HEADS}


def add(target: dict, values, sign: int = 1) -> dict:
	for h in HEADS:
		target[h] = flt(flt(target[h]) + sign * flt((values or {}).get(h)), 2)
	return target


def issue(code, gstin, period, message, action, **kwargs) -> dict:
	"""One issue of the reversal area in the common shape."""
	from accounts_intelligence.gst.sales import issue as common

	return common(code, gstin, period, message, action, area=AREA, **kwargs)


def issue_sources() -> list:
	"""The reversal area's issue sources, each (gstin=None) -> [issue]."""
	from accounts_intelligence.gst.reversal import rule37, rule37a, rule42

	return [rule37.issues, rule37a.issues, rule42.issues]
