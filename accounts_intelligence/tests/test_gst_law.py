"""Tests for the law checks (gst/law.py, comparison U5), each a normal issue with its title in codes.py:
L7 Rule 86B (when the month's taxable supplies other than exempt and zero-rated exceed ₹50 lakh, at least 1% of the
output tax is paid in cash: amber "check exemption" unless the exemption is recorded as not applicable, then red; an
open return is a reminder), B1 the section 17(5) watch (bills whose HSN / SAC points to blocked credit, and where the HSN /
SAC cannot say, a bill line with none or a GSTR-2B / IMS document not booked yet whose supplier points to it; never
reversed here), B2 supplier credit notes still undecided in IMS (the ITC they reduce); and L3, interest due more than paid,
surfacing in Needs you."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import api, codes, home, issues, law, periods, tieout
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period

INWARD = "GST Inward Supply"
# section 17(5)(ab): a motor vehicle's insurance, servicing, repair and maintenance are blocked only with the vehicle's own
VEHICLE_ONLY = ("blocked only if the vehicle's own credit is blocked (not for goods carriers, passenger transport or "
				"driving schools)")  # fmt: skip
HEADS = ("igst", "cgst", "sgst", "cess")
FILED = "102026"


def retsum(taxable, cgst, sgst, cash_cgst, cash_sgst, rcm=0.0):
	"""A filed GSTR-3B: 3.1(a) taxable and tax, RCM liability in 3.1(d), and what 6.1 paid in cash."""
	return {
		"sup_details": {"osup_det": {"txval": taxable, "iamt": 0, "camt": cgst, "samt": sgst, "csamt": 0},
						"isup_rev": {"txval": rcm * 10, "iamt": 0, "camt": rcm / 2, "samt": rcm / 2, "csamt": 0}},
		"tx_pmt": {
			"tx_py": [{"trans_typ": 30002, "igst": {"tx": 0}, "cgst": {"tx": cgst}, "sgst": {"tx": sgst}, "cess": {"tx": 0}},
					  {"trans_typ": 30003, "igst": {"tx": 0}, "cgst": {"tx": rcm / 2}, "sgst": {"tx": rcm / 2}, "cess": {"tx": 0}}],
			"pdcash": [{"trans_typ": 30002, "ipd": 0, "cpd": cash_cgst, "spd": cash_sgst, "cspd": 0},
					   {"trans_typ": 30003, "ipd": 0, "cpd": rcm / 2, "spd": rcm / 2, "cspd": 0}],
			"pditc": {"i_pdi": 0, "c_pdc": cgst - cash_cgst, "s_pds": sgst - cash_sgst},
		},
	}  # fmt: skip


def own_gstin(name) -> str:
	"""A supplier's own GSTIN, the same for the same name (each supplier of a test is a registration of its own)."""
	import zlib

	n = zlib.crc32(name.encode()) % 10**6
	return f"07AAAC{chr(65 + n % 26)}{n % 10000:04d}A1Z{n % 10}"


class LawCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_rule_86b": "Not known"})
		for doctype in ("Purchase Invoice", "Sales Invoice"):
			frappe.db.sql(f"update `tab{doctype}` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.delete("Accounts Intelligence GST Return")
		frappe.db.delete(law.GSTIN_DOCTYPE, {"parent": gst.SETTINGS})
		self.period = this_period()

	def found(self, code, period=None):
		return [i for i in law.issues(COMPANY_GSTIN) if i["code"] == code and (period is None or i["period"] == period)]

	def file_3b(self, period, data):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
						"return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA1",
						"filing_date": periods.to_date(periods.shift(period, 1)).replace(day=18),
						"filing_preference": "Monthly"}).insert(ignore_permissions=True)  # fmt: skip
		with patch.object(tieout, "check", return_value=None):
			tieout.store_filed(COMPANY_GSTIN, period, data)


class TestTitles(LawCase):
	def test_every_code_has_a_title_and_is_an_issue_source(self):
		for code in ("L7", "B1", "B2", "B3", "I3"):
			self.assertIn(code, codes.TITLES)
			self.assertRegex(code, api.RULE)  # explainable
		self.assertIn(issues._law, issues.SOURCES)


