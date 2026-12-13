"""One GSTIN's financial year as stored (Accounts Intelligence GST Annual, one per GSTIN and year): worked out on request
(Recompute) or by the daily job, read as stored. A read never works the year out: a year never worked out reads with
no tables and says so.

Stored: the source lines of GSTR-9 and 9C (tables), what the year is missing, whether it is complete, and the lines
typed by hand (manual), which working the year out again leaves alone. Totals and the checks (Y1, Y2) are worked
out from them on every read: plain arithmetic on what is stored.

The stored tables carry the SHAPE they were worked out at. A year of an older shape was worked out by code since
corrected: a migrate queues one job (after_migrate: nothing is worked out inside bench migrate) that works out again
each such year the daily job works out (years_due: the current year, and the one before until its GSTR-9 due date), the
daily job too if that failed. A year past its due date is never worked out again on its own: it keeps what it was
worked out from (today's books are not what was filed), and Recompute works it out when asked. Until worked out again a
read says so (not complete, "missing" names it) and none of its checks is made from the old code's figures (each "not
known", saying why).
"""

import json
import math

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import (
	COLUMNS,
	DOCTYPE,
	HEADS,
	due_date,
	fy_label,
	gstr9,
	gstr9c,
	issue,
	name_of,
	parse_fy,
)

NEVER = "The year is not worked out yet: Recompute works it out from the returns, the register and the books."
# Raise when stored years were worked out wrongly and must be worked out again (after_migrate does it):
# 2 (2026-12-13): GSTR-3B 6.1's credit used read with GSTN's heads the right way round (Table 9, paid through ITC).
# 3 (2026-12-13): section 17(5) reversal journal entries in 7E, not 7H.
# 4 (2026-12-13): Table 7 by rule (7A1 Rule 37A, 7A2 Rule 38, 7C / 7D Rules 42 / 43 journal entries, 7I with them);
#   wholly blocked bills in Table 6 and 7E as India Compliance's GSTR-3B puts them in 4(A) and 4(B)(1).
SHAPE = 4
OUTDATED = ("The year was worked out before a correction (GSTR-3B 6.1's credit used in Table 9; Table 7 by rule, with "
			"section 17(5) reversals in 7E) and is being worked out again: Recompute works it out now.")  # fmt: skip
OUTDATED_KEPT = ("The year was worked out before a correction (GSTR-3B 6.1's credit used in Table 9; Table 7 by rule, "
				 "with section 17(5) reversals in 7E). Its GSTR-9 due date has passed, so it is not worked out again on its "
				 "own (today's books may not be what was filed): Recompute works it out again from today's returns, "
				 "register and books.")  # fmt: skip
OUTDATED_CHECK = "The year was worked out before a correction: its checks are made once it is worked out again."
SHAPE_JOB = "accounts_intelligence.gst.annual.year.recompute_outdated"
SHAPE_JOB_ID = "ai-gst-annual-shape"


def _today():
	return getdate()


def _json(value):
	if isinstance(value, str):
		try:
			return json.loads(value) if value else None
		except ValueError:
			return None
	return value


def compute(gstin: str, fy: str, save: bool = True, today=None) -> dict:
	"""Work the GSTIN's year out from the filed returns, the register, GSTR-2B and the books, store it (keeping the
	lines typed by hand) and return it as the page reads it."""
	year = parse_fy(fy)
	day = getdate(today) if today else _today()
	with periods.cached():
		base, missing = gstr9.build(gstin, year, day)
		books = gstr9c.build(gstin, year)
	values = {
		"tables": json.dumps({"gstr9": base, "gstr9c": books, "shape": SHAPE}, default=str),
		"missing": json.dumps(missing),
		"complete": 0 if missing else 1,
		"computed_on": now_datetime(),
	}
	name = name_of(gstin, year)
	if not save:
		doc = frappe._dict(name=name, gstin=gstin, fy=fy_label(year), manual=None, **values)
		return _view(gstin, year, doc)
	if frappe.db.exists(DOCTYPE, name):
		doc = frappe.get_doc(DOCTYPE, name)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		doc = frappe.get_doc({"doctype": DOCTYPE, "gstin": gstin, "fy": fy_label(year), **values})
		doc.insert(ignore_permissions=True)
	return _view(gstin, year, doc)


