"""Tests for the Reverse charge page and its line on Home: a return's reverse-charge tax in the books by the kind of
supplier (registered, unregistered, import of services), the bills booked after the return was filed, the reverse-charge
documents of GSTR-2B and those with no bill, 3.1(d) as filed against the books (short or more), bills ticked reverse
charge with no tax; what of it needs a person, on Home and above the return to file."""

from unittest.mock import patch

import frappe

from accounts_intelligence.gst import api, breakup, home, reverse_charge
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, SUPPLIER_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import NOV, PERIOD, LiabilityCase

INWARD = "GST Inward Supply"
OCT, OCTOBER = "102026", "2026-10-15"
ROW_KEYS = {"period", "filed_on", "books", "kinds", "late", "gstr2b", "no_bill", "filed", "short", "more", "credit"}
BILL_KEYS = {"doctype", "name", "bill_no", "posting_date", "period", "supplier_name", "supplier_gstin", "kind",
			 "taxable", "igst", "cgst", "sgst", "cess", "tax", "status", "claimed_in", "late", "nil", "document"}  # fmt: skip
DOCUMENT_KEYS = {"name", "bill_no", "bill_date", "period", "supplier_name", "supplier_gstin", "taxable", "igst", "cgst",
				 "sgst", "cess", "tax", "bill", "bill_reverse_charge"}  # fmt: skip


def H(cgst=0, sgst=0, igst=0, cess=0) -> dict:
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class ReverseChargeCase(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		# bills of earlier tests of the class are still there until its rollback: out of the books for this one
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)

	def bill(self, posting_date=NOV, booked="2026-11-12 10:00:00", **kwargs):
		"""A reverse-charge bill (in-state, 9% + 9% on 100) of a registered supplier, booked (submitted) on a day."""
		with patch("frappe.enqueue"):
			bill = self.make_pi(posting_date=posting_date, set_posting_time=1, is_reverse_charge=1, is_in_state_rcm=1,
								**kwargs)  # fmt: skip
		frappe.db.sql("update `tabPurchase Invoice` set creation = %s, modified = %s where name = %s",
					  (booked, booked, bill.name))  # fmt: skip
		frappe.db.sql("update `tabVersion` set creation = %s where ref_doctype = 'Purchase Invoice' and docname = %s",
					  (booked, bill.name))  # fmt: skip
		return bill

	def unregistered(self, **kwargs):
		return self.bill(supplier="_Test Unregistered Supplier", **kwargs)

	def document(self, bill=None, period=PERIOD, bill_no="RC/1", **kwargs):
		"""A reverse-charge document of a registered supplier in GSTR-2B of the period, linked to the bill when given."""
		values = {"return_period_2b": period, "sup_return_period": period, "is_downloaded_from_2b": 1,
				  "is_reverse_charge": 1, "gen_date_2b": None, "bill_no": bill_no}  # fmt: skip
		if not bill:
			values.update(link_doctype=None, link_name=None)
			bill = frappe._dict(doctype=None, name=None, posting_date=NOV)
		values.update(kwargs)
		return self.make_inward(bill, **values)

	def downloaded(self, period=PERIOD):
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": period}).insert(ignore_permissions=True)  # fmt: skip

	def filed_with(self, period=PERIOD, rcm=None, filing_date="2026-12-15"):
		"""The return filed as the books have it, 3.1(d) as given ({head: tax}) when told."""
		self.file_3b(period, filing_date=filing_date)
		data = self.filed_from_books(period)
		if rcm is not None:
			data["sup_details"]["isup_rev"].update(iamt=rcm.get("igst", 0), camt=rcm.get("cgst", 0),
												   samt=rcm.get("sgst", 0), csamt=0)  # fmt: skip
		self.store(data, period)

	def statement(self, start=PERIOD, end=PERIOD):
		return reverse_charge.statement(COMPANY_GSTIN, start, end)

	def month(self, period=PERIOD, **kw):
		return next(m for m in self.statement(**kw)["months"] if m["period"] == period)


