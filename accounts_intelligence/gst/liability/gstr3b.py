"""Every table of each GSTR-3B against the books (spec round 2, sections 2.6 and 4: L1, S3; D3 for a table that
cannot be read is in missing.py).

Books, per GSTIN and return period (a quarterly filer's quarter, named by its last month):
	3.1(a)-(e), 3.1.1, 3.2, 5   India Compliance's GSTR 3B Report, worked out by posting date and read with the
	                            same reader as the filed return (retsum.parse), so both sides use one key map
	4C                          the claim register (round 1's tieout.books: 4A - 4B + reclaims)
	6.1 tax payable             3.1(a) + 3.1(b) tax (other than reverse charge) and 3.1(d) tax (reverse charge)
	5.1                         interest and late fee due (interest.py)
Filed: the GSTR-3B the portal sent (GST Period filed_json, retsum.parse), with 5.1 / 6.1 typed by hand where the
portal's could not be read.

Each table: books, filed, filed - books (of the table's totals) and its state: ties, differs (a line differs by
the tolerance or more on its taxable value or a head; lines are compared one by one, so lines of opposite sign
never hide each other), unreadable (either side could not be had), na. The period's status:
	Not filed            India Compliance does not show the return filed: before its due date, or after it when its
	                     status was checked on or after the due date (gst/filing.py)
	Status not known     not shown filed after the due date, its status not checked since (no days late)
	Awaiting filed data  filed, its figures not here
	Differs              a table differs, or interest or late fee paid short
	Partly unreadable    no table differs but one could not be compared
	Ties                 every table ties
The books part of a period (India Compliance's report: the heavy part) is kept on its Accounts Intelligence GST
Return record ("GSTR-3B"); a Sales Invoice, Purchase Invoice or GST journal entry of the period marks it stale and
works it out again in the background. A stale or missing books part is worked out when that one period is asked
for (row_of, the period's close steps); a read of many (the periods list, issues, next actions) shows it "Not
worked out yet" and enqueues one deduplicated job per GSTIN that works them all out (compute_stale). Everything
else (filed tables, due date, interest, late fee) is read fresh every time: it is cheap.
"""

import calendar
import json

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import due, filing, periods, tieout
from accounts_intelligence.gst.liability import HEADS, RETURN_TYPE, add, issue, retsum, touches_gst, zero

DOCTYPE = "Accounts Intelligence GST Return"
TIES, DIFFERS, AWAITING, PARTLY, NOT_FILED = "Ties", "Differs", "Awaiting filed data", "Partly unreadable", "Not filed"
NOT_WORKED_OUT = "Not worked out yet"
UNKNOWN = filing.UNKNOWN
T_TIES, T_DIFFERS, T_UNREADABLE, T_NA = "ties", "differs", "unreadable", "na"
TABLES = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "4C", "5", "5.1", "6.1")
LABELS = {
	"3.1a": "3.1(a) Outward taxable supplies",
	"3.1b": "3.1(b) Zero-rated supplies",
	"3.1c": "3.1(c) Nil-rated and exempt supplies",
	"3.1d": "3.1(d) Inward supplies under reverse charge",
	"3.1e": "3.1(e) Non-GST supplies",
	"3.1.1": "3.1.1 Supplies through e-commerce operators",
	"3.2": "3.2 Inter-state supplies to unregistered, composition and UIN holders",
	"4C": "4(C) Net ITC available",
	"5": "5 Exempt, nil-rated and non-GST inward supplies",
	"5.1": "5.1 Interest and late fee",
	"6.1": "6.1 Payment of tax",
}
# L1: a filed table differs from the books. 4(C) is R13 (round 1's tie-out); 5.1 is L3 / L4 (interest.py).
L1_TABLES = tuple(t for t in TABLES if t not in ("4C", "5.1"))
BOOKS_TABLES = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "5")
KEYS = ("taxable", *HEADS)
QUARTERS = {3: "Jan - Mar", 6: "Apr - Jun", 9: "Jul - Sep", 12: "Oct - Dec"}
JOB = "accounts_intelligence.gst.liability.gstr3b.compute_job"
STALE_JOB = "accounts_intelligence.gst.liability.gstr3b.compute_stale"
CATEGORY_LABEL = {"unreg": "unregistered", "comp": "composition", "uin": "UIN holders"}


def name_of(gstin: str, period: str) -> str:
	return f"{RETURN_TYPE}-{gstin}-{period}"


def _today():
	return getdate()


def return_periods(gstin: str, day=None) -> list[str]:
	"""The GSTIN's GSTR-3B periods from the start period to the current one, oldest first (quarter ends for a
	quarterly filer); none for an input service distributor registration (round 3, R7: it files GSTR-6)."""
	if gst.is_isd(gstin):
		return []
	latest = periods.return_period(gstin, periods.period_of(day or _today()))
	# R14: from the start period, or the GSTIN's registration month when later
	found, period = [], periods.return_period(gstin, gst.first_period(gstin))
	while periods.key(period) <= periods.key(latest):
		found.append(period)
		period = periods.return_period(gstin, periods.shift(period, 1))
	return found


