"""Tests for a return's filing status known or not (round 3, B1): a GSTR-1 or GSTR-3B not shown Filed is Overdue / Not
filed after its due date only when its status was checked on or after that date (India Compliance's log of the return
modified then, or the GSTIN's last returns check); otherwise "Status not known", on every screen that shows it."""

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import close, filing, gst_sync, missing, periods
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

STATUS = "Accounts Intelligence GSTIN Status"


class TestFilingStatus(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(STATUS, {"name": COMPANY_GSTIN})
		frappe.db.delete(gstr1.DOCTYPE)

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def checked(self, when):
		frappe.get_doc({"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_returns_check": when}).insert(
			ignore_permissions=True
		)

	def log(self, return_type, period, modified, status="Not Filed"):
		doc = frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "company": COMPANY, "return_type": return_type,
			 "return_period": period, "filing_status": status, "filing_preference": "Monthly"}
		).insert(ignore_permissions=True)  # fmt: skip
		frappe.db.sql("update `tabGST Return Log` set modified=%s where name=%s", (modified, doc.name))
		return doc

	def test_known_when_filed_before_the_due_date_or_checked_since(self):
		due, after = getdate("2026-11-20"), getdate("2026-12-12")
		known = lambda filed=False, day=after: filing.is_known(COMPANY_GSTIN, "GSTR-3B", "102026", due, filed, day)  # noqa: E731
		self.assertTrue(known(filed=True))
		self.assertTrue(known(day=getdate("2026-11-20")))  # the due date itself: not passed
		self.assertFalse(known())
		self.assertEqual(filing.since_text(COMPANY_GSTIN, "GSTR-3B", "102026"), "never")
		self.assertEqual(
			filing.not_checked(COMPANY_GSTIN, "GSTR-3B", "102026", due),
			"Filing status never checked: fetch it on Portal data.",
		)
		self.log("GSTR3B", "102026", "2026-11-05 14:02:22")  # India Compliance heard of it before the due date
		self.assertFalse(known())
		self.assertEqual(filing.since_text(COMPANY_GSTIN, "GSTR-3B", "102026"), "5 Nov 2026")
		self.assertEqual(
			filing.not_checked(COMPANY_GSTIN, "GSTR-3B", "102026", due),
			"Filing status not checked since 5 Nov 2026, before its due date 20 Nov 2026: fetch it on Portal data.",
		)
		self.checked("2026-11-20 09:00:00")  # the returns check on the due date
		self.assertTrue(known())
		self.assertEqual(filing.since_text(COMPANY_GSTIN, "GSTR-3B", "102026"), "20 Nov 2026")

	def test_a_log_modified_since_the_due_date_counts_as_checked(self):
		self.log("GSTR1", "102026", "2026-11-11 10:00:00")
		self.assertTrue(filing.checked_since(COMPANY_GSTIN, "GSTR-1", "102026", getdate("2026-11-11")))
		self.assertFalse(filing.checked_since(COMPANY_GSTIN, "GSTR-3B", "102026", getdate("2026-11-20")))

	def test_gstr1_overdue_only_when_checked(self):
		self.assertIn(gstr1.UNKNOWN, gstr1.UNFILED)
		october = gstr1.row_of(COMPANY_GSTIN, "102026")
		self.assertEqual(october["status"], "Status not known")
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, "102026")["status"], "Status not known")
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD_DEC)["status"], "Not due")
		self.assertNotIn("102026", [i["period"] for i in gstr1.issues(COMPANY_GSTIN) if i["code"] == "S4"])
		d2 = [i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D2" and i["period"] == "102026"]
		self.assertEqual(sorted(i["return_type"] for i in d2), ["GSTR-1", "GSTR-3B"])
		self.assertEqual(
			gstr1.stored_statuses({(COMPANY_GSTIN, "102026")}), {(COMPANY_GSTIN, "102026"): "Status not known"}
		)
		self.checked("2026-12-01 02:00:00")
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, "102026")["status"], "Overdue")
		self.assertIn("102026", [i["period"] for i in gstr1.issues(COMPANY_GSTIN) if i["code"] == "S4"])
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D2" and i["period"] == "102026"], [])

	def test_gstr3b_not_filed_only_when_checked(self):
		october = gstr3b.row_of(COMPANY_GSTIN, "102026")
		self.assertEqual((october["status"], october["days_late"]), ("Status not known", None))
		november = gstr3b.row_of(COMPANY_GSTIN, "112026")  # due 20 Dec: not passed
		self.assertEqual((november["status"], november["days_late"]), ("Not filed", 0))
		self.assertEqual(
			gstr3b.stored_statuses({(COMPANY_GSTIN, "102026")}), {(COMPANY_GSTIN, "102026"): "Status not known"}
		)
		self.checked("2026-12-01 02:00:00")
		october = gstr3b.row_of(COMPANY_GSTIN, "102026")
		self.assertEqual(october["status"], "Not filed")
		self.assertEqual(october["days_late"], (getdate() - getdate("2026-11-20")).days)
		self.assertEqual(gstr3b.stored_statuses({(COMPANY_GSTIN, "102026")}), {(COMPANY_GSTIN, "102026"): "Not filed"})

	def test_close_steps_3_and_7_say_the_status_is_not_known(self):
		steps = {s["key"]: s for s in close.steps(COMPANY_GSTIN, "102026")["steps"]}
		for key in ("gstr1", "filed"):
			self.assertEqual(steps[key]["state"], "missing", key)
			self.assertEqual(steps[key]["detail"], "Filing status never checked: fetch it on Portal data.")
			self.assertEqual(steps[key]["link"]["page"], "portal")
			self.assertNotIn("late", steps[key]["detail"])
		self.checked("2026-12-01 02:00:00")
		steps = {s["key"]: s for s in close.steps(COMPANY_GSTIN, "102026")["steps"]}
		for key in ("gstr1", "filed"):
			self.assertEqual(steps[key]["state"], "todo", key)
			self.assertIn("Overdue", steps[key]["detail"])

	def test_d2_names_the_last_check(self):
		self.log("GSTR3B", "102026", "2026-11-05 14:02:22")
		d2 = next(
			i for i in missing.items(COMPANY_GSTIN)
			if i["code"] == "D2" and i["period"] == "102026" and i["return_type"] == "GSTR-3B"
		)  # fmt: skip
		self.assertIn("filing status not checked since 5 Nov 2026, before its due date 20 Nov 2026", d2["message"])
		self.assertNotIn("India Compliance", d2["action"])
		self.assertIn("Portal data", d2["action"])

	def test_group_sync_and_annual_know_the_status(self):
		self.assertIn("Status not known", gst_sync.GSTR1_STATUSES)
		self.assertIn("Status not known", gst_sync.GSTR3B_STATUSES)
		from accounts_intelligence.gst.annual import gstr9

		with periods.cached():
			lines = gstr9.gstr3b_side(COMPANY_GSTIN, 2026, getdate())["missing"]
		self.assertIn("GSTR-3B Oct 2026: filing status not known (not checked since its due date).", lines)
		self.assertIn("GSTR-3B Nov 2026: not filed.", lines)  # not due yet: not filed is all that is known
		found = gstr9.filed_gstr1(COMPANY_GSTIN, ["102026"])
		self.assertEqual(
			gstr9.gstr1_gaps(found, getdate())[1], ["GSTR-1 Oct 2026: filing status not known (not checked since its due date)."]
		)
		self.checked("2026-12-01 02:00:00")
		with periods.cached():
			lines = gstr9.gstr3b_side(COMPANY_GSTIN, 2026, getdate())["missing"]
		self.assertIn("GSTR-3B Oct 2026: not filed.", lines)

	def test_portal_month_reads_unknown_or_not_filed(self):
		from accounts_intelligence.gst import views

		def october():
			months = views.portal(COMPANY_GSTIN)[0]["months"]
			return next(m for m in months if m["period"] == "102026")["gstr3b"]

		self.assertEqual(october(), "unknown")
		self.checked("2026-12-01 02:00:00")
		self.assertEqual(october(), "not filed")  # Ruling: a value added to the Portal month's gstr3b


