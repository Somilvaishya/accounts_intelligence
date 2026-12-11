"""The company's own GSTINs: only those of the company's PAN count; others on its addresses are a setup warning."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase


def _company_address(gstin: str) -> str:
	address = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": f"AI test {gstin}",
			"address_type": "Billing",
			"address_line1": "1 Test Road",
			"city": "Surat",
			"state": "Gujarat",
			"pincode": "395003",
			"country": "India",
			"gstin": gstin,
			"gst_category": "Registered Regular",
			"is_your_company_address": 1,
			"links": [{"link_doctype": "Company", "link_name": COMPANY}],
		}
	)
	address.flags.ignore_validate = True
	address.insert(ignore_permissions=True)
	return address.name


class TestCompanyGstins(GSTTestCase):
	def setUp(self):
		for name in frappe.get_all("Address", filters={"address_title": ["like", "AI test %"]}, pluck="name"):
			frappe.delete_doc("Address", name, force=True, ignore_permissions=True)

	def test_gstin_of_another_pan_is_not_the_companys(self):
		_company_address(SUPPLIER_GSTIN)
		self.assertIn(COMPANY_GSTIN, gst.company_gstins(COMPANY))
		self.assertNotIn(SUPPLIER_GSTIN, gst.company_gstins(COMPANY))
		self.assertEqual(
			[(row["gstin"], row["pan"]) for row in gst.foreign_gstins(COMPANY)],
			[(SUPPLIER_GSTIN, SUPPLIER_GSTIN[2:12])],
		)

	def test_no_foreign_gstins_by_default(self):
		self.assertEqual(gst.foreign_gstins(COMPANY), [])

	def test_without_a_pan_every_address_gstin_counts(self):
		_company_address(SUPPLIER_GSTIN)
		frappe.db.set_value("Company", COMPANY, "pan", None)
		self.assertIn(SUPPLIER_GSTIN, gst.company_gstins(COMPANY))
		self.assertEqual(gst.foreign_gstins(COMPANY), [])
