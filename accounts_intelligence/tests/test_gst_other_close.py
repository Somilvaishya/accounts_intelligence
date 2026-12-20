"""Tests for the month close with the other returns: step 4 counts bills from a cancelled supplier GSTIN (A1); a step
"Other returns" after the claims lists the period's job work, ISD and TDS / TCS issues when the GSTIN has any of them,
and is not listed when it has none; steps are numbered by position."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, close
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, SUPPLIER_GSTIN
from accounts_intelligence.tests.test_gst_jobwork import JobworkCase
from accounts_intelligence.tests.test_gst_suppliers import SupplierCase


def step(result, key):
	return next((s for s in result["steps"] if s["key"] == key), None)


class TestCloseSuppliers(SupplierCase):
	def test_step_4_counts_bills_from_a_cancelled_gstin(self):
		bill = self.bill(claimed_in="062026")
		frappe.get_doc({"doctype": "GSTIN", "gstin": SUPPLIER_GSTIN, "status": "Cancelled",
						"cancelled_date": "2026-05-01"}).insert(ignore_permissions=True)  # fmt: skip
		matched = step(close.steps(COMPANY_GSTIN, "062026"), "matched")
		self.assertGreaterEqual(matched["count"], 1)
		self.assertIn("1 bill from a cancelled supplier GSTIN, not explained", matched["detail"])
		pages = [matched["link"]["page"]] + [link["page"] for link in matched["links"]]
		self.assertIn("suppliers", pages)
		api.explain("A1", "Purchase Invoice", bill.name, "Accepted risk", "Checked.", COMPANY_GSTIN, "062026")
		self.assertNotIn("cancelled supplier", step(close.steps(COMPANY_GSTIN, "062026"), "matched")["detail"])


class TestCloseOtherReturns(JobworkCase):
	def test_no_other_return_no_step_and_numbers_by_position(self):
		result = close.steps(COMPANY_GSTIN, "112026")
		self.assertIsNone(step(result, "others"))
		self.assertEqual([s["number"] for s in result["steps"]], list(range(1, 11)))
		# the reconciliation statements follow the tie-out and the GST ledgers: nothing filed or downloaded for
		# November, so not known (n/a)
		recon = step(result, "recon")
		self.assertEqual((recon["number"], recon["state"], recon["count"]), (10, "na", 0))
		self.assertIn("Not known", recon["detail"])

	def test_overdue_job_work_is_a_step_after_the_claims(self):
		challan = self.challan("2025-11-01")
		result = close.steps(COMPANY_GSTIN, "112026")
		others = step(result, "others")
		self.assertEqual((others["number"], others["title"], others["state"], others["count"]), (7, "Other returns: job work, ISD, TDS / TCS", "todo", 1))
		self.assertEqual([s["key"] for s in result["steps"]][5:], ["claims", "others", "filed", "tieout", "ledgers", "recon"])
		self.assertEqual([s["number"] for s in result["steps"]], list(range(1, 12)))
		recon = step(result, "recon")  # after the tie-out and the ledgers, by position: 11 with Other returns listed
		self.assertEqual((recon["number"], recon["state"]), (11, "na"))
		self.assertEqual((others["link"]["page"], others["link"]["params"]["gstin"]), ("jobwork", COMPANY_GSTIN))
		self.assertIn("J1", others["detail"])
		october = step(close.steps(COMPANY_GSTIN, "102026"), "others")
		self.assertEqual((october["state"], october["count"]), ("done", 0))  # applies, nothing due in October
		api.explain("J1", "Stock Entry", challan.name, "Other", "Extended by the Commissioner.", COMPANY_GSTIN, "112026")
		self.assertEqual(step(close.steps(COMPANY_GSTIN, "112026"), "others")["state"], "done")

	def test_close_data_works_each_area_out_once(self):
		"""Final review M10 M5: the month close reads job work and TDS / TCS once per call, not once for the view and
		again for the issues."""
		from unittest.mock import patch

		from accounts_intelligence.gst import other
		from accounts_intelligence.gst.other import itc04, tdstcs

		self.challan("2025-11-01")
		with patch.object(itc04, "movements", wraps=itc04.movements) as moved:
			found = other.close_data(COMPANY_GSTIN)
		self.assertEqual(moved.call_count, 1)
		self.assertIn("J1", [i["code"] for i in found["issues"]])
		self.assertEqual(found["areas"], ["jobwork"])
		row = {"gstin": COMPANY_GSTIN, "period": "052026", "kind": "TDS", "portal": None, "books": None,
			   "difference": None, "total": {}, "compared": "heads", "accounts_set": False, "operators": [],
			   "settled": False, "downloaded_on": None, "first_document": None, "first_voucher": None}  # fmt: skip
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 1)
		try:
			with (
				patch.object(itc04, "movements", wraps=itc04.movements) as moved,
				patch.object(tdstcs, "work_out", return_value=[row]) as worked,  # the GSTIN has TDS / TCS
			):
				found = other.close_data(COMPANY_GSTIN)
		finally:
			frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		self.assertEqual((moved.call_count, worked.call_count), (1, 1))
		self.assertEqual(found["areas"], ["jobwork", "tdstcs"])

	def test_itc04_due_counts_in_the_period_of_its_due_date(self):
		self.challan("2026-05-10")
		others = step(close.steps(COMPANY_GSTIN, "102026"), "others")
		self.assertEqual(others["count"], 1)
		self.assertIn("J3", others["detail"])


class TestCloseOff(JobworkCase):
	def test_gst_off_no_step(self):
		self.challan("2025-11-01")
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		try:
			from accounts_intelligence.gst.other import close_data

			self.assertEqual(close_data(COMPANY_GSTIN), {"areas": [], "issues": []})
		finally:
			frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
