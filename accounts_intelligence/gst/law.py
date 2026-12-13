"""Law checks (round 6, comparison U5): each a normal issue (titles in codes.py), so it is on the Issues page and, red,
in Needs you; amber ones have their own Needs you line (home.needs_you, LAW_CODES). Nothing here writes or reverses.

L7  Rule 86B (CGST Rules; s.49): in a month whose taxable supplies other than exempt and zero-rated exceed ₹50 lakh,
    the credit ledger may pay at most 99% of the output tax: at least 1% in cash. A filed GSTR-3B is judged from what
    the portal sent: 3.1(a) taxable value; output tax = 6.1 tax payable other than reverse charge; paid in cash = 6.1
    tax paid in cash less the reverse-charge tax (paid only in cash). Exemptions the books cannot know (income tax
    over ₹1 lakh in each of the last two years, a refund over ₹1 lakh last year, a government body or PSU) are recorded in
    Accounts Intelligence Settings: gst_rule_86b for the company, and gst_rule_86b_gstins per GSTIN (a refund is a
    registration's own; a GSTIN listed there takes its row): Exempt — no check; Not exempt — a short month is red;
    not known — amber "check exemption". Exemption (d), cash over 1% of the output tax cumulatively for the financial
    year up to the month, is worked out when every return of the year up to the month is filed and readable here;
    while it cannot be, a short month stays amber whatever the setting, and says which months are missing. An open
    return (not filed, up to last month) is worked out from the books' sales invoices (taxable lines, not exempt,
    export or SEZ, not reverse charge): amber, a reminder of the cash to pay, never red. Monthly filers only (a
    quarterly filer's aggregate turnover is up to ₹5 crore).
B1  Section 17(5) watch: a purchase line whose HSN / SAC points to blocked credit, ITC not marked ineligible and the
    bill not "Not claimable", by India Compliance's GST HSN Code list: motor vehicles (8703, 8711, 17(5)(a): a stock
    item, bought for resale, is the further-supply exception and is left out; passenger transport and driving
    training are for the accountant to check), food and beverages (99633x; a stay, 99631x / 99632x, is not blocked;
    9963 given in four digits cannot be told apart: a check to give the line its six-digit SAC), life insurance
    (997132), accident and health insurance (997133), motor vehicle insurance (997134, 17(5)(ab)), health and
    fitness centres (999723), and construction or works contract services (9954) capitalised (a fixed-asset line).
    997131 is pension services (not blocked). Motor vehicle servicing, repair and maintenance (17(5)(ab), in so far as
    it relates to a vehicle whose credit is blocked): the list's one SAC for it, 998714 (maintenance and repair of
    transport machinery and equipment). Club membership has no SAC of its own in the list (999652 is sports facility
    operation; 9995 / 999599 membership organisations include trade and professional bodies, not blocked): watched by
    the supplier only. Where the HSN / SAC cannot say, the supplier does (SUPPLIER_WORDS): a bill line with no HSN /
    SAC, and a GSTR-2B / IMS invoice or debit note no bill is linked to (not booked yet), are watched when the supplier
    points to blocked credit — by the HSN / SAC of its other bills (as above), or by a word of its name (automobiles,
    Toyota, restaurant, gym, insurance ...). A stock item is bought for resale and left out, and a supplier the company
    buys stock from is not judged by its name ("Foods" there is the trade). Amber: check and mark the line ineligible
    if blocked; never reversed here.
B2  A supplier credit note in IMS still No Action or Pending whose GSTR-2B / GSTR-3B period is open: accepting it (or
    its deemed acceptance) takes its tax off the ITC; the amount is that exposure. One in a GSTR-2B whose GSTR-3B is
    filed was deemed accepted with it: nothing is left to decide. One in IMS only (kept out of GSTR-2B) counts in
    the first period from its own whose GSTR-3B is not filed. Amber.
L3  interest due more than paid (liability/interest.py) already: red once a later return is filed without it.
"""

