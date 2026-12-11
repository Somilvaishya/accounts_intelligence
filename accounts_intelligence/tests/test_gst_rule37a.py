"""Tests for Rule 37A: a bill whose supplier has not filed GSTR-3B (GSTR-2A's flag) by 30 September after the year the
credit was availed in has its whole ITC reversed by 30 November (V3); a supplier filing later makes a booked reversal
"reclaim due"; without a GSTR-2A document the bill cannot be checked (a note, never a V3)."""

import frappe

from accounts_intelligence.gst.reversal import DOCTYPE, rule37a
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_rule37 import Rule37Case

TODAY = "2026-12-12"
MARCH = "2026-03-10"  # claimed in 032026: financial year 2025-26, supplier deadline 30 Sep 2026, reverse by 30 Nov 2026


class TestRule37A(Rule37Case):
	def setUp(self):
		super().setUp()
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})

	def march_bill(self, filed=0, from_2a=1, claimed_in="032026", downloaded_on="2026-10-05 10:00:00"):
		bill = self.bill(invoice_date=MARCH, claimed_in=claimed_in)
		self.make_inward(bill, is_downloaded_from_2a=from_2a, gstr_3b_filled=filed, sup_return_period="032026",
						 return_period_2b="032026", is_downloaded_from_2b=1)  # fmt: skip
		if from_2a and downloaded_on:
			frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR2a", "return_period": "032026"})
			frappe.get_doc(
				{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2a", "return_period": "032026",
				 "classification": "B2B", "last_updated_on": downloaded_on}
			).insert(ignore_permissions=True)  # fmt: skip
		return bill

	def found(self, bill, today=TODAY):
		return next((r for r in rule37a.work_out([COMPANY_GSTIN], today)[0] if r.name == bill.name), None)

	def items(self, bill, today=TODAY):
		return [i for i in rule37a.issues(COMPANY_GSTIN, today) if i["code"] == "V3" and i["reference_name"] == bill.name]

	def test_supplier_not_filed_is_v3_with_the_whole_itc(self):
		bill = self.march_bill()
		row = self.found(bill)
		self.assertEqual((row.year, row.period_due, row.state, row.supplier_filed), (2025, "102026", "due", False))
		self.assertEqual(row.reversal, {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		item = self.items(bill)[0]
		self.assertEqual((item["area"], item["period"], item["severity"]), ("reversal", "102026", "red"))  # past 30 Nov
		self.assertEqual(self.items(bill, today="2026-10-15")[0]["severity"], "amber")
		self.file("102026")
		self.assertEqual(self.items(bill, today="2026-11-25")[0]["severity"], "red")  # October filed without it
		self.assertIn("Rule 37A", rule37a.why(row))

	def test_judged_only_after_30_september(self):
		bill = self.march_bill()
		self.assertIsNone(self.found(bill, today="2026-09-30"))
		self.assertIsNotNone(self.found(bill, today="2026-10-01"))

	def test_year_is_the_year_the_credit_was_availed_in(self):
		# availed in 2026-27: the supplier has until 30 Sep 2027 (and only a GSTR-2A downloaded after it can say not filed)
		bill = self.march_bill(claimed_in="042026", downloaded_on="2027-10-01 09:00:00")
		self.assertIsNone(self.found(bill))
		self.assertEqual(self.found(bill, today="2027-10-01").period_due, "102027")

	def test_supplier_filed_is_nothing_and_a_booked_reversal_becomes_reclaim_due(self):
		filed = self.march_bill(filed=1)
		self.assertIsNone(self.found(filed))
		bill = self.march_bill()
		register = self.booked(bill, rule="Rule 37A", due_period="102026")
		self.assertEqual(self.found(bill).state, "booked")
		self.assertEqual(self.items(bill), [])
		frappe.db.set_value("GST Inward Supply", {"link_name": bill.name}, "gstr_3b_filled", 1)
		self.assertEqual(self.found(bill).state, "reclaim due")
		self.assertEqual(rule37a.sync([COMPANY_GSTIN], TODAY), 1)
		self.assertEqual(frappe.db.get_value(DOCTYPE, register.name, "status"), "Reclaim due")

	def test_reclaimed_while_the_supplier_has_not_filed_is_v3(self):
		bill = self.march_bill()
		self.booked(bill, rule="Rule 37A", status="Reclaimed", reclaim_period="122026")
		self.assertEqual(self.found(bill).state, "reclaimed")
		self.assertIn("reclaimed", self.items(bill)[0]["message"])

	def test_only_a_v3_not_reclaimed_is_a_reversal_due(self):
		"""M12 Task 1: the group's reversals-due count takes the V3 of a bill due, not of one reclaimed."""
		due, reclaimed = self.march_bill(), self.march_bill()
		self.booked(reclaimed, rule="Rule 37A", status="Reclaimed", reclaim_period="122026")
		self.assertEqual(
			(self.items(due)[0].get("reversal_due"), self.items(reclaimed)[0].get("reversal_due")), (True, False)
		)

	def test_without_gstr_2a_it_cannot_be_checked(self):
		bill = self.march_bill(from_2a=0)
		self.assertIsNone(self.found(bill))
		self.assertEqual(self.items(bill), [])
		judged, unknown = rule37a.work_out([COMPANY_GSTIN], TODAY)
		self.assertIn(bill.name, [b.name for b in unknown])
		note = rule37a.notes([COMPANY_GSTIN], TODAY)[0]
		self.assertEqual((note["severity"], note["rule"], note["gstin"]), ("amber", "Rule 37A", COMPANY_GSTIN))
		self.assertIn(bill.name, note["bills"])
		self.assertIn("GSTR-2A", note["message"])

	def test_not_filed_counts_only_from_a_gstr_2a_downloaded_after_the_deadline(self):
		bill = self.march_bill(downloaded_on="2026-05-27 12:00:00")
		self.assertIsNone(self.found(bill))
		self.assertEqual(self.items(bill), [])
		unknown = next(b for b in rule37a.work_out([COMPANY_GSTIN], TODAY)[1] if b.name == bill.name)
		self.assertIn("download it again", rule37a.why(unknown))
		self.assertIn("downloaded before the 30 September deadline", rule37a.notes([COMPANY_GSTIN], TODAY)[0]["message"])
		filed = self.march_bill(filed=1, downloaded_on="2026-05-27 12:00:00")
		self.assertIsNone(self.found(filed))  # filed by then is filed: nothing to reverse
		self.assertNotIn(filed.name, [b.name for b in rule37a.work_out([COMPANY_GSTIN], TODAY)[1]])

	def test_quarterly_filer_is_due_in_the_july_september_quarter(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": "092026",
			 "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(self.found(self.march_bill()).period_due, "092026")
