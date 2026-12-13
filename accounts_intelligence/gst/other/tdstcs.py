"""TDS / TCS credits received (spec round 2, sections 2.8 and 4 T1, T2; area "tdstcs"), and each e-commerce operator's
GSTR-8 against GSTR-1 Table 14(a) (T3). Removed 2026-12-12 with income-tax TDS in mind, back 2026-12-13 for GST
matching only (owner): CGST section 51 TDS (GSTR-7) and section 52 TCS (GSTR-8); income-tax TDS stays out.

TDS: a government buyer deducts tax from what it pays the company (CGST Act section 51) and reports it in GSTR-7. TCS:
an e-commerce operator collects tax on the company's sales through it (section 52) and reports them in GSTR-8. Both
reach the company as credit on the portal, and GSTR-2A carries them: India Compliance's GST Inward Supply rows of
classification TDS / TCS (supplier_gstin is the deductor's / operator's GSTIN, sup_return_period the period; a TCS row's
taxable_value is the net value of supplies the operator reported).

Per GSTIN, period (month) and kind, from the start period:
	portal     the period's GSTR-2A rows of the kind, per head; None while GSTR-2A is off or the period not downloaded
	books      debits in the period to the kind's receivable accounts (Accounts Intelligence Settings, GST TDS / TCS
	           Receivable Accounts) in GL entries of the GSTIN, per head when every account of the kind names its head
	           ("compared": "heads"), else the total only ("compared": "total": books / difference per head are None and
	           "total" carries the figures); None when the kind has no account (accounts_set false)
	operators  (TCS) each operator: the taxable value of the period's sales through it (Sales Invoices with an
	           e-commerce GSTIN, not reverse charge: under section 9(5) the operator pays the tax and collects none)
	           and its TCS credit on the portal (None when the portal is not known); and Table 14(a) against its GSTR-8:
	           books_14a / filed_14a  the operator's Table 14(a) taxable value in the GSTR-1 books / as filed, read from
	                                  the stored GSTR-1 record (sales/tables.py's per-operator split of India
	                                  Compliance's "Liable to collect tax u/s 52(TCS)" rows, net of returns); None when
	                                  the period is not worked out (or stale, for the books) / not filed with figures;
	                                  filed_14a also None unless Table 14(a) as filed is known operator by operator
	                                  (tables.py filed_basis "documents"): India Compliance never downloads it for a
	                                  filed return, and a line not downloaded is not known, never nil (P1-3)
	           reported               the operator's net value in its GSTR-8: GSTR-2A TCS rows' taxable_value of the
	                                  operator; None when GSTR-2A is off or not downloaded for each month
	           difference             reported − (filed_14a, else books_14a); None when either is None
	           state                  ties (within the tolerance), differs, not_known
	           return_period          the GSTR-1 period Table 14(a) is in: a quarterly filer's is the quarter, compared
	                                  on the quarter's last month only (reported summed over its months); the other
	                                  months' entries carry None and not_known
	           settled                every month of return_period downloaded after it settled (T3 waits for it)
T1 red    the portal more than the books beyond the tolerance (on a head, or on the total), from a GSTR-2A of the period
          downloaded after it was complete (gstr2a.complete_on: not one downloaded mid-month); the books more than the
          portal only from one downloaded after it settled (gstr2a.settled_on): a deductor filing late is not taken
          as a credit that never came
T2 amber  sales through an operator in a period with no TCS credit of that operator for it, judged from a GSTR-2A of
          the period downloaded after it settled (two months on at least); one per GSTIN, period and operator
T3        an operator's GSTR-8 net value differs from Table 14(a) (state differs), from a GSTR-2A downloaded after the
          period settled: red against the filed GSTR-1, amber when only the books are known (not filed with figures);
          one per GSTIN, GSTR-1 period and operator. Table 14(b) (section 9(5)) has no TCS and is not matched here.
D13       (missing.py) credits on the portal (from the start period) of a kind with no receivable account set: the
          books cannot be compared
A company with no TDS / TCS credit, receivable booked, e-commerce sale or Table 14(a) has no rows and no issue.
"""

