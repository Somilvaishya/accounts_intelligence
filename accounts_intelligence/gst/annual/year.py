"""One GSTIN's financial year as stored (Accounts Intelligence GST Annual, one per GSTIN and year): worked out on request
(Recompute) or by the daily job, read as stored. A read never works the year out: a year never worked out reads with
no tables and says so.

Stored: the source lines of GSTR-9 and 9C (tables), what the year is missing, whether it is complete, and the lines
typed by hand (manual), which working the year out again leaves alone. Totals and the checks (Y1, Y2) are worked
out from them on every read: plain arithmetic on what is stored.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import COLUMNS, DOCTYPE, fy_label, gstr9, gstr9c, name_of, parse_fy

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
		books = gstr9c.build(gstin, year)
	values = {
		"tables": json.dumps({"gstr9": base, "gstr9c": books}, default=str),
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
	stored = _json(doc.tables) or {}
	manual = _json(doc.manual) or {}
	tables, values = gstr9.assemble(stored.get("gstr9"), manual)
	result.update(
		computed_on=str(doc.computed_on),
		tables=tables,
		gstr9c=gstr9c.assemble(stored.get("gstr9c"), values, manual),
		complete=bool(doc.complete),
		missing=_json(doc.missing) or [],
	)
	return result


# ── lines typed by hand ─────────────────────────────────────────────────────

MANUAL_KEYS = gstr9.MANUAL_KEYS | gstr9c.MANUAL_KEYS
assert not gstr9.MANUAL_KEYS & gstr9c.MANUAL_KEYS, "a line typed by hand is named once across GSTR-9 and 9C"


def _number(value) -> float:
	if value is None or value == "":
		return 0.0
	if isinstance(value, bool) or not isinstance(value, int | float | str):
		raise ValueError
	return flt(float(value), 2)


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
