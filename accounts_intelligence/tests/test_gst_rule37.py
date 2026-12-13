"""Tests for Rule 37: a claimed bill not paid 180 days after the supplier's invoice date has the unpaid share of its ITC
reversed (V1) in the GSTR-3B period after the one day 180 falls in; a part payment reverses the unpaid share only;
payments, debit notes and journal entries against the bill count on their own date, and the supplier's unallocated
payments are applied to its bills oldest first; paying in full later makes the reversal "reclaim due"; a reclaim
while the bill is unpaid is V2; reverse-charge bills, returns and unclaimed bills are outside the rule; a bill the
payment ledger has nothing for is not judged (None, never 0)."""

from collections import Counter

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import issues, tieout
from accounts_intelligence.gst.reversal import DOCTYPE, rule37, rule37a, rule42, view
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase
from accounts_intelligence.tests.test_gst_reversal_register import journal

TODAY = "2026-12-12"
INVOICE = (
	"2026-04-10"  # day 180: 7 Oct 2026; due in the period after October's: 112026 (GSTR-3B due 20 Dec 2026)
)
DAY_180 = "2026-10-07"


class Rule37Case(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.delete(DOCTYPE)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)

	def bill(self, invoice_date=INVOICE, posting_date=None, claimed_in="052026", **kwargs):
		"""A submitted bill of 100 + CGST 9 + SGST 9, claimed in claimed_in (written straight to the register)."""
		bill = self.make_pi(posting_date=posting_date or invoice_date, set_posting_time=1, bill_date=invoice_date, **kwargs)
		if claimed_in:
			frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": claimed_in,
																"itc_claim_period": claimed_in})  # fmt: skip
		return bill

	def pay(self, bill, amount, posting_date):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		entry = get_payment_entry("Purchase Invoice", bill.name)
		entry.posting_date = posting_date
		entry.paid_amount = entry.received_amount = amount
		entry.references[0].allocated_amount = amount
		entry.reference_no, entry.reference_date = "R37", posting_date
		entry.insert()
		entry.submit()
		return entry

	def advance(self, bill, amount, posting_date):
		"""A payment to the bill's supplier allocated to no bill (an advance / on-account payment)."""
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		entry = get_payment_entry("Purchase Invoice", bill.name)
		entry.set("references", [])
		entry.posting_date = posting_date
		entry.paid_amount = entry.received_amount = amount
		entry.reference_no, entry.reference_date = "ADV", posting_date
		entry.insert()
		entry.submit()
		return entry

	def journal_payment(self, bill, amount, posting_date, against_bill=True):
		"""A journal entry paying the supplier: against the bill, or on account."""
		row = {"account": bill.credit_to, "party_type": "Supplier", "party": bill.supplier,
			   "debit_in_account_currency": amount}  # fmt: skip
		if against_bill:
			row.update(reference_type="Purchase Invoice", reference_name=bill.name)
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		entry = frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "posting_date": posting_date,
			 "accounts": [row, {"account": cash, "credit_in_account_currency": amount}]}
		).insert()  # fmt: skip
		entry.submit()
		return entry

	def only(self, *bills):
		"""The supplier's other bills (of earlier tests) left out of its payment ledger: they would take its
		unallocated payments first."""
		frappe.db.sql(
			"""delete from `tabPayment Ledger Entry` where party = %s and against_voucher_type = 'Purchase Invoice'
			and against_voucher_no not in %s""",
			(bills[0].supplier, [b.name for b in bills]),
		)

	def booked(self, bill, status="Reversed", **values):
		entry = journal(submit=status != "Draft")
		return frappe.get_doc(
			{"doctype": DOCTYPE, "rule": "Rule 37", "gstin": COMPANY_GSTIN, "reference_doctype": "Purchase Invoice",
			 "reference_name": bill.name, "period": "122026", "due_period": "112026", "cgst": 9, "sgst": 9,
			 "journal_entry": entry.name, "status": status, **values}
		).insert(ignore_permissions=True)  # fmt: skip

	def found(self, bill, today=TODAY):
		return next((r for r in rule37.work_out([COMPANY_GSTIN], today) if r.name == bill.name), None)

	def items(self, code, bill, today=TODAY):
		return [i for i in rule37.issues(COMPANY_GSTIN, today) if i["code"] == code and i["reference_name"] == bill.name]

	def file(self, period):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA" + period,
			 "filing_date": "2026-12-10"}
		).insert(ignore_permissions=True)  # fmt: skip


