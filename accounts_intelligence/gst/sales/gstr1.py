"""GSTR-1 books against the filed return (spec round 2, sections 2.5 and 4: S1, S2, S4; D9 is in missing.py).

Every figure is India Compliance's own: the books are its GSTR-1 computation (GSTR1BooksData), the filed return is
the GSTR-1 it downloaded (GST Return Log, attachment "filed"), the summaries are its SummarizeGSTR1 and the
comparison is its ReconcileGSTR1. They are called so that nothing of India Compliance's is written: no GST Return
Log is made or changed, no file is attached (its own GSTR-1 screen writes both).

The result of each GSTIN's GSTR-1 period (a quarterly filer's quarter, named by its last month) is kept in an
Accounts Intelligence GST Return record: books and filed totals (taxable value and tax per head, by India
Compliance's "Total Liability" rule: summary rows it marks as counted; the filed return's "Net Liability from
Amendments" is kept apart, as it belongs to earlier periods), books − filed per head, the differing rows, and the
status:
	Not due          not filed, the period is not over
	Due              not filed, the period is over, the due date (11th; 13th after a quarter) not passed
	Overdue          not filed after the due date, its status checked on or after it (gst/filing.py)
	Status not known not shown filed after the due date, its status not checked since: never "Overdue"
	Filed – no data  filed, its figures not downloaded: never shown as tying
	Ties             filed, every head within the tolerance and no differing row
	Differs          filed, a head or a row differs
Screens read the stored records (a GSTIN may have thousands of invoices a month); a submitted, cancelled or
amended Sales Invoice marks its period stale (a stale record from the first submit on) and recomputes it in the
background; a stale record reads Not computed. A daily job recomputes every stale and never-computed period, the
latest two, and periods whose filing status or filed data changed since. Filed data counts only when India
Compliance's "filed" attachment is there and readable (has_filed_data): a link to a file that is gone, or that
could not be read when the period was last worked out, is no filed data (Filed – no data, D9, pulled again).
"""

import calendar
import copy
import json
import os
import zlib

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, get_last_day, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import filing, periods
from accounts_intelligence.gst.sales import GSTR1, HEADS, IC_LOG, filed_gstr1, invoice_heads, issue

DOCTYPE = "Accounts Intelligence GST Return"
RETURN_TYPE = "GSTR-1"
NOT_DUE, DUE, OVERDUE = "Not due", "Due", "Overdue"
UNKNOWN = filing.UNKNOWN
FILED_NO_DATA, TIES, DIFFERS, NOT_COMPUTED = "Filed – no data", "Ties", "Differs", "Not computed"
UNFILED = (NOT_DUE, DUE, OVERDUE, UNKNOWN)
ROW_CAP = 2000
AMENDMENTS = "Net Liability from Amendments"
FIELDS = {
	"taxable": "total_taxable_value",
	"igst": "total_igst_amount",
	"cgst": "total_cgst_amount",
	"sgst": "total_sgst_amount",
	"cess": "total_cess_amount",
}
HSN_SUBCATEGORIES = frozenset({"HSN Summary", "HSN Summary - B2B", "HSN Summary - B2C"})
COUNT_KEYS = {"Mismatch": "mismatch", "Missing in GSTR-1": "missing_in_gstr1", "Missing in Books": "missing_in_books"}
JOB = "accounts_intelligence.gst.sales.gstr1.compute_job"
RECORD_FIELDS = ["name", "gstin", "period", "status", "stale", "due_date", "filing_date", "books", "filed",
				 "difference", "counts", "checked_on"]  # fmt: skip


def today():
	return getdate()


def _today():
	return today()


def name_of(gstin: str, period: str) -> str:
	return f"{RETURN_TYPE}-{gstin}-{period}"


def log_name(gstin: str, period: str) -> str:
	"""India Compliance's GST Return Log of the GSTIN's GSTR-1 for period."""
	return f"{GSTR1}-{period}-{gstin}"


def filing_preference(gstin: str, period: str, preference: str | None = None) -> str:
	"""Monthly or Quarterly: India Compliance's log of the period says, else the financial year's logs."""
	if preference is None:
		preference = frappe.db.get_value(IC_LOG, log_name(gstin, period), "filing_preference")
	if preference in ("Monthly", "Quarterly"):
		return preference
	return "Quarterly" if periods.is_quarterly(gstin, period) else "Monthly"


