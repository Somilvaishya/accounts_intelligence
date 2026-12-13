"""Rules 42 and 43 of the CGST Rules: common credit against the exempt share of turnover (issue V4).

Rule 42(1) (inputs and input services used partly for exempt supplies): of the common credit C2 of a tax period, the
part D1 = (E ÷ F) × C2 is attributed to exempt supplies and reversed, where E is the value of exempt supplies and F the
total turnover in the State during the tax period; with no turnover in the period, E and F of the last tax period that
had turnover are used. Rule 42(2): after the year, D1 is worked out again on the whole year's E and F; an excess over the
monthly reversals is reversed (with interest) and a shortfall claimed, not later than the return for September after
the year. Rule 43(1) (capital goods used for both): the common credit Tc of each capital good is spread over 60 months
from its invoice date, Tm = Tc ÷ 60 a month, and Te = (E ÷ F) × Tm is reversed for every tax period of that life.

As worked out here, per GSTIN and GSTR-3B period (a quarterly filer's quarter):
	E, F        from the books' GSTR-3B (India Compliance's report by posting date; the stored GSTR-3B record when fresh):
	            E = 3.1(c) + 3.1(e) taxable value + the period's reverse-charge sales (s.17(3): supplies on which the
	            recipient pays the tax are exempt supplies here; India Compliance reports them in 3.1(a)), less what
	            is not exempt turnover though booked nil-rated, exempt or non-GST (left_out, round 6 fix):
	              - a likely export (the invoice's or the customer's GST category Overseas, place of supply 96-Other
	                Countries, or billed in a currency other than the company's with no GSTIN): zero-rated, in F only
	                (GGIL's SI060127-0001: GBP, a U.K. customer, booked Unregistered / Nil-Rated / PoS 07-Delhi);
	              - a nil-rated or exempt line with SAC 997112 / 997113 (interest or discount on deposits, loans and
	                advances: Rule 43 Explanation 1; a bank's or NBFC's own interest is exempt turnover — not told
	                apart here); it stays in F;
	            a Schedule III item (not a supply) booked as a nil-rated, exempt or non-GST sale cannot be told apart
	            in the books (no field marks it) and stays in E: the issue and page text say so (NOTE),
	            F = 3.1(a) + (b) + (c) + (e) taxable value
	C2 (42)     eligible ITC of the items that are not fixed assets, of the Purchase Invoices claimed in the period that
	            the accountant marked "Common credit (Rules 42/43)" (ai_itc_common); round 6, with the setting "Common
	            Credit (Rules 42/43)" at "Non-stock items" (the default, basis()): also the eligible ITC of every other
	            claimed bill's items that are not stock items (no Item, or Item.is_stock_item 0: services, expenses,
	            consumables) nor fixed assets, unless the bill is marked "Not common credit" (ai_itc_not_common)
	Tm (43)     eligible ITC of the fixed-asset items of the bills marked common ÷ 60, for each month of the 60 from the
	            invoice month; a month before the bill's claim period counts in the claim period (the credit reaches the
	            ledger then)
	E ÷ F       not rounded before it is applied (the comparison's Delhi October: 10,020 ÷ 7,24,82,407.45 is 0.000138242;
	            rounded to 0.000138 it would make 18.42 into 18.38)
	required    D1 + Te per head (each month's Te at the ratio of its own period)
	booked      submitted "Reversal Of ITC" journal entries with Reversal Type "As per rules 42 & 43 of CGST Rules" posted
	            in the period, except those booked through the register, which count for the period they were booked
	            for (the register row's due period, draft rows included); a journal entry cannot tell Rule 42 from
	            Rule 43, so they are compared together
A year with no exempt turnover is "not applicable": nothing is required and no V4 is raised.

V4  a period with exempt turnover whose required reversal is more than the booked one by the tolerance or more on a
    head (red once the period's GSTR-3B is filed or past its due date, amber before — but always amber when the figure is
    not sure (doubt): E ÷ F = 1, "check the classification of <invoice>"; or common credit the "Non-stock items"
    default took in, "estimated common credit — mark bills to confirm"; the autopilot drafts none of these); or with
    exempt turnover and no common credit marked at all (amber: mark the bills, or explain). More booked than required (a
    true-up or a late entry booked by hand) is the state "over" on the period, not an issue. A likely export booked
    nil-rated, exempt or non-GST is an amber V4 of its own ("check the classification of <invoice>", reference the
    invoice). A finished year's Rule 42(2) true-up with more to reverse is a V4 whose reference is the year's GST Annual
    record (its own key: explaining the September return's V4 never hides it).

A finished year's figures (the annual true-up's input: every period's turnover and common credit) are worked out once
and kept in the cache until a document they are made of changes (finished_year, stamp).
"""

import json

import frappe
from frappe import _
from frappe.utils import add_months, flt, get_last_day

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.reversal import (
	DOCTYPE,
	DRAFT,
	REASON_RULES,
	RECLAIM_DUE,
	RECLAIMED,
	REVERSAL_VOUCHER,
	REVERSED,
	RULE_42,
	RULE_43,
	add,
	issue,
	remembered,
	zero,
)
from accounts_intelligence.gst.reversal.rule37 import _heads_text, section, severity

