"""Tests for every GSTR-3B table against the books: India Compliance's GSTR 3B Report (3.1, 3.1.1, 3.2, 5), the
register's Table 4, 6.1 tax payable; each table's state, the period's status, the stored books part going stale, the
due date (statutory and set by hand), tables typed by hand, D3 for a table that cannot be read, and L1 and S3."""

import copy
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import due, issues, missing, periods, tieout
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_einvoice import SalesCase

PERIOD = "112026"
NOV = "2026-11-10"
ROW_KEYS = {
	"gstin", "state", "period", "filed", "filing_date", "due_date", "days_late", "status", "tables", "interest",
	"late_fee",
}  # fmt: skip
TABLE_KEYS = {"books", "filed", "difference", "state"}
DUE_KEYS = {"due", "paid", "state", "why"}


def _gstn(values):
	return {"iamt": values.get("igst", 0), "camt": values.get("cgst", 0), "samt": values.get("sgst", 0),
			"csamt": values.get("cess", 0)}  # fmt: skip


def books_return(period=PERIOD, interest=None, late_fee=None, credit=None):
	"""A filed GSTR-3B identical to the books: India Compliance's report, the register's Table 4, tax payable
	paid in cash (or with credit: {credit head: heads used}), interest and late fee as given."""
	report = copy.deepcopy(gstr3b.ic_report(COMPANY_GSTIN, period))
	table4 = tieout.books(COMPANY_GSTIN, period)
	report["itc_elg"] = tieout.to_gstn({"4A": table4["4A"], "4B": table4["4B"], "4C": table4["4C"]})["itc_elg"]
	parsed = gstr3b.books(COMPANY_GSTIN, period)
	owed = parsed["6.1"]["liability"]
	used = {h: 0.0 for h in ("igst", "cgst", "sgst", "cess")}
	for heads in (credit or {}).values():
		for h, v in heads.items():
			used[h] += v
	def used_of(credit_head, tax_head):
		return (credit or {}).get(credit_head, {}).get(tax_head, 0)

	interest, late_fee = interest or {}, late_fee or {}
	report["intr_ltfee"] = {"intr_details": _gstn(interest), "ltfee_details": _gstn(late_fee)}
	other_cash = {h: owed["other"][h] - used[h] for h in used}
	report["tx_pmt"] = {
		"tx_py": [
			{"trans_typ": 30002, **{h: {"tx": owed["other"][h]} for h in used}},
			{"trans_typ": 30003, **{h: {"tx": owed["rcm"][h]} for h in used}},
		],
		"pdcash": [
			{"trans_typ": 30002, "ipd": other_cash["igst"], "cpd": other_cash["cgst"], "spd": other_cash["sgst"],
			 "cspd": other_cash["cess"], "i_intrpd": interest.get("igst", 0), "c_intrpd": interest.get("cgst", 0),
			 "s_intrpd": interest.get("sgst", 0), "cs_intrpd": interest.get("cess", 0),
			 "c_lfeepd": late_fee.get("cgst", 0), "s_lfeepd": late_fee.get("sgst", 0)},
			{"trans_typ": 30003, "ipd": owed["rcm"]["igst"], "cpd": owed["rcm"]["cgst"], "spd": owed["rcm"]["sgst"],
			 "cspd": owed["rcm"]["cess"]},
		],
		# GSTN's key is <tax paid>_pd<credit used>: i_pdc is IGST paid with CGST credit
		"pditc": {
			"i_pdi": used_of("igst", "igst"), "i_pdc": used_of("cgst", "igst"), "i_pds": used_of("sgst", "igst"),
			"c_pdi": used_of("igst", "cgst"), "c_pdc": used_of("cgst", "cgst"),
			"s_pdi": used_of("igst", "sgst"), "s_pds": used_of("sgst", "sgst"),
			"cs_pdcs": used_of("cess", "cess"),
		},
	}  # fmt: skip
	return report


