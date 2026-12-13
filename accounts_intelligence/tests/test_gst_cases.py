"""Tests for the register of GST notices, orders and applications (Accounts Intelligence GST Case, gst/cases.py): one
record per case with its form, reference, GSTIN, periods, dates, status, outcome, demand and what was paid against it
(per head: tax, interest, penalty, late fee), whether the tax paid is claimable as ITC or an expense, and its
attachments; the list with its totals (api.cases), saving one (api.case_save), and a case due within 7 days or overdue
on the compliance calendar, in Needs you and in the verdict (closed never)."""

import os
from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import api, calendar, cases, home, verdict
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

OTHER_GSTIN = "29AAQCA8719H1Z2"  # another registration of the company (Karnataka)
FOREIGN_GSTIN = "27AABCR6898M1ZN"  # not the company's PAN
NA_ITEM = {"key": "itc04", "cycle": "yearly", "gstin": COMPANY_GSTIN, "state": "na", "due_date": None}


def case(**kwargs):
	values = {"doctype": cases.DOCTYPE, "kind": "Notice", "form": "DRC-01", "reference_no": "ZD0712260001",
			  "gstin": COMPANY_GSTIN, "issued_on": add_days(getdate(), -20), "status": "Pending",
			  "subject": "Short payment of tax", **kwargs}  # fmt: skip
	return frappe.get_doc(values).insert(ignore_permissions=True)


def user_with(roles, email):
	frappe.set_user("Administrator")
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "Case", "send_welcome_email": 0}).insert(
			ignore_permissions=True
		)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	user.add_roles(*roles)
	return email


