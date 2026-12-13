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
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, returns_checked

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
		returns_checked("2026-12-12 02:00:00")  # the status checked since the due date: Overdue, not "Status not known"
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

	def test_a_filed_link_whose_file_is_gone_is_no_filed_data(self):
		"""Final review M7 10 and GGIL 09AANCR5086K1ZL Jun 2026: a filed GSTR-1 whose attachment's file is gone
		(130 on GGIL) is Filed – no data with D9, before and after it is worked out; not Not computed."""
		import os

		self.sale()
		log = self.gstr1_log(data=self.books())
		os.remove(
			frappe.get_doc(
				"File", {"attached_to_name": log.name, "attached_to_field": "filed"}
			).get_full_path()
		)
		d9 = lambda: [i["period"] for i in missing.items(COMPANY_GSTIN) if i["code"] == "D9"]  # noqa: E731
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD)["status"], "Filed – no data")
		self.assertIn(PERIOD, d9())
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD)["status"], "Filed – no data")
		self.assertIn(PERIOD, d9())
		self.assertIsNone(api.gstr1_detail(COMPANY_GSTIN, PERIOD)["summary_filed"])

	def test_group_status_of_a_filed_link_whose_file_is_gone_matches_the_page(self):
		"""Round 3 (GGIL 09AANCR5086K1ZL Jun 2026): the group sync read Not computed where the page read Filed – no
		data until the period was worked out; both check the file is on disk."""
		import os

		self.sale()
		log = self.gstr1_log(data=self.books())
		os.remove(
			frappe.get_doc("File", {"attached_to_name": log.name, "attached_to_field": "filed"}).get_full_path()
		)
		self.assertEqual(
			gstr1.stored_statuses({(COMPANY_GSTIN, PERIOD)})[(COMPANY_GSTIN, PERIOD)],
			gstr1.row_of(COMPANY_GSTIN, PERIOD)["status"],
		)

	def test_an_unreadable_filed_file_is_no_filed_data(self):
		"""Final review M7 10: a file that cannot be read counts as no filed data once the period is worked out."""
		self.sale()
		log = self.gstr1_log(data=self.books())
		path = frappe.get_doc(
			"File", {"attached_to_name": log.name, "attached_to_field": "filed"}
		).get_full_path()
		with open(path, "wb") as f:
			f.write(b"not gzip")
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, PERIOD)["status"], "Filed – no data")
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD)["status"], "Filed – no data")
		self.assertIn(PERIOD, [i["period"] for i in missing.items(COMPANY_GSTIN) if i["code"] == "D9"])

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
		frappe.db.delete(gstr1.DOCTYPE)  # the submit's stale record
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

	def test_posting_date_moved_marks_the_old_period_stale_too(self):
		"""Round 3 (deferred minor 5): an invoice moved out of a period changes that period's books as well."""
		invoice = self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		name = gstr1.name_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, name, "stale"), 0)
		invoice._doc_before_save = frappe._dict(invoice.as_dict())
		invoice.posting_date = "2026-12-05"
		with patch("frappe.enqueue") as enqueue:
			gstr1.mark_stale(invoice, "on_update_after_submit")
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, name, "stale"), 1)
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, "122026"), "stale"), 1)
		self.assertEqual({c.kwargs["period"] for c in enqueue.call_args_list}, {PERIOD, "122026"})

	def test_first_submit_leaves_a_stale_record(self):
		"""Final review M7 4: a period never worked out gets a stale record at the first submit, so a submit during
		the first compute is not lost; it reads as zero counts until worked out (review 1)."""
		self.sale()  # the job is not run
		name = gstr1.name_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, name, "stale"), 1)

	def test_a_record_without_figures_reads_as_zero_counts(self):
		"""Final review M7 1: a stub record (from the pull or a first submit) has no counts yet: the period row
		gives zeros, never None."""
		frappe.get_doc(
			{
				"doctype": gstr1.DOCTYPE,
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR-1",
				"period": PERIOD,
				"stale": 1,
			}
		).insert(ignore_permissions=True)
		row = gstr1.row_of(COMPANY_GSTIN, PERIOD)
		self.assertEqual(row["counts"], {"mismatch": 0, "missing_in_gstr1": 0, "missing_in_books": 0})

	def test_a_stale_record_reads_not_computed(self):
		"""Final review M7 2: a filed period whose record is stale is not shown as Ties or Differs."""
		self.sale()
		self.gstr1_log(data=copy.deepcopy(self.books()))
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, PERIOD)["status"], "Ties")
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), "stale", 1)
		self.assertEqual(gstr1.row_of(COMPANY_GSTIN, PERIOD)["status"], "Not computed")

	def test_daily_recomputes_filed_data_downloaded_again_and_every_stale_period(self):
		"""Final review M7 2: filed data India Compliance downloaded again after the record was worked out, and
		any stale period (not only the latest two), are worked out again by the daily job."""
		self.sale(posting_date="2026-09-10")
		log = self.gstr1_log("092026", data=copy.deepcopy(self.books("092026")), filing_date="2026-10-10")
		self.assertEqual(gstr1.compute(COMPANY_GSTIN, "092026")["status"], "Ties")
		self.assertNotIn("092026", gstr1.due_for_compute(COMPANY_GSTIN))
		frappe.get_doc("GST Return Log", log.name).update_json_for(
			"filed", copy.deepcopy(self.books("092026"))
		)
		self.assertIn("092026", gstr1.due_for_compute(COMPANY_GSTIN))
		gstr1.compute(COMPANY_GSTIN, "092026")
		self.assertNotIn("092026", gstr1.due_for_compute(COMPANY_GSTIN))
		frappe.db.set_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, "092026"), "stale", 1)
		self.assertIn("092026", gstr1.due_for_compute(COMPANY_GSTIN))

	def test_job_recomputes_now_in_tests(self):
		self.sale()
		self.assertEqual(frappe.db.get_value(gstr1.DOCTYPE, gstr1.name_of(COMPANY_GSTIN, PERIOD), "stale"), 1)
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

	def _version(self, invoice, docstatus, when):
		"""Frappe's Version row of the invoice's docstatus change to docstatus (submit 1, cancel 2) made at when, as a
		site writes it (Frappe writes none while tests run: Document._save ignore_version = frappe.in_test)."""
		data = {"changed": [["posting_time", "10:00:00", "10:00:01"], ["docstatus", docstatus - 1, docstatus]]}
		version = frappe.get_doc(
			{"doctype": "Version", "ref_doctype": "Sales Invoice", "docname": invoice.name,
			 "data": frappe.as_json(data, indent=None, separators=(",", ":"))}
		).insert(ignore_permissions=True)  # fmt: skip
		frappe.db.sql("update `tabVersion` set creation = %s where name = %s", (when, version.name))

	def test_s2_draft_made_before_filing_and_submitted_after(self):
		"""Final review M7 3: what counts is when the invoice was submitted (round 6: its Version row of the submit),
		not when its draft was made."""
		from frappe.utils import add_to_date, now_datetime

		self.gstr1_log(data={}, filing_date=add_days(getdate(), -1))
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)  # the sales block refuses it while on
		late = self.sale()  # submitted today, after November's filing date
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		self._version(late, 1, now_datetime())
		drafted = add_to_date(now_datetime(), days=-3)  # the draft was made before the filing
		frappe.db.sql("update `tabSales Invoice` set creation = %s where name = %s", (drafted, late.name))
		self.assertEqual([i["reference_name"] for i in self.items("S2")], [late.name])

	def test_s2_cancelled_after_filing(self):
		invoice = self.sale()
		self.gstr1_log(data={}, filing_date=add_days(getdate(), 1))  # filed after it was made: fine
		self.assertEqual(self.items("S2"), [])
		frappe.db.set_value("GST Return Log", f"GSTR1-{PERIOD}-{COMPANY_GSTIN}", "filing_date", add_days(getdate(), -1))
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)  # the sales block refuses it while on
		with patch("frappe.enqueue"):
			frappe.get_doc("Sales Invoice", invoice.name).cancel()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		# with no Version row of the cancel, its last change says when
		self.assertEqual([i["reference_name"] for i in self.items("S2")], [invoice.name])
		from frappe.utils import now_datetime

		self._version(invoice, 2, now_datetime())
		self.assertEqual([i["reference_name"] for i in self.items("S2")], [invoice.name])

	def test_s2_not_for_entries_reposted_after_filing(self):
		"""Round 6, G8 noise: a repost (Repost Item Valuation, Repost Accounting Ledger) makes an invoice's GL Entries
		again; an invoice submitted before the filing is not "made after" it because its ledger was rebuilt later."""
		from frappe.utils import add_to_date, now_datetime

		self.gstr1_log(data={}, filing_date=add_days(getdate(), -1))
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		invoice = self.sale()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		before = add_to_date(now_datetime(), days=-3)  # made and submitted before the filing
		frappe.db.sql("update `tabSales Invoice` set creation = %s where name = %s", (before, invoice.name))
		self._version(invoice, 1, before)
		# its GL Entries were made today (the repost), after the filing date; its row was touched today too
		self.assertEqual(self.items("S2"), [])

	def test_s2_not_for_payment_or_other_bumps_after_filing(self):
		"""Round 6, G8 noise: a cancelled invoice whose row is touched after the filing (payment status, outstanding,
		a custom field) was not cancelled after it."""
		from frappe.utils import add_to_date, now_datetime

		invoice = self.sale()
		with patch("frappe.enqueue"):
			frappe.get_doc("Sales Invoice", invoice.name).cancel()
		before = add_to_date(now_datetime(), days=-3)  # made and cancelled before the filing
		frappe.db.sql("update `tabSales Invoice` set creation = %s where name = %s", (before, invoice.name))
		self._version(invoice, 1, before)
		self._version(invoice, 2, before)
		self.gstr1_log(data={}, filing_date=add_days(getdate(), -1))
		frappe.db.sql("update `tabSales Invoice` set modified = %s where name = %s", (now_datetime(), invoice.name))
		self.assertEqual(self.items("S2"), [])

	def test_s4_overdue_and_filed_late(self):
		returns_checked("2026-12-12 02:00:00")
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
		returns_checked("2026-12-12 02:00:00")
		self.sale()
		gstr1.compute(COMPANY_GSTIN, PERIOD)
		rows = api.gstr1_periods(COMPANY_GSTIN)
		self.assertEqual(rows[0]["period"], "122026")
		self.assertEqual(rows[-1]["period"], "042026")
		for row in rows:
			self.assertEqual(set(row), PERIOD_KEYS | {"drill"})  # round 4: drill opens the books and filed totals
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
		returns_checked("2026-12-12 02:00:00")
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
		frappe.db.delete(gstr1.DOCTYPE)  # never worked out (the submits leave a stale record)
		with patch.object(gstr1, "compute") as compute:
			detail = api.gstr1_detail(COMPANY_GSTIN, PERIOD)
		compute.assert_not_called()  # Final review M7 7: opening it does not work it out
		self.assertEqual(set(detail), {"summary_books", "summary_filed", "rows", "tables", "note"})
		self.assertEqual((detail["summary_books"], detail["summary_filed"], detail["rows"], detail["tables"]),
						 ([], None, [], None))  # fmt: skip
		self.assertIn("not worked out", detail["note"])
		row = api.gstr1_recompute(COMPANY_GSTIN, PERIOD)
		self.assertEqual(set(row), PERIOD_KEYS)
		self.assertEqual(row["status"], "Differs")
		self.assertEqual(row["counts"]["missing_in_gstr1"], 1)
		detail = api.gstr1_detail(COMPANY_GSTIN, PERIOD)
		self.assertEqual(detail["rows"][0]["name"], left_out.name)
		self.assertIn("B2B Regular", [r["description"] for r in detail["summary_books"]])
		self.assertIsNone(detail["note"])

	def test_recompute_needs_the_claim_roles(self):
		"""Final review M7 6: working a period out again writes and commits: view rights are not enough."""
		from accounts_intelligence.tests.test_gst_api import _user

		frappe.set_user(_user("ai-gst-viewer@example.com", ["Accounts User"]))
		try:
			with self.assertRaises(frappe.PermissionError):
				api.gstr1_recompute(COMPANY_GSTIN, PERIOD)
		finally:
			frappe.set_user("Administrator")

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
