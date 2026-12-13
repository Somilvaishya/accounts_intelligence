"""Tests for classification (gst/classify.py, owner point 7, comparison U6): Compare "By type" (api.compare with
group_by="type") splits the books of a return period into goods, services, capital goods, branch transfers, reverse
charge and imports (purchases) or goods, services, branch transfers, exempt, exports and SEZ (sales), each type with its
GSTR-2B / GSTR-1 side where the portal can tell it and a drill that adds up; and the branch-transfer match
(api.branch_transfers): what one own GSTIN sent another against what the other booked, per pair and month."""

from unittest.mock import patch

import frappe
from frappe.utils import add_months, flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import api, breakup, classify, compare, periods
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_home import HomeCase

BRANCH = "29AAQCA8719H1Z2"  # another registration of the company (Karnataka)
INWARD = "GST Inward Supply"
HEADS = ("igst", "cgst", "sgst", "cess")
GOODS, SERVICE, ASSET = "_Test Trading Goods 1", "_Test Service Item", "_Test Trading Goods 1"


def opened(entry) -> dict:
	return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))


def amounts(doctype, names) -> dict:
	"""taxable and heads of the documents' items, as India Compliance stored them."""
	child = f"{doctype} Item"
	row = frappe.db.sql(
		f"""select sum(taxable_value) taxable, sum(igst_amount) igst, sum(cgst_amount) cgst, sum(sgst_amount) sgst,
		sum(ifnull(cess_amount, 0) + ifnull(cess_non_advol_amount, 0)) cess from `tab{child}` where parent in %(names)s""",
		{"names": list(names)}, as_dict=True)[0]  # fmt: skip
	return {k: flt(row[k], 2) for k in ("taxable", *HEADS)}


def figures(side) -> dict:
	return {k: flt(side[k], 2) for k in ("taxable", *HEADS)}


class ClassifyCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		own = gst.company_gstins(gst.site_company())
		# documents of earlier tests of the class are still there until its rollback: out of the books for this one
		for doctype in ("Purchase Invoice", "Sales Invoice"):
			frappe.db.sql(f"update `tab{doctype}` set docstatus = 2 where company_gstin in %(own)s", {"own": own})
		frappe.db.delete(INWARD, {"company_gstin": ["in", own]})
		frappe.db.delete("GST Return Log", {"gstin": ["in", own]})
		frappe.db.delete("GSTR Import Log", {"gstin": ["in", own]})
		self.period = this_period()

	def downloaded(self, period):
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": period}).insert(ignore_permissions=True)  # fmt: skip

	def pi(self, items, **kwargs):
		kwargs.setdefault("is_in_state", 1)
		return self.make_pi(items=[{"item_code": code, "qty": 1, "rate": rate} for code, rate in items], **kwargs)

	def si(self, items, **kwargs):
		from india_compliance.gst_india.utils.tests import create_sales_invoice

		kwargs.setdefault("is_in_state", 1)
		return create_sales_invoice(items=[{"item_code": code, "qty": 1, "rate": rate} for code, rate in items], **kwargs)