LIFE = 60
EXEMPT_TREATMENTS = ("Nil-Rated", "Exempted", "Non-GST")
# Rule 43 Explanation 1: interest or discount on deposits, loans and advances (deposit / credit-granting services)
INTEREST_SAC = ("997112", "997113")
EXPORT, INTEREST = "export", "interest"
NOTE = (
	"E leaves out exports (zero-rated: in F only), Schedule III items (not supplies) and interest or discount on "
	"deposits, loans and advances (Rule 43 Explanation 1): sales to an Overseas customer, to place of supply "
	"96-Other Countries or billed in a foreign currency with no GSTIN, and nil-rated / exempt lines with SAC 997112 / "
	"997113, are left out here; a Schedule III item booked as a nil-rated, exempt or non-GST sale cannot be told apart "
	"and counts in E — check such sales."
)
JE_HEADS = {"igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess", "cess_non_advol": "cess"}
# A draft counts as booked (round 3, R1): it stands until it is submitted or deleted, and booking the period again
# would reverse it twice; the Reversals page lists it as due (a draft to submit) and book refuses a second one.
BOOKED_STATUSES = (DRAFT, REVERSED, RECLAIM_DUE, RECLAIMED)


def parse_fy(fy: str) -> int:
	"""The first calendar year of "2026-2027" (or "2026-27")."""
	parts = (fy or "").split("-")
	try:
		start = int(parts[0])
		end = int(parts[1])
	except (ValueError, IndexError):
		frappe.throw(_("{0} is not a financial year (e.g. 2026-2027).").format(fy))
	if end not in (start + 1, (start + 1) % 100) or not 2017 <= start <= 2100:
		frappe.throw(_("{0} is not a financial year (e.g. 2026-2027).").format(fy))
	return start


def fy_label(year: int) -> str:
	return f"{year}-{year + 1}"


def fy_of(period: str) -> int:
	month, year = int(period[:2]), int(period[2:])
	return year if month >= 4 else year - 1


def return_periods(gstin: str, year: int) -> list[str]:
	"""The GSTIN's GSTR-3B periods of the financial year (quarter ends for a quarterly filer), up to the open one."""
	latest = periods.key(periods.return_period(gstin, periods.latest_open_period()))
	found = []
	for month in periods.fy_periods(f"04{year}"):
		period = periods.return_period(gstin, month)
		if period not in found and periods.key(period) <= latest:
			found.append(period)
	return found


def months_of(gstin: str, period: str) -> list[str]:
	from accounts_intelligence.gst import tieout

	return tieout.months(gstin, period)


# ── turnover ────────────────────────────────────────────────────────────────


def exempt_months(gstin: str) -> set[str]:
	"""Months (MMYYYY) in which the GSTIN has submitted sales with nil-rated, exempt or non-GST items (India Compliance
	builds 3.1(c) and (e) from these alone) or under reverse charge (exempt supplies by s.17(3), R12). Inside
	periods.cached(), read once for every GSTIN of the company in one query."""
	cache = periods._cache()
	key = ("exempt_months", gstin)
	if cache is not None and key in cache:
		return cache[key]
	gstins = list(
		dict.fromkeys([gstin, *(gst.company_gstins(gst.site_company()) if cache is not None else [])])
	)
	found = {g: set() for g in gstins}
	for row in frappe.db.sql(
		"""
		select distinct si.company_gstin as gstin, date_format(si.posting_date, '%%m%%Y') as month
		from `tabSales Invoice` si
		where si.company_gstin in %(gstins)s and si.docstatus = 1 and (ifnull(si.is_reverse_charge, 0) = 1 or si.name in (
			select item.parent from `tabSales Invoice Item` item
			where item.parenttype = 'Sales Invoice' and item.gst_treatment in %(treatments)s
		))
		""",  # the items first (a semi-join): a join from every sales invoice took ten times as long on GGIL
		{"gstins": gstins, "treatments": EXEMPT_TREATMENTS},
		as_dict=True,
	):
		found[row.gstin].add(row.month)
	if cache is not None:
		cache.update({("exempt_months", g): months for g, months in found.items()})
	return found[gstin]


def left_out(gstin: str) -> dict[str, list]:
	"""{month (MMYYYY): [{name, customer, currency, value, kind, why, treatments}]}: the GSTIN's submitted sales whose
	nil-rated, exempt or non-GST lines are not exempt turnover (module docstring, E): a likely export (kind "export",
	every such line of the invoice) or a nil-rated / exempt interest line (kind "interest"). Inside periods.cached(),
	read once for every GSTIN of the company in one query."""
	cache = periods._cache()
	key = ("rule42_left_out", gstin)
	if cache is not None and key in cache:
		return cache[key]
	gstins = list(
		dict.fromkeys([gstin, *(gst.company_gstins(gst.site_company()) if cache is not None else [])])
	)
	currency = frappe.get_cached_value("Company", gst.site_company(), "default_currency") or "INR"
	export = """(si.gst_category = 'Overseas' or ifnull(customer.gst_category, '') = 'Overseas'
		or ifnull(si.place_of_supply, '') like '96-%%'
		or (ifnull(si.currency, %(currency)s) != %(currency)s and ifnull(si.billing_address_gstin, '') = ''))"""
	found = {g: {} for g in gstins}
	for row in frappe.db.sql(
		f"""
		select si.company_gstin as gstin, si.name, si.customer, si.currency, si.gst_category, si.place_of_supply,
			ifnull(si.billing_address_gstin, '') as customer_gstin, customer.gst_category as customer_category,
			date_format(si.posting_date, '%%m%%Y') as month, {export} as export,
			group_concat(distinct item.gst_treatment order by item.gst_treatment separator ' / ') as treatments,
			sum(item.taxable_value) as value
		from `tabSales Invoice Item` item
		join `tabSales Invoice` si on si.name = item.parent
		left join `tabCustomer` customer on customer.name = si.customer
		where item.parenttype = 'Sales Invoice' and item.gst_treatment in %(treatments)s
			and si.company_gstin in %(gstins)s and si.docstatus = 1 and ifnull(si.is_opening, 'No') = 'No'
			and ({export} or (item.gst_treatment in ('Nil-Rated', 'Exempted')
				and left(ifnull(item.gst_hsn_code, ''), 6) in %(interest)s))
		group by si.company_gstin, si.name
		order by si.posting_date, si.name
		""",
		{"gstins": gstins, "treatments": EXEMPT_TREATMENTS, "interest": INTEREST_SAC, "currency": currency},
		as_dict=True,
	):
		if row.export:
			why = []
			if "Overseas" in (row.gst_category, row.customer_category):
				why.append(f"customer {row.customer} is Overseas")
			if (row.place_of_supply or "").startswith("96-"):
				why.append("place of supply 96-Other Countries")
			if (row.currency or currency) != currency and not row.customer_gstin:
				why.append(f"billed in {row.currency} with no GSTIN")
			kind, why = EXPORT, ", ".join(why)
		else:
			kind, why = INTEREST, "interest or discount on deposits, loans or advances (SAC 997112 / 997113)"
		found[row.gstin].setdefault(row.month, []).append(
			{"name": row.name, "customer": row.customer, "currency": row.currency, "value": flt(row.value, 2),
			 "kind": kind, "why": why, "treatments": row.treatments}
		)  # fmt: skip
	if cache is not None:
		cache.update({("rule42_left_out", g): months for g, months in found.items()})
	return found[gstin]


