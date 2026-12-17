"""Reverse charge on one page: what the books owe under reverse charge, what GSTR-2B shows of it and what each filed
GSTR-3B paid, return by return. Nothing here writes.

Under reverse charge the buyer pays the supplier's GST: in cash, in 3.1(d) of the GSTR-3B, and takes its credit in
4(A)(3) (4(A)(2) for an import of services) of the same return. GSTR-2B carries only what registered suppliers
reported under reverse charge: the tax on bills of unregistered suppliers and on imports of services is in the books
alone, and GSTN's auto-filled 3.1(d) never has it.

A return's row (statement):
	books    the reverse-charge bills posted in its months (Purchase Invoices ticked reverse charge, submitted, not
	         opening): their tax and taxable value, as India Compliance's GSTR-3B report sums 3.1(d); kinds, the same by
	         the supplier (registered | unregistered | import of services)
	late     of them, the bills booked (submitted) after the return was filed: their tax is not in it
	gstr2b   the reverse-charge documents in GSTR-2B of its months (credit notes less); not known (never nil) until
	         GSTR-2B of every month is downloaded
	no_bill  of them, the documents no bill is linked to: tax to pay that the books do not have
	filed    3.1(d) as filed; not known until the return is filed and its figures are read
	short    books less filed, head by head, where the books have more: tax in the books that the return did not pay
	more     the same where the return has more: tax paid that the books do not have (often the documents with no bill)
	credit   reverse-charge credit the claim register has in the return (4(A)(2) + 4(A)(3))
checks: what of it needs a person (short in a filed return, documents with no bill, a document linked to a bill not
under reverse charge, bills ticked reverse charge that carry no tax).
"""

import frappe
from frappe import _
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills as bill_data
from accounts_intelligence.gst import compare, periods, red, tieout

HEADS = bill_data.HEADS
KINDS = ("registered", "unregistered", "import")
RED, AMBER = "red", "amber"
PAGE = "rcm"
# The day a Purchase Invoice was booked: its submit (the Version row of docstatus 0 -> 1), else its creation.
BOOKED_ON = (
	"date(coalesce((select min(v.creation) from `tabVersion` v where v.ref_doctype = 'Purchase Invoice' "
	"and v.docname = pi.name and json_contains(json_extract(v.data, '$.changed'), '[[\"docstatus\", 0, 1]]')), "
	"pi.creation))"
)


def _plural(n, word) -> str:
	return f"{n} {word if n == 1 else word + 's'}"


def _tax(values) -> float:
	return flt(sum(flt((values or {}).get(h)) for h in HEADS), 2)


def _some() -> dict:
	return {"count": 0, "tax": 0.0}


def _put(target: dict, tax) -> dict:
	target["count"] += 1
	target["tax"] = flt(target["tax"] + flt(tax), 2)
	return target


def kind_of(bill) -> str:
	"""The supplier's kind (the claim register's reverse-charge classes read it the same way)."""
	category = bill.get("gst_category")
	if category == "Overseas" or bill.get("itc_classification") == "Import Of Service":
		return "import"
	if category == "Unregistered" or not bill.get("supplier_gstin"):
		return "unregistered"
	return "registered"


def _returns(gstin: str, from_period: str | None, to_period: str | None) -> list[str]:
	"""The GSTIN's GSTR-3B periods inside the range (a month of a quarterly filer counts as its quarter)."""
	from accounts_intelligence.gst.liability import gstr3b

	for period in (from_period, to_period):
		if period and not periods.is_valid(period):
			frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	first = periods.key(periods.return_period(gstin, from_period)) if from_period else None
	last = periods.key(periods.return_period(gstin, to_period)) if to_period else None
	return [p for p in gstr3b.return_periods(gstin)
			if (first is None or periods.key(p) >= first) and (last is None or periods.key(p) <= last)]  # fmt: skip


def _span(gstin: str, returns: list[str]):
	months = [m for p in returns for m in tieout.months(gstin, p)]
	return months, periods.to_date(months[0]), get_last_day(periods.to_date(months[-1]))


