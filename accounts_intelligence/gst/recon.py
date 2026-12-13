"""Reconciliation statements (round 6, comparison U3 / U12): six statements of one GSTIN's GSTR-3B period, each a walk
from one figure to the other — a start, Add / Less lines that explain the gap by documents or by figures of the returns,
an end — and what is left: the unexplained difference, nil within the tolerance (gst.tolerance) or a difference.

	gstr1_books  GSTR-1 books → GSTR-1 as filed (outward): the documents India Compliance's reconciliation finds missing
	             in GSTR-1, missing in the books or filed with other figures (the GSTR-1 page's differing rows)
	2b_books     ITC in GSTR-2B (GSTR-9 8A's rule: B2B, notes, e-commerce and amendments, not reverse charge, ITC
	             available) → ITC in the books (Purchase Invoices posted in the period's months from a registered
	             supplier, not reverse charge): documents with no bill, bills with no document or a document of another
	             period, tax that differs, items not eligible
	3b_2b        ITC in GSTR-2B → 4(A)(5) of GSTR-3B as filed (before it is filed: the claim register's 4(A)(5) to file):
	             documents not claimed, bills claimed without GSTR-2B or with an earlier period's (its document linked
	             to the bill, or found by supplier GSTIN and bill number), reclaims, and 4(B)(1) and 4(B)(2) as filed
	             against the reversals booked, both ways (Circular 170/02/2022: beyond them, reported in 4(A)(5) at
	             GSTR-2B and reversed in 4(B)(1) — section 17(5), rules 38 / 42 / 43 — or 4(B)(2); short of them, booked
	             and netted off 4(A)(5)). 4(B)(1) beyond the reversals booked is drilled to the bills whose blocked tax
	             it reverses, and any part no bill carries is named as such: a residual is never silent (B3, P1-8)
	gstr1_3b     GSTR-1 tax as filed → 3.1(a) + 3.1(b) tax of GSTR-3B as filed (the DRC-01B comparison): the GSTR-1
	             documents not filed as in the books, amendments reported in this GSTR-1, and the documents India
	             Compliance's GSTR-3B report (3.1(a) / (b)) and its GSTR-1 books count differently (in one only, or with
	             other figures); a report total beyond its documents is in the unexplained difference
	rcm_cash     reverse-charge tax in the books (3.1(d)) → reverse-charge tax paid in cash (6.1 as filed; the portal's
	             cash ledger is not imported): reverse-charge bills submitted after the return was filed
	liability    tax payable (6.1 as filed) → paid with each head's credit → paid in cash (6.1 as filed)

A statement: {key, title, start: {label, heads, drill}, lines: [{key, label, sign, heads, count, drill}], end: {label,
heads, drill}, unexplained: heads, state, why}. A line's heads are what it adds (sign "+") or takes away (sign "-"), as
its total says (a line whose heads differ in sign keeps them as they are, under the sign of their sum); a line with
nothing in it is left out. unexplained = end − start − the lines (signed). state: "nil" when every head of it is within
the tolerance, "difference" otherwise, "not_known" when a side is not here: start / end heads, lines and unexplained are
then None / [] (never zeros) and why says which side and why. why may also say the basis of a known statement. Every
figure drills (breakup "recon.line", or the page figure it is): its documents, rows + reconcile = the figure. Nothing
here writes.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, get_last_day

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods, tieout

HEADS = bills.HEADS
KEYS = ("gstr1_books", "2b_books", "3b_2b", "gstr1_3b", "rcm_cash", "liability")
NIL, DIFFERENCE, NOT_KNOWN = "nil", "difference", "not_known"
STATES = (NIL, DIFFERENCE, NOT_KNOWN)
FIGURE = "recon.line"
INWARD = "GST Inward Supply"
RECORD = tieout.DOCTYPE
TITLES = {
	"gstr1_books": "GSTR-1 as filed against the books (outward supplies)",
	"2b_books": "GSTR-2B against ITC in the books",
	"3b_2b": "GSTR-3B ITC claimed (4(A)(5)) against GSTR-2B",
	"gstr1_3b": "GSTR-1 tax against GSTR-3B 3.1 tax (DRC-01B)",
	"rcm_cash": "Reverse-charge tax against tax paid in cash",
	"liability": "Tax payable, credit used and cash paid (6.1)",
}
HEAD_LABEL = {"igst": "IGST", "cgst": "CGST", "sgst": "SGST", "cess": "Cess"}


# ── shape ───────────────────────────────────────────────────────────────────


def _heads(values, sign=1) -> dict:
	return {h: flt(sign * flt((values or {}).get(h)), 2) + 0.0 for h in HEADS}  # + 0.0: never -0.0


def _plus(a, b, sign=1) -> dict:
	return {h: flt(flt((a or {}).get(h)) + sign * flt((b or {}).get(h)), 2) + 0.0 for h in HEADS}


def _total(rows, keys=HEADS) -> dict:
	return {h: flt(sum(flt(r.get(h)) for r in rows), 2) for h in keys}


def _nonzero(values) -> bool:
	return any(abs(flt((values or {}).get(h))) >= 0.005 for h in HEADS)


def _month(period: str) -> str:
	return periods.month_label(period) if periods.is_valid(period) else str(period)


def side(label, heads, rows=None, drill=None) -> dict:
	"""The start or the end of a statement; rows: its documents (a list, or a function that gives them), drill: the
	page figure it is (when it is one), else it opens its rows."""
	return {"label": label, "heads": None if heads is None else _heads(heads), "drill": drill, "_rows": rows}


def line(key, label, signed, rows=None, count=None) -> dict:
	"""A line of the walk: signed is what it adds to the start (negative: what it takes away); rows its documents, each
	with what it adds (a list, or a function that gives them)."""
	signed = _heads(signed)
	sign = "-" if sum(signed.values()) < 0 else "+"
	return {"key": key, "label": label, "sign": sign, "heads": _heads(signed, -1 if sign == "-" else 1),
			"count": count if count is not None else (len(rows) if isinstance(rows, list) else None),
			"_signed": signed, "_rows": rows}  # fmt: skip


def statement(key, start, lines, end, why=None) -> dict:
	"""The statement from its start, lines and end: what the lines leave of end − start is the unexplained difference."""
	lines = [x for x in lines if _nonzero(x["_signed"])]
	moved = {h: flt(sum(x["_signed"][h] for x in lines), 2) for h in HEADS}
	unexplained = {h: flt(flt(end["heads"][h]) - flt(start["heads"][h]) - moved[h], 2) + 0.0 for h in HEADS}
	state = DIFFERENCE if any(abs(v) >= gst.tolerance() for v in unexplained.values()) else NIL
	return {"key": key, "title": TITLES[key], "start": start, "lines": lines, "end": end, "unexplained": unexplained,
			"state": state, "why": why}  # fmt: skip


def not_known(key, start_label, end_label, why) -> dict:
	return {"key": key, "title": TITLES[key], "start": side(start_label, None), "lines": [], "end": side(end_label, None),
			"unexplained": None, "state": NOT_KNOWN, "why": why}  # fmt: skip


def _record_row(gstin, period, values, note, sign=1) -> dict:
	"""One row for a figure of the filed GSTR-3B: the portal gives the return's figures, not documents behind them."""
	from accounts_intelligence.gst import breakup

	return breakup.row(RECORD, tieout.name_of(gstin, period), periods.filing_date(gstin, period), values, note, sign,
					   keys=HEADS)  # fmt: skip


