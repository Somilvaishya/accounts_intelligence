"""GSTR-1 table by table (round 6, comparison U11): the books (India Compliance's GSTR-1 computation of the period) against
the filed return (the GSTR-1 it downloaded), per table of the form, worked out with the period (gstr1.compute) and kept
on its record ("tables"):

	4A  B2B Regular, inter-state / intra-state           4B  B2B Reverse Charge, inter-state / intra-state
	5   B2C (Large)                                      6A  Exports with / without payment of tax
	6B  SEZ supplies with / without payment of tax       6C  Deemed exports
	7   B2C (Others), inter-state / intra-state          8   8A–8D nil-rated, exempt and non-GST: inter / intra-state
	9B  credit / debit notes, registered / unregistered      supplies to registered / unregistered persons
	11  advances received (11A) / adjusted (11B)         14  supplies through e-commerce operators (u/s 52, u/s 9(5))

Inter-state: the place of supply's state code is not the GSTIN's (a document with no place of supply: one with IGST).
Each entry {key, table, label, books, filed, difference, state}: books / filed {taxable, igst, cgst, sgst, cess, count}
(count: documents, a summary row with no document number counting as one), filed None before the return is filed with
its figures, difference filed − books (count too), state ties / differs (an amount at least the tolerance apart: the
filed return keeps B2C (Others) and Table 8 as summary rows, so counts are not compared) / na (no filed figures). Only
the tables either side has a document in are listed. HSN (12) and documents issued (13) are on their own pages. Each
figure drills (breakup "gstr1.table": the documents of that table and side).

Table 14(a) (KEY_14A) also carries "operators": each e-commerce operator's own figures, [{etin, books, filed}] (books /
filed as above; filed None before the return is filed with its figures), from India Compliance's per-operator rows (their
ecommerce_gstin): gst/other/tdstcs.py compares them with each operator's GSTR-8 (T3). A record worked out before it was
split this way has the entry without "operators": worked out again by the daily job (gstr1.due_for_compute).
"""

import copy
import json

import frappe
from frappe import _
from frappe.utils import flt

from accounts_intelligence import gst

KEYS = ("taxable", "igst", "cgst", "sgst", "cess")
FIELDS = {"taxable": "total_taxable_value", "igst": "total_igst_amount", "cgst": "total_cgst_amount",
		  "sgst": "total_sgst_amount", "cess": "total_cess_amount"}  # fmt: skip
INTER, INTRA = "inter", "intra"
NIL = "Nil-Rated, Exempted, Non-GST"
NIL_ROWS = {
	"8A": "Inter-State supplies to registered persons",
	"8B": "Intra-State supplies to registered persons",
	"8C": "Inter-State supplies to unregistered persons",
	"8D": "Intra-State supplies to unregistered persons",
}
# (key, table, label, India Compliance's subcategories, inter / intra-state or None)
TABLES = (
	("4A-inter", "4A", "4A B2B supplies, inter-state", ("B2B Regular",), INTER),
	("4A-intra", "4A", "4A B2B supplies, intra-state", ("B2B Regular",), INTRA),
	("4B-inter", "4B", "4B B2B supplies under reverse charge, inter-state", ("B2B Reverse Charge",), INTER),
	("4B-intra", "4B", "4B B2B supplies under reverse charge, intra-state", ("B2B Reverse Charge",), INTRA),
	("5", "5", "5 B2C (Large) inter-state supplies", ("B2C (Large)",), None),
	("6A-wp", "6A", "6A Exports with payment of tax", ("Export With Payment of Tax",), None),
	("6A-wop", "6A", "6A Exports without payment of tax", ("Export Without Payment of Tax",), None),
	("6B-wp", "6B", "6B Supplies to SEZ with payment of tax", ("SEZ With Payment of Tax",), None),
	("6B-wop", "6B", "6B Supplies to SEZ without payment of tax", ("SEZ Without Payment of Tax",), None),
	("6C", "6C", "6C Deemed exports", ("Deemed Exports",), None),
	("7-inter", "7", "7 B2C (Others), inter-state", ("B2C (Others)",), INTER),
	("7-intra", "7", "7 B2C (Others), intra-state", ("B2C (Others)",), INTRA),
	*((key, "8", f"{key} Nil-rated, exempt and non-GST: {text.lower()}", (NIL,), text) for key, text in NIL_ROWS.items()),
	("9B-r", "9B", "9B Credit / debit notes to registered persons", ("Credit/Debit Notes (Registered)",), None),
	("9B-ur", "9B", "9B Credit / debit notes to unregistered persons", ("Credit/Debit Notes (Unregistered)",), None),
	("11A", "11A", "11A Advances received", ("Advances Received",), None),
	("11B", "11B", "11B Advances adjusted", ("Advances Adjusted",), None),
	("14-52", "14", "14(a) Supplies through e-commerce operators collecting tax (section 52)",
	 ("Liable to collect tax u/s 52(TCS)",), None),
	("14-9-5", "14", "14(b) Supplies through e-commerce operators paying tax (section 9(5))",
	 ("Liable to pay tax u/s 9(5)",), None),
)  # fmt: skip
BY_KEY = {t[0]: t for t in TABLES}
KEY_14A = "14-52"
OPERATOR = "ecommerce_gstin"  # India Compliance's operator GSTIN on a Table 14 row (books and filed)


