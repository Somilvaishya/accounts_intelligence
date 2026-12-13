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
    997131 is pension services (not blocked). Motor vehicle servicing, repair and maintenance (17(5)(ab)): the list's
    one SAC for it, 998714 (maintenance and repair of transport machinery and equipment). 997134 and 998714 are blocked
    only if the vehicle's own credit is blocked (not for goods carriers, passenger transport or driving schools): the
    line is a check saying so. Club membership has no SAC of its own in the list (999652 is sports facility operation;
    9995 / 999599 membership organisations include trade and professional bodies, not blocked): watched by the line's
    words and the supplier only. Where the HSN / SAC cannot say, the supplier does (SUPPLIER_WORDS): a bill line with no
    HSN / SAC, and a GSTR-2B / IMS invoice or debit note no bill is linked to (not booked yet), are watched when the
    supplier points to blocked credit — by the HSN / SAC of its other bills, only one blocked whatever the use (never a
    CONDITIONAL one: 997134, 998714, 996601, 9954 — one car policy does not make an insurer's every document blocked),
    one issue per document; or by a word of its name that names the business (a vehicle dealer or workshop, a
    passenger-vehicle maker's own company, a restaurant or caterer, a gym or sports club, a life / health / motor
    insurer...: never a brand, a group's name or a trade word alone, nor insurance unqualified), one issue per GSTIN,
    supplier and period listing its documents (documents) with their ITC together. A stock item is bought for resale
    and left out, and a supplier the company buys stock from is not judged by its name ("Automobiles" there is the
    spare-parts trade). Amber: check and mark the line ineligible if blocked; never reversed here.
    The rest of 17(5) (audit 2026-12-13), every SAC checked in India Compliance's GST HSN Code list (the same list on
    16.10 and version-16): rent-a-cab, 996601 (rental of road vehicles: blocked for a motor vehicle for persons of up
    to 13 seats; a truck is not), beauty treatment 999721 / 999722 / 999729, cosmetic and plastic surgery (999722),
    health services 9993xx — (b)(i), with the proviso (credit stays where a law obliges the employer to provide it);
    taxi services (996412 / 996423) are passenger transport and are not watched. What no SAC tells apart is read from the
    line's words (LINE_WORDS: its item name or expense account; never a stock item): travel benefits to employees on
    vacation, leave or home travel concession (b)(iii); club / gym membership (b)(ii); goods given away as gifts or
    free samples (h). Supplier words add rent-a-cab, beauty and health ones; the longest word found wins ("car rentals"
    is rent-a-cab, not a car). A line with no credit on it (an exempt health service) is never flagged.
    Goods lost, stolen, destroyed or written off (17(5)(h)) are not watched: they leave the books through Stock Entries,
    which carry no GSTIN, so the registration whose credit is to be reversed cannot be told.
    Tax paid under section 74 (or 129 / 130 before 1-11-2024; 17(5)(i)) on a case of the notices register whose payment
    voucher debits an input tax account (India Compliance's Input or the GSTIN's credit ledger / unclaimed ITC role):
    the books took blocked credit.
B2  A supplier credit note in IMS still No Action or Pending whose GSTR-2B / GSTR-3B period is open: accepting it (or
    its deemed acceptance) takes its tax off the ITC; the amount is that exposure. One in a GSTR-2B whose GSTR-3B is
    filed was deemed accepted with it: nothing is left to decide. One in IMS only (kept out of GSTR-2B) counts in
    the first period from its own whose GSTR-3B is not filed. Amber.
B3  Internal non-GST transfers (audit P3-4): a Sales / Purchase Invoice, Delivery Note or Purchase Receipt posted to an
    internal non-GST transfer account (the account roles' "Internal non-GST transfer" rows of any GSTIN once one is
    mapped, else the ledger accounts named "Internal Non GST ...") must stay within one GSTIN. One whose party GSTIN is
    another — another registration of the company (distinct persons, s.25(4): a supply even without consideration,
    Schedule I para 2) or another PAN's — with no GST on it is amber, with its value on the account. One that carries GST
    is a branch transfer done right and is left out.
L3  interest due more than paid (liability/interest.py) already: red once a later return is filed without it.
I3  (other/isd.py) common input services received at a regular GSTIN from 1-4-2025, not through the ISD: amber, in
    LAW_CODES so Needs you counts it with the law checks.
"""

import re

import frappe
from frappe.utils import cint, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import compare, periods, red

HEADS = ("igst", "cgst", "sgst", "cess")
THRESHOLD = 5_000_000  # ₹50 lakh of taxable supplies in a month
CASH_SHARE = 0.01
EXEMPT, NOT_EXEMPT, NOT_KNOWN = "Exempt", "Not exempt", "Not known"
LAW_CODES = ("L3", "L7", "B1", "B2", "B3", "I3")
LABELS = {"L3": "interest unpaid", "L7": "Rule 86B cash payment", "B1": "Section 17(5) blocked credit",
		  "B2": "supplier credit notes pending in IMS", "B3": "non-GST transfers between two GSTINs",
		  "I3": "common services not through the ISD"}  # fmt: skip
GSTIN_DOCTYPE, GSTIN_FIELD = "Accounts Intelligence GST Rule 86B", "gst_rule_86b_gstins"
# (HSN / SAC prefix, what it is, the clause, needs a fixed-asset line), by India Compliance's GST HSN Code list
BLOCKED = (
	("8703", "motor vehicle", "17(5)(a)", False),
	("8711", "motor vehicle", "17(5)(a)", False),
	("99633", "food and beverages", "17(5)(b)(i)", False),
	("996601", "rent-a-cab: rental of a road vehicle", "17(5)(b)(i)", False),
	("999721", "beauty treatment: hairdressing", "17(5)(b)(i)", False),
	("999722", "beauty treatment: cosmetic treatment, cosmetic or plastic surgery", "17(5)(b)(i)", False),
	("999729", "beauty treatment", "17(5)(b)(i)", False),
	("9993", "health services", "17(5)(b)(i)", False),
	("997132", "life insurance", "17(5)(b)(i)", False),
	("997133", "accident and health insurance", "17(5)(b)(i)", False),
	("997134", "motor vehicle insurance", "17(5)(ab)", False),
	("999723", "health club or fitness centre", "17(5)(b)(ii)", False),
	("998714", "servicing / repair of transport equipment, motor vehicles included", "17(5)(ab)", False),
	("9954", "construction / works contract of immovable property", "17(5)(c)-(d)", True),
)
VEHICLES = ("8703", "8711")  # a stock item (bought for resale) is 17(5)(a)'s further-supply exception
# Blocked for some uses only, whatever the supplier: a vehicle's insurance (997134) and servicing (998714) only with the
# vehicle's own credit (17(5)(ab)), renting a vehicle (996601) only for one of up to 13 seats, works contracts (9954)
# only when capitalised. A bill line with one is a check of its own, but never tells what the supplier's other documents
# are: one car policy does not make an insurer's every bill blocked (_suppliers leaves them out).
CONDITIONAL = ("997134", "998714", "996601", "9954")
FOOD_FOUR = "9963"  # the group given in four digits: food and beverages cannot be told from a stay
FOOD_CHECK = ("accommodation, food and beverage services given in four digits: check whether it is food and beverages "
			  "(blocked) or a stay (not blocked)", "17(5)(b)(i)")  # fmt: skip
VEHICLE_ONLY = ("blocked only if the vehicle's own credit is blocked (not for goods carriers, passenger transport or "
				"driving schools)")  # fmt: skip
# Words of a supplier's name that point to blocked credit, read where the HSN / SAC cannot say (a bill line with none, a
# GSTR-2B / IMS document not booked yet): (what, clause, words). Whole words or phrases, any case, the name's
# punctuation read as spaces: "cars" is not "Cars24", "gym" not "Gymkhana", "mg motor" is "MG Motor India". Each word
# once, in lower case. Only words that name the business (fix of 2026-12-13, owner: "79,205 red issues"): a vehicle
# dealer or workshop, a passenger-vehicle maker's own Indian company by its name, a restaurant or caterer, a gym, a
# fitness centre or a sports club, a life / health / motor insurer, a cab hire, a salon, a hospital. Never a brand or a
# group's name alone (Tech Mahindra is IT, Shree Maruti Courier a courier, Mahindra Logistics a transporter, Club
# Mahindra holidays, Tata Motors trucks), never a trade word ("Motors", "Foods", "Sweets": the company may trade in them),
# never insurance unqualified (a general insurer's fire, marine or goods-in-transit cover is not blocked), never "club"
# alone. A name hint is a check, one per supplier and period (_name_issues), never a finding.
VEHICLE_WHAT, LIFE_WHAT, MOTOR_INSURANCE_WHAT = ("motor vehicle, its servicing, repair or insurance", "life or health "
												 "insurance", "motor vehicle insurance")  # fmt: skip
CAB_WHAT, HEALTH_WHAT = "rent-a-cab: renting or hiring of a motor vehicle", "health services"
SUPPLIER_WORDS = (
	(VEHICLE_WHAT, "17(5)(a) / (ab)", (
		"automobile", "automobiles", "automotive", "motorworks", "motor works", "cars", "car dealer", "car dealers",
		"car showroom", "car service", "car services", "car care", "car workshop",
		"toyota kirloskar", "maruti suzuki", "hyundai motor", "kia india", "mg motor", "skoda auto",
	)),
	("food and beverages or outdoor catering", "17(5)(b)(i)", (
		"restaurant", "restaurants", "caterer", "caterers", "catering", "cafe", "dhaba",
	)),
	("club, health or fitness centre membership", "17(5)(b)(ii)", ("gym", "gyms", "fitness", "gymkhana", "golf club")),
	(LIFE_WHAT, "17(5)(b)(i)", ("life insurance", "health insurance", "medical insurance", "mediclaim")),
	(MOTOR_INSURANCE_WHAT, "17(5)(ab)", ("motor insurance", "vehicle insurance", "car insurance")),
	(CAB_WHAT, "17(5)(b)(i)", ("cab", "cabs", "taxi", "taxis", "car rental", "car rentals", "rent a cab", "car hire")),
	("beauty treatment or cosmetic surgery", "17(5)(b)(i)", ("salon", "salons", "spa", "parlour", "parlor", "beauty")),
	(HEALTH_WHAT, "17(5)(b)(i)", ("hospital", "hospitals", "clinic", "clinics", "nursing home")),
)  # fmt: skip
# Words of a bill line (its item name or expense account) that point to blocked credit whatever its HSN / SAC says: no
# SAC tells a holiday from a business trip, or goods given away from goods used. Same reading as SUPPLIER_WORDS; a stock
# item (bought for resale) is left out.
LINE_WORDS = (
	("travel benefit to employees on vacation (leave or home travel concession)", "17(5)(b)(iii)", (
		"ltc", "lta", "leave travel", "home travel", "holiday package", "holiday packages", "vacation",
	)),
	("membership of a club, health or fitness centre", "17(5)(b)(ii)", (
		"club membership", "gym membership", "fitness membership",
	)),
	("goods given away as gifts or free samples", "17(5)(h)", (
		"gift", "gifts", "free sample", "free samples", "giveaway", "giveaways",
	)),
)  # fmt: skip
PROVISO_B = ("credit stays where the employer is obliged by a law in force to provide it to its employees (proviso to "
			 "17(5)(b))")  # fmt: skip
NOTES = {
	"motor vehicle": "blocked unless the vehicle is for further supply of vehicles, transport of passengers or "
	"imparting driving training",
	MOTOR_INSURANCE_WHAT: VEHICLE_ONLY,
	"servicing / repair of transport equipment, motor vehicles included": VEHICLE_ONLY,
	VEHICLE_WHAT: "blocked unless the vehicle is for further supply of vehicles, transport of passengers or imparting "
	"driving training; its servicing, repair and insurance are " + VEHICLE_ONLY,
	LIFE_WHAT: PROVISO_B,
	"rent-a-cab: rental of a road vehicle": "blocked for a motor vehicle for persons of up to 13 seats (driver included) "
	"unless used for the same line of supply, passenger transport or driving training; a truck or a larger bus is not; "
	+ PROVISO_B,
	CAB_WHAT: "blocked for a motor vehicle for persons of up to 13 seats (driver included) unless used for the same line "
	"of supply, passenger transport or driving training; " + PROVISO_B,
	"health services": PROVISO_B,
	"life insurance": PROVISO_B,
	"accident and health insurance": PROVISO_B,
	LINE_WORDS[0][0]: "a trip on business is not blocked",
	LINE_WORDS[2][0]: "goods sold, or used in the business, are not blocked",
}
PORTAL_DOC_TYPES = ("Invoice", "Debit Note")  # what adds ITC (a credit note takes it away: B2)


def _issue(code, gstin, period, message, action, **kwargs) -> dict:
	from accounts_intelligence.gst.sales import issue

	return issue(code, gstin, period, message, action, **kwargs)


def issues(gstin: str | None = None) -> list[dict]:
	"""L7, B1, B2 and B3 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	return rule_86b(gstins) + blocked_credit(gstins) + credit_notes(gstins) + internal_transfers(gstins)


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


def _words_reason(groups, *texts) -> tuple[str, str, str] | None:
	"""(what, clause, word) of the longest word of the groups found whole in any of the texts (punctuation read as
	spaces, any case): the most specific phrase wins ("car rentals" over "car"); else None."""
	found = None
	for text in texts:
		text = " " + " ".join(re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).split()) + " "
		for what, clause, words in groups:
			for word in words:
				if f" {word} " in text and (found is None or len(word) > len(found[2])):
					found = (what, clause, word)
	return found


