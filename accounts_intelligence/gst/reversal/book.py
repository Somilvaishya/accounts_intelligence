"""Booking reversals and reclaims (draft journal entries tied to the reversal register), and the Journal Entry hooks
that move a register row's status.

	reversal journal entry submitted   Draft -> Reversed
	reversal journal entry cancelled   any -> Cancelled (the bill is due again)
	reclaim journal entry submitted    -> Reclaimed
	reclaim journal entry cancelled    Reclaimed -> Reversed, the reclaim link cleared
	a draft journal entry deleted      its Draft rows go; a draft reclaim's link is cleared

The hooks run whether GST control is on or not: a row must follow its journal entry always.
"""

import frappe

from accounts_intelligence.gst.reversal import CANCELLED, DOCTYPE, DRAFT, RECLAIMED, REVERSED


def _rows(field: str, name: str) -> list[str]:
	if not name or not frappe.db.table_exists(DOCTYPE):
		return []
	return frappe.get_all(DOCTYPE, filters={field: name}, pluck="name")


def _set(names, values):
	for name in names:
		frappe.db.set_value(DOCTYPE, name, values)


def on_submit(doc, method=None):
	_set(_rows("journal_entry", doc.name), {"status": REVERSED})
	_set(_rows("reclaim_journal_entry", doc.name), {"status": RECLAIMED})


def on_cancel(doc, method=None):
	_set(_rows("journal_entry", doc.name), {"status": CANCELLED})
	_set(
		_rows("reclaim_journal_entry", doc.name),
		{"status": REVERSED, "reclaim_journal_entry": None, "reclaim_period": None},
	)


def on_trash(doc, method=None):
	"""A draft journal entry deleted: the booking never happened. Runs before Frappe's link check, so the rows do not
	stop the deletion."""
	for name in _rows("journal_entry", doc.name):
		if frappe.db.get_value(DOCTYPE, name, "status") == DRAFT:
			frappe.delete_doc(DOCTYPE, name, ignore_permissions=True, force=True)
	_set(_rows("reclaim_journal_entry", doc.name), {"reclaim_journal_entry": None, "reclaim_period": None})
