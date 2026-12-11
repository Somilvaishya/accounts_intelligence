"""Tests for the IMS guards: an IMS action or upload that would leave a claimed bill's supplier document
Rejected, Pending or No Action is refused, and nothing is sent to the portal (IC's upload is mocked)."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import ims_guard, register
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"


class TestIMSGuard(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def claimed(self, classification="B2B"):
		pi = self.make_pi()
		doc = self.make_inward(
			pi, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)
		self.assertEqual(register.claim("Purchase Invoice", [pi.name], this_period())["claimed"], [pi.name])
		if classification != "B2B":
			frappe.db.set_value("GST Inward Supply", doc.name, "classification", classification)
		return pi, doc

	def unclaimed(self):
		pi = self.make_pi()
		doc = self.make_inward(
			pi, return_period_2b=this_period(), ims_action="No Action", previous_ims_action="No Action",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)
		return pi, doc

	def ims(self, period=None):
		doc = frappe.get_doc("GST Invoice Management System")
		doc.period = period
		return doc

	def action(self, doc):
		return frappe.db.get_value("GST Inward Supply", doc.name, "ims_action")

	def test_override_registered(self):
		self.assertIsInstance(frappe.get_doc("GST Invoice Management System"), ims_guard.GuardedIMS)

	def test_reject_of_claimed_bill_refused(self):
		pi, doc = self.claimed()
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {pi.name} first"):
			self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Accepted")
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Blocked")

	def test_pending_and_no_action_of_claimed_bill_refused(self):
		_, doc = self.claimed()
		for action in ("Pending", "No Action"):
			with self.assertRaises(frappe.ValidationError):
				self.ims().update_action([doc.name], action)
		self.assertEqual(self.action(doc), "Accepted")

	def test_accept_allowed(self):
		_, doc = self.claimed()
		self.ims().update_action([doc.name], "Accepted")
		self.assertEqual(self.action(doc), "Accepted")

	def test_reject_of_unclaimed_bill_allowed_and_ic_runs(self):
		_, doc = self.unclaimed()
		self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Rejected")

	def test_amendment_row_not_blocked(self):
		_, doc = self.claimed(classification="B2BA")
		self.ims().update_action([doc.name], "Pending")
		self.assertEqual(self.action(doc), "Pending")

	def test_credit_note_row_blocked(self):
		_, doc = self.claimed(classification="CDNR")
		with self.assertRaises(frappe.ValidationError):
			self.ims().update_action([doc.name], "Rejected")

	def test_filed_ims_period_refused(self):
		_, doc = self.unclaimed()
		frappe.get_doc(
			{
				"doctype": "GST Return Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR3B",
				"return_period": "032026",
				"filing_status": "Filed",
			}
		).insert(ignore_permissions=True)
		with self.assertRaisesRegex(frappe.ValidationError, "032026"):
			self.ims(period="032026").update_action([doc.name], "Accepted")

	def test_guards_off_when_disabled(self):
		_, doc = self.claimed()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Rejected")

	def test_upload_refused_lists_rows(self):
		pi, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "Rejected")  # changed outside the guard
		with patch(f"{IC_IMS}.save_ims_invoices") as upload:
			with self.assertRaisesRegex(frappe.ValidationError, doc.bill_no):
				ims_guard.save_invoices(COMPANY_GSTIN)
			upload.assert_not_called()

	def test_upload_allowed_calls_ic(self):
		# rows other tests in this class left waiting for upload are not this test's subject
		frappe.db.sql(
			"update `tabGST Inward Supply` set previous_ims_action = ims_action where company_gstin = %s",
			COMPANY_GSTIN,
		)
		_, doc = self.unclaimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "Rejected")
		with patch(f"{IC_IMS}.save_ims_invoices", return_value="ok") as upload:
			self.assertEqual(ims_guard.save_invoices(COMPANY_GSTIN), "ok")
			upload.assert_called_once_with(COMPANY_GSTIN)

	def test_reupload_and_reset_guarded(self):
		_, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "No Action")
		with patch(f"{IC_IMS}.reset_ims_invoices") as reset, patch(f"{IC_IMS}.frappe.enqueue") as enqueue:
			with self.assertRaises(frappe.ValidationError):
				ims_guard.reset_invoices(COMPANY_GSTIN)
			with self.assertRaises(frappe.ValidationError):
				ims_guard.sync_with_gstn_and_reupload(COMPANY_GSTIN)
			reset.assert_not_called()
			enqueue.assert_not_called()

	def test_whitelisted_overrides_registered(self):
		overrides = frappe.get_hooks("override_whitelisted_methods")
		for method in ("save_invoices", "reset_invoices", "sync_with_gstn_and_reupload"):
			self.assertEqual(overrides[f"{IC_IMS}.{method}"], [f"accounts_intelligence.gst.ims_guard.{method}"])
