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


# ── suggest / apply_suggestion ──────────────────────────────────────────────

LIABILITIES, EXPENSES = "Duties and Taxes - _TIRC", "Indirect Expenses - _TIRC"


def kg_chart():
	"""The K.G. Overseas / GGIL naming, on the test company's Karnataka registration (Gujarat has three GSTINs)."""
	return {
		"ecl": account("Electronic Credit Ledger-IGST-Karnataka"),
		"ecal": account("ECAL-CGST-KA"),
		"unclaim": account("Unclaim SGST KA", LIABILITIES),
		"payable": account("C Gst Payable - Karnataka", LIABILITIES),
		"payable_i": account("I Gst Payable - Karnataka", LIABILITIES),
		"payable_i_dup": account("IGST Payable-KA", LIABILITIES),
		"old": account("Gst Payable - Karnataka Old", LIABILITIES),
		"negative": account("Output GST Negative Liability-Karnataka"),
		"ercm": account("E-RCM-IGST-Karnataka"),
		"interest": account("Interest on Gst Liability", EXPENSES),
		"penalty": account("GST Penalty-KA", EXPENSES),
		"suspense": account("Opening Gst Liability Mismatch"),
		"gujarat": account("Electronic Credit Ledger-CGST-Gujarat"),
		"company_wide": account("GST PAYABLE", LIABILITIES),
		"group": account("Un-Claimed GST", group=True),
		"group_child": account("Unclaimed IGST", "Un-Claimed GST - _TIRC"),
		"rate": account("Input Igst Rcm 5%"),
		"unclear": account("Gst Reverse Ac"),
		"internal": account("Internal Non GST Purchase", EXPENSES),
	}


class TestSuggest(RolesCase):
	def proposals(self):
		return account_roles.propose(COMPANY)

	def find(self, found, account, **match):
		rows = [r for r in found["rows"] if r["account"] == account and all(r[k] == v for k, v in match.items())]
		return rows

	def test_rows_from_the_names(self):
		chart = kg_chart()
		found = self.proposals()
		self.assertEqual(set(found), {"company", "gstins", "rows", "unplaced", "redundant", "classification",
									  "india_compliance"})  # fmt: skip
		expect = {
			"ecl": (account_roles.CREDIT_LEDGER, "IGST"), "ecal": (account_roles.CASH_LEDGER, "CGST"),
			"unclaim": (account_roles.UNCLAIMED, "SGST"), "payable": (account_roles.TAX_PAYABLE, "CGST"),
			"payable_i": (account_roles.TAX_PAYABLE, "IGST"),
			"negative": (account_roles.NEGATIVE_LIABILITY, "All"), "ercm": (account_roles.RCM_STATEMENT, "IGST"),
			"penalty": (account_roles.PENALTY, "All"),
		}  # fmt: skip
		for key, (role, head) in expect.items():
			rows = self.find(found, chart[key])
			self.assertEqual([(r["gstin"], r["role"], r["tax_head"]) for r in rows], [(KA_GSTIN, role, head)], key)
			self.assertTrue(rows[0]["why"])
			self.assertFalse(rows[0]["mapped"])
		# an expense with no place in its name serves every GSTIN of the company
		own = {r["gstin"] for r in found["gstins"]}
		self.assertEqual({r["gstin"] for r in self.find(found, chart["interest"], role=account_roles.INTEREST)}, own)
		self.assertEqual({r["gstin"] for r in self.find(found, chart["internal"], role=account_roles.INTERNAL)}, own)
		self.assertEqual({r["gstin"] for r in self.find(found, chart["suspense"], role=account_roles.SUSPENSE)}, own)
		# a duplicate of another account of the same registration's ledger is to be merged, not mapped: it is listed as
		# redundant only, never as a row to map
		self.assertEqual(self.find(found, chart["payable_i_dup"]), [])
		self.assertIn(chart["payable_i_dup"], {r["account"] for r in found["redundant"]})
		# nothing written
		self.assertEqual(account_roles.rows(), [])

	def test_what_cannot_be_placed_or_looks_redundant(self):
		chart = kg_chart()
		found = self.proposals()
		[gujarat] = [r for r in found["unplaced"] if r["account"] == chart["gujarat"]]
		self.assertEqual((gujarat["role"], gujarat["tax_head"]), (account_roles.CREDIT_LEDGER, "CGST"))
		self.assertIn("24AAQCA8719H1ZC", gujarat["why"])
		self.assertEqual(self.find(found, chart["gujarat"]), [])
		redundant = {r["account"]: r for r in found["redundant"]}
		for key, words in (("old", "legacy"), ("company_wide", "company-wide"), ("group", "group"),
						   ("group_child", "company-wide"), ("rate", "rate"), ("unclear", "use"),
						   ("payable_i_dup", "duplicate")):  # fmt: skip
			self.assertIn(chart[key], redundant, key)
			self.assertIn(words, redundant[chart[key]]["why"].lower(), key)
			self.assertTrue(redundant[chart[key]]["advice"], key)
		self.assertIn("disable", redundant[chart["old"]]["advice"])
		self.assertIn(chart["payable_i"], redundant[chart["payable_i_dup"]]["why"])
		self.assertNotIn(chart["ecl"], redundant)
		for account_name in account_roles.ic_accounts(COMPANY):
			self.assertNotIn(account_name, redundant)
			self.assertEqual(self.find(found, account_name), [])
		# unused: a GST account with no entries at all
		self.assertIn("Output Tax CGST Refund - _TIRC", redundant)
		self.assertIn("no entries", redundant["Output Tax CGST Refund - _TIRC"]["why"])

	def test_classification(self):
		chart = kg_chart()
		found = {r["account"]: r for r in self.proposals()["classification"]}
		self.assertEqual((found[chart["unclaim"]]["root_type"], found[chart["unclaim"]]["expected"]), ("Liability", "Asset"))
		self.assertNotIn(chart["ecl"], found)
		self.assertNotIn(chart["payable"], found)

	def test_one_gstin_takes_every_account_without_a_place(self):
		from unittest.mock import patch

		chart = kg_chart()
		with patch.object(gst, "company_gstins", return_value=[KA_GSTIN]):
			found = self.proposals()
		[row] = self.find(found, chart["group_child"])
		self.assertEqual((row["gstin"], row["role"], row["tax_head"]), (KA_GSTIN, account_roles.UNCLAIMED, "IGST"))
		self.assertEqual(self.find(found, chart["gujarat"])[0]["gstin"], KA_GSTIN)

	def test_mapped_rows_are_marked(self):
		chart = kg_chart()
		map_roles({"gstin": KA_GSTIN, "role": account_roles.CREDIT_LEDGER, "tax_head": "IGST", "account": chart["ecl"]},
				  {"gstin": KA_GSTIN, "role": account_roles.SUSPENSE, "tax_head": "All", "account": chart["ercm"]})  # fmt: skip
		found = self.proposals()
		self.assertTrue(self.find(found, chart["ecl"])[0]["mapped"])
		[ercm] = self.find(found, chart["ercm"])
		self.assertFalse(ercm["mapped"])
		self.assertEqual(ercm["mapped_as"], f"{account_roles.SUSPENSE} (All) of {KA_GSTIN}")


