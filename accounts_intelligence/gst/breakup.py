"""Drill-down (round 4): every figure a GST page shows that sums documents opens the documents behind it, and the
breakup always adds up to the figure shown (owner, 2026-12-12: "in credit ledger, and used column - it should be
clickable to see invoice level breakup, find all such parts in whole gst tool").

A figure is a key of FIGURES (figure()). Its function takes the request (GSTIN, period, head, extra) and returns:
	total       the figure as the page shows it, worked out by the code the page reads it from
	rows        the documents behind it, each with its own amounts (signed: a document that takes away is negative)
	reconcile   the lines from the documents to the figure, each {label, kind, heads}, kind one of:
	            bridge      a known component backed by documents or records: an opening carried, reversal journal
	                        entries, what the filed 6.1 says was paid in cash or with another head's credit, payments
	                        made by day 180
	            rounding    each document's amounts rounded to the paisa, within the tolerance (below)
	            difference  anything that only closes a gap: a filed figure less the books, a stored figure less its
	                        documents now; labelled by what is known, never by a cause not established
breakup() sums the rows, caps the list at CAP (truncated: the sums are still of every row; the CSV lists every row up
to CSV_CAP) and adds the lines for anything left over, per head: the documents' rounding worked out from their unrounded
amounts when the rows carry them (India Compliance's report rows: it sums unrounded values and rounds the table) is
rounding whatever its size; past that, rounding when within min(½ paisa × rows, ROUNDING_CAP), else a difference "Not
traced to a document". So rows_total + reconcile = total on every key of total, and "adds_up"
says whether it does without a difference (no difference line with an amount): the drawer is red when it is false. A
figure of tax alone has no taxable value in its total (the documents still show theirs); a count figure says how many
documents in count. Each row has a key unique in the answer: doctype|name|line kind|n (one document can be two rows:
its Input GL row and its not-claimed row, its Rule 42 and Rule 43 parts, an invoice in 3.1(a) and 3.1(c)).

shown (the figure as the page showed it, which may be older than the answer here: its own cache entry) is checked
after: differing beyond the tolerance, the total becomes the figure shown and a difference line takes the documents
there ("The page showed …; now …: Refresh the page"); a number is a count for a count figure, else the sum of the
amounts (then the line says it in amount, its heads nil); a count that differs is said in count. For a figure that is
the sum of its rows by construction (Claims tiles, verdict amounts, reversal totals, suppliers, Table 4 ready, an
operator's credit) this is the only test there is.

Pages carry the request of each drillable figure as "drill": {field: {figure, gstin, period, head?, extra?}} on the
object holding the field (the mark_* functions, called by the endpoints in api.py); extra is "key=value;key=value".
Titles are words (a table's name, the line's, the rule's field, the supplier), never a key. Nothing here writes.
"""

import csv
import io
import json

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods, tieout

HEADS = bills.HEADS
KEYS = ("taxable", *HEADS)
CAP = 2000  # rows in the drawer
CSV_CAP = 200_000  # rows in the CSV
ROUNDING_CAP = 1.00  # ₹: the most a head's leftover can be and still be called rounding
BOOKS, FILED, REGISTER, PORTAL = "books", "filed", "register", "portal"
BRIDGE, ROUNDED, DIFFERENCE = "bridge", "rounding", "difference"
UNTRACED = "Not traced to a document"
ROUNDING = "Rounding: each document's amounts to the paisa"
NOT_EXPLAINED = "not explained by documents"
HEAD_LABEL = {"igst": "IGST", "cgst": "CGST", "sgst": "SGST", "cess": "Cess"}
ROW_LABEL = {"IMPG": "4(A)(1) import of goods", "IMPS": "4(A)(2) import of services", "ISRC": "4(A)(3) reverse charge",
			 "ISD": "4(A)(4) from ISD", "OTH": "4(A)(5) all other ITC"}  # fmt: skip

FIGURES: dict[str, frappe._dict] = {}


def figure(key, title, source, gstins="return", company=False, period="return", count=False):
	"""Register a figure. gstins: "return" (a GSTIN that files GSTR-1 / GSTR-3B: not an input service distributor),
	"isd" (only an ISD registration), "any"; company: the GSTIN may be empty (every GSTIN of the company); period:
	"return" (MMYYYY, a quarterly filer's quarter end), "month" (MMYYYY as given), "none" (no period), "text" (the
	figure checks it); count: the page shows how many documents (a number shown is compared with the count)."""

	def wrap(fn):
		FIGURES[key] = frappe._dict(key=key, title=title, source=source, gstins=gstins, company=company, period=period,
									count=count, fn=fn)  # fmt: skip
		return fn

	return wrap


def drill(figure_key: str, gstin: str | None, period: str | None, head: str | None = None, **args) -> dict:
	"""The request of one figure, as a page's "drill" carries it."""
	if figure_key not in FIGURES:
		raise KeyError(figure_key)
	entry = {"figure": figure_key, "gstin": gstin or "", "period": period or ""}
	if head:
		entry["head"] = head
	extra = ";".join(f"{k}={v}" for k, v in args.items() if v not in (None, ""))
	if extra:
		entry["extra"] = extra
	return entry


def _args(extra) -> dict:
	found = {}
	for part in (extra or "").split(";"):
		if "=" in part:
			k, v = part.split("=", 1)
			found[k.strip()] = v.strip()
	return found


# ── the request and the answer ──────────────────────────────────────────────


def breakup(figure_key: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
			extra: str | None = None, shown=None, shown_at: str | None = None, cap: int | None = None) -> dict:  # fmt: skip
	"""The documents behind one figure (see the module's docstring for the shape); shown / shown_at: the figure as the
	page showed it and when that was worked out (compare_shown); cap: rows listed (CAP)."""
	return compare_shown(worked_out(figure_key, gstin, period, head, extra, cap=cap), shown, shown_at)


def worked_out(figure_key: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
			   extra: str | None = None, cap: int | None = None) -> dict:  # fmt: skip
	"""The breakup as worked out now (what api.breakup caches): the figure's own lines and what is left over."""
	spec = FIGURES.get(figure_key)
	if not spec:
		frappe.throw(_("{0} is not a figure that opens its documents.").format(figure_key))
	if not gst.enabled():
		frappe.throw(_("GST control is off on this site."))
	gstin = (gstin or "").strip()
	with periods.cached():
		gstins = _gstins(spec, gstin)
		period = _period(spec, gstin, (period or "").strip())
		if head and head not in HEADS:
			frappe.throw(_("{0} is not a tax head.").format(head))
		ask = frappe._dict(gstin=gstin, gstins=gstins, period=period, head=head or None, extra=extra or "",
						   args=_args(extra), memo={})  # fmt: skip
		found = spec.fn(ask)
	return _answer(spec, ask, found, CAP if cap is None else cap)


def _gstins(spec, gstin) -> list[str]:
	own = gst.company_gstins(gst.site_company())
	if gstin:
		if not gst.is_own_gstin(gstin):
			frappe.throw(_("{0} is not a GSTIN of this company.").format(gstin))
		if spec.gstins == "return" and gst.is_isd(gstin):
			frappe.throw(_("{0} is an input service distributor: it files no GSTR-1 / GSTR-3B.").format(gstin))
		if spec.gstins == "isd" and not gst.is_isd(gstin):
			frappe.throw(_("{0} is not an input service distributor registration.").format(gstin))
		return [gstin]
	if not spec.company:
		frappe.throw(_("Pick a GSTIN: this figure is kept per GSTIN."))
	if spec.gstins == "return":
		return [g for g in own if not gst.is_isd(g)]
	if spec.gstins == "isd":
		return [g for g in own if gst.is_isd(g)]
	return own


def _period(spec, gstin, period) -> str:
	if spec.period == "none":
		return ""
	if spec.period == "text":
		return period
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period or "''"))
	if spec.period == "return" and gstin:
		return periods.return_period(gstin, period)
	return period


def _keys(total: dict) -> tuple:
	return tuple(k for k in KEYS if k in total)


def _answer(spec, ask, found, cap: int) -> dict:
	total = {k: flt(v, 2) for k, v in found["total"].items() if k in KEYS}
	keys = _keys(total)
	rows = found.get("rows") or []
	_fill(rows)
	_key_rows(rows)
	exact = _exact_rounding(rows, keys)
	rows_total = dict.fromkeys(KEYS, 0.0)
	for row in rows:
		for k in KEYS:
			rows_total[k] += flt(row.get(k))
	rows_total = {k: flt(v, 2) for k, v in rows_total.items()}
	reconcile = []
	for line in found.get("reconcile") or []:
		if line["kind"] not in (BRIDGE, ROUNDED, DIFFERENCE):
			raise ValueError(line["kind"])
		reconcile.append({"label": line["label"], "kind": line["kind"],
						  "heads": {k: flt(line["heads"].get(k), 2) for k in keys}})  # fmt: skip
	gap = {k: flt(total[k] - rows_total[k] - sum(line["heads"][k] for line in reconcile), 2) for k in keys}
	reconcile += _leftover(gap, len(rows), exact)
	return {
		"title": found.get("title") or spec.title,
		"figure": spec.key,
		"gstin": ask.gstin,
		"period": ask.period,
		"head": ask.head,
		"source": found.get("source") or spec.source,
		"total": total,
		"rows": rows[:cap],
		"count": found.get("count", len(rows)),
		"truncated": len(rows) > cap,
		"rows_total": rows_total,
		"reconcile": reconcile,
		"adds_up": adds_up(reconcile),
	}


def tolerance_of(documents: int) -> float:
	"""The most a head's leftover can be and still be each document's rounding to the paisa: ½ paisa a document, at
	most ROUNDING_CAP."""
	return min(0.005 * documents, ROUNDING_CAP)


def _exact_rounding(rows: list, keys) -> dict:
	"""{key: the documents' unrounded total to the paisa less the sum of their rounded rows}: each document's rounding,
	worked out, for the rows that carry their unrounded amounts (raw: India Compliance's report values, which it sums
	unrounded and rounds as a table); {} when no row does. Takes raw off the rows."""
	raw = [(r, r.pop("raw")) for r in rows if "raw" in r]
	if not raw:
		return {}
	return {k: flt(flt(sum(flt(v.get(k)) for _r, v in raw), 2) - sum(flt(r[k]) for r, _v in raw), 2) for k in keys}


def _leftover(gap: dict, documents: int, exact: dict | None = None) -> list:
	"""What the rows and the figure's lines leave of the total, per head. The documents' rounding worked out from their
	unrounded amounts (exact) is rounding whatever its size; what is left past it is rounding within the tolerance, else
	a difference not traced to a document (that part of a head is one or the other, never split)."""
	tolerance = tolerance_of(documents) + 1e-9
	exact = exact or {}
	small, large = {}, {}
	for k, v in gap.items():
		known = flt(exact.get(k), 2)
		rest = flt(v - known, 2)
		small[k], large[k] = (v, 0.0) if abs(rest) <= tolerance else (known, rest)
	lines = []
	if any(abs(v) >= 0.005 for v in small.values()):
		worked = any(abs(flt(exact.get(k))) >= 0.005 and abs(v) >= 0.005 for k, v in small.items())
		label = f"{ROUNDING}, worked out from their unrounded amounts" if worked else ROUNDING
		lines.append({"label": label, "kind": ROUNDED, "heads": small})
	if any(abs(v) >= 0.005 for v in large.values()):
		lines.append({"label": UNTRACED, "kind": DIFFERENCE, "heads": large})
	return lines


def _nonzero(line: dict) -> bool:
	return (any(abs(flt(v)) >= 0.005 for v in line["heads"].values()) or abs(flt(line.get("amount"))) >= 0.005
			or bool(line.get("count")))  # fmt: skip


def adds_up(reconcile: list) -> bool:
	"""The documents make the figure with no difference left: no difference line with an amount or a count."""
	return not any(line["kind"] == DIFFERENCE and _nonzero(line) for line in reconcile)


def _key_rows(rows: list):
	"""rows[].key: doctype|name|line kind|n, unique in the answer (the line kind a row was made as, "doc" else)."""
	seen = {}
	for r in rows:
		base = f"{r['doctype']}|{r['name']}|{r.pop('line', None) or 'doc'}"
		seen[base] = seen.get(base, 0) + 1
		r["key"] = f"{base}|{seen[base]}"


def compare_shown(result: dict, shown=None, shown_at: str | None = None) -> dict:
	"""The answer against the figure the page showed (module docstring): unchanged when shown is not given or agrees
	within the tolerance; else a copy with a difference line saying what the page showed and what it is now."""
	shown = _shown(shown)
	if shown is None:
		return result
	spec = FIGURES.get(result["figure"]) or frappe._dict()
	result = dict(result, reconcile=list(result["reconcile"]))
	now, when = result["total"], _when(shown_at)
	tolerance = max(tolerance_of(result["count"]), 0.005) + 1e-9
	values, amount, count = {}, None, None
	if isinstance(shown, dict):
		values = {k: flt(shown[k], 2) for k in now if _is_number(shown.get(k))}
		amount = flt(shown["amount"], 2) if _is_number(shown.get("amount")) else None
		count = int(shown["count"]) if _is_number(shown.get("count")) else None
	elif spec.count:
		count = int(shown)
	else:
		amount = flt(shown, 2)
	gap = {k: flt(values[k] - now[k], 2) for k in values}
	if any(abs(v) > tolerance for v in gap.values()):
		keys = [k for k in values if flt(values[k]) or flt(now[k])]
		result["reconcile"].append({
			"label": f"The page showed {_text(values, keys, nil=False)}{when}; now {_text(now, keys, nil=False)}: Refresh "
					 "the page",
			"kind": DIFFERENCE,
			"heads": {k: gap.get(k, 0.0) for k in now},
		})  # fmt: skip
		result["total"] = {k: values.get(k, now[k]) for k in now}
	if amount is not None:
		heads = [k for k in now if k != "taxable"] or list(now)
		figure_now = flt(sum(flt(now[k]) for k in heads), 2)
		if abs(amount - figure_now) > tolerance:
			result["reconcile"].append({
				"label": f"The page showed {gst.money(amount)}{when}; now {gst.money(figure_now)}: Refresh the page",
				"kind": DIFFERENCE, "heads": dict.fromkeys(now, 0.0), "amount": flt(amount - figure_now, 2),
			})  # fmt: skip
	if count is not None and count != result["count"]:
		noun = spec.count if isinstance(spec.count, str) else "documents"
		result["reconcile"].append({
			"label": f"The page showed {_count(count, noun)}{when}; now {_count(result['count'], noun)}: Refresh the page",
			"kind": DIFFERENCE, "heads": dict.fromkeys(now, 0.0), "count": count - result["count"],
		})  # fmt: skip
	result["adds_up"] = adds_up(result["reconcile"])
	return result


def _is_number(value) -> bool:
	return isinstance(value, int | float) and not isinstance(value, bool)


def _shown(shown):
	"""The figure the page showed: {taxable?, igst…, amount?, count?} or a number; None when not given."""
	if shown is None or (isinstance(shown, str) and not shown.strip()):
		return None
	value = shown
	if isinstance(shown, str):
		try:
			value = json.loads(shown)
		except ValueError:
			value = None
	if isinstance(value, dict) or _is_number(value):
		return value
	frappe.throw(_("{0} is not a figure the page showed (heads as JSON, or a number).").format(str(shown)[:60]))


def _when(shown_at) -> str:
	if not shown_at:
		return ""
	from frappe.utils import get_datetime

	text = str(shown_at).strip()
	try:
		text = get_datetime(text).strftime("%d %b %Y %H:%M")
	except Exception:
		text = text[:40]
	return f" (worked out {text})"


def _count(n: int, noun: str) -> str:
	return f"{n} {noun[:-1] if n == 1 and noun.endswith('s') else noun}"


def row(doctype, name, date=None, values=None, note=None, sign=1, party=None, party_gstin=None, document_no=None,
		keys=KEYS, line=None) -> dict:  # fmt: skip
	"""One document of a breakup: its amounts (values: taxable and heads, missing ones zero) times sign. line: what kind
	of row it is when one document can be more than one row (3.1a, gl, not-claimed, rule42…): it goes into the key."""
	values = values or {}
	out = {"doctype": doctype or "", "name": name or "", "date": _date(date),
		   "party": party, "party_gstin": party_gstin, "document_no": document_no, "note": note, "line": line}  # fmt: skip
	for k in KEYS:
		out[k] = flt(sign * flt(values.get(k)), 2) if k in keys else 0.0
	return out


def _date(value) -> str | None:
	"""A document's date as YYYY-MM-DD; a date the portal wrote some other way is kept as written."""
	if not value:
		return None
	try:
		return str(getdate(value))
	except Exception:
		return str(value)


def line(label, values, sign=1, *, kind: str) -> dict:
	"""A reconcile line: kind BRIDGE (backed by documents or records), DIFFERENCE (only closes a gap), ROUNDED."""
	return {"label": label, "kind": kind, "heads": {k: flt(sign * flt((values or {}).get(k)), 2) for k in KEYS}}


def heads_of(values, sign=1) -> dict:
	return {h: flt(sign * flt((values or {}).get(h)), 2) for h in HEADS}


def plus(a, b, sign=1) -> dict:
	keys = set(a or {}) | set(b or {})
	return {k: flt(flt((a or {}).get(k)) + sign * flt((b or {}).get(k)), 2) for k in keys if k in KEYS}


def total_of(rows, keys=KEYS) -> dict:
	return {k: flt(sum(flt(r.get(k)) for r in rows), 2) for k in keys}


def _need(value, what):
	if value is None:
		frappe.throw(_("{0} cannot be read: there is nothing to break up.").format(what))
	return value


# Party, GSTIN and document number of each doctype a breakup lists: (party, party GSTIN, document number).
PARTY_FIELDS = {
	"Purchase Invoice": ("supplier_name", "supplier_gstin", "bill_no"),
	"Sales Invoice": ("customer_name", "billing_address_gstin", None),
	"Bill of Entry": (None, None, "bill_of_entry_no"),
	"ISD Recipient Invoice": ("party", "party_gstin", None),
	"ISD Distribution Invoice": ("party", "party_gstin", None),
	"Payment Entry": ("party_name", "billing_address_gstin", "reference_no"),
	"Journal Entry": ("title", None, "cheque_no"),
	"GST Inward Supply": ("supplier_name", "supplier_gstin", "bill_no"),
	"Stock Entry": (None, None, None),
	"Subcontracting Receipt": ("supplier_name", None, "supplier_delivery_note"),
}


def _fill(rows):
	"""Party, party GSTIN and document number of the rows that do not carry them, one query per doctype."""
	wanted = {}
	for r in rows:
		if r["doctype"] in PARTY_FIELDS and r["name"] and not (r["party"] or r["party_gstin"] or r["document_no"]):
			wanted.setdefault(r["doctype"], set()).add(r["name"])
	found = {}
	for doctype, names in wanted.items():
		columns = set(frappe.get_meta(doctype).get_valid_columns())
		fields = [f for f in PARTY_FIELDS[doctype] if f and f in columns]
		if not fields:
			continue
		for first in range(0, len(names), 1000):
			chunk = list(names)[first : first + 1000]
			for doc in frappe.get_all(doctype, filters={"name": ["in", chunk]}, fields=["name", *fields]):
				found[(doctype, doc.name)] = tuple(doc.get(f) if f else None for f in PARTY_FIELDS[doctype])
	for r in rows:
		got = found.get((r["doctype"], r["name"]))
		if got:
			r["party"], r["party_gstin"] = r["party"] or got[0], r["party_gstin"] or got[1]
			r["document_no"] = r["document_no"] or got[2]


def csv_content(result: dict) -> str:
	"""A breakup as CSV (api.breakup_csv: worked out with cap CSV_CAP): every row, the documents' total, each reconcile
	line with its kind (in the Note column), the total, whether it adds up; a last line when the rows stopped at the
	cap (the totals still cover every document)."""
	from accounts_intelligence.gst.annual.year import _safe

	out = io.StringIO()
	writer = csv.writer(out)
	writer.writerow([_safe(result["title"]), result["gstin"], result["period"], result["source"]])
	writer.writerow(["Doctype", "Name", "Date", "Party", "Party GSTIN", "Document no", "Taxable", "IGST", "CGST", "SGST",
					 "Cess", "Note"])  # fmt: skip
	for r in result["rows"]:
		writer.writerow([_safe(r[k]) if r[k] is not None else "" for k in (
			"doctype", "name", "date", "party", "party_gstin", "document_no", *KEYS, "note")])  # fmt: skip
	writer.writerow(["Documents", "", "", "", "", "", *(result["rows_total"][k] for k in KEYS)])
	for entry in result["reconcile"]:
		writer.writerow([_safe(entry["label"]), "", "", "", "", "", *(entry["heads"].get(k, "") for k in KEYS), entry["kind"]])
	writer.writerow(["Total", "", "", "", "", "", *(result["total"].get(k, "") for k in KEYS)])
	writer.writerow(["Adds up", "yes" if result["adds_up"] else "no: a difference is left"])
	if result["truncated"]:
		writer.writerow([f"Stopped at {_number(len(result['rows']))} of {_number(result['count'])} documents: the totals "
						 "above cover every one"])  # fmt: skip
	return out.getvalue()


def _number(n: int) -> str:
	"""A count with Indian grouping (2,00,000)."""
	return gst.money(n)[1:-3]


# ── documents ───────────────────────────────────────────────────────────────


def _months(gstin, period) -> tuple:
	covered = tieout.months(gstin, period)
	return periods.to_date(covered[0]), getdate(get_last_day(periods.to_date(covered[-1])))


def _taxable(doctype: str, names) -> dict:
	"""{bill: taxable value of its items} (an ISD Recipient Invoice has none)."""
	table = bills.ITEM_TABLE.get(doctype)
	if not table or not names:
		return {}
	return {
		r[0]: flt(r[1], 2)
		for r in frappe.db.sql(
			f"select parent, sum(taxable_value) from `tab{table}` where parenttype = %s and parent in %s group by parent",
			(doctype, list(names)),
		)
	}


def bill_row(doctype, bill, values, taxable=None, note=None, sign=1, tag=None) -> dict:
	return row(
		doctype, bill.name, bill.posting_date, {"taxable": taxable, **values}, note=note, sign=sign,
		party=bill.get("supplier_name") or bill.get("supplier") or bill.get("party_gstin"),
		party_gstin=bill.get("supplier_gstin") or bill.get("party_gstin"),
		document_no=bill.get("bill_no") or bill.get("bill_of_entry_no"), line=tag,
	)  # fmt: skip