# ── books ───────────────────────────────────────────────────────────────────


def ic_report(gstin: str, period: str) -> dict:
	"""India Compliance's GSTR-3B of the books (its GSTR 3B Report, by posting date), worked out without saving the
	report: GSTN's JSON shape."""
	period = periods.return_period(gstin, period)
	month = int(period[:2])
	report = frappe.new_doc("GSTR 3B Report")
	report.update(
		{
			"company": gst.site_company(),
			"company_gstin": gstin,
			"year": period[2:],
			"month_or_quarter": QUARTERS[month] if periods.is_quarterly(gstin, period) else calendar.month_name[month],
			"filter_by": "Posting Date",
		}
	)
	report.get_data()
	return report.report_dict


def liability(tables: dict) -> dict | None:
	"""6.1 tax payable of the 3.1 tables: other than reverse charge (3.1(a) + 3.1(b)) and reverse charge (3.1(d))."""
	if any(tables.get(t) is None for t in ("3.1a", "3.1b", "3.1d")):
		return None
	other = add(add(zero(), tables["3.1a"]), tables["3.1b"])
	return {"other": other, "rcm": add(zero(), tables["3.1d"])}


def books(gstin: str, period: str) -> dict:
	"""The books' GSTR-3B of the period: {3.1a ... 5 (retsum shapes), "4": the register's Table 4 (tieout.books),
	"4D": {RUL, OTH} India Compliance's ineligible ITC rows, "6.1": {"liability": {other, rcm}}}."""
	period = periods.return_period(gstin, period)
	report = ic_report(gstin, period)
	parsed = retsum.parse(report)
	result = {table: parsed[table] for table in BOOKS_TABLES}
	result["4"] = tieout.books(gstin, period)
	ineligible = (report.get("itc_elg") or {}).get("itc_inelg") or []
	result["4D"] = {row["ty"]: tieout._gstn_heads(row) for row in ineligible if row.get("ty") in ("RUL", "OTH")}
	result["6.1"] = {"liability": liability(result)}
	return result


# ── filed ───────────────────────────────────────────────────────────────────


def filed_tables(raw, hand: dict | None) -> dict | None:
	"""The filed return's tables (retsum.parse, 5.1 / 6.1 typed by hand where unreadable); None without any."""
	if not raw and not hand:
		return None
	return retsum.with_hand(retsum.parse(raw) if raw else dict.fromkeys(retsum.TABLES), hand)


def _json(value):
	if isinstance(value, str):
		return json.loads(value) if value else None
	return value


# ── comparison ──────────────────────────────────────────────────────────────


def _th(values) -> dict:
	return {key: flt((values or {}).get(key), 2) for key in KEYS}


def _lines(table: str, tables: dict | None, dues: dict | None = None) -> dict | None:
	"""{line: heads + taxable} of a table on one side, or None when that side has no figure for it."""
	if tables is None:
		return None
	if table in ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e"):
		return None if tables.get(table) is None else {table: _th(tables[table])}
	if table == "3.1.1":
		value = tables.get("3.1.1")
		return None if value is None else {"(i)": _th(value["i"]), "(ii)": _th(value["ii"])}
	if table == "3.2":
		value = tables.get("3.2")
		if value is None:
			return None
		lines = {}
		for category, rows in value.items():
			for row in rows:
				line = lines.setdefault(f"{CATEGORY_LABEL.get(category, category)} {row['pos']}", _th(None))
				add(line, {"taxable": row["taxable"], "igst": row["igst"]})
		return lines
	if table == "4C":
		value = tables.get("4")
		return None if value is None else {"4C": _th(value["4C"])}
	if table == "5":
		value = tables.get("5")
		if value is None:
			return None
		return {
			f"{'GST' if kind == 'gst' else 'Non-GST'} {side}": _th({"taxable": value[kind][side]})
			for kind in ("gst", "nongst")
			for side in ("inter", "intra")
		}
	if table == "6.1":
		value = (tables.get("6.1") or {}).get("liability")
		return None if value is None else {"other than reverse charge": _th(value["other"]),
										   "reverse charge": _th(value["rcm"])}  # fmt: skip
	if table == "5.1":
		value = dues if dues is not None else tables.get("5.1")
		return None if value is None else {"interest": _th(value["interest"]), "late fee": _th(value["late_fee"])}
	raise KeyError(table)


def _sum(lines: dict) -> dict:
	total = _th(None)
	for line in lines.values():
		add(total, line)
	return total


def _minus(a: dict, b: dict) -> dict:
	return {key: flt(flt(a.get(key)) - flt(b.get(key)), 2) for key in KEYS}


def compare(books_lines: dict | None, filed_lines: dict | None, tolerance: float) -> tuple[dict, list]:
	"""(table, differing lines [(line, filed - books)]) of one table."""
	table = {
		"books": None if books_lines is None else _sum(books_lines),
		"filed": None if filed_lines is None else _sum(filed_lines),
		"difference": None,
		"state": T_UNREADABLE,
	}
	if books_lines is None or filed_lines is None:
		return table, []
	off = []
	for line in list(books_lines) + [line for line in filed_lines if line not in books_lines]:
		diff = _minus(filed_lines.get(line) or {}, books_lines.get(line) or {})
		if any(abs(diff[key]) >= tolerance for key in KEYS):
			off.append((line, diff))
	table["difference"] = _minus(table["filed"], table["books"])
	table["state"] = T_DIFFERS if off else T_TIES
	return table, off


