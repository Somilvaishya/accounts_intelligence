"""GSTN's auto-populated GSTR-3B of the open period against the books' (P1-6): the liability GSTN fills from GSTR-1 / 1A
(3.1(a), (b), (c), (e), 3.1.1, 3.2; 3.1(d) from GSTR-2B) and the ITC it fills from GSTR-2B (4(A)(1), (3), (4), (5)).

Since 2025 GSTN locks the auto-populated liability for the periods its advisories name: a books figure that differs can
then be put right only through GSTR-1A before GSTR-3B is filed. So before filing, each table is compared:
	L15  a liability table differs (red: correct it through GSTR-1A before filing; 3.1(d), which GSTN fills from
	     GSTR-2B and leaves editable, amber)
	L16  an ITC row differs (amber: GSTR-2B against the books; the 4(A)(5) against GSTR-2B statement walks it)

Fetched with the pull (pull.py: behind "Pull from GST Portal" and a valid portal session; never more than once in
AUTOLIAB_HOURS) for the open period: the latest return period whose months have ended, while it is not filed. India
Compliance's GSTR3bAPI.get_itc_liab_data (GSTN action AUTOLIAB) is the call, the same on India Compliance 16.10 and 16.12;
India Compliance itself never calls it. The answer is kept as received on the period's GSTR-3B record (Accounts
Intelligence GST Return: autoliab) with the comparison worked out when it came (autoliab_tables, read by the issues).

GSTN does not publish AUTOLIAB's answer here, so it is read in the shapes known and nothing else: GSTN's
auto-population keys (r3bautopop / liabitc: sup_details.osup_3_1a ... isup_3_1d, eco_dtls, inter_sup.osup_unreg_3_2 ...,
elgitc.itc4a1 ... itc4a5, each figure as it is or under "subtotal") or RETSUM's own keys (sup_details.osup_det ...,
itc_elg.itc_avl). A table not in the answer, or not numbers, cannot be read (None), never zero; an answer in neither
shape is "unreadable" whole. One live call confirms the shape.
"""

import json

import frappe
from frappe.utils import add_to_date, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, tieout
from accounts_intelligence.gst.liability import HEADS, RETURN_TYPE, issue, retsum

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


def _subtotal(value):
	return value.get("subtotal") if isinstance(value, dict) and "subtotal" in value else value


def _figure(value, heads=True) -> dict | None:
	"""{taxable, heads} of one figure (as it is or under "subtotal"); None when not there or not numbers."""
	value = _subtotal(value)
	if not isinstance(value, dict):
		return None
	try:
		return retsum._taxable_heads(value, heads)
	except retsum.Unreadable:
		return None


def _heads_of(value) -> dict | None:
	figure = _figure(value)
	return None if figure is None else {h: figure[h] for h in HEADS}


def _rows_32(value) -> list | None:
	value = _subtotal(value)
	if isinstance(value, dict):
		value = value.get("det")
	if value is None:
		return []
	if not isinstance(value, list):
		return None
	try:
		return [{"pos": retsum._pos(r.get("pos")), "taxable": retsum._num(r.get("txval")), "igst": retsum._num(r.get("iamt"))}
				for r in value if isinstance(r, dict)]  # fmt: skip
	except retsum.Unreadable:
		return None


def _autopop(container, sup) -> dict:
	result = {table: None if sup.get(key) is None else _figure(sup.get(key), table not in retsum.TAXABLE_ONLY)
			  for table, key in AUTOPOP_31.items()}  # fmt: skip
	eco = retsum._find(container, "eco_dtls")
	if isinstance(eco, dict):
		i, ii = _figure(eco.get("eco_sup")), _figure(eco.get("eco_reg_sup"), heads=False)
		result["3.1.1"] = None if i is None or ii is None else {"i": i, "ii": ii}
	else:
		result["3.1.1"] = None
	inter = retsum._find(container, "inter_sup")
	if isinstance(inter, dict):
		rows = {category: _rows_32(inter.get(key)) for category, key in AUTOPOP_32.items()}
		result["3.2"] = None if any(v is None for v in rows.values()) else rows
	else:
		result["3.2"] = None
	itc = retsum._find(container, "elgitc")
	for table, key in AUTOPOP_4A.items():
		result[table] = _heads_of(itc.get(key)) if isinstance(itc, dict) and itc.get(key) is not None else None
	return result


