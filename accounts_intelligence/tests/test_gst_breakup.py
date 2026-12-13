"""Tests for the drill-down (round 4, gst/breakup.py): every figure a page shows that sums documents opens them, and
the breakup adds up to the very figure the page shows (rows + reconcile lines = total, on every key of the total);
the endpoints check roles and the GSTIN; rows are capped; drill entries on the responses open the figure. Every
reconcile line says what it is (a bridge backed by documents, rounding within the tolerance, or a difference), "adds_up"
is false while a difference is left, the figure the page showed is checked against the figure worked out now, rows have
keys of their own and titles are words, not keys."""

import copy
import json
import re
from unittest.mock import patch

import frappe
from frappe.utils import flt

from accounts_intelligence.gst import api, breakup, register, tieout
from accounts_intelligence.gst.liability import gstr3b, ledger
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import LiabilityCase, books_return
from accounts_intelligence.tests.test_gst_ledger import filed
from accounts_intelligence.tests.test_gst_retsum import heads
from accounts_intelligence.tests.test_gst_rule37 import Rule37Case
from accounts_intelligence.tests.test_gst_rule42 import Rule42Case
from accounts_intelligence.tests.test_gst_annual import FY, GSTR1, CreditCase, SalesCreditCase
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase
from accounts_intelligence.tests.test_gst_jobwork import JobworkCase
from accounts_intelligence.tests.test_gst_suppliers import SupplierCase
from accounts_intelligence.tests.test_gst_tdstcs import MAY, OPERATOR, SUPECOM_52, TdsTcsCase, account

OCT, NOV = "102026", "112026"


def open_drill(entry: dict) -> dict:
	return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))


# A title that shows a key instead of words: a dotted path (3.1.a, 4.A.IMPG, 6.1.itc_use.igst), a table key (3.1a), a
# snake_case or kebab key (itc_use, 9-interest-payable, 8C-lapsed), a Table 4 part (4A:OTH, (reclaim)), a 4(A) / 4(B) code.
RAW_KEY = re.compile(
	r"\d(\.\d+)*\.[A-Za-z_]|\b\d+\.\d+[a-z]\b|\b[a-z]+_[a-z_]+\b|\b\w+:\w+|\b\d+[A-Z]?-[a-z]|\((reclaim|4C)\)"
	r"|\b(IMPG|IMPS|ISRC|RUL|OTH)\b"
)


def nonzero(line: dict) -> bool:
	return any(abs(v) >= 0.005 for v in line["heads"].values()) or abs(flt(line.get("amount"))) >= 0.005 or bool(
		line.get("count")
	)


class Checks:
	def adds_up(self, result: dict, shown: dict | None = None):
		"""The breakup's total is the figure shown, and rows + reconcile lines make it on every key of the total; every
		line says its kind, adds_up is false exactly when a difference is left, row keys are unique, the title is words."""
		if shown is not None:
			self.assertEqual(result["total"], {k: flt(shown[k], 2) for k in result["total"]})
		for key, value in result["total"].items():
			made = flt(result["rows_total"][key] + sum(line["heads"][key] for line in result["reconcile"]), 2)
			self.assertEqual(made, value, key)
		self.assertNotIn(breakup.UNTRACED, [line["label"] for line in result["reconcile"]], result["reconcile"])
		self.clean(result)
		return result

	def clean(self, result: dict):
		for line in result["reconcile"]:
			self.assertIn(line["kind"], ("bridge", "rounding", "difference"), line)
		differences = [line for line in result["reconcile"] if line["kind"] == "difference" and nonzero(line)]
		self.assertEqual(result["adds_up"], not differences, result["reconcile"])
		keys = [r["key"] for r in result["rows"]]
		self.assertEqual(len(keys), len(set(keys)), keys)
		for r in result["rows"]:
			self.assertTrue(r["key"].startswith(f"{r['doctype']}|{r['name']}|"), r["key"])
		self.assertIsNone(RAW_KEY.search(result["title"]), result["title"])

	def reversal(self, amount, posting_date="2026-10-20", reason="Others"):
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		return create_itc_reversal_journal_entry(posting_date=posting_date, ineligibility_reason=reason,
												 tax_amount=amount, company_gstin=COMPANY_GSTIN)  # fmt: skip


class BreakupCase(Checks, LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(ledger.STATUS, {"gstin": COMPANY_GSTIN})
		frappe.db.sql(
			"update `tabJournal Entry` set docstatus = 2 where company_gstin = %s and docstatus = 1", COMPANY_GSTIN
		)
		frappe.db.sql("update `tabGL Entry` set is_cancelled = 1 where voucher_type = 'Journal Entry' and company_gstin = %s",
					  COMPANY_GSTIN)  # fmt: skip

	def claimed(self, period=OCT, posting_date="2026-10-10", **kwargs):
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1, bill_date=posting_date, **kwargs)
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": period})
		return bill

	def ledger_row(self, period=OCT):
		result = api.credit_ledger(COMPANY_GSTIN)
		return next(r for r in result["rows"] if r["period"] == period)


