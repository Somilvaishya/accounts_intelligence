"""Tests for the coupling with India Compliance: its automatic ITC Claim Period moves (on match, manual
link, IMS action) leave bills the register controls alone, and the sweep repairs any drift."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import coupling, periods, register
from accounts_intelligence.tests.gst_helpers import GSTTestCase, this_period


def _itc_claim():
	from india_compliance.gst_india.utils import itc_claim

	return itc_claim


class TestCoupling(GSTTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		coupling.install()

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def bill_and_doc(self):
		pi = self.make_pi()
		doc = self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="No Action",
			previous_ims_action="No Action",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		return pi, doc

	def period(self, pi):
		return frappe.db.get_value("Purchase Invoice", pi.name, "itc_claim_period")

	def ic_comments(self, pi):
		return frappe.get_all(
			"Comment",
			filters={"reference_name": pi.name, "content": ["like", "ITC Claim Period set to % via %"]},
			pluck="content",
		)

	def test_install_is_idempotent(self):
		self.assertTrue(coupling.install())
		self.assertTrue(coupling.install())
		wrapper = _itc_claim()._bulk_update
		self.assertTrue(wrapper._ai_gst_wrapped)
		self.assertFalse(getattr(wrapper._ai_gst_original, "_ai_gst_wrapped", False))
		self.assertTrue(coupling.is_active())

	def test_ic_match_leaves_controlled_bill_alone(self):
		pi, doc = self.bill_and_doc()
		_itc_claim().set_itc_claim_period_on_match([pi.name], {doc.name: pi.name}, doctype="Purchase Invoice")
		self.assertEqual(self.period(pi), gst.DEFERRED)
		self.assertEqual(self.ic_comments(pi), [])

	def test_ic_ims_accept_leaves_controlled_bill_alone(self):
		pi, doc = self.bill_and_doc()
		_itc_claim().set_itc_claim_period_on_ims_action([doc.name], "Accepted", ims_period=this_period())
		self.assertEqual(self.period(pi), gst.DEFERRED)

	def test_ic_still_moves_bills_it_controls(self):
		pi, doc = self.bill_and_doc()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		_itc_claim().set_itc_claim_period_on_match([pi.name], {doc.name: pi.name}, doctype="Purchase Invoice")
		self.assertEqual(self.period(pi), this_period())
		self.assertEqual(len(self.ic_comments(pi)), 1)

	def test_ic_moves_not_claimable_bill(self):
		pi = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", gst.DEFERRED)
		_itc_claim()._bulk_update({this_period(): {pi.name}}, "Purchase Invoice", "Reconciliation")
		self.assertEqual(self.period(pi), this_period())

	def test_mixed_update_filters_only_controlled(self):
		controlled, _ = self.bill_and_doc()
		other = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		frappe.db.set_value("Purchase Invoice", other.name, "itc_claim_period", gst.DEFERRED)
		_itc_claim()._bulk_update({this_period(): {controlled.name, other.name}}, "Purchase Invoice", "Test")
		self.assertEqual(self.period(controlled), gst.DEFERRED)
		self.assertEqual(self.period(other), this_period())

	def test_sweep_fixes_unlocked_drift(self):
		pi, _ = self.bill_and_doc()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", this_period())
		result = coupling.sweep()
		self.assertIn(pi.name, result["fixed"])
		self.assertEqual(self.period(pi), gst.DEFERRED)
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Sweep")

	def test_sweep_fixes_claimed_bill_drift(self):
		pi, doc = self.bill_and_doc()
		frappe.db.set_value(
			"GST Inward Supply", doc.name, {"ims_action": "Accepted", "previous_ims_action": "Accepted"}
		)
		register.claim("Purchase Invoice", [pi.name], this_period())
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", gst.DEFERRED)
		self.assertIn(pi.name, coupling.sweep()["fixed"])
		self.assertEqual(self.period(pi), this_period())

	def test_sweep_reports_locked_drift_without_change(self):
		pi, doc = self.bill_and_doc()
		frappe.db.set_value(
			"GST Inward Supply", doc.name, {"ims_action": "Accepted", "previous_ims_action": "Accepted"}
		)
		register.claim("Purchase Invoice", [pi.name], this_period())
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", periods.shift(this_period(), 1))
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", gst.DEFERRED)
		result = coupling.sweep()
		self.assertIn(pi.name, result["locked_drift"])
		self.assertNotIn(pi.name, result["fixed"])
		self.assertEqual(self.period(pi), gst.DEFERRED)

	def test_sweep_does_nothing_when_disabled(self):
		pi, _ = self.bill_and_doc()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", this_period())
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.assertEqual(coupling.sweep(), {"fixed": [], "locked_drift": []})
		self.assertEqual(self.period(pi), this_period())

	def test_is_active_false_when_signature_differs(self):
		module = _itc_claim()
		saved = module._bulk_update
		module._bulk_update = lambda changes, kind: None
		try:
			self.assertFalse(coupling.install())
			self.assertFalse(coupling.is_active())
		finally:
			module._bulk_update = saved
		self.assertTrue(coupling.is_active())

	def test_hooks_registered(self):
		self.assertIn(
			"accounts_intelligence.gst.coupling.ensure_installed", frappe.get_hooks("before_request")
		)
		self.assertIn("accounts_intelligence.gst.coupling.ensure_installed", frappe.get_hooks("before_job"))
		cron = frappe.get_hooks("scheduler_events")["cron"]["*/10 * * * *"]
		self.assertIn("accounts_intelligence.gst.coupling.scheduled_sweep", cron)

	def test_filter_passes_through_silently_without_accounts_intelligence(self):
		"""Review #3: a worker that served an AI site must not spam Error Logs on a site without AI."""
		from unittest.mock import patch

		updates = {"112026": {"X-1"}}
		before = frappe.db.count("Error Log")
		apps = [a for a in frappe.get_installed_apps() if a != "accounts_intelligence"]
		missing = frappe.DoesNotExistError("DocType Accounts Intelligence Settings not found")
		with (
			patch("frappe.get_installed_apps", return_value=apps),
			patch("frappe.db.get_single_value", side_effect=missing),
		):
			self.assertEqual(coupling._filter(updates, "Purchase Invoice"), updates)
		self.assertEqual(frappe.db.count("Error Log"), before)

	def test_ensure_installed_never_raises(self):
		"""Review #11: a failure here would fail every request on the site."""
		from unittest.mock import patch

		with patch.object(coupling, "install", side_effect=RuntimeError("boom")):
			coupling.ensure_installed()

	def test_sweep_updates_modified(self):
		"""Review #12: a form opened before the sweep must not be saved back over it."""
		pi, _ = self.bill_and_doc()
		frappe.db.set_value(
			"Purchase Invoice", pi.name, "itc_claim_period", this_period(), update_modified=False
		)
		before = frappe.db.get_value("Purchase Invoice", pi.name, "modified")
		coupling.sweep()
		self.assertGreater(frappe.db.get_value("Purchase Invoice", pi.name, "modified"), before)