def bill_rows(doctype, names, pick=None, note=None, sign=1, tag=None) -> list[dict]:
	"""Rows of bills with their ITC (or pick(bill) -> values), in chunks (tag: their line kind in the key)."""
	out = []
	names = list(dict.fromkeys(names or []))
	for first in range(0, len(names), 500):
		chunk = names[first : first + 500]
		loaded = bills.load(doctype, chunk)
		taxable = _taxable(doctype, chunk)
		for name in chunk:
			bill = loaded.get(name)
			if not bill:
				continue
			values = pick(bill) if pick else bill.itc
			if values is None:
				continue
			text = note(bill) if callable(note) else note
			out.append(bill_row(doctype, bill, values, taxable.get(name), text, sign, tag))
	return out


def register_rows(gstin: str, period: str, part: str) -> list[dict]:
	"""The claim register's documents of Table 4 of the GSTIN's GSTR-3B period (tieout.books, document by document):
	part "4C" (claimed bills, less reversals, plus reclaims), "4A" (claimed bills), "4A:<row>" (one 4(A) row), "4A5"
	(4(A)(5) as filed: all other ITC and reclaims), "4B", "4B:RUL", "4B:OTH" (reversal journal entries), "reclaim"."""
	out = []
	only = part[3:] if part.startswith("4A:") else ("OTH" if part == "4A5" else None)
	if part in ("4C", "4A", "4A5") or part.startswith("4A:"):
		for doctype in gst.DOCTYPES:
			names = frappe.get_all(
				doctype,
				filters={"company_gstin": gstin, "ai_itc_status": gst.STATUS_CLAIMED, "ai_itc_claimed_in": period,
						 "docstatus": 1},
				pluck="name",
			)  # fmt: skip
			out += bill_rows(
				doctype, names, pick=lambda b: b.itc if not only or b.row_3b == only else None,
				note=lambda b: f"Claimed in {period}: {ROW_LABEL.get(b.row_3b, b.row_3b)}", tag="claimed",
			)  # fmt: skip
	reversals = part in ("4C", "4B", "4B:RUL", "4B:OTH")
	reclaims = part in ("4C", "reclaim", "4A5")
	if reversals or reclaims:
		start, end = _months(gstin, period)
		entries = {}
		for entry in frappe.db.sql(
			"""
			select je.name, je.posting_date, je.voucher_type, ifnull(je.ineligibility_reason, '') as reason,
				jea.gst_tax_type as tax_type, sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
			from `tabJournal Entry` je
			join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
			where je.docstatus = 1 and je.company_gstin = %(gstin)s and je.posting_date between %(start)s and %(end)s
				and je.voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal')
				and ifnull(je.is_opening, 'No') = 'No' and ifnull(jea.gst_tax_type, '') != ''
			group by je.name, je.posting_date, je.voucher_type, reason, jea.gst_tax_type
			order by je.posting_date, je.name
			""",
			{"gstin": gstin, "start": start, "end": end},
			as_dict=True,
		):
			head = tieout.JE_HEADS.get(entry.tax_type)
			if not head:
				continue
			reversal = entry.voucher_type == "Reversal Of ITC"
			kind = ("RUL" if entry.reason.startswith("As per rules") else "OTH") if reversal else "reclaim"
			if (reversal and not reversals) or (not reversal and not reclaims):
				continue
			if part in ("4B:RUL", "4B:OTH") and kind != part[3:]:
				continue
			found = entries.setdefault(entry.name, {"entry": entry, "kind": kind, "values": dict.fromkeys(HEADS, 0.0)})
			amount = flt(entry.amount) if reversal else -flt(entry.amount)
			found["values"][head] = flt(found["values"][head] + amount, 2)
		for found in entries.values():
			entry = found["entry"]
			if found["kind"] == "reclaim":
				sign, note = 1, "Reclaim of ITC reversal (4(A)(5) and 4(D)(1))"
			else:
				sign = -1 if part == "4C" else 1
				note = "Reversal 4(B)(1), rules 42 / 43" if found["kind"] == "RUL" else "Reversal 4(B)(2), others"
			out.append(row("Journal Entry", entry.name, entry.posting_date, found["values"], note, sign, line=found["kind"]))
	return out


def _report_filters(gstin, period):
	start, end = _months(gstin, period)
	return frappe._dict(company=gst.site_company(), company_gstin=gstin, from_date=start, to_date=end,
						filter_by="Posting Date")  # fmt: skip


OUTWARD_TABLE = {"osup_det": "3.1a", "osup_zero": "3.1b", "osup_nil_exmp": "3.1c", "isup_rev": "3.1d",
				 "osup_nongst": "3.1e", "eco_reg_sup": "3.1.1"}  # fmt: skip
TAX_FIELD = {"iamt": "igst", "camt": "cgst", "samt": "sgst", "csamt": "cess"}


def ic_rows(ask, gstin: str, period: str) -> dict:
	"""{table: [(row, raw values)]} of India Compliance's GSTR 3B Report of the books, invoice by invoice (its own
	GSTR3BOutwardInvoices / GSTR3BInwardInvoices grouped by invoice, read as its report reads them): 3.1a-e, 3.1.1,
	3.2, 5, 4D:OTH (ITC restricted by place of supply). Raw values are unrounded, as the report sums them."""
	key = ("ic_rows", gstin, period)
	if key in ask.memo:
		return ask.memo[key]
	from india_compliance.gst_india.utils.gstr3b.gstr3b_inward_data import (
		INWARD_ITC_SECTION_MAP,
		INWARD_NIL_EXEMPT_SECTION_MAP,
		ITC_AMOUNT_KEYS,
		GSTR3BInwardInvoices,
	)
	from india_compliance.gst_india.utils.gstr3b.gstr3b_outward_data import (
		GSTR1_FIELD_MAP,
		INTER_STATE_SECTION_MAP,
		OUTWARD_CATEGORY_MAP,
		OUTWARD_INTER_STATE_FIELD,
		OUTWARD_SECTION_TAX_FIELDS,
		OUTWARD_SUB_CATEGORY_MAP,
		GSTR3BOutwardInvoices,
	)

	found = {t: [] for t in ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "5", "4D:OTH")}
	for invoice in GSTR3BOutwardInvoices(_report_filters(gstin, period)).get_data(group_by_invoice=True):
		category, sub = invoice.get("invoice_category"), invoice.get("invoice_sub_category")
		if not category or not sub or category not in OUTWARD_CATEGORY_MAP or sub not in OUTWARD_SUB_CATEGORY_MAP:
			continue
		key_ = OUTWARD_SUB_CATEGORY_MAP[sub]
		values = {"taxable": flt(invoice.taxable_value)}
		for tax in OUTWARD_SECTION_TAX_FIELDS.get(key_, ()):
			values[TAX_FIELD[tax]] = flt(invoice.get(GSTR1_FIELD_MAP[tax]))
		doctype = invoice.get("voucher_type") or "Sales Invoice"
		name = invoice.get("invoice_no")
		party = invoice.get("customer_name")
		party_gstin = invoice.get("billing_address_gstin") or invoice.get("supplier_gstin")
		base = row(doctype, name, invoice.get("posting_date"), None, None, party=party, party_gstin=party_gstin)
		found[OUTWARD_TABLE[key_]].append((base, values))
		if (key_ == "osup_det" and invoice.get(OUTWARD_INTER_STATE_FIELD) and flt(invoice.igst_amount)
				and INTER_STATE_SECTION_MAP.get(invoice.gst_category)):  # fmt: skip
			pos = (invoice.place_of_supply or "").split("-")[0]
			found["3.2"].append((dict(base, note=f"{invoice.gst_category}, place of supply {pos}"),
								 {"taxable": flt(invoice.taxable_value), "igst": flt(invoice.igst_amount)}))  # fmt: skip
	for invoice in GSTR3BInwardInvoices(_report_filters(gstin, period)).get_all_data(group_by_invoice=True):
		base = row(invoice.get("voucher_type"), invoice.get("voucher_no"), invoice.get("posting_date"),
				   party_gstin=invoice.get("supplier_gstin") or None)  # fmt: skip
		if invoice.get("invoice_category") in INWARD_NIL_EXEMPT_SECTION_MAP:
			if INWARD_NIL_EXEMPT_SECTION_MAP.get(invoice.get("invoice_sub_category")):
				kind = "non-GST" if invoice.invoice_sub_category == "Non-GST" else "nil-rated, exempt or composition"
				side = "inter-state" if flt(invoice.get("inter")) else "intra-state"
				found["5"].append((dict(base, note=f"{kind}, {side}"),
								   {"taxable": flt(invoice.get("inter")) + flt(invoice.get("intra"))}))  # fmt: skip
			continue
		section = INWARD_ITC_SECTION_MAP.get(invoice.get("invoice_sub_category"))
		if section and section[:2] == ("itc_inelg", "OTH"):
			values = {TAX_FIELD[k]: flt(invoice.get(f)) for k, f in ITC_AMOUNT_KEYS.items()}
			found["4D:OTH"].append((dict(base, note="ITC restricted due to PoS rules"), values))
	ask.memo[key] = found
	return found


def table_rows(ask, gstin, period, tables, keys=KEYS) -> tuple[list[dict], dict]:
	"""(rows of the tables' documents, their raw total rounded to the paisa, as the report rounds its sums)."""
	found = ic_rows(ask, gstin, period)
	out, raw = [], dict.fromkeys(KEYS, 0.0)
	for table in tables:
		for base, values in found[table]:
			out.append(dict(base, **{k: flt(values.get(k), 2) if k in keys else 0.0 for k in KEYS},
							note=base["note"] or TABLE_NOTE.get(table), line=table,
							raw={k: flt(values.get(k)) for k in keys}))  # fmt: skip
			for k in keys:
				raw[k] += flt(values.get(k))
	return out, {k: flt(v, 2) for k, v in raw.items() if k in keys}


TABLE_NOTE = {"3.1a": "3.1(a) outward taxable", "3.1b": "3.1(b) zero-rated", "3.1c": "3.1(c) nil-rated / exempt",
			  "3.1d": "3.1(d) inward under reverse charge", "3.1e": "3.1(e) non-GST", "3.1.1": "3.1.1(ii) e-commerce 9(5)",
			  "3.2": "3.2 inter-state", "5": "5 exempt / nil / non-GST inward", "4D:OTH": "4(D)(2) PoS-restricted"}  # fmt: skip


def _text(values, keys=HEADS, nil=True) -> str:
	"""The amounts in words: "CGST ₹9.00, SGST ₹9.00"; nil: leave out the ones that are nil ("nil" when all are)."""
	label = {"taxable": "taxable value", **HEAD_LABEL}
	return ", ".join(f"{label[k]} {gst.money(flt(values.get(k)))}" for k in keys if not nil or flt(values.get(k))) or "nil"


def _filed_line(what: str, filed: dict, books: dict, books_name: str = "the books") -> dict:
	"""The filed figure less the books' (or the register's): the portal gives the figure, not the documents behind it,
	so what is left is a difference (present when nil too)."""
	return line(f"{what} as filed less {books_name}: {NOT_EXPLAINED}", plus(filed, books, -1), kind=DIFFERENCE)


# ── credit ledger (gst/liability/ledger.py) ─────────────────────────────────


def _ledger(ask, books: bool = False):
	from accounts_intelligence.gst.liability import ledger

	key = ("ledger", ask.gstin, books)
	if key not in ask.memo:
		start, rows, _setoff, _facts, _books = ledger._rows(ask.gstin, books=books)
		ask.memo[key] = (start, rows)
	start, rows = ask.memo[key]
	found = next((r for r in rows if r["period"] == ask.period), None)
	if not found:
		frappe.throw(_("GSTR-3B {0} of {1} is not filed: it is not in the credit ledger.").format(ask.period, ask.gstin))
	return start, rows, found


def _record_name(gstin, period) -> str:
	return tieout.name_of(gstin, period)


@figure("ledger.itc_in", "Credit ledger: ITC in (4(C) as filed)", FILED)
def ledger_in(ask):
	"""Filed 4(C): the bills the register claims in the return (imports and ISD credit too), less its reversal journal
	entries, plus its reclaims; the filed figure against the register's is a line of its own."""
	_start, _rows, found = _ledger(ask)
	total = _need(found["itc_in"], f"4(C) of GSTR-3B {ask.period}")
	register = tieout.books(ask.gstin, ask.period)["4C"]
	return {
		"total": heads_of(total),
		"rows": register_rows(ask.gstin, ask.period, "4C"),
		"reconcile": [_filed_line("4(C)", total, register, "the claim register's 4(C)")],
	}


def _filed(ask, gstin, period):
	from accounts_intelligence.gst.liability import gstr3b

	key = ("filed", gstin, period)
	if key not in ask.memo:
		data = gstr3b._load([gstin])
		record = data["records"].get((gstin, period))
		ask.memo[key] = (
			gstr3b.filed_tables(data["raws"].get((gstin, period)), gstr3b._json(record.hand_tables) if record else None),
			record,
		)
	return ask.memo[key]


def _application(itc: dict) -> str:
	parts = []
	for credit in HEADS:
		paid = [f"{HEAD_LABEL[h]} {gst.money(itc[credit][h])}" for h in HEADS if flt(itc[credit][h])]
		if paid:
			parts.append(f"{HEAD_LABEL[credit]} credit paid {', '.join(paid)}")
	return "; ".join(parts) or "no credit used"


@figure("ledger.itc_used", "Credit ledger: credit used (6.1 as filed)", FILED)
def ledger_used(ask):
	"""Credit used in 6.1, per credit head. The portal sets credit off against each head's liability, not against
	invoices: the documents are the period's output tax (3.1(a), (b)) and reverse-charge tax (3.1(d)); the lines take
	them to the credit used: the filed liability against the books, reverse-charge tax paid in cash only, the tax paid
	in cash, and credit of one head used for another."""
	_start, _rows, found = _ledger(ask)
	used = _need(found["itc_used"], f"6.1 of GSTR-3B {ask.period}")
	filed, _record = _filed(ask, ask.gstin, ask.period)
	payment = _need((filed or {}).get("6.1"), f"6.1 of GSTR-3B {ask.period}")
	docs, books = table_rows(ask, ask.gstin, ask.period, ("3.1a", "3.1b", "3.1d"), keys=HEADS)
	other, rcm = heads_of(payment["liability"]["other"]), heads_of(payment["liability"]["rcm"])
	itc = payment["itc"]
	by_paid = {h: flt(sum(flt(itc[c][h]) for c in HEADS), 2) for h in HEADS}
	cash = plus(other, by_paid, -1)
	cross = plus(heads_of(used), by_paid, -1)
	lines = [
		line(
			f"Tax payable filed in 6.1 (other than reverse charge: {_text(other)}; reverse charge: {_text(rcm)}) less the "
			f"tax of these documents: {NOT_EXPLAINED}",
			plus(plus(other, rcm), books, -1), kind=DIFFERENCE,
		),
		# what the filed 6.1 itself says: each is a figure of the return
		line("Reverse-charge tax: paid in cash only (CGST Act section 49(4))", rcm, -1, kind=BRIDGE),
		line("Tax other than reverse charge not paid with credit (paid in cash)", cash, -1, kind=BRIDGE),
		line(f"Credit of one head used for another (6.1: {_application(itc)})", cross, kind=BRIDGE),
		line("The portal sets credit off against each head's liability, not against invoices: these documents are the "
			 "tax the credit paid", {}, kind=BRIDGE),
	]  # fmt: skip
	return {"total": heads_of(used), "rows": docs, "reconcile": lines}


@figure("ledger.books_input", "Credit ledger: books input", BOOKS)
def ledger_books_input(ask):
	"""The ITC accounts' balance (GL entries of the GSTIN on India Compliance's Input accounts and the GSTIN's credit
	ledger and unclaimed ITC accounts: ledger.itc_accounts) at the period's end, with the set-off journal entries booked
	after it up to the filing date, less the ITC of bills posted by then and not claimed in a return up to the period:
	the balance carried from before the period is one line, the period's vouchers and those bills are the rows."""
	from accounts_intelligence.gst.liability import ledger

	_start, _rows, found = _ledger(ask, books=True)
	total = heads_of(_need(found["books_input"], f"Books input of {ask.period}"))
	company, gstin, period = gst.site_company(), ask.gstin, ask.period
	inputs, outputs = ledger.itc_accounts(company, gstin), ledger.liability_accounts(company, gstin)
	first, _end = _months(gstin, period)
	end = getdate(get_last_day(periods.to_date(period)))
	filed_on = periods.filing_date(gstin, period)
	until = max(end, filed_on) if filed_on else end
	entries = ledger.setoff_entries(company, gstin, inputs, outputs)
	later = [n for n, (day, credit) in entries.items() if credit and end < day <= until]
	carried = ledger._balance(company, gstin, inputs, add_days(first, -1), 1)
	rows = gl_rows(company, gstin, inputs, first, end, "Input tax, credit ledger and unclaimed ITC accounts (GL)")
	if later:
		rows += gl_rows(company, gstin, inputs, add_days(end, 1), until, "Set-off booked after the period, by its filing",
						vouchers=later, tag="setoff-after")  # fmt: skip
	rows += not_claimed_rows(gstin, period, end)
	return {
		"total": total,
		"rows": rows,
		"reconcile": [line(f"ITC accounts' balance carried from before {first.strftime('%d %b %Y')}", carried,
						   kind=BRIDGE)],  # fmt: skip
	}


def gl_rows(company, gstin, accounts: dict, start, end, note, vouchers=None, sign=1, field="debit - credit",
			tag="gl") -> list:  # fmt: skip
	"""One row per voucher of the GSTIN's GL entries on the accounts ({account: head}) posted in [start, end] (tag: the
	rows' line kind in their key)."""
	if not accounts:
		return []
	conditions = ["company = %(company)s", "company_gstin = %(gstin)s", "account in %(accounts)s", "is_cancelled = 0",
				  "posting_date between %(start)s and %(end)s"]  # fmt: skip
	if vouchers is not None:
		conditions += ["voucher_type = 'Journal Entry'", "voucher_no in %(vouchers)s"]
	found = {}
	for entry in frappe.db.sql(
		f"""select voucher_type, voucher_no, min(posting_date) as posting_date, account, sum({field}) as amount
		from `tabGL Entry` where {' and '.join(conditions)}
		group by voucher_type, voucher_no, account order by posting_date, voucher_no""",
		{"company": company, "gstin": gstin, "accounts": list(accounts), "start": start, "end": end,
		 "vouchers": list(vouchers or []) or [""]},
		as_dict=True,
	):  # fmt: skip
		key = (entry.voucher_type, entry.voucher_no)
		item = found.setdefault(key, {"date": entry.posting_date, "values": dict.fromkeys(HEADS, 0.0)})
		head = accounts[entry.account]
		if head:
			item["values"][head] = flt(item["values"][head] + flt(entry.amount), 2)
		else:
			item["values"]["taxable"] = flt(flt(item["values"].get("taxable")) + flt(entry.amount), 2)
	return [row(doctype, name, v["date"], v["values"], note, sign, line=tag) for (doctype, name), v in found.items()]


def not_claimed_rows(gstin, period, end, sign=-1) -> list:
	"""Bills of the register posted by end whose ITC no return up to period claims (unclaimed, or claimed later), as
	negative rows (sign): the Input account took their ITC when they were posted (ledger.register_bills, by name)."""
	company, key, out = gst.site_company(), periods.key(period), []
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={"company": company, "company_gstin": gstin, "docstatus": 1,
					 "ai_itc_status": ["in", [gst.STATUS_UNCLAIMED, gst.STATUS_CLAIMED]], "posting_date": ["<=", end]},
			pluck="name",
		)  # fmt: skip

		def pick(bill):
			if not bills.has_itc(bill):
				return None
			claimed = bill.ai_itc_claimed_in if bill.ai_itc_status == gst.STATUS_CLAIMED else None
			claimed_key = periods.key(periods.return_period(gstin, claimed)) if periods.is_valid(claimed) else None
			return bill.itc if claimed_key is None or claimed_key > key else None

		out += bill_rows(
			doctype, names, pick,
			note=lambda b: "Posted, not claimed up to this return" + (f" (claimed in {b.ai_itc_claimed_in})" if b.ai_itc_claimed_in else ""),
			sign=sign, tag="not-claimed",
		)  # fmt: skip
	return out


@figure("ledger.closing", "Credit ledger: closing balance", FILED)
def ledger_closing(ask):
	"""The opening entered, plus each filed return's 4(C) in less its 6.1 credit used, up to the period."""
	start, rows, found = _ledger(ask)
	total = _need(found["closing"], f"The closing after GSTR-3B {ask.period}")
	out = []
	for r in rows:
		if periods.key(r["period"]) > periods.key(ask.period):
			break
		moved = plus(heads_of(r["itc_in"]), heads_of(r["itc_used"]), -1)
		out.append(row("Accounts Intelligence GST Period", _record_name(ask.gstin, r["period"]),
					   periods.filing_date(ask.gstin, r["period"]), moved,
					   f"GSTR-3B {r['period']}: 4(C) in {_text(r['itc_in'])}, less 6.1 credit used {_text(r['itc_used'])}"))  # fmt: skip
	return {"total": heads_of(total), "rows": out,
			"reconcile": [line("Opening balance (entered on the Credit ledger page)", start or {}, kind=BRIDGE)]}  # fmt: skip


# ── GST role accounts (gst/liability/roles.py) ──────────────────────────────


def _role_line(ask, want=None):
	"""(statement row, line) of the GSTIN's role statement for the period: the line want, else the one in extra."""
	from accounts_intelligence.gst.liability import roles

	key = ("roles", ask.gstin, ask.period)
	if key not in ask.memo:
		ask.memo[key] = roles.build(ask.gstin, ask.period)
	rows = ask.memo[key]["rows"]
	want = want or ask.args.get("line")
	found = next((line for line in (rows[0]["lines"] if rows else []) if line["key"] == want), None)
	if not found:
		frappe.throw(_("{0} is not a line of the GST role accounts statement.").format(want or "''"))
	return rows[0], found


def _role_heads(line, side) -> dict:
	"""The line's figure on its side as a breakup total: per head, or the amount alone (in the value column) when one of
	its accounts holds every head."""
	if line["by_head"]:
		return heads_of(line[side])
	return {"taxable": flt(line[f"{side}_total"], 2)}


