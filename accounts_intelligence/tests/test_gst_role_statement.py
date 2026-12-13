"""The GSTIN's GST role accounts against the returns and the register (gst/liability/roles.py, audit section 3.3): the
credit ledger accounts against the credit ledger rebuilt from the filed returns (L8), the unclaimed accounts against the
register's ITC not claimed (L9), tax payable credited by the set-off against 6.1 tax paid in cash (L10), the negative
liability shown and never compared, suspense against nil (L11); "not known" where the mapping or the return is missing;
a drill on every figure that adds up."""

import frappe

from accounts_intelligence.gst import account_roles, breakup, codes
from accounts_intelligence.gst.liability import ledger, roles
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_account_roles import ecl_rows, map_roles, role_row
from accounts_intelligence.tests.test_gst_gstr3b import LiabilityCase
from accounts_intelligence.tests.test_gst_ledger import filed
from accounts_intelligence.tests.test_gst_retsum import heads

OCT, NOV = "102026", "112026"
LIABILITIES = "Duties and Taxes - _TIRC"


def paid(liability=(0, 0, 0, 0), used=None, cash=None):
	"""A filed return whose 6.1 has the liability other than reverse charge, the credit used (GSTN keys) and the tax paid
	in cash (by default the liability less the credit used; less when a negative liability was adjusted)."""
	data = filed(oth=(0, 100, 100, 0), used=used)
	data["tx_pmt"]["tx_py"][0].update(dict(zip(("iamt", "camt", "samt", "csamt"), liability, strict=True)))
	if cash is None:
		cash = list(liability)
		for key, value in (used or {}).items():
			cash[{"i": 0, "c": 1, "s": 2, "cs": 3}[key.split("_")[0]]] -= value
	data["tx_pmt"]["pdcash"][0].update(dict(zip(("ipd", "cpd", "spd", "cspd"), cash, strict=True)))
	return data


class RoleStatementCase(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(ledger.STATUS, {"gstin": COMPANY_GSTIN})
		frappe.db.sql("update `tabJournal Entry` set docstatus = 2 where company_gstin = %s and docstatus = 1", COMPANY_GSTIN)
		frappe.db.sql("update `tabGL Entry` set is_cancelled = 1 where voucher_type = 'Journal Entry' and company_gstin = %s",
					  COMPANY_GSTIN)  # fmt: skip
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)

	def map(self, *extra):
		rows = [*ecl_rows(),
				*(role_row(COMPANY_GSTIN, account_roles.UNCLAIMED, h, f"Unclaimed {h}-Gujarat") for h in ("CGST", "SGST")),
				*(role_row(COMPANY_GSTIN, account_roles.TAX_PAYABLE, h, f"{h} Payable - Gujarat", LIABILITIES)
				  for h in ("CGST", "SGST")),
				role_row(COMPANY_GSTIN, account_roles.NEGATIVE_LIABILITY, "All", "Output GST Negative Liability-Gujarat"),
				role_row(COMPANY_GSTIN, account_roles.SUSPENSE, "All", "Opening Gst Liability Mismatch-Gujarat"),
				*extra]  # fmt: skip
		map_roles(*rows)
		found = {}
		for row in rows:
			found[(row["role"], row["tax_head"])] = row["account"]
		return found

	def ic(self, kind, head):
		return {h: a for a, h in ledger.accounts(COMPANY, kind).items()}[head]

	def journal(self, posting_date, rows):
		return frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": posting_date,
			 "accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c}
						  for a, d, c in rows]}
		).submit()  # fmt: skip

	def lines(self, period=OCT):
		[row] = [r for r in roles.build(COMPANY_GSTIN)["rows"] if r["period"] == period]
		return {line["key"]: line for line in row["lines"]}

	def codes(self, code):
		return [i for i in roles.issues(COMPANY_GSTIN) if i["code"] == code]

	def october(self, used=None, liability=(0, 50, 50, 0), cash=None):
		"""October filed on 20 November: 4(C) CGST / SGST 100 in, 6.1 liability 50 / 50 of which credit used 30 / 30."""
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
		self.file_3b(OCT, filing_date="2026-11-20")
		self.store(paid(liability, used or {"c_pdc": 30, "s_pds": 30}, cash), OCT)

	def standard_books(self, m, cash=20):
		"""The standard flow: the claim into the credit ledger, the set-off on the filing day (credit and cash), the cash
		paid from the bank."""
		ecl_c, ecl_s = m[(account_roles.CREDIT_LEDGER, "CGST")], m[(account_roles.CREDIT_LEDGER, "SGST")]
		pay_c, pay_s = m[(account_roles.TAX_PAYABLE, "CGST")], m[(account_roles.TAX_PAYABLE, "SGST")]
		self.journal("2026-10-31", [(ecl_c, 100, 0), (ecl_s, 100, 0), (self.ic("Input", "cgst"), 0, 100),
									(self.ic("Input", "sgst"), 0, 100)])  # fmt: skip
		self.journal("2026-11-20", [(self.ic("Output", "cgst"), 30 + cash, 0), (self.ic("Output", "sgst"), 30 + cash, 0),
									(ecl_c, 0, 30), (ecl_s, 0, 30), (pay_c, 0, cash), (pay_s, 0, cash)])  # fmt: skip
		self.journal("2026-11-20", [(pay_c, cash, 0), (pay_s, cash, 0), ("Cash - _TIRC", 0, 2 * cash)])


