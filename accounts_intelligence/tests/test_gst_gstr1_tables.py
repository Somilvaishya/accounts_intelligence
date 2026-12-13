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


SUPECOM_52, SUPECOM_9_5 = "Liable to collect tax u/s 52(TCS)", "Liable to pay tax u/s 9(5)"
ECO = "24AAACI1681G1ZY"


def ecom(subcategory=SUPECOM_52, taxable=100.0, cgst=9.0, sgst=9.0, etin=ECO):
	"""A Table 14 line as India Compliance keeps it (one per operator)."""
	return {"document_type": subcategory, "ecommerce_gstin": etin, "total_taxable_value": taxable,
			"total_igst_amount": 0.0, "total_cgst_amount": cgst, "total_sgst_amount": sgst, "total_cess_amount": 0.0}  # fmt: skip


def ecom_books():
	books = data()
	books[SUPECOM_52] = {ECO: ecom()}
	books[SUPECOM_9_5] = {ECO: ecom(SUPECOM_9_5, 50, 4.5, 4.5)}
	return books


def as_downloaded(books, summary=None):
	"""A filed GSTR-1 as India Compliance downloads it: every section but SUPECO (Table 14), which it never fetches for
	a filed return; summary: the return's RETSUM lines ({description: line}) it keeps under "summary"."""
	filed = copy.deepcopy(books)
	filed.pop(SUPECOM_52, None)
	filed.pop(SUPECOM_9_5, None)
	if summary is not None:
		filed["summary"] = summary
	return filed


def retsum_line(subcategory, taxable, cgst, sgst, count=1):
	return {"description": subcategory, "no_of_records": count, "total_taxable_value": taxable,
			"total_igst_amount": 0.0, "total_cgst_amount": cgst, "total_sgst_amount": sgst, "total_cess_amount": 0.0}  # fmt: skip


class TestTable14AsFiled(GSTR1TestCase):
	"""P1-3 (audit 2026-12-13): India Compliance does not download Table 14 (SUPECO) of a filed GSTR-1. The filed Table 14
	is then not known (never nil); the return's summary (RETSUM) gives it as a total only; its lines, once downloaded,
	compare per operator."""

	def entries(self, books, filed=None):
		return {e["key"]: e for e in tables.compare(COMPANY_GSTIN, books, filed)}

	def test_not_downloaded_is_not_known_never_nil(self):
		found = self.entries(ecom_books(), as_downloaded(ecom_books()))
		self.assertEqual(found["4A-intra"]["state"], "ties")  # the rest of the return still compares
		for key in ("14-52", "14-9-5"):
			entry = found[key]
			self.assertEqual((entry["filed"], entry["difference"], entry["state"]), (None, None, "na"))
			self.assertIsNone(entry["filed_basis"])
			self.assertIn("not downloaded", entry["note"])
		self.assertEqual(found["14-52"]["books"]["taxable"], 100)
		self.assertEqual([(o["etin"], o["filed"]) for o in found["14-52"]["operators"]], [(ECO, None)])

	def test_the_return_summary_gives_a_total_only(self):
		summary = {SUPECOM_52: retsum_line(SUPECOM_52, 90, 8.1, 8.1)}
		found = self.entries(ecom_books(), as_downloaded(ecom_books(), summary))
		entry = found["14-52"]
		self.assertEqual(entry["filed_basis"], "total")
		self.assertIn("total only", entry["note"].lower())
		self.assertEqual(entry["filed"], {"taxable": 90, "igst": 0, "cgst": 8.1, "sgst": 8.1, "cess": 0, "count": 1})
		self.assertEqual((entry["state"], entry["difference"]["taxable"]), ("differs", -10))
		self.assertEqual([(o["etin"], o["filed"]) for o in entry["operators"]], [(ECO, None)])  # not per operator
		self.assertEqual((found["14-9-5"]["filed"], found["14-9-5"]["state"]), (None, "na"))  # the summary has no 14(b)

	def test_a_nil_line_in_the_return_summary_is_known(self):
		summary = {SUPECOM_52: retsum_line(SUPECOM_52, 0, 0, 0, count=0)}
		entry = self.entries(ecom_books(), as_downloaded(ecom_books(), summary))["14-52"]
		self.assertEqual((entry["filed_basis"], entry["state"], entry["filed"]["taxable"]), ("documents", "differs", 0))
		self.assertEqual([(o["etin"], o["filed"]["taxable"]) for o in entry["operators"]], [(ECO, 0)])

	def test_downloaded_lines_compare_per_operator(self):
		filed = as_downloaded(ecom_books())
		filed[SUPECOM_52] = {ECO: ecom(taxable=100)}
		filed[SUPECOM_9_5] = {}  # downloaded: nothing under 9(5)
		found = self.entries(ecom_books(), filed)
		self.assertEqual((found["14-52"]["filed_basis"], found["14-52"]["state"]), ("documents", "ties"))
		self.assertIsNone(found["14-52"]["note"])
		self.assertEqual(found["14-52"]["operators"][0]["filed"]["taxable"], 100)
		self.assertEqual((found["14-9-5"]["state"], found["14-9-5"]["filed"]["taxable"]), ("differs", 0))

	def test_not_filed_has_no_basis(self):
		entry = self.entries(ecom_books())["14-52"]
		self.assertEqual((entry["filed"], entry["state"], entry["filed_basis"], entry["note"]), (None, "na", None, None))

	def test_compute_raises_no_difference_from_a_table_14_not_downloaded(self):
		"""No S1 "Missing in GSTR-1" per operator and no Differs from Table 14 lines that were never downloaded."""
		from accounts_intelligence.gst import issues

		invoice = self.sale()
		frappe.db.set_value("Sales Invoice", invoice.name, "ecommerce_gstin", ECO)
		self.gstr1_log(data=as_downloaded(self.books()))
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual((result["status"], result["rows"]["rows"]), ("Ties", []))
		entry = next(e for e in result["tables"] if e["key"] == "14-52")
		self.assertEqual((entry["state"], entry["filed"]), ("na", None))
		self.assertEqual([i for i in issues.items(COMPANY_GSTIN) if i["code"] == "S1"], [])

	def test_compute_compares_the_summary_total_and_says_so(self):
		invoice = self.sale()
		frappe.db.set_value("Sales Invoice", invoice.name, "ecommerce_gstin", ECO)
		books = self.books()
		self.gstr1_log(data=as_downloaded(books, {SUPECOM_52: retsum_line(SUPECOM_52, 90, 8.1, 8.1)}))
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["status"], "Differs")
		[row] = result["rows"]["rows"]
		self.assertEqual((row["subcategory"], row["match_status"]), (SUPECOM_52, "Mismatch"))
		self.assertIn("total only", row["key"])
		self.assertEqual((row["books"]["taxable"], row["filed"]["taxable"]), (100, 90))
		[item] = [i for i in gstr1.issues(COMPANY_GSTIN) if i["code"] == "S1"]
		self.assertIn("total only", item["message"])
		# the drill of the filed side: the summary's line, adding up
		entry = next(e for e in api.gstr1_detail(COMPANY_GSTIN, PERIOD)["tables"] if e["key"] == "14-52")
		drawer = breakup.breakup(entry["drill"]["filed"]["figure"], COMPANY_GSTIN, PERIOD,
								 extra=entry["drill"]["filed"]["extra"])  # fmt: skip
		self.assertTrue(drawer["adds_up"], drawer["reconcile"])
		self.assertEqual(drawer["total"]["taxable"], 90)
		self.assertIn("total only", drawer["rows"][0]["note"].lower())
