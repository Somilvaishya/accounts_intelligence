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
missing input. L3 / L4: interest / late fee due more than paid by the tolerance on a head. Interest is set against
what this return and the GSTIN's later returns paid, oldest interest due first (settlement: the portal puts the
interest of a late return in the next one's 5.1); a return with interest left and no return filed after it yet is
amber (it is paid with the next one), and one whose later return's 6.1 is not here cannot be judged.

The turnover band: Accounts Intelligence Settings' band; else India Compliance's Turnover Records of the preceding
financial year when they cover the state of every company GSTIN (summed); else none, and a late fee whose cap
depends on it (non-nil, more than 40 days late) is not worked out: D11 (missing.py).

A GSTR-1 filed late owes its own late fee (Notification 20/2021-Central Tax: the same per-day amounts and caps,
nil meaning no outward supplies), levied with the next GSTR-3B: shown with the period's late fee as a note
("gstr1"), never judged here (S4 lists the late GSTR-1).
"""

import frappe
from frappe.utils import add_years, flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.liability import HEADS, issue, zero

RATE = 18
FEE_HEADS = ("cgst", "sgst")
PER_DAY, PER_DAY_NIL = 25, 10
CAP_NIL = 250
BANDS = ("Up to 1.5 Cr", "1.5 Cr to 5 Cr", "5 Cr to 10 Cr", "Above 10 Cr")
CAPS = {"Up to 1.5 Cr": 1000, "1.5 Cr to 5 Cr": 2500, "5 Cr to 10 Cr": 5000, "Above 10 Cr": 5000}
# Below this many days the fee (₹25 a day) stays under the lowest turnover cap: the band does not change it.
BAND_FREE_DAYS = min(CAPS.values()) // PER_DAY
OK, SHORT, CANNOT, NA = "ok", "short", "cannot compute", "na"
NO_BAND = "The aggregate turnover band is not set (Accounts Intelligence Settings): the late fee cap depends on it."
CRORE = 10_000_000
# round 3, R10: a quarterly filer (QRMP) pays months 1 and 2 by PMT-06 deposits by the 25th of the next month; the app
# does not see them. Tax deposited before the return's due date and debited at filing owes no interest (rule 88B(1)),
# so the interest on the whole cash tax from the due date is the most the late return can cost.
QRMP_NOTE = (
	"A quarterly filer's monthly deposits (PMT-06) by the 25th are not known here: this is the most the late return can "
	"cost in interest; what was deposited before the due date owes none."
)


def band_of(turnover: float) -> str:
	if turnover <= 1.5 * CRORE:
		return BANDS[0]
	if turnover <= 5 * CRORE:
		return BANDS[1]
	return BANDS[2] if turnover <= 10 * CRORE else BANDS[3]


def _turnover_band(period: str) -> str | None:
	"""The band of India Compliance's Turnover Records for the financial year before period's, when they cover the
	state of every GSTIN of the company."""
	if not frappe.db.exists("DocType", "Turnover Record"):
		return None
	from india_compliance.gst_india.utils import get_state

	company = gst.site_company()
	year = periods.fy_periods(period)[0]
	start = add_years(periods.to_date(year), -1)
	end = add_years(start, 1)
	records = frappe.get_all(
		"Turnover Record",
		filters={"company": company, "from_date": ["<", end], "to_date": [">=", start]},
		fields=["gst_state", "amount"],
	)
	states = {get_state(g[:2]) for g in gst.company_gstins(company)}
	if not records or not states <= {r.gst_state for r in records}:
		return None
	return band_of(sum(flt(r.amount) for r in records))


def band(gstin: str, period: str) -> str | None:
	"""The aggregate turnover band the late fee caps of period follow (settings, else Turnover Records), or None."""
	value = frappe.db.get_single_value(gst.SETTINGS, "gst_aato_band")
	if value in BANDS:
		return value
	cache = periods._cache()
	key = ("turnover_band", periods.fy_periods(period)[0])
	if cache is not None and key in cache:
		return cache[key]
	found = _turnover_band(period)
	if cache is not None:
		cache[key] = found
	return found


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


def fee(days: int, nil: dict | None, turnover_band: str | None) -> tuple[dict | None, str | None]:
	"""(late fee due per head for a return days late, why it cannot be worked out). nil: {cgst, sgst} whether the
	return is nil under each Act (None: not known)."""
	if nil is None:
		return None, "Tables 3.1 and 6.1 of the filed return are not available: whether its tax payable is nil is not known."
	due = zero()
	for head in FEE_HEADS:
		amount = days * (PER_DAY_NIL if nil[head] else PER_DAY)
		if nil[head]:
			cap = CAP_NIL
		elif turnover_band:
			cap = CAPS[turnover_band]
		elif days <= BAND_FREE_DAYS:
			cap = amount
		else:
			return None, NO_BAND
		due[head] = flt(min(amount, cap), 2)
	return due, None


def late_fee_due(days: int, payable: dict | None, turnover_band: str | None) -> tuple[dict | None, str | None]:
	"""(GSTR-3B late fee due per head, why it cannot be worked out): nil under an Act when its tax payable is nil."""
	nil = None if payable is None else {h: abs(flt(payable[h])) < 0.005 for h in FEE_HEADS}
	return fee(days, nil, turnover_band)


def needs_band(gstin: str, period: str, filed: dict | None, days: int | None) -> bool:
	"""The late fee of the filed return cannot be worked out only because the turnover band is not known (D11)."""
	if not filed or not days or days <= BAND_FREE_DAYS:
		return False
	return late_fee_due(days, tax_payable(filed), band(gstin, period))[1] == NO_BAND


def gstr1_late_fee(gstin: str, period: str, filed: dict | None = None) -> dict | None:
	"""The late fee of the period's GSTR-1 when it was filed after its due date (a note: levied with the next
	GSTR-3B), or None. Nil (no outward supplies) by the GSTR-1 record's totals, else by the period's GSTR-3B 3.1
	outward lines (a, b, c, e) as filed."""
	from accounts_intelligence.gst.liability.gstr3b import DOCTYPE, _json
	from accounts_intelligence.gst.sales import filed_gstr1, gstr1

	filed_on = filed_gstr1(gstin).get(period)
	if not filed_on:
		return None
	due_on = gstr1.due_date(gstin, period)
	days = (getdate(filed_on) - due_on).days
	if days <= 0:
		return None
	record = frappe.db.get_value(DOCTYPE, gstr1.name_of(gstin, period), ["filed", "books"], as_dict=True)
	totals = (_json(record.filed) or _json(record.books)) if record else None
	nil = None
	outward = ("3.1a", "3.1b", "3.1c", "3.1e")
	if totals:
		empty = all(abs(flt(totals.get(k))) < 0.005 for k in ("taxable", *HEADS))
		nil = dict.fromkeys(FEE_HEADS, empty)
	elif filed and all(filed.get(t) is not None for t in outward):
		empty = all(abs(flt(v)) < 0.005 for t in outward for v in filed[t].values())
		nil = dict.fromkeys(FEE_HEADS, empty)
	due, why = fee(days, nil, band(gstin, period))
	if due is None:
		note = f"GSTR-1 {period} was filed {days} days late; its late fee cannot be worked out: {why}"
	else:
		note = (
			f"GSTR-1 {period} was filed {days} days late: late fee CGST {gst.money(due['cgst'])}, SGST {gst.money(due['sgst'])}, "
			"levied with the next GSTR-3B."
		)
	return {"source": "GSTR-1", "period": period, "filing_date": str(filed_on), "due_date": str(due_on),
			"days_late": days, "due": due, "why": why, "note": note}  # fmt: skip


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


def _filed_returns(gstin: str) -> list[tuple[str, dict | None, dict | None]]:
	"""[(period, interest due, interest paid in cash)] of every filed GSTR-3B of the GSTIN from the start period, oldest
	first; due None when it cannot be worked out, paid None when the return's 6.1 is not here."""
	from accounts_intelligence.gst import due as due_dates
	from accounts_intelligence.gst import tieout
	from accounts_intelligence.gst.liability import RETURN_TYPE, gstr3b

	start = periods.key(gst.start_period())
	filed = sorted(
		(
			p
			for p in periods.filed_periods(gstin)
			if periods.is_valid(p) and periods.key(p) >= start and periods.return_period(gstin, p) == p
		),
		key=periods.key,
	)
	if not filed:
		return []
	raws = {
		r.period: r.filed_json
		for r in frappe.get_all(
			tieout.DOCTYPE, filters={"gstin": gstin, "period": ["in", filed]}, fields=["period", "filed_json"]
		)
	}
	hands = {
		r.period: r.hand_tables
		for r in frappe.get_all(
			gstr3b.DOCTYPE,
			filters={"gstin": gstin, "return_type": RETURN_TYPE, "period": ["in", filed]},
			fields=["period", "hand_tables"],
		)
	}
	out = []
	for period in filed:
		tables = gstr3b.filed_tables(raws.get(period), gstr3b._json(hands.get(period)))
		if tables is None:
			out.append((period, None, None))
			continue
		filed_on = periods.filing_date(gstin, period)
		days = max(0, (getdate(filed_on) - due_dates.gstr3b(gstin, period)).days) if filed_on else None
		value = interest_of(tables, days)
		out.append((period, value["due"], value["paid"]))
	return out