def due_date(gstin: str, period: str, preference: str | None = None, ignore_override: bool = False):
	"""GSTR-1 due date: the 11th of the next month; a quarterly filer's the 13th of the month after the quarter; or
	the date set for the period when a notification extended it (due.py)."""
	from accounts_intelligence.gst import due

	period = periods.return_period(gstin, period)
	if not ignore_override and (extended := due.overrides(RETURN_TYPE, gstin).get(period)):
		return extended
	return due.gstr1_statutory(period, filing_preference(gstin, period, preference) == "Quarterly")


def return_periods(gstin: str, day=None) -> list[str]:
	"""The GSTIN's GSTR-1 periods from the start period to the current one, oldest first (quarter ends for a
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


def date_range(gstin: str, period: str, preference: str | None = None):
	"""First and last posting date of the GSTR-1 period (a quarter for a quarterly filer)."""
	from india_compliance.gst_india.doctype.gstr_1.gstr_1 import get_gstr_1_from_and_to_date

	return get_gstr_1_from_and_to_date(
		calendar.month_name[int(period[:2])], period[2:], filing_preference(gstin, period, preference)
	)


# ── India Compliance's computations, read only ──────────────────────────────


def attached_json(log: str, field: str = "filed") -> dict | None:
	"""A GST Return Log's attached JSON (India Compliance's gzipped file), or None when there is none or its file is
	gone. GSTReturnLog.get_json_for would clear the log's link to a missing file: a write this never makes."""
	from india_compliance.gst_india.doctype.gst_return_log.gst_return_log import (
		get_decompressed_data,
		get_file_doc,
	)

	try:
		file = get_file_doc(IC_LOG, log, field)
		return get_decompressed_data(file.get_content(encodings=[])) if file else None
	except (OSError, EOFError, ValueError, zlib.error):  # gone, or not India Compliance's gzipped JSON
		return None


def _on_disk(file) -> bool:
	try:
		return os.path.isfile(frappe.get_doc({"doctype": "File", **file}).get_full_path())
	except Exception:
		return False


def has_filed_data(logs, gstins=None):
	"""Set has_data on each GST Return Log row of a filed GSTR-1 (name, gstin, return_period, filed, modified): its
	"filed" attachment is a File whose file is on disk, and it was not found unreadable when the period was last
	worked out (a stored Filed – no data checked after the log last changed). Returns the rows."""
	for log in logs:
		log.has_data = False
	linked = [log for log in logs if log.get("filed")]
	if not linked:
		return logs
	files = {
		f.attached_to_name: f
		for f in frappe.get_all(
			"File",
			filters={"attached_to_doctype": IC_LOG, "attached_to_name": ["in", [log.name for log in linked]],
					 "attached_to_field": "filed"},
			fields=["attached_to_name", "file_url", "file_name", "is_private"],
		)
	}  # fmt: skip
	unreadable = {
		(r.gstin, r.period): r.checked_on
		for r in frappe.get_all(
			DOCTYPE,
			filters={"gstin": ["in", list(gstins or {log.gstin for log in linked})], "return_type": RETURN_TYPE,
					 "status": FILED_NO_DATA, "stale": 0},
			fields=["gstin", "period", "checked_on"],
		)
	}  # fmt: skip
	for log in linked:
		file = files.get(log.name)
		if not file or not _on_disk({k: v for k, v in file.items() if k != "attached_to_name"}):
			continue
		checked = unreadable.get((log.gstin, log.return_period))
		if checked and log.get("modified") and get_datetime(checked) >= get_datetime(log.modified):
			continue
		log.has_data = True
	return logs


_BOOKS_CLASS = None


def _books_class():
	"""GSTR1BooksData whose quarterly step reads the quarter's first two months' filed GSTR-1 (IFF) from existing
	logs only: India Compliance's own makes the logs and generates their data (files, even a portal download)."""
	global _BOOKS_CLASS
	if _BOOKS_CLASS:
		return _BOOKS_CLASS
	from india_compliance.gst_india.utils.gstr_1.gstr_1_json_map import GSTR1BooksData

	class ReadOnlyBooks(GSTR1BooksData):
		def get_already_filed_docs(self, m1_m2_subcategories):
			found = set()
			for month in (self.current_month - 1, self.current_month - 2):
				name = f"{GSTR1}-{month:02d}{self.filters.year}-{self.filters.company_gstin}"
				data = attached_json(name) or {}
				for category, invoices in data.items():
					if category in m1_m2_subcategories and isinstance(invoices, dict):
						found.update(invoices.keys())
			return found

	_BOOKS_CLASS = ReadOnlyBooks
	return ReadOnlyBooks