def status_of(is_filed: bool, has_data: bool, tables: dict, dues: list) -> str:
	if not is_filed:
		return NOT_FILED
	if not has_data:
		return AWAITING
	# 5.1 is judged by interest and late fee paid against due (short or not), not by its own figures: the portal
	# may show there interest worked out for an earlier period
	states = {t["state"] for name, t in tables.items() if name != "5.1"}
	if T_DIFFERS in states or any(d and d.get("state") == "short" for d in dues):
		return DIFFERS
	if T_UNREADABLE in states or tables.get("5.1", {}).get("state") == T_UNREADABLE:
		return PARTLY
	return TIES


# ── one period ──────────────────────────────────────────────────────────────


def _dues(gstin, period, filed, due_on, filed_on, day):
	"""(interest, late fee, 5.1 books) of a filed period (interest.py)."""
	from accounts_intelligence.gst.liability import interest

	return interest.dues(gstin, period, filed, due_on, filed_on, day)


def work_out(gstin: str, period: str, books_tables: dict | None, raw, hand, day=None) -> tuple[dict, dict]:
	"""(the period's row, {table: differing lines}) from the books part (None when not had) and the filed data."""
	from accounts_intelligence.gst import views

	day = getdate(day) if day else _today()
	is_filed = periods.is_filed(gstin, period)
	filed_on = periods.filing_date(gstin, period) if is_filed else None
	due_on = due.gstr3b(gstin, period)
	end = filed_on if is_filed else day
	days_late = max(0, (getdate(end) - due_on).days) if end else None
	known = filing.is_known(gstin, RETURN_TYPE, period, due_on, is_filed, day)
	row = {
		"gstin": gstin,
		"state": views._state(gstin),
		"period": period,
		"filed": is_filed,
		"filing_date": str(filed_on) if filed_on else None,
		"due_date": str(due_on),
		"days_late": days_late if known else None,
		"status": NOT_FILED if known else UNKNOWN,
		"tables": {},
		"interest": None,
		"late_fee": None,
	}
	if not is_filed:
		return row, {}
	filed = filed_tables(raw, hand)
	interest, late_fee, dues_51 = _dues(gstin, period, filed, due_on, filed_on, day)
	tolerance = gst.tolerance()
	tables, off = {}, {}
	for table in TABLES:
		if table == "5.1":  # its books side is what is due, worked out from the filed return alone
			books_side = None if dues_51 is None else _lines(table, {}, dues_51)
		else:
			books_side = _lines(table, books_tables)
		tables[table], off[table] = compare(books_side, _lines(table, filed), tolerance)
	row.update(
		tables=tables,
		interest=interest,
		late_fee=late_fee,
		status=status_of(True, filed is not None, tables, [interest, late_fee]),
	)
	return row, off


# ── stored books ────────────────────────────────────────────────────────────


RECORD_FIELDS = ["name", "gstin", "period", "stale", "books", "hand_tables", "checked_on"]


def _load(gstins) -> dict:
	"""What reading every period of the GSTINs needs, in two queries: the GSTR-3B records and the filed returns."""
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			DOCTYPE, filters={"gstin": ["in", list(gstins)], "return_type": RETURN_TYPE}, fields=RECORD_FIELDS
		)
	}
	raws = {
		(r.gstin, r.period): r.filed_json
		for r in frappe.get_all(
			tieout.DOCTYPE, filters={"gstin": ["in", list(gstins)]}, fields=["gstin", "period", "filed_json"]
		)
	}
	return {"records": records, "raws": raws}


def _fresh(record):
	return _json(record.books) if record and record.books and not record.stale else None


def _row(gstin, period, data, day=None, compute=False) -> tuple[dict, dict]:
	"""The period's row and differing lines, the books part from its record when fresh. A filed period with filed
	figures whose books part is stale or missing is worked out now when asked for (compute); otherwise it is "Not
	worked out yet" (no tables) and the GSTIN's background job is enqueued (_schedule)."""
	record = data["records"].get((gstin, period))
	raw = data["raws"].get((gstin, period))
	hand = _json(record.hand_tables) if record else None
	stored = _fresh(record)
	checked_on = record.checked_on if stored is not None else None
	waiting = False
	if stored is None and (raw or hand) and periods.is_filed(gstin, period):
		if compute:
			stored, checked_on = books(gstin, period), now_datetime()
		else:
			record = _schedule(gstin, data).get((gstin, period))
			stored = _fresh(record)
			checked_on = record.checked_on if stored is not None else None
			waiting = stored is None
	row, off = work_out(gstin, period, stored, raw, hand, day)
	if waiting:
		row.update(status=NOT_WORKED_OUT, tables={})
		off = {}
	row["checked_on"] = str(checked_on) if checked_on else None
	return row, off