@figure("roles.books", "GST role accounts: books", BOOKS)
def role_books(ask):
	"""The books side of a line of the role statement: the accounts' entries of the period with the journal entries on
	them up to the filing date, the balance carried from before as one line; tax payable: the set-off journal entries'
	credits after the previous return's cut-off. Per head, or the amount alone when an account holds every head."""
	from accounts_intelligence.gst import account_roles
	from accounts_intelligence.gst.liability import roles

	row, found = _role_line(ask)
	total = _role_heads(_need(found if found["books_total"] is not None else None, found["label"]), "books")
	company, gstin = gst.site_company(), ask.gstin
	heads = account_roles.accounts(gstin, found["role"])
	accounts = heads if found["by_head"] else dict.fromkeys(heads)
	end, until = getdate(found["window"]["end"]), getdate(found["window"]["until"])
	title = f"{found['role']} accounts of {gstin}: books"
	if found["key"] == roles.PAYABLE:
		after = getdate(found["window"]["after"])
		vouchers = roles.setoff_vouchers(company, gstin, list(heads), after, until)
		rows = gl_rows(company, gstin, accounts, add_days(after, 1), until, "Set-off credited to tax payable",
					   vouchers=vouchers, field="credit - debit", tag="setoff")  # fmt: skip
		return {"total": total, "rows": rows, "title": title}
	first, _end = _months(gstin, ask.period)
	carried = roles.closing(company, gstin, list(heads), add_days(first, -1))
	carried_heads, carried_total = roles._sum(carried, heads)
	rows = gl_rows(company, gstin, accounts, first, end, "Entry of the period")
	later = roles.window_vouchers(company, gstin, list(heads), end, until)
	if later:
		rows += gl_rows(company, gstin, accounts, add_days(end, 1), until, "Booked after the period, by its filing",
						vouchers=later, tag="after")  # fmt: skip
	carried_values = carried_heads if found["by_head"] else {"taxable": carried_total}
	return {"total": total, "rows": rows, "title": title,
			"reconcile": [line(f"Balance carried from before {first.strftime('%d %b %Y')}", carried_values, kind=BRIDGE)]}  # fmt: skip


@figure("roles.unclaimed", "GST role accounts: unclaimed ITC in the register", REGISTER)
def role_unclaimed(ask):
	"""The register's ITC booked and not claimed at the return: the bills posted by the period's end that no return up to
	it claims (unclaimed, or claimed in a later return)."""
	from accounts_intelligence.gst.liability import roles

	_row, found = _role_line(ask, roles.UNCLAIMED)
	total = heads_of(_need(found["expected"], found["label"]))
	end = getdate(found["window"]["end"])
	return {"total": total, "rows": not_claimed_rows(ask.gstin, ask.period, end, sign=1),
			"title": f"Unclaimed ITC of {ask.gstin} in the register after GSTR-3B {ask.period}"}  # fmt: skip


@figure("roles.payable", "GST role accounts: 6.1 tax paid in cash", FILED)
def role_payable(ask):
	"""6.1 tax paid in cash other than reverse charge, as filed: the portal gives the figure, not documents; the documents
	are the period's output tax (3.1(a), (b)); the lines take them to the cash part: the filed liability against them
	and the credit used."""
	from accounts_intelligence.gst.liability import roles

	found = _role_line(ask, roles.PAYABLE)[1]
	total = heads_of(_need(found["expected"], found["label"]))
	filed, _record = _filed(ask, ask.gstin, ask.period)
	payment = _need((filed or {}).get("6.1"), f"6.1 of GSTR-3B {ask.period}")
	docs, books = table_rows(ask, ask.gstin, ask.period, ("3.1a", "3.1b"), keys=HEADS)
	other = heads_of(payment["liability"]["other"])
	by_credit = {h: flt(sum(flt(payment["itc"][c][h]) for c in HEADS), 2) for h in HEADS}
	lines = [
		line(f"Tax payable filed in 6.1 other than reverse charge ({_text(other)}) less the tax of these documents: "
			 f"{NOT_EXPLAINED}", plus(other, books, -1), kind=DIFFERENCE),
		line(f"Paid with credit (6.1: {_application(payment['itc'])})", by_credit, -1, kind=BRIDGE),
	]  # fmt: skip
	return {"total": total, "rows": docs, "reconcile": lines,
			"title": f"6.1 tax paid in cash of {ask.gstin}, GSTR-3B {ask.period}"}  # fmt: skip


# ── GSTR-3B (gst/liability/gstr3b.py) ───────────────────────────────────────

TAX_ONLY = frozenset({"4C", "5.1", "6.1", "4A1", "4A2", "4A3", "4A4", "4B1", "4D1", "4D2"})
DOC_TABLES = {"3.1a": ("3.1a",), "3.1b": ("3.1b",), "3.1c": ("3.1c",), "3.1d": ("3.1d",), "3.1e": ("3.1e",),
			  "3.1.1": ("3.1.1",), "3.2": ("3.2",), "5": ("5",), "6.1": ("3.1a", "3.1b", "3.1d")}  # fmt: skip


def _books_part(ask, gstin, period):
	"""(the books part of the period as the page reads it, when it was worked out, stored): the stored record when
	fresh, else worked out now (as the period's own row does)."""
	from accounts_intelligence.gst.liability import gstr3b

	key = ("books_part", gstin, period)
	if key not in ask.memo:
		record = frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(gstin, period), ["books", "stale", "checked_on"],
									 as_dict=True)  # fmt: skip
		stored = json.loads(record.books) if record and record.books and not record.stale else None
		if stored and "blocked" in stored:  # one of the current shape (gstr3b._fresh)
			ask.memo[key] = (stored, record.checked_on, True)
		else:
			ask.memo[key] = (gstr3b.books(gstin, period), None, False)
	return ask.memo[key]


def _dues(ask, gstin, period) -> dict:
	from accounts_intelligence.gst import due
	from accounts_intelligence.gst.liability import interest

	key = ("dues", gstin, period)
	if key not in ask.memo:
		if not periods.is_filed(gstin, period):
			frappe.throw(_("GSTR-3B {0} of {1} is not filed.").format(period, gstin))
		filed, _record = _filed(ask, gstin, period)
		due_on, filed_on = due.gstr3b(gstin, period), periods.filing_date(gstin, period)
		interest_v, late_fee_v, books_51 = interest.dues(gstin, period, filed, due_on, filed_on)
		days = max(0, (getdate(filed_on) - getdate(due_on)).days) if filed_on else None
		ask.memo[key] = frappe._dict(filed=filed, due_on=due_on, filed_on=filed_on, days=days, interest=interest_v,
									 late_fee=late_fee_v, books_51=books_51)  # fmt: skip
	return ask.memo[key]


def _table(ask) -> str:
	from accounts_intelligence.gst.liability import gstr3b

	table = ask.args.get("table")
	if table not in gstr3b.TABLES:
		frappe.throw(_("{0} is not a table of GSTR-3B.").format(table))
	return table


def _side(lines, table) -> dict:
	from accounts_intelligence.gst.liability import gstr3b

	total = gstr3b._sum(lines)
	if table in TAX_ONLY:
		total.pop("taxable", None)
	return total


def _table_books(ask, table) -> tuple[dict, list, list]:
	"""(the books side of a table as the page shows it, its documents, the lines bridging them)."""
	from accounts_intelligence.gst.liability import gstr3b

	gstin, period = ask.gstin, ask.period
	if table == "5.1":
		dues = _dues(ask, gstin, period)
		total = _side(_need(gstr3b._lines("5.1", {}, dues.books_51), "Interest and late fee due"), table)
		return total, due_rows(ask, "interest") + due_rows(ask, "late_fee"), []
	tables, checked_on, stored = _books_part(ask, gstin, period)
	total = _side(_need(gstr3b._lines(table, tables), f"Table {table} of the books"), table)
	if table == "4C":
		docs, live = register_rows(gstin, period, "4C"), tieout.books(gstin, period)["4C"]
	elif table in gstr3b.ROW_TABLES:
		docs, live = table4_row_rows(ask, gstin, period, table)
	else:
		docs, live = table_rows(ask, gstin, period, DOC_TABLES[table], _keys(total))
	lines = []
	changed = plus(total, live, -1)
	if any(abs(v) >= 0.005 for v in changed.values()):
		# the stored figure (or the one worked out now) against its documents read now: why they differ is not known
		# here (documents changed without marking the period stale, or the two read them differently)
		worked = f"as worked out on {_moment(checked_on)}" if checked_on else "as worked out now"
		lines.append(line(f"The figure {worked} less its documents now: {NOT_EXPLAINED}", changed, kind=DIFFERENCE))
	return total, docs, lines


def table4_row_rows(ask, gstin, period, table) -> tuple[list, dict]:
	"""(the documents of a row of Table 4 on the books' side, their total now) (gstr3b.row_value, P2-2): a 4(A) row the
	register's bills claimed in it; 4(B)(1) its rule 42 / 43, section 17(5) and rule 38 reversal journal entries and the
	blocked tax of the bills claimed in the return; 4(D)(1) the reclaim journal entries; 4(D)(2) India Compliance's
	bills with ITC restricted by place of supply."""
	from accounts_intelligence.gst.liability import gstr3b

	part, row_3b = gstr3b.ROW_TABLES[table]
	if table == "4D2":
		return table_rows(ask, gstin, period, ("4D:OTH",), HEADS)
	register = tieout.books(gstin, period)
	if part == "4A":
		return register_rows(gstin, period, f"4A:{row_3b}"), register["4A"][row_3b]
	if table == "4D1":
		return register_rows(gstin, period, "reclaim"), register["reclaim"]
	docs = register_rows(gstin, period, "4B:RUL")
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(doctype, filters={"company_gstin": gstin, "ai_itc_status": gst.STATUS_CLAIMED,
												 "ai_itc_claimed_in": period, "docstatus": 1}, pluck="name")  # fmt: skip
		docs += bill_rows(
			doctype, names, note="Tax on items not eligible for ITC (section 17(5)): in 4(A) and reversed in 4(B)(1)",
			pick=lambda b: (lambda v: v if any(abs(x) >= 0.005 for x in v.values()) else None)(
				{h: flt(flt(b.tax[h]) - flt(b.itc[h]), 2) for h in HEADS}), tag="blocked",
		)  # fmt: skip
	return docs, plus(register["4B"]["RUL"], gstr3b.blocked(gstin, period))


def _moment(value) -> str:
	"""A stored time as the drawer says it: 12 Dec 2026 10:15."""
	from frappe.utils import get_datetime

	try:
		return get_datetime(value).strftime("%d %b %Y %H:%M")
	except Exception:
		return str(value)[:16]


def table_title(table: str) -> str:
	"""A GSTR-3B table in words: "3.1(a) Outward taxable supplies"."""
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b.LABELS[table]


def _table_short(table: str) -> str:
	return table_title(table).split(" ")[0]


@figure("3b.books", "GSTR-3B: books", BOOKS)
def gstr3b_books(ask):
	"""A table's books side: India Compliance's GSTR 3B Report invoice by invoice (3.1, 3.1.1, 3.2, 5), the claim
	register (4C), 3.1(a) + (b) and 3.1(d) tax (6.1), interest and late fee due (5.1)."""
	table = _table(ask)
	total, docs, lines = _table_books(ask, table)
	return {"total": total, "rows": docs, "reconcile": lines, "title": f"GSTR-3B: {table_title(table)} — books"}


@figure("3b.filed", "GSTR-3B: filed", FILED)
def gstr3b_filed(ask):
	"""A table's filed side: the portal gives the filed table's figures, not its documents: the books' documents, and
	the filed figure less the books."""
	from accounts_intelligence.gst.liability import gstr3b

	table = _table(ask)
	filed, _record = _filed(ask, ask.gstin, ask.period)
	total = _side(_need(gstr3b._lines(table, filed), f"Table {table} of the filed return"), table)
	try:
		books, docs, lines = _table_books(ask, table)
	except frappe.ValidationError:
		books, docs, lines = dict.fromkeys(total, 0.0), [], []
	lines.append(_filed_line(_table_short(table), total, books))
	return {"total": total, "rows": docs, "reconcile": lines, "title": f"GSTR-3B: {table_title(table)} — as filed"}


def due_rows(ask, kind) -> list:
	"""The interest or late fee due of a filed return as one row of the return: how it is worked out."""
	from accounts_intelligence.gst.liability import interest

	dues = _dues(ask, ask.gstin, ask.period)
	value = dues[kind]
	if not value or value.get("due") is None:
		return []
	if kind == "interest":
		cash = ((dues.filed or {}).get("6.1") or {}).get("cash", {}).get("tax") or {}
		note = (f"Interest: tax paid in cash ({_text(cash)}) × {interest.RATE}% × {dues.days} days ÷ 365 (due "
				f"{dues.due_on}, filed {dues.filed_on})" if dues.days else "Filed on time: no interest")  # fmt: skip
	else:
		band = interest.band(ask.gstin, ask.period)
		note = (f"Late fee: {dues.days} days × ₹{interest.PER_DAY} CGST and ₹{interest.PER_DAY} SGST a day (₹"
				f"{interest.PER_DAY_NIL} under an Act whose tax payable is nil), capped"
				+ (f" for the turnover band {band}" if band else "") if dues.days else "Filed on time: no late fee")  # fmt: skip
	return [row("Accounts Intelligence GST Period", _record_name(ask.gstin, ask.period), dues.filed_on,
				heads_of(value["due"]), note)]  # fmt: skip


@figure("3b.interest_due", "GSTR-3B: interest due", FILED)
def interest_due(ask):
	value = _dues(ask, ask.gstin, ask.period).interest
	total = _need((value or {}).get("due"), "Interest due")
	return {"total": heads_of(total), "rows": due_rows(ask, "interest")}


@figure("3b.late_fee_due", "GSTR-3B: late fee due", FILED)
def late_fee_due(ask):
	value = _dues(ask, ask.gstin, ask.period).late_fee
	total = _need((value or {}).get("due"), "Late fee due")
	return {"total": heads_of(total), "rows": due_rows(ask, "late_fee")}


def settled_by(gstin: str, period: str) -> dict:
	"""{paying return: heads} of the interest of the return of period paid by each return (interest.settlement, with
	who paid what)."""
	from accounts_intelligence.gst.liability import interest

	queue, paid_by = [], {}
	for current, due_, paid in interest._filed_returns(gstin):
		if due_ is not None and any(flt(due_[h]) for h in HEADS):
			queue.append({"period": current, "left": dict(due_)})
		if paid is None:
			continue
		for head in HEADS:
			amount = flt(paid[head], 2)
			for entry in queue:
				if amount <= 0:
					break
				take = flt(min(flt(entry["left"][head]), amount), 2)
				if take <= 0:
					continue
				entry["left"][head] = flt(entry["left"][head] - take, 2)
				amount = flt(amount - take, 2)
				if entry["period"] == period:
					found = paid_by.setdefault(current, dict.fromkeys(HEADS, 0.0))
					found[head] = flt(found[head] + take, 2)
	return paid_by


@figure("3b.interest_paid", "GSTR-3B: interest paid", FILED)
def interest_paid(ask):
	"""Interest paid against the return: what it and the returns filed after it paid in cash (6.1) against it, oldest
	interest first; else what the return itself paid."""
	value = _dues(ask, ask.gstin, ask.period).interest or {}
	if "settled" in value:
		rows = [row("Accounts Intelligence GST Period", _record_name(ask.gstin, p), periods.filing_date(ask.gstin, p),
					amounts, f"Interest paid in cash in GSTR-3B {p} (6.1) set against this return's")
				for p, amounts in settled_by(ask.gstin, ask.period).items()]  # fmt: skip
		return {"total": heads_of(value["settled"]), "rows": rows}
	total = _need(value.get("paid"), "Interest paid")
	return {"total": heads_of(total), "rows": [row(
		"Accounts Intelligence GST Period", _record_name(ask.gstin, ask.period), periods.filing_date(ask.gstin, ask.period),
		total, "Interest paid in cash in this return (6.1)")]}  # fmt: skip


@figure("3b.late_fee_paid", "GSTR-3B: late fee paid", FILED)
def late_fee_paid(ask):
	dues = _dues(ask, ask.gstin, ask.period)
	total = _need((dues.late_fee or {}).get("paid"), "Late fee paid")
	where = "6.1, paid in cash" if (dues.filed or {}).get("6.1") is not None else "5.1"
	return {"total": heads_of(total), "rows": [row(
		"Accounts Intelligence GST Period", _record_name(ask.gstin, ask.period), dues.filed_on, total,
		f"Late fee paid in this return ({where})")]}  # fmt: skip


# ── GSTR-3B to file (gstr3b.prepare) and Table 4 (views.table4) ─────────────

PREPARE_31 = {"a": "3.1a", "b": "3.1b", "c": "3.1c", "d": "3.1d", "e": "3.1e"}
CATEGORY_32 = {"unreg": "Unregistered", "comp": "Registered Composition", "uin": "UIN Holders"}
CATEGORY_TITLE = {"unreg": "unregistered persons", "comp": "composition taxable persons", "uin": "UIN holders"}
ROW_4A_TITLE = {"IMPG": "4(A)(1) Import of goods", "IMPS": "4(A)(2) Import of services",
				"ISRC": "4(A)(3) Inward supplies liable to reverse charge", "ISD": "4(A)(4) Inward supplies from ISD",
				"OTH": "4(A)(5) All other ITC"}  # fmt: skip
ROW_4B_TITLE = {"RUL": "4(B)(1) ITC reversed under rules 38, 42 and 43 and section 17(5)",
				"OTH": "4(B)(2) ITC reversed: others"}  # fmt: skip
PREPARE_TITLE = {
	"3.1.1.ii": "3.1.1(ii) Supplies through e-commerce operators paying tax under section 9(5)",
	"4.C": "4(C) Net ITC available",
	"4.D.RUL": "4(D)(1) ITC reclaimed, reversed earlier",
	"4.D.OTH": "4(D)(2) Ineligible ITC: section 16(4) and place-of-supply rules",
	"5.gst": "5 Exempt, nil-rated and composition inward supplies",
	"5.nongst": "5 Non-GST inward supplies",
	"6.1.liability.other": "6.1 Tax payable other than reverse charge",
	"6.1.liability.rcm": "6.1 Tax payable under reverse charge",
	"6.1.itc_available": "6.1 Credit available to pay tax",
	"6.1.cash.other": "6.1 Tax paid in cash, other than reverse charge",
	"6.1.cash.rcm": "6.1 Tax paid in cash under reverse charge",
	**{f"6.1.itc_use.{h}": f"6.1 Tax paid with {HEAD_LABEL[h]} credit" for h in HEADS},
	**{f"4.A.{r}": t for r, t in ROW_4A_TITLE.items()},
	**{f"4.B.{r}": t for r, t in ROW_4B_TITLE.items()},
}


def prepare_title(path: str) -> str:
	"""A line of the GSTR-3B to file in words (3.1.a: "3.1(a) Outward taxable supplies"; 3.2.unreg.29: "3.2 Supplies to
	unregistered persons — Karnataka")."""
	parts = path.split(".")
	if path.startswith("3.1.") and len(parts) == 3 and parts[2] in PREPARE_31:
		return table_title(PREPARE_31[parts[2]])
	if path.startswith("3.2.") and len(parts) >= 4 and parts[2] in CATEGORY_TITLE:
		return f"3.2 Supplies to {CATEGORY_TITLE[parts[2]]} — {_state(''.join(parts[3:]))}"
	return PREPARE_TITLE.get(path) or _("A line of the GSTR-3B to file")


def _state(pos: str) -> str:
	from india_compliance.gst_india.constants import STATE_NUMBERS

	return next((state for state, number in STATE_NUMBERS.items() if number == pos), pos)


def part_title(part: str) -> str:
	"""A Table 4 part in words (4A:OTH: "4(A)(5) All other ITC")."""
	if part.startswith("4A:"):
		return ROW_4A_TITLE.get(part[3:], part)
	if part.startswith("4B:"):
		return ROW_4B_TITLE.get(part[3:], part)
	return {"reclaim": "Reclaims of ITC reversed earlier (4(A)(5) and 4(D)(1))", "4C": "4(C) Net ITC available"}.get(part, part)


def _prepared(ask) -> dict:
	from accounts_intelligence.gst.liability import gstr3b

	key = ("prepare", ask.gstin, ask.period)
	if key not in ask.memo:
		ask.memo[key] = gstr3b.prepare(ask.gstin, ask.period)
	return ask.memo[key]


def _liability_lines(use: dict, cash: dict, liability: dict, skip=None) -> list:
	"""Lines from the tax payable (other than reverse charge) to one part of it: what each other credit head pays, what
	is paid in cash, and a negative liability that nothing sets off (bridges: the set-off the 6.1 to file shows)."""
	lines = []
	for credit in HEADS:
		if credit != skip:
			lines.append(line(f"Paid with {HEAD_LABEL[credit]} credit", use[credit], -1, kind=BRIDGE))
	if skip is not None:
		lines.append(line("Paid in cash", cash, -1, kind=BRIDGE))
	negative = {h: min(flt(liability.get(h)), 0.0) for h in HEADS}
	if any(negative.values()):
		lines.append(line("Tax payable below nil: nothing is set off against it", negative, -1, kind=BRIDGE))
	return lines


@figure("3b.prepare", "GSTR-3B to file", BOOKS)
def gstr3b_prepare(ask):
	"""One line of the figures to file (path: 3.1.a-e, 3.1.1.ii, 3.2.<unreg|comp|uin>.<pos>, 4.A.<row>, 4.B.<row>, 4.C,
	4.D.RUL, 4.D.OTH, 5.gst, 5.nongst, 6.1.liability.other|rcm, 6.1.itc_available, 6.1.itc_use.<head>,
	6.1.cash.other|rcm)."""
	path = ask.args.get("path") or ""
	d = _prepared(ask)
	gstin, period = ask.gstin, ask.period
	parts = path.split(".")
	title = f"GSTR-3B to file: {prepare_title(path)}"
	if path.startswith("3.1.") and parts[2] in PREPARE_31:
		table = PREPARE_31[parts[2]]
		total = dict(d["3.1"][parts[2]])
		docs, live = table_rows(ask, gstin, period, (table,), _keys(total))
		return {"total": total, "rows": docs, "title": title, "reconcile": _changed(total, live)}
	if path == "3.1.1.ii":
		total = {"taxable": flt(d["3.1.1"]["ii"]["taxable"], 2)}
		docs, live = table_rows(ask, gstin, period, ("3.1.1",), ("taxable",))
		return {"total": total, "rows": docs, "title": title, "reconcile": _changed(total, live)}
	if path.startswith("3.2.") and len(parts) >= 4 and parts[2] in CATEGORY_32:
		pos = ".".join(parts[3:])
		lines = [r for r in d["3.2"][parts[2]] if r["pos"] == pos]
		total = {"taxable": flt(sum(r["taxable"] for r in lines), 2), "igst": flt(sum(r["igst"] for r in lines), 2)}
		found = ic_rows(ask, gstin, period)["3.2"]
		wanted = f"{CATEGORY_32[parts[2]]}, place of supply {pos}"
		docs = [dict(base, **{k: flt(v.get(k), 2) for k in KEYS}) for base, v in found if base["note"] == wanted]
		return {"total": total, "rows": docs, "title": title}
	if path.startswith("4."):
		return _prepare_4(ask, d, parts, title)
	if path in ("5.gst", "5.nongst"):
		kind = parts[1]
		total = {"taxable": flt(d["5"][kind]["inter"] + d["5"][kind]["intra"], 2)}
		found = ic_rows(ask, gstin, period)["5"]
		docs = [dict(base, taxable=flt(v["taxable"], 2)) for base, v in found
				if base["note"].startswith("non-GST") == (kind == "nongst")]  # fmt: skip
		return {"total": total, "rows": docs, "title": title}
	if path.startswith("6.1."):
		return _prepare_61(ask, d, parts, title)
	frappe.throw(_("{0} is not a line of the GSTR-3B to file.").format(path))