class TestRule86B(LawCase):
	def test_a_filed_month_over_50_lakh_with_too_little_cash(self):
		# ₹60 lakh taxable, ₹10.8 lakh output tax: 1% = ₹10,800 in cash; ₹5,000 paid
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 2500, 2500, rcm=1000))
		found = self.found("L7", FILED)
		self.assertEqual(len(found), 1)
		item = found[0]
		self.assertEqual((item["severity"], item["area"], item["section"]), ("amber", "liability", "earlier"))
		self.assertEqual((item["required"], item["cash_paid"]), (10800, 5000))  # RCM paid in cash is not counted
		self.assertIn("exemption", item["message"])

	def file_year_short(self):
		"""April to September filed, nothing paid in cash: Rule 86B(d) (1% cumulatively) is known and not met."""
		for month in ("042026", "052026", "062026", "072026", "082026", "092026"):
			self.file_3b(month, retsum(100000, 9000, 9000, 0, 0))

	def test_red_only_when_the_exemption_is_recorded_as_not_applicable(self):
		self.file_year_short()
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 2500, 2500))
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Not exempt")
		self.assertEqual([i["severity"] for i in self.found("L7", FILED)], ["red"])
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Exempt")
		self.assertEqual(self.found("L7", FILED), [])

	def test_not_exempt_stays_amber_while_the_cumulative_test_cannot_be_checked(self):
		# April to September not filed here: Rule 86B(d), cash over 1% of the output tax cumulatively in the year, is
		# not known, so a short October is a check, not a red, even with "Not exempt"
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 2500, 2500))
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Not exempt")
		found = self.found("L7", FILED)
		self.assertEqual([i["severity"] for i in found], ["amber"])
		self.assertIn("cumulatively", found[0]["message"])
		self.assertIn("Apr 2026", found[0]["message"])  # names the months it cannot read

	def test_the_exemption_is_per_gstin_with_the_company_value_as_default(self):
		# a refund over ₹1 lakh last year (Rule 86B(b)) is a registration's own: a GSTIN's row overrides the company
		self.file_year_short()
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 2500, 2500))
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Not exempt")
		self.gstin_exemption(COMPANY_GSTIN, "Exempt")
		self.assertEqual(law.exemption(COMPANY_GSTIN), law.EXEMPT)
		self.assertEqual(law.exemption("29AAQCA8719H1Z2"), law.NOT_EXEMPT)  # no row: the company's
		self.assertEqual(self.found("L7", FILED), [])
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Exempt")
		self.gstin_exemption(COMPANY_GSTIN, "Not exempt")
		self.assertEqual([i["severity"] for i in self.found("L7", FILED)], ["red"])

	def gstin_exemption(self, gstin, value):
		frappe.db.delete(law.GSTIN_DOCTYPE, {"parent": gst.SETTINGS})
		frappe.get_doc({"doctype": law.GSTIN_DOCTYPE, "parent": gst.SETTINGS, "parenttype": gst.SETTINGS,
						"parentfield": law.GSTIN_FIELD, "idx": 1, "gstin": gstin, "exemption": value}).db_insert()  # fmt: skip

	def test_the_exemption_is_the_stored_setting_on_a_site_not_migrated_yet(self):
		# test3 ran this suite before its migrate added the field: the setting is read where it is stored, not via meta
		unmigrated = SimpleNamespace(has_field=lambda fieldname: fieldname != "gst_rule_86b")
		for stored, read in (("Not exempt", law.NOT_EXEMPT), ("Exempt", law.EXEMPT), ("", law.NOT_KNOWN),
							 ("Bananas", law.NOT_KNOWN)):  # fmt: skip
			frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", stored)
			with patch("frappe.get_meta", return_value=unmigrated):
				self.assertEqual(law.exemption(), read, stored)

	def test_enough_cash_or_a_small_month_is_fine(self):
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 5400, 5400))
		self.assertEqual(self.found("L7", FILED), [])
		self.file_3b("092026", retsum(4000000, 360000, 360000, 0, 0))
		self.assertEqual(self.found("L7", "092026"), [])

	def test_cash_paid_cumulatively_over_1_percent_this_year_is_exempt(self):
		# Rule 86B(d): September paid ₹20,000 in cash against ₹7.2 lakh; October's ₹5,000 brings the year to 1.4%
		self.file_3b("092026", retsum(4000000, 360000, 360000, 10000, 10000))
		self.file_3b(FILED, retsum(6000000, 540000, 540000, 2500, 2500))
		self.assertEqual(len(self.found("L7", FILED)), 1)  # April to August are not known: (d) cannot be applied
		for month in ("042026", "052026", "062026", "072026", "082026"):
			self.file_3b(month, retsum(100000, 9000, 9000, 9000, 9000))
		self.assertEqual(self.found("L7", FILED), [])

	def test_an_open_return_is_a_reminder_from_the_books(self):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		create_sales_invoice(rate=6000000, is_in_state=1)
		with patch.object(law, "_open_periods", return_value=[self.period]):
			found = self.found("L7", self.period)
		self.assertEqual(len(found), 1)
		self.assertEqual((found[0]["severity"], found[0]["section"]), ("amber", "current"))
		self.assertEqual(found[0]["required"], 10800)
		frappe.db.set_single_value(gst.SETTINGS, "gst_rule_86b", "Not exempt")
		with patch.object(law, "_open_periods", return_value=[self.period]):
			self.assertEqual([i["severity"] for i in self.found("L7", self.period)], ["amber"])  # not filed yet: never red


class TestBlockedCredit(LawCase):
	def bill(self, hsn, rate=1000, item_code="_Test Service Item", **line):
		bill = self.make_pi(item_code="_Test Trading Goods 1", rate=rate)
		frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name}, {"gst_hsn_code": hsn, "item_code": item_code, **line})
		return bill

	def test_bills_whose_hsn_points_to_blocked_credit(self):
		car = self.bill("87032291", rate=500000, item_code="_Test Non Stock Item")
		food = self.bill("996331")
		hotel = self.bill("996311")  # a stay: not food
		building = self.bill("995411", rate=90000, is_fixed_asset=1)
		repair = self.bill("995411", rate=90000)  # not capitalised
		marked = self.bill("87032291", rate=500000, item_code="_Test Non Stock Item", is_ineligible_for_itc=1)
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual(set(found), {car.name, food.name, building.name})
		self.assertNotIn(hotel.name, found)
		self.assertNotIn(repair.name, found)
		self.assertNotIn(marked.name, found)
		item = found[car.name]
		self.assertEqual((item["severity"], item["area"], item["reference_doctype"]), ("amber", "itc", "Purchase Invoice"))
		self.assertEqual(flt(sum(item["amounts"][h] for h in HEADS)), 90000)
		self.assertIn("17(5)", item["message"])
		self.assertIn("motor vehicle", item["message"])
		# the other exceptions of 17(5)(a) are named for the accountant to check
		for exception in ("further supply", "transport of passengers", "driving"):
			self.assertIn(exception, item["message"])

	def test_a_vehicle_bought_as_stock_for_resale_is_not_flagged(self):
		# section 17(5)(a): a motor vehicle for further supply (a dealer's stock item) is not blocked
		dealer = self.bill("87032291", rate=500000, item_code="_Test Trading Goods 1")
		bike = self.bill("87112019", rate=90000, item_code="_Test Trading Goods 1")
		found = {i["reference_name"] for i in self.found("B1")}
		self.assertNotIn(dealer.name, found)
		self.assertNotIn(bike.name, found)

	def test_insurance_sacs_as_india_compliance_lists_them(self):
		# India Compliance's GST HSN Code list: 997131 pension, 997132 life, 997133 accident and health, 997134 motor
		# vehicle insurance (17(5)(ab)), 997139 other non-life
		bills = {hsn: self.bill(hsn) for hsn in ("997131", "997132", "997133", "997134", "997139")}
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({hsn for hsn, b in bills.items() if b.name in found}, {"997132", "997133", "997134"})
		self.assertIn("17(5)(ab)", found[bills["997134"].name]["message"])
		self.assertEqual(found[bills["997134"].name]["severity"], "amber")
		# 17(5)(ab): a vehicle's insurance is blocked only with the vehicle's own credit
		self.assertIn(VEHICLE_ONLY, found[bills["997134"].name]["message"])
		self.assertIn("life insurance", found[bills["997132"].name]["message"])

	def test_food_by_its_six_digit_sac_and_a_four_digit_9963_is_a_check(self):
		bills = {hsn: self.bill(hsn) for hsn in ("996331", "996337", "996311", "996322", "9963", "999652", "999723")}
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({hsn for hsn, b in bills.items() if b.name in found}, {"996331", "996337", "9963", "999723"})
		check = found[bills["9963"].name]
		self.assertIn("check", check["message"].lower())
		self.assertIn("six-digit", check["action"])  # give the line its six-digit SAC
		self.assertNotIn("check whether", found[bills["996331"].name]["message"])

	def test_motor_vehicle_servicing_and_repair_by_its_sac(self):
		# India Compliance's GST HSN Code list has one SAC for it: 998714, maintenance and repair services of transport
		# machinery and equipment (section 17(5)(ab): in so far as it relates to a vehicle whose credit is blocked)
		bills = {hsn: self.bill(hsn, item_code="_Test Non Stock Item") for hsn in ("998714", "998719", "998729")}
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({hsn for hsn, b in bills.items() if b.name in found}, {"998714"})
		item = found[bills["998714"].name]
		self.assertEqual(item["severity"], "amber")
		self.assertIn("17(5)(ab)", item["message"])
		self.assertIn("servicing", item["message"])
		self.assertIn(VEHICLE_ONLY, item["message"])


