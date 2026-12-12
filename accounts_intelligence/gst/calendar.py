"""The compliance calendar: every GST duty of a GSTIN, by cycle, as a senior accountant runs them — each with its due
date, state, how many things are open, what to do and the page that does it. The Dashboard shows the one due
soonest ("now") and the four cycles below it; the help guide explains each item by its "help" key.

	monthly      the return period being worked now (last month): the month close's steps (gst/close.py: portal data,
	             sales ready, GSTR-1, purchases matched, IMS, claims and reversals, other returns, GSTR-3B filed,
	             tie-out), each due with the return it is about (GSTR-1 the 11th, GSTR-3B the 20th); earlier months not
	             filed, as one item. A quarterly (QRMP) filer has no monthly return: its months 1 and 2 have the
	             optional IFF (13th) and the PMT-06 payment (25th), dates only (not tracked here).
	quarterly    a QRMP filer: the month close of its last quarter (GSTR-1 the 13th, GSTR-3B the 22nd / 24th). A
	             monthly filer: when the window to switch to QRMP for the next quarter closes.
	half_yearly  ITC-04 (job work), half-yearly above ₹5 crore turnover (25 Oct, 25 Apr; annual otherwise: yearly);
	             Rule 37: claimed bills unpaid near or past day 180.
	yearly       GSTR-9 / 9C (31 Dec after the year), the Section 16(4) limit for the year's credit (30 Nov after it),
	             the Rules 42 / 43 final reversal (before the September return after it), the export LUT (before the
	             year starts).

States: done, due (open, not past its date), overdue (open, past it), na (does not apply), info (a date to keep: not
tracked here). Read only: nothing is worked out here that its own page does not work out.
"""

import datetime

from frappe.utils import get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import close, due, periods

CYCLES = ("monthly", "quarterly", "half_yearly", "yearly")
DONE, DUE, OVERDUE, NA, INFO = "done", "due", "overdue", "na", "info"
STATES = (DONE, DUE, OVERDUE, NA, INFO)
OPEN = (close.TODO, close.BLOCKED, close.MISSING)
GSTR1_STEPS = close.GSTR1_STEPS
RULE37_AHEAD = 30  # days: a bill whose day 180 comes within them is a warning


def calendar(gstin: str | None = None, today=None) -> dict:
	"""{"today", "now": the open item due soonest (or None), "items": every item of every own GSTIN (or the one)}."""
	today = getdate(today or periods.today())
	gstins = [gstin] if gstin else [g for g in gst.return_gstins() if gst.is_own_gstin(g)]
	found = []
	with periods.cached():
		for g in gstins:
			if gst.is_isd(g):
				continue  # an ISD files GSTR-6: none of these returns
			found += _monthly(g, today) + _quarterly(g, today) + _half_yearly(g, today) + _yearly(g, today)
	open_ = [i for i in found if i["state"] in (OVERDUE, DUE) and i["due_date"]]
	now = min(open_, key=lambda i: (i["due_date"], i["state"] != OVERDUE)) if open_ else None
	return {"today": str(today), "now": now, "items": found}


def _item(key, cycle, gstin, title, period, due_on, state, count, detail, link=None, help_key=None) -> dict:
	return {
		"key": key, "cycle": cycle, "gstin": gstin, "title": title, "period": period,
		"due_date": str(due_on) if due_on else None, "state": state, "count": count, "detail": detail, "link": link,
		"help": help_key or key,
	}  # fmt: skip


def _dated(state_open: bool, due_on, today) -> str:
	if not state_open:
		return DONE
	return OVERDUE if due_on and today > getdate(due_on) else DUE


def _label(gstin, period) -> str:
	"""Nov 2026, or Jul – Sep 2026 for a quarterly filer's return."""
	if periods.is_quarterly(gstin, period):
		first = periods.shift(period, -2)
		return f"{periods.month_label(first).split()[0]} – {periods.month_label(period)}"
	return periods.month_label(period)


def _close_items(gstin, period, cycle, today) -> list[dict]:
	"""The month close's steps of the return period, each due with the return it is about."""
	from accounts_intelligence.gst.sales import gstr1

	gstr1_due = gstr1.row_of(gstin, period)["due_date"]
	gstr3b_due = due.gstr3b(gstin, period)
	out = []
	for step in close.steps(gstin, period)["steps"]:
		if step["key"] == "annual":
			continue  # the yearly cycle's
		due_on = gstr1_due if step["key"] in GSTR1_STEPS else gstr3b_due
		state = NA if step["state"] == close.NA else _dated(step["state"] in OPEN, due_on, today)
		out.append(_item(f"close.{step['key']}", cycle, gstin, step["title"], _label(gstin, period), due_on, state,
						 step["count"], step["detail"], step["link"]))  # fmt: skip
	return out


