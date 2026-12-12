"""TDS / TCS credits received (spec round 2, sections 2.8 and 4 T1, T2; area "tdstcs").

TDS: a government buyer deducts tax from what it pays the company (CGST Act section 51) and reports it in GSTR-7. TCS:
an e-commerce operator collects tax on the company's sales through it (section 52) and reports them in GSTR-8. Both
reach the company as credit on the portal, and GSTR-2A carries them: India Compliance's GST Inward Supply rows of
classification TDS / TCS (supplier_gstin is the deductor's / operator's GSTIN, sup_return_period the period).

Per GSTIN, period (month) and kind, from the start period:
	portal     the period's GSTR-2A rows of the kind, per head; None while GSTR-2A is off or the period not downloaded
	books      debits in the period to the kind's receivable accounts (Accounts Intelligence Settings, GST TDS / TCS
	           Receivable Accounts) in GL entries of the GSTIN, per head when every account of the kind names its head
	           ("compared": "heads"), else the total only ("compared": "total": books / difference per head are None and
	           "total" carries the figures); None when the kind has no account (accounts_set false)
	operators  (TCS) each operator: the taxable value of the period's sales through it (Sales Invoices with an
	           e-commerce GSTIN, not reverse charge: under section 9(5) the operator pays the tax and collects none)
	           and its TCS credit on the portal (None when the portal is not known)
T1 red    the portal more than the books beyond the tolerance (on a head, or on the total), from a GSTR-2A of the period
          downloaded after it was complete (gstr2a.complete_on: not one downloaded mid-month); the books more than the
          portal only from one downloaded after it settled (gstr2a.settled_on): a deductor filing late is not taken
          as a credit that never came
T2 amber  sales through an operator in a period with no TCS credit of that operator for it, judged from a GSTR-2A of
          the period downloaded after it settled (two months on at least); one per GSTIN, period and operator
D13       (missing.py) credits on the portal (from the start period) of a kind with no receivable account set: the
          books cannot be compared
A company with no TDS / TCS credit, receivable booked or e-commerce sale has no rows and no issue.
"""

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.other import HEADS, TDSTCS, add, gstr2a, heads, heads_text, issue, zero

CHILD = "Accounts Intelligence GST TDS TCS Account"
KINDS = ("TDS", "TCS")
HEAD_OF = {"IGST": "igst", "CGST": "cgst", "SGST": "sgst", "Cess": "cess"}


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
	"""{(gstin, period, kind): {party GSTIN: row with heads and its first document}}."""
	found = {}
	for row in frappe.db.sql(
		"""
		select company_gstin, classification, sup_return_period, supplier_gstin, min(name) as first,
			sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess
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
	got = gstr2a.downloads(gstins) if on else {}
	start = periods.key(gst.start_period())
	keys = set(portal) | set(books) | {(g, p, "TCS") for g, p in sales}
	rows = []
	for gstin, period, kind in keys:
		if gstin not in gstins or not periods.is_valid(period) or periods.key(period) < start:
			continue
		rows.append(_row(gstin, period, kind, on, got, kinds.get(kind), portal, books, sales, today))
	rows.sort(key=lambda r: (r["gstin"], periods.key(r["period"]), r["kind"]))
	return rows


def _row(gstin, period, kind, on, got, own_accounts, portal, books, sales, today) -> dict:
	parties = portal.get((gstin, period, kind)) or {}
	known = on and (gstin, period) in got
	portal_heads = None
	if known:
		portal_heads = zero()
		for party in parties.values():
			add(portal_heads, party)
	booked = books.get((gstin, period, kind))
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
	operators = []
	if kind == "TCS":
		sold = sales.get((gstin, period)) or {}
		for etin in sorted(set(sold) | {p for p in parties if p}):
			credit = None
			if known:
				credit = flt(sum(flt(parties[etin][h]) for h in HEADS), 2) if etin in parties else 0.0
			operators.append({"etin": etin, "sales_value": flt(sold[etin].value, 2) if etin in sold else 0.0,
							  "credit": credit, "first_invoice": sold[etin].first if etin in sold else None})  # fmt: skip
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


def rows(gstin: str | None = None, today=None) -> list[dict]:
	"""api.tdstcs: every row of the company's GSTINs (or one)."""
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	return work_out(gstins, today)


def _reference(row) -> dict:
	if row["first_document"]:
		return {"reference_doctype": "GST Inward Supply", "reference_name": row["first_document"],
				"document": row["first_document"]}  # fmt: skip
	doctype, _sep, name = (row["first_voucher"] or "::").partition("::")
	if doctype and name:
		return {"reference_doctype": doctype, "reference_name": name}
	# neither a portal document nor a voucher: the period's GSTR-3B record (api.explain makes it when not there yet)
	from accounts_intelligence.gst.liability import gstr3b

	return {"reference_doctype": gstr3b.DOCTYPE, "reference_name": gstr3b.name_of(row["gstin"], row["period"])}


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
	"""T1 and T2 of the company's GSTINs (or one); found: the rows when already worked out."""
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
	return out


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