def books_data(gstin: str, period: str, preference: str) -> dict:
	"""India Compliance's GSTR-1 books data of the period: {subcategory: {key: row | [rows]}}."""
	from_date, to_date = date_range(gstin, period, preference)
	filters = frappe._dict(
		company=gst.site_company(),
		company_gstin=gstin,
		from_date=from_date,
		to_date=to_date,
		month_or_quarter=calendar.month_name[int(period[:2])],
		year=period[2:],
		filing_preference=preference,
	)
	return _books_class()(filters).prepare_mapped_data()


def summarize(data: dict, filing_from, is_filed: bool) -> list[dict]:
	"""India Compliance's GSTR-1 summary rows (for a filed return with a portal summary, that summary)."""
	from india_compliance.gst_india.doctype.gst_return_log.generate_gstr_1 import (
		GenerateGSTR1,
		SummarizeGSTR1,
	)

	normalized = GenerateGSTR1.normalize_data(copy.deepcopy(data))
	return SummarizeGSTR1().get_summarized_data(normalized, filing_from, is_filed)


def reconcile(filed: dict, books: dict) -> dict:
	"""India Compliance's reconciliation, only the differing rows: {subcategory: {key: row | [row]}}. Its own
	method stores files on the log; this one keeps nothing and works on copies (it changes its inputs)."""
	from india_compliance.gst_india.doctype.gst_return_log.generate_gstr_1 import ReconcileGSTR1

	class Reconcile(ReconcileGSTR1):
		is_latest_data = 0
		reconcile = None
		filing_status = "Filed"

		def update_json_for(self, *args, **kwargs):
			pass

	return Reconcile().get_reconcile_gstr1_data(copy.deepcopy(filed), copy.deepcopy(books))


def totals(summary: list[dict]) -> dict:
	"""Taxable value and tax per head by India Compliance's "Total Liability" rule (the rows it marks as counted);
	the filed return's net liability from amendments goes under "amendments", not into the total."""
	result = dict.fromkeys(FIELDS, 0.0)
	amendments = dict.fromkeys(FIELDS, 0.0)
	for row in summary or []:
		target = amendments if row.get("description") == AMENDMENTS else result
		if row.get("consider_in_total_taxable_value"):
			target["taxable"] += flt(row.get(FIELDS["taxable"]))
		if row.get("consider_in_total_tax"):
			for head in HEADS:
				target[head] += flt(row.get(FIELDS[head]))
	result = {k: flt(v, 2) for k, v in result.items()}
	if any(flt(v, 2) for v in amendments.values()):
		result["amendments"] = {k: flt(v, 2) for k, v in amendments.items()}
	return result


def _heads(source: dict) -> dict:
	return {key: flt((source or {}).get(field), 2) for key, field in FIELDS.items()}


def _row(subcategory, key, row) -> dict:
	books, filed = row.get("books") or {}, row.get("gov") or {}

	def pick(field):
		return books.get(field) or filed.get(field) or row.get(field)

	when = pick("document_date")
	return {
		"subcategory": subcategory,
		"key": str(key),
		"document_number": pick("document_number"),
		"document_date": str(when) if when else None,
		"customer_gstin": pick("customer_gstin"),
		"customer_name": pick("customer_name"),
		"match_status": row.get("match_status"),
		"differences": row.get("differences") or "",
		"books": _heads(books),
		"filed": _heads(filed),
		"doctype": None,
		"name": None,
	}


def _rows(reconciled: dict) -> list[dict]:
	rows = []
	for subcategory, data in reconciled.items():
		for key, value in data.items():
			for row in value if isinstance(value, list) else [value]:
				rows.append(_row(subcategory, key, row))
	numbers = list({r["document_number"] for r in rows if r["document_number"]})
	invoices = set(frappe.get_all("Sales Invoice", filters={"name": ["in", numbers]}, pluck="name")) if numbers else set()
	for row in rows:
		if row["document_number"] in invoices:
			row["doctype"], row["name"] = "Sales Invoice", row["document_number"]
	return rows


def time_status(period: str, due, day, gstin: str | None = None) -> str:
	"""Status of a GSTR-1 not shown filed: Not due while the period runs, Due until the due date, after it Overdue when
	its status was checked on or after the due date (gstin given), else Status not known."""
	day = getdate(day)
	if day <= getdate(get_last_day(periods.to_date(period))):
		return NOT_DUE
	if day <= getdate(due):
		return DUE
	return OVERDUE if gstin and filing.checked_since(gstin, "GSTR-1", period, due) else UNKNOWN


# ── compute and store ───────────────────────────────────────────────────────