class LiabilityCase(SalesCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(gstr3b.DOCTYPE)
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.set_value("Accounts Intelligence GSTIN Status", COMPANY_GSTIN, "ledger_opening", None)
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)

	def file_3b(self, period=PERIOD, filing_date="2026-12-15", preference="Monthly"):
		return frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA1",
			 "filing_date": filing_date, "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip

	def filed_from_books(self, period=PERIOD, interest=None, late_fee=None, credit=None):
		return books_return(period, interest, late_fee, credit)

	def store(self, data, period=PERIOD):
		tieout.store_filed(COMPANY_GSTIN, period, data)

	def row(self, period=PERIOD):
		return gstr3b.row_of(COMPANY_GSTIN, period)

	def found(self, code, period=PERIOD):
		return [i for i in issues.items(COMPANY_GSTIN) if i["code"] == code and i["period"] == period]


class TestGSTR3B(LiabilityCase):
	def test_identical_books_and_filed_ties(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		row = self.row()
		self.assertTrue(ROW_KEYS <= set(row))
		self.assertEqual(row["status"], "Ties")
		self.assertEqual(set(row["tables"]), set(gstr3b.TABLES))
		for table, value in row["tables"].items():  # 4(D)(2): the books for information, its reference is GSTR-2B
			self.assertEqual(set(value) & TABLE_KEYS, TABLE_KEYS, table)
			self.assertEqual(value["state"], "na" if table in gstr3b.INFO_ROWS else "ties", table)
		self.assertEqual(row["tables"]["3.1a"]["books"]["cgst"], 9)
		self.assertEqual(row["tables"]["3.1a"]["books"]["taxable"], 100)
		self.assertEqual(row["tables"]["6.1"]["filed"]["sgst"], 9)
		self.assertEqual((row["filed"], row["filing_date"], row["due_date"], row["days_late"]),
						 (True, "2026-12-15", "2026-12-20", 0))  # fmt: skip
		for key in ("interest", "late_fee"):
			self.assertEqual(set(row[key]), DUE_KEYS)
			self.assertEqual(row[key]["state"], "na")
		self.assertEqual(self.found("L1") + self.found("S3"), [])

	def test_reading_works_out_only_the_requested_period(self):
		"""Final review M8 4: a read does not work out India Compliance's report for every stale period (27 a page
		on GGIL): the list shows them not worked out yet and one deduplicated job works them out; a period asked
		for is worked out."""
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		self.file_3b("102026", filing_date="2026-11-20")
		self.store(self.filed_from_books("102026"), "102026")
		with (
			patch.object(gstr3b, "ic_report", wraps=gstr3b.ic_report) as report,
			patch("frappe.enqueue") as enqueue,
			patch.dict(frappe.flags, {"in_test": False}),  # the job is enqueued, not run at once as in tests
		):
			rows = {r["period"]: r for r in gstr3b.periods_list(COMPANY_GSTIN)}
			self.assertEqual(enqueue.call_count, 1)  # one job for the GSTIN's two periods
			gstr3b.issues(COMPANY_GSTIN)
		report.assert_not_called()
		self.assertEqual((rows[PERIOD]["status"], rows[PERIOD]["tables"]), ("Not worked out yet", {}))
		self.assertEqual(rows["102026"]["status"], "Not worked out yet")
		self.assertEqual(enqueue.call_args.kwargs["job_id"], f"ai-gstr3b-stale-{COMPANY_GSTIN}")
		self.assertTrue(enqueue.call_args.kwargs["deduplicate"])  # RQ keeps one across reads
		with patch.object(gstr3b, "ic_report", wraps=gstr3b.ic_report) as report, patch("frappe.enqueue"):
			self.assertEqual(self.row()["status"], "Ties")
		self.assertEqual(report.call_count, 1)  # the requested period only
		gstr3b.compute_stale(COMPANY_GSTIN)
		self.assertEqual(
			{r["period"]: r["status"] for r in gstr3b.periods_list(COMPANY_GSTIN)}["102026"], "Ties"
		)

	def test_3_1a_igst_off_by_100_is_l1(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data["sup_details"]["osup_det"]["iamt"] += 100
		self.store(data)
		row = self.row()
		self.assertEqual(row["status"], "Differs")
		self.assertEqual(row["tables"]["3.1a"]["state"], "differs")
		self.assertEqual(row["tables"]["3.1a"]["difference"]["igst"], 100)
		self.assertEqual(row["tables"]["3.1b"]["state"], "ties")
		[item] = self.found("L1")
		self.assertEqual((item["area"], item["severity"], item["section"]), ("liability", "red", "earlier"))
		self.assertEqual(item["amounts"]["igst"], 100)
		self.assertEqual(item["table"], "3.1a")
		self.assertEqual((item["reference_doctype"], item["reference_name"]),
						 (gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, PERIOD)))  # fmt: skip
		self.assertIn("3.1(a)", item["message"])

	def test_lines_of_opposite_sign_do_not_hide_each_other(self):
		self.file_3b()
		data = self.filed_from_books()
		data["inter_sup"]["unreg_details"] = [{"pos": "27", "txval": 100, "iamt": 18}]
		data["inter_sup"]["comp_details"] = [{"pos": "27", "txval": -100, "iamt": -18}]
		self.store(data)
		table = self.row()["tables"]["3.2"]
		self.assertEqual(table["state"], "differs")
		self.assertEqual(table["difference"]["igst"], 0)
		[item] = self.found("L1")
		self.assertEqual(item["amounts"]["igst"], 36)  # gross, never netted

	def test_s3_gstr1_filed_tax_differs_from_3_1(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		record = frappe.get_doc(gstr3b.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD))  # made stale by the sale
		record.update({"status": "Ties", "stale": 0,
					   "filed": frappe.as_json({"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0})})
		record.save(ignore_permissions=True)
		self.assertEqual(self.found("S3"), [])
		record.filed = frappe.as_json({"taxable": 100, "igst": 0, "cgst": 109, "sgst": 9, "cess": 0})
		record.save(ignore_permissions=True)
		[item] = self.found("S3")
		self.assertEqual((item["area"], item["section"]), ("liability", "earlier"))
		self.assertEqual(item["amounts"]["cgst"], -100)
		record.filed = frappe.as_json(
			{"taxable": 100, "igst": 0, "cgst": 109, "sgst": 9, "cess": 0,
			 "amendments": {"taxable": 0, "igst": 0, "cgst": -100, "sgst": 0, "cess": 0}}
		)  # fmt: skip
		record.save(ignore_permissions=True)
		self.assertEqual(self.found("S3"), [])  # GSTR-1's amendments are part of 3.1

	def test_without_6_1_partly_unreadable_and_d3_for_6_1_only(self):
		self.sale(posting_date=NOV)
		self.file_3b(filing_date="2026-12-30")
		data = self.filed_from_books(late_fee={"cgst": 250, "sgst": 250})  # 10 days at ₹25, paid in 5.1
		data.pop("tx_pmt")
		self.store(data)
		row = self.row()
		self.assertEqual(row["status"], "Partly unreadable")
		self.assertEqual(row["tables"]["6.1"]["state"], "unreadable")
		self.assertIsNone(row["tables"]["6.1"]["filed"])
		self.assertEqual(row["tables"]["3.1a"]["state"], "ties")
		self.assertEqual(row["days_late"], 10)
		self.assertEqual(row["interest"]["state"], "cannot compute")
		self.assertIsNone(row["interest"]["due"])
		self.assertIn("6.1", row["interest"]["why"])
		d3 = [i for i in missing.items(COMPANY_GSTIN, today="2027-01-25") if i["code"] == "D3" and i["period"] == PERIOD]
		self.assertEqual(len(d3), 1)
		self.assertIn("table 6.1 could", d3[0]["message"])
		self.assertEqual(self.found("L3"), [])

	def test_awaiting_and_not_filed(self):
		from accounts_intelligence.tests.gst_helpers import returns_checked

		returns_checked("2026-12-01 02:00:00")  # checked since October's due date: Not filed, days late
		self.file_3b()
		row = self.row()
		self.assertEqual(row["status"], "Awaiting filed data")
		self.assertIsNone(row["interest"])
		unfiled = self.row("102026")
		self.assertEqual((unfiled["status"], unfiled["filed"], unfiled["tables"]), ("Not filed", False, {}))
		self.assertEqual(unfiled["due_date"], "2026-11-20")
		self.assertEqual(unfiled["days_late"], (frappe.utils.getdate() - frappe.utils.getdate("2026-11-20")).days)
		listed = gstr3b.periods_list(COMPANY_GSTIN)
		self.assertEqual(listed[0]["period"], periods.period_of(frappe.utils.getdate()))
		self.assertEqual(listed[-1]["period"], "042026")
		self.assertEqual(len(listed), len(gstr3b.return_periods(COMPANY_GSTIN)))

	def test_quarterly_filer_books_for_the_quarter_and_due_22nd(self):
		self.sale(posting_date="2026-10-10")
		self.sale(posting_date="2026-12-01")
		self.file_3b(period="122026", filing_date="2027-01-20", preference="Quarterly")
		self.assertEqual(due.gstr3b(COMPANY_GSTIN, "122026").isoformat(), "2027-01-22")  # Gujarat: category X
		self.assertEqual(due.gstr3b(COMPANY_GSTIN, "112026").isoformat(), "2027-01-22")  # a month of the quarter
		with patch.object(periods, "is_quarterly", return_value=True):
			self.assertEqual(due.gstr3b("07AAQCA8719H1ZC", "122026").isoformat(), "2027-01-24")  # Delhi: Y
		self.store(self.filed_from_books(period="122026"), period="122026")
		row = self.row("122026")
		self.assertEqual(row["tables"]["3.1a"]["books"]["cgst"], 18)
		self.assertEqual(row["status"], "Ties")

	def test_due_date_set_by_hand(self):
		self.sale(posting_date=NOV)
		self.file_3b(filing_date="2026-12-28")
		self.store(self.filed_from_books(late_fee={"cgst": 200, "sgst": 200}))
		self.assertEqual(self.row()["days_late"], 8)
		due.set_override(COMPANY_GSTIN, "GSTR-3B", PERIOD, "2026-12-31")
		row = self.row()
		self.assertEqual((row["due_date"], row["days_late"], row["late_fee"]["state"]), ("2026-12-31", 0, "na"))
		due.set_override(COMPANY_GSTIN, "GSTR-3B", PERIOD, None)
		self.assertEqual(self.row()["due_date"], "2026-12-20")
		due.set_override(COMPANY_GSTIN, "GSTR-1", PERIOD, "2026-12-15")
		self.assertEqual(gstr1.due_date(COMPANY_GSTIN, PERIOD).isoformat(), "2026-12-15")
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD)["due_date"], "2026-12-15")
		with self.assertRaises(frappe.ValidationError):
			due.set_override(COMPANY_GSTIN, "GSTR-9", PERIOD, "2026-12-15")
		with self.assertRaises(frappe.ValidationError):
			due.set_override(COMPANY_GSTIN, "GSTR-3B", PERIOD, "2026-11-15")

	def test_stored_books_go_stale_and_are_worked_out_again(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		gstr3b.compute(COMPANY_GSTIN, PERIOD)
		name = gstr3b.name_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, ["stale", "status"]), (0, "Ties"))
		self.sale(posting_date=NOV)  # the job is not run (enqueue patched): the record stays stale
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, "stale"), 1)
		row = self.row()  # worked out when read
		self.assertEqual(row["tables"]["3.1a"]["books"]["cgst"], 18)
		self.assertEqual(row["status"], "Differs")
		gstr3b.compute_job(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, ["stale", "status"]), (0, "Differs"))
		self.assertIn(PERIOD, gstr3b.due_for_compute(COMPANY_GSTIN))  # the latest filed

	def test_posting_date_moved_out_of_a_filed_period_marks_it_stale(self):
		"""Round 3 (deferred minor 5): the old period of an invoice whose posting date moved is stale too."""
		from unittest.mock import patch

		invoice = self.sale(posting_date=NOV)
		self.file_3b()
		self.store(self.filed_from_books())
		gstr3b.compute(COMPANY_GSTIN, PERIOD)
		name = gstr3b.name_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, "stale"), 0)
		invoice._doc_before_save = frappe._dict(invoice.as_dict())
		invoice.posting_date = "2026-12-05"
		with patch("frappe.enqueue"):
			gstr3b.mark_stale(invoice, "on_update_after_submit")
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, "stale"), 1)

	def test_job_runs_now_in_tests_on_submit(self):
		self.file_3b()
		self.store(self.filed_from_books())
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		create_sales_invoice(posting_date=NOV, set_posting_time=1, is_in_state=1)
		name = gstr3b.name_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, "stale"), 0)
		self.assertEqual(frappe.db.get_value(gstr3b.DOCTYPE, name, "status"), "Differs")

	def test_not_marked_when_off_or_period_open(self):
		self.sale(posting_date=NOV)
		self.assertFalse(frappe.db.exists(gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, PERIOD)))
		self.file_3b()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.sale(posting_date=NOV)
		self.assertFalse(frappe.db.exists(gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, PERIOD)))

	def test_hand_tables_fill_what_the_portal_could_not_give(self):
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		payment = data.pop("tx_pmt")
		self.store(data)
		with self.assertRaisesRegex(frappe.ValidationError, "came from the portal"):
			gstr3b.set_hand_tables(COMPANY_GSTIN, PERIOD, {"5.1": {"interest": {}, "late_fee": {}}})
		with self.assertRaisesRegex(frappe.ValidationError, "must be a number"):
			gstr3b.set_hand_tables(COMPANY_GSTIN, PERIOD, {"6.1": {"cash": {"tax": {"cgst": "x"}}}})
		with self.assertRaisesRegex(frappe.ValidationError, "5.1 and 6.1"):
			gstr3b.set_hand_tables(COMPANY_GSTIN, PERIOD, {"3.1a": {}})
		owed = {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0}
		row = gstr3b.set_hand_tables(
			COMPANY_GSTIN, PERIOD,
			{"6.1": {"liability": {"other": owed, "rcm": {}}, "cash": {"tax": owed}, "itc": {}}},
		)  # fmt: skip
		self.assertEqual(row["tables"]["6.1"]["state"], "ties")
		self.assertEqual(row["status"], "Ties")
		self.assertEqual([i for i in missing.items(COMPANY_GSTIN, today="2027-01-25") if i["code"] == "D3"], [])
		self.assertTrue(payment)

	def test_hand_typed_6_1_credit_is_credit_head_then_the_tax_it_paid(self):
		"""6.1 typed by hand: itc is {credit head: {head of the tax it paid}}, as read from the portal; a cell the
		return cannot have (CGST credit for SGST tax, SGST credit for CGST tax, cess with any other) is refused."""
		self.sale(posting_date=NOV)
		self.file_3b()
		data = self.filed_from_books()
		data.pop("tx_pmt")
		self.store(data)
		owed = {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0}
		for credit, tax in (("cgst", "sgst"), ("sgst", "cgst"), ("cess", "igst"), ("igst", "cess")):
			typed = {"liability": {"other": owed, "rcm": {}}, "cash": {"tax": owed}, "itc": {credit: {tax: 1}}}
			with self.assertRaisesRegex(frappe.ValidationError, "section 49"):
				gstr3b.set_hand_tables(COMPANY_GSTIN, PERIOD, {"6.1": typed})
		typed = {"liability": {"other": owed, "rcm": {}}, "cash": {"tax": {"cgst": 4, "sgst": 9}},
				 "itc": {"igst": {"cgst": 5}}}  # fmt: skip
		gstr3b.set_hand_tables(COMPANY_GSTIN, PERIOD, {"6.1": typed})
		hand = gstr3b._json(frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, PERIOD), "hand_tables"))
		self.assertEqual(hand["6.1"]["itc"]["igst"], {"igst": 0, "cgst": 5, "sgst": 0, "cess": 0})

	def test_table_4_typed_by_hand_lists_the_other_tables_as_d3(self):
		self.file_3b()
		tieout.set_filed_figures(COMPANY_GSTIN, PERIOD, {"4A": {}, "4B": {}})
		row = self.row()
		self.assertEqual(row["tables"]["4C"]["state"], "ties")
		self.assertEqual(row["tables"]["3.1a"]["state"], "unreadable")
		self.assertEqual(row["status"], "Partly unreadable")
		[d3] = [i for i in missing.items(COMPANY_GSTIN, today="2027-01-25") if i["code"] == "D3" and i["period"] == PERIOD]
		self.assertIn("3.1a", d3["message"])
		self.assertNotIn(" 4,", d3["message"])
