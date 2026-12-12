"""Tests for the e-invoice and e-way bill checks: E1 IRN missing (amber up to 30 days, red after), E2 e-invoice
Failed / Pending Cancellation, E3 cancelled invoice with a live IRN, E4 e-way bill missing, E5 cancelled invoice
with a live e-way bill; and the sales_checks endpoint."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import api, issues
from accounts_intelligence.gst.sales import einvoice
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

EXTRA = {"posting_date", "customer_name", "grand_total"}


class SalesCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.sql(
			"""delete item from `tabSales Invoice Item` item join `tabSales Invoice` invoice on invoice.name = item.parent
			where invoice.company_gstin = %s""",
			COMPANY_GSTIN,
		)
		frappe.db.delete("Sales Invoice", {"company_gstin": COMPANY_GSTIN})

	def sale(self, posting_date=None, **kwargs):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		kwargs.setdefault("is_in_state", 1)
		with patch("frappe.enqueue"):
			return create_sales_invoice(posting_date=posting_date or getdate(), set_posting_time=1, **kwargs)

	def cancel(self, invoice):
		with patch("frappe.enqueue"):
			frappe.get_doc("Sales Invoice", invoice.name).cancel()


class TestEInvoice(SalesCase):
	def found(self, code, name):
		return [i for i in einvoice.items(COMPANY_GSTIN) if i["code"] == code and i["reference_name"] == name]

	def test_e1_irn_missing_amber_then_red(self):
		fresh = self.sale()
		fresh.db_set("einvoice_status", "Pending")
		old = self.sale(posting_date=add_days(getdate(), -31))
		old.db_set("einvoice_status", "Auto-Retry")
		item = self.found("E1", fresh.name)[0]
		self.assertEqual((item["area"], item["severity"], item["section"]), ("sales", "amber", "current"))
		self.assertEqual(item["period"], this_period())
		self.assertEqual(item["amounts"]["cgst"], 9)
		self.assertEqual(set(item) & EXTRA, EXTRA)
		self.assertEqual(item["grand_total"], fresh.grand_total)
		self.assertEqual(item["posting_date"], str(fresh.posting_date))
		self.assertEqual(self.found("E1", old.name)[0]["severity"], "red")
		fresh.db_set("irn", "IRN1")
		self.assertEqual(self.found("E1", fresh.name), [])

	def test_e2_failed_counts_once(self):
		invoice = self.sale()
		invoice.db_set("einvoice_status", "Failed")
		self.assertEqual(len(self.found("E2", invoice.name)), 1)
		self.assertEqual(self.found("E1", invoice.name), [])
		invoice.db_set("einvoice_status", "Pending Cancellation")
		self.assertEqual(len(self.found("E2", invoice.name)), 1)

	def test_e3_cancelled_with_live_irn(self):
		invoice = self.sale()
		self.cancel(invoice)
		invoice.db_set({"einvoice_status": "Generated", "irn": "IRN1"})
		self.assertEqual(self.found("E3", invoice.name)[0]["severity"], "red")
		invoice.db_set("einvoice_status", "Cancelled")
		self.assertEqual(self.found("E3", invoice.name), [])

	def test_e4_e_waybill_missing(self):
		invoice = self.sale()
		invoice.db_set("e_waybill_status", "Pending")
		self.assertEqual(len(self.found("E4", invoice.name)), 1)
		invoice.db_set("e_waybill_status", "Failed")
		self.assertEqual(len(self.found("E4", invoice.name)), 1)
		invoice.db_set("ewaybill", "331000000001")
		self.assertEqual(self.found("E4", invoice.name), [])

	def test_e5_cancelled_with_live_e_waybill(self):
		invoice = self.sale()
		self.cancel(invoice)
		invoice.db_set({"ewaybill": "331000000001", "e_waybill_status": "Generated"})
		self.assertEqual(len(self.found("E5", invoice.name)), 1)
		invoice.db_set("e_waybill_status", "Manually Cancelled")
		self.assertEqual(self.found("E5", invoice.name), [])

	def test_before_start_period_opening_and_other_gstin_left_out(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", this_period())
		old = self.sale(posting_date=add_days(getdate().replace(day=1), -1))
		old.db_set("einvoice_status", "Pending")
		self.assertEqual(self.found("E1", old.name), [])
		opening = self.sale()
		opening.db_set({"einvoice_status": "Pending", "is_opening": "Yes"})
		self.assertEqual(self.found("E1", opening.name), [])

	def test_filed_period_section_earlier(self):
		invoice = self.sale()
		invoice.db_set("einvoice_status", "Pending")
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
			 "return_period": this_period(), "filing_status": "Filed"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(self.found("E1", invoice.name)[0]["section"], "earlier")

	def test_in_issues_and_sales_checks(self):
		invoice = self.sale()
		invoice.db_set("einvoice_status", "Failed")
		self.assertIn("E2", [i["code"] for i in issues.items(COMPANY_GSTIN) if i["reference_name"] == invoice.name])
		result = api.sales_checks(COMPANY_GSTIN)
		self.assertEqual(set(result["counts"]), {"E1", "E2", "E3", "E4", "E5", "H1", "H2", "H3"})
		self.assertEqual(result["counts"]["E2"], 1)
		self.assertIn(invoice.name, [r["reference_name"] for r in result["rows"]])
		only = api.sales_checks(COMPANY_GSTIN, "E1")
		self.assertEqual(only["counts"]["E2"], 1)  # counts stay whole
		self.assertEqual([r for r in only["rows"] if r["code"] != "E1"], [])

	def test_sales_checks_roles(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.sales_checks()
		finally:
			frappe.set_user("Administrator")
		with self.assertRaisesRegex(frappe.ValidationError, "not a sales check"):
			api.sales_checks(COMPANY_GSTIN, "R1")