def compute(gstin: str, period: str, save: bool = True, today=None) -> dict:
	"""Work out the GSTIN's GSTR-1 period (a mid-quarter month means its quarter) and store it (save=False: only
	return it). Returns the record's values, JSON fields parsed."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	started = now_datetime()
	day = getdate(today) if today else _today()
	period = periods.return_period(gstin, period)
	log = frappe.db.get_value(
		IC_LOG,
		log_name(gstin, period),
		["name", "filing_status", "filing_date", "filed", "filing_preference"],
		as_dict=True,
	)
	preference = filing_preference(gstin, period, log.filing_preference if log else None)
	books = books_data(gstin, period, preference)
	filing_from = periods.to_date(period)
	books_summary = summarize(books, filing_from, False)
	is_filed = bool(log and log.filing_status == "Filed")
	filed = attached_json(log.name) if is_filed and log.filed else None

	due = due_date(gstin, period, preference)
	from accounts_intelligence.gst.sales import tables

	result = {
		"gstin": gstin,
		"return_type": RETURN_TYPE,
		"period": period,
		"due_date": due,
		"filing_date": getdate(log.filing_date) if log and log.filing_date else None,
		"books": totals(books_summary),
		"books_summary": books_summary,
		"filed": None,
		"filed_summary": None,
		"difference": None,
		"counts": dict.fromkeys(COUNT_KEYS.values(), 0),
		"rows": {"rows": [], "truncated": False, "total": 0},
		"tables": tables.compare(gstin, books, filed),  # table by table (round 6, U11)
		"stale": 0,
		"checked_on": started,
	}
	if filed is None:
		result["status"] = FILED_NO_DATA if is_filed else time_status(period, due, day, gstin)
	else:
		filed_summary = summarize(filed, filing_from, True)
		filed_totals = totals(filed_summary)
		# P1-3: a Table 14 line not downloaded (India Compliance never fetches SUPECO for a filed return) is not
		# reconciled operator by operator: it would read every operator as "Missing in GSTR-1"; one known as a total
		# only differs as that total
		unknown = tables.unknown_table14(filed)
		rows = _rows(reconcile({k: v for k, v in filed.items() if k not in unknown},
							   {k: v for k, v in books.items() if k not in unknown}))  # fmt: skip
		rows += tables.total_only_rows(result["tables"])
		counts = result["counts"]
		for row in rows:
			if row["match_status"] in COUNT_KEYS:
				counts[COUNT_KEYS[row["match_status"]]] += 1
		difference = {h: flt(result["books"][h] - filed_totals[h], 2) for h in HEADS}
		tolerance = gst.tolerance()
		differs = bool(rows) or any(abs(difference[h]) >= tolerance for h in HEADS)
		result.update(
			status=DIFFERS if differs else TIES,
			filed=filed_totals,
			filed_summary=filed_summary,
			difference=difference,
			rows={"rows": rows[:ROW_CAP], "truncated": len(rows) > ROW_CAP, "total": len(rows)},
		)
	if save:
		_store(result, started)
	return result


JSON_FIELDS = ("books", "filed", "difference", "counts", "books_summary", "filed_summary", "rows", "tables")


def _dumps(value):
	return None if value is None else json.dumps(value, default=str)


def _store(result: dict, started):
	name = name_of(result["gstin"], result["period"])
	values = {k: (_dumps(result[k]) if k in JSON_FIELDS else result[k]) for k in (
		"status", "due_date", "filing_date", "stale", "checked_on", *JSON_FIELDS)}  # fmt: skip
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
			{"doctype": DOCTYPE, "gstin": result["gstin"], "return_type": RETURN_TYPE, "period": result["period"],
			 **values}
		).insert(ignore_permissions=True)  # fmt: skip


def load(gstin: str, period: str) -> dict | None:
	"""The stored record of the period, JSON fields parsed; None when never computed."""
	name = name_of(gstin, period)
	if not frappe.db.exists(DOCTYPE, name):
		return None
	doc = frappe.get_doc(DOCTYPE, name).as_dict()
	for field in JSON_FIELDS:
		doc[field] = json.loads(doc[field]) if doc.get(field) else None
	doc["rows"] = doc["rows"] or {"rows": [], "truncated": False, "total": 0}
	return doc


def compute_job(gstin: str, period: str):
	compute(gstin, period)


def mark_stale(doc, method=None):
	"""Sales Invoice submitted, cancelled or amended: its GSTR-1 period is worked out again in the background."""
	if not gst.enabled() or doc.get("is_opening") == "Yes":
		return
	own = gst.company_gstins(gst.site_company())
	marks = [(doc.posting_date, doc.get("company_gstin"))]
	if method == "on_update_after_submit" and (old := gst.moved_from(doc)):
		marks.append(old)  # the period the invoice left changed too
	for posting_date, gstin in marks:
		if gstin and gstin in own and posting_date:
			_mark_stale(gstin, posting_date)


def _mark_stale(gstin: str, posting_date):
	month = periods.period_of(posting_date)
	if periods.key(month) < periods.key(gst.start_period()):
		return
	period = periods.return_period(gstin, month)
	name = name_of(gstin, period)
	if frappe.db.exists(DOCTYPE, name):
		frappe.db.set_value(DOCTYPE, name, "stale", 1)
	else:
		# stale from the first submit on: a submit while the first compute runs keeps it stale (_store)
		frappe.get_doc(
			{"doctype": DOCTYPE, "gstin": gstin, "return_type": RETURN_TYPE, "period": period, "stale": 1}
		).insert(ignore_permissions=True, ignore_if_duplicate=True)
	now = bool(frappe.flags.in_test)
	options = {} if now else {"deduplicate": True, "job_id": f"ai-gstr1-{gstin}-{period}", "enqueue_after_commit": True}
	frappe.enqueue(JOB, queue="long", timeout=1800, now=now, gstin=gstin, period=period, **options)


def _status_moved(record, log) -> bool:
	"""India Compliance's filing status or filed data changed since the record was worked out: filed since, filed
	data arrived or is gone, or downloaded again (the log changed after the record was checked)."""
	filed = bool(log and log.filing_status == "Filed")
	if record.status in UNFILED:
		return filed
	if not filed:
		return True
	if record.status == FILED_NO_DATA:
		return log.has_data
	changed = bool(
		record.checked_on and log.modified and get_datetime(log.modified) > get_datetime(record.checked_on)
	)
	return not log.has_data or changed


def due_for_compute(gstin: str) -> list[str]:
	"""Periods to work out again: never computed, stale, filing status changed since, the latest two, and those whose
	Table 14(a) was worked out before it was split per e-commerce operator (tables.py, for T3) or Table 14 before its
	filed basis was kept (P1-3: a line never downloaded was read as nil)."""
	from accounts_intelligence.gst.sales import tables

	records = {
		r.period: r
		for r in frappe.db.sql(
			f"""select period, status, stale, checked_on,
				((tables like %(entry)s and tables not like %(split)s)
					or (tables like %(table14)s and tables not like %(basis)s)) as unsplit
			from `tab{DOCTYPE}` where gstin = %(gstin)s and return_type = %(type)s""",
			{"gstin": gstin, "type": RETURN_TYPE, "entry": f'%"{tables.KEY_14A}"%', "split": '%"operators"%',
			 "table14": '%"14-%', "basis": '%"filed_basis"%'},
			as_dict=True,
		)
	}
	logs = _logs([gstin])
	found = return_periods(gstin)
	latest = set(found[-2:])
	return [
		p
		for p in found
		if p not in records
		or records[p].stale
		or p in latest
		or records[p].unsplit
		or _status_moved(records[p], logs.get((gstin, p)))
	]


def scheduled_compute():
	"""Daily: each GSTIN's GSTR-1 periods that need it, each on its own."""
	if not gst.enabled():
		return
	for gstin in gst.return_gstins():
		for period in due_for_compute(gstin):
			try:
				compute(gstin, period)
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				frappe.log_error(title=f"Accounts Intelligence: GSTR-1 {period} of {gstin} could not be worked out")


