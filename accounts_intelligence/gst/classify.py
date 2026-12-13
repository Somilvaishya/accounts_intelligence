"""Classification of supplies (round 6, owner point 7, comparison U6): the books of a return period split by type, and
the branch transfers between the company's own GSTINs matched sender against receiver. Nothing here writes.

By type (Compare, group_by "type"): every item line of the period's documents (posting date in the return period's
months, opening entries left out) is of one type, the first that applies, so the types add up to the books:

	purchases  branch_in        the supplier's GSTIN carries the company's PAN (another registration of the company)
	           import           imports of goods: a Bill of Entry (its tax; its taxable value only when it is not
	                            linked to a purchase invoice line, which carries the goods' value), or a goods line of
	                            a supplier of GST category Overseas or SEZ
	           import_services  a services line of a supplier of GST category Overseas or SEZ (imports of services,
	                            paid under reverse charge; an SEZ unit's services)
	           rcm              a reverse-charge bill of a registered supplier (with a GSTIN)
	           rcm_unregistered a reverse-charge bill of a supplier with no GSTIN
	           capital_goods    the line's item is a fixed asset
	           services       the line's HSN / SAC starts with 99 (SAC); with no HSN, an item that is not a stock item
	           goods          every other line
	sales      branch_out     the customer's GSTIN carries the company's PAN
	           export         a customer of GST category Overseas
	           sez            a customer of GST category SEZ
	           exempt         the line's GST treatment is Nil-Rated, Exempted or Non-GST
	           services, goods  as for purchases
Each type has the books' taxable value and tax per head, and the portal's side where the portal tells the type:
GSTR-2B (every document of the period's GSTR-2B: a supplier GSTIN of the company's PAN, IMPG / IMPGSEZ — imports of
goods only —, reverse charge — registered suppliers only) and the filed GSTR-1 as downloaded (a customer GSTIN of the
company's PAN, exports, SEZ, nil-rated / exempt / non-GST), so each is compared like with like; GSTR-2B and GSTR-1 do
not say goods, services or capital goods (portal None; totals.portal_not_typed). Imports of services and reverse charge
from unregistered suppliers have no GSTR-2B document at all, an SEZ unit's services are in its B2B part (not typed):
those rows have no portal side either and say "not in GSTR-2B" (why), never an amber gap. Every figure drills to its
documents (breakup "compare.type") and adds up.

Branch transfers (branch_transfers): per pair of the company's GSTINs (sender, receiver) and month, the sender's sales
invoices to the receiver against the receiver's purchase invoices from the sender. A bill matches the sales invoice
it names: India Compliance's inter-company reference, else its bill number equal to the invoice number (letters and
digits, any case), else the only invoice of the pair with the same value (within the tolerance) within 7 days. The
difference sent − booked is explained by lines (each drillable): booked for a different amount, booked in another
month, not booked, sent in another month, booked with no sender invoice.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_months, cint, date_diff, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, red, tieout

INWARD = "GST Inward Supply"
HEADS = ("igst", "cgst", "sgst", "cess")
KEYS = ("taxable", *HEADS)
TYPES = {
	"purchases": ("goods", "services", "capital_goods", "branch_in", "rcm", "rcm_unregistered", "import", "import_services"),
	"sales": ("goods", "services", "branch_out", "exempt", "export", "sez"),
}
LABELS = {
	"goods": "Goods", "services": "Services", "capital_goods": "Capital goods", "branch_in": "Branch transfers in",
	"rcm": "Reverse charge, registered suppliers", "rcm_unregistered": "Reverse charge, unregistered suppliers",
	"import": "Imports of goods", "import_services": "Imports of services and SEZ services",
	"branch_out": "Branch transfers out",
	"exempt": "Nil-rated, exempt and non-GST", "export": "Exports", "sez": "Supplies to SEZ",
}  # fmt: skip
OVERSEAS, SEZ = "Overseas", "SEZ"
EXEMPT = ("Nil-Rated", "Exempted", "Non-GST")
IMPORTS = ("IMPG", "IMPGSEZ")
GSTR1_TYPES = {
	"Export With Payment of Tax": "export",
	"Export Without Payment of Tax": "export",
	"SEZ With Payment of Tax": "sez",
	"SEZ Without Payment of Tax": "sez",
	"Nil-Rated, Exempted, Non-GST": "exempt",
}
PORTAL_NAME = {"purchases": "GSTR-2B", "sales": "GSTR-1"}
MATCH_DAYS = 7
WINDOW_MONTHS = 12  # a branch transfer's other side is looked for this many months either side


def _zero() -> dict:
	return dict.fromkeys(KEYS, 0.0)


def _add(target: dict, values, sign=1) -> dict:
	for k in KEYS:
		target[k] = flt(flt(target.get(k)) + sign * flt((values or {}).get(k)), 2)
	return target


def _shown(values) -> dict:
	"""taxable, heads, tax and value (taxable + tax) of a figure."""
	out = {k: flt((values or {}).get(k), 2) for k in KEYS}
	out["tax"] = flt(sum(out[h] for h in HEADS), 2)
	out["value"] = flt(out["taxable"] + out["tax"], 2)
	return out


def _pan() -> str | None:
	return gst.company_pan(gst.site_company())


def is_branch(party_gstin, gstin, pan) -> bool:
	"""The counter-party is another registration of the company: its GSTIN carries the company's PAN."""
	party = (party_gstin or "").strip().upper()
	return bool(pan and party and party != gstin and gst._pan_of(party) == pan)