import json

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.other import HEADS, TDSTCS, add, gstr2a, heads, heads_text, issue, zero

CHILD = "Accounts Intelligence GST TDS TCS Account"
KINDS = ("TDS", "TCS")
HEAD_OF = {"IGST": "igst", "CGST": "cgst", "SGST": "sgst", "Cess": "cess"}
TIES, DIFFERS, NOT_KNOWN = "ties", "differs", "not_known"


def accounts() -> dict:
	"""{kind: {account: head or None}} from Accounts Intelligence Settings."""
	found = {}
	for row in frappe.db.sql(
		f"select kind, account, tax_head from `tab{CHILD}` where parent = %s and parenttype = %s order by idx",
		(gst.SETTINGS, gst.SETTINGS),
		as_dict=True,
	):
		if row.kind in KINDS and row.account:
			found.setdefault(row.kind, {})[row.account] = HEAD_OF.get(row.tax_head)
	return found


def _portal(gstins) -> dict:
	"""{(gstin, period, kind): {party GSTIN: row with heads, taxable value and its first document}}."""
	found = {}
	for row in frappe.db.sql(
		"""
		select company_gstin, classification, sup_return_period, supplier_gstin, min(name) as first,
			sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess, sum(taxable_value) as taxable
		from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and classification in %(kinds)s and is_downloaded_from_2a = 1
		group by company_gstin, classification, sup_return_period, supplier_gstin
		""",
		{"gstins": list(gstins), "kinds": KINDS},
		as_dict=True,
	):
		key = (row.company_gstin, row.sup_return_period, row.classification)
		found.setdefault(key, {})[row.supplier_gstin or ""] = row
	return found


def _books(gstins, kinds: dict) -> dict:
	"""{(gstin, period, kind): {"heads", "total", "first"}} of debits to the receivable accounts."""
	names = {account: (kind, head) for kind, found in kinds.items() for account, head in found.items()}
	result = {}
	if not names:
		return result
	for row in frappe.db.sql(
		"""
		select company_gstin, account, date_format(posting_date, '%%m%%Y') as period, sum(debit) as amount,
			min(concat(voucher_type, '::', voucher_no)) as first
		from `tabGL Entry`
		where company = %(company)s and company_gstin in %(gstins)s and account in %(accounts)s and is_cancelled = 0
			and posting_date >= %(start)s
		group by company_gstin, account, date_format(posting_date, '%%m%%Y')
		""",
		{"company": gst.site_company(), "gstins": list(gstins), "accounts": list(names),
		 "start": periods.to_date(gst.start_period())},
		as_dict=True,
	):  # fmt: skip
		kind, head = names[row.account]
		entry = result.setdefault((row.company_gstin, row.period, kind), {"heads": zero(), "total": 0.0, "first": row.first})
		entry["total"] = flt(entry["total"] + flt(row.amount), 2)
		if head:
			entry["heads"][head] = flt(entry["heads"][head] + flt(row.amount), 2)
		entry["first"] = min(entry["first"], row.first)
	return result


def _sales(gstins) -> dict:
	"""{(gstin, period): {operator GSTIN: {"value", "first"}}} of sales through operators collecting TCS."""
	found = {}
	for row in frappe.db.sql(
		"""
		select company_gstin, date_format(posting_date, '%%m%%Y') as period, ecommerce_gstin,
			sum(base_net_total) as value, min(name) as first
		from `tabSales Invoice`
		where company = %(company)s and company_gstin in %(gstins)s and docstatus = 1
			and ifnull(ecommerce_gstin, '') != '' and ifnull(is_reverse_charge, 0) = 0 and posting_date >= %(start)s
		group by company_gstin, date_format(posting_date, '%%m%%Y'), ecommerce_gstin
		""",
		{"company": gst.site_company(), "gstins": list(gstins), "start": periods.to_date(gst.start_period())},
		as_dict=True,
	):  # fmt: skip
		found.setdefault((row.company_gstin, row.period), {})[row.ecommerce_gstin] = row
	return found


