"""Cost Center branch mode (Business Needed Solutions): a branch's address gives its GSTIN, and a reversal's contra
row goes to the GSTIN's primary branch. Location mode is unchanged. Made-up data; skips without the app."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from accounts_intelligence.gst import branch as gst_branch
from accounts_intelligence.gst.other import isd
from accounts_intelligence.gst.reversal import book
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN


class TestBranchMode(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if "business_needed_solutions" not in frappe.get_installed_apps():
			raise cls.skipException("Business Needed Solutions not installed")
		from business_needed_solutions.bns_branch_accounting import branch
		from business_needed_solutions.bns_branch_accounting.test_branch_dimension import (
			ADDR_A, ADDR_B, CODE_A, CODE_B, LOC_A, LOC_B, WH_A, WH_B, ensure_branch_cc, ensure_location,
		)  # fmt: skip

		ensure_location(LOC_A, CODE_A, ADDR_A, WH_A)
		ensure_location(LOC_B, CODE_B, ADDR_B, WH_B)
		cls.cc_a = ensure_branch_cc("BNS Branch Test A", CODE_A, LOC_A, ADDR_A, WH_A)  # address: COMPANY_GSTIN
		cls.cc_b = ensure_branch_cc("BNS Branch Test B", CODE_B, LOC_B, ADDR_B, WH_B)  # another state
		frappe.db.commit()
		cls.branch = branch

	def setUp(self):
		self._mode("Cost Center")

	def tearDown(self):
		frappe.db.rollback()
		self.branch.clear_branch_cache()

	def _mode(self, mode):
		frappe.db.set_single_value(self.branch.SETTINGS, "branch_dimension", mode)
		self.branch.clear_branch_cache()

	def test_branch_address_places_the_centre(self):
		out = isd.centre_gstins(COMPANY, [COMPANY_GSTIN])
		self.assertEqual(out.get(self.cc_a), {COMPANY_GSTIN})

	def test_location_mode_uses_names_only(self):
		self._mode("Location")
		self.assertEqual(gst_branch.branch_gstins(COMPANY), {})
		self.assertNotIn(self.cc_a, isd.centre_gstins(COMPANY, [COMPANY_GSTIN]))

	def test_primary_branch(self):
		self.assertIsNone(gst_branch.primary_branch(COMPANY, COMPANY_GSTIN))
		frappe.db.set_value("Cost Center", self.cc_a, "is_gstin_primary", 1)
		self.assertEqual(gst_branch.primary_branch(COMPANY, COMPANY_GSTIN), self.cc_a)
		frappe.db.set_value("Cost Center", self.cc_b, "is_gstin_primary", 1)  # other GSTIN: not picked
		self.assertEqual(gst_branch.primary_branch(COMPANY, COMPANY_GSTIN), self.cc_a)
		self._mode("Location")
		self.assertIsNone(gst_branch.primary_branch(COMPANY, COMPANY_GSTIN))

	def _contra_cost_center(self):
		made = {}

		def fake_get_doc(d):
			made.update(d)
			return MagicMock()

		accounts = {"igst_account": "Input IGST", "cgst_account": "Input CGST", "sgst_account": "Input SGST"}
		with patch("india_compliance.gst_india.utils.get_gst_accounts_by_type", return_value=accounts), patch.object(
			book, "reversal_account", return_value="Reversal Account"
		), patch("accounts_intelligence.gst.tieout.months", return_value=["122026"]), patch.object(
			frappe, "get_doc", fake_get_doc
		):
			book._journal(COMPANY, COMPANY_GSTIN, "Journal Entry", None, "122026", {"igst": 10}, "test")
		return made["accounts"][0]["cost_center"]

	def test_contra_row_goes_to_primary_branch(self):
		default = frappe.get_cached_value("Company", COMPANY, "cost_center")
		self.assertEqual(self._contra_cost_center(), default)
		frappe.db.set_value("Cost Center", self.cc_a, "is_gstin_primary", 1)
		self.assertEqual(self._contra_cost_center(), self.cc_a)
		self._mode("Location")
		self.assertEqual(self._contra_cost_center(), default)
