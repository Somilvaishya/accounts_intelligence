"""Tests for the annual return (GSTR-9) and the reconciliation statement (GSTR-9C) of one GSTIN and financial year:
every line built from what was filed (GSTR-1 as India Compliance stores it, GSTR-3B as the portal sent it), claimed
(the register), downloaded (GSTR-2B) or booked, with its source; a line whose source data is missing is None, never
0, and the year says what it is missing; the stored result is read, not worked out again on every read."""

import copy
import json
import os
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import tieout
from accounts_intelligence.gst.annual import DOCTYPE, year
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, returns_checked

FY = "2026-2027"
TODAY = "2026-12-12"
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
LINE_KEYS = {"key", "label", "taxable", "igst", "cgst", "sgst", "cess", "source", "manual"}
RESULT_KEYS = {"gstin", "fy", "computed_on", "tables", "gstr9c", "checks", "check_states", "complete", "missing", "tolerance"}


def fixture(*path):
	with open(os.path.join(FIXTURES, *path)) as f:
		return json.load(f)


GSTR1 = fixture("gstr1", "filed.json")
GSTR3B = fixture("gstr3b", "full.json")


class AnnualCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.delete("Accounts Intelligence GST Return")
		frappe.db.delete(DOCTYPE)
		frappe.db.delete("Accounts Intelligence GST Review", {"reference_doctype": DOCTYPE})

	def tearDown(self):
		# update_json_for writes files to disk: delete them (the rows go with the rollback)
		for name in frappe.get_all("File", filters={"attached_to_doctype": "GST Return Log"}, pluck="name"):
			frappe.delete_doc("File", name, force=True, ignore_permissions=True)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def gstr1(self, period, data=GSTR1, preference="Monthly", status="Filed"):
		"""India Compliance's GSTR-1 log of the period, its filed data attached as it stores it."""
		log = frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": status, "filing_date": "2026-12-10",
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip
		if data is not None and status == "Filed":
			log.update_json_for("filed", copy.deepcopy(data))
		return log

	def gstr3b(self, period, data=GSTR3B, preference="Monthly", status="Filed"):
		"""India Compliance's GSTR-3B log of the period and the filed return as the portal sent it (GST Period)."""
		frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR3B", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": status, "filing_date": "2026-12-15",
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip
		if data is not None and status == "Filed":
			frappe.get_doc(
				{"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": period, "status": "Tied",
				 "source": "Portal", "filed_json": json.dumps(data)}
			).insert(ignore_permissions=True)  # fmt: skip

	def gstr2b(self, period):
		frappe.get_doc(
			{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": period}
		).insert(ignore_permissions=True)

	def compute(self, fy=FY, today=TODAY):
		return year.compute(COMPANY_GSTIN, fy, today=today)

	def line(self, result, table, key, part="tables"):
		found = [line for line in result[part][table] if line["key"] == key]
		self.assertEqual(len(found), 1, f"{table} {key}")
		return found[0]

	def values(self, result, table, key, part="tables"):
		line = self.line(result, table, key, part)
		return {c: line[c] for c in ("taxable", "igst", "cgst", "sgst", "cess")}

	def heads(self, taxable=None, igst=0.0, cgst=0.0, sgst=0.0, cess=0.0):
		return {"taxable": taxable, "igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class TestOutwardAndTaxPaid(AnnualCase):
	"""Task 1: Tables 4, 5 and 9."""

	def test_table_4_from_the_filed_gstr1_and_3_1_d(self):
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(set(result), RESULT_KEYS)
		for line in result["tables"]["4"]:
			self.assertEqual(set(line), LINE_KEYS, line["key"])
		self.assertEqual(self.values(result, "4", "4A"), self.heads(301000, 53820, 180, 180))
		self.assertEqual(self.values(result, "4", "4B"), self.heads(1000, 0, 90, 90))
		self.assertEqual(self.values(result, "4", "4C"), self.heads(700, 126))
		self.assertEqual(self.values(result, "4", "4D"), self.heads(300, 54))
		self.assertEqual(self.values(result, "4", "4E"), self.heads(200, 36))
		self.assertEqual(self.values(result, "4", "4F"), self.heads(200, 0, 18, 18))
		self.assertEqual(self.values(result, "4", "4G"), self.heads(1000, 0, 90, 90))
		self.assertEqual(self.line(result, "4", "4G")["source"], "GSTR-3B filed")
		self.assertEqual(self.line(result, "4", "4B")["source"], "GSTR-1 filed")
		self.assertEqual(self.values(result, "4", "4H"), self.heads(304400, 54036, 378, 378))
		self.assertEqual(self.values(result, "4", "4K"), self.heads(50, 0, 4.5, 4.5))
		self.assertEqual(self.values(result, "4", "4L"), self.heads(-20, 0, -1.8, -1.8))
		self.assertEqual(self.values(result, "4", "4M"), self.heads(-90, -12.6, -1.8, -1.8))
		self.assertEqual(self.values(result, "4", "4N"), self.heads(304310, 54023.4, 376.2, 376.2))
		self.assertFalse(any(line["manual"] for line in result["tables"]["4"]))

	def test_credit_notes_reduce_4_and_5_and_are_not_netted_into_4b(self):
		self.gstr1("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "4", "4B"), self.heads(1000, 0, 90, 90))
		# a credit note on a taxable supply goes to 4I, a debit note to 4J; one on a supply without tax to 5H
		self.assertEqual(self.values(result, "4", "4I"), self.heads(-170, -12.6, -9, -9))
		self.assertEqual(self.values(result, "4", "4J"), self.heads(50, 0, 4.5, 4.5))
		self.assertEqual(self.line(result, "5", "5H")["taxable"], -40)
		self.assertEqual(self.line(result, "5", "5I")["taxable"], 0)

	def test_table_5_and_turnover(self):
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		taxable = {line["key"]: line["taxable"] for line in result["tables"]["5"]}
		self.assertEqual(
			{k: taxable[k] for k in ("5A", "5B", "5C", "5D", "5E", "5F", "5G", "5H", "5I", "5J", "5K", "5L", "5M", "5N")},
			{"5A": 800, "5B": 400, "5C": 500, "5D": 10, "5E": 20, "5F": 30, "5G": 1760, "5H": -40, "5I": 0, "5J": 25,
			 "5K": 0, "5L": -15, "5M": 1745, "5N": 305055},
		)  # fmt: skip
		# Table 5 has a taxable value only
		self.assertIsNone(self.line(result, "5", "5A")["cgst"])

	def test_a_line_with_no_source_data_is_none_not_zero(self):
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "4", "4B"), dict.fromkeys(("taxable", "igst", "cgst", "sgst", "cess")))
		self.assertIsNone(self.line(result, "5", "5A")["taxable"])
		self.assertIsNone(self.line(result, "4", "4N")["cgst"])  # a total of a missing line is missing
		self.assertEqual(self.values(result, "4", "4G"), self.heads(1000, 0, 90, 90))
		self.assertFalse(result["complete"])
		self.assertTrue(any("GSTR-1" in m and "Nov 2026" in m for m in result["missing"]))

	def test_months_missing_are_listed_and_totals_still_shown(self):
		returns_checked(frappe.utils.now_datetime())  # statuses checked: a return not filed reads "not filed"
		self.gstr1("112026")
		self.gstr1("102026", status="Not Filed")
		self.gstr1("092026", data=None)  # filed, its figures not downloaded
		result = self.compute()
		self.assertFalse(result["complete"])
		self.assertEqual(self.line(result, "4", "4B")["taxable"], 1000)  # what is here still shows
		text = "\n".join(result["missing"])
		self.assertIn("The year is not over", text)
		self.assertIn("GSTR-1 Oct 2026: not filed", text)
		self.assertIn("GSTR-1 Sep 2026: filed, its figures are not downloaded", text)
		self.assertIn("GSTR-1 Apr 2026: not filed", text)
		self.assertNotIn("GSTR-1 Nov 2026", text)
		self.assertNotIn("Dec 2026", text)  # the month is not over: "the year is not over" says it
		self.assertIn("GSTR-3B Nov 2026: not filed", text)

	def test_quarterly_filer_for_part_of_the_year(self):
		returns_checked(frappe.utils.now_datetime())
		b2b_only = {"B2B Regular": copy.deepcopy(GSTR1["B2B Regular"])}
		self.gstr1("042026")  # monthly in the first quarter
		self.gstr1("072026", data=b2b_only, preference="Quarterly")  # IFF in the second
		self.gstr1("092026", preference="Quarterly")
		result = self.compute()
		self.assertEqual(self.line(result, "4", "4B")["taxable"], 3000)  # April, July's IFF and the quarter
		text = "\n".join(result["missing"])
		self.assertIn("GSTR-1 May 2026: not filed", text)
		self.assertIn("GSTR-1 Jun 2026: not filed", text)
		for month in ("Jul 2026", "Aug 2026", "Sep 2026"):
			self.assertNotIn(f"GSTR-1 {month}", text)

	def test_table_9_from_6_1_and_5_1(self):
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(self.values(result, "9", "9-payable"), self.heads(None, 180, 900, 900))
		self.assertEqual(self.values(result, "9", "9-cash"), self.heads(None, 80, 310, 310))
		self.assertEqual(self.values(result, "9", "9-itc"), self.heads(None, 100, 590, 590))
		self.assertEqual(self.values(result, "9", "9-unpaid"), self.heads(None))
		self.assertEqual(self.values(result, "9", "9-interest-payable"), self.heads(None, 0, 12.5, 12.5))
		self.assertEqual(self.values(result, "9", "9-interest-paid"), self.heads(None, 0, 12.5, 12.5))
		self.assertEqual(self.values(result, "9", "9-late-fee-payable"), self.heads(None, 0, 125, 125))
		self.assertEqual(self.values(result, "9", "9-late-fee-paid"), self.heads(None, 0, 125, 125))
		self.assertEqual({line["source"] for line in result["tables"]["9"]}, {"GSTR-3B filed"})

	def test_table_9_paid_through_itc_by_the_head_of_the_tax_paid(self):
		"""The owner's Delhi GSTR-3B of October 2026: IGST paid with IGST credit 18,16,727; CGST paid with IGST credit
		4,24,639 and CGST credit 4,81,774; SGST paid with SGST credit 9,06,413 — nothing left unpaid."""
		self.gstr3b("102026", data=fixture("gstr3b", "delhi_oct_2026.json"))
		result = self.compute()
		self.assertEqual(self.values(result, "9", "9-payable"), self.heads(None, 1816727, 906413, 906413))
		self.assertEqual(self.values(result, "9", "9-cash"), self.heads(None))
		self.assertEqual(self.values(result, "9", "9-itc"), self.heads(None, 1816727, 906413, 906413))
		self.assertEqual(self.values(result, "9", "9-unpaid"), self.heads(None))

	def stored_tables(self):
		return json.loads(frappe.db.get_value(DOCTYPE, f"{COMPANY_GSTIN}-{FY}", "tables"))

	def worked_out_before_the_6_1_fix(self):
		"""The stored year as the code before the 6.1 fix left it: no shape, Table 9's ITC per credit head."""
		stored = self.stored_tables()
		stored.pop("shape", None)
		stored["gstr9"]["lines"]["9-itc"].update(igst=1816727, cgst=481774, sgst=906413)
		frappe.db.set_value(DOCTYPE, f"{COMPANY_GSTIN}-{FY}", {"tables": json.dumps(stored), "complete": 1},
							update_modified=False)  # fmt: skip

	def test_a_year_worked_out_before_the_6_1_fix_is_worked_out_again_on_migrate(self):
		self.gstr3b("102026", data=fixture("gstr3b", "delhi_oct_2026.json"))
		self.compute()
		self.assertEqual(self.stored_tables()["shape"], year.SHAPE)
		self.worked_out_before_the_6_1_fix()
		stale = year.view(COMPANY_GSTIN, FY)
		self.assertFalse(stale["complete"])
		self.assertTrue(any("worked out again" in m for m in stale["missing"]), stale["missing"])
		year.after_migrate()
		read = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(self.values(read, "9", "9-itc"), self.heads(None, 1816727, 906413, 906413))
		self.assertEqual(self.stored_tables()["shape"], year.SHAPE)
		self.assertFalse(any("worked out again" in m for m in read["missing"]))
		# a year of the current shape is left as it is
		computed_on = read["computed_on"]
		year.after_migrate()
		self.assertEqual(year.view(COMPANY_GSTIN, FY)["computed_on"], computed_on)

	def test_a_stale_year_that_cannot_be_worked_out_again_says_so_and_migrate_goes_on(self):
		self.gstr3b("102026", data=fixture("gstr3b", "delhi_oct_2026.json"))
		self.compute()
		self.worked_out_before_the_6_1_fix()
		with patch("accounts_intelligence.gst.annual.gstr9.build", side_effect=Exception("broken")):
			year.after_migrate()
		read = year.view(COMPANY_GSTIN, FY)
		self.assertFalse(read["complete"])
		self.assertTrue(any("worked out again" in m for m in read["missing"]), read["missing"])
		# the daily job works it out again, though the year is not one it works out each day
		with patch("frappe.db.commit"), patch.object(year, "years_due", return_value=[]):
			year.scheduled_compute()
		self.assertEqual(self.stored_tables()["shape"], year.SHAPE)
		self.assertEqual(self.values(year.view(COMPANY_GSTIN, FY), "9", "9-itc"), self.heads(None, 1816727, 906413, 906413))

	def test_table_9_none_when_6_1_cannot_be_read(self):
		broken = copy.deepcopy(GSTR3B)
		del broken["data"]["tx_pmt"]
		self.gstr3b("112026", data=broken)
		result = self.compute()
		self.assertIsNone(self.line(result, "9", "9-payable")["cgst"])
		self.assertTrue(any("6.1" in m and "Nov 2026" in m for m in result["missing"]))

	def test_stored_and_read_without_working_out_again(self):
		self.gstr1("112026")
		first = self.compute()
		self.assertTrue(first["computed_on"])
		self.assertTrue(frappe.db.exists(DOCTYPE, f"{COMPANY_GSTIN}-{FY}"))
		self.gstr1("102026")  # new filed data: the stored year does not change until worked out again
		read = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(self.line(read, "4", "4B")["taxable"], 1000)
		self.assertEqual(read["computed_on"], first["computed_on"])
		self.assertEqual(self.line(self.compute(), "4", "4B")["taxable"], 2000)

	def test_a_year_never_worked_out(self):
		result = year.view(COMPANY_GSTIN, FY)
		self.assertEqual(set(result), RESULT_KEYS)
		self.assertIsNone(result["computed_on"])
		self.assertEqual((result["tables"], result["gstr9c"], result["checks"], result["complete"]), ({}, {}, [], False))
		self.assertTrue(result["missing"])
		self.assertFalse(frappe.db.exists(DOCTYPE, f"{COMPANY_GSTIN}-{FY}"))


class CreditCase(AnnualCase):
	def setUp(self):
		super().setUp()
		# the class's rows roll back only at its end: each test starts with no bills and no ITC journal entries
		frappe.db.sql("update `tabPurchase Invoice` set docstatus=2 where company_gstin=%s and docstatus=1", COMPANY_GSTIN)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus=1"""
		)
		frappe.db.delete("Accounts Intelligence GST Reversal")
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})

	def bill(self, claimed_in="112026", invoice_date="2026-11-05", kind=None, status="Claimed", posting_date=None,
			 **kwargs):  # fmt: skip
		"""A submitted bill of 100 + CGST 9 + SGST 9 (in-state), claimed in claimed_in; kind "capital" makes its item a
		fixed asset, "services" gives it a SAC; "blocked" marks its item ineligible under section 17(5)."""
		bill = self.make_pi(posting_date=posting_date or invoice_date, set_posting_time=1, bill_date=invoice_date, **kwargs)
		item = bill.items[0].name
		if kind == "capital":
			frappe.db.set_value("Purchase Invoice Item", item, "is_fixed_asset", 1)
		elif kind == "services":
			frappe.db.set_value("Purchase Invoice Item", item, "gst_hsn_code", "998314")
		elif kind == "blocked":
			frappe.db.set_value("Purchase Invoice Item", item, "is_ineligible_for_itc", 1)
			frappe.db.set_value("Purchase Invoice", bill.name, "ineligibility_reason", "Ineligible As Per Section 17(5)")
		values = {"ai_itc_status": status, "ai_itc_claimed_in": claimed_in if status == "Claimed" else None}
		frappe.db.set_value("Purchase Invoice", bill.name, values)
		return bill

	def portal_doc(self, period="112026", **kwargs):
		from india_compliance.gst_india.doctype.purchase_reconciliation_tool.test_purchase_reconciliation_tool import (
			create_gst_inward_supply,
		)

		args = {"bill_no": frappe.generate_hash(length=6), "bill_date": "2026-11-05", "return_period_2b": period,
				"is_downloaded_from_2b": 1, "items": [{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9}]}  # fmt: skip
		args.update(kwargs)
		return create_gst_inward_supply(**args)

	def booked(self, rule, amount, period="112026", due_period="112026", status="Reversed", reference=None):
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		entry = journal(amount=amount, posting_date=periods_end(period), submit=status != "Draft")
		return frappe.get_doc(
			{"doctype": "Accounts Intelligence GST Reversal", "rule": rule, "gstin": COMPANY_GSTIN, "period": period,
			 "due_period": due_period, "cgst": amount, "sgst": amount, "journal_entry": entry.name, "status": status,
			 "reference_doctype": "Purchase Invoice" if reference else None, "reference_name": reference}
		).insert(ignore_permissions=True)  # fmt: skip


def periods_end(period):
	from frappe.utils import get_last_day

	from accounts_intelligence.gst import periods

	return get_last_day(periods.to_date(period))


class TestCredit(CreditCase):
	"""Task 2: Tables 6, 7 and 8."""

	def test_table_6_from_3b_and_the_register_by_what_was_bought(self):
		self.gstr3b("112026")  # 4(A): reverse charge 0 / 90 / 90, all other 100 / 500 / 500; 4(D)(1) nil
		self.bill()
		self.bill(kind="capital")
		self.bill(kind="services")
		self.bill(is_in_state_rcm=1, is_reverse_charge=1)
		self.bill(invoice_date="2026-03-20", posting_date="2026-04-02")  # last year's bill claimed this year
		result = self.compute()
		self.assertEqual(self.values(result, "6", "6A"), self.heads(None, 100, 590, 590))
		self.assertEqual(self.line(result, "6", "6A")["source"], "GSTR-3B filed")
		self.assertEqual(self.values(result, "6", "6A1"), self.heads(None, 0, 9, 9))
		self.assertEqual(self.values(result, "6", "6A2"), self.heads(None, 100, 581, 581))
		for key in ("6B-inputs", "6B-capital", "6B-services", "6D-inputs"):
			self.assertEqual(self.values(result, "6", key), self.heads(None, 0, 9, 9), key)
			self.assertEqual(self.line(result, "6", key)["source"], "Register")
		self.assertEqual(self.values(result, "6", "6C-inputs"), self.heads(None))
		self.assertEqual(self.values(result, "6", "6H"), self.heads(None))
		self.assertEqual(self.values(result, "6", "6I"), self.heads(None, 0, 36, 36))
		self.assertEqual(self.values(result, "6", "6J"), self.heads(None, -100, -545, -545))
		self.assertEqual(self.line(result, "6", "6J")["source"], "Register + GSTR-3B filed")
		self.assertEqual(self.values(result, "6", "6O"), self.heads(None, 0, 36, 36))  # 6K–6M nil until typed
		manual = self.line(result, "6", "6K")
		self.assertEqual((manual["source"], manual["manual"], manual["cgst"]), ("Manual", False, 0))

	def test_an_unclaimed_bill_is_not_in_6_and_a_bill_of_the_year_claimed_next_year_is_8c(self):
		self.bill(status="Unclaimed")
		self.bill(claimed_in="052027")  # this year's bill, availed by October next year
		self.bill(claimed_in="112027")  # after October next year: lapsed (section 16(4))
		self.bill(claimed_in="052027", is_in_state_rcm=1, is_reverse_charge=1)  # reverse charge: not 8C
		result = self.compute()
		self.assertEqual(self.values(result, "6", "6B-inputs"), self.heads(None))
		self.assertEqual(self.values(result, "8", "8C"), self.heads(None, 0, 9, 9))
		self.assertEqual(self.values(result, "8", "8C-lapsed"), self.heads(None, 0, 9, 9))

	def test_blocked_credit_is_availed_in_6_and_reversed_in_7e(self):
		self.gstr3b("112026")
		bill = self.bill(kind="blocked", status="Not claimable")
		# a bill the register does not control keeps India Compliance's own claim period (its posting month)
		frappe.db.set_value("Purchase Invoice", bill.name, "itc_claim_period", "112026")
		result = self.compute()
		self.assertEqual(self.values(result, "6", "6B-inputs"), self.heads(None, 0, 9, 9))
		self.assertEqual(self.values(result, "7", "7E"), self.heads(None, 0, 9, 9))
		self.assertEqual(self.line(result, "7", "7E")["source"], "Books")
		self.assertEqual(self.values(result, "7", "7J"), self.heads(None))

	def test_table_7_from_the_reversal_register_and_journal_entries(self):
		self.gstr3b("112026")
		bill = self.bill()
		self.booked("Rule 37", 3, reference=bill.name)
		self.booked("Rule 42", 2)
		self.booked("Rule 43", 1)
		self.booked("Rule 37", 7, status="Draft", reference=self.bill(status="Unclaimed").name)  # not booked
		self.booked("Rule 37A", 4, reference=bill.name)
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		journal(amount=5, posting_date="2026-11-30", submit=True)  # a reversal outside the register
		journal(amount=6, posting_date="2026-03-31", submit=True)  # last year's
		result = self.compute()
		self.assertEqual(self.values(result, "7", "7A"), self.heads(None, 0, 3, 3))
		self.assertEqual(self.values(result, "7", "7A1"), self.heads(None, 0, 4, 4))  # rule 37A (FY 2024-25 form)
		self.assertEqual(self.values(result, "7", "7C"), self.heads(None, 0, 2, 2))
		self.assertEqual(self.values(result, "7", "7D"), self.heads(None, 0, 1, 1))
		self.assertEqual(self.values(result, "7", "7H"), self.heads(None, 0, 5, 5))  # the reversal outside the register
		self.assertEqual(self.values(result, "7", "7I"), self.heads(None, 0, 15, 15))
		self.assertEqual(self.values(result, "7", "7J"), self.heads(None, 0, -6, -6))  # 6O 9 + 6H 0 − 15

	def test_a_17_5_reversal_journal_entry_is_7e_whatever_its_type_and_rule_38_is_7a2(self):
		"""Audit 2026-12-13 (1.6): a "Reversal Of ITC" journal entry whose remark or title names section 17(5) is 7E,
		typed "Others" (4(B)(2), V5 lists it) or "As per rules 42 & 43" (4(B)(1)); one naming Rule 38 is 7A2 (the form
		from FY 2024-25, Notification 13/2025-Central Tax); 7H keeps every other reversal not through the register."""
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr3b("112026")

		def reversal(amount, reason, **values):
			doc = journal(amount=amount, posting_date="2026-11-30", reason=reason)
			doc.update(values)
			doc.save()
			return doc.submit() or doc

		reversal(2, "Others", user_remark="ITC on staff food reversed: section 17(5)")
		reversal(3, "As per rules 42 & 43 of CGST Rules", title="Blocked credit u/s 17 (5) — car insurance")
		reversal(4, "As per rules 42 & 43 of CGST Rules", user_remark="Rule 38: banking company's 50%")
		reversal(5, "Others", user_remark="Supplier not paid")
		result = self.compute()
		self.assertEqual(self.values(result, "7", "7E"), self.heads(None, 0, 5, 5))
		self.assertEqual(self.line(result, "7", "7E")["source"], "Books")
		self.assertEqual(self.values(result, "7", "7A2"), self.heads(None, 0, 4, 4))  # rule 38 (FY 2024-25 form)
		self.assertEqual(self.values(result, "7", "7H"), self.heads(None, 0, 5, 5))
		self.assertIn("17(5) reversal journal entries", self.line(result, "7", "7E")["label"])
		self.assertIn("not in A to E", self.line(result, "7", "7H")["label"])

	def test_7e_is_the_years_gstr3b_4b1_blocked_tax(self):
		"""Fix pass 2026-12-13 (1): GSTR-9 7E's blocked items are the year's GSTR-3B 4(B)(1) blocked tax, bill for bill, by
		India Compliance's rule (an ineligible line of a bill not restricted by place of supply): a claimed bill's
		ineligible line, and a Not claimable bill (every line blocked) in its ITC claim period."""
		from accounts_intelligence.gst.liability import gstr3b

		self.gstr3b("112026")
		claimed = self.make_pi(posting_date="2026-11-05", set_posting_time=1, bill_date="2026-11-05", qty=2)
		frappe.db.set_value("Purchase Invoice Item", claimed.items[0].name, "is_ineligible_for_itc", 1)
		frappe.db.set_value("Purchase Invoice", claimed.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": "112026"})
		other = self.bill(kind="blocked", status="Not claimable")
		frappe.db.set_value("Purchase Invoice", other.name, "itc_claim_period", "112026")
		self.assertEqual(gstr3b.blocked(COMPANY_GSTIN, "112026")["cgst"], 27)
		result = self.compute()
		self.assertEqual(self.values(result, "7", "7E"), self.heads(None, 0, 27, 27))
		self.assertEqual(self.values(result, "6", "6B-inputs"), self.heads(None, 0, 27, 27))

	def test_reversal_journal_entries_outside_the_register_by_the_rule_they_name(self):
		"""Fix pass 2026-12-13 (5): "As per rules 42 & 43" is India Compliance's only 4(B)(1) Reversal Type: a journal entry
		of that type (or a remark) naming rule 42 is 7C, rule 43 7D, neither 7C (the drill says so); one naming rule 37A
		is 7A1, rule 37 is 7A (the FY 2024-25 form); any other stays 7H."""
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr3b("112026")
		rules = "As per rules 42 & 43 of CGST Rules"

		def reversal(amount, reason, **values):
			doc = journal(amount=amount, posting_date="2026-11-30", reason=reason)
			doc.update(values)
			doc.save()
			return doc.submit() or doc

		reversal(2, rules, user_remark="Common credit reversed under Rule 42 for exempt supplies")
		reversal(3, rules, user_remark="Rule 43: capital goods used for exempt supplies")
		unnamed = reversal(4, rules)
		reversal(5, "Others", user_remark="Rule 37A: supplier did not file GSTR-3B by 30 September")
		reversal(6, "Others", user_remark="Rule 37 - supplier not paid within 180 days")
		reversal(7, "Others", user_remark="Goods not received")
		result = self.compute()
		for key, amount in (("7A", 6), ("7A1", 5), ("7A2", 0), ("7C", 6), ("7D", 3), ("7H", 7)):
			self.assertEqual(self.values(result, "7", key), self.heads(None, 0, amount, amount), key)
		self.assertEqual(self.values(result, "7", "7I"), self.heads(None, 0, 27, 27))
		from accounts_intelligence.gst.annual import gstr9

		entry = gstr9.reversal_entries(COMPANY_GSTIN, 2026)[unnamed.name]
		self.assertEqual(entry["line"], "7C")
		self.assertIn("names neither rule 42 nor rule 43", entry["note"])

	def test_6h_is_not_known_when_a_returns_4d_is_not(self):
		"""Fix pass 2026-12-13 (2): a GSTR-3B whose Table 4 was typed by hand without 4(D) gives no 6H (not 0)."""
		self.gstr3b("112026", data=tieout.to_gstn({"4A": {"OTH": {"cgst": 9, "sgst": 9}}}))
		result = self.compute()
		self.assertEqual(self.values(result, "6", "6H"), dict.fromkeys(("taxable", "igst", "cgst", "sgst", "cess")))
		self.assertIn("4(D)", "\n".join(result["missing"]))

	def test_table_8_from_gstr2b(self):
		self.gstr3b("112026")  # 6H (in 8B) comes from 4(D)(1)
		self.gstr2b("112026")
		self.bill()
		self.portal_doc()
		self.portal_doc(doc_type="Credit Note", items=[{"taxable_value": 10, "rate": 18, "cgst": 1, "sgst": 1}])
		self.portal_doc(is_reverse_charge=1)  # reverse charge: not 8A
		self.portal_doc(itc_availability="No")
		self.portal_doc(classification="ISD", doc_type="ISD Invoice")
		self.portal_doc(period="112025")  # another year
		result = self.compute()
		self.assertEqual(self.values(result, "8", "8A"), self.heads(None, 0, 8, 8))
		self.assertEqual(self.line(result, "8", "8A")["source"], "GSTR-2B")
		self.assertEqual(self.values(result, "8", "8B"), self.heads(None, 0, 9, 9))
		self.assertEqual(self.values(result, "8", "8D"), self.heads(None, 0, -1, -1))
		self.assertEqual(self.values(result, "8", "8G"), self.heads(None))
		self.assertEqual(self.values(result, "8", "8K"), self.heads(None))
		text = "\n".join(result["missing"])
		self.assertIn("GSTR-2B not downloaded: Apr 2026", text)
		self.assertNotIn("Nov 2026", text.split("GSTR-2B not downloaded:")[1].split("\n")[0])

	def test_8a_takes_an_amendment_as_its_difference(self):
		"""Final review M11 (check-and-rule): India Compliance keeps a B2BA as a row of its own (classification B2BA)
		next to the original B2B (create_inward_supply keys by bill, date, classification and supplier): 8A counts the
		amendment as amended - original when the original is here, not both in full."""
		self.gstr2b("112026")
		self.gstr2b("122026")
		self.portal_doc(bill_no="INV-7")
		self.portal_doc(period="122026", classification="B2BA", bill_no="INV-7", original_bill_no="INV-7",
						items=[{"taxable_value": 120, "rate": 18, "cgst": 10.8, "sgst": 10.8}])  # fmt: skip
		self.portal_doc(
			period="122026", classification="B2BA", bill_no="OLD-1", original_bill_no="OLD-1"
		)  # its
		# original is not here (an earlier year's GSTR-2B): counted as it stands
		result = self.compute()
		self.assertEqual(self.values(result, "8", "8A"), self.heads(None, 0, 19.8, 19.8))

	def test_blocked_credit_of_a_bill_the_register_does_not_control_by_its_claim_period(self):
		"""Final review M11 11: India Compliance's GSTR-3B report puts a bill's credit (and its 17(5) block) in its ITC
		claim period (filter "ITC Claim Period", its default), not its posting month: a Not claimable bill posted in
		March with claim period April is this year's."""
		self.gstr3b("112026")
		bill = self.bill(kind="blocked", status="Not claimable", invoice_date="2027-03-20")
		frappe.db.set_value("Purchase Invoice", bill.name, "itc_claim_period", "042027")  # next year's
		other = self.bill(kind="blocked", status="Not claimable", invoice_date="2026-03-20", qty=2)
		frappe.db.set_value("Purchase Invoice", other.name, "itc_claim_period", "042026")  # this year's
		result = self.compute()
		self.assertEqual(self.values(result, "7", "7E"), self.heads(None, 0, 18, 18))  # the second only

	def test_8a_none_without_any_gstr2b(self):
		self.portal_doc()
		result = self.compute()
		self.assertEqual(self.values(result, "8", "8A"), dict.fromkeys(("taxable", "igst", "cgst", "sgst", "cess")))
		self.assertIsNone(self.line(result, "8", "8D")["cgst"])


class SalesCreditCase(CreditCase):
	def setUp(self):
		super().setUp()
		frappe.db.sql("update `tabSales Invoice` set docstatus=2 where company_gstin=%s and docstatus=1", COMPANY_GSTIN)
		frappe.db.sql("update `tabJournal Entry` set docstatus=2 where company_gstin=%s and docstatus=1", COMPANY_GSTIN)
		frappe.db.sql("update `tabGL Entry` set is_cancelled=1 where company=%s", COMPANY)

	def sale(self, posting_date="2026-11-10", **kwargs):
		from unittest.mock import patch

		from india_compliance.gst_india.utils.tests import create_sales_invoice

		with patch("frappe.enqueue"):
			return create_sales_invoice(posting_date=posting_date, set_posting_time=1, is_in_state=1, **kwargs)


class TestNextYearAndHSN(SalesCreditCase):
	"""Task 3: Tables 10–14, 17 and 18."""

	def test_tables_10_and_11_from_the_next_years_gstr1_amendments(self):
		self.gstr1("042027")  # the next year's first return: what it amends was reported before it, in this year
		result = self.compute()
		self.assertEqual(self.values(result, "10", "10"), self.heads(75, 0, 4.5, 4.5))
		self.assertEqual(self.values(result, "11", "11"), self.heads(-20, 0, -1.8, -1.8))
		self.assertEqual(self.line(result, "10", "10")["source"], "GSTR-1 filed")
		self.assertEqual(self.values(result, "14", "14-payable"), self.heads(None, 0, 2.7, 2.7))
		paid = self.line(result, "14", "14-paid")
		self.assertEqual((paid["source"], paid["manual"]), ("Manual", False))
		self.assertTrue(any(m.startswith("Tables 8C and 10–14 are not final until 30 Nov 2027") for m in result["missing"]))
		# amendments in this year's own returns are 4K / 4L, not 10 / 11
		self.assertEqual(self.line(result, "4", "4K")["taxable"], None)

	def test_10_and_11_not_known_when_a_later_return_of_the_next_year_amends(self):
		"""Round 3, R11: an amendment filed in May 2027 may be of a document of April 2027 (next year's, not this year's);
		India Compliance keeps a filed GSTR-1's amendments as summary rows per section, with no document dates, so which
		year's documents they amend is not known: Tables 10, 11 and 14 are not worked out, never counted in full."""
		self.gstr1("042027")
		self.gstr1("052027")
		result = self.compute()
		self.assertIsNone(self.line(result, "10", "10")["taxable"])
		self.assertIsNone(self.line(result, "11", "11")["cgst"])
		self.assertIsNone(self.line(result, "14", "14-payable")["cgst"])
		self.assertTrue(any("May 2027" in m and "which year" in m for m in result["missing"]), result["missing"])

	def test_10_and_11_take_the_next_years_notes_on_this_years_invoices(self):
		"""Final review M11 2: GSTR-9 Tables 10 and 11 take the next year's credit and debit notes (to October) on the
		year's invoices (GSTR-1 9B): from the books, as the filed notes do not say which invoice they are on; debit
		notes increase (10), credit notes reduce (11)."""
		invoice = self.sale(posting_date="2026-11-10")
		self.sale(posting_date="2027-05-10", is_return=1, return_against=invoice.name, qty=-1)
		self.sale(posting_date="2027-06-10", is_debit_note=1, return_against=invoice.name, qty=1, rate=50)
		self.sale(
			posting_date="2027-11-10", is_return=1, return_against=invoice.name, qty=-1
		)  # after October
		next_year = self.sale(posting_date="2027-04-15")
		self.sale(
			posting_date="2027-05-15", is_return=1, return_against=next_year.name, qty=-1
		)  # next year's invoice
		result = self.compute()
		self.assertEqual(self.values(result, "10", "10"), self.heads(50, 0, 4.5, 4.5))
		self.assertEqual(self.values(result, "11", "11"), self.heads(-100, 0, -9, -9))
		self.assertEqual(self.line(result, "11", "11")["source"], "Books")
		self.assertIn("credit notes", self.line(result, "11", "11")["label"])

	def test_10_and_11_none_without_the_next_years_gstr1(self):
		result = self.compute()
		self.assertIsNone(self.line(result, "10", "10")["taxable"])
		self.assertIsNone(self.line(result, "14", "14-payable")["cgst"])

	def test_table_12_is_this_years_credit_reversed_next_year_up_to_october(self):
		bill = self.bill()  # claimed in Nov 2026
		later = self.bill(claimed_in="052027")  # next year's credit
		self.booked("Rule 37", 3, period="052027", reference=bill.name)
		self.booked("Rule 42", 2, period="062027", due_period="032027")
		self.booked("Rule 37", 7, period="052027", reference=later.name)
		self.booked("Rule 43", 1, period="122027", due_period="032027")  # after October
		result = self.compute()
		self.assertEqual(self.values(result, "12", "12"), self.heads(None, 0, 5, 5))
		self.assertEqual(self.line(result, "12", "12")["source"], "Register")
		self.assertEqual(self.values(result, "7", "7A"), self.heads(None))

	def test_table_13_is_8c(self):
		self.bill(claimed_in="052027")
		result = self.compute()
		self.assertEqual(self.values(result, "13", "13"), self.heads(None, 0, 9, 9))

	def test_table_17_from_the_filed_hsn_summary(self):
		for month in range(4, 12):
			self.gstr1(f"{month:02d}2026")
		result = self.compute()
		lines = {line["key"]: line for line in result["tables"]["17"]}
		self.assertEqual(set(lines), {"8471 NOS-NUMBERS @18%", "9983 NA @18%"})
		self.assertEqual(lines["8471 NOS-NUMBERS @18%"]["taxable"], 24000)
		self.assertEqual(lines["8471 NOS-NUMBERS @18%"]["cgst"], 2160)
		self.assertIn("48 NOS-NUMBERS", lines["8471 NOS-NUMBERS @18%"]["label"])
		self.assertEqual(lines["9983 NA @18%"]["igst"], 432)
		self.assertEqual({line["source"] for line in lines.values()}, {"GSTR-1 filed"})

	def test_table_17_from_the_books_when_a_filed_return_is_missing(self):
		self.sale(posting_date="2026-10-10")
		self.gstr1("112026")  # April to October not here
		result = self.compute()
		self.assertEqual(len(result["tables"]["17"]), 1)
		line = result["tables"]["17"][0]
		self.assertEqual((line["source"], line["taxable"], line["cgst"]), ("Books", 100, 9))

	def test_table_18_from_the_purchase_bills(self):
		self.bill(status="Unclaimed")
		result = self.compute()
		self.assertEqual(len(result["tables"]["18"]), 1)
		line = result["tables"]["18"][0]
		self.assertEqual((line["source"], line["taxable"], line["cgst"], line["sgst"]), ("Books", 100, 9, 9))

	def test_every_table_is_there_in_the_forms_order(self):
		result = self.compute()
		self.assertEqual(list(result["tables"]), ["4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "17", "18"])
		for table, lines in result["tables"].items():
			for line in lines:
				self.assertEqual(set(line), LINE_KEYS, f"{table} {line['key']}")
				self.assertTrue(line["source"], f"{table} {line['key']}")


class TestGSTR9C(SalesCreditCase):
	"""Task 4: GSTR-9C Tables 5, 7, 9 and 12, and the lines typed by hand."""

	def setoff(self, amount):
		"""A journal entry setting output CGST off with input CGST (credit used: not ITC booked)."""
		from india_compliance.gst_india.utils import get_gst_accounts_by_type

		inputs = get_gst_accounts_by_type(COMPANY, "Input")
		outputs = get_gst_accounts_by_type(COMPANY, "Output")
		entry = frappe.get_doc(
			{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "posting_date": "2026-11-30",
			 "accounts": [{"account": outputs.cgst_account, "debit_in_account_currency": amount},
						  {"account": inputs.cgst_account, "credit_in_account_currency": amount}]}
		).insert()  # fmt: skip
		entry.submit()
		return entry

	def test_table_5_turnover_per_books_against_gstr9(self):
		self.sale(posting_date="2026-10-10")
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		self.assertEqual(self.line(result, "5", "5A", "gstr9c")["taxable"], 100)
		self.assertEqual(self.line(result, "5", "5A", "gstr9c")["source"], "Books")
		self.assertIsNone(self.line(result, "5", "5A", "gstr9c")["cgst"])
		self.assertEqual(self.line(result, "5", "5Q", "gstr9c")["taxable"], 305055)  # GSTR-9 5N
		self.assertEqual(self.line(result, "5", "5R", "gstr9c")["taxable"], 304955)
		year.set_manual(COMPANY_GSTIN, FY, "5B", {"taxable": 1000})
		year.set_manual(COMPANY_GSTIN, FY, "5H", {"taxable": 200})  # (−): typed as an amount, taken off
		result = year.set_manual(COMPANY_GSTIN, FY, "5M", {"taxable": -50})  # (+/−): typed with its sign
		self.assertEqual(self.line(result, "5", "5P", "gstr9c")["taxable"], 850)
		self.assertEqual(self.line(result, "5", "5R", "gstr9c")["taxable"], 305055 - 850)
		typed = self.line(result, "5", "5B", "gstr9c")
		self.assertEqual((typed["source"], typed["manual"], typed["taxable"]), ("Manual", True, 1000))
		self.assertEqual(self.line(result, "5", "5C", "gstr9c")["manual"], False)

	def test_table_7_taxable_turnover(self):
		self.sale(posting_date="2026-10-10")
		self.gstr1("112026")
		self.gstr3b("112026")
		result = self.compute()
		taxable = {line["key"]: line["taxable"] for line in result["gstr9c"]["7"]}
		self.assertEqual(
			taxable, {"7A": 100, "7B": 0, "7C": 0, "7D": 0, "7E": 100, "7F": 303310, "7G": 303210}
		)

	def test_table_7_buckets_do_not_overlap(self):
		"""Final review M11 10: a supply is in one of 7B (exempt), 7C (zero-rated), 7D (reverse charge) only."""
		from unittest.mock import patch

		from india_compliance.gst_india.utils.tests import create_sales_invoice

		with patch("frappe.enqueue"):
			nil = create_sales_invoice(
				posting_date="2026-10-10", set_posting_time=1, item_code="_Test Nil Rated Item"
			)
		frappe.db.set_value("Sales Invoice", nil.name, "is_reverse_charge", 1)
		result = self.compute()
		taxable = {line["key"]: line["taxable"] for line in result["gstr9c"]["7"]}
		self.assertEqual((taxable["7B"], taxable["7D"], taxable["7E"]), (100, 0, 0))

	def test_table_9_tax_per_rate_against_paid(self):
		self.sale(posting_date="2026-10-10")
		self.bill(is_in_state_rcm=1, is_reverse_charge=1, status="Unclaimed")
		self.gstr3b("112026")
		result = self.compute()
		lines = {line["key"]: line for line in result["gstr9c"]["9"]}
		self.assertEqual(list(lines), ["9E", "9F", "9P", "9Q", "9R"])
		self.assertEqual(self.values(result, "9", "9E", "gstr9c"), self.heads(100, 0, 9, 9))
		self.assertEqual(self.values(result, "9", "9F", "gstr9c"), self.heads(100, 0, 9, 9))
		self.assertEqual(self.values(result, "9", "9P", "gstr9c"), self.heads(200, 0, 18, 18))
		self.assertEqual(self.values(result, "9", "9Q", "gstr9c"), self.heads(None, 180, 900, 900))
		self.assertEqual(self.values(result, "9", "9R", "gstr9c"), self.heads(None, -180, -882, -882))

	def test_one_line_per_rate_whatever_the_price(self):
		"""GGIL smoke: rows grouped by a column named like the item's price ("rate") split one tax rate in many."""
		self.sale(posting_date="2026-10-10")
		self.sale(posting_date="2026-10-11", rate=250)
		result = self.compute()
		self.assertEqual([line["key"] for line in result["gstr9c"]["9"]], ["9E", "9P", "9Q", "9R"])
		self.assertEqual(self.values(result, "9", "9E", "gstr9c"), self.heads(350, 0, 31.5, 31.5))
		self.assertEqual(len(result["tables"]["17"]), 1)
		self.assertEqual(result["tables"]["17"][0]["taxable"], 350)

	def test_table_12_itc_per_books_against_gstr9(self):
		from accounts_intelligence.tests.test_gst_reversal_register import journal

		self.gstr3b("112026")
		self.bill()  # claimed: 6B 9 / 9
		journal(amount=2, posting_date="2026-11-30", submit=True)  # a reversal: credit taken off the books too
		self.setoff(5)  # credit used against output tax: not ITC booked
		result = self.compute()
		self.assertEqual(self.values(result, "12", "12A", "gstr9c"), self.heads(None, 0, 7, 7))
		self.assertEqual(self.values(result, "12", "12E", "gstr9c"), self.heads(None, 0, 7, 7))  # 7J: 9 − 7H 2
		self.assertEqual(self.values(result, "12", "12F", "gstr9c"), self.heads(None))
		result = year.set_manual(COMPANY_GSTIN, FY, "12C", {"cgst": 1, "sgst": 1})
		self.assertEqual(self.values(result, "12", "12D", "gstr9c"), self.heads(None, 0, 6, 6))
		self.assertEqual(self.values(result, "12", "12F", "gstr9c"), self.heads(None, 0, 1, 1))

	def test_table_12a_a_move_into_the_credit_ledger_accounts_changes_nothing(self):
		"""P1-4 (GGIL ACC-JV-2026-05663, 31-03-2026: Input Tax IGST / CGST / SGST moved into "Electronic Credit
		Ledger-<head>-HR"): the GSTIN's credit ledger and unclaimed accounts are books ITC too, the move between them is
		neutral, and the set-off from the credit ledger account (or through a tax payable account) is credit used."""
		from india_compliance.gst_india.utils import get_gst_accounts_by_type

		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import ecl_rows, map_roles, role_row

		self.gstr3b("112026")
		self.bill()  # claimed: 9 / 9
		before = self.values(self.compute(), "12", "12A", "gstr9c")
		self.assertEqual(before, self.heads(None, 0, 9, 9))
		payable = role_row(COMPANY_GSTIN, account_roles.TAX_PAYABLE, "SGST", "S Gst Payable - Gujarat",
						   "Duties and Taxes - _TIRC")  # fmt: skip
		map_roles(*ecl_rows(), payable)
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		ecl = {h: a for a, h in account_roles.accounts(COMPANY_GSTIN, account_roles.CREDIT_LEDGER).items()}
		inputs, outputs = get_gst_accounts_by_type(COMPANY, "Input"), get_gst_accounts_by_type(COMPANY, "Output")

		def journal(posting_date, rows):
			frappe.get_doc(
				{"doctype": "Journal Entry", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
				 "posting_date": posting_date,
				 "accounts": [{"account": a, "debit_in_account_currency": d, "credit_in_account_currency": c}
							  for a, d, c in rows]}
			).submit()  # fmt: skip

		journal("2027-03-31", [(ecl["cgst"], 9, 0), (ecl["sgst"], 9, 0), (inputs.cgst_account, 0, 9),
							   (inputs.sgst_account, 0, 9)])  # fmt: skip
		self.assertEqual(self.values(self.compute(), "12", "12A", "gstr9c"), before)
		journal("2027-03-31", [(outputs.cgst_account, 4, 0), (ecl["cgst"], 0, 4)])  # set-off: credit used
		journal("2027-03-31", [(payable["account"], 3, 0), (ecl["sgst"], 0, 3)])  # set-off through tax payable
		self.assertEqual(self.values(self.compute(), "12", "12A", "gstr9c"), before)

	def test_lines_typed_by_hand_survive_recompute(self):
		self.compute()
		year.set_manual(COMPANY_GSTIN, FY, "8E", {"cgst": 4, "sgst": 4})
		result = self.compute()
		line = self.line(result, "8", "8E")
		self.assertEqual((line["cgst"], line["sgst"], line["manual"], line["source"]), (4, 4, True, "Manual"))
		self.assertEqual(self.values(result, "8", "8K")["cgst"], 4)

	def test_a_figure_must_be_a_finite_number(self):
		"""Final review M11 6."""
		for value in ("nan", "inf", float("-inf")):
			with self.assertRaisesRegex(frappe.ValidationError, "must be a number"):
				year.set_manual(COMPANY_GSTIN, FY, "8E", {"cgst": value})

	def test_only_lines_typed_by_hand_can_be_typed(self):
		self.compute()
		for key in ("4A", "5A", "12A", "6J"):
			with self.assertRaises(frappe.ValidationError):
				year.set_manual(COMPANY_GSTIN, FY, key, {"taxable": 1})
		with self.assertRaises(frappe.ValidationError):
			year.set_manual(COMPANY_GSTIN, FY, "8E", {"cgst": "ten"})
		with self.assertRaises(frappe.ValidationError):
			year.set_manual(COMPANY_GSTIN, FY, "8E", {"rate": 1})
		year.set_manual(COMPANY_GSTIN, FY, "8E", {"cgst": 4})
		result = year.set_manual(COMPANY_GSTIN, FY, "8E", {})  # taken back: nil again
		self.assertEqual((self.line(result, "8", "8E")["manual"], self.line(result, "8", "8E")["cgst"]), (False, 0))

	def test_typing_a_line_of_a_year_never_worked_out_works_it_out(self):
		result = year.set_manual(COMPANY_GSTIN, FY, "6M", {"igst": 3})
		self.assertTrue(result["computed_on"])
		self.assertEqual(self.line(result, "6", "6M")["igst"], 3)


def year_months():
	return [f"{m:02d}2026" for m in range(4, 13)] + [f"{m:02d}2027" for m in range(1, 4)]


class TestChecksAndAPI(SalesCreditCase):
	"""Task 5: Y1 / Y2, the issues registry, the endpoints, the CSV, the March close step, the daily job."""

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def file_year(self, gstr1=True, gstr3b=GSTR3B, gstr2b=False):
		for period in year_months():
			if gstr1:
				self.gstr1(period)
			if gstr3b is not None:
				self.gstr3b(period, data=gstr3b)
			if gstr2b:
				self.gstr2b(period)

	def checks(self, result, code=None):
		return {i["document"]: i for i in result["checks"] if not code or i["code"] == code}

	def test_y1_6j_when_every_gstr3b_table_4_is_here(self):
		self.file_year(gstr1=False)
		self.bill()  # the register has the year's claims (from the start period): it differs from 4(A)
		found = self.checks(self.compute())
		self.assertEqual(set(found), {"6J"})
		item = found["6J"]
		self.assertEqual((item["code"], item["area"], item["severity"], item["section"], item["period"]),
						 ("Y1", "annual", "red", "current", "032027"))  # fmt: skip
		self.assertEqual((item["reference_doctype"], item["reference_name"]), (DOCTYPE, f"{COMPANY_GSTIN}-{FY}"))
		self.assertEqual(item["amounts"], {"igst": -1200, "cgst": -7071, "sgst": -7071, "cess": 0})
		self.assertFalse(item["explained"])

	def test_no_6j_or_12f_on_a_year_the_register_covers_in_part(self):
		"""Final review M11 1: with the start period in the middle of the year the register has nothing for the months
		before it: 6J (register against 4(A)) and 12F (books against GSTR-9 7J) are not judged."""
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "102026")
		self.file_year()
		self.bill(status="Unclaimed")
		result = self.compute(today="2027-12-31")
		self.assertNotIn("6J", self.checks(result))
		self.assertNotIn("12F", self.checks(result))
		self.assertIn("5R", self.checks(result))  # turnover does not come from the register
		self.assertTrue(any("before the start period" in m for m in result["missing"]))
		self.assertEqual(result["tolerance"], 1)

	def test_every_check_has_a_state_and_one_not_made_is_not_known(self):
		"""Round 3, B11: a check that could not be made is "not known" with why, never counted as fine (no issue is not
		"ok"); the March close step is not done while one is not known."""
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "102026")
		self.file_year()
		result = self.compute(today="2027-12-31")
		states = {c["check"]: c for c in result["check_states"]}
		self.assertEqual(set(states), {"6J", "4N-9", "8D", "9", "5R", "12F"})
		for check in ("6J", "12F"):
			self.assertEqual(states[check]["state"], "not known")
			self.assertIn("start period", states[check]["why"])
		self.assertEqual(states["8D"]["state"], "not known")  # GSTR-2B of the year not downloaded
		self.assertIn("GSTR-2B", states["8D"]["why"])
		self.assertEqual((states["4N-9"]["state"], states["4N-9"]["why"]), ("differs", None))
		self.assertTrue(all(c["code"] in ("Y1", "Y2") for c in states.values()))
		from accounts_intelligence.gst.annual import year

		state = year.state(COMPANY_GSTIN, 2026)
		self.assertEqual({c["check"] for c in state["not_known"]}, {"6J", "8D", "12F"})

	def test_no_y1_while_a_return_is_missing(self):
		self.gstr3b("112026")
		self.assertEqual(self.compute()["checks"], [])

	def test_y1_gstr1_tax_against_table_9(self):
		self.file_year()
		found = self.checks(self.compute(), "Y1")
		self.assertIn("4N-9", found)
		# 4N: 12 × (54023.4, 376.2, 376.2); Table 9 payable: 12 × (180, 900, 900)
		self.assertEqual(found["4N-9"]["amounts"], {"igst": 646120.8, "cgst": -6285.6, "sgst": -6285.6, "cess": 0})

	def test_y1_8d_claimed_more_than_gstr2b(self):
		self.file_year(gstr1=False, gstr2b=True)
		self.bill()
		found = self.checks(self.compute(), "Y1")
		self.assertEqual(found["8D"]["amounts"], {"igst": 0, "cgst": -9, "sgst": -9, "cess": 0})

	def test_y1_9_payable_not_paid(self):
		short = copy.deepcopy(GSTR3B)
		short["data"]["tx_pmt"]["pdcash"][0]["cpd"] = 200  # 20 of CGST not paid
		self.file_year(gstr1=False, gstr3b=short)
		found = self.checks(self.compute(), "Y1")
		self.assertEqual(found["9"]["amounts"], {"igst": 0, "cgst": 240, "sgst": 0, "cess": 0})

	def test_y2_turnover_and_itc_once_the_year_is_over(self):
		self.file_year()
		self.bill(status="Unclaimed")  # input tax booked, not claimed: 12A 9 / 9, 12E nil
		self.assertEqual(self.checks(self.compute(), "Y2"), {})  # the year is not over
		found = self.checks(self.compute(today="2027-12-31"), "Y2")
		self.assertEqual(set(found), {"5R", "12F"})
		self.assertIn("5R", found["5R"]["message"])
		self.assertEqual(found["12F"]["amounts"], {"igst": 0, "cgst": -9, "sgst": -9, "cess": 0})
		self.assertEqual(found["12F"]["section"], "current")

	def test_checks_reach_the_issues_list_and_can_be_explained(self):
		from accounts_intelligence.gst import api, issues

		self.file_year(gstr1=False)
		self.compute()
		listed = [i for i in issues.items(COMPANY_GSTIN) if i["area"] == "annual"]
		self.assertEqual([(i["code"], i["document"]) for i in listed], [("Y1", "6J")])
		api.explain("Y1", DOCTYPE, f"{COMPANY_GSTIN}-{FY}", "Other", "4(A) filed at the full GSTR-2B")
		self.assertTrue(self.checks(api.annual(COMPANY_GSTIN, FY))["6J"]["explained"])

	def test_endpoints_and_roles(self):
		from accounts_intelligence.gst import api
		from accounts_intelligence.tests.test_gst_api import _user

		self.gstr1("112026")
		frappe.set_user(_user("ai-gst-clerk@example.com", ["Accounts User"]))
		self.assertIsNone(api.annual(COMPANY_GSTIN, FY)["computed_on"])  # a read never works the year out
		with self.assertRaises(frappe.PermissionError):
			api.annual_recompute(COMPANY_GSTIN, FY)
		with self.assertRaises(frappe.PermissionError):
			api.annual_manual(COMPANY_GSTIN, FY, "8E", json.dumps({"cgst": 1}))
		frappe.set_user("Administrator")
		frappe.set_user(_user("ai-gst-ai-manager@example.com", ["Accounts Intelligence Manager"]))
		with self.assertRaises(frappe.PermissionError):
			api.annual_recompute(COMPANY_GSTIN, FY)
		result = api.annual_manual(COMPANY_GSTIN, FY, "8E", json.dumps({"cgst": 1}))
		self.assertEqual(self.line(result, "8", "8E")["cgst"], 1)
		frappe.set_user("Administrator")
		frappe.set_user(_user("ai-gst-manager@example.com", ["Accounts Manager"]))
		result = api.annual_recompute(COMPANY_GSTIN, FY)
		self.assertEqual(self.line(result, "4", "4B")["taxable"], 1000)
		self.assertEqual(self.line(result, "8", "8E")["cgst"], 1)
		with self.assertRaises(frappe.ValidationError):
			api.annual(COMPANY_GSTIN, "2026")
		with self.assertRaises(frappe.ValidationError):
			api.annual("27AAAAA0000A1Z5", FY)

	def test_csv_download(self):
		from accounts_intelligence.gst import api

		self.gstr1("112026")
		self.compute()
		api.annual_csv(COMPANY_GSTIN, FY)
		self.assertEqual(frappe.response["type"], "download")
		self.assertEqual(frappe.response["filename"], f"GSTR-9 {COMPANY_GSTIN} {FY}.csv")
		content = frappe.response["filecontent"]
		self.assertIn("GSTR-9,4,4B,", content)
		self.assertIn("GSTR-9C,12,12F,", content)
		self.assertIn("Missing,,,The year is not over", content)

	def test_csv_cells_cannot_start_a_formula(self):
		"""Final review M11 7: a text cell starting with = + - @ is prefixed with ' (spreadsheet formula injection);
		numbers stay numbers."""
		from accounts_intelligence.gst import api

		self.gstr1("112026")
		self.compute()
		frappe.db.set_value(
			DOCTYPE, f"{COMPANY_GSTIN}-{FY}", "missing", json.dumps(['=HYPERLINK("x")', "+1", "@a"])
		)
		api.annual_csv(COMPANY_GSTIN, FY)
		content = frappe.response["filecontent"]
		self.assertIn("'=HYPERLINK", content)
		self.assertIn("Missing,,,'+1", content)
		self.assertIn("Missing,,,'@a", content)
		self.assertNotIn(",'-", content)  # a negative figure is not text

	def test_an_old_year_never_worked_out_is_na(self):
		"""Final review M11 5: once a year is outside the daily job's years, its March step stops asking for it."""
		from unittest.mock import patch

		from accounts_intelligence.gst import close

		with patch.object(year, "_today", return_value=frappe.utils.getdate("2028-01-15")):
			step = next(s for s in close.steps(COMPANY_GSTIN, "032027")["steps"] if s["key"] == "annual")
		self.assertEqual(step["state"], "na")
		self.assertIn("never worked out", step["detail"])

	def test_march_close_step(self):
		from accounts_intelligence.gst import close

		keys = [s["key"] for s in close.steps(COMPANY_GSTIN, "112026")["steps"]]
		self.assertNotIn("annual", keys)
		step = next(s for s in close.steps(COMPANY_GSTIN, "032027")["steps"] if s["key"] == "annual")
		self.assertEqual((step["state"], step["count"]), ("todo", 1))  # not worked out yet
		self.assertEqual(step["link"], {"page": "annual", "params": {"gstin": COMPANY_GSTIN, "period": "032027",
																	 "fy": FY}})  # fmt: skip
		self.assertIn("due 31 Dec 2027", step["detail"])
		self.file_year(gstr1=False)
		self.compute()
		step = next(s for s in close.steps(COMPANY_GSTIN, "032027")["steps"] if s["key"] == "annual")
		self.assertEqual((step["state"], step["count"]), ("todo", 1))
		self.assertIn("Y1 6J", step["detail"])
		from accounts_intelligence.gst import api

		api.explain("Y1", DOCTYPE, f"{COMPANY_GSTIN}-{FY}", "Other", "x")
		step = next(s for s in close.steps(COMPANY_GSTIN, "032027")["steps"] if s["key"] == "annual")
		self.assertEqual(step["state"], "na")  # not complete: the year is not over
		self.assertIn("Not final yet", step["detail"])

	def test_years_the_daily_job_works_out(self):
		self.assertEqual(year.years_due("2026-12-12"), [2026])
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042025")
		self.assertEqual(year.years_due("2026-12-12"), [2025, 2026])
		self.assertEqual(year.years_due("2027-01-05"), [2026])
		self.assertEqual(year.years_due("2027-04-01"), [2026, 2027])
