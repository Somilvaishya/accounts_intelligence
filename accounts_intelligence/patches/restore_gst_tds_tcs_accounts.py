"""The GST TDS / TCS receivable accounts a site lost on 12 December 2026 (review 2026-12-13): the then remove_gst_tds_tcs
patch dropped the settings' "GST TDS / TCS Receivable Accounts" table with its rows; the retired patch does nothing, so
model sync brought the table back empty and T1 / D13 read "no account set" on a site that had them.

When the table is empty (any row in it: nothing is done, so this runs once in effect and never undoes a later choice),
the rows are rebuilt from the settings' Versions: every save's added, changed and removed rows of the table, replayed
oldest first, give the rows it last held (a row taken out in the form stays out). Only accounts that still exist, are
ledgers and belong to the site's company come back, each once, under TDS or TCS, with their head. Nothing else changes:
no other field or table of the settings, no account, no Version.
"""

import json

import frappe

SETTINGS = "Accounts Intelligence Settings"
CHILD = "Accounts Intelligence GST TDS TCS Account"
FIELD = "gst_tds_tcs_accounts"
KINDS = ("TDS", "TCS")
HEADS = ("IGST", "CGST", "SGST", "Cess")


def held_rows() -> list[dict]:
	"""The table's rows as the settings' Versions last left them: [{kind, account, tax_head}], in their order."""
	state = {}
	for version in frappe.get_all("Version", filters={"ref_doctype": SETTINGS, "docname": SETTINGS},
								  fields=["name", "data"], order_by="creation asc, name asc"):  # fmt: skip
		try:
			data = json.loads(version.data or "{}")
		except ValueError:
			continue
		if not isinstance(data, dict):
			continue
		for field, row in data.get("added") or []:
			if field == FIELD and isinstance(row, dict) and row.get("name"):
				state[row["name"]] = {"kind": row.get("kind"), "account": row.get("account"),
									  "tax_head": row.get("tax_head"), "idx": row.get("idx") or 0}  # fmt: skip
		for field, row in data.get("removed") or []:
			if field == FIELD and isinstance(row, dict):
				state.pop(row.get("name"), None)
		for entry in data.get("row_changed") or []:
			if len(entry) < 4 or entry[0] != FIELD or entry[2] not in state:
				continue
			for change in entry[3] or []:
				if len(change) == 3 and change[0] in ("kind", "account", "tax_head", "idx"):
					state[entry[2]][change[0]] = change[2]
	return sorted(state.values(), key=lambda r: int(r.get("idx") or 0))


def execute():
	if not frappe.db.table_exists(CHILD) or not frappe.get_meta(SETTINGS).has_field(FIELD):
		return
	if frappe.db.count(CHILD, {"parent": SETTINGS, "parenttype": SETTINGS, "parentfield": FIELD}):
		return
	from accounts_intelligence import gst

	company = gst.site_company()
	if not company:
		return
	rows, seen = [], set()
	for row in held_rows():
		account = row.get("account")
		if row.get("kind") not in KINDS or not account or account in seen:
			continue
		found = frappe.db.get_value("Account", account, ["company", "is_group"], as_dict=True)
		if not found or found.company != company or found.is_group:
			continue
		seen.add(account)
		rows.append({"kind": row["kind"], "account": account,
					 "tax_head": row.get("tax_head") if row.get("tax_head") in HEADS else None})  # fmt: skip
	for idx, row in enumerate(rows, 1):
		frappe.get_doc({"doctype": CHILD, "parent": SETTINGS, "parenttype": SETTINGS, "parentfield": FIELD, "idx": idx,
						**row}).db_insert()  # fmt: skip
	if rows:
		frappe.clear_cache(doctype=SETTINGS)
