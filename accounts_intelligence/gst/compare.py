"""Compare (round 5, plan "Home and Compare"): one document grid per return period, ERP | GST portal | IMS, side by
side, with one status vocabulary on every screen. Nothing here writes but followup() (an e-mail and its log row).

kind "purchases"  the bills of the period (claimed in its return, or posted in its months and not claimed elsewhere,
                  of the classes that need a supplier document) and the supplier documents of its months (GSTR-2B, or
                  IMS by GSTR-2B or supplier return period), each bill on one row with its linked document:
	matched           linked; supplier GSTIN, bill number (India Compliance's cleaning), taxable and tax per head
	                  within the tolerance (autopilot's exact match)
	mismatch          linked, a field differs (mismatch_fields)
	probable          a document with no bill and a bill of the set with no document, same supplier GSTIN, same cleaned
	                  bill number or the same tax per head within 7 days: one row, to link
	missing_in_2b     a bill with no supplier document
	missing_in_books  a supplier document with no bill
	period_mismatch   matched, but the document's GSTR-2B return is not the bill's (claimed in, or posted in)
	amended           matched to an amendment (B2BA, CDNRA, ECOMA)
	ims_rejected      the document is Rejected in IMS (red with a bill, settled without one)
  ims_status: accepted / rejected / pending / not_decided (No Action), None when not in IMS; suggested_ims: Accepted for
  a match (autopilot does it), Pending for a mismatch, a probable match or a document not in the books, never Rejected.
  match_rule: manual (India Compliance's Manual Match), exact (same bill number, amounts to the paisa), normalised_number
  (equal after cleaning), tolerance (amounts within the tolerance).
kind "sales"      the Sales Invoices of the period against the filed GSTR-1's documents (India Compliance's download),
                  or before it is filed against the e-invoice (IRN): matched, mismatch, missing_in_gstr1,
                  missing_in_books, missing_irn, in_summary (a B2C invoice in the filed summary rows), not_filed (no
                  e-invoice applies, GSTR-1 not filed yet), filed_no_data.
kind "reversals"  the Reversals page's rows (Rules 37, 37A, 42 / 43, 17(5)) due up to the period, and Rule 37 bills
                  whose day 180 is within WARNING_DAYS (warning): permanent (42 / 43, 17(5): 4(B)(1)) or temporary (37,
                  37A: 4(B)(2), reclaimable); states warning, due, draft, booked, reclaim_due, reclaimed.
view "gaps" hides rows whose tone is ok; filters supplier (GSTIN or name contains), status (a status, an IMS status as
ims_accepted / ims_pending / ims_not_decided, comma-separated), head, min_gap, apply_suggested; presets (PRESETS);
group_by "supplier" one row per party. Rows are capped at CAP (truncated), counts are of every row.
"""

import calendar

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods, red, tieout, views

INWARD = "GST Inward Supply"
LOG = "Accounts Intelligence GST Log"
HEADS = bills.HEADS
KINDS = ("purchases", "sales", "reversals")
VIEWS = ("gaps", "all")
CAP = 500
WARNING_DAYS = 30  # Rule 37: day 180 within this many days (150 to 179 days after the invoice)
AMENDMENTS = ("B2BA", "CDNRA", "ECOMA")
LIVE_IRN = ("Generated", "Manually Generated")
PURCHASE_STATUSES = ("matched", "probable", "mismatch", "missing_in_2b", "missing_in_books", "period_mismatch",
					 "amended", "ims_rejected")  # fmt: skip
SALES_STATUSES = ("matched", "mismatch", "missing_in_gstr1", "missing_in_books", "missing_irn", "in_summary",
				  "not_filed", "filed_no_data")  # fmt: skip
REVERSAL_STATUSES = ("warning", "due", "draft", "booked", "reclaim_due", "reclaimed")
STATUSES = {"purchases": PURCHASE_STATUSES, "sales": SALES_STATUSES, "reversals": REVERSAL_STATUSES}
IMS_STATUS = {"Accepted": "accepted", "Rejected": "rejected", "Pending": "pending", "No Action": "not_decided"}
IMS_FILTERS = {"ims_accepted": ("accepted",), "ims_pending": ("pending", "not_decided"), "ims_not_decided": ("not_decided",)}
# preset: (kind, statuses or IMS filters, extra row test)
PRESETS = {
	"claimable": ("purchases", ("matched",), lambda r: r["ims_status"] in (None, "accepted")),
	"needs_fix": ("purchases", ("mismatch", "probable", "period_mismatch", "amended", "ims_rejected"),
				  lambda r: r["tone"] != "ok"),
	"follow_up": ("purchases", ("missing_in_2b",), None),
	"reversal_due": ("reversals", ("warning", "due", "draft"), None),
}  # fmt: skip
TONES = {"red": 0, "amber": 1, "ok": 2}
# A supplier follow-up's GST Log action, on the Supplier. Follow-ups logged before it had one (to 2026-12-12) carry
# action IMS on the Supplier (nothing else logs IMS on a Supplier): last_followups reads both.
FOLLOWUP_ACTION = "Follow-up"
FOLLOWUP_ACTIONS = (FOLLOWUP_ACTION, "IMS")
FIELDS = [
	"name", "company_gstin", "supplier_gstin", "supplier_name", "bill_no", "bill_date", "doc_type", "classification",
	"return_period_2b", "sup_return_period", "igst", "cgst", "sgst", "cess", "taxable_value", "itc_availability",
	"is_downloaded_from_2b", "is_downloaded_from_ims", "ims_action", "previous_ims_action",
	"is_declaration_pending_upload", "is_pending_action_allowed", "link_doctype", "link_name", "match_status",
	"gstr_1_filled", "gstr_3b_filled",
]  # fmt: skip


def _sum(values) -> float:
	return flt(sum(flt((values or {}).get(h)) for h in HEADS), 2)


