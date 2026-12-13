"""Tests for TDS / TCS credits received (T1, T2, D13) and each e-commerce operator's GSTR-8 against GSTR-1 Table 14(a)
(T3): GSTR-2A's TDS / TCS credit of a period against the debits to the receivable accounts set in Accounts Intelligence
Settings (per head, or on the total when one account holds every head); e-commerce sales with no TCS credit from the
operator once the period settled; credits with no account set are a setup item; the operator's net value in GSTR-8
(GSTR-2A TCS rows) against Table 14(a) of the filed GSTR-1, else of the books (red / amber, once settled); nothing at all
when the company has none (not applicable). Back 2026-12-13 (owner: "for the sake of GST matching")."""

import copy
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, missing
from accounts_intelligence.gst.other import tdstcs
from accounts_intelligence.gst.sales import gstr1, tables
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, log_2a
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase

TODAY = "2026-12-12"
CHILD = "Accounts Intelligence GST TDS TCS Account"
DEDUCTOR = "24AANFA2543R1ZG"
OPERATOR = "24AAACI1681G1ZY"
OTHER_OPERATOR = "24AAICA3918J1CT"
MAY = "052026"
SUPECOM_52 = "Liable to collect tax u/s 52(TCS)"
OPERATOR_KEYS = {"etin", "sales_value", "credit", "first_invoice", "books_14a", "filed_14a", "reported", "difference",
				 "state", "drill"}  # fmt: skip
ROW_KEYS = {"gstin", "period", "kind", "portal", "books", "difference", "total", "compared", "accounts_set", "operators",
			"settled", "complete", "downloaded_on", "first_document", "first_voucher", "drill"}  # fmt: skip


def account(name):
	full = f"{name} - _TIRC"
	if not frappe.db.exists("Account", full):
		frappe.get_doc({"doctype": "Account", "account_name": name, "company": COMPANY, "parent_account": "Tax Assets - _TIRC",
						"account_type": ""}).insert(ignore_permissions=True)  # fmt: skip
	return full


class TdsTcsCase(GSTR1TestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_download_2a": 1})
		frappe.db.delete(CHILD)
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		# earlier tests' entries (one transaction per class): out of the books and the operators' sales
		frappe.db.sql("""update `tabGL Entry` set is_cancelled = 1 where company = %s and account like 'GST T_S %%'""", COMPANY)
		frappe.db.sql("update `tabSales Invoice` set ecommerce_gstin = null where company = %s", COMPANY)

	def tearDown(self):
		frappe.db.delete(CHILD)
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		super().tearDown()

	def set_account(self, kind, name, head=None):
		frappe.get_doc({"doctype": CHILD, "parent": gst.SETTINGS, "parenttype": gst.SETTINGS,
						"parentfield": "gst_tds_tcs_accounts", "kind": kind, "account": account(name),
						"tax_head": head, "idx": frappe.db.count(CHILD) + 1}).db_insert()  # fmt: skip

	def credit(self, kind="TDS", period=MAY, cgst=100, sgst=100, igst=0, party=DEDUCTOR, taxable=10000):
		return frappe.get_doc(
			{"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "classification": kind,
			 "supplier_gstin": party, "supplier_name": "Deductor", "sup_return_period": period, "is_downloaded_from_2a": 1,
			 "igst": igst, "cgst": cgst, "sgst": sgst, "cess": 0, "taxable_value": taxable, "document_value": taxable}
		).insert(ignore_permissions=True)  # fmt: skip

	def log(self, period, when):
		log_2a(period, when)

	def settle(self, period=MAY, when="2026-08-02 10:00:00"):
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": period}, "last_updated_on", when)

	def book(self, amounts, posting_date="2026-05-20"):
		"""A journal entry of the GSTIN debiting receivable accounts {account name: amount}."""
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		rows = [{"account": account(name), "debit_in_account_currency": value} for name, value in amounts.items()]
		rows.append({"account": cash, "credit_in_account_currency": sum(amounts.values())})
		entry = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
								"posting_date": posting_date, "accounts": rows}).insert()  # fmt: skip
		entry.submit()
		return entry

	def book_plain(self, rows, posting_date="2026-05-20", **header):
		"""A journal entry with no Company GSTIN (rows: (account, debit, credit, extra row fields)), as the usual "Dr GST
		TDS Receivable / Cr Debtors" is booked: India Compliance asks for a GSTIN only on its own GST accounts."""
		entry = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "posting_date": posting_date, **header,
								"accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c,
											  **extra} for a, d, c, extra in rows]}).insert()  # fmt: skip
		entry.submit()
		if not header.get("company_gstin"):
			self.assertFalse(frappe.db.get_value("GL Entry", {"voucher_no": entry.name}, "company_gstin"))
		return entry

	def row(self, kind="TDS", period=MAY, today=TODAY):
		return next((r for r in tdstcs.rows(COMPANY_GSTIN, today) if r["kind"] == kind and r["period"] == period), None)

	def codes(self, code, today=TODAY):
		return [i for i in tdstcs.issues(COMPANY_GSTIN, today) if i["code"] == code]

	def ecom_sale(self, posting_date="2026-05-15", operator=OPERATOR, **kwargs):
		invoice = self.sale(posting_date=posting_date, **kwargs)
		frappe.db.set_value("Sales Invoice", invoice.name, "ecommerce_gstin", operator)
		return invoice