def _earlier(gstin, period, cycle, today) -> dict:
	"""Return periods before the one worked now, from the start period, whose GSTR-3B is not shown filed after its due
	date: one item (they are on the Month close page, oldest first)."""
	late, month = [], gst.start_period()
	while periods.key(month) < periods.key(period):
		filed_in = periods.return_period(gstin, month)
		if filed_in == month and not periods.is_filed(gstin, month) and today > due.gstr3b(gstin, month):
			late.append(month)
		month = periods.shift(month, 1)
	link = {"page": "close", "params": {"gstin": gstin, "period": late[0]}} if late else None
	if not late:
		return _item("earlier", cycle, gstin, "Earlier returns", None, None, DONE, 0,
					 "Every earlier GSTR-3B is shown filed.", link)  # fmt: skip
	span = periods.month_label(late[0]) + ("" if len(late) == 1 else f" – {periods.month_label(late[-1])}")
	return _item("earlier", cycle, gstin, "Earlier returns not filed", span, due.gstr3b(gstin, late[0]), OVERDUE,
				 len(late), f"GSTR-3B of {len(late)} earlier period(s) not shown filed: {span}. Close the oldest first.",
				 link)  # fmt: skip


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
	if periods.key(period) < periods.key(gst.start_period()):
		return []
	if not quarterly:
		return _close_items(gstin, period, "monthly", today) + [_earlier(gstin, period, "monthly", today)]
	# a QRMP filer: the running quarter's last month 1 / 2 that is over (IFF and PMT-06 are not tracked here)
	month = periods.shift(periods.period_of(today), -1)
	if int(month[:2]) % 3 == 0:
		return []
	label = periods.month_label(month)
	return [
		_item("iff", "monthly", gstin, "IFF (optional): B2B invoices of the month", label, due.following(month, 13),
			  INFO, 0, "Upload the month's B2B invoices on the IFF if your buyers want the credit before the quarter's "
			  "GSTR-1; otherwise they go in the quarter's GSTR-1."),
		_item("pmt06", "monthly", gstin, "PMT-06: pay the month's tax", label, due.following(month, 25), INFO, 0,
			  "Deposit the month's tax by PMT-06: 35% of the last quarter's cash tax (fixed sum) or the tax worked out "
			  "on the month's books (self-assessment). Not tracked here."),
	]  # fmt: skip


def _quarterly(gstin, today) -> list[dict]:
	period, quarterly = _worked_period(gstin, today)
	if quarterly:
		if periods.key(period) < periods.key(gst.start_period()):
			return []
		return _close_items(gstin, period, "quarterly", today) + [_earlier(gstin, period, "quarterly", today)]
	# a monthly filer: the window to switch to QRMP for the next quarter closes at the end of its first month
	this_quarter_end = f"{((today.month - 1) // 3 + 1) * 3:02d}{today.year}"
	next_first = periods.shift(this_quarter_end, 1)
	closes = get_last_day(periods.to_date(next_first))
	return [
		_item("qrmp", "quarterly", gstin, "Monthly or quarterly (QRMP)", None, closes, INFO, 0,
			  f"{gstin} files monthly. With turnover up to ₹5 crore it may file quarterly (QRMP) from "
			  f"{_label_quarter(next_first)}: choose on the portal by {closes.strftime('%d %b %Y')}."),
	]  # fmt: skip


def _label_quarter(first_month: str) -> str:
	last = periods.shift(first_month, 2)
	return f"{periods.month_label(first_month).split()[0]} – {periods.month_label(last)}"


def _fy(today) -> int:
	"""The first year of the financial year today is in."""
	return today.year if today.month >= 4 else today.year - 1


def _start_fy() -> int:
	start = periods.to_date(gst.start_period())
	return _fy(start)


def _half_yearly(gstin, today) -> list[dict]:
	return [_itc04(gstin, today), _rule37(gstin, today)]