class TestLedgerBreakup(BreakupCase):
	def test_itc_in_lists_claimed_bills_and_reversals_and_the_filed_gap(self):
		bill = self.claimed()
		entry = self.reversal(2)
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 10, 10, 0)), OCT)
		row = self.ledger_row()
		self.assertEqual(row["drill"]["itc_in"], {"figure": "ledger.itc_in", "gstin": COMPANY_GSTIN, "period": OCT})
		result = self.adds_up(open_drill(row["drill"]["itc_in"]), row["itc_in"])
		self.assertEqual(result["total"], heads(0, 10, 10))
		found = {(r["doctype"], r["name"]): r for r in result["rows"]}
		self.assertEqual((found[("Purchase Invoice", bill.name)]["cgst"], found[("Journal Entry", entry.name)]["cgst"]), (9, -2))
		self.assertEqual(found[("Purchase Invoice", bill.name)]["taxable"], 100)
		self.assertEqual(found[("Purchase Invoice", bill.name)]["party_gstin"], bill.supplier_gstin)
		[gap] = result["reconcile"]
		self.assertEqual(gap["label"], "4(C) as filed less the claim register's 4(C): not explained by documents")
		self.assertEqual((gap["kind"], gap["heads"]["cgst"]), ("difference", 3))  # filed 10, register 9 - 2
		self.assertFalse(result["adds_up"])  # the drawer shows red: the documents do not make the filed figure
		self.assertEqual((result["source"], result["count"], result["truncated"]), ("filed", 2, False))
		self.assertEqual(result["title"], "Credit ledger: ITC in (4(C) as filed)")

	def test_itc_in_adds_up_when_the_filed_figure_is_the_register(self):
		self.claimed()
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 9, 9, 0)), OCT)
		result = self.adds_up(open_drill(self.ledger_row()["drill"]["itc_in"]))
		self.assertTrue(result["adds_up"])
		self.assertEqual([(line["kind"], nonzero(line)) for line in result["reconcile"]], [("difference", False)])

	def test_itc_used_shows_the_tax_it_paid_and_the_per_head_application(self):
		sale = self.sale(posting_date="2026-10-10")
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(books_return(OCT, credit={"igst": {"cgst": 4}, "cgst": {"cgst": 5}}), OCT)
		row = self.ledger_row()
		self.assertEqual(row["itc_used"], heads(4, 5, 0))
		result = self.adds_up(open_drill(row["drill"]["itc_used"]), row["itc_used"])
		self.assertNotIn("taxable", result["total"])  # credit is tax alone
		self.assertEqual([(r["doctype"], r["name"], r["cgst"]) for r in result["rows"]], [("Sales Invoice", sale.name, 9)])
		labels = {line["label"].split(" (")[0]: line["heads"] for line in result["reconcile"]}
		self.assertEqual(labels["Tax other than reverse charge not paid with credit"]["sgst"], -9)
		kinds = {line["label"].split(" (")[0]: line["kind"] for line in result["reconcile"]}
		self.assertEqual(kinds.pop("Tax payable filed in 6.1"), "difference")  # the filed liability against the books
		self.assertEqual(set(kinds.values()), {"bridge"})  # the filed 6.1 says each of these
		cross = next(line for line in result["reconcile"] if line["label"].startswith("Credit of one head"))
		self.assertEqual((cross["heads"]["igst"], cross["heads"]["cgst"]), (4, -4))
		self.assertIn("IGST credit paid CGST ₹4.00", cross["label"])

	def test_books_input_carries_the_balance_and_lists_the_period_vouchers(self):
		self.claimed(posting_date="2026-09-25", period="092026")
		bill = self.claimed()
		unclaimed = self.make_pi(posting_date="2026-10-12", set_posting_time=1, bill_date="2026-10-12")
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 9, 9, 0)), OCT)
		row = self.ledger_row()
		result = self.adds_up(open_drill(row["drill"]["books_input"]), row["books_input"])
		names = {r["name"]: r for r in result["rows"]}
		self.assertEqual(names[bill.name]["cgst"], 9)
		self.assertEqual(names[unclaimed.name]["cgst"], -9)  # posted, not claimed: the ledger does not have it yet
		self.assertIn("not claimed", names[unclaimed.name]["note"])
		self.assertTrue(result["reconcile"][0]["label"].startswith("ITC accounts' balance carried from before 01 Oct 2026"))
		self.assertEqual(result["reconcile"][0]["kind"], "bridge")
		# the bill's Input GL row and its not-claimed row: one document twice, each with a key of its own
		keys = sorted(r["key"] for r in result["rows"] if r["name"] == unclaimed.name)
		self.assertEqual(keys, [f"Purchase Invoice|{unclaimed.name}|gl|1", f"Purchase Invoice|{unclaimed.name}|not-claimed|1"])
		self.assertTrue(result["adds_up"])

	def test_books_input_with_the_credit_ledger_and_unclaimed_accounts(self):
		"""P1-4: the books input's documents include the GSTIN's credit ledger and unclaimed accounts: a move from Input
		into them nets to nil, the set-off from the credit ledger account on the filing day takes the credit out."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import ecl_rows, map_roles

		bill = self.claimed()
		map_roles(*ecl_rows())
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		ecl = {h: a for a, h in account_roles.itc_accounts(COMPANY_GSTIN).items()}
		inputs = {h: a for a, h in ledger.accounts(COMPANY, "Input").items()}
		outputs = {h: a for a, h in ledger.accounts(COMPANY, "Output").items()}

		def journal(day, rows):
			return frappe.get_doc(
				{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": day,
				 "accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c}
							  for a, d, c in rows]}
			).submit()  # fmt: skip

		move = journal("2026-10-31", [(ecl["cgst"], 9, 0), (inputs["cgst"], 0, 9)])
		setoff = journal("2026-11-20", [(outputs["cgst"], 4, 0), (ecl["cgst"], 0, 4)])
		self.file_3b(OCT, filing_date="2026-11-20")  # filed (and locked) after the entries
		self.store(filed(oth=(0, 9, 9, 0)), OCT)
		row = self.ledger_row()
		self.assertEqual(row["books_input"]["cgst"], 5)
		result = self.adds_up(open_drill(row["drill"]["books_input"]), row["books_input"])
		names = {r["name"]: r for r in result["rows"]}
		self.assertEqual((names[bill.name]["cgst"], names[move.name]["cgst"], names[setoff.name]["cgst"]), (9, 0, -4))
		self.assertTrue(result["adds_up"])

	def test_closing_is_the_opening_and_each_return(self):
		ledger.set_opening(COMPANY_GSTIN, heads(1, 2, 3))
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 100, 100, 0), used={"c_pdc": 30, "s_pds": 30}), OCT)
		self.file_3b(NOV)
		self.store(filed(oth=(10, 0, 0, 0), used={"i_pdi": 5}), NOV)
		row = self.ledger_row(NOV)
		result = self.adds_up(open_drill(row["drill"]["closing"]), row["closing"])
		self.assertEqual([r["name"] for r in result["rows"]], [f"{COMPANY_GSTIN}-{OCT}", f"{COMPANY_GSTIN}-{NOV}"])
		self.assertEqual(result["rows"][0]["cgst"], 70)
		self.assertEqual((result["reconcile"][0]["heads"]["sgst"], result["reconcile"][0]["kind"]), (3, "bridge"))
		self.assertTrue(result["adds_up"])

	def test_no_drill_for_a_figure_that_cannot_be_read(self):
		self.file_3b(OCT, filing_date="2026-11-20")
		data = filed(oth=(0, 1, 1, 0))
		data.pop("tx_pmt")
		self.store(data, OCT)
		row = self.ledger_row()
		self.assertEqual(set(row["drill"]), {"itc_in", "books_input"})
		with self.assertRaises(frappe.ValidationError):
			breakup.breakup("ledger.itc_used", COMPANY_GSTIN, OCT)


class TestBreakupEndpoints(BreakupCase):
	def test_unknown_figure_other_gstin_and_bad_period_are_refused(self):
		with self.assertRaises(frappe.ValidationError):
			api.breakup("nothing.here", COMPANY_GSTIN, OCT)
		with self.assertRaises(frappe.ValidationError):
			api.breakup("ledger.itc_in", "27AAACR5055K1Z7", OCT)
		with self.assertRaises(frappe.ValidationError):
			api.breakup("ledger.itc_in", COMPANY_GSTIN, "2026-10")
		with self.assertRaises(frappe.ValidationError):
			api.breakup("ledger.itc_in", "", OCT)  # a ledger is kept per GSTIN

	def test_roles_are_checked(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.breakup("ledger.itc_in", COMPANY_GSTIN, OCT)
			with self.assertRaises(frappe.PermissionError):
				api.breakup_csv("ledger.itc_in", COMPANY_GSTIN, OCT)
		finally:
			frappe.set_user("Administrator")

	def test_rows_are_capped_but_summed_whole_and_csv(self):
		first, second = self.claimed(), self.claimed()
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 18, 18, 0)), OCT)
		with patch.object(breakup, "CAP", 1):
			result = self.adds_up(api.breakup("ledger.itc_in", COMPANY_GSTIN, OCT))
			self.assertEqual((len(result["rows"]), result["count"], result["truncated"]), (1, 2, True))
			self.assertEqual(result["rows_total"]["cgst"], 18)
			api.breakup_csv("ledger.itc_in", COMPANY_GSTIN, OCT)  # every row, past the drawer's cap
		self.assertEqual(frappe.response["type"], "download")
		self.assertTrue(frappe.response["filename"].endswith(".csv"))
		content = frappe.response["filecontent"]
		self.assertIn("Total", content)
		self.assertTrue(first.name in content and second.name in content)
		self.assertNotIn("Stopped at", content)
		self.assertIn("difference", content)  # each line says its kind
		with patch.object(breakup, "CSV_CAP", 1):
			api.breakup_csv("ledger.itc_in", COMPANY_GSTIN, OCT)
		last = frappe.response["filecontent"].strip().splitlines()[-1]
		self.assertEqual(last, "Stopped at 1 of 2 documents: the totals above cover every one")
		self.assertEqual(sum(name in frappe.response["filecontent"] for name in (first.name, second.name)), 1)


def fake(total: dict, rows: list, count=False):
	"""A figure of the test's own: its total and rows as given."""
	spec = frappe._dict(key="test.fake", title="A figure of the test", source="books", gstins="any", company=True,
						period="none", count=count, fn=lambda ask: {"total": total, "rows": rows})  # fmt: skip
	return patch.dict(breakup.FIGURES, {"test.fake": spec})


def docs(n: int, **values) -> list:
	return [breakup.row("", f"D-{i}", None, values) for i in range(n)]


class TestReconcileKinds(BreakupCase):
	def test_rounding_within_half_a_paisa_a_document_up_to_a_rupee_else_a_difference(self):
		cases = [  # (documents, total CGST, kind of the line left)
			(2, 2.01, "rounding"), (2, 2.02, "difference"), (400, 400.9, "rounding"), (400, 401.5, "difference"),
			(0, 0.01, "difference"),
		]  # fmt: skip
		for n, total, kind in cases:
			with self.subTest(n=n, total=total), fake({"cgst": total}, docs(n, cgst=1)):
				result = breakup.breakup("test.fake", COMPANY_GSTIN)
				[left] = result["reconcile"]
				self.assertEqual((left["kind"], left["heads"]["cgst"]), (kind, flt(total - n, 2)))
				self.assertEqual(left["label"], breakup.ROUNDING if kind == "rounding" else breakup.UNTRACED)
				self.assertEqual(result["adds_up"], kind == "rounding")
				self.clean(result)

	def test_rounding_worked_out_from_unrounded_amounts_is_rounding_whatever_its_size(self):
		# India Compliance's report rows: 400 documents of CGST 0.004 each, unrounded; the table is their sum rounded
		rows = [dict(breakup.row("", f"D-{i}", None, {"cgst": 0.004}), raw={"cgst": 0.004}) for i in range(400)]
		with fake({"cgst": 1.6}, rows):
			result = breakup.breakup("test.fake", COMPANY_GSTIN)
		[left] = result["reconcile"]
		self.assertEqual((left["kind"], left["heads"]["cgst"]), ("rounding", 1.6))  # past ₹1, but worked out
		self.assertIn("worked out from their unrounded amounts", left["label"])
		self.assertTrue(result["adds_up"])
		self.assertNotIn("raw", result["rows"][0])
		rows = [dict(breakup.row("", f"D-{i}", None, {"cgst": 0.004}), raw={"cgst": 0.004}) for i in range(400)]
		with fake({"cgst": 4.6}, rows):  # 3 more than the documents' rounding: not traced
			result = breakup.breakup("test.fake", COMPANY_GSTIN)
		rounding, untraced = result["reconcile"]
		self.assertEqual((rounding["heads"]["cgst"], untraced["heads"]["cgst"], untraced["kind"]), (1.6, 3, "difference"))

	def test_each_head_is_judged_on_its_own(self):
		with fake({"igst": 0.01, "cgst": 5}, docs(2, cgst=1)):
			result = breakup.breakup("test.fake", COMPANY_GSTIN)
		rounding, untraced = result["reconcile"]
		self.assertEqual((rounding["kind"], rounding["heads"]["igst"], rounding["heads"]["cgst"]), ("rounding", 0.01, 0))
		self.assertEqual((untraced["kind"], untraced["heads"]["igst"], untraced["heads"]["cgst"]), ("difference", 0, 3))
		self.assertFalse(result["adds_up"])

	def test_rows_of_one_document_have_keys_of_their_own(self):
		rows = [breakup.row("Sales Invoice", "S-1", None, {"cgst": 1}, line="3.1a"),
				breakup.row("Sales Invoice", "S-1", None, {"cgst": 1}, line="3.1c"),
				breakup.row("Sales Invoice", "S-1", None, {"cgst": 1}, line="3.1c"), *docs(1, cgst=1)]  # fmt: skip
		with fake({"cgst": 4}, rows):
			result = breakup.breakup("test.fake", COMPANY_GSTIN)
		self.assertEqual([r["key"] for r in result["rows"]],
						 ["Sales Invoice|S-1|3.1a|1", "Sales Invoice|S-1|3.1c|1", "Sales Invoice|S-1|3.1c|2", "|D-0|doc|1"])  # fmt: skip
		self.assertNotIn("line", result["rows"][0])