def _heads(values, sign=1) -> dict:
	return {h: flt(sign * flt((values or {}).get(h)), 2) for h in HEADS}


def _month(period) -> str:
	return f"{calendar.month_abbr[int(period[:2])]} {period[2:]}" if periods.is_valid(period) else str(period or "")


def return_gstins(gstin=None) -> list[str]:
	"""The GSTINs whose purchases and sales are compared: the one asked for, or the company's own, never an input
	service distributor (it files no GSTR-1 / GSTR-3B)."""
	if not gst.enabled():
		return []
	own = gst.company_gstins(gst.site_company())
	return gst.return_gstins(gstin if gstin in own else None) if gstin else gst.return_gstins()


def default_period() -> str:
	"""The last month that is over: the return being worked on."""
	return periods.shift(periods.latest_open_period(), -1)


# ── purchases ───────────────────────────────────────────────────────────────


def portal_period(doc) -> str | None:
	"""The month a supplier document is of: its GSTR-2B period, else its supplier's return period (IMS)."""
	return doc.return_period_2b if doc.is_downloaded_from_2b and doc.return_period_2b else doc.sup_return_period


def supplier_documents(gstin: str, months) -> list:
	"""The GSTIN's supplier documents of the months: in GSTR-2B of one of them, or in IMS by GSTR-2B or supplier return
	period (the IMS page's period filter)."""
	return frappe.db.sql(
		f"""
		select {", ".join(FIELDS)} from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and (
			(is_downloaded_from_2b = 1 and return_period_2b in %(months)s)
			or (is_downloaded_from_ims = 1 and (return_period_2b in %(months)s or sup_return_period in %(months)s)))
		order by bill_date, name
		""",
		{"gstin": gstin, "months": list(months)},
		as_dict=True,
	)


def _bills_of(gstin: str, period: str, months, docs) -> dict:
	"""{(doctype, name): bill} of the period: claimed in its return, or posted in its months and unclaimed, of a class
	that needs a supplier document; and every bill a document of the months is linked to."""
	company = gst.site_company()
	start, end = periods.to_date(months[0]), get_last_day(periods.to_date(months[-1]))
	linked = {}
	for d in docs:
		if d.link_doctype in gst.DOCTYPES and d.link_name:
			linked.setdefault(d.link_doctype, set()).add(d.link_name)
	found = {}
	for doctype in gst.DOCTYPES:
		base = {"company": company, "company_gstin": gstin, "docstatus": 1}
		names = set(frappe.get_all(doctype, filters={**base, "ai_itc_status": gst.STATUS_CLAIMED,
													 "ai_itc_claimed_in": period}, pluck="name"))  # fmt: skip
		names |= set(frappe.get_all(doctype, filters={**base, "ai_itc_status": gst.STATUS_UNCLAIMED,
													  "posting_date": ["between", [start, end]]}, pluck="name"))  # fmt: skip
		names |= linked.get(doctype, set())
		if not names:
			continue
		from accounts_intelligence.gst import breakup

		taxable = breakup._taxable(doctype, names)
		for name, row in bills.load(doctype, names).items():
			if row.docstatus != 1:
				continue
			if name not in linked.get(doctype, ()) and row.cls not in views.NEEDS_DOCUMENT:
				continue
			row.doctype, row.taxable = doctype, taxable.get(name)
			found[(doctype, name)] = row
	return found


def _other_documents(found: dict, docs) -> dict:
	"""{(doctype, bill): its supplier document} for bills of the set linked to a document of another period."""
	seen = {(d.link_doctype, d.link_name) for d in docs if d.link_name}
	wanted = {}
	for doctype, name in found:
		if (doctype, name) not in seen:
			wanted.setdefault(doctype, []).append(name)
	result = {}
	for doctype, names in wanted.items():
		for d in frappe.get_all(INWARD, filters={"link_doctype": doctype, "link_name": ["in", names]}, fields=FIELDS,
								order_by="is_downloaded_from_2b desc, creation desc"):  # fmt: skip
			result.setdefault((doctype, d.link_name), d)
	return result


def _clean(bill_no, date) -> str:
	from accounts_intelligence.gst import ims

	return ims._clean(bill_no, date)


def _supplier_gstin(bill) -> str | None:
	return bill.get("supplier_gstin") or bill.get("party_gstin")


def _bill_no(bill) -> str:
	return bill.get("bill_no") or bill.get("bill_of_entry_no") or bill.name


def _bill_date(bill):
	return bill.get("bill_date") or bill.get("bill_of_entry_date") or bill.posting_date


def match(bill, doc, tolerance=None) -> tuple[str, list[str]]:
	"""(match_rule, mismatch_fields) of a bill and its supplier document: supplier GSTIN, bill number after India
	Compliance's cleaning, taxable value and tax per head within the tolerance (autopilot's exact match)."""
	tolerance = gst.tolerance() if tolerance is None else tolerance
	fields = []
	bill_gstin = _supplier_gstin(bill)
	if bill_gstin and doc.supplier_gstin and bill_gstin != doc.supplier_gstin:
		fields.append("supplier_gstin")
	raw = (_bill_no(bill) or "").strip().upper() == (doc.bill_no or "").strip().upper()
	if not raw and _clean(_bill_no(bill), _bill_date(bill)) != _clean(doc.bill_no, doc.bill_date):
		fields.append("bill_no")
	signed = red.signed(doc)
	sign = -1 if doc.doc_type in red.CREDIT_NOTES else 1
	exact = True
	if bill.get("taxable") is not None and doc.get("taxable_value") is not None:
		diff = abs(flt(bill.taxable) - sign * flt(doc.taxable_value))
		exact = exact and diff < 0.005
		if diff >= tolerance:
			fields.append("taxable")
	for h in HEADS:
		diff = abs(flt(bill.tax.get(h)) - signed[h])
		exact = exact and diff < 0.005
		if diff >= tolerance:
			fields.append(h)
	if doc.get("match_status") == "Manual Match":
		rule = "manual"
	elif raw and exact:
		rule = "exact"
	elif not raw:
		rule = "normalised_number"
	else:
		rule = "tolerance"
	return rule, fields


