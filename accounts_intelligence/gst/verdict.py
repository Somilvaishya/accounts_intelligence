"""Is GST in order (round 3, B3)? One answer for the company (or one GSTIN) on top of the Overview, with the lines that
say why not, in this order, each only when it has something:

	returns overdue        red    GSTR-1 / GSTR-3B known not filed after their due date (gst/filing.py)
	status not known       amber  returns past their due date whose filing status was not checked since
	notices due            red / amber  notices, orders and applications overdue (red) or due within 7 days (amber;
	                                    gst/cases.py); a closed one never
	red issues             red    unexplained red issues of every area but missing data (the Issues page's count)
	ITC lost or expiring   red / amber  R15: unclaimed bills past (red) or near (amber) their Section 16(4) limit, posted
	                                    from the start period on
	before the start       amber  R15 of bills posted before the start period: claimed in a return before it or not is
	                              not known
	reversals to book      red / amber  V1, V3 not reclaimed, V4 short, and Rules 42 / 43 rows left in draft
	data missing           red / amber  D-items (D8, another PAN's GSTIN, is setup: not counted)
In order only when no line is red and no return's status is unknown: amber lines are to watch, not wrong. Read from
what the Overview reads (the cached issues; the stored GSTR-1 / GSTR-3B statuses): nothing is worked out here.
"""

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, cases, close, periods

RED, AMBER = "red", "amber"


def _plural(count: int, word: str, plural: str | None = None) -> str:
	return f"{count} {word if count == 1 else (plural or word + 's')}"


def _total(items) -> float:
	return flt(sum(flt(i["amounts"].get(h)) for i in items for h in bills.HEADS), 2)


def _named(found: list[tuple], many: bool) -> str:
	"""Each return with its periods, oldest first: "GSTR-1 Apr 2026 – Nov 2026 (8), GSTR-3B Oct 2026" (… of a GSTIN
	when the verdict is the company's with more than one)."""
	groups = {}
	for gstin, kind, period in found:
		groups.setdefault((gstin, kind), []).append(period)
	names = []
	for (gstin, kind), found_periods in groups.items():
		span = close._span(found_periods)
		count = f" ({len(found_periods)})" if len(found_periods) > 1 else ""
		names.append(f"{kind} {span}{count}" + (f" of {gstin}" if many else ""))
	return ", ".join(names)


def returns(gstins) -> tuple[list, list]:
	"""([(gstin, return, period)] overdue, [(gstin, return, period)] whose status is not known), oldest first."""
	from accounts_intelligence.gst import due
	from accounts_intelligence.gst.liability import gstr3b
	from accounts_intelligence.gst.sales import gstr1

	overdue, unknown, day = [], [], getdate()
	with periods.cached():
		for g in gstins:
			one = gstr1.stored_statuses({(g, p) for p in gstr1.return_periods(g)})
			three = gstr3b.stored_statuses({(g, p) for p in gstr3b.return_periods(g)})
			for (kind, statuses) in (("GSTR-1", one), ("GSTR-3B", three)):
				for (_g, period), status in statuses.items():
					if status == gstr1.UNKNOWN:
						unknown.append((g, kind, period))
					elif status == gstr1.OVERDUE or (
						status == gstr3b.NOT_FILED and day > due.gstr3b(g, period)
					):
						overdue.append((g, kind, period))
	order = lambda found: sorted(found, key=lambda r: (periods.key(r[2]), r[1] != "GSTR-1", r[0]))  # noqa: E731
	return order(overdue), order(unknown)


def _draft_reversals(gstins) -> int:
	from accounts_intelligence.gst.reversal import DOCTYPE, DRAFT, RULE_42, RULE_43

	if not gstins:
		return 0
	return frappe.db.count(DOCTYPE, {"gstin": ["in", list(gstins)], "rule": ["in", [RULE_42, RULE_43]], "status": DRAFT})


