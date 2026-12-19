"""Tests for the GST pages' stale-while-revalidate layer (gst/fresh.py, round 4 contract "Freshness"): an answer is
served from the cache with when it was worked out and how many records changed since; refresh=1 works it out again at
most once per 15 s per key; a background job (one per key, at most one per 120 s) works it out again when records
changed; a job lost or stuck holds a key at most 60 s against refresh=1; live=1 works an answer shown before a write out
in the request; roles and the own-GSTIN check come before any cache read; an answer that depends on the user is kept
per user; nothing in clear goes to the browser's socket."""

import datetime
import inspect
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, cache, fresh, group, register
from accounts_intelligence.gst import verdict as verdict_module
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_api import _user

OTHER_GSTIN = "24AAAAA0000A1Z5"
CLERK = "ai-gst-fresh-clerk@example.com"
OUTSIDER = "ai-gst-fresh-outsider@example.com"
WORKED_OUT = []


def _probe_check(gstin=None, **_):
	api.require(api.VIEW_ROLES)
	api._gstin_arg(gstin)


@fresh.cached(_probe_check, per_user=True)
def _probe_per_user(gstin: str | None = None) -> dict:
	"""An answer that depends on who asks (a user's own permissions): kept per user."""
	WORKED_OUT.append(frappe.session.user)
	return {"user": frappe.session.user}


@fresh.cached(_probe_check)
def _probe(gstin: str | None = None, view: str = "all") -> dict:
	WORKED_OUT.append(view)
	return {"view": view, "n": len(WORKED_OUT)}


@fresh.cached(_probe_check)
def _probe_period(gstin: str | None = None, period: str | None = None) -> dict:
	WORKED_OUT.append(period)
	return {"period": period}


@fresh.cached(_probe_check, live=True)
def _probe_live(gstin: str | None = None) -> dict:
	"""An answer shown right before a write (a confirmation's figures): live=1 works it out in the request."""
	WORKED_OUT.append("live")
	return {"issues": len(cache.issues(gstin or None))}


class FreshCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.flags.ai_gst_cache_in_test = True
		fresh.clear()
		cache.bump()
		WORKED_OUT.clear()
		self.enqueue = patch.object(frappe, "enqueue").start()
		self.publish = patch.object(frappe, "publish_realtime").start()

	def tearDown(self):
		patch.stopall()
		fresh.clear()
		frappe.flags.ai_gst_cache_in_test = False
		frappe.set_user("Administrator")
		super().tearDown()

	def meta(self):
		return frappe.response.get("gst_meta")

	def jobs(self):
		"""This layer's jobs (a submitted bill queues others of ERPNext's and India Compliance's)."""
		return [c for c in self.enqueue.call_args_list if c.args and c.args[0] == fresh.JOB]

	def events(self):
		"""This layer's realtime events (a saved document publishes its own)."""
		return [c for c in self.publish.call_args_list if c.args and c.args[0] == fresh.EVENT]

	def age(self, key, seconds):
		"""Make the stored answer seconds older (as_of and the time it was worked out)."""
		entry = fresh._read(key)
		entry["as_of"] = add_to_date(entry["as_of"], seconds=-seconds)
		entry["at"] = add_to_date(entry["at"], seconds=-seconds)
		fresh._write(key, entry)

	def job_kwargs(self, n=-1):
		return {k: v for k, v in self.jobs()[n].kwargs.items() if k in ("path", "call", "key", "asked", "follow_up")}

	def later(self, seconds):
		"""The layer's clock seconds ahead (what the sweep sees a minute or two from now)."""
		return patch.object(fresh, "now_datetime", return_value=add_to_date(now_datetime(), seconds=seconds))

	def count(self, fn, since, **call):
		"""What new_since counts for fn's key of call (uncached)."""
		spec = fresh._ENDPOINTS[fn.fresh_path]
		full = fresh._arguments(inspect.signature(spec.fn), (), call)
		return fresh._count(spec, full, fresh._own(spec), since)