def view(gstin: str, fy: str) -> dict:
	"""The year as stored; never worked out here."""
	year = parse_fy(fy)
	name = name_of(gstin, year)
	doc = frappe.get_doc(DOCTYPE, name) if frappe.db.exists(DOCTYPE, name) else None
	return _view(gstin, year, doc)


def _view(gstin: str, year: int, doc) -> dict:
	result = {
		"gstin": gstin,
		"fy": fy_label(year),
		"computed_on": None,
		"tables": {},
		"gstr9c": {},
		"checks": [],
		"check_states": [],
		"complete": False,
		"missing": [NEVER],
		"tolerance": gst.tolerance(),  # what the checks and the page take as a difference
	}
	if not doc or not doc.get("computed_on"):
		return result
	from accounts_intelligence.gst import issues as registry

	tables, gstr9c_tables, found, states = _assembled(gstin, year, doc, with_states=True)
	outdated = _outdated(doc)
	result.update(
		computed_on=str(doc.computed_on),
		tables=tables,
		gstr9c=gstr9c_tables,
		checks=registry.with_reviews([registry.normalise(item) for item in found]),
		check_states=states,
		complete=bool(doc.complete) and not outdated,
		missing=([_outdated_text(year)] if outdated else []) + (_json(doc.missing) or []),
	)
	return result


def _outdated(doc) -> bool:
	"""Whether a worked-out year was stored at an older SHAPE (by code since corrected)."""
	stored = _json(doc.get("tables")) or {}
	return bool(doc.get("computed_on")) and stored.get("shape", 1) < SHAPE


def _outdated_text(year: int) -> str:
	"""What an outdated year says: being worked out again (a year the daily job works out), or kept as it was."""
	return OUTDATED if year in years_due() else OUTDATED_KEPT


def _assembled(gstin: str, year: int, doc, with_states: bool = False) -> tuple:
	"""(GSTR-9 tables, GSTR-9C tables, the year's checks[, every check's state]) of a stored year. A year of an older
	SHAPE raises no check: its lines are the old code's, so each check is not known until it is worked out again."""
	stored = _json(doc.tables) or {}
	manual = _json(doc.manual) or {}
	tables, values = gstr9.assemble(stored.get("gstr9"), manual)
	gstr9c_tables = gstr9c.assemble(stored.get("gstr9c"), values, manual)
	facts = (stored.get("gstr9") or {}).get("facts") or {}
	if _outdated(doc):
		found = []
		states = [{"code": code, "check": check, "state": "not known", "why": OUTDATED_CHECK} for code, check, _n in CHECKS]
	else:
		found, states = judge(gstin, year, doc.name, values, gstr9c_tables, facts)
	return (tables, gstr9c_tables, found, states) if with_states else (tables, gstr9c_tables, found)


# ── checks Y1, Y2 ───────────────────────────────────────────────────────────


def _heads_text(values: dict, columns=HEADS) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	label = {"taxable": "taxable value", **HEAD_LABEL}
	return ", ".join(f"{label[c]} {gst.money(flt(values.get(c)))}" for c in columns if flt(values.get(c))) or "nil"


def _minus(a: dict, b: dict) -> dict:
	return {h: flt(flt(a.get(h)) - flt(b.get(h)), 2) for h in HEADS}


def _off(values: dict | None, tolerance: float, columns=HEADS) -> bool:
	return bool(values) and any(
		values.get(c) is not None and abs(flt(values.get(c))) >= tolerance for c in columns
	)


def _known(values: dict | None, columns=HEADS) -> bool:
	return bool(values) and all(values.get(c) is not None for c in columns)