class TestPurchasesByType(ClassifyCase):
	def setUp(self):
		super().setUp()
		self.mixed = self.pi([(GOODS, 100), (SERVICE, 200)])
		self.asset = self.pi([(ASSET, 1000)])
		frappe.db.set_value("Purchase Invoice Item", {"parent": self.asset.name}, "is_fixed_asset", 1)
		self.rcm = self.pi([(SERVICE, 300)], is_in_state=0, is_in_state_rcm=1, is_reverse_charge=1)
		self.imported = self.pi([(GOODS, 400)])
		frappe.db.set_value("Purchase Invoice", self.imported.name, "gst_category", "Overseas")
		self.branch = self.pi([(GOODS, 500)])
		frappe.db.set_value("Purchase Invoice", self.branch.name, "supplier_gstin", BRANCH)
		self.result = compare.compare("purchases", COMPANY_GSTIN, self.period, group_by="type")
		self.rows = {r["type"]: r for r in self.result["rows"]}

	def test_one_row_per_type_in_order(self):
		self.assertEqual([r["type"] for r in self.result["rows"]], list(classify.TYPES["purchases"]))
		self.assertEqual(self.result["group_by"], "type")

	def test_each_line_goes_to_its_type(self):
		goods = amounts("Purchase Invoice", [self.mixed.name])
		self.assertEqual(figures(self.rows["goods"]["erp"])["taxable"], 100)
		self.assertEqual(figures(self.rows["services"]["erp"])["taxable"], 200)  # SAC 99: services, stock item or not
		self.assertEqual(flt(self.rows["goods"]["erp"]["taxable"] + self.rows["services"]["erp"]["taxable"]), goods["taxable"])
		self.assertEqual(figures(self.rows["capital_goods"]["erp"]), amounts("Purchase Invoice", [self.asset.name]))
		self.assertEqual(figures(self.rows["rcm"]["erp"]), amounts("Purchase Invoice", [self.rcm.name]))
		self.assertEqual(figures(self.rows["import"]["erp"]), amounts("Purchase Invoice", [self.imported.name]))
		self.assertEqual(figures(self.rows["branch_in"]["erp"]), amounts("Purchase Invoice", [self.branch.name]))
		self.assertEqual((self.rows["goods"]["documents"], self.rows["services"]["documents"]), (1, 1))

	def test_the_types_add_up_to_the_books(self):
		names = [self.mixed.name, self.asset.name, self.rcm.name, self.imported.name, self.branch.name]
		books = amounts("Purchase Invoice", names)
		total = self.result["totals"]["erp"]
		self.assertEqual(figures(total), books)
		for k in ("taxable", *HEADS):
			self.assertAlmostEqual(sum(r["erp"][k] for r in self.result["rows"]), books[k], places=2)
		self.assertEqual(total["value"], flt(books["taxable"] + sum(books[h] for h in HEADS), 2))

	def test_every_type_drills_to_its_documents_and_adds_up(self):
		for row in self.result["rows"]:
			found = opened(row["drill"]["erp"])
			self.assertTrue(found["adds_up"], row["type"])
			self.assertEqual({k: found["total"][k] for k in ("taxable", *HEADS)}, figures(row["erp"]), row["type"])
			self.assertEqual(flt(sum(r["taxable"] for r in found["rows"]), 2), row["erp"]["taxable"])
		names = {r["name"] for r in opened(self.rows["services"]["drill"]["erp"])["rows"]}
		self.assertEqual(names, {self.mixed.name})  # the reverse-charge bill's service is under rcm
		total = opened(self.result["totals"]["drill"]["erp"])
		self.assertTrue(total["adds_up"])
		self.assertEqual(figures(total["total"]), figures(self.result["totals"]["erp"]))

	def test_the_portal_side_where_gstr2b_tells_the_type(self):
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		self.make_inward(self.branch, supplier_gstin=BRANCH, return_period_2b=self.period, is_downloaded_from_2b=1,
						 sup_return_period=self.period)  # fmt: skip
		self.make_inward(self.mixed, return_period_2b=self.period, is_downloaded_from_2b=1, sup_return_period=self.period)
		self.make_inward(self.imported, return_period_2b=self.period, is_downloaded_from_2b=1, classification="IMPG",
						 sup_return_period=self.period)  # fmt: skip
		self.downloaded(self.period)
		result = compare.compare("purchases", COMPANY_GSTIN, self.period, group_by="type")
		rows = {r["type"]: r for r in result["rows"]}
		self.assertEqual(rows["branch_in"]["portal"]["igst"] + rows["branch_in"]["portal"]["cgst"], 9)
		self.assertEqual(rows["import"]["portal"]["taxable"], 100)
		self.assertIsNone(rows["goods"]["portal"])
		self.assertIsNone(rows["services"]["portal"])
		self.assertEqual(rows["rcm"]["portal"]["taxable"], 0)
		totals = result["totals"]
		self.assertEqual(totals["portal"]["taxable"], 300)
		self.assertEqual(totals["portal_not_typed"]["taxable"], 100)  # the regular bill: GSTR-2B does not say what it is
		for side in ("portal", "portal_not_typed"):
			found = opened(totals["drill"][side])
			self.assertTrue(found["adds_up"])
			self.assertEqual(found["total"]["taxable"], totals[side]["taxable"])
		self.assertTrue(opened(rows["branch_in"]["drill"]["portal"])["adds_up"])

	def test_the_portal_side_is_not_known_before_gstr2b_is_downloaded(self):
		self.assertTrue(all(r["portal"] is None for r in self.result["rows"]))
		self.assertIsNone(self.result["totals"]["portal"])
		self.assertIn("GSTR-2B", self.result["note"])

	def test_supplier_filter(self):
		result = compare.compare("purchases", COMPANY_GSTIN, self.period, group_by="type", supplier=BRANCH)
		self.assertEqual({r["type"]: r["documents"] for r in result["rows"] if r["documents"]}, {"branch_in": 1})

	def test_the_api_takes_type_for_purchases_and_sales_only(self):
		result = api.compare("purchases", COMPANY_GSTIN, self.period, group_by="type")
		self.assertEqual(len(result["rows"]), len(classify.TYPES["purchases"]))
		with self.assertRaises(frappe.ValidationError):
			api.compare("reversals", COMPANY_GSTIN, self.period, group_by="type")