import re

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
GSTIN_DOCTYPE, GSTIN_FIELD = "Accounts Intelligence GST Rule 86B", "gst_rule_86b_gstins"
# (HSN / SAC prefix, what it is, the clause, needs a fixed-asset line), by India Compliance's GST HSN Code list
BLOCKED = (
	("8703", "motor vehicle", "17(5)(a)", False),
	("8711", "motor vehicle", "17(5)(a)", False),
	("99633", "food and beverages", "17(5)(b)(i)", False),
	("997132", "life insurance", "17(5)(b)(i)", False),
	("997133", "accident and health insurance", "17(5)(b)(i)", False),
	("997134", "motor vehicle insurance", "17(5)(ab)", False),
	("999723", "health club or fitness centre", "17(5)(b)(ii)", False),
	("998714", "servicing / repair of transport equipment, motor vehicles included", "17(5)(ab)", False),
	("9954", "construction / works contract of immovable property", "17(5)(c)-(d)", True),
)
VEHICLES = ("8703", "8711")  # a stock item (bought for resale) is 17(5)(a)'s further-supply exception
FOOD_FOUR = "9963"  # the group given in four digits: food and beverages cannot be told from a stay
FOOD_CHECK = ("accommodation, food and beverage services given in four digits: check whether it is food and beverages "
			  "(blocked) or a stay (not blocked)", "17(5)(b)(i)")  # fmt: skip
# Words of a supplier's name that point to blocked credit, read where the HSN / SAC cannot say (a bill line with none, a
# GSTR-2B / IMS document not booked yet): (what, clause, words). Whole words or phrases, any case, the name's
# punctuation read as spaces: "car" is not "Carbon", "gym" not "Gymkhana", "mg motor" is "MG Motor India". Each word
# once, in lower case.
SUPPLIER_WORDS = (
	("motor vehicle, its servicing, repair or insurance", "17(5)(a) / (ab)", (
		"automobile", "automobiles", "automotive", "motors", "tata motors", "mg motor", "car", "cars", "toyota",
		"maruti", "suzuki", "hyundai", "honda", "mahindra", "kia", "skoda", "volkswagen", "renault", "nissan",
	)),
	("food and beverages or outdoor catering", "17(5)(b)(i)", (
		"restaurant", "restaurants", "caterer", "caterers", "catering", "food", "foods", "sweets", "cafe", "dhaba",
	)),
	("club, health or fitness centre membership", "17(5)(b)(ii)", ("club", "gym", "fitness")),
	("life, health or motor vehicle insurance", "17(5)(b)(i) / (ab)", ("insurance",)),
)  # fmt: skip
NOTES = {
	"motor vehicle": "blocked unless the vehicle is for further supply of vehicles, transport of passengers or "
	"imparting driving training",
	"motor vehicle insurance": "blocked in so far as it relates to a motor vehicle whose credit is blocked",
	"servicing / repair of transport equipment, motor vehicles included": "blocked in so far as it relates to a motor "
	"vehicle whose credit is blocked",
	SUPPLIER_WORDS[0][0]: "blocked unless the vehicle is for further supply of vehicles, transport of passengers or "
	"imparting driving training; its servicing, repair and insurance in so far as they relate to a motor vehicle whose "
	"credit is blocked",
	SUPPLIER_WORDS[3][0]: "blocked for life and health insurance, and for a motor vehicle's in so far as it relates to "
	"one whose credit is blocked",
}
PORTAL_DOC_TYPES = ("Invoice", "Debit Note")  # what adds ITC (a credit note takes it away: B2)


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


def _stored(value) -> str:
	value = (value or "").strip()
	return value if value in (EXEMPT, NOT_EXEMPT) else NOT_KNOWN


def _gstin_exemptions() -> dict[str, str]:
	"""{GSTIN: exemption} of the rows of gst_rule_86b_gstins (none on a site not migrated for them)."""
	if not frappe.db.table_exists(GSTIN_DOCTYPE):
		return {}
	found = {}
	for gstin, value in frappe.db.sql(
		f"select gstin, exemption from `tab{GSTIN_DOCTYPE}` where parent = %s and parentfield = %s order by idx",
		(gst.SETTINGS, GSTIN_FIELD),
	):  # fmt: skip
		found.setdefault((gstin or "").strip().upper(), _stored(value))
	return found


def exemption(gstin: str | None = None, rows: dict | None = None) -> str:
	"""The Rule 86B exemption as stored (Accounts Intelligence Settings): the GSTIN's row of gst_rule_86b_gstins when it
	has one (a refund over ₹1 lakh last year is a registration's own), else the company's gst_rule_86b. Read where it is
	stored, as gst.tolerance reads its setting, so a site whose doctype is not migrated yet still reads it; anything
	else is not known."""
	if gstin:
		rows = _gstin_exemptions() if rows is None else rows
		if gstin.strip().upper() in rows:
			return rows[gstin.strip().upper()]
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = 'gst_rule_86b'", gst.SETTINGS
	)
	return _stored(stored[0][0] if stored else "")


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


