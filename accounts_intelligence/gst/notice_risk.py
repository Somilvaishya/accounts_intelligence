"""DRC-01B / DRC-01C notice risk (P2-6), per filed GSTR-3B period:

	N1  rule 88C (DRC-01B): the tax of GSTR-1 as filed (its amendments with it) over the tax of GSTR-3B 3.1(a) + 3.1(b)
	    + 3.1.1(i) as filed; the percentage is of the GSTR-1 tax. GSTR-1A is not downloaded (no India Compliance API):
	    an amendment made through it is not here.
	N2  rule 88D (DRC-01C): ITC availed in GSTR-3B 4(A)(1) + 4(A)(4) + 4(A)(5) as filed over the ITC GSTR-2B makes
	    available for the period's months (imports, ISD, and B2B, notes and e-commerce documents not under reverse charge,
	    credit notes taken away, an amendment as amended less original); the percentage is of the GSTR-2B ITC. 4(A)(2)
	    and 4(A)(3) are left out: imports of services and reverse charge are not GSTR-2B credit (the portal sets 3.1(d)
	    against GSTR-2B apart).
Each is judged against THRESHOLDS (judge): red past both the amount and the percentage, amber within 10% of both, nothing
below. Amounts are the total of the heads. The S3 issue and the GSTR-1 against GSTR-3B statement keep any gap at all;
this is only the notice risk. Nothing here writes.
"""

from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, tieout

HEADS = ("igst", "cgst", "sgst", "cess")
# Rules 88C and 88D intimate a difference above "such amount and such percentage as may be recommended by the Council".
THRESHOLDS = {
	"amount": 25 * 100_000,  # ₹25 lakh
	"percent": 20,  # % of the GSTR-1 tax (88C) / of the GSTR-2B ITC (88D)
	"basis": (
		"Rule 88C (DRC-01B), inserted by Notification 26/2022-Central Tax of 26-12-2022, and Rule 88D (DRC-01C), "
		"inserted by Notification 38/2023-Central Tax of 04-08-2023, intimate a difference above the amount and the "
		"percentage the GST Council recommends: ₹25 lakh and 20% as last recommended (48th meeting, applied by the "
		"portal). Check the latest notification and GSTN advisory."
	),
}
NEAR = 0.9  # amber within 10% of the threshold


def judge(excess: float, base: float) -> str | None:
	""""red" when the excess is past both the amount and the percentage of base, "amber" when it is within 10% of both,
	None otherwise (and when there is no excess). Nothing on the other side (base nil): every rupee is over."""
	excess, base = flt(excess, 2), flt(base, 2)
	if excess <= 0:
		return None
	percent = 100.0 if base <= 0 else excess / base * 100
	amount, limit = THRESHOLDS["amount"], THRESHOLDS["percent"]
	if excess > amount and percent > limit:
		return "red"
	if excess >= amount * NEAR and percent >= limit * NEAR:
		return "amber"
	return None


def _total(heads) -> float:
	return flt(sum(flt((heads or {}).get(h)) for h in HEADS), 2)


def _percent(excess, base) -> float:
	return 100.0 if flt(base) <= 0 else flt(excess / base * 100, 2)


def _gstr2b_itc(gstin: str, period: str) -> dict | None:
	"""ITC GSTR-2B makes available for the return's months (module docstring), per head; None while one is not
	downloaded."""
	import frappe

	from accounts_intelligence.gst import breakup, compare

	months = tieout.months(gstin, period)
	if compare.gstr2b_state(gstin, months)[0]:
		return None
	total = dict.fromkeys(HEADS, 0.0)
	for r in breakup.gstr2b_rows(gstin, months, HEADS):
		for h in HEADS:
			total[h] = flt(total[h] + flt(r[h]), 2)
	for r in frappe.db.sql(
		"""
		select doc_type, sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess
		from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_2b = 1 and return_period_2b in %(months)s
			and itc_availability = 'Yes' and classification in ('IMPG', 'IMPGSEZ', 'ISD', 'ISDA')
		group by doc_type
		""",
		{"gstin": gstin, "months": months},
		as_dict=True,
	):
		sign = -1 if r.doc_type == "ISD Credit Note" else 1
		for h in HEADS:
			total[h] = flt(total[h] + sign * flt(r[h]), 2)
	return total


