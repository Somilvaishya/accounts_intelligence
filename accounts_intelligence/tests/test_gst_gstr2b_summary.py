"""Tests for GSTR-2B's own summary (itcsumm, kept by India Compliance in GST Return Log.raw_gov_data) against the GSTR-2B
documents downloaded (P2-4): one line per month, "2B documents = 2B summary", bucket by bucket; a difference is R17
(amber: documents missing from or extra in the download); no summary kept is not known, never a difference."""

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import breakup, gstr2b_summary
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

INWARD = "GST Inward Supply"
PERIOD = "102026"
EARLIER = "092026"


def H(cgst=0, sgst=0, igst=0, cess=0) -> dict:
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


def summary(nonrev=H(), credit=H(), imports=H(), rcm=H(), isd=H(), unavailable=H()):
	return {
		"itcavl": {"nonrevsup": nonrev, "othersup": credit, "imports": imports, "revsup": rcm, "isdsup": isd},
		"itcunavl": {"nonrevsup": unavailable},
	}


class TestGSTR2BSummary(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def keep(self, itcsumm, period=PERIOD):
		from india_compliance.gst_india.doctype.gst_return_log.gst_return_log import store_raw_return_data

		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": period}).insert(ignore_permissions=True)  # fmt: skip
		store_raw_return_data(COMPANY_GSTIN, "GSTR2b", period, {"gstin": COMPANY_GSTIN, "rtnprd": period,
																"itcsumm": itcsumm, "docdata": {}})  # fmt: skip

	def document(self, period=PERIOD, cgst=9, igst=0, **kwargs):
		from india_compliance.gst_india.doctype.purchase_reconciliation_tool.test_purchase_reconciliation_tool import (
			create_gst_inward_supply,
		)

		args = {"company_gstin": COMPANY_GSTIN, "bill_no": frappe.generate_hash(length=6), "bill_date": getdate(),
				"is_downloaded_from_2b": 1, "return_period_2b": period, "sup_return_period": period,
				"itc_availability": "Yes", "link_doctype": None, "link_name": None, "classification": "B2B",
				"doc_type": "Invoice",
				"items": [{"taxable_value": 100, "rate": 18, "cgst": cgst, "sgst": cgst, "igst": igst}]}  # fmt: skip
		args.update(kwargs)
		return create_gst_inward_supply(**args)

	def line(self, period=PERIOD):
		return gstr2b_summary.line(COMPANY_GSTIN, period)

	def r17(self, period=PERIOD):
		return [i for i in gstr2b_summary.issues(COMPANY_GSTIN) if i["code"] == "R17" and i["period"] == period]

	def test_documents_equal_the_summary_ties(self):
		self.document()
		self.document(cgst=4.5, classification="CDNR", doc_type="Credit Note")
		self.document(cgst=0, igst=180, classification="IMPG", doc_type="Bill of Entry")
		self.document(itc_availability="No", reason_itc_unavailability="Return filed post annual cut-off")
		self.keep(summary(nonrev=H(9, 9), credit=H(4.5, 4.5), imports=H(igst=180), unavailable=H(9, 9)))
		line = self.line()
		self.assertEqual(line["state"], "ties")
		self.assertEqual(line["label"], "GSTR-2B documents = GSTR-2B summary")
		buckets = {b["key"]: b for b in line["buckets"]}
		self.assertEqual(buckets["credit_notes"]["documents"], H(4.5, 4.5))
		self.assertEqual(buckets["imports"]["summary"], H(igst=180))
		self.assertEqual(self.r17(), [])

	def test_a_document_missing_from_the_download_is_r17(self):
		self.document()
		self.keep(summary(nonrev=H(18, 18)))
		line = self.line()
		self.assertEqual(line["state"], "differs")
		nonrev = next(b for b in line["buckets"] if b["key"] == "nonrev")
		self.assertEqual((nonrev["state"], nonrev["difference"]), ("differs", H(-9, -9)))
		[r17] = self.r17()
		self.assertEqual((r17["severity"], r17["area"], r17["amounts"]["cgst"]), ("amber", "itc", -9))
		self.assertIn("summary", r17["message"])
		self.assertIn("Download GSTR-2B", r17["action"])

	def test_an_amendment_counts_its_difference_from_the_original(self):
		original = self.document(period=EARLIER, bill_no="AM-1")
		self.document(classification="B2BA", bill_no="AM-1A", original_bill_no="AM-1", cgst=18,
					  supplier_gstin=original.supplier_gstin)  # fmt: skip
		self.keep(summary(nonrev=H(9, 9)))
		self.assertEqual(self.line()["state"], "ties")

	def test_no_summary_kept_is_not_known(self):
		self.document()
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": PERIOD}).insert(ignore_permissions=True)  # fmt: skip
		line = self.line()
		self.assertEqual(line["state"], "not_known")
		self.assertIn("summary", line["why"])
		self.assertEqual(self.r17(), [])

	def test_each_bucket_drills_to_its_documents(self):
		doc = self.document()
		self.keep(summary(nonrev=H(18, 18)))
		nonrev = next(b for b in self.line()["buckets"] if b["key"] == "nonrev")
		for side in ("documents", "summary"):
			entry = nonrev["drill"][side]
			opened = breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry.get("extra"))
			self.assertEqual(opened["total"]["cgst"], nonrev[side]["cgst"])
			self.assertEqual([r["name"] for r in opened["rows"]], [doc.name])
			for h in ("igst", "cgst", "sgst", "cess"):
				self.assertAlmostEqual(opened["rows_total"][h] + sum(x["heads"].get(h, 0) for x in opened["reconcile"]),
									   opened["total"][h], places=2)  # fmt: skip
