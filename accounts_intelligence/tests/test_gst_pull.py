"""Tests for portal pulls through India Compliance's functions (all mocked: no GSTN call is ever made)."""

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_days, add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, periods, pull, stamps
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_tieout import retsum

GSTR2 = "india_compliance.gst_india.utils.gstr_2"
RETURNS = "india_compliance.gst_india.api_classes.taxpayer_returns"
STATUS = "Accounts Intelligence GSTIN Status"
# a GSTR-2B the portal has generated (on the 14th of last month) whose GSTR-3B is not filed: one that can be regenerated
OUT = periods.shift(this_period(), -2)


class PullCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(
			gst.SETTINGS,
			{"gst_enabled": 1, "gst_start_period": "042026", "gst_pull_enabled": 1, "gst_ims_interval": 6},
		)
		for doctype in ("GST Credential", "GSTR Import Log", "GST Return Log"):
			frappe.db.delete(doctype, {"gstin": COMPANY_GSTIN})
		frappe.db.delete(STATUS)
		frappe.db.delete("Accounts Intelligence GST Period")
		frappe.db.delete("Accounts Intelligence GST Return")
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_gstr1", 0)
		stamps.reset_request_cache()

	def session(self, hours=3):
		frappe.get_doc(
			{
				"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
				"parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
				"username": "test", "auth_token": "token", "session_expiry": add_to_date(now_datetime(), hours=hours),
			}
		).db_insert()  # fmt: skip

	def mocks(self, retsum_data=None):
		"""Every India Compliance function a pull may call, mocked."""
		stack = ExitStack()
		m = {
			"ims": stack.enter_context(patch(f"{GSTR2}.download_ims_invoices")),
			"gstr2b": stack.enter_context(patch(f"{GSTR2}.download_gstr_2b")),
			"ims_reco": stack.enter_context(patch.object(pull, "_reconcile_ims")),
			"pr_reco": stack.enter_context(patch.object(pull, "_reconcile_2b")),
			"api3b": stack.enter_context(patch(f"{RETURNS}.GSTR3bAPI")),
			"api2b": stack.enter_context(patch(f"{RETURNS}.GSTR2bAPI")),
		}
		m["api3b"].return_value.get_data.return_value = retsum_data or retsum(oth=(0, 0, 0, 0))
		return stack, m


