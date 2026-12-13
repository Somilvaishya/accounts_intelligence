"""Law checks (round 6, comparison U5): each a normal issue (titles in codes.py), so it is on the Issues page and, red,
in Needs you; amber ones have their own Needs you line (home.needs_you, LAW_CODES). Nothing here writes or reverses.

L7  Rule 86B (CGST Rules; s.49): in a month whose taxable supplies other than exempt and zero-rated exceed ₹50 lakh,
    the credit ledger may pay at most 99% of the output tax: at least 1% in cash. A filed GSTR-3B is judged from what
    the portal sent: 3.1(a) taxable value; output tax = 6.1 tax payable other than reverse charge; paid in cash = 6.1
    tax paid in cash less the reverse-charge tax (paid only in cash). Exemptions the books cannot know (income tax
    over ₹1 lakh in each of the last two years, refunds over ₹1 lakh, a government body or PSU) are recorded in
    Accounts Intelligence Settings (gst_rule_86b): Exempt — no check; Not exempt — a short month is red; not known —
    amber "check exemption". Exemption (d), cash over 1% of the output tax cumulatively for the financial year up to
    the month, is worked out when every return of the year up to the month is filed and readable here. An open
    return (not filed, up to last month) is worked out from the books' sales invoices (taxable lines, not exempt,
    export or SEZ, not reverse charge): amber, a reminder of the cash to pay, never red. Monthly filers only (a
    quarterly filer's aggregate turnover is up to ₹5 crore).
B1  Section 17(5) watch: a purchase line whose HSN / SAC points to blocked credit, ITC not marked ineligible and the
    bill not "Not claimable": motor vehicles (8703, 8711: blocked unless for further supply, passenger transport or
    driving training), food and beverages (SAC 99633, or 9963 given in four digits; a stay, 99631 / 99632, is not
    blocked), life and health insurance (997131, 997133), health and fitness centres (999723), and construction or
    works contract services (9954) capitalised (a fixed-asset line). Amber: check and mark the line ineligible if
    blocked; never reversed here.
B2  A supplier credit note in IMS still No Action or Pending: accepting it (or its deemed acceptance) takes its tax
    off the ITC; the amount is that exposure. Amber.
L3  interest due more than paid (liability/interest.py) already: red once a later return is filed without it.
"""

import frappe
from frappe.utils import cint, flt, get_last_day

from accounts_intelligence import gst
from accounts_intelligence.gst import compare, periods, red

HEADS = ("igst", "cgst", "sgst", "cess")
THRESHOLD = 5_000_000  # ₹50 lakh of taxable supplies in a month
CASH_SHARE = 0.01
EXEMPT, NOT_EXEMPT, NOT_KNOWN = "Exempt", "Not exempt", "Not known"
LAW_CODES = ("L3", "L7", "B1", "B2")
LABELS = {"L3": "interest unpaid", "L7": "Rule 86B cash payment", "B1": "Section 17(5) blocked credit",
		  "B2": "supplier credit notes pending in IMS"}  # fmt: skip
# (HSN / SAC prefix, what it is, the clause, needs a fixed-asset line)
BLOCKED = (
	("8703", "motor vehicle", "17(5)(a)", False),
	("8711", "motor vehicle", "17(5)(a)", False),
	("99633", "food and beverages", "17(5)(b)(i)", False),
	("997131", "life insurance", "17(5)(b)(i)", False),
	("997133", "health insurance", "17(5)(b)(i)", False),
	("999723", "health club or fitness centre", "17(5)(b)(ii)", False),
	("9954", "construction / works contract of immovable property", "17(5)(c)-(d)", True),
)
FOOD_FOUR = "9963"  # the group given in four digits: food and beverages cannot be told from a stay


def _issue(code, gstin, period, message, action, **kwargs) -> dict:
	from accounts_intelligence.gst.sales import issue

	return issue(code, gstin, period, message, action, **kwargs)