def exempt_years(gstin: str) -> set[int]:
	"""Financial years with exempt sales: only those can need a Rule 42 / 43 reversal."""
	return {fy_of(month) for month in exempt_months(gstin)}


def turnover(gstin: str, period: str, cache: dict) -> dict:
	"""{exempt, total, source, left_out} of the period from the books' GSTR-3B (None figures when it cannot be read);
	left_out: the sales taken out of E (module docstring, E)."""
	key = (gstin, period)
	if key in cache:
		return cache[key]
	from accounts_intelligence.gst.liability import gstr3b, retsum

	tables, source = None, "India Compliance GSTR 3B Report (books, by posting date)"
	record = frappe.db.get_value(
		gstr3b.DOCTYPE, gstr3b.name_of(gstin, period), ["books", "stale"], as_dict=True
	)
	if record and record.books and not record.stale:
		tables, source = json.loads(record.books), "stored GSTR-3B books"
	else:
		tables = retsum.parse(gstr3b.ic_report(gstin, period))
	values = {t: (tables.get(t) or {}).get("taxable") if tables.get(t) is not None else None
			  for t in ("3.1a", "3.1b", "3.1c", "3.1e")}  # fmt: skip
	if any(v is None for v in values.values()):
		result = {"exempt": None, "total": None, "source": source, "left_out": []}
	else:
		# s.17(3): exempt supply includes supplies on which the recipient pays the tax under reverse charge; India
		# Compliance reports them in 3.1(a) (in F already) with no tax
		rcm = reverse_charge_sales(gstin, period)
		# exports and interest booked nil-rated / exempt / non-GST: in 3.1(c) / (e), so in F already; not in E
		moved = [r for month in months_of(gstin, period) for r in left_out(gstin).get(month, [])]
		less = flt(sum(r["value"] for r in moved), 2)
		exempt = max(flt(flt(values["3.1c"]) + flt(values["3.1e"]) + rcm - less, 2), 0.0)
		if rcm:
			source += "; reverse charge sales from the books"
		if moved:
			source += f"; less {gst.money(less)} booked exempt but not exempt turnover (exports, interest) from the books"
		result = {"exempt": exempt, "total": flt(sum(flt(v) for v in values.values()), 2), "source": source,
				  "left_out": moved}  # fmt: skip
	cache[key] = result
	return result


def reverse_charge_sales(gstin: str, period: str) -> float:
	"""Taxable value of the GSTIN's submitted sales of the period on which the recipient pays the tax under reverse charge
	(India Compliance's Sales Invoice is_reverse_charge; credit notes net)."""
	months = months_of(gstin, period)
	start, end = periods.to_date(months[0]), get_last_day(periods.to_date(months[-1]))
	value = frappe.db.sql(
		"""
		select sum(item.taxable_value)
		from `tabSales Invoice` si
		join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
		where si.company_gstin = %(gstin)s and si.docstatus = 1 and ifnull(si.is_reverse_charge, 0) = 1
			and ifnull(si.is_opening, 'No') = 'No' and si.posting_date between %(start)s and %(end)s
		""",
		{"gstin": gstin, "start": start, "end": end},
	)[0][0]
	return flt(value, 2)


def ratio(gstin: str, period: str, cache: dict) -> tuple[float | None, str | None]:
	"""(E ÷ F of the period, the period it comes from): with no turnover in the period, the last earlier period with
	turnover (up to 24 back; rule 42's explanation); (None, None) when none had any or a figure cannot be read."""
	current = period
	for _i in range(25):
		figures = turnover(gstin, current, cache)
		if figures["total"] is None:
			return None, None
		if figures["total"] > 0:
			return figures["exempt"] / figures["total"], current  # not rounded (module docstring, E ÷ F)
		current = periods.return_period(gstin, periods.shift(months_of(gstin, current)[0], -1))
	return None, None


# ── common credit ───────────────────────────────────────────────────────────


NON_STOCK = "Non-stock items"
MARKED_ONLY = "Marked bills only"
BASES = (NON_STOCK, MARKED_ONLY)
# by default an unmarked claimed bill's non-stock items that are not fixed assets are common (module docstring, C2)
BY_DEFAULT = """or (ifnull(pi.ai_itc_not_common, 0) = 0 and ifnull(item.is_fixed_asset, 0) = 0
				and ifnull(master.is_stock_item, 0) = 0)"""


def basis() -> str:
	"""The setting "Common Credit (Rules 42/43)": Non-stock items (the default, also when never set) or Marked bills
	only."""
	if not frappe.get_meta(gst.SETTINGS).has_field("gst_common_credit_basis"):
		return NON_STOCK
	value = frappe.db.get_single_value(gst.SETTINGS, "gst_common_credit_basis")
	return value if value in BASES else NON_STOCK


