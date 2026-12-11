"""Tests for GSTR-1 books against the filed return: India Compliance's books computation and reconciliation,
stored per GSTIN and period, the period's status (Not due / Due / Overdue / Filed – no data / Ties / Differs), the
issues S1 (document differs), S2 (books changed after filing), S4 (not filed after its due date, or filed late),
D9 (filed figures not downloaded), and the endpoints."""

import copy
import datetime
import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import api, issues, missing
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

PERIOD = "112026"
NOV = "2026-11-10"
ROW_KEYS = {
	"subcategory", "key", "document_number", "document_date", "customer_gstin", "customer_name", "match_status",
	"differences", "books", "filed", "doctype", "name",
}  # fmt: skip
PERIOD_KEYS = {
	"gstin", "state", "period", "status", "due_date", "filing_date", "books", "filed", "difference", "counts",
	"checked_on",
}  # fmt: skip


class GSTR1TestCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(gstr1.DOCTYPE)
		# the class's rows roll back only at its end: each test starts with no sales of the company GSTIN
		frappe.db.sql(
			"""delete item from `tabSales Invoice Item` item join `tabSales Invoice` invoice on invoice.name = item.parent
			where invoice.company_gstin = %s""",
			COMPANY_GSTIN,
		)
		frappe.db.delete("Sales Invoice", {"company_gstin": COMPANY_GSTIN})

	def tearDown(self):
		# update_json_for writes files to disk: delete them (the rows go with the rollback)
		for name in frappe.get_all(
			"File", filters={"attached_to_doctype": "GST Return Log"}, pluck="name"
		):
			frappe.delete_doc("File", name, force=True, ignore_permissions=True)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def sale(self, posting_date=NOV, **kwargs):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		kwargs.setdefault("is_in_state", 1)
		kwargs.setdefault("set_posting_time", 1)
		with patch("frappe.enqueue"):  # the stale-marking job is tested on its own
			return create_sales_invoice(posting_date=posting_date, **kwargs)

	def gstr1_log(self, period=PERIOD, status="Filed", data=None, filing_date="2026-12-10", preference="Monthly"):
		log = frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "GSTR1", "gstin": COMPANY_GSTIN, "company": COMPANY,
			 "return_period": period, "filing_status": status, "filing_date": filing_date,
			 "filing_preference": preference}
		).insert(ignore_permissions=True)  # fmt: skip
		if data is not None:
			log.update_json_for("filed", data)
		return log

	def books(self, period=PERIOD):
		return gstr1.books_data(COMPANY_GSTIN, period, "Monthly")