def table14(gstins) -> dict:
	"""{(gstin, GSTR-1 period): {"stale", "filed", "operators"}} of the stored GSTR-1 records: operators {etin: {books,
	filed}} from Table 14(a)'s per-operator split (sales/tables.py), {} when the record has no Table 14(a), None when
	it was worked out with no tables or before the split; filed: the record has the filed return's figures and its Table
	14(a) as filed is known operator by operator (filed_basis "documents"; a record with no Table 14(a), or worked out
	before the basis was kept, does not say so). Only Table 14(a)'s records carry their tables here."""
	from accounts_intelligence.gst.sales import gstr1, tables

	found = {}
	for r in frappe.db.sql(
		f"""
		select gstin, period, stale, filed is not null as filed, tables is not null as has_tables,
			case when tables like %(entry)s then tables end as tables
		from `tab{gstr1.DOCTYPE}`
		where return_type = %(type)s and gstin in %(gstins)s
		""",
		{"type": gstr1.RETURN_TYPE, "gstins": list(gstins), "entry": f'%"{tables.KEY_14A}"%'},
		as_dict=True,
	):  # fmt: skip
		operators, by_operator = ({} if r.has_tables else None), False
		if r.tables:
			entry = next((e for e in json.loads(r.tables) or [] if e.get("key") == tables.KEY_14A), None)
			if entry is not None:
				operators = {o["etin"]: o for o in entry["operators"]} if "operators" in entry else None
				by_operator = entry.get("filed_basis") == tables.DOCUMENTS
		found[(r.gstin, r.period)] = {"stale": bool(r.stale), "filed": bool(r.filed) and by_operator,
									  "operators": operators}  # fmt: skip
	return found


def work_out(gstins, today=None) -> list[dict]:
	"""Every row (GSTIN, period, kind) with what judges it."""
	gstins = list(gstins)
	if not gstins:
		return []
	today = getdate(today) if today else periods.today()
	on = gstr2a.switched_on()
	kinds = accounts()
	portal = _portal(gstins) if on else {}
	books = _books(gstins, kinds)
	sales = _sales(gstins)
	records = table14(gstins)
	got = gstr2a.downloads(gstins) if on else {}
	start = periods.key(gst.start_period())
	keys = (set(portal) | set(books) | {(g, p, "TCS") for g, p in sales}
			| {(g, p, "TCS") for (g, p), r in records.items() if r["operators"]})  # fmt: skip
	ctx = frappe._dict(on=on, got=got, kinds=kinds, portal=portal, books=books, sales=sales, records=records, today=today)
	rows = []
	with periods.cached():
		for gstin, period, kind in keys:
			if gstin not in gstins or not periods.is_valid(period) or periods.key(period) < start:
				continue
			rows.append(_row(ctx, gstin, period, kind))
	rows.sort(key=lambda r: (r["gstin"], periods.key(r["period"]), r["kind"]))
	return rows


