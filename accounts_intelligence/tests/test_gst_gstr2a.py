"""Tests for GSTR-2A downloads (pull step "gstr2a", all mocked: no GSTN call) and D10: with "Download GSTR-2A" on, every
due period is downloaded once, open ones refreshed daily, and settled ones downloaded once more after the suppliers'
filings are due; a due period without a download is D10. With it off, one amber D10 per GSTIN says the checks are
off."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import missing, pull
from accounts_intelligence.gst.other import gstr2a
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, log_2a
from accounts_intelligence.tests.test_gst_pull import GSTR2, PullCase

TODAY = "2026-12-20"


class TestGstr2a(PullCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 1)

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		super().tearDown()

	def log(self, period, when, request_id=None):
		log_2a(period, when, queued=("B2B",) if request_id else ())

	def filed(self, period):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": period,
			 "filing_status": "Filed", "acknowledgement_number": "AA" + period}
		).insert(ignore_permissions=True)  # fmt: skip

	def pulled(self, today=TODAY):
		stack, _m = self.mocks()
		with stack, patch.object(pull, "_returns_status"), patch(f"{GSTR2}.download_gstr_2a") as download:
			result = pull.pull(COMPANY_GSTIN, today=today)
		return result, (download.call_args.args[1] if download.called else None), download

	def test_setting_is_off_by_default(self):
		field = frappe.get_meta(gst.SETTINGS).get_field("gst_download_2a")
		self.assertEqual((field.fieldtype, field.default), ("Check", "0"))

	def test_due_periods_never_downloaded_are_asked_for(self):
		self.session()
		result, asked, download = self.pulled()
		self.assertIn("gstr2a", result["done"])
		download.assert_called_once()
		self.assertEqual(download.call_args.args[0], COMPANY_GSTIN)
		self.assertEqual(asked[0], "042026")
		self.assertIn("112026", asked)  # complete after 13 December
		self.assertNotIn("122026", asked)  # the month is not over
		_r, asked, _d = self.pulled(today="2026-12-13")
		self.assertNotIn("112026", asked)  # GSTR-1 of November may still come in until the 13th

	def test_off_or_without_session_nothing_is_downloaded(self):
		_r, asked, download = self.pulled()
		download.assert_not_called()  # no session
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		_r, asked, download = self.pulled()
		download.assert_not_called()

	def test_open_period_refreshed_daily_filed_one_once_settled(self):
		self.session()
		old = add_days(now_datetime(), -3)
		for period in ("042026", "052026", "062026", "072026", "082026", "092026", "102026"):
			self.log(period, old)
		self.log("112026", "2026-12-15 10:00:00")  # complete on 13 December
		self.filed("042026")
		self.filed("112026")
		_r, asked, _d = self.pulled()
		self.assertIn("102026", asked)  # open: refreshed once a day
		self.assertNotIn("112026", asked)  # filed; its suppliers' returns are not all due yet
		self.assertNotIn("042026", asked)  # filed and downloaded after its suppliers' returns were due
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR2a", "return_period": "092026"},
							"last_updated_on", now_datetime())  # fmt: skip
		_r, asked, _d = self.pulled()
		self.assertNotIn("092026", asked)  # refreshed today

	def test_filed_period_downloaded_before_it_settled_is_asked_once_more(self):
		"""A download made before the suppliers' GSTR-3B (and the operators' GSTR-8) were due says nothing about them:
		once that date has passed the period is downloaded again, once."""
		self.session()
		self.filed("082026")
		self.log("082026", "2026-09-15 10:00:00")  # August settles on 31 October
		_r, asked, _d = self.pulled()
		self.assertIn("082026", asked)
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR2a", "return_period": "082026"},
							"last_updated_on", "2026-11-02 10:00:00")  # fmt: skip
		_r, asked, _d = self.pulled()
		self.assertNotIn("082026", asked)
		self.assertEqual(str(gstr2a.settled_on("082026")), "2026-10-31")
		self.assertEqual(str(gstr2a.settled_on("042026")), "2026-07-24")  # a quarterly supplier's 3B: 24 July

	def test_rule_37a_deadline_asks_for_one_more_download(self):
		"""Rule 37A judges "not filed" only from a GSTR-2A downloaded after 30 September after the year."""
		self.session()
		self.filed("092026")
		self.log("092026", "2026-12-01 10:00:00")  # settled (24 Oct) and before 30 Sep 2027
		_r, asked, _d = self.pulled()
		self.assertNotIn("092026", asked)
		_r, asked, _d = self.pulled(today="2027-10-01")
		self.assertIn("092026", asked)

	def test_failure_is_recorded_and_the_rest_runs(self):
		self.session()
		stack, m = self.mocks()
		with stack, patch.object(pull, "_returns_status"), \
				patch(f"{GSTR2}.download_gstr_2a", side_effect=frappe.ValidationError("2A down")):
			result = pull.pull(COMPANY_GSTIN, today=TODAY)
		self.assertIn("2A down", result["errors"]["gstr2a"])
		m["pr_reco"].assert_called_once()

	def d10(self, today=TODAY):
		return [i for i in missing.items(gstin=COMPANY_GSTIN, today=today) if i["code"] == "D10"]

	def test_d10_per_due_period_without_a_download(self):
		found = self.d10()
		periods = [i["period"] for i in found]
		self.assertEqual(periods[0], "042026")
		self.assertIn("112026", periods)
		self.assertNotIn("122026", periods)
		self.assertEqual({(i["area"], i["severity"]) for i in found}, {("data", "red")})
		self.log("042026", "2026-05-20 10:00:00")
		self.assertNotIn("042026", [i["period"] for i in self.d10()])
		self.log("052026", now_datetime(), request_id="Q1")  # queued: not in yet
		self.assertIn("052026", [i["period"] for i in self.d10()])
		self.assertEqual(missing.LABELS["D10"], "GSTR-2A not downloaded")

	def test_downloaded_only_when_every_section_is_in(self):
		"""Final review M10 I2: a GSTR-2A with a section missing or still queued is not downloaded (A2, A3, T1, T2 and
		D10 would read a partial one); with every section in, it was downloaded when the oldest came in."""
		log_2a("052026", "2026-06-25 10:00:00", only=("B2B",))
		self.assertNotIn((COMPANY_GSTIN, "052026"), gstr2a.downloads([COMPANY_GSTIN]))
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "052026"})
		log_2a("052026", "2026-06-20 10:00:00", queued=("TDS",))
		self.assertNotIn((COMPANY_GSTIN, "052026"), gstr2a.downloads([COMPANY_GSTIN]))
		self.assertIn("052026", [i["period"] for i in self.d10()])
		frappe.db.set_value(
			"GSTR Import Log", {"gstin": COMPANY_GSTIN, "classification": "TDS"}, "request_id", None
		)
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "classification": "B2B"},
							"last_updated_on", "2026-06-25 10:00:00")  # fmt: skip
		self.assertEqual(
			str(gstr2a.downloads([COMPANY_GSTIN])[(COMPANY_GSTIN, "052026")]), "2026-06-20 10:00:00"
		)

	def test_off_one_amber_item_per_gstin(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		[item] = self.d10()
		self.assertEqual(
			(item["severity"], item["gstin"], item["period"]), ("amber", COMPANY_GSTIN, "122026")
		)
		self.assertIn("GSTR-2A checks are off", item["message"])
		self.assertFalse(gstr2a.switched_on())