def _year_cash_share(gstin, period, figures) -> tuple[float | None, list[str]]:
	"""Rule 86B(d): (cash paid / output tax over the financial year up to the period, the months of it not filed or not
	readable here); the share is None while a month is missing."""
	cash = output = 0.0
	missing = []
	for month in periods.fy_periods(period):
		if periods.key(month) > periods.key(period):
			break
		found = figures.get(month)
		if found is None:
			missing.append(month)
			continue
		cash, output = cash + found["cash"], output + found["output"]
	if missing or not output:
		return None, missing
	return cash / output, []


def rule_86b(gstins) -> list[dict]:
	from accounts_intelligence.gst.liability import gstr3b

	rows = _gstin_exemptions()
	states = {g: exemption(g, rows) for g in gstins}
	gstins = [g for g in gstins if states[g] != EXEMPT]
	if not gstins:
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
				share, missing = _year_cash_share(g, period, figures)
				if share is not None and share > CASH_SHARE:
					continue
				reference = gstr3b._reference(names, g, period)
				out.append(_l7(g, period, found, required, states[g], True, reference, missing))
			for period in _open_periods(g):
				found = _books_figures(g, period)
				if found["taxable"] > THRESHOLD:
					out.append(_l7(g, period, found, flt(found["output"] * CASH_SHARE, 2), states[g], False, (None, None)))
	return out


def _months(found) -> str:
	"""Apr 2026, May 2026 and Jun 2026."""
	labels = [periods.month_label(p) for p in found]
	if len(labels) < 2:
		return "".join(labels)
	return f"{', '.join(labels[:-1])} and {labels[-1]}"


def _l7(gstin, period, found, required, state, filed, reference, missing=()) -> dict:
	month = periods.month_label(period)
	head = (f"{month}: taxable supplies of {gst.money(found['taxable'])} (other than exempt and zero-rated) exceed ₹50 "
			f"lakh, so at least 1% of the output tax {gst.money(found['output'])} — {gst.money(required)} — is paid in "
			"cash (Rule 86B)")  # fmt: skip
	if filed:
		message = f"{head}; GSTR-3B paid {gst.money(found['cash'])} in cash."
		cumulative = (f"Rule 86B(d), cash over 1% of the output tax paid cumulatively in the financial year up to {month}, "
					  f"cannot be checked: GSTR-3B of {_months(missing)} is not filed or not readable here." if missing
					  else "")  # fmt: skip
		if state == NOT_EXEMPT and not missing:
			severity = "red"
			action = ("Pay the shortfall in cash with the next GSTR-3B (DRC-03 if asked), with interest; the exemption "
					  "is recorded as not applicable (Accounts Intelligence Settings) and the year's cash paid up to this "
					  "month is not over 1% of its output tax (Rule 86B(d)).")  # fmt: skip
		elif state == NOT_EXEMPT:
			severity = "amber"
			message += f" {cumulative}"
			action = (f"Download or enter GSTR-3B of {_months(missing)} so that Rule 86B(d) can be checked: if the cash paid "
					  "in the year up to this month is not over 1% of its output tax, pay the shortfall in cash.")  # fmt: skip
		else:
			severity = "amber"
			message += " Check exemption: no exemption is recorded." + (f" {cumulative}" if missing else "")
			action = ("Check whether an exemption of Rule 86B applies (income tax over ₹1 lakh in each of the last two "
					  "years, a refund over ₹1 lakh last year — recorded per GSTIN —, a government body or PSU, cash over "
					  "1% of the output tax cumulatively in the year) and record it in Accounts Intelligence Settings; if "
					  "none applies, pay the shortfall in cash.")  # fmt: skip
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


def blocked_reason(hsn, fixed_asset, stock_item=0) -> tuple[str, str] | None:
	"""(what, clause) of a line whose HSN / SAC points to blocked credit, else None. A vehicle that is a stock item is
	bought for resale (17(5)(a)'s further supply): not blocked."""
	code = (hsn or "").strip()
	if code == FOOD_FOUR:
		return FOOD_CHECK
	for prefix, what, clause, needs_asset in BLOCKED:
		if code.startswith(prefix) and (not needs_asset or cint(fixed_asset)):
			if prefix in VEHICLES and cint(stock_item):
				return None
			return what, clause
	return None