def issues(gstin: str | None = None) -> list[dict]:
	"""L7, B1 and B2 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	return rule_86b(gstins) + blocked_credit(gstins) + credit_notes(gstins)


# ── Rule 86B ────────────────────────────────────────────────────────────────


def exemption() -> str:
	"""The Rule 86B exemption as stored (Accounts Intelligence Settings, gst_rule_86b): read where it is stored, as
	gst.tolerance reads its setting, so a site whose doctype is not migrated yet still reads it; anything else is not
	known."""
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = 'gst_rule_86b'", gst.SETTINGS
	)
	value = (stored[0][0] or "").strip() if stored else ""
	return value if value in (EXEMPT, NOT_EXEMPT) else NOT_KNOWN


def _filed_figures(tables) -> dict | None:
	"""{taxable, output, cash} of a filed return's tables, or None when 3.1(a) or 6.1 cannot be read."""
	if not tables or tables.get("3.1a") is None or tables.get("6.1") is None:
		return None
	payment = tables["6.1"]
	output = flt(sum(flt(payment["liability"]["other"][h]) for h in HEADS), 2)
	rcm = flt(sum(flt(payment["liability"]["rcm"][h]) for h in HEADS), 2)
	cash = flt(sum(flt(payment["cash"]["tax"][h]) for h in HEADS), 2)
	return {"taxable": flt(tables["3.1a"]["taxable"], 2), "output": output, "cash": flt(max(cash - rcm, 0), 2)}


def _books_figures(gstin, period) -> dict:
	"""{taxable, output, cash None} of the month's sales invoices: taxable lines, not exempt, export, SEZ or reverse
	charge."""
	start, end = periods.to_date(period), get_last_day(periods.to_date(period))
	row = frappe.db.sql(
		"""
		select sum(item.taxable_value) as taxable,
			sum(item.igst_amount + item.cgst_amount + item.sgst_amount + ifnull(item.cess_amount, 0)
				+ ifnull(item.cess_non_advol_amount, 0)) as output
		from `tabSales Invoice` si
		join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
		where si.company_gstin = %(gstin)s and si.docstatus = 1 and si.posting_date between %(start)s and %(end)s
			and ifnull(si.is_opening, 'No') != 'Yes' and ifnull(si.is_reverse_charge, 0) = 0
			and ifnull(si.gst_category, '') not in ('Overseas', 'SEZ')
			and ifnull(item.gst_treatment, '') in ('Taxable', '')
		""",
		{"gstin": gstin, "start": start, "end": end},
		as_dict=True,
	)[0]
	return {"taxable": flt(row.taxable, 2), "output": flt(row.output, 2), "cash": None}


def _open_periods(gstin, today=None) -> list[str]:
	"""Monthly return periods from the GSTIN's first period to last month whose GSTR-3B is not filed."""
	last = periods.shift(periods.period_of(today or periods.today()), -1)
	found, month = [], gst.first_period(gstin)
	while periods.key(month) <= periods.key(last):
		if not periods.is_quarterly(gstin, month) and not periods.is_filed(gstin, month):
			found.append(month)
		month = periods.shift(month, 1)
	return found


def _year_cash_share(gstin, period, figures) -> float | None:
	"""Rule 86B(d): cash paid / output tax over the financial year up to the period, when every month of it is filed and
	readable here; else None."""
	cash = output = 0.0
	for month in periods.fy_periods(period):
		if periods.key(month) > periods.key(period):
			break
		found = figures.get(month)
		if found is None:
			return None
		cash, output = cash + found["cash"], output + found["output"]
	return cash / output if output else None


def rule_86b(gstins) -> list[dict]:
	from accounts_intelligence.gst.liability import gstr3b

	state = exemption()
	if state == EXEMPT:
		return []
	out = []
	data = gstr3b._load(gstins)
	names = {r.name for r in data["records"].values()}
	tolerance = gst.tolerance()
	with periods.cached():
		for g in gstins:
			figures = {}
			for period in sorted(periods.filed_periods(g), key=periods.key):
				if not periods.is_valid(period) or periods.is_quarterly(g, period):
					continue
				record = data["records"].get((g, period))
				found = _filed_figures(gstr3b.filed_tables(data["raws"].get((g, period)),
														   gstr3b._json(record.hand_tables) if record else None))  # fmt: skip
				if found:
					figures[period] = found
			start = periods.key(gst.first_period(g))
			for period, found in sorted(figures.items(), key=lambda item: periods.key(item[0])):
				if periods.key(period) < start or found["taxable"] <= THRESHOLD:
					continue
				required = flt(found["output"] * CASH_SHARE, 2)
				if found["cash"] >= required - tolerance:
					continue
				share = _year_cash_share(g, period, figures)
				if share is not None and share > CASH_SHARE:
					continue
				reference = gstr3b._reference(names, g, period)
				out.append(_l7(g, period, found, required, state, True, reference))
			for period in _open_periods(g):
				found = _books_figures(g, period)
				if found["taxable"] > THRESHOLD:
					out.append(_l7(g, period, found, flt(found["output"] * CASH_SHARE, 2), state, False, (None, None)))
	return out


