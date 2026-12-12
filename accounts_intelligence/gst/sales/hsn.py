"""HSN checks on Sales Invoices (spec round 2, section 4, H1–H3), by India Compliance's rules:

	H1  a submitted invoice item with no HSN, or (when India Compliance validates HSN codes) one whose length is
	    not allowed (get_hsn_settings: 4, 6 or 8 digits from its minimum); one issue per invoice, listing the items
	H2  an HSN not in India Compliance's GST HSN Code list; one issue per GSTIN and code, with the invoice count
	H3  the filed GSTR-1 HSN summary differs from the books (stored GSTR-1 comparison); one issue per period
From the start period; opening invoices and invoices to the company's own GSTIN (left out of GSTR-1) excluded.
Set-based queries only: a GSTIN may have thousands of invoices.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.sales import HEADS, document_fields, invoice_heads, issue, section

CODES = ("H1", "H2", "H3")
HSN = "replace(ifnull(item.gst_hsn_code, ''), ' ', '')"
SCOPE = """
	from `tabSales Invoice Item` item
	join `tabSales Invoice` invoice on invoice.name = item.parent
	where item.parenttype = 'Sales Invoice' and invoice.company_gstin in %(gstins)s and invoice.docstatus = 1
		and invoice.posting_date >= %(start)s and ifnull(invoice.is_opening, 'No') != 'Yes'
		and ifnull(invoice.billing_address_gstin, '') != invoice.company_gstin
"""


def items(gstin: str | None = None) -> list[dict]:
	"""Every H1–H3 issue of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return []
	args = {"gstins": gstins, "start": periods.to_date(gst.start_period())}
	return _h1(args) + _h2(args) + _h3(gstins)


def _lengths_text(lengths) -> str:
	lengths = [str(n) for n in lengths]
	return " or ".join([", ".join(lengths[:-1]), lengths[-1]] if len(lengths) > 1 else lengths)


def _h1(args) -> list[dict]:
	from india_compliance.gst_india.utils import get_hsn_settings

	validate, lengths = get_hsn_settings()
	lengths = tuple(lengths) or (4, 6, 8)
	rows = frappe.db.sql(
		f"""
		select item.parent, item.idx, ifnull(item.item_code, item.item_name) as item, {HSN} as hsn,
			invoice.company_gstin, invoice.posting_date, invoice.customer_name, invoice.grand_total
		{SCOPE}
			and ({HSN} = '' or (%(validate)s and char_length({HSN}) not in %(lengths)s))
		order by invoice.posting_date, item.parent, item.idx
		""",
		{**args, "validate": 1 if validate else 0, "lengths": lengths},
		as_dict=True,
	)
	invoices = {}
	for row in rows:
		invoices.setdefault(row.parent, []).append(row)
	heads = invoice_heads(invoices)
	out = []
	for name, found in invoices.items():
		first = found[0]
		gstin, period = first.company_gstin, periods.return_period(first.company_gstin, periods.period_of(first.posting_date))
		missing = [f"row {r.idx} {r.item}" for r in found if not r.hsn]
		short = [f"row {r.idx} {r.item} ({r.hsn})" for r in found if r.hsn]
		parts = []
		if missing:
			parts.append("HSN missing on " + ", ".join(missing))
		if short:
			parts.append(f"HSN not {_lengths_text(lengths)} digits on " + ", ".join(short))
		out.append(
			issue(
				"H1", gstin, period, f"{name}: " + "; ".join(parts) + ".",
				f"Set the HSN on the items of {name} (and on the Item masters); the GSTR-1 HSN summary needs it.",
				section=section(gstin, period), reference_doctype="Sales Invoice", reference_name=name,
				document=name, amounts=heads.get(name), **document_fields(first),
			)
		)  # fmt: skip
	return out


def _h2(args) -> list[dict]:
	rows = frappe.db.sql(
		f"""
		select invoice.company_gstin, {HSN} as hsn, count(distinct invoice.name) as invoices,
			substring_index(group_concat(invoice.name order by invoice.posting_date desc, invoice.name desc), ',', 1)
				as latest
		{SCOPE}
			and {HSN} != ''
			and not exists (select 1 from `tabGST HSN Code` master where master.name = {HSN})
		group by invoice.company_gstin, {HSN}
		order by invoice.company_gstin, {HSN}
		""",
		args,
		as_dict=True,
	)
	latest = {
		r.name: r
		for r in frappe.get_all(
			"Sales Invoice",
			filters={"name": ["in", [r.latest for r in rows] or [""]]},
			fields=["name", "posting_date", "customer_name", "grand_total"],
		)
	}
	out = []
	for row in rows:
		last = latest.get(row.latest) or frappe._dict()
		gstin = row.company_gstin
		period = periods.return_period(gstin, periods.period_of(last.posting_date)) if last.posting_date else None
		count = f"{row.invoices} invoice{'' if row.invoices == 1 else 's'}"
		out.append(
			issue(
				"H2", gstin, period,
				f"HSN {row.hsn} is not in India Compliance's GST HSN Code list: used on {count} of {gstin}, the "
				f"latest {row.latest}.",
				f"Correct HSN {row.hsn} on the items and Item masters, or add it to GST HSN Code if it is valid.",
				section=section(gstin, period), reference_doctype="Sales Invoice", reference_name=row.latest,
				document=row.hsn, **document_fields(last),
			)
		)  # fmt: skip
	return out


def _hsn_label(row) -> str:
	"""An HSN summary row as the accountant finds it in GSTR-1: "32049000 (B2B, KGS, 18%)" — one HSN can be in both
	the B2B and the B2C table, with more than one unit or rate."""
	hsn, unit, rate = ([*str(row.get("key") or "").split(" - "), "", ""])[:3]
	table = "B2B" if row.get("subcategory", "").endswith("B2B") else "B2C" if row.get("subcategory", "").endswith("B2C") else None
	try:
		rate = f"{float(rate):g}%" if rate != "" else ""
	except ValueError:
		pass
	detail = ", ".join(x for x in (table, unit, rate) if x)
	return f"{hsn} ({detail})" if detail else hsn


def _h3(gstins) -> list[dict]:
	from accounts_intelligence.gst.sales import gstr1

	records = {}
	for record, row, _data in gstr1.stored_rows(gstins, gstr1.HSN_SUBCATEGORIES):
		records.setdefault(record.name, (record, []))[1].append(row)
	out = []
	for name, (record, rows) in records.items():
		gross = {h: flt(sum(abs(r["books"][h] - r["filed"][h]) for r in rows), 2) for h in HEADS}
		keys = ", ".join(_hsn_label(r) for r in rows[:5]) + (" and more" if len(rows) > 5 else "")
		out.append(
			issue(
				"H3", record.gstin, record.period,
				f"GSTR-1 {record.period} of {record.gstin}: the filed HSN summary differs from the books on "
				f"{len(rows)} rows (HSN {keys}).",
				"Correct the HSN summary in the next GSTR-1 (HSN amendments are reported in the next return) or the "
				"books' HSN codes.",
				section="earlier", reference_doctype=gstr1.DOCTYPE, reference_name=name, amounts=gross,
			)
		)  # fmt: skip
	return out