def _booked(gstin: str, start, end) -> dict:
	"""{bill: (posting date, the day it was booked)} of the GSTIN's reverse-charge bills posted between the days."""
	found = frappe.db.sql(
		f"""
		select pi.name, pi.posting_date, {BOOKED_ON} as booked_on from `tabPurchase Invoice` pi
		where pi.company = %(company)s and pi.company_gstin = %(gstin)s and pi.docstatus = 1
			and ifnull(pi.is_reverse_charge, 0) = 1 and ifnull(pi.is_opening, 'No') != 'Yes'
			and pi.posting_date between %(start)s and %(end)s
		order by pi.posting_date, pi.name
		""",
		{"company": gst.site_company(), "gstin": gstin, "start": start, "end": end},
		as_dict=True,
	)
	return {r.name: (getdate(r.posting_date), getdate(r.booked_on)) for r in found}


def _documents(gstin: str, months: list[str]) -> list:
	return frappe.db.sql(
		"""
		select name, bill_no, bill_date, supplier_name, supplier_gstin, doc_type, return_period_2b, taxable_value,
			igst, cgst, sgst, cess, link_doctype, link_name
		from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_2b = 1 and return_period_2b in %(months)s
			and ifnull(is_reverse_charge, 0) = 1
		order by bill_date, name
		""",
		{"gstin": gstin, "months": months},
		as_dict=True,
	)


def _filed(gstin: str, period: str, data: dict) -> dict | None:
	"""3.1(d) of the filed return per head, or None while it is not filed or cannot be read."""
	from accounts_intelligence.gst.liability import gstr3b

	if not periods.is_filed(gstin, period):
		return None
	record = data["records"].get((gstin, period))
	tables = gstr3b.filed_tables(data["raws"].get((gstin, period)), gstr3b._json(record.hand_tables) if record else None)
	table = (tables or {}).get("3.1d")
	return None if table is None else {h: flt(table.get(h), 2) for h in HEADS}


def statement(gstin: str, from_period: str | None = None, to_period: str | None = None) -> dict:
	"""The GSTIN's reverse charge, return by return (module docstring), with its bills, the reverse-charge documents of
	GSTR-2B and what needs a person. The range is by return period; left out, from the GST start period to today."""
	from accounts_intelligence.gst.liability import gstr3b

	returns = _returns(gstin, from_period, to_period)
	result = {"gstin": gstin, "from_period": returns[0] if returns else from_period,
			  "to_period": returns[-1] if returns else to_period, "months": [], "total": None, "bills": [],
			  "documents": [], "checks": []}  # fmt: skip
	if not returns:
		return result
	with periods.cached():
		months, start, end = _span(gstin, returns)
		of_month = {m: p for p in returns for m in tieout.months(gstin, p)}
		booked = _booked(gstin, start, end)
		loaded = bill_data.load("Purchase Invoice", list(booked))
		documents = _documents(gstin, months)
		linked = {d.link_name for d in documents if d.link_doctype == "Purchase Invoice" and d.link_name}
		ticked = set(frappe.get_all("Purchase Invoice", filters={"name": ["in", list(linked)], "is_reverse_charge": 1,
										  "docstatus": 1}, pluck="name")) if linked else set()  # fmt: skip
		document_of = {}
		if booked:
			for d in frappe.get_all(compare.INWARD, filters={"link_doctype": "Purchase Invoice", "link_name": ["in", list(booked)]},
									fields=["name", "link_name"], order_by="is_downloaded_from_2b desc, creation"):  # fmt: skip
				document_of.setdefault(d.link_name, d.name)
		data = gstr3b._load([gstin])
		rows = {}
		for period in returns:
			known = compare.gstr2b_state(gstin, tieout.months(gstin, period))[0] is None
			filed_on = periods.filing_date(gstin, period) if periods.is_filed(gstin, period) else None
			credit = tieout.books(gstin, period)["4A"]
			rows[period] = {
				"period": period, "filed_on": str(filed_on) if filed_on else None,
				"books": {"count": 0, "taxable": 0.0, **dict.fromkeys(HEADS, 0.0), "tax": 0.0},
				"kinds": {k: _some() for k in KINDS}, "late": _some(),
				"gstr2b": _some() if known else None, "no_bill": _some() if known else None,
				"filed": None, "short": None, "more": None,
				"credit": flt(_tax(credit["IMPS"]) + _tax(credit["ISRC"]), 2),
				"_filed_on": filed_on,
			}  # fmt: skip
		for name, (posted, booked_on) in booked.items():
			bill = loaded.get(name)
			if not bill:
				continue
			row = rows[of_month[periods.period_of(posted)]]
			tax, kind = _tax(bill.tax), kind_of(bill)
			late = bool(row["_filed_on"] and booked_on > row["_filed_on"])
			books = row["books"]
			books["count"] += 1
			books["taxable"] = flt(books["taxable"] + flt(bill.taxable), 2)
			for h in HEADS:
				books[h] = flt(books[h] + flt(bill.tax.get(h)), 2)
			books["tax"] = flt(books["tax"] + tax, 2)
			_put(row["kinds"][kind], tax)
			if late:
				_put(row["late"], tax)
			result["bills"].append({
				"doctype": "Purchase Invoice", "name": name, "bill_no": bill.get("bill_no"), "posting_date": str(posted),
				"period": row["period"], "supplier_name": bill.get("supplier_name") or bill.get("supplier"),
				"supplier_gstin": bill.get("supplier_gstin") or None, "kind": kind, "taxable": flt(bill.taxable, 2),
				**{h: flt(bill.tax.get(h), 2) for h in HEADS}, "tax": tax, "status": bill.get("ai_itc_status"),
				"claimed_in": bill.get("ai_itc_claimed_in") or None, "late": late, "nil": abs(tax) < 0.005,
				"document": document_of.get(name),
			})  # fmt: skip
		for d in documents:
			row = rows[of_month[d.return_period_2b]]
			heads = red.signed(d)
			tax = _tax(heads)
			bill = d.link_name if d.link_doctype and d.link_name else None
			if row["gstr2b"] is not None:
				_put(row["gstr2b"], tax)
				if not bill:
					_put(row["no_bill"], tax)
			sign = -1 if d.doc_type in red.CREDIT_NOTES else 1
			result["documents"].append({
				"name": d.name, "bill_no": d.bill_no, "bill_date": str(d.bill_date) if d.bill_date else None,
				"period": row["period"], "supplier_name": d.supplier_name, "supplier_gstin": d.supplier_gstin,
				"taxable": flt(sign * flt(d.taxable_value), 2), **heads, "tax": tax, "bill": bill,
				"bill_reverse_charge": (bill in ticked) if bill else None,
			})  # fmt: skip
		for period, row in rows.items():
			del row["_filed_on"]
			filed = _filed(gstin, period, data)
			if filed is None:
				continue
			row["filed"] = {**filed, "tax": _tax(filed)}
			gaps = [flt(row["books"][h] - filed[h], 2) for h in HEADS]
			row["short"] = flt(sum(g for g in gaps if g > 0), 2)
			row["more"] = flt(-sum(g for g in gaps if g < 0), 2)
	result["months"] = list(rows.values())
	result["total"] = _total(result["months"])
	result["checks"] = checks(result)
	return result