def _service(line) -> bool:
	hsn = (line.get("gst_hsn_code") or "").strip()
	if hsn:
		return hsn.startswith("99")
	return not cint(line.get("is_stock_item"))


def purchase_type(line, gstin, pan) -> str:
	if is_branch(line.party_gstin, gstin, pan):
		return "branch_in"
	if line.doctype == "Bill of Entry":
		return "import"
	if line.gst_category in (OVERSEAS, SEZ):
		return "import_services" if _service(line) else "import"
	if cint(line.is_reverse_charge):
		return "rcm" if (line.party_gstin or "").strip() else "rcm_unregistered"
	if cint(line.is_fixed_asset):
		return "capital_goods"
	return "services" if _service(line) else "goods"


def sales_type(line, gstin, pan) -> str:
	if is_branch(line.party_gstin, gstin, pan):
		return "branch_out"
	if line.gst_category == OVERSEAS:
		return "export"
	if line.gst_category == SEZ:
		return "sez"
	if line.gst_treatment in EXEMPT:
		return "exempt"
	return "services" if _service(line) else "goods"


# ── the books' lines ────────────────────────────────────────────────────────


def _bounds(gstin, period) -> tuple:
	months = tieout.months(gstin, period)
	return periods.to_date(months[0]), get_last_day(periods.to_date(months[-1])), months


AMOUNTS = """item.taxable_value as taxable, item.igst_amount as igst, item.cgst_amount as cgst, item.sgst_amount as sgst,
	ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess"""


def purchase_lines(gstin, period) -> list:
	start, end, _months = _bounds(gstin, period)
	args = {"gstin": gstin, "company": gst.site_company(), "start": start, "end": end}
	lines = frappe.db.sql(
		f"""
		select 'Purchase Invoice' as doctype, pi.name, pi.posting_date, pi.bill_no as document_no,
			pi.supplier_name as party, pi.supplier_gstin as party_gstin, pi.gst_category, pi.is_reverse_charge,
			item.gst_hsn_code, item.is_fixed_asset, ifnull(i.is_stock_item, 0) as is_stock_item, {AMOUNTS}
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` i on i.name = item.item_code
		where pi.company_gstin = %(gstin)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.posting_date between %(start)s and %(end)s and ifnull(pi.is_opening, 'No') != 'Yes'
		order by pi.posting_date, pi.name, item.idx
		""",
		args,
		as_dict=True,
	)  # fmt: skip
	lines += frappe.db.sql(
		"""
		select 'Bill of Entry' as doctype, boe.name, boe.posting_date, boe.bill_of_entry_no as document_no,
			null as party, null as party_gstin, 'Overseas' as gst_category, 0 as is_reverse_charge, item.gst_hsn_code,
			ifnull(i.is_fixed_asset, 0) as is_fixed_asset, ifnull(i.is_stock_item, 0) as is_stock_item,
			case when ifnull(item.pi_detail, '') = '' then item.taxable_value else 0 end as taxable,
			item.igst_amount as igst, 0 as cgst, 0 as sgst,
			ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess
		from `tabBill of Entry` boe
		join `tabBill of Entry Item` item on item.parent = boe.name and item.parenttype = 'Bill of Entry'
		left join `tabItem` i on i.name = item.item_code
		where boe.company_gstin = %(gstin)s and boe.company = %(company)s and boe.docstatus = 1
			and boe.posting_date between %(start)s and %(end)s
		order by boe.posting_date, boe.name, item.idx
		""",
		args,
		as_dict=True,
	)
	return lines


