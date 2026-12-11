"""Tests for interest (section 50) and late fee (section 47) of a filed GSTR-3B, due against paid: every branch of
the late fee (nil, turnover caps, band from settings or Turnover Records, band missing), interest on cash tax,
6.1 unreadable (cannot compute, never zero), L3 / L4, D11, and the GSTR-1 late fee note."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import issues, missing
from accounts_intelligence.gst.liability import gstr3b, interest, retsum
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import PERIOD, LiabilityCase
from accounts_intelligence.tests.test_gst_retsum import fixture, heads


class TestLateFeeAndInterest(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", "")
		frappe.db.delete("Turnover Record", {"company": COMPANY})

	def band(self, value):
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", value)

	# pure ---------------------------------------------------------------------------------------
	def test_late_fee_per_day_and_caps(self):
		payable = heads(0, 9, 9)
		nil = heads()
		self.assertEqual(interest.late_fee_due(10, payable, None), (heads(0, 250, 250), None))  # band not needed
		self.assertEqual(interest.late_fee_due(40, payable, None)[0], heads(0, 1000, 1000))
		self.assertEqual(interest.late_fee_due(10, nil, None)[0], heads(0, 100, 100))  # ₹10 a day when nil
		self.assertEqual(interest.late_fee_due(100, nil, None)[0], heads(0, 250, 250))  # nil cap
		self.assertEqual(interest.late_fee_due(100, payable, "Up to 1.5 Cr")[0], heads(0, 1000, 1000))
		self.assertEqual(interest.late_fee_due(100, payable, "1.5 Cr to 5 Cr")[0], heads(0, 2500, 2500))
		self.assertEqual(interest.late_fee_due(100, payable, "Above 10 Cr")[0], heads(0, 2500, 2500))
		self.assertEqual(interest.late_fee_due(300, payable, "5 Cr to 10 Cr")[0], heads(0, 5000, 5000))
		due, why = interest.late_fee_due(41, payable, None)
		self.assertIsNone(due)
		self.assertEqual(why, interest.NO_BAND)
		self.assertIsNone(interest.late_fee_due(5, None, "Up to 1.5 Cr")[0])
		# nil under one Act only: IGST-only supplies leave CGST and SGST payable nil
		self.assertEqual(interest.late_fee_due(100, heads(500), None)[0], heads(0, 250, 250))

	def test_interest_on_cash_tax(self):
		filed = retsum.parse(fixture("full.json"))  # cash tax IGST 80, CGST 310, SGST 310; interest paid 0 / 12.5 / 12.5
		value = interest.interest_of(filed, 30)
		self.assertEqual(value["due"], heads(1.18, 4.59, 4.59))  # 18% a year for 30 days
		self.assertEqual(value["paid"], heads(0, 12.5, 12.5))
		self.assertEqual(value["state"], "short")  # IGST 1.18 unpaid
		self.assertEqual(interest.interest_of(filed, 0)["state"], "na")
		self.assertEqual(interest.interest_of(filed, None)["state"], "cannot compute")

	def test_unreadable_6_1_cannot_compute_never_zero(self):
		filed = retsum.parse(fixture("no_payment.json"))
		value = interest.interest_of(filed, 30)
		self.assertEqual((value["state"], value["due"], value["paid"]), ("cannot compute", None, None))
		self.assertIn("6.1", value["why"])
		self.band("Up to 1.5 Cr")
		fee = interest.late_fee_of(COMPANY_GSTIN, PERIOD, filed, 30)
		self.assertEqual((fee["state"], fee["paid"]), ("cannot compute", None))  # no 5.1 either
		self.assertIn("5.1 and 6.1", fee["why"])
		self.assertEqual(fee["due"], heads(0, 750, 750))  # 3.1 tax is not nil: ₹25 a day

	def test_turnover_records_give_the_band(self):
		self.assertIsNone(interest.band(COMPANY_GSTIN, PERIOD))
		for state in ("Gujarat", "Karnataka"):
			frappe.get_doc(
				{"doctype": "Turnover Record", "company": COMPANY, "gst_state": state, "from_date": "2025-04-01",
				 "to_date": "2026-03-31", "amount": 12_000_000}
			).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(interest.band(COMPANY_GSTIN, PERIOD), "1.5 Cr to 5 Cr")  # 2.4 crore in all
		self.assertIsNone(interest.band(COMPANY_GSTIN, "032026"))  # FY 2025-26 needs 2024-25's records
		self.band("Above 10 Cr")
		self.assertEqual(interest.band(COMPANY_GSTIN, PERIOD), "Above 10 Cr")  # the setting first

	def test_turnover_records_of_some_states_give_no_band(self):
		frappe.get_doc(
			{"doctype": "Turnover Record", "company": COMPANY, "gst_state": "Gujarat", "from_date": "2025-04-01",
			 "to_date": "2026-03-31", "amount": 1}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertIsNone(interest.band(COMPANY_GSTIN, PERIOD))  # Karnataka's turnover is not known

	# periods, L3, L4, D11 -----------------------------------------------------------------------
	def filed_late(self, filing_date, **kwargs):
		self.sale(posting_date="2026-11-10")
		self.file_3b(filing_date=filing_date)
		data = self.filed_from_books(**kwargs)
		self.store(data)
		return data

	def test_l3_interest_paid_short(self):
		self.sale(posting_date="2026-11-10")
		self.file_3b(filing_date="2027-01-19")  # 30 days late
		data = self.filed_from_books(late_fee={"cgst": 750, "sgst": 750})
		data["tx_pmt"]["pdcash"][0].update(cpd=100000, spd=100000)  # cash tax
		self.store(data)
		row = gstr3b.row_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(row["days_late"], 30)
		self.assertEqual(row["interest"]["due"]["cgst"], 1479.45)
		self.assertEqual((row["interest"]["state"], row["late_fee"]["state"]), ("short", "ok"))
		self.assertEqual(row["status"], "Differs")
		[item] = self.found("L3")
		self.assertEqual((item["area"], item["section"]), ("liability", "earlier"))
		self.assertEqual(item["amounts"], heads(0, 1479.45, 1479.45))
		self.assertEqual(self.found("L4"), [])

	def test_l4_late_fee_paid_short_with_band(self):
		self.band("Up to 1.5 Cr")
		self.filed_late("2027-02-08")  # 50 days late: ₹1,250 a head, capped at ₹1,000
		row = gstr3b.row_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(row["late_fee"]["due"], heads(0, 1000, 1000))
		[item] = self.found("L4")
		self.assertEqual(item["amounts"], heads(0, 1000, 1000))
		self.assertEqual(row["tables"]["5.1"]["books"]["cgst"], 1000 + row["interest"]["due"]["cgst"])

	def test_band_missing_is_d11_not_a_guess(self):
		self.filed_late("2027-02-08", late_fee={"cgst": 1000, "sgst": 1000})
		row = gstr3b.row_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual((row["late_fee"]["state"], row["late_fee"]["due"]), ("cannot compute", None))
		self.assertEqual(row["late_fee"]["why"], interest.NO_BAND)
		self.assertEqual(self.found("L4"), [])
		d11 = [i for i in missing.items(COMPANY_GSTIN, today="2027-02-25") if i["code"] == "D11"]
		self.assertEqual([(i["gstin"], i["period"]) for i in d11], [(COMPANY_GSTIN, PERIOD)])
		self.band("Up to 1.5 Cr")
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN, today="2027-02-25") if i["code"] == "D11"], [])
		self.assertEqual(gstr3b.row_of(COMPANY_GSTIN, PERIOD)["late_fee"]["state"], "ok")

	def test_late_by_40_days_or_less_needs_no_band(self):
		self.filed_late("2027-01-29", late_fee={"cgst": 1000, "sgst": 1000})  # 40 days
		self.assertEqual(gstr3b.row_of(COMPANY_GSTIN, PERIOD)["late_fee"]["state"], "ok")
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN, today="2027-02-25") if i["code"] == "D11"], [])

	def test_gstr1_filed_late_is_a_note_not_l4(self):
		self.sale(posting_date="2026-11-10")
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "company": COMPANY,
			 "return_period": PERIOD, "filing_status": "Filed", "filing_date": "2026-12-16",
			 "filing_preference": "Monthly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.file_3b()
		self.store(self.filed_from_books())
		fee = gstr3b.row_of(COMPANY_GSTIN, PERIOD)["late_fee"]
		self.assertEqual(fee["state"], "na")
		self.assertEqual((fee["gstr1"]["source"], fee["gstr1"]["days_late"]), ("GSTR-1", 5))
		self.assertEqual(fee["gstr1"]["due"], heads(0, 125, 125))
		self.assertIn("GSTR-1 112026 was filed 5 days late", fee["why"])
		self.assertEqual(self.found("L4"), [])

	def test_explaining_an_l3_keeps_it_listed_explained(self):
		self.test_l3_interest_paid_short()
		from accounts_intelligence.gst import api

		[item] = self.found("L3")
		api.explain("L3", item["reference_doctype"], item["reference_name"], "Other", "Extension notified late")
		[item] = self.found("L3")
		self.assertTrue(item["explained"])
		self.assertEqual(len([i for i in issues.items(COMPANY_GSTIN) if i["code"] == "L3"]), 1)
