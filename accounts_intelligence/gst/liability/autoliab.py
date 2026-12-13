"""GSTN's auto-populated GSTR-3B of the open period against the books' (P1-6): the liability GSTN fills from GSTR-1 / 1A
(3.1(a), (b), (c), (e), 3.1.1, 3.2; 3.1(d) from GSTR-2B) and the ITC it fills from GSTR-2B (4(A)(1), (3), (4), (5)).

Since 2025 GSTN locks the auto-populated liability for the periods its advisories name: a books figure that differs can
then be put right only through GSTR-1A before GSTR-3B is filed. So before filing, each table is compared:
	L15  a liability table differs (red: correct it through GSTR-1A before filing; 3.1(d), which GSTN fills from
	     GSTR-2B and leaves editable, amber). Amber too, pointing to S1, where S1 already raises the period's GSTR-1 as
	     filed against the books in a GSTR-1 table GSTN fills that table from (one difference, not two reds); and 3.1(a)
	     amber when the period's GSTR-1 as filed (downloaded) carries amendments of earlier periods that are the whole
	     difference (GSTN adds them to 3.1(a); the books keep them in their own periods). The message names those
	     amendments, and advances (11A / 11B) filed apart from the books, whenever the filed GSTR-1 shows them.
	L16  an ITC row differs (amber: GSTR-2B against the books; the 4(A)(5) against GSTR-2B statement walks it)

Fetched with the pull (pull.py: behind "Pull from GST Portal" and a valid portal session; never more than once in
AUTOLIAB_HOURS) for the open period: the latest return period whose months have ended, while it is not filed. India
Compliance's GSTR3bAPI.get_itc_liab_data (GSTN action AUTOLIAB) is the call, the same on India Compliance 16.10 and 16.12;
India Compliance itself never calls it. The answer is kept as received on the period's GSTR-3B record (Accounts
Intelligence GST Return: autoliab), with the comparison worked out when it came (autoliab_tables, as it was that day).
The GSTR-3B page and the issues both compare the answer kept with the books as they are now (comparison): the issue and
the page never disagree (the issues list is cached with every area's, gst/cache.py).

GSTN does not publish AUTOLIAB's answer here, so it is read in the shapes known and nothing else: GSTN's
auto-population keys (r3bautopop / liabitc: sup_details.osup_3_1a ... isup_3_1d, eco_dtls, inter_sup.osup_unreg_3_2 ...,
elgitc.itc4a1 ... itc4a5, each figure as it is or under "subtotal", 3.2's rows as a list or under "det") or RETSUM's own
keys (sup_details.osup_det ..., itc_elg.itc_avl). Each table is read only when it is there and positively a figure (its
taxable value and a head of tax where the table has them); a table not in the answer, an object without its figures, or
anything but numbers cannot be read (None), never zero (RETSUM's rule that an absent section is nil is not AUTOLIAB's);
an answer in neither shape is "unreadable" whole. One live call confirms the shape.
"""

import json

import frappe
from frappe.utils import add_to_date, flt, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.liability import GSTN_HEADS, HEADS, RETURN_TYPE, add, issue, retsum

AUTOLIAB_HOURS = 6
LIABILITY = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2")
ITC = ("4A1", "4A3", "4A4", "4A5")
TABLES = LIABILITY + ITC
ROW_4A = {"4A1": "IMPG", "4A3": "ISRC", "4A4": "ISD", "4A5": "OTH"}
LABELS_4A = {"4A1": "4(A)(1) Import of goods", "4A3": "4(A)(3) Inward supplies liable to reverse charge",
			 "4A4": "4(A)(4) Inward supplies from ISD", "4A5": "4(A)(5) All other ITC"}  # fmt: skip
# GSTN's auto-population keys
AUTOPOP_31 = {"3.1a": "osup_3_1a", "3.1b": "osup_3_1b", "3.1c": "osup_3_1c", "3.1d": "isup_3_1d", "3.1e": "osup_3_1e"}
AUTOPOP_32 = {"unreg": "osup_unreg_3_2", "comp": "osup_comp_3_2", "uin": "osup_uin_3_2"}
AUTOPOP_4A = {"4A1": "itc4a1", "4A3": "itc4a3", "4A4": "itc4a4", "4A5": "itc4a5"}
TIES, DIFFERS, UNREADABLE = "ties", "differs", "unreadable"