def common_bills(gstin: str) -> list[frappe._dict]:
	"""Claimed Purchase Invoices of the GSTIN whose credit is common (module docstring, C2 and Tm), each with its eligible
	ITC split into fixed-asset items (Rule 43) and the rest (Rule 42), one query. A bill marked common counts whole
	(marked: a person's mark); by default (basis Non-stock items) an unmarked bill counts with its non-stock items that
	are not fixed assets (marked False: the default's estimate)."""
	by_default = basis() == NON_STOCK and frappe.get_meta("Purchase Invoice").has_field("ai_itc_not_common")
	rows = frappe.db.sql(
		f"""
		select pi.name, pi.ai_itc_claimed_in as claimed_in, pi.posting_date, pi.bill_date,
			ifnull(pi.ai_itc_common, 0) as marked, ifnull(item.is_fixed_asset, 0) as asset,
			sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` master on master.name = item.item_code
		where pi.company_gstin = %(gstin)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.ai_itc_status = %(claimed)s and ifnull(item.is_ineligible_for_itc, 0) = 0
			and (ifnull(pi.ai_itc_common, 0) = 1 {BY_DEFAULT if by_default else ""})
		group by pi.name, marked, asset
		""",
		{"gstin": gstin, "company": gst.site_company(), "claimed": gst.STATUS_CLAIMED},
		as_dict=True,
	)
	found = {}
	for row in rows:
		if not periods.is_valid(row.claimed_in):
			continue
		bill = found.setdefault(
			row.name,
			frappe._dict(name=row.name, claimed_in=row.claimed_in, invoice_date=periods.invoice_date(row),
						 marked=bool(row.marked), inputs=zero(), assets=zero()),
		)  # fmt: skip
		add(bill.assets if row.asset else bill.inputs, row)
	return list(found.values())


def booked(gstin: str, start, end) -> tuple[dict, dict]:
	"""({period: heads} of rules 42/43 reversals by hand, posted in [start, end] — journal entries not booked through the
	register — and {due period: heads} of the register's booked Rule 42 / 43 rows)."""
	registered = frappe.get_all(
		DOCTYPE,
		filters={"gstin": gstin, "rule": ["in", [RULE_42, RULE_43]]},
		fields=["journal_entry", "due_period", "status", "igst", "cgst", "sgst", "cess"],
	)
	through_register = {r.journal_entry for r in registered if r.journal_entry}
	by_hand = {}
	for entry in frappe.db.sql(
		"""
		select je.name, je.posting_date, jea.gst_tax_type as tax_type,
			sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
		from `tabJournal Entry` je
		join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
		where je.docstatus = 1 and je.company_gstin = %(gstin)s and je.voucher_type = %(voucher)s
			and je.ineligibility_reason = %(reason)s and je.posting_date between %(start)s and %(end)s
			and ifnull(je.is_opening, 'No') = 'No' and ifnull(jea.gst_tax_type, '') != ''
		group by je.name, je.posting_date, jea.gst_tax_type
		""",
		{"gstin": gstin, "voucher": REVERSAL_VOUCHER, "reason": REASON_RULES, "start": start, "end": end},
		as_dict=True,
	):
		head = JE_HEADS.get(entry.tax_type)
		if not head or entry.name in through_register:
			continue
		period = periods.return_period(gstin, periods.period_of(entry.posting_date))
		add(by_hand.setdefault(period, zero()), {head: entry.amount})
	by_register = {}
	for row in registered:
		if row.status in BOOKED_STATUSES and periods.is_valid(row.due_period):
			add(by_register.setdefault(row.due_period, zero()), row)
	return by_hand, by_register


# ── the year ────────────────────────────────────────────────────────────────


def _times(values: dict, factor) -> dict | None:
	if factor is None:
		return None
	return {h: flt(flt(values.get(h)) * factor, 2) for h in values}


def _asset_periods(gstin: str, bills) -> set[str]:
	"""Periods a capital good's 60 months fall in (or are counted in: the claim period)."""
	found = set()
	for bill in bills:
		if not any(bill.assets.values()):
			continue
		claim = periods.return_period(gstin, bill.claimed_in)
		for i in range(LIFE):
			month = periods.period_of(add_months(periods.to_date(periods.period_of(bill.invoice_date)), i))
			found.add(max(periods.return_period(gstin, month), claim, key=periods.key))
	return found


NOT_WORKED_OUT = "not worked out: no exempt sales, common credit or rules 42/43 reversal in the period"


def work_out(gstin: str, year: int, cache: dict | None = None, lazy: bool = False) -> dict:
	"""Rules 42 / 43 for the GSTIN's financial year starting in year: every period's figures, the annual true-up, and
	whether the rules apply (exempt turnover in the year). lazy (issues and booking): a period with no exempt sales, no
	common credit, no capital-good month and nothing booked is not worked out (India Compliance's report is the slow
	part): nothing can be required or booked in it. Lazy, once per GSTIN and year inside reversal.once()."""
	if lazy:
		return remembered(("rule42", gstin, year), lambda: _work_out(gstin, year, cache, lazy))
	return _work_out(gstin, year, cache, lazy)


