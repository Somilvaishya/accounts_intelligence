"""Tests for the electronic credit ledger rebuilt from the filed GSTR-3B returns (opening, 4C in, 6.1 credit used,
closing), the books' input tax against it (L5: red per period once the books record the set-off, else one amber
per GSTIN), and output tax left after a period's set-off (L6)."""

import frappe

from accounts_intelligence.gst.liability import ledger
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import LiabilityCase
from accounts_intelligence.tests.test_gst_retsum import heads
from accounts_intelligence.tests.test_gst_tieout import retsum


def filed(oth=(0, 0, 0, 0), used=None):
	data = retsum(oth=oth, full=True)
	data["tx_pmt"]["pditc"] = {"i_pdi": 0, **(used or {})}
	return data


class TestLedger(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(ledger.STATUS, {"gstin": COMPANY_GSTIN})
		frappe.db.sql(
			"update `tabJournal Entry` set docstatus = 2 where company_gstin = %s and docstatus = 1", COMPANY_GSTIN
		)
		frappe.db.sql("update `tabGL Entry` set is_cancelled = 1 where voucher_type = 'Journal Entry' and company_gstin = %s",
					  COMPANY_GSTIN)  # fmt: skip

	def accounts(self, kind):
		return {head: account for account, head in ledger.accounts(COMPANY, kind).items()}

	def journal(self, posting_date, rows):
		return frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": posting_date,
			 "accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c}
						  for a, d, c in rows]}
		).submit()  # fmt: skip

	def setoff(self, posting_date, head="cgst", amount=1):
		out, inp = self.accounts("Output")[head], self.accounts("Input")[head]
		return self.journal(posting_date, [(out, amount, 0), (inp, 0, amount)])

	def two_periods(self):
		self.file_3b("102026", filing_date="2026-11-20")
		self.store(filed(oth=(0, 100, 100, 0), used={"c_pdc": 30, "s_pds": 30}), "102026")
		self.file_3b("112026")
		self.store(filed(oth=(10, 0, 0, 0), used={"i_pdi": 5}), "112026")

	def test_closing_carries_from_the_opening(self):
		ledger.set_opening(COMPANY_GSTIN, {"igst": 1, "cgst": 2, "sgst": "3", "cess": 0})
		self.two_periods()
		result = ledger.credit_ledger(COMPANY_GSTIN)
		self.assertEqual(set(result), {"opening", "rows", "setoff_in_books"})
		self.assertEqual(result["opening"], heads(1, 2, 3))
		october, november = result["rows"]
		self.assertEqual(set(october), {"period", "itc_in", "itc_used", "closing", "books_input", "difference", "state"})
		self.assertEqual((october["itc_in"], october["itc_used"]), (heads(0, 100, 100), heads(0, 30, 30)))
		self.assertEqual(october["closing"], heads(1, 72, 73))
		self.assertEqual(november["closing"], heads(6, 72, 73))
		self.assertEqual(november["difference"], {h: round(november["closing"][h] - november["books_input"][h], 2)
												  for h in november["closing"]})  # fmt: skip
		self.assertFalse(result["setoff_in_books"])
		with self.assertRaises(frappe.ValidationError):
			ledger.set_opening(COMPANY_GSTIN, {"cgst": "ten"})

	def test_unreadable_6_1_stops_the_closing_never_zero(self):
		self.file_3b("102026", filing_date="2026-11-20")
		data = filed(oth=(0, 100, 100, 0))
		data.pop("tx_pmt")
		self.store(data, "102026")
		self.file_3b("112026")
		self.store(filed(oth=(10, 0, 0, 0)), "112026")
		october, november = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertEqual((october["itc_in"], october["itc_used"], october["closing"], october["state"]),
						 (heads(0, 100, 100), None, None, "unreadable"))  # fmt: skip
		self.assertEqual((november["closing"], november["difference"], november["state"]), (None, None, "unreadable"))
		self.assertEqual([i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L5"], [])

	def test_books_without_set_off_one_amber_then_red_per_period(self):
		self.two_periods()
		[item] = [i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L5"]
		self.assertEqual((item["severity"], item["period"]), ("amber", "112026"))
		self.assertIn("do not record the GST set-off", item["message"])
		self.setoff("2026-10-31")
		self.assertTrue(ledger.credit_ledger(COMPANY_GSTIN)["setoff_in_books"])
		found = [i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L5"]
		self.assertEqual([(i["severity"], i["period"]) for i in found], [("red", "102026"), ("red", "112026")])
		self.assertEqual(found[0]["area"], "liability")

	def test_a_ledger_that_ties_with_the_books(self):
		self.two_periods()
		self.setoff("2026-10-31")
		rows = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		# opening = what the books hold less what the filed returns moved
		opening = {h: round(rows[0]["books_input"][h] - rows[0]["itc_in"][h] + rows[0]["itc_used"][h], 2) for h in rows[0]["books_input"]}
		ledger.set_opening(COMPANY_GSTIN, opening)
		october = ledger.credit_ledger(COMPANY_GSTIN)["rows"][0]
		self.assertEqual(october["state"], "ties")
		self.assertNotIn("102026", [i["period"] for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L5"])

	def test_set_off_booked_on_the_filing_day_counts_for_the_period(self):
		self.two_periods()
		before = ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"]
		self.setoff("2026-12-15", amount=7)  # November's return was filed on 15 December
		after = ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"]
		self.assertEqual(round(before["cgst"] - after["cgst"], 2), 7)
		self.setoff("2026-12-16", amount=2)  # after the filing: the next period's
		self.assertEqual(ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"], after)

	def test_l6_output_tax_left_after_the_set_off(self):
		self.sale(posting_date="2026-11-10")
		self.two_periods()
		self.setoff("2026-11-30")
		[item] = [i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L6" and i["period"] == "112026"]
		self.assertEqual((item["severity"], item["section"]), ("red", "earlier"))
		left = item["amounts"]
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account") or f"Cash - {frappe.get_cached_value('Company', COMPANY, 'abbr')}"
		out = self.accounts("Output")
		rows = [(out[h], left[h], 0) for h in left if left[h] > 0] + [(out[h], 0, -left[h]) for h in left if left[h] < 0]
		total = round(sum(left.values()), 2)
		rows.append((cash, 0, total) if total > 0 else (cash, -total, 0))
		self.journal("2026-12-15", rows)  # the rest paid in cash on the filing day
		self.assertEqual([i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L6" and i["period"] == "112026"], [])
