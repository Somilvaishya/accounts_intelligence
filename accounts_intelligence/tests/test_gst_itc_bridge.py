"""The ITC bridge (round 6, U10): the books' ITC of the bills posted in a month against the ITC claimed in that month's
GSTR-3B (Table 4(C) of the claim register), line by line — posted now and claimed in a later return, not claimed yet,
not claimable; posted earlier (or later) and claimed now; reversals and reclaims — ending at a nil difference, every
line opening its documents."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, breakup, bridge, tieout
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase
from accounts_intelligence.tests.test_gst_api import _user
from accounts_intelligence.tests.test_gst_breakup import Checks
from accounts_intelligence.tests.test_gst_reversal_register import journal

PERIOD = "082026"
AUG, JUL = "2026-08-10", "2026-07-10"
HEADS = ("igst", "cgst", "sgst", "cess")


class TestItcBridge(Checks, GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(tieout.DOCTYPE)

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def bill(self, posting_date=AUG, status=gst.STATUS_UNCLAIMED, claimed_in=None, **kwargs):
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1, bill_date=posting_date, **kwargs)
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": status, "ai_itc_claimed_in": claimed_in,
															"itc_claim_period": claimed_in or "Deferred"})  # fmt: skip
		return bill

	def drilled(self, line):
		entry = line["drill"]
		return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry.get("extra"))

	def test_bridge_ends_at_nil_and_every_line_opens_its_bills(self):
		both = self.bill(status=gst.STATUS_CLAIMED, claimed_in=PERIOD)
		later = self.bill(status=gst.STATUS_CLAIMED, claimed_in="092026")
		waiting = self.bill()
		blocked = self.bill(status=gst.STATUS_NOT_CLAIMABLE)
		earlier = self.bill(posting_date=JUL, status=gst.STATUS_CLAIMED, claimed_in=PERIOD)
		journal(amount=4.5, posting_date=AUG, submit=True)  # a reversal in 4(B)(2)

		result = bridge.work_out(COMPANY_GSTIN, PERIOD)
		self.assertEqual(set(result), {"gstin", "period", "by_posting", "by_claim", "lines", "difference", "drill"})
		self.assertEqual(result["by_claim"], {h: tieout.books(COMPANY_GSTIN, PERIOD)["4C"][h] for h in HEADS})
		made = {h: round(result["by_posting"][h] + sum(line["heads"][h] for line in result["lines"]), 2) for h in HEADS}
		self.assertEqual(made, result["by_claim"])
		self.assertEqual(result["difference"], dict.fromkeys(HEADS, 0.0))

		lines = {line["key"]: line for line in result["lines"]}
		self.assertEqual(
			list(lines),
			["claimed_later", "not_claimed", "not_claimable", "claimed_earlier", "outside", "posted_earlier",
			 "posted_later", "reversals", "reclaims"],
		)  # fmt: skip
		self.assertEqual(lines["reversals"]["heads"]["cgst"], -4.5)
		where = {}
		for key, line in lines.items():
			self.assertEqual(set(line), {"key", "label", "sign", "heads", "drill"})
			found = self.drilled(line)
			self.adds_up(found, line["heads"])
			for r in found["rows"]:
				where.setdefault(r["name"], set()).add(key)
		self.assertEqual(where[later.name], {"claimed_later"})
		self.assertEqual(where[waiting.name], {"not_claimed"})
		self.assertEqual(where[blocked.name], {"not_claimable"})
		self.assertEqual(where[earlier.name], {"posted_earlier"})
		self.assertNotIn(both.name, where)
		self.assertEqual(lines["claimed_later"]["sign"], "-")
		self.assertEqual(lines["posted_earlier"]["sign"], "+")
		self.adds_up(self.drilled({"drill": result["drill"]["by_posting"]}), result["by_posting"])
		self.adds_up(self.drilled({"drill": result["drill"]["by_claim"]}), result["by_claim"])

	def test_endpoint(self):
		self.bill(status=gst.STATUS_CLAIMED, claimed_in=PERIOD)
		clerk, nobody = _user("ai-gst-clerk@example.com", ["Accounts User"]), _user("ai-gst-nobody@example.com", ["Blogger"])
		frappe.set_user(clerk)
		result = api.itc_bridge(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["period"], PERIOD)
		with self.assertRaises(frappe.ValidationError):
			api.itc_bridge("29AAAAA0000A1Z5", PERIOD)
		with self.assertRaises(frappe.ValidationError):
			api.itc_bridge(COMPANY_GSTIN, "2026-08")
		frappe.set_user(nobody)
		self.assertRaises(frappe.PermissionError, api.itc_bridge, COMPANY_GSTIN, PERIOD)
