"""Tests for the short GST result cache (gst/cache.py): what overview, next actions, close steps, the issues list and
the group snapshot work out is kept per GSTIN for a minute, and every write that changes it is seen at once by what is
worked out next (round 4: the pages themselves are served by gst/fresh.py, tests/test_gst_fresh.py; these read the
work-outs under them)."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, cache, close, issues, ims, register, stamps, views
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

INWARD = "GST Inward Supply"


class TestCache(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.flags.ai_gst_cache_in_test = True
		cache.bump()  # nothing from an earlier test

	def tearDown(self):
		frappe.flags.ai_gst_cache_in_test = False
		cache.bump()
		super().tearDown()

	def ready(self):
		bill = self.make_pi()
		self.make_inward(
			bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		return bill

	def tiles(self):
		return next(g for g in views.overview()["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]

	def test_second_read_is_served_from_the_cache(self):
		self.ready()
		with patch.object(issues, "items", wraps=issues.items) as worked_out:
			views.overview()
			cache.issues()
			close.next_actions(COMPANY_GSTIN)
			views.overview()
		# one all-areas computation for overview, red list and next actions, in every one of them
		self.assertEqual(worked_out.call_count, 1)

	def counts(self):
		tiles = self.tiles()
		return tiles["claimed"]["count"], tiles["ready"]["count"]

	def test_claim_then_overview_shows_it_at_once(self):
		bill = self.ready()
		claimed, ready = self.counts()
		self.assertGreaterEqual(ready, 1)
		register.claim("Purchase Invoice", [bill.name], this_period())
		self.assertEqual(self.counts(), (claimed + 1, ready - 1))

	def test_unclaim_and_defer_are_seen_at_once(self):
		bill = self.ready()
		claimed = self.counts()[0]
		register.claim("Purchase Invoice", [bill.name], this_period())
		self.assertEqual(self.counts()[0], claimed + 1)
		register.unclaim("Purchase Invoice", [bill.name])
		self.assertEqual(self.counts()[0], claimed)
		row = lambda: next(r for r in views.claims("Unclaimed")["rows"] if r["name"] == bill.name)  # noqa: E731
		self.assertFalse(row()["defer_reason"])
		register.set_defer("Purchase Invoice", bill.name, "Supplier to amend")
		self.assertEqual(row()["defer_reason"], "Supplier to amend")

	def test_ims_action_is_seen_at_once(self):
		bill = self.make_pi()
		doc = self.make_inward(
			bill, ims_action="No Action", previous_ims_action="No Action", is_downloaded_from_ims=1,
			is_pending_action_allowed=1, sup_return_period=this_period(),
		)  # fmt: skip
		row = lambda: next(r for r in views.claims("Unclaimed")["rows"] if r["name"] == bill.name)  # noqa: E731
		self.assertEqual(row()["ims_action"], "No Action")
		ims.act(COMPANY_GSTIN, [doc.name], "Accepted")
		self.assertEqual(row()["ims_action"], "Accepted")

	def test_explain_and_reopen_are_seen_at_once(self):
		doc = self.make_inward(
			self.make_pi(), return_period_2b=this_period(), is_downloaded_from_2b=1, link_doctype=None, link_name=None
		)  # fmt: skip
		r6 = lambda: next(i for i in cache.issues() if i["code"] == "R6" and i["reference_name"] == doc.name)  # noqa: E731
		self.assertFalse(r6()["explained"])
		review = api.explain("R6", INWARD, doc.name, "Accepted risk", "freight under another GSTIN")
		self.assertTrue(r6()["explained"])
		api.reopen(review)
		self.assertFalse(r6()["explained"])

	def test_a_new_bill_is_seen_at_once(self):
		names = lambda: {r["name"] for r in views.claims("Unclaimed")["rows"]}  # noqa: E731
		names()
		bill = self.make_pi()  # submitted: Purchase Invoice's doc events
		self.assertIn(bill.name, names())

	def test_a_pull_stamp_is_seen_at_once(self):
		frappe.db.delete(stamps.STATUS, COMPANY_GSTIN)
		d4 = lambda: [i for i in cache.issues() if i["code"] == "D4" and i["gstin"] == COMPANY_GSTIN]  # noqa: E731
		self.assertTrue(d4())
		stamps.reset_request_cache()
		stamps.stamp(COMPANY_GSTIN, "last_ims_received")
		self.assertFalse(d4())

	def test_keys_name_the_site_the_gstin_and_its_generation(self):
		key = cache.key("issues", COMPANY_GSTIN, ())
		self.assertIn(frappe.local.site, key)
		self.assertIn(COMPANY_GSTIN, key)
		cache.bump([COMPANY_GSTIN])
		self.assertNotEqual(cache.key("issues", COMPANY_GSTIN, ()), key)

	def test_a_bump_of_one_gstin_keeps_the_others(self):
		other = "24AAAAA0000A1Z5"
		mine, theirs = cache.key("issues", COMPANY_GSTIN, ()), cache.key("issues", other, ())
		cache.bump([other])
		self.assertEqual(cache.key("issues", COMPANY_GSTIN, ()), mine)
		self.assertNotEqual(cache.key("issues", other, ()), theirs)
		self.assertNotEqual(cache.key("issues", None, ()), cache.key("issues", None, ()) + "x")

	def test_off_in_tests_unless_asked(self):
		frappe.flags.ai_gst_cache_in_test = False
		calls = []
		cache.get("probe", COMPANY_GSTIN, (), lambda: calls.append(1) or 1)
		cache.get("probe", COMPANY_GSTIN, (), lambda: calls.append(1) or 1)
		self.assertEqual(len(calls), 2)


def _issue(code, area, severity="red", period=None, **extra):
	return {
		"code": code, "area": area, "severity": severity, "gstin": COMPANY_GSTIN, "period": period or this_period(),
		"message": f"{code} test", "action": "test", "reference_doctype": None, "reference_name": None, **extra,
	}  # fmt: skip


class TestOverviewCounts(GSTTestCase):
	"""Round 2 review, items 2 and 3: overview counts every area's issues as the Issues page lists them, and a GSTIN of
	another PAN (D8) is not counted as missing data."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_red_amber_and_explained_count_every_area_but_missing_data(self):
		before = api.overview()["overall"]["red"]
		extra = lambda gstin=None: [_issue("E1", "sales"), _issue("V4", "reversal", "amber"), _issue("D1", "data")]  # noqa: E731
		with patch.object(issues, "SOURCES", [*issues.SOURCES, extra]):
			after = api.overview()
		red = after["overall"]["red"]
		self.assertEqual((red["current"], red["amber"]), (before["current"] + 1, before["amber"] + 1))
		mine = next(g for g in after["gstins"] if g["gstin"] == COMPANY_GSTIN)["red"]
		was = next(g for g in api.overview()["gstins"] if g["gstin"] == COMPANY_GSTIN)["red"]
		self.assertEqual((mine["current"], mine["amber"]), (was["current"] + 1, was["amber"] + 1))

	def test_a_gstin_of_another_pan_is_not_counted_as_missing(self):
		foreign = [{"gstin": "29AAAAA0000A1Z5", "pan": "AAAAA0000A", "addresses": ["Elsewhere"]}]
		with patch.object(gst, "foreign_gstins", return_value=foreign):
			result = api.overview()
		self.assertEqual(result["setup"], [{"addresses": ["Elsewhere"]}])  # never the other PAN's GSTIN
		self.assertNotIn("D8", {i["code"] for i in result["missing"]})
		self.assertEqual(result["overall"]["missing"], sum(g["missing"] for g in result["gstins"]))
