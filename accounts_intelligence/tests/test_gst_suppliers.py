"""Tests for suppliers' compliance (A1–A3): a bill from a GSTIN cancelled on or before its invoice date (A1, red), a bill
older than two months in no GSTR-2A / GSTR-2B document (A2), a supplier period whose GSTR-3B GSTR-2A shows not filed
(A3); A2 / A3 only from GSTR-2A downloaded late enough to tell, and not known (None) while GSTR-2A is off."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, issues
from accounts_intelligence.gst.other import suppliers
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase, log_2a

TODAY = "2026-12-12"
INVOICE = "2026-05-10"


class SupplierCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_download_2a": 1})
		frappe.db.sql("update `tabPurchase Invoice` set ai_itc_status = 'Not claimable' where docstatus = 1")
		for doctype in ("GST Inward Supply", "GSTR Import Log"):
			frappe.db.delete(doctype, {"company_gstin" if doctype == "GST Inward Supply" else "gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTIN", {"name": SUPPLIER_GSTIN})

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		super().tearDown()

	def bill(self, invoice_date=INVOICE, status="Claimed", claimed_in="062026", bill_no=None, **kwargs):
		bill = self.make_pi(posting_date=invoice_date, set_posting_time=1, bill_date=invoice_date,
							**({"bill_no": bill_no} if bill_no else {}), **kwargs)  # fmt: skip
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": status,
															"ai_itc_claimed_in": claimed_in if status == "Claimed" else None})  # fmt: skip
		return self.reload(bill)

	def cancelled(self, on, status="Cancelled"):
		frappe.get_doc({"doctype": "GSTIN", "gstin": SUPPLIER_GSTIN, "status": status, "cancelled_date": on}).insert(
			ignore_permissions=True
		)

	def log(self, period, when):
		log_2a(period, when)

	def from_2a(self, bill=None, **kwargs):
		args = {"company_gstin": COMPANY_GSTIN, "supplier_gstin": SUPPLIER_GSTIN, "classification": "B2B",
				"is_downloaded_from_2a": 1, "sup_return_period": "052026", "bill_date": INVOICE,
				"gstr_3b_filled": 1, **kwargs}  # fmt: skip
		if bill:
			return self.make_inward(bill, **args)
		return self.make_inward(frappe._dict(doctype=None, name=None, bill_no=kwargs.pop("bill_no", "X1"),
											 posting_date=INVOICE), link_doctype=None, link_name=None, **args)  # fmt: skip

	def codes(self, code, today=TODAY):
		return [i for i in suppliers.issues(COMPANY_GSTIN, today) if i["code"] == code]

	def row(self, today=TODAY):
		data = suppliers.view(COMPANY_GSTIN, today)
		return data, next((r for r in data["rows"] if r["supplier_gstin"] == SUPPLIER_GSTIN), None)


class TestSuppliersFinal(SupplierCase):
	def test_a1_without_a_date_is_counted_apart(self):
		"""Final review M10 M1: a GSTIN shown Cancelled with no date is amber (cannot be told), not "cancelled": a1
		counts the red bills only, a1_unknown the others."""
		self.bill()
		self.cancelled(None)
		_data, row = self.row()
		self.assertEqual((row["a1"], row["a1_unknown"]), (0, 1))
		self.assertNotEqual(row["state"], "cancelled")
		frappe.db.set_value("GSTIN", SUPPLIER_GSTIN, "cancelled_date", "2026-01-01")
		_data, row = self.row()
		self.assertEqual((row["a1"], row["a1_unknown"], row["state"]), (1, 0, "cancelled"))


class TestSuppliersRound3(SupplierCase):
	def test_a1_explained_is_counted_apart(self):
		"""Round 3, B6: the Suppliers row counts every A1 bill (a fact of the GSTIN) and says how many are explained;
		close step 4 counts those not explained: a1 + a1_unknown - a1_explained of the period."""
		bill = self.bill()
		self.cancelled(INVOICE)
		_data, row = self.row()
		self.assertEqual((row["a1"], row["a1_unknown"], row["a1_explained"]), (1, 0, 0))
		api.explain("A1", "Purchase Invoice", bill.name, "Accepted risk", "Checked.", COMPANY_GSTIN, "062026")
		_data, row = self.row()
		self.assertEqual((row["a1"], row["a1_unknown"], row["a1_explained"]), (1, 0, 1))
		self.assertEqual(row["open_by_period"], {})
		self.assertEqual(row["bills_by_period"], {"062026": 1})


	def test_rows_carry_the_supplier_name(self):
		"""Round 3, B9: a supplier row names the supplier (the Supplier's name; a supplier seen only on the portal: its
		name on the supplier document)."""
		bill = self.bill()
		_data, row = self.row()
		self.assertEqual(row["supplier_name"], frappe.db.get_value("Supplier", bill.supplier, "supplier_name"))
		frappe.db.delete("Purchase Invoice", {"name": bill.name})
		self.from_2a(supplier_name="Portal Only Traders", gstr_3b_filled=0)
		self.log("052026", "2026-08-01")  # after the supplier's GSTR-3B for May could be due (24 Jul)
		_data, row = self.row()
		self.assertEqual(row["supplier_name"], "Portal Only Traders")


	def test_a_supplier_period_not_judged_is_not_known_never_ok(self):
		"""Round 3, B11: a supplier whose GSTR-3B for a period could not be judged yet (GSTR-2A not downloaded late
		enough) reads "unknown", never "ok"."""
		self.from_2a(gstr_3b_filled=0, sup_return_period="052026")
		self.log("052026", "2026-07-20 10:00:00")  # before 24 July: cannot be told
		_data, row = self.row()
		self.assertEqual((row["gstr3b_not_filed"], row["gstr3b_not_known"], row["state"]), (0, 1, "unknown"))
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "052026"},
							"last_updated_on", "2026-07-25 10:00:00")  # fmt: skip
		_data, row = self.row()
		self.assertEqual((row["gstr3b_not_filed"], row["gstr3b_not_known"], row["state"]), (1, 0, "amber"))
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		data, row = self.row()
		self.assertIsNone(row["gstr3b_not_known"] if row else None)


class TestSuppliers(SupplierCase):
	def test_a1_gstin_cancelled_on_or_before_the_invoice_date(self):
		bill = self.bill()
		self.cancelled(INVOICE)
		[item] = self.codes("A1")
		self.assertEqual((item["area"], item["severity"], item["reference_name"], item["bill"]),
						 ("suppliers", "red", bill.name, bill.name))  # fmt: skip
		self.assertEqual(item["period"], "062026")  # the claim period
		self.assertEqual(item["amounts"]["cgst"], 9)
		self.assertIn("cancelled", item["message"])
		_data, row = self.row()
		self.assertEqual((row["cancelled_on"], row["state"], row["bills"]), (INVOICE, "cancelled", 1))
		self.assertEqual(row["claimed_tax"], 18)
		self.assertIn(bill.name, [i["reference_name"] for i in issues.items(COMPANY_GSTIN) if i["code"] == "A1"])
		# round 2 review, counts b: the row names the GSTR-3B periods of its A1 bills (the close step's link filters by it)
		self.assertEqual(row["periods"], ["062026"])
		self.assertEqual(row["bills_by_period"], {"062026": 1})  # browser QA: the step's bill count of the period

	def test_a_row_without_a1_has_no_periods(self):
		self.bill()
		self.cancelled("2026-05-11")
		_data, row = self.row()
		self.assertEqual(row["periods"], [])
		self.assertEqual(row["bills_by_period"], {})

	def test_cancelled_after_the_invoice_date_is_not_a1(self):
		"""Review Focus 5: a bill dated before the cancellation is a valid tax invoice."""
		self.bill()
		self.cancelled("2026-05-11")
		self.assertEqual(self.codes("A1"), [])
		_data, row = self.row()
		self.assertEqual(row["cancelled_on"], "2026-05-11")
		self.assertNotEqual(row["state"], "cancelled")

	def test_a1_from_the_gstr_2a_cancellation_date_and_not_for_not_claimable(self):
		bill = self.bill(status="Unclaimed")
		self.from_2a(registration_cancel_date="2026-05-01", bill_no="OTHER")
		[item] = self.codes("A1")
		self.assertEqual((item["reference_name"], item["period"]), (bill.name, "052026"))  # unclaimed: posting period
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_status", "Not claimable")
		self.assertEqual(self.codes("A1"), [])

	def test_cancelled_with_no_date_is_amber(self):
		self.bill()
		self.cancelled(None)
		[item] = self.codes("A1")
		self.assertEqual(item["severity"], "amber")
		self.assertIn("date", item["message"])

	def complete_2a(self, *months):
		for month, when in months:
			self.log(month, when)

	def test_a2_bill_in_no_gstr_2a_or_2b_document(self):
		bill = self.bill(bill_no="INV/001")
		self.complete_2a(("052026", "2026-06-20 10:00:00"), ("062026", "2026-07-20 10:00:00"),
						 ("072026", "2026-08-20 10:00:00"))  # fmt: skip
		[item] = self.codes("A2")
		self.assertEqual((item["severity"], item["reference_name"], item["area"]), ("amber", bill.name, "suppliers"))
		_data, row = self.row()
		self.assertEqual((row["not_in_gstr1"], row["state"]), (1, "amber"))
		# a GSTR-2A document of the same supplier and bill number, not linked yet: in GSTR-1
		self.from_2a(bill_no="inv-001")
		self.assertEqual(self.codes("A2"), [])
		self.assertEqual(self.row()[1]["not_in_gstr1"], 0)

	def test_a2_linked_gstr_2b_document_counts(self):
		bill = self.bill()
		self.complete_2a(("052026", "2026-06-20 10:00:00"), ("062026", "2026-07-20 10:00:00"),
						 ("072026", "2026-08-20 10:00:00"))  # fmt: skip
		self.make_inward(bill, company_gstin=COMPANY_GSTIN, is_downloaded_from_2b=1, return_period_2b="052026")
		self.assertEqual(self.codes("A2"), [])

	def test_a2_not_judged_until_gstr_2a_of_three_months_is_complete(self):
		self.bill()
		self.complete_2a(("052026", "2026-06-20 10:00:00"), ("062026", "2026-07-20 10:00:00"),
						 ("072026", "2026-08-10 10:00:00"))  # July downloaded before the 13th of August  # fmt: skip
		self.assertEqual(self.codes("A2"), [])
		_data, row = self.row()
		self.assertEqual((row["not_in_gstr1"], row["not_known"]), (0, 1))
		self.assertEqual(row["state"], "unknown")

	def test_a3_supplier_period_not_filed_from_a_late_enough_download(self):
		bill = self.bill()
		self.from_2a(bill, gstr_3b_filled=0, sup_return_period="052026")
		self.log("052026", "2026-07-20 10:00:00")  # before 24 July: a quarterly supplier's GSTR-3B was not due yet
		self.assertEqual(self.codes("A3"), [])
		frappe.db.set_value("GSTR Import Log", {"gstin": COMPANY_GSTIN, "return_period": "052026"},
							"last_updated_on", "2026-07-25 10:00:00")  # fmt: skip
		[item] = self.codes("A3")
		self.assertEqual((item["severity"], item["period"], item["reference_doctype"]),
						 ("amber", "052026", "GST Inward Supply"))  # fmt: skip
		self.assertEqual(item["amounts"]["cgst"], 9)
		self.assertIn(SUPPLIER_GSTIN, item["message"])
		self.assertEqual(self.row()[1]["gstr3b_not_filed"], 1)
		self.from_2a(gstr_3b_filled=1, sup_return_period="052026", bill_no="X2")  # the supplier filed after all
		self.assertEqual(self.codes("A3"), [])

	def test_gstr_2a_off_leaves_a2_a3_unknown(self):
		"""Review Focus 4: with GSTR-2A off the counts are not known (None), never 0, and A2 / A3 are not raised."""
		bill = self.bill()
		self.from_2a(bill, gstr_3b_filled=0)
		self.complete_2a(("052026", "2026-07-25 10:00:00"), ("062026", "2026-07-25 10:00:00"),
						 ("072026", "2026-08-20 10:00:00"))  # fmt: skip
		frappe.db.set_single_value(gst.SETTINGS, "gst_download_2a", 0)
		data, row = self.row()
		self.assertFalse(data["gstr2a_on"])
		self.assertEqual((row["not_in_gstr1"], row["gstr3b_not_filed"], row["state"]), (None, None, "unknown"))
		self.assertEqual(self.codes("A2") + self.codes("A3"), [])
		self.assertTrue(suppliers.view(COMPANY_GSTIN, TODAY)["source"])

	def test_api_shape_roles_and_explanation(self):
		bill = self.bill()
		self.cancelled(INVOICE)
		data = api.suppliers(COMPANY_GSTIN)
		self.assertEqual(set(data), {"gstr2a_on", "rows", "source"})
		self.assertTrue({"supplier_gstin", "supplier", "bills", "claimed_tax", "cancelled_on", "not_in_gstr1",
						 "gstr3b_not_filed", "state"} <= set(data["rows"][0]))  # fmt: skip
		api.explain("A1", "Purchase Invoice", bill.name, "Accepted risk", "Supplier re-registered.", COMPANY_GSTIN,
					"062026")  # fmt: skip
		[item] = [i for i in issues.items(COMPANY_GSTIN) if i["code"] == "A1"]
		self.assertTrue(item["explained"])
		with self.assertRaises(frappe.ValidationError):
			api.suppliers("29AAACI1681G1ZL")
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.suppliers()
		finally:
			frappe.set_user("Administrator")
