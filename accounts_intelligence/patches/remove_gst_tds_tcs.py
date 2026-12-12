"""TDS / TCS leaves GST control (owner, 2026-12-12: an IT & TDS system of its own will carry it). On a site that had it:
the settings' "GST TDS / TCS Receivable Accounts" table field, its child doctype "Accounts Intelligence GST TDS TCS
Account" and its table (every row of it) are removed. Nothing else is touched: no account, journal entry, GST Inward
Supply row or other setting. Running it again does nothing.

Model sync has already dropped the field from the settings doctype (post_model_sync); a customisation of the field
(a Property Setter) and a leftover DocField row are removed here. The doctype's record goes with frappe.delete_doc
(force: a standard doctype; for good: no Deleted Document of it), then its table, which delete_doc leaves behind.
"""

import frappe

SETTINGS = "Accounts Intelligence Settings"
CHILD = "Accounts Intelligence GST TDS TCS Account"
FIELD = "gst_tds_tcs_accounts"


def execute():
	frappe.db.delete("DocField", {"parent": SETTINGS, "parenttype": "DocType", "fieldname": FIELD})
	frappe.db.delete("Property Setter", {"doc_type": SETTINGS, "field_name": FIELD})
	frappe.db.delete("Singles", {"doctype": SETTINGS, "field": FIELD})
	if frappe.db.exists("DocType", CHILD):
		frappe.delete_doc("DocType", CHILD, force=True, ignore_permissions=True, delete_permanently=True)
	if frappe.db.table_exists(CHILD):
		frappe.db.sql_ddl(f"drop table `tab{CHILD}`")
	frappe.clear_cache(doctype=SETTINGS)