def sales_lines(gstin, period) -> list:
	start, end, _months = _bounds(gstin, period)
	return frappe.db.sql(
		f"""
		select 'Sales Invoice' as doctype, si.name, si.posting_date, si.name as document_no, si.customer_name as party,
			si.billing_address_gstin as party_gstin, si.gst_category, item.gst_treatment, item.gst_hsn_code,
			ifnull(i.is_stock_item, 0) as is_stock_item, {AMOUNTS}
		from `tabSales Invoice` si
		join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
		left join `tabItem` i on i.name = item.item_code
		where si.company_gstin = %(gstin)s and si.docstatus = 1 and si.posting_date between %(start)s and %(end)s
			and ifnull(si.is_opening, 'No') != 'Yes'
		order by si.posting_date, si.name, item.idx
		""",
		{"gstin": gstin, "start": start, "end": end},
		as_dict=True,
	)  # fmt: skip


def _matches(needle, party, party_gstin) -> bool:
	needle = (needle or "").strip().lower()
	return not needle or needle == (party_gstin or "").lower() or needle in (party or "").lower()


def books_parts(kind, gstin, period, supplier=None) -> dict:
	"""{type: {(doctype, name): part}} of one GSTIN's return period: each document's lines of the type summed."""
	pan = _pan()
	lines = purchase_lines(gstin, period) if kind == "purchases" else sales_lines(gstin, period)
	type_of = purchase_type if kind == "purchases" else sales_type
	found = {t: {} for t in TYPES[kind]}
	for line in lines:
		if not _matches(supplier, line.party, line.party_gstin):
			continue
		part = found[type_of(line, gstin, pan)].setdefault(
			(line.doctype, line.name),
			{"doctype": line.doctype, "name": line.name, "date": line.posting_date, "document_no": line.document_no,
			 "party": line.party, "party_gstin": line.party_gstin, **_zero()},
		)  # fmt: skip
		for k in KEYS:  # summed unrounded (raw): a type's figure is its documents' unrounded sum, rounded once
			part[k] += flt(line.get(k))
	for parts in found.values():
		for part in parts.values():
			part["raw"] = {k: part[k] for k in KEYS}
			part.update({k: flt(part[k], 2) for k in KEYS})
	return found


# ── the portal's side ───────────────────────────────────────────────────────


def gstr2b_parts(gstin, period, supplier=None) -> dict | None:
	"""{type or None (not typed): [document]} of the period's GSTR-2B documents; None until the GSTR-2B of each of its
	months is downloaded (compare.gstr2b_state)."""
	from accounts_intelligence.gst import compare

	pan, months = _pan(), tieout.months(gstin, period)
	if compare.gstr2b_state(gstin, months)[0]:
		return None
	found = {}
	for d in frappe.get_all(INWARD, filters={"company_gstin": gstin, "is_downloaded_from_2b": 1, "return_period_2b": ["in", months]},
							fields=["name", "bill_no", "bill_date", "supplier_name", "supplier_gstin", "classification",
									"doc_type", "is_reverse_charge", "taxable_value", *HEADS],
							order_by="bill_date, name"):  # fmt: skip
		if not _matches(supplier, d.supplier_name, d.supplier_gstin):
			continue
		if is_branch(d.supplier_gstin, gstin, pan):
			kind = "branch_in"
		elif d.classification in IMPORTS:
			kind = "import"
		elif cint(d.is_reverse_charge):
			kind = "rcm"
		else:
			kind = None
		sign = -1 if d.doc_type in red.CREDIT_NOTES else 1
		found.setdefault(kind, []).append({"doctype": INWARD, "name": d.name, "date": d.bill_date, "document_no": d.bill_no,
										   "party": d.supplier_name, "party_gstin": d.supplier_gstin,
										   "taxable": flt(sign * flt(d.taxable_value), 2), **red.signed(d)})  # fmt: skip
	return found