def _probable(bill, doc, tolerance) -> bool:
	if _supplier_gstin(bill) != doc.supplier_gstin or bool(cint(bill.get("is_return"))) != (doc.doc_type == "Credit Note"):
		return False
	if _clean(_bill_no(bill), _bill_date(bill)) == _clean(doc.bill_no, doc.bill_date):
		return True
	signed = red.signed(doc)
	same_tax = all(abs(flt(bill.tax.get(h)) - signed[h]) < tolerance for h in HEADS)
	return same_tax and bool(doc.bill_date) and abs(date_diff(_bill_date(bill), doc.bill_date)) <= 7


def _erp(bill) -> dict:
	return {"doctype": bill.doctype, "name": bill.name, "bill_no": _bill_no(bill), "date": str(_bill_date(bill)),
			"supplier": bill.get("supplier"), "taxable": bill.taxable, "tax": _sum(bill.tax), "itc": _sum(bill.itc),
			"heads": _heads(bill.tax), "itc_heads": _heads(bill.itc), "itc_status": bill.ai_itc_status or None,
			"claimed_in": bill.ai_itc_claimed_in}  # fmt: skip


def _portal(doc) -> dict:
	sign = -1 if doc.doc_type in red.CREDIT_NOTES else 1
	return {"name": doc.name, "bill_no": doc.bill_no, "date": str(doc.bill_date) if doc.bill_date else None,
			"taxable": flt(sign * flt(doc.taxable_value), 2), "tax": _sum(red.signed(doc)), "heads": red.signed(doc),
			"period": portal_period(doc), "in_2b": bool(doc.is_downloaded_from_2b),
			"itc_available": doc.itc_availability != "No", "classification": doc.classification,
			"gstr1_filed": bool(doc.gstr_1_filled), "gstr3b_filed": bool(doc.gstr_3b_filled)}  # fmt: skip


def _ims(doc) -> dict | None:
	if not doc or not doc.is_downloaded_from_ims:
		return None
	from accounts_intelligence.gst import ims

	return {"action": doc.ims_action, "on_portal": doc.previous_ims_action or None,
			"pending_upload": ims._pending_upload(doc), "pending_allowed": bool(doc.is_pending_action_allowed)}  # fmt: skip


def _purchase_row(gstin, period, bill, doc, probable=False, tolerance=None) -> dict:
	tolerance = gst.tolerance() if tolerance is None else tolerance
	rule, fields, status, why = None, [], None, None
	ims_status = IMS_STATUS.get(doc.ims_action) if doc and doc.is_downloaded_from_ims else None
	if bill and doc:
		rule, fields = match(bill, doc, tolerance)
		bill_period = bill.ai_itc_claimed_in or periods.return_period(gstin, periods.period_of(bill.posting_date))
		doc_period = periods.return_period(gstin, doc.return_period_2b) if doc.is_downloaded_from_2b and periods.is_valid(
			doc.return_period_2b) else None  # fmt: skip
		if probable:
			status, why = "probable", f"Not linked: {doc.bill_no} looks like {_bill_no(bill)} (link them on IMS & matching)."
		elif ims_status == "rejected":
			status, why = "ims_rejected", f"{doc.bill_no} is Rejected in IMS but booked as {bill.name}."
		elif fields:
			status, why = "mismatch", "Differs in " + ", ".join(fields) + "."
		elif doc.classification in AMENDMENTS:
			status, why = "amended", f"Matched to an amendment ({doc.classification}) of {doc.bill_no}."
		elif doc_period and doc_period != bill_period:
			status, why = "period_mismatch", f"In GSTR-2B of {_month(doc.return_period_2b)}; the bill is of {_month(bill_period)}."
		else:
			status = "matched"
	elif bill:
		status, why = "missing_in_2b", f"No supplier document for {_bill_no(bill)}: the supplier has not filed it."
	else:
		status = "ims_rejected" if ims_status == "rejected" else "missing_in_books"
		why = (f"{doc.bill_no} is Rejected in IMS; no bill." if status == "ims_rejected"
			   else f"{doc.bill_no} of {doc.supplier_name or doc.supplier_gstin} is on the portal, not in the books.")  # fmt: skip
	if status == "matched":
		tone = "ok" if ims_status in (None, "accepted") else "amber"
		if tone == "amber":
			why = "Matched; IMS action to accept."
	elif status in ("mismatch",) or (status == "ims_rejected" and bill):
		tone = "red"
	elif status == "ims_rejected":
		tone = "ok"
	else:
		tone = "amber"
	suggested = None
	if ims_status is not None and status != "ims_rejected":
		suggested = "Accepted" if status in ("matched", "period_mismatch") or (status == "amended" and not fields) else "Pending"
		if suggested == "Pending" and not doc.is_pending_action_allowed:
			suggested = None
	erp = _erp(bill) if bill else None
	portal = _portal(doc) if doc else None
	gap = flt((erp["tax"] if erp else 0) - (portal["tax"] if portal else 0), 2)
	source = bill or doc
	return {
		"key": f"{bill.doctype}|{bill.name}" if bill else f"{INWARD}|{doc.name}",
		"gstin": gstin,
		"document": _bill_no(bill) if bill else doc.bill_no,
		"date": str(_bill_date(bill) if bill else doc.bill_date or "") or None,
		"party": source.get("supplier_name") or source.get("supplier_gstin"),
		"party_gstin": (_supplier_gstin(bill) if bill else None) or (doc.supplier_gstin if doc else None),
		"erp": erp, "portal": portal, "ims": _ims(doc), "status": status, "ims_status": ims_status,
		"match_rule": rule, "mismatch_fields": fields, "suggested_ims": suggested, "gap": gap, "tone": tone,
		"why": why, "auto": False,
	}  # fmt: skip