def _l7(gstin, period, found, required, state, filed, reference) -> dict:
	month = periods.month_label(period)
	head = (f"{month}: taxable supplies of {gst.money(found['taxable'])} (other than exempt and zero-rated) exceed ₹50 "
			f"lakh, so at least 1% of the output tax {gst.money(found['output'])} — {gst.money(required)} — is paid in "
			"cash (Rule 86B)")  # fmt: skip
	if filed:
		message = f"{head}; GSTR-3B paid {gst.money(found['cash'])} in cash."
		if state == NOT_EXEMPT:
			severity = "red"
			action = ("Pay the shortfall in cash with the next GSTR-3B (DRC-03 if asked), with interest; the exemption "
					  "is recorded as not applicable (Accounts Intelligence Settings).")  # fmt: skip
		else:
			severity = "amber"
			message += " Check exemption: no exemption is recorded."
			action = ("Check whether an exemption of Rule 86B applies (income tax over ₹1 lakh in each of the last two "
					  "years, a refund over ₹1 lakh last year, a government body or PSU) and record it in Accounts "
					  "Intelligence Settings; if none applies, pay the shortfall in cash.")  # fmt: skip
	else:
		severity = "amber"
		message = f"{head}; GSTR-3B is not filed yet (from the books)."
		if state != NOT_EXEMPT:
			message += " Check exemption: no exemption is recorded."
		action = f"Pay at least {gst.money(required)} of the output tax in cash in this GSTR-3B, unless an exemption applies."
	return _issue("L7", gstin, period, message, action, severity=severity, area="liability",
				  section="earlier" if filed else "current", reference_doctype=reference[0], reference_name=reference[1],
				  document=period, taxable=found["taxable"], output_tax=found["output"], required=required,
				  cash_paid=found["cash"])  # fmt: skip


# ── Section 17(5) watch ─────────────────────────────────────────────────────


def blocked_reason(hsn, fixed_asset) -> tuple[str, str] | None:
	"""(what, clause) of a line whose HSN / SAC points to blocked credit, else None."""
	code = (hsn or "").strip()
	if code == FOOD_FOUR:
		return "food and beverages", "17(5)(b)(i)"
	for prefix, what, clause, needs_asset in BLOCKED:
		if code.startswith(prefix) and (not needs_asset or cint(fixed_asset)):
			return what, clause
	return None