def _changed(total, live) -> list:
	"""The figure less its documents read in the same request: a gap is a difference (why is not known here)."""
	changed = plus(total, live, -1)
	if any(abs(v) >= 0.005 for v in changed.values()):
		return [line(f"The figure less its documents: {NOT_EXPLAINED}", changed, kind=DIFFERENCE)]
	return []


def _prepare_4(ask, d, parts, title):
	gstin, period = ask.gstin, ask.period
	section = parts[1] if len(parts) > 1 else ""
	kind = parts[2] if len(parts) > 2 else ""
	if section == "A" and kind in tieout.ROWS_4A:
		total, part = d["4"]["A"][kind], "4A5" if kind == "OTH" else f"4A:{kind}"
	elif section == "B" and kind in tieout.ROWS_4B:
		total, part = d["4"]["B"][kind], f"4B:{kind}"
	elif section == "C":
		total, part = d["4"]["C"], "4C"
	elif section == "D" and kind == "RUL":
		total, part = d["4"]["D"]["RUL"], "reclaim"
	elif section == "D" and kind == "OTH":
		total = d["4"]["D"]["OTH"]
		docs, live = table_rows(ask, gstin, period, ("4D:OTH",), HEADS)
		return {"total": heads_of(total), "rows": docs, "title": title, "reconcile": _changed(heads_of(total), live)}
	else:
		frappe.throw(_("{0} is not a line of Table 4.").format(".".join(parts)))
	return {"total": heads_of(total), "rows": register_rows(gstin, period, part), "title": title, "source": REGISTER}


def _prepare_61(ask, d, parts, title):
	from accounts_intelligence.gst.liability import gstr3b

	gstin, period = ask.gstin, ask.period
	s61 = d["6.1"]
	other_docs, other_live = table_rows(ask, gstin, period, ("3.1a", "3.1b"), HEADS)
	rcm_docs, rcm_live = table_rows(ask, gstin, period, ("3.1d",), HEADS)
	liability = s61["liability"]
	path = ".".join(parts[2:])
	if path in ("liability.other", "cash.rcm", "liability.rcm"):
		other = path == "liability.other"
		total = heads_of(liability["other"] if other else liability["rcm"])
		docs, live = (other_docs, other_live) if other else (rcm_docs, rcm_live)
		lines = _changed(total, live)
		if path == "cash.rcm":
			total = heads_of(s61["cash"]["rcm"])
			lines.append(line("Reverse-charge tax is paid in cash only (CGST Act section 49(4))", {}, kind=BRIDGE))
		return {"total": total, "rows": docs, "title": title, "reconcile": lines}
	if path == "itc_available":
		total = heads_of(s61["itc_available"])
		closing, why = gstr3b._last_closing(gstin, period)
		lines = [line("Credit ledger's balance before this return (Credit ledger page)", closing, kind=BRIDGE)] if closing else [
			line(f"Credit available is this return's 4(C) only: {why}", {}, kind=BRIDGE)]
		return {"total": total, "rows": register_rows(gstin, period, "4C"), "title": title, "reconcile": lines,
				"source": REGISTER}  # fmt: skip
	use, cash_other = s61["itc_use"], heads_of(s61["cash"]["other"])
	lines = _changed(heads_of(liability["other"]), other_live)
	if path == "cash.other":
		return {"total": cash_other, "rows": other_docs, "title": title,
				"reconcile": lines + _liability_lines(use, cash_other, liability["other"])}  # fmt: skip
	if len(parts) == 4 and parts[2] == "itc_use" and parts[3] in HEADS:
		credit = parts[3]
		lines += _liability_lines(use, cash_other, liability["other"], skip=credit)
		lines.append(line(f"{HEAD_LABEL[credit]} credit is set off against each head's tax, not against invoices", {},
						  kind=BRIDGE))  # fmt: skip
		return {"total": heads_of(use[credit]), "rows": other_docs, "title": title, "reconcile": lines}
	frappe.throw(_("{0} is not a line of 6.1.").format(".".join(parts)))


@figure("table4.books", "Table 4 from the claim register", REGISTER)
def table4_books(ask):
	"""A line of Table 4 from the register (views.table4 books): part 4A:<row>, 4B:<row>, reclaim, 4C."""
	part = ask.args.get("part") or ""
	books = tieout.books(ask.gstin, ask.period)
	if part.startswith("4A:") and part[3:] in tieout.ROWS_4A:
		total = books["4A"][part[3:]]
	elif part.startswith("4B:") and part[3:] in tieout.ROWS_4B:
		total = books["4B"][part[3:]]
	elif part in ("reclaim", "4C"):
		total = books[part]
	else:
		frappe.throw(_("{0} is not a line of Table 4.").format(part))
	return {"total": heads_of(total), "rows": register_rows(ask.gstin, ask.period, part),
			"title": f"Table 4: {part_title(part)} — claim register"}  # fmt: skip


@figure("table4.ready", "Table 4: bills ready to claim", REGISTER)
def table4_ready(ask):
	"""What claiming every ready bill would add to a 4(A) row (views.table4 ready)."""
	from accounts_intelligence.gst import views

	kind = ask.args.get("row") or ""
	if kind not in tieout.ROWS_4A:
		frappe.throw(_("{0} is not a row of 4(A).").format(kind))
	rows = []
	for doctype, names in views.ready_names(ask.gstin, ask.period).items():
		rows += bill_rows(doctype, names, pick=lambda b: b.itc if b.row_3b == kind else None,
						  note=f"Ready to claim in {ask.period}")  # fmt: skip
	return {"total": total_of(rows, HEADS), "rows": rows, "title": f"Table 4: {ROW_4A_TITLE[kind]} — bills ready to claim"}


@figure("table4.filed", "Table 4 as filed", FILED)
def table4_filed(ask):
	"""A line of the filed Table 4 (the GST Period record): the portal gives no document list; the register's documents
	of the same line, and the filed figure less the register's."""
	part = ask.args.get("part") or ""
	filed = json.loads(frappe.db.get_value(tieout.DOCTYPE, tieout.name_of(ask.gstin, ask.period), "filed") or "null")
	filed = _need(filed, f"The filed Table 4 of {ask.period}")
	books = tieout.books(ask.gstin, ask.period)
	if part.startswith("4A:") and part[3:] in tieout.ROWS_4A:
		total, mine = filed["4A"][part[3:]], books["4A"][part[3:]]
	elif part.startswith("4B:") and part[3:] in tieout.ROWS_4B:
		total, mine = filed["4B"][part[3:]], books["4B"][part[3:]]
	elif part == "4C":
		total, mine = filed["4C"], books["4C"]
	else:
		frappe.throw(_("{0} is not a line of Table 4.").format(part))
	return {"total": heads_of(total), "rows": register_rows(ask.gstin, ask.period, part),
			"title": f"Table 4: {part_title(part)} — as filed",
			"reconcile": [_filed_line(part_title(part).split(" ")[0], heads_of(total), heads_of(mine), "the claim register")]}  # fmt: skip


# ── Home and Compare (gst/home.py, gst/compare.py) ──────────────────────────


@figure("home.compare", "Home: books, GST portal and IMS", BOOKS, gstins="return", company=True)
def home_compare(ask):
	"""A figure of Home's compare rows (row, side in extra): home.figure."""
	from accounts_intelligence.gst import home

	return home.figure(ask)


@figure("compare.documents", "Compare: documents", BOOKS, gstins="return", company=True)
def compare_documents(ask):
	"""One side of the Compare grid's rows the filters keep (kind, side, supplier, status, head, min_gap, preset in
	extra): compare.figure."""
	from accounts_intelligence.gst import compare

	return compare.figure(ask)


# ── classification and branch transfers (gst/classify.py) ───────────────────


@figure("compare.type", "Compare: by type", BOOKS, gstins="return", company=True)
def compare_type(ask):
	"""One type of Compare's "By type" (kind, type, side, supplier in extra): classify.figure."""
	from accounts_intelligence.gst import classify

	return classify.figure(ask)


@figure("branch.sent", "Branch transfers: sent", BOOKS, gstins="any", period="month")
def branch_sent(ask):
	"""The sender's sales invoices to the receiver (receiver in extra) of the month."""
	from accounts_intelligence.gst import classify

	return classify.branch_figure(ask, "sent")


@figure("branch.booked", "Branch transfers: booked", BOOKS, gstins="any", period="month")
def branch_booked(ask):
	"""The receiver's purchase invoices from the sender (receiver in extra) of the month."""
	from accounts_intelligence.gst import classify

	return classify.branch_figure(ask, "booked")


@figure("branch.difference", "Branch transfers: difference", BOOKS, gstins="any", period="month")
def branch_difference(ask):
	"""Sent less booked of the month, by the documents that make it."""
	from accounts_intelligence.gst import classify

	return classify.branch_figure(ask, "difference")


@figure("branch.line", "Branch transfers: a line of the difference", BOOKS, gstins="any", period="month")
def branch_line(ask):
	"""One line of the difference (line in extra)."""
	from accounts_intelligence.gst import classify

	return classify.branch_figure(ask, "line")


@figure("recon.line", "Reconciliation statement", BOOKS)
def recon_line(ask):
	"""A reconciliation statement's start, end or line (statement, line in extra): recon.figure."""
	from accounts_intelligence.gst import recon

	return recon.figure(ask)


@figure("itc_bridge.line", "ITC by posting month and by claim", REGISTER)
def itc_bridge_line(ask):
	"""A line of the ITC bridge (line in extra; "by_posting" for its start): bridge.figure."""
	from accounts_intelligence.gst import bridge

	return bridge.figure(ask)


# ── drill entries on the pages' responses ───────────────────────────────────


def mark_ledger(result: dict, gstin: str) -> dict:
	"""api.credit_ledger: each row's in, used, books input and closing."""
	figures = (("itc_in", "ledger.itc_in"), ("itc_used", "ledger.itc_used"), ("books_input", "ledger.books_input"),
			   ("closing", "ledger.closing"))  # fmt: skip
	for r in result.get("rows") or []:
		r["drill"] = {field: drill(key, gstin, r["period"]) for field, key in figures if r.get(field) is not None}
	return result


def mark_gstr3b(rows: list) -> list:
	"""api.gstr3b_periods: each table's books and filed side; interest and late fee due and paid."""
	for r in rows:
		gstin, period = r["gstin"], r["period"]
		for table, value in (r.get("tables") or {}).items():
			value["drill"] = {side: drill(f"3b.{side}", gstin, period, table=table)
							  for side in ("books", "filed") if value.get(side) is not None}  # fmt: skip
		for kind in ("interest", "late_fee"):
			value = r.get(kind)
			if not value:
				continue
			found = {}
			if value.get("due") is not None:
				found["due"] = drill(f"3b.{kind}_due", gstin, period)
			if value.get("settled") is not None or value.get("paid") is not None:
				found["paid"] = drill(f"3b.{kind}_paid", gstin, period)
			value["drill"] = found
	return rows


def prepare_paths(d: dict) -> list[str]:
	paths = [f"3.1.{x}" for x in PREPARE_31] + ["3.1.1.ii"]
	for category in CATEGORY_32:
		paths += [f"3.2.{category}.{r['pos']}" for r in (d.get("3.2") or {}).get(category) or []]
	paths += [f"4.A.{r}" for r in tieout.ROWS_4A] + [f"4.B.{r}" for r in tieout.ROWS_4B]
	paths += ["4.C", "4.D.RUL", "4.D.OTH", "5.gst", "5.nongst", "6.1.liability.other", "6.1.liability.rcm",
			  "6.1.itc_available", *(f"6.1.itc_use.{h}" for h in HEADS), "6.1.cash.other", "6.1.cash.rcm"]  # fmt: skip
	return list(dict.fromkeys(paths))


def mark_prepare(result: dict) -> dict:
	"""api.gstr3b_prepare: "drill" keyed by the line's path in the response (3.1.a, 4.A.OTH, 6.1.itc_use.igst...); each
	table of GSTN's auto-populated GSTR-3B (gstn) its books and GSTN side."""
	gstin, period = result["gstin"], result["period"]
	result["drill"] = {path: drill("3b.prepare", gstin, period, path=path) for path in prepare_paths(result)}
	for table, value in ((result.get("gstn") or {}).get("tables") or {}).items():
		value["drill"] = {side: drill("3b.autoliab", gstin, period, table=table, side=side)
						  for side in ("books", "gstn") if value.get(side) is not None}  # fmt: skip
	return result


@figure("gstr2b.summary", "GSTR-2B documents against GSTR-2B's summary", PORTAL, period="month")
def gstr2b_summary_bucket(ask):
	"""A bucket of GSTR-2B's summary of the month (gstr2b_summary.py, P2-4): side documents, the GSTR-2B documents India
	Compliance saved in it; side summary, GSTN's figure — the same documents and the summary less them."""
	from accounts_intelligence.gst import gstr2b_summary

	bucket, side = ask.args.get("bucket"), ask.args.get("side") or "documents"
	if bucket not in gstr2b_summary.BUCKET_LABEL or side not in ("documents", "summary"):
		frappe.throw(_("{0} is not a part of GSTR-2B's summary.").format(bucket))
	buckets = gstr2b_summary.line(ask.gstin, ask.period)["buckets"]
	found = next((b for b in buckets if b["key"] == bucket), None)
	if found is None:
		frappe.throw(_("GSTR-2B {0} of {1}: its summary is not kept.").format(ask.period, ask.gstin))
	docs = gstr2b_summary.figure_rows(ask.gstin, ask.period, bucket)
	title = f"GSTR-2B {_month(ask.period)}: {gstr2b_summary.BUCKET_LABEL[bucket]} — {side}"
	if side == "documents":
		return {"total": found["documents"], "rows": docs, "title": title}
	return {"total": found["summary"], "rows": docs, "title": title,
			"reconcile": [line(f"GSTR-2B's summary less its documents downloaded: {NOT_EXPLAINED}",
							   plus(found["summary"], found["documents"], -1), kind=DIFFERENCE)]}  # fmt: skip


@figure("3b.autoliab", "GSTR-3B to file against GSTN's auto-populated GSTR-3B", PORTAL)
def gstr3b_autoliab(ask):
	"""A table of GSTN's auto-populated GSTR-3B against the books' to file (liability/autoliab.py, P1-6): side books, the
	books' documents (India Compliance's report invoice by invoice; the register's bills of a 4(A) row); side gstn, GSTN's
	figure — the portal gives figures, not documents: the books' documents and GSTN's figure less the books."""
	from accounts_intelligence.gst.liability import autoliab

	table, side = ask.args.get("table"), ask.args.get("side") or "gstn"
	if table not in autoliab.TABLES or side not in ("books", "gstn"):
		frappe.throw(_("{0} is not a table of GSTN's auto-populated GSTR-3B.").format(table))
	tables, _checked_on, _stored = _books_part(ask, ask.gstin, ask.period)
	result = autoliab.comparison(ask.gstin, ask.period, tables)
	if result is None:
		frappe.throw(_("GSTN's auto-populated GSTR-3B {0} of {1} is not fetched.").format(ask.period, ask.gstin))
	value = result["tables"][table]
	books = _need(value["books"], f"{autoliab.label(table)} of the books")
	if table in autoliab.ITC:
		docs = register_rows(ask.gstin, ask.period, f"4A:{autoliab.ROW_4A[table]}")
	else:
		docs, _raw = table_rows(ask, ask.gstin, ask.period, DOC_TABLES[table], _keys(books))
	title = f"GSTR-3B to file: {autoliab.label(table)} — " + ("books" if side == "books" else "GSTN's auto-populated")
	if side == "books":
		return {"total": books, "rows": docs, "title": title}
	gstn = _need(value["gstn"], f"{autoliab.label(table)} of GSTN's auto-populated GSTR-3B")
	return {"total": gstn, "rows": docs, "title": title,
			"reconcile": [line(f"GSTN's auto-populated figure less the books: {NOT_EXPLAINED}", plus(gstn, books, -1),
							   kind=DIFFERENCE)]}  # fmt: skip


def mark_table4(result: dict) -> dict:
	"""api.table4: "drill" keyed by books.<4A|4B>.<row>, books.reclaim, books.4C, ready.<row> and, when filed figures are
	here, filed.<4A|4B>.<row>, filed.4C."""
	gstin, period = result["gstin"], result["period"]
	found = {}
	for section, rows in (("4A", tieout.ROWS_4A), ("4B", tieout.ROWS_4B)):
		for r in rows:
			found[f"books.{section}.{r}"] = drill("table4.books", gstin, period, part=f"{section}:{r}")
	found["books.reclaim"] = drill("table4.books", gstin, period, part="reclaim")
	found["books.4C"] = drill("table4.books", gstin, period, part="4C")
	for r in tieout.ROWS_4A:
		found[f"ready.{r}"] = drill("table4.ready", gstin, period, row=r)
	if (result.get("record") or {}).get("filed"):
		for section, rows in (("4A", tieout.ROWS_4A), ("4B", tieout.ROWS_4B)):
			for r in rows:
				found[f"filed.{section}.{r}"] = drill("table4.filed", gstin, period, part=f"{section}:{r}")
		found["filed.4C"] = drill("table4.filed", gstin, period, part="4C")
	result["drill"] = found
	return result


# ── Claims and Overview tiles (views.overview), the verdict (verdict.py) ────

TILES = {"claimed": "Claimed", "ready": "Unclaimed", "missed": "Unclaimed", "unclaimed": "Unclaimed",
		 "not_claimable": "Not claimable", "portal_only": "Portal only"}  # fmt: skip
TILE_LABEL = {"claimed": "Claimed", "ready": "Ready to claim", "missed": "Missed in a filed return",
			  "unclaimed": "Unclaimed (stuck)", "not_claimable": "Not claimable", "portal_only": "Portal only"}  # fmt: skip


def _tile_rows(tile: str, rows: list) -> list:
	if tile == "ready":
		return [r for r in rows if r["ready_kind"] == "open"]
	if tile == "missed":
		return [r for r in rows if r["ready_kind"] == "filed"]
	if tile == "unclaimed":
		return [r for r in rows if not r["ready_for"]]
	return rows


def claim_row(r: dict, note=None) -> dict:
	"""A row of the Claims tabs (views._bill_row) as a breakup row."""
	return row(r["doctype"], r["name"], r.get("posting_date") or r.get("bill_date"), r, note or r.get("why"),
			   party=r.get("supplier_name"), party_gstin=r.get("supplier_gstin"), document_no=r.get("bill_no"),
			   keys=KEYS)  # fmt: skip — the bill's taxable value too (owner 2026-12-13)


@figure("claims.tile", "Claims", REGISTER, gstins="any", company=True, period="none")
def claims_tile(ask):
	"""A tile of the Overview (and the Claims tab counts): the bills of the tab in the range, as the Overview reads
	them (cache.claims_of), from and to in extra."""
	from accounts_intelligence.gst import cache

	tile = ask.args.get("tile")
	if tile not in TILES:
		frappe.throw(_("{0} is not a Claims tile.").format(tile))
	found = cache.claims_of(TILES[tile], ask.gstins, ask.args.get("from") or None, ask.args.get("to") or None)
	rows = [r for g in ask.gstins for r in _tile_rows(tile, found[g]["rows"])]
	cls = ask.args.get("cls")  # a "Totals by class" line of the Claims tab: the bills of that class only
	if cls:
		rows = [r for r in rows if (r.get("cls") or "—") == cls]
	out = [claim_row(r, f"Ready for {r['ready_for']}" if tile in ("ready", "missed") else None) for r in rows]
	span = " to ".join(_month(p) for p in (ask.args.get("from"), ask.args.get("to")) if p)
	title = f"Claims: {TILE_LABEL[tile]}" + (f" · {cls}" if cls else "") + (f", {span}" if span else "")
	return {"total": total_of(out, HEADS), "rows": out, "title": title}


def _month(period: str) -> str:
	"""A period in words (102026: Oct 2026); anything else as given."""
	return periods.to_date(period).strftime("%b %Y") if periods.is_valid(period) else str(period)


VERDICT_KINDS = ("r15", "before_start", "reversals")
VERDICT_TITLE = {"r15": "ITC lost or expiring under section 16(4)",
				 "before_start": "Unclaimed bills from before the start period (section 16(4))",
				 "reversals": "Reversals to book"}  # fmt: skip


def verdict_items(gstins, kind) -> list:
	from accounts_intelligence.gst import cache

	found = [i for items in cache.issues_of(gstins).values() for i in items] if gstins else []
	if kind == "reversals":
		return [i for i in found if i["area"] == "reversal" and i.get("reversal_due")]
	r15 = [i for i in found if i["code"] == "R15" and not i["explained"]]
	return [i for i in r15 if bool(i.get("before_start")) == (kind == "before_start")]


def issue_row(item: dict) -> dict:
	return row(item.get("reference_doctype"), item.get("reference_name"), item.get("posting_date"),
			   heads_of(item.get("amounts")), f"{item['code']} ({item['severity']}): {item['message']}",
			   document_no=item.get("document"))  # fmt: skip


@figure("verdict.amount", "Is GST in order", REGISTER, gstins="any", company=True, period="none")
def verdict_amount(ask):
	"""The amount of a verdict line: the issues behind it (R15 bills lost or expiring, R15 bills before the start period,
	reversals to book), each with its document and amounts."""
	kind = ask.args.get("kind")
	if kind not in VERDICT_KINDS:
		frappe.throw(_("{0} is not a verdict line with an amount.").format(kind))
	out = [issue_row(i) for i in verdict_items(ask.gstins, kind)]
	return {"total": total_of(out, HEADS), "rows": out, "title": f"Is GST in order: {VERDICT_TITLE[kind]}"}


# ── Reversals (gst/reversal/) ───────────────────────────────────────────────


def _reversal_ref(r: dict) -> str:
	if r.get("annual"):  # round 6: a Rule 42(2) true-up row, one per year and state (due / reclaim due)
		return f"{r['fy']} {r['state']}"
	return r["reference_name"] or r["register"] or r["period_due"] or ""