def _schedule(gstin, data) -> dict:
	"""Enqueue the GSTIN's job that works out every stale books part, once per read (deduplicated by RQ across
	reads). Returns the records: read again when the job ran at once (in tests, as mark_stale's)."""
	scheduled = data.setdefault("scheduled", set())
	if gstin not in scheduled:
		scheduled.add(gstin)
		now = bool(frappe.flags.in_test)
		options = {} if now else {"deduplicate": True, "job_id": f"ai-gstr3b-stale-{gstin}"}
		frappe.enqueue(STALE_JOB, queue="long", timeout=3600, now=now, gstin=gstin, **options)
		if now:
			data["records"].update(_load([gstin])["records"])
	return data["records"]


def compute_stale(gstin: str):
	"""Background (one per GSTIN, deduplicated): work out the books part of every filed period with filed figures
	whose part is stale or missing, each on its own (one that fails is logged and the others go on)."""
	with periods.cached():
		data = _load([gstin])
		wanted = [
			p
			for p in return_periods(gstin)
			if _fresh(data["records"].get((gstin, p))) is None
			and (
				data["raws"].get((gstin, p))
				or _json((data["records"].get((gstin, p)) or {}).get("hand_tables"))
			)
			and periods.is_filed(gstin, p)
		]
	for period in wanted:
		frappe.db.savepoint("ai_gstr3b_stale")
		try:
			compute(gstin, period)
		except Exception:
			frappe.db.rollback(save_point="ai_gstr3b_stale")
			frappe.log_error(
				title=f"Accounts Intelligence: GSTR-3B {period} of {gstin} could not be worked out"
			)


def periods_list(gstin: str | None = None) -> list[dict]:
	"""Every GSTR-3B period of the company's GSTINs (or one) from the start period, newest first."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return []
	rows = []
	with periods.cached():
		data, day = _load(gstins), _today()
		for g in gstins:
			rows += [_row(g, p, data, day)[0] for p in return_periods(g, day)]
	rows.sort(key=lambda r: r["gstin"])
	rows.sort(key=lambda r: periods.key(r["period"]), reverse=True)
	return rows


def stored_statuses(wanted) -> dict:
	"""{(gstin, return period): status} of the wanted GSTR-3B periods (those from the start period to the open one; any
	other is left out), read from what is stored and nothing worked out (the group sync): Not filed while India
	Compliance does not show the return filed; else the period's record status while it is fresh (not stale, worked out
	after its filed figures were last fetched, and not "Awaiting filed data" once figures are here); else Not worked out
	yet when the filed figures (or tables typed by hand) are here, Awaiting filed data when they are not."""
	wanted = {(g, p) for g, p in wanted or () if g and periods.is_valid(p)}
	if not wanted:
		return {}
	gstins, months = list({g for g, _p in wanted}), list({p for _g, p in wanted})
	filters = {"gstin": ["in", gstins], "period": ["in", months]}
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			DOCTYPE, filters={**filters, "return_type": RETURN_TYPE},
			fields=["gstin", "period", "status", "stale", "checked_on", "hand_tables"],
		)
	}  # fmt: skip
	fetched = {
		(r.gstin, r.period): r.last_fetch
		for r in frappe.get_all(tieout.DOCTYPE, filters=filters, fields=["gstin", "period", "last_fetch"])
	}
	with_figures = {
		(r.gstin, r.period)
		for r in frappe.get_all(
			tieout.DOCTYPE, filters={**filters, "filed_json": ["is", "set"]}, fields=["gstin", "period"]
		)
	}
	out, day = {}, _today()
	with periods.cached():
		for gstin in gstins:
			for period in return_periods(gstin, day):
				if (gstin, period) not in wanted:
					continue
				if not periods.is_filed(gstin, period):
					known = filing.is_known(gstin, RETURN_TYPE, period, due.gstr3b(gstin, period), False, day)
					out[(gstin, period)] = NOT_FILED if known else UNKNOWN
					continue
				record, fetch = records.get((gstin, period)), fetched.get((gstin, period))
				figures = (gstin, period) in with_figures or bool(record and _json(record.hand_tables))
				fresh = (
					record
					and not record.stale
					and record.status
					and record.checked_on
					and not (fetch and get_datetime(fetch) > get_datetime(record.checked_on))
					and not (record.status == AWAITING and figures)
				)
				out[(gstin, period)] = record.status if fresh else (NOT_WORKED_OUT if figures else AWAITING)
	return out


def row_of(gstin: str, period: str) -> dict:
	"""One period's row, its books part worked out now when stale or missing (the period asked for)."""
	period = periods.return_period(gstin, period)
	with periods.cached():
		return _row(gstin, period, _load([gstin]), compute=True)[0]


# ── compute and store ───────────────────────────────────────────────────────