class TestShownFigure(BreakupCase):
	def test_the_figure_the_page_showed_is_checked_against_the_figure_now(self):
		with fake({"cgst": 2, "sgst": 2}, docs(2, cgst=1, sgst=1)):
			same = breakup.breakup("test.fake", COMPANY_GSTIN, shown={"cgst": 2, "sgst": 2.01})  # within the tolerance
			moved = breakup.breakup("test.fake", COMPANY_GSTIN, shown={"cgst": 5, "sgst": 2},
									shown_at="2026-12-12T10:15:00+05:30")  # fmt: skip
			text = breakup.breakup("test.fake", COMPANY_GSTIN, shown=json.dumps({"cgst": 5, "sgst": 2}))
			amount = breakup.breakup("test.fake", COMPANY_GSTIN, shown="9")
		self.assertTrue(same["adds_up"])
		self.assertEqual((same["reconcile"], same["total"]), ([], {"cgst": 2, "sgst": 2}))
		self.adds_up(moved, {"cgst": 5, "sgst": 2})  # the drawer's figure is the one clicked; the line takes it there
		[line] = moved["reconcile"]
		self.assertEqual((line["kind"], line["heads"]["cgst"], line["heads"]["sgst"]), ("difference", 3, 0))
		self.assertEqual(line["label"], "The page showed CGST ₹5.00, SGST ₹2.00 (worked out 12 Dec 2026 10:15); now CGST "
						 "₹2.00, SGST ₹2.00: Refresh the page")  # fmt: skip
		self.assertFalse(moved["adds_up"])
		self.assertEqual(text["reconcile"], [dict(line, label=line["label"].replace(" (worked out 12 Dec 2026 10:15)", ""))])
		[line] = amount["reconcile"]  # one number for a figure of amounts: their sum
		self.assertEqual((line["amount"], line["label"]), (5, "The page showed ₹9.00; now ₹4.00: Refresh the page"))
		self.assertEqual(amount["total"], {"cgst": 2, "sgst": 2})
		self.assertFalse(amount["adds_up"])

	def test_a_count_figure_compares_the_count(self):
		with fake({}, docs(3), count=True):
			self.assertTrue(breakup.breakup("test.fake", COMPANY_GSTIN, shown=3)["adds_up"])
			result = breakup.breakup("test.fake", COMPANY_GSTIN, shown=5)
		[line] = result["reconcile"]
		self.assertEqual((line["count"], line["kind"], result["adds_up"]), (2, "difference", False))
		self.assertEqual(line["label"], "The page showed 5 documents; now 3 documents: Refresh the page")

	def test_the_endpoint_takes_what_the_page_showed_outside_the_cache(self):
		bill = self.claimed(NOV, posting_date="2026-11-05")
		tile = api.overview(COMPANY_GSTIN)["gstins"][0]["tiles"]
		entry = tile["drill"]["claimed"]
		ask = {"figure": entry["figure"], "gstin": entry["gstin"], "period": entry["period"], "extra": entry["extra"]}
		self.assertTrue(api.breakup(**ask, shown=json.dumps(tile["claimed"]))["adds_up"])
		moved = api.breakup(**ask, shown=json.dumps(dict(tile["claimed"], cgst=0)), shown_at="2026-12-12T09:00:00+05:30")
		self.assertFalse(moved["adds_up"])
		self.assertIn("(worked out 12 Dec 2026 09:00)", moved["reconcile"][-1]["label"])
		self.assertIn(bill.name, [r["name"] for r in moved["rows"]])
		self.assertTrue(api.breakup.fresh_path.endswith("._breakup"))
		with self.assertRaises(frappe.ValidationError):
			api.breakup(**ask, shown="not a figure")


class TestTitles(BreakupCase):
	def test_every_registered_figure_is_named_in_words(self):
		self.assertGreater(len(breakup.FIGURES), 30)
		for key, spec in breakup.FIGURES.items():
			self.assertIsNone(RAW_KEY.search(spec.title), key)

	def test_every_line_to_file_and_table_4_part_has_a_title_in_words(self):
		for path in [*breakup.prepare_paths({"3.2": {"unreg": [{"pos": "29"}], "comp": [{"pos": "07"}],
												 "uin": [{"pos": "97"}]}}), "3.2.unreg.33"]:  # fmt: skip
			self.assertIsNone(RAW_KEY.search(breakup.prepare_title(path)), path)
		for part in ("4A:IMPG", "4A:IMPS", "4A:ISRC", "4A:ISD", "4A:OTH", "4B:RUL", "4B:OTH", "reclaim", "4C"):
			self.assertIsNone(RAW_KEY.search(breakup.part_title(part)), part)
		for table in gstr3b.TABLES:
			self.assertIsNone(RAW_KEY.search(breakup.table_title(table)), table)


def at(value, path: str):
	"""The figure a page shows at a dotted path of a response (3.1.a, 4.A.OTH, 6.1.itc_use.igst, 3.2.unreg.29...)."""
	parts = path.split(".")
	if path.startswith("3.1.1."):
		return {"taxable": value["3.1.1"][parts[3]]["taxable"]}
	if path.startswith("3.1."):
		return value["3.1"][parts[2]]
	if path.startswith("3.2."):
		lines = [r for r in value["3.2"][parts[2]] if r["pos"] == ".".join(parts[3:])]
		return {"taxable": sum(r["taxable"] for r in lines), "igst": sum(r["igst"] for r in lines)}
	if path.startswith("5."):
		return {"taxable": value["5"][parts[1]]["inter"] + value["5"][parts[1]]["intra"]}
	found = value
	for part in [parts[0], *parts[1:]] if not path.startswith("6.1") else ["6.1", *parts[2:]]:
		found = found[part]
	return found


