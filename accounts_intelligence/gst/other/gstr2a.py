"""GSTR-2A: the suppliers' side as they file it (GSTR-1 / IFF documents, the GSTR-3B flag, cancellation dates) and the
TDS / TCS credits received (with each e-commerce operator's net value in GSTR-8). Downloaded through India Compliance's
download_gstr_2a when "Download GSTR-2A" is on (spec sections 8 and 11: off by default, each call costs India
Compliance API credits; a valid portal session too).

	complete_on(P)  the 13th of the month after P: every supplier's GSTR-1 / IFF for P is due by then (monthly the
	                11th, quarterly and IFF the 13th), so P is downloaded after it
	settled_on(P)   the later of the last day of the second month after P (an operator's GSTR-8 for P is due the 10th
	                of the next month; T2 and T3 wait two months) and the 24th of the month after P's quarter (the latest
	                a supplier's GSTR-3B for P can be due, whatever its frequency and state): a GSTR-2A of P downloaded
	                after it settles A3, T1, T2 and T3 for P
	deadline_37a(P) 30 September after P's financial year: Rule 37A's "not filed" counts only from a download after it

A period is downloaded only when every section India Compliance downloads is in (downloads): a section queued or
failed leaves it not downloaded. Pull step (pull.py): every period from the start period complete by today, when never
downloaded; while its GSTR-3B
is not filed, again once a day; and once more after each of the three dates above when the last download was on or
before it. D10 (missing.py): with the switch on, each complete period without a download (a section still queued is
not in); with it off, one amber item per GSTIN, on its open period.
"""

import datetime

import frappe
from frappe.utils import add_days, cint, get_datetime, get_last_day, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import due, periods

SETTING = "gst_download_2a"
RETURN_TYPE = "GSTR2a"  # India Compliance's GSTR Import Log return_type


def switched_on() -> bool:
	return gst.enabled() and bool(cint(frappe.db.get_single_value(gst.SETTINGS, SETTING)))


def complete_on(period: str) -> datetime.date:
	return due.following(period, 13)


def supplier_3b_due(period: str) -> datetime.date:
	"""The latest a supplier's GSTR-3B for period can be due: the 24th of the month after its quarter."""
	quarter_end = ((int(period[:2]) - 1) // 3 + 1) * 3
	return due.following(f"{quarter_end:02d}{period[2:]}", 24)


def settled_on(period: str) -> datetime.date:
	two_later = getdate(get_last_day(periods.to_date(periods.shift(period, 2))))
	return max(two_later, supplier_3b_due(period))


def deadline_37a(period: str) -> datetime.date:
	from accounts_intelligence.gst.reversal import rule37a

	return rule37a.supplier_deadline(rule37a.fy_start(period))


def sections() -> frozenset:
	"""India Compliance's GSTR-2A sections (GSTR_2A_ACTIONS): its download logs one GSTR Import Log for each."""
	from india_compliance.gst_india.utils.gstr_2 import GSTR_2A_ACTIONS

	return frozenset(category.value for category in GSTR_2A_ACTIONS.values())


def downloads(gstins) -> dict:
	"""{(gstin, period): when its GSTR-2A was downloaded}: only once every section is in (a log with no request id:
	data, or none to be had), and then when the oldest section came in. A section missing or still queued leaves the
	period not downloaded (A2, A3, T1–T3 and D10 would read a partial GSTR-2A)."""
	if not gstins:
		return {}
	wanted = sections()
	seen = {}
	for r in frappe.get_all(
		"GSTR Import Log",
		filters={"gstin": ["in", list(gstins)], "return_type": RETURN_TYPE},
		fields=["gstin", "return_period", "classification", "last_updated_on", "request_id"],
	):
		found = seen.setdefault((r.gstin, r.return_period), {})
		if r.request_id or not r.last_updated_on:
			found[r.classification] = None  # queued: not in
		elif found.get(r.classification, False) is not None:
			found[r.classification] = get_datetime(r.last_updated_on)
	return {
		key: min(found[s] for s in wanted) for key, found in seen.items() if all(found.get(s) for s in wanted)
	}


def downloaded_after(got: dict, gstin: str, period: str, mark) -> bool | None:
	"""True when the GSTR-2A of period was downloaded after the day mark; False when only on or before it; None when
	never downloaded."""
	last = got.get((gstin, period))
	if not last:
		return None
	return last.date() > getdate(mark)


def complete_periods(today=None) -> list[str]:
	"""Periods from the start period whose GSTR-2A is complete by today, oldest first."""
	today = getdate(today) if today else getdate()
	found, period = [], gst.start_period()
	while periods.key(period) < periods.key(periods.period_of(today)):
		if today > complete_on(period):
			found.append(period)
		period = periods.shift(period, 1)
	return found


def wanted(gstin: str, today=None) -> list[str]:
	"""The GSTIN's periods to download now (the pull step's list)."""
	today = getdate(today) if today else getdate()
	got = downloads([gstin])
	day_ago = add_days(now_datetime(), -1)
	found = []
	for period in complete_periods(today):
		last = got.get((gstin, period))
		if not last:
			found.append(period)
		elif not periods.is_filed(gstin, periods.return_period(gstin, period)) and last < day_ago:
			found.append(period)
		elif any(today > mark and last.date() <= mark for mark in (complete_on(period), settled_on(period),
																	deadline_37a(period))):  # fmt: skip
			found.append(period)
	return found


def items(gstins, today=None) -> list[dict]:
	"""D10 of the GSTINs (missing.py's shape)."""
	from accounts_intelligence.gst.missing import _item

	today = getdate(today) if today else getdate()
	if not cint(frappe.db.get_single_value(gst.SETTINGS, SETTING)):
		return [
			_item(
				"D10", gstin, periods.period_of(today),
				f"GSTR-2A checks are off for {gstin}: whether suppliers put bills in their GSTR-1 (A2) and filed GSTR-3B "
				"(A3, Rule 37A), and the TDS / TCS credits received (T1–T3), are not known.",
				'Turn on "Download GSTR-2A" in Accounts Intelligence Settings (a System Manager or Accounts Intelligence '
				"Manager; each download uses India Compliance API credits).", severity="amber",
			)
			for gstin in gstins
		]  # fmt: skip
	got = downloads(gstins)
	return [
		_item(
			"D10", gstin, period,
			f"GSTR-2A {period} of {gstin} is not downloaded: suppliers' filings and TDS / TCS credits of the period "
			"cannot be checked.",
			"Pull with a valid portal session, or download GSTR-2A in India Compliance.",
		)
		for gstin in gstins
		for period in complete_periods(today)
		if (gstin, period) not in got
	]  # fmt: skip
