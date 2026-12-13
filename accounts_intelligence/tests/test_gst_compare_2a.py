"""Tests for the GSTR-2A list (round 6, U7): Compare kind "purchases_2a" lists every GSTR-2A document of the period
(by the supplier's return period) with its GSTR-2B, books and IMS status and the supplier's filing; a document in GSTR-2A
and not in GSTR-2B is "2a_only"."""

import frappe

from accounts_intelligence.gst import api, compare
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, SUPPLIER_GSTIN, log_2a
from accounts_intelligence.tests.test_gst_home import HomeCase, opened

ROW_KEYS = {"key", "gstin", "document", "date", "party", "party_gstin", "erp", "portal", "ims", "status", "ims_status",
			"match_rule", "mismatch_fields", "suggested_ims", "gap", "tone", "why", "auto", "autopilot_next",
			"supplier_filing"}  # fmt: skip


class TestGSTR2AList(HomeCase):
	def seed(self):
		self.both = self.bill(claimed=True, bill_no="BOTH-1")
		self.doc(self.both, is_downloaded_from_2a=1, gstr_1_filled=1, gstr_3b_filled=1, action="Accepted")
		self.late = self.bill(bill_no="LATE-1")
		self.doc(self.late, in_2b=False, is_downloaded_from_2a=1, gstr_1_filled=1, gstr_3b_filled=0)
		self.doc(self.bill(bill_no="ONLY2B-1"))  # in GSTR-2B, not from GSTR-2A: not listed
		other = self.bill(bill_no="OTHER-1")
		self.doc(other, in_2b=False, is_downloaded_from_2a=1, sup_return_period="012026")  # another month's GSTR-2A
		self.downloaded()

	def rows(self, **kwargs):
		return compare.compare("purchases_2a", COMPANY_GSTIN, self.period, view="all", **kwargs)

	def test_every_2a_document_with_its_2b_books_ims_and_filing(self):
		self.seed()
		result = self.rows()
		self.assertEqual(result["kind"], "purchases_2a")
		by = {r["document"]: r for r in result["rows"]}
		self.assertEqual(set(by), {"BOTH-1", "LATE-1"})
		for r in result["rows"]:
			self.assertEqual(set(r), ROW_KEYS)
		both, late = by["BOTH-1"], by["LATE-1"]
		self.assertEqual((both["status"], both["tone"], both["ims_status"]), ("matched", "ok", "accepted"))
		self.assertTrue(both["portal"]["in_2b"])
		self.assertEqual(both["erp"]["name"], self.both.name)
		self.assertEqual(both["supplier_filing"]["gstr1_filed"], True)
		self.assertEqual(both["supplier_filing"]["gstr3b_filed"], True)
		self.assertEqual((late["status"], late["tone"]), ("2a_only", "amber"))
		self.assertFalse(late["portal"]["in_2b"])
		self.assertEqual(late["erp"]["name"], self.late.name)
		self.assertIn("not in GSTR-2B", late["why"])
		self.assertEqual(late["supplier_filing"]["gstr3b_filed"], False)
		self.assertEqual(result["counts"]["by_status"], {"matched": 1, "2a_only": 1})

	def test_status_filter_gaps_and_grouping(self):
		self.seed()
		only = self.rows(status="2a_only")
		self.assertEqual([r["document"] for r in only["rows"]], ["LATE-1"])
		gaps = compare.compare("purchases_2a", COMPANY_GSTIN, self.period)
		self.assertEqual([r["document"] for r in gaps["rows"]], ["LATE-1"])
		grouped = self.rows(group_by="supplier")
		[group] = grouped["rows"]
		self.assertEqual((group["party_gstin"], group["documents"]), (SUPPLIER_GSTIN, 2))
		self.assertEqual(set(group["drill"]), {"erp", "portal"})
		with self.assertRaises(frappe.ValidationError):
			self.rows(status="nonsense")

	def test_portal_side_opens_the_2a_documents(self):
		self.seed()
		result = self.rows(group_by="supplier")
		drawer = opened(result["rows"][0]["drill"]["portal"])
		self.assertTrue(drawer["adds_up"])
		self.assertEqual(sorted(r["document_no"] for r in drawer["rows"]), ["BOTH-1", "LATE-1"])
		self.assertTrue(all(r["doctype"] == "GST Inward Supply" for r in drawer["rows"]))
		self.assertIn("GSTR-2A", drawer["title"])

	def test_note_says_when_gstr_2a_is_not_downloaded(self):
		self.seed()
		self.assertIn("GSTR-2A", self.rows()["note"])
		log_2a(self.period, frappe.utils.now_datetime())
		self.assertIsNone(self.rows()["note"])

	def test_endpoint(self):
		self.seed()
		result = api.compare("purchases_2a", COMPANY_GSTIN, self.period, view="all")
		self.assertEqual(len(result["rows"]), 2)