class TestServe(FreshCase):
	def test_second_read_is_served_from_the_cache_with_meta(self):
		with patch.object(verdict_module, "verdict", return_value={"ok": True}) as worked_out:
			first = api.verdict()
			meta = self.meta()
			second = api.verdict()
		self.assertEqual(first, second)
		self.assertEqual(worked_out.call_count, 1)
		self.assertEqual(set(meta), {"key", "as_of", "new_since", "refreshing", "refreshing_since"})
		self.assertEqual((meta["new_since"], meta["refreshing"], meta["refreshing_since"]), (0, False, None))
		datetime.datetime.fromisoformat(meta["as_of"])  # ISO, with the system time zone's offset
		self.assertIsNotNone(datetime.datetime.fromisoformat(meta["as_of"]).tzinfo)
		self.assertEqual(self.meta()["key"], meta["key"])

	def test_arguments_make_the_key_and_blank_is_the_default(self):
		_probe()
		_probe(gstin="", view="")
		self.assertEqual(WORKED_OUT, ["all"])  # "" is the default: the same key
		key = self.meta()["key"]
		_probe(view="claimed")
		self.assertEqual(WORKED_OUT, ["all", "claimed"])
		self.assertNotEqual(self.meta()["key"], key)

	def test_a_new_record_is_counted_and_nothing_is_worked_out_again_at_once(self):
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.meta()["new_since"], 0)
		self.make_pi()  # a submitted bill of the GSTIN: its doc events bump the generation, so the count is read again
		_probe(gstin=COMPANY_GSTIN)
		self.assertGreaterEqual(self.meta()["new_since"], 1)
		self.assertEqual(len(WORKED_OUT), 1)  # served from the cache: stale, and says so
		self.assertEqual(self.jobs(), [])  # younger than 120 s: no background job yet

	def test_a_record_of_another_gstin_is_not_counted_for_this_one(self):
		_probe(gstin=COMPANY_GSTIN)
		frappe.get_doc(
			{"doctype": "Accounts Intelligence GST Period", "gstin": "24AAAAA0000A1Z5", "period": "041990"}
		).insert(ignore_permissions=True)
		cache.bump()
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.meta()["new_since"], 0)
		frappe.get_doc(
			{"doctype": "Accounts Intelligence GST Period", "gstin": COMPANY_GSTIN, "period": "051990"}
		).insert(ignore_permissions=True)
		cache.bump()
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.meta()["new_since"], 1)

	def test_the_count_is_kept_ten_seconds_and_a_write_reads_it_again(self):
		_probe()
		with patch.object(fresh, "_count", wraps=fresh._count) as counted:
			_probe()
			_probe()
			self.assertEqual(counted.call_count, 1)
			cache.bump()  # what a write does
			_probe()
			self.assertEqual(counted.call_count, 2)
		self.assertEqual(fresh.SINCE_TTL, 10)

	def test_the_count_is_bounded(self):
		sql, _params = fresh._count_sql(fresh._sources(False), fresh.Scope(False, (COMPANY_GSTIN,), False, COMPANY))
		self.assertIn("limit", sql.lower())

	def test_off_in_tests_unless_asked_and_still_says_when(self):
		frappe.flags.ai_gst_cache_in_test = False
		_probe()
		_probe()
		self.assertEqual(len(WORKED_OUT), 2)
		self.assertEqual((self.meta()["new_since"], self.meta()["refreshing"]), (0, False))

	def test_refresh_param_reaches_the_endpoint_through_frappe_call(self):
		with patch.object(verdict_module, "verdict", return_value={"ok": True}) as worked_out:
			frappe.call(api.verdict, cmd="accounts_intelligence.gst.api.verdict")
			self.age(self.meta()["key"], 20)
			frappe.call(api.verdict, refresh="1", cmd="accounts_intelligence.gst.api.verdict")
		self.assertEqual(worked_out.call_count, 2)


class TestRefresh(FreshCase):
	def test_refresh_works_out_now_at_most_once_per_15_seconds(self):
		_probe()
		key = self.meta()["key"]
		_probe(refresh=1)  # just worked out: served cached, a job queued
		self.assertEqual(len(WORKED_OUT), 1)
		self.assertTrue(self.meta()["refreshing"])
		self.assertEqual(len(self.jobs()), 1)
		job = self.jobs()[0]
		self.assertEqual(job.args[0], fresh.JOB)
		self.assertEqual(job.kwargs["queue"], "short")
		self.assertTrue(job.kwargs["deduplicate"])
		self.assertTrue(job.kwargs["job_id"])
		self.assertIn("enqueue_after_commit", job.kwargs)
		_probe(refresh=1)  # the job is on its way: nothing more queued
		self.assertEqual(len(self.jobs()), 1)
		fresh._release(key)
		self.age(key, 16)
		_probe(refresh=1)
		self.assertEqual(len(WORKED_OUT), 2)
		self.assertEqual((self.meta()["new_since"], self.meta()["refreshing"]), (0, False))
		self.assertEqual(self.meta()["key"], key)

	def test_a_refresh_tells_the_other_viewers(self):
		_probe()
		self.age(self.meta()["key"], 16)
		_probe(refresh=1)
		self.assertTrue(self.events())
		self.assertEqual({c.args[1]["key"] for c in self.events()}, {self.meta()["key"]})