# ── context ─────────────────────────────────────────────────────────────────


class Context:
	"""One GSTIN's return period and what more than one statement reads, read once."""

	def __init__(self, gstin: str, period: str):
		self.gstin = gstin
		self.period = periods.return_period(gstin, period)
		self.months = tieout.months(gstin, self.period)
		self.memo = {}

	def once(self, key, compute):
		if key not in self.memo:
			self.memo[key] = compute()
		return self.memo[key]

	@property
	def label(self) -> str:
		return _month(self.period)

	def filed(self) -> bool:
		return periods.is_filed(self.gstin, self.period)

	def gstr1_row(self):
		from accounts_intelligence.gst.sales import gstr1

		return self.once("gstr1_row", lambda: gstr1.row_of(self.gstin, self.period))

	def gstr1_record(self):
		from accounts_intelligence.gst.sales import gstr1

		return self.once("gstr1_record", lambda: gstr1.load(self.gstin, self.period))

	def gstr3b_row(self):
		from accounts_intelligence.gst.liability import gstr3b

		return self.once("gstr3b_row", lambda: gstr3b.row_of(self.gstin, self.period))

	def raw(self):
		return self.once("raw", lambda: frappe.db.get_value(RECORD, tieout.name_of(self.gstin, self.period), "filed_json"))

	def filed_tables(self):
		from accounts_intelligence.gst.liability import gstr3b

		def read():
			hand = frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(self.gstin, self.period), "hand_tables")
			return gstr3b.filed_tables(self.raw(), gstr3b._json(hand))

		return self.once("filed_tables", read)

	def table4(self):
		return self.once("table4", lambda: tieout.books(self.gstin, self.period))

	def ask(self):
		"""A breakup request's state (memo) for its helpers that read India Compliance's reports."""
		return self.once("ask", lambda: frappe._dict(gstin=self.gstin, period=self.period, memo={}))


# ── 1: GSTR-1 books → GSTR-1 as filed ───────────────────────────────────────


def _gstr1_known(ctx) -> str | None:
	"""Why GSTR-1's books and filed figures are not both here (None when they are, worked out since its documents and
	filed data last changed)."""
	from accounts_intelligence.gst.sales import gstr1

	status = ctx.gstr1_row()["status"]
	if status == gstr1.UNKNOWN:
		return f"GSTR-1 {ctx.label}: its filing status is not known (fetch it on Portal data)."
	if status in gstr1.UNFILED:
		return f"GSTR-1 {ctx.label} is not filed ({status.lower()}): there is no filed figure to reach."
	if status == gstr1.FILED_NO_DATA:
		return f"GSTR-1 {ctx.label} is filed but its figures are not downloaded (Portal data)."
	if status == gstr1.NOT_COMPUTED:
		return (f"GSTR-1 {ctx.label} is not worked out since its sales documents or filed data changed: recompute it "
				"on the GSTR-1 page.")  # fmt: skip
	return None


def _not_in_tax() -> frozenset:
	"""India Compliance's GSTR-1 subcategories whose tax is not in the return's total (HSN, documents issued, supplies
	under reverse charge or through an e-commerce operator under section 9(5))."""
	from india_compliance.gst_india.utils.gstr_1 import SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAX

	return frozenset(SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAX)


GSTR1_PARTS = {"Missing in GSTR-1": "missing_in_gstr1", "Missing in Books": "missing_in_books", "Mismatch": "mismatch"}


def _gstr1_parts(ctx, sign=1) -> dict:
	"""{part: rows} of the GSTR-1 record's differing rows that count in its tax, each row with what it moves from the
	books to the filed return (times sign: -1 from the filed return to the books)."""
	from accounts_intelligence.gst import breakup

	skip = _not_in_tax()
	found = {part: [] for part in GSTR1_PARTS.values()}
	for r in (ctx.gstr1_record() or {}).get("rows", {}).get("rows", []):
		part = GSTR1_PARTS.get(r.get("match_status"))
		if not part or r.get("subcategory") in skip:
			continue
		if part == "missing_in_gstr1":
			moves = _heads(r["books"], -1)
		elif part == "missing_in_books":
			moves = _heads(r["filed"])
		else:
			moves = _plus(r["filed"], r["books"], -1)
		if not _nonzero(moves):
			continue
		note = f"{r['subcategory']}: {r['match_status']}" + (f" ({r['differences']})" if r.get("differences") else "")
		found[part].append(breakup.row(r.get("doctype") or "", r.get("name") or r.get("document_number") or r.get("key"),
									   r.get("document_date"), moves, note, sign, party=r.get("customer_name"),
									   party_gstin=r.get("customer_gstin"), document_no=r.get("document_number"),
									   keys=HEADS))  # fmt: skip
	return found


def _truncated(ctx) -> str | None:
	data = (ctx.gstr1_record() or {}).get("rows") or {}
	if not data.get("truncated"):
		return None
	hidden = data.get("total", 0) - len(data.get("rows") or [])
	return f"{hidden} more differing GSTR-1 documents are not kept (the first {len(data.get('rows') or [])} are): their part is in the unexplained difference."