class TestRule37(Rule37Case):
	def test_unpaid_bill_is_v1_in_the_period_after_day_180(self):
		"""Final review M9 2: the tax period immediately following the period of 180 days (Notification 19/2022): day
		180 falls in October, the reversal is due in November's GSTR-3B."""
		bill = self.bill()
		row = self.found(bill)
		self.assertEqual((str(row.day_180), row.period_due, row.state), (DAY_180, "112026", "due"))
		self.assertEqual((row.amount, row.unpaid, row.share), (118, 118, 1))
		self.assertEqual(row.reversal, {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		item = self.items("V1", bill)[0]
		self.assertEqual((item["area"], item["period"], item["severity"], item["section"]),
						 ("reversal", "112026", "amber", "current"))  # fmt: skip
		self.assertEqual(item["amounts"]["cgst"], 9)
		self.assertEqual(item["bill"], bill.name)
		self.assertEqual(self.items("V1", bill, today="2026-12-21")[0]["severity"], "red")  # past 20 Dec
		self.file("112026")
		self.assertEqual(
			(self.items("V1", bill)[0]["severity"], self.items("V1", bill)[0]["section"]), ("red", "earlier")
		)
		self.assertIn(bill.name, [i["reference_name"] for i in issues.items(COMPANY_GSTIN) if i["code"] == "V1"])

	def test_not_judged_before_day_180(self):
		bill = self.bill()
		self.assertIsNone(self.found(bill, today="2026-10-06"))
		self.assertIsNotNone(self.found(bill, today=DAY_180))

	def test_part_payment_reverses_the_unpaid_share(self):
		bill = self.bill()
		self.pay(bill, 59, "2026-06-01")
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.share), (59, 0.5))
		self.assertEqual(row.reversal, {"igst": 0, "cgst": 4.5, "sgst": 4.5, "cess": 0})
		self.assertEqual(self.items("V1", bill)[0]["amounts"]["sgst"], 4.5)

	def test_paid_by_day_180_is_nothing(self):
		bill = self.bill()
		self.pay(bill, 118, DAY_180)
		self.assertIsNone(self.found(bill))
		self.assertEqual(self.items("V1", bill), [])

	def test_paid_after_day_180_is_still_due(self):
		bill = self.bill()
		self.pay(bill, 118, "2026-10-08")
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.unpaid_today, row.state), (118, 0, "due"))
		self.assertEqual(len(self.items("V1", bill)), 1)

	def test_booked_reversal_clears_v1_and_full_payment_makes_it_reclaim_due(self):
		bill = self.bill()
		register = self.booked(bill)
		self.assertEqual(self.found(bill).state, "booked")
		self.assertEqual(self.items("V1", bill), [])
		payment = self.pay(bill, 118, "2026-12-01")
		self.assertEqual(self.found(bill).state, "reclaim due")
		self.assertEqual(rule37.sync([COMPANY_GSTIN], TODAY), 1)
		self.assertEqual(frappe.db.get_value(DOCTYPE, register.name, "status"), "Reclaim due")
		frappe.get_doc("Payment Entry", payment.name).cancel()
		self.assertEqual(self.found(bill).state, "booked")
		rule37.sync([COMPANY_GSTIN], TODAY)
		self.assertEqual(frappe.db.get_value(DOCTYPE, register.name, "status"), "Reversed")

	def test_draft_row_keeps_v1_and_names_its_journal_entry(self):
		bill = self.bill()
		register = self.booked(bill, status="Draft")
		row = self.found(bill)
		self.assertEqual((row.state, row.register.name), ("due", register.name))
		self.assertIn(register.journal_entry, self.items("V1", bill)[0]["action"])

	def test_cancelled_reversal_makes_the_bill_due_again(self):
		bill = self.bill()
		register = self.booked(bill)
		self.assertEqual(self.items("V1", bill), [])
		frappe.get_doc("Journal Entry", register.journal_entry).cancel()
		self.assertEqual(frappe.db.get_value(DOCTYPE, register.name, "status"), "Cancelled")
		self.assertEqual(self.found(bill).register, None)
		self.assertEqual(len(self.items("V1", bill)), 1)

	def test_v2_reclaim_booked_while_unpaid(self):
		bill = self.bill()
		self.booked(bill, status="Reclaimed", reclaim_journal_entry=None, reclaim_period="122026")
		item = self.items("V2", bill)[0]
		self.assertEqual((item["severity"], item["period"], item["amounts"]["cgst"]), ("red", "122026", 9))
		self.pay(bill, 118, "2026-12-01")
		self.assertEqual(self.items("V2", bill), [])
		self.assertEqual(self.found(bill).state, "reclaimed")

	def test_outside_the_rule(self):
		rcm = self.bill(supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1, is_in_state=0)
		unclaimed = self.bill(claimed_in=None)
		returned = self.bill()
		debit_note = self.make_pi(is_return=1, return_against=returned.name, qty=-1, posting_date=INVOICE,
								  set_posting_time=1, bill_date=INVOICE)  # fmt: skip
		frappe.db.set_value("Purchase Invoice", debit_note.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": "052026"})
		names = {r.name for r in rule37.work_out([COMPANY_GSTIN], TODAY)}
		for bill in (rcm, unclaimed, debit_note):
			self.assertNotIn(bill.name, names)

	def test_supplier_invoice_date_decides_day_180(self):
		bill = self.bill(invoice_date="2026-05-08", posting_date="2026-06-20")
		self.assertEqual(str(self.found(bill).day_180), "2026-11-04")

	def test_bill_without_payment_ledger_is_not_judged(self):
		bill = self.bill()
		frappe.db.delete("Payment Ledger Entry", {"against_voucher_no": bill.name})
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.share, row.reversal, row.state), (None, None, None, None))
		self.assertEqual(self.items("V1", bill), [])
		self.assertIn("cannot be worked out", rule37.why(row))

	def test_quarterly_filer_is_due_in_the_quarter_end(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": "062026",
			 "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		bill = self.bill(claimed_in="062026")
		self.assertEqual(
			self.found(bill).period_due, "032027"
		)  # day 180 in the Oct-Dec quarter: the next one

	def test_due_period_is_never_before_the_claim(self):
		"""Final review M9 (minor): a bill claimed late is reversed in its claim period at the earliest."""
		bill = self.bill(claimed_in="122026")
		self.assertEqual(self.found(bill).period_due, "122026")

	def test_an_unallocated_payment_is_applied_to_the_oldest_bills_first(self):
		"""Final review M9 3: a payment (or journal entry) to the supplier allocated to no bill pays its bills oldest
		first; only what was paid by day 180 counts for the reversal, a later one lowers what is unpaid today."""
		older, bill = self.bill(invoice_date="2026-04-05"), self.bill()
		self.only(older, bill)
		advance = self.advance(bill, 118, "2026-06-01")
		self.assertIsNone(self.found(older))  # the advance paid the older bill
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.state), (118, "due"))
		on_account = self.journal_payment(bill, 100, "2026-08-01", against_bill=False)
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.unpaid_today), (18, 18))
		self.assertIn(on_account.name, rule37.why(row))
		late = self.advance(bill, 18, "2026-11-01")  # after day 180: what is owed today only
		row = self.found(bill)
		self.assertEqual((row.unpaid, row.unpaid_today, row.state), (18, 0, "due"))
		self.assertNotIn(late.name, rule37.why(row).split("unpaid today")[0])
		self.assertTrue(advance.name)

	def test_a_payment_counts_on_its_own_date(self):
		"""Final review M9 4: a payment made before day 180 and reconciled later counts on the payment's date, not
		on the date its reconciliation took effect in the payment ledger."""
		bill = self.bill()
		payment = self.pay(bill, 118, "2026-06-01")
		frappe.db.sql("update `tabPayment Ledger Entry` set posting_date = '2026-11-20' where voucher_no = %s",
					  payment.name)  # fmt: skip
		self.assertIsNone(self.found(bill))

	def test_debit_note_and_journal_payment_settle_the_bill(self):
		"""Final review M9 8: a debit note and a journal entry against the bill count as paid; a payment cancelled
		before day 180 does not."""
		noted, journaled, cancelled = self.bill(), self.bill(), self.bill()
		self.make_pi(is_return=1, return_against=noted.name, qty=-1, posting_date="2026-06-01", set_posting_time=1,
					 bill_date="2026-06-01")  # fmt: skip
		self.journal_payment(journaled, 118, "2026-06-01")
		self.pay(cancelled, 118, "2026-06-01").cancel()
		self.assertIsNone(self.found(noted))
		self.assertIsNone(self.found(journaled))
		self.assertEqual(self.found(cancelled).unpaid, 118)

	def test_due_before_the_start_period_is_not_listed(self):
		bill = self.bill(invoice_date="2025-09-01", claimed_in="092025")  # day 180: Feb 2026
		self.assertIsNone(self.found(bill))

	def test_the_due_count_is_the_views_due_rows(self):
		"""M12 Task 1: reversals due per GSTIN and period, counted from the reversal issues already worked out (no
		view run): the view's due rows — a bill due, one booked in draft, a Rules 42 / 43 row in draft — and not a
		booked one."""
		due, drafted, booked = self.bill(), self.bill(), self.bill()
		self.booked(drafted, status="Draft")
		self.booked(booked)
		frappe.get_doc(
			{"doctype": DOCTYPE, "rule": "Rule 42", "gstin": COMPANY_GSTIN, "period": "122026", "due_period": "112026",
			 "cgst": 1, "sgst": 1, "journal_entry": journal().name, "status": "Draft"}
		).insert(ignore_permissions=True)  # fmt: skip
		found = [*rule37.issues(None, TODAY), *rule37a.issues(None, TODAY), *rule42.issues(None, TODAY)]
		rows = view.reversals(today=TODAY)["rows"]
		expected = Counter((r["gstin"], r["period_due"]) for r in rows if r["state"] == "due")
		self.assertEqual(view.due_counts(found, [COMPANY_GSTIN]), dict(expected))
		self.assertEqual(expected[(COMPANY_GSTIN, "112026")], 3)
		self.assertTrue(all(i["reversal_due"] for i in found if i["code"] == "V1"))
		self.assertIn(due.name, {r["reference_name"] for r in rows if r["state"] == "due"})


class TestReclaimable(Rule37Case):
	def test_reclaimable_by_financial_year_including_last_year(self):
		"""Round 6, owner point 3: reversals made for last year (or any period) that can be claimed back, by year."""
		old = self.bill(invoice_date="2025-08-01", claimed_in="082025")  # reversed for February 2026: last year
		self.booked(old, due_period="022026", period="032026")
		self.pay(old, 118, "2026-06-01")
		new = self.bill()
		self.booked(new)  # reversed for November 2026
		self.pay(new, 118, "2026-12-01")
		kept = self.bill()
		self.booked(kept)  # still unpaid: not reclaimable
		result = view.reversals(today=TODAY)
		self.assertEqual(
			result["reclaimable"],
			{"count": 2, "amount": 36.0, "by_fy": [{"fy": "2025-2026", "count": 1, "amount": 18.0},
												   {"fy": "2026-2027", "count": 1, "amount": 18.0}]},
		)  # fmt: skip
		# every row of the GSTIN / rule filter, whatever the state filter (as counts)
		self.assertEqual(view.reversals(state="due", today=TODAY)["reclaimable"]["count"], 2)
		self.assertEqual(view.reversals(rule="Rule 37A", today=TODAY)["reclaimable"]["count"], 0)
