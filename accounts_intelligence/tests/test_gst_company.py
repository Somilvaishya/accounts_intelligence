"""The company's own GSTINs: only those of the company's PAN count; others on its addresses are a setup warning."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase


def _company_address(gstin: str) -> str:
	address = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": "AI test other PAN",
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

	def test_without_a_pan_no_gstin_counts(self):
		"""Owner 2026-12-12: show only GSTINs carrying the PAN of the Company doctype. Without a PAN on the company,
		no GSTIN is the company's (none is guessed), and boot says the PAN is missing."""
		from accounts_intelligence.gst import views

		_company_address(SUPPLIER_GSTIN)
		frappe.db.set_value("Company", COMPANY, "pan", None)
		self.assertEqual(gst.company_gstins(COMPANY), [])
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		boot = views.boot()
		self.assertEqual(boot["gstins"], [])
		self.assertTrue(boot["pan_missing"])

	def test_a_gstin_of_another_pan_is_never_shown(self):
		"""Owner 2026-12-12: the setup warning and D8 name the addresses to fix, never the other PAN's GSTIN."""
		from accounts_intelligence.gst import missing, views

		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		address = _company_address(SUPPLIER_GSTIN)
		self.assertFalse(views.boot()["pan_missing"])
		d8 = [i for i in missing.items() if i["code"] == "D8"]
		self.assertEqual(len(d8), 1)
		self.assertIsNone(d8[0]["gstin"])
		self.assertIn(address, d8[0]["message"])
		self.assertNotIn(SUPPLIER_GSTIN, frappe.as_json(d8))
		setup = views.overview()["setup"]
		self.assertEqual([row["addresses"] for row in setup], [[address]])
		self.assertNotIn(SUPPLIER_GSTIN, frappe.as_json(setup))
