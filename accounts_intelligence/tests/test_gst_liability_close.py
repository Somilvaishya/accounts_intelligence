"""Tests for the figures to file (gstr3b_prepare: 3.1, 3.1.1, 3.2, 4, 5, 6.1 with credit used by section 49(5) and
rule 88A), close steps 7 (GSTR-3B) and 8 (every table), and the GSTR-3B, credit ledger, due date and hand-typed
table endpoints."""

import random
from unittest.mock import patch

import frappe

from accounts_intelligence.gst import api, close
from accounts_intelligence.gst.liability import gstr3b, ledger, retsum
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, this_period
from accounts_intelligence.tests.test_gst_gstr3b import NOV, PERIOD, LiabilityCase
from accounts_intelligence.tests.test_gst_retsum import fixture as retsum_fixture
from accounts_intelligence.tests.test_gst_retsum import heads

PREPARE_KEYS = {"gstin", "period", "3.1", "3.1.1", "3.2", "4", "5", "6.1", "notes", "warnings", "drill", "gstn"}  # drill: round 4; gstn: P1-6


class TestUseCredit(LiabilityCase):
	def test_igst_credit_first_and_used_up_with_the_least_cash(self):
		use, cash = gstr3b.use_credit(heads(100, 50, 50), heads(120, 0, 60))
		self.assertEqual(use["igst"], heads(100, 20, 0))
		self.assertEqual(use["sgst"], heads(0, 0, 50))
		self.assertEqual(cash, heads(0, 30, 0))
		# SGST is short of its own credit: IGST credit goes there first, then is used up on CGST (rule 88A)
		use, cash = gstr3b.use_credit(heads(0, 50, 50), heads(60, 50, 0))
		self.assertEqual(use["igst"], heads(0, 10, 50))
		self.assertEqual(use["cgst"], heads(0, 40, 0))
		self.assertEqual(cash, heads())

	def test_cgst_and_sgst_credit_pay_igst_never_each_other_and_cess_only_cess(self):
		use, cash = gstr3b.use_credit(heads(100, 0, 10, 5), heads(0, 30, 50, 10))
		self.assertEqual(use["cgst"], heads(30))
		self.assertEqual(use["sgst"], heads(40, 0, 10))
		self.assertEqual(use["cess"], heads(0, 0, 0, 5))
		self.assertEqual(cash, heads(30))

	def test_the_books_set_off_is_what_the_delhi_return_filed(self):
		"""The owner's Delhi GSTR-3B of October 2026: tax 18,16,727 / 9,06,413 / 9,06,413 against credit 22,41,366 /
		4,81,774 / 9,06,413 — the set-off worked out from the books is the one filed in its 6.1."""
		filed = retsum.parse(retsum_fixture("delhi_oct_2026.json"))["6.1"]
		use, cash = gstr3b.use_credit(filed["liability"]["other"], heads(2241366, 481774, 906413))
		self.assertEqual(use, filed["itc"])
		self.assertEqual(cash, heads())

	def test_set_off_only_in_cells_a_return_has_and_igst_credit_first(self):
		"""Sections 49(5) and 49A, rule 88A, over many figures: every cell is one GSTN's 6.1 has; CGST or SGST credit is
		used only once IGST credit is used up; credit used plus cash is the tax, head by head."""
		rng = random.Random(88)
		for _ in range(300):
			tax = heads(*(rng.choice((0, rng.randint(1, 500))) for _h in range(4)))
			credit = heads(*(rng.choice((0, rng.randint(1, 500))) for _h in range(4)))
			use, cash = gstr3b.use_credit(tax, credit)
			cells = {(c, t) for c in use for t in use[c] if use[c][t]}
			self.assertLessEqual(cells, retsum.CREDIT_CELLS, (tax, credit))
			if any(sum(use[c].values()) for c in ("cgst", "sgst")):
				self.assertAlmostEqual(sum(use["igst"].values()), credit["igst"], places=2, msg=(tax, credit))
			for h in tax:
				self.assertAlmostEqual(sum(use[c][h] for c in use) + cash[h], tax[h], places=2, msg=(tax, credit))
				self.assertLessEqual(sum(use[h].values()), credit[h] + 0.001)