def name_reason(name) -> tuple[str, str, str] | None:
	"""(what, clause, word) of the longest word of SUPPLIER_WORDS in a supplier's name, else None."""
	return _words_reason(SUPPLIER_WORDS, name)


def line_reason(*texts) -> tuple[str, str, str] | None:
	"""(what, clause, word) of the longest word of LINE_WORDS in a bill line's item name or expense account, else
	None."""
	return _words_reason(LINE_WORDS, *texts)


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
		if (line.gst_hsn_code or "").strip().startswith(CONDITIONAL):
			continue  # blocked for some uses only: says nothing of the supplier's other documents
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


def supplier_reason(known, supplier, gstin, name) -> tuple[str, str, str, str] | None:
	"""(what, clause, basis, by) when the supplier points to blocked credit: the blocked HSN / SAC of its bills (by
	"bills"; never a CONDITIONAL one), else a word of its name (by "name"; not for a supplier the company buys stock
	from); None otherwise. known: _suppliers()."""
	blocked, stock = known
	for key in (supplier, gstin):
		if key and key in blocked:
			(what, clause), codes = next(iter(blocked[key].items()))
			return what, clause, f"by the supplier's bills with HSN {', '.join(sorted(codes))}", "bills"
	if any(key and key in stock for key in (supplier, gstin)):
		return None
	found = name_reason(name)
	if found:
		what, clause, word = found
		return what, clause, f'by the supplier\'s name: "{word}"', "name"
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
	hints = {}  # the documents only a supplier's name points at: one issue per supplier and period (_name_issues)
	return (_bills_blocked(gstins, company, known, hints) + _portal_blocked(gstins, known, hints) + _name_issues(hints)
			+ _cases_blocked(gstins, company))  # fmt: skip