def purchase_rows(gstin: str, period: str) -> list[dict]:
	"""Every row of the purchases grid of one GSTIN's return period."""
	period = periods.return_period(gstin, period)
	months = tieout.months(gstin, period)
	docs = supplier_documents(gstin, months)
	found = _bills_of(gstin, period, months, docs)
	others = _other_documents(found, docs)
	tolerance = gst.tolerance()
	rows, used = [], set()
	by_link = {(d.link_doctype, d.link_name): d for d in docs if d.link_name}
	alone_bills = []
	for key, bill in found.items():
		doc = by_link.get(key) or others.get(key)
		if doc:
			used.add(doc.name)
			rows.append(_purchase_row(gstin, period, bill, doc, tolerance=tolerance))
		else:
			alone_bills.append(bill)
	paired = set()
	for doc in docs:
		if doc.name in used:
			continue
		candidate = next((b for b in alone_bills if b.name not in paired and _probable(b, doc, tolerance)), None)
		if candidate:
			paired.add(candidate.name)
		rows.append(_purchase_row(gstin, period, candidate, doc, probable=bool(candidate), tolerance=tolerance))
	rows += [_purchase_row(gstin, period, b, None, tolerance=tolerance) for b in alone_bills if b.name not in paired]
	return rows


# ── sales ───────────────────────────────────────────────────────────────────


def _invoices(gstin, months) -> list:
	start, end = periods.to_date(months[0]), get_last_day(periods.to_date(months[-1]))
	found = frappe.db.sql(
		"""
		select name, posting_date, customer, customer_name, billing_address_gstin, is_return, irn, einvoice_status
		from `tabSales Invoice`
		where company_gstin = %(gstin)s and docstatus = 1 and posting_date between %(start)s and %(end)s
			and ifnull(is_opening, 'No') != 'Yes'
		order by posting_date, name
		""",
		{"gstin": gstin, "start": start, "end": end},
		as_dict=True,
	)
	if found:
		amounts = {
			r.parent: r
			for r in frappe.db.sql(
				"""select parent, sum(taxable_value) as taxable, sum(igst_amount) as igst, sum(cgst_amount) as cgst,
				sum(sgst_amount) as sgst, sum(cess_amount + cess_non_advol_amount) as cess
				from `tabSales Invoice Item` where parenttype = 'Sales Invoice' and parent in %(names)s group by parent""",
				{"names": [r.name for r in found]},
				as_dict=True,
			)
		}  # fmt: skip
		for r in found:
			a = amounts.get(r.name) or {}
			r.taxable, r.heads = flt(a.get("taxable"), 2), _heads(a)
	return found


def needs_einvoice(invoice) -> bool:
	"""India Compliance's call: an e-invoice applies when it set a status other than Not Applicable."""
	return (invoice.einvoice_status or "") not in ("", "Not Applicable")