def _retsum_like(container) -> dict:
	parsed = retsum.parse(container)
	result = {table: parsed[table] for table in LIABILITY}
	four = tieout.parse_filed(container) if retsum._find(container, "itc_elg") is not None else None
	for table, row in ROW_4A.items():
		result[table] = None if four is None else four["4A"][row]
	return result


def parse(raw) -> dict:
	"""{table: figures | None for TABLES, "shape": "autopop" | "retsum" | None} of an AUTOLIAB answer: 3.1a-e
	{taxable, heads}, 3.1.1 {i, ii}, 3.2 {unreg, comp, uin: [{pos, taxable, igst}]} as retsum.parse reads them, 4(A) rows
	heads."""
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
		return {**_autopop(container, sup if isinstance(sup, dict) else {}), "shape": "autopop"}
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
	"""Keep the answer as received on the period's GSTR-3B record, with the comparison worked out now (for the issues)."""
	from accounts_intelligence.gst.liability import gstr3b

	name = _record(gstin, period)
	raw = data if isinstance(data, str) else json.dumps(data, default=str)
	tables = work_out(raw, gstr3b.books(gstin, period))
	frappe.db.set_value(_doctype(), name, {"autoliab": raw, "autoliab_received": now_datetime(),
										   "autoliab_tables": json.dumps(tables, default=str)})  # fmt: skip


# ── issues L15, L16 ─────────────────────────────────────────────────────────


def _text(amounts: dict) -> str:
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b._heads_text(amounts)


def issues(gstin: str | None = None) -> list[dict]:
	"""L15 / L16 of each GSTIN's open period, from the comparison kept when GSTN's figures were fetched."""
	if not gst.enabled():
		return []
	out = []
	for g in gst.return_gstins(gstin):
		period = open_period(g)
		if not period:
			continue
		record = frappe.db.get_value(_doctype(), _name(g, period), ["name", "autoliab_tables", "autoliab_received"],
									 as_dict=True)  # fmt: skip
		kept = json.loads(record.autoliab_tables) if record and record.autoliab_tables else None
		if not kept:
			continue
		when = get_datetime(record.autoliab_received).strftime("%d %b %Y %H:%M") if record.autoliab_received else ""
		for table in TABLES:
			value = kept["tables"].get(table) or {}
			if value.get("state") != DIFFERS:
				continue
			diff = value["difference"]
			head = (f"GSTR-3B {period} of {g} (to file): {label(table)} in the books differs from GSTN's auto-populated "
					f"figure (GSTN − books, fetched {when}) — {_text(diff)}")  # fmt: skip
			if table in ITC:
				out.append(issue(
					"L16", g, period, f"{head}. GSTN fills it from GSTR-2B.",
					"GSTR-2B against the books: the GSTR-3B 4(A)(5) against GSTR-2B statement (Reconciliations) walks the "
					"difference document by document; claim, defer or reverse as it shows before filing, or explain it.",
					severity="amber", reference_doctype=_doctype(), reference_name=record.name, document=table,
					amounts=diff, table=table,
				))  # fmt: skip
			elif table == "3.1d":
				out.append(issue(
					"L15", g, period, f"{head}. GSTN fills 3.1(d) from GSTR-2B (reverse-charge documents).",
					"3.1(d) stays editable: reverse charge on unregistered purchases and imports of services is not in "
					"GSTR-2B; check the reverse-charge bills before filing, or explain it.",
					severity="amber", reference_doctype=_doctype(), reference_name=record.name, document=table,
					amounts=diff, table=table,
				))  # fmt: skip
			else:
				out.append(issue(
					"L15", g, period, f"{head}. GSTN fills it from GSTR-1 / 1A.",
					"Correct it through GSTR-1A before filing GSTR-3B: the auto-populated liability cannot be edited in "
					"GSTR-3B from the periods GSTN has locked; check the GSTN advisory. If GSTR-1 is right, correct the "
					"books.",
					severity="red", reference_doctype=_doctype(), reference_name=record.name, document=table,
					amounts=diff, table=table,
				))  # fmt: skip
	return out

