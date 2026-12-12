"""Tests for the GST pages' stale-while-revalidate layer (gst/fresh.py, round 4 contract "Freshness"): an answer is
served from the cache with when it was worked out and how many records changed since; refresh=1 works it out again at
most once per 15 s per key; a background job (one per key) works it out again when records changed; roles and the
own-GSTIN check come before any cache read; an answer that depends on the user is kept per user."""

import datetime
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, cache, fresh, group, register
from accounts_intelligence.gst import verdict as verdict_module
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_api import _user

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


class TestServe(FreshCase):
	def test_second_read_is_served_from_the_cache_with_meta(self):
		with patch.object(verdict_module, "verdict", return_value={"ok": True}) as worked_out:
			first = api.verdict()
			meta = self.meta()
			second = api.verdict()
		self.assertEqual(first, second)
		self.assertEqual(worked_out.call_count, 1)
		self.assertEqual(set(meta), {"key", "as_of", "new_since", "refreshing"})
		self.assertIn("verdict", meta["key"])
		self.assertIn(frappe.local.site, meta["key"])
		self.assertEqual((meta["new_since"], meta["refreshing"]), (0, False))
		datetime.datetime.fromisoformat(meta["as_of"])  # ISO, with the system time zone's offset
		self.assertIsNotNone(datetime.datetime.fromisoformat(meta["as_of"]).tzinfo)
		self.assertEqual(self.meta()["key"], meta["key"])

	def test_arguments_make_the_key_and_blank_is_the_default(self):
		_probe()
		_probe(gstin="", view="")
		self.assertEqual(WORKED_OUT, ["all"])  # "" is the default: the same key
		_probe(view="claimed")
		self.assertEqual(WORKED_OUT, ["all", "claimed"])
		self.assertIn("view=claimed", self.meta()["key"])

	def test_a_new_record_is_counted_and_nothing_is_worked_out_again_at_once(self):
		_probe(gstin=COMPANY_GSTIN)
		self.assertEqual(self.meta()["new_since"], 0)
		self.make_pi()  # a submitted bill of the GSTIN: its doc events bump the generation, so the count is read again
		_probe(gstin=COMPANY_GSTIN)
		self.assertGreaterEqual(self.meta()["new_since"], 1)
		self.assertEqual(len(WORKED_OUT), 1)  # served from the cache: stale, and says so
		self.assertEqual(self.jobs(), [])  # younger than 30 s: no background job yet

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
		self.assertIn("limit", fresh._count_sql(fresh._sources(False), (COMPANY_GSTIN,)).lower())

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
	def test_changed_records_and_an_entry_older_than_30_s_queue_one_job(self):
		_probe(gstin=COMPANY_GSTIN)
		key = self.meta()["key"]
		self.make_pi()
		self.age(key, 31)
		_probe(gstin=COMPANY_GSTIN)
		self.assertTrue(self.meta()["refreshing"])
		_probe(gstin=COMPANY_GSTIN)
		self.assertTrue(self.meta()["refreshing"])
		self.assertEqual(len(self.jobs()), 1)  # one job per key
		kwargs = self.jobs()[0].kwargs
		self.assertEqual((kwargs["key"], kwargs["queue"], kwargs["deduplicate"]), (key, "short", True))
		self.assertEqual(len(WORKED_OUT), 1)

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
		self.age(key, 31)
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

	def job_kwargs(self):
		return {k: v for k, v in self.jobs()[-1].kwargs.items() if k in ("path", "call", "key", "asked")}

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
		self.age(key, 31)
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
		self.assertIn(CLERK, self.meta()["key"])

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


LIVE = {
	# the bill drawer, a supplier document's candidates and a fix suggestion: one record or period, read just before
	# a write (link, apply_fix), cheap; the boot: the user's own rights; downloads
	"dashboard_boot", "bill_detail", "match_candidates", "fix_suggestion", "annual_csv", "breakup_csv",
}  # fmt: skip


class TestEveryGet(GSTTestCase):
	def test_every_get_endpoint_is_cached_or_said_to_be_live(self):
		for module in (api, group):
			for name in dir(module):
				fn = getattr(module, name)
				if not callable(fn) or fn not in frappe.whitelisted:
					continue
				if frappe.allowed_http_methods_for_whitelisted_func.get(fn) != ["GET"]:
					continue
				cached = getattr(fn, "fresh_path", None)
				with self.subTest(endpoint=name):
					self.assertTrue(cached or name in LIVE, f"{name} is a GET with no cache and not listed live")
					if cached:
						self.assertIn("refresh", frappe._get_cached_signature_params(fn)[0])
