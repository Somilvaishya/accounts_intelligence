"""Tests for the stored GSTR-9 years worked out at an older SHAPE (by code since corrected), after a migrate (fresh review
2026-12-13): after_migrate only queues a job (long queue, after the migrate's commit, one at a time), never works a year
out inside the migrate; the job works out again the outdated years the daily job works out (years_due), never a year past
its GSTR-9 due date, which keeps what it was worked out from; until worked out again a year says so and raises no check
from figures of the old code."""

import json
from unittest.mock import patch

import frappe

from accounts_intelligence.gst.annual import DOCTYPE, year
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_annual import FY, AnnualCase, fixture

NAME = f"{COMPANY_GSTIN}-{FY}"


class TestAnnualShape(AnnualCase):
	def stored_tables(self):
		return json.loads(frappe.db.get_value(DOCTYPE, NAME, "tables"))

	def worked_out(self):
		self.gstr3b("102026", data=fixture("gstr3b", "delhi_oct_2026.json"))
		self.compute()

	def outdated(self, worked_out=False):
		"""A year worked out, then left as the code before the 6.1 fix left it: no shape, Table 9's ITC per credit head."""
		if not worked_out:
			self.worked_out()
		stored = self.stored_tables()
		stored.pop("shape", None)
		stored["gstr9"]["lines"]["9-itc"].update(igst=1816727, cgst=481774, sgst=906413)
		frappe.db.set_value(DOCTYPE, NAME, {"tables": json.dumps(stored), "complete": 1}, update_modified=False)

	def test_migrate_only_queues_the_job(self):
		"""Working every outdated year out inside bench migrate was one long transaction (a deadlock lost the savepoint and
		failed the migrate): after_migrate now only queues the job, deduplicated, on the long queue, after the commit."""
		self.outdated()
		with patch("frappe.enqueue") as enqueue, patch.object(year, "compute") as compute:
			year.after_migrate()
		compute.assert_not_called()
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], year.SHAPE_JOB)
		self.assertEqual(
			{k: enqueue.call_args.kwargs.get(k) for k in ("queue", "enqueue_after_commit", "deduplicate", "job_id")},
			{"queue": "long", "enqueue_after_commit": True, "deduplicate": True, "job_id": year.SHAPE_JOB_ID},
		)
		read = year.view(COMPANY_GSTIN, FY)
		self.assertFalse(read["complete"])
		self.assertTrue(any("being worked out again" in m for m in read["missing"]), read["missing"])

	def test_a_year_of_shape_3_is_outdated(self):
		"""Fresh review fix pass (2026-12-13): Table 7 split by rule (7A1 Rule 37A, 7A2 Rule 38, 7C / 7D Rules 42 / 43
		journal entries, 7I with them) and the wholly blocked bills in Table 6 / 7E: a year stored at shape 3 lacks them
		and is worked out again."""
		self.worked_out()
		stored = self.stored_tables()
		stored["shape"] = 3
		frappe.db.set_value(DOCTYPE, NAME, {"tables": json.dumps(stored), "complete": 1}, update_modified=False)
		with patch("frappe.enqueue") as enqueue:
			year.after_migrate()
		enqueue.assert_called_once()
		self.assertTrue(any("being worked out again" in m for m in year.view(COMPANY_GSTIN, FY)["missing"]))

	def test_migrate_queues_nothing_without_an_outdated_year_and_never_fails(self):
		self.worked_out()
		with patch("frappe.enqueue") as enqueue:
			year.after_migrate()
		enqueue.assert_not_called()
		self.outdated(worked_out=True)
		with patch("frappe.enqueue", side_effect=ConnectionError("redis")), patch("frappe.log_error") as logged:
			year.after_migrate()  # the migrate goes on
		logged.assert_called_once()

	def test_the_job_works_out_again_the_outdated_years_due(self):
		self.outdated()
		with patch("frappe.db.commit"), patch.object(year, "years_due", return_value=[2026]):
			year.recompute_outdated()
		self.assertEqual(self.stored_tables()["shape"], year.SHAPE)
		read = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(self.values(read, "9", "9-itc"), self.heads(None, 1816727, 906413, 906413))
		self.assertFalse(any(m in (year.OUTDATED, year.OUTDATED_KEPT) for m in read["missing"]))

	def test_a_year_past_its_due_date_is_not_worked_out_again_on_its_own(self):
		"""years_due leaves a year past its GSTR-9 due date alone (it keeps what it was worked out from: today's books
		are not what was filed): neither the job nor the daily run works it out again; it says so, and Recompute does."""
		self.outdated()
		with patch("frappe.db.commit"), patch.object(year, "years_due", return_value=[]):
			year.recompute_outdated()
			year.scheduled_compute()
			read = year.view(COMPANY_GSTIN, FY)
		self.assertNotIn("shape", self.stored_tables())
		self.assertIn(year.OUTDATED_KEPT, read["missing"])
		self.assertNotIn(year.OUTDATED, read["missing"])
		self.assertFalse(read["complete"])

	def test_a_year_the_job_cannot_work_out_is_logged_and_the_others_go_on(self):
		self.outdated()
		with (
			patch("frappe.db.commit"),
			patch("frappe.db.rollback") as rollback,
			patch("frappe.log_error") as logged,
			patch.object(year, "years_due", return_value=[2026]),
			patch.object(year, "compute", side_effect=Exception("broken")),
		):
			year.recompute_outdated()
		rollback.assert_called_once_with()
		logged.assert_called_once()

	def test_an_outdated_year_raises_no_check_from_the_old_figures(self):
		"""Its stored lines are the old code's (Table 9's ITC per credit head read the wrong way round): a check on them
		could be a false red. Until it is worked out again every check is not known, and says why."""
		found = {"code": "Y1", "document": "9", "gstin": COMPANY_GSTIN, "period": "032027", "message": "x"}
		self.worked_out()
		with patch.object(year, "judge", return_value=([found], [])):
			self.assertEqual(len(year.issues(COMPANY_GSTIN)), 1)  # a year of the current shape: its checks raised
		self.outdated(worked_out=True)
		with patch.object(year, "judge", return_value=([found], [])):
			self.assertEqual(year.issues(COMPANY_GSTIN), [])
		states = year.view(COMPANY_GSTIN, FY)["check_states"]
		self.assertTrue(states)
		self.assertEqual({s["state"] for s in states}, {"not known"})
		self.assertTrue(all("worked out before a correction" in s["why"] for s in states), states)