class TestGSTR1Compute(GSTR1TestCase):
	def test_books_only_not_due_due_overdue(self):
		self.sale()
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, PERIOD, today="2026-11-20")["status"], "Not due")
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, PERIOD, today="2026-12-05")["status"], "Due")
		result = gstr1.compute(COMPANY_GSTIN, PERIOD, today="2026-12-12")
		self.assertEqual(result["status"], "Overdue")
		self.assertEqual(result["due_date"], datetime.date(2026, 12, 11))
		self.assertEqual(result["books"], {"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertIsNone(result["filed"])
		self.assertIsNone(result["difference"])
		stored = frappe.get_doc(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD))
		self.assertEqual(stored.status, "Overdue")
		self.assertEqual(stored.stale, 0)
		self.assertTrue(stored.checked_on)
		self.assertEqual(json.loads(stored.books)["cgst"], 9)

	def test_filed_identical_ties(self):
		self.sale()
		self.sale(qty=2)
		self.gstr1_log(data=copy.deepcopy(self.books()))
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["status"], "Ties")
		self.assertEqual(result["filed"], {"taxable": 300, "igst": 0, "cgst": 27, "sgst": 27, "cess": 0})
		self.assertEqual(result["difference"], {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})
		self.assertEqual(result["counts"], {"mismatch": 0, "missing_in_gstr1": 0, "missing_in_books": 0})
		self.assertEqual(result["rows"]["rows"], [])
		self.assertEqual(result["filing_date"], datetime.date(2026, 12, 10))

	def test_filed_missing_one_invoice_differs(self):
		kept = self.sale()
		left_out = self.sale()
		filed = self.books()
		del filed["B2B Regular"][left_out.name]
		self.gstr1_log(data=filed)
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["status"], "Differs")
		self.assertEqual(result["counts"]["missing_in_gstr1"], 1)
		self.assertEqual(result["difference"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		row = next(r for r in result["rows"]["rows"] if r["document_number"] == left_out.name)
		self.assertEqual(set(row), ROW_KEYS)
		self.assertEqual(row["match_status"], "Missing in GSTR-1")
		self.assertEqual(row["subcategory"], "B2B Regular")
		self.assertEqual((row["doctype"], row["name"]), ("Sales Invoice", left_out.name))
		self.assertEqual(row["books"], {"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(row["filed"]["cgst"], 0)
		self.assertNotIn(kept.name, [r["document_number"] for r in result["rows"]["rows"]])

	def test_mismatch_and_missing_in_books(self):
		invoice = self.sale()
		filed = self.books()
		filed["B2B Regular"][invoice.name]["total_cgst_amount"] = 10
		ghost = copy.deepcopy(filed["B2B Regular"][invoice.name])
		ghost["document_number"] = "GHOST-1"
		filed["B2B Regular"]["GHOST-1"] = ghost
		self.gstr1_log(data=filed)
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		rows = {r["document_number"]: r for r in result["rows"]["rows"]}
		self.assertEqual(rows[invoice.name]["match_status"], "Mismatch")
		self.assertIn("Total Cgst Amount", rows[invoice.name]["differences"])
		self.assertEqual(rows["GHOST-1"]["match_status"], "Missing in Books")
		self.assertIsNone(rows["GHOST-1"]["doctype"])
		self.assertEqual(result["counts"]["mismatch"], 1)
		self.assertEqual(result["counts"]["missing_in_books"], 1)

	def test_credit_note_missing_in_gstr1(self):
		invoice = self.sale()
		note = self.sale(is_return=1, return_against=invoice.name, qty=-1)
		filed = self.books()
		del filed["Credit/Debit Notes (Registered)"]
		self.gstr1_log(data=filed)
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		row = next(r for r in result["rows"]["rows"] if r["document_number"] == note.name)
		self.assertEqual(row["match_status"], "Missing in GSTR-1")
		self.assertEqual(row["subcategory"], "Credit/Debit Notes (Registered)")
		self.assertEqual(row["books"]["cgst"], -9)
		self.assertEqual((row["doctype"], row["name"]), ("Sales Invoice", note.name))

	def test_filed_without_data_is_filed_no_data_and_d9(self):
		self.sale()
		self.gstr1_log()
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["status"], "Filed – no data")
		self.assertIsNone(result["filed"])
		found = [i for i in missing.items(COMPANY_GSTIN) if i["code"] == "D9"]
		self.assertEqual([i["period"] for i in found], [PERIOD])
		self.assertEqual(found[0]["area"], "data")
		self.gstr1_log("102026", data={})  # filed data downloaded (empty return): no D9
		self.assertNotIn("102026", [i["period"] for i in missing.items(COMPANY_GSTIN) if i["code"] == "D9"])

	def test_filed_file_missing_on_disk_changes_nothing_of_india_compliance(self):
		import os

		self.sale()
		log = self.gstr1_log(data=self.books())
		path = frappe.get_doc("File", {"attached_to_name": log.name, "attached_to_field": "filed"}).get_full_path()
		os.remove(path)
		result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["status"], "Filed – no data")
		self.assertTrue(frappe.db.get_value("GST Return Log", log.name, "filed"))  # India Compliance's link kept

	def test_rows_capped_with_truncated_flag(self):
		self.sale()
		self.sale()
		self.gstr1_log(data={})
		with patch.object(gstr1, "ROW_CAP", 1):
			result = gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertTrue(result["rows"]["truncated"])
		self.assertEqual(len(result["rows"]["rows"]), 1)
		self.assertEqual(result["counts"]["missing_in_gstr1"] >= 2, True)

	def test_amendments_kept_apart_from_the_filed_total(self):
		self.sale()
		filed = self.books()
		filed["summary"] = {}
		self.gstr1_log(data=filed)
		summary = [
			{"description": "B2B, SEZ, DE", "indent": 0, "total_taxable_value": 100, "total_cgst_amount": 9,
			 "total_sgst_amount": 9, "total_igst_amount": 0, "total_cess_amount": 0, "no_of_records": 1},
			{"description": "B2B Regular", "indent": 1, "consider_in_total_taxable_value": True,
			 "consider_in_total_tax": True, "total_taxable_value": 100, "total_cgst_amount": 9,
			 "total_sgst_amount": 9, "total_igst_amount": 0, "total_cess_amount": 0, "no_of_records": 1},
			{"description": "Net Liability from Amendments", "indent": 0, "consider_in_total_taxable_value": True,
			 "consider_in_total_tax": True, "total_taxable_value": 50, "total_cgst_amount": 4.5,
			 "total_sgst_amount": 4.5, "total_igst_amount": 0, "total_cess_amount": 0, "no_of_records": 0},
		]  # fmt: skip
		totals = gstr1.totals(summary)
		self.assertEqual(totals["cgst"], 9)
		self.assertEqual(totals["amendments"]["cgst"], 4.5)

	def test_quarterly_filer_compares_the_quarter(self):
		october = self.sale(posting_date="2026-10-15")
		self.sale()
		self.gstr1_log("122026", status="Not Filed", preference="Quarterly")
		result = gstr1.compute(COMPANY_GSTIN, PERIOD, today="2026-12-12")  # a mid-quarter month means its quarter
		self.assertEqual(result["period"], "122026")
		self.assertEqual(result["books"]["cgst"], 18)  # October and November
		self.assertEqual(result["due_date"], datetime.date(2027, 1, 13))
		self.assertEqual(result["status"], "Not due")
		# no India Compliance log is made for the quarter's first months (read only)
		self.assertFalse(frappe.db.exists("GST Return Log", f"GSTR1-102026-{COMPANY_GSTIN}"))
		self.assertTrue(october.name)

	def test_compute_without_saving(self):
		self.sale()
		result = gstr1.compute(COMPANY_GSTIN, PERIOD, save=False)
		self.assertEqual(result["books"]["cgst"], 9)
		self.assertFalse(frappe.db.exists(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD)))


class TestGSTR1Stale(GSTR1TestCase):
	def test_submit_marks_the_period_stale_and_enqueues(self):
		self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		with patch("frappe.enqueue") as enqueue:
			invoice = create_sales_invoice(posting_date=NOV, is_in_state=1, set_posting_time=1)
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), "stale"), 1)
		kwargs = enqueue.call_args.kwargs
		self.assertEqual((kwargs["gstin"], kwargs["period"]), (COMPANY_GSTIN, PERIOD))
		with patch("frappe.enqueue") as enqueue:
			invoice.cancel()
		self.assertTrue(enqueue.called)

	def test_job_recomputes_now_in_tests(self):
		self.sale()
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), "stale"), None)
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		create_sales_invoice(posting_date=NOV, is_in_state=1, set_posting_time=1)  # enqueued with now=True in tests
		stored = frappe.db.get_value(
			gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), ["stale", "books"], as_dict=True
		)
		self.assertEqual(stored.stale, 0)
		self.assertEqual(json.loads(stored.books)["cgst"], 18)

	def test_not_marked_before_start_or_when_off(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "122026")
		with patch("frappe.enqueue") as enqueue:
			from india_compliance.gst_india.utils.tests import create_sales_invoice

			create_sales_invoice(posting_date=NOV, is_in_state=1, set_posting_time=1)
		self.assertFalse(enqueue.called)
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 0, "gst_start_period": "042026"})
		with patch("frappe.enqueue") as enqueue:
			from india_compliance.gst_india.utils.tests import create_sales_invoice

			create_sales_invoice(posting_date=NOV, is_in_state=1, set_posting_time=1)
		self.assertFalse(enqueue.called)

	def test_daily_computes_stale_never_computed_and_latest_two(self):
		self.sale()
		with patch("frappe.db.commit"), patch.object(gstr1, "compute", wraps=gstr1.compute) as compute:
			gstr1.scheduled_compute()
		done = {c.args[1] for c in compute.call_args_list}
		self.assertIn(PERIOD, done)
		self.assertIn("042026", done)  # never computed
		with patch("frappe.db.commit"), patch.object(gstr1, "compute", wraps=gstr1.compute) as compute:
			gstr1.scheduled_compute()
		again = {c.args[1] for c in compute.call_args_list}
		latest = gstr1.return_periods(COMPANY_GSTIN)[-2:]
		self.assertEqual(again, set(latest))  # computed, fresh: only the latest two again