def _itc04(gstin, today) -> dict:
	"""The GSTIN's ITC-04 due soonest that is not filed (or the latest filed), half-yearly or yearly by its turnover."""
	from accounts_intelligence.gst.other import itc04

	half_yearly, basis = itc04.frequency(gstin, _fy(today))
	cycle = "half_yearly" if half_yearly else "yearly"
	link = {"page": "jobwork", "params": {"gstin": gstin}}
	rows = [r for r in itc04.view(gstin, today)["itc04"] if r["gstin"] == gstin]
	if not rows:
		return _item("itc04", cycle, gstin, "ITC-04: goods sent for job work", None, None, NA, 0,
					 "No goods sent to or back from a job worker: no ITC-04 to file.", link)  # fmt: skip
	pending = sorted((r for r in rows if not r["filed"]), key=lambda r: r["due_date"])
	row = pending[0] if pending else rows[-1]
	state = _dated(not row["filed"], row["due_date"], today)
	detail = (f"{row['movements']} movement(s) to report in ITC-04 {row['period']} ({row['basis']}). "
			  + ("Filed." if row["filed"] else "File it on the portal, then mark it filed on the Job work page."))  # fmt: skip
	return _item("itc04", cycle, gstin, "ITC-04: goods sent for job work", row["period"], row["due_date"], state,
				 len(pending), detail, link)  # fmt: skip


def _rule37(gstin, today) -> dict:
	"""Claimed bills unpaid at day 180 (reversal due) and those whose day 180 comes within RULE37_AHEAD days."""
	from accounts_intelligence.gst.reversal import DUE as REVERSAL_DUE

	rows = _rule37_rows(gstin, today)
	due_now = [b for b in rows if getdate(b.day_180) <= today and b.state == REVERSAL_DUE]
	soon = [b for b in rows if getdate(b.day_180) > today and b.unpaid]
	link = {"page": "reversals", "params": {"gstin": gstin, "rule": "Rule 37"}}
	count = len(due_now) + len(soon)
	if not count:
		return _item("rule37", "half_yearly", gstin, "Rule 37: bills unpaid at 180 days", None, None, DONE, 0,
					 "No claimed bill is unpaid at day 180 or near it.", link)  # fmt: skip
	# a bill past day 180 is reversed in the return being worked now; one nearing it is paid by its day 180
	period, _quarterly = _worked_period(gstin, today)
	due_on = due.gstr3b(gstin, period) if due_now else min(getdate(b.day_180) for b in soon)
	detail = (f"{len(due_now)} due: reverse their ITC in GSTR-3B {_label(gstin, period)} (reclaimed once paid). "
			  f"{len(soon)} more reach day 180 within {RULE37_AHEAD} days: pay them to keep the credit.")  # fmt: skip
	return _item("rule37", "half_yearly", gstin, "Rule 37: bills unpaid at 180 days", None, due_on,
				 _dated(True, due_on, today), count, detail, link)  # fmt: skip


def _rule37_rows(gstin, today) -> list:
	from accounts_intelligence.gst.reversal import rule37

	return [b for b in rule37.work_out([gstin], today, ahead=RULE37_AHEAD) if b.gstin == gstin]


def _yearly(gstin, today) -> list[dict]:
	start = _start_fy()
	fy = _fy(today)
	out = []
	# GSTR-9 / 9C: the last year whose due date has not passed (from the start year)
	year = fy - 1 if fy - 1 >= start and today <= datetime.date(fy, 12, 31) else fy
	out.append(_gstr9(gstin, year, today))
	# Section 16(4): the year whose credit limit (30 Nov after it) comes next
	year_16_4 = fy - 1 if fy - 1 >= start and today <= datetime.date(fy, 11, 30) else fy
	out.append(_limit_16_4(gstin, year_16_4, today))
	# Rules 42 / 43: the final reversal of the last complete year, before the September return after it
	year_42 = fy - 1 if fy - 1 >= start else fy
	september = f"09{year_42 + 1}"
	out.append(_item("rule42", "yearly", gstin, "Rules 42 / 43: the year's final reversal", _fy_label(year_42),
					 due.gstr3b(gstin, september), INFO, 0,
					 f"Work out the common credit of FY {_fy_label(year_42)} for the whole year and book the difference "
					 f"from the monthly reversals in a return up to September {year_42 + 1}.",
					 {"page": "reversals", "params": {"gstin": gstin, "rule": "Rule 42"}}))  # fmt: skip
	out.append(_item("lut", "yearly", gstin, "LUT for exports without IGST", _fy_label(fy + 1),
					 datetime.date(fy + 1, 3, 31), INFO, 0,
					 f"Exporting (or supplying to SEZ) without paying IGST needs a Letter of Undertaking for each "
					 f"year: file the one for FY {_fy_label(fy + 1)} on the portal (RFD-11) before it starts."))  # fmt: skip
	return out