def normalized(data) -> dict:
	"""{subcategory: [rows]} of India Compliance's GSTR-1 data ({subcategory: {key: row | [rows]}}), on a copy."""
	from india_compliance.gst_india.doctype.gst_return_log.generate_gstr_1 import GenerateGSTR1

	data = json.loads(json.dumps({k: v for k, v in (data or {}).items() if k != "summary"}, default=str))
	return GenerateGSTR1.normalize_data(data)


def _state_code(pos) -> str:
	return str(pos or "").split("-")[0].strip()


def is_inter(gstin: str, doc: dict) -> bool:
	"""The document is an inter-state supply: its place of supply's state is not the GSTIN's (none: it has IGST)."""
	code = _state_code(doc.get("place_of_supply"))
	if code:
		return code != gstin[:2]
	return abs(flt(doc.get(FIELDS["igst"]))) >= 0.005


def documents(gstin: str, rows: dict, key: str) -> list[dict]:
	"""The rows (normalized data) of one table entry."""
	_key, _table, _label, subcategories, split = BY_KEY[key]
	found = []
	for subcategory in subcategories:
		for doc in rows.get(subcategory) or []:
			if not isinstance(doc, dict) or doc.get("upload_status") == "Missing in Books":
				continue
			if split in (INTER, INTRA) and is_inter(gstin, doc) != (split == INTER):
				continue
			if split in NIL_ROWS.values() and doc.get("document_type") != split:
				continue
			found.append(doc)
	return found


def figures(found: list[dict]) -> dict:
	"""{taxable, heads, count} of a table entry's rows."""
	result = {k: flt(sum(flt(d.get(f)) for d in found), 2) for k, f in FIELDS.items()}
	numbers = {d.get("document_number") for d in found if d.get("document_number")}
	result["count"] = len(numbers) + sum(1 for d in found if not d.get("document_number"))
	return result


def compare(gstin: str, books, filed=None) -> list[dict]:
	"""Every table entry either side has a document in (module docstring); filed None: not filed with figures."""
	books_rows = normalized(copy.deepcopy(books))
	filed_rows = normalized(copy.deepcopy(filed)) if filed is not None else None
	tolerance = gst.tolerance()
	out = []
	for key, table, label, _subcategories, _split in TABLES:
		mine = documents(gstin, books_rows, key)
		theirs = documents(gstin, filed_rows, key) if filed_rows is not None else []
		if not mine and not theirs:
			continue
		entry = {"key": key, "table": table, "label": label, "books": figures(mine), "filed": None, "difference": None,
				 "state": "na"}  # fmt: skip
		if filed_rows is not None:
			entry["filed"] = figures(theirs)
			entry["difference"] = {k: flt(entry["filed"][k] - entry["books"][k], 2) for k in (*KEYS, "count")}
			# amounts only: the filed return keeps B2C (Others) and Table 8 as summary rows, the books by invoice
			off = any(abs(entry["difference"][k]) >= tolerance for k in KEYS)
			entry["state"] = "differs" if off else "ties"
		if key == KEY_14A:
			entry["operators"] = operators(mine, theirs if filed_rows is not None else None)
		out.append(entry)
	return out


