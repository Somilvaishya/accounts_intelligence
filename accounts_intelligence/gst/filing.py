"""Whether the filing status of a GSTR-1 or GSTR-3B is known (round 3, B1).

India Compliance writes a GST Return Log for a return when it hears of it (its public returns check lists filed
returns only; its GSTR-1 screen writes one when used). A return not shown Filed is therefore only known not to be
filed when its status was checked on or after its due date: India Compliance's log of that return modified then, or
the GSTIN's last returns check (Accounts Intelligence GSTIN Status.last_returns_check, the pull's) on or after it.
Before its due date a return not shown Filed is Not due / Due by the date. After it, without such a check, its status
is not known: never "Overdue", "Not filed" or "N days late" (a return filed on time but not fetched since would read
late). Every screen that shows a return's status asks here (GSTR-1, GSTR-3B, close steps 3 and 7, D2, the annual
return's missing lines, next actions, the verdict, the group sync).
"""

import frappe
from frappe.utils import get_datetime, getdate

from accounts_intelligence.gst import periods

UNKNOWN = "Status not known"
STATUS = "Accounts Intelligence GSTIN Status"
IC_LOG = "GST Return Log"
IC_TYPES = {"GSTR-1": "GSTR1", "GSTR-3B": "GSTR3B"}


def _cached(key, read):
	cache = periods._cache()
	if cache is not None and key in cache:
		return cache[key]
	value = read()
	if cache is not None:
		cache[key] = value
	return value


def returns_check(gstin: str):
	"""When the GSTIN's filing status was last fetched by the pull (the public returns check), or None."""
	value = _cached(("returns_check", gstin), lambda: frappe.db.get_value(STATUS, gstin, "last_returns_check"))
	return get_datetime(value) if value else None


def _log_times(gstin: str, ic_type: str) -> dict:
	"""{return period: when India Compliance's log of the return was last modified} of the GSTIN's returns of a type."""
	return _cached(
		("log_modified", gstin, ic_type),
		lambda: dict(
			frappe.get_all(
				IC_LOG,
				filters={"gstin": gstin, "return_type": ic_type},
				fields=["return_period", "modified"],
				as_list=True,
			)
		),
	)


def last_check(gstin: str, return_type: str, period: str):
	"""When the return's filing status was last checked: the later of India Compliance's log of it last modified and
	the GSTIN's last returns check; None when never."""
	found = [returns_check(gstin), _log_times(gstin, IC_TYPES[return_type]).get(period)]
	found = [get_datetime(value) for value in found if value]
	return max(found) if found else None


def checked_since(gstin: str, return_type: str, period: str, due) -> bool:
	"""The return's filing status was checked on or after its due date."""
	when = last_check(gstin, return_type, period)
	return bool(when and getdate(when) >= getdate(due))


def is_known(gstin: str, return_type: str, period: str, due, filed: bool, day) -> bool:
	"""The return's status is known: shown Filed, its due date not passed yet, or checked on or after its due date."""
	return bool(filed) or getdate(day) <= getdate(due) or checked_since(gstin, return_type, period, due)


def _day(value) -> str:
	"""5 Nov 2026."""
	value = getdate(value)
	return f"{value.day} {value.strftime('%b %Y')}"


def since_text(gstin: str, return_type: str, period: str) -> str:
	"""The date the return's status was last checked (5 Nov 2026), or "never"."""
	when = last_check(gstin, return_type, period)
	return _day(when) if when else "never"


def status_text(gstin: str, return_type: str, period: str, due) -> str:
	"""Why a return's status is not known: "Filing status never checked", or "Filing status not checked since 5 Nov
	2026, before its due date 20 Nov 2026"."""
	when = last_check(gstin, return_type, period)
	if not when:
		return "Filing status never checked"
	return f"Filing status not checked since {_day(when)}, before its due date {_day(due)}"


def not_checked(gstin: str, return_type: str, period: str, due) -> str:
	"""What a close step (and its next action) says of a return whose status is not known."""
	return f"{status_text(gstin, return_type, period, due)}: fetch it on Portal data."