def name_reason(name) -> tuple[str, str, str] | None:
	"""(what, clause, word) of the first word of SUPPLIER_WORDS in a supplier's name, else None."""
	text = " " + " ".join(re.sub(r"[^0-9a-z]+", " ", (name or "").lower()).split()) + " "
	for what, clause, words in SUPPLIER_WORDS:
		for word in words:
			if f" {word} " in text:
				return what, clause, word
	return None


def _suppliers(company) -> tuple[dict, set]:
	"""What the company's submitted bills say of each supplier, keyed by the supplier (party) and by its GSTIN: the
	blocked HSN / SAC its lines carry ({key: {(what, clause): {HSN}}}), and the suppliers it buys stock items from."""
	prefixes = " or ".join(f"item.gst_hsn_code like '{p}%%'" for p, *_rest in BLOCKED)
	joins = """
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` i on i.name = item.item_code
		where pi.company = %(company)s and pi.docstatus = 1"""
	lines = frappe.db.sql(
		f"""select distinct pi.supplier, pi.supplier_gstin, item.gst_hsn_code, item.is_fixed_asset,
			ifnull(i.is_stock_item, 0) as is_stock_item {joins} and ({prefixes})""",
		{"company": company},
		as_dict=True,
	)
	blocked = {}
	for line in lines:
		reason = blocked_reason(line.gst_hsn_code, line.is_fixed_asset, line.is_stock_item)
		if reason and reason != FOOD_CHECK:
			for key in (line.supplier, line.supplier_gstin):
				if key:
					blocked.setdefault(key, {}).setdefault(reason, set()).add(line.gst_hsn_code.strip())
	stock = set()
	for supplier, gstin in frappe.db.sql(
		f"select distinct pi.supplier, pi.supplier_gstin {joins} and i.is_stock_item = 1", {"company": company}
	):
		stock.update(key for key in (supplier, gstin) if key)
	return blocked, stock


def supplier_reason(known, supplier, gstin, name) -> tuple[str, str, str] | None:
	"""(what, clause, basis) when the supplier points to blocked credit: the blocked HSN / SAC of its bills, else
	a word of its name (not for a supplier the company buys stock from); None otherwise. known: _suppliers()."""
	blocked, stock = known
	for key in (supplier, gstin):
		if key and key in blocked:
			(what, clause), codes = next(iter(blocked[key].items()))
			return what, clause, f"by the supplier's bills with HSN {', '.join(sorted(codes))}"
	if any(key and key in stock for key in (supplier, gstin)):
		return None
	found = name_reason(name)
	if found:
		what, clause, word = found
		return what, clause, f'by the supplier\'s name: "{word}"'
	return None


def _note(what) -> str:
	return f": {NOTES[what]}" if what in NOTES else ""


def _has_tax(row) -> bool:
	return any(abs(flt(row[h])) >= 0.005 for h in HEADS)


CHECK_USE = ("Check the use: if the credit is blocked, mark the line ineligible for ITC on the bill (India Compliance "
			 "then reverses it in 4(B)(1)); if an exception applies (for example a vehicle for further supply, "
			 "passenger transport or driving training), explain it here.")  # fmt: skip


def blocked_credit(gstins) -> list[dict]:
	company = gst.site_company()
	known = _suppliers(company)
	return _bills_blocked(gstins, company, known) + _portal_blocked(gstins, known)


