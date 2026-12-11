"""Tests for per-GSTIN stamps: when IMS rows last arrived and when IMS actions were last uploaded."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import ims_guard, stamps
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

STATUS = "Accounts Intelligence GSTIN Status"
IC_IMS = ims_guard.IC_IMS


class TestStamps(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(STATUS)
		stamps.reset_request_cache()

	def test_company_gstins(self):
		self.assertIn(COMPANY_GSTIN, gst.company_gstins(COMPANY))
		self.assertEqual(gst.company_gstins("No Such Company"), [])

	def test_ims_row_stamps_last_received(self):
		self.make_inward(self.make_pi(), is_downloaded_from_ims=1)
		self.assertTrue(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_ims_received"))

	def test_non_ims_row_does_not_stamp(self):
		self.make_inward(self.make_pi(), is_downloaded_from_ims=0)
		self.assertFalse(frappe.db.exists(STATUS, COMPANY_GSTIN))

	def test_upload_success_stamps_last_upload(self):
		frappe.db.sql(
			"update `tabGST Inward Supply` set previous_ims_action = ims_action where company_gstin = %s",
			COMPANY_GSTIN,
		)
		with patch(f"{IC_IMS}.save_ims_invoices", return_value="ok"):
			ims_guard.save_invoices(COMPANY_GSTIN)
		self.assertTrue(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_ims_upload"))

	def test_refused_upload_does_not_stamp(self):
		with patch.object(ims_guard, "upload_refusals", return_value={"X": "refused"}):
			with self.assertRaises(frappe.ValidationError):
				ims_guard.save_invoices(COMPANY_GSTIN)
		self.assertFalse(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_ims_upload"))

	def test_stamp_disabled_when_control_off(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.make_inward(self.make_pi(), is_downloaded_from_ims=1)
		self.assertFalse(frappe.db.exists(STATUS, COMPANY_GSTIN))

	def test_saving_an_ims_row_again_without_an_ims_change_does_not_stamp(self):
		"""A GSTR-2B download saves rows that came from IMS too; only an IMS change counts as IMS received."""
		doc = self.make_inward(self.make_pi(), is_downloaded_from_ims=1, previous_ims_action="Accepted")
		frappe.db.delete(STATUS)
		stamps.reset_request_cache()
		doc = frappe.get_doc("GST Inward Supply", doc.name)
		doc.return_period_2b = "112026"
		doc.save(ignore_permissions=True)
		self.assertFalse(frappe.db.exists(STATUS, COMPANY_GSTIN))
		doc.previous_ims_action = "Rejected"
		doc.save(ignore_permissions=True)
		self.assertTrue(frappe.db.exists(STATUS, COMPANY_GSTIN))
