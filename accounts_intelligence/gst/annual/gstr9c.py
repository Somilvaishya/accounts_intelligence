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
	12   A ITC per books: the GSTIN's ITC accounts (India Compliance's Input with the GSTIN's electronic credit ledger
	     and unclaimed ITC accounts: a move between them is neutral, audit P1-4), debits less credits of the year,
	     set-off entries (journal entries debiting an output tax or the GSTIN's tax payable account) left out; B / C
	     typed by hand; D = A + B − C; E = GSTR-9 7J; F = E − D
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


WHERE = """doc.company_gstin = %(gstin)s and doc.docstatus = 1 and ifnull(doc.is_opening, 'No') = 'No'
	and doc.posting_date between %(start)s and %(end)s"""
# one bucket per item: exempt first, then zero-rated, then reverse charge (7E takes each off once)
EXEMPT = "ifnull(item.gst_treatment, '') in ('Nil-Rated', 'Exempted', 'Non-GST')"
ZERO = "doc.gst_category in ('SEZ', 'Overseas') and ifnull(doc.is_export_with_gst, 0) = 0"
BUCKETS = {
	"7B": f"{EXEMPT}",
	"7C": f"not ({EXEMPT}) and {ZERO}",
	"7D": f"not ({EXEMPT}) and not ({ZERO}) and ifnull(doc.is_reverse_charge, 0) = 1",
}
TURNOVER_KEYS = ("5A", *BUCKETS)


def turnover(gstin: str, year: int) -> dict:
	"""5A, 7B, 7C and 7D from the books' Sales Invoices of the year (one query each)."""
	args = {"gstin": gstin, **_range(year)}
	whole = frappe.db.sql(f"select sum(doc.base_net_total) from `tabSales Invoice` doc where {WHERE}", args)[0][0]
	parts = _buckets(args)[0]
	return {"5A": figures(flt(whole)), **{key: figures(flt(parts[key])) for key in BUCKETS}}


def _buckets(args, by_document: bool = False) -> list:
	"""Sum of the Sales Invoice items' taxable value in each of 7B, 7C, 7D (one row; one per invoice when
	by_document: name, posting_date)."""
	sums = ", ".join(f"sum(case when {condition} then item.taxable_value else 0 end) as `{key}`"
					 for key, condition in BUCKETS.items())  # fmt: skip
	by = ("doc.name, doc.posting_date, ", "group by doc.name, doc.posting_date order by doc.posting_date, doc.name")
	return frappe.db.sql(
		f"""
		select {by[0] if by_document else ""}{sums}
		from `tabSales Invoice` doc
		join `tabSales Invoice Item` item on item.parent = doc.name and item.parenttype = 'Sales Invoice'
		where {WHERE}
		{by[1] if by_document else ""}
		""",
		args,
		as_dict=True,
	)  # fmt: skip


def turnover_documents(gstin: str, year: int, key: str) -> list:
	"""The Sales Invoices behind 5A (each with its net total) or 7B / 7C / 7D (each with its items' taxable value in
	the bucket, when not nil): [{name, posting_date, taxable}]."""
	args = {"gstin": gstin, **_range(year)}
	if key == "5A":
		return frappe.db.sql(
			f"""select doc.name, doc.posting_date, doc.base_net_total as taxable from `tabSales Invoice` doc
			where {WHERE} order by doc.posting_date, doc.name""",
			args,
			as_dict=True,
		)  # fmt: skip
	return [frappe._dict(name=r.name, posting_date=r.posting_date, taxable=r[key])
			for r in _buckets(args, by_document=True) if flt(r[key])]  # fmt: skip


def rate_key(rate, rcm) -> str:
	"""The Table 9 line of a rate: 9A–9K by the form, else "9 @<rate>%" ("(RCM)" for reverse charge)."""
	rate = flt(rate, 3)
	return (RCM_KEYS if rcm else RATE_KEYS).get(rate) or f"9 @{rate:g}%{' (RCM)' if rcm else ''}"


def rate_items(gstin: str, year: int, by_document: bool = False) -> list:
	"""The items with tax of the year's Sales Invoices (not reverse charge) and Purchase Invoices under reverse charge,
	per rate (doctype, rcm, ai_rate, taxable, heads), and per document too when by_document (name, posting_date)."""
	found = []
	document = "doc.name, doc.posting_date, " if by_document else ""
	for doctype, rcm in (("Sales Invoice", 0), ("Purchase Invoice", 1)):
		rows = frappe.db.sql(
			f"""
			select {document}round(ifnull(item.igst_rate, 0) + ifnull(item.cgst_rate, 0) + ifnull(item.sgst_rate, 0), 3)
					as ai_rate,
				sum(item.taxable_value) as taxable, sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst,
				sum(item.sgst_amount) as sgst,
				sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
			from `tab{doctype}` doc
			join `tab{doctype} Item` item on item.parent = doc.name and item.parenttype = %(doctype)s
			where {WHERE} and ifnull(doc.is_reverse_charge, 0) = %(rcm)s
				and (item.igst_amount != 0 or item.cgst_amount != 0 or item.sgst_amount != 0
					 or ifnull(item.cess_amount, 0) != 0 or ifnull(item.cess_non_advol_amount, 0) != 0)
			group by {document}ai_rate
			{"order by doc.posting_date, doc.name" if by_document else ""}
			""",
			{"doctype": doctype, "gstin": gstin, "rcm": rcm, **_range(year)},
			as_dict=True,
		)  # fmt: skip
		for row in rows:  # aliases are ai_*: a plain "rate" would group by the item's price column
			row.doctype, row.rcm = doctype, rcm
		found += rows
	return found


def rate_lines(gstin: str, year: int) -> list[dict]:
	"""Table 9's rows from the books: tax per rate of the year's Sales Invoice items with tax (not reverse charge) and
	of its Purchase Invoice items under reverse charge (the "(RCM)" rows)."""
	merged = {}
	for row in rate_items(gstin, year):
		add(merged.setdefault((row.rcm, flt(row.ai_rate, 3)), figures(0)), figures(row.taxable, row))
	found = []
	for (rcm, rate), values in merged.items():
		label = (
			f"{rate:g}% (reverse charge): the books' bills under reverse charge at this rate"
			if rcm
			else f"{rate:g}%: the books' sales at this rate"
		)
		found.append({"key": rate_key(rate, rcm), "label": label, **values, "source": BOOKS})
	return sorted(found, key=lambda line: line["key"])


def itc_entries(gstin: str, year: int, by_voucher: bool = False) -> tuple[dict, list]:
	"""({ITC account: head}, the GL entries 12A counts per account, and per voucher too when by_voucher:
	voucher_type, voucher_no, posting_date): the year's entries of the GSTIN on its ITC accounts (ledger.itc_accounts),
	journal entries that debit an output tax or the GSTIN's tax payable account left out (the set-off of the returns:
	credit used, not booked)."""
	from accounts_intelligence.gst.liability import ledger

	company = gst.site_company()
	inputs, outputs = ledger.itc_accounts(company, gstin), ledger.liability_accounts(company, gstin)
	if not inputs:
		return inputs, []
	voucher = "gle.voucher_type, gle.voucher_no, min(gle.posting_date) as posting_date, " if by_voucher else ""
	grouped = "gle.voucher_type, gle.voucher_no, " if by_voucher else ""
	rows = frappe.db.sql(
		f"""
		select {voucher}gle.account, sum(gle.debit - gle.credit) as amount
		from `tabGL Entry` gle
		where gle.company = %(company)s and gle.company_gstin = %(gstin)s and gle.account in %(inputs)s
			and gle.is_cancelled = 0 and ifnull(gle.is_opening, 'No') = 'No'
			and gle.posting_date between %(start)s and %(end)s
			and not (gle.voucher_type = 'Journal Entry' and exists (
				select 1 from `tabJournal Entry Account` jea
				where jea.parent = gle.voucher_no and jea.parenttype = 'Journal Entry' and jea.account in %(outputs)s
					and jea.debit > 0))
		group by {grouped}gle.account
		{"order by posting_date, gle.voucher_no" if by_voucher else ""}
		""",
		{"company": company, "gstin": gstin, "inputs": list(inputs), "outputs": list(outputs) or [""], **_range(year)},
		as_dict=True,
	)  # fmt: skip
	return inputs, rows


def books_itc(gstin: str, year: int) -> dict:
	"""12A: per head, debits less credits of the year on the GSTIN's ITC accounts (itc_entries), leaving out journal
	entries that debit an output tax or tax payable account (the set-off of the returns: credit used, not booked)."""
	result = figures()
	inputs, rows = itc_entries(gstin, year)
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