def _bills_blocked(gstins, company, known) -> list[dict]:
	"""B1 of the bills: a line whose HSN / SAC points to blocked credit, or one with no HSN / SAC (not a stock item,
	with tax) whose supplier does."""
	prefixes = " or ".join(f"item.gst_hsn_code like '{p}%%'" for p, *_rest in BLOCKED)
	lines = frappe.db.sql(
		f"""
		select pi.name, pi.posting_date, pi.bill_no, pi.supplier, pi.supplier_name, pi.supplier_gstin, pi.company_gstin,
			pi.ai_itc_status, pi.ai_itc_claimed_in, item.gst_hsn_code, item.is_fixed_asset, item.item_name,
			ifnull(i.is_stock_item, 0) as is_stock_item,
			item.igst_amount as igst, item.cgst_amount as cgst, item.sgst_amount as sgst,
			ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` i on i.name = item.item_code
		where pi.company_gstin in %(gstins)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.posting_date >= %(start)s and ifnull(pi.is_opening, 'No') != 'Yes'
			and ifnull(item.is_ineligible_for_itc, 0) = 0 and ifnull(pi.ai_itc_status, '') != %(not_claimable)s
			and ({prefixes} or item.gst_hsn_code = %(food)s or trim(ifnull(item.gst_hsn_code, '')) = '')
		order by pi.posting_date, pi.name, item.idx
		""",
		{"gstins": list(gstins), "company": company, "start": periods.to_date(gst.start_period()),
		 "not_claimable": gst.STATUS_NOT_CLAIMABLE, "food": FOOD_FOUR},
		as_dict=True,
	)  # fmt: skip
	bills = {}
	for line in lines:
		code = (line.gst_hsn_code or "").strip()
		if code:
			reason = blocked_reason(code, line.is_fixed_asset, line.is_stock_item)
			key = (*reason, None) if reason else None  # (what, clause, basis): by its own HSN / SAC
		elif line.is_stock_item or not _has_tax(line):
			continue  # bought for resale, or no credit on it
		else:
			key = supplier_reason(known, line.supplier, line.supplier_gstin, line.supplier_name)
		if not key:
			continue
		bill = bills.setdefault(line.name, {"line": line, "reasons": {}, "amounts": dict.fromkeys(HEADS, 0.0)})
		bill["reasons"].setdefault(key, []).append(code)
		for h in HEADS:
			bill["amounts"][h] += flt(line[h])
	out = []
	for name, bill in bills.items():
		line, amounts = bill["line"], {h: flt(v, 2) for h, v in bill["amounts"].items()}
		parts = []
		for (w, c, basis), codes in bill["reasons"].items():
			if basis:
				parts.append(f"a line with no HSN / SAC ({w}, section {c}, {basis}{_note(w)})")
			else:
				parts.append(f"HSN {', '.join(sorted(set(codes)))} ({w}, section {c}{_note(w)})")
		period = line.ai_itc_claimed_in if line.ai_itc_status == gst.STATUS_CLAIMED else periods.period_of(line.posting_date)
		action = CHECK_USE
		if any(basis for _w, _c, basis in bill["reasons"]):
			action = "Give each line its HSN / SAC: the supplier is all that points to blocked credit. " + action
		if any((w, c) == FOOD_CHECK for w, c, _basis in bill["reasons"]):
			action = ("Give the line its six-digit SAC: 99633x is food and beverages (blocked), 99631x / 99632x a stay "
					  "(not blocked). " + action)  # fmt: skip
		out.append(_issue(
			"B1", line.company_gstin, period,
			f"{line.bill_no or name} of {line.supplier_name or line.supplier_gstin or 'the supplier'}: {'; '.join(parts)} "
			f"— ITC {gst.money(sum(amounts.values()))} may be blocked under section 17(5).",
			action, severity="amber", area="itc", reference_doctype="Purchase Invoice", reference_name=name,
			document=line.bill_no or name, amounts=amounts,
		))  # fmt: skip
	return out


def _portal_blocked(gstins, known) -> list[dict]:
	"""B1 of a GSTR-2B / IMS invoice or debit note no bill is linked to (not booked yet) whose supplier points to blocked
	credit; one rejected in IMS, ignored in India Compliance's reconciliation, or shown with no ITC is left out."""
	start = periods.key(gst.start_period())
	out = []
	for d in frappe.get_all(compare.INWARD,
							filters={"company_gstin": ["in", list(gstins)], "doc_type": ["in", list(PORTAL_DOC_TYPES)],
									 "link_name": ["is", "not set"]},
							fields=["name", "company_gstin", "supplier_gstin", "supplier_name", "bill_no", "bill_date",
									"ims_action", "action", "itc_availability", "is_downloaded_from_2b", "return_period_2b",
									"sup_return_period", *HEADS],
							order_by="bill_date, name"):  # fmt: skip
		if d.ims_action == "Rejected" or d.action == "Ignore" or d.itc_availability == "No" or not _has_tax(d):
			continue
		period = compare.portal_period(d)
		if not periods.is_valid(period) or periods.key(period) < start:
			continue
		reason = supplier_reason(known, None, d.supplier_gstin, d.supplier_name)
		if not reason:
			continue
		what, clause, basis = reason
		amounts = {h: flt(d.get(h), 2) for h in HEADS}
		where = (f"in GSTR-2B {periods.month_label(period)}" if d.is_downloaded_from_2b and d.return_period_2b
				 else f"in IMS ({d.ims_action or 'No Action'})")  # fmt: skip
		out.append(_issue(
			"B1", d.company_gstin, period,
			f"{d.bill_no} of {d.supplier_name or d.supplier_gstin} ({d.supplier_gstin}), {where} and not booked yet: "
			f"{what} (section {clause}, {basis}{_note(what)}) — ITC {gst.money(sum(amounts.values()))} may be blocked "
			"under section 17(5).",
			"Check what was bought before the bill is booked: if the credit is blocked, book it with the line ineligible "
			"for ITC (India Compliance then reverses it in 4(B)(1)); if an exception applies, explain it here.",
			severity="amber", area="itc", reference_doctype=compare.INWARD, reference_name=d.name, document=d.bill_no,
			amounts=amounts,
		))  # fmt: skip
	return out