def _row(ctx, gstin, period, kind) -> dict:
	on, got = ctx.on, ctx.got
	parties = ctx.portal.get((gstin, period, kind)) or {}
	known = on and (gstin, period) in got
	portal_heads = None
	if known:
		portal_heads = zero()
		for party in parties.values():
			add(portal_heads, party)
	booked = ctx.books.get((gstin, period, kind))
	own_accounts = ctx.kinds.get(kind)
	accounts_set = bool(own_accounts)
	by_head = accounts_set and all(own_accounts.values())
	books_heads = (heads(booked["heads"]) if booked else zero()) if by_head else None
	books_total = (booked["total"] if booked else 0.0) if accounts_set else None
	portal_total = flt(sum(portal_heads.values()), 2) if portal_heads is not None else None
	difference = None
	if portal_heads is not None and books_heads is not None:
		difference = add(heads(portal_heads), books_heads, -1)
	total = {
		"portal": portal_total,
		"books": books_total,
		"difference": flt(portal_total - books_total, 2) if portal_total is not None and books_total is not None else None,
	}
	operators = _operators(ctx, gstin, period, parties, known) if kind == "TCS" else []
	settled = gstr2a.downloaded_after(got, gstin, period, gstr2a.settled_on(period)) if on else None
	complete = gstr2a.downloaded_after(got, gstin, period, gstr2a.complete_on(period)) if on else None
	return {
		"gstin": gstin, "period": period, "kind": kind, "portal": portal_heads, "books": books_heads,
		"difference": difference, "total": total, "compared": "heads" if by_head or not accounts_set else "total",
		"accounts_set": accounts_set, "operators": operators, "settled": bool(settled), "complete": bool(complete),
		"downloaded_on": str(got[(gstin, period)]) if known else None,
		"first_document": min(p.first for p in parties.values()) if parties else None,
		"first_voucher": booked["first"] if booked else None,
	}  # fmt: skip


def months_of(gstin: str, return_period: str) -> list[str]:
	"""The months of a GSTR-1 period: itself, or a quarterly filer's quarter."""
	if periods.is_quarterly(gstin, return_period):
		return [periods.shift(return_period, -2), periods.shift(return_period, -1), return_period]
	return [return_period]


def _operators(ctx, gstin, period, parties, known) -> list[dict]:
	"""The TCS row's operators: sales and credit of the month, and Table 14(a) against GSTR-8 (on the GSTR-1 period's
	last month)."""
	sold = ctx.sales.get((gstin, period)) or {}
	rp = periods.return_period(gstin, period)
	compared = rp == period
	record = ctx.records.get((gstin, rp)) if compared else None
	split = (record or {}).get("operators") or {}
	months = months_of(gstin, rp)
	in_2a = {}  # {etin: (taxable, first document)} over the GSTR-1 period's months, when each is downloaded
	reported_known = compared and ctx.on and all((gstin, m) in ctx.got for m in months)
	if reported_known:
		for m in months:
			for etin, party in (ctx.portal.get((gstin, m, "TCS")) or {}).items():
				value, first = in_2a.get(etin, (0.0, None))
				in_2a[etin] = (flt(value + flt(party.taxable), 2), min(filter(None, (first, party.first))))
	settled = compared and ctx.on and all(
		gstr2a.downloaded_after(ctx.got, gstin, m, gstr2a.settled_on(m)) for m in months
	)  # fmt: skip
	tolerance = gst.tolerance()
	out = []
	for etin in sorted(set(sold) | {p for p in parties if p} | ({e for e in split if e} if compared else set())):
		credit = None
		if known:
			credit = flt(sum(flt(parties[etin][h]) for h in HEADS), 2) if etin in parties else 0.0
		books_14a, filed_14a = _table14_values(record, etin) if compared else (None, None)
		reported = (in_2a.get(etin) or (0.0, None))[0] if reported_known else None
		side = filed_14a if filed_14a is not None else books_14a
		difference = flt(reported - side, 2) if reported is not None and side is not None else None
		state = NOT_KNOWN if difference is None else (TIES if abs(difference) < tolerance else DIFFERS)
		out.append({
			"etin": etin, "sales_value": flt(sold[etin].value, 2) if etin in sold else 0.0, "credit": credit,
			"first_invoice": sold[etin].first if etin in sold else None, "books_14a": books_14a, "filed_14a": filed_14a,
			"reported": reported, "difference": difference, "state": state, "return_period": rp,
			"settled": bool(settled), "first_reported": (in_2a.get(etin) or (0.0, None))[1],
		})  # fmt: skip
	return out