def _hint(hints, gstin, period, supplier, supplier_gstin, supplier_name, reason, doctype, name, document, date, values,
		  where) -> None:  # fmt: skip
	"""Add a document's ITC (values per head) to its supplier's name hint of the GSTIN and period."""
	who = (supplier_gstin or "").strip().upper() or supplier or supplier_name or ""
	entry = hints.setdefault((gstin, period, who), {
		"gstin": gstin, "period": period, "supplier": supplier, "supplier_gstin": (supplier_gstin or "").strip().upper(),
		"supplier_name": supplier_name, "reason": reason, "documents": {},
	})  # fmt: skip
	entry["supplier"] = entry["supplier"] or supplier
	entry["supplier_name"] = entry["supplier_name"] or supplier_name
	doc = entry["documents"].setdefault((doctype, name), {"doctype": doctype, "name": name, "document": document,
														  "date": str(getdate(date)) if date else None, "where": where,
														  "amounts": dict.fromkeys(HEADS, 0.0)})  # fmt: skip
	for h in HEADS:
		doc["amounts"][h] = flt(doc["amounts"][h] + flt(values.get(h)), 2)


def _listed(documents, most=5) -> str:
	names = [d["document"] or d["name"] for d in documents]
	return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _name_issues(hints) -> list[dict]:
	"""B1 of the name hints: one per GSTIN, supplier and period, its documents listed (documents [{doctype, name,
	document, date, where, amounts}], oldest first) and its ITC theirs together; the oldest document is its reference."""
	out = []
	for key in sorted(hints, key=lambda k: (k[0], periods.key(k[1]) if periods.is_valid(k[1]) else 0, k[2])):
		hint = hints[key]
		documents = sorted(hint["documents"].values(), key=lambda d: (d["date"] or "", d["name"]))
		amounts = {h: flt(sum(d["amounts"][h] for d in documents), 2) for h in HEADS}
		what, clause, word = hint["reason"]
		bills = [d for d in documents if d["doctype"] == "Purchase Invoice"]
		portal = [d for d in documents if d["doctype"] != "Purchase Invoice"]
		parts = []
		if bills:
			parts.append(f"{len(bills)} bill{'s' if len(bills) != 1 else ''} with a line with no HSN / SAC "
						 f"({_listed(bills)})")  # fmt: skip
		if portal:
			parts.append(f"{len(portal)} document{'s' if len(portal) != 1 else ''} in GSTR-2B / IMS not booked yet "
						 f"({_listed(portal)})")  # fmt: skip
		who = hint["supplier_name"] or hint["supplier_gstin"] or hint["supplier"] or "the supplier"
		if hint["supplier_gstin"] and hint["supplier_gstin"] != who:
			who += f" ({hint['supplier_gstin']})"
		count = f"{len(documents)} document{'s' if len(documents) != 1 else ''}"
		month = periods.month_label(hint["period"]) if periods.is_valid(hint["period"]) else hint["period"]
		first = documents[0]
		out.append(_issue(
			"B1", hint["gstin"], hint["period"],
			f"{who}, {count} of {month}: {'; '.join(parts)}. Only the supplier's name points to blocked credit: {what} "
			f"(section {clause}, by the supplier's name: \"{word}\"{_note(what)}) — ITC {gst.money(sum(amounts.values()))} "
			"may be blocked under section 17(5).",
			"Give each bill line its HSN / SAC, and check what was bought before a document is booked. If the credit is "
			"blocked, mark the line ineligible for ITC on the bill (India Compliance then reverses it in 4(B)(1)); if "
			"it is not (for example a goods carrier's insurance, a business trip, a stay), explain it here.",
			severity="amber", area="itc", reference_doctype=first["doctype"], reference_name=first["name"],
			document=hint["supplier_name"] or hint["supplier_gstin"], amounts=amounts, documents=documents,
			supplier_gstin=hint["supplier_gstin"] or None,
		))  # fmt: skip
	return out