def _doctype():
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b.DOCTYPE


def _name(gstin, period):
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b.name_of(gstin, period)


# ── reading the answer ──────────────────────────────────────────────────────
# Only what is positively a figure is read (fresh review 2026-12-13): a table whose section or line is not in the answer,
# or an object without its figures, cannot be read (None), never nil. RETSUM's rule that GSTN leaves the empty sections of
# a filed return out (B4, retsum.py) is not AUTOLIAB's: nothing here says AUTOLIAB leaves anything out.


def _subtotal(value):
	return value.get("subtotal") if isinstance(value, dict) and "subtotal" in value else value


def _there(value: dict, key) -> bool:
	return value.get(key) is not None


def _figure(value, heads=True, taxable=True) -> dict | None:
	"""{taxable, heads} of one figure (as it is or under "subtotal"), read only when it is one: an object with its
	taxable value (txval) when the table has one and with a head of tax (iamt, camt, samt, csamt) when it has tax; a
	head not there beside one that is, is nil. Anything else None."""
	value = _subtotal(value)
	if not isinstance(value, dict):
		return None
	if taxable and not _there(value, "txval"):
		return None
	if heads and not any(_there(value, key) for key in GSTN_HEADS):
		return None
	try:
		return retsum._taxable_heads(value, heads)
	except retsum.Unreadable:
		return None


def _heads_of(value) -> dict | None:
	"""Tax per head of a Table 4(A) row (no taxable value)."""
	figure = _figure(value, taxable=False)
	return None if figure is None else {h: figure[h] for h in HEADS}


def _row_32(row) -> dict:
	if not isinstance(row, dict) or not all(_there(row, key) for key in ("pos", "txval", "iamt")):
		raise retsum.Unreadable
	return {"pos": retsum._pos(row["pos"]), "taxable": retsum._num(row["txval"]), "igst": retsum._num(row["iamt"])}


def _rows_32(value) -> list | None:
	"""The rows of one 3.2 category, by place of supply: a list as it is, under "det" (beside the category's totals) or
	under "subtotal", each row with its place of supply, taxable value and IGST. Totals without rows say no place of
	supply: nil only when they are there and zero. Anything else (the category not there included) None."""
	rows = value
	if isinstance(value, dict):
		rows = value["det"] if isinstance(value.get("det"), list) else _subtotal(value)
	if isinstance(rows, dict):
		totals = _figure(rows)
		return [] if totals is not None and not any(totals.values()) else None
	if not isinstance(rows, list):
		return None
	try:
		return [_row_32(row) for row in rows]
	except retsum.Unreadable:
		return None


def _sup(container, keys: dict) -> dict:
	"""3.1(a)-(e), each from its own line of sup_details; a line not there cannot be read."""
	sup = retsum._find(container, "sup_details")
	sup = sup if isinstance(sup, dict) else {}
	return {table: _figure(sup.get(key), heads=table not in retsum.TAXABLE_ONLY) for table, key in keys.items()}


def _eco(container) -> dict | None:
	"""3.1.1 (i) and (ii): both there, or None."""
	eco = retsum._find(container, "eco_dtls")
	if not isinstance(eco, dict):
		return None
	i, ii = _figure(eco.get("eco_sup")), _figure(eco.get("eco_reg_sup"), heads=False)
	return None if i is None or ii is None else {"i": i, "ii": ii}


def _inter(container, keys: dict) -> dict | None:
	"""3.2: every category read, or None."""
	inter = retsum._find(container, "inter_sup")
	if not isinstance(inter, dict):
		return None
	rows = {category: _rows_32(inter.get(key)) for category, key in keys.items()}
	return None if any(v is None for v in rows.values()) else rows