class TestGstr3bBreakup(BreakupCase):
	def month(self):
		"""November: taxable, exempt and reverse-charge supplies, a claimed bill, a reversal."""
		self.sale(posting_date="2026-11-10")
		self.sale(posting_date="2026-11-11", item_code="_Test Nil Rated Item", rate=50, is_in_state=0)
		self.make_pi(posting_date="2026-11-12", set_posting_time=1, bill_date="2026-11-12",
					 supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1)  # fmt: skip
		self.claimed(NOV, posting_date="2026-11-05")
		self.reversal(1, posting_date="2026-11-20", reason="As per rules 42 & 43 of CGST Rules")

	def test_every_table_books_and_filed_adds_up(self):
		self.month()
		self.file_3b(NOV, filing_date="2026-12-15")
		data = books_return(NOV, credit={"cgst": {"cgst": 3}})
		data["sup_details"]["osup_det"]["camt"] += 5  # filed 3.1(a) CGST 5 more than the books
		self.store(data, NOV)
		row = next(r for r in api.gstr3b_periods(COMPANY_GSTIN) if r["period"] == NOV)
		self.assertEqual(set(row["tables"]), set(gstr3b.TABLES))
		opened = 0
		for table, value in row["tables"].items():
			for side in ("books", "filed"):
				if value.get(side) is None:
					continue
				entry = value["drill"][side]
				self.assertEqual((entry["figure"], entry["extra"]), (f"3b.{side}", f"table={table}"))
				result = self.adds_up(open_drill(entry), value[side])
				opened += 1
				if table in breakup.TAX_ONLY:
					self.assertNotIn("taxable", result["total"])
		self.assertEqual(opened, 2 * len(gstr3b.TABLES))
		a = open_drill(row["tables"]["3.1a"]["drill"]["filed"])
		self.assertEqual((a["reconcile"][-1]["heads"]["cgst"], a["reconcile"][-1]["kind"]), (5, "difference"))
		self.assertEqual(a["reconcile"][-1]["label"], "3.1(a) as filed less the books: not explained by documents")
		self.assertEqual(a["title"], "GSTR-3B: 3.1(a) Outward taxable supplies — as filed")
		self.assertFalse(a["adds_up"])
		self.assertEqual([r["doctype"] for r in a["rows"]], ["Sales Invoice"])
		c = open_drill(row["tables"]["3.1c"]["drill"]["books"])
		self.assertEqual((c["total"]["taxable"], [r["taxable"] for r in c["rows"]]), (50, [50]))
		d = open_drill(row["tables"]["3.1d"]["drill"]["books"])
		self.assertEqual({r["doctype"] for r in d["rows"]}, {"Purchase Invoice"})
		four = open_drill(row["tables"]["4C"]["drill"]["books"])
		self.assertEqual({r["doctype"] for r in four["rows"]}, {"Journal Entry", "Purchase Invoice"})

	def test_books_changed_since_worked_out_is_a_line(self):
		self.month()
		self.file_3b(NOV, filing_date="2026-12-15")
		self.store(books_return(NOV), NOV)
		row = next(r for r in api.gstr3b_periods(COMPANY_GSTIN) if r["period"] == NOV)
		name = gstr3b.name_of(COMPANY_GSTIN, NOV)
		stored = frappe.parse_json(frappe.db.get_value(gstr3b.DOCTYPE, name, "books"))
		stored["3.1a"]["cgst"] += 2  # as if a document changed without marking the period stale
		frappe.db.set_value(gstr3b.DOCTYPE, name, "books", frappe.as_json(stored))
		row = next(r for r in api.gstr3b_periods(COMPANY_GSTIN) if r["period"] == NOV)
		result = self.adds_up(open_drill(row["tables"]["3.1a"]["drill"]["books"]), row["tables"]["3.1a"]["books"])
		self.assertTrue(result["reconcile"][0]["label"].startswith("The figure as worked out on "), result["reconcile"])
		self.assertIn("less its documents now: not explained by documents", result["reconcile"][0]["label"])
		self.assertEqual((result["reconcile"][0]["heads"]["cgst"], result["reconcile"][0]["kind"]), (2, "difference"))
		self.assertFalse(result["adds_up"])
		self.assertEqual(result["title"], "GSTR-3B: 3.1(a) Outward taxable supplies — books")

	def test_interest_and_late_fee_due_and_paid(self):
		self.sale(posting_date="2026-10-10")
		self.file_3b(OCT, filing_date="2026-11-30")  # due 20 Nov: 10 days late
		self.store(books_return(OCT, interest={"cgst": 0.01}, late_fee={"cgst": 100, "sgst": 100}), OCT)
		self.file_3b(NOV)
		self.store(books_return(NOV, interest={"cgst": 1, "sgst": 1}), NOV)
		row = next(r for r in api.gstr3b_periods(COMPANY_GSTIN) if r["period"] == OCT)
		for kind in ("interest", "late_fee"):
			value = row[kind]
			self.assertEqual(set(value["drill"]), {"due", "paid"})
			self.adds_up(open_drill(value["drill"]["due"]), value["due"])
			self.adds_up(open_drill(value["drill"]["paid"]), value.get("settled") or value["paid"])
		due = open_drill(row["interest"]["drill"]["due"])
		self.assertIn("× 18% × 10 days ÷ 365", due["rows"][0]["note"])
		paid = open_drill(row["interest"]["drill"]["paid"])
		self.assertEqual([r["name"] for r in paid["rows"]], [f"{COMPANY_GSTIN}-{OCT}", f"{COMPANY_GSTIN}-{NOV}"])
		fee = open_drill(row["late_fee"]["drill"]["due"])
		self.assertIn("10 days × ₹25", fee["rows"][0]["note"])

	def test_every_line_to_file_adds_up(self):
		ledger.set_opening(COMPANY_GSTIN, heads(5, 1, 1))
		self.sale(posting_date="2026-12-05")
		self.sale(posting_date="2026-12-06", item_code="_Test Nil Rated Item", rate=50, is_in_state=0)
		self.make_pi(posting_date="2026-12-07", set_posting_time=1, bill_date="2026-12-07",
					 supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1)  # fmt: skip
		self.claimed("122026", posting_date="2026-12-03")
		self.reversal(1, posting_date="2026-12-08")
		result = api.gstr3b_prepare(COMPANY_GSTIN, "122026")
		self.assertIn("6.1.itc_use.igst", result["drill"])
		for path, entry in result["drill"].items():
			found = self.adds_up(open_drill(entry), at(result, path))
			self.assertEqual(entry["extra"], f"path={path}")
			if path == "6.1.liability.other":
				self.assertEqual([r["doctype"] for r in found["rows"]], ["Sales Invoice"])
		use = open_drill(result["drill"]["6.1.itc_use.igst"])
		self.assertEqual(use["total"]["cgst"], result["6.1"]["itc_use"]["igst"]["cgst"])
		titles = {path: open_drill(entry)["title"] for path, entry in result["drill"].items()}
		self.assertEqual(titles["3.1.a"], "GSTR-3B to file: 3.1(a) Outward taxable supplies")
		self.assertEqual(titles["3.1.1.ii"], "GSTR-3B to file: 3.1.1(ii) Supplies through e-commerce operators paying "
						 "tax under section 9(5)")  # fmt: skip
		self.assertEqual(titles["4.A.IMPG"], "GSTR-3B to file: 4(A)(1) Import of goods")
		self.assertEqual(titles["5.nongst"], "GSTR-3B to file: 5 Non-GST inward supplies")
		self.assertEqual(titles["6.1.itc_use.igst"], "GSTR-3B to file: 6.1 Tax paid with IGST credit")
		self.assertEqual(titles["6.1.liability.rcm"], "GSTR-3B to file: 6.1 Tax payable under reverse charge")
		self.assertEqual(len(set(titles.values())), len(titles))  # each line its own title

	def test_a_supply_to_an_unregistered_person_names_the_state(self):
		self.assertEqual(breakup.prepare_title("3.2.unreg.29"), "3.2 Supplies to unregistered persons — Karnataka")
		self.assertEqual(breakup.prepare_title("3.2.uin.07"), "3.2 Supplies to UIN holders — Delhi")
		self.assertEqual(breakup.prepare_title("3.2.comp.97"), "3.2 Supplies to composition taxable persons — Other Territory")

	def test_table4_lines_add_up(self):
		self.claimed(NOV, posting_date="2026-11-05")
		self.reversal(1, posting_date="2026-11-20")
		self.file_3b(NOV)
		self.store(filed(oth=(0, 10, 10, 0)), NOV)
		result = api.table4(COMPANY_GSTIN, NOV)
		self.assertIn("filed.4C", result["drill"])
		filed_4 = frappe.parse_json(result["record"]["filed"])
		for key, entry in result["drill"].items():
			side, *path = key.split(".")
			shown = {"books": result["books"], "ready": result["ready"], "filed": filed_4}[side]
			for part in path:
				shown = shown[part]
			self.adds_up(open_drill(entry), shown)
		gap = open_drill(result["drill"]["filed.4C"])
		self.assertEqual(gap["reconcile"][0]["heads"]["cgst"], 2)  # filed 10, register 9 - 1
		self.assertEqual(gap["title"], "Table 4: 4(C) Net ITC available — as filed")
		titles = {key: open_drill(entry)["title"] for key, entry in result["drill"].items()}
		self.assertEqual(titles["books.reclaim"], "Table 4: Reclaims of ITC reversed earlier (4(A)(5) and 4(D)(1)) — claim "
						 "register")  # fmt: skip
		self.assertEqual(titles["ready.OTH"], "Table 4: 4(A)(5) All other ITC — bills ready to claim")
		self.assertEqual(len(set(titles.values())), len(titles))
		ready = open_drill(result["drill"]["ready.OTH"])
		shown = result["ready"]["OTH"]
		self.assertTrue(breakup.breakup(ready["figure"], COMPANY_GSTIN, NOV, extra="row=OTH", shown=shown)["adds_up"])
		other = dict(shown, cgst=flt(shown["cgst"]) + 7)
		moved = self.adds_up(breakup.breakup(ready["figure"], COMPANY_GSTIN, NOV, extra="row=OTH", shown=other), other)
		self.assertFalse(moved["adds_up"])


class TestClaimsAndVerdict(BreakupCase):
	def test_every_overview_tile_opens_its_bills(self):
		self.claimed(NOV, posting_date="2026-11-05")
		self.make_pi(posting_date="2026-11-06", set_posting_time=1, bill_date="2026-11-06")
		result = api.overview(COMPANY_GSTIN)
		for tiles in (result["gstins"][0]["tiles"], result["overall"]["tiles"]):
			self.assertEqual(set(tiles["drill"]), set(breakup.TILES))
			for tile, entry in tiles["drill"].items():
				found = self.adds_up(open_drill(entry), tiles[tile])
				self.assertEqual(found["count"], tiles[tile]["count"], tile)
				# the sum of its rows by construction: only the figure the page showed can tell it moved
				self.assertTrue(self.shown(entry, tiles[tile])["adds_up"], tile)
		tile = result["overall"]["tiles"]["claimed"]
		moved = self.adds_up(self.shown(result["overall"]["tiles"]["drill"]["claimed"], dict(tile, cgst=tile["cgst"] + 1)))
		self.assertFalse(moved["adds_up"])
		self.assertEqual(moved["reconcile"][-1]["kind"], "difference")
		recount = self.shown(result["overall"]["tiles"]["drill"]["claimed"], dict(tile, count=tile["count"] + 2))
		self.assertEqual((recount["adds_up"], recount["reconcile"][-1]["count"]), (False, 2))
		claimed = open_drill(result["overall"]["tiles"]["drill"]["claimed"])
		self.assertEqual(claimed["gstin"], COMPANY_GSTIN)
		self.assertTrue(all(r["doctype"] in ("Purchase Invoice", "Bill of Entry", "ISD Recipient Invoice") for r in claimed["rows"]))
		whole = api.overview()["overall"]["tiles"]
		self.assertEqual(whole["drill"]["claimed"]["gstin"], "")  # the company as a whole
		self.adds_up(open_drill(whole["drill"]["claimed"]), whole["claimed"])

	def shown(self, entry, shown):
		return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry.get("extra"), shown=shown)

	def test_claims_rows_carry_taxable_value_and_a_class_total_opens_its_bills(self):
		"""Owner 2026-12-13: the Claims tables show the taxable value, and each "Totals by class" amount opens the
		bills of that class (claims.tile with cls)."""
		from accounts_intelligence.gst import views

		bill = self.claimed(NOV, posting_date="2026-11-05")
		row = next(r for r in views.claims("Claimed", COMPANY_GSTIN)["rows"] if r["name"] == bill.name)
		self.assertEqual(row["taxable"], 100)
		entry = breakup.drill("claims.tile", COMPANY_GSTIN, "", tile="claimed", cls=row["cls"])
		found = open_drill(entry)
		self.assertIn(bill.name, [r["name"] for r in found["rows"]])
		self.assertTrue(all(r["name"] != "x" for r in found["rows"]))
		other = open_drill(breakup.drill("claims.tile", COMPANY_GSTIN, "", tile="claimed", cls="Import of goods"))
		self.assertNotIn(bill.name, [r["name"] for r in other["rows"]])

	def test_verdict_amounts_open_the_issues_behind_them(self):
		from accounts_intelligence.gst import cache

		bill = self.make_pi(posting_date="2026-11-06", set_posting_time=1, bill_date="2026-11-06")
		items = {COMPANY_GSTIN: [
			{"code": "R15", "area": "itc", "severity": "red", "explained": False, "section": "current", "period": NOV,
			 "message": "lost", "reference_doctype": "Purchase Invoice", "reference_name": bill.name,
			 "amounts": heads(0, 9, 9)},
			{"code": "R15", "area": "itc", "severity": "amber", "explained": False, "section": "current", "period": NOV,
			 "message": "before", "before_start": True, "reference_doctype": "Purchase Invoice",
			 "reference_name": bill.name, "amounts": heads(0, 1, 1)},
			{"code": "V1", "area": "reversal", "severity": "red", "explained": True, "section": "current", "period": NOV,
			 "message": "reverse", "reversal_due": True, "reference_doctype": "Purchase Invoice",
			 "reference_name": bill.name, "amounts": heads(0, 4.5, 4.5)},
		]}  # fmt: skip
		with patch.object(cache, "issues_of", return_value=items):
			result = api.verdict(COMPANY_GSTIN)
			lines = {line.get("kind"): line for line in result["lines"] if line.get("drill")}
			self.assertEqual(set(lines), {"r15", "before_start", "reversals"})
			titles = set()
			for line in lines.values():
				found = self.adds_up(open_drill(line["drill"]["amount"]))
				self.assertEqual(flt(sum(found["total"].values()), 2), line["amount"])
				self.assertEqual(found["rows"][0]["name"], bill.name)
				self.assertTrue(self.shown(line["drill"]["amount"], line["amount"])["adds_up"])
				moved = self.adds_up(self.shown(line["drill"]["amount"], line["amount"] + 5))
				self.assertFalse(moved["adds_up"])
				self.assertEqual(moved["reconcile"][-1]["amount"], 5)
				titles.add(found["title"])
			self.assertEqual(len(titles), 3)


