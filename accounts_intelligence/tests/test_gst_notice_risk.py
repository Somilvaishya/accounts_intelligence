"""Tests for the DRC-01B / DRC-01C notice risk (P2-6): rule 88C (GSTR-1 tax over GSTR-3B 3.1 + 3.1.1 tax) and rule 88D
(GSTR-3B 4(A) ITC over GSTR-2B ITC) against the thresholds the Council recommended (one constant, the notifications
cited): red past both the amount and the percentage, amber within 10% of both, nothing below."""

import json

import frappe

from accounts_intelligence.gst import notice_risk, tieout
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import NOV, PERIOD, LiabilityCase

INWARD = "GST Inward Supply"
LAKH = 100_000


def H(cgst=0, sgst=0, igst=0, cess=0) -> dict:
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class TestThresholds(LiabilityCase):
	def test_one_constant_with_the_notifications_cited(self):
		self.assertEqual((notice_risk.THRESHOLDS["amount"], notice_risk.THRESHOLDS["percent"]), (25 * LAKH, 20))
		for cited in ("88C", "88D", "26/2022", "38/2023"):
			self.assertIn(cited, notice_risk.THRESHOLDS["basis"])

	def test_red_past_both_amber_within_ten_percent_of_both_else_nothing(self):
		judge = notice_risk.judge
		self.assertEqual(judge(26 * LAKH, 100 * LAKH), "red")  # 26 lakh and 26%
		self.assertIsNone(judge(26 * LAKH, 200 * LAKH))  # 26 lakh but 13%
		self.assertIsNone(judge(10 * LAKH, 10 * LAKH))  # 100% but 10 lakh
		self.assertEqual(judge(23 * LAKH, 100 * LAKH), "amber")  # 23 lakh (>= 22.5) and 23%
		self.assertEqual(judge(26 * LAKH, 135 * LAKH), "amber")  # 26 lakh and 19.3% (>= 18)
		self.assertIsNone(judge(22 * LAKH, 100 * LAKH))
		self.assertIsNone(judge(-30 * LAKH, 10 * LAKH))
		self.assertEqual(judge(30 * LAKH, 0), "red")  # nothing on the other side: every rupee over


class TestNoticeRisk(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)

	def gstr1_filed(self, heads, period=PERIOD):
		"""GSTR-1's filed tax kept on its record (a sale of the period may have made the record already)."""
		name = gstr1.name_of(COMPANY_GSTIN, period)
		if not frappe.db.exists(gstr3b.DOCTYPE, name):
			frappe.get_doc({"doctype": gstr3b.DOCTYPE, "gstin": COMPANY_GSTIN, "return_type": gstr1.RETURN_TYPE,
							"period": period}).insert(ignore_permissions=True)  # fmt: skip
		frappe.db.set_value(gstr3b.DOCTYPE, name, "filed", json.dumps(heads))

	def filed_3b(self, table4=None):
		self.sale(posting_date=NOV)  # 3.1(a): CGST 9, SGST 9
		self.file_3b()
		data = self.filed_from_books()
		if table4:
			data["itc_elg"] = tieout.to_gstn(table4)["itc_elg"]
		self.store(data)

	def items(self, code):
		return [i for i in notice_risk.issues(COMPANY_GSTIN) if i["code"] == code and i["period"] == PERIOD]

	def test_drc_01b_past_the_threshold_is_n1_red(self):
		self.filed_3b()
		self.gstr1_filed(H(15 * LAKH, 15 * LAKH))
		[n1] = self.items("N1")
		self.assertEqual((n1["severity"], n1["area"]), ("red", "liability"))
		self.assertAlmostEqual(n1["excess"], 30 * LAKH - 18, places=2)
		self.assertIn("Rule 88C", n1["message"])
		self.assertIn("DRC-03", n1["action"])

	def test_drc_01b_near_the_threshold_is_amber_and_below_is_nothing(self):
		self.filed_3b()
		self.gstr1_filed(H(11.5 * LAKH, 11.5 * LAKH))
		[n1] = self.items("N1")
		self.assertEqual(n1["severity"], "amber")
		self.gstr1_filed(H(5 * LAKH, 5 * LAKH))
		self.assertEqual(self.items("N1"), [])

	def test_drc_01c_itc_over_gstr_2b_past_the_threshold_is_n2(self):
		from india_compliance.gst_india.doctype.purchase_reconciliation_tool.test_purchase_reconciliation_tool import (
			create_gst_inward_supply,
		)

		self.filed_3b({"4A": {"OTH": H(15 * LAKH, 15 * LAKH)}})
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": PERIOD}).insert(ignore_permissions=True)  # fmt: skip
		create_gst_inward_supply(company_gstin=COMPANY_GSTIN, bill_no="N2-1", bill_date=NOV, return_period_2b=PERIOD,
								 is_downloaded_from_2b=1, itc_availability="Yes",
								 items=[{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9}])  # fmt: skip
		[n2] = self.items("N2")
		self.assertEqual(n2["severity"], "red")
		self.assertAlmostEqual(n2["excess"], 30 * LAKH - 18, places=2)
		self.assertIn("Rule 88D", n2["message"])

	def test_drc_01c_not_judged_while_gstr_2b_is_not_downloaded(self):
		self.filed_3b({"4A": {"OTH": H(15 * LAKH, 15 * LAKH)}})
		self.assertEqual(self.items("N2"), [])