def gstr1_parts(gstin, period, supplier=None) -> dict | None:
	"""{type or None: [document]} of the filed GSTR-1 as downloaded; None when it is not."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	if gstr1.row_of(gstin, period)["status"] not in (gstr1.TIES, gstr1.DIFFERS, gstr1.NOT_COMPUTED):
		return None
	log = frappe.db.get_value(gstr1.IC_LOG, gstr1.log_name(gstin, period), ["name", "filed"], as_dict=True)
	data = gstr1.attached_json(log.name) if log and log.filed else None
	if not data:
		return None
	pan, found = _pan(), {}
	for r in breakup.gstr1_docs(data, None):
		if not _matches(supplier, r.get("party"), r.get("party_gstin")):
			continue
		kind = "branch_out" if is_branch(r.get("party_gstin"), gstin, pan) else GSTR1_TYPES.get(r.get("note"))
		found.setdefault(kind, []).append({"doctype": r["doctype"], "name": r["name"], "date": r.get("date"),
										   "document_no": r.get("document_no"), "party": r.get("party"),
										   "party_gstin": r.get("party_gstin"), **{k: r.get(k) for k in KEYS}})  # fmt: skip
	return found


def portal_parts(kind, gstin, period, supplier=None) -> dict | None:
	return gstr2b_parts(gstin, period, supplier) if kind == "purchases" else gstr1_parts(gstin, period, supplier)


# ── by type ─────────────────────────────────────────────────────────────────


def _gstins(gstin) -> list[str]:
	from accounts_intelligence.gst import compare

	return compare.return_gstins(gstin)


def worked_out(kind, gstins, period, supplier=None) -> dict:
	"""{"books": {type: [document part]}, "portal": {type or None: [document]} | None (not known for every GSTIN)}."""
	books = {t: [] for t in TYPES[kind]}
	portal, known = {}, True
	with periods.cached():
		for g in gstins:
			rp = periods.return_period(g, period)
			for t, parts in books_parts(kind, g, rp, supplier).items():
				books[t] += [{**p, "gstin": g, "type": t} for p in parts.values()]
			found = portal_parts(kind, g, rp, supplier)
			if found is None:
				known = False
				continue
			for t, docs in found.items():
				portal.setdefault(t, []).extend(docs)
	return {"books": books, "portal": portal if known and gstins else None}


def _sum(docs) -> dict:
	"""The documents' figure: their unrounded amounts (raw) where they carry them, rounded once (India Compliance's
	reports sum the same way)."""
	total = dict.fromkeys(KEYS, 0.0)
	for d in docs:
		values = d.get("raw") or d
		for k in KEYS:
			total[k] += flt(values.get(k))
	return {k: flt(v, 2) for k, v in total.items()}


def _total(by_type_docs: dict) -> dict:
	"""The column total: the sum of each type's figure as shown (each rounded once), so the rows add up to it."""
	total = _zero()
	for docs in by_type_docs.values():
		_add(total, _sum(docs))
	return total