class TestRule42Breakup(Checks, Rule42Case):
	def test_every_month_figure_and_the_year_add_up(self):
		self.sales()
		self.common()
		self.common(asset=True)
		self.reversal(1, posting_date="2026-11-20", reason="As per rules 42 & 43 of CGST Rules")
		result = api.rule42(COMPANY_GSTIN, "2026-2027")
		month = next(m for m in result["months"] if m["period"] == NOV)
		self.assertEqual(set(month["drill"]), set(breakup.RULE42_FIELDS))
		for field, entry in month["drill"].items():
			shown = month[field] if isinstance(month[field], dict) else {"taxable": month[field]}
			self.adds_up(open_drill(entry), shown)
		required = open_drill(month["drill"]["required"])
		self.assertEqual(sorted(r["note"].split(":")[0] for r in required["rows"]), ["Rule 42", "Rule 43"])
		for field, entry in result["annual"]["drill"].items():
			self.adds_up(open_drill(entry), result["annual"][field])
		reversals = api.reversals(COMPANY_GSTIN, "Rule 42")
		due = next(r for r in reversals["rows"] if r["period_due"] == NOV and r["state"] == "due")
		self.adds_up(open_drill(due["drill"]["amounts"]), due)
		for total in reversals["totals"]:
			found = self.adds_up(open_drill(total["drill"]["amounts"]), total)
			self.assertEqual(found["count"], total["count"])
			entry = total["drill"]["amounts"]
			self.assertTrue(breakup.breakup(entry["figure"], "", "", extra=entry["extra"], shown=total)["adds_up"])
			moved = breakup.breakup(entry["figure"], "", "", extra=entry["extra"], shown=dict(total, count=total["count"] + 1))
			self.assertFalse(moved["adds_up"])


class TestRule37Breakup(Checks, Rule37Case):
	def row_of(self, bill):
		result = api.reversals(COMPANY_GSTIN, "Rule 37")
		return next(r for r in result["rows"] if r["reference_name"] == bill.name)

	def test_a_rule_37_row_and_its_total_add_up(self):
		"""Round 6: the bill and each payment made on it by day 180 are rows (the payment with the ITC on the part it
		paid, taken off), so what is reversed is document-backed; a payment after day 180 is not a row."""
		bill = self.bill()
		payment = self.pay(bill, 59, "2026-06-01")
		late = self.pay(bill, 10, "2026-10-20")  # after day 180: lowers what is unpaid today only
		found = self.adds_up(open_drill(self.row_of(bill)["drill"]["amounts"]))
		self.assertEqual(found["total"], heads(0, 4.5, 4.5))
		rows = {r["name"]: r for r in found["rows"]}
		self.assertEqual(set(rows), {bill.name, payment.name})
		self.assertNotIn(late.name, rows)
		self.assertEqual((rows[bill.name]["cgst"], rows[payment.name]["doctype"], rows[payment.name]["cgst"]),
						 (9, "Payment Entry", -4.5))  # fmt: skip
		self.assertIn("59.00", rows[payment.name]["note"])
		self.assertEqual([line["kind"] for line in found["reconcile"] if nonzero(line)], [])
		[note] = found["reconcile"]
		self.assertIn("day 180", note["label"])
		self.assertTrue(found["adds_up"])

	def test_journal_entries_debit_notes_and_unallocated_payments_are_rows(self):
		"""Round 6: a journal entry and a debit note against the bill by day 180 are rows; so is the part of the
		supplier's unallocated payments that pays this bill after its older bills (oldest first, as Rule 37 is worked
		out): the rows make the unpaid share with no difference."""
		older, bill = self.bill(invoice_date="2026-04-05"), self.bill()
		self.only(older, bill)
		advance = self.advance(bill, 150, "2026-06-01")  # 118 pays the older bill first, 32 this one
		journal_entry = self.journal_payment(bill, 20, "2026-07-01")
		note = self.make_pi(is_return=1, return_against=bill.name, qty=-1, rate=50, posting_date="2026-08-01",
							set_posting_time=1, bill_date="2026-08-01")  # fmt: skip
		self.journal_payment(bill, 30, "2026-11-01", against_bill=False)  # after day 180
		row = self.row_of(bill)
		self.assertEqual(row["unpaid"], 7)  # 118 − 20 − 59 − 32
		found = self.adds_up(open_drill(row["drill"]["amounts"]))
		self.assertEqual(found["total"], heads(0, 0.53, 0.53))
		rows = {r["name"]: r for r in found["rows"]}
		self.assertEqual(set(rows), {bill.name, journal_entry.name, note.name, advance.name})
		self.assertEqual((rows[journal_entry.name]["doctype"], rows[journal_entry.name]["cgst"]), ("Journal Entry", -1.53))
		self.assertEqual((rows[note.name]["doctype"], rows[note.name]["cgst"]), ("Purchase Invoice", -4.5))
		self.assertEqual((rows[advance.name]["doctype"], rows[advance.name]["cgst"]), ("Payment Entry", -2.44))
		self.assertIn("older bills", rows[advance.name]["note"])
		self.assertNotIn("difference", [line["kind"] for line in found["reconcile"] if nonzero(line)])
		self.assertTrue(found["adds_up"])

	def test_a_payment_beyond_the_bill_is_a_bridge(self):
		"""Round 6: paid more than the bill by day 180 (a debit note after it was paid in full) leaves nothing unpaid; a
		draft reversal row still opens and the overpaid part is a bridge, not a difference."""
		bill = self.bill()
		self.booked(bill, status="Draft")
		self.journal_payment(bill, 118, "2026-06-01")
		self.make_pi(is_return=1, return_against=bill.name, qty=-1, rate=50, posting_date="2026-07-01", set_posting_time=1,
					 bill_date="2026-07-01")  # fmt: skip
		row = self.row_of(bill)
		self.assertEqual((row["state"], row["cgst"]), ("due", 0))
		found = self.adds_up(open_drill(row["drill"]["amounts"]))
		[over] = [line for line in found["reconcile"] if nonzero(line)]
		self.assertEqual((over["kind"], over["heads"]["cgst"]), ("bridge", 4.5))
		self.assertTrue(found["adds_up"])

	def test_a_rule_37_part_the_payment_ledger_does_not_give_is_a_difference(self):
		bill = self.bill()
		self.pay(bill, 59, "2026-06-01")
		result = api.reversals(COMPANY_GSTIN, "Rule 37")
		row = next(r for r in result["rows"] if r["reference_name"] == bill.name)
		with patch.object(breakup, "rule37_paid", return_value=None):  # the payment ledger cannot say
			found = open_drill(row["drill"]["amounts"])
		[gap] = found["reconcile"]
		self.assertEqual((gap["label"], gap["kind"], gap["heads"]["cgst"]),
						 ("Unpaid at day 180 not traced to payments", "difference", -4.5))  # fmt: skip
		self.assertFalse(found["adds_up"])
		[total] = [t for t in result["totals"] if t["rule"] == "Rule 37" and t["state"] == "due"]
		whole = open_drill(total["drill"]["amounts"])
		self.assertEqual((whole["total"]["cgst"], whole["count"]), (total["cgst"], total["count"]))
		self.assertIn(bill.name, [r["name"] for r in whole["rows"]])