def _autopop(container) -> dict:
	result = {**_sup(container, AUTOPOP_31), "3.1.1": _eco(container), "3.2": _inter(container, AUTOPOP_32)}
	itc = retsum._find(container, "elgitc")
	itc = itc if isinstance(itc, dict) else {}
	for table, key in AUTOPOP_4A.items():
		result[table] = _heads_of(itc.get(key))
	return result


def _retsum_like(container) -> dict:
	result = {**_sup(container, retsum.ROWS_31), "3.1.1": _eco(container),
			  "3.2": _inter(container, retsum.CATEGORIES_32)}  # fmt: skip
	itc = retsum._find(container, "itc_elg")
	available = itc.get("itc_avl") if isinstance(itc, dict) else None
	rows = {}
	if isinstance(available, list) and all(isinstance(row, dict) for row in available):
		for row in available:
			rows.setdefault(row.get("ty"), []).append(row)
	for table, ty in ROW_4A.items():
		found = rows.get(ty) or []
		result[table] = _heads_of(found[0]) if len(found) == 1 else None  # a row twice: which one is not known
	return result


def parse(raw) -> dict:
	"""{table: figures | None for TABLES, "shape": "autopop" | "retsum" | None} of an AUTOLIAB answer: 3.1a-e
	{taxable, heads}, 3.1.1 {i, ii}, 3.2 {unreg, comp, uin: [{pos, taxable, igst}]} as retsum.parse reads them, 4(A) rows
	heads; each table only when it is there and positively read."""
	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			raw = None
	empty = {**dict.fromkeys(TABLES), "shape": None}
	if not isinstance(raw, dict | list):
		return empty
	container = retsum._find(raw, "liabitc")
	container = container if isinstance(container, dict) else raw
	sup = retsum._find(container, "sup_details")
	if isinstance(sup, dict) and any(key in sup for key in AUTOPOP_31.values()) or isinstance(
		retsum._find(container, "elgitc"), dict
	):
		return {**_autopop(container), "shape": "autopop"}
	if isinstance(sup, dict) and any(key in sup for key in retsum.ROWS_31.values()) or isinstance(
		retsum._find(container, "itc_elg"), dict
	):
		return {**_retsum_like(container), "shape": "retsum"}
	return empty


# ── against the books ───────────────────────────────────────────────────────


def _lines(table, tables, books: bool) -> dict | None:
	from accounts_intelligence.gst.liability import gstr3b

	if table in LIABILITY:
		return gstr3b._lines(table, tables)
	if books:
		four = (tables or {}).get("4")
		value = None if four is None else four["4A"][ROW_4A[table]]
	else:
		value = (tables or {}).get(table)
	return None if value is None else {table: gstr3b._th(value)}


def _state(tables: dict, keys) -> str:
	states = {tables[t]["state"] for t in keys}
	return DIFFERS if DIFFERS in states else (UNREADABLE if UNREADABLE in states else TIES)


def label(table: str) -> str:
	from accounts_intelligence.gst.liability import gstr3b

	return LABELS_4A.get(table) or gstr3b.LABELS[table]


def work_out(raw, books_tables: dict) -> dict:
	"""{shape, tables: {table: {books, gstn, difference (GSTN − books), state, lines}}, liability, itc} of an AUTOLIAB
	answer against the books' GSTR-3B (gstr3b.books: India Compliance's report, the claim register's 4(A))."""
	from accounts_intelligence.gst.liability import gstr3b

	gstn, tolerance, tables = parse(raw), gst.tolerance(), {}
	for table in TABLES:
		value, off = gstr3b.compare(_lines(table, books_tables, True), _lines(table, gstn, False), tolerance)
		tables[table] = {"books": value["books"], "gstn": value["filed"], "difference": value["difference"],
						 "state": value["state"], "lines": [[line, diff] for line, diff in off]}  # fmt: skip
		if table in ITC:
			for side in ("books", "gstn", "difference"):
				if tables[table][side] is not None:
					tables[table][side].pop("taxable", None)
	return {"shape": gstn["shape"], "tables": tables, "liability": _state(tables, LIABILITY), "itc": _state(tables, ITC)}