def _filed_documents(gstin, period) -> tuple[dict, list] | None:
	"""({document number: amounts}, [summary rows without a number]) of the filed GSTR-1 as downloaded; None without it."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	log = frappe.db.get_value(gstr1.IC_LOG, gstr1.log_name(gstin, period), ["name", "filed"], as_dict=True)
	data = gstr1.attached_json(log.name) if log and log.filed else None
	if not data:
		return None
	named, summary = {}, []
	for r in breakup.gstr1_docs(data, None):
		if not r.get("document_no"):
			summary.append(r)
			continue
		entry = named.setdefault(r["document_no"], {"taxable": 0.0, **dict.fromkeys(HEADS, 0.0), "date": r.get("date"),
												   "party": r.get("party"), "party_gstin": r.get("party_gstin"),
												   "subcategory": r.get("note")})  # fmt: skip
		for k in ("taxable", *HEADS):
			entry[k] = flt(entry[k] + flt(r.get(k)), 2)
	return named, summary


def _sales_row(gstin, period, invoice, filed, status, why, tone, rule=None, fields=None, portal=None) -> dict:
	erp = None
	if invoice:
		erp = {"doctype": "Sales Invoice", "name": invoice.name, "bill_no": invoice.name, "date": str(invoice.posting_date),
			   "supplier": None, "taxable": invoice.taxable, "tax": _sum(invoice.heads), "itc": None,
			   "heads": invoice.heads, "itc_heads": None, "itc_status": None, "claimed_in": None}  # fmt: skip
	gap = None
	if erp and portal and portal.get("tax") is not None:
		gap = flt(erp["tax"] - portal["tax"], 2)
	elif erp and status in ("missing_in_gstr1", "missing_irn"):
		gap = erp["tax"]
	elif portal and not erp and portal.get("tax") is not None:
		gap = -portal["tax"]
	return {
		"key": f"Sales Invoice|{invoice.name}" if invoice else f"GSTR-1|{(filed or {}).get('number')}",
		"gstin": gstin,
		"document": invoice.name if invoice else (filed or {}).get("number"),
		"date": str(invoice.posting_date) if invoice else (filed or {}).get("date"),
		"party": invoice.customer_name if invoice else (filed or {}).get("party"),
		"party_gstin": (invoice.billing_address_gstin or None) if invoice else (filed or {}).get("party_gstin"),
		"erp": erp, "portal": portal, "ims": None, "status": status, "ims_status": None, "match_rule": rule,
		"mismatch_fields": fields or [], "suggested_ims": None, "gap": gap, "tone": tone, "why": why, "auto": False,
		"einvoice": {"status": invoice.einvoice_status or None, "irn": invoice.irn or None} if invoice else None,
	}  # fmt: skip


def sales_rows(gstin: str, period: str) -> list[dict]:
	"""Every row of the sales grid of one GSTIN's GSTR-1 period."""
	from accounts_intelligence.gst.sales import gstr1

	period = periods.return_period(gstin, period)
	months = tieout.months(gstin, period)
	invoices = _invoices(gstin, months)
	state = gstr1.row_of(gstin, period)["status"]
	tolerance, rows, today = gst.tolerance(), [], getdate()
	filed = _filed_documents(gstin, period) if state in (gstr1.TIES, gstr1.DIFFERS, gstr1.NOT_COMPUTED) else None
	if filed is not None:
		named, summary = filed
		for inv in invoices:
			doc = named.pop(inv.name, None)
			if doc is None:
				if not inv.billing_address_gstin and summary:
					rows.append(_sales_row(gstin, period, inv, None, "in_summary", "In the filed return's B2C summary.", "ok"))
				else:
					rows.append(_sales_row(gstin, period, inv, None, "missing_in_gstr1",
										   f"{inv.name} is not in the filed GSTR-1 {_month(period)}.", "red"))  # fmt: skip
				continue
			portal = {"name": inv.name, "bill_no": inv.name, "date": doc["date"], "taxable": doc["taxable"],
					  "tax": _sum(doc), "heads": _heads(doc), "period": period, "source": "GSTR-1"}  # fmt: skip
			fields = [k for k in ("taxable", *HEADS) if abs(flt(doc[k]) - flt(inv.taxable if k == "taxable" else inv.heads[k])) >= tolerance]
			exact = all(abs(flt(doc[k]) - flt(inv.taxable if k == "taxable" else inv.heads[k])) < 0.005 for k in ("taxable", *HEADS))
			rule = "irn" if inv.irn else ("exact" if exact else "tolerance")
			if fields:
				rows.append(_sales_row(gstin, period, inv, None, "mismatch", "Differs in " + ", ".join(fields) + ".", "red",
									   rule, fields, portal))  # fmt: skip
			else:
				rows.append(_sales_row(gstin, period, inv, None, "matched", None, "ok", rule, [], portal))
		for number, doc in named.items():
			portal = {"name": number, "bill_no": number, "date": doc["date"], "taxable": doc["taxable"], "tax": _sum(doc),
					  "heads": _heads(doc), "period": period, "source": "GSTR-1"}  # fmt: skip
			rows.append(_sales_row(gstin, period, None, {**doc, "number": number}, "missing_in_books",
								   f"{number} is in the filed GSTR-1 {_month(period)}, not in the books.", "red", portal=portal))  # fmt: skip
		for i, doc in enumerate(summary):
			portal = {"name": doc.get("name") or "", "bill_no": None, "date": doc.get("date"), "taxable": flt(doc.get("taxable"), 2),
					  "tax": _sum(doc), "heads": _heads(doc), "period": period, "source": "GSTR-1"}  # fmt: skip
			row = _sales_row(gstin, period, None, {"number": f"{doc.get('note') or 'Summary'} {i + 1}", "date": doc.get("date"),
												   "party": doc.get("note")}, "in_summary",
							 "A summary row of the filed return (no document number).", "ok", portal=portal)  # fmt: skip
			row["gap"] = None
			rows.append(row)
		return rows
	no_data = state == gstr1.FILED_NO_DATA or state == gstr1.NOT_COMPUTED
	for inv in invoices:
		if no_data:
			rows.append(_sales_row(gstin, period, inv, None, "filed_no_data",
								   "GSTR-1 is filed; its documents are not downloaded.", "amber"))  # fmt: skip
		elif needs_einvoice(inv) and inv.irn and inv.einvoice_status in LIVE_IRN:
			portal = {"name": inv.irn, "bill_no": inv.name, "date": str(inv.posting_date), "taxable": None, "tax": None,
					  "heads": None, "period": period, "source": "e-invoice"}  # fmt: skip
			rows.append(_sales_row(gstin, period, inv, None, "matched", None, "ok", "irn", [], portal))
		elif needs_einvoice(inv):
			age = date_diff(today, inv.posting_date)
			rows.append(_sales_row(gstin, period, inv, None, "missing_irn",
								   f"No IRN (e-invoice {inv.einvoice_status}, {age} days after its date).",
								   "red" if age > 30 else "amber"))  # fmt: skip
		else:
			rows.append(_sales_row(gstin, period, inv, None, "not_filed",
								   f"GSTR-1 {_month(period)} not filed yet; no e-invoice applies.", "ok"))  # fmt: skip
	return rows


# ── reversals ───────────────────────────────────────────────────────────────

STATE_OF = {"due": "due", "booked": "booked", "reclaim due": "reclaim_due", "reclaimed": "reclaimed"}


def _reversal_row(gstin, r, state, tone, why) -> dict:
	from accounts_intelligence.gst.reversal import RULE_37, RULE_37A

	temporary = r["rule"] in (RULE_37, RULE_37A)
	amounts = _heads(r)
	name = r.get("reference_name") or r.get("journal_entry") or r.get("period_due")
	doctype = r.get("reference_doctype") or ("Journal Entry" if r.get("journal_entry") else "")
	return {
		"key": f"{r['rule']}|{doctype}|{name}|{r.get('register') or ''}",
		"gstin": gstin,
		"document": r.get("bill_no") or _month(r.get("period_due")),
		"date": r.get("invoice_date"),
		"party": r.get("supplier_name"),
		"party_gstin": r.get("supplier_gstin"),
		"erp": {"doctype": doctype, "name": name, "bill_no": r.get("bill_no"), "date": r.get("invoice_date"),
				"supplier": r.get("supplier"), "taxable": None, "tax": _sum(amounts), "itc": None, "heads": amounts,
				"itc_heads": None, "itc_status": None, "claimed_in": None},  # fmt: skip
		"portal": None, "ims": None, "status": state, "ims_status": None, "match_rule": None, "mismatch_fields": [],
		"suggested_ims": None, "gap": _sum(amounts) if state in ("warning", "due", "draft") else None, "tone": tone,
		"why": why, "auto": False, "rule": r["rule"], "type": "temporary" if temporary else "permanent",
		"table": "4(B)(2)" if temporary else "4(B)(1)", "period_due": r.get("period_due"),
		"day_180": r.get("day_180"), "journal_entry": r.get("journal_entry"),
	}  # fmt: skip