class TestTdsTcsBreakup(Checks, TdsTcsCase):
	def test_portal_books_difference_and_operator_figures_add_up(self):
		self.set_account("TDS", "GST TDS CGST Receivable", "CGST")
		self.set_account("TDS", "GST TDS SGST Receivable", "SGST")
		self.set_account("TCS", "GST TCS Receivable")  # no head: compared on the total
		self.credit()
		self.credit(kind="TCS", party=OPERATOR, cgst=1, sgst=1)
		self.log(MAY, "2026-06-20 10:00:00")
		self.book({"GST TDS CGST Receivable": 100, "GST TDS SGST Receivable": 60, "GST TCS Receivable": 2.5})
		sale = self.ecom_sale("2026-05-10")
		rows = api.tdstcs(COMPANY_GSTIN)["rows"]
		tds = next(r for r in rows if r["kind"] == "TDS" and r["period"] == MAY)
		self.adds_up(open_drill(tds["drill"]["portal"]), tds["portal"])
		books = self.adds_up(open_drill(tds["drill"]["books"]), tds["books"])
		self.assertEqual(books["rows"][0]["doctype"], "Journal Entry")
		difference = self.adds_up(open_drill(tds["drill"]["difference"]), tds["difference"])
		self.assertEqual({r["doctype"] for r in difference["rows"]}, {"GST Inward Supply", "Journal Entry"})
		tcs = next(r for r in rows if r["kind"] == "TCS" and r["period"] == MAY)
		total = self.adds_up(open_drill(tcs["drill"]["books"]), {"taxable": tcs["total"]["books"]})
		self.assertEqual(total["total"], {"taxable": 2.5})
		self.adds_up(open_drill(tcs["drill"]["difference"]), {"taxable": tcs["total"]["difference"]})
		self.assertEqual(tcs["total"]["difference"], -0.5)
		[operator] = tcs["operators"]
		self.adds_up(open_drill(operator["drill"]["sales_value"]), {"taxable": operator["sales_value"]})
		self.assertEqual(open_drill(operator["drill"]["sales_value"])["rows"][0]["name"], sale.name)
		credit = self.adds_up(open_drill(operator["drill"]["credit"]))
		self.assertEqual(flt(sum(credit["total"].values()), 2), operator["credit"])
		entry = operator["drill"]["credit"]
		self.assertTrue(breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry["extra"],
										shown=operator["credit"])["adds_up"])  # fmt: skip
		self.assertFalse(breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry["extra"],
										 shown=operator["credit"] + 1)["adds_up"])  # fmt: skip
		self.assertEqual({tds["drill"]["portal"]["extra"], open_drill(tds["drill"]["portal"])["title"]},
						 {"kind=TDS", "TDS credit on the portal (GSTR-2A)"})  # fmt: skip

	def test_books_net_attributed_and_without_openings_add_up(self):
		"""The receivable's books are net of its credits, take entries booked with no GSTIN where the data tells it and
		leave opening entries out (tdstcs.books_rows): the books and difference drawers list exactly those."""
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-08-02 10:00:00")
		self.book({"GST TDS Receivable": 250})
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		self.book_plain([(cash, 50, 0, {}), (account("GST TDS Receivable"), 0, 50, {})], "2026-05-22",
						company_gstin=COMPANY_GSTIN)  # fmt: skip
		self.book_plain([(account("GST TDS Receivable"), 300, 0, {}), ("Temporary Opening - _TIRC", 0, 300, {})],
						"2026-05-02", is_opening="Yes", company_gstin=COMPANY_GSTIN)  # fmt: skip
		invoice = self.sale(posting_date="2026-05-10")
		self.book_plain([(account("GST TDS Receivable"), 2, 0, {}),
						 (invoice.debit_to, 0, 2, {"party_type": "Customer", "party": invoice.customer,
												   "reference_type": "Sales Invoice", "reference_name": invoice.name})])  # fmt: skip
		[row] = [r for r in api.tdstcs(COMPANY_GSTIN, MAY)["rows"] if r["kind"] == "TDS"]
		self.assertEqual(row["total"], {"portal": 200, "books": 202, "difference": -2})
		self.adds_up(open_drill(row["drill"]["books"]), {"taxable": 202})
		self.adds_up(open_drill(row["drill"]["difference"]), {"taxable": -2})

	def test_table_14a_and_gstr_8_figures_add_up(self):
		"""T3's figures: Table 14(a) in the books (the operator's invoices), as filed (the filed return's line), the
		operator's GSTR-8 (GSTR-2A TCS rows) and the difference."""
		from unittest.mock import patch as mock

		from accounts_intelligence.gst.sales import gstr1

		invoice = self.ecom_sale()
		self.ecom_sale(qty=3)
		data = copy.deepcopy(gstr1.books_data(COMPANY_GSTIN, MAY, "Monthly"))
		data[SUPECOM_52][OPERATOR]["total_taxable_value"] = 390
		self.gstr1_log(period=MAY, data=data, filing_date="2026-06-11")
		with mock("frappe.enqueue"):
			gstr1.compute(COMPANY_GSTIN, MAY, today="2026-12-12")
		self.credit("TCS", party=OPERATOR, cgst=2, sgst=2, taxable=400)
		self.log(MAY, "2026-08-02 10:00:00")
		[row] = api.tdstcs(COMPANY_GSTIN, MAY)["rows"]
		[operator] = row["operators"]
		self.assertEqual(set(operator["drill"]), {"sales_value", "credit", "books_14a", "filed_14a", "reported", "difference"})
		books = self.adds_up(open_drill(operator["drill"]["books_14a"]), {"taxable": 400})
		self.assertEqual(({r["doctype"] for r in books["rows"]}, len(books["rows"])), ({"Sales Invoice"}, 2))
		self.assertIn(invoice.name, [r["name"] for r in books["rows"]])
		self.adds_up(open_drill(operator["drill"]["filed_14a"]), {"taxable": 390})
		reported = self.adds_up(open_drill(operator["drill"]["reported"]), {"taxable": 400})
		self.assertEqual(reported["rows"][0]["doctype"], "GST Inward Supply")
		self.adds_up(open_drill(operator["drill"]["difference"]), {"taxable": 10})
		entry = operator["drill"]["filed_14a"]
		self.assertFalse(breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry["extra"],
										 shown={"taxable": 391})["adds_up"])  # fmt: skip


class TestSuppliersBreakup(Checks, SupplierCase):
	def test_claimed_tax_and_bills_open_the_bills(self):
		claimed = self.bill()
		self.bill(status="Unclaimed", claimed_in=None)
		result = api.suppliers(COMPANY_GSTIN)
		row = next(r for r in result["rows"] if r["supplier_gstin"] == claimed.supplier_gstin)
		found = self.adds_up(open_drill(row["drill"]["claimed_tax"]))
		self.assertEqual(flt(sum(found["total"].values()), 2), row["claimed_tax"])
		self.assertEqual([r["name"] for r in found["rows"]], [claimed.name])
		self.assertEqual(open_drill(row["drill"]["bills"])["count"], row["bills"])
		self.assertIn(claimed.supplier_gstin, found["title"])
		entry = row["drill"]["bills"]
		same = breakup.breakup(entry["figure"], entry["gstin"], "", extra=entry["extra"], shown=row["bills"])
		self.assertTrue(same["adds_up"])
		more = breakup.breakup(entry["figure"], entry["gstin"], "", extra=entry["extra"], shown=row["bills"] + 1)
		self.assertFalse(more["adds_up"])
		self.assertEqual(more["reconcile"][-1]["count"], 1)
		self.assertIn(f"The page showed {row['bills'] + 1} bills", more["reconcile"][-1]["label"])


ISD_GSTIN, ISD_ADDRESS = "24AAQCA8719H2ZB", "_Test ISD Distribution-Billing"


class TestIsdBreakup(BreakupCase):
	def test_received_distributed_in_2b_and_booked_add_up(self):
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 0)
		frappe.db.sql("update `tabPurchase Invoice` set company_gstin = %s where company_gstin = %s", (COMPANY_GSTIN, ISD_GSTIN))
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("ISD Distribution Invoice")
		bill = self.make_pi(posting_date="2026-05-10", set_posting_time=1)
		frappe.db.set_value("Purchase Invoice", bill.name, "company_gstin", ISD_GSTIN)
		for cgst, note in ((5, 0), (1, 1)):
			doc = frappe.get_doc({"doctype": "ISD Distribution Invoice", "company": COMPANY, "company_gstin": ISD_GSTIN,
								  "party_gstin": COMPANY_GSTIN, "purchase_invoice": bill.name, "posting_date": "2026-05-25",
								  "is_credit_note": note, "docstatus": 1, "name": frappe.generate_hash(length=10)})  # fmt: skip
			doc.db_insert()
			frappe.get_doc({"doctype": "ISD Source Item", "parent": doc.name, "parenttype": "ISD Distribution Invoice",
							"parentfield": "source_items", "distributed_cgst": cgst, "distributed_sgst": cgst, "idx": 1}).db_insert()  # fmt: skip
		booked = frappe.get_doc({"doctype": "ISD Recipient Invoice", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
								 "posting_date": "2026-05-20", "docstatus": 1, "name": frappe.generate_hash(length=10)})  # fmt: skip
		booked.db_insert()
		frappe.get_doc({"doctype": "ISD Tax Item", "parent": booked.name, "parenttype": "ISD Recipient Invoice",
						"parentfield": "taxes", "gst_tax_type": "cgst", "tax_amount": 9, "idx": 1}).db_insert()  # fmt: skip
		for suffix, link in (("1", None), ("2", booked.name)):
			frappe.get_doc({"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
							"classification": "ISD", "doc_type": "ISD Invoice", "supplier_gstin": "24AAQCA8719H3Z9",
							"bill_no": f"ISD-{suffix}", "bill_date": "2026-05-20", "is_downloaded_from_2b": 1,
							"return_period_2b": "052026", "cgst": 9, "sgst": 9, "igst": 0, "cess": 0,
							"link_doctype": "ISD Recipient Invoice" if link else None, "link_name": link}).insert(ignore_permissions=True)  # fmt: skip
		mine = api.isd(ISD_GSTIN)
		[row] = mine["distributor"]
		for field in ("received", "distributed"):
			self.adds_up(open_drill(row["drill"][field]), row[field])
		self.assertEqual(row["distributed"]["cgst"], 4)  # 5 less a credit note of 1
		[got] = api.isd(COMPANY_GSTIN)["recipient"]
		for field in ("in_2b", "booked"):
			self.adds_up(open_drill(got["drill"][field]), got[field])
		with self.assertRaises(frappe.ValidationError):  # the distributor side is an ISD registration's
			breakup.breakup("isd.received", COMPANY_GSTIN, "052026")