# Why a check could not be made, by the fact it needs (round 3, B11: not known, never fine).
NEEDS = {
	"register": "the claim and reversal registers start after April of the year (the GST start period)",
	"3b:4": "a GSTR-3B Table 4 of the year is not here",
	"3b:6.1": "a GSTR-3B Table 6.1 of the year is not here",
	"3b:3.1d": "a GSTR-3B Table 3.1(d) of the year is not here",
	"gstr1": "a GSTR-1 of the year is not here with its figures",
	"2b": "a month's GSTR-2B of the year is not downloaded",
	"over": "the year is not over",
}
CHECKS = (("Y1", "6J", ("register", "3b:4")), ("Y1", "4N-9", ("gstr1", "3b:6.1", "3b:3.1d")), ("Y1", "8D", ("2b", "3b:4")),
		  ("Y1", "9", ("3b:6.1",)), ("Y2", "5R", ("over", "gstr1", "3b:3.1d")), ("Y2", "12F", ("register", "over", "3b:4")))  # fmt: skip


def check_states(found: list[dict], facts: dict, unknown: set) -> list[dict]:
	"""Every check of the year, {code, check, state, why}: "differs" (an issue is raised), "ok", or "not known" with why
	(a fact it needs is missing, or a line it reads could not be worked out)."""
	raised = {i["document"] for i in found}
	out = []
	for code, check, needs in CHECKS:
		lacking = [NEEDS[n] for n in needs if not facts.get(n)]
		if check in raised:
			out.append({"code": code, "check": check, "state": "differs", "why": None})
		elif lacking or check in unknown:
			why = "; ".join(lacking) or "a line it compares could not be worked out"
			out.append({"code": code, "check": check, "state": "not known", "why": why[0].upper() + why[1:] + "."})
		else:
			out.append({"code": code, "check": check, "state": "ok", "why": None})
	return out


def checks(gstin: str, year: int, name: str, values: dict, gstr9c_tables: dict, facts: dict) -> list[dict]:
	return judge(gstin, year, name, values, gstr9c_tables, facts)[0]