PERIOD_DEC = "122026"


class TestTexts(GSTTestCase):
	"""Round 3, B10: an action points to the app's own page (Portal data, IMS & matching, Settings), never to India
	Compliance's tools as the place to act; amounts in messages are in the Indian format."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_missing_data_actions_name_the_apps_pages(self):
		found = missing.items(COMPANY_GSTIN)
		self.assertTrue(found)
		for item in found:
			for banned in ("returns check", "Purchase Reconciliation", "IMS tool", "India Compliance's GSTR-1"):
				self.assertNotIn(banned, item["action"], item)
		actions = {i["code"]: i["action"] for i in found}
		self.assertIn("Portal data", actions["D1"])
		self.assertIn("IMS & matching", actions["D4"])

	def test_unmatched_bill_is_matched_on_ims_and_matching(self):
		from accounts_intelligence.gst import chain

		bill = frappe._dict(name="PINV-T")
		self.assertIn("IMS & matching", chain.steps("Purchase Invoice", bill, None, "102026")[0]["why"])

	def test_amounts_in_messages_are_in_the_indian_format(self):
		from accounts_intelligence.gst.liability import rcm

		self.assertEqual(
			rcm._text({"igst": 123456.5, "cgst": 0, "sgst": 0, "cess": 0}),
			"IGST ₹1,23,456.50, CGST ₹0.00, SGST ₹0.00, Cess ₹0.00",
		)