class TestJobworkBreakup(Checks, JobworkCase):
	def test_movements_open_the_documents(self):
		first = self.challan("2026-05-10")
		self.returned("2026-06-10", [first])
		self.challan("2026-11-10")
		result = api.jobwork(COMPANY_GSTIN)
		self.assertTrue(result["itc04"])
		for r in result["itc04"]:
			found = open_drill(r["drill"]["movements"])
			self.assertEqual(found["count"], r["movements"], r["period"])
		h1 = next(r for r in result["itc04"] if r["period"].startswith("H1"))
		self.assertIn(first.name, [x["name"] for x in open_drill(h1["drill"]["movements"])["rows"]])


class TestGstr1Breakup(Checks, GSTR1TestCase):
	def test_books_filed_and_every_summary_row_add_up(self):
		from accounts_intelligence.gst.sales import gstr1

		self.sale()
		left_out = self.sale(qty=2)
		filed = self.books()
		del filed["B2B Regular"][left_out.name]
		self.gstr1_log(data=filed)
		gstr1.compute(COMPANY_GSTIN, "112026")
		row = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == "112026")
		books = self.adds_up(open_drill(row["drill"]["books"]), row["books"])
		self.assertEqual(sorted(r["cgst"] for r in books["rows"]), [9, 18])
		self.assertIn("Sales Invoice", {r["doctype"] for r in books["rows"]})
		found = self.adds_up(open_drill(row["drill"]["filed"]), row["filed"])
		self.assertNotIn(left_out.name, [r["name"] for r in found["rows"]])
		detail = api.gstr1_detail(COMPANY_GSTIN, "112026")
		opened = 0
		for key, fields in (("summary_books", gstr1.FIELDS), ("summary_filed", gstr1.FIELDS)):
			for summary in detail[key] or []:
				if "drill" not in summary:
					continue
				self.adds_up(open_drill(summary["drill"]["amounts"]), {k: summary.get(f) for k, f in fields.items()})
				opened += 1
		self.assertGreater(opened, 2)
		name = gstr1.name_of(COMPANY_GSTIN, "112026")
		stored = frappe.parse_json(frappe.db.get_value(gstr1.DOCTYPE, name, "books"))
		stored["cgst"] += 5  # as if the books changed after the period was worked out
		frappe.db.set_value(gstr1.DOCTYPE, name, "books", frappe.as_json(stored))
		row = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == "112026")
		changed = self.adds_up(open_drill(row["drill"]["books"]), row["books"])
		self.assertTrue(changed["reconcile"][0]["label"].startswith("GSTR-1 as worked out on "))
		self.assertIn("less the books worked out again now", changed["reconcile"][0]["label"])
		self.assertEqual((changed["reconcile"][0]["heads"]["cgst"], changed["reconcile"][0]["kind"]), (5, "difference"))
		self.assertFalse(changed["adds_up"])


class TestAnnualBreakup(Checks, CreditCase):
	def test_every_line_built_from_documents_adds_up(self):
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr1("112026")
		self.gstr3b("112026")
		self.gstr2b("112026")
		bill = self.bill()
		self.bill(kind="capital")
		self.bill(kind="services")
		self.bill(is_in_state_rcm=1, is_reverse_charge=1)
		self.bill(invoice_date="2026-03-20", posting_date="2026-04-02")
		self.bill(claimed_in="052027")
		blocked = self.bill(kind="blocked", status="Not claimable")
		frappe.db.set_value("Purchase Invoice", blocked.name, "itc_claim_period", "112026")
		self.booked("Rule 37", 3, reference=bill.name)
		self.booked("Rule 42", 2)
		journal(amount=5, posting_date="2026-11-30", submit=True)
		self.portal_doc()
		self.portal_doc(doc_type="Credit Note", items=[{"taxable_value": 10, "rate": 18, "cgst": 1, "sgst": 1}])
		self.compute()
		result = api.annual(COMPANY_GSTIN, FY)
		opened = set()
		for lines in result["tables"].values():
			for item in lines:
				if "drill" not in item:
					continue
				shown = {c: item[c] for c in ("taxable", "igst", "cgst", "sgst", "cess") if item[c] is not None}
				found = self.adds_up(open_drill(item["drill"]["amounts"]), shown)
				opened.add(item["key"])
				if any(abs(v) >= 0.005 for v in shown.values()):
					self.assertTrue(found["rows"], item["key"])
		self.assertTrue({"6A", "6B-inputs", "6B-capital", "6A1", "7A", "7C", "7E", "7H", "8A", "8C", "9-payable", "4B"} <= opened,
						opened)  # fmt: skip
		six = open_drill(next(i for i in result["tables"]["6"] if i["key"] == "6A")["drill"]["amounts"])
		self.assertEqual(six["rows"][0]["doctype"], "Accounts Intelligence GST Period")
		self.assertEqual(six["title"], f"GSTR-9 2026-2027: 6A {next(i for i in result['tables']['6'] if i['key'] == '6A')['label']}")
		self.assertNotIn("drill", next(i for i in result["tables"]["6"] if i["key"] == "6I"))  # a total of lines

	def test_7e_opens_the_17_5_reversal_journal_entries_and_7h_the_others(self):
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr3b("112026")
		blocked = journal(amount=2, posting_date="2026-11-30")
		blocked.user_remark = "Section 17(5): staff welfare"
		blocked.save()
		blocked.submit()
		other = journal(amount=5, posting_date="2026-11-30", submit=True)
		self.compute()
		result = api.annual(COMPANY_GSTIN, FY)
		lines = {i["key"]: i for i in result["tables"]["7"]}
		for key, entry, missing in (("7E", blocked, other), ("7H", other, blocked)):
			shown = {c: lines[key][c] for c in ("taxable", "igst", "cgst", "sgst", "cess") if lines[key][c] is not None}
			found = self.adds_up(open_drill(lines[key]["drill"]["amounts"]), shown)
			names = {r["name"] for r in found["rows"]}
			self.assertIn(entry.name, names, key)
			self.assertNotIn(missing.name, names, key)

	def test_7a1_7a2_7c_7d_open_the_reversal_journal_entries_naming_their_rule(self):
		"""Fix pass 2026-12-13 (5): a reversal journal entry outside the register is in the line of the rule it names, and
		that line opens to it; the reversal register's rows stay in their lines with it."""
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr3b("112026")
		self.booked("Rule 42", 1)

		def reversal(amount, reason, remark=None):
			doc = journal(amount=amount, posting_date="2026-11-30", reason=reason)
			doc.user_remark = remark
			doc.save()
			doc.submit()
			return doc

		rules = "As per rules 42 & 43 of CGST Rules"
		entries = {"7A1": reversal(2, "Others", "Rule 37A reversal"), "7A2": reversal(3, rules, "Rule 38: 50% of ITC"),
				   "7C": reversal(4, rules), "7D": reversal(5, rules, "rule 43 capital goods")}  # fmt: skip
		self.compute()
		result = api.annual(COMPANY_GSTIN, FY)
		lines = {i["key"]: i for i in result["tables"]["7"]}
		for key, entry in entries.items():
			shown = {c: lines[key][c] for c in ("taxable", "igst", "cgst", "sgst", "cess") if lines[key][c] is not None}
			found = self.adds_up(open_drill(lines[key]["drill"]["amounts"]), shown)
			self.assertIn(entry.name, {r["name"] for r in found["rows"]}, key)
		self.assertEqual(lines["7C"]["cgst"], 5)  # the register's rule 42 row and the entry naming neither rule


def hsn_row(hsn, uom, taxable, cgst, sgst, igst=0, rate=18):
	return {f"{hsn} - {uom} - {float(rate)}": {
		"document_type": "HSN Summary - B2C", "hsn_code": hsn, "description": "GOODS", "uom": uom, "quantity": 1,
		"tax_rate": rate, "total_taxable_value": taxable, "total_igst_amount": igst, "total_cgst_amount": cgst,
		"total_sgst_amount": sgst, "total_cess_amount": 0}}  # fmt: skip


