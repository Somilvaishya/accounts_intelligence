"""Tests for register corrections of a filed GSTR-3B period with a tie-out gap: the suggested claims and unclaims
that close the gap, applied through the chain checks."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, fix, register, tieout
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_tieout import retsum

PERIOD_DOC = "Accounts Intelligence GST Period"
ZERO = {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0}


class TestFix(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		# nothing claimed, no ITC journal entries, no filed records: each test builds its own gap
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus=1"""
		)
		frappe.db.delete(PERIOD_DOC)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def ready(self):
		bill = self.make_pi()  # CGST 9 + SGST 9
		doc = self.make_inward(
			bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		return bill, doc

	def claimed(self):
		bill, doc = self.ready()
		self.assertEqual(
			register.claim("Purchase Invoice", [bill.name], this_period())["claimed"], [bill.name]
		)
		return bill, doc

	def file(self, each, period=None):
		"""Filed 4A(5) of CGST and SGST each."""
		period = period or this_period()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA" + period}
		).insert(ignore_permissions=True)  # fmt: skip
		return tieout.store_filed(COMPANY_GSTIN, period, retsum(oth=(0, each, each, 0)))

	def test_claimed_bill_in_no_2b_is_unclaimed_and_the_period_ties(self):
		in_2b, _ = self.claimed()
		stray, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "is_downloaded_from_2b", 0)
		self.assertEqual(self.file(9).status, "Gap")

		found = api.fix_suggestion(COMPANY_GSTIN, this_period())
		self.assertEqual((found["status"], found["locked"]), ("Gap", False))
		self.assertEqual(found["gap"], {**ZERO, "cgst": -9, "sgst": -9})
		self.assertEqual([r["name"] for r in found["unclaim"]], [stray.name])
		self.assertEqual(found["claim"], [])
		self.assertEqual(found["residual"], ZERO)
		row = found["unclaim"][0]
		self.assertEqual((row["doctype"], row["cgst"], row["sgst"]), ("Purchase Invoice", 9, 9))
		self.assertEqual(row["reason"], f"Claimed in {this_period()} but in no GSTR-2B up to {this_period()}")
		self.assertTrue(in_2b)

		result = api.apply_fix(
			COMPANY_GSTIN,
			this_period(),
			frappe.as_json([{"doctype": "Purchase Invoice", "name": stray.name}]),
			"[]",
		)
		self.assertEqual(
			result,
			{"unclaimed": [stray.name], "claimed": [], "refused": {}, "status": "Tied", "applied": True},
		)
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", stray.name, "ai_itc_status"), gst.STATUS_UNCLAIMED
		)

		locked = api.fix_suggestion(COMPANY_GSTIN, this_period())
		self.assertEqual((locked["locked"], locked["unclaim"], locked["claim"]), (True, [], []))
		with self.assertRaisesRegex(frappe.ValidationError, "locked"):
			api.apply_fix(COMPANY_GSTIN, this_period(), "[]", "[]")

	def test_ready_bill_unclaimed_is_suggested_for_claim(self):
		self.claimed()
		ready, _ = self.ready()
		self.assertEqual(self.file(18).status, "Gap")
		found = fix.suggest(COMPANY_GSTIN, this_period())
		self.assertEqual(found["gap"], {**ZERO, "cgst": 9, "sgst": 9})
		self.assertIn(ready.name, [r["name"] for r in found["claim"]])
		self.assertEqual(len(found["claim"]), 1)
		self.assertEqual(found["claim"][0]["reason"], f"Ready for {this_period()} and unclaimed")
		self.assertEqual(found["residual"], ZERO)
		result = fix.apply(
			COMPANY_GSTIN, this_period(), [], [{"doctype": "Purchase Invoice", "name": ready.name}]
		)
		self.assertEqual((result["claimed"], result["status"]), ([ready.name], "Tied"))

	def test_apply_is_all_or_nothing(self):
		"""Final review 3: one refused bill and nothing is written: the other bill keeps its claim and the period
		its status."""
		self.claimed()
		stray, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "is_downloaded_from_2b", 0)
		self.assertEqual(self.file(9).status, "Gap")
		stuck = self.make_pi()  # no supplier document: its claim is refused
		result = api.apply_fix(
			COMPANY_GSTIN,
			this_period(),
			frappe.as_json([{"doctype": "Purchase Invoice", "name": stray.name}]),
			frappe.as_json([{"doctype": "Purchase Invoice", "name": stuck.name}]),
		)
		self.assertEqual(
			(
				result["unclaimed"],
				result["claimed"],
				list(result["refused"]),
				result["status"],
				result["applied"],
			),
			([], [], [stuck.name], "Gap", False),
		)
		self.assertIn("not matched", result["refused"][stuck.name])
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", stray.name, ["ai_itc_status", "ai_itc_claimed_in"]),
			(gst.STATUS_CLAIMED, this_period()),
		)
		record = frappe.db.get_value(
			PERIOD_DOC, tieout.name_of(COMPANY_GSTIN, this_period()), ["status", "locked"]
		)
		self.assertEqual(record, ("Gap", 0))

	def test_apply_needs_the_claim_roles(self):
		"""Final review 4: a correction claims and unclaims bills: the right to explain is not enough."""
		from accounts_intelligence.tests.test_gst_api import _user

		frappe.set_user(_user("ai-gst-explainer@example.com", ["Accounts Intelligence Manager"]))
		try:
			with self.assertRaises(frappe.PermissionError):
				api.apply_fix(COMPANY_GSTIN, this_period(), "[]", "[]")
		finally:
			frappe.set_user("Administrator")

	def test_a_bill_of_another_period_or_gstin_is_refused(self):
		bill, _ = self.ready()
		self.assertEqual(self.file(9).status, "Gap")
		result = fix.apply(
			COMPANY_GSTIN, this_period(), [{"doctype": "Purchase Invoice", "name": bill.name}], []
		)
		self.assertEqual(result["unclaimed"], [])
		self.assertIn("is not claimed in", result["refused"][bill.name])

	def test_no_filed_figures_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "no filed figures"):
			fix.suggest(COMPANY_GSTIN, this_period())

	def test_quarterly_filer_uses_the_quarter_end_period(self):
		"""Review focus 1: a mid-quarter month means the quarter's GSTR-3B."""
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
			 "return_period": "062026", "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.file(0, period="122026")
		self.assertEqual(fix.suggest(COMPANY_GSTIN, "102026")["period"], "122026")

	def test_foreign_gstin_refused(self):
		from accounts_intelligence.tests.gst_helpers import SUPPLIER_GSTIN

		for call in (
			lambda: api.fix_suggestion(SUPPLIER_GSTIN, this_period()),
			lambda: api.apply_fix(SUPPLIER_GSTIN, this_period(), "[]", "[]"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
				call()
