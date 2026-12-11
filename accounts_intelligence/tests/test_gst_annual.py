"""Tests for the annual return (GSTR-9) and the reconciliation statement (GSTR-9C) of one GSTIN and financial year:
every line built from what was filed (GSTR-1 as India Compliance stores it, GSTR-3B as the portal sent it), claimed
(the register), downloaded (GSTR-2B) or booked, with its source; a line whose source data is missing is None, never
0, and the year says what it is missing; the stored result is read, not worked out again on every read."""

import copy
import json
import os

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import tieout
from accounts_intelligence.gst.annual import DOCTYPE, year
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

FY = "2026-2027"
TODAY = "2026-12-12"
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
LINE_KEYS = {"key", "label", "taxable", "igst", "cgst", "sgst", "cess", "source", "manual"}
RESULT_KEYS = {"gstin", "fy", "computed_on", "tables", "gstr9c", "checks", "complete", "missing"}


def fixture(*path):
	with open(os.path.join(FIXTURES, *path)) as f:
		return json.load(f)


GSTR1 = fixture("gstr1", "filed.json")
GSTR3B = fixture("gstr3b", "full.json")


class AnnualCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.delete("Accounts Intelligence GST Return")
		frappe.db.delete(DOCTYPE)

	def tearDown(self):
		# update_json_for writes files to disk: delete them (the rows go with the rollback)
		for name in frappe.get_all("File", filters={"attached_to_doctype": "GST Return Log"}, pluck="name"):
			frappe.delete_doc("File", name, force=True, ignore_permissions=True)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def gstr1(self, period, data=GSTR1, preference="Monthly", status="Filed"):
		"""India Compliance's GSTR-1 log of the period, its filed data attached as it stores it."""
		log = frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": status, "filing_date": "2026-12-10",
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip
		if data is not None and status == "Filed":
			log.update_json_for("filed", copy.deepcopy(data))
		return log

	def gstr3b(self, period, data=GSTR3B, preference="Monthly", status="Filed"):
		"""India Compliance's GSTR-3B log of the period and the filed return as the portal sent it (GST Period)."""
		frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR3B", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": status, "filing_date": "2026-12-15",
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip
		if data is not None and status == "Filed":
			frappe.get_doc(
				{"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": period, "status": "Tied",
				 "source": "Portal", "filed_json": json.dumps(data)}
			).insert(ignore_permissions=True)  # fmt: skip

	def gstr2b(self, period):
		frappe.get_doc(
			{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": period}
		).insert(ignore_permissions=True)

	def compute(self, fy=FY, today=TODAY):
		return year.compute(COMPANY_GSTIN, fy, today=today)

	def line(self, result, table, key, part="tables"):
		found = [line for line in result[part][table] if line["key"] == key]
		self.assertEqual(len(found), 1, f"{table} {key}")
		return found[0]

	def values(self, result, table, key, part="tables"):
		line = self.line(result, table, key, part)
		return {c: line[c] for c in ("taxable", "igst", "cgst", "sgst", "cess")}

	def heads(self, taxable=None, igst=0.0, cgst=0.0, sgst=0.0, cess=0.0):
		return {"taxable": taxable, "igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class TestOutwardAndTaxPaid(AnnualCase):
	"""Task 1: Tables 4, 5 and 9."""

	def test_table_4_from_the_filed_gstr1_and_3_1_d(self):
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(set(result), RESULT_KEYS)
		for line in result["tables"]["4"]:
			self.assertEqual(set(line), LINE_KEYS, line["key"])
		self.assertEqual(self.values(result, "4", "4A"), self.heads(301000, 53820, 180, 180))
		self.assertEqual(self.values(result, "4", "4B"), self.heads(1000, 0, 90, 90))
		self.assertEqual(self.values(result, "4", "4C"), self.heads(700, 126))
		self.assertEqual(self.values(result, "4", "4D"), self.heads(300, 54))
		self.assertEqual(self.values(result, "4", "4E"), self.heads(200, 36))
		self.assertEqual(self.values(result, "4", "4F"), self.heads(200, 0, 18, 18))
		self.assertEqual(self.values(result, "4", "4G"), self.heads(1000, 0, 90, 90))
		self.assertEqual(self.line(result, "4", "4G")["source"], "GSTR-3B filed")
		self.assertEqual(self.line(result, "4", "4B")["source"], "GSTR-1 filed")
		self.assertEqual(self.values(result, "4", "4H"), self.heads(304400, 54036, 378, 378))
		self.assertEqual(self.values(result, "4", "4K"), self.heads(50, 0, 4.5, 4.5))
		self.assertEqual(self.values(result, "4", "4L"), self.heads(-20, 0, -1.8, -1.8))
		self.assertEqual(self.values(result, "4", "4M"), self.heads(-90, -12.6, -1.8, -1.8))
		self.assertEqual(self.values(result, "4", "4N"), self.heads(304310, 54023.4, 376.2, 376.2))
		self.assertFalse(any(line["manual"] for line in result["tables"]["4"]))

	def test_credit_notes_reduce_4_and_5_and_are_not_netted_into_4b(self):
		self.gstr1("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "4", "4B"), self.heads(1000, 0, 90, 90))
		# a credit note on a taxable supply goes to 4I, a debit note to 4J; one on a supply without tax to 5H
		self.assertEqual(self.values(result, "4", "4I"), self.heads(-170, -12.6, -9, -9))
		self.assertEqual(self.values(result, "4", "4J"), self.heads(50, 0, 4.5, 4.5))
		self.assertEqual(self.line(result, "5", "5H")["taxable"], -40)
		self.assertEqual(self.line(result, "5", "5I")["taxable"], 0)

	def test_table_5_and_turnover(self):
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		taxable = {line["key"]: line["taxable"] for line in result["tables"]["5"]}
		self.assertEqual(
			{k: taxable[k] for k in ("5A", "5B", "5C", "5D", "5E", "5F", "5G", "5H", "5I", "5J", "5K", "5L", "5M", "5N")},
			{"5A": 800, "5B": 400, "5C": 500, "5D": 10, "5E": 20, "5F": 30, "5G": 1760, "5H": -40, "5I": 0, "5J": 25,
			 "5K": 0, "5L": -15, "5M": 1745, "5N": 305055},
		)  # fmt: skip
		# Table 5 has a taxable value only
		self.assertIsNone(self.line(result, "5", "5A")["cgst"])

	def test_a_line_with_no_source_data_is_none_not_zero(self):
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "4", "4B"), dict.fromkeys(("taxable", "igst", "cgst", "sgst", "cess")))
		self.assertIsNone(self.line(result, "5", "5A")["taxable"])
		self.assertIsNone(self.line(result, "4", "4N")["cgst"])  # a total of a missing line is missing
		self.assertEqual(self.values(result, "4", "4G"), self.heads(1000, 0, 90, 90))
		self.assertFalse(result["complete"])
		self.assertTrue(any("GSTR-1" in m and "Nov 2026" in m for m in result["missing"]))

	def test_months_missing_are_listed_and_totals_still_shown(self):
		self.gstr1("112026")
		self.gstr1("102026", status="Not Filed")
		self.gstr1("092026", data=None)  # filed, its figures not downloaded
		result = self.compute()
		self.assertFalse(result["complete"])
		self.assertEqual(self.line(result, "4", "4B")["taxable"], 1000)  # what is here still shows
		text = "\n".join(result["missing"])
		self.assertIn("The year is not over", text)
		self.assertIn("GSTR-1 Oct 2026: not filed", text)
		self.assertIn("GSTR-1 Sep 2026: filed, its figures are not downloaded", text)
		self.assertIn("GSTR-1 Apr 2026: not filed", text)
		self.assertNotIn("GSTR-1 Nov 2026", text)
		self.assertNotIn("Dec 2026", text)  # the month is not over: "the year is not over" says it
		self.assertIn("GSTR-3B Nov 2026: not filed", text)

	def test_quarterly_filer_for_part_of_the_year(self):
		b2b_only = {"B2B Regular": copy.deepcopy(GSTR1["B2B Regular"])}
		self.gstr1("042026")  # monthly in the first quarter
		self.gstr1("072026", data=b2b_only, preference="Quarterly")  # IFF in the second
		self.gstr1("092026", preference="Quarterly")
		result = self.compute()
		self.assertEqual(self.line(result, "4", "4B")["taxable"], 3000)  # April, July's IFF and the quarter
		text = "\n".join(result["missing"])
		self.assertIn("GSTR-1 May 2026: not filed", text)
		self.assertIn("GSTR-1 Jun 2026: not filed", text)
		for month in ("Jul 2026", "Aug 2026", "Sep 2026"):
			self.assertNotIn(f"GSTR-1 {month}", text)

	def test_table_9_from_6_1_and_5_1(self):
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "9", "9-payable"), self.heads(None, 180, 900, 900))
		self.assertEqual(self.values(result, "9", "9-cash"), self.heads(None, 80, 310, 310))
		self.assertEqual(self.values(result, "9", "9-itc"), self.heads(None, 100, 590, 590))
		self.assertEqual(self.values(result, "9", "9-unpaid"), self.heads(None))
		self.assertEqual(self.values(result, "9", "9-interest-payable"), self.heads(None, 0, 12.5, 12.5))
		self.assertEqual(self.values(result, "9", "9-interest-paid"), self.heads(None, 0, 12.5, 12.5))
		self.assertEqual(self.values(result, "9", "9-late-fee-payable"), self.heads(None, 0, 125, 125))
		self.assertEqual(self.values(result, "9", "9-late-fee-paid"), self.heads(None, 0, 125, 125))
		self.assertEqual({line["source"] for line in result["tables"]["9"]}, {"GSTR-3B filed"})

	def test_table_9_none_when_6_1_cannot_be_read(self):
		broken = copy.deepcopy(GSTR3B)
		del broken["data"]["tx_pmt"]
		self.gstr3b("112026", data=broken)
		result = self.compute()
		self.assertIsNone(self.line(result, "9", "9-payable")["cgst"])
		self.assertTrue(any("6.1" in m and "Nov 2026" in m for m in result["missing"]))

	def test_stored_and_read_without_working_out_again(self):
		self.gstr1("112026")
		first = self.compute()
		self.assertTrue(first["computed_on"])
		self.assertTrue(frappe.db.exists(DOCTYPE, f"{COMPANY_GSTIN}-{FY}"))
		self.gstr1("102026")  # new filed data: the stored year does not change until worked out again
		read = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(self.line(read, "4", "4B")["taxable"], 1000)
		self.assertEqual(read["computed_on"], first["computed_on"])
		self.assertEqual(self.line(self.compute(), "4", "4B")["taxable"], 2000)

	def test_a_year_never_worked_out(self):
		result = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(set(result), RESULT_KEYS)
		self.assertIsNone(result["computed_on"])
		self.assertEqual((result["tables"], result["gstr9c"], result["checks"], result["complete"]), ({}, {}, [], False))
		self.assertTrue(result["missing"])
		self.assertFalse(frappe.db.exists(DOCTYPE, f"{COMPANY_GSTIN}-{FY}"))