def gstr1_books(ctx) -> dict:
	from accounts_intelligence.gst import breakup

	start_label = "GSTR-1 books: the period's sales documents (India Compliance's GSTR-1 computation)"
	end_label = "GSTR-1 as filed (this period's documents; amendments of earlier periods apart)"
	why = _gstr1_known(ctx)
	if why:
		return not_known("gstr1_books", start_label, end_label, why)
	record = ctx.gstr1_record()
	parts = _gstr1_parts(ctx)
	lines = [
		line("missing_in_gstr1", "Less: in the books, not in the filed GSTR-1", _total(parts["missing_in_gstr1"]),
			 parts["missing_in_gstr1"]),
		line("missing_in_books", "Add: in the filed GSTR-1, not in the books", _total(parts["missing_in_books"]),
			 parts["missing_in_books"]),
		line("mismatch", "Add / less: filed with other figures than the books (filed − books)", _total(parts["mismatch"]),
			 parts["mismatch"]),
	]  # fmt: skip
	start = side(start_label, record["books"], drill=breakup.drill("gstr1.books", ctx.gstin, ctx.period))
	end = side(end_label, record["filed"], drill=breakup.drill("gstr1.filed", ctx.gstin, ctx.period))
	return statement("gstr1_books", start, lines, end, _truncated(ctx))


# ── 2 and 3: GSTR-2B → books, GSTR-2B → GSTR-3B 4(A)(5) ─────────────────────


def _two_b(ctx):
	"""(GSTR-2B's documents of the months as GSTR-9 8A counts them, each {row, link, original}; None and why while a
	month's GSTR-2B is not here)."""
	from accounts_intelligence.gst import breakup, compare

	def read():
		state, why = compare.gstr2b_state(ctx.gstin, ctx.months)
		if state:
			return None, why
		rows = breakup.gstr2b_rows(ctx.gstin, ctx.months, HEADS)
		names = list({r["name"] for r in rows})
		meta = {}
		for first in range(0, len(names), 1000):
			for d in frappe.get_all(INWARD, filters={"name": ["in", names[first : first + 1000]]},
									fields=["name", "link_doctype", "link_name"]):  # fmt: skip
				meta[d.name] = d
		docs = []
		for r in rows:
			d = meta.get(r["name"]) or {}
			link = (d.get("link_doctype"), d.get("link_name")) if d.get("link_name") else None
			# gstr2b_rows: a document's own row says "GSTR-2B: <type>"; the original of an amendment, taken back, does not
			docs.append(frappe._dict(row=r, link=link, original=not (r.get("note") or "").startswith("GSTR-2B:")))
		return docs, None

	return ctx.once("two_b", read)


def _start_2b(ctx, docs) -> dict:
	from accounts_intelligence.gst import breakup

	return side("ITC in GSTR-2B (ITC available, not reverse charge; credit notes less; an amendment as amended less "
				"original)", _total([d.row for d in docs]),
				drill=breakup.drill("home.compare", ctx.gstin, ctx.period, row="purchases", side="portal"))  # fmt: skip


def _bills_posted(ctx) -> dict:
	"""{(doctype, name): bill} of Purchase Invoices posted in the months from a registered supplier, not reverse charge."""

	def read():
		start, end = periods.to_date(ctx.months[0]), get_last_day(periods.to_date(ctx.months[-1]))
		names = frappe.get_all(
			"Purchase Invoice",
			filters={"company": gst.site_company(), "company_gstin": ctx.gstin, "docstatus": 1,
					 "posting_date": ["between", [start, end]], "is_reverse_charge": 0, "is_opening": ["!=", "Yes"],
					 "supplier_gstin": ["is", "set"]},
			pluck="name",
		)  # fmt: skip
		return {("Purchase Invoice", n): b for n, b in bills.load("Purchase Invoice", names).items()}

	return ctx.once("posted", read)


def _bills_claimed(ctx) -> dict:
	"""{(doctype, name): bill} of the register's 4(A)(5): bills claimed in the return, of row "all other ITC"."""

	def read():
		found = {}
		for doctype in gst.DOCTYPES:
			names = frappe.get_all(doctype, filters={"company_gstin": ctx.gstin, "ai_itc_status": gst.STATUS_CLAIMED,
													 "ai_itc_claimed_in": ctx.period, "docstatus": 1}, pluck="name")  # fmt: skip
			for n, b in bills.load(doctype, names).items():
				if b.row_3b == "OTH":
					found[(doctype, n)] = b
		return found

	return ctx.once("claimed", read)


def _linked_bills(ctx, docs) -> dict:
	"""{(doctype, name): bill} of the bills the documents are linked to (loaded once per doctype)."""

	def read():
		wanted = {}
		for d in docs:
			if d.link and d.link[0] in gst.DOCTYPES:
				wanted.setdefault(d.link[0], set()).add(d.link[1])
		found = {}
		for doctype, names in wanted.items():
			for n, b in bills.load(doctype, list(names)).items():
				found[(doctype, n)] = b
		return found

	return ctx.once("linked", read)


OTHER_FIELDS = ["name", "link_name", "bill_no", "supplier_gstin", "is_downloaded_from_2b", "return_period_2b",
				"is_downloaded_from_ims", "is_downloaded_from_2a", "itc_availability", "is_reverse_charge"]  # fmt: skip


def _bill_key(supplier_gstin, bill_no) -> tuple:
	return ((supplier_gstin or "").strip().upper(), (bill_no or "").strip().upper())


