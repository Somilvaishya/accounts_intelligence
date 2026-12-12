"""GSTR-3B periods as India Compliance writes them: "MMYYYY".

Compare periods only through key() ("YYYYMM"); "122025" sorts after "012026" as a plain string.
A quarterly filer's 3B period is the quarter's last month; India Compliance keeps the filing preference on
its GST Return Log rows, and the filing status of each 3B there too.
"""

import calendar
import datetime
import re
from contextlib import contextmanager

import frappe
from frappe.utils import add_months, getdate

PERIOD = re.compile(r"^(0[1-9]|1[0-2])\d{4}$")
QUARTERLY = "Quarterly"


def is_valid(period) -> bool:
	return bool(period) and isinstance(period, str) and bool(PERIOD.match(period))


def key(period: str) -> str:
	return period[2:] + period[:2]


def period_of(date) -> str:
	return getdate(date).strftime("%m%Y")


def to_date(period: str):
	return getdate(f"{period[2:]}-{period[:2]}-01")


def shift(period: str, months: int) -> str:
	return period_of(add_months(to_date(period), months))


def month_label(period: str) -> str:
	"""Nov 2026 for 112026 (anything else as it is)."""
	return f"{calendar.month_abbr[int(period[:2])]} {period[2:]}" if is_valid(period) else str(period or "")


def fy_periods(period: str) -> list[str]:
	"""The twelve periods of the financial year (April to March) that period falls in."""
	month, year = int(period[:2]), int(period[2:])
	start = year if month >= 4 else year - 1
	return [shift(f"04{start}", i) for i in range(12)]


@contextmanager
def cached():
	"""Inside the block, each GSTIN's filing preference and filed periods are read once (bulk work). A block inside
	another has its own cache and gives the outer one back on exit; inside once() (read-only work) it shares the
	outer one."""
	previous = getattr(frappe.local, "ai_gst_period_cache", None)
	if previous is not None and getattr(frappe.local, "ai_gst_once", None) is not None:
		yield
		return
	frappe.local.ai_gst_period_cache = {}
	try:
		yield
	finally:
		frappe.local.ai_gst_period_cache = previous


@contextmanager
def once():
	"""Inside the block (read-only work: Home), what is worked out is worked out once: periods.cached() blocks share one
	cache, remembered() keeps each result by its key (rule37.work_out per day — a later call for some of the same GSTINs,
	or fewer days ahead, read from the first run —, rule37a.work_out per GSTINs and day, rule42.work_out (lazy) per GSTIN
	and year). Nothing may be written inside it. A block inside another shares the outer one."""
	if getattr(frappe.local, "ai_gst_once", None) is not None:
		yield
		return
	frappe.local.ai_gst_once = {}
	frappe.local.ai_gst_rule37_runs = []
	try:
		with cached():
			yield
	finally:
		frappe.local.ai_gst_once = None
		frappe.local.ai_gst_rule37_runs = None


def remembered(key: tuple, compute):
	"""compute() once per key inside once(); worked out every time outside it."""
	memo = getattr(frappe.local, "ai_gst_once", None)
	if memo is None:
		return compute()
	if key not in memo:
		memo[key] = compute()
	return memo[key]


def _cache():
	return getattr(frappe.local, "ai_gst_period_cache", None)


def is_quarterly(gstin: str, period: str) -> bool:
	"""The GSTIN files quarterly in period's financial year, by India Compliance's GST Return Log."""
	month, calendar_year = int(period[:2]), int(period[2:])
	cache = _cache()
	# the year's first period, worked out without its twelve months: the cache is read thousands of times in bulk work
	key = ("quarterly", gstin, f"04{calendar_year if month >= 4 else calendar_year - 1}")
	if cache is not None and key in cache:
		return cache[key]
	year = fy_periods(period)
	value = bool(
		frappe.db.exists(
			"GST Return Log", {"gstin": gstin, "return_period": ["in", year], "filing_preference": QUARTERLY}
		)
	)
	if cache is not None:
		cache[key] = value
	return value


def return_period(gstin: str, period: str) -> str:
	"""The GSTR-3B period a month belongs to: itself, or the quarter's last month for a quarterly filer."""
	if not is_quarterly(gstin, period):
		return period
	month = int(period[:2])
	quarter_end = ((month - 1) // 3 + 1) * 3
	return f"{quarter_end:02d}{period[2:]}"


def filed_periods(gstin: str) -> set[str]:
	"""GSTR-3B periods India Compliance shows as filed for the GSTIN."""
	cache = _cache()
	key = ("filed", gstin)
	if cache is not None and key in cache:
		return cache[key]
	value = set(
		frappe.get_all(
			"GST Return Log",
			filters={"gstin": gstin, "return_type": "GSTR3B", "filing_status": "Filed"},
			pluck="return_period",
		)
	)
	if cache is not None:
		cache[key] = value
	return value


def filing_date(gstin: str, period: str):
	"""When India Compliance shows the GSTIN's GSTR-3B for period filed, or None."""
	cache = _cache()
	key = ("filing_date", gstin)
	if cache is not None and key in cache:
		dates = cache[key]
	else:
		dates = dict(
			frappe.get_all(
				"GST Return Log",
				filters={"gstin": gstin, "return_type": "GSTR3B", "filing_status": "Filed"},
				fields=["return_period", "filing_date"],
				as_list=True,
			)
		)
		if cache is not None:
			cache[key] = dates
	value = dates.get(period)
	return getdate(value) if value else None


def is_filed(gstin: str, period: str) -> bool:
	return period in filed_periods(gstin)


GST_START = datetime.date(2017, 7, 1)


def today() -> datetime.date:
	return getdate()


def invoice_date(row) -> datetime.date:
	"""The supplier's invoice date (bill date, or bill-of-entry date), else the posting date. A date before
	GST began or after the posting date is a typing error and is not used."""
	posted = getdate(row.get("posting_date"))
	for field in ("bill_date", "bill_of_entry_date"):
		value = row.get(field)
		if value:
			value = getdate(value)
			if GST_START <= value <= posted:
				return value
	return posted


def deadline_16_4(date) -> datetime.date:
	"""Section 16(4): ITC on an invoice is taken by 30 November following the end of its financial year."""
	date = getdate(date)
	return datetime.date(date.year + 1 if date.month >= 4 else date.year, 11, 30)


def last_claim_period_16_4(date) -> str:
	"""The last GSTR-3B period ITC on the invoice can go into: October, whose return is due by 20 November.
	November's return can only be filed in December, after the limit."""
	return f"10{deadline_16_4(date).year}"


def latest_open_period(today=None) -> str:
	"""The latest period a claim can go into: the current month."""
	return period_of(today or getdate())