def _work_out(gstin: str, year: int, cache: dict | None, lazy: bool) -> dict:
	cache = {} if cache is None else cache
	listed = return_periods(gstin, year)
	bills = common_bills(gstin)
	start = periods.to_date(f"04{year}")
	end = get_last_day(periods.to_date(f"03{year + 1}"))
	by_hand, by_register = booked(gstin, start, end)
	exempt = exempt_months(gstin) if lazy else set()
	assets = _asset_periods(gstin, bills) if lazy else set()

	rows, by_period = [], {}
	for period in listed:
		common, estimated = zero(), False
		for bill in bills:
			if bill.claimed_in == period or periods.return_period(gstin, bill.claimed_in) == period:
				add(common, bill.inputs)
				estimated = estimated or (not bill.marked and any(bill.inputs.values()))
		booked_here = add(add(zero(), by_hand.get(period)), by_register.get(period))
		idle = not (set(months_of(gstin, period)) & exempt) and period not in assets
		if lazy and idle and not any(common.values()) and not any(booked_here.values()):
			figures = {"exempt": 0.0, "total": None, "source": NOT_WORKED_OUT, "left_out": []}
			share, share_from = None, None
		else:
			figures = turnover(gstin, period, cache)
			share, share_from = ratio(gstin, period, cache)
		required_42 = _times(common, share) if any(common.values()) else zero()
		row = {
			"period": period,
			"common": common,
			"exempt_turnover": figures["exempt"],
			"total_turnover": figures["total"],
			"ratio": share,
			"ratio_from": share_from,
			"required_42": required_42,
			"common_43": zero(),
			"required_43": zero(),
			"booked": booked_here,
			"turnover_source": figures["source"],
			"left_out": figures.get("left_out") or [],
			# Rule 42's common credit takes in what the "Non-stock items" default guessed (no person marked it)
			"estimated": estimated,
		}
		rows.append(row)
		by_period[period] = row

	# Rule 43: each month of each capital good's 60, at its own period's ratio, counted in its period or the claim
	# period; Tm and Te are summed unrounded and the period's sums rounded
	sums = {}
	for bill in bills:
		if not any(bill.assets.values()):
			continue
		monthly = {h: flt(v) / LIFE for h, v in bill.assets.items()}
		claim = periods.return_period(gstin, bill.claimed_in)
		first = periods.period_of(bill.invoice_date)
		for i in range(LIFE):
			month = periods.period_of(add_months(periods.to_date(first), i))
			period = max(periods.return_period(gstin, month), claim, key=periods.key)
			if period not in by_period:
				continue
			share, _from = ratio(gstin, periods.return_period(gstin, month), cache)
			common_43, required_43 = sums.setdefault(
				period, (dict.fromkeys(monthly, 0.0), dict.fromkeys(monthly, 0.0))
			)
			for h, v in monthly.items():
				common_43[h] += v
				if share is not None and required_43 is not None:
					required_43[h] += v * share
			if share is None:
				sums[period] = (common_43, None)
	for period, (common_43, required_43) in sums.items():
		row = by_period[period]
		row["common_43"] = {h: flt(v, 2) for h, v in common_43.items()}
		row["required_43"] = None if required_43 is None else {h: flt(v, 2) for h, v in required_43.items()}

	applicable = any(flt(r["exempt_turnover"]) > 0 for r in rows)
	for row in rows:
		parts = (row["required_42"], row["required_43"])
		row["required"] = None if None in parts else add(add(zero(), parts[0]), parts[1])
		if not applicable:
			# no exempt supplies in the year: nothing is attributable to them (not applicable, no V4)
			row["required"] = zero()
		row["difference"] = (
			None
			if row["required"] is None
			else {h: flt(row["required"][h] - row["booked"][h], 2) for h in row["required"]}
		)
	return {"rows": rows, "applicable": applicable, "annual": annual(rows, year, applicable)}


def annual(rows, year, applicable) -> dict:
	"""Rule 42(2): D1 worked out again on the whole year's turnover, against the monthly D1."""
	common, monthly = zero(), zero()
	exempt = total = 0.0
	readable = True
	for row in rows:
		add(common, row["common"])
		if row["required_42"] is None or row["exempt_turnover"] is None or row["total_turnover"] is None:
			readable = False  # a figure cannot be read, or was not worked out (lazy): no annual figure
		else:
			add(monthly, row["required_42"])
			exempt += flt(row["exempt_turnover"])
			total += flt(row["total_turnover"])
	share = exempt / total if readable and total > 0 else (None if not readable else 0.0)
	required = _times(common, share) if share is not None else None
	if required is not None and not applicable:
		required = zero()
	difference = None if required is None else {h: flt(required[h] - monthly[h], 2) for h in required}
	return {
		"fy": fy_label(year),
		"estimated": any(r.get("estimated") for r in rows),
		"common": common,
		"exempt_turnover": flt(exempt, 2) if readable else None,
		"total_turnover": flt(total, 2) if readable else None,
		"ratio": share,
		"required": required,
		"monthly_required": monthly if readable else None,
		"difference": difference,
		"due_by": f"GSTR-3B for September {year + 1}",
		"why": "Rule 42(2): D1 on the whole year's exempt and total turnover against the sum of the monthly D1; more is "
		"reversed (with interest), less is claimed back, in a return not later than September's after the year. "
		"Rule 43 has no true-up here. " + NOTE,
	}


def true_up(gstin: str, year: int, result: dict, cache: dict, today=None) -> dict | None:
	"""Rule 42(2) of the finished financial year starting in year (result: its work_out) as Reversals rows read it (round
	6): {"fy", "period_due" (the GSTIN's September return after the year), "due" (more to reverse, less what was booked
	after the year beyond each month's own requirement up to that return: the true-up booked by hand), "back" (less to
	reverse: claimed back as credit), "booked_after"}; None while the year is not over, when the rules do not apply or a
	figure cannot be read. A claim back is not traced to its re-availment (a reclaim journal cannot say which rule it is
	for): it stands until the September return after the year is filed, the last one it may be claimed in."""
	from accounts_intelligence.gst.reversal.rule37 import _today

	annual = result.get("annual") or {}
	if not result.get("applicable") or annual.get("difference") is None:
		return None
	if _today(today) <= get_last_day(periods.to_date(f"03{year + 1}")):
		return None
	period_due = periods.return_period(gstin, f"09{year + 1}")
	after = zero()
	for row in work_out(gstin, year + 1, cache, lazy=True)["rows"]:
		if periods.key(row["period"]) > periods.key(period_due):
			continue
		required = row.get("required") or zero()
		for h in after:
			after[h] += max(flt(row["booked"].get(h)) - flt(required.get(h)), 0.0)
	difference = annual["difference"]
	return {
		"fy": fy_label(year),
		"year": year,
		"ratio": annual.get("ratio"),
		"estimated": bool(annual.get("estimated")),
		"period_due": period_due,
		"due": {h: flt(max(flt(difference[h]) - after[h], 0.0), 2) for h in difference},
		"back": {h: flt(max(-flt(difference[h]), 0.0), 2) for h in difference},
		"booked_after": {h: flt(v, 2) for h, v in after.items()},
	}


