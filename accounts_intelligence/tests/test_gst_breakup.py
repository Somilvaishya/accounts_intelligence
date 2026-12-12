"""Tests for the drill-down (round 4, gst/breakup.py): every figure a page shows that sums documents opens them, and
the breakup adds up to the very figure the page shows (rows + reconcile lines = total, on every key of the total);
the endpoints check roles and the GSTIN; rows are capped; drill entries on the responses open the figure."""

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
from accounts_intelligence.tests.test_gst_annual import FY, CreditCase
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase
from accounts_intelligence.tests.test_gst_jobwork import JobworkCase
from accounts_intelligence.tests.test_gst_suppliers import SupplierCase
from accounts_intelligence.tests.test_gst_tdstcs import OPERATOR, TdsTcsCase

OCT, NOV = "102026", "112026"


def open_drill(entry: dict) -> dict:
	return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))


class Checks:
	def adds_up(self, result: dict, shown: dict | None = None):
		"""The breakup's total is the figure shown, and rows + reconcile lines make it on every key of the total."""
		if shown is not None:
			self.assertEqual(result["total"], {k: flt(shown[k], 2) for k in result["total"]})
		for key, value in result["total"].items():
			made = flt(result["rows_total"][key] + sum(line["heads"][key] for line in result["reconcile"]), 2)
			self.assertEqual(made, value, key)
		self.assertNotIn(breakup.UNTRACED, [line["label"] for line in result["reconcile"]], result["reconcile"])
		return result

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
		self.assertIn("portal gives the filed figure", gap["label"])
		self.assertEqual(gap["heads"]["cgst"], 3)  # filed 10, register 9 - 2
		self.assertEqual((result["source"], result["count"], result["truncated"]), ("filed", 2, False))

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
		self.assertTrue(result["reconcile"][0]["label"].startswith("Input accounts' balance carried from before 01 Oct 2026"))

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
		self.assertEqual(result["reconcile"][0]["heads"]["sgst"], 3)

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
		self.claimed()
		self.claimed()
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(filed(oth=(0, 18, 18, 0)), OCT)
		with patch.object(breakup, "CAP", 1):
			result = self.adds_up(api.breakup("ledger.itc_in", COMPANY_GSTIN, OCT))
		self.assertEqual((len(result["rows"]), result["count"], result["truncated"]), (1, 2, True))
		self.assertEqual(result["rows_total"]["cgst"], 18)
		api.breakup_csv("ledger.itc_in", COMPANY_GSTIN, OCT)
		self.assertEqual(frappe.response["type"], "download")
		self.assertTrue(frappe.response["filename"].endswith(".csv"))
		self.assertIn("Total", frappe.response["filecontent"])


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
		self.assertEqual(a["reconcile"][-1]["heads"]["cgst"], 5)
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
		self.assertTrue(result["reconcile"][0]["label"].startswith("Books changed since"))
		self.assertEqual(result["reconcile"][0]["heads"]["cgst"], 2)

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
		claimed = open_drill(result["overall"]["tiles"]["drill"]["claimed"])
		self.assertEqual(claimed["gstin"], COMPANY_GSTIN)
		self.assertTrue(all(r["doctype"] in ("Purchase Invoice", "Bill of Entry", "ISD Recipient Invoice") for r in claimed["rows"]))
		whole = api.overview()["overall"]["tiles"]
		self.assertEqual(whole["drill"]["claimed"]["gstin"], "")  # the company as a whole
		self.adds_up(open_drill(whole["drill"]["claimed"]), whole["claimed"])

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
			for line in lines.values():
				found = self.adds_up(open_drill(line["drill"]["amount"]))
				self.assertEqual(flt(sum(found["total"].values()), 2), line["amount"])
				self.assertEqual(found["rows"][0]["name"], bill.name)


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


class TestRule37Breakup(Checks, Rule37Case):
	def test_a_rule_37_row_and_its_total_add_up(self):
		bill = self.bill()
		self.pay(bill, 59, "2026-06-01")
		result = api.reversals(COMPANY_GSTIN, "Rule 37")
		row = next(r for r in result["rows"] if r["reference_name"] == bill.name)
		found = open_drill(row["drill"]["amounts"])
		self.assertEqual(found["total"], heads(0, 4.5, 4.5))
		self.assertEqual((found["rows"][0]["name"], found["rows"][0]["cgst"]), (bill.name, 9))
		self.assertIn("not reversed", found["reconcile"][0]["label"])
		self.assertEqual(found["reconcile"][0]["heads"]["cgst"], -4.5)
		[total] = [t for t in result["totals"] if t["rule"] == "Rule 37" and t["state"] == "due"]
		whole = open_drill(total["drill"]["amounts"])
		self.assertEqual((whole["total"]["cgst"], whole["count"]), (total["cgst"], total["count"]))
		self.assertIn(bill.name, [r["name"] for r in whole["rows"]])


class TestTdsTcsBreakup(Checks, TdsTcsCase):
	def test_portal_books_and_operator_figures_add_up(self):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		self.set_account("TDS", "GST TDS CGST Receivable", "CGST")
		self.set_account("TDS", "GST TDS SGST Receivable", "SGST")
		self.set_account("TCS", "GST TCS Receivable")  # no head: compared on the total
		self.credit()
		self.credit(kind="TCS", party=OPERATOR, cgst=1, sgst=1)
		self.log("052026", "2026-06-20 10:00:00")
		self.book({"GST TDS CGST Receivable": 100, "GST TDS SGST Receivable": 60, "GST TCS Receivable": 2})
		with patch("frappe.enqueue"):
			sale = create_sales_invoice(posting_date="2026-05-10", set_posting_time=1, is_in_state=1)
		frappe.db.set_value("Sales Invoice", sale.name, "ecommerce_gstin", OPERATOR)
		rows = api.tdstcs(COMPANY_GSTIN)
		tds = next(r for r in rows if r["kind"] == "TDS" and r["period"] == "052026")
		self.adds_up(open_drill(tds["drill"]["portal"]), tds["portal"])
		books = self.adds_up(open_drill(tds["drill"]["books"]), tds["books"])
		self.assertEqual(books["rows"][0]["doctype"], "Journal Entry")
		tcs = next(r for r in rows if r["kind"] == "TCS" and r["period"] == "052026")
		total = self.adds_up(open_drill(tcs["drill"]["books"]), {"taxable": tcs["total"]["books"]})
		self.assertEqual(total["total"], {"taxable": 2})
		[operator] = tcs["operators"]
		self.adds_up(open_drill(operator["drill"]["sales_value"]), {"taxable": operator["sales_value"]})
		credit = self.adds_up(open_drill(operator["drill"]["credit"]))
		self.assertEqual(flt(sum(credit["total"].values()), 2), operator["credit"])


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
		self.assertTrue(changed["reconcile"][0]["label"].startswith("Sales documents changed since"))
		self.assertEqual(changed["reconcile"][0]["heads"]["cgst"], 5)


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
		self.assertNotIn("drill", next(i for i in result["tables"]["6"] if i["key"] == "6I"))  # a total of lines