def _line_words_sql() -> tuple[str, dict]:
	"""SQL picking the bill lines whose item name or expense account carries a word of LINE_WORDS (read exactly by
	line_reason), and its arguments."""
	words = sorted({w for _what, _clause, group in LINE_WORDS for w in group})
	args = {f"line_word_{i}": f"%{w}%" for i, w in enumerate(words)}
	sql = " or ".join(f"lower(ifnull(item.item_name, '')) like %({k})s or lower(ifnull(item.expense_account, '')) "
					  f"like %({k})s" for k in args)  # fmt: skip
	return sql, args


def _bills_blocked(gstins, company, known, hints) -> list[dict]:
	"""B1 of the bills: a line with credit on it whose HSN / SAC points to blocked credit, or whose words (item name,
	expense account) do (not a stock item), or one with no HSN / SAC (not a stock item) whose supplier does by its other
	bills; one the supplier's name alone points at goes to its name hint (hints, _name_issues)."""
	prefixes = " or ".join(f"item.gst_hsn_code like '{p}%%'" for p, *_rest in BLOCKED)
	words, word_args = _line_words_sql()
	lines = frappe.db.sql(
		f"""
		select pi.name, pi.posting_date, pi.bill_no, pi.supplier, pi.supplier_name, pi.supplier_gstin, pi.company_gstin,
			pi.ai_itc_status, pi.ai_itc_claimed_in, item.gst_hsn_code, item.is_fixed_asset, item.item_name,
			item.expense_account, ifnull(i.is_stock_item, 0) as is_stock_item,
			item.igst_amount as igst, item.cgst_amount as cgst, item.sgst_amount as sgst,
			ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` i on i.name = item.item_code
		where pi.company_gstin in %(gstins)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.posting_date >= %(start)s and ifnull(pi.is_opening, 'No') != 'Yes'
			and ifnull(item.is_ineligible_for_itc, 0) = 0 and ifnull(pi.ai_itc_status, '') != %(not_claimable)s
			and ({prefixes} or item.gst_hsn_code = %(food)s or trim(ifnull(item.gst_hsn_code, '')) = '' or {words})
		order by pi.posting_date, pi.name, item.idx
		""",
		{"gstins": list(gstins), "company": company, "start": periods.to_date(gst.start_period()),
		 "not_claimable": gst.STATUS_NOT_CLAIMABLE, "food": FOOD_FOUR, **word_args},
		as_dict=True,
	)  # fmt: skip
	bills = {}
	for line in lines:
		if not _has_tax(line):
			continue  # no credit on it: nothing to block
		code = (line.gst_hsn_code or "").strip()
		reason = blocked_reason(code, line.is_fixed_asset, line.is_stock_item) if code else None
		key = (*reason, None, "hsn") if reason else None  # (what, clause, basis, source): by its own HSN / SAC
		if not key and not line.is_stock_item:
			words = line_reason(line.item_name, line.expense_account)
			if words:
				what, clause, word = words
				key = (what, clause, f'by the line\'s words: "{word}"', "line")
		if not key and not code and not line.is_stock_item:
			found = supplier_reason(known, line.supplier, line.supplier_gstin, line.supplier_name)
			if found and found[3] == "name":
				period = (line.ai_itc_claimed_in if line.ai_itc_status == gst.STATUS_CLAIMED
						  else periods.period_of(line.posting_date))  # fmt: skip
				word = name_reason(line.supplier_name)
				_hint(hints, line.company_gstin, period, line.supplier, line.supplier_gstin, line.supplier_name, word,
					  "Purchase Invoice", line.name, line.bill_no or line.name, line.posting_date, line, "bill")  # fmt: skip
				continue
			key = (*found[:3], "supplier") if found else None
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
		for (w, c, basis, source), codes in bill["reasons"].items():
			listed = ", ".join(sorted({x for x in codes if x}))
			if source == "supplier":
				parts.append(f"a line with no HSN / SAC ({w}, section {c}, {basis}{_note(w)})")
			elif source == "line":
				parts.append(f"a line{f' with HSN {listed}' if listed else ''} ({w}, section {c}, {basis}{_note(w)})")
			else:
				parts.append(f"HSN {listed} ({w}, section {c}{_note(w)})")
		period = line.ai_itc_claimed_in if line.ai_itc_status == gst.STATUS_CLAIMED else periods.period_of(line.posting_date)
		action = CHECK_USE
		if any(source == "supplier" for *_rest, source in bill["reasons"]):
			action = "Give each line its HSN / SAC: the supplier is all that points to blocked credit. " + action
		if any((w, c) == FOOD_CHECK for w, c, *_rest in bill["reasons"]):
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