def true_ups(gstin: str, today=None) -> list[dict]:
	"""true_up of every finished year from the start period's that has exempt sales (Reversals rows and V4). The year is
	worked out in full (not lazy: the annual figure needs every period's turnover; the stored GSTR-3B books serve most),
	once, and kept until a document it is made of changes (finished_year)."""
	from accounts_intelligence.gst.reversal.rule37 import _today

	out = []
	cache = {}
	for year in sorted(y for y in exempt_years(gstin) if y >= fy_of(gst.start_period())):
		if _today(today) <= get_last_day(periods.to_date(f"03{year + 1}")):
			continue  # not over: nothing to work out
		found = true_up(gstin, year, remembered(("rule42-year", gstin, year), lambda: finished_year(gstin, year, cache)),
						cache, today)  # fmt: skip
		if found:
			out.append(found)
	return out


# ── a finished year, kept ───────────────────────────────────────────────────

STORE = "ai_gst_rule42_year"
STORE_VERSION = "1"  # raise when what is kept, or how it is worked out, changes
STORE_TTL = 30 * 24 * 3600
LOOK_BACK = 24  # months before the year a period with no turnover takes its ratio from (ratio)


def _store_on() -> bool:
	"""Off in tests unless frappe.flags.ai_gst_cache_in_test (gst/cache.py's rule): a test changes rows by raw SQL."""
	if (frappe.flags.in_test or getattr(frappe, "in_test", False)) and not frappe.flags.ai_gst_cache_in_test:
		return False
	return bool(getattr(frappe.local, "site", None))


def _store_key(gstin: str, year: int) -> str:
	return f"{STORE}|{gstin}|{year}"


def stamp(gstin: str, year: int) -> tuple:
	"""What a finished year's annual figure is made of, cheaply: its sales (and those of the months a period with no
	turnover may take its ratio from), the bills claimed in it (their marks), the stored GSTR-3B books of those months,
	the filing preference, the non-stock items, the Overseas customers, the basis setting, the company's currency and
	the settings epoch (a settings save or a migrate: new code)."""
	from accounts_intelligence.gst import fresh
	from accounts_intelligence.gst.liability import gstr3b

	months = periods.fy_periods(f"04{year}")
	back = [periods.shift(months[0], -i) for i in range(LOOK_BACK, 0, -1)] + months
	start, end = periods.to_date(back[0]), get_last_day(periods.to_date(months[-1]))
	values = {"gstin": gstin, "start": start, "end": end, "months": months, "back": back,
			  "claimed": gst.STATUS_CLAIMED}  # fmt: skip
	not_common = (
		"sum(ifnull(ai_itc_not_common, 0))"
		if frappe.get_meta("Purchase Invoice").has_field("ai_itc_not_common")
		else "0"
	)
	queries = (
		"""select count(*), max(modified), sum(docstatus) from `tabSales Invoice`
		where company_gstin = %(gstin)s and docstatus > 0 and posting_date between %(start)s and %(end)s""",
		f"""select count(*), max(modified), sum(ai_itc_status = %(claimed)s), sum(ifnull(ai_itc_common, 0)), {not_common}
		from `tabPurchase Invoice` where company_gstin = %(gstin)s and docstatus > 0 and ai_itc_claimed_in in %(months)s""",
		f"""select count(*), sum(crc32(concat(period, ifnull(stale, 0), md5(ifnull(books, '')))))
		from `tab{gstr3b.DOCTYPE}` where gstin = %(gstin)s and period in %(back)s""",
		"""select count(*), sum(crc32(concat(return_type, return_period, ifnull(filing_preference, ''))))
		from `tabGST Return Log` where gstin = %(gstin)s and return_period in %(back)s""",
		"select count(*), sum(crc32(name)) from `tabItem` where ifnull(is_stock_item, 0) = 0",
		"select count(*), sum(crc32(name)) from `tabCustomer` where gst_category = 'Overseas'",
	)
	found = [STORE_VERSION, basis(), frappe.get_cached_value("Company", gst.site_company(), "default_currency"),
			 fresh._epoch()]  # fmt: skip
	for query in queries:
		found.append(tuple(str(v) for v in frappe.db.sql(query, values)[0]))
	return tuple(found)


def finished_year(gstin: str, year: int, cache: dict | None = None) -> dict:
	"""{"applicable", "annual"} of a finished year worked out in full (work_out), from the cache when nothing it is made
	of changed since (stamp), else worked out and kept."""

	def compute():
		result = work_out(gstin, year, cache)
		return {"applicable": result["applicable"], "annual": result["annual"]}

	if not _store_on():
		return compute()
	try:
		mark = stamp(gstin, year)
		kept = frappe.cache.get_value(_store_key(gstin, year), use_local_cache=False)
	except Exception:
		return compute()
	if isinstance(kept, dict) and kept.get("stamp") == mark:
		return kept["result"]
	result = compute()
	try:
		frappe.cache.set_value(_store_key(gstin, year), {"stamp": mark, "result": result}, expires_in_sec=STORE_TTL)
	except Exception:
		pass  # no cache server: worked out each time
	return result


