"""GST account roles per GSTIN (audit 2026-12-13, section 3.3; P1-4): the child table of Accounts Intelligence Settings
that says which of the company's own ledger accounts is a GSTIN's electronic credit ledger, unclaimed ITC, cash ledger,
tax payable and so on, its rules (an account in one role and under one head, a GSTIN of the company, the heads a role
allows, never one of India Compliance's GST accounts), and the readers the checks use."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import account_roles
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

KA_GSTIN = "29AAQCA8719H1Z2"  # the test company's Karnataka registration (same PAN)
ISD_GSTIN = "24AAQCA8719H2ZB"  # its input service distributor


def account(name, parent="Tax Assets - _TIRC", group=False):
	"""A ledger (or group) account of the test company, made once."""
	full = f"{name} - _TIRC"
	if not frappe.db.exists("Account", full):
		frappe.get_doc({"doctype": "Account", "account_name": name, "company": COMPANY, "parent_account": parent,
						"is_group": int(group)}).insert(ignore_permissions=True)  # fmt: skip
	return full


def role_row(gstin, role, head, name, parent="Tax Assets - _TIRC"):
	return {"gstin": gstin, "role": role, "tax_head": head, "account": account(name, parent)}


def map_roles(*rows):
	"""Write role rows straight into the settings' table (what a settings save stores), replacing what was there."""
	frappe.db.delete(account_roles.DOCTYPE)
	for idx, row in enumerate(rows, 1):
		frappe.get_doc({"doctype": account_roles.DOCTYPE, "parent": gst.SETTINGS, "parenttype": gst.SETTINGS,
						"parentfield": account_roles.FIELD, "idx": idx, **row}).db_insert()  # fmt: skip


def ecl_rows(gstin=COMPANY_GSTIN, state="Gujarat"):
	"""The GGIL / K.G. Overseas pattern: one Electronic Credit Ledger account per head of the GSTIN."""
	return [role_row(gstin, account_roles.CREDIT_LEDGER, head, f"Electronic Credit Ledger-{head}-{state}")
			for head in ("IGST", "CGST", "SGST")]  # fmt: skip


class RolesCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete(account_roles.DOCTYPE)

	def tearDown(self):
		frappe.db.delete(account_roles.DOCTYPE)
		super().tearDown()

	def check(self, *rows):
		settings = frappe.get_doc(gst.SETTINGS)
		settings.set(account_roles.FIELD, list(rows))
		settings._check_gst()
		return settings


