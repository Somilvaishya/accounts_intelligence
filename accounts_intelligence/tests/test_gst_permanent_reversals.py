"""Tests for permanent reversals in GSTR-3B 4(B)(1) (P1-5, audit 2026-12-13; Circular 170/02/2022): a reversal under
section 17(5) or Rules 38 / 42 / 43 is permanent and goes to 4(B)(1) through India Compliance's only 4(B)(1) Reversal
Type ("As per rules 42 & 43 of CGST Rules"), the section named in the remark; "Others" is 4(B)(2), the reclaimable
reversals the portal carries to the ECRS. V5 lists the "Reversal Of ITC" journal entries a person booked as "Others"
for section 17(5) or Rule 38 in a GSTR-3B period still open, to re-label them."""

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import codes, issues, tieout
from accounts_intelligence.gst import reversal as rev
from accounts_intelligence.gst.reversal import relabel
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period


class TestPermanentReversals(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus in (0, 1)"""
		)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})

	def reversal(self, amount, remark, reason="Others", submit=True):
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		return create_itc_reversal_journal_entry(
			posting_date=getdate(), ineligibility_reason=reason, tax_amount=amount, company_gstin=COMPANY_GSTIN,
			user_remark=remark, do_not_submit=not submit,
		)  # fmt: skip

	def v5(self):
		return [i for i in relabel.issues(COMPANY_GSTIN) if i["code"] == "V5"]

	def test_each_rule_goes_to_its_4b_line(self):
		for rule in (rev.RULE_38, rev.RULE_42, rev.RULE_43, rev.RULE_17_5):
			self.assertEqual(rev.reason_of(rule), rev.REASON_RULES, rule)  # 4(B)(1): permanent
		for rule in (rev.RULE_37, rev.RULE_37A):
			self.assertEqual(rev.reason_of(rule), rev.REASON_OTHERS, rule)  # 4(B)(2): reclaimable
		# India Compliance's Reversal Type options, the same on 16.10 and version-16
		options = frappe.get_meta("Journal Entry").get_field("ineligibility_reason").options.split("\n")
		self.assertIn(rev.REASON_RULES, options)
		self.assertIn(rev.REASON_OTHERS, options)

	def test_a_17_5_reversal_with_the_4b1_type_is_read_as_4b1(self):
		self.reversal(3, "ITC reversal under section 17(5): staff lunch", reason=rev.REASON_RULES)
		self.reversal(2, "ITC reversal under Rule 37: unpaid bills")
		books = tieout.books(COMPANY_GSTIN, this_period())
		self.assertEqual((books["4B"]["RUL"]["cgst"], books["4B"]["OTH"]["cgst"]), (3, 2))
		self.assertEqual(self.v5(), [])

	def test_what_a_remark_names(self):
		for text, named in (
			("Blocked credit u/s 17(5) — car repair", rev.RULE_17_5), ("section 17 (5)(b)", rev.RULE_17_5),
			("Rule 38: 50% of the credit (bank)", rev.RULE_38), ("as per rule38", rev.RULE_38),
			("ITC reversal under Rule 37: PINV-0038", None), ("Rule 37A", None), ("", None), (None, None),
		):  # fmt: skip
			self.assertEqual(rev.permanent_named(text), named, text)

	def test_v5_lists_17_5_and_rule_38_reversals_booked_as_others_in_an_open_period(self):
		blocked = self.reversal(5, "ITC reversal u/s 17(5): staff welfare")
		bank = self.reversal(4, "Rule 38 - 50% of eligible credit", submit=False)
		self.reversal(2, "Rule 37 unpaid bills")  # temporary: rightly 4(B)(2)
		self.reversal(3, "Section 17(5) blocked", reason=rev.REASON_RULES)  # already 4(B)(1)
		found = {i["reference_name"]: i for i in self.v5()}
		self.assertEqual(set(found), {blocked.name, bank.name})
		item = found[blocked.name]
		self.assertEqual((item["severity"], item["area"], item["gstin"], item["period"]),
						 ("amber", "reversal", COMPANY_GSTIN, this_period()))  # fmt: skip
		self.assertEqual((item["reference_doctype"], item["document"]), ("Journal Entry", blocked.name))
		self.assertEqual((item["amounts"]["cgst"], item["amounts"]["sgst"]), (5, 5))
		for text in ("17(5)", "Others", "4(B)(2)", "4(B)(1)"):
			self.assertIn(text, item["message"])
		self.assertIn(rev.REASON_RULES, item["action"])
		self.assertIn("Cancel", item["action"])
		self.assertIn("Rule 38", found[bank.name]["message"])
		self.assertIn("before you submit", found[bank.name]["action"])
		self.assertIn(item, [i for i in issues.items(COMPANY_GSTIN) if i["code"] == "V5"])
		self.assertIn("V5", codes.TITLES)

	def test_v5_leaves_out_a_period_already_filed(self):
		"""Re-labelling cannot change a filed GSTR-3B: only reversals in a period still open are listed."""
		self.reversal(5, "17(5) blocked credit")
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": this_period(), "filing_status": "Filed", "acknowledgement_number": "AA1"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(self.v5(), [])

	def test_nothing_when_gst_control_is_off(self):
		self.reversal(5, "17(5) blocked credit")
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.assertEqual(self.v5(), [])