class TestRoleStatement(RoleStatementCase):
	def test_the_standard_flow_ties(self):
		m = self.map()
		self.october()
		self.standard_books(m)
		found = self.lines()
		self.assertEqual(list(found), [roles.CREDIT, roles.UNCLAIMED, roles.PAYABLE, roles.NEGATIVE, roles.SUSPENSE])
		credit = found[roles.CREDIT]
		self.assertEqual((credit["books"], credit["expected"], credit["state"]), (heads(0, 70, 70), heads(0, 70, 70), "ties"))
		self.assertEqual(credit["accounts"], sorted(account_roles.accounts(COMPANY_GSTIN, account_roles.CREDIT_LEDGER)))
		payable = found[roles.PAYABLE]
		self.assertEqual((payable["books"], payable["expected"], payable["state"]), (heads(0, 20, 20), heads(0, 20, 20), "ties"))
		self.assertEqual(found[roles.UNCLAIMED]["state"], "ties")  # nothing held, nothing booked
		self.assertEqual(found[roles.SUSPENSE]["state"], "ties")
		negative = found[roles.NEGATIVE]
		self.assertEqual((negative["state"], negative["by_head"], negative["books_total"]), ("not_known", False, 0))
		self.assertIn("not read", negative["why"])
		self.assertEqual(roles.issues(COMPANY_GSTIN), [])

	def test_credit_ledger_accounts_that_differ_are_l8_at_the_latest_period(self):
		m = self.map()
		self.october()
		self.standard_books(m)
		self.journal("2026-10-15", [(m[(account_roles.CREDIT_LEDGER, "CGST")], 5, 0), (self.ic("Input", "cgst"), 0, 5)])
		credit = self.lines()[roles.CREDIT]
		self.assertEqual((credit["state"], credit["difference"]), ("differs", heads(0, -5, 0)))
		self.file_3b(NOV, filing_date="2026-12-20")
		self.store(filed(), NOV)  # nothing in, nothing used: the difference carries
		[item] = self.codes("L8")
		self.assertEqual((item["severity"], item["period"], item["area"], item["amounts"]["cgst"]), ("amber", NOV, "liability", -5))
		self.assertIn("since GSTR-3B 102026", item["message"])
		self.assertIn("L8", codes.TITLES)

	def test_unclaimed_accounts_against_the_register(self):
		m = self.map()
		self.october()
		self.standard_books(m)
		self.make_pi(posting_date="2026-10-10", set_posting_time=1, bill_date="2026-10-10")  # unclaimed: 9 / 9 held
		unclaimed = self.lines()[roles.UNCLAIMED]
		self.assertEqual((unclaimed["expected"], unclaimed["books"], unclaimed["state"]),
						 (heads(0, 9, 9), heads(0, 0, 0), "differs"))  # fmt: skip
		[item] = self.codes("L9")
		self.assertEqual(item["amounts"]["sgst"], 9)
		self.journal("2026-11-20", [(m[(account_roles.UNCLAIMED, "CGST")], 9, 0), (m[(account_roles.UNCLAIMED, "SGST")], 9, 0),
									(self.ic("Input", "cgst"), 0, 9), (self.ic("Input", "sgst"), 0, 9)])  # fmt: skip
		self.assertEqual(self.lines()[roles.UNCLAIMED]["state"], "ties")
		self.assertEqual(self.codes("L9"), [])

	def test_tax_payable_against_6_1_cash_per_period(self):
		m = self.map()
		self.october()
		self.standard_books(m, cash=15)  # 6.1 says 20 paid in cash
		payable = self.lines()[roles.PAYABLE]
		self.assertEqual((payable["state"], payable["difference"]), ("differs", heads(0, 5, 5)))
		[item] = self.codes("L10")
		self.assertEqual((item["period"], item["amounts"]["cgst"]), (OCT, 5))
		self.assertEqual(payable["window"]["until"], "2026-11-20")

	def november(self, m, cash):
		"""November filed on 10 December, 6.1 as October's; the set-off credits cash to tax payable that day."""
		self.file_3b(NOV, filing_date="2026-12-10")
		self.store(paid((0, 50, 50, 0), {"c_pdc": 30, "s_pds": 30}), NOV)
		pay_c, pay_s = m[(account_roles.TAX_PAYABLE, "CGST")], m[(account_roles.TAX_PAYABLE, "SGST")]
		self.journal("2026-12-10", [(self.ic("Output", "cgst"), cash, 0), (self.ic("Output", "sgst"), cash, 0),
									(pay_c, 0, cash), (pay_s, 0, cash)])  # fmt: skip

	def test_tax_payable_is_judged_at_the_latest_period_only(self):
		"""L10 as L8: one issue, at the latest period compared, naming the first period of the run it differs in — not
		one per period (20 periods x 9 GSTINs of amber at once after one-click mapping)."""
		m = self.map()
		self.october()
		self.standard_books(m, cash=15)
		self.november(m, cash=15)
		self.assertEqual(self.lines(NOV)[roles.PAYABLE]["state"], "differs")
		[item] = self.codes("L10")
		self.assertEqual((item["period"], item["amounts"]["cgst"]), (NOV, 5))
		self.assertIn("since GSTR-3B 102026", item["message"])

	def test_a_later_period_that_ties_leaves_no_l10(self):
		m = self.map()
		self.october()
		self.standard_books(m, cash=15)  # October differs
		self.november(m, cash=20)  # November ties
		self.assertEqual(self.codes("L10"), [])

	def test_cash_expected_is_6_1_cash_less_reverse_charge(self):
		"""A month that set a negative liability off against the tax: 6.1 paid 10 / 10 in cash on a liability of 50 / 50
		with 30 / 30 of credit. The cash the set-off credits to tax payable is 6.1's cash less the reverse charge (10),
		not the liability less the credit (20)."""
		m = self.map()
		self.october(cash=(0, 10, 10, 0))
		self.standard_books(m, cash=10)
		payable = self.lines()[roles.PAYABLE]
		self.assertEqual((payable["expected"], payable["state"]), (heads(0, 10, 10), "ties"))
		self.assertEqual(self.codes("L10"), [])

	def test_suspense_not_nil_is_l11_on_the_total(self):
		m = self.map()
		self.october()
		self.standard_books(m)
		self.journal("2026-10-31", [(m[(account_roles.SUSPENSE, "All")], 12, 0), (self.ic("Input", "igst"), 0, 12)])
		suspense = self.lines()[roles.SUSPENSE]
		self.assertEqual((suspense["by_head"], suspense["books"], suspense["books_total"], suspense["state"]),
						 (False, None, 12, "differs"))  # fmt: skip
		[item] = self.codes("L11")
		self.assertIn("in all", item["message"])

	def test_not_known_without_a_mapping_an_opening_or_a_readable_return(self):
		self.map()
		self.file_3b(OCT, filing_date="2026-11-20")
		data = paid()
		data.pop("tx_pmt")
		self.store(data, OCT)
		found = self.lines()
		self.assertEqual(found[roles.CREDIT]["state"], "not_known")
		self.assertIn("opening", found[roles.CREDIT]["why"])
		self.assertEqual(found[roles.PAYABLE]["state"], "not_known")
		self.assertIn("6.1", found[roles.PAYABLE]["why"])
		self.assertEqual(roles.issues(COMPANY_GSTIN), [])
		map_roles(*ecl_rows())
		found = self.lines()
		self.assertEqual(found[roles.UNCLAIMED]["state"], "not_known")
		self.assertIn("No unclaimed itc account is mapped", found[roles.UNCLAIMED]["why"])
		frappe.db.delete(account_roles.DOCTYPE)
		self.assertEqual(roles.build(COMPANY_GSTIN)["rows"], [])  # nothing mapped: no statement
		self.assertEqual(roles.issues(COMPANY_GSTIN), [])

	def test_a_period_not_filed(self):
		self.map()
		[row] = roles.build(COMPANY_GSTIN, "092026")["rows"]
		self.assertTrue(all(line["state"] == "not_known" and "not filed" in line["why"] for line in row["lines"]))

	def test_a_return_filed_late_is_not_judged(self):
		m = self.map()
		ledger.set_opening(COMPANY_GSTIN, heads(0, 0, 0))
		self.file_3b(OCT, filing_date="2026-12-05")  # after November's end
		self.store(paid((0, 50, 50, 0), {"c_pdc": 30, "s_pds": 30}), OCT)
		self.standard_books(m)
		found = self.lines()
		self.assertEqual({found[k]["state"] for k in (roles.CREDIT, roles.UNCLAIMED, roles.PAYABLE)}, {"na"})


