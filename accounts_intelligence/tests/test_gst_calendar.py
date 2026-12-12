"""Tests for the compliance calendar (gst/calendar.py): every GST duty of a GSTIN by cycle — monthly, quarterly,
half-yearly, yearly — each with its due date, state, open count, what to do and the page that does it, and the one
due soonest ("now"). The monthly / quarterly steps are the month close's (gst/close.py), not a second copy of them."""

import datetime
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, calendar, close
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

DAY = datetime.date(2026, 12, 16)  # Nov 2026's returns are due (GSTR-1 11 Dec, GSTR-3B 20 Dec)


def items(cycle=None, key=None, today=DAY):
	found = calendar.calendar(COMPANY_GSTIN, today=today)["items"]
	return [i for i in found if (cycle is None or i["cycle"] == cycle) and (key is None or i["key"] == key)]


def one(key, **kw):
	found = items(key=key, **kw)
	assert len(found) == 1, (key, found)
	return found[0]


class CalendarCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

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
			self.assertEqual(item["gstin"], COMPANY_GSTIN)
		self.assertEqual({i["cycle"] for i in found}, set(calendar.CYCLES))

	def test_the_endpoint_is_a_cached_get_for_viewers(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func.get(api.compliance_calendar), ["GET"])
		self.assertTrue(getattr(api.compliance_calendar, "fresh_path", None))
		result = api.compliance_calendar(COMPANY_GSTIN, refresh=1)
		self.assertLessEqual({"today", "now", "items"}, set(result))
		with self.assertRaises(frappe.ValidationError):
			api.compliance_calendar("27AAQCA8719H1ZC")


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

	def test_an_open_step_after_its_due_date_is_overdue(self):
		filed = one("close.filed", today=datetime.date(2026, 12, 22))
		self.assertEqual(filed["state"], "overdue")
		self.assertEqual(one("close.filed")["state"], "due")

	def test_earlier_months_not_filed_are_one_item(self):
		earlier = one("earlier")
		self.assertEqual(earlier["state"], "overdue")
		self.assertEqual(earlier["count"], 7)  # Apr – Oct 2026, none filed here
		self.assertIn("Apr 2026", earlier["detail"])

	def test_now_is_the_open_duty_due_soonest(self):
		result = calendar.calendar(COMPANY_GSTIN, today=DAY)
		now = result["now"]
		self.assertIn(now["state"], ("overdue", "due"))
		dated = [i for i in result["items"] if i["state"] in ("overdue", "due") and i["due_date"]]
		self.assertEqual(now["due_date"], min(i["due_date"] for i in dated))


class TestQuarterly(CalendarCase):
	def test_a_monthly_filer_is_told_when_it_may_switch(self):
		qrmp = one("qrmp")
		self.assertEqual((qrmp["cycle"], qrmp["state"]), ("quarterly", "info"))
		self.assertEqual(qrmp["due_date"], "2027-01-31")  # opting in for Jan – Mar 2027 closes on 31 Jan

	def test_a_quarterly_filer_closes_the_quarter_and_pays_months_one_and_two(self):
		self.quarterly()
		quarter = [i for i in items("quarterly") if i["key"].startswith("close.")]
		self.assertTrue(quarter)
		self.assertTrue(all(i["period"] == "Jul – Sep 2026" for i in quarter), quarter[0]["period"])
		self.assertEqual(one("close.gstr1")["due_date"], "2026-10-13")
		monthly = {i["key"]: i for i in items("monthly")}
		# the running quarter Oct – Dec: its last month 1 / 2 over is Nov 2026
		self.assertEqual((monthly["pmt06"]["due_date"], monthly["pmt06"]["period"]), ("2026-12-25", "Nov 2026"))
		self.assertEqual(monthly["iff"]["due_date"], "2026-12-13")
		self.assertEqual(monthly["pmt06"]["state"], "info")
		self.assertFalse([i for i in items("monthly") if i["key"].startswith("close.")])
		self.assertFalse(items(key="qrmp"))


