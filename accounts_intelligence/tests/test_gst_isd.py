"""Tests for ISD (I1, I2): on an ISD registration of the company, the ITC of a month's bills against what ISD Distribution
Invoices distributed that month (I1 once the month is over); as a recipient, ISD credit in GSTR-2B with no ISD
Recipient Invoice (I2); nothing when the company neither distributes nor receives ISD credit."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api
from accounts_intelligence.gst.other import isd
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

ISD_GSTIN = "24AAQCA8719H2ZB"  # India Compliance's test ISD registration of the company
ISD_ADDRESS = "_Test ISD Distribution-Billing"
TODAY = "2026-12-12"


class TestIsd(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 0)
		# bills of earlier tests (one transaction per class) off the ISD registration
		frappe.db.sql("update `tabPurchase Invoice` set company_gstin = %s where company_gstin = %s", (COMPANY_GSTIN, ISD_GSTIN))
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("ISD Distribution Invoice")
		frappe.db.delete("ISD Source Item", {"parenttype": "ISD Distribution Invoice"})

	def received(self, posting_date="2026-05-10"):
		"""A bill of 100 + CGST 9 + SGST 9 on the ISD GSTIN."""
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1)
		frappe.db.set_value("Purchase Invoice", bill.name, "company_gstin", ISD_GSTIN)
		return bill

	def distributed(self, bill, cgst, sgst, posting_date="2026-05-25", credit_note=0):
		doc = frappe.get_doc(
			{"doctype": "ISD Distribution Invoice", "company": COMPANY, "company_gstin": ISD_GSTIN,
			 "party_gstin": COMPANY_GSTIN, "purchase_invoice": bill.name, "posting_date": posting_date,
			 "is_credit_note": credit_note, "docstatus": 1, "name": frappe.generate_hash(length=10)}
		)  # fmt: skip
		doc.db_insert()
		frappe.get_doc(
			{"doctype": "ISD Source Item", "parent": doc.name, "parenttype": "ISD Distribution Invoice",
			 "parentfield": "source_items", "distributed_cgst": cgst, "distributed_sgst": sgst, "total_cgst": 9,
			 "total_sgst": 9, "idx": 1}
		).db_insert()  # fmt: skip
		return doc

	def codes(self, code, today=TODAY):
		return [i for i in isd.issues(None, today) if i["code"] == code]

	def test_no_isd_is_not_applicable(self):
		"""Review Focus 3: no ISD registration and no ISD credit received: empty sides, no issue."""
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 1)
		self.received()
		self.assertEqual(isd.view(None, TODAY), {"distributor": [], "recipient": []})
		self.assertEqual(isd.issues(None, TODAY), [])
		self.assertEqual(isd.isd_gstins(), [])

	def test_i1_received_not_distributed_in_the_month(self):
		self.assertEqual(isd.isd_gstins(), [ISD_GSTIN])
		bill = self.received()
		self.distributed(bill, 5, 5)
		[row] = isd.view(ISD_GSTIN, TODAY)["distributor"]
		self.assertEqual((row["gstin"], row["period"]), (ISD_GSTIN, "052026"))
		self.assertEqual((row["received"]["cgst"], row["distributed"]["cgst"], row["difference"]["cgst"]), (9, 5, 4))
		[item] = self.codes("I1")
		self.assertEqual((item["area"], item["severity"], item["period"], item["gstin"]), ("isd", "red", "052026", ISD_GSTIN))
		self.assertEqual(item["amounts"]["sgst"], 4)
		self.assertEqual(self.codes("I1", today="2026-05-28"), [])  # the month is not over
		self.distributed(bill, 4, 4, posting_date="2026-05-30")
		self.assertEqual(self.codes("I1"), [])

	def test_distributed_next_month_leaves_the_month_red(self):
		"""Rule 39(1)(a): credit is distributed in the month it is received; a later distribution does not clear it."""
		bill = self.received()
		self.distributed(bill, 9, 9, posting_date="2026-06-02")
		self.assertEqual([i["period"] for i in self.codes("I1")], ["052026"])
		june = next(r for r in isd.view(ISD_GSTIN, TODAY)["distributor"] if r["period"] == "062026")
		self.assertEqual(june["difference"]["cgst"], -9)

	def inward(self, name_suffix, link=None, cgst=9, sgst=9):
		return frappe.get_doc(
			{"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "classification": "ISD",
			 "doc_type": "ISD Invoice", "supplier_gstin": "24AAQCA8719H3Z9", "bill_no": f"ISD-{name_suffix}",
			 "bill_date": "2026-05-20", "is_downloaded_from_2b": 1, "return_period_2b": "052026", "cgst": cgst,
			 "sgst": sgst, "igst": 0, "cess": 0, "link_doctype": "ISD Recipient Invoice" if link else None,
			 "link_name": link}
		).insert(ignore_permissions=True)  # fmt: skip

	def recipient_invoice(self, cgst=9, sgst=9):
		doc = frappe.get_doc(
			{"doctype": "ISD Recipient Invoice", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
			 "posting_date": "2026-05-20", "docstatus": 1, "name": frappe.generate_hash(length=10)}
		)  # fmt: skip
		doc.db_insert()
		for idx, (head, amount) in enumerate((("cgst", cgst), ("sgst", sgst)), 1):
			frappe.get_doc({"doctype": "ISD Tax Item", "parent": doc.name, "parenttype": "ISD Recipient Invoice",
							"parentfield": "taxes", "gst_tax_type": head, "tax_amount": amount, "idx": idx}).db_insert()  # fmt: skip
		return doc

	def test_i2_isd_credit_in_2b_with_no_recipient_invoice(self):
		missing = self.inward("1")
		booked = self.recipient_invoice()
		self.inward("2", link=booked.name)
		[row] = isd.view(COMPANY_GSTIN, TODAY)["recipient"]
		self.assertEqual((row["gstin"], row["period"], row["missing"]), (COMPANY_GSTIN, "052026", [missing.name]))
		self.assertEqual((row["in_2b"]["cgst"], row["booked"]["cgst"]), (18, 9))
		[item] = self.codes("I2")
		self.assertEqual((item["severity"], item["reference_name"], item["period"]), ("red", missing.name, "052026"))
		self.assertEqual(item["amounts"]["cgst"], 9)

	def test_api_roles(self):
		self.assertEqual(api.isd(COMPANY_GSTIN), {"distributor": [], "recipient": []})
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.isd()
		finally:
			frappe.set_user("Administrator")

	def test_an_isd_registration_files_no_gstr1_or_gstr3b(self):
		"""Round 3, R7: an input service distributor files GSTR-6, not GSTR-1 / GSTR-3B, and distributes its credit
		instead of claiming it: no return periods or statuses, no claims, no portal (GSTR-2B / IMS / returns) data
		items, no S / L / R issues and no close step but its own ISD area."""
		from accounts_intelligence.gst import bills, close, missing, pull, red, verdict, views
		from accounts_intelligence.gst.liability import gstr3b
		from accounts_intelligence.gst.sales import gstr1

		self.assertTrue(gst.is_isd(ISD_GSTIN))
		self.assertFalse(gst.is_isd(COMPANY_GSTIN))
		self.assertIn(ISD_GSTIN, gst.company_gstins(COMPANY))
		self.assertEqual(gst.return_gstins(ISD_GSTIN), [])
		self.assertIn(COMPANY_GSTIN, gst.return_gstins())
		self.assertNotIn(ISD_GSTIN, gst.return_gstins())
		for module in (gstr1, gstr3b):
			self.assertEqual(module.return_periods(ISD_GSTIN), [])
			self.assertEqual(module.periods_list(ISD_GSTIN), [])
		bill = self.received()
		self.assertFalse(bills.is_controlled("Purchase Invoice", bills.load("Purchase Invoice", [bill.name])[bill.name]))
		self.assertEqual(red.items(ISD_GSTIN), [])
		self.assertEqual(missing.items(ISD_GSTIN, today=TODAY), [])
		self.assertFalse([i for i in missing.items(today=TODAY) if i["gstin"] == ISD_GSTIN])
		self.distributed(bill, 5, 5)
		steps = close.steps(ISD_GSTIN, "052026")["steps"]
		self.assertEqual([s["key"] for s in steps], ["others"])
		self.assertEqual({a["key"] for a in close.next_actions(ISD_GSTIN)}, {"others"})
		self.assertNotIn(ISD_GSTIN, verdict.verdict()["summary"])
		self.assertIn("ISD", pull.pull(ISD_GSTIN)["skipped"])
		self.assertEqual([i["code"] for i in isd.issues(ISD_GSTIN, TODAY)], ["I1"])  # its own area stays
		flags = {g["gstin"]: g["isd"] for g in views.boot()["gstins"]}
		self.assertEqual((flags[ISD_GSTIN], flags[COMPANY_GSTIN]), (True, False))
