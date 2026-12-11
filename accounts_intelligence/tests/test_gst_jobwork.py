"""Tests for job work (J1–J3): goods sent to a job worker on a challan (India Compliance's ITC-04 Table 4) against what came
back (Table 5A, matched through the receipts' original document references and item code), the one-year (inputs) and
three-year (capital goods) limits of section 143 with a deemed supply on the day sent, and the ITC-04 returns of each
GSTIN marked filed."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api
from accounts_intelligence.gst.other import itc04
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase

TODAY = "2026-12-12"
INPUT = "_Test Extra Item 1"
CAPITAL = "_Test Asset Movement Fixed Asset"
OTHER_GSTIN = "24AAQCA8719H2ZB"  # another registration of the company (India Compliance's test ISD address)
WORKER = "_Test Registered Supplier"


class JobworkCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026",
												  "gst_aato_band": "Above 10 Cr"})  # fmt: skip
		for doctype in ("Stock Entry", "Subcontracting Receipt"):
			frappe.db.sql(f"update `tab{doctype}` set docstatus = 2 where company = %s and docstatus = 1", COMPANY)
		frappe.db.delete("Accounts Intelligence GST Return", {"return_type": "ITC-04"})

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", "")
		super().tearDown()

	def _insert(self, doctype, values, children):
		doc = frappe.get_doc({"doctype": doctype, "name": frappe.generate_hash(length=10), "company": COMPANY,
							  "docstatus": 1, **values})  # fmt: skip
		doc.db_insert()
		for field, child_doctype, rows in children:
			for idx, row in enumerate(rows, 1):
				frappe.get_doc({"doctype": child_doctype, "parent": doc.name, "parenttype": doctype, "parentfield": field,
								"idx": idx, "name": frappe.generate_hash(length=10), **row}).db_insert()  # fmt: skip
		return doc

	def challan(self, sent_on, item=INPUT, qty=10, gstin=COMPANY_GSTIN):
		return self._insert(
			"Stock Entry",
			{"purpose": "Send to Subcontractor", "stock_entry_type": "Send to Subcontractor", "posting_date": sent_on,
			 "supplier": WORKER, "bill_from_gstin": gstin, "bill_to_gstin": SUPPLIER_GSTIN, "is_return": 0},
			[("items", "Stock Entry Detail", [{"item_code": item, "qty": qty, "taxable_value": 1000, "cgst_rate": 9,
												 "sgst_rate": 9, "igst_rate": 0}])],
		)  # fmt: skip

	def returned(self, on, challans, item=INPUT, qty=4, gstin=COMPANY_GSTIN):
		"""Inputs sent back unprocessed: a Material Transfer return referencing the challans."""
		return self._insert(
			"Stock Entry",
			{"purpose": "Material Transfer", "stock_entry_type": "Material Transfer", "posting_date": on,
			 "supplier": WORKER, "bill_from_gstin": gstin, "bill_to_gstin": SUPPLIER_GSTIN, "is_return": 1},
			[("items", "Stock Entry Detail", [{"item_code": item, "qty": qty}]),
			 ("doc_references", "Dynamic Link", [{"link_doctype": "Stock Entry", "link_name": c.name} for c in challans])],
		)  # fmt: skip

	def received(self, on, challans, consumed=3, item=INPUT, references=True):
		"""Goods made from the inputs received: a Subcontracting Receipt consuming them."""
		children = [("items", "Subcontracting Receipt Item", [{"item_code": "_Test FG Item", "qty": 1}]),
					("supplied_items", "Subcontracting Receipt Supplied Item",
					 [{"main_item_code": "_Test FG Item", "rm_item_code": item, "consumed_qty": consumed}])]  # fmt: skip
		if references:
			children.append(("doc_references", "Dynamic Link",
							 [{"link_doctype": "Stock Entry", "link_name": c.name} for c in challans]))  # fmt: skip
		return self._insert(
			"Subcontracting Receipt",
			{"posting_date": on, "supplier": WORKER, "company_gstin": COMPANY_GSTIN, "supplier_gstin": SUPPLIER_GSTIN,
			 "is_return": 0},
			children,
		)  # fmt: skip

	def line(self, challan, today=TODAY):
		return next(c for c in itc04.view(COMPANY_GSTIN, today)["challans"] if c["name"] == challan.name)

	def codes(self, code, today=TODAY):
		return [i for i in itc04.issues(COMPANY_GSTIN, today) if i["code"] == code]


class TestJobworkFinal(JobworkCase):
	def test_a_subcontracting_receipt_return_is_a_challan_of_what_was_sent(self):
		"""Final review M10 I1: India Compliance's Table 4 gives a Subcontracting Receipt return (goods sent back to the
		job worker) negative quantities and value (its export applies abs): it is judged on what was sent."""
		sent_back = self._insert(
			"Subcontracting Receipt",
			{"posting_date": "2025-11-01", "supplier": WORKER, "company_gstin": COMPANY_GSTIN,
			 "supplier_gstin": SUPPLIER_GSTIN, "is_return": 1},
			[("items", "Subcontracting Receipt Item", [{"item_code": INPUT, "qty": -10, "taxable_value": -1000,
														 "cgst_rate": 9, "sgst_rate": 9, "igst_rate": 0}])],
		)  # fmt: skip
		line = self.line(sent_back)
		self.assertEqual((line["doctype"], line["qty_sent"], line["qty_open"], line["state"]),
						 ("Subcontracting Receipt", 10, 10, "overdue"))  # fmt: skip
		[item] = self.codes("J1")
		self.assertEqual((item["reference_name"], item["amounts"]["cgst"]), (sent_back.name, 90))

	def test_a_rework_receipt_is_counted_once(self):
		"""Final review M10 M6: a receipt of goods reworked (the item received is the item sent) that also lists what
		it consumed counts the consumed rows only, not both."""
		challan = self.challan("2026-06-01")
		self._insert(
			"Subcontracting Receipt",
			{"posting_date": "2026-07-01", "supplier": WORKER, "company_gstin": COMPANY_GSTIN,
			 "supplier_gstin": SUPPLIER_GSTIN, "is_return": 0},
			[("items", "Subcontracting Receipt Item", [{"item_code": INPUT, "qty": 3}]),
			 ("supplied_items", "Subcontracting Receipt Supplied Item",
			  [{"main_item_code": INPUT, "rm_item_code": INPUT, "consumed_qty": 3}]),
			 ("doc_references", "Dynamic Link", [{"link_doctype": "Stock Entry", "link_name": challan.name}])],
		)  # fmt: skip
		self.assertEqual(self.line(challan)["qty_back"], 3)


class TestJobwork(JobworkCase):
	def test_no_job_work_is_not_applicable(self):
		"""Review Focus 3."""
		self.assertEqual(itc04.view(COMPANY_GSTIN, TODAY), {"challans": [], "itc04": []})
		self.assertEqual(itc04.issues(COMPANY_GSTIN, TODAY), [])

	def test_partial_returns_over_several_receipts(self):
		"""Review Focus 1: a return of inputs and a receipt consuming them, each part of the challan."""
		challan = self.challan("2025-11-01")
		self.returned("2026-01-10", [challan], qty=4)
		self.received("2026-03-01", [challan], consumed=3)
		line = self.line(challan)
		self.assertEqual((line["qty_sent"], line["qty_back"], line["qty_open"]), (10, 7, 3))
		self.assertEqual((line["doctype"], line["gstin"], line["job_worker"], line["sent_on"]),
						 ("Stock Entry", COMPANY_GSTIN, WORKER, "2025-11-01"))  # fmt: skip
		self.assertEqual((line["limit_date"], line["state"], bool(line["capital_goods"])), ("2026-11-01", "overdue", False))
		[item] = self.codes("J1")
		self.assertEqual((item["area"], item["severity"], item["reference_name"]), ("jobwork", "red", challan.name))
		self.assertIn("deemed", item["message"])
		self.assertIn("01 Nov 2025", item["message"])
		self.assertEqual((item["amounts"]["cgst"], item["amounts"]["sgst"]), (27, 27))  # 3 of 10 at 1000, 9% + 9%
		self.received("2026-06-01", [challan], consumed=3)
		self.assertEqual(self.line(challan)["state"], "closed")
		self.assertEqual(self.codes("J1"), [])

	def test_a_return_after_the_limit_is_still_a_deemed_supply(self):
		challan = self.challan("2025-06-01")
		self.returned("2026-07-01", [challan], qty=10)
		line = self.line(challan)
		self.assertEqual((line["qty_open"], line["state"]), (0, "overdue"))
		[item] = self.codes("J1")
		self.assertIn("after", item["message"])

	def test_a_limit_before_the_start_period_is_listed_not_judged(self):
		challan = self.challan("2024-06-01")
		self.assertEqual(self.line(challan)["state"], "overdue")
		self.assertEqual(self.codes("J1"), [])

	def test_within_the_limit_open_then_amber_in_its_last_30_days(self):
		challan = self.challan("2025-12-20")
		self.assertEqual(self.line(challan, "2026-10-01")["state"], "open")
		self.assertEqual(self.codes("J1", "2026-10-01"), [])
		[item] = self.codes("J1")
		self.assertEqual((item["severity"], self.line(challan)["limit_date"]), ("amber", "2026-12-20"))

	def test_capital_goods_have_three_years(self):
		challan = self.challan("2024-03-10", item=CAPITAL, qty=1)
		line = self.line(challan)
		self.assertEqual((bool(line["capital_goods"]), line["limit_date"], line["state"]), (True, "2027-03-10", "open"))
		self.assertEqual(self.codes("J2"), [])
		self.assertEqual(self.codes("J2", "2027-02-10")[0]["severity"], "amber")
		[item] = self.codes("J2", "2027-03-11")
		self.assertEqual(item["severity"], "red")

	def test_a_return_to_another_gstin_does_not_close_the_challan(self):
		"""Review Focus 1: goods received on another registration of the company are not back to the one that sent them."""
		challan = self.challan("2025-11-01")
		self.returned("2026-01-10", [challan], qty=10, gstin=OTHER_GSTIN)
		self.assertEqual(self.line(challan)["qty_open"], 10)

	def test_a_receipt_without_references_is_matched_to_the_oldest_challan_of_the_job_worker(self):
		first, second = self.challan("2025-11-01", qty=5), self.challan("2025-12-01", qty=5)
		self.received("2026-02-01", [], consumed=7, references=False)
		self.assertEqual((self.line(first)["qty_open"], self.line(second)["qty_open"]), (0, 3))

	def test_itc04_half_yearly_marked_filed(self):
		challan = self.challan("2026-05-10")
		[period] = itc04.view(COMPANY_GSTIN, TODAY)["itc04"]
		self.assertEqual((period["period"], period["movements"], period["filed"], period["due_date"], period["gstin"]),
						 ("H1 2026-27", 1, False, "2026-10-25", COMPANY_GSTIN))  # fmt: skip
		[item] = self.codes("J3")
		self.assertEqual((item["severity"], item["period"], item["reference_name"]), ("red", "102026", challan.name))
		api.mark_itc04_filed(COMPANY_GSTIN, "H1 2026-27", 1)
		self.assertTrue(itc04.view(COMPANY_GSTIN, TODAY)["itc04"][0]["filed"])
		self.assertEqual(self.codes("J3"), [])
		api.mark_itc04_filed(COMPANY_GSTIN, "H1 2026-27", "0")
		self.assertEqual(len(self.codes("J3")), 1)
		self.assertEqual(self.codes("J3", "2026-10-25"), [])  # due that day

	def test_itc04_annual_up_to_five_crore_and_half_yearly_when_not_known(self):
		self.challan("2026-05-10")
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", "1.5 Cr to 5 Cr")
		[period] = itc04.view(COMPANY_GSTIN, TODAY)["itc04"]
		self.assertEqual((period["period"], period["due_date"]), ("2026-27", "2027-04-25"))
		self.assertEqual(self.codes("J3"), [])
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", "")
		[period] = itc04.view(COMPANY_GSTIN, TODAY)["itc04"]
		self.assertEqual(period["period"], "H1 2026-27")
		self.assertIn("not set", period["basis"])
		self.assertIn("not set", self.codes("J3")[0]["message"])

	def test_mark_refuses_a_period_that_is_not_one_and_needs_roles(self):
		with self.assertRaises(frappe.ValidationError):
			api.mark_itc04_filed(COMPANY_GSTIN, "Q1 2026", 1)
		frappe.set_user("Guest")
		try:
			for call in (lambda: api.jobwork(), lambda: api.mark_itc04_filed(COMPANY_GSTIN, "2026-27", 1)):
				with self.assertRaises(frappe.PermissionError):
					call()
		finally:
			frappe.set_user("Administrator")