class TestRoleDrill(RoleStatementCase):
	def adds_up(self, entry, line, side):
		from accounts_intelligence.tests.test_gst_breakup import open_drill

		result = open_drill(entry)
		total = line[side] if line["by_head"] else {"taxable": line[f"{side}_total"]}
		self.assertEqual({k: result["total"][k] for k in total if k in result["total"]},
						 {k: v for k, v in total.items() if k in result["total"]})  # fmt: skip
		for key, value in result["total"].items():
			made = round(result["rows_total"][key] + sum(r["heads"][key] for r in result["reconcile"]), 2)
			self.assertEqual(made, value, key)
		return result

	def test_the_cash_drawer_names_a_negative_liability_set_off(self):
		"""6.1 paid 10 / 10 in cash on a liability of 50 / 50 with 30 / 30 of credit: the other 10 / 10 is a negative
		liability of earlier periods set off; the drawer names it as a bridge, never "not explained"."""
		m = self.map()
		self.october(cash=(0, 10, 10, 0))
		self.standard_books(m, cash=10)
		[row] = roles.build(COMPANY_GSTIN)["rows"]
		payable = next(line for line in row["lines"] if line["key"] == roles.PAYABLE)
		result = self.adds_up(payable["drill"]["expected"], payable, "expected")
		labels = [line["label"] for line in result["reconcile"]]
		self.assertTrue(any("negative liability" in label.lower() for label in labels), labels)
		set_off = next(line for line in result["reconcile"] if "negative liability" in line["label"].lower())
		self.assertEqual((set_off["kind"], set_off["heads"]["cgst"], set_off["heads"]["sgst"]), ("bridge", -10, -10))
		self.assertNotIn(breakup.UNTRACED, labels)

	def test_every_figure_drills_and_adds_up(self):
		m = self.map()
		self.october()
		self.standard_books(m)
		self.make_pi(posting_date="2026-10-10", set_posting_time=1, bill_date="2026-10-10")
		self.journal("2026-10-31", [(m[(account_roles.SUSPENSE, "All")], 12, 0), (self.ic("Input", "igst"), 0, 12)])
		statement = roles.build(COMPANY_GSTIN)
		[row] = statement["rows"]
		found = {line["key"]: line for line in row["lines"]}
		self.assertEqual(found[roles.CREDIT]["drill"]["expected"], breakup.drill("ledger.closing", COMPANY_GSTIN, OCT))
		for key, sides in ((roles.CREDIT, ("books", "expected")), (roles.UNCLAIMED, ("books", "expected")),
						   (roles.PAYABLE, ("books", "expected")), (roles.SUSPENSE, ("books",)),
						   (roles.NEGATIVE, ("books",))):  # fmt: skip
			self.assertEqual(set(found[key]["drill"]), set(sides), key)
			for side in sides:
				self.adds_up(found[key]["drill"][side], found[key], side)
		payable = self.adds_up(found[roles.PAYABLE]["drill"]["books"], found[roles.PAYABLE], "books")
		self.assertEqual(len(payable["rows"]), 1)  # the set-off; the bank payment is not a set-off
		unclaimed = self.adds_up(found[roles.UNCLAIMED]["drill"]["expected"], found[roles.UNCLAIMED], "expected")
		self.assertEqual([r["doctype"] for r in unclaimed["rows"]], ["Purchase Invoice"])

	def test_endpoint(self):
		from accounts_intelligence.tests.test_gst_api import _user

		self.map()
		self.october()
		clerk = _user("ai-gst-clerk@example.com", ["Accounts User"])
		nobody = _user("ai-gst-nobody@example.com", ["Blogger"])
		try:
			frappe.set_user(clerk)
			result = roles.statement(COMPANY_GSTIN, refresh=1)
			self.assertEqual([r["period"] for r in result["rows"]], [OCT])
			self.assertRaises(frappe.ValidationError, roles.statement, "24AABCR6898M1ZN")
			frappe.set_user(nobody)
			self.assertRaises(frappe.PermissionError, roles.statement, COMPANY_GSTIN)
		finally:
			frappe.set_user("Administrator")