def compute(gstin: str, period: str, save: bool = True) -> dict:
	"""Work out the books part of a filed period and store it with the period's row (save=False: only return the
	row). A period not filed is worked out but never stored: its books change until it is filed."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	started = now_datetime()
	period = periods.return_period(gstin, period)
	figures = books(gstin, period)
	name = name_of(gstin, period)
	record = frappe.db.get_value(DOCTYPE, name, ["hand_tables"], as_dict=True)
	raw = frappe.db.get_value(tieout.DOCTYPE, tieout.name_of(gstin, period), "filed_json")
	row, _off = work_out(gstin, period, figures, raw, _json(record.hand_tables) if record else None)
	row["checked_on"] = str(started)
	if save and row["filed"]:
		_store(gstin, period, figures, row, started)
	return row


def _dumps(value):
	return None if value is None else json.dumps(value, default=str)


def _store(gstin, period, figures, row, started):
	values = {
		"status": row["status"],
		"due_date": row["due_date"],
		"filing_date": row["filing_date"],
		"days_late": row["days_late"],
		"books": _dumps(figures),
		"tables": _dumps(row["tables"]),
		"interest": _dumps(row["interest"]),
		"late_fee": _dumps(row["late_fee"]),
		"checked_on": started,
		"stale": 0,
	}
	name = name_of(gstin, period)
	current = frappe.db.get_value(DOCTYPE, name, ["stale", "modified"], as_dict=True)
	if current:
		# a document changed while this ran: the record stays stale, to be worked out again
		if current.stale and get_datetime(current.modified) > get_datetime(started):
			values["stale"] = 1
		doc = frappe.get_doc(DOCTYPE, name)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc(
			{"doctype": DOCTYPE, "gstin": gstin, "return_type": RETURN_TYPE, "period": period, **values}
		).insert(ignore_permissions=True)


def compute_job(gstin: str, period: str):
	compute(gstin, period)


def _stub(gstin: str, period: str):
	"""A stale record of a filed period not worked out yet: explanations and hand-typed tables have a record to
	point to, and the next read or daily run works it out."""
	frappe.get_doc(
		{"doctype": DOCTYPE, "gstin": gstin, "return_type": RETURN_TYPE, "period": period, "stale": 1}
	).insert(ignore_permissions=True, ignore_if_duplicate=True)


_touches_gst = touches_gst


def mark_stale(doc, method=None):
	"""A Sales Invoice, Purchase Invoice or GST journal entry submitted, cancelled or changed: the books part of its
	filed GSTR-3B period is stale and worked out again in the background. A GST journal entry with no Company GSTIN
	changes a return it cannot be told: every GSTIN's period is (the lock block refuses it on any of them)."""
	if not gst.enabled() or doc.get("is_opening") == "Yes" or not doc.get("posting_date"):
		return
	own = gst.company_gstins(gst.site_company())
	gstin = doc.get("company_gstin")
	if doc.doctype == "Journal Entry":
		if doc.get("company") != gst.site_company() or not touches_gst(doc):
			return
		gstins = [gstin] if gstin else own
	else:
		gstins = [gstin]
	marks = [(g, doc.posting_date) for g in gstins]
	if method == "on_update_after_submit" and (old := gst.moved_from(doc)):
		marks += [(g, old[0]) for g in ([old[1]] if old[1] else own)]  # the period it left changed too
	for g, posting_date in marks:
		if g and g in own:
			_mark_stale(g, posting_date)


def _mark_stale(gstin: str, posting_date):
	month = periods.period_of(posting_date)
	if periods.key(month) < periods.key(gst.start_period()):
		return
	period = periods.return_period(gstin, month)
	if not periods.is_filed(gstin, period):
		return  # an open period is worked out when read; nothing of it is stored
	name = name_of(gstin, period)
	if frappe.db.exists(DOCTYPE, name):
		frappe.db.set_value(DOCTYPE, name, "stale", 1)
	else:
		_stub(gstin, period)
	now = bool(frappe.flags.in_test)
	options = {} if now else {"deduplicate": True, "job_id": f"ai-gstr3b-{gstin}-{period}", "enqueue_after_commit": True}
	frappe.enqueue(JOB, queue="long", timeout=1800, now=now, gstin=gstin, period=period, **options)


def after_tieout(gstin: str, period: str, table4: dict):
	"""Round 1 worked the period's Table 4 out again (tieout.check): keep the register's Table 4 in the stored books
	part, or make the period's record when it has none."""
	name = name_of(gstin, period)
	record = frappe.db.get_value(DOCTYPE, name, ["books"], as_dict=True)
	if not record:
		_stub(gstin, period)
		return
	figures = _json(record.books)
	if figures and figures.get("4") != json.loads(_dumps(table4)):
		figures["4"] = table4
		frappe.db.set_value(DOCTYPE, name, "books", _dumps(figures))


def due_for_compute(gstin: str) -> list[str]:
	"""Filed periods to work out again: never worked out, stale, and the latest two filed."""
	records = {
		r.period: r
		for r in frappe.get_all(
			DOCTYPE, filters={"gstin": gstin, "return_type": RETURN_TYPE}, fields=["period", "stale", "books"]
		)
	}
	filed = [p for p in return_periods(gstin) if periods.is_filed(gstin, p)]
	latest = set(filed[-2:])
	return [p for p in filed if p not in records or records[p].stale or not records[p].books or p in latest]


