"""Tests for the compliance calendar (gst/calendar.py): every GST duty of a GSTIN by cycle — monthly, quarterly,
half-yearly, yearly — each with its due date, state, open count, what to do and the page that does it, and the one
due soonest ("now"). The monthly / quarterly steps are the month close's (gst/close.py), dated and judged as Month
close judges them; Rule 37 / 37A rows are the Reversals page's; nothing is called done that is not known to be."""

import datetime
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, calendar, close
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, returns_checked

DAY = datetime.date(2026, 12, 16)  # Nov 2026's returns are due (GSTR-1 11 Dec, GSTR-3B 20 Dec)
BAND = "accounts_intelligence.gst.liability.interest.band"


def items(cycle=None, key=None, today=DAY):
	found = calendar.calendar(COMPANY_GSTIN, today=today)["items"]
	return [i for i in found if (cycle is None or i["cycle"] == cycle) and (key is None or i["key"] == key)]


def one(key, **kw):
	found = items(key=key, **kw)
	assert len(found) == 1, (key, found)
	return found[0]


def starting(key):
	return [i for i in items() if i["key"].startswith(key)]


class CalendarCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("Accounts Intelligence GSTIN Status")

	def quarterly(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "062026",
			 "filing_status": "Filed", "acknowledgement_number": "AA", "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip


class TestShape(CalendarCase):
	def test_every_item_says_what_when_and_where(self):
		found = items()
		self.assertTrue(found)
		for item in found:
			self.assertLessEqual(
				{"key", "cycle", "gstin", "title", "period", "due_date", "state", "count", "detail", "link", "help"},
				set(item),
			)
			self.assertIn(item["cycle"], calendar.CYCLES)
			self.assertIn(item["state"], calendar.STATES)
		keys = [(i["gstin"], i["key"]) for i in found]
		self.assertEqual(len(keys), len(set(keys)), "one item per GSTIN and key")
		# the notices cycle has an item only for an open case with a due date (test_gst_cases)
		self.assertEqual({i["cycle"] for i in found}, set(calendar.CYCLES) - {"notices"})

	def test_the_endpoint_is_a_cached_get_for_viewers(self):
		self.assertEqual(set(frappe.allowed_http_methods_for_whitelisted_func.get(api.compliance_calendar)) - {"QUERY"}, {"GET"})
		self.assertTrue(getattr(api.compliance_calendar, "fresh_path", None))
		result = api.compliance_calendar(COMPANY_GSTIN, refresh=1)
		self.assertLessEqual({"today", "now", "items"}, set(result))
		with self.assertRaises(frappe.ValidationError):
			api.compliance_calendar("27AAQCA8719H1ZC")

	def test_an_isd_files_gstr6_only(self):
		with patch.object(gst, "is_isd", return_value=True):
			found = items()
		self.assertEqual([i["key"] for i in found], ["gstr6"])
		self.assertEqual((found[0]["state"], found[0]["due_date"], found[0]["link"]["page"]), ("info", "2026-12-13", "isd"))


class TestMonthly(CalendarCase):
	def test_the_months_steps_are_the_month_closes(self):
		steps = [s for s in close.steps(COMPANY_GSTIN, "112026")["steps"] if s["key"] != "annual"]
		monthly = [i for i in items("monthly") if i["key"].startswith("close.")]
		self.assertEqual([i["key"] for i in monthly], [f"close.{s['key']}" for s in steps])
		self.assertTrue(all(i["period"] == "Nov 2026" for i in monthly))
		self.assertEqual(monthly[0]["link"], steps[0]["link"])

	def test_due_dates_gstr1_the_11th_gstr3b_the_20th(self):
		self.assertEqual(one("close.gstr1")["due_date"], "2026-12-11")
		self.assertEqual(one("close.filed")["due_date"], "2026-12-20")

	def test_a_step_is_overdue_only_when_the_return_is_known_not_filed(self):
		late = datetime.date(2026, 12, 22)
		self.assertEqual(one("close.filed")["state"], "due")
		filed = one("close.filed", today=late)  # past the date, status never checked since: not known
		self.assertEqual(filed["state"], "unknown")
		self.assertIn("not shown filed", filed["title"])
		returns_checked("2026-12-21 10:00:00")
		self.assertEqual(one("close.filed", today=late)["state"], "overdue")

	def test_not_yet_is_not_not_applicable(self):
		self.assertEqual(one("close.tieout")["state"], "not_yet")  # nothing filed to tie out yet

	def test_earlier_months_not_shown_filed(self):
		earlier = one("earlier")
		self.assertEqual((earlier["state"], earlier["count"]), ("unknown", 7))  # Apr – Oct 2026, status not checked
		self.assertIn("Apr 2026", earlier["detail"])
		returns_checked("2026-12-01 10:00:00")
		self.assertEqual(one("earlier")["state"], "overdue")

	def test_now_is_the_open_duty_due_soonest(self):
		result = calendar.calendar(COMPANY_GSTIN, today=DAY)
		now = result["now"]
		self.assertIn(now["state"], ("overdue", "due"))
		dated = [i for i in result["items"] if i["state"] in ("overdue", "due") and i["due_date"]]
		self.assertEqual(now["due_date"], min(i["due_date"] for i in dated))


class TestRule37(CalendarCase):
	def bill(self, period_due, state="due"):
		return frappe._dict(gstin=COMPANY_GSTIN, period_due=period_due, state=state, unpaid=100.0)

	def test_reversed_with_the_return_of_its_period_due_as_the_reversals_page_dates_it(self):
		with patch.object(calendar, "_rule37_rows", return_value=[self.bill("112026")]):
			due = one("rule37")
		self.assertEqual((due["cycle"], due["state"], due["count"], due["due_date"]), ("monthly", "due", 1, "2026-12-20"))
		self.assertIn("interest", due["detail"])
		with patch.object(calendar, "_rule37_rows", return_value=[self.bill("102026"), self.bill("112026")]):
			late = one("rule37")
		self.assertEqual((late["state"], late["due_date"], late["count"]), ("overdue", "2026-11-20", 2))  # red

	def test_bills_the_payment_ledger_cannot_judge_are_not_known_never_done(self):
		with patch.object(calendar, "_rule37_rows", return_value=[self.bill("112026", state=None)]):
			unknown = one("rule37")
		self.assertEqual(unknown["state"], "unknown")
		self.assertIn("payment ledger", unknown["detail"])
		with patch.object(calendar, "_rule37_rows", return_value=[]):
			self.assertEqual(one("rule37")["state"], "done")

	def test_the_reversals_badge_counts_what_the_page_lists(self):
		with patch.object(calendar, "_rule37_rows", return_value=[self.bill("112026"), self.bill("112026", "booked")]):
			self.assertEqual(one("rule37")["count"], 1)


class TestQuarterly(CalendarCase):
	def test_the_open_qrmp_window_by_rule_61a(self):
		with patch(BAND, return_value="Up to 1.5 Cr"):
			self.assertEqual(one("qrmp")["due_date"], "2027-01-31")  # Dec: for Jan – Mar, opened 1 Nov
			self.assertEqual(one("qrmp", today=datetime.date(2026, 10, 15))["due_date"], "2026-10-31")  # Oct – Dec

	def test_only_up_to_5_crore_and_unknown_said(self):
		with patch(BAND, return_value="Above 10 Cr"):
			self.assertFalse(items(key="qrmp"))
		with patch(BAND, return_value=None):
			self.assertIn("not set", one("qrmp")["detail"])

	def test_a_quarterly_filer_closes_the_quarter_and_pays_months_one_and_two(self):
		self.quarterly()
		quarter = [i for i in items("quarterly") if i["key"].startswith("close.")]
		self.assertTrue(quarter)
		self.assertTrue(all(i["period"] == "Jul – Sep 2026" for i in quarter), quarter[0]["period"])
		self.assertEqual(one("close.gstr1")["due_date"], "2026-10-13")
		monthly = {i["key"]: i for i in items("monthly")}
		self.assertEqual((monthly["pmt06"]["due_date"], monthly["pmt06"]["period"]), ("2026-12-25", "Nov 2026"))
		self.assertEqual(monthly["iff"]["due_date"], "2026-12-13")
		self.assertEqual(monthly["pmt06"]["state"], "info")
		self.assertFalse([i for i in items("monthly") if i["key"].startswith("close.")])
		self.assertFalse(items(key="qrmp"))


class TestHalfYearly(CalendarCase):
	def test_no_job_work_no_itc04(self):
		with patch("accounts_intelligence.gst.other.itc04.view", return_value={"challans": [], "itc04": []}):
			self.assertEqual(one("itc04")["state"], "na")

	def test_an_itc04_not_filed_after_its_due_date_is_overdue(self):
		rows = [{"gstin": COMPANY_GSTIN, "period": "H1 2026-27", "movements": 3, "filed": False,
				 "due_date": "2026-10-25", "basis": "half-yearly"}]  # fmt: skip
		with patch("accounts_intelligence.gst.other.itc04.view", return_value={"challans": [], "itc04": rows}):
			itc04 = one("itc04")
		self.assertEqual((itc04["cycle"], itc04["state"], itc04["due_date"]), ("half_yearly", "overdue", "2026-10-25"))

	def test_movements_are_read_once_for_every_gstin(self):
		from accounts_intelligence.gst.other import itc04

		with patch.object(itc04, "_movements", return_value=([], [])) as moved:
			calendar.calendar(None)  # today: the issues behind Month close read the same day's movements
		self.assertEqual(moved.call_count, 1)


class TestYearly(CalendarCase):
	def test_gstr9_is_never_done_ready_to_file_at_best(self):
		ready = {"fy": "2026-2027", "due": datetime.date(2027, 12, 31), "computed": True, "complete": True,
				 "missing": [], "open": [], "not_known": []}  # fmt: skip
		later = datetime.date(2027, 5, 2)
		with patch("accounts_intelligence.gst.annual.year.state", return_value=ready):
			item = starting("gstr9")
			gstr9 = [i for i in calendar.calendar(COMPANY_GSTIN, today=later)["items"] if i["key"] == "gstr9.2026"][0]
		self.assertEqual(item[0]["state"], "info")  # the year is not over
		self.assertEqual(gstr9["state"], "due")
		self.assertIn("Ready to file", gstr9["detail"])
		with patch("accounts_intelligence.gst.annual.year.state",
				   return_value={**ready, "not_known": [{"check": "X", "why": "y"}]}):  # fmt: skip
			gstr9 = [i for i in calendar.calendar(COMPANY_GSTIN, today=later)["items"] if i["key"] == "gstr9.2026"][0]
		self.assertNotIn("Ready to file", gstr9["detail"])

	def test_every_past_year_still_open_and_the_running_one(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042025")
		found = {i["key"]: i for i in starting("gstr9")}
		self.assertEqual(set(found), {"gstr9.2025", "gstr9.2026"})
		self.assertEqual((found["gstr9.2025"]["state"], found["gstr9.2025"]["due_date"]), ("due", "2026-12-31"))
		self.assertEqual(found["gstr9.2026"]["state"], "info")
		after = {i["key"]: i for i in calendar.calendar(COMPANY_GSTIN, today=datetime.date(2027, 1, 2))["items"]}
		self.assertEqual(after["gstr9.2025"]["state"], "unknown")  # filing of GSTR-9 is not recorded here
		self.assertIn("not shown filed", after["gstr9.2025"]["title"])

	def test_16_4_every_limit_its_own_item(self):
		issues = [
			{"code": "R15", "period": "102026", "severity": "red", "explained": False},  # FY 2025-26: 30 Nov 2026
			{"code": "R15", "period": "102026", "severity": "amber", "before_start": True, "explained": False},
			{"code": "R15", "period": "102027", "severity": "amber", "explained": False},
			{"code": "R15", "period": "102026", "severity": "red", "explained": True},
		]  # fmt: skip
		with patch.object(calendar, "_issues", return_value=issues):
			found = {i["key"]: i for i in starting("itc_16_4")}
		self.assertEqual(set(found), {"itc_16_4.2025", "itc_16_4.2026"})
		past, coming = found["itc_16_4.2025"], found["itc_16_4.2026"]
		self.assertEqual((past["state"], past["count"], past["due_date"]), ("overdue", 2, "2026-11-30"))
		self.assertEqual((coming["state"], coming["count"], coming["due_date"]), ("due", 1, "2027-11-30"))
		self.assertEqual(past["link"], {"page": "issues", "params": {"gstin": COMPANY_GSTIN, "code": "R15"}})
		self.assertIn("annual return", past["detail"])

	def test_16_4_with_no_bill_names_the_next_limit_and_a_quarterly_filers_return(self):
		self.quarterly()
		with patch.object(calendar, "_issues", return_value=[]):
			limit = starting("itc_16_4")[0]
		self.assertEqual((limit["state"], limit["due_date"]), ("done", "2027-11-30"))
		self.assertIn("Jul – Sep", limit["detail"])

	def test_rule_37a(self):
		bill = frappe._dict(gstin=COMPANY_GSTIN, year=2026, period_due="102027", state="due")
		with patch.object(calendar, "_rule37a", return_value=([bill], [])):
			item = one("rule37a")
		self.assertEqual((item["cycle"], item["state"], item["due_date"], item["count"]), ("yearly", "due", "2027-11-30", 1))
		with patch.object(calendar, "_rule37a", return_value=([], [bill])):
			self.assertEqual(one("rule37a")["state"], "unknown")
		with patch.object(calendar, "_rule37a", return_value=([], [])):
			self.assertEqual(one("rule37a")["state"], "not_yet")  # FY 2026-27 is judged from 1 Oct 2027

	def test_rules_42_43_the_coming_september_return(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042025")
		self.assertEqual(one("rule42")["due_date"], "2027-10-20")  # FY 2025-26's passed on 20 Oct 2026
		self.assertEqual(one("rule42", today=datetime.date(2026, 9, 1))["due_date"], "2026-10-20")
		self.assertIn("interest", one("rule42")["detail"])

	def test_lut(self):
		self.assertEqual(one("lut")["due_date"], "2027-03-31")


class TestExcel(CalendarCase):
	def test_a_real_xlsx_with_text_cells(self):
		import io
		import json

		from openpyxl import load_workbook

		self.assertEqual(set(frappe.allowed_http_methods_for_whitelisted_func.get(api.excel)) - {"QUERY"}, {"POST"})
		api.excel("compare purchases", json.dumps([["Period", "Bill", "Amount"], ["012026", "=1+1", 1180.5]]))
		self.assertEqual(frappe.response["type"], "binary")
		self.assertTrue(frappe.response["filename"].endswith(".xlsx"))
		sheet = load_workbook(io.BytesIO(frappe.response["filecontent"])).active
		self.assertEqual((sheet["A2"].value, sheet["A2"].data_type), ("012026", "s"))
		self.assertEqual((sheet["B2"].value, sheet["B2"].data_type), ("=1+1", "s"))  # never a formula
		self.assertEqual(sheet["C2"].value, 1180.5)
		with self.assertRaises(frappe.ValidationError):
			api.excel("x", json.dumps({"not": "rows"}))