class TestStatement(ReverseChargeCase):
	def test_a_return_has_its_reverse_charge_tax_by_kind_of_supplier(self):
		registered, unregistered = self.bill(), self.unregistered()
		result = self.statement()
		[m] = result["months"]
		self.assertEqual(set(m), ROW_KEYS)
		self.assertEqual(m["books"], {"count": 2, "taxable": 200, **H(18, 18), "tax": 36})
		self.assertEqual(m["kinds"], {"registered": {"count": 1, "tax": 18}, "unregistered": {"count": 1, "tax": 18},
									  "import": {"count": 0, "tax": 0}})  # fmt: skip
		self.assertEqual({b["name"]: b["kind"] for b in result["bills"]},
						 {registered.name: "registered", unregistered.name: "unregistered"})  # fmt: skip
		for b in result["bills"]:
			self.assertEqual(set(b), BILL_KEYS)
			self.assertEqual((b["period"], b["tax"], b["late"], b["nil"]), (PERIOD, 18, False, False))

	def test_the_books_are_the_3_1_d_of_the_return_to_file(self):
		self.bill()
		self.unregistered()
		d = gstr3b.prepare(COMPANY_GSTIN, PERIOD)["3.1"]["d"]
		books = self.month()["books"]
		self.assertEqual({k: books[k] for k in d}, d)

	def test_a_bill_not_under_reverse_charge_is_left_out(self):
		with patch("frappe.enqueue"):
			self.make_pi(posting_date=NOV, set_posting_time=1)
		result = self.statement()
		self.assertEqual((result["months"][0]["books"]["count"], result["bills"]), (0, []))

	def test_a_bill_booked_after_its_return_was_filed_is_late(self):
		"""Its tax is not in the filed return: the page says so, bill by bill."""
		on_time = self.bill()
		late = self.unregistered(booked="2026-12-20 10:00:00")
		self.file_3b(filing_date="2026-12-15")
		result = self.statement()
		self.assertEqual(result["months"][0]["late"], {"count": 1, "tax": 18})
		self.assertEqual({b["name"]: b["late"] for b in result["bills"]}, {on_time.name: False, late.name: True})

	def test_no_bill_is_late_while_the_return_is_not_filed(self):
		self.bill(booked="2026-12-20 10:00:00")
		m = self.month()
		self.assertEqual((m["filed_on"], m["late"], m["filed"], m["short"], m["more"]),
						 (None, {"count": 0, "tax": 0}, None, None, None))  # fmt: skip

	def test_3_1_d_filed_short_of_the_books(self):
		self.bill()
		self.filed_with(rcm={"cgst": 4, "sgst": 4})
		m = self.month()
		self.assertEqual((m["filed_on"], m["filed"], m["short"], m["more"]), ("2026-12-15", {**H(4, 4), "tax": 8}, 10, 0))

	def test_3_1_d_filed_more_than_the_books(self):
		"""Head by head: more in one head does not hide what is short in another."""
		self.bill()
		self.filed_with(rcm={"igst": 30, "cgst": 9, "sgst": 2})
		m = self.month()
		self.assertEqual((m["short"], m["more"]), (7, 30))

	def test_a_filed_return_that_cannot_be_read_is_not_known(self):
		self.bill()
		self.file_3b()
		m = self.month()
		self.assertEqual((m["filed_on"], m["filed"], m["short"], m["more"]), ("2026-12-15", None, None, None))

	def test_reverse_charge_documents_of_gstr2b_and_those_with_no_bill(self):
		bill = self.bill()
		linked = self.document(bill)
		alone = self.document(bill_no="RC/2")
		self.downloaded()
		result = self.statement()
		m = result["months"][0]
		self.assertEqual((m["gstr2b"], m["no_bill"]), ({"count": 2, "tax": 36}, {"count": 1, "tax": 18}))
		documents = {d["name"]: d for d in result["documents"]}
		self.assertEqual(set(documents), {linked.name, alone.name})
		self.assertEqual(set(documents[alone.name]), DOCUMENT_KEYS)
		self.assertEqual((documents[alone.name]["bill"], documents[alone.name]["tax"]), (None, 18))
		self.assertEqual((documents[linked.name]["bill"], documents[linked.name]["bill_reverse_charge"]), (bill.name, True))
		self.assertEqual(next(b for b in result["bills"] if b["name"] == bill.name)["document"], linked.name)

	def test_a_document_not_under_reverse_charge_is_not_counted(self):
		self.document(bill_no="B2B/1", is_reverse_charge=0)
		self.downloaded()
		self.assertEqual(self.month()["gstr2b"], {"count": 0, "tax": 0})

	def test_gstr2b_not_downloaded_is_not_known_never_nil(self):
		self.bill()
		m = self.month()
		self.assertEqual((m["gstr2b"], m["no_bill"]), (None, None))

	def test_a_document_linked_to_a_bill_not_under_reverse_charge_says_so(self):
		with patch("frappe.enqueue"):
			plain = self.make_pi(posting_date=NOV, set_posting_time=1)
		doc = self.document(plain)
		self.downloaded()
		result = self.statement()
		found = next(d for d in result["documents"] if d["name"] == doc.name)
		self.assertEqual((found["bill"], found["bill_reverse_charge"]), (plain.name, False))
		self.assertIn("not_reverse_charge", {c["key"] for c in result["checks"]})

	def test_a_bill_ticked_reverse_charge_with_no_tax_is_named(self):
		"""An exempt purchase ticked reverse charge: its value is in 3.1(d) with no tax."""
		bill = self.bill()
		frappe.db.sql("update `tabPurchase Invoice Item` set cgst_amount = 0, sgst_amount = 0, igst_amount = 0 "
					  "where parent = %s", bill.name)  # fmt: skip
		result = self.statement()
		self.assertEqual([(b["name"], b["nil"], b["tax"]) for b in result["bills"]], [(bill.name, True, 0)])
		check = next(c for c in result["checks"] if c["key"] == "nil")
		self.assertEqual((check["count"], check["tone"]), (1, "amber"))

	def test_a_range_lists_each_return_once_and_adds_them_up(self):
		self.bill(posting_date=OCTOBER, booked="2026-10-16 10:00:00")
		self.bill()
		self.unregistered()
		result = self.statement(OCT, PERIOD)
		self.assertEqual([(m["period"], m["books"]["tax"]) for m in result["months"]], [(OCT, 18), (PERIOD, 36)])
		self.assertEqual((result["total"]["books"]["count"], result["total"]["books"]["tax"]), (3, 54))
		self.assertEqual((result["from_period"], result["to_period"]), (OCT, PERIOD))

	def test_what_needs_a_person(self):
		"""Short in a filed return (with what of it was booked after the filing), and documents with no bill."""
		self.bill(posting_date=OCTOBER, booked="2026-10-16 10:00:00")
		self.unregistered(posting_date=OCTOBER, booked="2026-11-25 10:00:00")
		self.filed_with(OCT, rcm={}, filing_date="2026-11-20")
		self.document(period=OCT, bill_date=OCTOBER)
		self.downloaded(OCT)
		checks = {c["key"]: c for c in self.statement(OCT, OCT)["checks"]}
		self.assertEqual(set(checks), {"short", "no_bill"})
		self.assertEqual((checks["short"]["count"], checks["short"]["amount"], checks["short"]["tone"]), (1, 36, "red"))
		self.assertIn("booked after", checks["short"]["detail"])
		self.assertEqual((checks["no_bill"]["count"], checks["no_bill"]["amount"], checks["no_bill"]["tone"]), (1, 18, "amber"))

	def test_nothing_needs_a_person_when_the_return_has_the_books(self):
		self.bill()
		self.filed_with()
		result = self.statement()
		self.assertEqual((result["months"][0]["short"], result["checks"]), (0, []))

	def test_credit_is_what_the_register_claimed_in_the_return(self):
		bill = self.bill()
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": PERIOD,
															 "itc_classification": "ITC on Reverse Charge"})  # fmt: skip
		self.assertEqual(self.month()["credit"], 18)

	def test_api_answers_for_an_own_gstin_only(self):
		self.bill()
		result = api.reverse_charge(COMPANY_GSTIN, PERIOD, PERIOD)
		self.assertEqual((result["gstin"], result["months"][0]["books"]["tax"]), (COMPANY_GSTIN, 18))
		self.assertRaises(frappe.ValidationError, lambda: api.reverse_charge(SUPPLIER_GSTIN, PERIOD, PERIOD))
		self.assertRaises(frappe.ValidationError, lambda: api.reverse_charge(COMPANY_GSTIN, "132026", PERIOD))


