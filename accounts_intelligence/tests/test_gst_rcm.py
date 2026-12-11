"""Tests for L2: reverse-charge credit filed (4A(3)) never ahead of reverse-charge tax filed (3.1(d)), summed from
the start period; and a reverse-charge bill claimed before the period its tax is paid in."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst.liability import rcm
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import LiabilityCase
from accounts_intelligence.tests.test_gst_tieout import retsum


def filed(isrc=(0, 0, 0, 0), rcm_tax=(0, 0, 0, 0)):
	data = retsum(isrc=isrc, full=True)
	data["sup_details"]["isup_rev"] = {"txval": 100, **dict(zip(("iamt", "camt", "samt", "csamt"), rcm_tax, strict=True))}
	return data


class TestRCM(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "102026")

	def l2(self):
		return [i for i in rcm.issues(COMPANY_GSTIN) if i["code"] == "L2"]

	def test_credit_ahead_of_tax_paid_to_date(self):
		self.file_3b("102026", filing_date="2026-11-20")
		self.store(filed(isrc=(0, 9, 9, 0), rcm_tax=(0, 9, 9, 0)), "102026")
		self.file_3b("112026")
		self.store(filed(isrc=(0, 5, 5, 0)), "112026")
		[item] = self.l2()
		self.assertEqual((item["period"], item["area"], item["severity"], item["section"]),
						 ("112026", "liability", "red", "earlier"))  # fmt: skip
		self.assertEqual(item["amounts"], {"igst": 0, "cgst": 5, "sgst": 5, "cess": 0})
		self.assertEqual((item["credit"]["cgst"], item["paid"]["cgst"]), (14, 9))
		self.assertIn("4A(3)", item["message"])

	def test_import_of_services_credit_counts_against_reverse_charge_tax(self):
		"""Final review M8 6: IGST on imported services is paid under reverse charge in 3.1(d) and its credit taken in
		4A(2): the credit compared is 4A(2) + 4A(3)."""
		self.file_3b("102026", filing_date="2026-11-20")
		data = filed(rcm_tax=(18, 0, 0, 0))
		data["itc_elg"]["itc_avl"][1].update(iamt=50)  # 4A(2) IMPS
		self.store(data, "102026")
		[item] = self.l2()
		self.assertEqual(
			(item["period"], item["amounts"]), ("102026", {"igst": 32, "cgst": 0, "sgst": 0, "cess": 0})
		)
		self.assertIn("4A(2)", item["message"])

	def test_tax_paid_earlier_covers_credit_taken_later(self):
		self.file_3b("102026", filing_date="2026-11-20")
		self.store(filed(rcm_tax=(0, 9, 9, 0)), "102026")
		self.file_3b("112026")
		self.store(filed(isrc=(0, 9, 9, 0)), "112026")
		self.assertEqual(self.l2(), [])

	def test_running_sums_stop_at_a_return_that_cannot_be_read(self):
		self.file_3b("102026", filing_date="2026-11-20")
		data = filed(rcm_tax=(0, 9, 9, 0))
		data["sup_details"]["isup_rev"] = "unreadable"
		self.store(data, "102026")
		self.file_3b("112026")
		self.store(filed(isrc=(0, 9, 9, 0)), "112026")
		self.assertEqual(self.l2(), [])  # October's 3.1(d) is not known: nothing after it is judged

	def test_bill_claimed_before_its_tax_is_paid(self):
		bill = self.make_pi(supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1,
							posting_date="2026-11-10", set_posting_time=1)  # fmt: skip
		bill.db_set({"ai_itc_status": "Claimed", "ai_itc_claimed_in": "102026"})
		[item] = [i for i in self.l2() if i["reference_name"] == bill.name]
		self.assertEqual((item["period"], item["bill"], item["section"]), ("102026", bill.name, "current"))
		self.assertEqual(item["amounts"]["cgst"], 9)
		bill.db_set("ai_itc_claimed_in", "112026")
		self.assertEqual([i for i in self.l2() if i["reference_name"] == bill.name], [])