def operators(mine: list[dict], theirs: list[dict] | None) -> list[dict]:
	"""Table 14(a) per e-commerce operator: [{etin, books, filed}] in GSTIN order (filed None: not filed with figures)."""
	etins = sorted({str(d.get(OPERATOR) or "") for d in [*mine, *(theirs or [])]})
	return [
		{"etin": etin, "books": figures([d for d in mine if str(d.get(OPERATOR) or "") == etin]),
		 "filed": figures([d for d in theirs if str(d.get(OPERATOR) or "") == etin]) if theirs is not None else None}
		for etin in etins
	]  # fmt: skip


def _invoices(rows):
	"""The rows that are Sales Invoices of this site say so (doctype), one query per thousand names."""
	names = list({r["name"] for r in rows if r["name"]})
	found = set()
	for first in range(0, len(names), 1000):
		found |= set(frappe.get_all("Sales Invoice", filters={"name": ["in", names[first : first + 1000]]}, pluck="name"))
	for r in rows:
		if r["name"] in found:
			r["doctype"] = "Sales Invoice"


def figure(ask) -> dict:
	"""breakup figure "gstr1.table": one side (books, filed) of a table entry (table in extra), as stored with the
	period, by its documents now (the books worked out again, the filed return as downloaded); the stored figure against
	them is a difference line when they moved since."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	key, side = ask.args.get("table"), ask.args.get("side") or "books"
	if key not in BY_KEY or side not in ("books", "filed"):
		frappe.throw(_("{0} {1} is not a table of GSTR-1.").format(key, side))
	record = gstr1.load(ask.gstin, ask.period)
	entry = next((e for e in (record or {}).get("tables") or [] if e["key"] == key), None)
	stored = breakup._need((entry or {}).get(side), f"GSTR-1 {ask.period}: {BY_KEY[key][2]} ({side})")
	if side == "books":
		data = gstr1.books_data(ask.gstin, ask.period, gstr1.filing_preference(ask.gstin, ask.period))
	else:
		log = gstr1.log_name(ask.gstin, ask.period)
		data = breakup._need(gstr1.attached_json(log), f"The filed GSTR-1 {ask.period} (India Compliance's download)")
	rows = []
	for doc in documents(ask.gstin, normalized(data), key):
		name = doc.get("document_number") or doc.get("place_of_supply") or ""
		rows.append(breakup.row("", name, doc.get("document_date"), {k: doc.get(f) for k, f in FIELDS.items()},
								BY_KEY[key][2], party=doc.get("customer_name"), party_gstin=doc.get("customer_gstin"),
								document_no=doc.get("document_number")))  # fmt: skip
	_invoices(rows)
	total = {k: stored[k] for k in KEYS}
	lines = []
	moved = breakup.plus(total, breakup.total_of(rows), -1)
	if any(abs(v) > breakup.tolerance_of(len(rows)) + 1e-9 for v in moved.values()):
		lines.append(breakup.line(f"GSTR-1 as worked out on {breakup._moment(record.get('checked_on'))} less its "
								  f"documents now: {breakup.NOT_EXPLAINED} (recompute the period)", moved,
								  kind=breakup.DIFFERENCE))  # fmt: skip
	label = "books" if side == "books" else "as filed"
	return {"total": total, "rows": rows, "reconcile": lines, "title": f"GSTR-1: {BY_KEY[key][2]} — {label}"}
