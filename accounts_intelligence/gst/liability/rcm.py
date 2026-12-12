"""Reverse-charge credit never ahead of reverse-charge tax paid (spec round 2, section 4: L2).

Credit of tax paid under reverse charge can be taken only once that tax is paid (CGST Act section 16(2)(c) and
section 31(3)(f) / rule 36(1)(c): the tax-paid challan, here the GSTR-3B that pays it in cash). Two checks:
	filed   per GSTIN, from the start period: the reverse-charge credit filed in 4A(2) (import of services, its IGST
	        paid under reverse charge) and 4A(3) of every return so far must not be more than the reverse-charge tax
	        filed in 3.1(d) of those returns (per head, tolerance). The first
	        return where it is, is L2 with both sums. The running sums stop at the first return that is not filed or
	        whose 3.1(d) or Table 4 cannot be read: nothing after it can be judged (D3 says why).
	books   a reverse-charge bill claimed in the register in a period before the one its tax is paid in (the
	        period of its posting date): the register refuses it, so only opening data can have it; guarded anyway.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods
from accounts_intelligence.gst.liability import HEADS, add, gstr3b, issue, zero


def _text(heads: dict) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	return ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(heads[h]))}" for h in HEADS)


def _filed(gstin: str, data: dict, names: set) -> list[dict]:
	credit, paid = zero(), zero()
	start = None
	for period in gstr3b.return_periods(gstin):
		if not periods.is_filed(gstin, period):
			break
		record = data["records"].get((gstin, period))
		filed = gstr3b.filed_tables(data["raws"].get((gstin, period)), gstr3b._json(record.hand_tables) if record else None)
		if filed is None or filed.get("4") is None or filed.get("3.1d") is None:
			break
		start = start or period
		add(credit, filed["4"]["4A"]["IMPS"])
		add(credit, filed["4"]["4A"]["ISRC"])
		add(paid, filed["3.1d"])
		over = {h: flt(credit[h] - paid[h], 2) for h in HEADS}
		if any(over[h] >= gst.tolerance() for h in HEADS):
			reference = gstr3b._reference(names, gstin, period)
			return [
				issue(
					"L2", gstin, period,
					f"GSTR-3B {period} of {gstin}: reverse-charge credit filed in 4A(2) and 4A(3) from {start} to {period} "
					f"({_text(credit)}) is more than the reverse-charge tax filed in 3.1(d) ({_text(paid)}).",
					"Credit under reverse charge can be taken only after its tax is paid: reverse the excess in the "
					"next GSTR-3B (4B(2)) with interest, or pay the tax.",
					section="earlier", reference_doctype=reference[0], reference_name=reference[1],
					amounts={h: max(over[h], 0) for h in HEADS}, credit=credit, paid=paid,
				)
			]  # fmt: skip
	return []


def _books(gstins: list[str]) -> list[dict]:
	found = frappe.get_all(
		"Purchase Invoice",
		filters={
			"company_gstin": ["in", gstins],
			"ai_itc_status": gst.STATUS_CLAIMED,
			"is_reverse_charge": 1,
			"docstatus": 1,
		},
		fields=["name", "company_gstin", "posting_date", "ai_itc_claimed_in"],
	)
	early = []
	for bill in found:
		claimed = bill.ai_itc_claimed_in
		if not periods.is_valid(claimed):
			continue
		paid_in = periods.return_period(bill.company_gstin, periods.period_of(bill.posting_date))
		if periods.key(paid_in) > periods.key(periods.return_period(bill.company_gstin, claimed)):
			early.append((bill, paid_in))
	rows = bills.load("Purchase Invoice", [b.name for b, _p in early])
	out = []
	for bill, paid_in in early:
		row = rows[bill.name]
		filed = periods.is_filed(bill.company_gstin, bill.ai_itc_claimed_in)
		out.append(
			issue(
				"L2", bill.company_gstin, bill.ai_itc_claimed_in,
				f"Reverse-charge bill {bill.name} is claimed in {bill.ai_itc_claimed_in}, before its tax is paid in "
				f"GSTR-3B {paid_in} (3.1(d) of its posting period).",
				f"Unclaim it and claim it in {paid_in} or later" + (", reversing it in the next GSTR-3B." if filed else "."),
				section="earlier" if filed else "current", reference_doctype="Purchase Invoice",
				reference_name=bill.name, bill=bill.name, bill_doctype="Purchase Invoice", document=row.get("bill_no"),
				amounts=row.itc,
			)
		)  # fmt: skip
	return out


def issues(gstin: str | None = None) -> list[dict]:
	"""L2 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return []
	names = set(
		frappe.get_all(gstr3b.DOCTYPE, filters={"gstin": ["in", gstins], "return_type": gstr3b.RETURN_TYPE}, pluck="name")
	)
	out = []
	with periods.cached():
		data = gstr3b._load(gstins)
		for g in gstins:
			out += _filed(g, data, names)
		out += _books(gstins)
	return out