# ── supplier credit notes pending in IMS ────────────────────────────────────


def _first_open(gstin, period) -> str:
	"""The first month from the period whose GSTR-3B is not filed (at most the current month): where a document still
	in IMS only, kept out of GSTR-2B, can still be decided."""
	last = periods.latest_open_period()
	month = period
	while periods.key(month) < periods.key(last) and periods.is_filed(gstin, periods.return_period(gstin, month)):
		month = periods.shift(month, 1)
	return month


def credit_notes(gstins) -> list[dict]:
	start = periods.key(gst.start_period())
	out = []
	with periods.cached():
		for d in frappe.get_all(compare.INWARD,
								filters={"company_gstin": ["in", list(gstins)], "is_downloaded_from_ims": 1,
										 "doc_type": ["in", list(red.CREDIT_NOTES)], "ims_action": ["in", ["No Action", "Pending"]]},
								fields=["name", "company_gstin", "supplier_gstin", "supplier_name", "bill_no", "bill_date",
										"doc_type", "ims_action", "is_downloaded_from_2b", "return_period_2b",
										"sup_return_period", *HEADS],
								order_by="bill_date, name"):  # fmt: skip
			period = compare.portal_period(d)
			if periods.is_valid(period):
				if periods.key(period) < start:
					continue
				if d.is_downloaded_from_2b and d.return_period_2b:
					if periods.is_filed(d.company_gstin, periods.return_period(d.company_gstin, period)):
						continue  # in a GSTR-2B whose GSTR-3B is filed: deemed accepted with it
				else:
					period = _first_open(d.company_gstin, period)
			amounts = {h: flt(d.get(h), 2) for h in HEADS}  # India Compliance keeps a credit note positive: the ITC it takes
			total = sum(amounts.values())
			out.append(_issue(
				"B2", d.company_gstin, period,
				f"Credit note {d.bill_no} of {d.supplier_name or d.supplier_gstin} ({d.supplier_gstin}) is {d.ims_action} in "
				f"IMS: accepting it, or its deemed acceptance, reduces ITC by {gst.money(total)}.",
				"Decide it in IMS before the GSTR-3B of the period is filed: accept it and reduce the claim (or reverse the "
				"ITC), or keep it pending for a reason; reject it only if the credit note is wrong. The autopilot never "
				"decides a credit note.",
				severity="amber", area="itc", reference_doctype=compare.INWARD, reference_name=d.name, document=d.bill_no,
				amounts=amounts, ims_action=d.ims_action,
			))  # fmt: skip
	return out


# ── Needs you ───────────────────────────────────────────────────────────────


def _up_to(item, period) -> bool:
	"""An issue of the period or before (one with no period counts: it cannot be placed after it)."""
	return not (period and periods.is_valid(item.get("period")) and periods.key(item["period"]) > periods.key(period))


def need(found, gstin=None, period=None) -> dict | None:
	"""Needs you's line of the amber law checks (red ones are red issues), open up to the period as the rest of Needs
	you: {title, detail, count, amount, link}. The link opens Issues on exactly these: their codes, amber not explained,
	of the periods up to it."""
	amber = [i for i in found if i["code"] in LAW_CODES and i["severity"] == "amber" and not i["explained"]
			 and _up_to(i, period)]  # fmt: skip
	if not amber:
		return None
	by_code = {}
	for i in amber:
		by_code[i["code"]] = by_code.get(i["code"], 0) + 1
	params = {"gstin": gstin} if gstin else {}
	params["codes"] = ",".join(sorted(by_code))
	if period:
		params["upto"] = period
	params["show"] = "amber"
	return {
		"title": f"{len(amber)} law check{'s' if len(amber) != 1 else ''} to look at",
		"detail": "; ".join(f"{LABELS[c]} ({n})" for c, n in sorted(by_code.items())) + ".",
		"count": len(amber),
		"amount": flt(sum(flt(i["amounts"].get(h)) for i in amber if i["code"] != "L7" for h in HEADS), 2) or None,
		"link": {"page": "issues", "params": params},
	}