def _table14_values(record, etin) -> tuple:
	"""(books_14a, filed_14a) of an operator from its GSTR-1 period's record (table14): the books not known while the
	record is missing, stale or not split per operator; the filed figure only once filed with its figures."""
	if not record or record["operators"] is None:
		return None, None
	own = record["operators"].get(etin)
	books = None if record["stale"] else flt((own or {}).get("books", {}).get("taxable"), 2)
	filed = None
	if record["filed"]:
		filed = flt(((own or {}).get("filed") or {}).get("taxable"), 2)
	return books, filed


def rows(gstin: str | None = None, today=None, period: str | None = None) -> list[dict]:
	"""api.tdstcs: every row of the company's GSTINs (or one), of every month (or one)."""
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	found = work_out(gstins, today)
	return [r for r in found if r["period"] == period] if period else found


def _reference(row) -> dict:
	if row["first_document"]:
		return {"reference_doctype": "GST Inward Supply", "reference_name": row["first_document"],
				"document": row["first_document"]}  # fmt: skip
	doctype, _sep, name = (row["first_voucher"] or "::").partition("::")
	if doctype and name:
		return {"reference_doctype": doctype, "reference_name": name}
	return _period_reference(row["gstin"], row["period"])


def _period_reference(gstin, period) -> dict:
	"""Neither a portal document nor a voucher: the period's GSTR-3B record (api.explain makes it when not there yet)."""
	from accounts_intelligence.gst.liability import gstr3b

	return {"reference_doctype": gstr3b.DOCTYPE, "reference_name": gstr3b.name_of(gstin, period)}


def _t3_reference(row, operator) -> dict:
	"""The operator's first GSTR-2A TCS document of the GSTR-1 period, else its first invoice of the month, else the
	period's GSTR-3B record; the operator's GSTIN as the document."""
	if operator["first_reported"]:
		found = {"reference_doctype": "GST Inward Supply", "reference_name": operator["first_reported"]}
	elif operator["first_invoice"]:
		found = {"reference_doctype": "Sales Invoice", "reference_name": operator["first_invoice"]}
	else:
		found = _period_reference(row["gstin"], periods.return_period(row["gstin"], row["period"]))
	return {**found, "document": operator["etin"]}


def _t1(row, tolerance):
	"""(portal ahead, books ahead) of a row that can be compared, else None."""
	if row["portal"] is None or not row["accounts_set"]:
		return None
	if row["compared"] == "heads":
		diff = row["difference"]
		return any(diff[h] >= tolerance for h in HEADS), any(-diff[h] >= tolerance for h in HEADS)
	diff = row["total"]["difference"]
	return diff >= tolerance, -diff >= tolerance