class TestPull(PullCase):
	def test_no_session_no_call(self):
		stack, m = self.mocks()
		with stack, patch.object(pull, "_returns_status"):
			result = pull.pull(COMPANY_GSTIN)
		self.assertEqual(result["skipped"], "no valid portal session")
		for mock in m.values():
			mock.assert_not_called()

	def test_session_expiring_within_ten_minutes_counts_as_invalid(self):
		frappe.get_doc(
			{
				"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
				"parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
				"username": "test", "auth_token": "token", "session_expiry": add_to_date(now_datetime(), minutes=5),
			}
		).db_insert()  # fmt: skip
		self.assertFalse(pull.session_valid(COMPANY_GSTIN))

	def test_pull_downloads_ims_2b_reconciles_and_fetches_filed_3b(self):
		self.session()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "102026",
			 "filing_status": "Filed", "acknowledgement_number": "AA"}
		).insert(ignore_permissions=True)  # fmt: skip
		stack, m = self.mocks()
		with stack:
			result = pull.pull(COMPANY_GSTIN, today="2026-12-20")
		m["ims"].assert_called_once_with(COMPANY_GSTIN)
		requested = m["gstr2b"].call_args.args[1]
		self.assertIn("042026", requested)  # due and never downloaded
		self.assertIn("112026", requested)  # due after 14 December
		m["ims_reco"].assert_called_once()
		m["pr_reco"].assert_called_once()
		m["api3b"].assert_called_once_with(company_gstin=COMPANY_GSTIN, return_period="102026")
		self.assertEqual(
			frappe.db.get_value("Accounts Intelligence GST Period", f"{COMPANY_GSTIN}-102026", "status"),
			"Tied",
		)
		self.assertEqual(result["errors"], {})
		self.assertTrue(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_pull"))
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Pull")

	def test_a_reopened_period_fetched_again_is_not_locked(self):
		"""Round 3, R8: the pull fetches a reopened period's filed return again; it stays reopened until locked again."""
		from accounts_intelligence.gst import tieout

		self.session()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "102026",
			 "filing_status": "Filed", "acknowledgement_number": "AA"}
		).insert(ignore_permissions=True)  # fmt: skip
		stack, m = self.mocks()
		with stack:
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
			name = f"{COMPANY_GSTIN}-102026"
			self.assertEqual(frappe.db.get_value("Accounts Intelligence GST Period", name, "status"), "Tied")
			tieout.reopen(COMPANY_GSTIN, "102026")
			frappe.db.set_value("Accounts Intelligence GST Period", name, "last_fetch", None)
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
		self.assertEqual(m["api3b"].call_count, 2)  # fetched again
		self.assertEqual(
			frappe.db.get_value("Accounts Intelligence GST Period", name, ["status", "locked"]), ("Reopened", 0)
		)

	def test_a_failed_step_rolls_back_its_own_writes_only(self):
		"""Round 3, R14: each step of a pull in its own savepoint: one that fails half-way leaves nothing of its own
		behind, the steps before it stay, and a filed return that failed is still not tried again within a day."""
		self.session()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "102026",
			 "filing_status": "Filed", "acknowledgement_number": "AA"}
		).insert(ignore_permissions=True)  # fmt: skip

		def log(period):
			frappe.get_doc(
				{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": period}
			).insert(ignore_permissions=True)

		def half_way(gstin, wanted):
			log("052026")
			raise frappe.ValidationError("portal error")

		stack, m = self.mocks()
		m["api3b"].return_value.get_data.side_effect = frappe.ValidationError("portal down")
		with stack, patch.object(pull, "_download_ims", side_effect=lambda gstin: log("042026")), patch.object(
			pull, "_download_2b", side_effect=half_way
		):
			result = pull.pull(COMPANY_GSTIN, today="2026-12-20")
		self.assertEqual(set(result["errors"]), {"gstr2b", "gstr3b 102026"})
		self.assertIn("ims", result["done"])
		logged = set(frappe.get_all("GSTR Import Log", filters={"gstin": COMPANY_GSTIN}, pluck="return_period"))
		self.assertIn("042026", logged)  # the step before stays
		self.assertNotIn("052026", logged)  # the failed step's own write is rolled back
		self.assertTrue(
			frappe.db.get_value("Accounts Intelligence GST Period", f"{COMPANY_GSTIN}-102026", "last_fetch")
		)  # tried: not again within a day

	def test_fresh_ims_not_downloaded_again_unless_forced(self):
		self.session()
		frappe.get_doc(
			{"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_received": now_datetime()}
		).insert(ignore_permissions=True)
		stack, m = self.mocks()
		with stack:
			pull.pull(COMPANY_GSTIN)
			m["ims"].assert_not_called()
			pull.pull(COMPANY_GSTIN, force=True)
			m["ims"].assert_called_once()

	def test_downloaded_2b_of_a_filed_period_not_asked_again(self):
		self.session()
		for period in ("042026", "052026"):
			frappe.get_doc(
				{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": period,
				 "last_updated_on": add_days(now_datetime(), -40)}
			).insert(ignore_permissions=True)  # fmt: skip
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "042026",
			 "filing_status": "Filed", "acknowledgement_number": "AA"}
		).insert(ignore_permissions=True)  # fmt: skip
		stack, m = self.mocks()
		with stack:
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
		requested = m["gstr2b"].call_args.args[1]
		self.assertNotIn("042026", requested)  # filed: its GSTR-2B is final
		self.assertIn("052026", requested)  # open and older than a day: refreshed

	def test_one_failing_step_does_not_stop_the_others(self):
		self.session()
		stack, m = self.mocks()
		m["ims"].side_effect = frappe.ValidationError("portal down")
		with stack:
			result = pull.pull(COMPANY_GSTIN, today="2026-12-20")
		self.assertIn("portal down", result["errors"]["ims"])
		m["gstr2b"].assert_called_once()
		self.assertIn("portal down", frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_pull_result"))

	def test_scheduled_pull_off_by_default_setting(self):
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		with patch.object(pull, "pull") as one:
			pull.scheduled_pull()
		one.assert_not_called()

	def test_scheduled_pull_isolates_gstins(self):
		with (
			patch("frappe.db.commit"),  # the scheduler commits per GSTIN; the test database must not
			patch("frappe.db.rollback"),
			patch.object(gst, "company_gstins", return_value=["A", "B"]),
			patch.object(pull, "pull", side_effect=[RuntimeError("boom"), {"errors": {}}]) as one,
		):
			pull.scheduled_pull()
		self.assertEqual(one.call_count, 2)

	def test_endpoints_need_act_roles(self):
		frappe.set_user("Guest")
		try:
			for call in (
				lambda: api.pull_now(COMPANY_GSTIN),
				lambda: api.request_otp(COMPANY_GSTIN),
				lambda: api.regenerate_2b(COMPANY_GSTIN, this_period()),
			):
				with self.assertRaises(frappe.PermissionError):
					call()
		finally:
			frappe.set_user("Administrator")

	def test_pull_now_enqueues(self):
		with patch("frappe.enqueue", MagicMock()) as enqueue:
			api.pull_now(COMPANY_GSTIN)
		self.assertEqual(enqueue.call_args.kwargs["gstin"], COMPANY_GSTIN)
		self.assertTrue(enqueue.call_args.kwargs["force"])

	def test_filing_status_fetched_without_a_session(self):
		"""Review M2-M5 #5: the returns check is public; it must not wait for a portal session."""
		with patch("india_compliance.gst_india.utils.gstin_info.update_gstr_returns_info") as returns:
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
		fys = {c.args[2] for c in returns.call_args_list}
		self.assertEqual(
			fys, {"2026-27"}
		)  # every return from the start period (April 2026) is filed in FY 2026-27
		self.assertTrue(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_returns_check"))

	def test_unreadable_return_fetched_at_most_daily(self):
		"""Review M2-M5 #6: a format the parser cannot read must not be fetched (and billed) every hour."""
		self.session()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "102026",
			 "filing_status": "Filed", "acknowledgement_number": "AA"}
		).insert(ignore_permissions=True)  # fmt: skip
		stack, m = self.mocks(retsum_data={"unexpected": "shape"})
		with stack:
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
			pull.pull(COMPANY_GSTIN, today="2026-12-20")
		self.assertEqual(m["api3b"].call_count, 1)

	def test_regenerate_is_polled_by_the_scheduler(self):
		"""Review M2-M5 #8: regeneration can take long; it is followed by a job, not a sleeping request."""
		self.session()
		stack, m = self.mocks()
		api2b = m["api2b"].return_value
		api2b.regenerate.return_value = frappe._dict(reference_id="REF1")
		with stack:
			pull.regenerate_2b(COMPANY_GSTIN, OUT)
			self.assertEqual(frappe.db.get_value(STATUS, COMPANY_GSTIN, "regen_reference"), "REF1")
			api2b.generation_status.return_value = frappe._dict(status_cd="IP")
			pull.poll_regenerations()
			m["gstr2b"].assert_not_called()
			api2b.generation_status.return_value = frappe._dict(status_cd="P")
			pull.poll_regenerations()
		m["gstr2b"].assert_called_once_with(COMPANY_GSTIN, [OUT])
		self.assertFalse(frappe.db.get_value(STATUS, COMPANY_GSTIN, "regen_reference"))

	def test_regenerate_gives_up_after_35_minutes(self):
		self.session()
		stack, m = self.mocks()
		api2b = m["api2b"].return_value
		api2b.regenerate.return_value = frappe._dict(reference_id="REF1")
		api2b.generation_status.return_value = frappe._dict(status_cd="IP")
		with stack:
			pull.regenerate_2b(COMPANY_GSTIN, OUT)
			frappe.db.set_value(
				STATUS, COMPANY_GSTIN, "regen_requested_on", add_to_date(now_datetime(), minutes=-40)
			)
			pull.poll_regenerations()
		self.assertFalse(frappe.db.get_value(STATUS, COMPANY_GSTIN, "regen_reference"))
		self.assertIn("still in progress", frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_pull_result"))


class TestPullRoundTwo(PullCase):
	"""Round 2 review: items 4, 9, 10 and the regeneration poll's switch."""

	def test_a_month_of_a_filed_quarter_is_not_downloaded_again(self):
		"""item 4: a quarterly filer's GSTR-2B month is closed once its quarter's GSTR-3B is filed."""
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
						"return_period": "122026", "filing_status": "Filed", "acknowledgement_number": "AAQ",
						"filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": "102026", "last_updated_on": add_days(now_datetime(), -3)}).insert(
			ignore_permissions=True
		)  # fmt: skip
		self.assertNotIn("102026", pull._2b_periods(COMPANY_GSTIN, frappe.utils.getdate("2027-01-20")))

	def test_pull_now_is_queued_once_per_gstin(self):
		"""item 9: pressing Pull now twice queues one job."""
		with patch("frappe.enqueue", MagicMock()) as enqueue:
			api.pull_now(COMPANY_GSTIN)
		kwargs = enqueue.call_args.kwargs
		self.assertTrue(kwargs["deduplicate"])
		self.assertIn(COMPANY_GSTIN, kwargs["job_id"])

	def test_reconciles_only_after_a_download_or_when_forced(self):
		"""item 10: the hourly run reconciles only when a download step ran (or the pull is forced)."""
		self.session()
		stack, m = self.mocks()
		with stack, patch.object(pull, "_ims_stale", return_value=False), patch.object(pull, "_2b_periods", return_value=[]), \
				patch.object(pull, "_returns_check_due", return_value=False):  # fmt: skip
			pull.pull(COMPANY_GSTIN)
			m["ims_reco"].assert_not_called()
			m["pr_reco"].assert_not_called()
			pull.pull(COMPANY_GSTIN, force=True)
			m["ims_reco"].assert_called_once()
			m["pr_reco"].assert_called_once()
		stack, m = self.mocks()
		with stack, patch.object(pull, "_ims_stale", return_value=False), \
				patch.object(pull, "_2b_periods", return_value=["112026"]), \
				patch.object(pull, "_returns_check_due", return_value=False):  # fmt: skip
			pull.pull(COMPANY_GSTIN)
		m["gstr2b"].assert_called_once()
		m["ims_reco"].assert_called_once()
		m["pr_reco"].assert_called_once()

	def test_regenerations_are_not_followed_while_pulls_are_off(self):
		"""minors: the two-minute poll calls the portal only while "Pull from GST Portal" is on."""
		self.session()
		stack, m = self.mocks()
		api2b = m["api2b"].return_value
		api2b.regenerate.return_value = frappe._dict(reference_id="REF1")
		with stack:
			pull.regenerate_2b(COMPANY_GSTIN, OUT)
			frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
			pull.poll_regenerations()
		api2b.generation_status.assert_not_called()
		self.assertEqual(frappe.db.get_value(STATUS, COMPANY_GSTIN, "regen_reference"), "REF1")


