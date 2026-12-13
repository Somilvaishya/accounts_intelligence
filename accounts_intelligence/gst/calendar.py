"""The compliance calendar: every GST duty of a GSTIN, by cycle, as a senior accountant runs them — each with its due
date, state, how many things are open, what to do and the page that does it. The Dashboard shows the one due
soonest ("now") and the four cycles below it; the help guide explains each item by its "help" key.

	monthly      the return period being worked now (last month): the month close's steps (gst/close.py), each due
	             with the return it is about and judged as Month close judges it (close._due_of: overdue only when
	             the return is known not filed after its due date; not known when its status was not checked since);
	             earlier returns not shown filed, as one item; Rule 37 (bills unpaid at day 180, the Reversals page's
	             rows, reversed with interest in the GSTR-3B of their period due). A quarterly (QRMP) filer has no
	             monthly return: its months 1 and 2 have the optional IFF (13th) and the PMT-06 payment (25th), dates
	             only. An ISD registration has GSTR-6 (13th), not tracked here.
	quarterly    a QRMP filer: the month close of its last quarter (GSTR-1 the 13th, GSTR-3B the 22nd / 24th). A
	             monthly filer with aggregate turnover up to ₹5 crore: the open window to choose QRMP (Rule 61A(1)).
	half_yearly  ITC-04 (job work), half-yearly above ₹5 crore turnover (25 Oct, 25 Apr; yearly otherwise).
	yearly       GSTR-9 / 9C of every past year from the start (its filing is not recorded here: "not shown filed"
	             after 31 December, never done) and the running year; the Section 16(4) limit of each year with
	             unclaimed bills (30 November after the year, or the annual return's filing date if earlier); Rule 37A;
	             the Rules 42 / 43 final reversal (before the coming September return); the export LUT.
	notices      round 6: each open notice, order or application with a due date (gst/cases.py): overdue once past,
	             else due (the case's own date, not a return's).

States: done (known done), due (open, its date not past), overdue (open, known late), unknown (not known: status not
checked, bills that cannot be judged, a return whose filing is not recorded), not_yet (not due to start: GSTR-2B not
out, nothing filed to tie out, the year not over), na (does not apply), info (a date to keep, not tracked here).
Read only (inside periods.once()): nothing is worked out here that its own page does not work out.
"""

import datetime

import frappe
from frappe.utils import get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import cases, close, due, periods

CYCLES = ("monthly", "quarterly", "half_yearly", "yearly", "notices")
DONE, DUE, OVERDUE, UNKNOWN, NOT_YET, NA, INFO = "done", "due", "overdue", "unknown", "not_yet", "na", "info"
STATES = (DONE, DUE, OVERDUE, UNKNOWN, NOT_YET, NA, INFO)
OPEN = (close.TODO, close.BLOCKED, close.MISSING)
QRMP_BANDS = ("Up to 1.5 Cr", "1.5 Cr to 5 Cr")  # Rule 61A: aggregate turnover up to ₹5 crore
LIMIT_TEXT = "30 November after the year, or the date the year's annual return is filed if earlier (s.16(4))"


def calendar(gstin: str | None = None, today=None) -> dict:
	"""{"today", "now": the open item due soonest (or None), "items": every item of every own GSTIN (or the one)}."""
	from accounts_intelligence.gst.other import itc04
	from accounts_intelligence.gst.reversal import rule37

	today = getdate(today or periods.today())
	gstins = [gstin] if gstin else [g for g in gst.company_gstins(gst.site_company()) if gst.is_own_gstin(g)]
	found = []
	with periods.once():
		filing = [g for g in gstins if not gst.is_isd(g)]
		if filing:
			rule37.work_out(filing, today)  # once for every GSTIN: each one's rows are read from this run
		moved = itc04.movements(today) if filing else None  # job work movements, read once
		for g in gstins:
			found += cases.calendar_items(g, today)  # notices, orders and applications of any registration
			if gst.is_isd(g):
				found.append(_gstr6(g, today))
				continue
			found += _monthly(g, today) + _quarterly(g, today) + [_itc04(g, today, moved)] + _yearly(g, today)
	open_ = [i for i in found if i["state"] in (OVERDUE, DUE) and i["due_date"]]
	now = min(open_, key=lambda i: (i["due_date"], i["state"] != OVERDUE)) if open_ else None
	return {"today": str(today), "now": now, "items": found}