def _issue(code, gstin, period, tone, excess, base, heads, message, action, reference) -> dict:
	from accounts_intelligence.gst.liability import issue

	return issue(code, gstin, period, message, action, severity=tone, section="earlier", reference_doctype=reference[0],
				 reference_name=reference[1], amounts=heads, excess=excess, base=base,
				 percent=_percent(excess, base), thresholds={k: THRESHOLDS[k] for k in ("amount", "percent")})  # fmt: skip


def issues(gstin: str | None = None) -> list[dict]:
	"""N1 / N2 of every filed GSTR-3B period of the company's GSTINs (or one) near or past the threshold."""
	import frappe

	from accounts_intelligence.gst.liability import add, gstr3b, zero

	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	names = set(frappe.get_all(gstr3b.DOCTYPE, filters={"gstin": ["in", gstins], "return_type": gstr3b.RETURN_TYPE},
							   pluck="name"))  # fmt: skip
	gstr1_filed = gstr3b._gstr1_filed(gstins)
	words = f"₹{THRESHOLDS['amount'] / 100_000:g} lakh and {THRESHOLDS['percent']}%"
	out = []
	for g, period, row, _off in gstr3b.filed_rows(gstins):
		if row["status"] == gstr3b.NOT_WORKED_OUT:
			continue
		reference = gstr3b._reference(names, g, period)
		label = periods.month_label(period)
		tables = row["tables"]
		gstr1_heads = gstr1_filed.get((g, period))
		filed_31 = [tables[t]["filed"] for t in ("3.1a", "3.1b", "3.1.1")]
		if gstr1_heads is not None and all(v is not None for v in filed_31):
			three_b = zero()
			for v in filed_31:
				add(three_b, v)
			heads = {h: flt(flt(gstr1_heads[h]) - flt(three_b[h]), 2) for h in HEADS}
			excess, base = _total(heads), _total(gstr1_heads)
			tone = judge(excess, base)
			if tone:
				out.append(_issue(
					"N1", g, period, tone, excess, base, heads,
					f"GSTR-3B {label} of {g}: GSTR-1 tax {gst.money(base)} is more than GSTR-3B 3.1 + 3.1.1 tax "
					f"{gst.money(_total(three_b))} by {gst.money(excess)} ({_percent(excess, base)}%): "
					+ ("past" if tone == "red" else "near") + f" the Rule 88C threshold ({words}) — DRC-01B notice risk.",
					"Pay the short tax with interest through DRC-03, or explain the difference (supplies reported in "
					"GSTR-1 of another period, amendments) in Part B of DRC-01B within 7 days of the intimation. "
					+ THRESHOLDS["basis"],
					reference,
				))  # fmt: skip
		four = (gstr3b.filed_tables(*_filed_inputs(g, period)) or {}).get("4")
		if four is None:
			continue
		availed = zero()
		for row_3b in ("IMPG", "ISD", "OTH"):
			add(availed, four["4A"][row_3b])
		# the excess is never more than what was availed: below the amber line, GSTR-2B need not be read
		gstr2b = _gstr2b_itc(g, period) if _total(availed) >= THRESHOLDS["amount"] * NEAR else None
		if gstr2b is None:
			continue
		heads = {h: flt(flt(availed[h]) - flt(gstr2b[h]), 2) for h in HEADS}
		excess, base = _total(heads), _total(gstr2b)
		tone = judge(excess, base)
		if tone:
			out.append(_issue(
				"N2", g, period, tone, excess, base, heads,
				f"GSTR-3B {label} of {g}: ITC availed in 4(A)(1), (4) and (5) {gst.money(_total(availed))} is more than "
				f"GSTR-2B {gst.money(base)} by {gst.money(excess)} ({_percent(excess, base)}%): "
				+ ("past" if tone == "red" else "near") + f" the Rule 88D threshold ({words}) — DRC-01C notice risk.",
				"Reverse the excess with interest through DRC-03, or explain it (documents in an earlier GSTR-2B, "
				"reclaims, supplier's GSTR-1 filed late) in Part B of DRC-01C within 7 days of the intimation; the "
				"GSTR-3B 4(A)(5) against GSTR-2B statement (Reconciliations) walks it. " + THRESHOLDS["basis"],
				reference,
			))  # fmt: skip
	return out


def _filed_inputs(gstin: str, period: str) -> tuple:
	"""(the filed return as received, the tables typed by hand) of a period, for gstr3b.filed_tables."""
	import frappe

	from accounts_intelligence.gst.liability import gstr3b

	raw = frappe.db.get_value(tieout.DOCTYPE, tieout.name_of(gstin, period), "filed_json")
	hand = frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(gstin, period), "hand_tables")
	return raw, gstr3b._json(hand)