def judge(gstin: str, year: int, name: str, values: dict, gstr9c_tables: dict, facts: dict) -> tuple[list, list]:
	"""Y1: GSTR-9 tables that disagree with the year's returns (6J; 4N against Table 9's tax payable; 8D below nil;
	Table 9 payable not paid) and Y2: GSTR-9C unreconciled turnover (5R) or ITC (12F), each judged only when every
	return its figures come from is here (else the year's missing list says what is not); 6J and 12F also only when
	the claim and reversal registers have the whole year (the start period not after April). Explaining one covers
	the year's issues of its code (reference: the year's record)."""
	tolerance = gst.tolerance()
	fy = fy_label(year)
	label = f"GSTR-9 {fy} of {gstin}"
	section = "earlier" if periods.today() > due_date(year) else "current"
	common = {"section": section, "reference_doctype": DOCTYPE, "reference_name": name}
	period = f"03{year + 1}"
	found, unknown = [], set()

	def add(code, key, message, action, amounts):
		found.append(issue(code, gstin, period, message, action, document=key, amounts=amounts, **common))

	gap = values.get("6J")
	if not _known(gap):
		unknown.add("6J")
	if facts.get("register") and facts.get("3b:4") and _known(gap) and _off(gap, tolerance):
		add("Y1", "6J", f"{label}: 6J — the year's ITC by the register and 4(D)(1) (6I) differs from ITC availed in its "
			f"GSTR-3B returns (6A2): {_heads_text(gap)}.",
			"Find the periods whose claims differ (the GSTR-3B tie-out), and items blocked under 17(5) filed net in 4(A); "
			"report the figures the returns show, or explain.", gap)  # fmt: skip
	outward, payable = values.get("4N"), values.get("9-payable")
	if not (_known(outward) and _known(payable)):
		unknown.add("4N-9")
	if facts.get("gstr1") and facts.get("3b:6.1") and facts.get("3b:3.1d") and _known(outward) and _known(payable):
		diff = _minus(outward, payable)
		if _off(diff, tolerance):
			add("Y1", "4N-9", f"{label}: tax on the year's supplies in GSTR-1 (4N) differs from tax payable in its "
				f"GSTR-3B returns (Table 9), 4N − 9: {_heads_text(diff)}.",
				"Pay tax declared in GSTR-1 above GSTR-3B through DRC-03 (with interest), or explain the difference.",
				diff)  # fmt: skip
	short = values.get("8D")
	if not _known(short):
		unknown.add("8D")
	if facts.get("2b") and facts.get("3b:4") and _known(short):
		over = {h: min(flt(short.get(h)), 0.0) for h in HEADS}
		if _off(over, tolerance):
			add("Y1", "8D", f"{label}: ITC availed (8B + 8C) is more than GSTR-2B shows (8A), 8D: {_heads_text(over)}.",
				"Check each claim against GSTR-2B: reverse credit with no supplier document (DRC-03), or explain.",
				over)  # fmt: skip
	unpaid = values.get("9-unpaid")
	if not _known(unpaid):
		unknown.add("9")
	if facts.get("3b:6.1") and _known(unpaid) and _off(unpaid, tolerance):
		add("Y1", "9", f"{label}: Table 9 tax payable differs from what was paid in cash and through ITC, payable − paid: "
			f"{_heads_text(unpaid)}.",
			"Pay what is short through DRC-03 (with interest), or explain.", unpaid)  # fmt: skip
	turnover_side = facts.get("over") and facts.get("gstr1") and facts.get("3b:3.1d")
	five = {line["key"]: line for line in gstr9c_tables.get("5") or []}.get("5R")
	if not five or five["taxable"] is None:
		unknown.add("5R")
	if turnover_side and five and five["taxable"] is not None and abs(flt(five["taxable"])) >= tolerance:
		add("Y2", "5R", f"GSTR-9C {fy} of {gstin}: turnover per books after adjustments (5P) differs from GSTR-9 (5Q) by "
			f"{gst.money(flt(five['taxable']))} (5R).",
			"Type the adjustments that explain it (5B–5O), or explain the rest.", {})  # fmt: skip
	twelve = {line["key"]: line for line in gstr9c_tables.get("12") or []}.get("12F")
	if not _known(twelve):
		unknown.add("12F")
	if (
		facts.get("register")
		and facts.get("over")
		and facts.get("3b:4")
		and _known(twelve)
		and _off(twelve, tolerance)
	):
		add("Y2", "12F", f"GSTR-9C {fy} of {gstin}: ITC per books (12D) differs from ITC claimed in GSTR-9 (12E): "
			f"{_heads_text(twelve)} (12F).",
			"Type ITC booked in other years (12B, 12C), or explain the rest.", {h: twelve[h] for h in HEADS})  # fmt: skip
	return found, check_states(found, facts, unknown)