@figure("reversal.row", "Reversal", BOOKS, gstins="any", period="none")
def reversal_row(ask):
	"""One row of the Reversals page: a Rule 37 / 37A bill (its ITC, less the part not reversed), a Rules 42 / 43 period
	(required less booked) or register row (its journal entry), a period's 17(5) credit (the bills)."""
	from accounts_intelligence.gst.reversal import RULE_17_5, RULE_37, RULE_37A, view

	rule, ref = ask.args.get("rule"), ask.args.get("ref")
	found = next((r for r in view.reversals(ask.gstin, rule, "all")["rows"] if _reversal_ref(r) == ref and r["rule"] == rule),
				 None)  # fmt: skip
	if not found:
		frappe.throw(_("{0} {1} is not on the Reversals page.").format(rule, ref))
	total = heads_of(found)
	if found["reference_name"]:
		title = f"{rule} reversal: bill {found['bill_no'] or ref}" + (
			f" of {found['supplier_name']}" if found.get("supplier_name") else "")
	else:
		title = f"{rule} reversal for {_month(found['period_due'])}"
	if rule in (RULE_37, RULE_37A):
		[bill] = bill_rows("Purchase Invoice", [ref], note=f"ITC claimed in {found.get('period') or ''}".strip())
		rows, lines = [bill], []
		gap = plus(total, heads_of(bill), -1)
		if found["register"] and found["register_status"] != "Draft":
			if any(abs(v) >= 0.005 for v in gap.values()):
				booked = f"journal entry {found['journal_entry']}" if found["journal_entry"] else f"register row {found['register']}"
				lines.append(line(f"Reversal booked ({booked}) less the bill's ITC", gap, kind=BRIDGE))
		elif rule == RULE_37:
			paid_rows, lines = _paid_by_day_180(ref, bill, found, gap)
			rows += paid_rows
		elif any(abs(v) >= 0.005 for v in gap.values()):
			lines.append(line(f"ITC to reverse less the bill's ITC: {NOT_EXPLAINED}", gap, kind=DIFFERENCE))
		return {"total": total, "rows": rows, "reconcile": lines, "title": title}
	if rule == RULE_17_5:
		rows = section_17_5_rows(ask.gstin, found["period_due"])
		return {"total": total, "rows": rows, "title": title}
	if found.get("annual"):
		return {**true_up_rows(ask, found), "title": f"Rule 42(2) true-up of {found['fy']}"}
	if found["register"]:
		doctype, name = ("Journal Entry", found["journal_entry"]) if found["journal_entry"] else (
			"Accounts Intelligence GST Reversal", found["register"])
		return {"total": total, "rows": [row(doctype, name, None, total, f"{rule} booked for {found['period_due']} "
											 f"({found['register_status']})")], "title": title}  # fmt: skip
	result = rule42_month(ask, found["period_due"], "difference")
	negative = {h: min(result["total"][h], 0.0) for h in HEADS}
	result["reconcile"] = [*result.get("reconcile", []), line(
		"Booked more than required on a head: nothing more to reverse there", negative, -1, kind=BRIDGE)]  # fmt: skip
	result["total"], result["title"] = total, title
	return result


def true_up_rows(ask, found) -> dict:
	"""A Rule 42(2) true-up row (round 6): each common bill's credit × the year's E ÷ F (the year's required reversal),
	less the monthly Rule 42 reversals required, less what was booked after the year beyond each month's own requirement
	(due row); a claim back is the same walk the other way. Heads going the other way are on the year's other row."""
	from accounts_intelligence.gst.reversal import rule42

	year = rule42.parse_fy(found["fy"])
	result, cache, _year = _rule42(ask, found["fy"])
	annual = result["annual"]
	tu = rule42.true_up(ask.gstin, year, result, cache)
	share = flt(annual["ratio"])
	listed = set(rule42.return_periods(ask.gstin, year))
	bills = [b for b in rule42.common_bills(ask.gstin) if periods.return_period(ask.gstin, b.claimed_in) in listed]
	due = found["state"] == "due"
	sign = 1 if due else -1
	rows = [row("Purchase Invoice", b.name, b.invoice_date, {h: flt(v) * share for h, v in b.inputs.items()},
				f"Common credit claimed in {b.claimed_in} × the year's E ÷ F ({share * 100:.4f}%)", sign=sign)
			for b in bills if any(b.inputs.values())]  # fmt: skip
	difference = annual["difference"]
	lines = [line("The year's monthly Rule 42 reversals required (each month's common credit × its E ÷ F)",
				  annual["monthly_required"], -sign, kind=BRIDGE)]  # fmt: skip
	if due:
		after = tu["booked_after"] if tu else heads_of({})
		lines.append(line("Booked after the year beyond each month's own requirement (the true-up booked)", after, -1,
						  kind=BRIDGE))  # fmt: skip
		lines.append(line("Heads with nothing more to reverse (less is required, or it is booked)",
						  {h: max(flt(after[h]) - flt(difference[h]), 0.0) for h in HEADS}, kind=BRIDGE))  # fmt: skip
	else:
		lines.append(line("Heads with more to reverse: on the year's due row",
						  {h: max(flt(difference[h]), 0.0) for h in HEADS}, kind=BRIDGE))  # fmt: skip
	total = heads_of(found)
	made = plus(total_of(rows, HEADS), {h: sum(x["heads"][h] for x in lines) for h in HEADS})
	left = {h: flt(total[h] - flt(made.get(h)), 2) for h in HEADS}
	if any(abs(v) >= 0.005 for v in left.values()):
		lines.append(line("Rounding: each bill's share is rounded, the year's figure is not", left, kind=ROUNDED))
	return {"total": total, "rows": rows, "reconcile": lines}


def rule37_paid(name: str, day) -> frappe._dict | None:
	"""The bill's payment ledger at the end of day, as Rule 37 reads it (rule37.Ledger.trace): the bill's amount, what
	was unpaid, the payments, debit notes and journal entries against it by then and the part of the supplier's
	unallocated payments that paid it; None when the ledger has no entry for the bill."""
	from accounts_intelligence.gst.reversal import rule37

	supplier = frappe.db.get_value("Purchase Invoice", name, "supplier")
	return rule37.Ledger([supplier]).trace(name, getdate(day))


def _share_row(doctype, name, date, itc, part, amount, note, tag) -> dict:
	"""A document that paid part of a Rule 37 bill: the ITC on that part (part ÷ the bill's amount), signed as the
	ledger has it (a payment is negative: it takes its share off the bill's ITC); its unrounded amounts go with it."""
	raw = {h: flt(itc[h]) * part / amount for h in HEADS}
	return dict(row(doctype, name, date, raw, note, line=tag), raw=raw)


def _paid_by_day_180(name, bill, found, gap) -> tuple[list, list]:
	"""A Rule 37 bill due: the payment ledger's documents by day 180 as rows (each payment, debit note and journal entry
	against the bill, and the part of the supplier's unallocated payments that paid it after its older bills), each
	with the ITC on the part it paid, so the bill's ITC less them is the ITC on the part unpaid (the reversal); what
	they paid beyond the bill, or a reversal capped at the bill's ITC, is a bridge. When the ledger cannot give them
	the gap is a difference."""
	day = getdate(found["day_180"])
	paid = rule37_paid(name, day)
	if paid is None or not paid.amount:
		return [], [line("Unpaid at day 180 not traced to payments", gap, kind=DIFFERENCE)]
	itc, amount, when = heads_of(bill), paid.amount, day.strftime("%d %b %Y")
	rows = []
	for doctype, voucher, on, value in paid.entries:
		if doctype == "Purchase Invoice" and voucher != name:
			what = "Debit note against the bill"
		elif voucher == name:
			what = "Paid on the bill itself"
		else:
			what = f"{doctype} against the bill"
		verb = "paid" if value < 0 else "added to what is owed:"
		rows.append(_share_row(doctype, voucher, on, itc, value, amount,
							   f"{what} by day 180, {verb} {gst.money(abs(value))} of {gst.money(amount)}", "paid"))  # fmt: skip
	for doctype, voucher, on, payment, part in paid.pool:
		rows.append(_share_row(
			doctype, voucher, on, itc, -part, amount,
			f"Payment to the supplier allocated to no bill ({gst.money(payment)}): {gst.money(part)} of it paid this bill, "
			"after the supplier's older bills (oldest first, as Rule 37 is worked out)", "advance",
		))  # fmt: skip
	lines = []
	if paid.over > 0.005:
		lines.append(line(f"Paid {gst.money(paid.over)} more than the bill by day 180: nothing is left to reverse",
						  {h: itc[h] * paid.over / amount for h in HEADS}, kind=BRIDGE))  # fmt: skip
	beyond = paid.unpaid - amount
	if beyond > 0.005:
		lines.append(line(f"Unpaid {gst.money(paid.unpaid)}, more than the bill: the reversal is at most the bill's ITC",
						  {h: itc[h] * beyond / amount for h in HEADS}, -1, kind=BRIDGE))  # fmt: skip
	share = min(1.0, max(paid.unpaid, 0.0) / amount)
	lines.append(line(
		f"By day 180 ({when}) {gst.money(max(amount - paid.unpaid, 0.0))} of the bill's {gst.money(amount)} was paid "
		f"(the payment ledger: the rows above), {gst.money(max(paid.unpaid, 0.0))} not: {share * 100:.4g}% of its "
		"ITC is reversed (Rule 37(1))", {}, kind=BRIDGE,
	))  # fmt: skip
	return rows, lines


def section_17_5_rows(gstin, period) -> list:
	from accounts_intelligence.gst.reversal.view import SECTION_17_5

	start, end = _months(gstin, period)
	start = max(start, periods.to_date(gst.start_period()))
	values = frappe.db.sql(
		"""
		select pi.name, pi.posting_date, sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst,
			sum(item.sgst_amount) as sgst, sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess,
			sum(item.taxable_value) as taxable
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		where pi.company_gstin = %(gstin)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.ineligibility_reason = %(reason)s and ifnull(item.is_ineligible_for_itc, 0) = 1
			and pi.posting_date between %(start)s and %(end)s and ifnull(pi.is_opening, 'No') != 'Yes'
		group by pi.name, pi.posting_date order by pi.posting_date, pi.name
		""",
		{"gstin": gstin, "company": gst.site_company(), "reason": SECTION_17_5, "start": start, "end": end},
		as_dict=True,
	)
	return [row("Purchase Invoice", v.name, v.posting_date, v, "Items blocked under section 17(5)") for v in values]


REVERSAL_STATES = ("due", "booked", "reclaim due", "reclaimed")


@figure("reversal.total", "Reversals", BOOKS, gstins="any", company=True, period="none")
def reversal_total(ask):
	"""The reversals of one rule in one state (the Reversals page's totals): each row with its amounts."""
	from accounts_intelligence.gst.reversal import RULE_17_5, RULES, view

	rule, state = ask.args.get("rule"), ask.args.get("state")
	if rule not in (*RULES, RULE_17_5) or state not in REVERSAL_STATES:
		frappe.throw(_("{0} {1} is not a reversals total.").format(rule, state))
	found = [r for r in view.reversals(ask.gstin or None, rule, "all")["rows"] if r["rule"] == rule and r["state"] == state]
	out = []
	for r in found:
		doctype = r["reference_doctype"] or ("Journal Entry" if r["journal_entry"] else "")
		name = r["reference_name"] or r["journal_entry"] or r["period_due"]
		out.append(row(doctype, name, r.get("invoice_date"), r, f"{rule} due in {r['period_due']}: {r['why']}"[:300],
					   party=r.get("supplier_name"), party_gstin=r.get("supplier_gstin"), document_no=r.get("bill_no"),
					   keys=HEADS))  # fmt: skip
	return {"total": total_of(out, HEADS), "rows": out, "title": f"{rule} reversals: {state}"}


def _rule42(ask, fy):
	from accounts_intelligence.gst.reversal import rule42

	key = ("rule42", ask.gstin, fy)
	if key not in ask.memo:
		year = rule42.parse_fy(fy)
		cache = {}
		ask.memo[key] = (rule42.work_out(ask.gstin, year, cache), cache, year)
	return ask.memo[key]


RULE42_FIELDS = ("common", "required", "booked", "difference", "exempt_turnover", "total_turnover")
RULE42_TITLE = {"common": "common credit", "required": "reversal required", "booked": "reversal booked",
				"difference": "reversal required less booked", "exempt_turnover": "exempt turnover (E)",
				"total_turnover": "total turnover (F)"}  # fmt: skip


def rule42_month(ask, period, field) -> dict:
	"""One figure of a Rules 42 / 43 period (rule42.work_out, as the page's months read it)."""
	from accounts_intelligence.gst.reversal import rule42

	fy = ask.args.get("fy") or rule42.fy_label(rule42.fy_of(period))
	result, cache, _year = _rule42(ask, fy)
	month = next((r for r in result["rows"] if r["period"] == period), None)
	if not month:
		frappe.throw(_("{0} is not a period of {1}.").format(period, fy))
	gstin = ask.gstin
	if field in ("exempt_turnover", "total_turnover"):
		value = _need(month[field], f"The {field.replace('_', ' ')} of {period}")
		tables = ("3.1c", "3.1e") if field == "exempt_turnover" else ("3.1a", "3.1b", "3.1c", "3.1e")
		docs, live = table_rows(ask, gstin, period, tables, ("taxable",))
		if field == "exempt_turnover":
			sales = reverse_charge_sales_rows(gstin, period)
			docs += sales
			live = plus(live, total_of(sales, ("taxable",)))
		total = {"taxable": value}
		return {"total": total, "rows": docs, "reconcile": _changed(total, live), "source": BOOKS}
	bills_of = [b for b in rule42.common_bills(gstin) if periods.return_period(gstin, b.claimed_in) == period]
	common = bill_rows("Purchase Invoice", [b.name for b in bills_of if any(b.inputs.values())],
					   pick=lambda b: next(x.inputs for x in bills_of if x.name == b.name),
					   note="Common credit (Rules 42/43): inputs and input services")  # fmt: skip
	if field == "common":
		return {"total": heads_of(month["common"]), "rows": common, "source": REGISTER}
	booked = rule42_booked_rows(gstin, period)
	if field == "booked":
		return {"total": heads_of(month["booked"]), "rows": booked}
	required = _need(month["required"], f"The reversal required for {period}")
	rows = rule42_required_rows(ask, gstin, period, month, cache, result["applicable"])
	lines = []
	if not result["applicable"]:
		lines.append(line("Rules 42 / 43 do not apply this year (no exempt supply): nothing is required",
						  total_of(rows, HEADS), -1, kind=BRIDGE))  # fmt: skip
	if field == "required":
		return {"total": heads_of(required), "rows": rows, "reconcile": lines}
	difference = _need(month["difference"], f"Required less booked for {period}")
	for r in booked:
		for h in HEADS:
			r[h] = -r[h]
	return {"total": heads_of(difference), "rows": rows + booked, "reconcile": lines}


def reverse_charge_sales_rows(gstin, period) -> list:
	start, end = _months(gstin, period)
	return [row("Sales Invoice", v.name, v.posting_date, v, "Sales under reverse charge: exempt supplies here (s.17(3))",
				line="rc-sales")
			for v in frappe.db.sql(
				"""
				select si.name, si.posting_date, si.customer_name as party, sum(item.taxable_value) as taxable
				from `tabSales Invoice` si
				join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
				where si.company_gstin = %(gstin)s and si.docstatus = 1 and ifnull(si.is_reverse_charge, 0) = 1
					and ifnull(si.is_opening, 'No') = 'No' and si.posting_date between %(start)s and %(end)s
				group by si.name, si.posting_date, si.customer_name order by si.posting_date, si.name
				""",
				{"gstin": gstin, "start": start, "end": end}, as_dict=True)]  # fmt: skip


def rule42_booked_rows(gstin, period) -> list:
	"""Rules 42 / 43 reversals booked for the period (rule42.booked, by journal entry and register row)."""
	from accounts_intelligence.gst.reversal import DOCTYPE, REASON_RULES, REVERSAL_VOUCHER, RULE_42, RULE_43, rule42

	registered = frappe.get_all(DOCTYPE, filters={"gstin": gstin, "rule": ["in", [RULE_42, RULE_43]]},
								fields=["name", "journal_entry", "due_period", "status", "rule", *HEADS])  # fmt: skip
	through = {r.journal_entry for r in registered if r.journal_entry}
	start, end = _months(gstin, period)
	found = {}
	for entry in frappe.db.sql(
		"""
		select je.name, je.posting_date, jea.gst_tax_type as tax_type,
			sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
		from `tabJournal Entry` je
		join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
		where je.docstatus = 1 and je.company_gstin = %(gstin)s and je.voucher_type = %(voucher)s
			and je.ineligibility_reason = %(reason)s and je.posting_date between %(start)s and %(end)s
			and ifnull(je.is_opening, 'No') = 'No' and ifnull(jea.gst_tax_type, '') != ''
		group by je.name, je.posting_date, jea.gst_tax_type
		""",
		{"gstin": gstin, "voucher": REVERSAL_VOUCHER, "reason": REASON_RULES, "start": start, "end": end},
		as_dict=True,
	):
		head = rule42.JE_HEADS.get(entry.tax_type)
		if not head or entry.name in through:
			continue
		item = found.setdefault(entry.name, {"date": entry.posting_date, "values": dict.fromkeys(HEADS, 0.0)})
		item["values"][head] = flt(item["values"][head] + flt(entry.amount), 2)
	out = [row("Journal Entry", name, v["date"], v["values"], "Rules 42 / 43 reversal booked by hand", line="booked")
		   for name, v in found.items()]  # fmt: skip
	for r in registered:
		if r.status in rule42.BOOKED_STATUSES and r.due_period == period:
			doctype, name = ("Journal Entry", r.journal_entry) if r.journal_entry else (DOCTYPE, r.name)
			out.append(row(doctype, name, None, r, f"{r.rule} booked through the register ({r.status})", line="booked"))
	return out


def rule42_required_rows(ask, gstin, period, month, cache, applicable) -> list:
	"""Each common bill's part of the period's required reversal: Rule 42 its inputs' ITC × the period's E ÷ F; Rule 43
	its capital goods' ITC ÷ 60 for each month of their life counted in the period, × that month's E ÷ F."""
	from frappe.utils import add_months

	from accounts_intelligence.gst.reversal import rule42

	out = []
	share = month["ratio"]
	common_bills = rule42.common_bills(gstin)
	for bill in common_bills:
		if any(bill.inputs.values()) and periods.return_period(gstin, bill.claimed_in) == period and share is not None:
			out.append(row("Purchase Invoice", bill.name, bill.invoice_date, {h: flt(v) * share for h, v in bill.inputs.items()},
						   f"Rule 42: common credit × {flt(share) * 100:.4f}% (E ÷ F of {month['ratio_from']})",
						   line="rule42"))  # fmt: skip
		if not any(bill.assets.values()):
			continue
		claim, first = periods.return_period(gstin, bill.claimed_in), periods.period_of(bill.invoice_date)
		values, months_in = dict.fromkeys(HEADS, 0.0), 0
		for i in range(rule42.LIFE):
			at = periods.period_of(add_months(periods.to_date(first), i))
			if max(periods.return_period(gstin, at), claim, key=periods.key) != period:
				continue
			ratio, _from = rule42.ratio(gstin, periods.return_period(gstin, at), cache)
			months_in += 1
			for h in HEADS:
				values[h] += flt(bill.assets[h]) / rule42.LIFE * flt(ratio)
		if months_in:
			out.append(row("Purchase Invoice", bill.name, bill.invoice_date, values,
						   f"Rule 43: capital goods' ITC ÷ 60 × E ÷ F, {months_in} month(s) of their life",
						   line="rule43"))  # fmt: skip
	return out


@figure("rule42.month", "Rules 42 / 43", BOOKS, gstins="any")
def rule42_month_figure(ask):
	"""A figure of a Rules 42 / 43 period (field: common, required, booked, difference, exempt_turnover,
	total_turnover; fy in extra)."""
	field = ask.args.get("field")
	if field not in RULE42_FIELDS:
		frappe.throw(_("{0} is not a figure of Rules 42 / 43.").format(field))
	return {**rule42_month(ask, ask.period, field), "title": f"Rules 42 / 43: {RULE42_TITLE[field]}"}


@figure("rule42.annual", "Rules 42 / 43: the year", BOOKS, gstins="any", period="none")
def rule42_annual(ask):
	"""The year's common credit (every common bill claimed in it) and its Rule 42(2) required reversal (the common credit
	× the year's E ÷ F)."""
	from accounts_intelligence.gst.reversal import rule42

	field, fy = ask.args.get("field"), ask.args.get("fy") or ""
	if field not in ("common", "required"):
		frappe.throw(_("{0} is not a figure of the year.").format(field))
	result, _cache, year = _rule42(ask, fy)
	annual = result["annual"]
	listed = set(rule42.return_periods(ask.gstin, year))
	found = [b for b in rule42.common_bills(ask.gstin) if periods.return_period(ask.gstin, b.claimed_in) in listed]
	by_name = {b.name: b for b in found}
	if field == "common":
		rows = bill_rows("Purchase Invoice", list(by_name), pick=lambda b: by_name[b.name].inputs,
						 note=lambda b: f"Common credit claimed in {by_name[b.name].claimed_in}")  # fmt: skip
		return {"total": heads_of(annual["common"]), "rows": rows, "source": REGISTER,
				"title": f"Rules 42 / 43, year {fy}: common credit"}  # fmt: skip
	required = _need(annual["required"], f"The year's required reversal ({annual['fy']})")
	share = flt(annual["ratio"])
	rows = [row("Purchase Invoice", b.name, b.invoice_date, {h: flt(v) * share for h, v in b.inputs.items()},
				f"Common credit × the year's E ÷ F ({share * 100:.4f}%)") for b in found if any(b.inputs.values())]  # fmt: skip
	lines = [] if result["applicable"] else [line("Rules 42 / 43 do not apply this year (no exempt supply)",
												  total_of(rows, HEADS), -1, kind=BRIDGE)]  # fmt: skip
	return {"total": heads_of(required), "rows": rows, "reconcile": lines,
			"title": f"Rules 42 / 43, year {fy}: Rule 42(2) reversal required"}  # fmt: skip


def mark_overview(result: dict, gstin: str | None, from_period=None, to_period=None) -> dict:
	"""api.overview: tiles.drill {claimed, ready, missed, unclaimed, not_claimable, portal_only} of each GSTIN and of the
	whole (overall: the GSTIN asked for, else the company)."""
	span = {"from": from_period or "", "to": to_period or ""}
	for g in result.get("gstins") or []:
		g["tiles"]["drill"] = {t: drill("claims.tile", g["gstin"], "", tile=t, **span) for t in TILES}
	if result.get("overall"):
		result["overall"]["tiles"]["drill"] = {t: drill("claims.tile", gstin or "", "", tile=t, **span) for t in TILES}
	return result


def mark_verdict(result: dict, gstin: str | None) -> dict:
	"""api.verdict: lines[].drill {amount} of the lines with an amount (R15, before the start, reversals to book)."""
	for item in result.get("lines") or []:
		if item.get("kind") in VERDICT_KINDS and item.get("amount") is not None:
			item["drill"] = {"amount": drill("verdict.amount", gstin or "", "", kind=item["kind"])}
	return result


