"""Tests for the block on GST journal entries: a Journal Entry touching a GST account cannot be submitted or
cancelled in a locked (tied or explained) GSTR-3B period of its Company GSTIN — or of any company GSTIN when it has
none — while GST control is on; a Gap, Reopened or open period is free, and tying out again locks it again."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import tieout
from accounts_intelligence.gst.liability import block, ledger
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase
from accounts_intelligence.tests.test_gst_gstr3b import PERIOD, LiabilityCase
from accounts_intelligence.tests.test_gst_tieout import retsum

NOV = "2026-11-25"


class TestJournalBlock(LiabilityCase):
	def journal(self, posting_date=NOV, gst_accounts=True, submit=True, gstin=COMPANY_GSTIN):
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		if gst_accounts:
			out = {h: a for a, h in ledger.accounts(COMPANY, "Output").items()}["cgst"]
			inp = {h: a for a, h in ledger.accounts(COMPANY, "Input").items()}["cgst"]
		else:
			out, inp = f"Cash - {abbr}", f"GST Expense - {abbr}"
		doc = frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": gstin, "posting_date": posting_date,
			 "accounts": [{"account": out, "debit_in_account_currency": 5}, {"account": inp, "credit_in_account_currency": 5}]}
		)  # fmt: skip
		return doc.submit() if submit else doc

	def lock(self, data=None):
		self.file_3b()
		doc = tieout.store_filed(COMPANY_GSTIN, PERIOD, data or retsum(full=True))
		self.assertTrue(doc.locked)
		return doc

	def test_refused_in_a_locked_period_and_logged(self):
		self.lock()
		with self.assertRaises(frappe.ValidationError) as caught:
			self.journal()
		message = str(caught.exception)
		for text in (PERIOD, COMPANY_GSTIN, "25 Nov 2026", "Reopen the period first"):
			self.assertIn(text, message)
		log = frappe.get_last_doc("Accounts Intelligence GST Log")
		self.assertEqual((log.action, log.result, log.reference_doctype), ("Blocked", "Refused", "Journal Entry"))

	def test_the_gstins_credit_ledger_and_payable_accounts_are_gst_accounts_too(self):
		"""P1-4: the GSTIN's electronic credit ledger, unclaimed ITC and tax payable accounts (Accounts Intelligence
		Settings) are books ITC and set-off: a journal entry on one of them alone changes a locked return's books."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import ecl_rows, map_roles, role_row

		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		expense = role_row(COMPANY_GSTIN, account_roles.PENALTY, "All", "GST Penalty", "Indirect Expenses - _TIRC")
		map_roles(*ecl_rows(), expense)
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		ecl = next(iter(account_roles.itc_accounts(COMPANY_GSTIN)))
		self.lock()

		def journal(account):
			return frappe.get_doc(
				{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": NOV,
				 "accounts": [{"account": f"GST Expense - {abbr}", "debit_in_account_currency": 5},
							  {"account": account, "credit_in_account_currency": 5}]}
			)  # fmt: skip

		with self.assertRaisesRegex(frappe.ValidationError, "touches GST accounts"):
			journal(ecl).submit()
		journal(expense["account"]).submit()  # an expense role is not the return's books

	def test_cancel_in_a_locked_period_refused(self):
		entry = self.journal()
		self.lock()
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be cancelled"):
			frappe.get_doc("Journal Entry", entry.name).cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", entry.name, "docstatus"), 1)

	def test_allowed_without_gst_accounts_or_in_an_open_period(self):
		self.lock()
		self.journal(gst_accounts=False)
		self.journal(posting_date="2026-12-05")

	def test_gap_and_reopened_periods_are_free_and_a_re_tie_locks_again(self):
		self.file_3b()
		gap = tieout.store_filed(COMPANY_GSTIN, PERIOD, retsum(oth=(0, 9, 9, 0), full=True))
		self.assertEqual((gap.status, gap.locked), ("Gap", 0))
		self.journal()
		tieout.reopen(COMPANY_GSTIN, PERIOD)
		tieout.store_filed(COMPANY_GSTIN, PERIOD, retsum(full=True))
		# round 3, R8: new figures never lock a reopened period; locking it again does
		self.assertEqual(frappe.db.get_value(tieout.DOCTYPE, f"{COMPANY_GSTIN}-{PERIOD}", "locked"), 0)
		self.journal()
		tieout.relock(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(tieout.DOCTYPE, f"{COMPANY_GSTIN}-{PERIOD}", "locked"), 1)
		with self.assertRaises(frappe.ValidationError):
			self.journal()
		tieout.reopen(COMPANY_GSTIN, PERIOD)
		self.journal()  # Reopened: the block lifts
		tieout.relock(COMPANY_GSTIN, PERIOD)
		with self.assertRaises(frappe.ValidationError):
			self.journal()

	def test_control_off_allowed(self):
		self.lock()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.journal()

	def test_no_company_gstin_refused_when_any_gstin_is_locked(self):
		self.lock()
		draft = self.journal(submit=False, gstin=None)
		draft.name = "JV-TEST"
		with self.assertRaisesRegex(frappe.ValidationError, "set the Company GSTIN|Set the Company GSTIN"):
			block.before_submit(draft)
		entry = self.journal(posting_date="2026-12-05")
		entry.db_set({"company_gstin": None, "posting_date": NOV})  # an old entry without a GSTIN
		with self.assertRaisesRegex(frappe.ValidationError, "no Company GSTIN"):
			frappe.get_doc("Journal Entry", entry.name).cancel()


class TestJournalStale(GSTTestCase):
	"""Round 2 review, minors: a GST journal entry with no Company GSTIN changes the books of a return it cannot be
	told: every GSTIN's period is marked stale (as the lock block refuses it on any GSTIN's locked period)."""

	def test_a_gst_journal_entry_without_gstin_marks_every_gstin(self):
		from unittest.mock import patch

		from accounts_intelligence.gst import periods
		from accounts_intelligence.gst.liability import gstr3b

		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		other = "24AAAAA0000A1Z5"
		out = {h: a for a, h in ledger.accounts(COMPANY, "Output").items()}["cgst"]
		doc = frappe._dict(doctype="Journal Entry", company=COMPANY, company_gstin=None, posting_date=NOV,
						   is_opening="No", accounts=[{"account": out}])  # fmt: skip
		with patch.object(gst, "company_gstins", return_value=[COMPANY_GSTIN, other]), \
				patch.object(periods, "is_filed", return_value=True), patch("frappe.enqueue") as enqueue:  # fmt: skip
			gstr3b.mark_stale(doc)
		self.assertEqual({c.kwargs["gstin"] for c in enqueue.call_args_list}, {COMPANY_GSTIN, other})
		self.assertTrue(frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(other, PERIOD), "stale"))

	def test_one_gst_account_check(self):
		from accounts_intelligence.gst.liability import block, gstr3b

		self.assertIs(block._touches_gst, gstr3b._touches_gst)
