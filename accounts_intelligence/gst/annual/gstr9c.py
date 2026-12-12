"""GSTR-9C of one GSTIN and financial year: the books reconciled with GSTR-9 (Form GSTR-9C, rule 80(3), CGST Rules;
self-certified since Notification 30/2021-Central Tax), Tables 5, 7, 9 and 12. Lines:

	5A   turnover per books: the GSTIN's submitted Sales Invoices of the year (net total, returns negative)
	5B–5O adjustments typed by hand ((+) lines add, (−) lines are typed as amounts and taken off, (+/−) typed with sign)
	5P   A ± B to O; 5Q = GSTR-9 5N; 5R = Q − P, the unreconciled turnover
	7    A = 5P; B exempt, nil-rated and non-GST; C zero-rated without payment of tax; D reverse charge (from the books'
	     Sales Invoice items, each item in one of them only, in that order); E = A − B − C − D; F = GSTR-9 4N − 4G;
	     G = F − E
	9    tax per rate from the books (Sales Invoice items with tax; Purchase Invoice items under reverse charge, the
	     "(RCM)" rows); P their total; Q the tax GSTR-9 Table 9 shows paid (cash + ITC); R = P − Q. Interest, late fee,
	     penalty and others are not in the books' lines here: P and Q are tax only
	12   A ITC per books: the GSTIN's input tax accounts, debits less credits of the year, set-off entries (journal
	     entries debiting an output tax account) left out; B / C typed by hand; D = A + B − C; E = GSTR-9 7J; F = E − D
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import BOOKS, COLUMNS, HEADS, MANUAL, add, figures, year_end
from accounts_intelligence.gst.annual.gstr9 import BASE, resolve, shape, total

COLUMNS_OF = {"5": ("taxable",), "7": ("taxable",), "9": COLUMNS, "12": HEADS}
PLUS = ("5B", "5C", "5D", "5E", "5F")
MINUS = ("5G", "5H", "5I", "5J", "5K", "5L")
EITHER = ("5M", "5N", "5O")
MANUAL_KEYS = frozenset({*PLUS, *MINUS, *EITHER, "12B", "12C"})
HAND = " (typed by hand)"

LAYOUT = {
	"5": [
		("5A", "Turnover (exports included) per the books: the GSTIN's Sales Invoices of the year, net of returns", BASE),
		("5B", "Unbilled revenue at the beginning of the year (+)" + HAND, MANUAL),
		("5C", "Unadjusted advances at the end of the year (+)" + HAND, MANUAL),
		("5D", "Deemed supply under Schedule I (+)" + HAND, MANUAL),
		("5E", "Credit notes issued after the end of the year but reflected in the annual return (+)" + HAND, MANUAL),
		("5F", "Trade discounts in the financial statements not permissible under GST (+)" + HAND, MANUAL),
		("5G", "Turnover from April 2017 to June 2017 (−: type the amount, it is taken off)" + HAND, MANUAL),
		("5H", "Unbilled revenue at the end of the year (−: type the amount, it is taken off)" + HAND, MANUAL),
		("5I", "Unadjusted advances at the beginning of the year (−: type the amount, it is taken off)" + HAND, MANUAL),
		("5J", "Credit notes in the financial statements not permissible under GST (−: type the amount, it is taken off)"
			   + HAND, MANUAL),
		("5K", "Supply of goods by SEZ units to DTA units (−: type the amount, it is taken off)" + HAND, MANUAL),
		("5L", "Turnover for the period under the composition scheme (−: type the amount, it is taken off)" + HAND,
		 MANUAL),
		("5M", "Adjustments in turnover under section 15 and its rules (+/−: type with the sign)" + HAND, MANUAL),
		("5N", "Adjustments in turnover for foreign exchange fluctuations (+/−: type with the sign)" + HAND, MANUAL),
		("5O", "Adjustments in turnover for reasons not listed above (+/−: type with the sign)" + HAND, MANUAL),
		("5P", "Annual turnover after adjustments (A ± B to O)", total("5A", *PLUS, *(f"-{k}" for k in MINUS), *EITHER)),
		("5Q", "Turnover as declared in the annual return (GSTR-9 5N)", total("9:5N")),
		("5R", "Unreconciled turnover (Q − P)", total("5Q", "-5P")),
	],
	"7": [
		("7A", "Annual turnover after adjustments (5P)", total("5P")),
		("7B", "Exempted, nil-rated and non-GST supplies: the books", BASE),
		("7C", "Zero-rated supplies without payment of tax: the books", BASE),
		("7D", "Supplies on which the recipient pays tax on reverse charge: the books", BASE),
		("7E", "Taxable turnover as per adjustments (A − B − C − D)", total("7A", "-7B", "-7C", "-7D")),
		("7F", "Taxable turnover as per the liability declared in GSTR-9 (4N − 4G)", total("9:4N", "-9:4G")),
		("7G", "Unreconciled taxable turnover (F − E)", total("7F", "-7E")),
	],
	"12": [
		("12A", "ITC per the books: input tax accounts of the GSTIN, debits less credits of the year (set-off entries left "
				"out)", BASE),
		("12B", "ITC booked in earlier years claimed in this year (+)" + HAND, MANUAL),
		("12C", "ITC booked in this year to be claimed in later years (−: type the amount, it is taken off)" + HAND,
		 MANUAL),
		("12D", "ITC per the books after adjustments (A + B − C)", total("12A", "12B", "-12C")),
		("12E", "ITC claimed in the annual return (GSTR-9 7J)", total("9:7J")),
		("12F", "Unreconciled ITC (E − D)", total("12E", "-12D")),
	],
}
TABLES = ("5", "7", "9", "12")
RATE_KEYS = {5.0: "9A", 12.0: "9C", 18.0: "9E", 28.0: "9G", 3.0: "9I", 0.25: "9J", 0.1: "9K"}
RCM_KEYS = {5.0: "9B", 12.0: "9D", 18.0: "9F", 28.0: "9H"}


def _range(year: int) -> dict:
	return {"start": periods.to_date(f"04{year}"), "end": year_end(year)}


def turnover(gstin: str, year: int) -> dict:
	"""5A, 7B, 7C and 7D from the books' Sales Invoices of the year (one query each)."""
	args = {"gstin": gstin, **_range(year)}
	where = """doc.company_gstin = %(gstin)s and doc.docstatus = 1 and ifnull(doc.is_opening, 'No') = 'No'
		and doc.posting_date between %(start)s and %(end)s"""
	whole = frappe.db.sql(f"select sum(doc.base_net_total) from `tabSales Invoice` doc where {where}", args)[0][0]
	# one bucket per item: exempt first, then zero-rated, then reverse charge (7E takes each off once)
	exempt = "ifnull(item.gst_treatment, '') in ('Nil-Rated', 'Exempted', 'Non-GST')"
	zero = "doc.gst_category in ('SEZ', 'Overseas') and ifnull(doc.is_export_with_gst, 0) = 0"
	parts = frappe.db.sql(
		f"""
		select
			sum(case when {exempt} then item.taxable_value else 0 end) as exempt,
			sum(case when not ({exempt}) and {zero} then item.taxable_value else 0 end) as zero_rated,
			sum(case when not ({exempt}) and not ({zero}) and ifnull(doc.is_reverse_charge, 0) = 1
				then item.taxable_value else 0 end) as reverse_charge
		from `tabSales Invoice` doc
		join `tabSales Invoice Item` item on item.parent = doc.name and item.parenttype = 'Sales Invoice'
		where {where}
		""",
		args,
		as_dict=True,
	)[0]  # fmt: skip
	return {
		"5A": figures(flt(whole)),
		"7B": figures(flt(parts.exempt)),
		"7C": figures(flt(parts.zero_rated)),
		"7D": figures(flt(parts.reverse_charge)),
	}