def scheduled_compute():
	"""Daily: each GSTIN's filed GSTR-3B periods that need it, each on its own."""
	if not gst.enabled():
		return
	for gstin in gst.return_gstins():
		with periods.cached():
			wanted = due_for_compute(gstin)
		for period in wanted:
			try:
				compute(gstin, period)
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				frappe.log_error(title=f"Accounts Intelligence: GSTR-3B {period} of {gstin} could not be worked out")


# ── what cannot be read (D3, missing.py) ────────────────────────────────────


def unreadable_tables(raw, hand) -> list[str]:
	"""The tables of a filed return the portal's data (and what was typed by hand) cannot give."""
	filed = filed_tables(raw, hand)
	if filed is None:
		return []
	return [table for table in retsum.TABLES if filed.get(table) is None]


# ── issues L1, S3 ───────────────────────────────────────────────────────────


def _heads_text(amounts: dict, keys=KEYS) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	label = {"taxable": "taxable value", **HEAD_LABEL}
	return ", ".join(f"{label[k]} {gst.money(flt(amounts.get(k)))}" for k in keys if flt(amounts.get(k)))


def _reference(record_names: set, gstin: str, period: str) -> tuple[str, str]:
	name = name_of(gstin, period)
	if name in record_names:
		return DOCTYPE, name
	return tieout.DOCTYPE, tieout.name_of(gstin, period)


def filed_rows(gstins) -> list[tuple[str, str, dict, dict]]:
	"""[(gstin, period, row, differing lines)] of every filed period with filed figures, from the start period."""
	found = []
	with periods.cached():
		data, day = _load(gstins), _today()
		start = periods.key(gst.start_period())
		for gstin in gstins:
			for period in sorted(periods.filed_periods(gstin), key=periods.key):
				if not periods.is_valid(period) or periods.key(period) < start:
					continue
				if periods.return_period(gstin, period) != period:
					continue
				row, off = _row(gstin, period, data, day)
				if row["status"] not in (NOT_FILED, UNKNOWN, AWAITING):
					found.append((gstin, period, row, off))
	return found


def _l1(gstin, period, row, off, reference) -> list[dict]:
	out = []
	for table in L1_TABLES:
		lines = off.get(table) or []
		if not lines:
			continue
		if len(lines) == 1:
			amounts = lines[0][1]
		else:
			amounts = {key: flt(sum(abs(diff[key]) for _line, diff in lines), 2) for key in KEYS}
		detail = "; ".join(f"{line}: {_heads_text(diff)}" for line, diff in lines[:5])
		if len(lines) > 5:
			detail += f"; and {len(lines) - 5} more"
		out.append(
			issue(
				"L1", gstin, period,
				f"GSTR-3B {period} of {gstin}: {LABELS[table]} filed differs from the books (filed − books) — {detail}.",
				"Report the difference in the next GSTR-3B (or correct the books if the filed figure is right), or "
				"explain it.",
				section="earlier", reference_doctype=reference[0], reference_name=reference[1], document=table,
				amounts=amounts, table=table,
			)
		)  # fmt: skip
	return out


def _gstr1_filed(gstins) -> dict:
	"""{(gstin, period): GSTR-1 filed tax per head, its amendments included} of the stored GSTR-1 records."""
	from accounts_intelligence.gst.sales import gstr1

	found = {}
	for record in frappe.get_all(
		DOCTYPE,
		filters={"gstin": ["in", list(gstins)], "return_type": gstr1.RETURN_TYPE, "filed": ["is", "set"]},
		fields=["gstin", "period", "filed"],
	):
		filed = _json(record.filed)
		if not filed:
			continue
		heads = add(zero(), filed)
		add(heads, filed.get("amendments"))
		found[(record.gstin, record.period)] = heads
	return found


def _s3(gstin, period, row, gstr1_filed, reference) -> list[dict]:
	"""S3: the GSTR-1 filed tax ≠ 3.1(a) + 3.1(b) filed tax, per head, when both are here."""
	gstr1_heads = gstr1_filed.get((gstin, period))
	tables = row["tables"]
	if gstr1_heads is None or any(tables[t]["filed"] is None for t in ("3.1a", "3.1b")):
		return []
	gstr3b_heads = add(add(zero(), tables["3.1a"]["filed"]), tables["3.1b"]["filed"])
	diff = {h: flt(gstr3b_heads[h] - gstr1_heads[h], 2) for h in HEADS}
	if not any(abs(diff[h]) >= gst.tolerance() for h in HEADS):
		return []
	return [
		issue(
			"S3", gstin, period,
			f"GSTR-3B {period} of {gstin}: 3.1(a) + 3.1(b) tax filed differs from the GSTR-1 filed tax (GSTR-3B − "
			f"GSTR-1) — {_heads_text(diff, HEADS)}.",
			"Find the supplies reported in one return and not the other; the next GSTR-3B (or a GSTR-1 amendment) "
			"evens them out.",
			section="earlier", reference_doctype=reference[0], reference_name=reference[1], amounts=diff,
		)
	]  # fmt: skip