class TestTdsTcs(TdsTcsCase):
	def test_nothing_is_not_applicable(self):
		"""Review Focus 3: no credit, no receivable booked, no e-commerce sale: no row, no issue."""
		self.assertEqual(tdstcs.rows(COMPANY_GSTIN, TODAY), [])
		self.assertEqual(tdstcs.issues(COMPANY_GSTIN, TODAY), [])
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D13"], [])

	def test_t1_portal_against_books_per_head(self):
		self.set_account("TDS", "GST TDS CGST Receivable", "CGST")
		self.set_account("TDS", "GST TDS SGST Receivable", "SGST")
		self.credit()
		self.log(MAY, "2026-06-20 10:00:00")
		self.book({"GST TDS CGST Receivable": 100, "GST TDS SGST Receivable": 60})
		row = self.row()
		self.assertTrue({"gstin", "period", "kind", "portal", "books", "difference", "operators", "accounts_set"} <= set(row))
		self.assertEqual((row["portal"]["cgst"], row["books"]["cgst"], row["books"]["sgst"]), (100, 100, 60))
		self.assertEqual(row["difference"], {"igst": 0, "cgst": 0, "sgst": 40, "cess": 0})
		self.assertTrue(row["accounts_set"])
		[item] = self.codes("T1")
		self.assertEqual((item["area"], item["severity"], item["period"]), ("tdstcs", "red", MAY))
		self.assertEqual(item["amounts"]["sgst"], 40)
		self.book({"GST TDS SGST Receivable": 40}, "2026-05-28")
		self.assertEqual(self.codes("T1"), [])

	def test_one_account_for_every_head_is_compared_on_the_total(self):
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-06-20 10:00:00")
		self.book({"GST TDS Receivable": 150})
		row = self.row()
		self.assertEqual((row["compared"], row["books"], row["difference"]), ("total", None, None))
		self.assertEqual(row["total"], {"portal": 200, "books": 150, "difference": 50})
		[item] = self.codes("T1")
		self.assertIn("total", item["message"])
		self.book({"GST TDS Receivable": 50}, "2026-05-28")
		self.assertEqual(self.row()["total"]["difference"], 0)
		self.assertEqual(self.codes("T1"), [])

	def test_books_ahead_of_the_portal_only_from_a_settled_download(self):
		"""A deductor may file late: books more than the portal counts only from a GSTR-2A downloaded after the period
		settled."""
		self.set_account("TDS", "GST TDS Receivable")
		self.log(MAY, "2026-06-20 10:00:00")
		self.book({"GST TDS Receivable": 200})
		self.assertEqual(self.row()["total"]["portal"], 0)
		self.assertEqual(self.codes("T1"), [])
		self.settle()
		[item] = self.codes("T1")
		self.assertIn("not on the portal", item["message"])

	def test_a_receivable_booked_with_no_gstin_is_the_invoices_gstin(self):
		"""The usual "Dr GST TDS Receivable / Cr Debtors" carries no Company GSTIN: it is the GSTIN of the invoice it
		settles (or of the customer's invoices), not left out of the books (books 0: a false red T1)."""
		self.set_account("TDS", "GST TDS Receivable")
		self.credit(cgst=1, sgst=1)
		self.log(MAY, "2026-06-20 10:00:00")
		invoice = self.sale(posting_date="2026-05-10")
		self.book_plain([(account("GST TDS Receivable"), 2, 0, {}),
						 (invoice.debit_to, 0, 2, {"party_type": "Customer", "party": invoice.customer,
												   "reference_type": "Sales Invoice", "reference_name": invoice.name})])  # fmt: skip
		row = self.row()
		self.assertEqual(row["total"], {"portal": 2, "books": 2, "difference": 0})
		self.assertEqual(self.codes("T1"), [])
		# without the reference: the customer's invoices are all of this GSTIN
		self.book_plain([(account("GST TDS Receivable"), 3, 0, {}),
						 (invoice.debit_to, 0, 3, {"party_type": "Customer", "party": invoice.customer})], "2026-05-21")  # fmt: skip
		self.assertEqual(self.row()["total"]["books"], 5)

	def test_a_receivable_no_gstin_can_be_told_for_is_not_known(self):
		"""Booked with no Company GSTIN, no invoice, no customer and an account whose name places it nowhere, on a
		company of several GSTINs: the kind's books of the month are not known (never 0), with a note; no T1."""
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-08-02 10:00:00")
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		entry = self.book_plain([(account("GST TDS Receivable"), 200, 0, {}), (cash, 0, 200, {})])
		row = self.row()
		self.assertEqual((row["books"], row["total"]["books"], row["total"]["difference"]), (None, None, None))
		self.assertFalse(row["books_known"])
		self.assertIn(entry.name, row["books_note"])
		self.assertIn("not known", row["books_note"])
		self.assertEqual(self.codes("T1"), [])

	def test_an_account_named_for_one_gstin_takes_its_entries(self):
		karnataka = "29AAQCA8719H1Z2"  # the test company's one Karnataka registration
		self.set_account("TDS", "GST TDS Receivable Karnataka")
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		self.book_plain([(account("GST TDS Receivable Karnataka"), 70, 0, {}), (cash, 0, 70, {})])
		row = next(r for r in tdstcs.rows(karnataka, TODAY) if r["kind"] == "TDS" and r["period"] == MAY)
		self.assertEqual(row["total"]["books"], 70)
		self.assertIsNone(self.row())  # not this GSTIN's

	def test_books_are_net_of_credits_and_leave_out_opening_entries(self):
		"""The receivable's debits less its credits of the month (a booking corrected the same month counts once), never
		an opening entry; moving the credit into the electronic cash ledger (the claim) is not a correction."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import map_roles, role_row

		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-08-02 10:00:00")
		self.book({"GST TDS Receivable": 250})
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		self.book_plain([(cash, 50, 0, {}), (account("GST TDS Receivable"), 0, 50, {})], "2026-05-22",
						company_gstin=COMPANY_GSTIN)  # fmt: skip
		self.book_plain([(account("GST TDS Receivable"), 300, 0, {}), ("Temporary Opening - _TIRC", 0, 300, {})],
						"2026-05-02", is_opening="Yes", company_gstin=COMPANY_GSTIN)  # fmt: skip
		ecl = role_row(COMPANY_GSTIN, account_roles.CASH_LEDGER, "CGST", "Electronic Cash Ledger CGST Gujarat")
		map_roles(ecl)
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		self.book_plain([(ecl["account"], 200, 0, {}), (account("GST TDS Receivable"), 0, 200, {})], "2026-05-30",
						company_gstin=COMPANY_GSTIN)  # fmt: skip
		self.assertEqual(self.row()["total"], {"portal": 200, "books": 200, "difference": 0})
		self.assertEqual(self.codes("T1"), [])

	def test_credits_with_no_account_set_are_a_setup_item(self):
		self.credit()
		self.log(MAY, "2026-06-20 10:00:00")
		row = self.row()
		self.assertEqual((row["accounts_set"], row["books"], row["difference"]), (False, None, None))
		self.assertEqual(self.codes("T1"), [])
		[item] = [i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D13"]
		self.assertEqual((item["area"], item["gstin"]), ("data", COMPANY_GSTIN))
		self.assertIn("TDS", item["message"])
		self.assertEqual(missing.LABELS["D13"], "TDS / TCS receivable account not set")

	def test_portal_ahead_only_from_a_download_after_the_period_is_complete(self):
		"""Final review M10 M3: a GSTR-2A downloaded while its period is still coming in (a manual download mid-month)
		does not make the portal "ahead" of the books."""
		self.set_account("TDS", "GST TDS CGST Receivable", "CGST")
		self.set_account("TDS", "GST TDS SGST Receivable", "SGST")
		self.credit(period="112026")
		self.log("112026", "2026-12-05 10:00:00")  # November is complete on 13 December
		self.assertEqual(self.codes("T1"), [])
		self.settle("112026", "2026-12-14 10:00:00")
		self.assertEqual([i["period"] for i in self.codes("T1", today="2026-12-20")], ["112026"])

	def test_d13_from_the_start_period(self):
		"""Final review M10 M4: credits of periods before the start period are not a setup item."""
		self.credit(period="032026")
		self.log("032026", "2026-04-20 10:00:00")
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D13"], [])

	def test_an_account_under_both_tds_and_tcs_is_refused(self):
		"""Final review M10 I3: one receivable account under both kinds would give one kind every debit."""
		settings = frappe.get_doc(gst.SETTINGS)
		settings.set("gst_tds_tcs_accounts", [
			{"kind": "TDS", "account": account("GST TDS CGST Receivable")},
			{"kind": "TCS", "account": account("GST TDS CGST Receivable")},
		])  # fmt: skip
		with self.assertRaisesRegex(frappe.ValidationError, "both TDS and TCS"):
			settings._check_gst()

	def test_a_receivable_account_twice_a_group_or_another_companys_is_refused(self):
		settings = frappe.get_doc(gst.SETTINGS)
		cgst = account("GST TDS CGST Receivable")
		settings.set("gst_tds_tcs_accounts", [{"kind": "TDS", "account": cgst, "tax_head": "CGST"},
											  {"kind": "TDS", "account": cgst, "tax_head": "SGST"}])  # fmt: skip
		with self.assertRaisesRegex(frappe.ValidationError, "two heads|more than once"):
			settings._check_gst()
		settings.set("gst_tds_tcs_accounts", [{"kind": "TDS", "account": "Tax Assets - _TIRC"}])
		with self.assertRaisesRegex(frappe.ValidationError, "group"):
			settings._check_gst()
		other = frappe.db.get_value("Account", {"company": ["!=", COMPANY], "is_group": 0}, "name")
		settings.set("gst_tds_tcs_accounts", [{"kind": "TDS", "account": other}])
		with self.assertRaisesRegex(frappe.ValidationError, "not an account of"):
			settings._check_gst()
		settings.set("gst_tds_tcs_accounts", [{"kind": "TDS", "account": cgst, "tax_head": "CGST"},
											  {"kind": "TDS", "account": account("GST TDS SGST Receivable"), "tax_head": "SGST"}])  # fmt: skip
		settings._check_gst()  # one account per head, the company's ledgers: fine

	def test_t2_operator_sales_with_no_tcs_once_settled(self):
		self.set_account("TCS", "GST TCS Receivable")
		invoice = self.ecom_sale()
		self.log(MAY, "2026-06-20 10:00:00")  # before May settled (31 July)
		self.assertEqual(self.codes("T2"), [])
		self.settle()
		[item] = self.codes("T2")
		self.assertEqual((item["severity"], item["period"], item["reference_name"]), ("amber", MAY, invoice.name))
		self.assertIn(OPERATOR, item["message"])
		row = self.row("TCS")
		self.assertEqual(row["operators"][0]["etin"], OPERATOR)
		self.assertEqual((row["operators"][0]["sales_value"], row["operators"][0]["credit"]), (100, 0))
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5)
		self.assertEqual(self.codes("T2"), [])
		self.assertEqual(self.row("TCS")["operators"][0]["credit"], 1)

	def test_gstr_2a_off_portal_not_known_and_nothing_judged(self):
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-08-02 10:00:00")
		self.book({"GST TDS Receivable": 50})
		self.ecom_sale()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		row = self.row()
		self.assertEqual((row["portal"], row["difference"], row["total"]["portal"]), (None, None, None))
		self.assertEqual(row["books"], None)  # one account for every head: the total only
		self.assertEqual(row["total"]["books"], 50)
		self.assertEqual(self.codes("T1") + self.codes("T2") + self.codes("T3"), [])

	def test_api_shape_roles_and_filters(self):
		"""api.tdstcs: {"rows"}, cached (gst/fresh.py), filtered by period (the top bar's month) and GSTIN; every row and
		operator in the pinned shape, each known figure with its drill."""
		from accounts_intelligence.gst import fresh

		self.assertEqual(api.tdstcs(COMPANY_GSTIN), {"rows": []})
		self.assertIn("accounts_intelligence.gst.api.tdstcs", fresh._ENDPOINTS)
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.credit(period="062026")
		self.log(MAY, "2026-06-20 10:00:00")
		self.log("062026", "2026-07-20 10:00:00")
		self.ecom_sale()
		self.assertEqual({r["period"] for r in api.tdstcs()["rows"]}, {MAY, "062026"})
		found = api.tdstcs(COMPANY_GSTIN, MAY)["rows"]
		self.assertEqual({(r["period"], r["kind"]) for r in found}, {(MAY, "TDS"), (MAY, "TCS")})
		for r in found:
			self.assertLessEqual(ROW_KEYS, set(r))
			for o in r["operators"]:
				self.assertLessEqual(OPERATOR_KEYS, set(o))
		tds = next(r for r in found if r["kind"] == "TDS")
		self.assertEqual(set(tds["drill"]), {"portal", "books", "difference"})
		with self.assertRaises(frappe.ValidationError):
			api.tdstcs(period="13-2026")
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.tdstcs()
		finally:
			frappe.set_user("Administrator")


class TestTable14(TdsTcsCase):
	"""T3: the operator's GSTR-8 net value (GSTR-2A TCS rows' taxable value) against GSTR-1 Table 14(a), per GSTIN, GSTR-1
	period and operator."""

	def compute(self, period=MAY, filed=None):
		"""Work the GSTR-1 period out (filed: India Compliance's filed data, a copy of the books changed by filed(data))."""
		if filed is not None:
			data = copy.deepcopy(gstr1.books_data(COMPANY_GSTIN, period, "Monthly"))
			filed(data)
			self.gstr1_log(period=period, data=data, filing_date="2026-06-11")
		with patch("frappe.enqueue"):
			return gstr1.compute(COMPANY_GSTIN, period, today=TODAY)

	def operator(self, etin=OPERATOR, period=MAY, today=TODAY):
		row = self.row("TCS", period, today)
		return next((o for o in (row or {}).get("operators") or [] if o["etin"] == etin), None)

	def test_the_stored_gstr1_carries_table_14a_per_operator(self):
		self.ecom_sale()
		self.ecom_sale(operator=OTHER_OPERATOR, qty=2)
		self.compute(filed=lambda data: data[SUPECOM_52].pop(OTHER_OPERATOR))
		record = gstr1.load(COMPANY_GSTIN, MAY)
		entry = next(e for e in record["tables"] if e["key"] == tables.KEY_14A)
		split = {o["etin"]: o for o in entry["operators"]}
		self.assertEqual((split[OPERATOR]["books"]["taxable"], split[OPERATOR]["filed"]["taxable"]), (100, 100))
		self.assertEqual((split[OTHER_OPERATOR]["books"]["taxable"], split[OTHER_OPERATOR]["filed"]["taxable"]), (200, 0))
		self.assertEqual(entry["books"]["taxable"], 300)
		# a record worked out before the split is worked out again by the daily job
		entry.pop("operators")
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, MAY), "tables", frappe.as_json(record["tables"]))
		self.assertIn(MAY, gstr1.due_for_compute(COMPANY_GSTIN))
		self.assertIsNone(self.operator()["books_14a"])

	def test_ties_with_the_books(self):
		self.ecom_sale()
		self.compute()
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=100)
		self.log(MAY, "2026-08-02 10:00:00")
		found = self.operator()
		self.assertEqual((found["books_14a"], found["filed_14a"], found["reported"]), (100, None, 100))
		self.assertEqual((found["difference"], found["state"]), (0, "ties"))
		self.assertEqual(self.codes("T3"), [])

	def test_differs_from_the_filed_return_is_red(self):
		self.ecom_sale()
		self.compute(filed=lambda data: data[SUPECOM_52][OPERATOR].update(total_taxable_value=90))
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=100)
		self.log(MAY, "2026-08-02 10:00:00")
		found = self.operator()
		self.assertEqual((found["books_14a"], found["filed_14a"], found["reported"]), (100, 90, 100))
		self.assertEqual((found["difference"], found["state"]), (10, "differs"))
		[item] = self.codes("T3")
		self.assertEqual((item["severity"], item["area"], item["period"], item["gstin"]), ("red", "tdstcs", MAY, COMPANY_GSTIN))
		for text in (OPERATOR, gst.money(100), gst.money(90), gst.money(10), "Table 14(a)"):
			self.assertIn(text, item["message"])
		self.assertTrue(item["action"].startswith("Correct Table 14(a) in the next GSTR-1 (Table 14A) or ask the operator "
												  "to amend GSTR-8."))  # fmt: skip
		self.assertEqual((item["reference_doctype"], item["document"]), ("GST Inward Supply", OPERATOR))

	def test_filed_figure_wins_over_the_books(self):
		"""Compared with the filed return once it is there: the books differing does not matter then."""
		self.ecom_sale()
		self.compute(filed=lambda data: data[SUPECOM_52][OPERATOR].update(total_taxable_value=80))
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=80)
		self.log(MAY, "2026-08-02 10:00:00")
		self.assertEqual(self.operator()["state"], "ties")
		self.assertEqual(self.codes("T3"), [])

	def test_differs_from_the_books_only_is_amber(self):
		self.ecom_sale()
		self.compute()  # GSTR-1 not filed
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=70)
		self.log(MAY, "2026-08-02 10:00:00")
		found = self.operator()
		self.assertEqual((found["filed_14a"], found["difference"], found["state"]), (None, -30, "differs"))
		[item] = self.codes("T3")
		self.assertEqual(item["severity"], "amber")
		self.assertIn("GSTR-1 052026 not filed yet", item["message"])

	def test_a_filed_table_14_not_downloaded_is_not_red(self):
		"""P1-3 (audit 2026-12-13): India Compliance's download of a filed GSTR-1 has no Table 14 (it never fetches
		SUPECO): the filed figure is not known, never nil, so the operator's GSTR-8 is compared with the books (amber)."""
		self.ecom_sale()
		self.compute(filed=lambda data: [data.pop(SUPECOM_52, None), data.pop("Liable to pay tax u/s 9(5)", None)])
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=70)
		self.log(MAY, "2026-08-02 10:00:00")
		found = self.operator()
		self.assertEqual((found["books_14a"], found["filed_14a"], found["difference"], found["state"]),
						 (100, None, -30, "differs"))  # fmt: skip
		[item] = self.codes("T3")
		self.assertEqual(item["severity"], "amber")
		# filed: the message says why the filed figure is not used, never "not filed"
		self.assertNotIn("not filed", item["message"])
		self.assertIn("filed", item["message"])
		self.assertIn("Table 14(a) as filed is not known", item["message"])

	def test_amber_t3_says_why_the_filed_figure_is_not_used(self):
		row = {"gstin": COMPANY_GSTIN, "period": MAY}
		base = {"etin": OPERATOR, "reported": 70, "books_14a": 100, "filed_14a": None, "difference": -30,
				"return_period": MAY, "first_reported": None, "first_invoice": None}  # fmt: skip
		for why, words in (("not_filed", "GSTR-1 052026 not filed yet"), ("not_downloaded", "figures not downloaded"),
						   ("total", "a total only"), ("not_known", "Table 14(a) as filed is not known")):  # fmt: skip
			item = tdstcs._t3(row, {**base, "filed_why": why}, "current")
			self.assertEqual(item["severity"], "amber", why)
			self.assertIn(words, item["message"], why)

	def test_red_t3_says_an_amendment_shows_only_in_the_next_period_and_can_be_explained(self):
		"""The amendments (GSTR-1 Table 14A, the operator's amended GSTR-8) are not downloaded here: a corrected
		difference stays until the next period's return carries it; the issue can be explained meanwhile."""
		self.ecom_sale()
		self.compute(filed=lambda data: data[SUPECOM_52][OPERATOR].update(total_taxable_value=90))
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=100)
		self.log(MAY, "2026-08-02 10:00:00")
		[item] = self.codes("T3")
		self.assertEqual(item["severity"], "red")
		self.assertIn("amendment", item["action"])
		self.assertIn("next", item["action"])
		self.assertIn("explain", item["action"].lower())
		self.assertRegex("T3", api.RULE)

	def test_a_record_worked_out_before_the_filed_basis_has_no_filed_figure(self):
		"""A record worked out before Table 14's filed basis was kept read a Table 14 never downloaded as nil: until the
		daily job works it out again, its filed figure is not known."""
		self.ecom_sale()
		self.compute(filed=lambda data: [data.pop(SUPECOM_52, None), data.pop("Liable to pay tax u/s 9(5)", None)])
		record = gstr1.load(COMPANY_GSTIN, MAY)
		for entry in record["tables"]:
			if entry.get("operators"):
				entry.pop("filed_basis", None)
				entry.pop("note", None)
				entry["filed"] = {"taxable": 0}
				for o in entry["operators"]:
					o["filed"] = {"taxable": 0}
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, MAY), "tables", frappe.as_json(record["tables"]))
		self.assertIsNone(self.operator()["filed_14a"])
		self.assertIn(MAY, gstr1.due_for_compute(COMPANY_GSTIN))

	def test_not_known_when_gstr_2a_is_not_downloaded(self):
		self.ecom_sale()
		self.compute()
		found = self.operator()
		self.assertEqual((found["books_14a"], found["reported"], found["difference"], found["state"]),
						 (100, None, None, "not_known"))  # fmt: skip
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		self.assertEqual(self.operator()["reported"], None)
		self.assertEqual(self.codes("T3"), [])

	def test_not_raised_before_the_period_settled(self):
		self.ecom_sale()
		self.compute()
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=70)
		self.log(MAY, "2026-06-20 10:00:00")  # May settles on 31 July
		self.assertEqual(self.operator()["state"], "differs")
		self.assertEqual(self.codes("T3"), [])
		self.settle()
		self.assertEqual(len(self.codes("T3")), 1)

	def test_an_operator_only_in_gstr_8_is_listed_and_differs(self):
		"""An operator that reported net supplies of the company it has no Table 14(a) line for: books 0, filed 0."""
		self.ecom_sale()
		self.compute(filed=lambda data: None)
		self.credit("TCS", party=OTHER_OPERATOR, cgst=0.5, sgst=0.5, taxable=50)
		self.credit("TCS", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=100)
		self.log(MAY, "2026-08-02 10:00:00")
		found = self.operator(OTHER_OPERATOR)
		self.assertEqual((found["books_14a"], found["filed_14a"], found["reported"], found["state"]), (0, 0, 50, "differs"))
		self.assertEqual([i["document"] for i in self.codes("T3")], [OTHER_OPERATOR])

	def test_a_stale_gstr_1_has_no_books_figure(self):
		self.ecom_sale()
		self.compute()
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, MAY), "stale", 1)
		self.assertIsNone(self.operator()["books_14a"])
		self.assertEqual(self.operator()["state"], "not_known")

	def test_quarterly_filer_compares_the_quarter_on_its_last_month(self):
		"""A quarterly filer's Table 14(a) is the quarter's: compared on the quarter's last month with the operator's
		GSTR-8 of its three months; the other months carry nothing to compare."""
		for month in ("042026", "052026", "062026"):
			frappe.get_doc({"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
							"return_period": month, "filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip
		self.ecom_sale("2026-04-15")
		self.ecom_sale("2026-06-15")
		with patch("frappe.enqueue"):
			gstr1.compute(COMPANY_GSTIN, "062026", today=TODAY)
		for month, value in (("042026", 60), ("062026", 100)):
			self.credit("TCS", period=month, party=OPERATOR, cgst=0.5, sgst=0.5, taxable=value)
		for month in ("042026", "052026", "062026"):
			self.log(month, "2026-09-02 10:00:00")
		april = self.operator(period="042026")
		self.assertEqual((april["return_period"], april["books_14a"], april["reported"], april["state"]),
						 ("062026", None, None, "not_known"))  # fmt: skip
		june = self.operator(period="062026")
		self.assertEqual((june["books_14a"], june["reported"], june["difference"], june["state"]), (200, 160, -40, "differs"))
		[item] = self.codes("T3", today="2026-12-12")
		self.assertEqual((item["period"], item["severity"]), ("062026", "amber"))

	def test_quarterly_filer_lists_an_operator_seen_in_any_month_of_the_quarter(self):
		"""An operator whose GSTR-8 has the company only in the quarter's first or second month (no sale through it
		booked) is still compared on the quarter's last month."""
		for month in ("042026", "052026", "062026"):
			frappe.get_doc({"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
							"return_period": month, "filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip
		self.ecom_sale("2026-06-15")
		self.ecom_sale("2026-04-15", operator=OTHER_OPERATOR)
		with patch("frappe.enqueue"):
			gstr1.compute(COMPANY_GSTIN, "062026", today=TODAY)
		self.credit("TCS", period="062026", party=OPERATOR, cgst=0.5, sgst=0.5, taxable=100)
		self.credit("TCS", period="042026", party=OTHER_OPERATOR, cgst=0.5, sgst=0.5, taxable=60)
		self.credit("TCS", period="052026", party="24AAACF0001A1Z1", cgst=0.5, sgst=0.5, taxable=40)  # only in May
		for month in ("042026", "052026", "062026"):
			self.log(month, "2026-09-02 10:00:00")
		june = {o["etin"]: o for o in self.row("TCS", "062026")["operators"]}
		self.assertEqual((june[OTHER_OPERATOR]["books_14a"], june[OTHER_OPERATOR]["reported"]), (100, 60))
		self.assertEqual((june["24AAACF0001A1Z1"]["books_14a"], june["24AAACF0001A1Z1"]["reported"],
						  june["24AAACF0001A1Z1"]["state"]), (0, 40, "differs"))  # fmt: skip
		self.assertIn("24AAACF0001A1Z1", [i["document"] for i in self.codes("T3")])


class TestHomeRow(TdsTcsCase):
	"""Home's compare row "tdstcs" (books receivable · GSTR-2A credit), only when the company has TDS / TCS in the
	period; T1–T3 reach Needs you as other issues do."""

	def home(self, period=MAY):
		from accounts_intelligence.gst import home

		return home.home(COMPANY_GSTIN, period)

	def opened(self, row, side):
		from accounts_intelligence.gst import breakup

		entry = row["drill"][side]
		return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry.get("extra"), shown=row[side])

	def test_no_row_without_tds_or_tcs(self):
		self.assertNotIn("tdstcs", [r["key"] for r in self.home()["compare"]])

	def test_books_receivable_against_gstr_2a_credit(self):
		self.set_account("TDS", "GST TDS CGST Receivable", "CGST")
		self.set_account("TDS", "GST TDS SGST Receivable", "SGST")
		self.credit()
		self.log(MAY, "2026-06-20 10:00:00")
		self.book({"GST TDS CGST Receivable": 100, "GST TDS SGST Receivable": 60})
		result = self.home()
		self.assertEqual([r["key"] for r in result["compare"]], ["purchases", "sales", "gstr3b", "ledger", "tdstcs", "reversals"])
		row = next(r for r in result["compare"] if r["key"] == "tdstcs")
		self.assertEqual((row["label"], row["erp"], row["portal"], row["ims"], row["gap"], row["state"]),
						 ("TDS / TCS credit", 160, 200, None, -40, "gap"))  # fmt: skip
		self.assertEqual(row["link"], {"page": "tdstcs", "params": {"gstin": COMPANY_GSTIN, "period": MAY}})
		for side in ("erp", "portal"):
			drawer = self.opened(row, side)
			self.assertTrue(drawer["adds_up"], drawer["reconcile"])
			self.assertEqual(sum(drawer["total"].values()), row[side])
		[need] = [n for n in result["needs_you"] if n["key"] == "issues"]
		self.assertIn("T1", need["detail"])

	def test_a_gap_t1_waits_for_is_not_settled_not_red(self):
		"""T1 judges the books ahead only from a GSTR-2A downloaded after the period settled (a deductor may file late):
		Home's row says the same — not known yet (amber), not a red gap."""
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-06-20 10:00:00")  # May settles on 31 July
		self.book({"GST TDS Receivable": 260})
		self.assertEqual(self.codes("T1"), [])
		row = next(r for r in self.home()["compare"] if r["key"] == "tdstcs")
		self.assertEqual((row["erp"], row["portal"], row["state"]), (260, 200, "unknown"))
		self.assertIn("not settled", (row["note_detail"] or row["note"]).lower())
		self.settle()
		self.assertEqual(len(self.codes("T1")), 1)
		row = next(r for r in self.home()["compare"] if r["key"] == "tdstcs")
		self.assertEqual(row["state"], "gap")

	def test_books_not_known_say_why(self):
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log(MAY, "2026-08-02 10:00:00")
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		TdsTcsCase.book_plain(self, [(account("GST TDS Receivable"), 200, 0, {}), (cash, 0, 200, {})])
		row = next(r for r in self.home()["compare"] if r["key"] == "tdstcs")
		self.assertEqual((row["erp"], row["state"]), (None, "unknown"))
		self.assertNotIn("No receivable account set", row["note_detail"] or row["note"])
		self.assertIn("GSTIN", row["note_detail"] or row["note"])

	def test_one_account_for_every_head_and_a_side_not_known(self):
		self.set_account("TCS", "GST TCS Receivable")
		self.credit("TCS", party=OPERATOR, cgst=1, sgst=1)
		self.book({"GST TCS Receivable": 2})
		row = next(r for r in self.home()["compare"] if r["key"] == "tdstcs")
		self.assertEqual((row["erp"], row["portal"], row["gap"], row["state"]), (2, None, None, "unknown"))
		self.assertIn("GSTR-2A", row["note"])
		self.assertNotIn("portal", row["drill"])
		drawer = self.opened(row, "erp")
		self.assertTrue(drawer["adds_up"], drawer["reconcile"])
		self.log(MAY, "2026-06-20 10:00:00")
		row = next(r for r in self.home()["compare"] if r["key"] == "tdstcs")
		self.assertEqual((row["erp"], row["portal"], row["state"]), (2, 2, "ok"))


class TestBackInGst(TdsTcsCase):
	"""2026-12-13: TDS / TCS is back in every registry it left on 2026-12-12 (test_gst_no_tdstcs, gone), and the patch
	that removed it does nothing now."""

	def test_the_area_is_in_every_registry(self):
		from accounts_intelligence.gst import close, codes, fresh, gst_sync, views

		self.assertIn("tdstcs", gst_sync.AREAS)
		self.assertEqual(gst_sync.RETIRED_CODES, frozenset())
		self.assertLessEqual({"T1", "T2", "T3"}, set(codes.TITLES))
		self.assertLessEqual({"T1", "T2", "T3", "D13"}, set(views.boot()["codes"]))
		self.assertEqual(missing.LABELS["D13"], "TDS / TCS receivable account not set")
		self.assertEqual((close.OTHER_PAGES["tdstcs"], close.TITLES["others"]),
						 ("TDS / TCS", "Other returns: job work, ISD, TDS / TCS"))  # fmt: skip
		self.assertIn("accounts_intelligence.gst.api.tdstcs", fresh._ENDPOINTS)
		from accounts_intelligence.gst import breakup

		self.assertLessEqual({"tdstcs.portal", "tdstcs.books", "tdstcs.difference", "tdstcs.operator", "tdstcs.table14",
							  "tdstcs.reported"}, set(breakup.FIGURES))  # fmt: skip

	def test_the_settings_carry_the_table_again(self):
		self.assertTrue(frappe.db.exists("DocType", CHILD))
		self.assertTrue(frappe.db.table_exists(CHILD))
		self.assertEqual(frappe.get_meta(gst.SETTINGS).get_field("gst_tds_tcs_accounts").options, CHILD)

	def test_the_retired_removal_patch_does_nothing(self):
		from accounts_intelligence.patches import remove_gst_tds_tcs as removal

		self.set_account("TDS", "GST TDS Receivable")
		fields = frappe.db.count("DocField", {"parent": gst.SETTINGS})
		with patch.object(frappe.db, "sql_ddl") as ddl, patch("frappe.delete_doc") as deleted:
			removal.execute()
			removal.execute()
		ddl.assert_not_called()
		deleted.assert_not_called()
		self.assertTrue(frappe.db.exists("DocType", CHILD))
		self.assertEqual(frappe.db.count(CHILD), 1)
		self.assertEqual(frappe.db.count("DocField", {"parent": gst.SETTINGS}), fields)
		self.assertIn("accounts_intelligence.patches.remove_gst_tds_tcs",
					  frappe.get_file_items(frappe.get_app_path("accounts_intelligence", "patches.txt")))  # fmt: skip


class TestRestoreRows(TdsTcsCase):
	"""patches/restore_gst_tds_tcs_accounts: a site that ran the old removal (12 December) lost its GST TDS / TCS
	receivable rows; the retired patch does not bring them back. The new one, when the table is empty, rebuilds the rows
	from the settings' Versions (each save's added / changed / removed rows, replayed in order: the latest state they
	held), keeps only accounts that still exist, are ledgers and belong to the company, and changes nothing else."""

	def version(self, **data):
		return frappe.get_doc({"doctype": "Version", "ref_doctype": gst.SETTINGS, "docname": gst.SETTINGS,
							   "data": frappe.as_json({"changed": [], "added": [], "removed": [], "row_changed": [],
													   **data})}).insert(ignore_permissions=True)  # fmt: skip

	def saved(self, name, kind, account_name, head=None, idx=1):
		return ["gst_tds_tcs_accounts", {"name": name, "idx": idx, "kind": kind, "account": account_name,
										 "tax_head": head, "parent": gst.SETTINGS, "parentfield": "gst_tds_tcs_accounts",
										 "doctype": CHILD}]  # fmt: skip

	def rows(self):
		return [(r.kind, r.account, r.tax_head or None) for r in frappe.get_all(
			CHILD, filters={"parent": gst.SETTINGS}, fields=["kind", "account", "tax_head"], order_by="idx")]  # fmt: skip

	def test_rows_come_back_from_the_versions_once(self):
		from accounts_intelligence.patches import restore_gst_tds_tcs_accounts as restore

		frappe.db.delete("Version", {"ref_doctype": gst.SETTINGS})
		cgst, sgst, tcs = account("GST TDS CGST Receivable"), account("GST TDS SGST Receivable"), account("GST TCS Receivable")
		other = frappe.db.get_value("Account", {"company": ["!=", COMPANY], "is_group": 0}, "name")
		self.version(added=[self.saved("r1", "TDS", cgst, "IGST", 1), self.saved("r2", "TDS", sgst, "SGST", 2),
							self.saved("r3", "TCS", tcs, None, 3), self.saved("r4", "TDS", other, None, 4),
							self.saved("r5", "TCS", "Deleted Receivable - _TIRC", None, 5),
							["gst_account_roles", {"gstin": COMPANY_GSTIN, "role": "Interest", "account": cgst}]])  # fmt: skip
		self.version(row_changed=[["gst_tds_tcs_accounts", 0, "r1", [["tax_head", "IGST", "CGST"]]]])
		self.version(added=[self.saved("r6", "TCS", account("GST TCS Old"), None, 6)],
					 removed=[self.saved("r6", "TCS", account("GST TCS Old"), None, 6)])  # fmt: skip
		self.assertEqual(self.rows(), [])
		singles = frappe.db.sql("select field, value from `tabSingles` where doctype = %s order by field", gst.SETTINGS)
		roles = frappe.db.count("Accounts Intelligence GST Account Role")
		restore.execute()
		self.assertEqual(self.rows(), [("TDS", cgst, "CGST"), ("TDS", sgst, "SGST"), ("TCS", tcs, None)])
		restore.execute()  # once: the table is no longer empty
		self.assertEqual(len(self.rows()), 3)
		self.assertEqual(frappe.db.sql("select field, value from `tabSingles` where doctype = %s order by field",
									   gst.SETTINGS), singles)  # fmt: skip
		self.assertEqual(frappe.db.count("Accounts Intelligence GST Account Role"), roles)
		self.assertIn("accounts_intelligence.patches.restore_gst_tds_tcs_accounts",
					  frappe.get_file_items(frappe.get_app_path("accounts_intelligence", "patches.txt")))  # fmt: skip

	def test_a_table_with_rows_or_rows_removed_on_purpose_is_left_alone(self):
		from accounts_intelligence.patches import restore_gst_tds_tcs_accounts as restore

		frappe.db.delete("Version", {"ref_doctype": gst.SETTINGS})
		cgst = account("GST TDS CGST Receivable")
		self.version(added=[self.saved("r1", "TDS", cgst, "CGST")])
		self.version(removed=[self.saved("r1", "TDS", cgst, "CGST")])  # taken out in the form: stays out
		restore.execute()
		self.assertEqual(self.rows(), [])
		frappe.db.delete("Version", {"ref_doctype": gst.SETTINGS})
		self.version(added=[self.saved("r1", "TDS", cgst, "CGST")])
		self.set_account("TCS", "GST TCS Receivable")  # set again by hand already
		restore.execute()
		self.assertEqual(self.rows(), [("TCS", account("GST TCS Receivable"), None)])
