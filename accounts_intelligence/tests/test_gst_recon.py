"""Tests for the reconciliation statements (round 6, U3 / U12): each a walk from one figure to the other whose lines and
unexplained difference add up to end − start, nil when the lines explain it, a difference when they do not, not known
(never zeros) when a side is not here; every line drills to documents that add up; the month close's step."""

import copy
from unittest.mock import patch

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence.gst import api, breakup, close, home, periods, recon, tieout
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, returns_checked
from accounts_intelligence.tests.test_gst_gstr3b import NOV, PERIOD, LiabilityCase
from accounts_intelligence.tests.test_gst_home import HomeCase
from accounts_intelligence.tests.test_gst_retsum import fixture as retsum_fixture

HEADS = ("igst", "cgst", "sgst", "cess")
STATEMENT_KEYS = {"key", "title", "start", "lines", "end", "unexplained", "state", "why"}
LINE_KEYS = {"key", "label", "sign", "heads", "count", "drill"}


def H(cgst=0, sgst=0, igst=0, cess=0) -> dict:
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


def opened(entry) -> dict:
	return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))


class ReconAsserts:
	def one(self, key, gstin=COMPANY_GSTIN, period=None):
		return next(s for s in recon.statements(gstin, period or self.period) if s["key"] == key)

	def lines(self, s) -> dict:
		return {x["key"]: x for x in s["lines"]}

	def walks(self, s):
		"""lines + unexplained = end − start, head by head; the line's sign is its total's."""
		self.assertEqual(set(s), STATEMENT_KEYS)
		for x in s["lines"]:
			self.assertEqual(set(x), LINE_KEYS)
			self.assertIn(x["sign"], ("+", "-"))
		for h in HEADS:
			moved = sum((1 if x["sign"] == "+" else -1) * x["heads"][h] for x in s["lines"])
			self.assertAlmostEqual(s["start"]["heads"][h] + moved + s["unexplained"][h], s["end"]["heads"][h], places=2)

	def drills_add_up(self, s):
		"""Every figure of the statement opens documents that add up to it: a line by its documents alone; a start or end
		that is a filed figure may carry the page figure's own "as filed less the books" line."""
		for figure in [s["start"], s["end"], *s["lines"]]:
			if not figure.get("drill"):
				continue
			result = opened(figure["drill"])
			if figure in s["lines"]:
				self.assertTrue(result["adds_up"], (s["key"], figure["label"], result["reconcile"]))
			for h in HEADS:
				documents = result["rows_total"][h] + sum(x["heads"].get(h, 0) for x in result["reconcile"])
				self.assertAlmostEqual(documents, result["total"][h], places=2)
			for h in HEADS:
				self.assertAlmostEqual(result["total"][h], figure["heads"][h], places=2, msg=(s["key"], figure["label"], h))

	def unknown(self, s, text):
		self.assertEqual(s["state"], "not_known")
		self.assertIsNone(s["start"]["heads"])
		self.assertIsNone(s["end"]["heads"])
		self.assertIsNone(s["unexplained"])
		self.assertEqual(s["lines"], [])
		self.assertIn(text, s["why"])


