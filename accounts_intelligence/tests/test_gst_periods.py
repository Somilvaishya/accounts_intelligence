"""Tests for GSTR-3B period helpers: ordering, shifting, quarterly mapping and filed periods."""

import frappe

from accounts_intelligence.gst import periods
from accounts_intelligence.tests.test_auth import FrappeTestCase

GSTIN = "29ZZZZZ9999Z1Z5"


def _log(return_type, period, filing_status=None, filing_preference=None, gstin=GSTIN):
	frappe.get_doc(
		{
			"doctype": "GST Return Log",
			"gstin": gstin,
			"return_type": return_type,
			"return_period": period,
			"filing_status": filing_status,
			"filing_preference": filing_preference,
		}
	).insert(ignore_permissions=True)


class TestPeriods(FrappeTestCase):
	def test_key_orders_across_years(self):
		self.assertLess(periods.key("122025"), periods.key("012026"))
		self.assertEqual(periods.key("042026"), "202604")

	def test_shift(self):
		self.assertEqual(periods.shift("012026", -1), "122025")
		self.assertEqual(periods.shift("112026", 2), "012027")
		self.assertEqual(periods.shift("052026", 0), "052026")

	def test_period_of(self):
		self.assertEqual(periods.period_of("2026-05-31"), "052026")

	def test_return_period_monthly_and_quarterly(self):
		self.assertEqual(periods.return_period(GSTIN, "052026"), "052026")
		_log("GSTR1", "042026", filing_preference="Quarterly")
		self.assertEqual(periods.return_period(GSTIN, "052026"), "062026")
		self.assertEqual(periods.return_period(GSTIN, "012027"), "032027")
		# another financial year is still monthly
		self.assertEqual(periods.return_period(GSTIN, "052027"), "052027")

	def test_filed_periods_reads_ic_log(self):
		_log("GSTR3B", "042026", filing_status="Filed")
		_log("GSTR3B", "052026", filing_status="Not Filed")
		_log("GSTR1", "062026", filing_status="Filed")
		self.assertEqual(periods.filed_periods(GSTIN), {"042026"})
		self.assertTrue(periods.is_filed(GSTIN, "042026"))
		self.assertFalse(periods.is_filed(GSTIN, "052026"))

	def test_is_valid(self):
		for bad in ("132026", "002026", "Deferred", "", None, "1-2026", "0520266"):
			self.assertFalse(periods.is_valid(bad), bad)
		self.assertTrue(periods.is_valid("012026"))

	def test_deadline_16_4(self):
		"""ITC is taken by 30 November after the invoice's financial year, in a GSTR-3B filed by then: the
		October return at the latest (November's can only be filed in December)."""
		import datetime

		self.assertEqual(periods.deadline_16_4("2026-05-10"), datetime.date(2027, 11, 30))
		self.assertEqual(periods.deadline_16_4("2027-02-10"), datetime.date(2027, 11, 30))
		self.assertEqual(periods.last_claim_period_16_4("2026-05-10"), "102027")

	def test_invoice_date_falls_back_to_posting_date(self):
		import datetime

		bill = frappe._dict(posting_date=datetime.date(2026, 4, 5), bill_date=datetime.date(2026, 3, 20))
		self.assertEqual(periods.invoice_date(bill), datetime.date(2026, 3, 20))
		bill.bill_date = datetime.date(27, 1, 5)  # typo in the bill date
		self.assertEqual(periods.invoice_date(bill), datetime.date(2026, 4, 5))
		bill.bill_date = datetime.date(2026, 5, 1)  # after posting
		self.assertEqual(periods.invoice_date(bill), datetime.date(2026, 4, 5))
		bill.bill_date = None
		self.assertEqual(
			periods.invoice_date(frappe._dict(posting_date="2026-04-05", bill_of_entry_date="2026-04-01")),
			datetime.date(2026, 4, 1),
		)

	def test_latest_open_period_is_this_month(self):
		self.assertEqual(periods.latest_open_period("2026-12-11"), "122026")

	def test_is_quarterly_cached_inside_cached_block(self):
		"""Review #8: bulk work looks up a GSTIN's filing preference once per financial year."""
		from unittest.mock import patch

		gstin = "27ZZZZZ9999Z1Z1"  # its own GSTIN: other tests in this class read GSTIN's preference
		with patch("frappe.db.exists", wraps=frappe.db.exists) as exists:
			with periods.cached():
				for _ in range(3):
					periods.return_period(gstin, "052026")
			self.assertEqual(exists.call_count, 1)
		_log("GSTR1", "042026", filing_preference="Quarterly", gstin=gstin)
		self.assertEqual(periods.return_period(gstin, "052026"), "062026")  # no stale cache outside the block

	def test_cached_is_re_entrant(self):
		"""Final review M7 8: an inner cached() block leaves the outer block's cache in place."""
		with periods.cached():
			outer = periods._cache()
			with periods.cached():
				self.assertIsNotNone(periods._cache())
			self.assertIs(periods._cache(), outer)
		self.assertIsNone(periods._cache())
