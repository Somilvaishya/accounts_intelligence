"""Tests for the HSN checks: H1 HSN missing or shorter than India Compliance requires (one issue per invoice),
H2 HSN not in India Compliance's GST HSN Code list (one per GSTIN and code), H3 the filed GSTR-1 HSN summary
differs from the books (one per period, from the stored GSTR-1 comparison)."""

import json
from unittest.mock import patch

import frappe

from accounts_intelligence.gst import api, issues
from accounts_intelligence.gst.sales import gstr1, hsn
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, this_period
from accounts_intelligence.tests.test_gst_einvoice import EXTRA, SalesCase

SETTINGS = "india_compliance.gst_india.utils.get_hsn_settings"
UNKNOWN = "99999999"


class TestHSN(SalesCase):
	def set_hsn(self, invoice, code):
		for item in invoice.items:
			frappe.db.set_value("Sales Invoice Item", item.name, "gst_hsn_code", code)

	def found(self, code):
		return [i for i in hsn.items(COMPANY_GSTIN) if i["code"] == code]

	def test_h1_missing_hsn_one_issue_per_invoice(self):
		invoice = self.sale()
		self.set_hsn(invoice, "")
		found = [i for i in self.found("H1") if i["reference_name"] == invoice.name]
		self.assertEqual(len(found), 1)
		item = found[0]
		self.assertEqual((item["area"], item["severity"], item["period"]), ("sales", "red", this_period()))
		self.assertIn("missing", item["message"])
		self.assertIn(invoice.items[0].item_code, item["message"])
		self.assertEqual(set(item) & EXTRA, EXTRA)
		self.assertEqual(item["amounts"]["cgst"], 9)

	def test_h1_short_code_only_when_india_compliance_validates(self):
		invoice = self.sale()
		self.set_hsn(invoice, "6114")
		with patch(SETTINGS, return_value=(0, (4, 6, 8))):
			self.assertEqual(self.found("H1"), [])
		with patch(SETTINGS, return_value=(1, (6, 8))):
			found = self.found("H1")
		self.assertEqual([i["reference_name"] for i in found], [invoice.name])
		self.assertIn("6 or 8 digits", found[0]["message"])

	def test_h2_code_not_in_the_list_one_issue_per_code(self):
		self.assertFalse(frappe.db.exists("GST HSN Code", UNKNOWN))
		first, second = self.sale(), self.sale()
		self.set_hsn(first, UNKNOWN)
		self.set_hsn(second, UNKNOWN)
		found = self.found("H2")
		self.assertEqual(len(found), 1)
		self.assertIn(UNKNOWN, found[0]["message"])
		self.assertIn("2 invoices", found[0]["message"])
		self.assertEqual(found[0]["document"], UNKNOWN)
		self.assertEqual(set(found[0]) & EXTRA, EXTRA)
		self.assertIn(found[0]["reference_name"], (first.name, second.name))

	def test_h3_hsn_summary_differs_one_issue_per_period(self):
		rows = [
			{"subcategory": "HSN Summary - B2B", "key": "6114 - NOS - 18.0", "document_number": None,
			 "document_date": None, "customer_gstin": None, "customer_name": None, "match_status": "Mismatch",
			 "differences": "Total Taxable Value", "books": {"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0},
			 "filed": {"taxable": 90, "igst": 0, "cgst": 8, "sgst": 8, "cess": 0}, "doctype": None, "name": None},
			{"subcategory": "HSN Summary - B2C", "key": "6115 - NOS - 18.0", "document_number": None,
			 "document_date": None, "customer_gstin": None, "customer_name": None, "match_status": "Missing in Books",
			 "differences": "", "books": {"taxable": 0, "igst": 0, "cgst": 0, "sgst": 0, "cess": 0},
			 "filed": {"taxable": 10, "igst": 0, "cgst": 1, "sgst": 1, "cess": 0}, "doctype": None, "name": None},
		]  # fmt: skip
		frappe.get_doc(
			{"doctype": gstr1.DOCTYPE, "gstin": COMPANY_GSTIN, "return_type": "GSTR-1", "period": "112026",
			 "status": "Differs", "rows": json.dumps({"rows": rows, "truncated": False, "total": 2})}
		).insert(ignore_permissions=True)  # fmt: skip
		found = self.found("H3")
		self.assertEqual(len(found), 1)
		self.assertEqual(found[0]["period"], "112026")
		self.assertIn("2 rows", found[0]["message"])
		# owner 2026-12-13: one HSN can be in both the B2B and the B2C table; each row says which, with unit and rate
		self.assertIn("6114 (B2B, NOS, 18%)", found[0]["message"])
		self.assertIn("6115 (B2C, NOS, 18%)", found[0]["message"])
		self.assertEqual(found[0]["amounts"]["cgst"], 2)  # +1 and -1: gross, signs never net a gap away
		self.assertNotIn("S1", [i["code"] for i in gstr1.issues(COMPANY_GSTIN)])  # HSN rows are not S1

	def test_in_issues_and_sales_checks(self):
		invoice = self.sale()
		self.set_hsn(invoice, "")
		self.assertIn("H1", [i["code"] for i in issues.items(COMPANY_GSTIN)])
		self.assertEqual(api.sales_checks(COMPANY_GSTIN)["counts"]["H1"], 1)
		self.assertEqual([r["code"] for r in api.sales_checks(COMPANY_GSTIN, "H1")["rows"]], ["H1"])

	def test_opening_and_cancelled_left_out(self):
		invoice = self.sale()
		self.set_hsn(invoice, "")
		self.cancel(invoice)
		self.assertEqual(self.found("H1"), [])