class TestBlockedCreditRestOfSection17_5(LawCase):
	"""The rest of section 17(5) (audit 2026-12-13, item 3), every SAC as India Compliance's GST HSN Code list has it
	(the same list on 16.10 and version-16): rent-a-cab (996601), beauty treatment (999721 / 999722 / 999729), cosmetic
	and plastic surgery (999722), health services (9993xx), (b)(i); club membership and travel benefits on vacation by the
	line's words, (b)(ii) / (b)(iii); goods given away as gifts or free samples by the line's words, (h); tax paid under
	section 74 (and 129 / 130 before 1-11-2024) taken as ITC in the books, (i)."""

	bill = TestBlockedCredit.bill

	def test_rent_a_cab_beauty_cosmetic_surgery_and_health_services_by_their_sac(self):
		flagged = ("996601", "999721", "999722", "999729", "999311", "999312", "999316", "999319")
		not_blocked = ("996602", "997311", "997212", "999799")  # a vessel, transport equipment, an office, other
		bills = {hsn: self.bill(hsn, item_code="_Test Non Stock Item") for hsn in (*flagged, *not_blocked)}
		exempt = self.bill("999312", item_code="_Test Non Stock Item")  # an exempt health service: no credit on it
		frappe.db.set_value("Purchase Invoice Item", {"parent": exempt.name}, {"cgst_amount": 0, "sgst_amount": 0})
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({hsn for hsn, b in bills.items() if b.name in found}, set(flagged))
		self.assertNotIn(exempt.name, found)
		cab = found[bills["996601"].name]
		self.assertEqual((cab["severity"], cab["area"]), ("amber", "itc"))
		self.assertIn("17(5)(b)(i)", cab["message"])
		self.assertIn("rent-a-cab", cab["message"])
		self.assertIn("13", cab["message"])  # blocked for a vehicle for persons up to 13 seats only: a truck is not
		for hsn, words in (("999721", "beauty"), ("999722", "cosmetic"), ("999311", "health"), ("999319", "health")):
			self.assertIn(words, found[bills[hsn].name]["message"], hsn)
			self.assertIn("17(5)(b)(i)", found[bills[hsn].name]["message"], hsn)
		# the proviso to 17(5)(b): credit stays where a law obliges the employer to provide it
		self.assertIn("obliged", found[bills["999312"].name]["message"])

	def test_every_sac_is_in_india_compliances_list(self):
		listed = set(frappe.get_all("GST HSN Code", pluck="hsn_code"))
		if not listed:  # a site whose HSN master is not loaded: read India Compliance's own list
			import json
			import os

			import india_compliance

			path = os.path.join(os.path.dirname(india_compliance.__file__), "gst_india", "data", "hsn_codes.json")
			with open(path) as f:
				listed = {r["hsn_code"] for r in json.load(f)}
		for prefix, what, _clause, _asset in law.BLOCKED:  # a code of the list, or the head of some (99633 → 996331 ...)
			self.assertTrue(prefix in listed or any(code.startswith(prefix) for code in listed), f"{prefix} {what}")

	def test_travel_benefits_club_membership_and_gifts_by_the_lines_words(self):
		ltc = self.bill("996425", item_code="_Test Non Stock Item", item_name="LTC air tickets, Goa (staff)")
		holiday = self.bill("998552", item_code="_Test Non Stock Item", item_name="Holiday package for employees")
		club = self.bill("999599", item_code="_Test Non Stock Item", item_name="Club membership fee 2026")
		gifts = self.bill("", item_code="_Test Non Stock Item", item_name="Diwali gifts for dealers")
		samples = self.bill("33049990", item_code="_Test Non Stock Item", item_name="Free samples for the fair")
		business = self.bill("996425", item_code="_Test Non Stock Item", item_name="Air ticket DEL-BOM, sales meeting")
		trade = self.bill("999599", item_code="_Test Non Stock Item", item_name="Chamber of commerce membership")
		resale = self.bill("33049990", item_name="Gift box")  # a stock item: bought for resale
		found = {i["reference_name"]: i for i in self.found("B1")}
		for bill, clause, word in ((ltc, "17(5)(b)(iii)", "ltc"), (holiday, "17(5)(b)(iii)", "holiday package"),
								   (club, "17(5)(b)(ii)", "club membership"), (gifts, "17(5)(h)", "gifts"),
								   (samples, "17(5)(h)", "free samples")):  # fmt: skip
			self.assertIn(bill.name, found, word)
			self.assertIn(clause, found[bill.name]["message"], word)
			self.assertIn(f'"{word}"', found[bill.name]["message"].lower(), word)
		for bill in (business, trade, resale):
			self.assertNotIn(bill.name, found)

	def test_gift_account_on_the_line(self):
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		parent = frappe.db.get_value("Account", {"company": COMPANY, "is_group": 1, "root_type": "Expense"}, "name")
		account = f"AI Test Gifts and Samples - {abbr}"
		if not frappe.db.exists("Account", account):
			frappe.get_doc({"doctype": "Account", "account_name": "AI Test Gifts and Samples", "company": COMPANY,
							"parent_account": parent, "root_type": "Expense", "account_type": "Expense Account"}).insert(
				ignore_permissions=True
			)  # fmt: skip
		bill = self.bill("48191010", item_code="_Test Non Stock Item", item_name="Boxes", expense_account=account)
		item = next(i for i in self.found("B1") if i["reference_name"] == bill.name)
		self.assertIn("17(5)(h)", item["message"])

	def journal(self, debit_account, amount=100):
		from india_compliance.gst_india.utils import get_gst_accounts_by_type

		expense = frappe.get_cached_value("Company", COMPANY, "default_gst_expense_account")
		account = get_gst_accounts_by_type(COMPANY, "Input").cgst_account if debit_account == "input" else expense
		other = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Cash", "is_group": 0}, "name")
		cost_center = frappe.get_cached_value("Company", COMPANY, "cost_center")
		doc = frappe.get_doc({"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
							  "posting_date": frappe.utils.getdate(), "accounts": [
								  {"account": account, "debit_in_account_currency": amount, "cost_center": cost_center},
								  {"account": other, "credit_in_account_currency": amount, "cost_center": cost_center}]})  # fmt: skip
		doc.insert(ignore_permissions=True)
		doc.submit()
		return doc

	def test_tax_paid_under_section_74_taken_as_itc_in_the_books(self):
		from accounts_intelligence.gst import cases

		frappe.db.delete(cases.DOCTYPE)
		frappe.db.delete(cases.PAYMENT)

		def case(ref, section, entry, paid_on=None):
			return frappe.get_doc({
				"doctype": cases.DOCTYPE, "kind": "Order", "form": "DRC-07", "reference_no": ref, "gstin": COMPANY_GSTIN,
				"section": section, "status": "Order received", "demand_tax": 100, "tax_treatment": "Expense",
				"payments": [{"head": "Tax", "amount": 100, "paid_on": paid_on or frappe.utils.getdate(),
							  "paid_from": "Cash ledger", "reference": "DRC03", "journal_entry": entry.name}],
			}).insert(ignore_permissions=True)  # fmt: skip

		taken = case("O-74", "74", self.journal("input"))
		expensed = case("O-74E", "74", self.journal("expense"))
		under_73 = case("O-73", "73", self.journal("input"))
		late_129 = case("O-129", "129", self.journal("input"), paid_on="2024-11-05")
		early_130 = case("O-130", "130", self.journal("input"), paid_on="2024-10-05")
		found = {i["reference_name"]: i for i in self.found("B1") if i["reference_doctype"] == cases.DOCTYPE}
		self.assertEqual(set(found), {taken.name, early_130.name})
		for name in (expensed.name, under_73.name, late_129.name):
			self.assertNotIn(name, found)
		item = found[taken.name]
		self.assertEqual((item["severity"], item["area"]), ("amber", "itc"))
		self.assertIn("17(5)(i)", item["message"])
		self.assertIn("section 74", item["message"])
		self.assertEqual(flt(sum(item["amounts"].values())), 100)