def _fy_label(year: int) -> str:
	return f"{year}-{(year + 1) % 100:02d}"


def _gstr9(gstin, year, today) -> dict:
	from accounts_intelligence.gst.annual import year as annual

	state = annual.state(gstin, year)
	link = {"page": "annual", "params": {"gstin": gstin, "fy": state["fy"]}}
	due_on = state["due"]
	if state["computed"] and state["complete"] and not state["open"]:
		return _item("gstr9", "yearly", gstin, "GSTR-9 / 9C: annual return", _fy_label(year), due_on, DONE, 0,
					 "Worked out and complete, no check open: file it on the portal.", link)  # fmt: skip
	year_end = datetime.date(year + 1, 3, 31)
	if today <= year_end:
		return _item("gstr9", "yearly", gstin, "GSTR-9 / 9C: annual return", _fy_label(year), due_on, INFO, 0,
					 f"The year runs to {year_end.strftime('%d %b %Y')}; GSTR-9 is filed after it, by "
					 f"{due_on.strftime('%d %b %Y')}.", link)  # fmt: skip
	if not state["computed"]:
		detail = f"Not worked out yet: open the Annual page for FY {_fy_label(year)}."
	elif state["open"]:
		detail = f"{len(state['open'])} check(s) open before it can be filed."
	else:
		detail = "Not final yet: " + (state["missing"][0] if state["missing"] else "the year's returns are not all in.")
	return _item("gstr9", "yearly", gstin, "GSTR-9 / 9C: annual return", _fy_label(year), due_on,
				 _dated(True, due_on, today), len(state["open"]), detail, link)  # fmt: skip


def _issues(gstin) -> list[dict]:
	from accounts_intelligence.gst import cache

	return cache.issues_of([gstin]).get(gstin, [])


def _limit_16_4(gstin, year, today) -> dict:
	"""Unclaimed bills near or past their Section 16(4) limit (R15, not explained), of the earliest limit among them;
	with none, the limit that comes next."""
	limit = datetime.date(year + 1, 11, 30)
	late = [i for i in _issues(gstin) if i["code"] == "R15" and not i.get("explained")]
	link = {"page": "claims", "params": {"gstin": gstin, "tab": "missed"}}
	# an R15 item's period is the bill's last claim period (October after its year): its limit is 30 November then
	limits = sorted({datetime.date(int(i["period"][2:]), 11, 30) for i in late if periods.is_valid(i.get("period"))})
	if limits:
		limit = limits[0]
		year = limit.year - 1
		late = [i for i in late if periods.is_valid(i.get("period")) and int(i["period"][2:]) == limit.year]
	if not late:
		return _item("itc_16_4", "yearly", gstin, "Section 16(4): last day for the year's credit", _fy_label(year),
					 limit, DONE, 0, f"ITC of FY {_fy_label(year)} can be claimed until {limit.strftime('%d %b %Y')} "
					 "(the October GSTR-3B). No unclaimed bill is near the limit.", link)  # fmt: skip
	# R15 (gst/red.py): past the limit from the start period is lost (red); a bill posted before the GST start period is
	# "not known" (whether a return before it claimed the bill), never lost; the rest are to claim by the limit
	lost = [i for i in late if i.get("severity") == "red"]
	unknown = [i for i in late if i.get("before_start")]
	near = [i for i in late if i not in lost and i not in unknown]
	parts = []
	if lost:
		parts.append(f"{len(lost)} past the limit: their credit is lost (explain each on Claims)")
	if unknown:
		parts.append(f"{len(unknown)} posted before the GST start period: confirm they were claimed in an earlier return")
	if near:
		parts.append(f"{len(near)} to claim by {limit.strftime('%d %b %Y')}")
	detail = f"Unclaimed bills of FY {_fy_label(year)} (limit {limit.strftime('%d %b %Y')}): " + "; ".join(parts) + "."
	state = OVERDUE if lost or (unknown and today > limit) else DUE
	return _item("itc_16_4", "yearly", gstin, "Section 16(4): last day for the year's credit", _fy_label(year), limit,
				 state, len(late), detail, link)  # fmt: skip

