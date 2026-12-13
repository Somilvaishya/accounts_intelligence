"""Tests for Rules 42 and 43: the exempt share of turnover (3.1(c) + (e) of 3.1(a) + (b) + (c) + (e), the books' GSTR-3B)
of the common credit claimed in a period (Rule 42, D1) and of each capital good's credit spread over 60 months (Rule
43, Te), against the rules 42/43 reversals booked; V4 when they differ; not applicable without exempt supplies; amber
"no common credit marked" with exempt supplies and no bill marked; the annual true-up; quarter ends for a quarterly
filer."""

import frappe

from accounts_intelligence.gst import api, issues
from accounts_intelligence.gst.reversal import DOCTYPE, rule42
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_einvoice import SalesCase
from accounts_intelligence.tests.test_gst_reversal_register import journal

NOV = "2026-11-10"
RULES = "As per rules 42 & 43 of CGST Rules"
FY = "2026-2027"


class Rule42Case(SalesCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(DOCTYPE)
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null, ai_itc_common=0,
			ai_itc_not_common=0, itc_claim_period='Deferred'
			where ai_itc_status='Claimed' or ai_itc_common=1 or ai_itc_not_common=1"""
		)
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_common_credit_basis", None)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus=1"""
		)

	def sales(self, taxable=100, exempt=100, posting_date=NOV):
		if taxable:
			self.sale(posting_date=posting_date, rate=taxable)
		if exempt:
			self.sale(posting_date=posting_date, item_code="_Test Nil Rated Item", rate=exempt, is_in_state=0)

	def common(self, claimed_in="112026", asset=False, posting_date=NOV, **kwargs):
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1, bill_date=posting_date, **kwargs)
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": claimed_in,
															"ai_itc_common": 1})  # fmt: skip
		if asset:
			frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name}, "is_fixed_asset", 1)
		return bill


	def claimed(self, item_code="_Test Non Stock Item", claimed_in="112026", posting_date=NOV, **kwargs):
		"""A claimed bill not marked either way (the default basis decides)."""
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1, bill_date=posting_date, item_code=item_code,
							**kwargs)  # fmt: skip
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": claimed_in})
		return bill