# ── what the screens read ───────────────────────────────────────────────────


def _logs(gstins) -> dict:
	"""{(gstin, period): India Compliance's GSTR-1 log}, each with has_data (has_filed_data)."""
	logs = frappe.get_all(
		IC_LOG,
		filters={"gstin": ["in", list(gstins)], "return_type": GSTR1},
		fields=["name", "gstin", "return_period", "filing_status", "filing_date", "filed", "filing_preference",
				"modified"],
	)  # fmt: skip
	has_filed_data([log for log in logs if log.filing_status == "Filed"], gstins)
	return {(log.gstin, log.return_period): log for log in logs}


def _parse(value):
	if isinstance(value, str):
		return json.loads(value) if value else None
	return value


def live_status(record, log, period, due, day, gstin: str | None = None) -> str:
	"""The period's status now: a GSTR-1 not filed by India Compliance's log moves on with the date (Not due → Due
	→ Overdue, or Status not known when not checked since its due date) without a compute; filed without its figures is Filed – no data; filed with figures, the stored
	comparison (Ties / Differs), or Not computed while it has not been worked out since or is stale."""
	if not (log and log.filing_status == "Filed"):
		return time_status(period, due, day, gstin or (log or record or {}).get("gstin"))
	if not log.get("has_data"):
		return FILED_NO_DATA
	if record and not record.stale and record.status in (TIES, DIFFERS):
		return record.status
	return NOT_COMPUTED