def _total(months: list[dict]) -> dict:
	def both(key):
		found = [m[key] for m in months if m[key] is not None]
		return {"count": sum(f["count"] for f in found), "tax": flt(sum(f["tax"] for f in found), 2)} if found else None

	def amount(key, of=None):
		found = [(m[key][of] if of else m[key]) for m in months if m[key] is not None]
		return flt(sum(found), 2) if found else None

	books = {"count": sum(m["books"]["count"] for m in months)}
	for k in ("taxable", *HEADS, "tax"):
		books[k] = flt(sum(m["books"][k] for m in months), 2)
	kinds = {k: {"count": sum(m["kinds"][k]["count"] for m in months),
				 "tax": flt(sum(m["kinds"][k]["tax"] for m in months), 2)} for k in KINDS}  # fmt: skip
	return {"books": books, "kinds": kinds, "late": both("late"), "gstr2b": both("gstr2b"), "no_bill": both("no_bill"),
			"filed": amount("filed", "tax"), "short": amount("short"), "more": amount("more"),
			"credit": amount("credit")}  # fmt: skip


def checks(result: dict) -> list[dict]:
	"""What needs a person: {key, title, detail, count, amount, tone}; the page lists each one's rows (show=key)."""
	found = []
	tolerance = gst.tolerance()
	short = [m for m in result["months"] if m["short"] is not None and m["short"] >= tolerance]
	if short:
		amount = flt(sum(m["short"] for m in short), 2)
		late_tax = flt(sum(min(m["late"]["tax"], m["short"]) for m in short), 2)
		late_bills = sum(m["late"]["count"] for m in short)
		named = ", ".join(f"{compare._month(m['period'])} {gst.money(m['short'])}" for m in short[:6])
		detail = f"In the books and not in 3.1(d) as filed: {named}{' and more' if len(short) > 6 else ''}."
		if late_tax >= tolerance:
			detail += f" Of it {gst.money(late_tax)} is on {_plural(late_bills, 'bill')} booked after the return was filed."
		detail += " Pay it in 3.1(d) of the next return, in cash and with interest; its credit goes in the same return."
		found.append({"key": "short", "title": f"Reverse-charge tax short in {_plural(len(short), 'filed return')}",
					  "detail": detail, "count": len(short), "amount": amount, "tone": RED})  # fmt: skip
	alone = [d for d in result["documents"] if not d["bill"] and _known(result, d["period"])]
	if alone:
		found.append({"key": "no_bill", "title": f"{_plural(len(alone), 'reverse-charge document')} in GSTR-2B with no bill",
					  "detail": "The supplier reported them under reverse charge: their tax is yours to pay in 3.1(d). Book "
								"each bill under reverse charge, or link the bill it belongs to.",
					  "count": len(alone), "amount": flt(sum(d["tax"] for d in alone), 2), "tone": AMBER})  # fmt: skip
	plain = [d for d in result["documents"] if d["bill"] and d["bill_reverse_charge"] is False]
	if plain:
		found.append({"key": "not_reverse_charge",
					  "title": f"{_plural(len(plain), 'reverse-charge document')} linked to a bill not under reverse charge",
					  "detail": "The supplier reported them under reverse charge and the bill is booked without it: the books "
								"charge no reverse-charge tax on it. Check the bill.",
					  "count": len(plain), "amount": flt(sum(d["tax"] for d in plain), 2), "tone": AMBER})  # fmt: skip
	nil = [b for b in result["bills"] if b["nil"]]
	if nil:
		value = gst.money(sum(b["taxable"] for b in nil))
		found.append({"key": "nil", "title": f"{_plural(len(nil), 'bill')} ticked reverse charge with no tax",
					  "detail": f"Their value ({value}) is in 3.1(d) with nothing to pay. Untick reverse charge where none "
								"applies (an exempt purchase), or add the tax.",
					  "count": len(nil), "amount": None, "tone": AMBER})  # fmt: skip
	return found