def _input_accounts(company, gstin) -> dict:
	"""{account: head} the GSTIN's books take ITC in: India Compliance's Input accounts of the company and the GSTIN's
	credit ledger and unclaimed ITC accounts (Accounts Intelligence Settings' account roles)."""
	from india_compliance.gst_india.constants import GST_ACCOUNT_FIELDS

	from accounts_intelligence.gst import account_roles

	found = {}
	for row in frappe.get_all("GST Account", filters={"parent": "GST Settings", "company": company,
													  "account_type": "Input"}, fields=list(GST_ACCOUNT_FIELDS)):  # fmt: skip
		for field in GST_ACCOUNT_FIELDS:
			if row.get(field):
				found.setdefault(row[field], "cess" if field.startswith("cess") else field[: -len("_account")])
	found.update(account_roles.itc_accounts(gstin))
	return found


def _cases_blocked(gstins, company) -> list[dict]:
	"""B1 of the notices register (section 17(5)(i)): tax paid on a case under section 74 (or 129 / 130 before
	1-11-2024: cases.blocked_tax) whose payment voucher (its Journal Entry or Payment Entry) debits an account the books
	take ITC in: the books claimed credit the law blocks. A case's own treatment (Expense / Claimable) is cases.py's."""
	from accounts_intelligence.gst import cases

	if not frappe.db.table_exists(cases.DOCTYPE):
		return []
	sections = (*cases.BLOCKED_SECTIONS, *cases.BLOCKED_UNTIL)
	found = frappe.get_all(cases.DOCTYPE, filters={"gstin": ["in", list(gstins)], "section": ["in", list(sections)],
												   "paid_tax": [">", 0]},
						   fields=["name", "gstin", "form", "reference_no", "section"])  # fmt: skip
	if not found:
		return []
	payments = cases._payments([c.name for c in found])
	out = []
	for case in found:
		blocked = cases.blocked_tax(case.section, payments.get(case.name, []))
		vouchers = {v for p in blocked for v in (p.get("journal_entry"), p.get("payment_entry")) if v}
		if not vouchers:
			continue
		accounts = _input_accounts(company, case.gstin)
		if not accounts:
			continue
		amounts, booked = dict.fromkeys(HEADS, 0.0), set()
		for row in frappe.db.sql(
			"""
			select voucher_no, account, sum(debit - credit) as amount from `tabGL Entry`
			where company = %(company)s and is_cancelled = 0 and voucher_no in %(vouchers)s and account in %(accounts)s
			group by voucher_no, account
			""",
			{"company": company, "vouchers": list(vouchers), "accounts": list(accounts)},
			as_dict=True,
		):  # fmt: skip
			if flt(row.amount) > 0.005:
				amounts[accounts[row.account]] = flt(amounts[accounts[row.account]] + flt(row.amount), 2)
				booked.add(row.voucher_no)
		if not booked:
			continue
		what = " ".join(p for p in (case.form, case.reference_no) if p)
		dates = sorted(str(p["paid_on"]) for p in blocked if p.get("paid_on"))
		period = periods.period_of(getdate(dates[0])) if dates else None
		under = (f"section {case.section}" if case.section in cases.BLOCKED_SECTIONS
				 else f"section {case.section} before 1 November 2024")  # fmt: skip
		out.append(_issue(
			"B1", case.gstin, period,
			f"Tax paid on {what} under {under} is booked to input tax in {', '.join(sorted(booked))} "
			f"(ITC {gst.money(sum(amounts.values()))}): tax paid under {under} cannot be claimed as ITC (section "
			"17(5)(i)).",
			"Reverse it from the input tax account to expense (Dr GST expense / Cr input tax), and leave it out of "
			"GSTR-3B 4(A); if it was claimed in a return, reverse it in 4(B)(1).",
			severity="amber", area="itc", reference_doctype=cases.DOCTYPE, reference_name=case.name, document=what,
			amounts=amounts,
		))  # fmt: skip
	return out