class TestBackground(FreshCase):
	def test_changed_records_and_an_entry_older_than_120_s_queue_one_job(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		_probe(gstin=COMPANY_GSTIN)
		self.assertTrue(self.meta()["refreshing"])
		_probe(gstin=COMPANY_GSTIN)
		self.assertTrue(self.meta()["refreshing"])
		self.assertEqual(len(self.jobs()), 1)  # one job per key
		kwargs = self.jobs()[0].kwargs
		self.assertEqual((kwargs["key"], kwargs["queue"], kwargs["deduplicate"]), (key, "short", True))
		self.assertFalse(kwargs["follow_up"])
		self.assertEqual(len(WORKED_OUT), 1)
		self.assertIsNotNone(self.meta()["refreshing_since"])

	def test_nothing_changed_queues_nothing(self):
		_probe(gstin=COMPANY_GSTIN)
		self.age(self.meta()["key"], 3600)
		with patch.object(fresh, "_count", return_value=0):  # (bills of the class's earlier tests are an hour new)
			_probe(gstin=COMPANY_GSTIN)
		self.assertFalse(self.meta()["refreshing"])
		self.assertEqual(self.jobs(), [])

	def test_an_answer_of_an_earlier_day_is_worked_out_again(self):
		_probe()
		self.age(self.meta()["key"], 26 * 3600)
		_probe()
		self.assertTrue(self.meta()["refreshing"])
		self.assertEqual(len(self.jobs()), 1)

	def test_the_job_works_it_out_stores_and_tells_the_viewers_after_commit(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		_probe(gstin=COMPANY_GSTIN)
		fresh.recompute(**self.job_kwargs())
		self.assertEqual(len(WORKED_OUT), 2)
		self.assertTrue(self.events())
		for c in self.events():
			self.assertEqual(c.args[1]["key"], key)
			self.assertTrue(c.kwargs["after_commit"])
		users = {c.kwargs["user"] for c in self.events()}
		self.assertIn("Administrator", users)
		self.assertNotIn(None, users)
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual((self.meta()["new_since"], self.meta()["refreshing"]), (0, False))
		self.assertEqual(len(WORKED_OUT), 2)

	def test_the_job_keeps_no_write_of_what_it_works_out(self):
		def writes(gstin=None, view="all"):
			frappe.get_doc(
				{"doctype": "Accounts Intelligence GST Period", "gstin": COMPANY_GSTIN, "period": "061990"}
			).insert(ignore_permissions=True)
			return {}

		_probe()
		key = self.meta()["key"]
		self.age(key, 16)
		with patch.dict(fresh._ENDPOINTS):
			spec = fresh._ENDPOINTS[_probe.fresh_path]
			fresh._ENDPOINTS[_probe.fresh_path] = spec._replace(fn=writes)
			fresh.recompute(path=_probe.fresh_path, call={"gstin": None, "view": "all"}, key=key, asked=str(now_datetime()))
		self.assertGreater(fresh._read(key)["at"], add_to_date(now_datetime(), seconds=-5))  # it was worked out
		self.assertFalse(frappe.db.exists("Accounts Intelligence GST Period", {"period": "061990"}))

	def test_a_job_with_nothing_changed_and_a_fresh_answer_works_nothing_out(self):
		_probe()
		key = self.meta()["key"]
		fresh.recompute(path=_probe.fresh_path, call={"gstin": None, "view": "all"}, key=key, asked=str(now_datetime()))
		self.assertEqual(len(WORKED_OUT), 1)
		self.assertTrue(self.events())  # the page stops saying "Updating…"

	def test_a_failed_job_backs_off(self):
		def fails(gstin=None, view="all"):
			raise ValueError("boom")

		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		with patch.dict(fresh._ENDPOINTS), patch.object(frappe, "log_error"):
			fresh._ENDPOINTS[_probe.fresh_path] = fresh._ENDPOINTS[_probe.fresh_path]._replace(fn=fails)
			fresh.recompute(path=_probe.fresh_path, call={"gstin": COMPANY_GSTIN, "view": "all"}, key=key,
							asked=str(now_datetime()))  # fmt: skip
		self.enqueue.reset_mock()
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.jobs(), [])
		self.assertFalse(self.meta()["refreshing"])

	def test_a_job_refuses_a_path_that_is_not_a_cached_endpoint(self):
		with self.assertRaises(frappe.PermissionError):
			fresh.recompute(path="frappe.client.get_list", call={}, key="x", asked=str(now_datetime()))


class TestAfterAWrite(FreshCase):
	def claimed(self, **kwargs):
		return next(g for g in api.overview(**kwargs)["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]["claimed"]["count"]

	def test_a_claim_shows_once_the_page_asks_again(self):
		bill = self.make_pi()
		self.make_inward(
			bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		before = self.claimed()
		register.claim("Purchase Invoice", [bill.name], this_period())
		self.assertEqual(self.claimed(), before)  # a plain reload: the stored answer, which says it is stale
		self.assertGreaterEqual(self.meta()["new_since"], 1)
		self.assertEqual(self.claimed(refresh=1), before)  # worked out under 15 s ago: a job is queued
		self.assertTrue(self.meta()["refreshing"])
		job = self.jobs()[-1].kwargs
		fresh.recompute(**{k: job[k] for k in ("path", "call", "key", "asked")})
		self.assertEqual(self.claimed(), before + 1)
		self.assertEqual((self.meta()["new_since"], self.meta()["refreshing"]), (0, False))


class TestShortCache(FreshCase):
	def test_as_of_is_the_oldest_short_cache_value_used(self):
		frappe.get_doc(
			{"doctype": "Accounts Intelligence GST Period", "gstin": COMPANY_GSTIN, "period": "071990"}
		).insert(ignore_permissions=True)  # modified now: after the value below says it was worked out
		kept_at = now_datetime()
		with patch.object(cache, "now_datetime", return_value=add_to_date(kept_at, seconds=-50)):
			cache.issues()  # kept in the short cache "50 s ago"
		api.red_list()
		as_of = datetime.datetime.fromisoformat(self.meta()["as_of"]).replace(tzinfo=None)
		self.assertLess(as_of, add_to_date(kept_at, seconds=-40))
		self.assertGreaterEqual(self.meta()["new_since"], 1)  # changed after the value it was worked out from

	def test_a_job_does_not_read_short_cache_values_from_before_it_was_asked(self):
		with patch.object(cache, "now_datetime", return_value=add_to_date(now_datetime(), seconds=-50)):
			cache.issues()
		with patch("accounts_intelligence.gst.issues.items", return_value=[]) as worked_out:
			frappe.local.ai_gst_not_before = add_to_date(now_datetime(), seconds=-5)
			try:
				cache.issues()
			finally:
				frappe.local.ai_gst_not_before = None
		self.assertEqual(worked_out.call_count, 1)

	def test_a_post_request_never_reads_the_short_cache(self):
		self.assertTrue(cache.enabled())
		with patch.object(frappe.local, "request", frappe._dict(method="POST"), create=True):
			self.assertFalse(cache.enabled())
		with patch.object(frappe.local, "request", frappe._dict(method="GET"), create=True):
			self.assertTrue(cache.enabled())

	def test_settings_saved_start_new_keys(self):
		_probe()
		key = self.meta()["key"]
		cache.on_settings_change()
		_probe()
		self.assertNotEqual(self.meta()["key"], key)
		self.assertEqual(len(WORKED_OUT), 2)


class TestSecurity(FreshCase):
	def test_roles_are_checked_before_the_cache_is_read(self):
		_probe()
		frappe.set_user(_user(OUTSIDER, ["Website Manager"]))
		with patch.object(fresh, "_read", wraps=fresh._read) as read, self.assertRaises(frappe.PermissionError):
			_probe()
		read.assert_not_called()
		with patch.object(fresh, "_read", wraps=fresh._read) as read, self.assertRaises(frappe.PermissionError):
			api.overview()
		read.assert_not_called()

	def test_a_gstin_of_another_company_is_refused_before_the_cache_is_read(self):
		with patch.object(fresh, "_read", wraps=fresh._read) as read, self.assertRaises(frappe.ValidationError):
			api.close_steps("24AAAAA0000A1Z5", "042026")
		read.assert_not_called()

	def test_group_pages_check_their_roles_first(self):
		frappe.set_user(_user(OUTSIDER, ["Website Manager"]))
		with patch.object(fresh, "_read", wraps=fresh._read) as read, self.assertRaises(frappe.PermissionError):
			group.grid()
		read.assert_not_called()

	def test_an_answer_that_depends_on_the_user_is_kept_per_user(self):
		_probe_per_user()
		admin_key = self.meta()["key"]
		frappe.set_user(_user(CLERK, ["Accounts User"]))
		answer = _probe_per_user()
		self.assertEqual(answer["user"], CLERK)
		self.assertNotEqual(self.meta()["key"], admin_key)
		self.assertEqual(WORKED_OUT, ["Administrator", CLERK])
		self.assertNotIn(CLERK, self.meta()["key"])

	def test_a_per_user_answer_is_announced_only_to_its_user(self):
		frappe.set_user(_user(CLERK, ["Accounts User"]))
		_probe_per_user()
		key = self.meta()["key"]
		self.age(key, 16)
		_probe_per_user(refresh=1)
		self.assertEqual({c.kwargs["user"] for c in self.events()}, {CLERK})

	def test_a_shared_answer_is_not_kept_per_user(self):
		_probe()
		key = self.meta()["key"]
		frappe.set_user(_user(CLERK, ["Accounts User"]))
		_probe()
		self.assertEqual(self.meta()["key"], key)
		self.assertEqual(len(WORKED_OUT), 1)

	def test_the_viewers_are_users_with_a_view_role(self):
		_user(CLERK, ["Accounts User"])
		_user(OUTSIDER, ["Website Manager"])
		viewers = fresh._viewers(api.VIEW_ROLES)
		self.assertIn(CLERK, viewers)
		self.assertNotIn(OUTSIDER, viewers)
		self.assertIn("Administrator", viewers)


class TestStuck(FreshCase):
	"""A key is never "refreshing" for good: a lost job (no worker, a backed-up queue) holds it at most 60 s against
	refresh=1, and a GET never claims a job it did not queue."""

	def test_meta_says_since_when_a_job_holds_the_key(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		_probe(gstin=COMPANY_GSTIN)
		since = datetime.datetime.fromisoformat(self.meta()["refreshing_since"]).replace(tzinfo=None)
		self.assertLess(abs((since - now_datetime()).total_seconds()), 5)
		self.assertEqual(self.meta()["refreshing_since"], fresh._iso(fresh._mark(key)[0]))

	def test_a_job_already_queued_by_someone_else_is_not_claimed(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		with patch.object(fresh.background_jobs, "is_job_enqueued", return_value=True):  # lost: queued, never run
			_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.jobs(), [])
		self.assertEqual((self.meta()["refreshing"], self.meta()["refreshing_since"]), (False, None))
		self.assertIsNone(fresh._mark(key))

	def test_a_deduplicated_enqueue_in_a_get_is_not_claimed(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		self.enqueue.return_value = None  # frappe.enqueue(deduplicate=True) when the job id is queued or running
		with patch.object(frappe.local, "request", frappe._dict(method="GET"), create=True):
			_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(len(self.jobs()), 1)
		self.assertFalse(self.meta()["refreshing"])
		self.assertIsNone(fresh._mark(key))

	def test_refresh_works_out_a_key_held_longer_than_60_s(self):
		_probe()
		key = self.meta()["key"]
		self.age(key, 16)
		fresh._take(key, at=add_to_date(now_datetime(), seconds=-61))  # a job queued a minute ago and never run
		_probe(refresh=1)
		self.assertEqual(len(WORKED_OUT), 2)
		self.assertEqual((self.meta()["refreshing"], self.meta()["refreshing_since"]), (False, None))
		self.assertIsNone(fresh._mark(key))
		self.assertGreater(fresh._read(key)["at"], add_to_date(now_datetime(), seconds=-5))  # stored

	def test_refresh_while_a_job_holds_the_key_under_60_s_serves_the_answer(self):
		_probe()
		key = self.meta()["key"]
		self.age(key, 16)
		since = add_to_date(now_datetime(), seconds=-10)
		fresh._take(key, at=since)
		_probe(refresh=1)
		self.assertEqual(len(WORKED_OUT), 1)
		self.assertTrue(self.meta()["refreshing"])
		self.assertEqual(self.meta()["refreshing_since"], fresh._iso(since))
		self.assertEqual(self.jobs(), [])  # the job holding it is on its way

	def test_a_job_releases_only_its_own_mark(self):
		_probe()
		key = self.meta()["key"]
		self.age(key, 16)
		late = {}

		def slow(gstin=None, view="all"):
			late["mark"] = fresh._take(key)  # a refresh took the key over while the job worked
			return {}

		with patch.dict(fresh._ENDPOINTS):
			fresh._ENDPOINTS[_probe.fresh_path] = fresh._ENDPOINTS[_probe.fresh_path]._replace(fn=slow)
			fresh.recompute(path=_probe.fresh_path, call={"gstin": None, "view": "all"}, key=key, asked=str(now_datetime()))
		self.assertEqual(fresh._mark(key), late["mark"])
		fresh._release(key, late["mark"][1])
		self.assertIsNone(fresh._mark(key))


class TestDebounce(FreshCase):
	"""At most one background work-out per key per 120 s; a change it could not wait for is worked out once the 120 s
	are up (the sweep), and a job that ends with records changed during it is followed by one more."""

	def test_a_change_within_120_s_waits_and_is_due_when_they_are_up(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 31)
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.jobs(), [])
		self.assertFalse(self.meta()["refreshing"])
		due = fresh._due_at(key)
		self.assertAlmostEqual((due - fresh._read(key)["at"]).total_seconds(), fresh.MIN_INTERVAL, delta=1)
		self.assertEqual(fresh.MIN_INTERVAL, 120)

	def test_the_sweep_queues_a_due_key_once_its_time_has_come(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 31)
		_probe(gstin=COMPANY_GSTIN)
		fresh.sweep()  # not yet
		self.assertEqual(self.jobs(), [])
		with self.later(100):
			fresh.sweep()
		self.assertEqual(len(self.jobs()), 1)
		self.assertTrue(self.job_kwargs()["follow_up"])
		self.assertEqual(self.job_kwargs()["key"], key)
		self.assertIsNone(fresh._due_at(key))

	def test_a_job_is_followed_by_one_more_when_records_changed_during_it(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		_probe(gstin=COMPANY_GSTIN)
		fresh.recompute(**self.job_kwargs())
		self.assertAlmostEqual((fresh._due_at(key) - fresh._read(key)["at"]).total_seconds(), 120, delta=1)
		self.make_pi()  # posted while the job worked: its answer cannot hold it
		with self.later(130):
			fresh.sweep()
		self.assertEqual(len(self.jobs()), 2)
		follow = self.job_kwargs()
		self.assertTrue(follow["follow_up"])
		fresh.recompute(**follow)
		self.assertIsNone(fresh._due_at(key))  # one more, not a chain: the page's next ask brings the next

	def test_a_job_with_nothing_changed_after_it_queues_nothing_more(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 121)
		_probe(gstin=COMPANY_GSTIN)
		fresh.recompute(**self.job_kwargs())
		with self.later(130):
			fresh.sweep()
		self.assertEqual(len(self.jobs()), 1)
		self.assertIsNone(fresh._due_at(key))

	def test_due_keys_given_up_long_ago_are_dropped(self):
		spec = fresh._ENDPOINTS[_probe.fresh_path]
		call = {"gstin": None, "view": "all"}
		fresh._due(spec, call, "old", add_to_date(now_datetime(), seconds=-fresh.DUE_TTL - 60))  # no sweep ran
		fresh._due(spec, call, "new", now_datetime())
		self.assertIsNone(fresh._due_at("old"))
		self.assertIsNotNone(fresh._due_at("new"))

	def test_the_sweep_does_nothing_with_nothing_due(self):
		fresh.sweep()
		self.assertEqual(self.jobs(), [])


class TestLive(FreshCase):
	"""live=1: the figures a confirmation shows right before a write, worked out in the request and never stored."""

	def test_live_works_the_answer_out_now_and_stores_nothing(self):
		with patch("accounts_intelligence.gst.issues.items", return_value=[]):
			_probe_live()
			key = self.meta()["key"]
			stored = fresh._read(key)
			_probe_live(live=1)
			self.assertEqual(len(WORKED_OUT), 2)
			self.assertEqual(fresh._read(key)["at"], stored["at"])
			meta = self.meta()
			self.assertEqual((meta["key"], meta["new_since"], meta["refreshing"]), (key, 0, False))
			as_of = datetime.datetime.fromisoformat(meta["as_of"]).replace(tzinfo=None)
			self.assertGreater(as_of, add_to_date(now_datetime(), seconds=-5))
			_probe_live()
			self.assertEqual(len(WORKED_OUT), 2)  # a plain GET still gets the stored answer
		self.assertEqual(self.jobs(), [])

	def test_live_reads_no_short_cache_value_kept_before_it(self):
		with patch.object(cache, "now_datetime", return_value=add_to_date(now_datetime(), seconds=-50)):
			with patch("accounts_intelligence.gst.issues.items", return_value=[]):
				cache.issues()  # kept in the short cache "50 s ago"
		with patch("accounts_intelligence.gst.issues.items", return_value=[]) as worked_out:
			_probe_live(live=1)
		self.assertEqual(worked_out.call_count, 1)

	def test_live_is_refused_by_an_answer_not_shown_before_a_write(self):
		with self.assertRaises(frappe.ValidationError):
			_probe(live=1)

	def test_live_checks_roles_first(self):
		frappe.set_user(_user(OUTSIDER, ["Website Manager"]))
		with self.assertRaises(frappe.PermissionError):
			_probe_live(live=1)
		with patch.object(fresh, "_live", wraps=fresh._live) as live, self.assertRaises(frappe.PermissionError):
			api.table4(COMPANY_GSTIN, this_period(), live=1)
		live.assert_not_called()

	def test_table4_is_live_through_frappe_call(self):
		with patch("accounts_intelligence.gst.views.table4", return_value={"ready": {}}) as worked_out, \
			patch("accounts_intelligence.gst.breakup.mark_table4", side_effect=lambda t: t):  # fmt: skip
			args = {"gstin": COMPANY_GSTIN, "period": this_period(), "cmd": "accounts_intelligence.gst.api.table4"}
			frappe.call(api.table4, **args)
			frappe.call(api.table4, live="1", **args)
		self.assertEqual(worked_out.call_count, 2)


class TestScope(FreshCase):
	"""What new_since counts for a key: its GSTIN's records and the company's records that name no GSTIN; payments;
	the GST Log only where it names the GSTIN; a filed and locked period only its own changes."""

	def test_a_payment_entry_of_the_company_is_counted(self):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		bill = self.make_pi()
		since = now_datetime()
		payments = tuple(s for s in fresh.SOURCES if s[0] == "Payment Entry")
		self.assertTrue(payments)
		with patch.object(fresh, "SOURCES", payments):
			self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 0)
			entry = get_payment_entry("Purchase Invoice", bill.name)
			entry.reference_no, entry.reference_date = "FRESH", bill.posting_date
			entry.insert()
			entry.submit()
			self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 1)
			self.assertEqual(self.count(_probe, since), 1)

	def test_a_journal_entry_of_the_company_with_no_gstin_counts_for_every_gstin(self):
		since = now_datetime()
		entry = frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "posting_date": frappe.utils.today(), "accounts": [
				{"account": "Round Off - _TIRC", "debit_in_account_currency": 10, "cost_center": "Main - _TIRC"},
				{"account": "Cash - _TIRC", "credit_in_account_currency": 10, "cost_center": "Main - _TIRC"},
			]}
		).insert()  # fmt: skip
		entry.submit()
		frappe.db.set_value("Journal Entry", entry.name, "company_gstin", None, update_modified=False)
		journals = tuple(s for s in fresh.SOURCES if s[0] == "Journal Entry")
		with patch.object(fresh, "SOURCES", journals):
			self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 1)
			self.assertEqual(self.count(_probe, since, gstin=OTHER_GSTIN), 1)
			self.assertEqual(self.count(_probe, since), 1)
			other = frappe.db.get_value("Company", {"name": ["!=", COMPANY]}, "name")
			frappe.db.set_value("Journal Entry", entry.name, "company", other, update_modified=False)
			self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 0)  # another company's

	def test_india_compliances_gst_settings_start_new_keys(self):
		_probe()
		key = self.meta()["key"]
		handlers = frappe.get_hooks("doc_events").get("GST Settings", {}).get("on_update") or []
		self.assertTrue(handlers)
		for handler in handlers if isinstance(handlers, list) else [handlers]:
			frappe.get_attr(handler)(frappe.get_cached_doc("GST Settings"), "on_update")
		_probe()
		self.assertNotEqual(self.meta()["key"], key)

	def test_the_gst_log_counts_for_the_gstin_it_names(self):
		since = now_datetime()
		register.log("Pull", None, [], message=f"{OTHER_GSTIN}: Done: gstr2b")
		self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 0)
		register.log("Pull", None, [], message=f"{COMPANY_GSTIN}: Nothing to fetch.")
		self.assertEqual(self.count(_probe, since, gstin=COMPANY_GSTIN), 1)

	def test_a_company_answer_counts_every_log_row_but_refusals(self):
		since = now_datetime()
		register.log("Pull", None, [], message=f"{OTHER_GSTIN}: Done: gstr2b")
		self.assertEqual(self.count(_probe, since), 1)
		register.log("Claim", "Purchase Invoice", [], refused={"PINV-X": "not ready"})  # changes nothing
		register.log("Blocked", "Sales Invoice", [], refused={"SINV-X": "filed"}, result="Refused")
		self.assertEqual(self.count(_probe, since), 1)

	def locked(self, period, locked=1):
		return frappe.get_doc(
			{"doctype": "Accounts Intelligence GST Period", "gstin": COMPANY_GSTIN, "period": period, "status": "Tied",
			 "locked": locked}
		).insert(ignore_permissions=True)  # fmt: skip

	def test_a_filed_and_locked_period_counts_only_its_own_gstins_changes_in_it(self):
		period = self.locked("051991")
		since = now_datetime()
		self.locked("061991", locked=0)  # the GSTIN's record of another period
		register.log("Pull", None, [], message=f"{COMPANY_GSTIN}: Done: gstr2b")  # names no period
		self.make_pi()  # posted today
		self.assertEqual(self.count(_probe_period, since, gstin=COMPANY_GSTIN, period="051991"), 0)
		frappe.db.set_value(period.doctype, period.name, "explanation", "late change")
		self.assertEqual(self.count(_probe_period, since, gstin=COMPANY_GSTIN, period="051991"), 1)

	def test_a_quarterly_filers_locked_return_counts_the_quarters_months(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": "061992",
			 "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.locked("061992")
		self.assertEqual(fresh._locked_months(COMPANY_GSTIN, "041992"), ("041992", "051992", "061992"))
		self.assertEqual(fresh._locked_months(COMPANY_GSTIN, "071992"), ())  # its quarter is not locked

	def test_an_open_period_counts_every_change_of_its_gstin(self):
		self.locked("071991", locked=0)
		since = now_datetime()
		self.locked("081991", locked=0)
		self.assertEqual(self.count(_probe_period, since, gstin=COMPANY_GSTIN, period="071991"), 1)

	def test_a_locked_periods_key_is_not_worked_out_for_other_changes(self):
		period = self.locked("091991")
		frappe.db.set_value(period.doctype, period.name, "modified", add_to_date(now_datetime(), hours=-1),
							update_modified=False)  # fmt: skip  (older than the answer once it is aged below)
		_probe_period(gstin=COMPANY_GSTIN, period="091991")
		key = self.meta()["key"]
		self.make_pi()  # posted today, not in September 1991
		self.age(key, 121)
		_probe_period(gstin=COMPANY_GSTIN, period="091991")
		self.assertEqual((self.meta()["new_since"], self.meta()["refreshing"]), (0, False))
		self.assertEqual(self.jobs(), [])
		self.age(key, 16)
		_probe_period(gstin=COMPANY_GSTIN, period="091991", refresh=1)  # refresh=1 still works it out
		self.assertEqual(len(WORKED_OUT), 2)


class TestPrivacy(FreshCase):
	def test_the_key_and_the_event_name_nothing_in_clear(self):
		_probe(gstin=COMPANY_GSTIN, view="claimed")
		key = self.meta()["key"]
		for clear in (COMPANY_GSTIN, "claimed", frappe.local.site, "probe", "gstin"):
			self.assertNotIn(clear, key)
		self.age(key, 16)
		_probe(gstin=COMPANY_GSTIN, view="claimed", refresh=1)
		self.assertTrue(self.events())
		for c in self.events():
			self.assertLessEqual(set(c.args[1]), {"key", "as_of", "error"})
			self.assertEqual(c.args[1]["key"], key)
			self.assertNotIn(COMPANY_GSTIN, frappe.as_json(c.args[1]))

	def test_the_viewers_are_kept_at_most_a_minute(self):
		self.assertLessEqual(fresh.VIEWERS_TTL, 60)


LIVE = {
	# the bill drawer, a supplier document's candidates and a fix suggestion: one record or period, read just before
	# a write (link, apply_fix), cheap; the boot: the user's own rights; downloads
	"dashboard_boot", "bill_detail", "match_candidates", "fix_suggestion", "annual_csv", "breakup_csv",
	# whether Regenerate 2B may go: the portal session runs out by the minute
	"regenerate_2b_check",
	# round 6: the GSTIN diagnostics, read right after an address is fixed (no document change moves the cache)
	"gstin_setup",
	# the pages' 10-second check: one cache read (a stamp) and the uploads being followed, never a figure
	"pulse",
}  # fmt: skip
# Cached answers whose figures a confirmation shows right before a write (live=1 works them out in the request):
# Claim all ready (table4), the IMS upload's waiting count (ims_rows), a reversal's or a reclaim's amount (reversals,
# rule42) and the open periods it may be posted in (gstr3b_periods), the ledger opening a form starts from
# (credit_ledger).
LIVE_ON_ASK = {"table4", "ims_rows", "reversals", "rule42", "gstr3b_periods", "credit_ledger"}


class TestEveryGet(GSTTestCase):
	def test_every_get_endpoint_is_cached_or_said_to_be_live(self):
		for module in (api, group):
			for name in dir(module):
				fn = getattr(module, name)
				if not callable(fn) or fn not in frappe.whitelisted:
					continue
				if set(frappe.allowed_http_methods_for_whitelisted_func.get(fn) or ()) - {"QUERY"} != {"GET"}:
					continue
				cached = getattr(fn, "fresh_path", None)
				with self.subTest(endpoint=name):
					self.assertTrue(cached or name in LIVE, f"{name} is a GET with no cache and not listed live")
					if cached:
						params = frappe._get_cached_signature_params(fn)[0]
						self.assertIn("refresh", params)
						self.assertIn("live", params)
						self.assertEqual(fn.fresh_live, name in LIVE_ON_ASK, f"{name}: live=1 honoured or not")