def issues(gstin: str | None = None) -> list[dict]:
	"""Y1 and Y2 of every stored year of the company's GSTINs (or one), from what is stored (nothing worked out)."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)  # R7: no GSTR-9 for an ISD registration
	if not gstins:
		return []
	found = []
	for doc in frappe.get_all(
		DOCTYPE,
		filters={"gstin": ["in", gstins], "computed_on": ["is", "set"]},
		fields=["name", "gstin", "fy", "tables", "manual", "computed_on", "complete"],
		order_by="fy",
	):
		try:
			year = parse_fy(doc.fy)
		except frappe.ValidationError:
			frappe.clear_last_message()
			continue
		found += _assembled(doc.gstin, year, doc)[2]
	return found


def state(gstin: str, year: int) -> dict:
	"""What the month close says of the year's annual return: {"fy", "due", "computed", "complete", "missing", "open":
	unexplained checks}."""
	from accounts_intelligence.gst import issues as registry

	name = name_of(gstin, year)
	doc = frappe.get_doc(DOCTYPE, name) if frappe.db.exists(DOCTYPE, name) else None
	result = {"fy": fy_label(year), "due": due_date(year), "computed": False, "complete": False, "missing": [],
			  "open": [], "not_known": []}  # fmt: skip
	if not doc or not doc.computed_on:
		return result
	_tables, _9c, found, states = _assembled(gstin, year, doc, with_states=True)
	found = registry.with_reviews([registry.normalise(i) for i in found])
	outdated = _outdated(doc)
	result.update(
		computed=True, complete=bool(doc.complete) and not outdated,
		missing=([_outdated_text(year)] if outdated else []) + (_json(doc.missing) or []),
		open=[i for i in found if not i["explained"]], not_known=[c for c in states if c["state"] == "not known"],
	)  # fmt: skip
	return result


# ── CSV ─────────────────────────────────────────────────────────────────────


def csv_content(gstin: str, fy: str) -> str:
	"""The year as stored, as CSV: every line of GSTR-9 and 9C (form, table, line, label, taxable value and tax per head,
	source, typed by hand), then what the year is missing and its checks."""
	import csv
	import io

	result = view(gstin, fy)
	out = io.StringIO()
	writer = _SafeWriter(csv.writer(out))
	writer.writerow([f"GSTR-9 / 9C {result['fy']} of {gstin}", f"worked out {result['computed_on'] or 'never'}",
					 "complete" if result["complete"] else "not complete"])  # fmt: skip
	writer.writerow(["Form", "Table", "Line", "Label", "Taxable", "IGST", "CGST", "SGST", "Cess", "Source",
					 "Typed by hand"])  # fmt: skip
	for form, tables in (("GSTR-9", result["tables"]), ("GSTR-9C", result["gstr9c"])):
		for table, lines in tables.items():
			for line in lines:
				writer.writerow([form, table, line["key"], line["label"],
								 *("" if line[c] is None else line[c] for c in COLUMNS), line["source"] or "",
								 "yes" if line["manual"] else ""])  # fmt: skip
	for text in result["missing"]:
		writer.writerow(["Missing", "", "", text])
	for item in result["checks"]:
		writer.writerow(["Check", item["code"], item["document"] or "", item["message"],
						 "", *(item["amounts"].get(h) for h in HEADS), "explained" if item["explained"] else "", ""])  # fmt: skip
	return out.getvalue()


class _SafeWriter:
	"""csv.writer whose text cells cannot start a spreadsheet formula: one starting with = + - @ (or a tab / carriage
	return) gets a leading '. Numbers are written as they are."""

	def __init__(self, writer):
		self.writer = writer

	def writerow(self, row):
		self.writer.writerow([_safe(cell) for cell in row])


def _safe(cell):
	if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@", "\t", "\r"):
		return "'" + cell
	return cell


# ── daily ───────────────────────────────────────────────────────────────────


def years_due(today=None) -> list[int]:
	"""The years the daily job works out: the current one, and the one before until its GSTR-9 due date, from the
	start period's year."""
	from accounts_intelligence.gst.reversal import rule42

	day = getdate(today) if today else _today()
	current = day.year if day.month >= 4 else day.year - 1
	first = rule42.fy_of(gst.start_period())
	wanted = [current - 1] if day <= due_date(current - 1) else []
	return [y for y in [*wanted, current] if y >= first]


def outdated_years() -> list[tuple[str, int]]:
	"""(GSTIN, year) of every stored year worked out at an older SHAPE."""
	found = []
	stored = frappe.get_all(
		DOCTYPE, filters={"computed_on": ["is", "set"]}, fields=["gstin", "fy", "tables", "computed_on"]
	)
	for doc in stored:
		if not _outdated(doc):
			continue
		try:
			found.append((doc.gstin, parse_fy(doc.fy)))
		except frappe.ValidationError:
			frappe.clear_last_message()
	return found


def _work_out_each(wanted, what: str):
	"""Work each (GSTIN, year) out on its own, committed one by one (one that fails is logged, the others go on)."""
	for gstin, year in wanted:
		try:
			compute(gstin, fy_label(year))
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Accounts Intelligence: GSTR-9 {fy_label(year)} of {gstin} could not be {what}")


