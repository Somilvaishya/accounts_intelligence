"""Tests for the issues registry: every area's items (ITC red list, missing data, and later areas) in one list,
each carrying its area and the common issue keys, with a summary per code that works for any code."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, issues
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

COMMON = {
	"code", "area", "severity", "section", "gstin", "period", "reference_doctype", "reference_name", "bill",
	"bill_doctype", "document", "amounts", "message", "action", "explained", "review",
}  # fmt: skip


def fake_source(gstin=None):
	return [
		{
			"code": "Z1",
			"area": "sales",
			"severity": "red",
			"gstin": COMPANY_GSTIN,
			"period": this_period(),
			"message": "Fake sales issue.",
			"action": "Do nothing.",
			"amounts": {"igst": 5, "cgst": 0, "sgst": 0, "cess": 0},
		}
	]


class TestIssues(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_registered_source_reaches_red_list_with_its_area(self):
		with patch.object(issues, "SOURCES", [*issues.SOURCES, fake_source]):
			result = api.red_list()
		item = next(i for i in result["items"] if i["code"] == "Z1")
		self.assertEqual(item["area"], "sales")
		self.assertEqual(set(item) & COMMON, COMMON)  # missing keys filled in
		self.assertEqual(item["section"], "current")
		self.assertFalse(item["explained"])
		self.assertEqual(result["summary"]["Z1"]["current"]["igst"], 5)
		self.assertEqual(result["summary"]["Z1"]["current"]["gross"]["igst"], 5)

	def test_every_item_has_an_area_and_the_common_keys(self):
		found = issues.items()
		self.assertTrue(found)  # missing data at least (no 2B downloaded on the test site)
		for item in found:
			self.assertIn(item["area"], ("itc", "data", "sales"))
			self.assertEqual(set(item) & COMMON, COMMON)
		self.assertIn("data", {i["area"] for i in found})

	def test_summary_counts_items_without_amounts(self):
		summary = issues.summary(
			[{"code": "D1", "area": "data", "severity": "red", "gstin": COMPANY_GSTIN, "period": "042026",
			  "message": "m", "action": "a"}]
		)  # fmt: skip
		self.assertEqual(summary["D1"]["current"]["count"], 1)
		self.assertEqual(summary["D1"]["current"]["red"], 1)
		self.assertEqual(summary["D1"]["current"]["cgst"], 0)

	def test_sources_are_red_and_missing_first(self):
		from accounts_intelligence.gst import missing, red

		self.assertEqual(issues.SOURCES[:2], [red.items, missing.items])

	def test_off_returns_nothing(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.assertEqual(issues.items(), [])