class TestInternalNonGstTransfers(LawCase):
	"""B3 (audit P3-4): a document on an internal non-GST transfer account (the account roles' "Internal non-GST
	transfer", else an account named "Internal Non GST ...") must stay within one GSTIN; one across two GSTINs carries no
	GST on a supply between distinct persons (section 25(4), Schedule I para 2)."""

	OTHER_OWN = "29AAQCA8719H1Z2"  # another registration of the company (Karnataka)
	OUTSIDER = "24AANFA2641L1ZF"

	def account(self, name, root_type):
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		parent = frappe.db.get_value("Account", {"company": COMPANY, "is_group": 1, "root_type": root_type}, "name")
		if not frappe.db.exists("Account", f"{name} - {abbr}"):
			frappe.get_doc({"doctype": "Account", "account_name": name, "company": COMPANY, "parent_account": parent,
							"root_type": root_type}).insert(ignore_permissions=True)  # fmt: skip
		return f"{name} - {abbr}"

	def sale(self, account, party_gstin, taxed=False):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		doc = create_sales_invoice(do_not_save=1, is_in_state=1 if taxed else 0, rate=5000)
		doc.items[0].income_account = account
		doc.insert()
		doc.submit()
		frappe.db.set_value("Sales Invoice", doc.name, "billing_address_gstin", party_gstin)
		return doc

	def purchase(self, account, party_gstin):
		from india_compliance.gst_india.utils.tests import create_purchase_invoice

		doc = create_purchase_invoice(do_not_save=1, item_code="_Test Non Stock Item", rate=3000)
		doc.items[0].expense_account = account
		doc.insert()
		doc.submit()
		frappe.db.set_value("Purchase Invoice", doc.name, "supplier_gstin", party_gstin)
		return doc

	def test_a_non_gst_transfer_across_two_gstins_is_a_supply(self):
		sales = self.account("Internal Non GST Sales", "Income")
		purchases = self.account("Internal Non GST Purchase", "Expense")
		across = self.sale(sales, self.OTHER_OWN)
		within = self.sale(sales, COMPANY_GSTIN)
		outsider = self.sale(sales, self.OUTSIDER)
		taxed = self.sale(sales, self.OTHER_OWN, taxed=True)  # carries GST: a branch transfer done right
		received = self.purchase(purchases, self.OTHER_OWN)
		found = {i["reference_name"]: i for i in self.found("B3")}
		self.assertEqual(set(found), {across.name, outsider.name, received.name})
		for doc in (within, taxed):
			self.assertNotIn(doc.name, found)
		item = found[across.name]
		self.assertEqual((item["severity"], item["area"], item["reference_doctype"]), ("amber", "sales", "Sales Invoice"))
		self.assertEqual(item["period"], this_period())
		self.assertIn(self.OTHER_OWN, item["message"])
		self.assertIn("25(4)", item["message"])
		self.assertIn("Schedule I", item["message"])
		self.assertIn("₹5,000.00", item["message"])
		self.assertEqual(item["value"], 5000)
		self.assertIn("not one of the company's", found[outsider.name]["message"])
		self.assertEqual((found[received.name]["area"], found[received.name]["reference_doctype"]), ("itc", "Purchase Invoice"))

	def test_the_account_roles_name_the_accounts(self):
		from accounts_intelligence.gst import account_roles

		mapped = self.account("AI Stock Transfer Out", "Income")
		self.account("Internal Non GST Sales", "Income")
		frappe.db.delete(account_roles.DOCTYPE, {"parent": gst.SETTINGS})
		frappe.get_doc({"doctype": account_roles.DOCTYPE, "parent": gst.SETTINGS, "parenttype": gst.SETTINGS,
						"parentfield": account_roles.FIELD, "gstin": COMPANY_GSTIN, "role": account_roles.INTERNAL,
						"tax_head": "All", "account": mapped, "idx": 1}).db_insert()  # fmt: skip
		by_role = self.sale(mapped, self.OTHER_OWN)
		by_name = self.sale(self.account("Internal Non GST Sales", "Income"), self.OTHER_OWN)
		found = {i["reference_name"] for i in self.found("B3")}
		self.assertIn(by_role.name, found)
		self.assertNotIn(by_name.name, found)  # once roles are mapped, they say which accounts are internal