class TestPurchasesLikeWithLike(ClassifyCase):
	"""GSTR-2B's import part is imports of goods (IMPG / IMPGSEZ) and its reverse charge part registered suppliers'
	documents: imports of services, an SEZ unit's services and reverse charge from unregistered suppliers have no
	GSTR-2B side of their type, so they are their own rows, "not in GSTR-2B", never an amber gap."""

	def setUp(self):
		super().setUp()
		self.goods_in = self.pi([(GOODS, 400)])
		frappe.db.set_value("Purchase Invoice", self.goods_in.name, "gst_category", "Overseas")
		self.service_in = self.pi([(SERVICE, 600)], is_in_state=0, is_in_state_rcm=1, is_reverse_charge=1)
		frappe.db.set_value("Purchase Invoice", self.service_in.name, "gst_category", "Overseas")
		self.sez_service = self.pi([(SERVICE, 700)])  # the heads do not matter here: the supplier's category does
		frappe.db.set_value("Purchase Invoice", self.sez_service.name, "gst_category", "SEZ")
		self.rcm = self.pi([(SERVICE, 300)], is_in_state=0, is_in_state_rcm=1, is_reverse_charge=1)
		self.urd = self.pi([(SERVICE, 800)], is_in_state=0, is_in_state_rcm=1, is_reverse_charge=1)
		frappe.db.set_value("Purchase Invoice", self.urd.name, {"supplier_gstin": None, "gst_category": "Unregistered"})

	def rows(self):
		return {r["type"]: r for r in compare.compare("purchases", COMPANY_GSTIN, self.period, group_by="type")["rows"]}

	def test_each_import_and_reverse_charge_line_to_its_like(self):
		rows = self.rows()
		self.assertEqual(figures(rows["import"]["erp"]), amounts("Purchase Invoice", [self.goods_in.name]))
		self.assertEqual(figures(rows["import_services"]["erp"]),
						 amounts("Purchase Invoice", [self.service_in.name, self.sez_service.name]))  # fmt: skip
		self.assertEqual(figures(rows["rcm"]["erp"]), amounts("Purchase Invoice", [self.rcm.name]))
		self.assertEqual(figures(rows["rcm_unregistered"]["erp"]), amounts("Purchase Invoice", [self.urd.name]))
		for key in ("import_services", "rcm_unregistered"):
			self.assertTrue(opened(rows[key]["drill"]["erp"])["adds_up"], key)

	def test_no_gstr2b_side_is_not_in_gstr2b_never_a_gap(self):
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		self.make_inward(self.goods_in, return_period_2b=self.period, is_downloaded_from_2b=1, classification="IMPG",
						 sup_return_period=self.period, items=[{"taxable_value": 400, "rate": 18, "cgst": 36, "sgst": 36}],
						 document_value=472)  # fmt: skip
		self.make_inward(self.rcm, return_period_2b=self.period, is_downloaded_from_2b=1, is_reverse_charge=1,
						 sup_return_period=self.period, items=[{"taxable_value": 300, "rate": 18, "cgst": 27, "sgst": 27}],
						 document_value=354)  # fmt: skip
		self.downloaded(self.period)
		rows = self.rows()
		for key in ("import_services", "rcm_unregistered"):
			self.assertIsNone(rows[key]["portal"], key)
			self.assertIsNone(rows[key]["gap"], key)
			self.assertEqual(rows[key]["tone"], "ok", key)
			self.assertIn("not in gstr-2b", rows[key]["why"].lower(), key)
		# like with like: imports of goods against IMPG, registered reverse charge against GSTR-2B's reverse charge
		self.assertEqual((rows["import"]["gap"], rows["import"]["tone"]), (0, "ok"))
		self.assertEqual((rows["rcm"]["gap"], rows["rcm"]["tone"]), (0, "ok"))
		self.assertEqual([r["type"] for r in rows.values() if r["tone"] != "ok"], [])