def mark_reversals(result: dict, gstin: str | None) -> dict:
	"""api.reversals: rows[].drill {amounts}; and "totals": one per rule and state of the rows listed, {rule, state,
	count, igst, cgst, sgst, cess, drill: {amounts}}."""
	groups = {}
	for r in result.get("rows") or []:
		r["drill"] = {"amounts": drill("reversal.row", r["gstin"], "", rule=r["rule"], ref=_reversal_ref(r))}
		group = groups.setdefault((r["rule"], r["state"]), {"rule": r["rule"], "state": r["state"], "count": 0,
															 **dict.fromkeys(HEADS, 0.0)})  # fmt: skip
		group["count"] += 1
		for h in HEADS:
			group[h] = flt(group[h] + flt(r[h]), 2)
	for group in groups.values():
		group["drill"] = {"amounts": drill("reversal.total", gstin or "", "", rule=group["rule"], state=group["state"])}
	result["totals"] = list(groups.values())
	return result


def mark_rule42(result: dict, gstin: str, fy: str) -> dict:
	"""api.rule42: months[].drill {common, required, booked, difference, exempt_turnover, total_turnover} (each when
	known) and annual.drill {common, required}."""
	for month in result.get("months") or []:
		month["drill"] = {f: drill("rule42.month", gstin, month["period"], field=f, fy=fy)
						  for f in RULE42_FIELDS if month.get(f) is not None}  # fmt: skip
	annual = result.get("annual")
	if annual:
		annual["drill"] = {f: drill("rule42.annual", gstin, "", field=f, fy=fy)
						   for f in ("common", "required") if annual.get(f) is not None}  # fmt: skip
	return result


# ── TDS / TCS, ISD, ITC-04, suppliers (gst/other/) ──────────────────────────


def _tdstcs_row(ask, kind):
	from accounts_intelligence.gst.other import tdstcs

	if kind not in tdstcs.KINDS:
		frappe.throw(_("{0} is not TDS or TCS.").format(kind))
	if "tdstcs" not in ask.memo:
		ask.memo["tdstcs"] = tdstcs.work_out([ask.gstin])
	found = next((r for r in ask.memo["tdstcs"] if r["period"] == ask.period and r["kind"] == kind), None)
	if not found:
		frappe.throw(_("No {0} of {1} in {2}.").format(kind, ask.gstin, ask.period))
	return found


def tdstcs_portal_rows(gstin, period, kind) -> list:
	"""The month's TDS / TCS credit of the kind in GSTR-2A: each deductor's / operator's document, per head."""
	return inward_rows(gstin, {"classification": kind, "is_downloaded_from_2a": 1, "sup_return_period": period},
					   f"{kind} credit in GSTR-2A {period}")  # fmt: skip


def tdstcs_books_rows(gstin, period, kind, sign=1) -> tuple[list, bool]:
	"""(rows, by head) of the debits in the month to the kind's receivable accounts: per head when every account names
	its head, else the amount alone (in the value column)."""
	from accounts_intelligence.gst.other import tdstcs

	own = tdstcs.accounts().get(kind) or {}
	if not own:
		frappe.throw(_("No {0} receivable account is set in Accounts Intelligence Settings.").format(kind))
	by_head = all(own.values())
	accounts = own if by_head else dict.fromkeys(own)
	start, end = periods.to_date(period), getdate(get_last_day(periods.to_date(period)))
	return gl_rows(gst.site_company(), gstin, accounts, start, end, f"{kind} receivable debited", sign=sign,
				   field="debit"), by_head  # fmt: skip


@figure("tdstcs.portal", "TDS / TCS credit on the portal", PORTAL, gstins="any", period="month")
def tdstcs_portal(ask):
	"""The period's TDS / TCS credit in GSTR-2A (kind in extra): each deductor's / operator's document."""
	kind = ask.args.get("kind")
	found = _tdstcs_row(ask, kind)
	total = heads_of(_need(found["portal"], f"{kind} on the portal (GSTR-2A of {ask.period})"))
	return {"total": total, "rows": tdstcs_portal_rows(ask.gstin, ask.period, kind),
			"title": f"{kind} credit on the portal (GSTR-2A)"}  # fmt: skip


@figure("tdstcs.books", "TDS / TCS receivable in the books", BOOKS, gstins="any", period="month")
def tdstcs_books(ask):
	"""Debits in the month to the kind's receivable accounts (Accounts Intelligence Settings), voucher by voucher: per
	head when every account names its head, else the amount alone (in the value column)."""
	kind = ask.args.get("kind")
	found = _tdstcs_row(ask, kind)
	rows, by_head = tdstcs_books_rows(ask.gstin, ask.period, kind)
	total = heads_of(found["books"]) if by_head else {"taxable": flt(found["total"]["books"], 2)}
	return {"total": total, "rows": rows, "title": f"{kind} receivable in the books"}


@figure("tdstcs.difference", "TDS / TCS: portal less books", BOOKS, gstins="any", period="month")
def tdstcs_difference(ask):
	"""The portal's credit (GSTR-2A documents, plus) less the receivable debited (vouchers, minus) of the month: per
	head, or in the value column when one account holds every head (each document's heads summed there)."""
	kind = ask.args.get("kind")
	found = _tdstcs_row(ask, kind)
	_need(found["portal"], f"{kind} on the portal (GSTR-2A of {ask.period})")
	books, by_head = tdstcs_books_rows(ask.gstin, ask.period, kind, sign=-1)
	portal = tdstcs_portal_rows(ask.gstin, ask.period, kind)
	if by_head:
		total = heads_of(found["difference"])
	else:
		total = {"taxable": flt(found["total"]["difference"], 2)}
		for r in portal:
			r["taxable"] = flt(sum(r[h] for h in HEADS), 2)
			r.update(dict.fromkeys(HEADS, 0.0))
	return {"total": total, "rows": portal + books, "title": f"{kind} credit: portal less books"}


def _tdstcs_operator(ask) -> tuple[dict, dict]:
	found = _tdstcs_row(ask, "TCS")
	etin = ask.args.get("etin")
	operator = next((o for o in found["operators"] if o["etin"] == etin), None)
	if not operator:
		frappe.throw(_("{0} is not an operator line of {1}.").format(etin, ask.period))
	return found, operator


@figure("tdstcs.operator", "Sales through an e-commerce operator", BOOKS, gstins="any", period="month")
def tdstcs_operator(ask):
	"""An operator's line (etin, field in extra): the period's sales through it (sales_value) or its TCS credit on the
	portal (credit)."""
	_found, operator = _tdstcs_operator(ask)
	etin, field = operator["etin"], ask.args.get("field")
	if field not in ("sales_value", "credit"):
		frappe.throw(_("{0} is not an operator line of {1}.").format(etin, ask.period))
	if field == "credit":
		_need(operator["credit"], "The operator's TCS credit (GSTR-2A)")
		rows = inward_rows(ask.gstin, {"classification": "TCS", "is_downloaded_from_2a": 1, "sup_return_period": ask.period,
									   "supplier_gstin": etin}, f"TCS credit of {etin}")  # fmt: skip
		return {"total": total_of(rows, HEADS), "rows": rows, "source": PORTAL,
				"title": f"TCS credit of e-commerce operator {etin} (GSTR-2A)"}  # fmt: skip
	start, end = periods.to_date(ask.period), getdate(get_last_day(periods.to_date(ask.period)))
	values = frappe.get_all(
		"Sales Invoice",
		filters={"company": gst.site_company(), "company_gstin": ask.gstin, "docstatus": 1, "ecommerce_gstin": etin,
				 "is_reverse_charge": 0, "posting_date": ["between", [start, end]]},
		fields=["name", "posting_date", "customer_name", "billing_address_gstin", "base_net_total"],
		order_by="posting_date, name",
	)  # fmt: skip
	rows = [row("Sales Invoice", v.name, v.posting_date, {"taxable": v.base_net_total}, f"Sold through {etin}",
				party=v.customer_name, party_gstin=v.billing_address_gstin) for v in values]  # fmt: skip
	return {"total": {"taxable": flt(operator["sales_value"], 2)}, "rows": rows,
			"title": f"Sales through e-commerce operator {etin}"}  # fmt: skip


def _table14_books(ask, operator) -> tuple[list, list]:
	"""The operator's Table 14(a) in the GSTR-1 books: its invoices of the GSTR-1 period by India Compliance's rule
	(submitted, not opening, not to the GSTIN itself, not reverse charge), each with its items' taxable value; a line
	for what moved since the period was worked out."""
	from accounts_intelligence.gst.sales import gstr1

	rp, etin = operator["return_period"], operator["etin"]
	start, end = gstr1.date_range(ask.gstin, rp)
	found = frappe.db.sql(
		"""
		select si.name, si.posting_date, si.customer_name, si.billing_address_gstin, sum(item.taxable_value) as taxable
		from `tabSales Invoice` si
		join `tabSales Invoice Item` item on item.parent = si.name and item.parenttype = 'Sales Invoice'
		where si.company = %(company)s and si.company_gstin = %(gstin)s and si.docstatus = 1
			and ifnull(si.is_opening, 'No') != 'Yes' and ifnull(si.billing_address_gstin, '') != si.company_gstin
			and si.ecommerce_gstin = %(etin)s and ifnull(si.is_reverse_charge, 0) = 0
			and si.posting_date between %(start)s and %(end)s
		group by si.name, si.posting_date, si.customer_name, si.billing_address_gstin
		order by si.posting_date, si.name
		""",
		{"company": gst.site_company(), "gstin": ask.gstin, "etin": etin, "start": start, "end": end},
		as_dict=True,
	)  # fmt: skip
	rows = [row("Sales Invoice", v.name, v.posting_date, {"taxable": v.taxable}, f"Table 14(a): sold through {etin}",
				party=v.customer_name, party_gstin=v.billing_address_gstin) for v in found]  # fmt: skip
	stored = _need(operator["books_14a"], f"Table 14(a) of {etin} in the books (GSTR-1 {rp})")
	return rows, _table14_moved(ask, rp, stored, rows, "its invoices now")


def _table14_filed(ask, operator) -> tuple[list, list]:
	"""The operator's Table 14(a) line of the filed GSTR-1 (India Compliance's download): one line per operator."""
	from accounts_intelligence.gst.sales import gstr1, tables

	rp, etin = operator["return_period"], operator["etin"]
	stored = _need(operator["filed_14a"], f"Table 14(a) of {etin} in the filed GSTR-1 {rp}")
	data = _need(gstr1.attached_json(gstr1.log_name(ask.gstin, rp)), f"The filed GSTR-1 {rp} (India Compliance's download)")
	rows = [row("", etin, None, {"taxable": d.get(tables.FIELDS["taxable"])}, f"GSTR-1 {rp} as filed: Table 14(a)",
				party=d.get("ecommerce_operator_name") or None, party_gstin=etin)
			for d in tables.documents(ask.gstin, tables.normalized(data), tables.KEY_14A)
			if str(d.get(tables.OPERATOR) or "") == etin]  # fmt: skip
	return rows, _table14_moved(ask, rp, stored, rows, "the filed return now")


def _table14_moved(ask, rp, stored, rows, what) -> list:
	from accounts_intelligence.gst.sales import gstr1

	moved = flt(stored - total_of(rows, ("taxable",))["taxable"], 2)
	if abs(moved) <= tolerance_of(len(rows)) + 1e-9:
		return []
	record = gstr1.load(ask.gstin, rp) or {}
	return [line(f"GSTR-1 {rp} as worked out on {_moment(record.get('checked_on'))} less {what}: {NOT_EXPLAINED} "
				 "(recompute the period)", {"taxable": moved}, kind=DIFFERENCE)]  # fmt: skip


def _table14_reported(ask, operator) -> list:
	"""The operator's GSTR-8 for the company: GSTR-2A TCS rows of the GSTR-1 period's months, net value each."""
	from accounts_intelligence.gst.other import tdstcs

	rp, etin = operator["return_period"], operator["etin"]
	docs = frappe.get_all(
		"GST Inward Supply",
		filters={"company_gstin": ask.gstin, "classification": "TCS", "is_downloaded_from_2a": 1, "supplier_gstin": etin,
				 "sup_return_period": ["in", tdstcs.months_of(ask.gstin, rp)]},
		fields=["name", "sup_return_period", "supplier_name", "taxable_value"],
		order_by="sup_return_period, name",
	)  # fmt: skip
	return [row("GST Inward Supply", d.name, None, {"taxable": d.taxable_value}, f"GSTR-8 of {etin}, {d.sup_return_period}",
				party=d.supplier_name, party_gstin=etin) for d in docs]  # fmt: skip


@figure("tdstcs.table14", "Table 14(a) of an e-commerce operator", BOOKS, gstins="any", period="month")
def tdstcs_table14(ask):
	"""An operator's Table 14(a) (etin, side in extra): books (its invoices), filed (the filed return's line), or the
	difference: its GSTR-8 (plus) less the filed line, else the books' invoices (minus)."""
	_found, operator = _tdstcs_operator(ask)
	etin, side, rp = operator["etin"], ask.args.get("side"), operator["return_period"]
	if side == "books":
		rows, lines = _table14_books(ask, operator)
		return {"total": {"taxable": operator["books_14a"]}, "rows": rows, "reconcile": lines,
				"title": f"Table 14(a) of e-commerce operator {etin} in the books (GSTR-1 {rp})"}  # fmt: skip
	if side == "filed":
		rows, lines = _table14_filed(ask, operator)
		return {"total": {"taxable": operator["filed_14a"]}, "rows": rows, "reconcile": lines, "source": FILED,
				"title": f"Table 14(a) of e-commerce operator {etin} as filed (GSTR-1 {rp})"}  # fmt: skip
	if side != "difference":
		frappe.throw(_("{0} is not a side of Table 14(a).").format(side))
	_need(operator["difference"], f"The difference of {etin}'s GSTR-8 and Table 14(a)")
	filed = operator["filed_14a"] is not None
	theirs, lines = (_table14_filed if filed else _table14_books)(ask, operator)
	for r in theirs:
		r["taxable"] = -r["taxable"]
	lines = [{**entry, "heads": {k: -v for k, v in entry["heads"].items()}} for entry in lines]
	return {"total": {"taxable": operator["difference"]}, "rows": _table14_reported(ask, operator) + theirs,
			"reconcile": lines,
			"title": f"GSTR-8 of e-commerce operator {etin} less Table 14(a) {'as filed' if filed else 'in the books'}"}  # fmt: skip


@figure("tdstcs.reported", "An e-commerce operator's GSTR-8", PORTAL, gstins="any", period="month")
def tdstcs_reported(ask):
	"""The operator's net value in its GSTR-8 (etin in extra): GSTR-2A TCS rows of the GSTR-1 period's months."""
	_found, operator = _tdstcs_operator(ask)
	_need(operator["reported"], f"GSTR-8 of {operator['etin']} (GSTR-2A)")
	return {"total": {"taxable": operator["reported"]}, "rows": _table14_reported(ask, operator),
			"title": f"Net value reported by e-commerce operator {operator['etin']} in GSTR-8 (GSTR-2A)"}  # fmt: skip


def inward_rows(gstin, filters: dict, note, signed=None) -> list:
	"""GST Inward Supply documents of the GSTIN (portal data) matching filters, with their heads (signed(doc) -> sign)."""
	docs = frappe.get_all(
		"GST Inward Supply", filters={"company_gstin": gstin, **filters},
		fields=["name", "bill_no", "bill_date", "supplier_name", "supplier_gstin", "doc_type", "igst", "cgst", "sgst", "cess"],
		order_by="bill_date, name",
	)  # fmt: skip
	return [row("GST Inward Supply", d.name, d.bill_date, {h: abs(flt(d[h])) if signed else d[h] for h in HEADS}, note,
				signed(d) if signed else 1, party=d.supplier_name, party_gstin=d.supplier_gstin, document_no=d.bill_no)
			for d in docs]  # fmt: skip


def _isd_distributor(ask) -> dict:
	from accounts_intelligence.gst.other import isd

	found = next((r for r in isd.distributor([ask.gstin]) if r["period"] == ask.period), None)
	if not found:
		frappe.throw(_("Nothing received or distributed by {0} in {1}.").format(ask.gstin, ask.period))
	return found


@figure("isd.received", "ISD credit received", BOOKS, gstins="isd", period="month")
def isd_received(ask):
	"""The tax on the ISD registration's Purchase Invoices posted in the month (all of it)."""
	found = _isd_distributor(ask)
	start, end = periods.to_date(ask.period), getdate(get_last_day(periods.to_date(ask.period)))
	values = frappe.db.sql(
		"""
		select pi.name, pi.posting_date, sum(item.taxable_value) as taxable, sum(item.igst_amount) as igst,
			sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		where pi.company = %(company)s and pi.company_gstin = %(gstin)s and pi.docstatus = 1
			and pi.posting_date between %(start)s and %(end)s
		group by pi.name, pi.posting_date order by pi.posting_date, pi.name
		""",
		{"company": gst.site_company(), "gstin": ask.gstin, "start": start, "end": end},
		as_dict=True,
	)
	rows = [row("Purchase Invoice", v.name, v.posting_date, v, "Received by the ISD") for v in values]
	return {"total": heads_of(found["received"]), "rows": rows}


@figure("isd.distributed", "ISD credit distributed", BOOKS, gstins="isd", period="month")
def isd_distributed(ask):
	"""The ISD Distribution Invoices posted in the month (credit notes take away)."""
	found = _isd_distributor(ask)
	start, end = periods.to_date(ask.period), getdate(get_last_day(periods.to_date(ask.period)))
	values = frappe.db.sql(
		"""
		select inv.name, inv.posting_date, inv.is_credit_note, sum(src.distributed_igst) as igst,
			sum(src.distributed_cgst) as cgst, sum(src.distributed_sgst) as sgst,
			sum(ifnull(src.distributed_cess, 0) + ifnull(src.distributed_cess_non_advol, 0)) as cess
		from `tabISD Distribution Invoice` inv
		join `tabISD Source Item` src on src.parent = inv.name and src.parenttype = 'ISD Distribution Invoice'
		where inv.company = %(company)s and inv.company_gstin = %(gstin)s and inv.docstatus = 1
			and inv.posting_date between %(start)s and %(end)s
		group by inv.name, inv.posting_date, inv.is_credit_note order by inv.posting_date, inv.name
		""",
		{"company": gst.site_company(), "gstin": ask.gstin, "start": start, "end": end},
		as_dict=True,
	)
	rows = [row("ISD Distribution Invoice", v.name, v.posting_date, {h: abs(flt(v[h])) for h in HEADS},
				"ISD credit note" if v.is_credit_note else "Distributed", -1 if v.is_credit_note else 1) for v in values]  # fmt: skip
	return {"total": heads_of(found["distributed"]), "rows": rows}


def _isd_recipient(ask) -> dict:
	from accounts_intelligence.gst.other import isd

	found = next((r for r in isd.recipient([ask.gstin]) if r["period"] == ask.period), None)
	if not found:
		frappe.throw(_("No ISD credit of {0} in GSTR-2B {1}.").format(ask.gstin, ask.period))
	return found


@figure("isd.in_2b", "ISD credit in GSTR-2B", PORTAL, gstins="any", period="month")
def isd_in_2b(ask):
	"""ISD documents in the period's GSTR-2B (credit notes take away)."""
	from accounts_intelligence.gst.other import isd

	found = _isd_recipient(ask)
	rows = inward_rows(ask.gstin, {"classification": ["in", list(isd.CLASSIFICATIONS)], "is_downloaded_from_2b": 1,
								   "return_period_2b": ask.period}, f"ISD credit in GSTR-2B {ask.period}",
					   signed=lambda d: -1 if d.doc_type == isd.CREDIT_NOTE else 1)  # fmt: skip
	return {"total": heads_of(found["in_2b"]), "rows": rows}


@figure("isd.booked", "ISD credit booked", BOOKS, gstins="any", period="month")
def isd_booked(ask):
	"""The submitted ISD Recipient Invoices linked to the period's GSTR-2B ISD documents (credit notes take away)."""
	from accounts_intelligence.gst.other import isd

	found = _isd_recipient(ask)
	linked = frappe.get_all(
		"GST Inward Supply",
		filters={"company_gstin": ask.gstin, "classification": ["in", list(isd.CLASSIFICATIONS)], "is_downloaded_from_2b": 1,
				 "return_period_2b": ask.period, "link_doctype": "ISD Recipient Invoice"},
		pluck="link_name",
	)  # fmt: skip
	rows = []
	if linked:
		for v in frappe.db.sql(
			"""
			select inv.name, inv.posting_date, inv.is_credit_note, inv.party, inv.party_gstin, tax.gst_tax_type,
				sum(tax.tax_amount) as amount
			from `tabISD Recipient Invoice` inv
			join `tabISD Tax Item` tax on tax.parent = inv.name and tax.parenttype = 'ISD Recipient Invoice'
			where inv.name in %(names)s and inv.docstatus = 1
			group by inv.name, inv.posting_date, inv.is_credit_note, inv.party, inv.party_gstin, tax.gst_tax_type
			""",
			{"names": list(set(linked))},
			as_dict=True,
		):
			head = "cess" if v.gst_tax_type in ("cess", "cess_non_advol") else v.gst_tax_type
			if head not in HEADS:
				continue
			amount = -abs(flt(v.amount)) if v.is_credit_note else flt(v.amount)
			existing = next((r for r in rows if r["name"] == v.name), None)
			if not existing:
				existing = row("ISD Recipient Invoice", v.name, v.posting_date, {}, "Booked against GSTR-2B ISD credit",
							   party=v.party, party_gstin=v.party_gstin)  # fmt: skip
				rows.append(existing)
			existing[head] = flt(existing[head] + amount, 2)
	return {"total": heads_of(found["booked"]), "rows": rows}


@figure("itc04.movements", "ITC-04 movements", BOOKS, gstins="any", period="text", count="documents")
def itc04_movements(ask):
	"""The documents of an ITC-04 period (period: "H1 2026-27" or "2026-27"): goods sent to job workers (Table 4) and
	received back (Table 5A), as India Compliance's ITC-04 queries select them."""
	from accounts_intelligence.gst.other import itc04

	if not itc04.parse(ask.period):
		frappe.throw(_("{0} is not an ITC-04 period.").format(ask.period))
	sent, received = itc04.movements()
	start = periods.to_date(periods.fy_periods(gst.start_period())[0])
	documents = [(r.invoice_type, r.invoice_no, r.company_gstin, getdate(r.posting_date), "Sent (Table 4)") for r in sent]
	documents += [(d, n, g, on, "Received (Table 5A)") for d, n, g, on in received]
	found = {}
	for doctype, name, gstin, on, note in documents:
		if gstin == ask.gstin and on >= start and itc04.period_of(gstin, on) == ask.period:
			found.setdefault((doctype, name), (on, note))
	rows = [row(doctype, name, on, {}, note) for (doctype, name), (on, note) in sorted(found.items(), key=lambda i: (i[1][0], i[0][1]))]
	return {"total": {}, "rows": rows, "count": len(rows), "title": f"ITC-04 {ask.period}: goods sent to and received "
			"from job workers"}  # fmt: skip