def _known(result: dict, period: str) -> bool:
	return any(m["period"] == period and m["gstr2b"] is not None for m in result["months"])


# ── Home ────────────────────────────────────────────────────────────────────


def home_part(gstin: str, period: str, found: dict) -> dict | None:
	"""Home's compare row of the return (found: the statement from the start period to it): the reverse-charge tax in
	the books | in GSTR-2B. GSTR-2B has registered suppliers only, so the gap is the registered suppliers' tax against
	it: tax on unregistered suppliers and imports is never a gap. None for a GSTIN with no reverse charge so far."""
	from accounts_intelligence.gst import home

	total = found["total"]
	if not total or not (total["books"]["count"] or found["documents"]):
		return None
	row = next((m for m in found["months"] if m["period"] == period), None)
	if not row:
		return None
	state, why = compare.gstr2b_state(gstin, tieout.months(gstin, period))
	erp = row["books"]["tax"]
	portal = row["gstr2b"]["tax"] if row["gstr2b"] is not None and not state else None
	gap = flt(row["kinds"]["registered"]["tax"] - portal, 2) if portal is not None else None
	if not state:
		state = "gap" if abs(gap) >= gst.tolerance() else "ok"
	notes = []
	outside = flt(row["kinds"]["unregistered"]["tax"] + row["kinds"]["import"]["tax"], 2)
	if outside:
		notes.append(f"{gst.money(outside)} is on unregistered suppliers or imports of services: not in GSTR-2B.")
	if row["no_bill"] and row["no_bill"]["count"]:
		notes.append(f"{_plural(row['no_bill']['count'], 'document')} in GSTR-2B with no bill ({gst.money(row['no_bill']['tax'])}).")
	if why:
		notes.append(why)
	short = " · ".join(home._short(n).rstrip(".") for n in notes) if notes else None
	drill = {"erp": home._drill("home.compare", gstin, period, row="rcm", side="erp")}
	if portal is not None:
		drill["portal"] = home._drill("home.compare", gstin, period, row="rcm", side="portal")
	part = home._part("Reverse charge (3.1(d)): tax in the books · in GSTR-2B", erp, portal, None, state, short, drill,
					  home._link(PAGE, gstin=gstin, period=period), " ".join(notes) or None,
					  unknown=("portal",) if state == "unknown" else ())  # fmt: skip
	part["gap"] = gap
	return part


