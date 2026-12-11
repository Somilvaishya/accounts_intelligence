"""Tests for the Accounts Intelligence GST Return record: one per GSTIN, return type and period, holding the
computed books and filed figures of that return."""

import json

import frappe

from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

DOCTYPE = "Accounts Intelligence GST Return"


class TestGSTReturnRecord(GSTTestCase):
	def test_insert_and_read(self):
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR-1",
				"period": "042026",
				"status": "Ties",
				"books": json.dumps({"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0}),
				"counts": json.dumps({"mismatch": 0, "missing_in_gstr1": 0, "missing_in_books": 0}),
			}
		).insert(ignore_permissions=True)
		self.assertEqual(doc.name, f"GSTR-1-{COMPANY_GSTIN}-042026")
		stored = frappe.db.get_value(DOCTYPE, doc.name, ["status", "books", "stale"], as_dict=True)
		self.assertEqual(stored.status, "Ties")
		self.assertEqual(json.loads(stored.books)["cgst"], 9)
		self.assertEqual(stored.stale, 0)

	def test_fields_and_permissions(self):
		meta = frappe.get_meta(DOCTYPE)
		for field in ("gstin", "return_type", "period", "status", "due_date", "filing_date", "books", "filed",
					  "difference", "counts", "rows", "stale", "checked_on", "last_fetch"):  # fmt: skip
			self.assertTrue(meta.has_field(field), field)
		self.assertEqual(meta.get_field("return_type").options.split("\n"), ["GSTR-1", "GSTR-3B", "ITC-04"])  # ITC-04 marked filed (M10)
		roles = {p.role: p for p in meta.permissions}
		self.assertTrue(roles["System Manager"].write)
		self.assertTrue(roles["Accounts Intelligence Manager"].write)
		self.assertTrue(roles["Accounts Intelligence User"].read)
		self.assertFalse(roles["Accounts Intelligence User"].write)