class TestGSTR1Issues(GSTR1TestCase):
	def items(self, code):
		return [i for i in gstr1.issues(COMPANY_GSTIN) if i["code"] == code]

	def test_s1_per_differing_row(self):
		self.sale()
		left_out = self.sale()
		filed = self.books()
		del filed["B2B Regular"][left_out.name]
		self.gstr1_log(data=filed)
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		found = [i for i in self.items("S1") if i["reference_name"] == left_out.name]
		self.assertEqual(len(found), 1)
		item = found[0]
		self.assertEqual((item["area"], item["severity"], item["section"]), ("sales", "red", "earlier"))
		self.assertEqual(item["reference_doctype"], "Sales Invoice")
		self.assertIn(left_out.name, item["message"])
		self.assertIn("B2B Regular", item["message"])
		self.assertIn("Missing in GSTR-1", item["message"])
		self.assertEqual(item["amounts"]["cgst"], 9)
		self.assertIn(item, [i for i in issues.items(COMPANY_GSTIN) if i["code"] == "S1"])

	def test_s2_document_created_after_filing(self):
		self.gstr1_log(data={}, filing_date=add_days(getdate(), -1))
		self.gstr1_log("102026", data={}, filing_date="2026-11-11")
		# the sales block (block.py) refuses this while GST control is on: S2 finds what got in while it was off
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		late = self.sale()  # created today, after November's filing date
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		found = self.items("S2")
		self.assertEqual([i["reference_name"] for i in found], [late.name])
		self.assertEqual(found[0]["period"], PERIOD)
		self.assertEqual(found[0]["amounts"]["cgst"], 9)

	def test_s2_cancelled_after_filing(self):
		invoice = self.sale()
		self.gstr1_log(data={}, filing_date=add_days(getdate(), 1))  # filed after it was made: fine
		self.assertEqual(self.items("S2"), [])
		frappe.db.set_value("GST Return Log", f"GSTR1-{PERIOD}-{COMPANY_GSTIN}", "filing_date", add_days(getdate(), -1))
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)  # the sales block refuses it while on
		with patch("frappe.enqueue"):
			frappe.get_doc("Sales Invoice", invoice.name).cancel()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		self.assertEqual([i["reference_name"] for i in self.items("S2")], [invoice.name])

	def test_s4_overdue_and_filed_late(self):
		with patch.object(gstr1, "today", return_value=getdate("2026-12-12")):
			overdue = [i for i in self.items("S4") if i["period"] == PERIOD]
			self.assertEqual(len(overdue), 1)
			self.assertEqual(overdue[0]["severity"], "red")
			self.assertIn("11 Dec 2026", overdue[0]["message"])
			self.gstr1_log("102026", data={}, filing_date="2026-11-20")
			late = [i for i in self.items("S4") if i["period"] == "102026"]
			self.assertEqual(late[0]["severity"], "amber")
			self.assertIn("late fee", late[0]["message"])
			self.assertNotIn("122026", [i["period"] for i in self.items("S4")])  # not due yet