class TestApply(RolesCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_apply_every_suggestion_then_nothing_more(self):
		chart = kg_chart()
		result = account_roles.apply_suggestion()
		self.assertGreater(result["added"], 10)
		stored = {(r.gstin, r.role, r.tax_head, r.account) for r in account_roles.rows()}
		self.assertIn((KA_GSTIN, account_roles.CREDIT_LEDGER, "IGST", chart["ecl"]), stored)
		self.assertFalse(any(r[3] == chart["gujarat"] for r in stored))  # not placed: not written
		self.assertFalse(any(r[3] == chart["payable_i_dup"] for r in stored))  # flagged a duplicate: not written
		self.assertEqual(account_roles.apply_suggestion()["added"], 0)

	def test_rows_of_accounts_the_suggestion_flags_redundant_are_not_written(self):
		"""A client that sends the duplicate's row anyway (an older page, a hand-made call): skipped, and said so."""
		chart = kg_chart()
		dup = {"gstin": KA_GSTIN, "role": account_roles.TAX_PAYABLE, "tax_head": "IGST", "account": chart["payable_i_dup"]}
		kept = {**dup, "account": chart["payable_i"]}
		result = account_roles.apply_suggestion([dup, kept])
		self.assertEqual(result["added"], 1)
		self.assertEqual([r.account for r in account_roles.rows()], [chart["payable_i"]])
		self.assertEqual([r["account"] for r in result["skipped"]], [chart["payable_i_dup"]])
		self.assertIn("duplicate", result["skipped"][0]["why"].lower())

	def test_apply_chosen_rows(self):
		import json

		chart = kg_chart()
		chosen = [{"gstin": KA_GSTIN, "role": account_roles.CREDIT_LEDGER, "tax_head": "CGST", "account": chart["gujarat"]}]
		self.assertEqual(account_roles.apply_suggestion(json.dumps(chosen))["added"], 1)
		self.assertEqual([r.account for r in account_roles.rows()], [chart["gujarat"]])
		with self.assertRaisesRegex(frappe.ValidationError, "one role"):
			account_roles.apply_suggestion([{**chosen[0], "role": account_roles.UNCLAIMED}])
		with self.assertRaisesRegex(frappe.ValidationError, "gstin, role, tax_head and account"):
			account_roles.apply_suggestion([{"gstin": KA_GSTIN}])

	def test_roles(self):
		from accounts_intelligence.tests.test_gst_api import _user

		kg_chart()
		clerk = _user("ai-gst-clerk@example.com", ["Accounts User"])
		nobody = _user("ai-gst-nobody@example.com", ["Blogger"])
		manager = _user("ai-gst-manager@example.com", ["Accounts Manager"])
		ai_manager = _user("ai-gst-ai-manager@example.com", ["Accounts Intelligence Manager"])
		frappe.set_user(clerk)
		self.assertIn("rows", account_roles.suggest())
		self.assertRaises(frappe.PermissionError, account_roles.apply_suggestion)
		with self.assertRaisesRegex(frappe.ValidationError, "this site's company"):
			account_roles.suggest("_Test Company")
		frappe.set_user(nobody)
		self.assertRaises(frappe.PermissionError, account_roles.suggest)
		# the rows are the settings' own: whoever may write Accounts Intelligence Settings (System Manager, Accounts
		# Intelligence Manager) maps them, and no one else — an Accounts Manager cannot change what drives the JE lock
		frappe.set_user(manager)
		self.assertRaises(frappe.PermissionError, account_roles.apply_suggestion)
		self.assertEqual(account_roles.rows(), [])
		frappe.set_user(ai_manager)
		self.assertGreater(account_roles.apply_suggestion()["added"], 0)