def period_row(gstin, period, record, log, day) -> dict:
	from accounts_intelligence.gst import views

	when = log.filing_date if log and log.filing_status == "Filed" else None
	due = record.due_date if record and record.due_date else due_date(gstin, period, log.filing_preference if log else None)
	return {
		"gstin": gstin,
		"state": views._state(gstin),
		"period": period,
		"status": live_status(record, log, period, due, day, gstin),
		"due_date": str(due) if due else None,
		"filing_date": str(when) if when else None,
		"books": _parse(record.books) if record else None,
		"filed": _parse(record.filed) if record else None,
		"difference": _parse(record.difference) if record else None,
		"counts": (_parse(record.counts) if record else None) or dict.fromkeys(COUNT_KEYS.values(), 0),
		"checked_on": str(record.checked_on) if record and record.checked_on else None,
	}


def _records(gstins, period=None) -> dict:
	filters = {"gstin": ["in", list(gstins)], "return_type": RETURN_TYPE}
	if period:
		filters["period"] = period
	return {(r.gstin, r.period): r for r in frappe.get_all(DOCTYPE, filters=filters, fields=RECORD_FIELDS)}


def stored_statuses(wanted) -> dict:
	"""{(gstin, return period): status} of the wanted GSTR-1 periods (those from the start period to the open one; any
	other is left out), as periods_list reads them, from records and logs (the group sync): no JSON field and no file
	is read; a filed log has its data as has_filed_data says (its file on disk, not found unreadable since)."""
	wanted = {(g, p) for g, p in wanted or () if g and periods.is_valid(p)}
	if not wanted:
		return {}
	gstins, months = list({g for g, _p in wanted}), list({p for _g, p in wanted})
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			DOCTYPE, filters={"gstin": ["in", gstins], "return_type": RETURN_TYPE, "period": ["in", months]},
			fields=["gstin", "period", "status", "stale", "due_date", "checked_on"],
		)
	}  # fmt: skip
	logs = {
		(r.gstin, r.return_period): r
		for r in frappe.get_all(
			IC_LOG, filters={"gstin": ["in", gstins], "return_type": GSTR1, "return_period": ["in", months]},
			fields=["name", "gstin", "return_period", "filing_status", "filing_preference", "filed", "modified"],
		)
	}  # fmt: skip
	# as the page does: a "filed" link counts only when its file is on disk (no file is read)
	has_filed_data([log for log in logs.values() if log.filing_status == "Filed"], gstins)
	out, day = {}, _today()
	with periods.cached():
		for gstin in gstins:
			for period in return_periods(gstin, day):
				if (gstin, period) not in wanted:
					continue
				record, log = records.get((gstin, period)), logs.get((gstin, period))
				due = record.due_date if record and record.due_date else due_date(
					gstin, period, log.filing_preference if log else None
				)
				out[(gstin, period)] = live_status(record, log, period, due, day, gstin)
	return out


def periods_list(gstin: str | None = None) -> list[dict]:
	"""Every GSTR-1 period of the company's GSTINs (or one), newest first, from the stored records."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	records, logs, day = _records(gstins), _logs(gstins), _today()
	with periods.cached():
		rows = [
			period_row(g, p, records.get((g, p)), logs.get((g, p)), day) for g in gstins for p in return_periods(g, day)
		]
	rows.sort(key=lambda r: r["gstin"])
	rows.sort(key=lambda r: periods.key(r["period"]), reverse=True)
	return rows


def row_of(gstin: str, period: str) -> dict:
	"""The period row (as in periods_list) of one GSTIN's period."""
	period = periods.return_period(gstin, period)
	return period_row(
		gstin, period, _records([gstin], period).get((gstin, period)), _logs([gstin]).get((gstin, period)), _today()
	)


