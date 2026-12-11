"""One GSTIN's financial year as stored (Accounts Intelligence GST Annual, one per GSTIN and year): worked out on request
(Recompute) or by the daily job, read as stored. A read never works the year out: a year never worked out reads with
no tables and says so.

Stored: the source lines of GSTR-9 and 9C (tables), what the year is missing, whether it is complete, and the lines
typed by hand (manual), which working the year out again leaves alone. Totals and the checks (Y1, Y2) are worked
out from them on every read: plain arithmetic on what is stored.
"""

import json

import frappe
from frappe.utils import getdate, now_datetime

from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import DOCTYPE, fy_label, gstr9, name_of, parse_fy

NEVER = "The year is not worked out yet: Recompute works it out from the returns, the register and the books."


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
	values = {
		"tables": json.dumps(base, default=str),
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
		"complete": False,
		"missing": [NEVER],
	}
	if not doc or not doc.get("computed_on"):
		return result
	base = _json(doc.tables) or {}
	manual = _json(doc.manual) or {}
	tables, _values = gstr9.assemble(base, manual)
	result.update(
		computed_on=str(doc.computed_on),
		tables=tables,
		complete=bool(doc.complete),
		missing=_json(doc.missing) or [],
	)
	return result