def by_type(kind, gstin=None, period=None, supplier=None) -> dict:
	"""Compare's "By type" (module docstring): the compare response with one row per type and totals."""
	from accounts_intelligence.gst import breakup, compare

	if kind not in TYPES:
		frappe.throw(_("{0} cannot be grouped by type: purchases or sales.").format(kind))
	gstins = _gstins(gstin)
	data = worked_out(kind, gstins, period, supplier)
	portal = data["portal"]
	tolerance = gst.tolerance()

	def drill(side, type_):
		return breakup.drill("compare.type", gstin or "", period, kind=kind, type=type_, side=side, supplier=supplier)

	rows = []
	for t in TYPES[kind]:
		docs = data["books"][t]
		erp = _shown(_sum(docs))
		side = None
		if portal is not None and t in PORTAL_TYPES[kind]:
			side = _shown(_sum(portal.get(t, [])))
		gap = flt(erp["tax"] - side["tax"], 2) if side else None
		tone = "amber" if gap is not None and abs(gap) >= tolerance else "ok"
		why = f"Books and {PORTAL_NAME[kind]} differ by {gst.money(gap)} tax." if tone == "amber" else NOT_IN_PORTAL.get(t)
		rows.append({
			"key": t, "type": t, "label": LABELS[t], "documents": len({(d["doctype"], d["name"]) for d in docs}),
			"erp": erp, "portal": side, "gap": gap, "tone": tone, "why": why,
			"drill": {"erp": drill("erp", t), "portal": drill("portal", t) if side else None},
		})  # fmt: skip
	totals = {"erp": _shown(_total(data["books"])), "portal": None, "portal_not_typed": None,
			  "drill": {"erp": drill("erp", "all"), "portal": None, "portal_not_typed": None}}  # fmt: skip
	note = None
	if portal is not None:
		totals["portal"] = _shown(_total(portal))
		totals["portal_not_typed"] = _shown(_sum(portal.get(None, [])))
		totals["drill"].update(portal=drill("portal", "all"), portal_not_typed=drill("portal", "not_typed"))
		note = (f"{PORTAL_NAME[kind]} does not say goods, services or capital goods: their part of it is in "
				"totals.portal_not_typed.")  # fmt: skip
	elif kind == "sales":
		note = "GSTR-1 of the period is not filed, or its filed data is not downloaded: its side is not known."
	else:
		note = "GSTR-2B of the period is not downloaded (or not out yet): its side is not known."
	return {"kind": kind, "period": period, "scope": "period", "scope_label": compare.scope_label(period, "period"),
			"gstins": gstins, "group_by": "type", "rows": rows,
			"counts": {"all": len(rows), "matched": sum(1 for r in rows if r["tone"] == "ok"),
					   "gaps": sum(1 for r in rows if r["tone"] != "ok"), "by_status": {}},
			"truncated": False, "note": note, "totals": totals}  # fmt: skip


PORTAL_TYPES = {"purchases": ("branch_in", "import", "rcm"), "sales": ("branch_out", "exempt", "export", "sez")}
# types with no portal side of their kind: said on the row, never a gap
NOT_IN_PORTAL = {
	"rcm_unregistered": "Not in GSTR-2B: an unregistered supplier files no return, so reverse charge on its supplies has "
	"no GSTR-2B document (3.1(d) and 4(A)(3) come from the books).",
	"import_services": "Not in GSTR-2B as imports: imports of services are paid under reverse charge with no supplier "
	"document (4(A)(2) comes from the books); an SEZ unit's services are in GSTR-2B as B2B documents, under the total "
	"not typed.",
}


def figure(ask) -> dict:
	"""breakup "compare.type": the documents of one type (or "all", or the portal's "not_typed") on one side (erp,
	portal), each with its part of the figure (kind, type, side, supplier in extra)."""
	from accounts_intelligence.gst import breakup

	a = ask.args
	kind, type_, side = a.get("kind") or "purchases", a.get("type") or "all", a.get("side") or "erp"
	if kind not in TYPES or side not in ("erp", "portal") or type_ not in (*TYPES[kind], "all", "not_typed"):
		frappe.throw(_("{0} {1} {2} is not a figure of the classification.").format(kind, type_, side))
	data = worked_out(kind, ask.gstins, ask.period, a.get("supplier"))
	if side == "erp":
		wanted = {t: found for t, found in data["books"].items() if type_ in ("all", t)}
	else:
		if data["portal"] is None:
			frappe.throw(_("{0} of {1} is not here: there is nothing to break up.").format(PORTAL_NAME[kind], ask.period))
		key = None if type_ == "not_typed" else type_
		wanted = {t: found for t, found in data["portal"].items() if type_ == "all" or t == key}
	docs = [d for found in wanted.values() for d in found]
	rows = []
	for d in docs:
		row = breakup.row(d["doctype"], d["name"], d.get("date"), d, LABELS.get(d.get("type")) if type_ == "all" else None,
						  party=d.get("party"), party_gstin=d.get("party_gstin"), document_no=d.get("document_no"))  # fmt: skip
		if d.get("raw"):
			row["raw"] = d["raw"]  # the breakup works out each document's rounding from it
		rows.append(row)
	label = LABELS.get(type_) or ("not typed" if type_ == "not_typed" else "all types")
	return {"total": _total(wanted), "rows": rows, "source": breakup.BOOKS if side == "erp" else breakup.PORTAL,
			"title": f"{'Purchases' if kind == 'purchases' else 'Sales'} by type: {label}, "
					 f"{'books' if side == 'erp' else PORTAL_NAME[kind]}"}  # fmt: skip