def issues(gstin: str | None = None) -> list[dict]:
	"""L1, S3, L3 and L4 of the company's GSTINs (or one), in one pass over the filed periods."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	names = set(
		frappe.get_all(DOCTYPE, filters={"gstin": ["in", gstins], "return_type": RETURN_TYPE}, pluck="name")
	)
	gstr1_filed = _gstr1_filed(gstins)
	out = []
	from accounts_intelligence.gst.liability import interest

	for g, period, row, off in filed_rows(gstins):
		reference = _reference(names, g, period)
		if row["status"] != NOT_WORKED_OUT:  # its tables come with the background job
			out += _l1(g, period, row, off, reference)
			out += _s3(g, period, row, gstr1_filed, reference)
		out += interest.issues_of(g, period, row, reference)
	return out


# ── typed by hand ───────────────────────────────────────────────────────────


def set_hand_tables(gstin: str, period: str, tables: dict) -> dict:
	"""Store 5.1 / 6.1 typed from the filed return, each only where the portal's data cannot give it. Returns the
	period's row."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	period = periods.return_period(gstin, period)
	if not periods.is_filed(gstin, period):
		frappe.throw(_("GSTR-3B {0} of {1} is not filed: there is no filed return to type from.").format(period, gstin))
	if not isinstance(tables, dict) or not tables or set(tables) - set(retsum.HAND_TABLES):
		frappe.throw(_("Only tables 5.1 and 6.1 can be typed by hand."))
	raw = frappe.db.get_value(tieout.DOCTYPE, tieout.name_of(gstin, period), "filed_json")
	from_portal = retsum.parse(raw) if raw else {}
	checked = {}
	for table, value in tables.items():
		if from_portal.get(table) is not None:
			frappe.throw(
				_("Table {0} of GSTR-3B {1} came from the portal; it cannot be replaced by hand.").format(table, period)
			)
		try:
			checked[table] = retsum.hand_table(table, value)
		except retsum.Unreadable:
			frappe.throw(_("Table {0}: every figure must be a number.").format(table))
		wrong = retsum.credit_not_allowed(checked[table]["itc"]) if table == "6.1" else []
		if wrong:
			from accounts_intelligence.gst.red import HEAD_LABEL

			cells = ", ".join(f"{HEAD_LABEL[credit]} credit used against {HEAD_LABEL[tax]}" for credit, tax in wrong)
			frappe.throw(
				_("Table 6.1: {0} — no return has it (section 49(5)). Type each credit on its own row and the tax it "
				  "paid in its column.").format(cells)
			)  # fmt: skip
	name = name_of(gstin, period)
	if not frappe.db.exists(DOCTYPE, name):
		_stub(gstin, period)
	doc = frappe.get_doc(DOCTYPE, name)
	hand = _json(doc.hand_tables) or {}
	hand.update(checked)
	doc.hand_tables = _dumps(hand)
	doc.save(ignore_permissions=True)
	return row_of(gstin, period)


# ── figures to file ─────────────────────────────────────────────────────────


def use_credit(liability: dict, credit: dict) -> tuple[dict, dict]:
	"""({credit head: heads it pays}, liability left for cash) by CGST Act section 49(5) and rule 88A: IGST credit
	first against IGST, and what is left of it used up against CGST and SGST (first where their own credit falls
	short, so the least cash is paid); then CGST credit against CGST, then IGST; SGST credit against SGST, then
	IGST; cess credit against cess only. CGST and SGST credit never pay each other."""
	left = {h: max(flt(liability[h]), 0.0) for h in HEADS}
	have = {h: max(flt(credit[h]), 0.0) for h in HEADS}
	use = {h: zero() for h in HEADS}

	def pay(source, target, cap=None):
		amount = min(have[source], left[target], left[target] if cap is None else max(cap, 0.0))
		amount = flt(amount, 2)
		if amount > 0:
			have[source] = flt(have[source] - amount, 2)
			left[target] = flt(left[target] - amount, 2)
			use[source][target] = flt(use[source][target] + amount, 2)

	pay("igst", "igst")
	pay("igst", "cgst", left["cgst"] - have["cgst"])  # the part CGST credit cannot pay
	pay("igst", "sgst", left["sgst"] - have["sgst"])
	pay("igst", "cgst")  # IGST credit is used up before any other (rule 88A)
	pay("igst", "sgst")
	pay("cgst", "cgst")
	pay("cgst", "igst")
	pay("sgst", "sgst")
	pay("sgst", "igst")
	pay("cess", "cess")
	return use, left


def _last_closing(gstin: str, period: str) -> tuple[dict | None, str | None]:
	"""(the credit ledger's closing after the last filed return before period, that return), when the opening is
	entered and every closing is known; (None, why) otherwise."""
	from accounts_intelligence.gst.liability import ledger

	start = ledger.opening(gstin)
	if start is None:
		return None, "the credit ledger's opening is not entered (Credit ledger page)"
	rows = [r for r in ledger.credit_ledger(gstin)["rows"] if periods.key(r["period"]) < periods.key(period)]
	if not rows:
		return start, None
	if rows[-1]["closing"] is None:
		return None, f"the credit ledger cannot be rebuilt up to {rows[-1]['period']} (a filed return cannot be read)"
	return rows[-1]["closing"], None


