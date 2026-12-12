"""Tests for the sales block: a Sales Invoice (credit and debit notes too) whose posting date falls in a GSTR-1
period India Compliance shows as filed cannot be submitted, cancelled or changed in a GST-relevant way, from the
start period, while GST control is on; a quarterly filer's whole quarter is filed with its last month."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst.sales import block
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_einvoice import SalesCase

NOV = "2026-11-10"


class TestSalesBlock(SalesCase):
	def file(self, period="112026", preference="Monthly"):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "company": COMPANY,
			 "return_period": period, "filing_status": "Filed", "filing_date": "2026-12-10",
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip

	def draft(self, posting_date=NOV, **kwargs):
		return self.sale(posting_date=posting_date, do_not_submit=True, **kwargs)

	def submit(self, invoice):
		from unittest.mock import patch

		with patch("frappe.enqueue"):
			frappe.get_doc("Sales Invoice", invoice.name).submit()

	def test_submit_in_filed_period_refused_and_logged(self):
		self.file()
		invoice = self.draft()
		with self.assertRaises(frappe.ValidationError) as caught:
			self.submit(invoice)
		message = str(caught.exception)
		for text in (COMPANY_GSTIN, "112026", "10 Dec 2026", "current period"):
			self.assertIn(text, message)
		log = frappe.get_last_doc("Accounts Intelligence GST Log")
		self.assertEqual((log.action, log.result, log.reference_doctype), ("Blocked", "Refused", "Sales Invoice"))
		self.assertIn(invoice.name, log.message)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 0)

	def test_submit_in_unfiled_period_allowed(self):
		self.file("102026")
		invoice = self.draft()
		self.submit(invoice)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 1)

	def test_cancel_in_filed_period_refused(self):
		invoice = self.sale(posting_date=NOV)
		self.file()
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be cancelled"):
			self.cancel(invoice)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 1)

	def test_credit_note_in_filed_period_refused(self):
		invoice = self.sale(posting_date="2026-10-10")
		self.file()
		note = self.draft(is_return=1, return_against=invoice.name, qty=-1)
		with self.assertRaisesRegex(frappe.ValidationError, "112026"):
			self.submit(note)

	def test_control_off_allowed(self):
		self.file()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		invoice = self.draft()
		self.submit(invoice)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 1)

	def test_before_start_period_allowed(self):
		self.file()
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "122026")
		invoice = self.draft()
		self.submit(invoice)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 1)

	def test_quarterly_mid_quarter_month_refused(self):
		self.file("122026", preference="Quarterly")
		invoice = self.draft(posting_date="2026-10-20")
		with self.assertRaisesRegex(frappe.ValidationError, "122026"):
			self.submit(invoice)

	def test_quarterly_filer_month_whose_iff_is_filed_refuses_its_b2b_documents(self):
		"""Round 3, R9: India Compliance logs a quarterly filer's IFF as the month's GSTR-1 (GST Return Log GSTR1 of month
		1 or 2 of the quarter, filed through its GSTR-1 tool). The IFF carries the month's B2B documents: they cannot
		change; a B2C one goes in the quarter's GSTR-1, still open."""
		self.file("102026", preference="Quarterly")
		invoice = self.draft(posting_date="2026-10-20")  # _Test Registered Customer: B2B
		with self.assertRaisesRegex(frappe.ValidationError, "IFF 102026 of .* was filed on 10 Dec 2026"):
			self.submit(invoice)
		b2c = self.draft(posting_date="2026-10-20", customer="_Test Unregistered Customer")
		self.submit(b2c)
		self.assertEqual(frappe.db.get_value("Sales Invoice", b2c.name, "docstatus"), 1)
		november = self.draft(posting_date="2026-11-10")  # its IFF is not filed
		self.submit(november)
		self.assertEqual(frappe.db.get_value("Sales Invoice", november.name, "docstatus"), 1)

	def test_update_after_submit_refused_only_for_gst_fields(self):
		invoice = self.sale(posting_date=NOV)
		self.file()
		doc = frappe.get_doc("Sales Invoice", invoice.name)
		doc._doc_before_save = frappe.get_doc("Sales Invoice", invoice.name)
		doc.remarks = "a note"
		block.before_update_after_submit(doc)  # not GST-relevant: allowed
		doc.place_of_supply = "27-Maharashtra"
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be changed"):
			block.before_update_after_submit(doc)
		doc = frappe.get_doc("Sales Invoice", invoice.name)
		doc._doc_before_save = frappe.get_doc("Sales Invoice", invoice.name)
		doc.items[0].taxable_value = 50
		with self.assertRaises(frappe.ValidationError):
			block.before_update_after_submit(doc)
