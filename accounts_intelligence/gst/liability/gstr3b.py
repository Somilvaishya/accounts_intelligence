"""Every table of each GSTR-3B against the books (spec round 2, sections 2.6 and 4: L1, S3; D3 for a table that
cannot be read is in missing.py).

Books, per GSTIN and return period (a quarterly filer's quarter, named by its last month):
	3.1(a)-(e), 3.1.1, 3.2, 5   India Compliance's GSTR 3B Report, worked out by posting date and read with the
	                            same reader as the filed return (retsum.parse), so both sides use one key map
	4C                          the claim register (round 1's tieout.books: 4A - 4B + reclaims)
	4(A)(1)-(4), 4(B)(1), 4(D)   each row on its own (P2-2): 4(A) rows the register's claims by row; 4(B)(1) the
	                            permanent reversals booked (rule 42 / 43, section 17(5) and rule 38 journal entries);
	                            both with the blocked tax of the period's bills as India Compliance's GSTR-3B files an
	                            ineligible line (blocked_bills: in its 4(A) row and reversed in 4(B)(1), Circular
	                            170/02/2022), whatever the register says of the bill; 4(D)(1) the reclaims booked;
	                            4(D)(2) India Compliance's ITC restricted by place of supply, shown for information
	                            only: GSTN fills 4(D)(2) from GSTR-2B's ITC not available (section 16(4) and place of
	                            supply), India Compliance from the books' place-of-supply bills alone, so 4(D)(2) is
	                            judged against GSTR-2B only (L13), never against the books (no L12). 4(A)(1), 4(A)(4)
	                            and 4(D)(2) are set against GSTR-2B's import, ISD and ITC-not-available documents
	                            (L13), and 4(D)(1) against the ECRS balance rebuilt from the ECRS opening entered and the
	                            returns filed from the start period (4(B)(2) less 4(D)(1); with this return's own
	                            4(B)(2), as GSTN's check reads it: L14; not known until the opening is entered)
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
TABLES = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "4A1", "4A2", "4A3", "4A4", "4B1", "4C", "4D1", "4D2", "5",
		  "5.1", "6.1")  # fmt: skip
# P2-2: Table 4 row by row, each (part of Table 4, GSTN's row)
ROW_TABLES = {"4A1": ("4A", "IMPG"), "4A2": ("4A", "IMPS"), "4A3": ("4A", "ISRC"), "4A4": ("4A", "ISD"),
			  "4B1": ("4B", "RUL"), "4D1": ("4D", "RUL"), "4D2": ("4D", "OTH")}  # fmt: skip
GSTR2B_ROWS = ("4A1", "4A4", "4D2")  # rows GSTR-2B has its own figure for (L13)
# rows shown against the books for information, not judged (state "na", no L12): 4(D)(2)'s one reference is GSTR-2B
INFO_ROWS = ("4D2",)
LABELS = {
	"3.1a": "3.1(a) Outward taxable supplies",
	"3.1b": "3.1(b) Zero-rated supplies",
	"3.1c": "3.1(c) Nil-rated and exempt supplies",
	"3.1d": "3.1(d) Inward supplies under reverse charge",
	"3.1e": "3.1(e) Non-GST supplies",
	"3.1.1": "3.1.1 Supplies through e-commerce operators",
	"3.2": "3.2 Inter-state supplies to unregistered, composition and UIN holders",
	"4A1": "4(A)(1) Import of goods",
	"4A2": "4(A)(2) Import of services",
	"4A3": "4(A)(3) Inward supplies liable to reverse charge",
	"4A4": "4(A)(4) Inward supplies from ISD",
	"4B1": "4(B)(1) ITC reversed: rules 38, 42 and 43 and section 17(5)",
	"4C": "4(C) Net ITC available",
	"4D1": "4(D)(1) ITC reclaimed, reversed in 4(B)(2) earlier",
	"4D2": "4(D)(2) Ineligible ITC: section 16(4) and place of supply",
	"5": "5 Exempt, nil-rated and non-GST inward supplies",
	"5.1": "5.1 Interest and late fee",
	"6.1": "6.1 Payment of tax",
}
# L1: a filed table differs from the books. 4(C) is R13 (round 1's tie-out); 5.1 is L3 / L4 (interest.py).
L1_TABLES = tuple(t for t in TABLES if t not in ("4C", "5.1", *ROW_TABLES))  # Table 4's rows are L12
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
	result["blocked"], result["blocked_rows"] = blocked_of(blocked_bills(gstin, [period], tieout.months(gstin, period)))
	result["6.1"] = {"liability": liability(result)}
	return result


POS_REASON = "ITC restricted due to PoS rules"


def blocked_bills(gstin: str, claimed_in, claim_months) -> list:
	"""The bills whose ineligible lines India Compliance's GSTR-3B reports in their 4(A) row and reverses in 4(B)(1),
	whatever the register says of them (its rule, gstr3b_inward_data on 16.10 and version-16 alike: a line "not eligible
	for ITC" is ITC Available and also ITC Reversed, "As per rules 42 & 43 of CGST Rules and section 17(5)", as a
	Purchase Invoice's Reversal reason is never "Others"; Circular 170/02/2022):
		claimed in a return of claimed_in (the register: ITC Claim Period follows it), or
		not in the register (Not claimable: every line blocked, or no ITC; or a bill it does not control) with India
		Compliance's ITC Claim Period in claim_months (the months of the returns, its report's default filter).
	An Unclaimed bill is "Deferred" there: in no return. A bill restricted by place of supply is 4(D)(2) there, not 4(A)
	nor 4(B)(1); an opening entry, a purchase invoice whose goods come in on a Bill of Entry, and one from the company's
	own GSTIN are not in its report. Each bills.load row with blocked: its ineligible lines' tax per head (an ISD invoice
	not eligible: all of it), bills with none left out."""
	from accounts_intelligence.gst import bills

	claimed_in, claim_months = list(claimed_in or []), list(claim_months or [])
	found = []
	for doctype in gst.DOCTYPES:
		columns = set(frappe.get_meta(doctype).get_valid_columns())
		where = ["company_gstin = %(gstin)s", "docstatus = 1"]
		where += [f"ifnull({c}, %(no_{c})s) = %(no_{c})s" for c in ("is_opening", "is_boe_applicable") if c in columns]
		if "ineligibility_reason" in columns:
			where.append("ifnull(ineligibility_reason, '') != %(pos)s")
		if "supplier_gstin" in columns:
			where.append("ifnull(supplier_gstin, '') != company_gstin")
		names = frappe.db.sql_list(
			f"""
			select name from `tab{doctype}`
			where {" and ".join(where)} and (
				(ai_itc_status = %(claimed)s and ai_itc_claimed_in in %(claimed_in)s)
				or (ifnull(ai_itc_status, '') not in (%(claimed)s, %(unclaimed)s) and itc_claim_period in %(months)s))
			order by posting_date, name
			""",
			{"gstin": gstin, "no_is_opening": "No", "no_is_boe_applicable": 0, "pos": POS_REASON,
			 "claimed": gst.STATUS_CLAIMED, "unclaimed": gst.STATUS_UNCLAIMED, "claimed_in": claimed_in or [""],
			 "months": claim_months or [""]},
		)  # fmt: skip
		for bill in bills.load(doctype, names).values():
			bill.blocked = {h: flt(flt(bill.tax[h]) - flt(bill.itc[h]), 2) for h in HEADS}
			if any(abs(bill.blocked[h]) >= 0.005 for h in HEADS):
				found.append(bill)
	return found


def blocked_of(found: list) -> tuple[dict, dict]:
	"""(the blocked tax of blocked_bills, the same by GSTR-3B 4(A) row)."""
	total, by_row = zero(), {}
	for bill in found:
		add(total, bill.blocked)
		add(by_row.setdefault(bill.row_3b, zero()), bill.blocked)
	return total, by_row


def blocked(gstin: str, period: str) -> dict:
	"""The blocked tax of the return's bills (blocked_bills): India Compliance files it in 4(A) and reverses it in
	4(B)(1); the register claims only the eligible part."""
	return blocked_of(blocked_bills(gstin, [period], tieout.months(gstin, period)))[0]


def row_value(table: str, tables: dict | None) -> dict | None:
	"""A row of Table 4 (ROW_TABLES) on one side: the filed return's (GSTN's Table 4, tieout.parse_filed) or the books'
	(the register's Table 4, tieout.books, with the blocked tax in its 4(A) row and 4(B)(1), and India Compliance's
	4(D)); None when not had."""
	four = (tables or {}).get("4")
	if four is None:
		return None
	part, row = ROW_TABLES[table]
	if "reclaim" not in four:  # the filed return (4(D) not typed by hand: not known)
		return None if four[part] is None else four[part][row]
	if part == "4A":  # the register's claims and the blocked tax India Compliance reports in the row
		by_row = tables.get("blocked_rows")
		return None if by_row is None else add(dict(four["4A"][row]), by_row.get(row))
	if table == "4B1":
		return None if tables.get("blocked") is None else add(dict(four["4B"]["RUL"]), tables["blocked"])
	if table == "4D1":
		return four["reclaim"]
	inelg = tables.get("4D")
	return None if inelg is None else add(zero(), inelg.get("OTH"))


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
	if table in ROW_TABLES:
		value = row_value(table, tables)
		return None if value is None else {LABELS[table].split(" ")[0]: _th(value)}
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


def _judge_rows(tables: dict, filed: dict | None, extra: dict, tolerance: float):
	"""Table 4's rows beyond books against filed (P2-2), in place: 4(A)(1), 4(A)(4) and 4(D)(2) also against GSTR-2B
	(gstr2b, gstr2b_difference = filed − GSTR-2B, gstr2b_state: ties / differs / unreadable while GSTR-2B of a month is
	not downloaded or the filed row is not had); 4(D)(1) against the ECRS balance (ecrs: before, reversed_now (this
	return's 4(B)(2)), available, reclaimed (its 4(D)(1)), beyond, state within / beyond / unreadable, basis)."""
	portal = extra.get("gstr2b") or {}
	for table in GSTR2B_ROWS:
		value = tables[table]
		mine = portal.get(table)
		value["gstr2b"] = None if mine is None else _th(mine)
		value["gstr2b_difference"], value["gstr2b_state"] = None, T_UNREADABLE
		if mine is not None and value["filed"] is not None:
			diff = _minus(value["filed"], _th(mine))
			value["gstr2b_difference"] = diff
			value["gstr2b_state"] = T_DIFFERS if any(abs(diff[h]) >= tolerance for h in HEADS) else T_TIES
	value = tables["4D1"]
	four = (filed or {}).get("4")
	before = extra.get("ecrs_before")
	ecrs = {"before": None, "reversed_now": None, "available": None, "reclaimed": None, "beyond": None,
			"state": T_UNREADABLE, "basis": extra.get("ecrs_basis")}  # fmt: skip
	if four is not None and four["4D"] is not None and before is not None:
		reversed_now, reclaimed = add(zero(), four["4B"]["OTH"]), add(zero(), four["4D"]["RUL"])
		available = add(add(zero(), before), reversed_now)
		beyond = {h: flt(max(flt(reclaimed[h]) - flt(available[h]), 0.0), 2) for h in HEADS}
		ecrs.update(before=add(zero(), before), reversed_now=reversed_now, available=available, reclaimed=reclaimed,
					beyond=beyond, state="beyond" if any(beyond[h] >= tolerance for h in HEADS) else "within")  # fmt: skip
	value["ecrs"] = ecrs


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


def work_out(gstin: str, period: str, books_tables: dict | None, raw, hand, day=None, extra=None) -> tuple[dict, dict]:
	"""(the period's row, {table: differing lines}) from the books part (None when not had) and the filed data; extra
	(_extra): GSTR-2B's figures of the rows that have one and the ECRS balance before the period."""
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
		if table in INFO_ROWS:
			tables[table]["state"], off[table] = T_NA, []
	_judge_rows(tables, filed, extra or {}, tolerance)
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
	return {"records": records, "raws": raws, "gstr2b": _gstr2b_figures(gstins)}


GSTR2B_CLASSES = {"4A1": ("IMPG", "IMPGSEZ"), "4A4": ("ISD", "ISDA")}
CREDIT_NOTE_TYPES = ("Credit Note", "ISD Credit Note")


def _gstr2b_figures(gstins) -> dict:
	"""{"months": {(gstin, month)} with GSTR-2B downloaded, "rows": {(gstin, month): {4A1, 4A4, 4D2: heads}}} in two
	queries: 4(A)(1) GSTR-2B's import documents (IMPG, IMPGSEZ), 4(A)(4) its ISD documents (ISD credit notes taken
	away), 4(D)(2) its documents with ITC not available (place of supply; section 16(4): filed after the cut-off),
	credit notes taken away; ITC available for the first two."""
	gstins = list(gstins)
	months = {
		(r.gstin, r.return_period)
		for r in frappe.get_all("GSTR Import Log", filters={"gstin": ["in", gstins], "return_type": "GSTR2b",
							   "request_id": ["in", ["", None]]}, fields=["gstin", "return_period"])  # fmt: skip
	}
	rows = {}
	for r in frappe.db.sql(
		"""
		select company_gstin as gstin, return_period_2b as month, classification, doc_type, itc_availability,
			sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess
		from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and is_downloaded_from_2b = 1 and ifnull(return_period_2b, '') != ''
		group by company_gstin, return_period_2b, classification, doc_type, itc_availability
		""",
		{"gstins": gstins},
		as_dict=True,
	):
		sign = -1 if r.doc_type in CREDIT_NOTE_TYPES else 1
		figures = rows.setdefault((r.gstin, r.month), {table: zero() for table in GSTR2B_ROWS})
		if r.itc_availability == "No":
			add(figures["4D2"], r, sign)
			continue
		for table, classes in GSTR2B_CLASSES.items():
			if r.classification in classes and r.itc_availability == "Yes":
				add(figures[table], r, sign)
	return {"months": months, "rows": rows}


def _extra(gstin: str, period: str, data: dict) -> dict:
	"""What a row of Table 4 is set against beyond the books (_judge_rows): GSTR-2B's figures of the period's months
	(None while one is not downloaded) and the ECRS balance before the period."""
	months = tieout.months(gstin, period)
	portal = data.get("gstr2b") or {"months": set(), "rows": {}}
	gstr2b = None
	if all((gstin, m) in portal["months"] for m in months):
		gstr2b = {table: zero() for table in GSTR2B_ROWS}
		for m in months:
			for table, heads in (portal["rows"].get((gstin, m)) or {}).items():
				add(gstr2b[table], heads)
	before, basis = _ecrs_before(gstin, period, data)
	return {"gstr2b": gstr2b, "ecrs_before": before, "ecrs_basis": basis}


def _ecrs_before(gstin: str, period: str, data: dict) -> tuple[dict | None, str]:
	"""(the ECRS balance before the period, its basis): the ECRS opening entered for the GSTIN (ledger.ecrs_opening: the
	balance before its first period, the start period) plus 4(B)(2) less 4(D)(1) of every return filed from then before
	it, read from what the portal sent (or Table 4 typed by hand). None (not known, never nil) while the opening is not
	entered, and from a return whose Table 4, or its 4(B)(2) or 4(D)(1), cannot be read (4(D) not typed by hand)."""
	from accounts_intelligence.gst.liability import ledger

	memo = data.setdefault("ecrs", {})
	if gstin not in memo:
		opening, found, wanted = ledger.ecrs_opening(gstin), {}, return_periods(gstin)
		running = None if opening is None else add(zero(), opening)
		for p in wanted:
			found[p] = None if running is None else dict(running)
			if running is None or not periods.is_filed(gstin, p):
				continue
			four = tieout.parse_filed(data["raws"].get((gstin, p))) if data["raws"].get((gstin, p)) else None
			if four is None or four["4D"] is None:
				running = None
				continue
			add(running, four["4B"]["OTH"])
			add(running, four["4D"]["RUL"], -1)
		start = periods.month_label(wanted[0]) if wanted else ""
		if opening is None:
			basis = (f"Not known: the ECRS opening (the balance before {start}) is not entered (Credit ledger page); "
					 "GSTN's ECRS statement is not fetched.")  # fmt: skip
		else:
			basis = (f"The ECRS opening entered (the balance before {start}) and the GSTR-3B returns filed from then: "
					 "4(B)(2) less 4(D)(1).")  # fmt: skip
		memo[gstin] = (found, basis)
	found, basis = memo[gstin]
	return found.get(period), basis


def _fresh(record):
	"""The stored books part when it is fresh and of the current shape (BOOKS_SHAPE: one worked out before the blocked
	tax followed India Compliance's rule by 4(A) row, fix pass 2026-12-13, has no blocked_rows: it is worked out
	again)."""
	books_part = _json(record.books) if record and record.books and not record.stale else None
	return books_part if books_part and BOOKS_SHAPE in books_part else None


BOOKS_SHAPE = "blocked_rows"  # a key only a books part of the current shape has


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
	row, off = work_out(gstin, period, stored, raw, hand, day, _extra(gstin, period, data))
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
	row, _off = work_out(gstin, period, figures, raw, _json(record.hand_tables) if record else None,
						extra=_extra(gstin, period, _load([gstin])))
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
		if BOOKS_SHAPE in figures:  # the claims moved: so may the blocked tax of the bills claimed (4(A), 4(B)(1))
			figures["blocked"], figures["blocked_rows"] = blocked_of(
				blocked_bills(gstin, [period], tieout.months(gstin, period))
			)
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


ROW_ACTION = {
	"4B1": "Circular 170/02/2022: report the tax blocked by section 17(5) (and rules 38 / 42 / 43 reversals) in 4(A) and "
		   "reverse it in 4(B)(1), not netted off 4(A)(5) nor in 4(B)(2) (which feeds the ECRS as reclaimable); report "
		   "the difference in the next GSTR-3B or correct the books, or explain it.",
	"4D1": "Reclaim in 4(D)(1) only what was reversed in 4(B)(2) and is now allowed (rule 37 paid, supplier's return "
		   "filed), as the reclaim journal entries book it; correct the books or the next return, or explain it.",
}
DEFAULT_ROW_ACTION = ("Report the row as the register books it (the right row of 4(A) for imports, reverse charge and ISD) "
					  "in the next GSTR-3B, or correct the register, or explain it.")  # fmt: skip


def _l12(gstin, period, row, off, reference) -> list[dict]:
	"""L12: a row of Table 4 (4(A)(1)-(4), 4(B)(1), 4(D)(1)) filed differs from the books. Amber when net ITC 4(C) ties
	(the credit is right, its row is not) and for 4(D)(1) (it changes no credit); red otherwise (R13 has the net). Not
	4(D)(2) (INFO_ROWS: L13 against GSTR-2B), nor a row whose filed figure is not known."""
	out = []
	net_ties = (row["tables"].get("4C") or {}).get("state") == T_TIES
	for table in ROW_TABLES:
		lines = off.get(table) or []
		if not lines:
			continue
		diff = lines[0][1]
		amber = net_ties or table.startswith("4D")
		out.append(
			issue(
				"L12", gstin, period,
				f"GSTR-3B {period} of {gstin}: {LABELS[table]} filed differs from the books (filed − books) — "
				f"{_heads_text(diff, HEADS)}" + (" (net ITC 4(C) ties: the credit is in another row)." if net_ties else "."),
				ROW_ACTION.get(table, DEFAULT_ROW_ACTION), severity="amber" if amber else "red", section="earlier",
				reference_doctype=reference[0], reference_name=reference[1], document=table, amounts=diff, table=table,
			)
		)  # fmt: skip
	return out


def _l13(gstin, period, row, reference) -> list[dict]:
	"""L13: 4(A)(1), 4(A)(4) or 4(D)(2) filed differs from GSTR-2B's own documents of the period (amber)."""
	out = []
	for table in GSTR2B_ROWS:
		value = row["tables"].get(table) or {}
		if value.get("gstr2b_state") != T_DIFFERS:
			continue
		diff = value["gstr2b_difference"]
		over = any(flt(diff[h]) >= gst.tolerance() for h in HEADS) and table != "4D2"
		if table == "4D2":
			action = ("4(D)(2) carries GSTR-2B's ITC not available (section 16(4) and place of supply), as GSTN fills "
					  "it in: it changes no credit; report GSTR-2B's figure in 4(D)(2) of the next return, or explain it.")
		elif over:
			action = ("ITC claimed beyond GSTR-2B counts towards a DRC-01C intimation (rule 88D): check the documents "
					  "behind it, or explain it.")
		else:
			action = ("GSTR-2B shows more than was filed: find the documents not reported (or reported in another row), "
					  "or explain it.")
		out.append(
			issue(
				"L13", gstin, period,
				f"GSTR-3B {period} of {gstin}: {LABELS[table]} filed differs from GSTR-2B (filed − GSTR-2B) — "
				f"{_heads_text(diff, HEADS)}.",
				action,
				severity="amber", section="earlier", reference_doctype=reference[0], reference_name=reference[1],
				document=table, amounts=diff, table=table,
			)
		)  # fmt: skip
	return out


def _l14(gstin, period, row, reference) -> list[dict]:
	"""L14: 4(D)(1) reclaims more than the ECRS balance rebuilt from the ECRS opening entered and the returns (amber:
	GSTN's own ECRS statement is not fetched). Not raised while that balance is not known (no opening entered, or a
	return before whose 4(B)(2) / 4(D)(1) cannot be read)."""
	ecrs = (row["tables"].get("4D1") or {}).get("ecrs") or {}
	if ecrs.get("state") != "beyond":
		return []
	return [
		issue(
			"L14", gstin, period,
			f"GSTR-3B {period} of {gstin}: 4(D)(1) reclaims {_heads_text(ecrs['reclaimed'], HEADS)}, beyond the ECRS "
			f"balance of {_heads_text(ecrs['available'], HEADS) or 'nil'} (by {_heads_text(ecrs['beyond'], HEADS)}). "
			f"{ecrs.get('basis') or ''}",
			"GSTN allows a reclaim only up to the ECRS balance (opening plus this return's 4(B)(2)): check the ECRS "
			"statement on the portal; reverse the excess with interest (DRC-03) or explain it.",
			severity="amber", section="earlier", reference_doctype=reference[0], reference_name=reference[1],
			document="4D1", amounts=ecrs["beyond"], table="4D1",
		)
	]  # fmt: skip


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
			out += _l12(g, period, row, off, reference)
			out += _l13(g, period, row, reference)
			out += _l14(g, period, row, reference)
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
	missed in a filed return that can be claimed late in it; reverse-charge tax of the earlier filed returns that is
	not in them, and reverse-charge documents of its GSTR-2B with no bill (reverse_charge.warnings). Each
	{text, link}."""
	from accounts_intelligence.gst import cache, close, reverse_charge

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
	found += reverse_charge.warnings(gstin, period)
	return found


def prepare(gstin: str, period: str, with_warnings: bool = False) -> dict:
	"""The figures to file for the GSTIN's GSTR-3B of period: 3.1, 3.1.1, 3.2 and 5 from the books (India
	Compliance's report by posting date), Table 4 from the claim register, 6.1 from them; with_warnings: what the
	return would leave out (warnings)."""
	from accounts_intelligence.gst.liability import autoliab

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
	reversed_ = {ty: dict(values) for ty, values in table4["4B"].items()}
	for row_3b, heads in figures["blocked_rows"].items():
		add(available[row_3b], heads)
	add(reversed_["RUL"], figures["blocked"])
	if any(flt(figures["blocked"][h]) for h in HEADS):
		notes.append(
			"4(A) includes the tax of items not eligible for ITC (" + _heads_text(figures["blocked"], HEADS) + "), "
			"reversed in 4(B)(1) (Circular 170/02/2022), as India Compliance files it; 4(C) is the same."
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
			"B": reversed_,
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
		# GSTN's auto-populated GSTR-3B of the period against these figures (P1-6), when fetched
		"gstn": autoliab.comparison(gstin, period, figures),
		**({"warnings": warnings(gstin, period)} if with_warnings else {}),
	}