def _other_documents(ctx, keys, wanted=None) -> dict:
	"""{(doctype, bill): [its supplier documents]} of the bills (any period, from GSTR-2B, IMS or GSTR-2A); a bill with
	none linked to it (wanted: the bills) also gets the documents of another period's GSTR-2B linked to no bill with its
	supplier GSTIN and bill number (marked unlinked): the document is there, not yet matched."""
	by_doctype = {}
	for doctype, name in keys:
		by_doctype.setdefault(doctype, []).append(name)
	found = {}
	for doctype, names in by_doctype.items():
		for first in range(0, len(names), 1000):
			for d in frappe.get_all(INWARD, filters={"link_doctype": doctype, "link_name": ["in", names[first : first + 1000]]},
									fields=OTHER_FIELDS):  # fmt: skip
				found.setdefault((doctype, d.link_name), []).append(d)
	bare = {}
	for key in keys:
		bill = (wanted or {}).get(key)
		if key not in found and bill and bill.get("supplier_gstin") and bill.get("bill_no"):
			bare[_bill_key(bill.supplier_gstin, bill.bill_no)] = key
	if bare:
		numbers = list({number for _gstin, number in bare})
		for first in range(0, len(numbers), 1000):
			for d in frappe.get_all(
				INWARD,
				filters={"company_gstin": ctx.gstin, "is_downloaded_from_2b": 1, "return_period_2b": ["not in", ctx.months],
						 "bill_no": ["in", numbers[first : first + 1000]], "link_name": ["is", "not set"]},
				fields=OTHER_FIELDS,
			):  # fmt: skip
				key = bare.get(_bill_key(d.supplier_gstin, d.bill_no))
				if key:
					found.setdefault(key, []).append(frappe._dict(d, unlinked=True))
	return found


def _bill_part(ctx, bill, docs) -> tuple[str, str]:
	"""(part, note) of a bill with no document in the statement's GSTR-2B: its document is in another period's GSTR-2B,
	in this one but not counted (no ITC available, reverse charge), in IMS or GSTR-2A only, or there is none."""
	other = [d for d in docs if d.is_downloaded_from_2b and d.return_period_2b and d.return_period_2b not in ctx.months]
	if other:
		return "doc_other_period", (f"{other[0].bill_no}: in GSTR-2B of {_month(other[0].return_period_2b)}"
									+ (" (not linked to the bill: matched by supplier GSTIN and bill number)"
									   if other[0].get("unlinked") else ""))  # fmt: skip
	if any(d.is_downloaded_from_2b for d in docs):
		return "doc_not_counted", "Its document in GSTR-2B has no ITC available or is under reverse charge"
	if any(d.is_downloaded_from_ims or d.is_downloaded_from_2a for d in docs):
		return "doc_not_in_2b", "Its document is in IMS / GSTR-2A, not in GSTR-2B yet"
	return "no_doc", "No supplier document"


def _walk_2b(ctx, docs, wanted: dict, doc_part) -> dict:
	"""{part: rows} from GSTR-2B's documents to the wanted bills: documents not on a wanted bill (doc_part(doc, bill) ->
	(part, note)), taken away; wanted bills with no document in it, added with their ITC (_bill_part); for each wanted bill
	with its documents, the bill's tax less theirs ("differs") and the tax of its items not eligible for ITC
	("ineligible", taken away). Each row says what it moves."""
	from accounts_intelligence.gst import breakup

	parts = {}

	def add(part, r):
		parts.setdefault(part, []).append(r)

	linked = _linked_bills(ctx, docs)
	paired = {}
	for d in docs:
		r = d.row
		if not d.original and d.link and d.link in wanted:
			paired.setdefault(d.link, []).append(r)
			continue
		if d.original:
			part, note = "amendment", "Original of a document amended in this GSTR-2B (counted in an earlier one)"
		else:
			part, note = doc_part(d, linked.get(d.link) if d.link else None)
		add(part, dict(r, **{h: flt(-flt(r[h]), 2) for h in ("taxable", *HEADS)}, note=note, line=part))
	alone = [k for k in wanted if k not in paired]
	others = _other_documents(ctx, alone, wanted) if alone else {}
	taxable = {}
	for doctype in {k[0] for k in wanted}:
		taxable.update({(doctype, n): v for n, v in breakup._taxable(doctype, [k[1] for k in wanted if k[0] == doctype]).items()})
	for key in sorted(wanted, key=lambda k: (str(wanted[k].posting_date), k)):
		bill = wanted[key]
		if key in paired:
			documents = _total(paired[key])
			differs = _plus(bill.tax, documents, -1)
			if _nonzero(differs):
				names = ", ".join(sorted({r["document_no"] or r["name"] for r in paired[key]}))
				add("differs", breakup.bill_row(key[0], bill, differs, None, f"Bill less its GSTR-2B document ({names})",
												tag="differs"))  # fmt: skip
			ineligible = _plus(bill.itc, bill.tax, -1)
			if _nonzero(ineligible):
				add("ineligible", breakup.bill_row(key[0], bill, ineligible, None, "Tax on items not eligible for ITC",
												   tag="ineligible"))  # fmt: skip
			continue
		part, note = _bill_part(ctx, bill, others.get(key, []))
		add(part, breakup.bill_row(key[0], bill, bill.itc, taxable.get(key), note, tag=part))
	return parts


def _lines(parts, labels) -> list:
	return [line(part, label, _total(parts.get(part, [])), parts.get(part, [])) for part, label in labels]


BILL_LINES_2B = (
	("doc_other_period", "Add: bills whose document is in another period's GSTR-2B"),
	("doc_not_counted", "Add: bills whose document in GSTR-2B has no ITC available or is under reverse charge"),
	("doc_not_in_2b", "Add: bills whose document is in IMS or GSTR-2A, not in GSTR-2B yet"),
	("no_doc", "Add: bills with no supplier document"),
	("differs", "Add / less: bills whose tax differs from their GSTR-2B document (bill − document)"),
	("ineligible", "Less: tax on bill items not eligible for ITC (section 17(5) and the like)"),
)


def two_b_books(ctx) -> dict:
	from accounts_intelligence.gst import breakup

	start_label = "ITC in GSTR-2B"
	end_label = "ITC in the books: bills posted in the period from registered suppliers, not reverse charge"
	docs, why = _two_b(ctx)
	if docs is None:
		return not_known("2b_books", start_label, end_label, why)
	wanted = _bills_posted(ctx)

	def doc_part(d, bill):
		if not bill or bill.docstatus != 1:
			return "no_bill", "In GSTR-2B, no bill in the books"
		return "bill_elsewhere", f"Its bill {bill.name} is posted on {bill.posting_date}" + (
			"" if periods.period_of(bill.posting_date) not in ctx.months else " (reverse charge, or not a registered-supplier bill)")

	parts = _walk_2b(ctx, docs, wanted, doc_part)
	lines = _lines(parts, (
		("no_bill", "Less: in GSTR-2B, no bill in the books"),
		("bill_elsewhere", "Less: in GSTR-2B, its bill posted in another period"),
		("amendment", "Add: originals of documents amended in this GSTR-2B (GSTR-2B counts amended less original)"),
		*BILL_LINES_2B,
	))  # fmt: skip
	rows = lambda: breakup.bill_rows("Purchase Invoice", [k[1] for k in wanted], note="Posted in the period")  # noqa: E731
	end = side(end_label, _total([{h: b.itc[h] for h in HEADS} for b in wanted.values()]), rows)
	return statement("2b_books", _start_2b(ctx, docs), lines, end)


