"""Tests for the verdict (round 3, B3): is GST in order, and if not, why: returns overdue, returns whose status is not
known, unexplained red issues, ITC lost or expiring under Section 16(4), reversals to book, data missing, in that
order, each line only when it has something."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, issues, periods, verdict
from accounts_intelligence.tests.gst_helpers import (
	COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase, returns_checked, this_period,
)

LINE_KEYS = {"tone", "text", "count", "amount", "link", "kind"}
HEADS = {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0}


def _item(code, severity="red", area="itc", explained=False, amounts=None, **extra):
	return {
		"code": code, "area": area, "severity": severity, "gstin": COMPANY_GSTIN, "period": "102026",
		"message": f"Test {code}.", "action": "Test.", "explained": explained, "amounts": amounts or HEADS, **extra,
	}  # fmt: skip


class TestVerdict(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def file_every_return(self):
		"""Every GSTR-1 and GSTR-3B from the start period to last month filed."""
		period = "042026"
		while periods.key(period) < periods.key(this_period()):
			for return_type in ("GSTR1", "GSTR3B"):
				frappe.get_doc(
					{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "company": COMPANY, "return_type": return_type,
					 "return_period": period, "filing_status": "Filed", "filing_date": "2026-01-01",
					 "acknowledgement_number": "AA" + period, "filing_preference": "Monthly"}
				).insert(ignore_permissions=True)  # fmt: skip
			period = periods.shift(period, 1)

	def run_with(self, items):
		with patch.object(issues, "SOURCES", [lambda gstin=None: items]):
			return verdict.verdict(COMPANY_GSTIN)

	def test_in_order_when_every_return_is_filed_and_nothing_is_red(self):
		self.file_every_return()
		result = self.run_with([])
		self.assertEqual(set(result), {"in_order", "summary", "lines"})
		self.assertEqual((result["in_order"], result["lines"]), (True, []))
		self.assertTrue(result["summary"].startswith("In order"))
		amber = self.run_with([_item("R8", severity="amber")])
		self.assertTrue(amber["in_order"])  # amber is to watch, not wrong

	def test_status_not_known_is_never_in_order(self):
		result = self.run_with([])
		self.assertFalse(result["in_order"])
		line = result["lines"][0]
		self.assertEqual(set(line), LINE_KEYS)
		self.assertEqual(line["tone"], "amber")
		self.assertIn("status is not known", line["text"])
		self.assertIn("GSTR-3B Apr 2026 – Oct 2026 (7)", line["text"])  # each return with its periods
		self.assertEqual(line["link"]["page"], "portal")
		self.assertGreaterEqual(line["count"], 2)  # GSTR-1 and GSTR-3B of October at least
		self.assertIn(f"{line['count']} statuses not known", result["summary"])
		self.assertTrue(result["summary"].startswith("Not in order: "))

	def test_overdue_returns_are_red_and_first(self):
		returns_checked(frappe.utils.now_datetime())
		result = self.run_with([])
		line = result["lines"][0]
		self.assertEqual(line["tone"], "red")
		self.assertIn("overdue", line["text"])
		self.assertIn("GSTR-1 Apr 2026 – Nov 2026 (8), GSTR-3B Apr 2026 – Oct 2026 (7).", line["text"])  # Nov 3B: due 20 Dec
		self.assertEqual(line["link"], {"page": "close", "params": {"gstin": COMPANY_GSTIN, "period": "042026"}})
		self.assertFalse(any("not known" in l["text"] for l in result["lines"]))
		self.assertTrue(result["summary"].startswith(f"Not in order: {line['count']} returns overdue"))

	def test_lines_in_order_with_counts_and_amounts(self):
		self.file_every_return()
		money = {"igst": 0, "cgst": 1000, "sgst": 1000, "cess": 0}
		result = self.run_with([
			_item("R9"), _item("R9", explained=True),
			_item("R15", amounts=money), _item("R15", severity="amber", amounts=money),
			_item("V1", area="reversal", amounts=money, reversal_due=True),
			_item("D1", area="data"),
		])  # fmt: skip
		texts = [l["text"] for l in result["lines"]]
		self.assertEqual(len(texts), 4, texts)
		red, lost, reversals, data = result["lines"]
		# red issues: R9, R15 (red) and V1, not the explained R9, never missing data
		self.assertEqual((red["tone"], red["count"], red["amount"]), ("red", 3, None))
		self.assertEqual(red["link"]["page"], "issues")
		self.assertEqual((lost["tone"], lost["count"], lost["amount"]), ("red", 2, 4000.0))
		self.assertIn("₹4,000.00", lost["text"])
		self.assertIn("16(4)", lost["text"])
		self.assertEqual((reversals["count"], reversals["amount"]), (1, 2000.0))
		self.assertEqual(reversals["link"]["page"], "reversals")
		self.assertEqual((data["count"], data["tone"]), (1, "red"))
		self.assertFalse(result["in_order"])
		self.assertEqual(
			result["summary"],
			"Not in order: 3 red issues, ITC ₹4,000.00 lost or expiring (Section 16(4)), 1 reversal to book, "
			"1 data item missing",
		)

	def test_a_reversal_due_after_the_open_month_is_not_to_book_yet(self):
		"""Owner 2026-12-12 (one number per thing on Home): a Rule 37 reversal whose day 180 falls after the open month
		cannot be booked yet; it is not counted among the reversals to book (GGIL: 4 of 214 due Jan 2027)."""
		self.file_every_return()
		money = {"igst": 0, "cgst": 1000, "sgst": 1000, "cess": 0}
		later = periods.shift(this_period(), 1)
		result = self.run_with([
			_item("V1", area="reversal", amounts=money, reversal_due=True),
			_item("V1", area="reversal", amounts=money, reversal_due=True, period=this_period()),
			_item("V1", area="reversal", amounts=money, reversal_due=True, period=later),
		])  # fmt: skip
		reversals = next(l for l in result["lines"] if l["kind"] == "reversals")
		self.assertEqual((reversals["count"], reversals["amount"]), (2, 4000.0))

	def test_r15_before_the_start_period_is_its_own_amber_line_not_itc_lost(self):
		"""Round 3, R0: a bill posted before the start period may have been claimed in a return before it (not known):
		the 16(4) line counts bills from the start period on; the others are one amber line of their own."""
		self.file_every_return()
		money = {"igst": 0, "cgst": 500, "sgst": 500, "cess": 0}
		result = self.run_with([
			_item("R15", severity="amber", before_start=True, amounts=money),
			_item("R15", severity="amber", before_start=True, amounts=money),
			_item("R15", before_start=False, amounts=money),
		])  # fmt: skip
		lost = next(l for l in result["lines"] if "16(4)" in l["text"])
		self.assertEqual((lost["tone"], lost["count"], lost["amount"]), ("red", 1, 1000.0))
		self.assertNotIn("before the GST start period", lost["text"])
		before = next(l for l in result["lines"] if "before the start period" in l["text"])
		self.assertEqual((before["tone"], before["count"], before["amount"]), ("amber", 2, 2000.0))
		self.assertTrue(before["text"].startswith("2 bills before the start period: claimed or not is not known"))
		self.assertIn("₹2,000.00", before["text"])
		self.assertEqual(before["link"], {"page": "issues", "params": {"gstin": COMPANY_GSTIN, "code": "R15"}})
		texts = [l["text"] for l in result["lines"]]
		self.assertEqual(texts.index(before["text"]), texts.index(lost["text"]) + 1)
		# only bills before the start period: no "ITC lost" line, and in order (amber is to watch)
		only = self.run_with([_item("R15", severity="amber", before_start=True, amounts=money)])
		self.assertFalse(any("16(4)" in l["text"] and "lost" in l["text"] for l in only["lines"]))
		self.assertTrue(only["in_order"])
		self.assertIn("1 bill before the start period", only["summary"])

	def test_endpoint(self):
		self.assertEqual(set(api.verdict()), {"in_order", "summary", "lines"})
		self.assertEqual(set(api.verdict(COMPANY_GSTIN)), {"in_order", "summary", "lines"})
		with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
			api.verdict(SUPPLIER_GSTIN)