class TestBlockedCreditBySupplier(LawCase):
	"""B1 where the HSN / SAC cannot say: a bill line with none, or a GSTR-2B / IMS document not booked yet, whose
	supplier points to blocked credit by its name or by the HSN / SAC of its other bills."""

	def bill(self, supplier_name, hsn=None, item_code="_Test Non Stock Item", gstin=None, cgst=None, sgst=None,
			 posting_date=None, **line):  # fmt: skip
		kwargs = {"item_code": "_Test Trading Goods 1", "rate": 1000}
		if posting_date:
			kwargs.update(posting_date=posting_date, set_posting_time=1)
		bill = self.make_pi(**kwargs)
		frappe.db.set_value("Purchase Invoice", bill.name, {"supplier": supplier_name, "supplier_name": supplier_name,
															"supplier_gstin": gstin or own_gstin(supplier_name)})  # fmt: skip
		values = {"gst_hsn_code": hsn, "item_code": item_code, **line}
		if cgst is not None:
			values.update(cgst_amount=cgst, sgst_amount=sgst if sgst is not None else cgst)
		frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name}, values)
		return bill

	def portal(self, supplier_name, gstin, bill_no, period="102026", **kwargs):
		"""A GSTR-2B document of the supplier no bill is linked to (not booked yet)."""
		args = {"supplier_name": supplier_name, "supplier_gstin": gstin, "bill_no": bill_no, "bill_date": "2026-10-15",
				"link_doctype": None, "link_name": None, "is_downloaded_from_2b": 1, "return_period_2b": period,
				"sup_return_period": period, "items": [{"taxable_value": 1000, "rate": 18, "cgst": 90, "sgst": 90}],
				"document_value": 1180}  # fmt: skip
		args.update(kwargs)
		return self.make_inward(frappe._dict(doctype="Purchase Invoice", name=None, posting_date="2026-10-15"), **args)

	def test_toyota_and_galaxy_automobiles_bills_without_hsn_are_flagged(self):
		"""The owner's Delhi bills of October 2026 from Toyota / Galaxy Automobiles, ITC 8,772.79, booked without HSN."""
		galaxy = self.bill("Galaxy Automobiles", cgst=2193.20, sgst=2193.19, posting_date="2026-10-12")
		toyota = self.bill("Toyota Kirloskar Motor Pvt Ltd", cgst=2193.20, sgst=2193.20, posting_date="2026-10-20")
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertIn(galaxy.name, found)
		self.assertIn(toyota.name, found)
		self.assertEqual(flt(sum(found[b.name]["amounts"][h] for b in (galaxy, toyota) for h in HEADS), 2), 8772.79)
		for bill, word in ((galaxy, "automobiles"), (toyota, "toyota kirloskar")):
			item = found[bill.name]
			self.assertEqual((item["severity"], item["period"]), ("amber", "102026"))
			self.assertIn("no HSN / SAC", item["message"])
			self.assertIn(f'"{word}"', item["message"].lower())
			self.assertIn("17(5)", item["message"])
			self.assertIn("motor vehicle", item["message"])

	def test_supplier_name_words_whole_words_any_case(self):
		named = {name: self.bill(name) for name in (
			"SAGAR RATNA RESTAURANT", "Shree Caterers", "Haldiram Dhaba", "Cafe Coffee Day", "Gold's Gym",
			"Delhi Gymkhana Club", "Kia India", "MG Motor India", "Jubilant Motorworks", "Prerna Car Service",
			"Max Life Insurance Co", "Niva Bupa Health Insurance", "Acko Motor Insurance",
			"Carbon Supplies", "Scarface Industries", "Oxford Book Depot", "Insurancekart Traders",
		)}  # fmt: skip
		found = {i["reference_name"] for i in self.found("B1")}
		flagged = {name for name, bill in named.items() if bill.name in found}
		self.assertEqual(flagged, {"SAGAR RATNA RESTAURANT", "Shree Caterers", "Haldiram Dhaba", "Cafe Coffee Day",
								   "Gold's Gym", "Delhi Gymkhana Club", "Kia India", "MG Motor India",
								   "Jubilant Motorworks", "Prerna Car Service", "Max Life Insurance Co",
								   "Niva Bupa Health Insurance", "Acko Motor Insurance"})  # fmt: skip

	def test_brand_conglomerate_and_trade_names_are_not_flagged(self):
		"""A brand or a group's name is many businesses (Tech Mahindra is IT, Shree Maruti Courier a courier, Mahindra
		Logistics a transporter), "Motors" / "Foods" are trades, and a general insurer's fire, marine or goods-in-transit
		cover is not blocked: none of them, booked without HSN / SAC or in GSTR-2B not booked yet, is a 17(5) hint."""
		names = ("Shree Maruti Courier Services", "Tech Mahindra Ltd", "Mahindra Logistics Ltd", "Club Mahindra Holidays",
				 "Shiva Motors", "Tata Motors Ltd", "Honda India Power Products", "Suzuki Motorcycle India",
				 "Hyundai Construction Equipment", "Toyota Tsusho India", "Royal Dry Foods", "Bikanervala Sweets",
				 "HDFC Ergo General Insurance Co", "Oriental Fire and Marine Insurance", "Goods in Transit Insurance Co")  # fmt: skip
		bills = {name: self.bill(name) for name in names}
		documents = {name: self.portal(name, f"07AAACX{i:04d}A1Z{i % 10}", f"DOC-{i}") for i, name in enumerate(names)}
		found = {i["reference_name"] for i in self.found("B1")}
		self.assertEqual({n for n, b in bills.items() if b.name in found}, set())
		self.assertEqual({n for n, d in documents.items() if d.name in found}, set())

	def test_rent_a_cab_beauty_and_health_suppliers_by_their_name(self):
		named = {name: self.bill(name) for name in ("Savaari Car Rentals", "Meru Cabs", "Lakme Salon", "Orchid Spa",
													 "Apollo Hospitals", "Max Clinic")}  # fmt: skip
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({n for n, b in named.items() if b.name in found}, set(named))
		# the most specific phrase of the name wins: "car rentals" is rent-a-cab, not a car bought
		self.assertIn("rent-a-cab", found[named["Savaari Car Rentals"].name]["message"])
		self.assertIn("rent-a-cab", found[named["Meru Cabs"].name]["message"])
		self.assertIn("beauty", found[named["Lakme Salon"].name]["message"])
		self.assertIn("health", found[named["Apollo Hospitals"].name]["message"])

	def test_what_is_not_flagged_by_the_supplier(self):
		plain = self.bill("_Test Registered Supplier")  # nothing in the name, no blocked bills
		stock = self.bill("Shiva Motors", item_code="_Test Trading Goods 1")  # a stock item: bought for resale
		with_hsn = self.bill("Galaxy Automobiles", hsn="998729")  # its own SAC says what it is
		marked = self.bill("Galaxy Automobiles", is_ineligible_for_itc=1)
		no_tax = self.bill("Galaxy Automobiles", cgst=0, sgst=0)
		found = {i["reference_name"] for i in self.found("B1")}
		for bill in (plain, stock, with_hsn, marked, no_tax):
			self.assertNotIn(bill.name, found)

	def test_a_supplier_whose_other_bills_carry_blocked_hsn(self):
		food = self.bill("Shree Ganesh Enterprises", hsn="996331")
		later = self.bill("Shree Ganesh Enterprises")
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertIn(food.name, found)
		self.assertIn(later.name, found)
		self.assertIn("no HSN / SAC", found[later.name]["message"])
		self.assertIn("996331", found[later.name]["message"])
		self.assertIn("food and beverages", found[later.name]["message"])

	def test_a_supplier_of_stock_is_not_flagged_by_its_name(self):
		"""A supplier the company buys stock from (bought for resale) is not judged by its name: 'Automobiles' there is
		the trade (spare parts), not a car."""
		gstin = "07AAACR1111A1Z1"  # a GSTR-2B document is the supplier's by its GSTIN
		self.bill("Royal Automobiles", hsn="87089900", item_code="_Test Trading Goods 1", gstin=gstin)
		freight = self.bill("Royal Automobiles", gstin=gstin)
		document = self.portal("Royal Automobiles", gstin, "RDF-9")
		elsewhere = self.portal("Royal Automobiles", "07AAACR5555A1Z5", "RDF-10")  # another GSTIN, no stock bought there
		found = {i["reference_name"] for i in self.found("B1")}
		self.assertNotIn(freight.name, found)
		self.assertNotIn(document.name, found)
		self.assertIn(elsewhere.name, found)

	def test_gstr2b_and_ims_documents_not_booked_yet(self):
		galaxy_gstin, ganesh_gstin = "07AAACG2222A1Z2", "07AAACS3333A1Z3"
		self.bill("Shree Ganesh Enterprises", hsn="996331", gstin=ganesh_gstin)
		galaxy = self.portal("Galaxy Automobiles", galaxy_gstin, "GA-1")
		ganesh = self.portal("Shree Ganesh Enterprises", ganesh_gstin, "SG-1")
		ims_only = self.portal("Toyota Kirloskar Motor Pvt Ltd", "29AAACT4444A1Z4", "TK-1", is_downloaded_from_2b=0,
							   return_period_2b=None, is_downloaded_from_ims=1, ims_action="No Action")  # fmt: skip
		plain = self.portal("_Test Registered Supplier", "24AABCR6898M1ZN", "PL-1")
		booked = self.bill("Galaxy Automobiles", hsn="998729", gstin=galaxy_gstin)
		linked = self.make_inward(booked, supplier_name="Galaxy Automobiles", supplier_gstin=galaxy_gstin,
								  return_period_2b="102026", is_downloaded_from_2b=1)  # fmt: skip
		credit_note = self.portal("Galaxy Automobiles", galaxy_gstin, "GA-CN", doc_type="Credit Note")
		rejected = self.portal("Galaxy Automobiles", galaxy_gstin, "GA-R", is_downloaded_from_ims=1, ims_action="Rejected")
		found = {i["reference_name"]: i for i in self.found("B1") if i["reference_doctype"] == INWARD}
		self.assertEqual(set(found), {galaxy.name, ganesh.name, ims_only.name})
		for name in (plain.name, linked.name, credit_note.name, rejected.name):
			self.assertNotIn(name, found)
		item = found[galaxy.name]
		self.assertEqual((item["severity"], item["area"], item["period"]), ("amber", "itc", "102026"))
		self.assertEqual(item["amounts"], {"igst": 0, "cgst": 90, "sgst": 90, "cess": 0})
		self.assertIn("GA-1", item["message"])
		self.assertIn("not booked", item["message"])
		self.assertIn('"automobiles"', item["message"].lower())
		self.assertIn("996331", found[ganesh.name]["message"])
		self.assertIn("17(5)(b)(i)", found[ganesh.name]["message"])

	def test_a_conditional_sac_never_marks_the_supplier(self):
		"""997134 (a vehicle's insurance), 998714 (its servicing) and 996601 (renting a vehicle) are blocked only for some
		vehicles: the bill carrying the SAC is a check, but the supplier's other documents are not judged by it — one car
		policy does not make an insurer's every bill blocked."""
		for i, (name, sac) in enumerate((("Bharat General Insurers", "997134"), ("Shree Transport Workshop", "998714"),
										 ("Fleet Vehicle Hire", "996601"))):  # fmt: skip
			gstin = f"07AAACK{i:04d}A1Z{i}"
			own = self.bill(name, hsn=sac, gstin=gstin)
			later = self.bill(name, gstin=gstin)  # no HSN / SAC
			document = self.portal(name, gstin, f"K-{i}")
			found = {x["reference_name"]: x for x in self.found("B1")}
			self.assertIn(own.name, found, sac)
			self.assertEqual(found[own.name]["severity"], "amber", sac)
			self.assertNotIn(later.name, found, sac)
			self.assertNotIn(document.name, found, sac)

	def test_a_name_hint_is_one_issue_per_supplier_and_period(self):
		"""Where only the supplier's name points to blocked credit, its documents of a period make one issue: every bill
		line without HSN / SAC and every GSTR-2B document not booked yet, listed with their ITC; not one issue each."""
		gstin = "07AAACG2222A1Z2"
		october = [self.bill("Galaxy Automobiles", gstin=gstin, posting_date=f"2026-10-{d:02d}") for d in (3, 9, 21)]
		portal = [self.portal("Galaxy Automobiles", gstin, f"GA-{n}") for n in (1, 2)]
		november = self.bill("Galaxy Automobiles", gstin=gstin, posting_date="2026-11-05")
		other = self.bill("Kia India", posting_date="2026-10-04")
		found = [i for i in self.found("B1") if "Galaxy Automobiles" in i["message"]]
		self.assertEqual(sorted(i["period"] for i in found), ["102026", "112026"])
		[item] = [i for i in found if i["period"] == "102026"]
		self.assertEqual(item["severity"], "amber")
		self.assertEqual({(d["doctype"], d["name"]) for d in item["documents"]},
						 {*(("Purchase Invoice", b.name) for b in october), *((INWARD, d.name) for d in portal)})  # fmt: skip
		# its ITC is the documents' together: three bills and two documents of ₹180 each
		self.assertEqual(flt(sum(item["amounts"].values()), 2), 900)
		self.assertEqual(flt(sum(sum(d["amounts"].values()) for d in item["documents"]), 2), 900)
		self.assertIn("5 documents", item["message"])
		self.assertIn('"automobiles"', item["message"].lower())
		for name in ("GA-1", "GA-2"):
			self.assertIn(name, item["message"])
		self.assertEqual((item["reference_doctype"], item["reference_name"]), ("Purchase Invoice", october[0].name))
		[nov] = [i for i in found if i["period"] == "112026"]
		self.assertEqual([d["name"] for d in nov["documents"]], [november.name])
		self.assertIn(other.name, {i["reference_name"] for i in self.found("B1")})  # another supplier: its own issue

	def test_the_word_list_is_one_documented_constant(self):
		words = [w for _what, _clause, group in law.SUPPLIER_WORDS for w in group]
		self.assertEqual(len(words), len(set(words)))
		for word in ("automobile", "automobiles", "automotive", "cars", "car dealer", "car showroom", "car service",
					 "toyota kirloskar", "maruti suzuki", "kia india", "mg motor", "restaurant", "caterer", "caterers",
					 "dhaba", "cafe", "gym", "fitness", "gymkhana", "life insurance", "health insurance",
					 "motor insurance"):  # fmt: skip
			self.assertIn(word, words)
			self.assertEqual(word, word.lower().strip())
		# not specific: a brand or a group is many businesses, a trade word is the trade, insurance alone is any cover
		for word in ("motors", "toyota", "maruti", "suzuki", "honda", "mahindra", "tata motors", "hyundai", "car", "food",
					 "foods", "sweets", "club", "insurance"):  # fmt: skip
			self.assertNotIn(word, words)