class TestPrepare(LiabilityCase):
	def test_figures_to_file_of_an_open_period(self):
		self.sale(posting_date=frappe.utils.getdate())
		figures = api.gstr3b_prepare(COMPANY_GSTIN, this_period())
		self.assertEqual(set(figures), PREPARE_KEYS)
		self.assertEqual(set(figures["3.1"]), {"a", "b", "c", "d", "e"})
		self.assertEqual(figures["3.1"]["a"]["cgst"], 9)
		self.assertEqual(set(figures["3.1"]["c"]), {"taxable"})
		self.assertEqual(set(figures["3.1.1"]), {"i", "ii"})
		self.assertEqual(set(figures["3.2"]), {"unreg", "comp", "uin"})
		self.assertEqual(set(figures["4"]), {"A", "B", "C", "D"})
		self.assertEqual(set(figures["4"]["A"]), {"IMPG", "IMPS", "ISRC", "ISD", "OTH"})
		self.assertEqual(set(figures["4"]["D"]), {"RUL", "OTH"})
		self.assertEqual(set(figures["5"]), {"gst", "nongst"})
		pay = figures["6.1"]
		self.assertEqual(set(pay), {"liability", "itc_available", "itc_use", "cash"})
		self.assertEqual(set(pay["itc_use"]), {"igst", "cgst", "sgst", "cess"})
		self.assertEqual(pay["liability"]["other"]["cgst"], figures["3.1"]["a"]["cgst"] + figures["3.1"]["b"]["cgst"])
		self.assertEqual(pay["itc_available"], figures["4"]["C"])  # no opening: this return's 4(C) only
		self.assertTrue(any("4(C) only" in n for n in figures["notes"]))
		self.assertEqual(pay["cash"]["rcm"], pay["liability"]["rcm"])  # reverse charge in cash only

	def test_warnings_above_the_figures_to_file(self):
		"""Round 3, B9: what the return would leave out: reversals due to book in it, bills ready for it and not claimed,
		bills missed in a filed return that can be claimed late in it."""
		from accounts_intelligence.gst import cache, reversal

		period = this_period()
		row = lambda kind, **extra: {"name": "PINV-X", "gstin": COMPANY_GSTIN, "ready_kind": kind, "ready_for": period,  # noqa: E731
									 "late_ok": False, "late_period": None, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0,
									 **extra}  # fmt: skip
		rows = [row("open"), row("open"), row("filed", ready_for="102026", late_ok=True, late_period=period)]
		due = {"code": "V1", "area": "reversal", "severity": "red", "gstin": COMPANY_GSTIN, "period": period,
			   "message": "V1", "action": "V1", "reversal_due": True, "reference_doctype": "Purchase Invoice",
			   "reference_name": "PINV-V1", "amounts": {"igst": 0, "cgst": 1000, "sgst": 1000, "cess": 0}}  # fmt: skip
		with (
			patch.object(cache, "claims", return_value={"rows": rows}),
			patch.object(reversal, "issue_sources", return_value=[lambda gstin=None, today=None: [due]]),
		):
			warnings = api.gstr3b_prepare(COMPANY_GSTIN, period)["warnings"]
		own = {"gstin": COMPANY_GSTIN, "period": period}
		self.assertEqual(
			warnings,
			[
				{"text": "1 reversal to book in this return (V1): ₹2,000.00.",
				 "link": {"page": "reversals", "params": {**own, "state": "due"}}},
				{"text": "2 bills ready for this return are not claimed: ITC ₹36.00.",
				 "link": {"page": "claims", "params": {**own, "tab": "ready", "to": period}}},
				{"text": "1 bill missed in a filed return can be claimed late in this return.",
				 "link": {"page": "claims", "params": {**own, "tab": "missed", "to": period}}},
			],
		)  # fmt: skip
		with patch.object(cache, "claims", return_value={"rows": []}), patch.object(reversal, "issue_sources", return_value=[]):
			self.assertEqual(api.gstr3b_prepare(COMPANY_GSTIN, period)["warnings"], [])

	def test_credit_ledger_balance_counts_once_the_opening_is_entered(self):
		ledger.set_opening(COMPANY_GSTIN, heads(0, 5, 5))
		pay = api.gstr3b_prepare(COMPANY_GSTIN, this_period())["6.1"]
		self.assertEqual(pay["itc_available"]["cgst"], 5 + api.gstr3b_prepare(COMPANY_GSTIN, this_period())["4"]["C"]["cgst"])