def warnings(gstin: str, period: str) -> list[dict]:
	"""What the return of period would leave out, above its figures to file (round 3): reversals due to book in it
	(close step 6's: due in it, or in a filed / locked return before it), bills ready for it and not claimed, bills
	missed in a filed return that can be claimed late in it. Each {text, link}."""
	from accounts_intelligence.gst import cache, close

	own = {"gstin": gstin, "period": period}
	found = []
	reversals = [r for r in close._reversals(gstin, cache.issues(gstin)) if r["period"] == period]
	if reversals:
		codes = ", ".join(sorted({r["code"] for r in reversals}))
		amount = sum(flt(r["amounts"].get(h)) for r in reversals for h in HEADS)
		found.append({
			"text": f"{close._plural(len(reversals), 'reversal')} to book in this return ({codes}): {gst.money(amount)}.",
			"link": {"page": "reversals", "params": {**own, "state": "due"}},
		})  # fmt: skip
	rows = cache.claims("Unclaimed", gstin)["rows"]
	ready = [r for r in rows if r["ready_kind"] == "open" and r["ready_for"] == period]
	if ready:
		itc = sum(flt(r[h]) for r in ready for h in HEADS)
		verb = "is" if len(ready) == 1 else "are"
		found.append({
			"text": f"{close._plural(len(ready), 'bill')} ready for this return {verb} not claimed: ITC {gst.money(itc)}.",
			"link": {"page": "claims", "params": {**own, "tab": "ready", "to": period}},
		})  # fmt: skip
	missed = [r for r in rows if r["ready_kind"] == "filed" and r["late_ok"] and r["late_period"] == period]
	if missed:
		found.append({
			"text": f"{close._plural(len(missed), 'bill')} missed in a filed return can be claimed late in this return.",
			"link": {"page": "claims", "params": {**own, "tab": "missed", "to": period}},
		})  # fmt: skip
	return found


def prepare(gstin: str, period: str, with_warnings: bool = False) -> dict:
	"""The figures to file for the GSTIN's GSTR-3B of period: 3.1, 3.1.1, 3.2 and 5 from the books (India
	Compliance's report by posting date), Table 4 from the claim register, 6.1 from them; with_warnings: what the
	return would leave out (warnings)."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	period = periods.return_period(gstin, period)
	with periods.cached():
		figures = books(gstin, period)
		closing, why = _last_closing(gstin, period)
		unfiled = [p for p in return_periods(gstin) if periods.key(p) < periods.key(period) and not periods.is_filed(gstin, p)]
	notes = [
		"3.1, 3.1.1, 3.2 and 5: India Compliance's GSTR-3B report of the books, by posting date.",
		"4: the claim register — bills claimed in this period, ITC reversal and reclaim journal entries posted in it.",
	]
	t31 = {key: _th(figures[table]) for key, table in (("a", "3.1a"), ("b", "3.1b"), ("d", "3.1d"))}
	t31["c"] = {"taxable": flt(figures["3.1c"]["taxable"], 2)}
	t31["e"] = {"taxable": flt(figures["3.1e"]["taxable"], 2)}
	table4 = figures["4"]
	reclaim = table4["reclaim"]
	available = {ty: dict(values) for ty, values in table4["4A"].items()}
	add(available["OTH"], reclaim)
	if any(flt(reclaim[h]) for h in HEADS):
		notes.append(
			"4(A)(5) includes ITC reclaimed this period (" + _heads_text(reclaim, HEADS) + "), shown again in 4(D)(1)."
		)
	ineligible = figures.get("4D") or {}
	liability = figures["6.1"]["liability"]
	credit = dict(table4["4C"])
	if closing is not None:
		credit = add(dict(credit), closing)
		notes.append("Credit available: the credit ledger's balance before this return (Credit ledger page) and 4(C).")
	else:
		notes.append(f"Credit available is this return's 4(C) only: {why}.")
	if unfiled:
		notes.append(
			f"GSTR-3B {', '.join(unfiled)} not filed: their tax and credit are not in the credit ledger used here."
		)
	use, cash = use_credit(liability["other"], credit)
	notes.append(
		"Credit used in the order of section 49(5) and rule 88A (IGST credit first and used up, the least cash); "
		"reverse-charge tax is paid in cash only."
	)
	return {
		"gstin": gstin,
		"period": period,
		"3.1": t31,
		"3.1.1": figures["3.1.1"],
		"3.2": figures["3.2"],
		"4": {
			"A": available,
			"B": table4["4B"],
			"C": table4["4C"],
			"D": {"RUL": dict(reclaim), "OTH": {h: flt(ineligible.get("OTH", {}).get(h), 2) for h in HEADS}},
		},
		"5": figures["5"],
		"6.1": {
			"liability": liability,
			"itc_available": credit,
			"itc_use": use,
			"cash": {"other": cash, "rcm": dict(liability["rcm"])},
		},
		"notes": notes,
		**({"warnings": warnings(gstin, period)} if with_warnings else {}),
	}