class CaseTest(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(cases.DOCTYPE)
		frappe.db.delete(cases.PAYMENT)
		self.today = getdate()

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()


class TestRecord(CaseTest):
	def test_a_case_is_of_an_own_gstin(self):
		with self.assertRaises(frappe.ValidationError):
			case(gstin=FOREIGN_GSTIN)
		self.assertEqual(case(gstin=OTHER_GSTIN).gstin, OTHER_GSTIN)

	def test_demand_and_paid_are_totalled_per_head(self):
		doc = case(demand_tax=100000, demand_interest=18000, demand_penalty=10000, demand_late_fee=0,
				   tax_treatment="Expense",
				   payments=[{"head": "Tax", "amount": 60000, "paid_on": self.today, "paid_from": "Cash ledger",
							  "reference": "DRC03-1"},
							 {"head": "Tax", "amount": 40000, "paid_on": self.today, "paid_from": "Credit ledger"},
							 {"head": "Interest", "amount": 18000, "paid_on": self.today, "paid_from": "Cash ledger"}])  # fmt: skip
		self.assertEqual(doc.demand_total, 128000)
		self.assertEqual((doc.paid_tax, doc.paid_interest, doc.paid_penalty, doc.paid_late_fee), (100000, 18000, 0, 0))
		self.assertEqual(doc.paid_total, 118000)

	def test_tax_paid_needs_its_treatment(self):
		payment = [{"head": "Tax", "amount": 500, "paid_on": self.today, "paid_from": "Cash ledger"}]
		with self.assertRaises(frappe.ValidationError):
			case(payments=payment)
		self.assertEqual(case(payments=payment, tax_treatment="Claimable as ITC").tax_treatment, "Claimable as ITC")
		case(reference_no="X2", payments=[{"head": "Penalty", "amount": 500, "paid_on": self.today,
										   "paid_from": "Cash ledger"}])  # fmt: skip

	def test_amounts_and_periods_are_checked(self):
		with self.assertRaises(frappe.ValidationError):
			case(demand_tax=-1)
		with self.assertRaises(frappe.ValidationError):
			case(period_from="132026")
		with self.assertRaises(frappe.ValidationError):
			case(period_from="102026", period_to="042026")
		doc = case(period_from="042025")
		self.assertEqual((doc.period_from, doc.period_to), ("042025", "042025"))

	def test_closing_a_case_dates_it(self):
		doc = case(status="Closed", outcome="In favour")
		self.assertEqual(getdate(doc.closed_on), self.today)

	def test_viewers_read_and_claim_roles_write(self):
		doc = case()
		frappe.set_user(user_with(["Accounts User"], "ai-case-viewer@example.com"))
		self.assertTrue(frappe.has_permission(cases.DOCTYPE, "read", doc.name))
		self.assertFalse(frappe.has_permission(cases.DOCTYPE, "write", doc.name))
		self.assertFalse(frappe.has_permission(cases.DOCTYPE, "create"))
		frappe.set_user(user_with(["Accounts Manager"], "ai-case-writer@example.com"))
		self.assertTrue(frappe.has_permission(cases.DOCTYPE, "write", doc.name))
		self.assertTrue(frappe.has_permission(cases.DOCTYPE, "create"))


class TestList(CaseTest):
	def setUp(self):
		super().setUp()
		self.overdue = case(reference_no="A1", due_date=add_days(self.today, -2), demand_tax=1000)
		self.soon = case(reference_no="A2", due_date=add_days(self.today, -30), next_date=add_days(self.today, 3),
						 demand_penalty=500, status="Hearing")  # a hearing is due by its next date  # fmt: skip
		self.later = case(reference_no="A3", due_date=add_days(self.today, 30), kind="Application", form="RFD-01",
						  amount_applied=25000)  # fmt: skip
		self.closed = case(reference_no="A4", due_date=add_days(self.today, -40), status="Closed", outcome="Against",
						   demand_tax=200, tax_treatment="Expense",
						   payments=[{"head": "Tax", "amount": 200, "paid_on": self.today, "paid_from": "Cash ledger",
									  "reference": "DRC03-9"}])  # fmt: skip

	def test_rows_say_where_each_case_stands(self):
		rows = {r["reference_no"]: r for r in cases.listed()["rows"]}
		self.assertEqual((rows["A1"]["state"], rows["A1"]["tone"], rows["A1"]["days_left"]), ("overdue", "red", -2))
		self.assertEqual((rows["A2"]["state"], rows["A2"]["tone"]), ("due_soon", "amber"))
		self.assertEqual((rows["A3"]["state"], rows["A3"]["tone"]), ("open", None))
		self.assertEqual((rows["A4"]["state"], rows["A4"]["tone"]), ("closed", None))
		self.assertEqual(rows["A4"]["paid"]["tax"], 200)
		self.assertEqual(rows["A4"]["payments"][0]["reference"], "DRC03-9")
		self.assertEqual(rows["A3"]["amount_applied"], 25000)
		self.assertEqual(rows["A1"]["link"], f"/app/accounts-intelligence-gst-case/{self.overdue.name}")
		# most urgent first: overdue, due soon, open by date, closed last
		self.assertEqual([r["reference_no"] for r in cases.listed()["rows"]], ["A1", "A2", "A3", "A4"])

	def test_totals_count_open_due_and_overdue(self):
		totals = cases.listed()["totals"]
		self.assertEqual((totals["pending"], totals["due_7d"], totals["overdue"]), (3, 1, 1))
		self.assertEqual((totals["demand"], totals["paid"]), (1700, 200))
		self.assertEqual(totals["outstanding"], 1500)

	def test_filters(self):
		self.assertEqual({r["reference_no"] for r in cases.listed(kind="Application")["rows"]}, {"A3"})
		self.assertEqual({r["reference_no"] for r in cases.listed(status="Closed")["rows"]}, {"A4"})
		self.assertEqual({r["reference_no"] for r in cases.listed(status="open")["rows"]}, {"A1", "A2", "A3"})
		case(reference_no="B1", gstin=OTHER_GSTIN)
		self.assertEqual({r["reference_no"] for r in cases.listed(gstin=OTHER_GSTIN)["rows"]}, {"B1"})

	def test_attachments_are_listed(self):
		attached = frappe.get_doc({"doctype": "File", "file_name": "notice.txt", "content": b"notice", "is_private": 1,
								   "attached_to_doctype": cases.DOCTYPE, "attached_to_name": self.overdue.name}).insert(
			ignore_permissions=True)  # fmt: skip
		path = attached.get_full_path()
		self.addCleanup(lambda: os.path.exists(path) and os.remove(path))  # the rollback does not take the file away
		rows = {r["reference_no"]: r for r in cases.listed()["rows"]}
		self.assertEqual([(a["name"], a["file_url"]) for a in rows["A1"]["attachments"]], [(attached.name, attached.file_url)])
		self.assertEqual(rows["A2"]["attachments"], [])

	def test_endpoint_is_a_cached_get_for_viewers(self):
		self.assertEqual(set(frappe.allowed_http_methods_for_whitelisted_func.get(api.cases)) - {"QUERY"}, {"GET"})
		self.assertTrue(getattr(api.cases, "fresh_path", None))
		result = api.cases(COMPANY_GSTIN, refresh=1)
		self.assertLessEqual({"rows", "totals", "options"}, set(result))
		with self.assertRaises(frappe.ValidationError):
			api.cases(FOREIGN_GSTIN)
		frappe.set_user(user_with([], "ai-case-nobody@example.com"))
		with self.assertRaises(frappe.PermissionError):
			api.cases()


class TestSave(CaseTest):
	def test_case_save_creates_and_edits(self):
		row = api.case_save({"kind": "Order", "form": "DRC-07", "reference_no": "O-1", "gstin": COMPANY_GSTIN,
							 "due_date": str(add_days(self.today, 5)), "demand_tax": 900, "tax_treatment": "Expense",
							 "payments": [{"head": "Tax", "amount": 900, "paid_on": str(self.today),
										   "paid_from": "Cash ledger", "reference": "DRC03-2"}]})  # fmt: skip
		self.assertEqual((row["form"], row["paid"]["tax"], row["state"]), ("DRC-07", 900, "due_soon"))
		row = api.case_save({"name": row["name"], "status": "Closed", "outcome": "Partly"})
		self.assertEqual((row["status"], row["outcome"], row["paid"]["tax"]), ("Closed", "Partly", 900))
		self.assertEqual(frappe.db.count(cases.DOCTYPE), 1)

	def test_case_save_is_for_the_claim_roles(self):
		self.assertEqual(set(frappe.allowed_http_methods_for_whitelisted_func.get(api.case_save)) - {"QUERY"}, {"POST"})
		frappe.set_user(user_with(["Accounts User"], "ai-case-viewer@example.com"))
		with self.assertRaises(frappe.PermissionError):
			api.case_save({"kind": "Notice", "form": "ASMT-10", "gstin": COMPANY_GSTIN})
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			api.case_save({"kind": "Notice", "form": "ASMT-10", "gstin": FOREIGN_GSTIN})
		with self.assertRaises(frappe.ValidationError):
			api.case_save({"kind": "Notice", "form": "ASMT-10", "gstin": COMPANY_GSTIN, "owner": "x@example.com"})


class TestDue(CaseTest):
	def test_calendar_dates_each_open_case(self):
		overdue = case(reference_no="C1", due_date=add_days(self.today, -1))
		case(reference_no="C2", due_date=add_days(self.today, 10), kind="Application", form="RFD-01")
		case(reference_no="C3", due_date=add_days(self.today, -5), status="Closed")
		case(reference_no="C4")  # no due date
		with patch.object(calendar, "_monthly", return_value=[]), patch.object(calendar, "_quarterly", return_value=[]), \
			patch.object(calendar, "_itc04", return_value=NA_ITEM), patch.object(calendar, "_yearly", return_value=[]):  # fmt: skip
			found = [i for i in calendar.calendar(COMPANY_GSTIN)["items"] if i["cycle"] == "notices"]
		self.assertIn("notices", calendar.CYCLES)
		by_key = {i["key"]: i for i in found}
		self.assertEqual(set(by_key), {f"case.{overdue.name}", f"case.{frappe.db.get_value(cases.DOCTYPE, {'reference_no': 'C2'})}"})
		item = by_key[f"case.{overdue.name}"]
		self.assertEqual((item["state"], item["due_date"], item["link"]["page"]), ("overdue", str(add_days(self.today, -1)), "cases"))
		self.assertIn("C1", item["title"])

	def test_notices_with_a_reply_window_in_the_law_are_due_by_it_when_no_date_is_typed(self):
		"""GSTR-3A (s.46: the return within 15 days), REG-31 (rule 21A(2A): explain within 30 days), ASMT-10 (rule 99(1):
		ASMT-11 within at most 30 days), DRC-01B and DRC-01C (rules 88C(2) / 88D(2): Part B within 7 days): due that many days
		from the date issued when no due date is typed; a typed one wins; other forms are not dated."""
		self.assertTrue({"GSTR-3A", "REG-31", "DRC-01B", "DRC-01C", "ASMT-10"} <= set(cases.options()["form"]))
		issued = add_days(self.today, -3)
		for form, days in (("GSTR-3A", 15), ("REG-31", 30), ("ASMT-10", 30), ("DRC-01B", 7), ("DRC-01C", 7)):
			doc = case(reference_no=f"W-{form}", form=form, issued_on=issued)
			self.assertEqual(getdate(doc.due_date), getdate(add_days(issued, days)), form)
		typed = case(reference_no="W-typed", form="GSTR-3A", issued_on=issued, due_date=add_days(self.today, 40))
		self.assertEqual(getdate(typed.due_date), getdate(add_days(self.today, 40)))
		self.assertIsNone(case(reference_no="W-other", form="DRC-07", issued_on=issued).due_date)
		self.assertIsNone(case(reference_no="W-undated", form="REG-31", issued_on=None).due_date)
		with patch.object(calendar, "_monthly", return_value=[]), patch.object(calendar, "_quarterly", return_value=[]), \
			patch.object(calendar, "_itc04", return_value=NA_ITEM), patch.object(calendar, "_yearly", return_value=[]):  # fmt: skip
			found = {i["title"] for i in calendar.calendar(COMPANY_GSTIN)["items"] if i["cycle"] == "notices"}
		self.assertTrue(any("GSTR-3A" in t and "W-GSTR-3A" in t for t in found))
		self.assertTrue(any("REG-31" in t for t in found))

	def test_the_law_each_reply_window_comes_from(self):
		"""ASMT-10: rule 99(1) has the reply within the time the notice gives, at most 30 days (99(2) is paying the
		discrepancy, not the window)."""
		self.assertEqual(set(cases.REPLY_LAW), set(cases.REPLY_DAYS))
		self.assertIn("99(1)", cases.REPLY_LAW["ASMT-10"])
		self.assertNotIn("99(2)", cases.REPLY_LAW["ASMT-10"])
		self.assertIn("at most 30 days", cases.REPLY_LAW["ASMT-10"])

	def test_the_default_due_date_follows_later_edits_of_the_date_and_form(self):
		"""A due date the law's window filled in moves with the date issued and the form while it is still that
		default; one typed (or changed) by hand stays."""
		issued = add_days(self.today, -3)
		doc = case(reference_no="W-edit", form="ASMT-10", issued_on=issued)
		self.assertEqual(getdate(doc.due_date), getdate(add_days(issued, 30)))
		doc.issued_on = add_days(issued, -10)
		doc.save()
		self.assertEqual(getdate(doc.due_date), getdate(add_days(issued, 20)))
		doc.form = "DRC-01B"
		doc.save()
		self.assertEqual(getdate(doc.due_date), getdate(add_days(issued, -3)))
		row = api.case_save({"name": doc.name, "issued_on": str(issued), "due_date": str(doc.due_date)})
		self.assertEqual(row["due_date"], str(add_days(issued, 7)))  # the page sends the old default back: still default
		doc.reload()
		doc.form = "DRC-07"  # no window in the law: no default
		doc.save()
		self.assertIsNone(doc.due_date)
		typed = case(reference_no="W-typed-edit", form="REG-31", issued_on=issued)
		typed.due_date = add_days(self.today, 45)
		typed.save()
		typed.issued_on = add_days(issued, -5)
		typed.save()
		self.assertEqual(getdate(typed.due_date), getdate(add_days(self.today, 45)))

	def test_needs_you_and_verdict_say_what_is_due(self):
		self.assertFalse([n for n in home.home(COMPANY_GSTIN)["needs_you"] if n["key"] == "cases"])
		case(reference_no="D1", due_date=add_days(self.today, 4), demand_tax=700)
		case(reference_no="D2", due_date=add_days(self.today, 40))
		case(reference_no="D3", due_date=add_days(self.today, -9), status="Closed")
		need = [n for n in home.home(COMPANY_GSTIN)["needs_you"] if n["key"] == "cases"]
		self.assertEqual((len(need), need[0]["count"], need[0]["tone"], need[0]["amount"]), (1, 1, "amber", 700))
		self.assertEqual(need[0]["link"]["page"], "cases")
		line = [ln for ln in verdict.work_out(COMPANY_GSTIN)["lines"] if ln["kind"] == "cases"]
		self.assertEqual((len(line), line[0]["tone"]), (1, "amber"))
		case(reference_no="D4", due_date=add_days(self.today, -1))
		need = [n for n in home.home(COMPANY_GSTIN)["needs_you"] if n["key"] == "cases"][0]
		self.assertEqual((need["count"], need["tone"]), (2, "red"))
		answer = verdict.work_out(COMPANY_GSTIN)
		self.assertEqual([ln["tone"] for ln in answer["lines"] if ln["kind"] == "cases"], ["red"])
		self.assertFalse(answer["in_order"])


class TestDueDates(CaseTest):
	"""Round 6 fix: only a Pending case (and one with an order received, while the demand is unpaid or the appeal window
	open) is due by its due date; a Replied, Hearing or Appeal case is due by its next date (next hearing, reply or
	compliance date); a closed one never."""

	def state(self, **kwargs):
		doc = case(**kwargs)
		return next(r for r in cases.listed()["rows"] if r["name"] == doc.name)

	def test_replied_hearing_and_appeal_are_due_by_the_next_date(self):
		past = add_days(self.today, -10)
		for status in ("Replied", "Hearing", "Appeal"):
			row = self.state(reference_no=f"{status}-1", status=status, due_date=past)
			self.assertEqual((row["state"], row["tone"], row["due_by"]), ("open", None, None), status)
			row = self.state(reference_no=f"{status}-2", status=status, due_date=past, next_date=add_days(self.today, 2))
			self.assertEqual((row["state"], row["due_by"]), ("due_soon", str(add_days(self.today, 2))), status)
			row = self.state(reference_no=f"{status}-3", status=status, next_date=add_days(self.today, -1))
			self.assertEqual((row["state"], row["tone"], row["days_left"]), ("overdue", "red", -1), status)

	def test_pending_is_due_by_the_due_date(self):
		row = self.state(due_date=add_days(self.today, -1), next_date=add_days(self.today, 30))
		self.assertEqual((row["state"], row["due_by"]), ("overdue", str(add_days(self.today, -1))))

	def test_an_order_is_due_while_unpaid_or_appealable(self):
		past = add_days(self.today, -5)
		unpaid = self.state(reference_no="O1", kind="Order", form="DRC-07", status="Order received", due_date=past,
							issued_on=add_days(self.today, -200), demand_tax=1000)  # fmt: skip
		self.assertEqual(unpaid["state"], "overdue")
		appealable = self.state(reference_no="O2", kind="Order", form="DRC-07", status="Order received", due_date=past,
								issued_on=add_days(self.today, -30))  # fmt: skip
		self.assertEqual(appealable["state"], "overdue")  # three months to appeal (s.107(1)) not over
		settled = self.state(reference_no="O3", kind="Order", form="DRC-07", status="Order received", due_date=past,
							 issued_on=add_days(self.today, -200), demand_tax=1000, tax_treatment="Expense",
							 payments=[{"head": "Tax", "amount": 1000, "paid_on": self.today, "paid_from": "Cash ledger"}])  # fmt: skip
		self.assertEqual((settled["state"], settled["due_by"]), ("open", None))

	def test_closed_is_never_due(self):
		row = self.state(status="Closed", due_date=add_days(self.today, -3), next_date=add_days(self.today, -1))
		self.assertEqual((row["state"], row["tone"]), ("closed", None))
		self.assertEqual(cases.due([COMPANY_GSTIN]), [])

	def test_calendar_needs_you_and_verdict_follow_the_next_date(self):
		heard = case(reference_no="H1", status="Hearing", due_date=add_days(self.today, -20))  # no next date: not due
		self.assertFalse([n for n in home.home(COMPANY_GSTIN)["needs_you"] if n["key"] == "cases"])
		self.assertFalse([ln for ln in verdict.work_out(COMPANY_GSTIN)["lines"] if ln["kind"] == "cases"])
		with patch.object(calendar, "_monthly", return_value=[]), patch.object(calendar, "_quarterly", return_value=[]), \
			patch.object(calendar, "_itc04", return_value=NA_ITEM), patch.object(calendar, "_yearly", return_value=[]):  # fmt: skip
			self.assertFalse([i for i in calendar.calendar(COMPANY_GSTIN)["items"] if i["cycle"] == "notices"])
			frappe.db.set_value(cases.DOCTYPE, heard.name, "next_date", add_days(self.today, 4))
			[item] = [i for i in calendar.calendar(COMPANY_GSTIN)["items"] if i["cycle"] == "notices"]
		self.assertEqual((item["state"], item["due_date"]), ("due", str(add_days(self.today, 4))))
		[need] = [n for n in home.home(COMPANY_GSTIN)["needs_you"] if n["key"] == "cases"]
		self.assertEqual(need["tone"], "amber")
		self.assertIn(getdate(add_days(self.today, 4)).strftime("%d %b %Y"), need["detail"])


class TestPaymentsAndTreatment(CaseTest):
	"""Round 6 fix: only tax may be paid from the electronic credit ledger (s.49(4)); tax paid from it, or on a demand
	under section 74, cannot be claimed as ITC (s.17(5)(i)); claiming it on a section 73 demand is warned of."""

	def pay(self, head, paid_from="Cash ledger", amount=100):
		return {"head": head, "amount": amount, "paid_on": self.today, "paid_from": paid_from}

	def test_only_tax_may_be_paid_from_the_credit_ledger(self):
		for head in ("Interest", "Penalty", "Late fee", "Other"):
			with self.assertRaises(frappe.ValidationError) as caught:
				case(reference_no=head, payments=[self.pay(head, "Credit ledger")])
			self.assertIn("49(4)", str(caught.exception))
		doc = case(reference_no="T1", tax_treatment="Expense", payments=[self.pay("Tax", "Credit ledger")])
		self.assertEqual(doc.paid_tax, 100)

	def test_tax_paid_from_the_credit_ledger_is_not_claimable(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			case(tax_treatment="Claimable as ITC", payments=[self.pay("Tax", "Cash ledger"), self.pay("Tax", "Credit ledger")])
		self.assertIn("credit ledger", str(caught.exception))

	def test_section_74_tax_is_not_claimable(self):
		self.assertIn("74", cases.options()["section"])
		with self.assertRaises(frappe.ValidationError) as caught:
			case(section="74", tax_treatment="Claimable as ITC", payments=[self.pay("Tax")])
		self.assertIn("17(5)(i)", str(caught.exception))
		self.assertEqual(case(reference_no="S74", section="74", tax_treatment="Expense", payments=[self.pay("Tax")]).section, "74")

	def test_section_74_is_not_claimable_before_any_payment_either(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			case(reference_no="S74-early", section="74", tax_treatment="Claimable as ITC")
		self.assertIn("17(5)(i)", str(caught.exception))
		doc = case(reference_no="S74-later", section="73", tax_treatment="Claimable as ITC")
		doc.section = "74"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_sections_129_and_130_block_tax_paid_before_1_november_2024(self):
		"""Section 17(5)(i) named sections 74, 129 and 130 until the Finance (No. 2) Act, 2024 kept only section 74 (up
		to FY 2023-24) from 1-11-2024: tax paid under 129 / 130 before then is not claimable, after it is; 74A is a
		section of its own (FY 2024-25 on)."""
		for section in ("74A", "129", "130"):
			self.assertIn(section, cases.options()["section"])
		before = {**self.pay("Tax"), "paid_on": "2024-10-31"}
		for section in ("129", "130"):
			with self.subTest(section), self.assertRaises(frappe.ValidationError) as caught:
				case(reference_no=f"S{section}", section=section, tax_treatment="Claimable as ITC", payments=[before])
			self.assertIn("17(5)(i)", str(caught.exception))
			after = {**self.pay("Tax"), "paid_on": "2024-11-01"}
			doc = case(reference_no=f"S{section}-late", section=section, tax_treatment="Claimable as ITC", payments=[after])
			self.assertEqual(doc.tax_treatment, "Claimable as ITC")

	def test_claimable_under_section_73_is_warned_not_blocked(self):
		frappe.clear_messages()
		doc = case(section="73", tax_treatment="Claimable as ITC", payments=[self.pay("Tax")])
		self.assertEqual(doc.tax_treatment, "Claimable as ITC")
		self.assertTrue(any("section 73" in str(m).lower() for m in frappe.get_message_log()))

	def test_case_save_takes_the_section_and_next_date(self):
		row = api.case_save({"kind": "Notice", "form": "DRC-01", "reference_no": "N-73", "gstin": COMPANY_GSTIN,
							 "section": "73", "status": "Hearing", "next_date": str(add_days(self.today, 6))})  # fmt: skip
		self.assertEqual((row["section"], row["next_date"], row["state"]), ("73", str(add_days(self.today, 6)), "due_soon"))