class TestRules(RolesCase):
	def test_a_good_table_saves_and_reads_back(self):
		rows = [*ecl_rows(), role_row(COMPANY_GSTIN, account_roles.UNCLAIMED, "IGST", "Unclaimed IGST-Gujarat"),
				role_row(COMPANY_GSTIN, account_roles.PENALTY, "All", "GST Penalty", "Indirect Expenses - _TIRC"),
				role_row(KA_GSTIN, account_roles.PENALTY, "All", "GST Penalty", "Indirect Expenses - _TIRC"),
				role_row(ISD_GSTIN, account_roles.LATE_FEE, "All", "GST Late Fee", "Indirect Expenses - _TIRC")]  # fmt: skip
		self.check(*rows)
		map_roles(*rows)
		found = account_roles.accounts(COMPANY_GSTIN, account_roles.CREDIT_LEDGER)
		self.assertEqual(found, {"Electronic Credit Ledger-IGST-Gujarat - _TIRC": "igst",
								 "Electronic Credit Ledger-CGST-Gujarat - _TIRC": "cgst",
								 "Electronic Credit Ledger-SGST-Gujarat - _TIRC": "sgst"})  # fmt: skip
		self.assertEqual(account_roles.accounts(COMPANY_GSTIN, account_roles.PENALTY), {"GST Penalty - _TIRC": None})
		self.assertEqual(account_roles.itc_accounts(COMPANY_GSTIN),
						 {**found, "Unclaimed IGST-Gujarat - _TIRC": "igst"})  # fmt: skip
		self.assertEqual(account_roles.itc_accounts(KA_GSTIN), {})
		self.assertEqual(len(account_roles.rows()), 7)
		self.assertEqual([r.role for r in account_roles.rows(ISD_GSTIN)], [account_roles.LATE_FEE])

	def test_the_gstin_must_be_the_companys(self):
		with self.assertRaisesRegex(frappe.ValidationError, "not a GSTIN of this company"):
			self.check(role_row("24AABCR6898M1ZN", account_roles.CREDIT_LEDGER, "IGST", "Electronic Credit Ledger-IGST-X"))

	def test_an_account_plays_one_role(self):
		with self.assertRaisesRegex(frappe.ValidationError, "one role"):
			self.check(role_row(COMPANY_GSTIN, account_roles.CREDIT_LEDGER, "IGST", "ITC IGST Gujarat"),
					   role_row(COMPANY_GSTIN, account_roles.UNCLAIMED, "IGST", "ITC IGST Gujarat"))  # fmt: skip

	def test_an_account_holds_one_head(self):
		with self.assertRaisesRegex(frappe.ValidationError, "one head"):
			self.check(role_row(COMPANY_GSTIN, account_roles.TAX_PAYABLE, "CGST", "GST Payable Gujarat"),
					   role_row(COMPANY_GSTIN, account_roles.TAX_PAYABLE, "SGST", "GST Payable Gujarat"))  # fmt: skip

	def test_a_registrations_ledger_belongs_to_one_gstin(self):
		with self.assertRaisesRegex(frappe.ValidationError, "one GSTIN"):
			self.check(role_row(COMPANY_GSTIN, account_roles.CREDIT_LEDGER, "IGST", "Electronic Credit Ledger-IGST"),
					   role_row(KA_GSTIN, account_roles.CREDIT_LEDGER, "IGST", "Electronic Credit Ledger-IGST"))  # fmt: skip

	def test_heads_a_role_allows(self):
		for role in (account_roles.CREDIT_LEDGER, account_roles.UNCLAIMED, account_roles.CASH_LEDGER,
					 account_roles.TAX_PAYABLE, account_roles.RCM_STATEMENT):  # fmt: skip
			with self.assertRaisesRegex(frappe.ValidationError, "per head", msg=role):
				self.check(role_row(COMPANY_GSTIN, role, "All", "Every head GST Gujarat"))
		with self.assertRaisesRegex(frappe.ValidationError, "every head"):
			self.check(role_row(COMPANY_GSTIN, account_roles.INTERNAL, "IGST", "Internal Non GST Purchase",
								"Indirect Expenses - _TIRC"))  # fmt: skip
		with self.assertRaisesRegex(frappe.ValidationError, "not a role"):
			self.check(role_row(COMPANY_GSTIN, "Something else", "All", "Every head GST Gujarat"))
		with self.assertRaisesRegex(frappe.ValidationError, "not a tax head"):
			self.check(role_row(COMPANY_GSTIN, account_roles.PENALTY, "UTGST", "GST Penalty", "Indirect Expenses - _TIRC"))

	def test_india_compliance_accounts_stay_in_gst_settings(self):
		from india_compliance.gst_india.utils import get_gst_accounts_by_type

		inputs = get_gst_accounts_by_type(COMPANY, "Input")
		with self.assertRaisesRegex(frappe.ValidationError, "GST Settings"):
			self.check({"gstin": COMPANY_GSTIN, "role": account_roles.CREDIT_LEDGER, "tax_head": "CGST",
						"account": inputs.cgst_account})  # fmt: skip

	def test_a_group_or_another_companys_account_is_refused(self):
		group = account("GST Ledgers Gujarat", group=True)
		with self.assertRaisesRegex(frappe.ValidationError, "group"):
			self.check({"gstin": COMPANY_GSTIN, "role": account_roles.CREDIT_LEDGER, "tax_head": "CGST", "account": group})
		other = frappe.db.get_value("Account", {"company": "_Test Company", "is_group": 0}, "name")
		with self.assertRaisesRegex(frappe.ValidationError, "not an account of"):
			self.check({"gstin": COMPANY_GSTIN, "role": account_roles.PENALTY, "tax_head": "All", "account": other})

	def test_the_same_row_twice_is_refused(self):
		row = role_row(COMPANY_GSTIN, account_roles.PENALTY, "All", "GST Penalty", "Indirect Expenses - _TIRC")
		with self.assertRaisesRegex(frappe.ValidationError, "twice"):
			self.check(row, dict(row))