class TestSalesByType(ClassifyCase):
	def setUp(self):
		super().setUp()
		self.mixed = self.si([(GOODS, 100), (SERVICE, 200)])
		self.exempt = self.si([(GOODS, 300)])
		frappe.db.set_value("Sales Invoice Item", {"parent": self.exempt.name}, "gst_treatment", "Nil-Rated")
		self.export = self.si([(GOODS, 400)])
		frappe.db.set_value("Sales Invoice", self.export.name, "gst_category", "Overseas")
		self.sez = self.si([(SERVICE, 500)])
		frappe.db.set_value("Sales Invoice", self.sez.name, "gst_category", "SEZ")
		self.branch = self.si([(GOODS, 600)])
		frappe.db.set_value("Sales Invoice", self.branch.name, "billing_address_gstin", BRANCH)
		self.result = compare.compare("sales", COMPANY_GSTIN, self.period, group_by="type")
		self.rows = {r["type"]: r for r in self.result["rows"]}

	def test_each_line_goes_to_its_type(self):
		self.assertEqual([r["type"] for r in self.result["rows"]], list(classify.TYPES["sales"]))
		taxable = {t: self.rows[t]["erp"]["taxable"] for t in classify.TYPES["sales"]}
		self.assertEqual(taxable, {"goods": 100, "services": 200, "branch_out": 600, "exempt": 300, "export": 400, "sez": 500})
		books = amounts("Sales Invoice", [d.name for d in (self.mixed, self.exempt, self.export, self.sez, self.branch)])
		self.assertEqual(figures(self.result["totals"]["erp"]), books)
		for row in self.result["rows"]:
			self.assertTrue(opened(row["drill"]["erp"])["adds_up"], row["type"])

	def test_gstr1_side_is_not_known_before_it_is_downloaded(self):
		self.assertTrue(all(r["portal"] is None for r in self.result["rows"]))
		self.assertIn("GSTR-1", self.result["note"])