class TestCommonCreditBasis(Rule42Case):
	"""Round 6 (U2 / G6): with the default basis "Non-stock items", common credit C2 is the ITC of claimed bills' items
	that are not stock items (services, expenses, consumables), unless the bill is marked "Not common credit"; a bill
	marked "Common credit" counts whole, as before; the setting "Marked bills only" keeps the round-2 rule."""

	def month(self, period="112026"):
		return next(m for m in rule42.months(COMPANY_GSTIN, FY)["months"] if m["period"] == period)

	def test_default_counts_non_stock_items_of_claimed_bills(self):
		self.sales()
		self.claimed()  # _Test Non Stock Item: ITC 9 + 9
		self.claimed(item_code="_Test Trading Goods 1")  # a stock item: goods for resale, not common
		row = self.month()
		self.assertEqual(row["common"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(row["required"]["cgst"], 4.5)
		self.assertEqual(row["state"], "due")

	def test_a_bill_marked_not_common_is_left_out(self):
		self.sales()
		bill = self.claimed()
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_not_common", 1)
		self.assertEqual(self.month()["common"]["cgst"], 0)
		self.assertEqual(self.month()["state"], "no common credit")

	def test_a_bill_marked_common_counts_whole(self):
		self.sales()
		self.common()  # _Test Trading Goods 1, marked: the override
		self.assertEqual(self.month()["common"]["cgst"], 9)

	def test_not_common_ticked_after_submit_is_logged(self):
		bill = self.make_pi(posting_date=NOV, set_posting_time=1, bill_date=NOV, item_code="_Test Non Stock Item")
		bill.reload()
		bill.ai_itc_not_common = 1
		bill.save()
		message = frappe.get_all("Accounts Intelligence GST Log", filters={"documents": ["like", f"%{bill.name}%"]},
								 pluck="message", order_by="creation desc", limit=1)[0]  # fmt: skip
		self.assertIn("Not common credit (Rules 42/43) marked", message)

	def test_marked_bills_only(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_common_credit_basis", "Marked bills only")
		self.sales()
		self.claimed()
		self.assertEqual(self.month()["common"]["cgst"], 0)
		self.common()
		self.assertEqual(self.month()["common"]["cgst"], 9)

	def test_fixed_assets_need_the_mark(self):
		"""Rule 43 (capital goods) stays with the bills marked common: a non-stock fixed asset is not common by default."""
		self.sales()
		bill = self.claimed()
		frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name}, "is_fixed_asset", 1)
		row = self.month()
		self.assertEqual((row["common"]["cgst"], row["common_43"]["cgst"]), (0, 0))

	def test_comparison_delhi_october(self):
		"""The comparison's acceptance figure (U2): C2 1,33,222.37 × E 10,020 ÷ F 7,24,82,407.45 = 18.42 (IGST 1.08,
		CGST 8.67, SGST 8.67). The ratio is not rounded before it is applied (0.000138 would give 18.38)."""
		from unittest.mock import patch

		self.sales(taxable=100, exempt=100, posting_date="2026-10-10")
		inter, intra = self.claimed(claimed_in="102026"), self.claimed(claimed_in="102026")
		frappe.db.sql("update `tabPurchase Invoice Item` set igst_amount=7812.37, cgst_amount=0, sgst_amount=0 "
					  "where parent=%s", inter.name)  # fmt: skip
		frappe.db.sql("update `tabPurchase Invoice Item` set igst_amount=0, cgst_amount=62705, sgst_amount=62705 "
					  "where parent=%s", intra.name)  # fmt: skip

		def turnover(gstin, period, cache):
			if period == "102026":
				return {"exempt": 10020.0, "total": 72482407.45, "source": "the comparison"}
			return {"exempt": 0.0, "total": 1.0, "source": "test"}

		with patch.object(rule42, "turnover", side_effect=turnover):
			row = self.month("102026")
		self.assertEqual(sum(row["common"].values()), 133222.37)
		self.assertEqual(row["required_42"], {"igst": 1.08, "cgst": 8.67, "sgst": 8.67, "cess": 0})
		self.assertEqual(round(sum(row["required"].values()), 2), 18.42)


class TestRule42(Rule42Case):
	def month(self, period="112026", fy=FY):
		return next(m for m in rule42.months(COMPANY_GSTIN, fy)["months"] if m["period"] == period)

	def v4(self, period="112026"):
		return [i for i in rule42.issues(COMPANY_GSTIN, today="2026-12-12") if i["code"] == "V4" and i["period"] == period]

	def test_marking_common_credit_after_submit_is_logged(self):
		"""Round 3 (deferred minor): Common credit changes a period's Rule 42/43 reversal; the change is kept in the
		GST Log like every other GST change of a bill."""
		bill = self.make_pi(posting_date=NOV, set_posting_time=1, bill_date=NOV)
		bill.reload()
		before = frappe.db.count("Accounts Intelligence GST Log", {"documents": ["like", f"%{bill.name}%"]})
		bill.ai_itc_common = 1
		bill.save()
		logs = frappe.get_all(
			"Accounts Intelligence GST Log", filters={"documents": ["like", f"%{bill.name}%"]},
			fields=["action", "message", "result"], order_by="creation desc",
		)  # fmt: skip
		self.assertEqual(len(logs), before + 1)
		self.assertEqual((logs[0].action, logs[0].result), ("Reversal", "Done"))
		self.assertIn("Common credit (Rules 42/43) marked", logs[0].message)
		bill.ai_itc_common = 0
		bill.save()
		self.assertIn(
			"cleared",
			frappe.get_all("Accounts Intelligence GST Log", filters={"documents": ["like", f"%{bill.name}%"]},
						   pluck="message", order_by="creation desc", limit=1)[0],
		)  # fmt: skip

	def test_exempt_share_of_common_credit_is_required(self):
		self.sales()
		self.common()
		row = self.month()
		self.assertEqual((row["exempt_turnover"], row["total_turnover"], row["ratio"]), (100, 200, 0.5))
		self.assertEqual(row["common"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(row["required"], {"igst": 0, "cgst": 4.5, "sgst": 4.5, "cess": 0})
		self.assertEqual(row["difference"]["sgst"], 4.5)
		self.assertEqual(row["state"], "due")
		item = self.v4()[0]
		self.assertEqual((item["area"], item["severity"], item["amounts"]["cgst"]), ("reversal", "amber", 4.5))
		self.assertIn("V4", [i["code"] for i in issues.items(COMPANY_GSTIN)])

	def test_reverse_charge_sales_count_as_exempt_supplies(self):
		"""Round 3, R12: s.17(3) — the value of exempt supply includes supplies on which the recipient pays the tax under
		reverse charge. India Compliance marks them is_reverse_charge on the Sales Invoice and reports them in 3.1(a)
		(taxable value, no tax): E takes them from the books; F has them already."""
		self.sales(exempt=0)  # taxable 100
		self.sale(posting_date=NOV, rate=100, is_in_state=0, is_in_state_rcm=1, is_reverse_charge=1)
		self.common()
		row = self.month()
		self.assertEqual((row["exempt_turnover"], row["total_turnover"], row["ratio"]), (100, 200, 0.5))
		self.assertEqual(row["required"], {"igst": 0, "cgst": 4.5, "sgst": 4.5, "cess": 0})
		self.assertIn("reverse charge", row["turnover_source"])

	def test_booked_by_hand_in_the_period_clears_v4(self):
		self.sales()
		self.common()
		journal(amount=4.5, posting_date=NOV, submit=True, reason=RULES)
		row = self.month()
		self.assertEqual(row["booked"]["cgst"], 4.5)
		self.assertEqual(row["state"], "booked")
		self.assertEqual(self.v4(), [])
		journal(amount=2, posting_date=NOV, submit=True, reason="Others")  # 4(B)(2): not a rules 42/43 reversal
		self.assertEqual(self.month()["booked"]["cgst"], 4.5)

	def test_over_reversed_is_shown_not_raised(self):
		"""Final review M9 5: more booked than required (a true-up or a late entry by hand) is state "over", no V4."""
		self.sales()
		self.common()
		journal(amount=6, posting_date=NOV, submit=True, reason=RULES)
		self.assertEqual(self.month()["state"], "over")
		self.assertEqual(self.v4(), [])

	def test_rule_43_months_are_summed_before_rounding(self):
		"""Final review M9 (minor): Tm and Te of each month are kept unrounded until the period's sum."""
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": "062026",
			 "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.sales()
		self.common(claimed_in="122026", asset=True)  # November and December in the quarter: 2 x 0.075
		self.assertEqual(self.month("122026")["required_43"]["cgst"], 0.15)

	def test_booked_through_the_register_counts_for_its_due_period(self):
		self.sales()
		self.common()
		entry = journal(amount=4.5, posting_date="2026-12-31", submit=True, reason=RULES)
		frappe.get_doc(
			{"doctype": DOCTYPE, "rule": "Rule 42", "gstin": COMPANY_GSTIN, "period": "122026", "due_period": "112026",
			 "cgst": 4.5, "sgst": 4.5, "journal_entry": entry.name, "status": "Reversed"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(self.month()["booked"]["cgst"], 4.5)
		self.assertEqual(self.month("122026")["booked"]["cgst"], 0)
		self.assertEqual(self.v4(), [])

	def test_no_exempt_turnover_is_not_applicable(self):
		self.sales(exempt=0)
		self.common()
		journal(amount=3, posting_date=NOV, submit=True, reason=RULES)
		result = rule42.months(COMPANY_GSTIN, FY)
		self.assertFalse(result["applicable"])
		self.assertIn("Not applicable", result["why"])
		self.assertEqual(self.month()["state"], "na")
		self.assertEqual(self.month()["required"], {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})
		self.assertEqual(rule42.issues(COMPANY_GSTIN), [])

	def test_exempt_turnover_with_no_common_credit_marked_is_amber(self):
		self.sales()
		item = self.v4()[0]
		self.assertEqual((item["severity"], item["document"]), ("amber", "no common credit marked"))
		self.assertEqual(self.month()["state"], "no common credit")

	def test_only_a_short_v4_is_a_reversal_due(self):
		"""M12 Task 1: the group's reversals-due count takes a V4 with more to reverse, not one that says no common
		credit is marked (nothing worked out to book)."""
		self.sales()
		self.assertFalse(self.v4()[0].get("reversal_due"))
		self.common()
		self.assertTrue(self.v4()[0].get("reversal_due"))

	def test_rule_43_spreads_a_capital_good_over_60_months(self):
		self.sales()
		self.common(asset=True)
		november, december = self.month(), self.month("122026")
		self.assertEqual(november["common"]["cgst"], 0)  # the asset's credit is Rule 43's, not Rule 42's
		self.assertEqual(november["common_43"]["cgst"], 0.15)  # 9 / 60
		self.assertEqual(november["required_43"]["cgst"], 0.08)  # 0.15 × 0.5
		# December has no turnover: the last period with turnover gives the ratio (rule 42's explanation)
		self.assertEqual((december["ratio"], december["ratio_from"]), (0.5, "112026"))
		self.assertEqual(december["required_43"]["sgst"], 0.08)

	def test_annual_true_up(self):
		self.sales()
		self.common()
		annual = rule42.months(COMPANY_GSTIN, FY)["annual"]
		self.assertEqual((annual["fy"], annual["exempt_turnover"], annual["total_turnover"]), (FY, 100, 200))
		self.assertEqual(annual["required"]["cgst"], 4.5)
		self.assertEqual(annual["monthly_required"]["cgst"], 4.5)
		self.assertEqual(annual["difference"]["cgst"], 0)

	def test_quarterly_filer_has_quarter_ends(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": "062026",
			 "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		self.sales()
		self.common(claimed_in="122026")
		periods_listed = [m["period"] for m in rule42.months(COMPANY_GSTIN, FY)["months"]]
		self.assertEqual(periods_listed, ["062026", "092026", "122026"])
		self.assertEqual(self.month("122026")["required"]["cgst"], 4.5)

	def test_endpoint_checks_the_year_and_the_gstin(self):
		self.assertEqual(set(api.rule42(COMPANY_GSTIN, FY)), {"months", "annual", "applicable", "why"})
		with self.assertRaises(frappe.ValidationError):
			api.rule42(COMPANY_GSTIN, "2026")
		with self.assertRaises(frappe.ValidationError):
			api.rule42("29AAAAA0000A1Z5", FY)


class TestAnnualTrueUp(Rule42Case):
	"""Round 6: the Rule 42(2) true-up of a finished year is a row of the Reversals page — more to reverse is due (a V4
	reversal due in the September return after the year), less is a claim back (reclaim due, reclaimable) — once the
	year is over."""

	AFTER = "2027-04-15"

	def rows(self, today=AFTER, state="all"):
		from accounts_intelligence.gst.reversal import view

		return [r for r in view.reversals(rule="Rule 42", state=state, today=today)["rows"] if r.get("annual")]

	def test_more_to_reverse_is_due_after_the_year(self):
		self.sales(exempt=0)  # November: taxable only, ratio 0
		self.common()  # common credit 9 + 9 in November: nothing required that month
		self.sales(taxable=100, exempt=100, posting_date="2026-12-10")  # December ratio 0.5, no common credit
		self.assertEqual(self.rows(today="2026-12-13"), [])  # the year is not over
		[row] = self.rows()
		self.assertEqual((row["rule"], row["fy"], row["state"], row["period_due"]), ("Rule 42", FY, "due", "092027"))
		self.assertEqual((row["cgst"], row["sgst"], row["severity"]), (3.0, 3.0, "amber"))  # 18 × 100 ÷ 300
		self.assertIsNone(row["register"])
		[item] = [i for i in rule42.issues(COMPANY_GSTIN, today=self.AFTER) if i["period"] == "092027"]
		self.assertEqual((item["code"], item["amounts"]["cgst"], item["reversal_due"]), ("V4", 3.0, True))
		self.assertIn("Rule 42(2)", item["message"])

	def test_booked_after_the_year_settles_it(self):
		from unittest.mock import patch

		self.sales(exempt=0)
		self.common()
		self.sales(taxable=100, exempt=100, posting_date="2026-12-10")
		real = rule42.work_out

		def next_year(gstin, year, cache=None, lazy=False):
			if year == 2027:  # 3 + 3 booked by hand in May 2027 with nothing required that month: the true-up
				z = {"igst": 0.0, "cgst": 0.0, "sgst": 0.0, "cess": 0.0}
				return {"rows": [{"period": "052027", "required": z, "booked": {**z, "cgst": 3.0, "sgst": 3.0}}],
						"applicable": False, "annual": None}  # fmt: skip
			return real(gstin, year, cache, lazy)

		with patch.object(rule42, "work_out", side_effect=next_year):
			self.assertEqual(self.rows(), [])

	def test_less_to_reverse_is_reclaimable(self):
		self.sales()  # November ratio 0.5
		self.common()  # 9 + 9: 4.5 + 4.5 required in November
		self.sales(taxable=300, exempt=0, posting_date="2026-12-10")  # December ratio 0
		[row] = self.rows()  # the year: 9 × 100 ÷ 500 = 1.8 a head, against 4.5 reversed in November
		self.assertEqual((row["state"], row["cgst"], row["sgst"], row["period_due"]), ("reclaim due", 2.7, 2.7, "092027"))
		from accounts_intelligence.gst.reversal import view

		result = view.reversals(today=self.AFTER)
		self.assertEqual(result["reclaimable"]["by_fy"], [{"fy": FY, "count": 1, "amount": 5.4}])

	def test_true_up_rows_open_their_bills_and_add_up(self):
		"""Round 4 rule kept: every figure drills to its documents and adds up — the true-up row too."""
		import datetime
		from unittest.mock import patch

		from accounts_intelligence.gst import breakup
		from accounts_intelligence.gst.reversal import rule37
		from accounts_intelligence.tests.test_gst_breakup import Checks

		self.sales(exempt=0)
		bill = self.common()
		self.sales(taxable=100, exempt=100, posting_date="2026-12-10")
		with patch.object(rule37, "_today", return_value=datetime.date(2027, 4, 15)):
			result = api.reversals(COMPANY_GSTIN, "Rule 42")
			[row] = [r for r in result["rows"] if r.get("annual")]
			entry = row["drill"]["amounts"]
			found = breakup.breakup(entry["figure"], entry["gstin"], entry["period"], extra=entry.get("extra"))
		checks = Checks()
		checks.assertEqual, checks.assertNotIn, checks.assertIn = self.assertEqual, self.assertNotIn, self.assertIn
		checks.assertTrue, checks.assertIsNone = self.assertTrue, self.assertIsNone
		checks.adds_up(found, {h: row[h] for h in ("igst", "cgst", "sgst", "cess")})
		self.assertEqual([r["name"] for r in found["rows"]], [bill.name])


LATE = "2027-06-01"  # November 2026's GSTR-3B is past its due date: a V4 that is sure is red


class TestTurnoverAndConfidence(Rule42Case):
	"""Round 6 fix: an export booked as a nil-rated / exempt sale (GGIL's SI060127-0001: GBP, U.K. customer, booked
	Unregistered / Nil-Rated / PoS 07-Delhi) is zero-rated — in total turnover F, never in exempt turnover E — and is an
	amber "check the classification of <invoice>"; E ÷ F = 1 is amber too; a V4 on common credit the "Non-stock items"
	default estimated is amber; red only on credit marked by a person."""

	def month(self, period="112026"):
		return next(m for m in rule42.months(COMPANY_GSTIN, FY)["months"] if m["period"] == period)

	def v4(self, period="112026", today=LATE):
		return [i for i in rule42.issues(COMPANY_GSTIN, today=today) if i["code"] == "V4" and i["period"] == period]

	def nil_sale(self, rate=100, **values):
		invoice = self.sale(posting_date=NOV, item_code="_Test Nil Rated Item", rate=rate, is_in_state=0)
		if values:
			frappe.db.set_value("Sales Invoice", invoice.name, values)
		return invoice

	def marked_only(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_common_credit_basis", "Marked bills only")

	def test_a_foreign_currency_sale_with_no_gstin_is_an_export(self):
		self.sales()  # taxable 100, nil-rated 100
		export = self.nil_sale(currency="USD", billing_address_gstin=None)
		row = self.month()
		self.assertEqual((row["exempt_turnover"], row["total_turnover"]), (100, 300))
		[item] = [i for i in self.v4() if i["reference_name"] == export.name]
		self.assertEqual((item["severity"], item["reference_doctype"], item["document"]), ("amber", "Sales Invoice", export.name))
		self.assertIn(f"Check the classification of {export.name}", item["message"])
		self.assertIn("USD", item["message"])
		self.assertFalse(item.get("reversal_due"))

	def test_place_of_supply_other_countries_and_an_overseas_customer_are_exports(self):
		self.sales()
		by_place = self.nil_sale(place_of_supply="96-Other Countries")
		customer = frappe.db.get_value("Sales Invoice", by_place.name, "customer")
		self.assertEqual((self.month()["exempt_turnover"], self.month()["total_turnover"]), (100, 300))
		category = frappe.db.get_value("Customer", customer, "gst_category")
		self.addCleanup(frappe.db.set_value, "Customer", customer, "gst_category", category)
		frappe.db.set_value("Customer", customer, "gst_category", "Overseas")  # every sale of this customer: an export
		self.assertEqual((self.month()["exempt_turnover"], self.month()["total_turnover"]), (0, 300))

	def test_an_export_alone_leaves_no_rule_42_to_work_out(self):
		"""GGIL 06 April: E = F = 31,18,183.79 from the one export booked nil-rated; with it in F only, nothing is exempt."""
		self.marked_only()
		export = self.nil_sale(currency="GBP", billing_address_gstin=None)
		self.common()
		result = rule42.months(COMPANY_GSTIN, FY)
		self.assertFalse(result["applicable"])
		[item] = self.v4()
		self.assertEqual((item["reference_name"], item["severity"]), (export.name, "amber"))

	def test_interest_lines_are_left_out_of_e(self):
		"""Rule 43 Explanation 1: interest or discount on deposits, loans and advances (SAC 997112 / 997113, exempt) is
		not exempt turnover here; it stays in F."""
		self.sales()
		interest = self.nil_sale()
		frappe.db.set_value("Sales Invoice Item", {"parent": interest.name}, "gst_hsn_code", "997113")
		row = self.month()
		self.assertEqual((row["exempt_turnover"], row["total_turnover"]), (100, 300))
		self.assertIn("Schedule III", rule42.months(COMPANY_GSTIN, FY)["why"])

	def test_e_equal_to_f_is_amber_check_the_classification(self):
		self.marked_only()
		only = self.nil_sale()
		self.common()
		[item] = self.v4()
		self.assertEqual(self.month()["ratio"], 1)
		self.assertEqual(item["severity"], "amber")
		self.assertIn(f"Check the classification of {only.name}", item["message"])

	def test_marked_credit_is_red_once_due(self):
		self.marked_only()
		self.sales()
		self.common()
		[item] = self.v4()
		self.assertEqual(item["severity"], "red")
		self.assertNotIn("estimated", item["message"].lower())
		self.assertIn("Schedule III", item["message"])

	def test_the_non_stock_default_is_an_estimate(self):
		self.sales()
		self.claimed()  # not marked: common by the default (a non-stock item)
		[item] = self.v4()
		self.assertEqual(item["severity"], "amber")
		self.assertIn("estimated common credit", item["message"].lower())
		self.assertIn("mark bills to confirm", item["message"].lower())
		self.assertTrue(item["reversal_due"])

	def test_credit_marked_by_a_person_is_not_an_estimate_under_the_default(self):
		self.sales()
		self.common()  # marked common: the person's mark, not the default's guess
		self.assertEqual(self.v4()[0]["severity"], "red")

	def test_reversals_rows_carry_the_same_doubt(self):
		from accounts_intelligence.gst.reversal import view

		self.sales()
		self.claimed()
		[row] = [r for r in view.reversals(rule="Rule 42", state="due", today=LATE)["rows"] if r["period_due"] == "112026"]
		self.assertEqual(row["severity"], "amber")
		self.assertIn("estimated common credit", row["doubt"].lower())


class TestTrueUpKeyAndStore(Rule42Case):
	"""Round 6 fix: the Rule 42(2) true-up has its own reference (the year's GST Annual record), so explaining the
	September return's own V4 never hides it; a finished year is worked out once and kept until a document of it
	changes."""

	AFTER = "2027-04-15"

	def setUp(self):
		super().setUp()
		frappe.db.delete("Accounts Intelligence GST Review", {"rule": "V4"})
		frappe.db.delete("Accounts Intelligence GST Annual", {"gstin": COMPANY_GSTIN})
		self.sales(exempt=0)  # November: taxable only
		self.common()  # 9 + 9 in November, nothing required that month
		self.sales(taxable=100, exempt=100, posting_date="2026-12-10")  # December ratio 0.5: the year owes 3 + 3

	def true_up(self, found):
		return [i for i in found if i["code"] == "V4" and i.get("document") == f"Rule 42(2) {FY}"]

	def test_explaining_september_never_hides_the_true_up(self):
		from accounts_intelligence.gst.liability import gstr3b

		[item] = self.true_up(rule42.issues(COMPANY_GSTIN, today=self.AFTER))
		self.assertEqual((item["reference_doctype"], item["reference_name"]),
						 ("Accounts Intelligence GST Annual", f"{COMPANY_GSTIN}-{FY}"))  # fmt: skip
		api.explain("V4", gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, "092027"), "Other", "September's own V4",
					COMPANY_GSTIN, "092027")  # fmt: skip
		[item] = self.true_up(issues.with_reviews([issues.normalise(i) for i in rule42.issues(COMPANY_GSTIN, today=self.AFTER)]))
		self.assertFalse(item["explained"])
		api.explain("V4", item["reference_doctype"], item["reference_name"], "Other", "The true-up is booked by hand",
					COMPANY_GSTIN, "092027")  # fmt: skip
		[item] = self.true_up(issues.with_reviews([issues.normalise(i) for i in rule42.issues(COMPANY_GSTIN, today=self.AFTER)]))
		self.assertTrue(item["explained"])

	def test_a_finished_year_is_worked_out_once(self):
		from unittest.mock import patch

		frappe.flags.ai_gst_cache_in_test = True
		self.addCleanup(setattr, frappe.flags, "ai_gst_cache_in_test", False)
		self.addCleanup(rule42.forget_years)
		rule42.forget_years()
		real = rule42._work_out
		full = []

		def counted(gstin, year, cache, lazy):
			if not lazy and year == 2026:
				full.append(year)
			return real(gstin, year, cache, lazy)

		with patch.object(rule42, "_work_out", side_effect=counted):
			first = self.true_up(rule42.issues(COMPANY_GSTIN, today=self.AFTER))
			second = self.true_up(rule42.issues(COMPANY_GSTIN, today=self.AFTER))
			self.assertEqual(len(full), 1)
			self.assertEqual(first, second)
			self.assertEqual(first[0]["amounts"]["cgst"], 3.0)
			self.sales(taxable=0, exempt=200, posting_date="2026-12-11")  # a document of the year: worked out again
			third = self.true_up(rule42.issues(COMPANY_GSTIN, today=self.AFTER))
		self.assertEqual(len(full), 2)
		self.assertEqual(third[0]["amounts"]["cgst"], 5.4)  # 9 × 300 ÷ 500
