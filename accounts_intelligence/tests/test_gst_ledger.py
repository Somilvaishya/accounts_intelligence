"""Tests for the electronic credit ledger rebuilt from the filed GSTR-3B returns (opening, 4C in, 6.1 credit used,
closing), the books' input tax against it (L5: red per period once the books record the set-off, else one amber
per GSTIN), and output tax left after a period's set-off (L6)."""

import frappe

from accounts_intelligence.gst.liability import ledger
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import LiabilityCase
from accounts_intelligence.tests.test_gst_retsum import fixture, heads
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
		self.assertEqual(set(result), {"opening", "opening_set", "rows", "setoff_in_books", "ecrs_opening"})
		self.assertEqual((result["opening"], result["opening_set"]), (heads(1, 2, 3), True))
		october, november = result["rows"]
		self.assertEqual(
			set(october),
			{"period", "itc_in", "itc_used", "closing", "books_input", "difference", "state", "why"},
		)
		self.assertEqual((october["itc_in"], october["itc_used"]), (heads(0, 100, 100), heads(0, 30, 30)))
		self.assertEqual(october["closing"], heads(1, 72, 73))
		self.assertEqual(november["closing"], heads(6, 72, 73))
		self.assertEqual(november["difference"], {h: round(november["closing"][h] - november["books_input"][h], 2)
												  for h in november["closing"]})  # fmt: skip
		self.assertFalse(result["setoff_in_books"])
		with self.assertRaises(frappe.ValidationError):
			ledger.set_opening(COMPANY_GSTIN, {"cgst": "ten"})

	def test_credit_used_per_credit_head_as_gstn_files_it(self):
		"""The owner's Delhi GSTR-3B of October 2026: IGST credit used 18,16,727 (IGST) + 4,24,639 (CGST), CGST credit
		4,81,774, SGST credit 9,06,413 — what its 4(C) brought in, so the ledger closes at nil per head."""
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
		self.file_3b("102026", filing_date="2026-11-20")
		self.store(fixture("delhi_oct_2026.json"), "102026")
		[october] = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertEqual(october["itc_in"], heads(2241366, 481774, 906413))
		self.assertEqual(october["itc_used"], heads(2241366, 481774, 906413))
		self.assertEqual(october["closing"], heads(0, 0, 0))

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
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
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

	def test_books_input_leaves_out_bills_not_claimed_up_to_the_period(self):
		"""Round 3, R4: the books' Input account takes a bill's ITC when it is posted, the credit ledger when a return
		claims it: books input at a period's end leaves out the bills posted by then and not claimed up to it."""
		self.two_periods()
		before = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		bill = self.make_pi(posting_date="2026-10-10", set_posting_time=1, bill_date="2026-10-10")
		self.assertEqual(frappe.db.get_value("Purchase Invoice", bill.name, "ai_itc_status"), "Unclaimed")
		deferred = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertEqual([r["books_input"] for r in deferred], [r["books_input"] for r in before])
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": "112026"})
		october, november = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertEqual(october["books_input"], before[0]["books_input"])  # claimed in a later period
		self.assertEqual(round(november["books_input"]["cgst"] - before[1]["books_input"]["cgst"], 2), 9)
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_claimed_in", "102026")
		october = ledger.credit_ledger(COMPANY_GSTIN)["rows"][0]
		self.assertEqual(round(october["books_input"]["sgst"] - before[0]["books_input"]["sgst"], 2), 9)

	def test_latest_row_is_the_ledgers_row_up_to_the_period(self):
		"""Home reads one row (ledger.latest_row): the Credit ledger page's row of the latest return filed up to the period,
		its books input worked out for it alone, bills claimed after it left out as the whole ledger leaves them."""
		self.two_periods()
		bill = self.make_pi(posting_date="2026-10-10", set_posting_time=1, bill_date="2026-10-10")
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": "112026"})
		october, november = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		for period, row in (("102026", october), ("112026", november), ("122026", november)):
			found = ledger.latest_row(COMPANY_GSTIN, period)
			self.assertEqual({k: found[k] for k in ("period", "books_input", "closing", "state")},
							 {k: row[k] for k in ("period", "books_input", "closing", "state")}, period)  # fmt: skip
		self.assertIsNone(ledger.latest_row(COMPANY_GSTIN, "092026"))

	def roles(self, *extra):
		"""The GSTIN's Electronic Credit Ledger and Unclaimed CGST accounts (GGIL / K.G. Overseas naming) mapped."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import ecl_rows, map_roles, role_row

		map_roles(*ecl_rows(), role_row(COMPANY_GSTIN, account_roles.UNCLAIMED, "CGST", "Unclaimed CGST-Gujarat"),
				  *extra)  # fmt: skip
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		found = {}
		for name, head in account_roles.itc_accounts(COMPANY_GSTIN).items():
			found[("ecl" if "Credit Ledger" in name else "unclaimed", head)] = name
		return found

	def test_a_move_into_the_credit_ledger_and_unclaimed_accounts_changes_nothing(self):
		"""P1-4 (GGIL ACC-JV-2026-05663 / 05664 / 05666, 31-03-2026): Input Tax moved into the GSTIN's "Electronic Credit
		Ledger-<head>-<state>" and "Unclaimed" accounts is still the books' ITC: the books input and L5 are unchanged."""
		self.two_periods()
		self.setoff("2026-10-31")
		before = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		before_issues = [(i["code"], i["period"], i["amounts"]) for i in ledger.issues(COMPANY_GSTIN)]
		mapped = self.roles()
		inputs = self.accounts("Input")
		self.journal("2026-10-31", [(mapped[("ecl", "cgst")], 40, 0), (mapped[("ecl", "sgst")], 40, 0),
									(mapped[("unclaimed", "cgst")], 3, 0),
									(inputs["cgst"], 0, 43), (inputs["sgst"], 0, 40)])  # fmt: skip
		after = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertEqual([r["books_input"] for r in after], [r["books_input"] for r in before])
		self.assertEqual([(i["code"], i["period"], i["amounts"]) for i in ledger.issues(COMPANY_GSTIN)], before_issues)

	def test_set_off_from_the_credit_ledger_account_or_through_tax_payable(self):
		"""P1-4: the set-off of the owner's chart credits the Electronic Credit Ledger account (Dr Output / Cr ECL), or
		takes the credit through a tax payable account (GGIL: Dr <head> Payable / Cr Input): both are credit used, on the
		filing day too."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import role_row

		self.two_periods()
		before = ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"]
		payable = role_row(COMPANY_GSTIN, account_roles.TAX_PAYABLE, "CGST", "C Gst Payable - Gujarat",
						   "Duties and Taxes - _TIRC")  # fmt: skip
		mapped = self.roles(payable)
		self.journal("2026-12-15", [(self.accounts("Output")["cgst"], 7, 0), (mapped[("ecl", "cgst")], 0, 7)])
		self.journal("2026-12-15", [(payable["account"], 2, 0), (self.accounts("Input")["cgst"], 0, 2)])
		result = ledger.credit_ledger(COMPANY_GSTIN)
		self.assertTrue(result["setoff_in_books"])
		self.assertEqual(round(before["cgst"] - result["rows"][1]["books_input"]["cgst"], 2), 9)

	def test_set_off_booked_on_the_filing_day_counts_for_the_period(self):
		self.two_periods()
		before = ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"]
		self.setoff("2026-12-15", amount=7)  # November's return was filed on 15 December
		after = ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"]
		self.assertEqual(round(before["cgst"] - after["cgst"], 2), 7)
		self.setoff("2026-12-16", amount=2)  # after the filing: the next period's
		self.assertEqual(ledger.credit_ledger(COMPANY_GSTIN)["rows"][1]["books_input"], after)

	def test_opening_not_entered_is_not_zero(self):
		"""Final review M8 1: an opening never entered is not a zero opening: every closing is unknown (no false L5)
		and the GSTIN has the setup item D12 until it is entered."""
		from accounts_intelligence.gst import missing

		self.two_periods()
		self.setoff("2026-10-31")
		result = ledger.credit_ledger(COMPANY_GSTIN)
		self.assertEqual((result["opening"], result["opening_set"]), (None, False))
		for row in result["rows"]:
			self.assertEqual((row["closing"], row["difference"], row["state"]), (None, None, "unreadable"))
			self.assertIn("opening is not entered", row["why"])
		self.assertEqual([i for i in ledger.issues(COMPANY_GSTIN) if i["code"] == "L5"], [])
		[d12] = [i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D12"]
		self.assertEqual((d12["gstin"], d12["area"]), (COMPANY_GSTIN, "data"))
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
		self.assertTrue(ledger.credit_ledger(COMPANY_GSTIN)["opening_set"])
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D12"], [])

	def test_issues_read_no_books_balance_a_closing_cannot_use(self):
		"""Round 2 review, item 1: with no opening every closing is unknown, so the books' input balance of each period
		is not read for the issues (the credit ledger page still shows it)."""
		from unittest.mock import patch

		self.two_periods()
		with patch.object(ledger, "_balance", wraps=ledger._balance) as balance:
			ledger.issues(COMPANY_GSTIN)
		self.assertEqual(balance.call_count, 0)
		rows = ledger.credit_ledger(COMPANY_GSTIN)["rows"]
		self.assertTrue(all(row["books_input"] is not None for row in rows))

	def test_an_opening_that_cannot_be_read_is_not_entered(self):
		"""Final review M8 9: a stored opening that is not a figure per head (the column only takes valid JSON) reads as
		not entered, never an error."""
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
		for value in ("[1, 2]", '"5"', "null"):
			frappe.db.set_value(ledger.STATUS, COMPANY_GSTIN, "ledger_opening", value)
			self.assertIsNone(ledger.opening(COMPANY_GSTIN), value)
			self.assertFalse(ledger.credit_ledger(COMPANY_GSTIN)["opening_set"], value)

	def test_a_return_filed_late_is_compared_at_the_next_one_filed_on_time(self):
		"""Final review M8 2: September filed on 25 November takes in October's set-off of 31 October: it is not
		judged ("na", why); October, filed on time, is compared with every set-off up to its own filing."""
		self.setoff("2026-11-25", amount=30)  # September's set-off, on its (late) filing day
		self.setoff("2026-11-25", head="sgst", amount=30)
		self.setoff("2026-10-31", amount=7)  # October's, booked at the month's end
		self.file_3b("092026", filing_date="2026-11-25")
		self.store(filed(oth=(0, 100, 100, 0), used={"c_pdc": 30, "s_pds": 30}), "092026")
		self.file_3b("102026", filing_date="2026-11-26")
		self.store(filed(oth=(0, 1, 1, 0), used={"c_pdc": 7}), "102026")
		rows = {r["period"]: r for r in ledger.credit_ledger(COMPANY_GSTIN)["rows"]}
		october = rows["102026"]
		moved = {h: october["itc_in"][h] - october["itc_used"][h] for h in october["itc_in"]}
		moved = {h: moved[h] + rows["092026"]["itc_in"][h] - rows["092026"]["itc_used"][h] for h in moved}
		ledger.set_opening(COMPANY_GSTIN, {h: round(october["books_input"][h] - moved[h], 2) for h in moved})
		rows = {r["period"]: r for r in ledger.credit_ledger(COMPANY_GSTIN)["rows"]}
		self.assertEqual(rows["102026"]["state"], "ties")
		self.assertEqual((rows["092026"]["state"], rows["092026"]["difference"]), ("na", None))
		self.assertIn("filed late", rows["092026"]["why"])
		self.assertIsNone(rows["102026"]["why"])
		found = [(i["code"], i["period"]) for i in ledger.issues(COMPANY_GSTIN) if i["code"] in ("L5", "L6")]
		self.assertNotIn(("L5", "092026"), found)
		self.assertNotIn(("L6", "092026"), found)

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