def _filed_4(ctx):
	"""(the filed Table 4, None and why) of a filed return."""
	record = frappe.db.get_value(RECORD, tieout.name_of(ctx.gstin, ctx.period), ["filed", "status"], as_dict=True)
	filed = json.loads(record.filed) if record and record.filed else None
	if filed is None:
		if record and record.status == "Unreadable":
			return None, f"GSTR-3B {ctx.label} is filed; its Table 4 cannot be read (enter it by hand on the GSTR-3B page)."
		return None, f"GSTR-3B {ctx.label} is filed; its figures are not downloaded (Portal data)."
	return filed, None


def three_b_two_b(ctx) -> dict:
	from accounts_intelligence.gst import breakup

	start_label = "ITC in GSTR-2B"
	filed = ctx.filed()
	end_label = ("4(A)(5) All other ITC, GSTR-3B as filed" if filed else
				 "4(A)(5) All other ITC to file: the claim register (GSTR-3B not filed yet)")  # fmt: skip
	docs, why = _two_b(ctx)
	if docs is None:
		return not_known("3b_2b", start_label, end_label, why)
	table4, filed_4 = ctx.table4(), None
	if filed:
		filed_4, why = _filed_4(ctx)
		if filed_4 is None:
			return not_known("3b_2b", start_label, end_label, why)
	wanted = _bills_claimed(ctx)

	def doc_part(d, bill):
		if not bill or bill.docstatus != 1:
			return "no_bill", "In GSTR-2B, no bill in the books"
		if bill.ai_itc_status == gst.STATUS_CLAIMED and bill.ai_itc_claimed_in != ctx.period:
			return "claimed_elsewhere", f"Its bill {bill.name} is claimed in {_month(bill.ai_itc_claimed_in)}"
		if bill.ai_itc_status == gst.STATUS_CLAIMED:
			return "claimed_other_row", f"Its bill {bill.name} is claimed in 4(A) {bill.row_3b}, not 4(A)(5)"
		return "not_claimed", f"Its bill {bill.name} is {(bill.ai_itc_status or 'not in the register').lower()}" + (
			f" ({bill.ai_itc_defer_reason})" if bill.ai_itc_defer_reason else "")

	parts = _walk_2b(ctx, docs, wanted, doc_part)
	lines = _lines(parts, (
		("no_bill", "Less: in GSTR-2B, no bill in the books"),
		("not_claimed", "Less: in GSTR-2B, its bill not claimed (deferred or not claimable)"),
		("claimed_elsewhere", "Less: in GSTR-2B, its bill claimed in another return"),
		("claimed_other_row", "Less: in GSTR-2B, its bill claimed in another row of 4(A)"),
		("amendment", "Add: originals of documents amended in this GSTR-2B (GSTR-2B counts amended less original)"),
		("doc_other_period", "Add: claimed now, its document in another period's GSTR-2B (earlier-period GSTR-2B)"),
		("doc_not_counted", "Add: claimed, its document in GSTR-2B has no ITC available or is under reverse charge"),
		("doc_not_in_2b", "Add: claimed without GSTR-2B: its document is in IMS or GSTR-2A only"),
		("no_doc", "Add: claimed without a supplier document"),
		*BILL_LINES_2B[4:],
	))  # fmt: skip
	reclaim = table4["reclaim"]
	lines.append(line("reclaim", "Add: ITC reclaimed this return, reversed earlier (reported in 4(A)(5))", reclaim,
					  lambda: breakup.register_rows(ctx.gstin, ctx.period, "reclaim")))  # fmt: skip
	if filed_4 is None:
		end = side(end_label, _plus(table4["4A"]["OTH"], reclaim),
				   drill=breakup.drill("3b.prepare", ctx.gstin, ctx.period, path="4.A.OTH"))  # fmt: skip
		return statement("3b_2b", _start_2b(ctx, docs), lines, end)
	for row in ("RUL", "OTH"):
		lines += _reversal_lines(ctx, filed_4["4B"][row], table4["4B"][row], row, wanted)
	end = side(end_label, filed_4["4A"]["OTH"], drill=breakup.drill("table4.filed", ctx.gstin, ctx.period, part="4A:OTH"))
	return statement("3b_2b", _start_2b(ctx, docs), lines, end)


REVERSAL_LINES = {
	# row of 4(B): (key suffix, the row in words, line beyond the reversals booked, line short of them)
	"RUL": ("4b1", "4(B)(1) rules 38 / 42 / 43 and section 17(5)",
			"Add: reported in 4(A)(5) at GSTR-2B and reversed in 4(B)(1) as filed, beyond the reversals booked (Circular "
			"170/02/2022: section 17(5), rules 38 / 42 / 43)",
			"Less: reversals booked as 4(B)(1), not reported in 4(B)(1) as filed: netted off 4(A)(5)"),
	"OTH": ("4b2", "4(B)(2) others",
			"Add: reported in 4(A)(5) and reversed in 4(B)(2) as filed, beyond the reversals booked (Circular 170/02/2022)",
			"Less: reversals booked, not reported in 4(B)(2) as filed: netted off 4(A)(5)"),
}  # fmt: skip


def _blocked_rows(ctx, claimed: dict, heads: set) -> list:
	"""Rows of the bills of 4(A)(5) with tax on items not eligible for ITC (section 17(5) and the like), of the heads: the
	register claims their eligible part only, so reported in 4(A)(5) at GSTR-2B their blocked tax is reversed in 4(B)(1)."""
	from accounts_intelligence.gst import breakup

	out = []
	for key in sorted(claimed, key=lambda k: (str(claimed[k].posting_date), k)):
		bill = claimed[key]
		blocked = {h: flt(flt(bill.tax[h]) - flt(bill.itc[h]), 2) if h in heads else 0.0 for h in HEADS}
		if _nonzero(blocked):
			out.append(breakup.bill_row(key[0], bill, blocked, None, "Tax on items not eligible for ITC (section 17(5)): "
										"reported in 4(A)(5) at GSTR-2B, reversed in 4(B)(1)", tag="reversed_4b1"))  # fmt: skip
	return out