def work_out(gstin: str | None = None) -> dict:
	from accounts_intelligence.gst import cache, views

	gstins = views._gstins(gstin)
	found = [i for items in cache.issues_of(gstins).values() for i in items] if gstins else []
	own = {"gstin": gstin} if gstin else {}
	many = len(gstins) > 1
	lines, phrases = [], []

	def line(tone, text, count, amount, link, phrase, kind=None):
		lines.append({"tone": tone, "text": text, "count": count, "amount": amount, "link": link, "kind": kind})
		phrases.append(phrase)

	overdue, unknown = returns(gstins)
	if overdue:
		g, _kind, period = overdue[0]
		line(RED, f"{_plural(len(overdue), 'return')} overdue: {_named(overdue, many)}.", len(overdue), None,
			 {"page": "close", "params": {"gstin": g, "period": period}}, f"{_plural(len(overdue), 'return')} overdue")  # fmt: skip
	if unknown:
		line(
			AMBER,
			f"{_plural(len(unknown), 'return')} whose filing status is not known (not checked since the due date): "
			f"{_named(unknown, many)}. Fetch it on Portal data.",
			len(unknown), None, {"page": "portal", "params": {"gstin": unknown[0][0]}},
			f"{_plural(len(unknown), 'status', 'statuses')} not known",
		)  # fmt: skip
	due_cases = cases.summary(cases.due(gstins))  # round 6: notices and applications due within 7 days or overdue
	if due_cases:
		line(due_cases["tone"], f"{due_cases['title']}: {due_cases['detail']}", due_cases["count"], due_cases["amount"],
			 cases.link(gstin), due_cases["title"], "cases")  # fmt: skip
	red = [i for i in found if i["area"] != "data" and not i["explained"] and i["severity"] == RED]
	if red:
		line(RED, f"{_plural(len(red), 'red issue')} not explained.", len(red), None, {"page": "issues", "params": own},
			 _plural(len(red), "red issue"))  # fmt: skip
	r15 = [i for i in found if i["code"] == "R15" and not i["explained"]]
	# Round 3, R0: a bill posted before the start period may have been claimed in a return before it (not known): it is
	# not counted as lost or expiring, but on a line of its own
	before = [i for i in r15 if i.get("before_start")]
	r15 = [i for i in r15 if not i.get("before_start")]
	if r15:
		lost = [i for i in r15 if i["severity"] == RED]
		amount = _total(r15)
		line(
			RED if lost else AMBER,
			f"ITC lost or expiring under Section 16(4): {gst.money(amount)} on {_plural(len(r15), 'bill')} unclaimed "
			f"({len(lost)} past the limit, {len(r15) - len(lost)} near it).",
			len(r15), amount, {"page": "issues", "params": {**own, "code": "R15"}},
			f"ITC {gst.money(amount)} lost or expiring (Section 16(4))", "r15",
		)  # fmt: skip
	if before:
		amount = _total(before)
		line(
			AMBER,
			f"{_plural(len(before), 'bill')} before the start period: claimed or not is not known ({gst.money(amount)} "
			"ITC, India Compliance shows it deferred). Confirm each was claimed in a return before the start period, or "
			"record it as lost.",
			len(before), amount, {"page": "issues", "params": {**own, "code": "R15"}},
			f"{_plural(len(before), 'bill')} before the start period not known", "before_start",
		)  # fmt: skip
	# a reversal whose due period is after the open month cannot be booked yet (Home's Needs you stops there too)
	open_key = periods.key(periods.latest_open_period())
	due = [
		i for i in found
		if i["area"] == "reversal" and i.get("reversal_due")
		and not (periods.is_valid(i.get("period")) and periods.key(i["period"]) > open_key)
	]  # fmt: skip
	drafts = _draft_reversals(gstins)
	if due or drafts:
		count, amount = len(due) + drafts, _total(due)
		line(
			RED if any(i["severity"] == RED for i in due) else AMBER,
			f"{_plural(count, 'reversal')} to book: {gst.money(amount)}"
			+ (f" ({_plural(drafts, 'Rules 42 / 43 journal entry', 'Rules 42 / 43 journal entries')} left in draft)." if drafts else "."),
			count, amount, {"page": "reversals", "params": {**own, "state": "due"}}, f"{_plural(count, 'reversal')} to book",
			"reversals",
		)  # fmt: skip
	data = [i for i in found if i["area"] == "data" and i["code"] != "D8"]
	if data:
		line(
			RED if any(i["severity"] == RED for i in data) else AMBER,
			f"{_plural(len(data), 'data item')} missing: the checks that need them cannot be made.",
			len(data), None, {"page": "portal", "params": own}, f"{_plural(len(data), 'data item')} missing",
		)  # fmt: skip
	in_order = not unknown and not any(item["tone"] == RED for item in lines)
	if in_order:
		summary = "In order" + (f"; to watch: {', '.join(phrases)}" if phrases else ": every return filed, nothing red")
	else:
		summary = f"Not in order: {', '.join(phrases)}"
	return {"in_order": in_order, "summary": summary, "lines": lines}


def verdict(gstin: str | None = None) -> dict:
	"""The verdict of the company (or one GSTIN), cached as the pages' issues are (gst/cache.py)."""
	from accounts_intelligence.gst import cache

	if not gst.enabled():
		return {"in_order": False, "summary": "GST control is off on this site.", "lines": []}
	return cache.get("verdict", gstin, (), lambda: work_out(gstin))