class TestHome(ReverseChargeCase):
	def row(self, result):
		return next((r for r in result["compare"] if r["key"] == "rcm"), None)

	def test_home_has_no_reverse_charge_line_for_a_company_with_none(self):
		with patch("frappe.enqueue"):
			self.make_pi(posting_date=NOV, set_posting_time=1)
		self.assertIsNone(self.row(home.home(COMPANY_GSTIN, PERIOD)))

	def test_home_line_books_against_gstr2b_like_for_like(self):
		"""Every reverse-charge rupee of the return in the books; GSTR-2B has registered suppliers only, so the gap is
		the registered suppliers' tax against it, never the unregistered suppliers' tax."""
		bill = self.bill()
		self.unregistered()
		self.document(bill)
		self.document(bill_no="RC/2")
		self.downloaded()
		row = self.row(home.home(COMPANY_GSTIN, PERIOD))
		self.assertEqual((row["erp"], row["portal"], row["ims"], row["gap"], row["state"]), (36, 36, None, -18, "gap"))
		self.assertIn("unregistered", row["note_detail"] or row["note"])
		self.assertEqual(row["link"]["page"], "rcm")

	def test_home_line_ties_when_gstr2b_has_what_the_registered_suppliers_billed(self):
		bill = self.bill()
		self.unregistered()
		self.document(bill)
		self.downloaded()
		row = self.row(home.home(COMPANY_GSTIN, PERIOD))
		self.assertEqual((row["erp"], row["portal"], row["gap"], row["state"]), (36, 18, 0, "ok"))

	def test_home_line_is_shown_in_a_month_with_none_once_the_company_has_reverse_charge(self):
		self.bill(posting_date=OCTOBER, booked="2026-10-16 10:00:00")
		self.downloaded()
		row = self.row(home.home(COMPANY_GSTIN, PERIOD))
		self.assertEqual((row["erp"], row["portal"], row["state"]), (0, 0, "ok"))

	def test_home_figures_open_their_documents(self):
		bill = self.bill()
		self.unregistered()
		self.document(bill)
		self.downloaded()
		row = self.row(home.home(COMPANY_GSTIN, PERIOD))
		for side in ("erp", "portal"):
			entry = row["drill"][side]
			result = breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))
			self.assertAlmostEqual(sum(result["rows_total"][h] for h in ("igst", "cgst", "sgst", "cess")), row[side], places=2)
			self.assertTrue(result["adds_up"], result["reconcile"])

	def test_home_needs_you_names_tax_short_in_a_filed_return_and_documents_with_no_bill(self):
		self.unregistered(posting_date=OCTOBER, booked="2026-10-16 10:00:00")
		self.filed_with(OCT, rcm={}, filing_date="2026-11-20")
		self.document(period=OCT, bill_date=OCTOBER)
		self.downloaded(OCT)
		needs = {n["key"]: n for n in home.home(COMPANY_GSTIN, PERIOD)["needs_you"]}
		self.assertEqual((needs["rcm_short"]["count"], needs["rcm_short"]["amount"], needs["rcm_short"]["tone"]), (1, 18, "red"))
		self.assertEqual((needs["rcm_no_bill"]["count"], needs["rcm_no_bill"]["amount"]), (1, 18))
		self.assertEqual(needs["rcm_short"]["link"]["page"], "rcm")

	def test_the_return_to_file_warns_of_tax_short_in_earlier_returns(self):
		self.unregistered(posting_date=OCTOBER, booked="2026-11-25 10:00:00")
		self.filed_with(OCT, rcm={}, filing_date="2026-11-20")
		texts = [w["text"] for w in gstr3b.warnings(COMPANY_GSTIN, PERIOD)]
		[text] = [t for t in texts if "everse-charge" in t]
		self.assertIn("₹18.00", text)
		self.assertIn("3.1(d)", text)

	def test_the_return_to_file_has_no_reverse_charge_warning_when_nothing_is_short(self):
		self.bill(posting_date=OCTOBER, booked="2026-10-16 10:00:00")
		self.filed_with(OCT, filing_date="2026-11-20")
		self.assertFalse([w for w in gstr3b.warnings(COMPANY_GSTIN, PERIOD) if "everse-charge" in w["text"]])