def comparison(gstin: str, period: str, books_tables: dict | None = None) -> dict | None:
	"""The period's AUTOLIAB answer against the books now (work_out), with when it was received; None when there is
	none."""
	from accounts_intelligence.gst.liability import gstr3b

	record = frappe.db.get_value(_doctype(), _name(gstin, period), ["autoliab", "autoliab_received"], as_dict=True)
	if not record or not record.autoliab:
		return None
	result = work_out(record.autoliab, books_tables or gstr3b.books(gstin, period))
	result.update(gstin=gstin, period=period, received=str(record.autoliab_received) if record.autoliab_received else None,
				  note="GSTN's auto-populated GSTR-3B (from GSTR-1 / 1A and GSTR-2B) as fetched on that day, against the "
					   "books now; GSTN − books.")  # fmt: skip
	return result


# ── fetch and keep ──────────────────────────────────────────────────────────


def _record(gstin, period):
	"""The period's GSTR-3B record, made when there is none (stale: worked out once the return is filed)."""
	name = _name(gstin, period)
	if not frappe.db.exists(_doctype(), name):
		frappe.get_doc({"doctype": _doctype(), "gstin": gstin, "return_type": RETURN_TYPE, "period": period,
						"stale": 1}).insert(ignore_permissions=True, ignore_if_duplicate=True)  # fmt: skip
	return name


def open_period(gstin: str, today=None) -> str | None:
	"""The open period: the latest GSTR-3B return period whose months have ended, while it is not filed."""
	from accounts_intelligence.gst.liability import gstr3b

	today = getdate(today) if today else getdate()
	current = periods.key(periods.period_of(today))
	ended = [p for p in gstr3b.return_periods(gstin, today) if periods.key(p) < current]
	if not ended or periods.is_filed(gstin, ended[-1]):
		return None
	return ended[-1]


def to_fetch(gstin: str, today=None) -> list[str]:
	"""The open period, when its auto-populated GSTR-3B was not asked for in the last AUTOLIAB_HOURS."""
	period = open_period(gstin, today)
	if not period:
		return []
	last = frappe.db.get_value(_doctype(), _name(gstin, period), "autoliab_last_fetch")
	if last and get_datetime(last) > add_to_date(now_datetime(), hours=-AUTOLIAB_HOURS):
		return []
	return [period]


def tried(gstin: str, period: str):
	"""Recorded before the call (outside the pull step's savepoint): a failing call is asked again after the interval."""
	frappe.db.set_value(_doctype(), _record(gstin, period), "autoliab_last_fetch", now_datetime(), update_modified=False)


def fetch(gstin: str, period: str):
	"""Ask GSTN through India Compliance for the period's auto-populated GSTR-3B and keep it (store). A refusal raises
	and keeps what was had."""
	from india_compliance.gst_india.api_classes.taxpayer_returns import GSTR3bAPI

	response = GSTR3bAPI(company_gstin=gstin, return_period=period).get_itc_liab_data()
	if isinstance(response, dict) and response.get("error_type"):
		raise frappe.ValidationError(f"GSTR-3B {period} auto-populated: {response.get('error_type')}")
	if not isinstance(response, dict):
		raise frappe.ValidationError(f"GSTR-3B {period} auto-populated: no answer")
	store(gstin, period, dict(response))


def store(gstin: str, period: str, data):
	"""Keep the answer as received on the period's GSTR-3B record, with the comparison as worked out that day (kept, not
	read: the page and the issues compare the answer with the books as they are when read)."""
	from accounts_intelligence.gst.liability import gstr3b

	name = _record(gstin, period)
	raw = data if isinstance(data, str) else json.dumps(data, default=str)
	tables = work_out(raw, gstr3b.books(gstin, period))
	frappe.db.set_value(_doctype(), name, {"autoliab": raw, "autoliab_received": now_datetime(),
										   "autoliab_tables": json.dumps(tables, default=str)})  # fmt: skip


# ── issues L15, L16 ─────────────────────────────────────────────────────────