def settlement(gstin: str) -> dict:
	"""Interest paid set against interest due across the GSTIN's filed GSTR-3Bs (round 3, R2): the portal puts the
	interest of a return filed late in the next return's 5.1, so what a return pays in 6.1 goes to the oldest interest
	still due, its own included, per head (an Act's interest is paid under that Act); nothing goes to a later return's
	interest, and what is left over is for something else (interest on a reversal, of a period before the start).
	{period: {"left", "settled", "settled_in", "unknown_in", "later_filed"}} of each return with interest due."""
	cache = periods._cache()
	key = ("interest_settlement", gstin)
	if cache is not None and key in cache:
		return cache[key]
	tolerance = gst.tolerance()
	queue, out = [], {}
	for period, due, paid in _filed_returns(gstin):
		for entry in queue:
			entry["later_filed"] = True
		if due is not None and any(flt(due[h]) for h in HEADS):
			entry = {"left": dict(due), "settled": zero(), "settled_in": [], "unknown_in": None, "later_filed": False}
			queue.append(entry)
			out[period] = entry
		if paid is None:
			for entry in queue:
				if entry["unknown_in"] is None and any(flt(entry["left"][h]) >= tolerance for h in HEADS):
					entry["unknown_in"] = period
			continue
		for head in HEADS:
			amount = flt(paid[head], 2)
			for entry in queue:
				if amount <= 0:
					break
				take = flt(min(flt(entry["left"][head]), amount), 2)
				if take <= 0:
					continue
				entry["left"][head] = flt(entry["left"][head] - take, 2)
				entry["settled"][head] = flt(entry["settled"][head] + take, 2)
				amount = flt(amount - take, 2)
				if period not in entry["settled_in"]:
					entry["settled_in"].append(period)
	if cache is not None:
		cache[key] = out
	return out