def _outdated_due() -> list[tuple[str, int]]:
	"""(GSTIN, year) of every stored year of an older SHAPE that the daily job works out (years_due)."""
	gstins, due = gst.return_gstins(), years_due()
	return [(gstin, year) for gstin, year in outdated_years() if gstin in gstins and year in due]


def scheduled_compute():
	"""Daily: every GSTIN's years due (years_due; an outdated one among them is worked out again with them), each on its
	own. A year past its GSTR-9 due date is left as it was worked out."""
	if not gst.enabled():
		return
	_work_out_each([(gstin, year) for gstin in gst.return_gstins() for year in years_due()], "worked out")


def recompute_outdated():
	"""Background, queued by after_migrate (deduplicated): each stored year of an older SHAPE that the daily job works
	out (years_due) is worked out again, each on its own. A year past its GSTR-9 due date is left as it was worked out
	(it says so; Recompute works it out when asked)."""
	if not gst.enabled():
		return
	_work_out_each(_outdated_due(), "worked out again")


def after_migrate():
	"""Every migrate: when a stored year the daily job works out was worked out at an older SHAPE (by code since
	corrected), one job is queued on the long queue after the migrate's commit (recompute_outdated, deduplicated) to work
	it out again; nothing is worked out inside the migrate. Until then the year says it is being worked out again. A
	failure to queue it is logged and the migrate goes on (the daily job works the years due out anyway)."""
	if not frappe.db.table_exists(DOCTYPE) or not gst.enabled():
		return
	try:
		if not _outdated_due():
			return
		frappe.enqueue(SHAPE_JOB, queue="long", timeout=3600, enqueue_after_commit=True, deduplicate=True,
					   job_id=SHAPE_JOB_ID)  # fmt: skip
	except Exception:
		frappe.log_error(title="Accounts Intelligence: the GSTR-9 years of an older shape could not be queued again")


# ── lines typed by hand ─────────────────────────────────────────────────────

MANUAL_KEYS = gstr9.MANUAL_KEYS | gstr9c.MANUAL_KEYS
assert not gstr9.MANUAL_KEYS & gstr9c.MANUAL_KEYS, "a line typed by hand is named once across GSTR-9 and 9C"


def _number(value) -> float:
	if value is None or value == "":
		return 0.0
	if isinstance(value, bool) or not isinstance(value, int | float | str):
		raise ValueError
	number = float(value)
	if not math.isfinite(number):  # "nan", "inf": not an amount
		raise ValueError
	return flt(number, 2)


def set_manual(gstin: str, fy: str, key: str, values) -> dict:
	"""Type one line the returns cannot give (GSTR-9 6K–6M, 7B, 7F, 7G, 8E, 8F, 14-paid; GSTR-9C 5B–5O, 12B, 12C):
	{taxable, igst, cgst, sgst, cess} in rupees, a column not given being 0; nothing given ({} or None) takes the
	typed line back (nil again). Kept when the year is worked out again. A year never worked out is worked out
	first. Returns the year as the page reads it."""
	year = parse_fy(fy)
	if key not in MANUAL_KEYS:
		frappe.throw(_("{0} is not a line typed by hand: it is worked out from the returns and the books.").format(key))
	if values is not None and not isinstance(values, dict):
		frappe.throw(_("The figures of a line are {taxable, igst, cgst, sgst, cess}."))
	unknown = set(values or {}) - set(COLUMNS)
	if unknown:
		frappe.throw(_("{0} is not a column of a line.").format(", ".join(sorted(unknown))))
	try:
		typed = {column: _number((values or {}).get(column)) for column in COLUMNS} if values else None
	except ValueError:
		frappe.throw(_("Every figure must be a number."))
	name = name_of(gstin, year)
	if not frappe.db.exists(DOCTYPE, name):
		compute(gstin, fy)
	doc = frappe.get_doc(DOCTYPE, name)
	manual = _json(doc.manual) or {}
	if typed is None:
		manual.pop(key, None)
	else:
		manual[key] = typed
	doc.manual = json.dumps(manual)
	doc.save(ignore_permissions=True)
	return _view(gstin, year, doc)
