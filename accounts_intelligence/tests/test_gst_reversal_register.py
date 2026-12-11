"""Tests for the reversal register (Accounts Intelligence GST Reversal): its fields, the Purchase Invoice field
ai_itc_common, and the Journal Entry hooks that move a register row's status (Draft -> Reversed on submit, Reversed ->
Cancelled on cancel, a reclaim journal entry's submit -> Reclaimed and its cancel back to Reversed, a deleted draft
journal entry takes its Draft rows with it)."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import fields, reversal
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

FIELDS = {
	"rule", "gstin", "reference_doctype", "reference_name", "period", "due_period", "igst", "cgst", "sgst", "cess",
	"journal_entry", "status", "reclaim_period", "reclaim_journal_entry", "note",
}  # fmt: skip


def journal(voucher_type="Reversal Of ITC", amount=5, posting_date=None, submit=False, reason="Others"):
	"""A draft (or submitted) ITC reversal / reclaim journal entry of the test company: Input CGST and SGST against GST
	Expense."""
	from india_compliance.gst_india.utils import get_gst_accounts_by_type

	accounts = get_gst_accounts_by_type(COMPANY, "Input")
	reclaim = voucher_type == "Reclaim of ITC Reversal"
	expense = frappe.get_cached_value("Company", COMPANY, "default_gst_expense_account")
	doc = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"company": COMPANY,
			"company_gstin": COMPANY_GSTIN,
			"voucher_type": voucher_type,
			"ineligibility_reason": None if reclaim else reason,
			"posting_date": posting_date or frappe.utils.getdate(),
			"accounts": [
				{"account": expense, "cost_center": frappe.get_cached_value("Company", COMPANY, "cost_center"),
				 ("credit_in_account_currency" if reclaim else "debit_in_account_currency"): 2 * amount},
				{"account": accounts.cgst_account,
				 ("debit_in_account_currency" if reclaim else "credit_in_account_currency"): amount},
				{"account": accounts.sgst_account,
				 ("debit_in_account_currency" if reclaim else "credit_in_account_currency"): amount},
			],
		}
	).insert()  # fmt: skip
	return doc.submit() or doc if submit else doc


class RegisterCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(reversal.DOCTYPE)

	def row(self, entry, status="Draft", **values):
		return frappe.get_doc(
			{"doctype": reversal.DOCTYPE, "rule": "Rule 37", "gstin": COMPANY_GSTIN, "period": "122026",
			 "due_period": "112026", "cgst": 5, "sgst": 5, "journal_entry": entry.name, "status": status, **values}
		).insert(ignore_permissions=True)  # fmt: skip

	def status(self, row):
		return frappe.db.get_value(reversal.DOCTYPE, row.name, ["status", "reclaim_journal_entry", "reclaim_period"])


class TestRegister(RegisterCase):
	def test_doctype_fields_and_options(self):
		meta = frappe.get_meta(reversal.DOCTYPE)
		self.assertTrue(FIELDS <= {df.fieldname for df in meta.fields})
		self.assertEqual(meta.get_field("rule").options.split("\n"), ["Rule 37", "Rule 37A", "Rule 42", "Rule 43"])
		self.assertEqual(
			meta.get_field("status").options.split("\n"), ["Draft", "Reversed", "Reclaim due", "Reclaimed", "Cancelled"]
		)
		self.assertEqual(meta.get_field("journal_entry").options, "Journal Entry")
		self.assertEqual(meta.get_field("reclaim_journal_entry").options, "Journal Entry")
		self.assertEqual(meta.autoname, "hash")

	def test_common_credit_field_on_purchase_invoice(self):
		fields.setup()
		df = frappe.get_meta("Purchase Invoice", cached=False).get_field("ai_itc_common")
		self.assertIsNotNone(df)
		self.assertEqual((df.fieldtype, df.label), ("Check", "Common credit (Rules 42/43)"))
		self.assertEqual((df.allow_on_submit, df.no_copy), (1, 0))
		self.assertEqual(df.insert_after, "ai_itc_defer_note")
		for doctype in ("Bill of Entry", "ISD Recipient Invoice"):
			self.assertIsNone(frappe.get_meta(doctype, cached=False).get_field("ai_itc_common"))

	def test_reversal_journal_entry_moves_the_row(self):
		entry = journal()
		row = self.row(entry)
		entry.submit()
		self.assertEqual(self.status(row)[0], "Reversed")
		frappe.get_doc("Journal Entry", entry.name).cancel()
		self.assertEqual(self.status(row)[0], "Cancelled")

	def test_reclaim_journal_entry_moves_the_row_and_back(self):
		row = self.row(journal(submit=True), status="Reversed")
		reclaim = journal("Reclaim of ITC Reversal")
		frappe.db.set_value(reversal.DOCTYPE, row.name, {"reclaim_journal_entry": reclaim.name, "reclaim_period": "122026"})
		reclaim.submit()
		self.assertEqual(self.status(row), ("Reclaimed", reclaim.name, "122026"))
		frappe.get_doc("Journal Entry", reclaim.name).cancel()
		self.assertEqual(self.status(row), ("Reversed", None, None))

	def test_deleted_draft_takes_its_draft_rows(self):
		entry = journal()
		row = self.row(entry)
		reclaim = journal("Reclaim of ITC Reversal")
		booked = self.row(journal(submit=True), status="Reversed", reclaim_journal_entry=reclaim.name,
						  reclaim_period="122026")  # fmt: skip
		frappe.delete_doc("Journal Entry", entry.name)
		self.assertFalse(frappe.db.exists(reversal.DOCTYPE, row.name))
		frappe.delete_doc("Journal Entry", reclaim.name)
		self.assertEqual(self.status(booked), ("Reversed", None, None))

	def test_journal_entry_with_no_row_is_left_alone(self):
		entry = journal(submit=True)
		frappe.get_doc("Journal Entry", entry.name).cancel()
		self.assertEqual(frappe.db.count(reversal.DOCTYPE), 0)
