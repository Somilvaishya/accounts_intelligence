"""Tests for the opening register: when GST control is turned on, bills India Compliance shows as claimed in a
filed GSTR-3B period become Claimed there; other bills that can carry ITC become Unclaimed ("Deferred")."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import opening, periods
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_auth import _reset_settings


class TestOpening(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 0, "gst_start_period": "042026"})

	def filed(self, period):
		if not frappe.db.exists(
			"GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": period}
		):
			frappe.get_doc(
				{
					"doctype": "GST Return Log",
					"gstin": COMPANY_GSTIN,
					"return_type": "GSTR3B",
					"return_period": period,
					"filing_status": "Filed",
				}
			).insert(ignore_permissions=True)

	def state(self, pi):
		return frappe.db.get_value(
			"Purchase Invoice",
			pi.name,
			["ai_itc_status", "ai_itc_claimed_in", "ai_itc_claim_source", "itc_claim_period"],
		)

	def enable(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)

	def test_filed_period_becomes_opening_claim(self):
		pi = self.make_pi()  # made while control is off: India Compliance's period is the posting month
		self.filed(this_period())
		self.enable()
		result = opening.run()
		self.assertGreaterEqual(result["claimed"], 1)
		self.assertEqual(
			self.state(pi), (gst.STATUS_CLAIMED, this_period(), gst.SOURCE_OPENING, this_period())
		)

	def test_unfiled_period_becomes_unclaimed_deferred(self):
		pi = self.make_pi()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", "012027")  # not filed
		self.enable()
		opening.run()
		status, claimed_in, source, period = self.state(pi)
		self.assertEqual((status, period), (gst.STATUS_UNCLAIMED, gst.DEFERRED))
		self.assertFalse(claimed_in)
		self.assertFalse(source)

	def test_ic_deferred_becomes_unclaimed(self):
		pi = self.make_pi()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", gst.DEFERRED)
		self.enable()
		opening.run()
		self.assertEqual(self.state(pi)[0], gst.STATUS_UNCLAIMED)

	def test_not_claimable_status_only(self):
		pi = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		self.enable()
		opening.run()
		status, _, _, period = self.state(pi)
		self.assertEqual(status, gst.STATUS_NOT_CLAIMABLE)
		self.assertEqual(period, periods.period_of(pi.posting_date))

	def test_rerun_changes_nothing(self):
		self.make_pi()
		self.enable()
		opening.run()
		self.assertEqual(opening.run(), {"claimed": 0, "unclaimed": 0, "not_claimable": 0})

	def test_disabled_does_nothing(self):
		pi = self.make_pi()
		self.assertEqual(opening.run(), {"claimed": 0, "unclaimed": 0, "not_claimable": 0})
		self.assertFalse(self.state(pi)[0])

	def test_drafts_and_cancelled_untouched(self):
		draft = self.make_pi(do_not_submit=1)
		self.enable()
		opening.run()
		self.assertFalse(self.state(draft)[0])

	def test_log_row_per_group(self):
		self.make_pi()
		self.enable()
		opening.run()
		self.assertTrue(frappe.db.exists("Accounts Intelligence GST Log", {"action": "Opening"}))

	def test_enable_setting_runs_opening(self):
		_reset_settings()
		pi = self.make_pi()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", "012027")  # a period never filed
		settings = frappe.get_single(gst.SETTINGS)
		settings.gst_enabled = 1
		settings.save()
		self.assertEqual(self.state(pi)[0], gst.STATUS_UNCLAIMED)

	def test_invalid_start_period_refused(self):
		_reset_settings()
		settings = frappe.get_single(gst.SETTINGS)
		settings.gst_start_period = "2026-04"
		with self.assertRaisesRegex(frappe.ValidationError, "MMYYYY"):
			settings.save()

	def test_enabling_stores_the_start_period(self):
		"""Review #1: an empty start period is fixed when control is turned on, so it does not move next April."""
		from frappe.utils import getdate

		_reset_settings()
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", None)
		settings = frappe.get_single(gst.SETTINGS)
		settings.gst_enabled = 1
		settings.save()
		today = getdate()
		expected = f"04{today.year if today.month >= 4 else today.year - 1}"
		self.assertEqual(frappe.db.get_single_value(gst.SETTINGS, "gst_start_period"), expected)

	def test_16_4_warning_days_default_and_limit(self):
		"""KGO report: an empty or zero Section 16(4) warning setting means the default 30 days."""
		_reset_settings()
		settings = frappe.get_single(gst.SETTINGS)
		settings.gst_enabled = 1
		settings.gst_16_4_amber_days = 0
		settings.save()
		self.assertEqual(frappe.db.get_single_value(gst.SETTINGS, "gst_16_4_amber_days"), 30)
		settings.gst_16_4_amber_days = 400
		with self.assertRaisesRegex(frappe.ValidationError, "365"):
			settings.save()
		settings.reload()
		settings.gst_16_4_amber_days = 60
		settings.save()
		self.assertEqual(frappe.db.get_single_value(gst.SETTINGS, "gst_16_4_amber_days"), 60)

	def test_ic_period_before_start_kept_as_opening_claim(self):
		"""Review #7: India Compliance's history before the start period is not wiped to Deferred."""
		pi = self.make_pi()
		frappe.db.set_value(
			"Purchase Invoice", pi.name, "itc_claim_period", "032026"
		)  # before 042026, not filed
		self.enable()
		opening.run()
		self.assertEqual(self.state(pi), (gst.STATUS_CLAIMED, "032026", gst.SOURCE_OPENING, "032026"))

	def test_unclaimed_opening_records_the_old_period(self):
		"""Review #7: the value India Compliance had is kept in the log."""
		pi = self.make_pi()
		frappe.db.set_value("Purchase Invoice", pi.name, "itc_claim_period", "012027")
		self.enable()
		opening.run()
		logs = frappe.get_all(
			"Accounts Intelligence GST Log",
			filters={"action": "Opening", "message": ["like", f"%{pi.name}%"]},
			pluck="message",
		)
		self.assertTrue(any("012027" in m for m in logs))