def forget_years():
	"""Drop every finished year kept (tests)."""
	try:
		frappe.cache.delete_keys(f"{STORE}|")
	except Exception:
		pass


def months(gstin: str, fy: str) -> dict:
	"""The rule42 endpoint: {"months": [...], "annual": {...}, "applicable": bool, "why": str}."""
	year = parse_fy(fy)
	with periods.cached():
		result = work_out(gstin, year)
	out = []
	for row in result["rows"]:
		out.append({**row, "state": _state(row, result["applicable"], gstin)})
	why = (
		"Rules 42 / 43 apply: exempt (nil-rated, exempt or non-GST) supplies in the year. Common credit is the ITC of "
		+ (
			"bills marked \"Common credit (Rules 42/43)\" and of the non-stock items of every other claimed bill not "
			"marked \"Not common credit\""
			if basis() == NON_STOCK
			else "bills marked \"Common credit (Rules 42/43)\""
		)
		+ "; E and F come from the books' GSTR-3B 3.1. "
		+ NOTE
		if result["applicable"]
		else "Not applicable: no exempt, nil-rated or non-GST supplies in the year (3.1(c) and 3.1(e) are nil)."
	)
	return {"months": out, "annual": result["annual"], "applicable": result["applicable"], "why": why}


def _off(row) -> bool:
	diff = row["difference"]
	return diff is not None and any(abs(flt(diff[h])) >= gst.tolerance() for h in diff)


def _short(row) -> bool:
	"""More to reverse than booked, by the tolerance or more on a head."""
	diff = row["difference"]
	return diff is not None and any(flt(diff[h]) >= gst.tolerance() for h in diff)


def _no_common(row) -> bool:
	return not any(row["common"].values()) and not any(row["common_43"].values())


ESTIMATED = (
	"Estimated common credit — mark bills to confirm: under the default \"Non-stock items\" every claimed bill's "
	"non-stock items count as common, costs used only for taxable supplies too; mark the bills \"Common credit\" or "
	"\"Not common credit\" (or choose \"Marked bills only\")."
)


def exempt_invoices(gstin: str, start, end) -> str:
	"""The largest exempt sales (nil-rated, exempt, non-GST lines, or under reverse charge) of the GSTIN posted in [start,
	end], named for a check of their classification."""
	rows = frappe.db.sql(
		"""
		select si.name, sum(item.taxable_value) as value
		from `tabSales Invoice` si
		join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
		where si.company_gstin = %(gstin)s and si.docstatus = 1 and ifnull(si.is_opening, 'No') = 'No'
			and si.posting_date between %(start)s and %(end)s
			and (item.gst_treatment in %(treatments)s or ifnull(si.is_reverse_charge, 0) = 1)
		group by si.name
		order by value desc, si.name
		limit 4
		""",
		{"gstin": gstin, "start": start, "end": end, "treatments": EXEMPT_TREATMENTS},
	)
	names = [r[0] for r in rows[:3]]
	if not names:
		return "the period's sales"
	return ", ".join(names) + (" and others" if len(rows) > 3 else "")


def doubt(gstin: str, row: dict) -> str | None:
	"""Why a period's Rules 42 / 43 figure is not sure (its V4 amber, never red; the autopilot drafts none), or None:
	E ÷ F = 1 (every sale exempt: check how they are classified) or common credit the default estimated."""
	parts = []
	if row.get("ratio") is not None and flt(row["ratio"]) >= 1:
		source = row.get("ratio_from") or row["period"]
		months = months_of(gstin, source)
		names = exempt_invoices(gstin, periods.to_date(months[0]), get_last_day(periods.to_date(months[-1])))
		parts.append(
			f"Check the classification of {names}: every sale of {source} is exempt (E ÷ F = 1), so the whole common "
			"credit is reversed; an export or a taxable sale booked nil-rated, exempt or non-GST would make it so."
		)
	if row.get("estimated"):
		parts.append(ESTIMATED)
	return " ".join(parts) or None


def year_doubt(gstin: str, found: dict) -> str | None:
	"""doubt of a finished year's true-up (true_up's found)."""
	parts = []
	if found.get("ratio") is not None and flt(found["ratio"]) >= 1:
		year = found["year"]
		names = exempt_invoices(gstin, periods.to_date(f"04{year}"), get_last_day(periods.to_date(f"03{year + 1}")))
		parts.append(
			f"Check the classification of {names}: every sale of {found['fy']} is exempt (E ÷ F = 1), so the whole "
			"common credit is reversed."
		)
	if found.get("estimated"):
		parts.append(ESTIMATED)
	return " ".join(parts) or None


def tone(gstin: str, row: dict, today=None, period: str | None = None) -> tuple[str, str | None]:
	"""(severity, doubt) of a period with more to reverse (row: a work_out row) or, with period, of a finished year's
	true-up (row: true_up's found, period: its September return): amber whenever the figure is not sure, else red once
	the return is filed or past its due date, amber before."""
	why = year_doubt(gstin, row) if period else doubt(gstin, row)
	return ("amber" if why else severity(gstin, period or row["period"], today)), why


def _state(row, applicable, gstin) -> str:
	"""na (no exempt supplies in the year, or none attributable in the period), unreadable, due (more to reverse),
	over (more booked than required), no common credit, booked, ties."""
	if not applicable:
		return "na"
	if row["required"] is None:
		return "unreadable"
	if _off(row):
		return "due" if any(flt(v) > 0 for v in row["difference"].values()) else "over"
	if not flt(row["ratio"]):
		return "na"
	if _no_common(row) and flt(row["exempt_turnover"]):
		return "no common credit"
	return "booked" if any(row["booked"].values()) else "ties"