class TestBranchTransfers(ClassifyCase):
	def setUp(self):
		super().setUp()
		day = getdate()
		self.sent = [self.si([(GOODS, rate)]) for rate in (1000, 2000, 3000, 4000)]
		for si in self.sent:
			frappe.db.set_value("Sales Invoice", si.name, "billing_address_gstin", BRANCH)
		# the receiver books: the first as sent, the second with less tax, the third next month; the fourth never;
		# and a bill from the sender no sales invoice is behind
		self.booked = []
		for si, rate in zip(self.sent[:3], (1000, 1900, 3000), strict=True):
			bill = self.pi([(GOODS, rate)], bill_no=si.name.lower())
			self.booked.append(bill)
		self.stray = self.pi([(GOODS, 700)], bill_no="NOT-A-SALE")
		for bill in [*self.booked, self.stray]:
			frappe.db.set_value("Purchase Invoice", bill.name, {"company_gstin": BRANCH, "supplier_gstin": COMPANY_GSTIN})
		self.next_month = periods.period_of(add_months(day, 1))
		frappe.db.set_value("Purchase Invoice", self.booked[2].name, "posting_date", add_months(day, 1))
		self.result = classify.branch_transfers(self.period)
		self.pair = next(p for p in self.result["pairs"] if (p["sender"], p["receiver"]) == (COMPANY_GSTIN, BRANCH))

	def test_sent_booked_and_difference_of_the_pair(self):
		sent = amounts("Sales Invoice", [s.name for s in self.sent])
		booked = amounts("Purchase Invoice", [self.booked[0].name, self.booked[1].name, self.stray.name])
		self.assertEqual(figures(self.pair["sent"]), sent)
		self.assertEqual(figures(self.pair["booked"]), booked)
		self.assertEqual(self.pair["difference"]["value"], flt(self.pair["sent"]["value"] - self.pair["booked"]["value"], 2))
		self.assertEqual((self.pair["sent"]["count"], self.pair["booked"]["count"], self.pair["matched"]), (4, 3, 2))

	def test_the_lines_explain_the_difference(self):
		kinds = {line["key"]: line for line in self.pair["lines"]}
		self.assertEqual(set(kinds), {"amount_differs", "booked_other_month", "not_booked", "no_sender_invoice"})
		self.assertEqual(kinds["not_booked"]["documents"][0]["name"], self.sent[3].name)
		self.assertEqual(kinds["booked_other_month"]["documents"][0]["booked_in"], self.next_month)
		self.assertEqual(kinds["no_sender_invoice"]["documents"][0]["name"], self.stray.name)
		self.assertEqual(kinds["amount_differs"]["taxable"], 100)
		for k in ("taxable", *HEADS, "value"):
			self.assertAlmostEqual(sum(line[k] for line in self.pair["lines"]), self.pair["difference"][k], places=2)

	def test_each_figure_drills_and_adds_up(self):
		for key in ("sent", "booked", "difference"):
			found = opened(self.pair["drill"][key])
			self.assertTrue(found["adds_up"], key)
			self.assertEqual(figures(found["total"]), figures(self.pair[key]), key)
		for line in self.pair["lines"]:
			found = opened(line["drill"])
			self.assertTrue(found["adds_up"], line["key"])
			self.assertEqual(found["total"]["taxable"], line["taxable"], line["key"])

	def test_totals_and_the_receivers_view(self):
		self.assertEqual(self.result["totals"]["sent"]["value"], sum(p["sent"]["value"] for p in self.result["pairs"]))
		seen = classify.branch_transfers(self.period, BRANCH)
		self.assertEqual([(p["sender"], p["receiver"]) for p in seen["pairs"]], [(COMPANY_GSTIN, BRANCH)])

	def test_the_endpoint_is_a_cached_get_for_viewers(self):
		self.assertEqual(set(frappe.allowed_http_methods_for_whitelisted_func.get(api.branch_transfers)) - {"QUERY"}, {"GET"})
		self.assertTrue(getattr(api.branch_transfers, "fresh_path", None))
		self.assertEqual(api.branch_transfers(self.period)["period"], self.period)
		with self.assertRaises(frappe.ValidationError):
			api.branch_transfers("132026")
		with self.assertRaises(frappe.ValidationError):
			api.branch_transfers(self.period, "27AABCR6898M1ZN")


class TestCompareKeepsItsOtherPaths(HomeCase):
	"""Round 6 fix: the "type" grouping is routed at the top of compare(), and nowhere else — the supplier follow-up's
	recipient lookup (compare._contact_emails) is untouched by it."""

	def test_group_by_type_is_routed_by_compare(self):
		result = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="type")
		self.assertEqual(result["group_by"], "type")
		self.assertEqual([r["type"] for r in result["rows"]], list(classify.TYPES["purchases"]))

	def test_supplier_followup_still_resolves_the_recipient(self):
		self.bill(bill_no="ALONE-1")  # missing in GSTR-2B
		self.downloaded()
		contact = self.contact("Accounts Desk", "desk@example.com")
		# the contact's own email_id blank: the lookup falls back to its Contact Email rows
		frappe.db.set_value("Contact", contact, "email_id", None)
		frappe.db.set_value("Supplier", "_Test Registered Supplier", "supplier_primary_contact", contact)
		self.assertEqual(compare.recipients(["_Test Registered Supplier"])["_Test Registered Supplier"],
						 ("desk@example.com", contact))  # fmt: skip
		with patch("frappe.sendmail") as sendmail:
			result = api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		self.assertEqual((result["sent_to"], result["contact"], result["documents"]), ("desk@example.com", contact, 1))
		self.assertEqual(sendmail.call_args.kwargs["recipients"], ["desk@example.com"])
