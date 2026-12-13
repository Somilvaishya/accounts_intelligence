"""Tests for the law checks (gst/law.py, comparison U5), each a normal issue with its title in codes.py:
L7 Rule 86B (when the month's taxable supplies other than exempt and zero-rated exceed ₹50 lakh, at least 1% of the
output tax is paid in cash: amber "check exemption" unless the exemption is recorded as not applicable, then red; an
open return is a reminder), B1 the section 17(5) watch (bills whose HSN / SAC points to blocked credit, never reversed
here), B2 supplier credit notes still undecided in IMS (the ITC they reduce); and L3, interest due more than paid,
surfacing in Needs you."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import api, codes, home, issues, law, periods, tieout
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period

INWARD = "GST Inward Supply"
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
		for code in ("L7", "B1", "B2"):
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
		self.assertIn("life insurance", found[bills["997132"].name]["message"])

	def test_food_by_its_six_digit_sac_and_a_four_digit_9963_is_a_check(self):
		bills = {hsn: self.bill(hsn) for hsn in ("996331", "996337", "996311", "996322", "9963", "999652", "999723")}
		found = {i["reference_name"]: i for i in self.found("B1")}
		self.assertEqual({hsn for hsn, b in bills.items() if b.name in found}, {"996331", "996337", "9963", "999723"})
		check = found[bills["9963"].name]
		self.assertIn("check", check["message"].lower())
		self.assertIn("six-digit", check["action"])  # give the line its six-digit SAC
		self.assertNotIn("check whether", found[bills["996331"].name]["message"])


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