def _item(key, cycle, gstin, title, period, due_on, state, count, detail, link=None, help_key=None) -> dict:
	return {
		"key": key, "cycle": cycle, "gstin": gstin, "title": title, "period": period,
		"due_date": str(due_on) if due_on else None, "state": state, "count": count, "detail": detail, "link": link,
		"help": help_key or key,
	}  # fmt: skip


def _label(gstin, period) -> str:
	"""Nov 2026, or Jul – Sep 2026 for a quarterly filer's return."""
	if periods.is_quarterly(gstin, period):
		first = periods.shift(period, -2)
		return f"{periods.month_label(first).split()[0]} – {periods.month_label(period)}"
	return periods.month_label(period)


def _fy_label(year: int) -> str:
	return f"{year}-{(year + 1) % 100:02d}"


def _fy(day) -> int:
	"""The first year of the financial year the day is in."""
	return day.year if day.month >= 4 else day.year - 1


def _start_fy() -> int:
	return _fy(periods.to_date(gst.start_period()))


# ── monthly / quarterly: the month close ────────────────────────────────────


def _close_items(gstin, period, cycle, today) -> list[dict]:
	"""The month close's steps of the return period, dated and judged as Month close does (close._due_of)."""
	data = frappe._dict(gstr1={})  # close._due_of reads each GSTR-1 row itself
	out = []
	for step in close.steps(gstin, period)["steps"]:
		if step["key"] == "annual":
			continue  # the yearly cycle's
		due_on, overdue, unknown = close._due_of(gstin, period, step, data, today)
		title = step["title"]
		if step["state"] == close.NA:
			state = NOT_YET  # close's n/a: GSTR-2B not out, nothing filed to tie out, the year not complete
		elif step["state"] not in OPEN:
			state = DONE
		elif overdue:
			state = OVERDUE
		elif unknown:
			state, title = UNKNOWN, f"{title}: not shown filed"
		else:
			state = DUE
		out.append(_item(f"close.{step['key']}", cycle, gstin, title, _label(gstin, period), due_on, state,
						 step["count"], step["detail"], step["link"]))  # fmt: skip
	return out


def _earlier(gstin, period, cycle, today) -> dict:
	"""Return periods before the one worked now, from the start period, whose GSTR-3B is not shown filed after its due
	date: known late when its status was checked since, else not known (Month close lists them, oldest first)."""
	from accounts_intelligence.gst import filing

	late, unknown, month = [], [], gst.start_period()
	while periods.key(month) < periods.key(period):
		if periods.return_period(gstin, month) == month and not periods.is_filed(gstin, month):
			due_on = due.gstr3b(gstin, month)
			if today > due_on:
				(late if filing.checked_since(gstin, "GSTR-3B", month, due_on) else unknown).append(month)
		month = periods.shift(month, 1)
	found = sorted(late + unknown, key=periods.key)
	if not found:
		return _item("earlier", cycle, gstin, "Earlier returns", None, None, DONE, 0,
					 "Every earlier GSTR-3B is shown filed.")  # fmt: skip
	span = periods.month_label(found[0]) + ("" if len(found) == 1 else f" – {periods.month_label(found[-1])}")
	parts = []
	if late:
		parts.append(f"{len(late)} known not filed")
	if unknown:
		parts.append(f"{len(unknown)} not checked since the due date (Pull now on Portal data checks them)")
	return _item("earlier", cycle, gstin, "Earlier returns not shown filed", span, due.gstr3b(gstin, found[0]),
				 OVERDUE if late else UNKNOWN, len(found), f"GSTR-3B of {span}: {'; '.join(parts)}. Close the oldest first.",
				 {"page": "close", "params": {"gstin": gstin, "period": found[0]}})  # fmt: skip


def _worked_period(gstin, today) -> tuple[str, bool]:
	"""(the return period worked now, quarterly): last month's return; a quarterly filer's last quarter that is over."""
	last_month = periods.shift(periods.period_of(today), -1)
	period = periods.return_period(gstin, last_month)
	quarterly = periods.is_quarterly(gstin, last_month)
	if quarterly and periods.key(period) > periods.key(last_month):
		period = periods.return_period(gstin, periods.shift(period, -3))  # the running quarter is not over
	return period, quarterly