DOWNLOAD = "india_compliance.gst_india.utils.gstr_1.gstr_1_download.download_gstr1_json_data"


class TestPullGSTR1(PullCase):
	"""Filed GSTR-1 data through India Compliance's download (mocked), when "Download GSTR-1 filed data" is on."""

	def filed(self, *found, data=(), gone=()):
		"""Filed GSTR-1 logs; data: its filed data attached (India Compliance's file); gone: attached, then the
		file deleted from disk (the link stays)."""
		import os

		for period in found:
			log = frappe.get_doc(
				{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": period,
				 "filing_status": "Filed", "company": COMPANY}
			).insert(ignore_permissions=True)  # fmt: skip
			if period in data or period in gone:
				log.update_json_for("filed", {"period": period})
				file = frappe.get_doc("File", {"attached_to_name": log.name, "attached_to_field": "filed"})
				self.addCleanup(frappe.delete_doc, "File", file.name, force=True, ignore_permissions=True)
				if period in gone:
					os.remove(file.get_full_path())

	def run_pull(self, enabled=True, download=None):
		from accounts_intelligence.gst.sales import gstr1

		stack, _m = self.mocks()
		download = download or MagicMock()
		with (
			stack,
			patch(DOWNLOAD, download),
			patch.object(pull, "_gstr1_api_enabled", return_value=enabled),
			patch.object(gstr1, "compute") as compute,
		):
			result = pull.pull(COMPANY_GSTIN, today="2026-12-20")
		return result, download, compute

	def test_setting_off_never_downloads(self):
		self.session()
		self.filed("102026")
		_result, download, _compute = self.run_pull()
		download.assert_not_called()

	def test_api_off_never_downloads(self):
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_gstr1", 1)
		self.filed("102026")
		_result, download, _compute = self.run_pull(enabled=False)
		download.assert_not_called()

	def test_downloads_each_filed_period_without_data_once_a_day(self):
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_gstr1", 1)
		self.filed("032026", "092026", "102026", "112026", data=("112026",))  # 032026: before the start period
		result, download, compute = self.run_pull()
		self.assertEqual([c.args[0].name for c in download.call_args_list],
						 [f"GSTR1-092026-{COMPANY_GSTIN}", f"GSTR1-102026-{COMPANY_GSTIN}"])  # fmt: skip
		self.assertEqual([c.args for c in compute.call_args_list], [(COMPANY_GSTIN, "092026"), (COMPANY_GSTIN, "102026")])
		self.assertIn("gstr1 092026", result["done"])
		_result, download, _compute = self.run_pull()
		download.assert_not_called()  # tried in the last day

	def test_a_filed_link_whose_file_is_gone_is_downloaded_again(self):
		"""Final review M7 10: a link to a file that is gone is no filed data: the period is downloaded again, after
		India Compliance's own remove_json_for has taken the dead link off (so its download attaches a new file)."""
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_gstr1", 1)
		self.filed("092026", "102026", data=("092026",), gone=("102026",))
		seen = {}

		def download(log):
			seen[log.name] = frappe.db.get_value("GST Return Log", log.name, "filed")

		self.run_pull(download=MagicMock(side_effect=download))
		self.assertEqual(seen, {f"GSTR1-102026-{COMPANY_GSTIN}": None})

	def test_failure_is_recorded_and_the_next_step_runs(self):
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_gstr1", 1)
		self.filed("092026", "102026")
		download = MagicMock(side_effect=[frappe.ValidationError("portal down"), None])
		result, download, compute = self.run_pull(download=download)
		self.assertIn("portal down", result["errors"]["gstr1 092026"])
		self.assertIn("gstr1 102026", result["done"])
		self.assertEqual(download.call_count, 2)
		from accounts_intelligence.gst.sales import gstr1

		self.assertTrue(frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, "092026"), "last_fetch"))