# The GSTR-3B tables GSTN fills from GSTR-1 (L15's, but 3.1(d) from GSTR-2B), and from which GSTR-1 table each (GSTN's
# auto-population of GSTR-3B from GSTR-1, sales/tables.py's keys): B2B, B2C, deemed exports, notes, advances and section
# 52 supplies in 3.1(a), inter-state to an unregistered person, a composition dealer or a UIN holder also in 3.2; exports
# and SEZ in 3.1(b) (notes too); Table 8 in 3.1(c) / (e); reverse-charge supplies in 3.1(a) or (c); section 9(5) in 3.1.1.
FROM_GSTR1 = ("3.1a", "3.1b", "3.1c", "3.1e", "3.1.1", "3.2")
GSTR1_TABLES = {
	"4A": ("3.1a", "3.2"), "4B": ("3.1a", "3.1c"), "5": ("3.1a", "3.2"), "6A": ("3.1b",), "6B": ("3.1b",),
	"6C": ("3.1a",), "7": ("3.1a", "3.2"), "8": ("3.1c", "3.1e"), "9B": ("3.1a", "3.1b", "3.2"), "11A": ("3.1a", "3.2"),
	"11B": ("3.1a", "3.2"), "14-52": ("3.1a", "3.2"), "14-9-5": ("3.1.1",),
}  # fmt: skip


def _text(amounts: dict) -> str:
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b._heads_text(amounts)


def _json(value):
	if isinstance(value, str):
		try:
			return json.loads(value) if value else None
		except ValueError:
			return None
	return value


def _by_subcategory() -> dict:
	"""{India Compliance's GSTR-1 subcategory: the GSTR-3B tables GSTN fills from it}."""
	from accounts_intelligence.gst.sales import tables

	found = {}
	for key, table, _label, subcategories, _side in tables.TABLES:
		for subcategory in subcategories:
			found.setdefault(subcategory, set()).update(GSTR1_TABLES.get(key) or GSTR1_TABLES.get(table) or ())
	return found


def _gstr1_side(gstin: str, period: str) -> dict:
	"""What the period's GSTR-1 record (gstr1.compute: books against the filed return, once downloaded) tells L15:
	"s1" the GSTR-3B tables GSTN fills from a GSTR-1 table in which S1 raises a document of the period (its stored
	differing rows, as gstr1._s1 raises them; more rows than kept: every such table), "amendments" the net amendments of
	earlier periods in the filed return, "advances" 11A − 11B filed − books (each heads with taxable, or None)."""
	from accounts_intelligence.gst.liability import gstr3b
	from accounts_intelligence.gst.sales import gstr1

	side = {"s1": set(), "amendments": None, "advances": None}
	record = frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(gstin, period), ["status", "rows", "filed", "tables"],
								 as_dict=True)  # fmt: skip
	if not record:
		return side
	if record.status == gstr1.DIFFERS:
		data = _json(record.rows) or {}
		by_subcategory = _by_subcategory()
		for row in data.get("rows") or []:
			if row.get("subcategory") not in gstr1.HSN_SUBCATEGORIES:
				side["s1"] |= by_subcategory.get(row.get("subcategory"), set())
		if data.get("truncated"):
			side["s1"] |= set(FROM_GSTR1)
	filed = _json(record.filed)
	if isinstance(filed, dict) and filed.get("amendments"):
		side["amendments"] = gstr3b._th(filed["amendments"])
	advances, seen = gstr3b._th(None), False
	for entry in _json(record.tables) or []:
		if entry.get("key") in ("11A", "11B") and entry.get("filed") is not None and entry.get("difference"):
			add(advances, entry["difference"], 1 if entry["key"] == "11A" else -1)
			seen = True
	if seen and any(advances.values()):
		side["advances"] = advances
	return side


