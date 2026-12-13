"""Tests for the GSTR-1 table-wise comparison (round 6, U11): India Compliance's GSTR-1 books and filed data table by
table of the form — B2B and B2C (Others) inter / intra-state, exports and SEZ with / without tax, credit / debit notes,
Table 8's four rows — each with taxable value, tax per head and documents, filed − books, and a drill that adds up."""

import copy

import frappe

from accounts_intelligence.gst import api, breakup
from accounts_intelligence.gst.sales import gstr1, tables
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr1 import PERIOD, GSTR1TestCase

ENTRY_KEYS = {"key", "table", "label", "books", "filed", "difference", "state"}


def doc(number, pos="24-Gujarat", taxable=100.0, igst=0.0, cgst=9.0, sgst=9.0, **extra):
	return {"document_number": number, "document_date": "2026-11-10", "customer_gstin": "24AANFA2641L1ZF",
			"customer_name": "A Customer", "place_of_supply": pos, "total_taxable_value": taxable,
			"total_igst_amount": igst, "total_cgst_amount": cgst, "total_sgst_amount": sgst, "total_cess_amount": 0.0,
			**extra}  # fmt: skip


def data():
	"""India Compliance's GSTR-1 data shape ({subcategory: {key: row | [rows]}}) with one of each kind."""
	return {
		"B2B Regular": {"S-1": doc("S-1"), "S-2": doc("S-2", "29-Karnataka", igst=18.0, cgst=0, sgst=0)},
		"B2B Reverse Charge": {"S-3": doc("S-3", cgst=9, sgst=9)},
		"SEZ Without Payment of Tax": {"S-4": doc("S-4", "29-Karnataka", cgst=0, sgst=0)},
		"Export With Payment of Tax": {"S-5": doc("S-5", "96-Other Countries", igst=18.0, cgst=0, sgst=0)},
		"B2C (Others)": {"24-Gujarat - 18.0": [doc("", taxable=200, cgst=18, sgst=18)],
						 "27-Maharashtra - 18.0": [doc("", "27-Maharashtra", taxable=50, igst=9, cgst=0, sgst=0)]},
		"Nil-Rated, Exempted, Non-GST": {
			"Intra-State supplies to registered persons": [doc("S-6", taxable=40, cgst=0, sgst=0, document_type=
				"Intra-State supplies to registered persons", exempted_amount=40)],
			"Inter-State supplies to unregistered persons": [doc("S-7", "29-Karnataka", taxable=10, cgst=0, sgst=0,
				document_type="Inter-State supplies to unregistered persons", nil_rated_amount=10)],
		},
		"Credit/Debit Notes (Registered)": {"CN-1": doc("CN-1", taxable=-50, cgst=-4.5, sgst=-4.5)},
		"HSN Summary - B2B": {"x": doc("", taxable=999)},
	}  # fmt: skip


class TestTables(GSTR1TestCase):
	def entries(self, books, filed=None):
		return {e["key"]: e for e in tables.compare(COMPANY_GSTIN, books, filed)}

	def test_each_table_split_as_the_form_has_it(self):
		found = self.entries(data())
		for e in found.values():
			self.assertEqual(set(e), ENTRY_KEYS)
		self.assertEqual(found["4A-intra"]["books"], {"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0, "count": 1})
		self.assertEqual(found["4A-inter"]["books"]["igst"], 18)
		self.assertEqual(found["4A-inter"]["table"], "4A")
		self.assertEqual(found["4B-intra"]["books"]["count"], 1)
		self.assertEqual(found["6B-wop"]["books"]["taxable"], 100)
		self.assertEqual(found["6A-wp"]["books"]["igst"], 18)
		self.assertEqual(found["7-intra"]["books"]["taxable"], 200)
		self.assertEqual(found["7-inter"]["books"]["igst"], 9)
		self.assertEqual(found["8B"]["books"]["taxable"], 40)  # intra-state, registered
		self.assertEqual(found["8C"]["books"]["taxable"], 10)  # inter-state, unregistered
		self.assertEqual(found["9B-r"]["books"]["taxable"], -50)
		self.assertNotIn("12", {e["table"] for e in found.values()})  # HSN is its own page
		self.assertNotIn("5", found)  # nothing in B2C (Large): no row
		self.assertTrue(all(e["filed"] is None and e["state"] == "na" for e in found.values()))

	def test_filed_against_books_per_table(self):
		filed = copy.deepcopy(data())
		del filed["B2B Regular"]["S-2"]
		filed["B2C (Others)"]["24-Gujarat - 18.0"][0]["total_cgst_amount"] = 17
		found = self.entries(data(), filed)
		self.assertEqual(found["4A-intra"]["state"], "ties")
		inter = found["4A-inter"]
		self.assertEqual((inter["state"], inter["filed"]["count"], inter["difference"]["igst"]), ("differs", 0, -18))
		self.assertEqual(found["7-intra"]["difference"]["cgst"], -1)
		self.assertEqual(found["9B-r"]["state"], "ties")

	def test_compute_stores_and_detail_returns_them_with_drills(self):
		self.sale()
		self.sale()
		self.gstr1_log(data=copy.deepcopy(self.books()))
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		result = api.gstr1_detail(COMPANY_GSTIN, PERIOD)
		[entry] = result["tables"]
		self.assertEqual((entry["key"], entry["state"]), ("4A-intra", "ties"))
		self.assertEqual(entry["books"]["count"], 2)
		self.assertEqual(entry["books"]["cgst"], 18)
		for side in ("books", "filed"):
			drawer = breakup.breakup(entry["drill"][side]["figure"], COMPANY_GSTIN, PERIOD,
									 extra=entry["drill"][side]["extra"])  # fmt: skip
			self.assertTrue(drawer["adds_up"], drawer["reconcile"])
			self.assertEqual(drawer["total"]["cgst"], 18)
			self.assertEqual(len(drawer["rows"]), 2)
			self.assertTrue(all(r["doctype"] == "Sales Invoice" for r in drawer["rows"]))

	def test_not_worked_out_with_tables_is_not_known(self):
		self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), "tables", None)
		self.assertIsNone(api.gstr1_detail(COMPANY_GSTIN, PERIOD)["tables"])
