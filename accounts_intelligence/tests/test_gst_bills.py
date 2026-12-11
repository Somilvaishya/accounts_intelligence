"""Tests for bill classes (which chain a bill follows) and the ITC amount of each bill per tax head."""

import frappe
from frappe.tests import change_settings

from accounts_intelligence import gst
from accounts_intelligence.gst import bills
from accounts_intelligence.tests.gst_helpers import GSTTestCase


def _one(bill):
	return bills.load(bill.doctype, [bill.name])[bill.name]


class TestBills(GSTTestCase):
	def test_registered_in_state_is_rd_b2b_with_cgst_sgst(self):
		row = _one(self.make_pi())
		self.assertEqual(row.cls, bills.RD_B2B)
		self.assertEqual(row.row_3b, "OTH")
		self.assertEqual(row.itc, {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertTrue(bills.is_controlled("Purchase Invoice", row))

	def test_composition_supplier_is_no_itc(self):
		row = _one(self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0))
		self.assertEqual(row.cls, bills.NO_ITC)
		self.assertFalse(bills.is_controlled("Purchase Invoice", row))

	def test_unregistered_supplier_without_rcm_is_no_itc(self):
		row = _one(self.make_pi(supplier="_Test Unregistered Supplier", is_in_state=0))
		self.assertEqual(row.cls, bills.NO_ITC)

	def test_rcm_registered_is_rcm_registered_row_isrc(self):
		row = _one(self.make_pi(is_reverse_charge=1, is_in_state_rcm=1))
		self.assertEqual(row.cls, bills.RCM_REGISTERED)
		self.assertEqual(row.row_3b, "ISRC")
		self.assertEqual(row.itc, {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})

	def test_rcm_unregistered_is_rcm_unregistered(self):
		row = _one(
			self.make_pi(supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1)
		)
		self.assertEqual(row.cls, bills.RCM_UNREGISTERED)
		self.assertEqual(row.row_3b, "ISRC")

	@change_settings("GST Settings", {"enable_overseas_transactions": 1})
	def test_overseas_service_rcm_is_import_service_row_imps(self):
		row = _one(
			self.make_pi(
				supplier="_Test Foreign Supplier",
				item_code="_Test Service Item",
				is_reverse_charge=1,
				is_out_state_rcm=1,
			)
		)
		self.assertEqual(row.cls, bills.RCM_IMPORT_SERVICE)
		self.assertEqual(row.row_3b, "IMPS")
		self.assertEqual(row.itc["igst"], 18)

	def test_pos_restricted_is_not_claimable(self):
		pi = self.make_pi()
		frappe.db.set_value(
			"Purchase Invoice", pi.name, "ineligibility_reason", "ITC restricted due to PoS rules"
		)
		row = _one(pi)
		self.assertEqual(row.cls, bills.POS_RESTRICTED)
		self.assertNotIn(row.cls, bills.CLAIMABLE)

	def test_ineligible_item_excluded_from_itc(self):
		pi = self.make_pi()
		frappe.db.set_value("Purchase Invoice Item", pi.items[0].name, "is_ineligible_for_itc", 1)
		row = _one(pi)
		self.assertEqual(row.itc, {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})
		self.assertEqual(row.cls, bills.NO_ITC)

	def test_return_bill_amounts_negative(self):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		pi = self.make_pi()
		ret = make_return_doc("Purchase Invoice", pi.name)
		ret.insert()
		ret.submit()
		row = _one(ret)
		self.assertEqual(row.cls, bills.RD_B2B)
		self.assertEqual(row.itc, {"igst": 0, "cgst": -9, "sgst": -9, "cess": 0})
		self.assertEqual(row.return_against, pi.name)

	def test_other_company_not_controlled(self):
		row = _one(self.make_pi())
		row.company = "Some Other Company"
		self.assertFalse(bills.is_controlled("Purchase Invoice", row))

	def test_not_controlled_when_disabled(self):
		row = _one(self.make_pi())
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		try:
			self.assertFalse(bills.is_controlled("Purchase Invoice", row))
		finally:
			frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)

	def test_load_many_and_missing(self):
		a, b = self.make_pi(), self.make_pi()
		rows = bills.load("Purchase Invoice", [a.name, b.name, "NO-SUCH-BILL"])
		self.assertEqual(set(rows), {a.name, b.name})
		self.assertEqual(bills.load("Purchase Invoice", []), {})

	def test_isd_recipient_invoice_amounts_from_tax_table(self):
		row = frappe._dict(doctype="ISD Recipient Invoice", is_ineligible_for_itc=0)
		taxes = [
			frappe._dict(parent="X", gst_tax_type="igst", tax_amount=50),
			frappe._dict(parent="X", gst_tax_type="cess", tax_amount=2),
			frappe._dict(parent="X", gst_tax_type="cess_non_advol", tax_amount=1),
		]
		self.assertEqual(bills.isd_itc(row, taxes), {"igst": 50, "cgst": 0, "sgst": 0, "cess": 3})
		row.is_ineligible_for_itc = 1
		self.assertEqual(bills.isd_itc(row, taxes), {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})
		self.assertEqual(bills.classify("ISD Recipient Invoice", frappe._dict(itc={"igst": 50})), bills.ISD)
		self.assertEqual(bills.row_3b("ISD Recipient Invoice", frappe._dict()), "ISD")
		self.assertEqual(bills.row_3b("Bill of Entry", frappe._dict()), "IMPG")
		self.assertEqual(bills.classify("Bill of Entry", frappe._dict(itc={"igst": 18})), bills.IMPORTS)

	@change_settings("GST Settings", {"enable_overseas_transactions": 1})
	def test_bill_of_entry_is_imports_row_impg_with_igst(self):
		from india_compliance.gst_india.doctype.bill_of_entry.bill_of_entry import make_bill_of_entry

		pi = self.make_pi(supplier="_Test Foreign Supplier", is_in_state=0, is_out_state=0)
		boe = make_bill_of_entry(pi.name)
		boe.bill_of_entry_no = "BOE-" + pi.name
		boe.bill_of_entry_date = pi.posting_date
		boe.posting_date = pi.posting_date
		boe.save(ignore_permissions=True)
		boe.submit()
		row = _one(boe)
		self.assertEqual(row.cls, bills.IMPORTS)
		self.assertEqual(row.row_3b, "IMPG")
		self.assertEqual(row.itc["igst"], sum(i.igst_amount for i in boe.items))
		self.assertGreater(row.itc["igst"], 0)
