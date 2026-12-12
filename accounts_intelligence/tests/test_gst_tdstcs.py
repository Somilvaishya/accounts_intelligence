"""Tests for TDS / TCS credits received (T1, T2, D13): GSTR-2A's TDS / TCS credit of a period against the debits to the
receivable accounts set in Accounts Intelligence Settings (per head, or on the total when one account holds every
head); e-commerce sales with no TCS credit from the operator once the period settled; credits with no account set
are a setup item; nothing at all when the company has none (not applicable)."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, missing
from accounts_intelligence.gst.other import tdstcs
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, log_2a

TODAY = "2026-12-12"
CHILD = "Accounts Intelligence GST TDS TCS Account"
DEDUCTOR = "24AANFA2543R1ZG"
OPERATOR = "24AAACI1681G1ZY"


def account(name):
	full = f"{name} - _TIRC"
	if not frappe.db.exists("Account", full):
		frappe.get_doc({"doctype": "Account", "account_name": name, "company": COMPANY, "parent_account": "Tax Assets - _TIRC",
						"account_type": ""}).insert(ignore_permissions=True)  # fmt: skip
	return full


class TdsTcsCase(GSTTestCase):
	def setUp(self):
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

	def credit(self, kind="TDS", period="052026", cgst=100, sgst=100, igst=0, party=DEDUCTOR):
		return frappe.get_doc(
			{"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "classification": kind,
			 "supplier_gstin": party, "supplier_name": "Deductor", "sup_return_period": period, "is_downloaded_from_2a": 1,
			 "igst": igst, "cgst": cgst, "sgst": sgst, "cess": 0, "taxable_value": 10000, "document_value": 10000}
		).insert(ignore_permissions=True)  # fmt: skip

	def log(self, period, when):
		log_2a(period, when)

	def book(self, amounts, posting_date="2026-05-20"):
		"""A journal entry of the GSTIN debiting receivable accounts {account name: amount}."""
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		rows = [{"account": account(name), "debit_in_account_currency": value} for name, value in amounts.items()]
		rows.append({"account": cash, "credit_in_account_currency": sum(amounts.values())})
		entry = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
								"posting_date": posting_date, "accounts": rows}).insert()  # fmt: skip
		entry.submit()
		return entry

	def row(self, kind="TDS", period="052026", today=TODAY):
		return next((r for r in tdstcs.rows(COMPANY_GSTIN, today) if r["kind"] == kind and r["period"] == period), None)

	def codes(self, code, today=TODAY):
		return [i for i in tdstcs.issues(COMPANY_GSTIN, today) if i["code"] == code]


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
		self.log("052026", "2026-06-20 10:00:00")
		self.book({"GST TDS CGST Receivable": 100, "GST TDS SGST Receivable": 60})
		row = self.row()
		self.assertTrue({"gstin", "period", "kind", "portal", "books", "difference", "operators", "accounts_set"} <= set(row))
		self.assertEqual((row["portal"]["cgst"], row["books"]["cgst"], row["books"]["sgst"]), (100, 100, 60))
		self.assertEqual(row["difference"], {"igst": 0, "cgst": 0, "sgst": 40, "cess": 0})
		self.assertTrue(row["accounts_set"])
		[item] = self.codes("T1")
		self.assertEqual((item["area"], item["severity"], item["period"]), ("tdstcs", "red", "052026"))
		self.assertEqual(item["amounts"]["sgst"], 40)
		self.book({"GST TDS SGST Receivable": 40}, "2026-05-28")
		self.assertEqual(self.codes("T1"), [])

	def test_one_account_for_every_head_is_compared_on_the_total(self):
		self.set_account("TDS", "GST TDS Receivable")
		self.credit()
		self.log("052026", "2026-06-20 10:00:00")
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
		self.log("052026", "2026-06-20 10:00:00")
		self.book({"GST TDS Receivable": 200})
		self.assertEqual(self.row()["total"]["portal"], 0)
		self.assertEqual(self.codes("T1"), [])
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "052026"},
							"last_updated_on", "2026-08-02 10:00:00")  # fmt: skip
		[item] = self.codes("T1")
		self.assertIn("not on the portal", item["message"])

	def test_credits_with_no_account_set_are_a_setup_item(self):
		self.credit()
		self.log("052026", "2026-06-20 10:00:00")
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
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "112026"},
							"last_updated_on", "2026-12-14 10:00:00")  # fmt: skip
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

	def sale(self, posting_date="2026-05-15", operator=OPERATOR):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		invoice = create_sales_invoice(posting_date=posting_date, set_posting_time=1, is_in_state=1)
		frappe.db.set_value("Sales Invoice", invoice.name, "ecommerce_gstin", operator)
		return invoice

	def test_t2_operator_sales_with_no_tcs_once_settled(self):
		self.set_account("TCS", "GST TCS Receivable")
		invoice = self.sale()
		self.log("052026", "2026-06-20 10:00:00")  # before May settled (31 July)
		self.assertEqual(self.codes("T2"), [])
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "052026"},
							"last_updated_on", "2026-08-02 10:00:00")  # fmt: skip
		[item] = self.codes("T2")
		self.assertEqual((item["severity"], item["period"], item["reference_name"]), ("amber", "052026", invoice.name))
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
		self.log("052026", "2026-08-02 10:00:00")
		self.book({"GST TDS Receivable": 50})
		self.sale()
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		row = self.row()
		self.assertEqual((row["portal"], row["difference"], row["total"]["portal"]), (None, None, None))
		self.assertEqual(row["books"], None)  # one account for every head: the total only
		self.assertEqual(row["total"]["books"], 50)
		self.assertEqual(self.codes("T1") + self.codes("T2"), [])

	def test_api_roles(self):
		self.assertEqual(api.tdstcs(COMPANY_GSTIN), [])
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.tdstcs()
		finally:
			frappe.set_user("Administrator")
