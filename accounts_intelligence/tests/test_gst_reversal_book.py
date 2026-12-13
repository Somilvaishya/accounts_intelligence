"""Tests for booking reversals and reclaims (draft journal entries tied to the reversal register), the reversals view
(rows, counts, notes, 17(5)), close step 6's reversals, and the M8 block on GST journal entries of a locked period:
a booked reversal is submitted in an open period and refused once its period is locked."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, close, tieout
from accounts_intelligence.gst.reversal import DOCTYPE, rule37, view
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_rule37 import TODAY, Rule37Case
from accounts_intelligence.tests.test_gst_rule42 import Rule42Case
from accounts_intelligence.tests.test_gst_tieout import retsum

ROW_KEYS = {
	"rule", "gstin", "period_due", "reference_doctype", "reference_name", "supplier", "invoice_date", "day_180",
	"unpaid", "igst", "cgst", "sgst", "cess", "state", "journal_entry", "reclaim_journal_entry", "why", "register",
}  # fmt: skip
OPEN = "122026"  # the open return on 12 Dec 2026


def item(bill):
	return [{"doctype": "Purchase Invoice", "name": bill.name}]


class TestBook(Rule37Case):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, "gst_reversal_account", None)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus=1"""
		)

	def book(self, bill, period=OPEN, rule="Rule 37"):
		return api.book_reversal(rule, COMPANY_GSTIN, frappe.as_json(item(bill)), period)

	def lock(self, period):
		self.file(period)
		doc = tieout.store_filed(COMPANY_GSTIN, period, retsum(full=True))
		self.assertTrue(doc.locked)

	def rows(self, **filters):
		return view.reversals(COMPANY_GSTIN, today=TODAY, **filters)

	def test_book_rule_37_drafts_a_journal_entry_and_submit_books_it(self):
		bill = self.bill()
		result = self.book(bill)
		entry = frappe.get_doc("Journal Entry", result["journal_entry"])
		self.assertEqual((entry.docstatus, entry.voucher_type, entry.ineligibility_reason), (0, "Reversal Of ITC", "Others"))
		self.assertEqual((str(entry.posting_date), entry.company_gstin), ("2026-12-31", COMPANY_GSTIN))
		debit = {r.account: r.debit_in_account_currency for r in entry.accounts if r.debit_in_account_currency}
		credit = {r.account: r.credit_in_account_currency for r in entry.accounts if r.credit_in_account_currency}
		self.assertEqual(debit, {"GST Expense - _TIRC": 18})
		self.assertEqual(credit, {"Input Tax CGST - _TIRC": 9, "Input Tax SGST - _TIRC": 9})
		self.assertIn(bill.name, entry.user_remark)
		row = frappe.get_doc(DOCTYPE, result["rows"][0])
		self.assertEqual((row.rule, row.status, row.reference_name, row.due_period, row.period, row.cgst),
						 ("Rule 37", "Draft", bill.name, "112026", OPEN, 9))  # fmt: skip
		self.assertIn(entry.name, rule37.issues(COMPANY_GSTIN, TODAY)[0]["action"])  # V1 stays until submitted
		entry.submit()  # an open period: the M8 block lets it through
		self.assertEqual(frappe.db.get_value(DOCTYPE, row.name, "status"), "Reversed")
		self.assertEqual(rule37.issues(COMPANY_GSTIN, TODAY), [])
		listed = next(r for r in self.rows()["rows"] if r["reference_name"] == bill.name)
		self.assertEqual((listed["state"], listed["register"], listed["journal_entry"]), ("booked", row.name, entry.name))
		# the booked reversal flows into the tie-out's 4(B)(2)
		self.assertEqual(tieout.books(COMPANY_GSTIN, OPEN)["4B"]["OTH"]["cgst"], 9)
		log = frappe.get_last_doc("Accounts Intelligence GST Log")
		self.assertEqual((log.action, log.reference_doctype), ("Reversal", DOCTYPE))

	def test_m8_block_refuses_submitting_it_once_its_period_is_locked(self):
		bill = self.bill()
		entry = api.book_reversal("Rule 37", COMPANY_GSTIN, item(bill), "112026")["journal_entry"]
		self.lock("112026")
		with self.assertRaisesRegex(frappe.ValidationError, "is locked"):
			frappe.get_doc("Journal Entry", entry).submit()
		self.assertEqual(frappe.db.get_value(DOCTYPE, {"journal_entry": entry}, "status"), "Draft")
		tieout.reopen(COMPANY_GSTIN, "112026")
		frappe.get_doc("Journal Entry", entry).submit()
		self.assertEqual(frappe.db.get_value(DOCTYPE, {"journal_entry": entry}, "status"), "Reversed")

	def test_filed_locked_quarter_and_future_periods_are_refused(self):
		bill = self.bill()
		self.lock("102026")
		with self.assertRaisesRegex(frappe.ValidationError, "is locked"):
			self.book(bill, "102026")
		self.file("112026")
		with self.assertRaisesRegex(frappe.ValidationError, "is filed"):
			self.book(bill, "112026")
		with self.assertRaisesRegex(frappe.ValidationError, "in the future"):
			self.book(bill, "012027")
		with self.assertRaisesRegex(frappe.ValidationError, "before the GST start period"):
			self.book(bill, "032026")
		self.assertEqual(frappe.db.count(DOCTYPE), 0)

	def test_all_or_nothing_and_no_second_booking(self):
		due, paid = self.bill(), self.bill()
		self.pay(paid, 118, "2026-06-01")
		before = frappe.db.count("Journal Entry")
		with self.assertRaisesRegex(frappe.ValidationError, paid.name):
			api.book_reversal("Rule 37", COMPANY_GSTIN, item(due) + item(paid), OPEN)
		self.assertEqual((frappe.db.count("Journal Entry"), frappe.db.count(DOCTYPE)), (before, 0))
		with self.assertRaisesRegex(frappe.ValidationError, "the reversal arises in 112026"):
			self.book(due, "102026")  # day 180 is 4 Nov: not in October
		self.book(due)
		with self.assertRaisesRegex(frappe.ValidationError, "already has a reversal booked"):
			self.book(due)

	def test_a_red_reversal_is_posted_in_the_first_open_period(self):
		"""Final review M9 1: a reversal due in a filed period is posted in an open one (by default the first open
		period from its due period), and keeps the period it was due for."""
		bill = self.bill()
		self.file("112026")
		with self.assertRaisesRegex(frappe.ValidationError, "is filed"):
			self.book(bill, "112026")
		result = api.book_reversal("Rule 37", COMPANY_GSTIN, item(bill))  # no period: the first open one
		row = frappe.get_doc(DOCTYPE, result["rows"][0])
		self.assertEqual((row.period, row.due_period), (OPEN, "112026"))
		self.assertEqual(
			str(frappe.db.get_value("Journal Entry", result["journal_entry"], "posting_date")), "2026-12-31"
		)

	def test_a_reversal_with_a_reclaim_cannot_be_cancelled(self):
		"""Final review M9 6: cancelling the reversal while its reclaim journal entry stands would leave the credit
		reclaimed twice: refused until the reclaim is cancelled or deleted."""
		bill = self.bill()
		result = self.book(bill)
		reversal = frappe.get_doc("Journal Entry", result["journal_entry"])
		reversal.submit()
		self.pay(bill, 118, "2026-12-05")
		reclaim = api.book_reclaim(result["rows"])["journal_entry"]
		with self.assertRaisesRegex(frappe.ValidationError, reclaim):
			frappe.get_doc("Journal Entry", reversal.name).cancel()
		# round 2 review, minors: the refusal is kept in the GST Log as every other block is
		log = frappe.get_last_doc("Accounts Intelligence GST Log")
		self.assertEqual((log.action, log.result, log.reference_doctype), ("Blocked", "Refused", "Journal Entry"))
		frappe.delete_doc("Journal Entry", reclaim)
		frappe.get_doc("Journal Entry", reversal.name).cancel()
		self.assertEqual(frappe.db.get_value(DOCTYPE, result["rows"][0], "status"), "Cancelled")

	def test_a_reclaim_is_not_posted_before_its_reversal(self):
		"""Final review M9 7."""
		bill = self.bill()
		result = self.book(bill)  # reversed in December
		frappe.get_doc("Journal Entry", result["journal_entry"]).submit()
		self.pay(bill, 118, "2026-12-05")
		with self.assertRaisesRegex(frappe.ValidationError, "before the reversal"):
			api.book_reclaim(result["rows"], "112026")

	def test_reclaim_of_unknown_rows_names_them(self):
		"""Final review M9 (minor): every name unknown is refused as such, before anything else."""
		with self.assertRaisesRegex(frappe.ValidationError, "NOPE: not found"):
			api.book_reclaim(["NOPE"])

	def test_one_standing_row_per_bill_and_rule(self):
		"""Final review M9 (minor): the register keeps one standing row per bill and rule."""
		bill = self.bill()
		self.booked(bill)
		with self.assertRaisesRegex(frappe.ValidationError, "already has"):
			self.booked(bill, status="Draft")

	def test_booking_without_journal_entry_rights_says_so(self):
		"""Final review M9 (minor): a user with the claim roles but no right to make journal entries is told so."""
		from accounts_intelligence.tests.test_gst_api import _user

		bill = self.bill()
		frappe.set_user(_user("ai-gst-sysmanager@example.com", ["System Manager"]))
		try:
			with self.assertRaisesRegex(frappe.PermissionError, "may not make journal entries"):
				self.book(bill)
		finally:
			frappe.set_user("Administrator")

	def test_cancelled_reversal_is_due_again(self):
		bill = self.bill()
		entry = frappe.get_doc("Journal Entry", self.book(bill)["journal_entry"])
		entry.submit()
		entry.cancel()
		self.assertEqual([i["code"] for i in rule37.issues(COMPANY_GSTIN, TODAY)], ["V1"])
		listed = next(r for r in self.rows()["rows"] if r["reference_name"] == bill.name)
		self.assertEqual((listed["state"], listed["register"]), ("due", None))
		self.book(bill)  # it can be booked again

	def test_reclaim_after_full_payment(self):
		bill = self.bill()
		result = self.book(bill)
		frappe.get_doc("Journal Entry", result["journal_entry"]).submit()
		with self.assertRaisesRegex(frappe.ValidationError, "not due for reclaim"):
			api.book_reclaim(frappe.as_json(result["rows"]))
		self.pay(bill, 118, "2026-12-05")
		reclaim = api.book_reclaim(result["rows"])["journal_entry"]
		entry = frappe.get_doc("Journal Entry", reclaim)
		self.assertEqual((entry.voucher_type, entry.docstatus, str(entry.posting_date)),
						 ("Reclaim of ITC Reversal", 0, "2026-12-31"))  # fmt: skip
		debit = {r.account: r.debit_in_account_currency for r in entry.accounts if r.debit_in_account_currency}
		self.assertEqual(debit, {"Input Tax CGST - _TIRC": 9, "Input Tax SGST - _TIRC": 9})
		row = frappe.get_doc(DOCTYPE, result["rows"][0])
		self.assertEqual((row.reclaim_journal_entry, row.reclaim_period, row.status), (reclaim, OPEN, "Reclaim due"))
		entry.submit()
		self.assertEqual(frappe.db.get_value(DOCTYPE, row.name, "status"), "Reclaimed")
		listed = next(r for r in self.rows(state="reclaim")["rows"] if r["reference_name"] == bill.name)
		self.assertEqual((listed["state"], listed["reclaim_journal_entry"]), ("reclaimed", reclaim))
		self.assertEqual(tieout.books(COMPANY_GSTIN, OPEN)["reclaim"]["cgst"], 9)
		with self.assertRaisesRegex(frappe.ValidationError, "already reclaimed"):
			api.book_reclaim(result["rows"])

	def test_reversal_account_setting(self):
		bill = self.bill()
		other = frappe.db.get_value("Account", {"company": ["!=", COMPANY], "is_group": 0}, "name")
		frappe.db.set_single_value(gst.SETTINGS, "gst_reversal_account", other)
		with self.assertRaisesRegex(frappe.ValidationError, "is not an account of"):
			self.book(bill)
		frappe.db.set_single_value(gst.SETTINGS, "gst_reversal_account", None)
		expense = frappe.db.get_value("Company", COMPANY, "default_gst_expense_account")
		frappe.db.set_value("Company", COMPANY, "default_gst_expense_account", None)
		try:
			with self.assertRaisesRegex(frappe.ValidationError, "ITC Reversal Account"):
				self.book(bill)
		finally:
			frappe.db.set_value("Company", COMPANY, "default_gst_expense_account", expense)

	def test_view_shape_counts_and_filters(self):
		due, booked = self.bill(), self.bill()
		frappe.get_doc("Journal Entry", self.book(booked)["journal_entry"]).submit()
		result = api.reversals(COMPANY_GSTIN)
		# totals: round 4 drill-down; reclaimable: round 6 (owner point 3)
		self.assertEqual(set(result), {"rows", "counts", "notes", "totals", "reclaimable"})
		mine = [r for r in result["rows"] if r["reference_name"] in (due.name, booked.name)]
		for row in mine:
			self.assertTrue(ROW_KEYS <= set(row), ROW_KEYS - set(row))
		self.assertEqual(
			{r["reference_name"]: r["state"] for r in mine}, {due.name: "due", booked.name: "booked"}
		)
		row = next(r for r in mine if r["reference_name"] == due.name)
		self.assertEqual(
			(row["day_180"], row["unpaid"], row["register"], row["cgst"]), ("2026-10-07", 118, None, 9)
		)
		self.assertIn(row["severity"], ("amber", "red"))
		self.assertGreaterEqual(result["counts"]["due"], 1)
		self.assertGreaterEqual(result["counts"]["rules"]["Rule 37"], 2)
		self.assertTrue(all(r["state"] == "due" for r in api.reversals(COMPANY_GSTIN, state="due")["rows"]))
		self.assertEqual(api.reversals(COMPANY_GSTIN, state="due")["counts"], result["counts"])
		with self.assertRaisesRegex(frappe.ValidationError, "is not a reversal state"):
			api.reversals(COMPANY_GSTIN, state="open")
		with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
			api.reversals("29AAAAA0000A1Z5")

	def test_bill_without_payment_ledger_is_a_note(self):
		bill = self.bill()
		frappe.db.delete("Payment Ledger Entry", {"against_voucher_no": bill.name})
		result = self.rows()
		self.assertNotIn(bill.name, [r["reference_name"] for r in result["rows"]])
		note = next(n for n in result["notes"] if n["rule"] == "Rule 37")
		self.assertIn(bill.name, note["bills"])

	def test_section_17_5_rows_are_booked_by_india_compliance(self):
		bill = self.make_pi(posting_date="2026-11-10", set_posting_time=1)
		bill.db_set("ineligibility_reason", "Ineligible As Per Section 17(5)")
		frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name}, "is_ineligible_for_itc", 1)
		row = next(r for r in self.rows(rule="17(5)")["rows"] if r["period_due"] == "112026")
		self.assertEqual((row["rule"], row["state"], row["cgst"], row["filed_4b1"]), ("17(5)", "booked", 9, None))
		self.lock("112026")
		row = next(r for r in self.rows(rule="17(5)")["rows"] if r["period_due"] == "112026")
		self.assertEqual(row["filed_4b1"], {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})
		self.assertEqual([i for i in api.red_list(COMPANY_GSTIN)["items"] if i["code"].startswith("V")
						  and i.get("reference_name") == bill.name], [])  # fmt: skip

	def test_close_step_6_counts_reversals_in_their_period(self):
		bill = self.bill()
		step = next(s for s in close.steps(COMPANY_GSTIN, "112026")["steps"] if s["key"] == "claims")
		self.assertEqual(step["state"], "todo")
		self.assertGreaterEqual(step["count"], 1)
		self.assertIn("reversal", step["detail"])
		pages = [step["link"]["page"]] + [link["page"] for link in step["links"]]
		self.assertIn("reversals", pages)
		frappe.get_doc("Journal Entry", self.book(bill)["journal_entry"]).submit()
		step = next(s for s in close.steps(COMPANY_GSTIN, "112026")["steps"] if s["key"] == "claims")
		self.assertIn("no reversal to book", step["detail"])

	def test_booking_needs_the_claim_roles(self):
		from accounts_intelligence.tests.test_gst_api import _user

		bill = self.bill()
		frappe.set_user(_user("ai-gst-viewer@example.com", ["Accounts User"]))
		try:
			with self.assertRaises(frappe.PermissionError):
				self.book(bill)
			with self.assertRaises(frappe.PermissionError):
				api.book_reclaim("[]")
			api.reversals(COMPANY_GSTIN)  # viewing is allowed
		finally:
			frappe.set_user("Administrator")