def _reversal_lines(ctx, filed, booked, row="OTH", claimed=None) -> list:
	"""4(B)(1) or 4(B)(2) (row RUL / OTH) as filed against the reversals booked (the register's), head by head and both
	ways (Circular 170/02/2022): beyond them, ITC reported in 4(A)(5) at GSTR-2B and reversed in that row (added); short
	of them, reversals booked and netted off 4(A)(5) instead of reported in it (taken away). Each line's documents, of its
	heads: beyond 4(B)(1), the bills of 4(A)(5) whose blocked tax it reverses (claimed: the register's 4(A)(5) bills) and
	what of it no bill carries, named so; otherwise the filed row and, taken away, the reversal journal entries booked —
	never what 4(A)(5) leaves."""
	from accounts_intelligence.gst import breakup

	suffix, what, beyond, short = REVERSAL_LINES[row]
	gap = _plus(filed, booked, -1)
	booked_rows = breakup.register_rows(ctx.gstin, ctx.period, f"4B:{row}")
	out = []
	for key, label, wanted in ((f"reversed_{suffix}", beyond, lambda v: v >= 0.005),
							   (f"netted_{suffix}", short, lambda v: v <= -0.005)):  # fmt: skip
		heads = {h for h in HEADS if wanted(gap[h])}
		if not heads:
			continue
		only = lambda values, sign=1: {h: flt(sign * flt((values or {}).get(h)), 2) if h in heads else 0.0 for h in HEADS}  # noqa: E731
		if row == "RUL" and key.startswith("reversed"):
			rows = _blocked_rows(ctx, claimed or {}, heads)
			rest = _plus(only(gap), _total(rows), -1)
			if _nonzero(rest):
				journals = ", ".join(r["name"] for r in booked_rows if _nonzero(only(r))) or "none"
				rows.append(_record_row(ctx.gstin, ctx.period, rest, f"{what} as filed, less the reversals booked "
										f"({journals}) and the bills listed: no document behind it"))  # fmt: skip
		else:
			rows = [_record_row(ctx.gstin, ctx.period, only(filed), f"{what}, as filed")]
			rows += [dict(r, **only(r, -1), note=f"{r['note']}: booked") for r in booked_rows if _nonzero(only(r))]
		out.append(line(key, label, only(gap), rows))
	return out


# ── 4: GSTR-1 tax → GSTR-3B 3.1(a) + 3.1(b) tax ─────────────────────────────


def _gstr3b_known(ctx, tables=("3.1a", "3.1b"), sides=("books", "filed")) -> str | None:
	"""Why the filed GSTR-3B's tables (both sides) are not here; None when they are."""
	from accounts_intelligence.gst.liability import gstr3b

	if not ctx.filed():
		return f"GSTR-3B {ctx.label} is not filed: there is no filed figure to reach."
	row = ctx.gstr3b_row()
	if row["status"] == gstr3b.AWAITING:
		return f"GSTR-3B {ctx.label} is filed but its figures are not downloaded (Portal data)."
	if row["status"] == gstr3b.NOT_WORKED_OUT:
		return f"GSTR-3B {ctx.label} is not worked out yet: open it on the GSTR-3B page."
	missing = [t for t in tables for s in sides if (row["tables"].get(t) or {}).get(s) is None]
	if missing:
		names = ", ".join(dict.fromkeys(missing))
		return f"GSTR-3B {ctx.label}: {names} cannot be read from the filed return or the books."
	return None


REPORT_LINES = (
	("reports_3b_only", "Add: sales in India Compliance's GSTR-3B report (3.1(a) / (b)), not in its GSTR-1 books"),
	("reports_gstr1_only", "Less: sales in India Compliance's GSTR-1 books, not in its GSTR-3B report (3.1(a) / (b))"),
	("reports_differ", "Add / less: sales in both reports with other figures (GSTR-3B report − GSTR-1 books)"),
)