class TestAnnualTablesBreakup(Checks, SalesCreditCase):
	"""Round 6: GSTR-9 Tables 10 / 11 (the next year's amendments and notes), the HSN Tables 17 / 18 and GSTR-9C's books
	lines open their documents and add up; a summary the portal keeps without its documents is a bridge."""

	def opened(self, item):
		shown = {c: item[c] for c in ("taxable", "igst", "cgst", "sgst", "cess") if item[c] is not None}
		return self.adds_up(open_drill(item["drill"]["amounts"]), shown)

	def line_of(self, result, table, key, part="tables"):
		return next(i for i in result[part][table] if i["key"] == key)

	def year(self):
		self.compute()
		return api.annual(COMPANY_GSTIN, FY)

	def test_tables_10_and_11_list_the_notes_and_name_each_summary(self):
		invoice = self.sale(posting_date="2026-11-10")
		credit = self.sale(posting_date="2027-05-10", is_return=1, return_against=invoice.name, qty=-1)
		debit = self.sale(posting_date="2027-06-10", is_debit_note=1, return_against=invoice.name, qty=1, rate=50)
		self.gstr1("042027")  # amends B2B Regular (+), SEZ without payment of tax (+), B2C others (−): summaries only
		result = self.year()
		ten = self.opened(self.line_of(result, "10", "10"))
		self.assertEqual([(r["doctype"], r["name"]) for r in ten["rows"]], [("Sales Invoice", debit.name)])
		summaries = [line for line in ten["reconcile"] if nonzero(line)]
		self.assertEqual(({line["kind"] for line in summaries}, len(summaries)), ({"bridge"}, 2))
		for line in summaries:
			self.assertIn("only a summary", line["label"])
			self.assertIn("no document list", line["label"])
		b2b = next(line for line in summaries if "B2B Regular" in line["label"])
		self.assertEqual((b2b["heads"]["taxable"], b2b["heads"]["cgst"]), (50, 4.5))
		self.assertTrue(ten["adds_up"])
		eleven = self.opened(self.line_of(result, "11", "11"))
		self.assertEqual([(r["name"], r["cgst"]) for r in eleven["rows"]], [(credit.name, -9)])
		self.assertTrue(eleven["adds_up"])
		self.assertNotIn("difference", [line["kind"] for line in eleven["reconcile"] if nonzero(line)])

	def test_amendment_documents_in_the_filed_return_are_listed(self):
		data = copy.deepcopy(GSTR1)
		data["B2B Regular (Amended)"] = {"AMD-1": {
			"document_number": "AMD-1", "document_date": "2027-04-20", "customer_gstin": "24AABCR6898M1ZN",
			"total_taxable_value": 50, "total_igst_amount": 0, "total_cgst_amount": 4.5, "total_sgst_amount": 4.5,
			"total_cess_amount": 0}}  # fmt: skip
		log = self.gstr1("042027", data=data)
		result = self.year()
		ten = self.opened(self.line_of(result, "10", "10"))
		self.assertEqual([(r["name"], r["cgst"]) for r in ten["rows"]], [("AMD-1", 4.5)])
		labels = [line["label"] for line in ten["reconcile"] if nonzero(line)]
		self.assertFalse(any("B2B Regular" in label for label in labels), labels)
		self.assertTrue(any("SEZ Without Payment of Tax" in label for label in labels), labels)
		self.assertTrue(ten["adds_up"])
		data["B2B Regular (Amended)"]["AMD-1"]["total_cgst_amount"] = 4  # the documents no longer make the summary
		log.update_json_for("filed", copy.deepcopy(data))
		gap = open_drill(self.line_of(result, "10", "10")["drill"]["amounts"])
		[line] = [line for line in gap["reconcile"] if line["kind"] == "difference" and nonzero(line)]
		self.assertIn("summary of B2B Regular (Amended) less its documents", line["label"])
		self.assertEqual(line["heads"]["cgst"], 0.5)
		self.assertFalse(gap["adds_up"])

	def test_hsn_lines_from_the_books_open_their_invoices_and_bills(self):
		one = self.sale(posting_date="2026-10-10")
		two = self.sale(posting_date="2026-10-11", rate=250)
		bill = self.bill(status="Unclaimed")
		result = self.year()
		[outward] = result["tables"]["17"]
		self.assertEqual(outward["source"], "Books")
		found = self.opened(outward)
		self.assertEqual({(r["doctype"], r["name"]) for r in found["rows"]}, {("Sales Invoice", one.name),
																			  ("Sales Invoice", two.name)})  # fmt: skip
		self.assertEqual([line for line in found["reconcile"] if nonzero(line)], [])
		self.assertIn("HSN", found["title"])
		[inward] = result["tables"]["18"]
		found = self.opened(inward)
		self.assertEqual([(r["doctype"], r["name"]) for r in found["rows"]], [("Purchase Invoice", bill.name)])
		self.assertTrue(found["adds_up"])

	def test_an_hsn_line_as_filed_opens_the_invoices_of_the_months_filed(self):
		sale = self.sale(posting_date="2026-10-10")
		self.sale(posting_date="2026-12-01")  # December: no return filed for it yet
		for month in range(4, 12):
			hsn = {}
			if month == 10:
				hsn = hsn_row("61149090", "NOS-NUMBERS", 100, 9, 9)
			elif month == 11:
				hsn = hsn_row("8471", "NOS-NUMBERS", 1000, 90, 90)  # filed, not in the books
			self.gstr1(f"{month:02d}2026", data={"HSN Summary - B2C": hsn})
		result = self.year()
		lines = {line["key"]: line for line in result["tables"]["17"]}
		self.assertEqual({line["source"] for line in lines.values()}, {"GSTR-1 filed"})
		found = self.opened(lines["61149090 NOS-NUMBERS @18%"])
		self.assertEqual([r["name"] for r in found["rows"]], [sale.name])
		self.assertTrue(found["adds_up"])
		missing = self.opened(lines["8471 NOS-NUMBERS @18%"])
		self.assertEqual(missing["rows"], [])
		[gap] = [line for line in missing["reconcile"] if nonzero(line)]
		self.assertEqual((gap["kind"], gap["heads"]["cgst"]), ("difference", 90))
		self.assertIn("as filed less the books", gap["label"])
		self.assertFalse(missing["adds_up"])

	def test_gstr9c_books_lines_open_their_documents(self):
		from india_compliance.gst_india.utils import get_gst_accounts_by_type
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		from accounts_intelligence.tests.test_gst_reversal_register import journal

		sale = self.sale(posting_date="2026-10-10")
		with patch("frappe.enqueue"):
			nil = create_sales_invoice(posting_date="2026-10-11", set_posting_time=1, item_code="_Test Nil Rated Item")
		rcm = self.bill(is_in_state_rcm=1, is_reverse_charge=1, status="Unclaimed")
		claimed = self.bill()
		reversal = journal(amount=2, posting_date="2026-11-30", submit=True)
		inputs, outputs = get_gst_accounts_by_type(COMPANY, "Input"), get_gst_accounts_by_type(COMPANY, "Output")
		setoff = frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": "2026-11-30",
			 "accounts": [{"account": outputs.cgst_account, "debit_in_account_currency": 5},
						  {"account": inputs.cgst_account, "credit_in_account_currency": 5}]}
		).insert()  # fmt: skip
		setoff.submit()
		result = self.year()
		opened = {}
		for lines in result["gstr9c"].values():
			for item in lines:
				if "drill" in item:
					opened[item["key"]] = self.opened(item)
		self.assertEqual(set(opened), {"5A", "7B", "7C", "7D", "9E", "9F", "12A"})
		self.assertEqual({r["name"] for r in opened["5A"]["rows"]}, {sale.name, nil.name})
		self.assertEqual([r["name"] for r in opened["7B"]["rows"]], [nil.name])
		self.assertEqual([r["name"] for r in opened["9E"]["rows"]], [sale.name])
		self.assertEqual([(r["doctype"], r["name"]) for r in opened["9F"]["rows"]], [("Purchase Invoice", rcm.name)])
		vouchers = {r["name"] for r in opened["12A"]["rows"]}
		self.assertTrue({claimed.name, reversal.name} <= vouchers, vouchers)
		self.assertNotIn(setoff.name, vouchers)
		for key, found in opened.items():
			self.assertTrue(found["adds_up"], key)
		for key in ("5B", "5P", "7E"):
			self.assertNotIn("drill", self.line_of(result, "5" if key[0] == "5" else "7", key, "gstr9c"))
		self.assertNotIn("drill", self.line_of(result, "12", "12D", "gstr9c"))
		self.sale(posting_date="2026-10-12")  # after the year was worked out
		moved = open_drill(self.line_of(result, "5", "5A", "gstr9c")["drill"]["amounts"])
		self.assertTrue(moved["reconcile"][-1]["label"].startswith("The year as worked out on"), moved["reconcile"])
		self.assertFalse(moved["adds_up"])


class TestIndiaComplianceVersions(GSTR1TestCase):
	def test_gstr1_subcategory_found_on_either_india_compliance_layout(self):
		"""Owner 2026-12-13 ("cannot import name 'GSTR1_SubCategory'"): later version-16 releases of India Compliance
		dropped the gst_india.utils.gstr_1 alias; the enum is found where each version keeps it."""
		import sys
		from unittest.mock import patch

		from accounts_intelligence.gst import breakup

		from india_compliance.gst_india.utils import gstr_1 as old_layout
		from india_compliance.gst_returns.fields.gstr1 import SubCategory

		values = [s.value for s in breakup.gstr1_subcategory()]
		self.assertIn("B2B Regular", values)
		# an India Compliance of the old layout: no gst_returns package, the enum under gst_india.utils.gstr_1 (the
		# bench runs 16.12, which has only the new one, so the old one is put back for the test)
		with patch.dict(sys.modules, {"india_compliance.gst_returns.fields.gstr1": None}), \
			 patch.object(old_layout, "GSTR1_SubCategory", SubCategory, create=True):  # fmt: skip
			self.assertIn("B2B Regular", [s.value for s in breakup.gstr1_subcategory()])