def detail(gstin: str, period: str) -> dict:
	"""Summaries and differing rows of the period as stored (never worked out here: a GSTIN may have thousands of
	invoices a month), with a note when it has not been worked out yet or changed since."""
	period = periods.return_period(gstin, period)
	record = load(gstin, period)
	note = None
	if not record or not record.get("checked_on"):
		note = f"GSTR-1 {period} of {gstin} is not worked out yet: recompute it to compare the books with the return."
	elif record.get("stale"):
		note = (
			f"Sales documents of GSTR-1 {period} changed since it was worked out on {record['checked_on']}: "
			"recompute it."
		)
	return {
		"summary_books": (record or {}).get("books_summary") or [],
		"summary_filed": (record or {}).get("filed_summary"),
		"rows": (record or {}).get("rows", {}).get("rows", []),
		# table by table (round 6, U11; tables.py): None when the period was not worked out with them
		"tables": (record or {}).get("tables"),
		"note": note,
	}


def recompute(gstin: str, period: str) -> dict:
	compute(gstin, period)
	return row_of(gstin, period)


def stored_rows(gstins, subcategories=None) -> list[tuple]:
	"""[(record, row, rows data)] of the stored Differs records of the GSTINs from the start period (only rows of
	the given subcategories, when given)."""
	start = periods.key(gst.start_period())
	found = []
	for record in frappe.get_all(
		DOCTYPE,
		filters={"gstin": ["in", list(gstins)], "return_type": RETURN_TYPE, "status": DIFFERS},
		fields=["name", "gstin", "period", "rows"],
	):
		if not periods.is_valid(record.period) or periods.key(record.period) < start:
			continue
		data = json.loads(record.rows or "{}")
		for row in data.get("rows", []):
			if subcategories is None or row["subcategory"] in subcategories:
				found.append((record, row, data))
	return found


# ── issues S1, S2, S4 ───────────────────────────────────────────────────────


