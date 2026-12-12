"""Owner, 2026-12-12: no TDS / TCS in the GST system (it moves to an IT & TDS system of its own). The area is gone
everywhere: no T1 / T2 / D13 from the issues, no "tdstcs" area, code title, month-close page, endpoint, figure or
settings table, and the verdict has no line of it; the patch that removes the settings table and its rows from an
existing site does nothing when it runs again. (The group server dropping an older site's "tdstcs" area and D13:
test_gst_sync.)"""

import importlib.util
import json
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, breakup, close, codes, fresh, gst_sync, issues, missing, verdict, views
from accounts_intelligence.patches import remove_gst_tds_tcs as removal
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, log_2a

CHILD = "Accounts Intelligence GST TDS TCS Account"
FIELD = "gst_tds_tcs_accounts"
RETIRED = {"T1", "T2", "D13"}
DEDUCTOR = "24AANFA2543R1ZG"


class TestNoTdsTcs(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_download_2a": 1})
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		super().tearDown()

	def credit(self, kind):
		"""A TDS / TCS credit in GSTR-2A of May 2026, as India Compliance stores it."""
		frappe.get_doc(
			{"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "classification": kind,
			 "supplier_gstin": DEDUCTOR, "supplier_name": "Deductor", "sup_return_period": "052026",
			 "is_downloaded_from_2a": 1, "igst": 0, "cgst": 100, "sgst": 100, "cess": 0, "taxable_value": 10000,
			 "document_value": 10000}
		).insert(ignore_permissions=True)  # fmt: skip

	def test_credits_on_the_portal_raise_nothing(self):
		"""TDS and TCS credits in a downloaded GSTR-2A, with no receivable account anywhere: no T1, T2 or D13, no item
		of a "tdstcs" area, and no verdict line about them."""
		self.credit("TDS")
		self.credit("TCS")
		log_2a("052026", "2026-08-01 10:00:00")
		found = issues.items(COMPANY_GSTIN)
		self.assertEqual([i for i in found if i["code"] in RETIRED or i["area"] == "tdstcs"], [])
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN) if i["code"] in RETIRED], [])
		with patch("accounts_intelligence.gst.cache.issues_of", return_value={COMPANY_GSTIN: found}):
			lines = verdict.work_out(COMPANY_GSTIN)["lines"]
		text = json.dumps(lines)
		self.assertNotIn("tdstcs", text)
		self.assertNotIn("TDS", text)
		self.assertNotIn("TCS", text)

	def test_the_area_is_in_no_registry(self):
		self.assertNotIn("tdstcs", gst_sync.AREAS)
		self.assertEqual(RETIRED & set(codes.TITLES), set())
		self.assertEqual(RETIRED & set(views.boot()["codes"]), set())
		self.assertNotIn("D13", missing.LABELS)
		self.assertNotIn("tdstcs", close.OTHER_PAGES)
		self.assertNotIn("TDS", close.TITLES["others"])
		self.assertIsNone(importlib.util.find_spec("accounts_intelligence.gst.other.tdstcs"))
		self.assertFalse(hasattr(api, "tdstcs"))
		self.assertNotIn("accounts_intelligence.gst.api.tdstcs", fresh._ENDPOINTS)
		self.assertEqual([f for f in breakup.FIGURES if f.startswith("tdstcs.")], [])
		self.assertFalse(hasattr(breakup, "mark_tdstcs"))

	def test_settings_carry_no_tds_tcs_table(self):
		self.assertFalse(frappe.db.exists("DocType", CHILD))
		self.assertFalse(frappe.db.table_exists(CHILD))
		self.assertIsNone(frappe.get_meta(gst.SETTINGS).get_field(FIELD))
		settings = frappe.get_single(gst.SETTINGS)
		self.assertFalse(hasattr(settings, "_check_tds_tcs_accounts"))
		settings._check_gst()  # the GST checks run as before, with no TDS / TCS one


class TestRemovalPatch(GSTTestCase):
	"""patches/remove_gst_tds_tcs.py: the child doctype, its table (and so every row) and the settings field go; nothing
	else is touched; a second run does nothing."""

	def tearDown(self):
		frappe.clear_cache(doctype=gst.SETTINGS)
		super().tearDown()

	def settings(self) -> dict:
		return {k: v for k, v in frappe.db.get_singles_dict(gst.SETTINGS).items() if k != "modified"}

	def test_a_site_with_the_table_loses_it_and_nothing_else(self):
		# what an existing site has before the patch, written without schema changes (a test may not commit, and DDL
		# commits): the child doctype's record and a field of it, the settings field and a customisation of it
		frappe.get_doc({"doctype": "DocType", "name": CHILD, "module": "Accounts Intelligence", "istable": 1,
						"custom": 0}).db_insert()  # fmt: skip
		frappe.get_doc({"doctype": "DocField", "parent": CHILD, "parenttype": "DocType", "parentfield": "fields",
						"fieldname": "kind", "fieldtype": "Select", "options": "TDS\nTCS", "idx": 1}).db_insert()  # fmt: skip
		frappe.get_doc({"doctype": "DocField", "parent": gst.SETTINGS, "parenttype": "DocType", "parentfield": "fields",
						"fieldname": FIELD, "fieldtype": "Table", "options": CHILD, "idx": 999}).db_insert()  # fmt: skip
		frappe.get_doc({"doctype": "Property Setter", "doctype_or_field": "DocField", "doc_type": gst.SETTINGS,
						"field_name": FIELD, "property": "hidden", "value": "1", "property_type": "Check"}).db_insert()  # fmt: skip
		before = self.settings()
		other_fields = frappe.db.count("DocField", {"parent": gst.SETTINGS})
		table_exists = frappe.db.table_exists
		with (
			patch.dict(frappe.flags, {"in_patch": True}),  # as the patch runs: no feed of the deletion
			patch.object(frappe.db, "table_exists", side_effect=lambda dt, *a, **k: dt == CHILD or table_exists(dt, *a, **k)),
			patch.object(frappe.db, "sql_ddl") as ddl,
			patch("frappe.model.delete_doc.delete_controllers"),  # developer mode outside a migrate: no file is touched
		):
			removal.execute()
		ddl.assert_called_once_with(f"drop table `tab{CHILD}`")
		self.assertFalse(frappe.db.exists("DocType", CHILD))
		self.assertFalse(frappe.db.exists("DocField", {"parent": CHILD}))
		self.assertFalse(frappe.db.exists("DocField", {"parent": gst.SETTINGS, "fieldname": FIELD}))
		self.assertFalse(frappe.db.exists("Property Setter", {"doc_type": gst.SETTINGS, "field_name": FIELD}))
		self.assertFalse(frappe.db.exists("Deleted Document", {"deleted_doctype": "DocType", "deleted_name": CHILD}))
		self.assertEqual(frappe.db.count("DocField", {"parent": gst.SETTINGS}), other_fields - 1)
		self.assertEqual(self.settings(), before)

	def test_running_again_does_nothing(self):
		before = self.settings()
		fields = frappe.db.count("DocField", {"parent": gst.SETTINGS})
		with patch.object(frappe.db, "sql_ddl") as ddl:
			removal.execute()
			removal.execute()
		ddl.assert_not_called()  # no table left to drop
		self.assertFalse(frappe.db.exists("DocType", CHILD))
		self.assertEqual(frappe.db.count("DocField", {"parent": gst.SETTINGS}), fields)
		self.assertEqual(self.settings(), before)