class TestCreditNotesInIMS(LawCase):
	def test_supplier_credit_notes_not_decided_are_an_itc_reduction(self):
		bill = self.make_pi()
		pending = self.make_inward(bill, doc_type="Credit Note", bill_no="CN-1", is_downloaded_from_ims=1,
								   ims_action="No Action", sup_return_period=self.period, link_doctype=None, link_name=None)  # fmt: skip
		self.make_inward(bill, doc_type="Credit Note", bill_no="CN-2", is_downloaded_from_ims=1, ims_action="Accepted",
						 sup_return_period=self.period, link_doctype=None, link_name=None)  # fmt: skip
		self.make_inward(bill, doc_type="Invoice", bill_no="INV-3", is_downloaded_from_ims=1, ims_action="No Action",
						 sup_return_period=self.period)  # fmt: skip
		found = self.found("B2")
		self.assertEqual([i["reference_name"] for i in found], [pending.name])
		self.assertEqual((found[0]["severity"], found[0]["area"]), ("amber", "itc"))
		self.assertEqual(found[0]["amounts"]["cgst"], 9)  # the ITC it takes away, as a positive exposure
		self.assertIn("CN-1", found[0]["message"])


	def log_filed(self, period):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
						"return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA1",
						"filing_date": periods.to_date(periods.shift(period, 1)).replace(day=18),
						"filing_preference": "Monthly"}).insert(ignore_permissions=True)  # fmt: skip

	def test_a_credit_note_in_a_gstr2b_whose_gstr3b_is_filed_is_deemed_accepted(self):
		# No Action when GSTR-2B was generated: deemed accepted, in that GSTR-2B; once its GSTR-3B is filed nothing is
		# left to decide, so it is not a law check
		bill = self.make_pi()
		self.log_filed("092026")
		kw = {"doc_type": "Credit Note", "is_downloaded_from_ims": 1, "ims_action": "No Action", "link_doctype": None,
			  "link_name": None}  # fmt: skip
		filed = self.make_inward(bill, bill_no="CN-F", is_downloaded_from_2b=1, return_period_2b="092026",
								 sup_return_period="092026", **kw)  # fmt: skip
		open_2b = self.make_inward(bill, bill_no="CN-O", is_downloaded_from_2b=1, return_period_2b="102026",
								   sup_return_period="102026", **kw)  # fmt: skip
		found = {i["reference_name"]: i for i in self.found("B2")}
		self.assertNotIn(filed.name, found)
		self.assertIn(open_2b.name, found)
		self.assertEqual(found[open_2b.name]["period"], "102026")

	def test_a_credit_note_still_only_in_ims_counts_in_the_open_period(self):
		# kept out of GSTR-2B (Pending, or after the cut-off): still to decide, in the first period not filed
		bill = self.make_pi()
		self.log_filed("092026")
		pending = self.make_inward(bill, doc_type="Credit Note", bill_no="CN-P", is_downloaded_from_ims=1,
								   ims_action="Pending", sup_return_period="092026", link_doctype=None, link_name=None)  # fmt: skip
		found = {i["reference_name"]: i for i in self.found("B2")}
		self.assertIn(pending.name, found)
		self.assertEqual(found[pending.name]["period"], "102026")