def _report_parts(ctx) -> dict:
	"""{part: rows} of the documents India Compliance's GSTR-3B report (3.1(a) + 3.1(b)) and its GSTR-1 books count
	differently, by document number, each with what it moves from the GSTR-1 books to the GSTR-3B report: in the
	GSTR-3B report only, in the GSTR-1 books only, in both with other figures. What no document carries (a report's
	total beyond its documents) is not a line: it is in the unexplained difference."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	three_b, _raw = breakup.table_rows(ctx.ask(), ctx.gstin, ctx.period, ("3.1a", "3.1b"), HEADS)
	data = gstr1.books_data(ctx.gstin, ctx.period, gstr1.filing_preference(ctx.gstin, ctx.period))

	def by_number(rows) -> dict:
		found = {}
		for r in rows:
			doc = found.setdefault(r.get("name") or r.get("document_no") or "", {"row": r, "heads": dict.fromkeys(HEADS, 0.0)})
			for h in HEADS:
				doc["heads"][h] += flt(r.get(h))
		return found

	report, books = by_number(three_b), by_number(breakup.gstr1_docs(data, None))
	parts = {key: [] for key, _label in REPORT_LINES}
	for number in sorted(set(report) | set(books), key=lambda n: (str((report.get(n) or books[n])["row"].get("date")), n)):
		in_3b, in_1 = report.get(number), books.get(number)
		moves = _plus(in_3b and in_3b["heads"], in_1 and in_1["heads"], -1)
		if not _nonzero(moves):
			continue
		if in_3b and in_1:
			part = "reports_differ"
			note = (f"GSTR-3B report {gst.money(sum(in_3b['heads'].values()))}, GSTR-1 books "
					f"{gst.money(sum(in_1['heads'].values()))}")  # fmt: skip
		elif in_3b:
			part, note = "reports_3b_only", f"In the GSTR-3B report ({in_3b['row'].get('note') or '3.1'}), not in the GSTR-1 books"
		else:
			part, note = "reports_gstr1_only", f"In the GSTR-1 books ({in_1['row'].get('note') or 'GSTR-1'}), not in the GSTR-3B report"
		ref = (in_3b or in_1)["row"]
		parts[part].append(breakup.row(ref.get("doctype") or "", ref.get("name") or number, ref.get("date"), moves, note,
									   party=ref.get("party"), party_gstin=ref.get("party_gstin"),
									   document_no=ref.get("document_no"), keys=HEADS))  # fmt: skip
	return parts


def gstr1_3b(ctx) -> dict:
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	start_label = "GSTR-1 tax as filed (this period's documents)"
	end_label = "GSTR-3B 3.1(a) + 3.1(b) tax as filed"
	why = _gstr1_known(ctx) or _gstr3b_known(ctx)
	if why:
		return not_known("gstr1_3b", start_label, end_label, why)
	record, tables = ctx.gstr1_record(), ctx.gstr3b_row()["tables"]
	parts = _gstr1_parts(ctx, -1)
	lines = [
		line("missing_in_gstr1", "Add: in the books, not in the filed GSTR-1 (GSTR-3B is filed from the books)",
			 _total(parts["missing_in_gstr1"]), parts["missing_in_gstr1"]),
		line("missing_in_books", "Less: in the filed GSTR-1, not in the books", _total(parts["missing_in_books"]),
			 parts["missing_in_books"]),
		line("mismatch", "Add / less: filed in GSTR-1 with other figures than the books (books − filed)",
			 _total(parts["mismatch"]), parts["mismatch"]),
	]  # fmt: skip
	amendments = (record["filed"] or {}).get("amendments") or {}
	if _nonzero(amendments):
		lines.append(line(
			"amendments", "Add: amendments of earlier periods reported in this GSTR-1 (their tax is paid in this GSTR-3B)",
			amendments, [breakup.row("GST Return Log", gstr1.log_name(ctx.gstin, ctx.period), record.get("filing_date"),
									 amendments, "Net liability from amendments, as the filed GSTR-1's summary gives it",
									 keys=HEADS)],
		))  # fmt: skip
	lines += _lines(_report_parts(ctx), REPORT_LINES)
	start = side(start_label, record["filed"], drill=breakup.drill("gstr1.filed", ctx.gstin, ctx.period))
	filed_3b = _plus(tables["3.1a"]["filed"], tables["3.1b"]["filed"])
	end = side(end_label, filed_3b, [_record_row(ctx.gstin, ctx.period, filed_3b, "3.1(a) + 3.1(b) tax as filed")])
	return statement("gstr1_3b", start, lines, end, _truncated(ctx))


# ── 5: reverse-charge tax → paid in cash ────────────────────────────────────

CASH_RCM = "30003"


def rcm_cash_paid(raw) -> dict | None:
	"""Reverse-charge tax paid in cash in a filed GSTR-3B (6.1: GSTN's pdcash rows of transaction type 30003), or None
	when the return's 6.1 does not say it (not there, not readable, or not split by transaction type)."""
	from accounts_intelligence.gst.liability import retsum

	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			return None
	payment = retsum._find(raw, "tx_pmt") if isinstance(raw, dict | list) else None
	if not isinstance(payment, dict | list):
		return None
	try:
		rows = retsum._rows(retsum._find(payment, "pdcash"))
		if any(row.get("trans_typ") is None for row in rows):
			return None
		cash = dict.fromkeys(HEADS, 0.0)
		for row in rows:
			if str(row.get("trans_typ")).strip() == CASH_RCM:
				for key, head in retsum.CASH_TAX.items():
					cash[head] = flt(cash[head] + retsum._num(row.get(key)), 2)
		return cash
	except retsum.Unreadable:
		return None


def _rcm_after_filing(ctx) -> list:
	"""Rows of reverse-charge Purchase Invoices of the period submitted after its GSTR-3B was filed (by their Version
	row of the submit, else their creation): their tax was not in the filed return."""
	from accounts_intelligence.gst import breakup

	filed_on = periods.filing_date(ctx.gstin, ctx.period)
	if not filed_on:
		return []
	start, end = periods.to_date(ctx.months[0]), get_last_day(periods.to_date(ctx.months[-1]))
	names = frappe.db.sql_list(
		"""
		select pi.name from `tabPurchase Invoice` pi
		where pi.company = %(company)s and pi.company_gstin = %(gstin)s and pi.docstatus = 1
			and ifnull(pi.is_reverse_charge, 0) = 1 and ifnull(pi.is_opening, 'No') != 'Yes'
			and pi.posting_date between %(start)s and %(end)s and date(pi.modified) > %(filed_on)s
			and date(coalesce((select min(v.creation) from `tabVersion` v
				where v.ref_doctype = 'Purchase Invoice' and v.docname = pi.name
					and json_contains(json_extract(v.data, '$.changed'), '[["docstatus", 0, 1]]')), pi.creation)) > %(filed_on)s
		""",
		{"company": gst.site_company(), "gstin": ctx.gstin, "start": start, "end": end, "filed_on": filed_on},
	)  # fmt: skip
	return breakup.bill_rows("Purchase Invoice", names, pick=lambda b: b.tax, sign=-1, tag="rcm-late",
							 note=f"Submitted after GSTR-3B {ctx.label} was filed on {filed_on.strftime('%d %b %Y')}")  # fmt: skip


def rcm_cash(ctx) -> dict:
	from accounts_intelligence.gst import breakup

	start_label = "Reverse-charge tax in the books: 3.1(d), India Compliance's GSTR-3B report"
	end_label = "Reverse-charge tax paid in cash (6.1 as filed)"
	basis = ("Cash paid is what the filed GSTR-3B's 6.1 says was paid in cash on reverse charge: the portal's cash ledger "
			 "is not imported, so a payment made outside the return (DRC-03) is not seen here.")  # fmt: skip
	why = _gstr3b_known(ctx, ("3.1d",), ("books",))
	if why:
		return not_known("rcm_cash", start_label, end_label, f"{why} {basis}")
	paid = rcm_cash_paid(ctx.raw())
	if paid is None:
		return not_known("rcm_cash", start_label, end_label,
						 f"The filed GSTR-3B {ctx.label}'s 6.1 does not show the cash paid on reverse charge (not "
						 f"downloaded, typed by hand or not readable). {basis}")  # fmt: skip
	late = _rcm_after_filing(ctx)
	lines = [line("after_filing", "Less: reverse-charge bills submitted after the return was filed (their tax is paid in "
				  "a later return)", _total(late), late)]  # fmt: skip
	start = side(start_label, ctx.gstr3b_row()["tables"]["3.1d"]["books"],
				 drill=breakup.drill("3b.books", ctx.gstin, ctx.period, table="3.1d"))  # fmt: skip
	end = side(end_label, paid, [_record_row(ctx.gstin, ctx.period, paid, "Paid in cash on reverse charge (6.1)")])
	return statement("rcm_cash", start, lines, end, basis)


# ── 6: tax payable → credit used → cash paid ────────────────────────────────


def liability(ctx) -> dict:
	start_label = "Tax payable (6.1 as filed: other than reverse charge and reverse charge)"
	end_label = "Tax paid in cash (6.1 as filed)"
	if not ctx.filed():
		return not_known("liability", start_label, end_label, f"GSTR-3B {ctx.label} is not filed: there is no 6.1 yet.")
	tables = ctx.filed_tables()
	payment = (tables or {}).get("6.1")
	if payment is None:
		why = (f"6.1 of GSTR-3B {ctx.label} cannot be read from the filed return (type it by hand on the GSTR-3B page)."
			   if tables else f"GSTR-3B {ctx.label} is filed but its figures are not downloaded (Portal data).")  # fmt: skip
		return not_known("liability", start_label, end_label, why)
	payable = _plus(payment["liability"]["other"], payment["liability"]["rcm"])
	lines = []
	for credit in HEADS:
		used = _heads(payment["itc"][credit])
		lines.append(line(f"credit_{credit}", f"Less: paid with {HEAD_LABEL[credit]} credit", _heads(used, -1),
						  [_record_row(ctx.gstin, ctx.period, used, f"{HEAD_LABEL[credit]} credit used (6.1)", -1)]))  # fmt: skip
	cash = _heads(payment["cash"]["tax"])
	start = side(start_label, payable, [_record_row(ctx.gstin, ctx.period, payable, "Tax payable (6.1)")])
	end = side(end_label, cash, [_record_row(ctx.gstin, ctx.period, cash, "Tax paid in cash (6.1)")])
	return statement("liability", start, lines, end, "From the filed GSTR-3B's 6.1; interest and late fee are apart (5.1).")


# ── all six ─────────────────────────────────────────────────────────────────

BUILDERS = {"gstr1_books": gstr1_books, "2b_books": two_b_books, "3b_2b": three_b_two_b, "gstr1_3b": gstr1_3b,
			"rcm_cash": rcm_cash, "liability": liability}  # fmt: skip


def _isd(key, ctx) -> dict:
	return not_known(key, "—", "—", f"{ctx.gstin} is an input service distributor: it files GSTR-6, not GSTR-1 / GSTR-3B.")


def build(gstin: str, period: str, keys=KEYS) -> list[dict]:
	"""The statements (with their documents) of the GSTIN's return period (a mid-quarter month means its quarter)."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	with periods.cached():
		ctx = Context(gstin, period)
		if gst.is_isd(gstin):
			return [_isd(key, ctx) for key in keys]
		found = []
		for key in keys:
			try:
				found.append(BUILDERS[key](ctx))
			except frappe.ValidationError as error:  # a side that cannot be read says so; the other statements show
				frappe.clear_last_message()
				found.append(not_known(key, "—", "—", f"Could not be worked out: {error}"))
		for s in found:
			_mark(s, ctx)
		return found


def _mark(s, ctx):
	from accounts_intelligence.gst import breakup

	if s["state"] == NOT_KNOWN:
		return
	for which in ("start", "end"):
		if not s[which]["drill"] and s[which]["_rows"] is not None:
			s[which]["drill"] = breakup.drill(FIGURE, ctx.gstin, ctx.period, statement=s["key"], line=which)
	for x in s["lines"]:
		x["drill"] = breakup.drill(FIGURE, ctx.gstin, ctx.period, statement=s["key"], line=x["key"])


def public(s: dict) -> dict:
	"""A statement as the page reads it: no documents, no working figures."""
	out = dict(s)
	out["start"] = {k: v for k, v in s["start"].items() if not k.startswith("_")}
	out["end"] = {k: v for k, v in s["end"].items() if not k.startswith("_")}
	out["lines"] = [{k: v for k, v in x.items() if not k.startswith("_")} for x in s["lines"]]
	return out


def statements(gstin: str, period: str) -> list[dict]:
	"""api.reconciliations: the six statements of the GSTIN's return period."""
	return [public(s) for s in build(gstin, period)]


def figure(ask) -> dict:
	"""breakup figure "recon.line": the documents behind a statement's start, end or line (statement, line in extra)."""
	key, which = ask.args.get("statement"), ask.args.get("line")
	if key not in BUILDERS:
		frappe.throw(_("{0} is not a reconciliation statement.").format(key))
	[s] = build(ask.gstin, ask.period, (key,))
	if s["state"] == NOT_KNOWN:
		frappe.throw(_("{0}: {1}").format(s["title"], s["why"]))
	if which in ("start", "end"):
		picked, sign = s[which], 1
	else:
		picked = next((x for x in s["lines"] if x["key"] == which), None)
		if picked is None:
			frappe.throw(_("{0} is not a line of {1}.").format(which, s["title"]))
		sign = -1 if picked["sign"] == "-" else 1
	rows = picked["_rows"]
	rows = rows() if callable(rows) else rows
	if rows is None:
		frappe.throw(_("{0}: {1} opens on its own page.").format(s["title"], picked["label"]))
	if sign == -1:
		rows = [_flipped(r) for r in rows]
	return {"total": picked["heads"], "rows": rows, "title": f"{s['title']}: {picked['label']}"}


def _flipped(r: dict) -> dict:
	"""A row of a line that takes away, as the line shows it (its amounts, and the unrounded ones it carries, negated)."""
	out = dict(r, **{k: flt(-flt(r.get(k)), 2) for k in ("taxable", *HEADS)})
	if isinstance(r.get("raw"), dict):
		out["raw"] = {k: -flt(v) for k, v in r["raw"].items()}
	return out