def reversal_rows(gstin: str, period: str, today=None, listed=None) -> list[dict]:
	"""The Reversals page's rows of the GSTIN (listed: its rows when already read): due, draft and reclaim due up to the
	period, booked and reclaimed of the period's return (by the period booked in, else due in); and Rule 37 bills whose
	day 180 comes within WARNING_DAYS, as warning (rule37.work_out run as of that day: unpaid as of today)."""
	from accounts_intelligence.gst.reversal import DRAFT, RULE_37, rule37
	from accounts_intelligence.gst.reversal import view as reversal_view

	period = periods.return_period(gstin, period)
	today = getdate(today) if today else getdate()
	rows, seen = [], set()
	listed = reversal_view.reversals(gstin, None, "all", today)["rows"] if listed is None else listed
	for r in listed:
		if periods.is_valid(r.get("period_due")) and periods.key(r["period_due"]) > periods.key(period):
			continue
		state = "draft" if r.get("register_status") == DRAFT else STATE_OF.get(r["state"], r["state"])
		if state in ("booked", "reclaimed"):
			own = r.get("period") or r.get("period_due")
			if not periods.is_valid(own) or periods.return_period(gstin, own) != period:
				continue
		tone = {"due": "red" if r.get("severity") == "red" else "amber", "draft": "amber", "reclaim_due": "amber"}.get(state, "ok")
		rows.append(_reversal_row(gstin, r, state, tone, r.get("why")))
		if r["rule"] == RULE_37 and r.get("reference_name"):
			seen.add(r["reference_name"])
	for bill in rule37.work_out([gstin], add_days(today, WARNING_DAYS)):
		if bill.name in seen or bill.register or bill.state is None or getdate(bill.day_180) <= today:
			continue
		r = {"rule": RULE_37, "reference_doctype": "Purchase Invoice", "reference_name": bill.name, "bill_no": bill.bill_no,
			 "invoice_date": str(bill.invoice_date), "supplier": bill.supplier, "supplier_name": bill.supplier_name,
			 "period_due": bill.period_due, "day_180": str(bill.day_180), **_heads(bill.reversal)}  # fmt: skip
		days = date_diff(bill.day_180, today)
		rows.append(_reversal_row(gstin, r, "warning", "amber",
								  f"Day 180 on {getdate(bill.day_180).strftime('%d %b %Y')} ({days} days): pay the supplier "
								  "or the unpaid share is reversed."))  # fmt: skip
	return rows


# ── the grid ────────────────────────────────────────────────────────────────

BUILDERS = {"purchases": purchase_rows, "sales": sales_rows, "reversals": reversal_rows}


def auto_names() -> set[str]:
	"""Bills and supplier documents an autopilot GST Log row names (agent A's source = "Autopilot")."""
	if not frappe.get_meta(LOG).has_field("source"):
		return set()
	filters = {"source": "Autopilot", "result": ["in", ["Done", "Partly done"]]}
	if frappe.get_meta(LOG).has_field("undone"):
		filters["undone"] = 0  # taken back by the user (api.autopilot_undo)
	names = set()
	for value in frappe.get_all(LOG, filters=filters, pluck="documents"):
		try:
			names |= set(frappe.parse_json(value or "[]") or [])
		except Exception:
			continue
	return names


def rows_of(kind: str, gstins, period: str) -> list[dict]:
	"""Every row of the kind for the GSTINs' return period, auto marked."""
	rows = []
	with periods.cached():
		for g in gstins:
			rows += BUILDERS[kind](g, period)
	auto = auto_names()
	if auto:
		for r in rows:
			r["auto"] = bool(auto & {(r["erp"] or {}).get("name"), (r["portal"] or {}).get("name"),
									 (r["erp"] or {}).get("journal_entry"), r.get("journal_entry")} - {None})  # fmt: skip
	return rows


def _statuses(kind, status) -> list[str]:
	wanted = [s.strip() for s in str(status).split(",") if s.strip()] if status else []
	allowed = set(STATUSES[kind]) | (set(IMS_FILTERS) if kind == "purchases" else set())
	for s in wanted:
		if s not in allowed:
			frappe.throw(_("{0} is not a status of {1}: {2}.").format(s, kind, ", ".join(sorted(allowed))))
	return wanted


def filtered(rows, kind, supplier=None, status=None, head=None, min_gap=None, apply_suggested=False,
			 preset=None) -> list[dict]:  # fmt: skip
	"""The rows the filters keep (each filter optional)."""
	wanted = _statuses(kind, status)
	if head and head not in HEADS:
		frappe.throw(_("{0} is not a tax head.").format(head))
	extra = None
	if preset:
		if preset not in PRESETS:
			frappe.throw(_("{0} is not a preset: {1}.").format(preset, ", ".join(PRESETS)))
		if PRESETS[preset][0] != kind:
			frappe.throw(_("Preset {0} is of {1}, not {2}.").format(preset, PRESETS[preset][0], kind))
		wanted, extra = wanted or list(PRESETS[preset][1]), PRESETS[preset][2]
	needle = (supplier or "").strip().lower()
	suggested_only = str(apply_suggested or "").strip().lower() in ("1", "true", "yes")

	def keep(r):
		if needle and needle != (r["party_gstin"] or "").lower() and needle not in (r["party"] or "").lower():
			return False
		if wanted and not any(r["status"] == s or r["ims_status"] in IMS_FILTERS.get(s, ()) for s in wanted):
			return False
		if extra and not extra(r):
			return False
		if head and not any(abs(flt(((side or {}).get("heads") or {}).get(head))) >= 0.005 for side in (r["erp"], r["portal"])):
			return False
		if min_gap not in (None, "") and (r["gap"] is None or abs(_gap(r, head)) < flt(min_gap)):
			return False
		if suggested_only and not (r["suggested_ims"] and r["suggested_ims"] != (r["ims"] or {}).get("action")):
			return False
		return True

	return [r for r in rows if keep(r)]


