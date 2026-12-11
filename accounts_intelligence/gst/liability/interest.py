"""Interest and late fee of a filed GSTR-3B, due against paid (spec round 2, sections 4 and 9).

Interest (CGST Act section 50(1) and its proviso): 18% a year on the tax paid in cash (6.1, net of credit), for
each day from the due date to the filing date (the day it is paid), per head, rounded to the paisa.

Late fee (CGST Act section 47; the same under each State's Act): per day late, CGST and SGST each ₹25, or ₹10
when the return's tax payable under that Act is nil (Notification 76/2018-Central Tax as amended by Notification
19/2021-Central Tax, 1 June 2021); each capped per return at ₹250 when that tax is nil, else by the preceding
financial year's aggregate turnover: up to ₹1.5 crore ₹1,000, ₹1.5 to 5 crore ₹2,500, above ₹5 crore ₹5,000 (the
Act's own cap; Notification 19/2021-Central Tax waives what exceeds the lower caps). No late fee under the IGST
Act or on cess.

Paid: what 6.1 shows paid in cash for interest and late fee; for the late fee, 5.1 when 6.1 cannot be read. A
figure that cannot be worked out is never shown as zero: the state is "cannot compute" and "why" names the
missing input.
"""

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst.liability import HEADS, zero

RATE = 18
FEE_HEADS = ("cgst", "sgst")
PER_DAY, PER_DAY_NIL = 25, 10
CAP_NIL = 250
BANDS = ("Up to 1.5 Cr", "1.5 Cr to 5 Cr", "5 Cr to 10 Cr", "Above 10 Cr")
CAPS = {"Up to 1.5 Cr": 1000, "1.5 Cr to 5 Cr": 2500, "5 Cr to 10 Cr": 5000, "Above 10 Cr": 5000}
# Below this many days the fee (₹25 a day) stays under the lowest turnover cap: the band does not change it.
BAND_FREE_DAYS = min(CAPS.values()) // PER_DAY
OK, SHORT, CANNOT, NA = "ok", "short", "cannot compute", "na"


def band(gstin: str, period: str) -> str | None:
	"""The aggregate turnover band the late fee caps follow: Accounts Intelligence Settings' band, else None."""
	value = frappe.db.get_single_value(gst.SETTINGS, "gst_aato_band")
	return value if value in BANDS else None


def tax_payable(filed: dict) -> dict | None:
	"""Tax payable of the filed return per head: 6.1's tax payable, else 3.1(a) + (b) + (d) tax; None if neither."""
	payment = filed.get("6.1")
	if payment is not None:
		total = zero()
		for kind in ("other", "rcm"):
			for head in HEADS:
				total[head] = flt(total[head] + payment["liability"][kind][head], 2)
		return total
	if any(filed.get(t) is None for t in ("3.1a", "3.1b", "3.1d")):
		return None
	return {head: flt(sum(filed[t][head] for t in ("3.1a", "3.1b", "3.1d")), 2) for head in HEADS}


def _result(due, paid, state, why=None) -> dict:
	return {"due": due, "paid": paid, "state": state, "why": why}


def _judge(due: dict, paid: dict | None, why_paid: str) -> dict:
	if paid is None:
		return _result(due, None, CANNOT, why_paid)
	short = any(flt(due[h]) - flt(paid[h]) >= gst.tolerance() for h in HEADS)
	return _result(due, paid, SHORT if short else OK)


def interest_of(filed: dict, days: int | None) -> dict:
	"""Interest due and paid of a filed return days late (None: the filing date is not known)."""
	payment = filed.get("6.1")
	paid = payment["cash"]["interest"] if payment is not None else None
	if days is None:
		return _result(None, paid, CANNOT, "The filing date of the return is not known.")
	if days <= 0:
		return _result(zero(), paid, NA)
	if payment is None:
		return _result(None, None, CANNOT, "Table 6.1 of the filed return is not available: the tax paid in cash is not known.")
	cash = payment["cash"]["tax"]
	due = {h: flt(flt(cash[h]) * RATE * days / (100 * 365), 2) for h in HEADS}
	return _judge(due, paid, "")


def late_fee_due(days: int, payable: dict | None, turnover_band: str | None) -> tuple[dict | None, str | None]:
	"""(late fee due per head, why it cannot be worked out)."""
	if payable is None:
		return None, "Tables 3.1 and 6.1 of the filed return are not available: whether its tax payable is nil is not known."
	due = zero()
	for head in FEE_HEADS:
		nil = abs(flt(payable[head])) < 0.005
		fee = days * (PER_DAY_NIL if nil else PER_DAY)
		if nil:
			cap = CAP_NIL
		elif turnover_band:
			cap = CAPS[turnover_band]
		elif days <= BAND_FREE_DAYS:
			cap = fee
		else:
			return None, (
				"The aggregate turnover band is not set (Accounts Intelligence Settings): the late fee cap depends on it."
			)
		due[head] = flt(min(fee, cap), 2)
	return due, None


def late_fee_of(gstin: str, period: str, filed: dict, days: int | None) -> dict:
	"""Late fee due and paid of a filed return days late."""
	payment = filed.get("6.1")
	if payment is not None:
		paid, why_paid = payment["cash"]["late_fee"], ""
	elif filed.get("5.1") is not None:
		paid, why_paid = filed["5.1"]["late_fee"], ""
	else:
		paid, why_paid = None, "Tables 5.1 and 6.1 of the filed return are not available: the late fee paid is not known."
	if days is None:
		return _result(None, paid, CANNOT, "The filing date of the return is not known.")
	if days <= 0:
		return _result(zero(), paid, NA)
	due, why = late_fee_due(days, tax_payable(filed), band(gstin, period))
	if due is None:
		return _result(None, paid, CANNOT, why)
	return _judge(due, paid, why_paid)


def dues(gstin: str, period: str, filed: dict | None, due_on, filed_on, day=None) -> tuple:
	"""(interest, late fee, 5.1 books {interest, late_fee} or None) of a filed period; all None without filed
	figures."""
	if filed is None:
		return None, None, None
	days = max(0, (getdate(filed_on) - getdate(due_on)).days) if filed_on else None
	interest = interest_of(filed, days)
	late_fee = late_fee_of(gstin, period, filed, days)
	books_51 = None
	if interest["due"] is not None and late_fee["due"] is not None:
		books_51 = {"interest": interest["due"], "late_fee": late_fee["due"]}
	return interest, late_fee, books_51