def _supplier_bills(ask) -> list:
	from accounts_intelligence.gst.other import suppliers

	supplier = ask.args.get("supplier")
	if not supplier:
		frappe.throw(_("Name the supplier GSTIN."))
	found = suppliers._bills(ask.gstins)
	return sorted((b for b in found.values() if b.supplier_gstin == supplier), key=lambda b: (b.posting_date, b.name))


def _supplier(ask, bills_of) -> str:
	"""The supplier in words: its name (from its bills) and GSTIN."""
	gstin = ask.args.get("supplier")
	name = next((b.supplier_name for b in bills_of if b.get("supplier_name")), None)
	if not name:
		name = frappe.db.get_value("Purchase Invoice", {"supplier_gstin": gstin, "docstatus": 1}, "supplier_name")
	return f"{name} ({gstin})" if name else gstin


@figure("suppliers.claimed_tax", "Tax claimed on a supplier's bills", REGISTER, gstins="any", company=True, period="none")
def suppliers_claimed(ask):
	"""The supplier's bills claimed in the register (the Suppliers page's claimed tax): their ITC."""
	every = _supplier_bills(ask)
	found = [b for b in every if b.ai_itc_status == gst.STATUS_CLAIMED]
	rows = bill_rows("Purchase Invoice", [b.name for b in found], note=lambda b: f"Claimed in {b.ai_itc_claimed_in}")
	return {"total": total_of(rows, HEADS), "rows": rows, "title": f"Tax claimed on the bills of {_supplier(ask, every)}"}


@figure("suppliers.bills", "A supplier's bills", REGISTER, gstins="any", company=True, period="none", count="bills")
def suppliers_bills(ask):
	"""Every bill of the supplier the Suppliers page counts (claimed or not), with its ITC."""
	found = _supplier_bills(ask)
	rows = bill_rows("Purchase Invoice", [b.name for b in found],
					 note=lambda b: f"Claimed in {b.ai_itc_claimed_in}" if b.ai_itc_status == gst.STATUS_CLAIMED else "Unclaimed")  # fmt: skip
	return {"total": total_of(rows, HEADS), "rows": rows, "count": len(rows), "title": f"Bills of {_supplier(ask, found)}"}


def mark_tdstcs(rows: list) -> list:
	"""api.tdstcs: rows[].drill {portal, books, difference} (each when known; the totals columns open the same),
	operators[].drill {sales_value, credit, books_14a, filed_14a, reported, difference} (each when known)."""
	for r in rows:
		r["drill"] = {}
		total = r.get("total") or {}
		if r.get("portal") is not None:
			r["drill"]["portal"] = drill("tdstcs.portal", r["gstin"], r["period"], kind=r["kind"])
		if r.get("accounts_set") and (r.get("books") is not None or total.get("books") is not None):
			r["drill"]["books"] = drill("tdstcs.books", r["gstin"], r["period"], kind=r["kind"])
		if r.get("accounts_set") and (r.get("difference") is not None or total.get("difference") is not None):
			r["drill"]["difference"] = drill("tdstcs.difference", r["gstin"], r["period"], kind=r["kind"])
		for operator in r.get("operators") or []:
			etin = operator["etin"]
			operator["drill"] = {"sales_value": drill("tdstcs.operator", r["gstin"], r["period"], etin=etin,
													  field="sales_value")}  # fmt: skip
			if operator.get("credit") is not None:
				operator["drill"]["credit"] = drill("tdstcs.operator", r["gstin"], r["period"], etin=etin, field="credit")
			for field, side in (("books_14a", "books"), ("filed_14a", "filed"), ("difference", "difference")):
				if operator.get(field) is not None:
					operator["drill"][field] = drill("tdstcs.table14", r["gstin"], r["period"], etin=etin, side=side)
			if operator.get("reported") is not None:
				operator["drill"]["reported"] = drill("tdstcs.reported", r["gstin"], r["period"], etin=etin)
	return rows


def mark_isd(result: dict) -> dict:
	"""api.isd: distributor[].drill {received, distributed}, recipient[].drill {in_2b, booked}."""
	for r in result.get("distributor") or []:
		r["drill"] = {f: drill(f"isd.{f}", r["gstin"], r["period"]) for f in ("received", "distributed")}
	for r in result.get("recipient") or []:
		r["drill"] = {f: drill(f"isd.{f}", r["gstin"], r["period"]) for f in ("in_2b", "booked")}
	return result


def mark_jobwork(result: dict) -> dict:
	"""api.jobwork: itc04[].drill {movements}."""
	for r in result.get("itc04") or []:
		r["drill"] = {"movements": drill("itc04.movements", r["gstin"], r["period"])}
	return result


def mark_suppliers(result: dict, gstin: str | None) -> dict:
	"""api.suppliers: rows[].drill {claimed_tax, bills}."""
	for r in result.get("rows") or []:
		r["drill"] = {f: drill(f"suppliers.{f}", gstin or "", "", supplier=r["supplier_gstin"]) for f in ("claimed_tax", "bills")}
	return result


# ── GSTR-1 (gst/sales/gstr1.py) ─────────────────────────────────────────────


def gstr1_subcategory():
	"""India Compliance's GSTR-1 SubCategory enum, wherever this version keeps it: 16.10.x re-exports it as
	gst_india.utils.gstr_1.GSTR1_SubCategory; later version-16 releases dropped that alias and keep only
	gst_returns.fields.gstr1.SubCategory (owner's site, 2026-12-13: "cannot import name 'GSTR1_SubCategory'")."""
	try:
		from india_compliance.gst_returns.fields.gstr1 import SubCategory

		return SubCategory
	except ImportError:
		from india_compliance.gst_india.utils.gstr_1 import GSTR1_SubCategory

		return GSTR1_SubCategory


def gstr1_docs(data: dict, section: str | None) -> list:
	"""The documents of India Compliance's GSTR-1 data ({subcategory: {key: row | [rows]}}, its books or the filed
	return it downloaded) behind the period's total (section None: what its summary counts in the total, as
	SummarizeGSTR1 sums it) or one summary row (a subcategory, a category, or the quarterly rows)."""
	from frappe import unscrub
	from india_compliance.gst_india.doctype.gst_return_log.generate_gstr_1 import GenerateGSTR1
	from india_compliance.gst_india.utils.gstr_1 import (
		CATEGORY_SUB_CATEGORY_MAPPING,
		QUARTERLY_KEYS,
		SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAX,
		SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAXABLE_VALUE,
	)

	GSTR1_SubCategory = gstr1_subcategory()

	from accounts_intelligence.gst.sales import gstr1

	normalized = GenerateGSTR1.normalize_data({k: v for k, v in json.loads(json.dumps(data, default=str)).items()
											   if k != "summary"})  # fmt: skip
	categories = {c.value: [s.value for s in subs] for c, subs in CATEGORY_SUB_CATEGORY_MAPPING.items()}
	quarterly = {unscrub(k): k for k in QUARTERLY_KEYS}
	if section is None:
		wanted, keys = [s.value for s in GSTR1_SubCategory], list(QUARTERLY_KEYS)
	elif section in categories:
		wanted, keys = categories[section], []
	elif section in quarterly:
		wanted, keys = [], [quarterly[section]]
	else:
		wanted, keys = [section], []
	found = []

	def add(doc, subcategory, values):
		name = doc.get("document_number") or doc.get("hsn_code") or ""
		found.append(row("", name, doc.get("document_date"), values, subcategory, party=doc.get("customer_name"),
						 party_gstin=doc.get("customer_gstin"), document_no=doc.get("document_number")))  # fmt: skip

	for subcategory in wanted:
		for doc in normalized.get(subcategory) or []:
			if not isinstance(doc, dict) or doc.get("upload_status") == "Missing in Books":
				continue
			values = {k: flt(doc.get(field)) for k, field in gstr1.FIELDS.items()}
			if section is None:
				if subcategory in SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAXABLE_VALUE:
					values["taxable"] = 0.0
				if subcategory in SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAX:
					values.update(dict.fromkeys(HEADS, 0.0))
			if section is None and not any(values.values()):
				continue
			add(doc, subcategory, values)
	for key in keys:
		for doc in normalized.get(key) or []:
			sub = doc.get("sub_category")
			if sub in SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAXABLE_VALUE:
				continue
			values = {k: flt(doc.get(field)) for k, field in gstr1.FIELDS.items()}
			if sub in SUBCATEGORIES_NOT_CONSIDERED_IN_TOTAL_TAX:
				values.update(dict.fromkeys(HEADS, 0.0))
			add(doc, unscrub(key), values)
	names = list({r["name"] for r in found if r["name"]})
	invoices = set()
	for first in range(0, len(names), 1000):
		invoices |= set(frappe.get_all("Sales Invoice", filters={"name": ["in", names[first : first + 1000]]}, pluck="name"))
	for r in found:
		if r["name"] in invoices:
			r["doctype"] = "Sales Invoice"
	return found


def _gstr1(ask, side):
	from accounts_intelligence.gst.sales import gstr1

	record = gstr1.load(ask.gstin, ask.period)
	if not record or not record.get("checked_on"):
		frappe.throw(_("GSTR-1 {0} of {1} is not worked out yet.").format(ask.period, ask.gstin))
	section = ask.args.get("section") or None
	stored = record.get(side) if section is None else next(
		(r for r in record.get(f"{side}_summary") or [] if r.get("description") == section), None)  # fmt: skip
	stored = _need(stored, f"GSTR-1 {ask.period} {side}" + (f": {section}" if section else ""))
	fields = gstr1.FIELDS if section else {k: k for k in KEYS}
	total = {k: flt(stored.get(f), 2) for k, f in fields.items()}
	return record, section, total


@figure("gstr1.books", "GSTR-1: books", BOOKS)
def gstr1_books(ask):
	"""The period's books (India Compliance's GSTR-1 computation of the books, as worked out again now): the period's
	total or one summary row (section in extra)."""
	from accounts_intelligence.gst.sales import gstr1

	record, section, total = _gstr1(ask, "books")
	data = gstr1.books_data(ask.gstin, ask.period, gstr1.filing_preference(ask.gstin, ask.period))
	rows = gstr1_docs(data, section)
	lines = []
	changed = plus(total, total_of(rows), -1)
	if any(abs(v) > tolerance_of(len(rows)) + 1e-9 for v in changed.values()):
		# the stored figure against the same computation run now: what moved is not known here
		lines.append(line(f"GSTR-1 as worked out on {_moment(record.get('checked_on'))} less the books worked out again "
						  f"now: {NOT_EXPLAINED} (recompute the period)", changed, kind=DIFFERENCE))  # fmt: skip
	return {"total": total, "rows": rows, "reconcile": lines, "title": "GSTR-1: books" + (f" — {section}" if section else "")}


@figure("gstr1.filed", "GSTR-1: filed", FILED)
def gstr1_filed(ask):
	"""The filed return's total or one summary row: the documents of the return India Compliance downloaded; the
	portal's own summary of the return (when it gave one) against them is a line."""
	from accounts_intelligence.gst.sales import gstr1

	record, section, total = _gstr1(ask, "filed")
	log = frappe.db.get_value(gstr1.IC_LOG, gstr1.log_name(ask.gstin, ask.period), ["name", "filed"], as_dict=True)
	data = gstr1.attached_json(log.name) if log and log.filed else None
	data = _need(data, f"The filed GSTR-1 {ask.period} (India Compliance's download)")
	rows = gstr1_docs(data, section)
	summary = gstr1.summarize(data, periods.to_date(ask.period), True)
	if section is None:
		live = {k: v for k, v in gstr1.totals(summary).items() if k in KEYS}
	else:
		found = next((r for r in summary if r.get("description") == section), {})
		live = {k: flt(found.get(f), 2) for k, f in gstr1.FIELDS.items()}
	lines = []
	gap = plus(live, total_of(rows), -1)
	if any(abs(v) > tolerance_of(len(rows)) + 1e-9 for v in gap.values()):
		lines.append(line(f"The portal's summary of the return less the documents downloaded with it: {NOT_EXPLAINED}",
						  gap, kind=DIFFERENCE))  # fmt: skip
	changed = plus(total, live, -1)
	if any(abs(v) >= 0.005 for v in changed.values()):
		lines.append(line(f"GSTR-1 as worked out on {_moment(record.get('checked_on'))} less the filed return as "
						  f"downloaded now: {NOT_EXPLAINED} (recompute the period)", changed, kind=DIFFERENCE))  # fmt: skip
	return {"total": total, "rows": rows, "reconcile": lines, "title": "GSTR-1: as filed" + (f" — {section}" if section else "")}


def mark_gstr1(rows: list) -> list:
	"""api.gstr1_periods: rows[].drill {books, filed} (when worked out)."""
	for r in rows:
		r["drill"] = {side: drill(f"gstr1.{side}", r["gstin"], r["period"]) for side in ("books", "filed") if r.get(side)}
	return rows


@figure("gstr1.table", "GSTR-1: a table", BOOKS)
def gstr1_table(ask):
	"""One side (books, filed) of a GSTR-1 table entry (table, side in extra): sales/tables.figure."""
	from accounts_intelligence.gst.sales import tables

	return tables.figure(ask)


def mark_gstr1_detail(result: dict, gstin: str, period: str) -> dict:
	"""api.gstr1_detail: summary_books[].drill / summary_filed[].drill {amounts}: the row's documents; tables[].drill
	{books, filed}: the table entry's documents on that side (round 6)."""
	from accounts_intelligence.gst import periods as p

	period = p.return_period(gstin, period)
	for side, key in (("books", "summary_books"), ("filed", "summary_filed")):
		for r in result.get(key) or []:
			if r.get("description") and r.get("description") != "Net Liability from Amendments":
				r["drill"] = {"amounts": drill(f"gstr1.{side}", gstin, period, section=r["description"])}
	for entry in result.get("tables") or []:
		entry["drill"] = {side: drill("gstr1.table", gstin, period, table=entry["key"], side=side)
						  for side in ("books", "filed") if entry.get(side) is not None}  # fmt: skip
	return result


# ── GSTR-9 (gst/annual/) ────────────────────────────────────────────────────

ANNUAL_3B = ("6A", "6H", "4G", "9-payable", "9-cash", "9-itc", "9-interest-payable", "9-interest-paid",
			 "9-late-fee-payable", "9-late-fee-paid")  # fmt: skip
ANNUAL_REGISTER = ("7A", "7C", "7D", "7H", "12", "8A", "8G")


ANNUAL_NEXT = ("10", "11")
HSN_TABLES = {"17": ("Sales Invoice", "outward"), "18": ("Purchase Invoice", "inward")}
GSTR9C_BOOKS = ("5A", "7B", "7C", "7D", "12A")
GSTR9C_TOTALS = ("9P", "9Q", "9R")


def annual_keys() -> frozenset:
	"""The GSTR-9 lines built from documents (or returns) that open them (annual.line); totals of other lines and lines
	typed by hand do not. The HSN tables open by annual.hsn, GSTR-9C's books lines by annual.9c."""
	from accounts_intelligence.gst.annual import gstr9

	return frozenset({*ANNUAL_3B, *ANNUAL_REGISTER, *gstr9.REGISTER_LINES, *gstr9.OUTWARD_LINES, *ANNUAL_NEXT})


def gstr9c_keys(tables: dict) -> frozenset:
	"""GSTR-9C's lines read from the books that open their documents: 5A, 7B–7D, 12A and Table 9's rate lines."""
	return frozenset({*GSTR9C_BOOKS, *(line["key"] for line in tables.get("9") or [] if line["key"] not in GSTR9C_TOTALS)})


def _annual_line(gstin, fy, key, form="tables", table=None) -> tuple[dict, str, str]:
	"""(the stored line of the year as the page shows it, when the year was worked out, its table); form "tables"
	(GSTR-9) or "gstr9c"; table: look only there (17 and 18 can have the same key)."""
	from accounts_intelligence.gst.annual import year

	result = year.view(gstin, fy)
	if not result.get("computed_on"):
		frappe.throw(_("GSTR-9 {0} of {1} is not worked out yet.").format(fy, gstin))
	found = next(((line, t) for t, lines in result[form].items() for line in lines
				  if line["key"] == key and (table is None or t == table)), None)  # fmt: skip
	what = "GSTR-9C" if form == "gstr9c" else "GSTR-9"
	line_, table_ = _need(found, f"Line {key} of {what} {fy}")
	return line_, result["computed_on"], table_


def _shown_total(shown, what) -> dict:
	total = {c: flt(shown[c], 2) for c in KEYS if shown.get(c) is not None}
	if not total:
		frappe.throw(_("{0} is not known.").format(what))
	return total


def raw_row(doctype, name, date, values, note, keys, **kwargs) -> dict:
	"""row() that keeps the document's unrounded amounts (the books' item values can carry more than two decimals):
	breakup() works the documents' rounding out from them exactly."""
	return dict(row(doctype, name, date, values, note, keys=keys, **kwargs),
				raw={k: flt((values or {}).get(k)) for k in keys})  # fmt: skip


def _changed_line(computed_on, total, rows, lines, keys, what="its documents now") -> list:
	"""The stored figure less what its documents (their unrounded amounts, when they carry them) and lines make now,
	when beyond the tolerance: what moved since the year was worked out is not known here."""
	documents = {k: flt(sum(flt(r["raw"][k] if "raw" in r else r[k]) for r in rows), 2) for k in keys}
	made = plus(documents, {k: sum(flt(item["heads"].get(k)) for item in lines) for k in keys})
	changed = plus(total, made, -1)
	if any(abs(v) > tolerance_of(len(rows)) + 1e-9 for v in changed.values()):
		return [line(f"The year as worked out on {_moment(computed_on)} less {what}: {NOT_EXPLAINED} (recompute the "
					 "year)", changed, kind=DIFFERENCE)]  # fmt: skip
	return []


@figure("annual.line", "GSTR-9", FILED, period="none")
def annual_line(ask):
	"""A GSTR-9 line built from documents or returns (key, fy in extra): GSTR-1 lines by the filed returns' documents,
	GSTR-3B lines by return (the portal gives each return's tables, not their documents), the register's lines by bill,
	reversal lines by journal entry, 8A by GSTR-2B document, 8G by Bill of Entry."""
	from accounts_intelligence.gst.annual import gstr9, parse_fy

	from accounts_intelligence.gst.annual import fy_label

	key, fy = ask.args.get("key") or "", ask.args.get("fy") or ""
	if key not in annual_keys():
		frappe.throw(_("Line {0} of GSTR-9 does not open documents.").format(key))
	year = parse_fy(fy)
	shown, computed_on, _table = _annual_line(ask.gstin, fy, key)
	title = f"GSTR-9 {fy_label(year)}: {key.split('-')[0]} {shown.get('label') or ''}".strip()
	total = _shown_total(shown, f"Line {key} of GSTR-9 {fy}")
	keys = tuple(total)
	day = getdate()
	source = FILED
	if key in ANNUAL_NEXT:
		rows, lines = annual_next_rows(ask.gstin, year, key, keys)
		lines += _changed_line(computed_on, total, rows, lines, keys)
		return {"total": total, "rows": rows, "reconcile": lines, "source": source, "title": title}
	if key in ANNUAL_3B:
		rows = annual_3b_rows(ask.gstin, year, day, key, keys)
	elif key in gstr9.OUTWARD_LINES:
		rows = annual_gstr1_rows(ask.gstin, year, key, keys)
	elif key in ("7A", "7C", "7D", "7H", "12"):
		rows, source = annual_reversal_rows(ask.gstin, year, key, keys), REGISTER
	elif key == "8A":
		rows, source = annual_2b_rows(ask.gstin, year, keys), PORTAL
	elif key == "8G":
		rows, source = annual_boe_rows(ask.gstin, year, keys), BOOKS
	else:
		rows, source = annual_register_rows(ask.gstin, year, key, keys), REGISTER
		if key == "7E":  # the bills' blocked items and the section 17(5) reversal journal entries
			rows += annual_entry_rows(ask.gstin, year, key, keys)
	lines = _changed_line(computed_on, total, rows, [], keys)
	if source == FILED and key in ANNUAL_3B:
		lines.append(line("Each GSTR-3B's filed table: the portal gives the table, not its documents", {}, kind=BRIDGE))
	return {"total": total, "rows": rows, "reconcile": lines, "source": source, "title": title}


def annual_next_rows(gstin, year, key, keys) -> tuple[list, list]:
	"""Table 10 (key "10": increases) or 11 (reductions): the amendments of the next year's first GSTR-1 (as
	gstr9.next_year_side counts them, net per section from the return's summary) and the next year's notes on the
	year's invoices up to October (the books' Sales Invoices, gstr9.year_notes). A section whose amendment documents
	are in the filed return lists them (their total less the summary, if any, is a difference); the portal keeps the
	others as a summary only: a bridge line with the summary's amount (the figure is that summary, not a gap)."""
	from accounts_intelligence.gst.annual import gstr9, heads_of as annual_heads, month_label, next_window

	window = next_window(year)
	first = window[0]
	data = gstr9.filed_gstr1(gstin, window, upto=window[-1])["data"].get(first)
	wanted = ("4K", "5J") if key == "10" else ("4L", "5K")
	rows, lines = [], []
	where = f"GSTR-1 {month_label(first)}"
	for name, target, values in gstr9.amendment_parts((data or {}).get("summary")):
		if target not in wanted:
			continue
		section = f"{name}{gstr9.AMENDED}"
		listed = []
		for r in gstr9._rows((data or {}).get(section)):
			amended = annual_heads(r)
			if name == "Advances Adjusted" or r.get("transaction_type") == "Credit Note":
				amended = {c: -abs(flt(v)) for c, v in amended.items()}
			if target in ("5J", "5K"):
				amended = {"taxable": amended["taxable"]}
			listed.append(row("", r.get("document_number") or "", r.get("document_date"), amended, f"{where}: {section}",
							  party=r.get("customer_name"), party_gstin=r.get("customer_gstin"),
							  document_no=r.get("document_number"), keys=keys))  # fmt: skip
		if not listed:
			lines.append(line(f"{where}: the portal keeps only a summary for {section}: no document list", values,
							  kind=BRIDGE))  # fmt: skip
			continue
		rows += listed
		gap = plus({k: flt(values.get(k)) for k in keys}, total_of(listed, keys), -1)
		if any(abs(v) > tolerance_of(len(listed)) + 1e-9 for v in gap.values()):
			lines.append(line(f"{where}: the portal's summary of {section} less its documents: {NOT_EXPLAINED}", gap,
							  kind=DIFFERENCE))  # fmt: skip
	for note in gstr9.year_notes(gstin, year):
		if note.up != (key == "10"):
			continue
		kind = "Debit note" if note.is_debit_note else "Credit note"
		rows.append(raw_row("Sales Invoice", note.name, note.posting_date, note,
							f"{kind} on {note.return_against}, an invoice of the year (the books)", keys))  # fmt: skip
	names = list({r["name"] for r in rows if r["name"] and not r["doctype"]})
	invoices = set(frappe.get_all("Sales Invoice", filters={"name": ["in", names]}, pluck="name")) if names else set()
	for r in rows:
		if not r["doctype"] and r["name"] in invoices:
			r["doctype"] = "Sales Invoice"
	return rows, lines