def _gap(r, head=None) -> float:
	if not head:
		return flt(r["gap"])
	value = lambda side: flt(((side or {}).get("heads") or {}).get(head))  # noqa: E731
	return flt(value(r["erp"]) - value(r["portal"]), 2)


def _sort(rows):
	rows.sort(key=lambda r: (TONES[r["tone"]], -abs(flt(r.get("gap"))), r.get("party") or "", r.get("date") or "", r["key"]))
	return rows


def counts(rows) -> dict:
	by_status = {}
	for r in rows:
		by_status[r["status"]] = by_status.get(r["status"], 0) + 1
	matched = sum(1 for r in rows if r["tone"] == "ok")
	return {"all": len(rows), "matched": matched, "gaps": len(rows) - matched, "by_status": by_status}


def last_followups(names) -> dict:
	"""{supplier: when it was last sent its missing-in-2B list} from the GST Log."""
	found = {}
	for log in frappe.get_all(LOG, filters={"action": ["in", list(FOLLOWUP_ACTIONS)],"reference_doctype": "Supplier"},
							  fields=["documents", "creation"], order_by="creation desc"):  # fmt: skip
		for name in frappe.parse_json(log.documents or "[]") or []:
			if name in names and name not in found:
				found[name] = str(log.creation)
	return found


def group(kind, rows, gstin, period, filters) -> list[dict]:
	"""One row per party (supplier GSTIN, else name): documents, ERP ITC (tax for sales and reversals), GSTR-2B ITC
	available, IMS accepted, gap, counts per status, the supplier's latest filing flags and last follow-up."""
	from accounts_intelligence.gst import breakup

	groups = {}
	for r in rows:
		key = r["party_gstin"] or r["party"] or "—"
		g = groups.setdefault(key, {"key": key, "party": r["party"], "party_gstin": r["party_gstin"], "documents": 0,
									"erp": 0.0, "portal": 0.0, "ims_accepted": 0.0, "gap": 0.0,
									**{s: 0 for s in ("missing_in_2b", "missing_in_books", "mismatch", "probable")},
									"ims_pending": 0, "tone": "ok", "_suppliers": set(), "_latest": None})  # fmt: skip
		g["documents"] += 1
		erp, portal = r["erp"] or {}, r["portal"] or {}
		g["erp"] = flt(g["erp"] + flt(erp.get("itc") if kind == "purchases" else erp.get("tax")), 2)
		if portal and (kind != "purchases" or (portal.get("in_2b") and portal.get("itc_available"))):
			g["portal"] = flt(g["portal"] + flt(portal.get("tax")), 2)
		if r["ims_status"] == "accepted":
			g["ims_accepted"] = flt(g["ims_accepted"] + flt(portal.get("tax")), 2)
		if r["status"] in ("missing_in_2b", "missing_in_books", "mismatch", "probable"):
			g[r["status"]] += 1
		if r["ims_status"] in ("pending", "not_decided"):
			g["ims_pending"] += 1
		if TONES[r["tone"]] < TONES[g["tone"]]:
			g["tone"] = r["tone"]
		if erp.get("supplier"):
			g["_suppliers"].add(erp["supplier"])
		if portal.get("period") and (g["_latest"] is None or periods.key(portal["period"]) > periods.key(g["_latest"][0])):
			g["_latest"] = (portal["period"], portal.get("gstr1_filed"), portal.get("gstr3b_filed"))
	followed = last_followups({s for g in groups.values() for s in g["_suppliers"]})
	out = []
	for g in groups.values():
		g["gap"] = flt(g["erp"] - g["portal"], 2)
		latest = g.pop("_latest")
		g["gstr1_filed"] = latest[1] if latest and latest[1] is not None else None
		g["gstr3b_filed"] = latest[2] if latest and latest[2] is not None else None
		if kind != "purchases":
			g["gstr1_filed"] = g["gstr3b_filed"] = None
		times = [followed[s] for s in g.pop("_suppliers") if s in followed]
		g["last_followup"] = max(times) if times else None
		party = g["party_gstin"] or g["party"] or ""
		args = {"kind": kind, "supplier": party, **{k: v for k, v in filters.items() if v not in (None, "")}}
		extra = ";".join(f"{k}={v}" for k, v in args.items())
		sides = ("erp", "portal", "ims") if kind == "purchases" else ("erp", "portal") if kind == "sales" else ("erp",)
		g["drill"] = {side: {**breakup.drill("compare.documents", gstin or "", period), "extra": f"{extra};side={side}"}
					  for side in sides}  # fmt: skip
		g["filter"] = {"kind": kind, "gstin": gstin, "period": period, "supplier": party}
		out.append(g)
	out.sort(key=lambda g: (TONES[g["tone"]], -abs(g["gap"]), g["party"] or ""))
	return out


def compare(kind: str, gstin: str | None = None, period: str | None = None, view: str = "gaps", group_by=None,
			supplier=None, status=None, head=None, min_gap=None, apply_suggested=None, preset=None) -> dict:  # fmt: skip
	"""The grid (module docstring): {"kind", "period", "gstins", "rows", "counts", "truncated", "note"}."""
	if kind not in KINDS:
		frappe.throw(_("{0} is not a kind of comparison: {1}.").format(kind, ", ".join(KINDS)))
	view = view or "gaps"
	if view not in VIEWS:
		frappe.throw(_("{0} is not a view: gaps or all.").format(view))
	if group_by not in (None, "", "supplier", "party"):
		frappe.throw(_("{0} is not a grouping: supplier.").format(group_by))
	period = period or default_period()
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	gstins = return_gstins(gstin)
	note = None
	if gstin and gst.enabled() and gst.is_isd(gstin):
		note = _("{0} is an input service distributor: it files no GSTR-1 / GSTR-3B (its credit is on the ISD page).").format(gstin)
	rows = filtered(rows_of(kind, gstins, period), kind, supplier, status, head, min_gap, apply_suggested, preset)
	total = counts(rows)
	if group_by:
		filters = {"status": status, "head": head, "min_gap": min_gap, "preset": preset}
		rows = group(kind, rows, gstin, period, filters)
		total = {"all": len(rows), "matched": sum(1 for g in rows if g["tone"] == "ok"),
				 "gaps": sum(1 for g in rows if g["tone"] != "ok"), "by_status": total["by_status"]}  # fmt: skip
	else:
		_sort(rows)
	if view == "gaps":
		rows = [r for r in rows if r["tone"] != "ok"]
	return {"kind": kind, "period": period, "gstins": gstins, "rows": rows[:CAP], "counts": total,
			"truncated": len(rows) > CAP, "note": note}  # fmt: skip