class TestPurchaseStatements(ReconAsserts, HomeCase):
	"""2b_books and 3b_2b in the open month."""

	def seed(self):
		self.exact = self.bill(claimed=True, bill_no="EX-1")
		self.doc(self.exact)
		self.alone = self.bill(claimed=True, bill_no="AL-1")  # claimed with no supplier document
		gone = self.bill(bill_no="NB-1")
		self.doc(gone, linked=False, bill_no="NB-X", supplier_gstin="24AAACR5055K1Z5", supplier_name="Another")
		frappe.db.delete("Purchase Invoice", {"name": gone.name})  # a document with no bill
		self.unclaimed = self.bill(bill_no="UN-1")
		self.doc(self.unclaimed)
		self.off = self.bill(claimed=True, bill_no="OFF-1")
		self.doc(self.off, items=[{"taxable_value": 100, "rate": 18, "cgst": 8, "sgst": 9}])
		self.earlier = self.bill(claimed=True, bill_no="EA-1")
		before = periods.shift(self.period, -1)
		self.doc(self.earlier, return_period_2b=before, sup_return_period=before)
		self.downloaded()

	def test_2b_against_books_walks_by_documents(self):
		self.seed()
		s = self.one("2b_books")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		self.assertEqual(s["start"]["heads"], H(35, 36))  # EX, NB, UN, OFF (8 / 9) in this GSTR-2B
		self.assertEqual(
			s["start"]["heads"], {h: flt(v, 2) for h, v in home.gstr2b_total(COMPANY_GSTIN, [self.period]).items()}
		)
		self.assertEqual(s["end"]["heads"], H(45, 45))  # five bills posted this month
		lines = self.lines(s)
		self.assertEqual((lines["no_bill"]["sign"], lines["no_bill"]["heads"], lines["no_bill"]["count"]), ("-", H(9, 9), 1))
		self.assertEqual(lines["doc_other_period"]["heads"], H(9, 9))
		self.assertEqual(lines["no_doc"]["heads"], H(9, 9))
		self.assertEqual((lines["differs"]["sign"], lines["differs"]["heads"]), ("+", H(1)))
		self.assertEqual(s["unexplained"], H())
		self.drills_add_up(s)
		drawer = opened(lines["no_doc"]["drill"])
		self.assertEqual([r["name"] for r in drawer["rows"]], [self.alone.name])

	def test_3b_against_2b_before_filing_ends_at_the_register(self):
		self.seed()
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		self.assertIn("to file", s["end"]["label"])
		self.assertEqual(s["end"]["heads"], H(36, 36))  # EX, AL, OFF, EA claimed
		self.assertEqual(s["end"]["heads"], {h: flt(v, 2) for h, v in tieout.books(COMPANY_GSTIN, self.period)["4A"]["OTH"].items()})
		lines = self.lines(s)
		self.assertEqual(lines["no_bill"]["heads"], H(9, 9))
		self.assertEqual(lines["not_claimed"]["heads"], H(9, 9))
		self.assertEqual(lines["doc_other_period"]["heads"], H(9, 9))  # claimed now, earlier period's GSTR-2B
		self.assertEqual(lines["no_doc"]["heads"], H(9, 9))  # claimed without GSTR-2B
		self.assertEqual(lines["differs"]["heads"], H(1))
		self.drills_add_up(s)

	def test_3b_against_2b_filed_differs_beyond_the_lines(self):
		self.seed()
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
						"return_period": self.period, "filing_status": "Filed", "acknowledgement_number": "AA1",
						"filing_date": getdate()}).insert(ignore_permissions=True)  # fmt: skip
		tieout.store_filed(COMPANY_GSTIN, self.period, tieout.to_gstn({"4A": {"OTH": H(40, 36)}}))
		s = self.one("3b_2b")
		self.walks(s)
		self.assertIn("as filed", s["end"]["label"])
		self.assertEqual(s["end"]["heads"], H(40, 36))
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(4)))
		self.drills_add_up(s)

	def test_3b_against_2b_reported_in_4a5_and_reversed_in_4b2(self):
		"""Circular 170/02/2022: 4(A)(5) at the full GSTR-2B and the deferred part reversed in 4(B)(2)."""
		self.seed()
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
						"return_period": self.period, "filing_status": "Filed", "acknowledgement_number": "AA1",
						"filing_date": getdate()}).insert(ignore_permissions=True)  # fmt: skip
		tieout.store_filed(COMPANY_GSTIN, self.period, tieout.to_gstn({"4A": {"OTH": H(45, 45)}, "4B": {"OTH": H(9, 9)}}))
		s = self.one("3b_2b")
		self.assertEqual(self.lines(s)["reversed_4b2"]["heads"], H(9, 9))
		self.assertEqual(s["state"], "nil")
		self.walks(s)

	def file_table4(self, figures):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
						"return_period": self.period, "filing_status": "Filed", "acknowledgement_number": "AA1",
						"filing_date": getdate()}).insert(ignore_permissions=True)  # fmt: skip
		tieout.store_filed(COMPANY_GSTIN, self.period, tieout.to_gstn(figures))

	def booked_reversal(self, amount):
		"""A reversal journal entry of 4(B)(2) (others) posted this month: the register's 4(B)(2)."""
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		journal = create_itc_reversal_journal_entry(posting_date=getdate(), ineligibility_reason="Others",
													tax_amount=amount, company_gstin=COMPANY_GSTIN)  # fmt: skip
		# the class's rows stay until its rollback: out of the register for the next test
		self.addCleanup(frappe.db.set_value, "Journal Entry", journal.name, "docstatus", 2, update_modified=False)
		return journal

	def test_3b_against_2b_4b2_beyond_the_reversals_booked_by_its_documents(self):
		self.seed()
		journal = self.booked_reversal(2)
		self.file_table4({"4A": {"OTH": H(43, 43)}, "4B": {"OTH": H(9, 9)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		lines = self.lines(s)
		self.assertEqual((lines["reversed_4b2"]["sign"], lines["reversed_4b2"]["heads"]), ("+", H(7, 7)))
		self.assertNotIn("netted_4b2", lines)
		drawer = opened(lines["reversed_4b2"]["drill"])
		self.assertTrue(drawer["adds_up"])
		self.assertIn(journal.name, {r["name"] for r in drawer["rows"]})  # the reversal booked, taken away
		self.drills_add_up(s)

	def test_3b_against_2b_reversals_booked_and_netted_off_4a5(self):
		"""The other side: a reversal booked, not reported in 4(B)(2) but netted off 4(A)(5)."""
		self.seed()
		journal = self.booked_reversal(2)
		self.file_table4({"4A": {"OTH": H(34, 34)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		lines = self.lines(s)
		self.assertNotIn("reversed_4b2", lines)
		self.assertEqual((lines["netted_4b2"]["sign"], lines["netted_4b2"]["heads"]), ("-", H(2, 2)))
		drawer = opened(lines["netted_4b2"]["drill"])
		self.assertTrue(drawer["adds_up"])
		self.assertIn(journal.name, {r["name"] for r in drawer["rows"]})
		self.drills_add_up(s)

	def test_3b_against_2b_no_line_is_what_is_left(self):
		"""A 4(A)(5) filed beyond what the documents and 4(B)(2) explain stays unexplained: no line takes the rest."""
		self.seed()
		self.file_table4({"4A": {"OTH": H(47, 45)}, "4B": {"OTH": H(9, 9)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(self.lines(s)["reversed_4b2"]["heads"], H(9, 9))
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(2)))
		for x in s["lines"]:
			self.assertTrue(opened(x["drill"])["adds_up"], x["key"])

	def test_not_known_while_gstr_2b_is_not_downloaded(self):
		self.bill(claimed=True)
		for key in ("2b_books", "3b_2b"):
			self.unknown(self.one(key), "GSTR-2B")

	# ── B3 / P1-8: 4(B)(1), section 17(5) and rules 38 / 42 / 43 (Circular 170/02/2022) ──

	def blocked_bill(self, bill_no="BL-1"):
		"""A claimed bill of two items, the second's tax blocked by section 17(5) (its ITC is 9 + 9 of 18 + 18), with its
		document in this GSTR-2B at the full tax."""
		from india_compliance.gst_india.utils.tests import append_item

		bill = self.make_pi(bill_no=bill_no, do_not_save=True)
		append_item(bill, frappe._dict(doctype=bill.doctype, item_code="_Test Ineligible Service Item"))
		bill.insert()
		bill.submit()
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": self.period})
		frappe.db.set_value("Purchase Invoice Item", bill.items[1].name, "is_ineligible_for_itc", 1)
		self.doc(bill, items=[{"taxable_value": 200, "rate": 18, "cgst": 18, "sgst": 18}], document_value=236)
		return bill

	def booked_rule_reversal(self, amount):
		"""A reversal journal entry of 4(B)(1) (rules 42 / 43, and since P1-5 section 17(5) / rule 38) this month."""
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		journal = create_itc_reversal_journal_entry(posting_date=getdate(), tax_amount=amount, company_gstin=COMPANY_GSTIN,
													ineligibility_reason="As per rules 42 & 43 of CGST Rules")  # fmt: skip
		self.addCleanup(frappe.db.set_value, "Journal Entry", journal.name, "docstatus", 2, update_modified=False)
		return journal

	def test_3b_against_2b_17_5_reported_in_4a5_and_reversed_in_4b1_names_the_bill(self):
		"""4(A)(5) at the GSTR-2B value, the blocked tax reversed in 4(B)(1): the 4(B)(1) line adds it back, its drill
		names the bill."""
		self.seed()
		blocked = self.blocked_bill()
		self.file_table4({"4A": {"OTH": H(54, 54)}, "4B": {"RUL": H(9, 9)}})  # 36 + 18 claimed in full
		s = self.one("3b_2b")
		self.walks(s)
		lines = self.lines(s)
		self.assertEqual((lines["ineligible"]["sign"], lines["ineligible"]["heads"]), ("-", H(9, 9)))
		self.assertEqual((lines["reversed_4b1"]["sign"], lines["reversed_4b1"]["heads"]), ("+", H(9, 9)))
		self.assertEqual(s["state"], "nil")
		drawer = opened(lines["reversed_4b1"]["drill"])
		self.assertTrue(drawer["adds_up"])
		self.assertEqual([r["name"] for r in drawer["rows"]], [blocked.name])
		self.drills_add_up(s)

	def test_3b_against_2b_rule_42_booked_reported_in_4b1_moves_nothing(self):
		"""A rule 42 reversal booked and filed in 4(B)(1) leaves 4(A)(5) as the register has it: no 4(B)(1) line."""
		self.seed()
		self.booked_rule_reversal(3)
		self.file_table4({"4A": {"OTH": H(36, 36)}, "4B": {"RUL": H(3, 3)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		self.assertFalse({"reversed_4b1", "netted_4b1"} & set(self.lines(s)))

	def test_3b_against_2b_4b1_booked_and_netted_off_4a5(self):
		self.seed()
		journal = self.booked_rule_reversal(3)
		self.file_table4({"4A": {"OTH": H(33, 33)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		lines = self.lines(s)
		self.assertEqual((lines["netted_4b1"]["sign"], lines["netted_4b1"]["heads"]), ("-", H(3, 3)))
		drawer = opened(lines["netted_4b1"]["drill"])
		self.assertTrue(drawer["adds_up"])
		self.assertIn(journal.name, {r["name"] for r in drawer["rows"]})

	def test_3b_against_2b_ends_nil_when_every_document_is_explained(self):
		"""Every bridge at once: no bill, not claimed, tax differs, earlier-period GSTR-2B, claimed without a document,
		section 17(5) reported in 4(A)(5) and reversed in 4(B)(1), a rule 42 reversal in 4(B)(1), 4(B)(2) beyond the
		reversals booked: the statement ends nil."""
		self.seed()
		self.blocked_bill()
		self.booked_rule_reversal(3)
		self.booked_reversal(2)
		# register 4(A)(5) 36 + 9 = 45; filed at GSTR-2B for the blocked bill (+9); 4(B)(2) 9 filed, 2 booked (+7)
		self.file_table4({"4A": {"OTH": H(61, 61)}, "4B": {"RUL": H(12, 12), "OTH": H(9, 9)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual((s["state"], s["unexplained"]), ("nil", H()))
		lines = self.lines(s)
		for key in ("no_bill", "not_claimed", "differs", "doc_other_period", "no_doc", "ineligible", "reversed_4b1",
					"reversed_4b2"):  # fmt: skip
			self.assertIn(key, lines)
		self.drills_add_up(s)

	def test_3b_against_2b_4b1_beyond_its_documents_is_named_as_no_document(self):
		"""4(B)(1) as filed beyond the reversals booked and the blocked bills: the line takes it, and its drill says the
		part no document carries; never a silent residual."""
		self.seed()
		blocked = self.blocked_bill()
		self.file_table4({"4A": {"OTH": H(59, 59)}, "4B": {"RUL": H(14, 14)}})
		s = self.one("3b_2b")
		self.walks(s)
		self.assertEqual(s["state"], "nil")
		line_ = self.lines(s)["reversed_4b1"]
		self.assertEqual(line_["heads"], H(14, 14))
		drawer = opened(line_["drill"])
		self.assertTrue(drawer["adds_up"])
		names = [r["name"] for r in drawer["rows"]]
		self.assertIn(blocked.name, names)
		[rest] = [r for r in drawer["rows"] if r["name"] != blocked.name]
		self.assertIn("no document", rest["note"])
		self.assertEqual((rest["cgst"], rest["sgst"]), (5, 5))

	def test_3b_against_2b_bill_with_an_unlinked_document_in_an_earlier_gstr_2b(self):
		"""A bill claimed now whose supplier document is in an earlier GSTR-2B but not linked to it: earlier-period
		GSTR-2B (as the dashboard counts it), not "claimed without GSTR-2B"."""
		self.seed()
		before = periods.shift(self.period, -1)
		late = self.bill(claimed=True, bill_no="LT-1")
		self.doc(late, linked=False, return_period_2b=before, sup_return_period=before)
		s = self.one("3b_2b")
		lines = self.lines(s)
		self.assertEqual(lines["doc_other_period"]["heads"], H(18, 18))
		self.assertEqual(lines["no_doc"]["heads"], H(9, 9))  # AL-1 only
		drawer = opened(lines["doc_other_period"]["drill"])
		self.assertIn(late.name, {r["name"] for r in drawer["rows"]})


class GSTR1Case(LiabilityCase):
	"""A filed GSTR-1 (India Compliance's log with its downloaded data) and GSTR-3B for November."""

	def setUp(self):
		super().setUp()
		frappe.db.delete(gstr1.DOCTYPE)
		self.period = PERIOD

	def tearDown(self):
		for name in frappe.get_all("File", filters={"attached_to_doctype": "GST Return Log"}, pluck="name"):
			frappe.delete_doc("File", name, force=True, ignore_permissions=True)
		super().tearDown()

	def gstr1_filed(self, data, period=PERIOD):
		log = frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": "Filed", "filing_date": "2026-12-10",
			 "filing_preference": "Monthly"}
		).insert(ignore_permissions=True)  # fmt: skip
		log.update_json_for("filed", data)
		gstr1.compute(COMPANY_GSTIN, period)

	def books(self, period=PERIOD):
		return gstr1.books_data(COMPANY_GSTIN, period, "Monthly")


class TestGSTR1Statements(ReconAsserts, GSTR1Case):
	def test_gstr1_against_books_lists_what_was_left_out(self):
		self.sale(posting_date=NOV)
		left_out = self.sale(posting_date=NOV)
		filed = copy.deepcopy(self.books())
		del filed["B2B Regular"][left_out.name]
		self.gstr1_filed(filed)
		s = self.one("gstr1_books")
		self.walks(s)
		self.assertEqual((s["start"]["heads"], s["end"]["heads"]), (H(18, 18), H(9, 9)))
		line = self.lines(s)["missing_in_gstr1"]
		self.assertEqual((line["sign"], line["heads"], line["count"]), ("-", H(9, 9), 1))
		self.assertEqual(s["state"], "nil")
		self.assertEqual(s["start"]["drill"]["figure"], "gstr1.books")
		self.drills_add_up(s)
		self.assertEqual([r["name"] for r in opened(line["drill"])["rows"]], [left_out.name])

	def test_gstr1_not_filed_is_not_known(self):
		returns_checked("2026-12-12 02:00:00")  # its status checked since its due date: Overdue, not "not known"
		self.sale(posting_date=NOV)
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.unknown(self.one("gstr1_books"), "not filed")

	def test_gstr1_against_gstr3b_explained_by_the_documents_left_out(self):
		"""GSTR-3B is filed from the books: an invoice left out of GSTR-1 is the line that takes GSTR-1's tax to 3.1."""
		self.sale(posting_date=NOV)
		left_out = self.sale(posting_date=NOV)
		filed = copy.deepcopy(self.books())
		del filed["B2B Regular"][left_out.name]
		self.gstr1_filed(filed)
		self.file_3b()
		self.store(self.filed_from_books())
		s = self.one("gstr1_3b")
		self.walks(s)
		self.assertEqual((s["start"]["heads"], s["end"]["heads"]), (H(9, 9), H(18, 18)))
		self.assertEqual(self.lines(s)["missing_in_gstr1"]["heads"], H(9, 9))
		self.assertEqual(self.lines(s)["missing_in_gstr1"]["sign"], "+")
		self.assertEqual(s["state"], "nil")
		self.drills_add_up(s)

	def test_gstr1_against_gstr3b_names_the_documents_the_reports_count_differently(self):
		"""Between the two reports, each line is documents: in the GSTR-3B report only, in the GSTR-1 books only, in both
		with other figures; what no document carries is left in the unexplained difference, never a line."""
		first = self.sale(posting_date=NOV)
		second = self.sale(posting_date=NOV)
		self.gstr1_filed(copy.deepcopy(self.books()))
		self.file_3b()
		self.store(self.filed_from_books())
		original = breakup.ic_rows

		def report(ask, gstin, period):
			found = copy.deepcopy(original(ask, gstin, period))
			rows = []
			for base, values in found["3.1a"]:
				if base["name"] == second.name:
					continue  # not in the GSTR-3B report
				if base["name"] == first.name:
					values = dict(values, cgst=flt(values["cgst"]) + 1)  # counted one rupee more there
				rows.append((base, values))
			rows.append((dict(rows[0][0], name="SINV-3B-ONLY"), {"taxable": 50, "cgst": 3, "sgst": 3}))
			found["3.1a"] = rows
			return found

		with patch.object(breakup, "ic_rows", report):
			s = self.one("gstr1_3b")
			lines = self.lines(s)
			self.assertNotIn("reports", lines)
			self.assertEqual((lines["reports_differ"]["sign"], lines["reports_differ"]["heads"]), ("+", H(1)))
			self.assertEqual((lines["reports_3b_only"]["sign"], lines["reports_3b_only"]["heads"]), ("+", H(3, 3)))
			self.assertEqual((lines["reports_gstr1_only"]["sign"], lines["reports_gstr1_only"]["heads"]), ("-", H(9, 9)))
			named = {key: {r["name"] for r in opened(lines[key]["drill"])["rows"]}
					 for key in ("reports_differ", "reports_3b_only", "reports_gstr1_only")}  # fmt: skip
			for key in named:
				self.assertTrue(opened(lines[key]["drill"])["adds_up"], key)
			self.walks(s)
		self.assertEqual(named, {"reports_differ": {first.name}, "reports_3b_only": {"SINV-3B-ONLY"},
								 "reports_gstr1_only": {second.name}})  # fmt: skip
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(5, 6)))  # the filed 3B is the books'

	def test_gstr1_against_gstr3b_a_report_total_no_document_carries_is_unexplained(self):
		"""The GSTR-3B report counting a rupee more than its documents, filed so: no line equals that rest."""
		self.sale(posting_date=NOV)
		self.gstr1_filed(copy.deepcopy(self.books()))
		self.file_3b()
		self.store(self.filed_from_books())
		row = copy.deepcopy(recon.Context(COMPANY_GSTIN, PERIOD).gstr3b_row())
		for side in ("books", "filed"):
			row["tables"]["3.1a"][side]["cgst"] += 1
		with patch.object(recon.Context, "gstr3b_row", lambda ctx: row):
			s = self.one("gstr1_3b")
		self.walks(s)
		self.assertEqual([x["key"] for x in s["lines"]], [])
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(1)))

	def test_gstr1_against_gstr3b_differs_when_3b_is_filed_short(self):
		self.sale(posting_date=NOV)
		self.gstr1_filed(copy.deepcopy(self.books()))
		self.file_3b()
		data = self.filed_from_books()
		data["sup_details"]["osup_det"]["camt"] = 5
		self.store(data)
		s = self.one("gstr1_3b")
		self.walks(s)
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(-4)))

	def test_gstr3b_not_filed_is_not_known(self):
		self.sale(posting_date=NOV)
		self.gstr1_filed(copy.deepcopy(self.books()))
		self.unknown(self.one("gstr1_3b"), "GSTR-3B")


class TestLiabilityStatements(ReconAsserts, LiabilityCase):
	def setUp(self):
		super().setUp()
		self.period = PERIOD
		# bills of earlier tests of the class are still there until its rollback: out of the books for this one
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)

	def rcm_bill(self):
		"""A reverse-charge bill of November submitted on 10 Dec 2026, before file_3b's filing date (15 Dec), so its tax
		is in the filed return whatever day the test runs (a bill submitted after the filing is left out of it)."""
		with patch("frappe.enqueue"):
			bill = self.make_pi(posting_date=NOV, set_posting_time=1, is_reverse_charge=1, is_in_state_rcm=1)
		frappe.db.sql("update `tabPurchase Invoice` set creation = '2026-12-10 10:00:00', modified = '2026-12-10 10:00:00' "
					  "where name = %s", bill.name)  # fmt: skip
		frappe.db.sql("update `tabVersion` set creation = '2026-12-10 10:00:00' where ref_doctype = 'Purchase Invoice' "
					  "and docname = %s", bill.name)  # fmt: skip
		return bill

	def test_rcm_paid_in_cash_nil(self):
		self.rcm_bill()
		self.file_3b()
		self.store(self.filed_from_books())
		s = self.one("rcm_cash")
		self.walks(s)
		self.assertEqual((s["start"]["heads"], s["end"]["heads"]), (H(9, 9), H(9, 9)))
		self.assertEqual(s["state"], "nil")
		self.assertIn("cash ledger is not imported", s["why"])
		self.drills_add_up(s)

	def test_rcm_paid_short_is_a_difference(self):
		self.rcm_bill()
		self.file_3b()
		data = self.filed_from_books()
		data["tx_pmt"]["pdcash"][1]["cpd"] = 4
		self.store(data)
		s = self.one("rcm_cash")
		self.walks(s)
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(-5)))

	def test_rcm_bill_submitted_after_filing_explains_the_gap(self):
		bill = self.rcm_bill()
		self.file_3b(filing_date="2026-12-01")
		data = self.filed_from_books()
		data["tx_pmt"]["pdcash"][1].update(cpd=0, spd=0)  # the bill came after the return
		self.store(data)
		frappe.db.sql("update `tabPurchase Invoice` set creation = '2026-12-05 10:00:00', modified = '2026-12-05 10:00:00' "
					  "where name = %s", bill.name)  # fmt: skip
		frappe.db.sql("update `tabVersion` set creation = '2026-12-05 10:00:00' where ref_doctype = 'Purchase Invoice' "
					  "and docname = %s", bill.name)  # fmt: skip
		s = self.one("rcm_cash")
		self.walks(s)
		line = self.lines(s)["after_filing"]
		self.assertEqual((line["sign"], line["heads"]), ("-", H(9, 9)))
		self.assertEqual(s["state"], "nil")
		self.drills_add_up(s)

	def test_liability_payable_credit_cash(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books(credit={"cgst": {"cgst": 5}}))
		s = self.one("liability")
		self.walks(s)
		self.assertEqual(s["start"]["heads"], H(9, 9))
		self.assertEqual(self.lines(s)["credit_cgst"]["heads"], H(5))
		self.assertEqual(self.lines(s)["credit_cgst"]["sign"], "-")
		self.assertEqual(s["end"]["heads"], H(4, 9))
		self.assertEqual(s["state"], "nil")
		self.drills_add_up(s)

	def test_liability_credit_used_per_credit_head_as_gstn_files_it(self):
		"""The owner's Delhi GSTR-3B of October 2026 (GSTN's pditc: <tax paid>_pd<credit used>): each "paid with ...
		credit" line takes what that credit paid, head by head, and the statement is nil."""
		self.file_3b()
		self.store(retsum_fixture("delhi_oct_2026.json"))
		s = self.one("liability")
		self.walks(s)
		lines = self.lines(s)
		self.assertEqual(s["start"]["heads"], H(906413, 906413, 1816727))
		self.assertEqual(lines["credit_igst"]["heads"], H(424639, 0, 1816727))
		self.assertEqual(lines["credit_cgst"]["heads"], H(481774))
		self.assertEqual(lines["credit_sgst"]["heads"], H(0, 906413))
		self.assertNotIn("credit_cess", lines)  # a line of nothing is left out
		self.assertEqual(s["end"]["heads"], H())
		self.assertEqual(s["state"], "nil")

	def test_liability_cash_short_is_a_difference(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data["tx_pmt"]["pdcash"][0]["spd"] = 2
		self.store(data)
		s = self.one("liability")
		self.assertEqual((s["state"], s["unexplained"]), ("difference", H(0, -7)))
		self.walks(s)

	def test_not_filed_and_not_downloaded_are_not_known(self):
		self.sale(posting_date=NOV)
		for key in ("rcm_cash", "liability"):
			self.unknown(self.one(key), "not filed")
		self.unknown(self.one("gstr1_3b"), "GSTR-1")
		self.file_3b()
		self.unknown(self.one("liability"), "not downloaded")
		self.unknown(self.one("rcm_cash"), "not downloaded")


class TestEndpointAndClose(ReconAsserts, LiabilityCase):
	def setUp(self):
		super().setUp()
		self.period = PERIOD

	def test_endpoint_shape_six_statements(self):
		found = api.reconciliations(COMPANY_GSTIN, PERIOD)
		self.assertEqual([s["key"] for s in found], list(recon.KEYS))
		for s in found:
			self.assertEqual(set(s), STATEMENT_KEYS)
			self.assertIn(s["state"], recon.STATES)
			self.assertNotIn("_rows", s["start"])

	def test_endpoint_refuses_another_gstin(self):
		with self.assertRaises(frappe.ValidationError):
			api.reconciliations("27AAACR5055K1Z5", PERIOD)

	def test_close_step_na_while_a_statement_is_not_known(self):
		self.sale(posting_date=NOV)
		step = next(s for s in close.steps(COMPANY_GSTIN, PERIOD)["steps"] if s["key"] == "recon")
		self.assertEqual(step["state"], "na")
		self.assertIn("Not known", step["detail"])
		self.assertEqual(step["link"]["params"]["tab"], "reconciliations")
		self.assertNotIn("recon", [a["key"] for a in close.next_actions(COMPANY_GSTIN)])

	def test_close_step_todo_while_a_statement_shows_a_difference(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data["tx_pmt"]["pdcash"][0]["spd"] = 2
		self.store(data)
		step = next(s for s in close.steps(COMPANY_GSTIN, PERIOD)["steps"] if s["key"] == "recon")
		self.assertEqual((step["state"], step["count"]), ("todo", 1))
		self.assertIn("Tax payable, credit used and cash paid", step["detail"])

	def test_close_step_done_when_every_statement_is_nil(self):
		nil = {k: {"key": k, "state": "nil", "title": k, "why": None, "unexplained": H()} for k in recon.KEYS}
		with patch.object(recon, "statements", return_value=list(nil.values())):
			step = next(s for s in close.steps(COMPANY_GSTIN, PERIOD)["steps"] if s["key"] == "recon")
		self.assertEqual(step["state"], "done")