# ── branch transfers ────────────────────────────────────────────────────────


def _norm(number) -> str:
	return re.sub(r"[^A-Z0-9]", "", str(number or "").upper())


def _amounts(doctype, names) -> dict:
	"""{document: taxable and heads of its items}."""
	if not names:
		return {}
	found = {}
	for r in frappe.db.sql(
		f"""select item.parent, sum(item.taxable_value) as taxable, sum(item.igst_amount) as igst,
		sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
		sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tab{doctype} Item` item where item.parenttype = %(doctype)s and item.parent in %(names)s group by item.parent""",
		{"doctype": doctype, "names": list(names)},
		as_dict=True,
	):  # fmt: skip
		found[r.parent] = {k: flt(r[k], 2) for k in KEYS}
	return found


def _documents(own, pan, start, end, sender=None, receiver=None) -> tuple[list, list]:
	"""([sales invoice], [purchase invoice]) between GSTINs of the company's PAN posted from start to end: sales
	invoices of an own GSTIN to another GSTIN of the PAN, purchase invoices of an own GSTIN from one."""
	cond_si, cond_pi = "", ""
	args = {"own": list(own) or [""], "pan": pan, "start": start, "end": end, "sender": sender, "receiver": receiver}
	if sender:
		cond_si += " and si.company_gstin = %(sender)s"
		cond_pi += " and pi.supplier_gstin = %(sender)s"
	if receiver:
		cond_si += " and si.billing_address_gstin = %(receiver)s"
		cond_pi += " and pi.company_gstin = %(receiver)s"
	sis = frappe.db.sql(
		f"""
		select si.name, si.posting_date, si.company_gstin as sender, upper(si.billing_address_gstin) as receiver,
			si.customer_name as party
		from `tabSales Invoice` si
		where si.docstatus = 1 and si.company_gstin in %(own)s and substr(upper(si.billing_address_gstin), 3, 10) = %(pan)s
			and upper(si.billing_address_gstin) != si.company_gstin and si.posting_date between %(start)s and %(end)s
			and ifnull(si.is_opening, 'No') != 'Yes' {cond_si}
		order by si.posting_date, si.name
		""",
		args,
		as_dict=True,
	)  # fmt: skip
	pis = frappe.db.sql(
		f"""
		select pi.name, pi.posting_date, upper(pi.supplier_gstin) as sender, pi.company_gstin as receiver, pi.bill_no,
			pi.bill_date, pi.inter_company_invoice_reference as reference, pi.supplier_name as party
		from `tabPurchase Invoice` pi
		where pi.docstatus = 1 and pi.company_gstin in %(own)s and substr(upper(pi.supplier_gstin), 3, 10) = %(pan)s
			and upper(pi.supplier_gstin) != pi.company_gstin and pi.posting_date between %(start)s and %(end)s
			and ifnull(pi.is_opening, 'No') != 'Yes' {cond_pi}
		order by pi.posting_date, pi.name
		""",
		args,
		as_dict=True,
	)  # fmt: skip
	si_amounts, pi_amounts = _amounts("Sales Invoice", [s.name for s in sis]), _amounts("Purchase Invoice", [p.name for p in pis])
	for s in sis:
		s.update(si_amounts.get(s.name) or _zero())
	for p in pis:
		p.update(pi_amounts.get(p.name) or _zero())
	return sis, pis


def _value(d) -> float:
	return flt(sum(flt(d.get(k)) for k in KEYS), 2)


def match(sis, pis, tolerance) -> dict:
	"""{purchase invoice: sales invoice} of one pair: the inter-company reference, else the bill number, else the only
	invoice of the same value within MATCH_DAYS days."""
	by_name = {s.name: s for s in sis}
	by_number = {}
	for s in sis:
		by_number.setdefault(_norm(s.name), []).append(s)
	matched, used = {}, set()
	for p in pis:
		s = by_name.get(p.reference) if p.reference else None
		if not s:
			s = next((c for c in by_number.get(_norm(p.bill_no), []) if c.name not in used), None) if p.bill_no else None
		if s and s.name not in used:
			matched[p.name] = s
			used.add(s.name)
	for p in pis:
		if p.name in matched:
			continue
		near = [s for s in sis if s.name not in used and abs(_value(s) - _value(p)) < tolerance
				and abs(date_diff(s.posting_date, p.bill_date or p.posting_date)) <= MATCH_DAYS]  # fmt: skip
		if len(near) == 1:
			matched[p.name] = near[0]
			used.add(near[0].name)
	return matched