def issues(gstin: str | None = None) -> list[dict]:
	"""S1, S2 and S4 of the company's GSTINs (or one); from stored records and India Compliance's logs."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	return _s1(gstins) + _s2(gstins) + _s4(gstins)


def _difference(row) -> dict:
	return {h: flt(row["books"][h] - row["filed"][h], 2) for h in HEADS}


def _s1(gstins) -> list[dict]:
	out, truncated = [], {}
	for record, row, data in stored_rows(gstins):
		if row["subcategory"] in HSN_SUBCATEGORIES:
			continue  # H3 (hsn.py)
		if data.get("truncated"):
			truncated[record.name] = (record, data)
		what = row["document_number"] or row["key"]
		status = row["match_status"]
		message = f"{what} ({row['subcategory']}) is {status} in GSTR-1 {record.period} of {record.gstin}"
		message += f": {row['differences']} differ." if status == "Mismatch" and row["differences"] else "."
		if status == "Missing in GSTR-1":
			action = f"Report {what} in the next GSTR-1: it was left out of {record.period}."
		elif status == "Missing in Books":
			action = f"{what} is in the filed GSTR-1 but not in the books: book it, or amend GSTR-1 to take it out."
		else:
			action = f"Amend {what} in the next GSTR-1 to the books' figures, or correct the books if the filed ones are right."
		out.append(
			issue(
				"S1", record.gstin, record.period, message, action, section="earlier",
				reference_doctype=row["doctype"] or DOCTYPE, reference_name=row["name"] or record.name,
				document=what, amounts=_difference(row), document_date=row.get("document_date"),
				customer_name=row.get("customer_name"),
			)
		)  # fmt: skip
	for name, (record, data) in truncated.items():
		hidden = data.get("total", 0) - len(data.get("rows", []))
		out.append(
			issue(
				"S1", record.gstin, record.period,
				f"GSTR-1 {record.period} of {record.gstin}: {hidden} more differing rows are not listed.",
				f"Open GSTR-1 {record.period} and work through its differences.", section="earlier",
				reference_doctype=DOCTYPE, reference_name=name,
			)
		)  # fmt: skip
	return out


def _docstatus_at(to: int) -> str:
	"""SQL: when the Sales Invoice `si` was submitted (to 1) or cancelled (to 2), by Frappe's Version row of that
	docstatus change (Sales Invoice tracks changes); NULL when it has none (inserted already submitted, or tracking
	off)."""
	return f"""(select min(v.creation) from `tabVersion` v
		where v.ref_doctype = 'Sales Invoice' and v.docname = si.name
			and json_contains(json_extract(v.data, '$.changed'), '[["docstatus", {to - 1}, {to}]]'))"""


def _s2(gstins) -> list[dict]:
	"""Sales documents of a filed GSTR-1 period made (or cancelled) after its filing date.

	Round 6 (G8 noise): only the document's own submit or cancel counts, never a later write to its row or its ledger:
	submitted = its Version row of docstatus 0 → 1, else its creation (a draft made before the filing and submitted
	after is still found); cancelled = its Version row of 1 → 2, else its last change. A repost (Repost Item Valuation,
	Repost Accounting Ledger) makes its GL Entries again and payments, outstanding or status touch its row: neither
	changes what GSTR-1 carries. A row not changed after the filing date at all is left out before Versions are read."""
	start = periods.key(gst.start_period())
	found = []
	for gstin in gstins:
		logs = _logs([gstin])
		for period, filed_on in filed_gstr1(gstin).items():
			if not filed_on or not periods.is_valid(period) or periods.key(period) < start:
				continue
			log = logs.get((gstin, period))
			from_date, to_date = date_range(gstin, period, log.filing_preference if log else None)
			# submitted / cancelled: when that docstatus change was made (_docstatus_at), not when the row or its GL
			# Entries were last written
			for row in frappe.db.sql(
				f"""
				select si.name, si.posting_date, si.docstatus, si.customer_name, si.grand_total, si.is_return,
					si.creation, si.modified
				from `tabSales Invoice` si
				where si.company_gstin = %(gstin)s and si.docstatus in (1, 2)
					and ifnull(si.is_opening, 'No') != 'Yes'
					and si.posting_date between %(from_date)s and %(to_date)s
					and ifnull(si.billing_address_gstin, '') != si.company_gstin
					and date(si.modified) > %(filed_on)s
					and ((si.docstatus = 1 and date(coalesce({_docstatus_at(1)}, si.creation)) > %(filed_on)s)
						or (si.docstatus = 2 and date(coalesce({_docstatus_at(2)}, si.modified)) > %(filed_on)s))
				order by si.posting_date, si.name
				""",
				{"gstin": gstin, "from_date": from_date, "to_date": to_date, "filed_on": filed_on},
				as_dict=True,
			):
				found.append((gstin, period, filed_on, row))
	heads = invoice_heads(row.name for *_, row in found)
	out = []
	for gstin, period, filed_on, row in found:
		when = filed_on.strftime("%d %b %Y")
		if row.docstatus == 2:
			message = f"{row.name} of GSTR-1 {period} ({gstin}) was cancelled after GSTR-1 was filed on {when}."
			action = f"Report the cancellation of {row.name} in the next GSTR-1 (amendment or credit note)."
		else:
			message = f"{row.name} of GSTR-1 {period} ({gstin}) was made after GSTR-1 was filed on {when}."
			action = f"Report {row.name} in the next GSTR-1, or cancel it and book it in the current period."
		out.append(
			issue(
				"S2", gstin, period, message, action, section="earlier", reference_doctype="Sales Invoice",
				reference_name=row.name, document=row.name, amounts=heads.get(row.name),
				posting_date=str(row.posting_date), customer_name=row.customer_name,
				grand_total=flt(row.grand_total, 2),
			)
		)  # fmt: skip
	return out


def _s4(gstins) -> list[dict]:
	"""GSTR-1 not filed after its due date, its status checked since (red), or filed after it (amber: a late fee is
	due)."""
	day = _today()
	out = []
	with periods.cached():
		for gstin in gstins:
			out += _s4_of(gstin, day)
	return out


def _s4_of(gstin, day) -> list[dict]:
	out = []
	logs = _logs([gstin])
	filed = filed_gstr1(gstin)
	for period in return_periods(gstin, day):
		log = logs.get((gstin, period))
		due = due_date(gstin, period, log.filing_preference if log else None)
		when = due.strftime("%d %b %Y")
		if period in filed:
			on = filed[period]
			if on and on > due:
				out.append(
					issue(
						"S4", gstin, period,
						f"GSTR-1 {period} of {gstin} was filed on {on.strftime('%d %b %Y')}, after its due date "
						f"{when}: a late fee is due.",
						"Check the late fee in the next GSTR-3B.", severity="amber", section="earlier",
						reference_doctype=IC_LOG, reference_name=log_name(gstin, period),
					)
				)  # fmt: skip
		elif day > due and filing.checked_since(gstin, "GSTR-1", period, due):
			# not checked since its due date: its status is not known (D2), never "not filed"
			out.append(
				issue(
					"S4", gstin, period, f"GSTR-1 {period} of {gstin} is not filed; it was due {when}.",
					f"File GSTR-1 {period} (a late fee runs every day), then fetch the filing status on Portal data.",
					reference_doctype=IC_LOG, reference_name=log_name(gstin, period),
				)
			)  # fmt: skip
	return out