class TestNeedsYou(LawCase):
	def test_red_l3_is_a_red_issue_and_amber_law_checks_have_their_line(self):
		l3 = {"code": "L3", "area": "liability", "severity": "red", "gstin": COMPANY_GSTIN, "period": FILED,
			  "message": "interest short", "action": "pay", "amounts": {"cgst": 10}}  # fmt: skip
		watch = {"code": "B1", "area": "itc", "severity": "amber", "gstin": COMPANY_GSTIN, "period": FILED,
				 "message": "car", "action": "check", "amounts": {"cgst": 90}, "reference_doctype": "Purchase Invoice",
				 "reference_name": "PI-X"}  # fmt: skip
		found = [issues.normalise(l3), issues.normalise(watch)]
		with patch("accounts_intelligence.gst.cache.issues_of", return_value={COMPANY_GSTIN: found}):
			need = {n["key"]: n for n in home.home(COMPANY_GSTIN)["needs_you"]}
		self.assertIn("L3 (1)", need["issues"]["detail"])
		self.assertEqual((need["law_checks"]["count"], need["law_checks"]["tone"]), (1, "amber"))
		self.assertIn("17(5)", need["law_checks"]["detail"])
		self.assertEqual(need["law_checks"]["link"]["params"].get("codes"), "B1")

	def test_the_line_counts_open_up_to_the_period_and_links_to_exactly_those(self):
		def amber(code, period, name, explained=False):
			item = issues.normalise({"code": code, "area": "itc", "severity": "amber", "gstin": COMPANY_GSTIN,
									 "period": period, "message": code, "action": "check", "amounts": {"cgst": 10},
									 "reference_doctype": "Purchase Invoice", "reference_name": name})  # fmt: skip
			item["explained"] = explained
			return item

		found = [amber("B1", "092026", "PI-1"), amber("L7", "102026", "PI-2"), amber("B2", "112026", "PI-3"),
				 amber("B2", "082026", "PI-4", explained=True), issues.normalise({**amber("L3", "092026", "PI-5"), "severity": "red"})]  # fmt: skip
		need = law.need(found, COMPANY_GSTIN, "102026")
		self.assertEqual(need["count"], 2)  # B2 of November is after the period; an explained one and a red L3 are not here
		self.assertEqual(need["link"], {"page": "issues", "params": {"gstin": COMPANY_GSTIN, "codes": "B1,L7",
																	 "upto": "102026", "show": "amber"}})  # fmt: skip
		self.assertIsNone(law.need(found, COMPANY_GSTIN, "082026"))
		with patch("accounts_intelligence.gst.cache.issues_of", return_value={COMPANY_GSTIN: found}):
			line = {n["key"]: n for n in home.home(COMPANY_GSTIN, "102026")["needs_you"]}["law_checks"]
		self.assertEqual((line["count"], line["link"]["params"]["upto"]), (2, "102026"))