LINES = (
	("amount_differs", "Booked for a different amount", 1),
	("booked_other_month", "Sent this month, booked in another month", 1),
	("not_booked", "Sent, not booked by the receiver", 1),
	("sent_other_month", "Booked this month, sent in another month", -1),
	("no_sender_invoice", "Booked with no sender invoice", -1),
)


def _doc(d, doctype, **extra) -> dict:
	return {"doctype": doctype, "name": d.name, "date": str(d.posting_date), "document_no": d.get("bill_no") or d.name,
			**{k: flt(d.get(k), 2) for k in KEYS}, "value": _value(d), **extra}  # fmt: skip


def pair_of(period, sender, receiver, own, pan, tolerance, window=None) -> dict:
	"""One pair's month (module docstring). window: (sales invoices, purchase invoices) of the pair around the month,
	when already read."""
	start, end = periods.to_date(period), get_last_day(periods.to_date(period))
	sis, pis = window or _documents(own, pan, add_months(start, -WINDOW_MONTHS), add_months(end, WINDOW_MONTHS), sender, receiver)
	in_month = lambda d: start <= getdate(d.posting_date) <= end  # noqa: E731
	matched = match(sis, pis, tolerance)
	booked_as = {s.name: p for p in pis for s in [matched.get(p.name)] if s}
	sent = [s for s in sis if in_month(s)]
	booked = [p for p in pis if in_month(p)]
	lines = {key: [] for key, _label, _sign in LINES}
	pairs_in_month = 0
	for s in sent:
		p = booked_as.get(s.name)
		if not p:
			lines["not_booked"].append(_doc(s, "Sales Invoice"))
		elif not in_month(p):
			lines["booked_other_month"].append(_doc(s, "Sales Invoice", booked_as=p.name,
													 booked_in=periods.period_of(p.posting_date)))  # fmt: skip
		else:
			pairs_in_month += 1
			diff = {k: flt(flt(s.get(k)) - flt(p.get(k)), 2) for k in KEYS}
			if any(abs(v) >= 0.005 for v in diff.values()):
				lines["amount_differs"].append({**_doc(frappe._dict({**s, **diff}), "Sales Invoice"), "booked_as": p.name,
												"booked_value": _value(p), "sent_value": _value(s)})  # fmt: skip
	for p in booked:
		s = matched.get(p.name)
		if not s:
			lines["no_sender_invoice"].append(_doc(p, "Purchase Invoice"))
		elif not in_month(s):
			lines["sent_other_month"].append(_doc(p, "Purchase Invoice", sent_as=s.name, sent_in=periods.period_of(s.posting_date)))
	receives = receiver in own
	out = {"sender": sender, "receiver": receiver, "receiver_books": receives,
		   "sent": {**_shown(_sum(sent)), "count": len(sent)},
		   "booked": {**_shown(_sum(booked)), "count": len(booked)} if receives else None, "matched": pairs_in_month}  # fmt: skip
	out["difference"] = _shown({k: flt(out["sent"][k] - (out["booked"] or {}).get(k, 0), 2) for k in KEYS}) if receives else None
	out["lines"] = []
	for key, label, sign in LINES:
		docs = lines[key]
		if not docs:
			continue
		amounts = _shown({k: sign * sum(d[k] for d in docs) for k in KEYS})
		out["lines"].append({"key": key, "label": label, **amounts, "count": len(docs), "documents": docs})
	out["tone"] = "ok" if receives and abs(out["difference"]["value"]) < tolerance else "amber"
	out["why"] = None if receives else _(
		"{0} is not a GSTIN of this company's books: what it booked is not known here."
	).format(receiver)
	return out