def blocked_credit(gstins) -> list[dict]:
	prefixes = " or ".join(f"item.gst_hsn_code like '{p}%%'" for p, *_rest in BLOCKED)
	lines = frappe.db.sql(
		f"""
		select pi.name, pi.posting_date, pi.bill_no, pi.supplier_name, pi.supplier_gstin, pi.company_gstin,
			pi.ai_itc_status, pi.ai_itc_claimed_in, item.gst_hsn_code, item.is_fixed_asset, item.item_name,
			item.igst_amount as igst, item.cgst_amount as cgst, item.sgst_amount as sgst,
			ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		where pi.company_gstin in %(gstins)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.posting_date >= %(start)s and ifnull(pi.is_opening, 'No') != 'Yes'
			and ifnull(item.is_ineligible_for_itc, 0) = 0 and ifnull(pi.ai_itc_status, '') != %(not_claimable)s
			and ({prefixes} or item.gst_hsn_code = %(food)s)
		order by pi.posting_date, pi.name, item.idx
		""",
		{"gstins": list(gstins), "company": gst.site_company(), "start": periods.to_date(gst.start_period()),
		 "not_claimable": gst.STATUS_NOT_CLAIMABLE, "food": FOOD_FOUR},
		as_dict=True,
	)  # fmt: skip
	bills = {}
	for line in lines:
		reason = blocked_reason(line.gst_hsn_code, line.is_fixed_asset)
		if not reason:
			continue
		bill = bills.setdefault(line.name, {"line": line, "reasons": {}, "amounts": dict.fromkeys(HEADS, 0.0)})
		bill["reasons"].setdefault(reason, []).append(line.gst_hsn_code)
		for h in HEADS:
			bill["amounts"][h] += flt(line[h])
	out = []
	for name, bill in bills.items():
		line, amounts = bill["line"], {h: flt(v, 2) for h, v in bill["amounts"].items()}
		what = "; ".join(f"HSN {', '.join(sorted(set(codes)))} ({w}, section {c})" for (w, c), codes in bill["reasons"].items())
		period = line.ai_itc_claimed_in if line.ai_itc_status == gst.STATUS_CLAIMED else periods.period_of(line.posting_date)
		out.append(_issue(
			"B1", line.company_gstin, period,
			f"{line.bill_no or name} of {line.supplier_name or line.supplier_gstin or 'the supplier'}: {what} — ITC "
			f"{gst.money(sum(amounts.values()))} may be blocked under section 17(5).",
			"Check the use: if the credit is blocked, mark the line ineligible for ITC on the bill (India Compliance "
			"then reverses it in 4(B)(1)); if an exception applies (for example a vehicle for further supply or passenger "
			"transport), explain it here.",
			severity="amber", area="itc", reference_doctype="Purchase Invoice", reference_name=name,
			document=line.bill_no or name, amounts=amounts,
		))  # fmt: skip
	return out


# ── supplier credit notes pending in IMS ────────────────────────────────────


def credit_notes(gstins) -> list[dict]:
	start = periods.key(gst.start_period())
	out = []
	for d in frappe.get_all(compare.INWARD,
							filters={"company_gstin": ["in", list(gstins)], "is_downloaded_from_ims": 1,
									 "doc_type": ["in", list(red.CREDIT_NOTES)], "ims_action": ["in", ["No Action", "Pending"]]},
							fields=["name", "company_gstin", "supplier_gstin", "supplier_name", "bill_no", "bill_date",
									"doc_type", "ims_action", "is_downloaded_from_2b", "return_period_2b",
									"sup_return_period", *HEADS],
							order_by="bill_date, name"):  # fmt: skip
		period = compare.portal_period(d)
		if periods.is_valid(period) and periods.key(period) < start:
			continue
		amounts = {h: flt(d.get(h), 2) for h in HEADS}  # India Compliance keeps a credit note positive: the ITC it takes
		total = sum(amounts.values())
		out.append(_issue(
			"B2", d.company_gstin, period,
			f"Credit note {d.bill_no} of {d.supplier_name or d.supplier_gstin} ({d.supplier_gstin}) is {d.ims_action} in "
			f"IMS: accepting it, or its deemed acceptance, reduces ITC by {gst.money(total)}.",
			"Decide it in IMS: accept it and reduce the claim (or reverse the ITC), or keep it pending for a reason; reject "
			"it only if the credit note is wrong. The autopilot never decides a credit note.",
			severity="amber", area="itc", reference_doctype=compare.INWARD, reference_name=d.name, document=d.bill_no,
			amounts=amounts, ims_action=d.ims_action,
		))  # fmt: skip
	return out


# ── Needs you ───────────────────────────────────────────────────────────────


def need(found, gstin=None) -> dict | None:
	"""Needs you's line of the amber law checks (red ones are red issues): {title, detail, count, amount, link}."""
	amber = [i for i in found if i["code"] in LAW_CODES and i["severity"] == "amber" and not i["explained"]]
	if not amber:
		return None
	by_code = {}
	for i in amber:
		by_code[i["code"]] = by_code.get(i["code"], 0) + 1
	params = {"gstin": gstin} if gstin else {}
	if len(by_code) == 1:
		params["code"] = next(iter(by_code))
	return {
		"title": f"{len(amber)} law check{'s' if len(amber) != 1 else ''} to look at",
		"detail": "; ".join(f"{LABELS[c]} ({n})" for c, n in sorted(by_code.items())) + ".",
		"count": len(amber),
		"amount": flt(sum(flt(i["amounts"].get(h)) for i in amber if i["code"] != "L7" for h in HEADS), 2) or None,
		"link": {"page": "issues", "params": params},
	}