def rate_lines(gstin: str, year: int) -> list[dict]:
	"""Table 9's rows from the books: tax per rate of the year's Sales Invoice items with tax (not reverse charge) and
	of its Purchase Invoice items under reverse charge (the "(RCM)" rows)."""
	found = []
	for doctype, rcm in (("Sales Invoice", 0), ("Purchase Invoice", 1)):
		rows = frappe.db.sql(
			f"""
			select round(ifnull(item.igst_rate, 0) + ifnull(item.cgst_rate, 0) + ifnull(item.sgst_rate, 0), 3) as ai_rate,
				sum(item.taxable_value) as taxable, sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst,
				sum(item.sgst_amount) as sgst,
				sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
			from `tab{doctype}` doc
			join `tab{doctype} Item` item on item.parent = doc.name and item.parenttype = %(doctype)s
			where doc.company_gstin = %(gstin)s and doc.docstatus = 1 and ifnull(doc.is_opening, 'No') = 'No'
				and doc.posting_date between %(start)s and %(end)s and ifnull(doc.is_reverse_charge, 0) = %(rcm)s
				and (item.igst_amount != 0 or item.cgst_amount != 0 or item.sgst_amount != 0
					 or ifnull(item.cess_amount, 0) != 0 or ifnull(item.cess_non_advol_amount, 0) != 0)
			group by ai_rate
			""",
			{"doctype": doctype, "gstin": gstin, "rcm": rcm, **_range(year)},
			as_dict=True,
		)  # fmt: skip
		merged = {}
		for row in rows:  # aliases are ai_*: a plain "rate" would group by the item's price column
			add(merged.setdefault(flt(row.ai_rate, 3), figures(0)), figures(row.taxable, row))
		for rate, values in merged.items():
			key = (RCM_KEYS if rcm else RATE_KEYS).get(rate) or f"9 @{rate:g}%{' (RCM)' if rcm else ''}"
			label = (
				f"{rate:g}% (reverse charge): the books' bills under reverse charge at this rate"
				if rcm
				else f"{rate:g}%: the books' sales at this rate"
			)
			found.append({"key": key, "label": label, **values, "source": BOOKS})
	return sorted(found, key=lambda line: line["key"])


