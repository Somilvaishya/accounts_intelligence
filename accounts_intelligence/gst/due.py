"""Due dates of GSTR-1 and GSTR-3B (spec round 2, section 9), and the due date of one period set by hand when the
government extends it by notification (kept on the period's Accounts Intelligence GST Return record).

	GSTR-3B  monthly: the 20th of the next month. Quarterly (QRMP): the 22nd of the month after the quarter in the
	         category X states below, the 24th elsewhere (CBIC Notification 76/2020-Central Tax, 15 Oct 2020,
	         amending rule 61(5)).
	GSTR-1   monthly: the 11th of the next month; quarterly: the 13th of the month after the quarter (CBIC
	         Notification 83/2020-Central Tax, 10 Nov 2020).
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_months, get_last_day, getdate

from accounts_intelligence.gst import periods

DOCTYPE = "Accounts Intelligence GST Return"
RETURN_TYPES = ("GSTR-1", "GSTR-3B")
# Category X of Notification 76/2020-Central Tax (GSTR-3B of a quarterly filer due on the 22nd), by GST state code:
# Chhattisgarh 22, Madhya Pradesh 23, Gujarat 24, Daman and Diu 25, Dadra and Nagar Haveli (and Daman and Diu) 26,
# Maharashtra 27, Karnataka 29, Goa 30, Lakshadweep 31, Kerala 32, Tamil Nadu 33, Puducherry 34, Andaman and
# Nicobar Islands 35, Telangana 36, Andhra Pradesh 37. Every other state and union territory (Ladakh 38 included)
# is category Y: the 24th.
CATEGORY_X = frozenset(
	{"22", "23", "24", "25", "26", "27", "29", "30", "31", "32", "33", "34", "35", "36", "37"}
)


def following(period: str, day: int) -> datetime.date:
	"""The given day of the month after period."""
	return getdate(add_months(periods.to_date(period), 1).replace(day=day))


def name_of(return_type: str, gstin: str, period: str) -> str:
	return f"{return_type}-{gstin}-{period}"


def overrides(return_type: str, gstin: str) -> dict:
	"""{period: due date} set by hand for the GSTIN's returns of the type (read once inside periods.cached())."""
	cache = periods._cache()
	key = ("due_override", return_type, gstin)
	if cache is not None and key in cache:
		return cache[key]
	value = {
		r.period: getdate(r.due_override)
		for r in frappe.get_all(
			DOCTYPE,
			filters={"gstin": gstin, "return_type": return_type, "due_override": ["is", "set"]},
			fields=["period", "due_override"],
		)
	}
	if cache is not None:
		cache[key] = value
	return value


def gstr3b_statutory(gstin: str, period: str) -> datetime.date:
	if periods.is_quarterly(gstin, period):
		return following(period, 22 if gstin[:2] in CATEGORY_X else 24)
	return following(period, 20)


def gstr3b(gstin: str, period: str) -> datetime.date:
	"""GSTR-3B due date of the GSTIN's return period (a mid-quarter month means its quarter)."""
	period = periods.return_period(gstin, period)
	return overrides("GSTR-3B", gstin).get(period) or gstr3b_statutory(gstin, period)


def gstr1_statutory(period: str, quarterly: bool) -> datetime.date:
	return following(period, 13 if quarterly else 11)


def set_override(gstin: str, return_type: str, period: str, due_date=None):
	"""Set (or, with no date, clear) the due date of one return period, as notified. Returns the record."""
	if return_type not in RETURN_TYPES:
		frappe.throw(_("{0} is not a return type: GSTR-1 or GSTR-3B.").format(return_type))
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	period = periods.return_period(gstin, period)
	value = getdate(due_date) if due_date else None
	if value and value <= getdate(get_last_day(periods.to_date(period))):
		frappe.throw(_("A due date must fall after the period it is for ({0}).").format(period))
	name = name_of(return_type, gstin, period)
	if frappe.db.exists(DOCTYPE, name):
		doc = frappe.get_doc(DOCTYPE, name)
	else:
		# a record of a period not worked out yet: stale, so it is worked out on the next read or daily run
		doc = frappe.get_doc(
			{"doctype": DOCTYPE, "gstin": gstin, "return_type": return_type, "period": period, "stale": 1}
		)
	doc.due_override = value
	if return_type == "GSTR-1":
		from accounts_intelligence.gst.sales import gstr1

		doc.due_date = value or gstr1.due_date(gstin, period, ignore_override=True)
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
	cache = periods._cache()
	if cache is not None:
		cache.pop(("due_override", return_type, gstin), None)
	return doc