# ── issues ──────────────────────────────────────────────────────────────────


def _reference(gstin: str, period: str) -> tuple[str, str]:
	"""The period's GSTR-3B record, whether it is there yet or not: a reference that stays the same, so an explanation
	keeps covering the issue (api.explain makes the record when it is not there yet)."""
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b.DOCTYPE, gstr3b.name_of(gstin, period)


STATUS = "Accounts Intelligence GSTIN Status"


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""V4 of the company's GSTINs (or one), for every year from the start period's that has exempt turnover, and an
	amber V4 for each likely export booked nil-rated, exempt or non-GST from the start period."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	first = fy_of(gst.start_period())
	start = periods.key(gst.start_period())
	out = []
	with periods.cached():
		for g in gstins:
			out += _export_items(g, start)
			cache = {}
			for year in sorted(y for y in exempt_years(g) if y >= first):
				result = work_out(g, year, cache, lazy=True)
				if not result["applicable"]:
					continue
				for row in result["rows"]:
					if periods.key(row["period"]) >= start:
						out += _items(g, row, today)
			for found in true_ups(g, today):
				if any(v >= gst.tolerance() for v in found["due"].values()):
					out.append(_true_up_item(g, found, today))
	return out


ANNUAL = "Accounts Intelligence GST Annual"


def _true_up_item(gstin, found, today) -> dict:
	"""V4 for a finished year's Rule 42(2) true-up with more to reverse, in the September return after the year. Its
	reference is the year's GST Annual record ("<GSTIN>-<fy>", made by api.explain when not there yet): its own key, so
	explaining the September return's own V4 (its GSTR-3B record) never hides it, nor the other way round."""
	from accounts_intelligence.gst.annual import name_of

	period = found["period_due"]
	level, why = tone(gstin, found, today, period)
	return issue(
		"V4", gstin, period,
		f"Rule 42(2) true-up of {found['fy']} for {gstin}: the year's exempt share of its common credit is more than the "
		f"monthly reversals by {_heads_text(found['due'])}, to be reversed (with interest) in GSTR-3B {period} at the "
		"latest." + (f" {why}" if why else "") + f" {NOTE}",
		"Book the true-up as a Rules 42 & 43 reversal journal entry in a return up to September after the year, or "
		"explain it.",
		severity=level, section=section(gstin, period),
		reference_doctype=ANNUAL, reference_name=name_of(gstin, found["year"]), amounts=found["due"],
		document=f"Rule 42(2) {found['fy']}", reversal_due=True,
	)  # fmt: skip


def _export_items(gstin, start) -> list[dict]:
	"""An amber V4 per likely export booked nil-rated, exempt or non-GST (left_out, kind export) posted from the start
	period: counted in F, not in E, here; its own reference (the invoice)."""
	out = []
	for month, rows in left_out(gstin).items():
		if periods.key(month) < start:
			continue
		period = periods.return_period(gstin, month)
		for r in rows:
			if r["kind"] != EXPORT:
				continue
			out.append(
				issue(
					"V4", gstin, period,
					f"Check the classification of {r['name']}: {r['why']}, but it is booked {r['treatments']} "
					f"({gst.money(r['value'])}). An export is zero-rated: Rules 42 / 43 count it in total turnover (F), "
					"not in exempt turnover (E); its GSTR-1 and GSTR-3B report it as booked.",
					"Correct the invoice if it is an export (GST category Overseas, place of supply 96-Other Countries, "
					"its items zero-rated), or explain it.",
					severity="amber", section=section(gstin, period), reference_doctype="Sales Invoice",
					reference_name=r["name"], document=r["name"],
				)
			)  # fmt: skip
	return out


def _items(gstin, row, today) -> list[dict]:
	period = row["period"]
	if row["required"] is None:
		return []  # a figure cannot be read: D3 / the GSTR-3B page say so; nothing is guessed
	text = (
		f"GSTR-3B {period} of {gstin}: exempt turnover {gst.money(flt(row['exempt_turnover']))} of "
		f"{gst.money(flt(row['total_turnover']))} (ratio {flt(row['ratio']) * 100:.2f}%"
		+ (f", from {row['ratio_from']}" if row["ratio_from"] and row["ratio_from"] != period else "")
		+ ")"
	)
	if _short(row):  # over-reversed is the period's state "over", not an issue
		reference = _reference(gstin, period)
		level, why = tone(gstin, row, today)
		return [
			issue(
				"V4", gstin, period,
				f"{text}: Rules 42 / 43 reversal required {_heads_text(row['required'])}, booked "
				f"{_heads_text(row['booked'])} (required − booked: {_heads_text(row['difference'])})."
				+ (f" {why}" if why else "") + f" {NOTE}",
				"Book the difference on the Reversals page (Rules 42/43) and submit its journal entry, or correct the "
				"common-credit marks; explain it if it is right.",
				severity=level, section=section(gstin, period),
				reference_doctype=reference[0], reference_name=reference[1], amounts=row["difference"],
				document="Rule 42/43", reversal_due=True,
			)
		]  # fmt: skip
	if _no_common(row) and flt(row["exempt_turnover"]):
		# the GSTIN's status row (made when explained): explaining that no credit is common covers every period
		return [
			issue(
				"V4", gstin, period,
				f"{text}, but no bill's credit is marked common: Rules 42 / 43 cannot be worked out.",
				"Mark the bills whose credit serves both taxable and exempt supplies \"Common credit (Rules 42/43)\", "
				"or explain that none does.",
				severity="amber", section=section(gstin, period),
				reference_doctype=STATUS, reference_name=gstin,
				document="no common credit marked",
			)
		]  # fmt: skip
	return []