def books_itc(gstin: str, year: int) -> dict:
	"""12A: per head, debits less credits of the year on India Compliance's input tax accounts carrying the GSTIN, leaving
	out journal entries that debit an output tax account (the set-off of the returns: credit used, not booked)."""
	from accounts_intelligence.gst.liability import ledger

	company = gst.site_company()
	inputs, outputs = ledger.accounts(company, "Input"), ledger.accounts(company, "Output")
	result = figures()
	if not inputs:
		return result
	rows = frappe.db.sql(
		"""
		select gle.account, sum(gle.debit - gle.credit) as amount
		from `tabGL Entry` gle
		where gle.company = %(company)s and gle.company_gstin = %(gstin)s and gle.account in %(inputs)s
			and gle.is_cancelled = 0 and ifnull(gle.is_opening, 'No') = 'No'
			and gle.posting_date between %(start)s and %(end)s
			and not (gle.voucher_type = 'Journal Entry' and exists (
				select 1 from `tabJournal Entry Account` jea
				where jea.parent = gle.voucher_no and jea.parenttype = 'Journal Entry' and jea.account in %(outputs)s
					and jea.debit > 0))
		group by gle.account
		""",
		{"company": company, "gstin": gstin, "inputs": list(inputs), "outputs": list(outputs) or [""], **_range(year)},
		as_dict=True,
	)  # fmt: skip
	for row in rows:
		result[inputs[row.account]] = flt(result[inputs[row.account]] + flt(row.amount), 2)
	return result


def build(gstin: str, year: int) -> dict:
	"""GSTR-9C's source lines from the books: {"lines": {key: {figures, source}}, "rates": [Table 9 rows]}."""
	lines = {key: {**values, "source": BOOKS} for key, values in turnover(gstin, year).items()}
	lines["12A"] = {**books_itc(gstin, year), "source": BOOKS}
	return {"lines": lines, "rates": rate_lines(gstin, year)}


def assemble(base: dict | None, gstr9_values: dict, manual: dict | None) -> dict:
	"""{table: [line]} of GSTR-9C from its stored source lines, GSTR-9's lines and the lines typed by hand."""
	base = base or {}
	base_lines = dict(base.get("lines") or {})
	manual = manual or {}
	values = {}

	def lookup(key):
		return gstr9_values.get(key[2:]) if key.startswith("9:") else values.get(key)

	layout = dict(LAYOUT)
	rates = base.get("rates") or []
	for line in rates:
		base_lines[line["key"]] = line
	layout["9"] = [
		*((line["key"], line["label"], BASE) for line in rates),
		("9P", "Total tax payable as per the lines above (tax only)", total(*(line["key"] for line in rates))),
		("9Q", "Tax paid as declared in GSTR-9 (Table 9: cash + ITC)", total("9:9-cash", "9:9-itc")),
		("9R", "Unreconciled payment (P − Q)", total("9P", "-9Q")),
	]
	tables = {}
	for table in TABLES:
		out = []
		for key, label, spec in layout[table]:
			line = resolve(spec, key, base_lines, manual, values, lookup)
			if not line.get("source"):
				line["source"] = BOOKS  # 9P of a year with no taxed sale or reverse-charge bill: nil per the books
			values[key] = line
			out.append(shape(key, label, line, COLUMNS_OF[table]))
		tables[table] = out
	return tables