def branch_transfers(period: str, gstin: str | None = None) -> dict:
	"""api.branch_transfers: {"period", "gstins", "pairs": [pair], "totals": {"sent", "booked", "difference"}} — every
	pair of the company's GSTINs with a transfer sent or booked in the month (gstin: the pairs it sends or receives)."""
	from accounts_intelligence.gst import breakup

	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	pan, own = _pan(), gst.company_gstins(gst.site_company())
	result = {"period": period, "gstins": own, "pairs": [], "totals": {"sent": _shown(None), "booked": _shown(None),
																	   "difference": _shown(None)}}  # fmt: skip
	if not pan or not gst.enabled():
		return result
	tolerance = gst.tolerance()
	start, end = periods.to_date(period), get_last_day(periods.to_date(period))
	sis, pis = _documents(own, pan, add_months(start, -WINDOW_MONTHS), add_months(end, WINDOW_MONTHS))
	in_month = lambda d: start <= getdate(d.posting_date) <= end  # noqa: E731
	pairs = sorted({(d.sender, d.receiver) for d in [*sis, *pis] if in_month(d)})
	if gstin:
		pairs = [p for p in pairs if gstin in p]
	for sender, receiver in pairs:
		window = ([s for s in sis if (s.sender, s.receiver) == (sender, receiver)],
				  [p for p in pis if (p.sender, p.receiver) == (sender, receiver)])  # fmt: skip
		pair = pair_of(period, sender, receiver, own, pan, tolerance, window)
		extra = {"receiver": receiver}
		pair["drill"] = {key: breakup.drill(f"branch.{key}", sender, period, **extra) for key in ("sent", "booked", "difference")}
		if not pair["receiver_books"]:
			pair["drill"]["booked"] = pair["drill"]["difference"] = None
		for line in pair["lines"]:
			line["drill"] = breakup.drill("branch.line", sender, period, receiver=receiver, line=line["key"])
		result["pairs"].append(pair)
		for key in ("sent", "booked", "difference"):
			_add(result["totals"][key], pair[key])
	result["totals"] = {k: _shown(v) for k, v in result["totals"].items()}
	return result


def branch_figure(ask, what) -> dict:
	"""breakup "branch.sent" / "branch.booked" / "branch.difference" / "branch.line" of one pair (gstin: the sender;
	receiver, line in extra)."""
	from accounts_intelligence.gst import breakup

	receiver = (ask.args.get("receiver") or "").strip().upper()
	sender = ask.gstin
	pan, own = _pan(), gst.company_gstins(gst.site_company())
	if not is_branch(receiver, sender, pan):
		frappe.throw(_("{0} is not another GSTIN of the company.").format(receiver or "''"))
	pair = pair_of(ask.period, sender, receiver, own, pan, gst.tolerance())
	start, end = periods.to_date(ask.period), get_last_day(periods.to_date(ask.period))
	month = lambda d: start <= getdate(d["date"]) <= end  # noqa: E731

	def rows_of(docs, sign=1, note=None):
		return [breakup.row(d["doctype"], d["name"], d["date"], d, note or d.get("why"), sign=sign,
							document_no=d.get("document_no"), party_gstin=receiver if d["doctype"] == "Sales Invoice" else sender)
				for d in docs]  # fmt: skip

	if what in ("sent", "booked"):
		sis, pis = _documents(own, pan, start, end, sender, receiver)
		docs = [_doc(d, "Sales Invoice" if what == "sent" else "Purchase Invoice") for d in (sis if what == "sent" else pis)]
		docs = [d for d in docs if month(d)]
		if what == "booked" and not pair["receiver_books"]:
			frappe.throw(pair["why"])
		return {"total": {k: pair[what][k] for k in KEYS}, "rows": rows_of(docs),
				"title": f"Branch transfers {sender} to {receiver}: {what} in {periods.month_label(ask.period)}"}  # fmt: skip
	if not pair["receiver_books"]:
		frappe.throw(pair["why"])
	wanted = [line for line in pair["lines"] if what == "difference" or line["key"] == ask.args.get("line")]
	if what == "line" and not wanted:
		return {"total": _zero(), "rows": [], "title": f"Branch transfers {sender} to {receiver}: {ask.args.get('line')}"}
	rows = []
	for line in wanted:
		sign = dict((key, s) for key, _label, s in LINES)[line["key"]]
		rows += rows_of(line["documents"], sign, line["label"])
	total = _zero()
	for line in wanted:
		_add(total, line)
	title = wanted[0]["label"] if what == "line" else "difference"
	return {"total": total, "rows": rows,
			"title": f"Branch transfers {sender} to {receiver}, {periods.month_label(ask.period)}: {title}"}  # fmt: skip