def _portal_blocked(gstins, known, hints) -> list[dict]:
	"""B1 of a GSTR-2B / IMS invoice or debit note no bill is linked to (not booked yet) whose supplier points to blocked
	credit by its other bills; one the supplier's name alone points at goes to its name hint (hints, _name_issues). One
	rejected in IMS, ignored in India Compliance's reconciliation, or shown with no ITC is left out."""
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
		what, clause, basis, by = reason
		amounts = {h: flt(d.get(h), 2) for h in HEADS}
		where = (f"in GSTR-2B {periods.month_label(period)}" if d.is_downloaded_from_2b and d.return_period_2b
				 else f"in IMS ({d.ims_action or 'No Action'})")  # fmt: skip
		if by == "name":
			_hint(hints, d.company_gstin, period, None, d.supplier_gstin, d.supplier_name, name_reason(d.supplier_name),
				  compare.INWARD, d.name, d.bill_no, d.bill_date, amounts, where)  # fmt: skip
			continue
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


# ── internal non-GST transfers (P3-4) ───────────────────────────────────────

INTERNAL_NAME = re.compile(r"\binternal non ?gst\b")
# (doctype, party GSTIN field, party name field, area): the documents an internal transfer account is posted by
INTERNAL_DOCTYPES = (
	("Sales Invoice", "billing_address_gstin", "customer_name", "sales"),
	("Delivery Note", "billing_address_gstin", "customer_name", "sales"),
	("Purchase Invoice", "supplier_gstin", "supplier_name", "itc"),
	("Purchase Receipt", "supplier_gstin", "supplier_name", "itc"),
)