def _explained_31a(period: str, diff: dict, side: dict, tolerance: float) -> tuple[str, bool]:
	"""(what the period's filed GSTR-1 shows of 3.1(a)'s difference, whether its amendments alone are the whole of it)."""
	from accounts_intelligence.gst.liability import gstr3b

	parts = [(what, side[key]) for key, what in (
		("amendments", "net amendments of earlier periods' documents (GSTN adds them to 3.1(a); the books keep them in "
					   "their own periods)"),
		("advances", "advances received less adjusted (11A − 11B) filed apart from the books"),
	) if side[key]]  # fmt: skip
	if not parts:
		return "", False
	rest = dict(diff)
	for _what, amounts in parts:
		add(rest, amounts, -1)

	def within(values):
		return all(abs(flt(values.get(k))) < tolerance for k in gstr3b.KEYS)

	text = f" GSTR-1 {period} as filed shows " + "; ".join(f"{what}: {_text(amounts)}" for what, amounts in parts)
	text += (" — the whole difference is explained by them." if within(rest) else
			 f" — the rest, {_text(rest)}, is not accounted for by them.")  # fmt: skip
	amendments = side["amendments"]
	only_amendments = bool(amendments) and within({k: flt(diff.get(k)) - flt(amendments.get(k)) for k in gstr3b.KEYS})
	return text, only_amendments


def issues(gstin: str | None = None) -> list[dict]:
	"""L15 / L16 of each GSTIN's open period: GSTN's answer as kept against the books now, the GSTR-3B page's own
	comparison; worked out with the other areas' issues and cached with them (gst/cache.py)."""
	if not gst.enabled():
		return []
	out, tolerance = [], gst.tolerance()
	for g in gst.return_gstins(gstin):
		period = open_period(g)
		if not period:
			continue
		result = comparison(g, period)
		if not result:
			continue
		name = _name(g, period)
		when = get_datetime(result["received"]).strftime("%d %b %Y %H:%M") if result.get("received") else ""
		side = None
		for table in TABLES:
			value = result["tables"].get(table) or {}
			if value.get("state") != DIFFERS:
				continue
			diff = value["difference"]
			head = (f"GSTR-3B {period} of {g} (to file): {label(table)} in the books differs from GSTN's auto-populated "
					f"figure (GSTN − books, fetched {when}) — {_text(diff)}")  # fmt: skip
			common = {"reference_doctype": _doctype(), "reference_name": name, "document": table, "amounts": diff,
					  "table": table}  # fmt: skip
			if table in ITC:
				out.append(issue(
					"L16", g, period, f"{head}. GSTN fills it from GSTR-2B.",
					"GSTR-2B against the books: the GSTR-3B 4(A)(5) against GSTR-2B statement (Reconciliations) walks the "
					"difference document by document; claim, defer or reverse as it shows before filing, or explain it.",
					severity="amber", **common,
				))  # fmt: skip
				continue
			if table == "3.1d":
				out.append(issue(
					"L15", g, period, f"{head}. GSTN fills 3.1(d) from GSTR-2B (reverse-charge documents).",
					"3.1(d) stays editable: reverse charge on unregistered purchases and imports of services is not in "
					"GSTR-2B; check the reverse-charge bills before filing, or explain it.",
					severity="amber", **common,
				))  # fmt: skip
				continue
			side = side if side is not None else _gstr1_side(g, period)
			message, severity = f"{head}. GSTN fills it from GSTR-1 / 1A.", "red"
			action = ("Correct it through GSTR-1A before filing GSTR-3B: the auto-populated liability cannot be edited in "
					  "GSTR-3B from the periods GSTN has locked; check the GSTN advisory. If GSTR-1 is right, correct the "
					  "books.")  # fmt: skip
			if table == "3.1a":
				shown, explained = _explained_31a(period, diff, side, tolerance)
				message += shown
				if explained:
					severity = "amber"
					action = ("Nothing to correct through GSTR-1A for this: GSTN's 3.1(a) is the books' and the amendments "
							  "GSTR-1 reports; file it as GSTN fills it, or explain it.")  # fmt: skip
			if table in side["s1"]:
				severity = "amber"
				message += (f" GSTR-1 {period} as filed differs from the books in a table GSTN fills it from: raised "
							f"document by document as S1 (see S1), not again here.")  # fmt: skip
				action = (f"Work through S1 of GSTR-1 {period}: correct GSTR-1 through GSTR-1A before filing GSTR-3B, or "
						  "the books where GSTR-1 is right; this table follows.")  # fmt: skip
			out.append(issue("L15", g, period, message, action, severity=severity, **common))
	return out