@figure("annual.hsn", "GSTR-9 HSN summary", BOOKS, period="none")
def annual_hsn(ask):
	"""One HSN line of Table 17 (outward) or 18 (inward) (table, key, fy in extra): the year's Sales / Purchase
	Invoices with items of the line's HSN, UQC and rate, each with those items' amounts. A Table 17 line from the
	filed GSTR-1 returns' HSN summaries lists the books' invoices of the months those returns cover (UQC as GSTR-1
	reports it: the item's unit, a service's "NA" / "OTH-OTHERS"); the filed line less them is a difference."""
	from accounts_intelligence.gst.annual import GSTR1_FILED, fy_label, gstr9, months, parse_fy
	from accounts_intelligence.gst.annual import heads_of as annual_heads

	table, key, fy = ask.args.get("table") or "", ask.args.get("key") or "", ask.args.get("fy") or ""
	if table not in HSN_TABLES:
		frappe.throw(_("Table {0} of GSTR-9 is not an HSN table.").format(table))
	year = parse_fy(fy)
	shown, computed_on, _table = _annual_line(ask.gstin, fy, key, table=table)
	total = _shown_total(shown, f"HSN line {key} of GSTR-9 {fy}")
	keys = tuple(total)
	doctype, side = HSN_TABLES[table]
	hsn, uqc, rate = _hsn_parts(key)
	title = f"GSTR-9 {fy_label(year)}: {table} HSN summary of {side} supplies — HSN {hsn}, {uqc.split('-', 1)[-1]}, at {rate}"
	if shown.get("source") != GSTR1_FILED:
		rows = _hsn_rows(doctype, gstr9.hsn_items(doctype, ask.gstin, year, by_document=True),
						 lambda r: gstr9.hsn_key(r.ai_hsn, r.ai_uqc, r.ai_rate) == key, keys)  # fmt: skip
		return {"total": total, "rows": rows, "reconcile": _changed_line(computed_on, total, rows, [], keys),
				"source": BOOKS, "title": title}  # fmt: skip
	found = gstr9.filed_gstr1(ask.gstin, months(year))
	filed = dict.fromkeys(keys, 0.0)
	covered = set()
	for period, data in found["data"].items():
		covered |= {periods.shift(period, -i) for i in range(3)} if period in found["quarters"] else {period}
		for section in gstr9.HSN_SECTIONS:
			for r in gstr9._rows(data.get(section)):
				if gstr9.hsn_key(r.get("hsn_code"), r.get("uom"), r.get("tax_rate")) == key:
					filed = plus(filed, {k: v for k, v in annual_heads(r).items() if k in keys})
	items = gstr9.hsn_items(doctype, ask.gstin, year, by_document=True, months_of=sorted(covered))
	rows = _hsn_rows(doctype, items, lambda r: key in _filed_keys(r), keys)
	books = {k: flt(sum(r["raw"][k] for r in rows), 2) for k in keys}
	lines = [line(f"HSN {hsn} as filed less the books' invoices of the months filed (the year's GSTR-1 HSN summaries): "
				  f"{NOT_EXPLAINED}", plus(filed, books, -1), kind=DIFFERENCE)]  # fmt: skip
	lines += _changed_line(computed_on, total, rows, lines, keys, "the filed returns now")
	return {"total": total, "rows": rows, "reconcile": lines, "source": FILED, "title": title}


def _hsn_parts(key: str) -> tuple[str, str, str]:
	"""(HSN, UQC, rate) of an HSN line's key ("8471 NOS-NUMBERS @18%")."""
	head, _sep, rate = key.rpartition(" @")
	hsn, _sep, uqc = head.rpartition(" ")
	return hsn or head, uqc, rate


def _filed_keys(r) -> set:
	"""The keys a books item can have in a filed GSTR-1 HSN summary: its unit as India Compliance maps it (GST
	Settings' UOM map), a service's "NA" (the portal) or "OTH-OTHERS" (India Compliance)."""
	from accounts_intelligence.gst.annual import gstr9

	if str(r.ai_hsn or "").startswith("99"):
		units = ("NA", "OTH-OTHERS")
	else:
		from india_compliance.gst_india.utils import get_full_gst_uom

		units = (get_full_gst_uom(r.ai_uom or ""),)
	return {gstr9.hsn_key(r.ai_hsn, unit, r.ai_rate) for unit in units}


def _hsn_rows(doctype, items, matches, keys) -> list:
	"""One row per document of the items that match, their amounts summed (a document's items in several units)."""
	found = {}
	for r in items:
		if not matches(r):
			continue
		item = found.setdefault(r.name, {"date": r.posting_date, "values": dict.fromkeys(KEYS, 0.0), "qty": 0.0,
										 "uom": r.ai_uom or r.ai_uqc})  # fmt: skip
		for k in KEYS:
			item["values"][k] += flt(r.get(k))
		item["qty"] += flt(r.ai_qty)
	return [raw_row(doctype, name, v["date"], v["values"], f"{flt(v['qty'], 3):g} {v['uom']}", keys)
			for name, v in found.items()]  # fmt: skip


@figure("annual.9c", "GSTR-9C", BOOKS, period="none")
def annual_9c(ask):
	"""A GSTR-9C line read from the books (key, fy in extra): 5A by Sales Invoice (its net total), 7B / 7C / 7D by
	Sales Invoice (its items' taxable value in the bucket), a Table 9 rate line by Sales Invoice (or Purchase Invoice
	under reverse charge) with tax at the rate, 12A by GL voucher on the input tax accounts (set-off entries left
	out), each as gstr9c works the line out."""
	from accounts_intelligence.gst.annual import fy_label, gstr9c, parse_fy

	key, fy = ask.args.get("key") or "", ask.args.get("fy") or ""
	year = parse_fy(fy)
	shown, computed_on, table = _annual_line(ask.gstin, fy, key, form="gstr9c")
	if key not in GSTR9C_BOOKS and (table != "9" or key in GSTR9C_TOTALS):
		frappe.throw(_("Line {0} of GSTR-9C does not open documents.").format(key))
	total = _shown_total(shown, f"Line {key} of GSTR-9C {fy}")
	keys = tuple(total)
	if key in gstr9c.TURNOVER_KEYS:
		note = "Net total of the invoice" if key == "5A" else "Its items in this line"
		rows = [raw_row("Sales Invoice", r.name, r.posting_date, {"taxable": r.taxable}, note, keys)
				for r in gstr9c.turnover_documents(ask.gstin, year, key)]  # fmt: skip
	elif key == "12A":
		inputs, entries = gstr9c.itc_entries(ask.gstin, year, by_voucher=True)
		found = {}
		for e in entries:
			item = found.setdefault((e.voucher_type, e.voucher_no), {"date": e.posting_date, "values": {}})
			item["date"] = min(item["date"], e.posting_date)
			head = inputs.get(e.account)
			if head:
				item["values"][head] = flt(item["values"].get(head)) + flt(e.amount)
		rows = [raw_row(doctype, name, v["date"], v["values"], "Input tax accounts: debits less credits", keys)
				for (doctype, name), v in found.items()]  # fmt: skip
	else:
		rows = [raw_row(r.doctype, r.name, r.posting_date, r, "Reverse charge: items with tax at this rate" if r.rcm
						else "Items with tax at this rate", keys)
				for r in gstr9c.rate_items(ask.gstin, year, by_document=True)
				if gstr9c.rate_key(r.ai_rate, r.rcm) == key]  # fmt: skip
	title = f"GSTR-9C {fy_label(year)}: {key} {shown.get('label') or ''}".strip()
	return {"total": total, "rows": rows, "reconcile": _changed_line(computed_on, total, rows, [], keys),
			"source": BOOKS, "title": title}  # fmt: skip


def annual_3b_rows(gstin, year, day, key, keys) -> list:
	from accounts_intelligence.gst.annual import gstr9

	side = gstr9.gstr3b_side(gstin, year, day)
	rows = []
	for period, filed in sorted(side["tables"].items(), key=lambda i: periods.key(i[0])):
		if not filed:
			continue
		values = gstr9.tax_paid_lines({"tables": {period: filed}})[key]
		if values is not None:
			rows.append(row("Accounts Intelligence GST Period", _record_name(gstin, period), periods.filing_date(gstin, period),
							values, f"GSTR-3B {period} as filed", keys=keys))  # fmt: skip
	return rows


def annual_gstr1_rows(gstin, year, key, keys) -> list:
	"""The documents of the year's filed GSTR-1 returns behind one Table 4 / 5 line (gstr9.outward, document by
	document); amendments come net per section from each return's summary."""
	from accounts_intelligence.gst.annual import gstr9, heads_of as annual_heads, months
	from accounts_intelligence.gst.sales import gstr1

	found = gstr9.filed_gstr1(gstin, months(year))
	rows = []

	def doc(period, r, values, note):
		rows.append(row("", r.get("document_number") or "", r.get("document_date"), values, f"GSTR-1 {period}: {note}",
						party=r.get("customer_name"), party_gstin=r.get("customer_gstin"),
						document_no=r.get("document_number"), keys=keys))  # fmt: skip

	for period in sorted(found["data"], key=periods.key):
		data = found["data"][period]
		for section, target in gstr9.DOCUMENT_LINES.items():
			if target == key:
				for r in gstr9._rows(data.get(section)):
					doc(period, r, annual_heads(r), section)
		for r in gstr9._rows(data.get(gstr9.NIL)):
			for field, target in gstr9.NIL_LINES.items():
				if target == key:
					doc(period, r, {"taxable": flt(r.get(field))}, gstr9.NIL)
		for section in (gstr9.CDNR, gstr9.CDNUR):
			for r in gstr9._rows(data.get(section)):
				values = annual_heads(r)
				if section == gstr9.CDNUR and r.get("document_type") == "B2CL":
					if key == "4A":
						doc(period, r, values, f"{section} (B2C large)")
					continue
				debit = r.get("transaction_type") == "Debit Note"
				values = {c: abs(flt(v)) * (1 if debit else -1) for c, v in values.items()}
				if gstr9._has_tax(values) and r.get("reverse_charge") != "Y":
					target, values = ("4J" if debit else "4I"), values
				else:
					target, values = ("5I" if debit else "5H"), {"taxable": values["taxable"]}
				if target == key:
					doc(period, r, values, section)
		for name, r in gstr9._amendments(data.get("summary")):
			values = annual_heads(r)
			if name == "Advances Adjusted":
				values = {c: -flt(v) for c, v in values.items()}
			taxed = name in gstr9.AMEND_TAXED or (name not in gstr9.AMEND_UNTAXED and gstr9._has_tax(values))
			up = flt(values["taxable"]) + sum(flt(values[h]) for h in HEADS) >= 0
			target = ("4K" if up else "4L") if taxed else ("5J" if up else "5K")
			if target == key:
				rows.append(row("GST Return Log", gstr1.log_name(gstin, period), None,
								values if taxed else {"taxable": values["taxable"]},
								f"GSTR-1 {period}: amendments to {name}, net (the return's summary)", keys=keys))  # fmt: skip
	names = list({r["name"] for r in rows if r["name"] and not r["doctype"]})
	invoices = set(frappe.get_all("Sales Invoice", filters={"name": ["in", names]}, pluck="name")) if names else set()
	for r in rows:
		if not r["doctype"] and r["name"] in invoices:
			r["doctype"] = "Sales Invoice"
	return rows


def annual_register_rows(gstin, year, key, keys) -> list:
	"""The bills behind a register line of Table 6, 7E or 8C (gstr9.register_lines, bill by bill)."""
	from accounts_intelligence.gst.annual import gstr9, months, year_end

	this_year = set(months(year))
	first, window_end = periods.key(f"04{year}"), periods.key(f"10{year + 1}")
	wanted = months(year) + months(year + 1)
	start = periods.to_date(f"04{year}")
	out = []
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(doctype, filters={"company_gstin": gstin, "docstatus": 1, "ai_itc_status": gst.STATUS_CLAIMED,
												  "ai_itc_claimed_in": ["in", wanted]}, pluck="name")  # fmt: skip
		loaded = bills.load(doctype, names)
		kinds = gstr9._kinds_sql(doctype, list(loaded)) if doctype != "ISD Recipient Invoice" else {}
		for name, bill in loaded.items():
			if (bill.is_opening or "No") == "Yes":
				continue
			blocked_ok = doctype == "Purchase Invoice" and bill.ineligibility_reason == gstr9.SECTION_17_5
			split = kinds.get(name) or {"inputs": {"itc": bill.itc, "blocked": dict.fromkeys(HEADS, 0.0)}}
			dated = getdate(periods.invoice_date(bill))
			values = dict.fromkeys(HEADS, 0.0)
			if bill.ai_itc_claimed_in in this_year:
				target_line = "6A1" if dated < start else gstr9._line_of(bill)
				for kind, parts in split.items():
					target = "6A1" if target_line == "6A1" else gstr9._target(target_line, kind)
					if target == key:
						values = plus(values, parts["itc"])
						if blocked_ok:
							values = plus(values, parts["blocked"])
					if blocked_ok and key == "7E":
						values = plus(values, parts["blocked"])
			elif first <= periods.key(periods.period_of(dated)) and dated <= year_end(year):
				later = "8C" if periods.key(bill.ai_itc_claimed_in) <= window_end else "8C-lapsed"
				if later == key and not (later == "8C" and gstr9._line_of(bill) != "6B"):
					for parts in split.values():
						values = plus(values, parts["itc"])
			if any(abs(v) >= 0.005 for v in values.values()):
				out.append(bill_row(doctype, bill, values, note=f"Claimed in {bill.ai_itc_claimed_in}"))
	if key.startswith("6B-") or key == "7E":
		uncontrolled = frappe.db.sql_list(
			"""
			select pi.name from `tabPurchase Invoice` pi
			where pi.company_gstin = %(gstin)s and pi.docstatus = 1 and ifnull(pi.is_opening, 'No') = 'No'
				and pi.ineligibility_reason = %(reason)s and pi.itc_claim_period in %(months)s
				and ifnull(pi.ai_itc_status, '') not in ('Claimed', 'Unclaimed')
			""",
			{"gstin": gstin, "reason": gstr9.SECTION_17_5, "months": months(year)},
		)  # fmt: skip
		for name, split in gstr9._kinds_sql("Purchase Invoice", uncontrolled).items():
			values = dict.fromkeys(HEADS, 0.0)
			for kind, parts in split.items():
				if key == "7E" or gstr9._target("6B", kind) == key:
					values = plus(values, parts["blocked"])
			if any(abs(v) >= 0.005 for v in values.values()):
				out.append(row("Purchase Invoice", name, None, values, "Blocked under section 17(5), not in the register"))
	return out


def annual_reversal_rows(gstin, year, key, keys) -> list:
	"""7A / 7C / 7D / 12 by register row (its journal entry), 7H by journal entry (gstr9.reversal_entries)."""
	from accounts_intelligence.gst.annual import gstr9, months, next_window
	from accounts_intelligence.gst.reversal import DOCTYPE as REGISTER

	this_year, window = set(months(year)), set(next_window(year))
	out = []
	if key != "7H":
		found = frappe.get_all(REGISTER, filters={"gstin": gstin, "status": ["in", ["Reversed", "Reclaim due", "Reclaimed"]]},
							   fields=["name", "rule", "period", "due_period", "reference_doctype", "reference_name",
									   "journal_entry", *HEADS])  # fmt: skip
		claimed = {}
		for doctype in {r.reference_doctype for r in found if r.reference_doctype in gst.DOCTYPES}:
			names = [r.reference_name for r in found if r.reference_doctype == doctype]
			claimed.update({(doctype, n): c for n, c in frappe.get_all(doctype, filters={"name": ["in", names]},
																		fields=["name", "ai_itc_claimed_in"], as_list=True)})  # fmt: skip
		for r in found:
			target = None
			if r.period in this_year and r.rule in gstr9.REVERSAL_RULE_LINES:
				target = gstr9.REVERSAL_RULE_LINES[r.rule]
			elif r.period in window:
				of_year = (r.due_period in this_year if r.rule in ("Rule 42", "Rule 43")
						   else claimed.get((r.reference_doctype, r.reference_name)) in this_year)  # fmt: skip
				target = "12" if of_year else None
			if target == key:
				doctype, name = ("Journal Entry", r.journal_entry) if r.journal_entry else (REGISTER, r.name)
				out.append(row(doctype, name, None, r, f"{r.rule} reversed in {r.period}" + (
					f" ({r.reference_name})" if r.reference_name else ""), keys=keys))  # fmt: skip
		return out
	return annual_entry_rows(gstin, year, "7H", keys)


def annual_entry_rows(gstin, year, key, keys) -> list:
	"""The "Reversal Of ITC" journal entries of a line, 7E (section 17(5)) or 7H (every other), as
	gstr9.reversal_entries places them."""
	from accounts_intelligence.gst.annual import gstr9

	note = ("Section 17(5) reversal journal entry, not through the register" if key == "7E"
			else "ITC reversal journal entry, not through the register")  # fmt: skip
	return [row("Journal Entry", n, v["date"], v["values"], note, keys=keys)
			for n, v in gstr9.reversal_entries(gstin, year).items() if v["line"] == key]  # fmt: skip


def annual_2b_rows(gstin, year, keys) -> list:
	"""8A by GSTR-2B document: credit notes take away; an amendment counts as amended less its original."""
	from accounts_intelligence.gst.annual import months

	return gstr2b_rows(gstin, months(year), keys)


def gstr2b_rows(gstin, wanted, keys) -> list:
	"""ITC in GSTR-2B of the months, by document, as GSTR-9 8A counts it (B2B, credit and debit notes, e-commerce and
	their amendments; not reverse charge; ITC available): credit notes take away; an amendment counts as amended less its
	original. Home's purchases "GSTR-2B" figure reads it month by month."""
	from accounts_intelligence.gst.annual import gstr9

	wanted = list(wanted)
	out = []
	for d in frappe.db.sql(
		"""
		select name, bill_no, bill_date, supplier_name, supplier_gstin, doc_type, igst, cgst, sgst, cess
		from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_2b = 1 and return_period_2b in %(months)s
			and classification in %(classes)s and ifnull(is_reverse_charge, 0) = 0 and itc_availability = 'Yes'
		order by bill_date, name
		""",
		{"gstin": gstin, "months": wanted, "classes": gstr9.CLASSES_8A},
		as_dict=True,
	):
		out.append(row("GST Inward Supply", d.name, d.bill_date, d, f"GSTR-2B: {d.doc_type}",
					   -1 if d.doc_type in gstr9.CREDIT_NOTES else 1, party=d.supplier_name, party_gstin=d.supplier_gstin,
					   document_no=d.bill_no, keys=keys))  # fmt: skip
	for d in frappe.db.sql(
		"""
		select original.name, original.bill_no, original.bill_date, original.supplier_name, original.supplier_gstin,
			original.doc_type, original.igst, original.cgst, original.sgst, original.cess
		from `tabGST Inward Supply` amended
		join `tabGST Inward Supply` original
			on original.company_gstin = amended.company_gstin and original.supplier_gstin = amended.supplier_gstin
			and original.bill_no = amended.original_bill_no and original.is_downloaded_from_2b = 1
			and original.classification = (case amended.classification when 'B2BA' then 'B2B' when 'CDNRA' then 'CDNR'
				else 'ECOM' end)
		where amended.company_gstin = %(gstin)s and amended.is_downloaded_from_2b = 1
			and amended.return_period_2b in %(months)s and amended.classification in ('B2BA', 'CDNRA', 'ECOMA')
			and ifnull(amended.is_reverse_charge, 0) = 0 and amended.itc_availability = 'Yes'
			and ifnull(amended.original_bill_no, '') != ''
		""",
		{"gstin": gstin, "months": wanted},
		as_dict=True,
	):  # fmt: skip
		out.append(row("GST Inward Supply", d.name, d.bill_date, d, "Original of an amendment: the amendment counts its difference",
					   1 if d.doc_type in gstr9.CREDIT_NOTES else -1, party=d.supplier_name, party_gstin=d.supplier_gstin,
					   document_no=d.bill_no, keys=keys))  # fmt: skip
	return out


def annual_boe_rows(gstin, year, keys) -> list:
	from accounts_intelligence.gst.annual import year_end

	return [row("Bill of Entry", d.name, d.posting_date, d, "IGST paid on import of goods", keys=keys,
				document_no=d.bill_of_entry_no)
			for d in frappe.db.sql(
				"""
				select boe.name, boe.posting_date, boe.bill_of_entry_no, sum(item.igst_amount) as igst,
					sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
				from `tabBill of Entry` boe
				join `tabBill of Entry Item` item on item.parent = boe.name and item.parenttype = 'Bill of Entry'
				where boe.company_gstin = %(gstin)s and boe.docstatus = 1 and boe.posting_date between %(start)s and %(end)s
				group by boe.name, boe.posting_date, boe.bill_of_entry_no order by boe.posting_date, boe.name
				""",
				{"gstin": gstin, "start": periods.to_date(f"04{year}"), "end": year_end(year)}, as_dict=True)]  # fmt: skip


def mark_annual(result: dict, gstin: str, fy: str) -> dict:
	"""api.annual: drill {amounts} of each line, when known, that opens its documents: tables[table][] (GSTR-9 lines
	built from documents or returns, 10 and 11 among them; every HSN line of 17 and 18) and gstr9c[table][] (5A,
	7B–7D, Table 9's rate lines, 12A)."""
	keys = annual_keys()
	for table, lines in (result.get("tables") or {}).items():
		for item in lines:
			if not any(item.get(c) is not None for c in KEYS):
				continue
			if table in HSN_TABLES:
				item["drill"] = {"amounts": drill("annual.hsn", gstin, "", table=table, key=item["key"], fy=fy)}
			elif item.get("key") in keys:
				item["drill"] = {"amounts": drill("annual.line", gstin, "", key=item["key"], fy=fy)}
	books = gstr9c_keys(result.get("gstr9c") or {})
	for lines in (result.get("gstr9c") or {}).values():
		for item in lines:
			if item.get("key") in books and any(item.get(c) is not None for c in KEYS):
				item["drill"] = {"amounts": drill("annual.9c", gstin, "", key=item["key"], fy=fy)}
	return result