def _monthly(gstin, today) -> list[dict]:
	period, quarterly = _worked_period(gstin, today)
	out = []
	if periods.key(period) >= periods.key(gst.start_period()) and not quarterly:
		out += _close_items(gstin, period, "monthly", today) + [_earlier(gstin, period, "monthly", today)]
	if quarterly:
		out += _qrmp_months(gstin, today)
	return out + [_rule37(gstin, today)]


def _qrmp_months(gstin, today) -> list[dict]:
	"""A quarterly filer's last month 1 / 2 of the running quarter that is over: IFF and PMT-06, dates to keep."""
	month = periods.shift(periods.period_of(today), -1)
	if int(month[:2]) % 3 == 0:
		return []
	label = periods.month_label(month)
	return [
		_item("iff", "monthly", gstin, "IFF (optional): B2B invoices of the month", label, due.following(month, 13),
			  INFO, 0, "Upload the month's B2B invoices on the IFF if your buyers want the credit before the quarter's "
			  "GSTR-1; otherwise they go in the quarter's GSTR-1. Not tracked here."),
		_item("pmt06", "monthly", gstin, "PMT-06: pay the month's tax", label, due.following(month, 25), INFO, 0,
			  "Deposit the month's tax by PMT-06: 35% of the last quarter's cash tax (fixed sum) or the tax worked out "
			  "on the month's books (self-assessment). Not tracked here."),
	]  # fmt: skip


def _gstr6(gstin, today) -> dict:
	month = periods.shift(periods.period_of(today), -1)
	return _item("gstr6", "monthly", gstin, "GSTR-6: the ISD return", periods.month_label(month),
				 due.following(month, 13), INFO, 0,
				 "The input service distributor files GSTR-6 by the 13th and distributes its credit by ISD invoices. "
				 "Not tracked here: see its ISD page.", {"page": "isd", "params": {"gstin": gstin}})  # fmt: skip


def _rule37_rows(gstin, today) -> list:
	"""The Reversals page's Rule 37 rows of the GSTIN (rule37.work_out, as of today: inside periods.once() the run of
	calendar() serves it)."""
	from accounts_intelligence.gst.reversal import rule37

	return [b for b in rule37.work_out([gstin], today) if b.gstin == gstin]


def _rule37(gstin, today) -> dict:
	"""Bills due under Rule 37 (state due on the Reversals page), dated by their period due's GSTR-3B and judged red /
	amber as rule37.severity is; bills the payment ledger cannot judge (state None) make it not known."""
	from accounts_intelligence.gst.reversal import DUE as REVERSAL_DUE
	from accounts_intelligence.gst.reversal import rule37

	title = "Rule 37: bills unpaid at 180 days"
	link = {"page": "reversals", "params": {"gstin": gstin, "rule": "Rule 37"}}
	rows = _rule37_rows(gstin, today)
	due_rows = [b for b in rows if b.state == REVERSAL_DUE]
	unknown = [b for b in rows if b.state is None]
	note = (f" {len(unknown)} more cannot be judged: the payment ledger has no entry for them (what was unpaid is not "
			"known; see the note on Reversals)." if unknown else "")  # fmt: skip
	if due_rows:
		first = min(due_rows, key=lambda b: periods.key(b.period_due))
		late = any(rule37.severity(gstin, b.period_due, today) == "red" for b in due_rows)
		detail = (f"{len(due_rows)} bill(s) not paid within 180 days: reverse their ITC, along with interest, in the GSTR-3B "
				  f"of their period due (the earliest {_label(gstin, first.period_due)}); reclaim it once paid.{note}")  # fmt: skip
		return _item("rule37", "monthly", gstin, title, _label(gstin, first.period_due), due.gstr3b(gstin, first.period_due),
					 OVERDUE if late else DUE, len(due_rows), detail, link)  # fmt: skip
	if unknown:
		return _item("rule37", "monthly", gstin, title, None, None, UNKNOWN, len(unknown), note.strip(), link)
	return _item("rule37", "monthly", gstin, title, None, None, DONE, 0,
				 "No claimed bill is unpaid at day 180.", link)  # fmt: skip


def _quarterly(gstin, today) -> list[dict]:
	period, quarterly = _worked_period(gstin, today)
	if quarterly:
		if periods.key(period) < periods.key(gst.start_period()):
			return []
		return _close_items(gstin, period, "quarterly", today) + [_earlier(gstin, period, "quarterly", today)]
	return _qrmp_window(gstin, today)