def issues(gstin: str | None = None, today=None, found=None) -> list[dict]:
	"""T1, T2 and T3 of the company's GSTINs (or one); found: the rows when already worked out."""
	if not gst.enabled() or not gstr2a.switched_on():
		return []
	from accounts_intelligence.gst.reversal.rule37 import section

	tolerance = gst.tolerance()
	out = []
	with periods.cached():
		for row in rows(gstin, today) if found is None else found:
			where = section(row["gstin"], periods.return_period(row["gstin"], row["period"]))
			judged = _t1(row, tolerance)
			if judged and ((judged[0] and row.get("complete")) or (judged[1] and row["settled"])):
				by_heads = row["compared"] == "heads"
				portal = heads_text(row["portal"]) if by_heads else f"{gst.money(row['total']['portal'])} in total"
				books = heads_text(row["books"]) if by_heads else f"{gst.money(row['total']['books'])} in total"
				if judged[0]:
					gap = "credit on the portal not in the books' receivable"
				else:
					gap = (f"receivable in the books not on the portal (GSTR-2A downloaded "
						   f"{getdate(row['downloaded_on']).strftime('%d %b %Y')})")  # fmt: skip
				out.append(issue(
					"T1", row["gstin"], row["period"],
					f"{row['kind']} credit of {row['period']} differs: portal {portal}, books {books}; {gap}.",
					"Book the credit against the customer / operator, or correct the receivable entries; ask the "
					f"{'deductor (GSTR-7)' if row['kind'] == 'TDS' else 'operator (GSTR-8)'} to correct its return if the "
					"portal is wrong.",
					TDSTCS, severity="red", section=where, amounts=row["difference"] if by_heads else None,
					**_reference(row),
				))  # fmt: skip
			for operator in row["operators"]:
				if operator["sales_value"] > 0 and operator["credit"] == 0 and row["settled"]:
					out.append(issue(
						"T2", row["gstin"], row["period"],
						f"Sales of {gst.money(operator['sales_value'])} through e-commerce operator {operator['etin']} in "
						f"{row['period']} carry no TCS credit in GSTR-2A (downloaded "
						f"{getdate(row['downloaded_on']).strftime('%d %b %Y')}): the operator has not reported them in "
						"GSTR-8, or under another GSTIN.",
						"Ask the operator to report them in GSTR-8; check the operator's GSTIN on the invoices.",
						TDSTCS, severity="amber", section=where, reference_doctype="Sales Invoice",
						reference_name=operator["first_invoice"],
					))  # fmt: skip
				if operator["state"] == DIFFERS and operator["settled"]:
					out.append(_t3(row, operator, where))
	return out


def _t3(row, operator, where) -> dict:
	filed = operator["filed_14a"] is not None
	rp = operator["return_period"]
	side = (f"GSTR-1 {rp} as filed, Table 14(a), {gst.money(operator['filed_14a'])}" if filed
			else f"Table 14(a) in the books (GSTR-1 {rp} not filed with its figures) {gst.money(operator['books_14a'])}")  # fmt: skip
	return issue(
		"T3", row["gstin"], rp,
		f"E-commerce operator {operator['etin']} reported net supplies of {gst.money(operator['reported'])} in GSTR-8 for "
		f"{rp}; {side}: difference {gst.money(operator['difference'])}.",
		"Correct Table 14(a) in the next GSTR-1 (Table 14A) or ask the operator to amend GSTR-8.",
		TDSTCS, severity="red" if filed else "amber", section=where, **_t3_reference(row, operator),
	)  # fmt: skip


def setup_items(gstins, today=None) -> list[dict]:
	"""D13: a GSTIN with TDS / TCS credits on the portal (from the start period) for a kind with no receivable account."""
	from accounts_intelligence.gst.missing import _item

	gstins = list(gstins)
	if not gstins:
		return []
	kinds = accounts()
	found = {}
	start = periods.key(gst.start_period())
	for row in frappe.db.sql(
		"""select distinct company_gstin, classification, sup_return_period from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and classification in %(kinds)s and is_downloaded_from_2a = 1""",
		{"gstins": gstins, "kinds": [k for k in KINDS if k not in kinds] or [""]},
		as_dict=True,
	):
		if not periods.is_valid(row.sup_return_period) or periods.key(row.sup_return_period) < start:
			continue
		kinds_found = found.setdefault(row.company_gstin, [])
		if row.classification not in kinds_found:
			kinds_found.append(row.classification)
	latest = periods.period_of(getdate(today) if today else periods.today())
	return [
		_item(
			"D13", gstin, latest,
			f"{' and '.join(sorted(missing))} credit{'s are' if len(missing) > 1 else ' is'} on the portal for {gstin}, "
			f"but no {' / '.join(sorted(missing))} receivable account is set: the books cannot be compared with it.",
			"Set the GST TDS / TCS Receivable Accounts in Accounts Intelligence Settings.",
		)
		for gstin, missing in found.items()
	]  # fmt: skip
