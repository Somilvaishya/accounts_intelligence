"""Tests for following an IMS upload (gst/follow.py): owner 2026-12-19, "whenever user uploads, after completion of
upload message from gst portal, gst dashboard auto downloads IMS of that GSTIN and refreshes", and the pages' light
10-second check (api.pulse). The portal is never called: the answer reads and the download are mocked."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, cache, follow, ims, ims_guard
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"


def answers(*items):
	"""check_uploads answering each read with the next (processing, status) in turn."""
	queue = list(items)

	def check(gstin):
		processing, status = queue.pop(0) if len(queue) > 1 else queue[0]
		return {"processing": processing, "checked": [{"status": status}] if status else []}

	return patch.object(ims, "check_uploads", side_effect=check)


class Clock:
	def __init__(self):
		self.now = 0.0
		self.slept = []

	def sleep(self, seconds):
		self.slept.append(seconds)
		self.now += seconds

	def __call__(self):
		return self.now


class TestFollow(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.cache.delete_value(follow._key(COMPANY_GSTIN))

	def tearDown(self):
		frappe.cache.delete_value(follow._key(COMPANY_GSTIN))
		frappe.flags.ai_gst_follow_in_test = False
		super().tearDown()

	def run_follow(self, *items, download=None, once=False):
		clock = Clock()
		with answers(*items), patch.object(ims, "download", side_effect=download) as downloaded, \
				patch("frappe.db.commit"):  # fmt: skip
			follow.run(COMPANY_GSTIN, once=once, sleep=clock.sleep, clock=clock)
		return downloaded, clock

	def test_an_upload_the_portal_took_is_followed(self):
		frappe.flags.ai_gst_follow_in_test = True
		with patch("frappe.enqueue") as enqueue, patch(f"{IC_IMS}.save_ims_invoices", return_value=None), \
				patch.object(ims_guard, "_sending", return_value=["X"]):  # fmt: skip
			ims_guard.save_invoices(COMPANY_GSTIN)
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], "accounts_intelligence.gst.follow.run")
		self.assertEqual(enqueue.call_args.kwargs["gstin"], COMPANY_GSTIN)
		self.assertTrue(enqueue.call_args.kwargs["enqueue_after_commit"])  # it reads the request recorded now
		self.assertTrue(enqueue.call_args.kwargs["deduplicate"])  # one job per GSTIN at a time
		self.assertEqual(follow.state(COMPANY_GSTIN)["step"], follow.WAITING)

	def test_an_upload_the_portal_refused_is_not_followed(self):
		frappe.flags.ai_gst_follow_in_test = True
		with patch("frappe.enqueue") as enqueue, \
				patch(f"{IC_IMS}.save_ims_invoices", return_value={"error_type": "otp_requested"}):  # fmt: skip
			ims_guard.save_invoices(COMPANY_GSTIN)
		enqueue.assert_not_called()
		self.assertIsNone(follow.state(COMPANY_GSTIN))

	def test_read_every_ten_seconds_then_ims_downloaded(self):
		downloaded, clock = self.run_follow((True, None), (True, None), (False, "P"))
		self.assertEqual(clock.slept, [10, 10])
		downloaded.assert_called_once_with(COMPANY_GSTIN)
		self.assertEqual(follow.state(COMPANY_GSTIN)["step"], follow.DONE)

	def test_processed_with_errors_is_downloaded_and_says_so(self):
		downloaded, _ = self.run_follow((False, "PE"))
		downloaded.assert_called_once()
		self.assertIn("refused some documents", follow.state(COMPANY_GSTIN)["message"])

	def test_an_upload_already_answered_is_still_downloaded(self):
		"""The upload itself reads the answer for about ten seconds: the job may find nothing left to read."""
		downloaded, _ = self.run_follow((False, None))
		downloaded.assert_called_once()

	def test_still_processing_after_three_minutes_is_left_to_the_sweep(self):
		downloaded, clock = self.run_follow((True, None))
		self.assertEqual(sum(clock.slept), follow.FOR_SECONDS)
		downloaded.assert_not_called()
		self.assertEqual(follow.state(COMPANY_GSTIN)["step"], follow.SLOW)

	def test_the_sweep_reads_once(self):
		downloaded, clock = self.run_follow((True, None), once=True)
		self.assertEqual(clock.slept, [])
		downloaded.assert_not_called()

	def test_an_upload_the_portal_could_not_process_is_not_downloaded(self):
		downloaded, _ = self.run_follow((False, "ER"))
		downloaded.assert_not_called()
		self.assertEqual(follow.state(COMPANY_GSTIN)["step"], follow.ERROR)

	def test_a_failed_download_says_why(self):
		self.run_follow((False, "P"), download=frappe.ValidationError("No valid GST portal session"))
		state = follow.state(COMPANY_GSTIN)
		self.assertEqual(state["step"], follow.ERROR)
		self.assertIn("No valid GST portal session", state["message"])

	def test_the_sweep_follows_recent_uploads_not_answered_with_a_session(self):
		from accounts_intelligence.tests.test_gst_autopilot_safety import ims_log

		frappe.db.delete("GSTR Action", {"parenttype": "GST Return Log", "parent": f"IMS-ALL-{COMPANY_GSTIN}"})
		ims_log(("save", "T-SWEEP", "R-SWEEP"))
		with patch.object(follow, "soon") as soon, patch.object(follow.pull, "session_valid", return_value=True):
			follow.sweep()
		soon.assert_called_once_with(COMPANY_GSTIN, once=True)
		with patch.object(follow, "soon") as soon, patch.object(follow.pull, "session_valid", return_value=False):
			follow.sweep()
		soon.assert_not_called()
		frappe.db.set_value("GSTR Action", {"token": "T-SWEEP"}, "status", "Processed")
		with patch.object(follow, "soon") as soon, patch.object(follow.pull, "session_valid", return_value=True):
			follow.sweep()
		soon.assert_not_called()


class TestPulse(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def tearDown(self):
		frappe.cache.delete_value(follow._key(COMPANY_GSTIN))
		super().tearDown()

	def test_the_stamp_moves_with_a_change_and_says_where_an_upload_stands(self):
		first = api.pulse()
		self.assertEqual(api.pulse()["v"], first["v"])  # nothing changed: the page keeps what it shows
		follow._set(COMPANY_GSTIN, follow.DOWNLOADING, "Processed by the GST portal: downloading IMS…")
		second = api.pulse()
		self.assertNotEqual(second["v"], first["v"])
		self.assertEqual(second["follow"][COMPANY_GSTIN]["step"], follow.DOWNLOADING)
		cache.bump([COMPANY_GSTIN])
		self.assertNotEqual(api.pulse()["v"], second["v"])