def _qrmp_window(gstin, today) -> list[dict]:
	"""Rule 61A(1): the option for a quarter is open from the 1st of the second month of the quarter before it to the
	last day of the quarter's first month. Shown to a GSTIN with aggregate turnover up to ₹5 crore."""
	from accounts_intelligence.gst.liability import interest

	band = interest.band(gstin, periods.period_of(today))
	if band and band not in QRMP_BANDS:
		return []
	first = today.month in (1, 4, 7, 10)
	quarter_first = periods.period_of(today) if first else periods.shift(
		periods.period_of(today), 3 - (today.month - 1) % 3)  # fmt: skip
	closes = get_last_day(periods.to_date(quarter_first))
	last = periods.shift(quarter_first, 2)
	quarter = f"{periods.month_label(quarter_first).split()[0]} – {periods.month_label(last)}"
	detail = (f"{gstin} files monthly. The option to file quarterly (QRMP) from {quarter} is open until "
			  f"{closes.strftime('%d %b %Y')} (Rule 61A).")  # fmt: skip
	if not band:
		detail += (" The aggregate turnover band is not set (Accounts Intelligence Settings): QRMP is open only up to "
				   "₹5 crore.")  # fmt: skip
	return [_item("qrmp", "quarterly", gstin, "Monthly or quarterly (QRMP)", quarter, closes, INFO, 0, detail)]


# ── half-yearly ─────────────────────────────────────────────────────────────


def _itc04(gstin, today, moved) -> dict:
	"""The GSTIN's ITC-04 due soonest that is not filed (or the latest filed), half-yearly or yearly by its turnover."""
	from accounts_intelligence.gst.other import itc04

	half_yearly, _basis = itc04.frequency(gstin, _fy(today))
	cycle = "half_yearly" if half_yearly else "yearly"
	link = {"page": "jobwork", "params": {"gstin": gstin}}
	rows = [r for r in itc04.view(gstin, today, moved)["itc04"] if r["gstin"] == gstin]
	if not rows:
		return _item("itc04", cycle, gstin, "ITC-04: goods sent for job work", None, None, NA, 0,
					 "No goods sent to or back from a job worker: no ITC-04 to file.", link)  # fmt: skip
	pending = sorted((r for r in rows if not r["filed"]), key=lambda r: r["due_date"])
	row = pending[0] if pending else rows[-1]
	state = DONE if row["filed"] else OVERDUE if today > getdate(row["due_date"]) else DUE
	detail = (f"{row['movements']} movement(s) to report in ITC-04 {row['period']} ({row['basis']}). "
			  + ("Marked filed." if row["filed"] else "File it on the portal, then mark it filed on the Job work page."))  # fmt: skip
	return _item("itc04", cycle, gstin, "ITC-04: goods sent for job work", row["period"], row["due_date"], state,
				 len(pending), detail, link)  # fmt: skip


# ── yearly ──────────────────────────────────────────────────────────────────


def _yearly(gstin, today) -> list[dict]:
	return _gstr9(gstin, today) + _limits_16_4(gstin, today) + [_rule37a_item(gstin, today), _rule42(gstin, today),
																_lut(gstin, today)]  # fmt: skip