class TestCloseSteps(LiabilityCase):
	def step(self, period, key):
		return next(s for s in close.steps(COMPANY_GSTIN, period)["steps"] if s["key"] == key)

	def test_step_7_open_period_with_figures_to_file(self):
		self.sale(posting_date=frappe.utils.getdate())
		step = self.step(this_period(), "filed")
		self.assertEqual((step["title"], step["state"], step["link"]["page"]), ("GSTR-3B: filed", "todo", "gstr3b"))
		self.assertIn("tax payable ₹18.00", step["detail"])
		with patch.object(gstr3b, "prepare", side_effect=AssertionError("next actions work no figures out")):
			close.next_actions(COMPANY_GSTIN)

	def test_step_7_says_when_the_figures_cannot_be_worked_out(self):
		"""Final review M8 10: an error working out the figures to file is said on the step, not raised."""
		with patch.object(gstr3b, "prepare", side_effect=frappe.ValidationError("no GST accounts")):
			step = self.step(this_period(), "filed")
		self.assertEqual(step["state"], "todo")
		self.assertIn("Figures to file could not be worked out: no GST accounts", step["detail"])

	def test_step_7_filed_late(self):
		self.file_3b(filing_date="2026-12-23")
		step = self.step(PERIOD, "filed")
		self.assertEqual(step["state"], "done")
		self.assertIn("3 days late", step["detail"])

	def test_step_8_every_table(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		step = self.step(PERIOD, "tieout")
		self.assertEqual((step["state"], step["link"]["page"]), ("done", "gstr3b"))
		self.assertEqual(step["links"][0]["page"], "ledger")

	def test_step_8_blocked_by_a_differing_table(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data["sup_details"]["osup_det"]["camt"] += 50
		self.store(data)
		step = self.step(PERIOD, "tieout")
		self.assertEqual((step["state"], step["link"]["params"]["tab"]), ("blocked", "3.1"))
		self.assertIn("3.1a", step["detail"])

	def test_step_8_an_explained_differing_table_or_short_interest_does_not_block(self):
		"""Round 3, R3 (spec: every table ties or is explained): an explained L1 / L3 / L4 is not blocking."""
		from accounts_intelligence.gst import issues, red

		self.addCleanup(frappe.db.delete, red.REVIEW, {"rule": ["in", ["L1", "L3"]]})  # rows roll back at class end
		self.sale(posting_date=NOV)
		self.file_3b(filing_date="2027-01-19")  # 30 days late
		data = self.filed_from_books(late_fee={"cgst": 750, "sgst": 750})
		data["sup_details"]["osup_det"]["camt"] += 50
		data["tx_pmt"]["pdcash"][0].update(cpd=100000, spd=100000)  # cash tax: interest due, none paid
		self.store(data)
		step = self.step(PERIOD, "tieout")
		self.assertEqual(step["state"], "blocked")
		self.assertIn("Interest paid short", step["detail"])
		found = {i["code"]: i for i in issues.items(COMPANY_GSTIN) if i["period"] == PERIOD}
		api.explain("L1", found["L1"]["reference_doctype"], found["L1"]["reference_name"], "Other", "In December's return")
		step = self.step(PERIOD, "tieout")
		self.assertEqual(step["state"], "blocked")  # interest still short, not explained
		self.assertIn("3.1a differs from the books, explained.", step["detail"])
		api.explain("L3", found["L3"]["reference_doctype"], found["L3"]["reference_name"], "Other", "Paid by challan")
		step = self.step(PERIOD, "tieout")
		self.assertEqual((step["state"], step["count"]), ("done", 0))
		self.assertIn("Interest paid short, explained.", step["detail"])

	def test_step_8_missing_for_an_unreadable_table(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data.pop("tx_pmt")
		self.store(data)
		step = self.step(PERIOD, "tieout")
		self.assertEqual((step["state"], step["link"]["params"]["tab"]), ("missing", "6.1"))
		self.assertIn("6.1 could not be read", step["detail"])


class TestLiabilityApi(LiabilityCase):
	def test_endpoints_shapes(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		rows = api.gstr3b_periods(COMPANY_GSTIN)
		self.assertEqual(rows[0]["period"], this_period())
		row = next(r for r in rows if r["period"] == PERIOD)
		self.assertEqual(row["status"], "Ties")
		self.assertEqual(api.set_ledger_opening(COMPANY_GSTIN, '{"igst": 1, "cgst": 2, "sgst": 3, "cess": 0}'), {"ok": True})
		self.assertEqual(api.credit_ledger(COMPANY_GSTIN)["opening"], heads(1, 2, 3))
		moved = api.set_due_date(COMPANY_GSTIN, "GSTR-3B", PERIOD, "2026-12-31")
		self.assertEqual((moved["period"], moved["due_date"]), (PERIOD, "2026-12-31"))
		gstr1_row = api.set_due_date(COMPANY_GSTIN, "GSTR-1", PERIOD, "2026-12-14")
		self.assertEqual(gstr1_row["due_date"], "2026-12-14")

	def test_set_filed_tables_returns_the_row(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data.pop("intr_ltfee")
		self.store(data)
		row = api.set_filed_tables(COMPANY_GSTIN, PERIOD, '{"5.1": {"interest": {}, "late_fee": {}}}')
		self.assertEqual((row["tables"]["5.1"]["state"], row["status"]), ("ties", "Ties"))

	def test_roles_and_gstin(self):
		frappe.set_user("Guest")
		try:
			for call in (lambda: api.gstr3b_periods(), lambda: api.credit_ledger(COMPANY_GSTIN),
						 lambda: api.set_ledger_opening(COMPANY_GSTIN, "{}")):  # fmt: skip
				with self.assertRaises(frappe.PermissionError):
					call()
		finally:
			frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			api.credit_ledger("27AAAAA0000A1Z5")
		with self.assertRaises(frappe.ValidationError):
			api.gstr3b_prepare(COMPANY_GSTIN, "13-2026")