class TestBookRule42(Rule42Case):
	def test_rules_42_43_book_every_period_with_more_to_reverse(self):
		from accounts_intelligence.gst.reversal import rule42

		self.sales()
		self.common()
		self.assertEqual([i["code"] for i in rule42.issues(COMPANY_GSTIN, TODAY)], ["V4"])
		result = api.book_reversal("Rule 42", COMPANY_GSTIN, "[]", OPEN)
		entry = frappe.get_doc("Journal Entry", result["journal_entry"])
		self.assertEqual(entry.ineligibility_reason, "As per rules 42 & 43 of CGST Rules")
		row = frappe.get_doc(DOCTYPE, result["rows"][0])
		self.assertEqual((row.rule, row.due_period, row.period, row.cgst, row.reference_name),
						 ("Rule 42", "112026", OPEN, 4.5, None))  # fmt: skip
		listed = [r for r in view.reversals(COMPANY_GSTIN, rule="Rule 42", today=TODAY)["rows"] if r["register"] == row.name]
		self.assertEqual(listed[0]["state"], "due")  # a draft
		entry.submit()
		self.assertEqual(rule42.issues(COMPANY_GSTIN, TODAY), [])
		with self.assertRaisesRegex(frappe.ValidationError, "Nothing to reverse"):
			api.book_reversal("Rule 43", COMPANY_GSTIN, [], OPEN)

	def test_rule_42_due_in_a_filed_period_is_posted_in_an_open_one(self):
		"""Final review M9 1: Rules 42/43 the same: due for November (filed), posted in the open period."""
		self.sales()
		self.common()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
			 "return_period": "112026", "filing_status": "Filed", "acknowledgement_number": "AA1", "filing_date": "2026-12-10"}
		).insert(ignore_permissions=True)  # fmt: skip
		result = api.book_reversal("Rule 42", COMPANY_GSTIN, [{"period": "112026"}])
		self.assertEqual(
			frappe.db.get_value(DOCTYPE, result["rows"][0], ["period", "due_period"]), (OPEN, "112026")
		)

	def test_rule_43_with_named_periods(self):
		self.sales()
		self.common(asset=True, rate=10000)  # CGST 900: 15 a month, 7.50 of it exempt
		result = api.book_reversal("Rule 43", COMPANY_GSTIN, [{"period": "112026"}], OPEN)
		self.assertEqual(
			frappe.db.get_value(DOCTYPE, result["rows"][0], ["rule", "due_period", "cgst"]),
			("Rule 43", "112026", 7.5),
		)
		with self.assertRaisesRegex(frappe.ValidationError, "Nothing more to reverse"):
			api.book_reversal("Rule 43", COMPANY_GSTIN, [{"period": "102026"}], OPEN)

	def test_a_standing_draft_refuses_a_second_rules_42_43_booking(self):
		"""Round 3, R1: a draft Rules 42/43 journal entry for the period counts as booked (no V4 left to book again) and
		refuses a new booking for the same period until it is submitted or deleted, as Rules 37 / 37A do."""
		from accounts_intelligence.gst.reversal import rule42

		self.sales()
		self.common()
		first = api.book_reversal("Rule 42", COMPANY_GSTIN, "[]", OPEN)
		self.assertEqual(rule42.issues(COMPANY_GSTIN, TODAY), [])  # the draft counts as booked
		due = [r for r in view.reversals(COMPANY_GSTIN, rule="Rule 42", today=TODAY)["rows"] if r["state"] == "due"]
		self.assertEqual([r["register"] for r in due], first["rows"])  # one row to book: the draft, not the V4 again
		with self.assertRaisesRegex(frappe.ValidationError, "Nothing to reverse"):
			api.book_reversal("Rule 42", COMPANY_GSTIN, "[]", OPEN)
		with self.assertRaisesRegex(
			frappe.ValidationError, f"112026: .*journal entry {first['journal_entry']} \\(draft\\): submit or delete it"
		):
			api.book_reversal("Rule 42", COMPANY_GSTIN, [{"period": "112026"}], OPEN)
		# more common credit after the draft: still refused while the draft stands, not booked a second time
		self.common()
		with self.assertRaisesRegex(frappe.ValidationError, "submit or delete it"):
			api.book_reversal("Rule 42", COMPANY_GSTIN, "[]", OPEN)
		self.assertEqual(frappe.db.count(DOCTYPE, {"rule": ["in", ["Rule 42", "Rule 43"]]}), 1)
		frappe.delete_doc("Journal Entry", first["journal_entry"])
		self.assertEqual(frappe.db.count(DOCTYPE, {"rule": ["in", ["Rule 42", "Rule 43"]]}), 0)
		self.assertTrue(api.book_reversal("Rule 42", COMPANY_GSTIN, "[]", OPEN)["rows"])