def _gstr9(gstin, today) -> list[dict]:
	"""GSTR-9 / 9C of every year from the start year to the running one. Its filing is not recorded (India Compliance
	does not keep it): after 31 December a year is "not shown filed", never done; before, ready to file at best."""
	from accounts_intelligence.gst.annual import year as annual

	out = []
	for year in range(_start_fy(), _fy(today) + 1):
		state = annual.state(gstin, year)
		due_on = state["due"]
		link = {"page": "annual", "params": {"gstin": gstin, "fy": state["fy"]}}
		title = "GSTR-9 / 9C: annual return"
		year_end = datetime.date(year + 1, 3, 31)
		if today <= year_end:
			out.append(_item(f"gstr9.{year}", "yearly", gstin, title, _fy_label(year), due_on, INFO, 0,
							 f"The year runs to {year_end.strftime('%d %b %Y')}; GSTR-9 is filed after it, by "
							 f"{due_on.strftime('%d %b %Y')}.", link, "gstr9"))  # fmt: skip
			continue
		ready = state["computed"] and state["complete"] and not state["open"] and not state["not_known"]
		if ready:
			detail = "Ready to file: worked out, complete, every check made and none open. File it on the portal."
		elif not state["computed"]:
			detail = f"Not worked out yet: open the Annual page for FY {_fy_label(year)}."
		elif state["open"]:
			detail = f"{len(state['open'])} check(s) open before it can be filed."
		elif state["not_known"]:
			detail = "Complete, but " + "; ".join(f"{c['check']}: {c['why'].rstrip('.')}" for c in state["not_known"]) + "."
		else:
			detail = "Not final yet: " + (state["missing"][0] if state["missing"] else "the year's returns are not all in.")
		if today > due_on:
			out.append(_item(f"gstr9.{year}", "yearly", gstin, f"{title}: not shown filed", _fy_label(year), due_on,
							 UNKNOWN, len(state["open"]), "Filing of GSTR-9 is not recorded here: if it is not filed, it "
							 f"is late since {due_on.strftime('%d %b %Y')}. {detail}", link, "gstr9"))  # fmt: skip
		else:
			out.append(_item(f"gstr9.{year}", "yearly", gstin, title, _fy_label(year), due_on, DUE, len(state["open"]),
							 detail, link, "gstr9"))  # fmt: skip
	return out


def _issues(gstin) -> list[dict]:
	from accounts_intelligence.gst import cache

	return cache.issues_of([gstin]).get(gstin, [])


def _quarterly_filer(gstin, period, today) -> bool:
	"""Whether the GSTIN files the period's return quarterly: its preference that year, else its preference today."""
	return periods.is_quarterly(gstin, period) or periods.is_quarterly(gstin, periods.period_of(today))


def _limits_16_4(gstin, today) -> list[dict]:
	"""One item per Section 16(4) limit with unclaimed bills (R15, not explained): lost (red, from the start period),
	posted before the start period (not known, never lost), and to claim by the limit kept apart; with none, the
	limit that comes next. An R15 item's period is the bill's last claim period: its year's limit is 30 November."""
	link = {"page": "issues", "params": {"gstin": gstin, "code": "R15"}}
	by_limit = {}
	for issue in _issues(gstin):
		if issue["code"] == "R15" and not issue.get("explained") and periods.is_valid(issue.get("period")):
			by_limit.setdefault(int(issue["period"][2:]), []).append(issue)
	out = []
	for limit_year, found in sorted(by_limit.items()):
		limit = datetime.date(limit_year, 11, 30)
		year = limit_year - 1
		lost = [i for i in found if i.get("severity") == "red"]
		unknown = [i for i in found if i.get("before_start")]
		near = [i for i in found if i not in lost and i not in unknown]
		parts = []
		if lost:
			parts.append(f"{len(lost)} past the limit: their credit is lost (explain each)")
		if unknown:
			parts.append(f"{len(unknown)} posted before the GST start period: confirm they were claimed in an earlier return")
		if near:
			parts.append(f"{len(near)} to claim in {_last_return(gstin, year, today)} at the latest")
		state = OVERDUE if lost or (unknown and today > limit) else DUE
		out.append(_item(f"itc_16_4.{year}", "yearly", gstin, "Section 16(4): last day for the year's credit",
						 _fy_label(year), limit, state, len(found),
						 f"Unclaimed bills of FY {_fy_label(year)}: {'; '.join(parts)}. The limit is {LIMIT_TEXT}.",
						 link, "itc_16_4"))  # fmt: skip
	if not out:
		year = _fy(today) - 1 if today <= datetime.date(_fy(today), 11, 30) and _fy(today) - 1 >= _start_fy() else _fy(today)
		limit = datetime.date(year + 1, 11, 30)
		out.append(_item(f"itc_16_4.{year}", "yearly", gstin, "Section 16(4): last day for the year's credit",
						 _fy_label(year), limit, DONE, 0,
						 f"No unclaimed bill is near its limit. ITC of FY {_fy_label(year)} can be claimed until "
						 f"{limit.strftime('%d %b %Y')} — {_last_return(gstin, year, today)} at the latest — or until "
						 "the year's annual return is filed, if earlier.", link, "itc_16_4"))  # fmt: skip
	return out