class TestGSTR1Api(GSTR1TestCase):
	def test_periods_newest_first_with_contract_shape(self):
		self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		rows = api.gstr1_periods(COMPANY_GSTIN)
		self.assertEqual(rows[0]["period"], "122026")
		self.assertEqual(rows[-1]["period"], "042026")
		for row in rows:
			self.assertEqual(set(row), PERIOD_KEYS)
		november = next(r for r in rows if r["period"] == PERIOD)
		self.assertEqual(november["books"]["cgst"], 9)
		self.assertEqual(november["state"], "Gujarat")
		october = next(r for r in rows if r["period"] == "102026")  # never computed, not filed: by the date
		self.assertEqual(october["status"], "Overdue")
		self.assertIsNone(october["books"])
		self.gstr1_log("092026", data={})  # filed with figures, never compared
		september = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == "092026")
		self.assertEqual(september["status"], "Not computed")
		self.gstr1_log("082026")  # filed without figures
		august = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == "082026")
		self.assertEqual(august["status"], "Filed – no data")

	def test_stored_time_status_moves_on(self):
		self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD, today="2026-12-05")  # stored as Due
		with patch.object(gstr1, "today", return_value=getdate("2026-12-12")):
			row = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == PERIOD)
		self.assertEqual(row["status"], "Overdue")
		self.gstr1_log()  # filed since, without data
		row = next(r for r in api.gstr1_periods(COMPANY_GSTIN) if r["period"] == PERIOD)
		self.assertEqual(row["status"], "Filed – no data")

	def test_detail_and_recompute(self):
		self.sale()
		left_out = self.sale()
		filed = self.books()
		del filed["B2B Regular"][left_out.name]
		self.gstr1_log(data=filed)
		detail = api.gstr1_detail(COMPANY_GSTIN, PERIOD)  # not computed yet: worked out, not stored
		self.assertEqual(set(detail), {"summary_books", "summary_filed", "rows"})
		self.assertFalse(frappe.db.exists(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD)))
		self.assertIn("B2B Regular", [r["description"] for r in detail["summary_books"]])
		self.assertEqual(detail["rows"][0]["document_number"], left_out.name)
		row = api.gstr1_recompute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(set(row), PERIOD_KEYS)
		self.assertEqual(row["status"], "Differs")
		self.assertEqual(row["counts"]["missing_in_gstr1"], 1)
		self.assertEqual(api.gstr1_detail(COMPANY_GSTIN, PERIOD)["rows"][0]["name"], left_out.name)

	def test_endpoints_check_roles_and_gstin(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
			api.gstr1_detail("27AAQCA8719H1ZX", PERIOD)
		with self.assertRaisesRegex(frappe.ValidationError, "is not a period"):
			api.gstr1_detail(COMPANY_GSTIN, "13-2026")
		frappe.set_user("Guest")
		try:
			for call in (
				lambda: api.gstr1_periods(),
				lambda: api.gstr1_detail(COMPANY_GSTIN, PERIOD),
				lambda: api.gstr1_recompute(COMPANY_GSTIN, PERIOD),
			):
				with self.assertRaises(frappe.PermissionError):
					call()
		finally:
			frappe.set_user("Administrator")