def figure(ask) -> dict:
	"""breakup figure "compare.documents": one side (erp, portal, ims) of the grid's rows the filters keep (kind,
	supplier, status, head, min_gap, preset in extra)."""
	from accounts_intelligence.gst import breakup

	a = ask.args
	kind, side = a.get("kind") or "purchases", a.get("side") or "erp"
	if kind not in KINDS or side not in ("erp", "portal", "ims"):
		frappe.throw(_("{0} {1} is not a side of the comparison.").format(kind, side))
	period = ask.period or default_period()
	rows = filtered(rows_of(kind, ask.gstins, period), kind, a.get("supplier"), a.get("status"), a.get("head"),
					a.get("min_gap"), None, a.get("preset"))  # fmt: skip
	out = []
	for r in rows:
		if side == "erp" and r["erp"]:
			e = r["erp"]
			values = {"taxable": e["taxable"], **(e["itc_heads"] if kind == "purchases" else e["heads"])}
			out.append(breakup.row(e["doctype"], e["name"], e["date"], values, r["why"] or r["status"], party=r["party"],
								   party_gstin=r["party_gstin"], document_no=e["bill_no"], keys=HEADS))  # fmt: skip
		elif r["portal"] and r["portal"].get("heads") and (
			(side == "portal" and (kind != "purchases" or (r["portal"]["in_2b"] and r["portal"]["itc_available"])))
			or (side == "ims" and r["ims_status"] == "accepted")
		):
			p = r["portal"]
			doctype = INWARD if kind == "purchases" else ""
			out.append(breakup.row(doctype, p["name"], p["date"], {"taxable": p["taxable"], **p["heads"]},
								   r["why"] or r["status"], party=r["party"], party_gstin=r["party_gstin"],
								   document_no=p["bill_no"], keys=HEADS))  # fmt: skip
	label = {"erp": "books", "portal": "GSTR-2B" if kind == "purchases" else "GSTR-1", "ims": "IMS accepted"}[side]
	return {"total": breakup.total_of(out, HEADS), "rows": out,
			"title": f"Compare {kind}: {label}" + (f", {a.get('supplier')}" if a.get("supplier") else "")}  # fmt: skip


# ── supplier follow-up ──────────────────────────────────────────────────────


def _email(supplier: str) -> str | None:
	email = frappe.db.get_value("Supplier", supplier, "email_id")
	if email:
		return email
	from frappe.contacts.doctype.contact.contact import get_default_contact

	contact = get_default_contact("Supplier", supplier)
	return frappe.db.get_value("Contact", contact, "email_id") if contact else None


def followup(gstin: str, supplier_gstin: str, period: str) -> dict:
	"""E-mail the supplier its bills missing in GSTR-2B of the period (document, date, taxable, tax) at its primary
	contact, and log it (a GST Log row of action Follow-up on the Supplier, read back as last_followup)."""
	from accounts_intelligence.gst import register

	rows = [r for r in purchase_rows(gstin, period) if r["status"] == "missing_in_2b" and r["party_gstin"] == supplier_gstin]
	if not rows:
		frappe.throw(_("No bill of {0} is missing in GSTR-2B {1}.").format(supplier_gstin, _month(period)))
	supplier = next((r["erp"]["supplier"] for r in rows if r["erp"].get("supplier")), None) or supplier_gstin
	email = _email(supplier) if frappe.db.exists("Supplier", supplier) else None
	if not email:
		frappe.throw(_("No email on {0}").format(supplier))
	lines = "".join(
		f"<tr><td>{frappe.utils.escape_html(r['document'])}</td><td>{r['date']}</td>"
		f"<td style='text-align:right'>{gst.money(r['erp']['taxable'])}</td><td style='text-align:right'>{gst.money(r['erp']['tax'])}</td></tr>"
		for r in rows
	)
	company = gst.site_company()
	message = (
		f"<p>Dear {frappe.utils.escape_html(supplier)},</p><p>These invoices of yours to {frappe.utils.escape_html(company)} "
		f"(GSTIN {gstin}) are not in our GSTR-2B for {_month(periods.return_period(gstin, period))}. Please file them "
		"in your GSTR-1 / IFF, or tell us if they were reported under another GSTIN or period.</p>"
		"<table border='1' cellpadding='4' cellspacing='0'><tr><th>Invoice</th><th>Date</th><th>Taxable</th>"
		f"<th>Tax</th></tr>{lines}</table>"
	)
	frappe.sendmail(recipients=[email], subject=_("Invoices missing in GSTR-2B {0}: {1}").format(_month(period), company),
					message=message, reference_doctype="Supplier", reference_name=supplier)  # fmt: skip
	register.log(FOLLOWUP_ACTION, "Supplier", [supplier], period=periods.return_period(gstin, period),
				 message=f"Follow-up: {supplier_gstin}: {len(rows)} document(s) missing in GSTR-2B sent to {email}")  # fmt: skip
	return {"sent_to": email, "documents": len(rows), "supplier": supplier}