def _last_return(gstin, year, today) -> str:
	"""The last GSTR-3B that can carry the year's credit: October's, a quarterly filer's Jul – Sep."""
	if _quarterly_filer(gstin, f"09{year + 1}", today):
		return f"the Jul – Sep {year + 1} GSTR-3B"
	return f"the October {year + 1} GSTR-3B"


def _rule37a(gstin, today) -> tuple[list, list]:
	from accounts_intelligence.gst.reversal import rule37a

	judged, unknown = rule37a.work_out([gstin], today)
	return [b for b in judged if b.gstin == gstin], [b for b in unknown if b.gstin == gstin]


def _rule37a_item(gstin, today) -> dict:
	"""Rule 37A: credit on bills whose supplier had not filed its GSTR-3B by 30 September after the year is reversed by
	30 November (the Reversals page's rows); bills with no GSTR-2A to tell make it not known."""
	from accounts_intelligence.gst.reversal import DUE as REVERSAL_DUE
	from accounts_intelligence.gst.reversal import rule37a

	title = "Rule 37A: suppliers who did not file GSTR-3B"
	link = {"page": "reversals", "params": {"gstin": gstin, "rule": "Rule 37A"}}
	judged, unknown = _rule37a(gstin, today)
	due_rows = [b for b in judged if b.state == REVERSAL_DUE]
	if due_rows:
		first = min(due_rows, key=lambda b: b.year)
		late = any(rule37a.severity(b, today) == "red" for b in due_rows)
		return _item("rule37a", "yearly", gstin, title, _fy_label(first.year), rule37a.reverse_by(first.year),
					 OVERDUE if late else DUE, len(due_rows),
					 f"{len(due_rows)} bill(s) whose supplier had not filed GSTR-3B by 30 Sep {first.year + 1}: reverse "
					 f"their ITC by {rule37a.reverse_by(first.year).strftime('%d %b %Y')} (not reversed by then, it is "
					 "payable with interest); reclaim it once the supplier files.", link)  # fmt: skip
	if unknown:
		return _item("rule37a", "yearly", gstin, title, None, None, UNKNOWN, len(unknown),
					 f"{len(unknown)} claimed bill(s) cannot be checked: GSTR-2A of their supplier's period is not "
					 "downloaded (or was downloaded before 30 September). See the note on Reversals.", link)  # fmt: skip
	year = _fy(today) - 1 if today > rule37a.supplier_deadline(_fy(today) - 1) else _fy(today) - 2
	if year < _start_fy():
		year = _start_fy()
		return _item("rule37a", "yearly", gstin, title, _fy_label(year), rule37a.reverse_by(year), NOT_YET, 0,
					 f"FY {_fy_label(year)} is checked from 1 Oct {year + 1}: credit on bills whose supplier has not "
					 f"filed GSTR-3B by 30 Sep {year + 1} is reversed by 30 Nov {year + 1}.", link)  # fmt: skip
	return _item("rule37a", "yearly", gstin, title, _fy_label(year), rule37a.reverse_by(year), DONE, 0,
				 f"No bill of FY {_fy_label(year)} is due: every supplier checked had filed by 30 Sep {year + 1}.",
				 link)  # fmt: skip


def _rule42(gstin, today) -> dict:
	"""Rules 42 / 43: the year's final reversal, before the coming September return's due date."""
	year = _fy(today) - 1
	if year < _start_fy() or today > due.gstr3b(gstin, f"09{year + 1}"):
		year += 1
	return _item("rule42", "yearly", gstin, "Rules 42 / 43: the year's final reversal", _fy_label(year),
				 due.gstr3b(gstin, f"09{year + 1}"), INFO, 0,
				 f"Work out the common credit of FY {_fy_label(year)} for the whole year and add any excess reversal, "
				 f"with interest from 1 April {year + 1}, in a return up to September {year + 1} (Rule 42(2)).",
				 {"page": "reversals", "params": {"gstin": gstin, "rule": "Rule 42"}})  # fmt: skip


def _lut(gstin, today) -> dict:
	year = _fy(today) + 1
	return _item("lut", "yearly", gstin, "LUT for exports without IGST", _fy_label(year), datetime.date(year, 3, 31),
				 INFO, 0, f"Exporting (or supplying to SEZ) without paying IGST needs a Letter of Undertaking for each "
				 f"year: file the one for FY {_fy_label(year)} on the portal (RFD-11) before it starts.")  # fmt: skip
