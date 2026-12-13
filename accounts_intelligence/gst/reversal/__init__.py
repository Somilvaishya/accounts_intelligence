"""ITC reversals the law requires (spec round 2, sections 2.7, 4 V1–V4 and 9; area "reversal"):

	Rule 37    claimed bill not paid 180 days after the invoice date: the unpaid share reversed, reclaimed on payment
	           (rule37.py; V1, V2)
	Rule 37A   supplier's GSTR-3B for the invoice's period not furnished by 30 September after the year the credit was
	           availed in: reversed by 30 November, reclaimed when the supplier files (rule37a.py; V3)
	Rule 42/43 common credit against the exempt share of turnover, monthly, trued up after the year (rule42.py; V4)
	17(5)      India Compliance books blocked credit itself; shown next to the filed 4(B)(1) (view.py)
	V5         a "Reversal Of ITC" journal entry booked as "Others" (4(B)(2)) for section 17(5) or Rule 38, in a GSTR-3B
	           period still open: to re-label as 4(B)(1) (relabel.py)

Permanent reversals (section 17(5), Rules 38 / 42 / 43) go to GSTR-3B 4(B)(1), temporary ones (Rules 37 / 37A and the
like) to 4(B)(2), whose total the portal carries to the reclaimable balance (ECRS): Circular 170/02/2022 (reason_of).

Each reversal is booked through Accounts Intelligence as a draft "Reversal Of ITC" journal entry tied to rows of the
reversal register (Accounts Intelligence GST Reversal, book.py); the user submits it, and its submit and cancel move
the rows' status. A reclaim is a "Reclaim of ITC Reversal" journal entry on the same rows.
"""

import re

from frappe.utils import flt

from accounts_intelligence.gst.periods import once, remembered

DOCTYPE = "Accounts Intelligence GST Reversal"
HEADS = ("igst", "cgst", "sgst", "cess")
AREA = "reversal"

RULE_37, RULE_37A, RULE_42, RULE_43 = "Rule 37", "Rule 37A", "Rule 42", "Rule 43"
RULES = (RULE_37, RULE_37A, RULE_42, RULE_43)
RULE_17_5 = "17(5)"
RULE_38 = "Rule 38"
PERMANENT = (RULE_17_5, RULE_38, RULE_42, RULE_43)  # 4(B)(1), never reclaimed (Circular 170/02/2022)

DRAFT, REVERSED, RECLAIM_DUE, RECLAIMED, CANCELLED = "Draft", "Reversed", "Reclaim due", "Reclaimed", "Cancelled"
# A row whose reversal stands (its journal entry draft or submitted, not cancelled): the bill is not due again.
LIVE = (DRAFT, REVERSED, RECLAIM_DUE, RECLAIMED)

# India Compliance's Journal Entry voucher types and Reversal Type (ineligibility_reason) options, the same two on 16.10
# and version-16: "As per rules 42 & 43 of CGST Rules" is its only 4(B)(1) value (its GSTR-3B calls the line "As per
# rules 42 & 43 of CGST Rules and section 17(5)"), so every permanent reversal takes it, the rule or section named in the
# remark; "Others" is 4(B)(2). Reclaims go to 4(A)(5) and 4(D)(1).
REVERSAL_VOUCHER = "Reversal Of ITC"
RECLAIM_VOUCHER = "Reclaim of ITC Reversal"
REASON_RULES = "As per rules 42 & 43 of CGST Rules"
REASON_OTHERS = "Others"
_NAMED = ((RULE_17_5, re.compile(r"17\s*\(\s*5\s*\)")), (RULE_38, re.compile(r"\brules?\s*38\b", re.IGNORECASE)))


def reason_of(rule: str) -> str:
	"""India Compliance's Reversal Type for a reversal under rule: 4(B)(1) for a permanent one (PERMANENT), else
	4(B)(2)."""
	return REASON_RULES if rule in PERMANENT else REASON_OTHERS


def permanent_named(text) -> str | None:
	"""RULE_17_5 or RULE_38 when a journal entry's remark names section 17(5) or Rule 38, else None."""
	for rule, pattern in _NAMED:
		if text and pattern.search(str(text)):
			return rule
	return None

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
	from accounts_intelligence.gst.reversal import relabel, rule37, rule37a, rule42

	return [rule37.issues, rule37a.issues, rule42.issues, relabel.issues]
