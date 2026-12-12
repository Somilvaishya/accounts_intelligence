"""Tests for the bill hooks that couple India Compliance's ITC Claim Period to the register: a new bill is
unclaimed, editing ITC Claim Period claims or unclaims through the chain, and cancel takes the claim back."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register
from accounts_intelligence.tests.gst_helpers import GSTTestCase, this_period


class TestBillHooks(GSTTestCase):
	def ready_bill(self):
		pi = self.make_pi()
		self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="Accepted",
			previous_ims_action="Accepted",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		return self.reload(pi)

	def state(self, pi):
		return frappe.db.get_value(
			"Purchase Invoice", pi.name, ["ai_itc_status", "ai_itc_claimed_in", "itc_claim_period"]
		)

	def test_ai_hooks_run_after_ic(self):
		validate = frappe.get_hooks("doc_events")["Purchase Invoice"]["validate"]
		ic = validate.index("india_compliance.gst_india.overrides.purchase_invoice.validate")
		ours = validate.index("accounts_intelligence.gst.bill_hooks.validate")
		self.assertLess(ic, ours)

	def test_submit_controlled_bill_is_unclaimed_and_deferred(self):
		self.assertEqual(self.state(self.make_pi()), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_draft_save_sets_deferred(self):
		pi = self.make_pi(do_not_submit=1)
		self.assertEqual(self.state(pi), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_not_claimable_keeps_ic_period(self):
		pi = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		self.assertEqual(self.state(pi), (gst.STATUS_NOT_CLAIMABLE, None, periods.period_of(pi.posting_date)))

	def test_edit_itc_claim_period_claims_when_chain_passes(self):
		pi = self.ready_bill()
		pi.itc_claim_period = this_period()
		pi.save()
		self.assertEqual(self.state(pi), (gst.STATUS_CLAIMED, this_period(), this_period()))
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", pi.name, "ai_itc_claim_source"), gst.SOURCE_CLAIM
		)
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Claim")

	def test_edit_itc_claim_period_refused_when_chain_fails(self):
		pi = self.reload(self.make_pi())  # not matched
		pi.itc_claim_period = this_period()
		with self.assertRaisesRegex(frappe.ValidationError, "Step 1"):
			pi.save()
		self.assertEqual(self.state(pi), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))
		# round 2 review, minors: a refusal on the form is kept in the GST Log as every other block is
		log = frappe.get_last_doc("Accounts Intelligence GST Log")
		self.assertEqual((log.action, log.result, log.reference_doctype), ("Blocked", "Refused", "Purchase Invoice"))
		self.assertIn(pi.name, log.message)

	def test_edit_to_deferred_unclaims(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		pi = self.reload(pi)
		pi.itc_claim_period = gst.DEFERRED
		pi.save()
		self.assertEqual(self.state(pi), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_edit_to_garbage_refused(self):
		pi = self.ready_bill()
		pi.itc_claim_period = "13-2026"
		with self.assertRaises(frappe.ValidationError):
			pi.save()
		self.assertEqual(self.state(pi), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_moving_a_claim_to_another_period_rechecks_the_chain(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		pi = self.reload(pi)
		pi.itc_claim_period = periods.shift(this_period(), -1)  # before the posting period
		with self.assertRaisesRegex(frappe.ValidationError, "posted in"):
			pi.save()
		self.assertEqual(self.state(pi), (gst.STATUS_CLAIMED, this_period(), this_period()))

	def test_direct_register_edit_refused(self):
		pi = self.ready_bill()
		pi.ai_itc_status = gst.STATUS_CLAIMED
		pi.ai_itc_claimed_in = this_period()
		with self.assertRaisesRegex(frappe.ValidationError, "ITC Status"):
			pi.save()

	def test_defer_reason_editable_on_form(self):
		pi = self.ready_bill()
		pi.ai_itc_defer_reason = "Supplier to amend"
		pi.save()
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", pi.name, "ai_itc_defer_reason"), "Supplier to amend"
		)

	def test_defer_reason_refused_on_claimed_bill(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		pi = self.reload(pi)
		pi.ai_itc_defer_reason = "Supplier to amend"
		with self.assertRaisesRegex(frappe.ValidationError, "claimed"):
			pi.save()

	def test_cancel_unclaims_in_unlocked_period(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		self.reload(pi).cancel()
		self.assertEqual(self.state(pi), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_cancel_keeps_claim_in_locked_period(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", periods.shift(this_period(), 1))
		try:
			self.reload(pi).cancel()
		finally:
			frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042026")
		self.assertEqual(self.state(pi), (gst.STATUS_CLAIMED, this_period(), this_period()))

	def test_amended_bill_starts_unclaimed(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		self.reload(pi).cancel()
		amended = frappe.copy_doc(self.reload(pi))  # copies no_copy fields too, as a script might
		amended.amended_from = pi.name
		amended.docstatus = 0
		amended.insert()
		amended.submit()
		self.assertEqual(self.state(amended), (gst.STATUS_UNCLAIMED, None, gst.DEFERRED))

	def test_hooks_noop_when_disabled(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		try:
			pi = self.make_pi()
			status, claimed_in, period = self.state(pi)
			self.assertFalse(status)
			self.assertFalse(claimed_in)
			self.assertEqual(period, periods.period_of(pi.posting_date))
		finally:
			frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)

	def test_blank_register_value_is_not_an_edit(self):
		"""Review #14: a form sending "" where the database has NULL must not count as editing the register."""
		pi = self.ready_bill()
		pi.ai_itc_claim_source = ""
		pi.ai_itc_claimed_in = ""
		pi.ai_itc_defer_note = "checked"
		pi.save()
		self.assertEqual(frappe.db.get_value("Purchase Invoice", pi.name, "ai_itc_defer_note"), "checked")

	def test_a_bill_of_a_gstin_not_the_companys_is_left_to_india_compliance(self):
		"""Round 3, R5 (KGO: 9 GSTINs of other PANs on company addresses): the register controls only bills whose
		company GSTIN is one of the company's own; others keep India Compliance's ITC Claim Period, are not swept, and
		claim / unclaim refuse them."""
		from accounts_intelligence.gst import bills, coupling
		from accounts_intelligence.tests.gst_helpers import SUPPLIER_GSTIN

		pi = self.make_pi()
		row = bills.load("Purchase Invoice", [pi.name])[pi.name]
		self.assertTrue(bills.is_controlled("Purchase Invoice", row))
		for gstin in (SUPPLIER_GSTIN, "", None):
			row.company_gstin = gstin
			self.assertFalse(bills.is_controlled("Purchase Invoice", row), gstin)
		# a new bill of that GSTIN: India Compliance's period kept, not made Unclaimed / Deferred
		doc = frappe.get_doc("Purchase Invoice", pi.name)
		doc.company_gstin, doc.ai_itc_status, doc.itc_claim_period = SUPPLIER_GSTIN, None, "112026"
		from accounts_intelligence.gst import bill_hooks

		bill_hooks.validate(doc)
		self.assertEqual((doc.ai_itc_status, doc.itc_claim_period), (None, "112026"))
		# a submitted one: not swept, claim and unclaim refused
		frappe.db.set_value(
			"Purchase Invoice", pi.name, {"company_gstin": SUPPLIER_GSTIN, "itc_claim_period": "112026"}
		)
		self.assertNotIn(pi.name, coupling.sweep()["fixed"])
		self.assertEqual(frappe.db.get_value("Purchase Invoice", pi.name, "itc_claim_period"), "112026")
		self.assertIn("not under GST claim control", register.claim("Purchase Invoice", [pi.name], this_period())["refused"][pi.name])
		frappe.db.set_value("Purchase Invoice", pi.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": "112026"})
		self.assertIn("not under GST claim control", register.unclaim("Purchase Invoice", [pi.name])["refused"][pi.name])