def needs(found: dict, gstin: str | None) -> list[dict]:
	"""Home's Needs you items of the GSTINs' statements (found: {gstin: statement}), each check once for the company.
	Each link opens the page on everything up to the period (scope "open", as the statements are)."""
	merged = {}
	for g, result in found.items():
		for check in result["checks"]:
			item = merged.setdefault(check["key"], {"count": 0, "amount": None, "tone": check["tone"], "details": [],
													"title": check["title"], "gstins": []})  # fmt: skip
			item["count"] += check["count"]
			if check["amount"] is not None:
				item["amount"] = flt(flt(item["amount"]) + check["amount"], 2)
			item["tone"] = RED if RED in (item["tone"], check["tone"]) else AMBER
			item["details"].append(check["detail"] if len(found) == 1 else f"{g}: {check['detail']}")
			item["gstins"].append(g)
	titles = {
		"short": lambda n: f"Reverse-charge tax short in {_plural(n, 'filed return')}",
		"no_bill": lambda n: f"{_plural(n, 'reverse-charge document')} in GSTR-2B with no bill",
		"not_reverse_charge": lambda n: f"{_plural(n, 'reverse-charge document')} linked to a bill not under reverse charge",
		"nil": lambda n: f"{_plural(n, 'bill')} ticked reverse charge with no tax",
	}
	out = []
	for key, item in merged.items():
		one = gstin or (item["gstins"][0] if len(item["gstins"]) == 1 else None)
		out.append({"key": f"rcm_{key}", "title": titles[key](item["count"]), "detail": " ".join(item["details"]),
					"count": item["count"], "amount": item["amount"], "tone": item["tone"], "action": None,
					"link": {"page": PAGE, "params": {k: v for k, v in (("gstin", one), ("show", key), ("scope", "open")) if v}},
					"gstin": one})  # fmt: skip
	return out


def bill_names(gstin: str, months: list[str]) -> list[str]:
	"""The reverse-charge bills posted in the months (the documents behind a return's books)."""
	return list(_booked(gstin, periods.to_date(months[0]), get_last_day(periods.to_date(months[-1]))))


def document_rows(gstin: str, months: list[str]) -> list[dict]:
	"""The reverse-charge documents of GSTR-2B of the months, as breakup rows."""
	from accounts_intelligence.gst import breakup

	return [breakup.row(compare.INWARD, d.name, d.bill_date, red.signed(d), f"GSTR-2B, reverse charge: {d.doc_type}",
						party=d.supplier_name, party_gstin=d.supplier_gstin, document_no=d.bill_no, keys=HEADS)
			for d in _documents(gstin, months)]  # fmt: skip


# ── the return to file ──────────────────────────────────────────────────────


def warnings(gstin: str, period: str) -> list[dict]:
	"""Above the GSTR-3B to file: reverse-charge tax of the earlier filed returns that is not in them (to add to this
	return's 3.1(d)), and reverse-charge documents of this return's GSTR-2B with no bill. Each {text, link}."""
	from accounts_intelligence.gst.liability import gstr3b

	period = periods.return_period(gstin, period)
	if period not in gstr3b.return_periods(gstin):
		return []
	found = statement(gstin, None, period)
	own = {"gstin": gstin}
	out = []
	tolerance = gst.tolerance()
	short = [m for m in found["months"] if m["period"] != period and m["short"] is not None and m["short"] >= tolerance]
	if short:
		amount = flt(sum(m["short"] for m in short), 2)
		late = sum(m["late"]["count"] for m in short)
		text = (f"Reverse-charge tax of {gst.money(amount)} in the books of {_plural(len(short), 'earlier filed return')} "
				"is not in their 3.1(d)")  # fmt: skip
		if late:
			text += f" ({_plural(late, 'bill')} booked after the return was filed)"
		text += ": add it to 3.1(d) of this return and pay it in cash, with interest."
		out.append({"text": text, "link": {"page": PAGE, "params": {**own, "show": "short", "scope": "open"}}})
	row = next((m for m in found["months"] if m["period"] == period), None)
	if row and row["no_bill"] and row["no_bill"]["count"]:
		n = row["no_bill"]["count"]
		verb = "has" if n == 1 else "have"
		out.append({
			"text": f"{_plural(n, 'reverse-charge document')} in GSTR-2B of this return {verb} no bill: "
					f"{gst.money(row['no_bill']['tax'])} to pay in 3.1(d) that the books do not have.",
			"link": {"page": PAGE, "params": {**own, "period": period, "show": "no_bill"}},
		})  # fmt: skip
	return out