class TestHalfYearlyAndYearly(CalendarCase):
	def test_no_job_work_no_itc04(self):
		with patch("accounts_intelligence.gst.other.itc04.view", return_value={"challans": [], "itc04": []}):
			itc04 = one("itc04")
		self.assertEqual(itc04["state"], "na")

	def test_an_itc04_not_filed_after_its_due_date_is_overdue(self):
		rows = [{"gstin": COMPANY_GSTIN, "period": "H1 2026-27", "movements": 3, "filed": False,
				 "due_date": "2026-10-25", "basis": "half-yearly"}]  # fmt: skip
		with patch("accounts_intelligence.gst.other.itc04.view", return_value={"challans": [], "itc04": rows}):
			itc04 = one("itc04")
		self.assertEqual((itc04["cycle"], itc04["state"], itc04["due_date"]), ("half_yearly", "overdue", "2026-10-25"))
		self.assertIn("H1 2026-27", itc04["period"])

	def test_rule_37_bills_nearing_180_days(self):
		bills = [frappe._dict(gstin=COMPANY_GSTIN, day_180=datetime.date(2026, 12, 30), unpaid=500.0, state=None),
				 frappe._dict(gstin=COMPANY_GSTIN, day_180=datetime.date(2026, 12, 1), unpaid=100.0, state="due")]  # fmt: skip
		with patch.object(calendar, "_rule37_rows", return_value=bills):
			watch = one("rule37")
		# reversed in the return worked now: due with Nov 2026's GSTR-3B, not on a bill's day 180
		self.assertEqual((watch["cycle"], watch["state"], watch["count"], watch["due_date"]),
						 ("half_yearly", "due", 2, "2026-12-20"))  # fmt: skip
		self.assertIn("1 due", watch["detail"])
		with patch.object(calendar, "_rule37_rows", return_value=bills[:1]):
			self.assertEqual(one("rule37")["due_date"], "2026-12-30")  # only one nearing: pay it by its day 180

	def test_16_4_names_the_limit_its_bills_have(self):
		issues = [
			{"code": "R15", "period": "102026", "severity": "red", "explained": False},  # FY 2025-26: 30 Nov 2026
			{"code": "R15", "period": "102026", "severity": "amber", "before_start": True, "explained": False},
			{"code": "R15", "period": "102027", "severity": "amber", "explained": False},
			{"code": "R15", "period": "102026", "severity": "red", "explained": True},
		]  # fmt: skip
		with patch.object(calendar, "_issues", return_value=issues):
			limit = one("itc_16_4")
		self.assertEqual((limit["due_date"], limit["state"], limit["count"], limit["period"]),
						 ("2026-11-30", "overdue", 2, "2025-26"))  # fmt: skip
		self.assertIn("1 past the limit", limit["detail"])
		self.assertIn("1 posted before the GST start period", limit["detail"])
		with patch.object(calendar, "_issues", return_value=issues[1:2]):
			self.assertIn(one("itc_16_4")["state"], ("overdue",))  # not known, and its limit has passed
		with patch.object(calendar, "_issues", return_value=issues[2:3]):
			near = one("itc_16_4")
		self.assertEqual((near["state"], near["due_date"]), ("due", "2027-11-30"))

	def test_the_years_duties(self):
		gstr9 = one("gstr9")
		self.assertEqual((gstr9["cycle"], gstr9["due_date"], gstr9["period"]), ("yearly", "2027-12-31", "2026-27"))
		self.assertEqual(gstr9["state"], "info")  # the year is not over: nothing to do yet
		self.assertEqual(one("gstr9", today=datetime.date(2027, 5, 2))["state"], "due")
		self.assertEqual(one("lut")["due_date"], "2027-03-31")
		self.assertEqual(one("rule42")["due_date"], "2027-10-20")  # the September 2027 GSTR-3B
		self.assertEqual(one("itc_16_4")["due_date"], "2027-11-30")  # FY 2026-27's credit: by 30 Nov 2027

	def test_a_year_before_the_start_period_is_not_asked(self):
		self.assertFalse([i for i in items("yearly") if "2025-26" in (i["period"] or "")])