def _settle(gstin: str, period: str, value: dict) -> dict:
	"""The interest of a filed return judged against what was paid for it in it and in the returns after it."""
	entry = settlement(gstin).get(period)
	settled = dict(entry["settled"]) if entry else zero()
	value.update(
		settled=settled,
		settled_in=list(entry["settled_in"]) if entry else [],
		later_filed=bool(entry and entry["later_filed"]),
	)
	if not any(flt(value["due"][h]) - flt(settled[h]) >= gst.tolerance() for h in HEADS):
		value.update(state=OK, why=None)
	elif entry and entry["unknown_in"]:
		value.update(
			state=CANNOT,
			why=f"Interest paid in GSTR-3B {entry['unknown_in']} is not known (its 6.1 is not here): the interest of "
			"this return may have been paid there.",
		)
	else:
		value.update(state=SHORT, why=None)
	return value


def dues(gstin: str, period: str, filed: dict | None, due_on, filed_on, day=None) -> tuple:
	"""(interest, late fee, 5.1 books {interest, late_fee} or None) of a filed period; all None without filed
	figures."""
	if filed is None:
		return None, None, None
	days = max(0, (getdate(filed_on) - getdate(due_on)).days) if filed_on else None
	interest = interest_of(filed, days)
	if interest["state"] in (OK, SHORT):
		interest = _settle(gstin, period, interest)
	if days and periods.is_quarterly(gstin, period):
		interest["note"] = QRMP_NOTE
	late_fee = late_fee_of(gstin, period, filed, days)
	gstr1 = gstr1_late_fee(gstin, period, filed)
	if gstr1:
		late_fee["gstr1"] = gstr1
		late_fee["why"] = late_fee["why"] or gstr1["note"]
	books_51 = None
	if interest["due"] is not None and late_fee["due"] is not None:
		books_51 = {"interest": interest["due"], "late_fee": late_fee["due"]}
	return interest, late_fee, books_51


LABELS = {"L3": "Interest (section 50)", "L4": "Late fee (section 47)"}


def issues_of(gstin: str, period: str, row: dict, reference: tuple[str, str]) -> list[dict]:
	"""L3 / L4 of a filed period's row: interest / late fee due more than paid."""
	out = []
	for code, key in (("L3", "interest"), ("L4", "late_fee")):
		value = row.get(key)
		if not value or value["state"] != SHORT:
			continue
		# interest: what this return and the ones after it paid against it (settlement); late fee: its own 6.1 / 5.1
		paid = value.get("settled") or value["paid"]
		short = {h: flt(max(flt(value["due"][h]) - flt(paid[h]), 0), 2) for h in HEADS}
		total = sum(short.values())
		severity, action = "red", (
			"Pay the difference with the next GSTR-3B (5.1 / 6.1), or explain it (for example, a due date "
			"extended by notification: set it on the period)."
		)
		if code == "L3":
			where = f" (in GSTR-3B {', '.join(value['settled_in'])})" if value.get("settled_in") else ""
			paid_text = f"paid against it {gst.money(sum(paid.values()))}{where}"
			if value.get("note"):
				severity = "amber"  # R10: a quarterly filer's interest is the most it can be, not known short
			if not value.get("later_filed"):
				# the portal puts the interest of a late return in the next return's 5.1: none is filed yet
				severity = "amber"
				action = (
					"No GSTR-3B is filed after this one yet: pay it with the next GSTR-3B (the portal puts it in 5.1), "
					"or explain it (for example, a due date extended by notification: set it on the period)."
				)
		else:
			paid_text = f"paid {gst.money(sum(paid.values()))}"
		out.append(
			issue(
				code, gstin, period,
				f"GSTR-3B {period} of {gstin} was filed {row['days_late']} days late: {LABELS[code].lower()} due "
				f"{gst.money(sum(value['due'].values()))}, {paid_text} (short {gst.money(total)})."
				+ (f" {value['note']}" if code == "L3" and value.get("note") else ""),
				action, severity=severity, section="earlier", reference_doctype=reference[0],
				reference_name=reference[1], amounts=short, due=value["due"], paid=paid,
			)
		)  # fmt: skip
	return out