def internal_accounts(company) -> set:
	"""The company's internal non-GST transfer accounts: those of the account roles (Internal non-GST transfer, any
	GSTIN) once any is mapped, else its ledger accounts named "Internal Non GST ..." (punctuation read as spaces)."""
	from accounts_intelligence.gst import account_roles

	mapped = {r.account for r in account_roles.rows() if r.role == account_roles.INTERNAL and r.account}
	if mapped:
		return mapped
	return {a.name for a in frappe.get_all("Account", filters={"company": company, "is_group": 0},
											fields=["name", "account_name"])
			if INTERNAL_NAME.search(" ".join(re.sub(r"[^0-9a-z]+", " ", (a.account_name or "").lower()).split()))}  # fmt: skip


def internal_transfers(gstins) -> list[dict]:
	"""B3: a document posted to an internal non-GST transfer account whose party GSTIN is not its own company GSTIN,
	carrying no GST. Two GSTINs of the company are distinct persons (section 25(4)): a transfer between them is a supply
	even without consideration (Schedule I para 2), on a tax invoice with GST, and one to a GSTIN of another PAN is a sale.
	Amber; the document's value on the account is given (value), the tax it needed is not worked out here."""
	company = gst.site_company()
	accounts = internal_accounts(company)
	if not accounts or not gstins:
		return []
	start = periods.to_date(gst.start_period())
	own = set(gst.company_gstins(company))
	out = []
	for doctype, party_field, name_field, area in INTERNAL_DOCTYPES:
		meta = frappe.get_meta(doctype)
		if not (meta.has_field("company_gstin") and meta.has_field(party_field)):
			continue
		item = f"{doctype} Item"
		taxed = " + ".join(f"ifnull(item.{f}, 0)" for f in ("igst_amount", "cgst_amount", "sgst_amount", "cess_amount")
						   if frappe.get_meta(item).has_field(f)) or "0"  # fmt: skip
		for row in frappe.db.sql(
			f"""
			select doc.name, doc.posting_date, doc.company_gstin, doc.{party_field} as party_gstin,
				doc.{name_field} as party_name, gl.account, gl.value,
				(select sum({taxed}) from `tab{item}` item where item.parent = doc.name and item.parenttype = %(doctype)s)
					as tax
			from `tab{doctype}` doc
			join (select voucher_no, min(account) as account, abs(sum(debit - credit)) as value from `tabGL Entry`
				  where company = %(company)s and voucher_type = %(doctype)s and is_cancelled = 0
					and account in %(accounts)s and posting_date >= %(start)s
				  group by voucher_no) gl on gl.voucher_no = doc.name
			where doc.docstatus = 1 and doc.company_gstin in %(gstins)s
				and ifnull(doc.{party_field}, '') != '' and doc.{party_field} != doc.company_gstin
			order by doc.posting_date, doc.name
			""",
			{"company": company, "doctype": doctype, "accounts": list(accounts), "start": start, "gstins": list(gstins)},
			as_dict=True,
		):  # fmt: skip
			if abs(flt(row.tax)) >= 0.005:
				continue  # GST charged: a branch transfer done right, whatever the account
			party = (row.party_gstin or "").strip().upper()
			value = flt(row.value, 2)
			whose = (f"{party}, another registration of the company" if party in own
					 else f"{party} ({row.party_name or 'the party'}), not one of the company's GSTINs")  # fmt: skip
			outward = area == "sales"
			message = (
				f"{doctype} {row.name} is posted to {row.account} (internal, non-GST) for {gst.money(value)} from "
				f"{row.company_gstin if outward else party} to {party if outward else row.company_gstin}, with no GST: the "
				f"other side is {whose}. "
				+ ("Two GSTINs of the company are distinct persons (section 25(4)): a transfer between them is a supply "
				   "even without consideration (Schedule I, para 2) and needs a tax invoice with GST."
				   if party in own else "A supply to another person needs GST.")
			)  # fmt: skip
			action = (
				"Issue it as a taxable transfer (a tax invoice with GST, valued under rule 28) and report it in GSTR-1; "
				"the receiving GSTIN books the bill and claims the credit. Keep the internal non-GST accounts for "
				"documents within one GSTIN."
				if outward else
				f"Ask {party} for a tax invoice with GST and book this as a purchase with GST (credit claimable); the "
				"internal non-GST accounts are for documents within one GSTIN."
			)  # fmt: skip
			out.append(_issue("B3", row.company_gstin, periods.period_of(row.posting_date), message, action,
							  severity="amber", area=area, reference_doctype=doctype, reference_name=row.name,
							  document=row.name, value=value, party_gstin=party))  # fmt: skip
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


# not money at stake in Needs you's total: L7's figures are the shortfall to pay in cash, not ITC; I3's share of the other
# units is not known (an issue whose amount_known is false is left out the same way)
UNSUMMED = ("L7", "I3")


def need(found, gstin=None, period=None) -> dict | None:
	"""Needs you's line of the amber law checks (red ones are red issues), open up to the period as the rest of Needs
	you: {title, detail, count, amount, link}; amount leaves out UNSUMMED (and None when nothing is left). The link
	opens Issues on exactly these: their codes, amber not explained, of the periods up to it."""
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
		"amount": flt(sum(flt(i["amounts"].get(h)) for i in amber if i["code"] not in UNSUMMED
						  and i.get("amount_known") is not False for h in HEADS), 2) or None,
		"link": {"page": "issues", "params": params},
	}
