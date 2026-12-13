"""Tests for ISD (I1, I2): on an ISD registration of the company, the ITC of a month's bills against what ISD Distribution
Invoices distributed that month (I1 once the month is over); as a recipient, ISD credit in GSTR-2B with no ISD
Recipient Invoice (I2); nothing when the company neither distributes nor receives ISD credit."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, law
from accounts_intelligence.gst.other import isd
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

ISD_GSTIN = "24AAQCA8719H2ZB"  # India Compliance's test ISD registration of the company
ISD_ADDRESS = "_Test ISD Distribution-Billing"
TODAY = "2026-12-12"


class TestIsd(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 0)
		# bills of earlier tests (one transaction per class) off the ISD registration
		frappe.db.sql("update `tabPurchase Invoice` set company_gstin = %s where company_gstin = %s", (COMPANY_GSTIN, ISD_GSTIN))
		frappe.db.delete("GST Inward Supply", {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("ISD Distribution Invoice")
		frappe.db.delete("ISD Source Item", {"parenttype": "ISD Distribution Invoice"})

	def received(self, posting_date="2026-05-10"):
		"""A bill of 100 + CGST 9 + SGST 9 on the ISD GSTIN."""
		bill = self.make_pi(posting_date=posting_date, set_posting_time=1)
		frappe.db.set_value("Purchase Invoice", bill.name, "company_gstin", ISD_GSTIN)
		return bill

	def distributed(self, bill, cgst, sgst, posting_date="2026-05-25", credit_note=0):
		doc = frappe.get_doc(
			{"doctype": "ISD Distribution Invoice", "company": COMPANY, "company_gstin": ISD_GSTIN,
			 "party_gstin": COMPANY_GSTIN, "purchase_invoice": bill.name, "posting_date": posting_date,
			 "is_credit_note": credit_note, "docstatus": 1, "name": frappe.generate_hash(length=10)}
		)  # fmt: skip
		doc.db_insert()
		frappe.get_doc(
			{"doctype": "ISD Source Item", "parent": doc.name, "parenttype": "ISD Distribution Invoice",
			 "parentfield": "source_items", "distributed_cgst": cgst, "distributed_sgst": sgst, "total_cgst": 9,
			 "total_sgst": 9, "idx": 1}
		).db_insert()  # fmt: skip
		return doc

	def codes(self, code, today=TODAY):
		return [i for i in isd.issues(None, today) if i["code"] == code]

	def test_no_isd_is_not_applicable(self):
		"""Review Focus 3: no ISD registration and no ISD credit received: empty sides, no issue."""
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 1)
		self.received()
		view = isd.view(None, TODAY)
		self.assertEqual((view["distributor"], view["recipient"]), ([], []))
		self.assertEqual(isd.issues(None, TODAY), [])
		self.assertEqual(isd.isd_gstins(), [])

	def test_i1_received_not_distributed_in_the_month(self):
		self.assertEqual(isd.isd_gstins(), [ISD_GSTIN])
		bill = self.received()
		self.distributed(bill, 5, 5)
		[row] = isd.view(ISD_GSTIN, TODAY)["distributor"]
		self.assertEqual((row["gstin"], row["period"]), (ISD_GSTIN, "052026"))
		self.assertEqual((row["received"]["cgst"], row["distributed"]["cgst"], row["difference"]["cgst"]), (9, 5, 4))
		[item] = self.codes("I1")
		self.assertEqual((item["area"], item["severity"], item["period"], item["gstin"]), ("isd", "red", "052026", ISD_GSTIN))
		self.assertEqual(item["amounts"]["sgst"], 4)
		self.assertEqual(self.codes("I1", today="2026-05-28"), [])  # the month is not over
		self.distributed(bill, 4, 4, posting_date="2026-05-30")
		self.assertEqual(self.codes("I1"), [])

	def test_distributed_next_month_leaves_the_month_red(self):
		"""Rule 39(1)(a): credit is distributed in the month it is received; a later distribution does not clear it."""
		bill = self.received()
		self.distributed(bill, 9, 9, posting_date="2026-06-02")
		self.assertEqual([i["period"] for i in self.codes("I1")], ["052026"])
		june = next(r for r in isd.view(ISD_GSTIN, TODAY)["distributor"] if r["period"] == "062026")
		self.assertEqual(june["difference"]["cgst"], -9)

	def inward(self, name_suffix, link=None, cgst=9, sgst=9):
		return frappe.get_doc(
			{"doctype": "GST Inward Supply", "company": COMPANY, "company_gstin": COMPANY_GSTIN, "classification": "ISD",
			 "doc_type": "ISD Invoice", "supplier_gstin": "24AAQCA8719H3Z9", "bill_no": f"ISD-{name_suffix}",
			 "bill_date": "2026-05-20", "is_downloaded_from_2b": 1, "return_period_2b": "052026", "cgst": cgst,
			 "sgst": sgst, "igst": 0, "cess": 0, "link_doctype": "ISD Recipient Invoice" if link else None,
			 "link_name": link}
		).insert(ignore_permissions=True)  # fmt: skip

	def recipient_invoice(self, cgst=9, sgst=9):
		doc = frappe.get_doc(
			{"doctype": "ISD Recipient Invoice", "company": COMPANY, "company_gstin": COMPANY_GSTIN,
			 "posting_date": "2026-05-20", "docstatus": 1, "name": frappe.generate_hash(length=10)}
		)  # fmt: skip
		doc.db_insert()
		for idx, (head, amount) in enumerate((("cgst", cgst), ("sgst", sgst)), 1):
			frappe.get_doc({"doctype": "ISD Tax Item", "parent": doc.name, "parenttype": "ISD Recipient Invoice",
							"parentfield": "taxes", "gst_tax_type": head, "tax_amount": amount, "idx": idx}).db_insert()  # fmt: skip
		return doc

	def test_i2_isd_credit_in_2b_with_no_recipient_invoice(self):
		missing = self.inward("1")
		booked = self.recipient_invoice()
		self.inward("2", link=booked.name)
		[row] = isd.view(COMPANY_GSTIN, TODAY)["recipient"]
		self.assertEqual((row["gstin"], row["period"], row["missing"]), (COMPANY_GSTIN, "052026", [missing.name]))
		self.assertEqual((row["in_2b"]["cgst"], row["booked"]["cgst"]), (18, 9))
		[item] = self.codes("I2")
		self.assertEqual((item["severity"], item["reference_name"], item["period"]), ("red", missing.name, "052026"))
		self.assertEqual(item["amounts"]["cgst"], 9)

	def test_api_roles(self):
		found = api.isd(COMPANY_GSTIN)
		self.assertEqual((found["distributor"], found["recipient"]), ([], []))
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.isd()
		finally:
			frappe.set_user("Administrator")

	def test_an_isd_registration_files_no_gstr1_or_gstr3b(self):
		"""Round 3, R7: an input service distributor files GSTR-6, not GSTR-1 / GSTR-3B, and distributes its credit
		instead of claiming it: no return periods or statuses, no claims, no portal (GSTR-2B / IMS / returns) data
		items, no S / L / R issues and no close step but its own ISD area."""
		from accounts_intelligence.gst import bills, close, missing, pull, red, verdict, views
		from accounts_intelligence.gst.liability import gstr3b
		from accounts_intelligence.gst.sales import gstr1

		self.assertTrue(gst.is_isd(ISD_GSTIN))
		self.assertFalse(gst.is_isd(COMPANY_GSTIN))
		self.assertIn(ISD_GSTIN, gst.company_gstins(COMPANY))
		self.assertEqual(gst.return_gstins(ISD_GSTIN), [])
		self.assertIn(COMPANY_GSTIN, gst.return_gstins())
		self.assertNotIn(ISD_GSTIN, gst.return_gstins())
		for module in (gstr1, gstr3b):
			self.assertEqual(module.return_periods(ISD_GSTIN), [])
			self.assertEqual(module.periods_list(ISD_GSTIN), [])
		bill = self.received()
		self.assertFalse(bills.is_controlled("Purchase Invoice", bills.load("Purchase Invoice", [bill.name])[bill.name]))
		self.assertEqual(red.items(ISD_GSTIN), [])
		self.assertEqual(missing.items(ISD_GSTIN, today=TODAY), [])
		self.assertFalse([i for i in missing.items(today=TODAY) if i["gstin"] == ISD_GSTIN])
		self.distributed(bill, 5, 5)
		steps = close.steps(ISD_GSTIN, "052026")["steps"]
		self.assertEqual([s["key"] for s in steps], ["others"])
		self.assertEqual({a["key"] for a in close.next_actions(ISD_GSTIN)}, {"others"})
		self.assertNotIn(ISD_GSTIN, verdict.verdict()["summary"])
		self.assertIn("ISD", pull.pull(ISD_GSTIN)["skipped"])
		self.assertEqual([i["code"] for i in isd.issues(ISD_GSTIN, TODAY)], ["I1"])  # its own area stays
		flags = {g["gstin"]: g["isd"] for g in views.boot()["gstins"]}
		self.assertEqual((flags[ISD_GSTIN], flags[COMPANY_GSTIN]), (True, False))


class TestSection20(GSTTestCase):
	"""I3 (audit 2026-12-13, section 4): from 1-4-2025 input services received for the company's other registrations
	(distinct persons, s.25(4)) come through an ISD (section 20 as substituted by the Finance Act, 2024; rule 39). A bill
	at a regular GSTIN of a company with more than one is a common service when an ISD-able SAC line (legal / accounting
	/ audit, management and IT consulting, advertising, market research, software licences) is booked to a cost centre
	the company's data places at another GSTIN, or when the bill says it is shared (common to all, shared services, all
	branches); amber, the other units' share not known. No generic account name, no split over cost centres alone.
	The company with several GSTINs and no ISD registration is one setup line; the ISD page says why an ISD GSTIN is not
	counted."""

	OWN_OTHER = "29AAQCA8719H1Z2"

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		# the class's rows roll back only at its end: the ISD address as India Compliance's fixtures have it
		frappe.db.set_value("Address", ISD_ADDRESS, {"disabled": 0, "gstin": ISD_GSTIN, "is_your_company_address": 1})
		if not frappe.db.exists("Dynamic Link", {"parent": ISD_ADDRESS, "link_doctype": "Company", "link_name": COMPANY}):
			frappe.get_doc({"doctype": "Dynamic Link", "parent": ISD_ADDRESS, "parenttype": "Address",
							"parentfield": "links", "link_doctype": "Company", "link_name": COMPANY,
							"idx": 9}).db_insert()  # fmt: skip

	def service(self, hsn, item_name="Professional services", supplier_gstin=None, **line):
		bill = self.make_pi(item_code="_Test Trading Goods 1", rate=10000)
		frappe.db.set_value("Purchase Invoice Item", {"parent": bill.name},
							{"gst_hsn_code": hsn, "item_code": "_Test Non Stock Item", "item_name": item_name, **line})  # fmt: skip
		if supplier_gstin:
			frappe.db.set_value("Purchase Invoice", bill.name, "supplier_gstin", supplier_gstin)
		return bill

	def common(self, gstin=None):
		return {i["reference_name"]: i for i in isd.issues(gstin, TODAY) if i["code"] == "I3"}

	def centre(self, name):
		"""A leaf cost centre of the test company, made once."""
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		full = f"{name} - {abbr}"
		if not frappe.db.exists("Cost Center", full):
			frappe.get_doc({"doctype": "Cost Center", "cost_center_name": name, "company": COMPANY,
							"parent_cost_center": frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 1})}).insert(
				ignore_permissions=True
			)  # fmt: skip
		return full

	def test_an_isd_able_service_whose_cost_is_another_gstins_is_i3(self):
		"""(a) An ISD-able SAC (legal / accounting / audit, consulting and IT, advertising, market research, software) at a
		GSTIN whose cost is booked to a cost centre the company's data places at another GSTIN (its name gives that
		GSTIN's state or a city of its addresses): amber, the other units' share not known."""
		karnataka = self.centre("Karnataka Branch")  # the state of 29AAQCA8719H1Z2 only
		gujarat = self.centre("Gujarat Office")  # the state of this GSTIN too: not another's
		hr = self.centre("HR")  # Haryana's code, and a department: two letters never place a cost centre
		flagged = {hsn: self.service(hsn, cost_center=karnataka)
				   for hsn in ("998221", "998212", "998311", "998314", "998361", "998371", "997331")}  # fmt: skip
		own = self.service("998221", cost_center=gujarat)
		main = self.service("998221")  # Main: placed nowhere, not judged
		department = self.service("998221", cost_center=hr)
		freight = self.service("996511", item_name="Freight inward", cost_center=karnataka)  # not ISD-able by its SAC
		stock = self.service("998314", item_code="_Test Trading Goods 1", cost_center=karnataka)
		blocked = self.service("998221", is_ineligible_for_itc=1, cost_center=karnataka)
		cross = self.service("998311", supplier_gstin=self.OWN_OTHER, cost_center=karnataka)  # the company's own GSTIN
		found = self.common()
		self.assertEqual({hsn for hsn, b in flagged.items() if b.name in found}, set(flagged))
		for bill in (own, main, department, freight, stock, blocked, cross):
			self.assertNotIn(bill.name, found)
		item = found[flagged["998221"].name]
		self.assertEqual((item["severity"], item["area"], item["gstin"]), ("amber", "isd", COMPANY_GSTIN))
		self.assertIn(self.OWN_OTHER, item["message"])
		self.assertIn(karnataka, item["message"])
		self.assertIn("section 20", item["message"])
		self.assertIn("1 April 2025", item["message"])
		self.assertIn(ISD_GSTIN, item["action"])
		self.assertIn("GSTR-6", item["action"])
		self.assertEqual({i["gstin"] for i in self.common(COMPANY_GSTIN).values()}, {COMPANY_GSTIN})
		self.assertIn("I3", law.LAW_CODES)

	def test_the_share_is_not_known_and_not_counted_as_money(self):
		"""The other units' share of a common service is not known: the issue carries no amount (the bill's ITC is only
		context, in itc) and Needs you's law-check total leaves it out."""
		bill = self.service("998221", cost_center=self.centre("Karnataka Branch"))
		item = self.common()[bill.name]
		self.assertEqual(sum(item["amounts"].values()), 0)
		self.assertFalse(item["amount_known"])
		self.assertEqual(item["itc"]["cgst"], 900)
		self.assertIn("not known", item["message"])
		from accounts_intelligence.gst import issues

		need = law.need([issues.normalise(item)], COMPANY_GSTIN)
		self.assertEqual(need["count"], 1)
		self.assertIsNone(need["amount"])

	def test_explicit_words_on_the_bill_are_i3(self):
		"""(b) The bill says it is shared ("common to all branches", "shared services", "all units"): I3 whatever the
		cost centre; a generic expense account (Legal Expenses), the head office's own rent and a common area are not."""
		common = self.service("998599", item_name="Security services common to all branches")
		shared = self.service("998311", item_name="IT support")
		frappe.db.set_value("Purchase Invoice", shared.name, "remarks", "Shared services for all units, Q3")
		legal = self.service("998212", item_name="Professional fees", expense_account=self.expense("Legal Expenses"))
		audit = self.service("", item_name="Statutory audit fee FY 2025-26")
		ho_rent = self.service("997212", item_name="Head office rent")
		cam = self.service("997212", item_name="Common area maintenance charges")
		found = self.common()
		self.assertIn(common.name, found)
		self.assertIn(shared.name, found)
		self.assertIn("common to all", found[common.name]["message"])
		for bill in (legal, audit, ho_rent, cam):
			self.assertNotIn(bill.name, found)

	def expense(self, name):
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		full = f"{name} - {abbr}"
		if not frappe.db.exists("Account", full):
			parent = frappe.db.get_value("Account", {"company": COMPANY, "is_group": 1, "root_type": "Expense"}, "name")
			frappe.get_doc({"doctype": "Account", "account_name": name, "company": COMPANY, "parent_account": parent,
							"root_type": "Expense", "account_type": "Expense Account"}).insert(ignore_permissions=True)  # fmt: skip
		return full

	def test_more_than_one_cost_centre_is_not_more_than_one_gstin(self):
		from india_compliance.gst_india.utils.tests import create_purchase_invoice

		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
		branch = self.centre("AI Test Branch")
		lines = [{"item_code": "_Test Non Stock Item", "qty": 1, "rate": 5000, "gst_hsn_code": "998221",
				  "cost_center": cc, "expense_account": f"Cost of Goods Sold - {abbr}"} for cc in (f"Main - {abbr}", branch)]  # fmt: skip
		frappe.db.set_single_value("Buying Settings", "allow_multiple_items", 1)
		split = create_purchase_invoice(items=lines, is_in_state=1)
		lines[1]["cost_center"] = self.centre("Karnataka Branch")
		shared = create_purchase_invoice(items=lines, is_in_state=1)
		found = self.common()
		self.assertNotIn(split.name, found)
		self.assertIn(shared.name, found)

	def test_one_regular_gstin_needs_no_isd(self):
		bill = self.service("998221", cost_center=self.centre("Karnataka Branch"))
		with patch.object(gst, "company_gstins", return_value=[COMPANY_GSTIN, ISD_GSTIN]):
			self.assertNotIn(bill.name, self.common())
			self.assertTrue(isd.setup_item()["done"])

	def test_from_1_april_2025(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "012025")
		self.assertEqual(str(isd.section_20_from()), "2025-04-01")
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042026")
		self.assertEqual(str(isd.section_20_from()), "2026-04-01")

	def test_several_gstins_and_no_isd_registration_is_a_setup_line(self):
		self.assertTrue(isd.setup_item()["done"])
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 1)
		item = isd.setup_item()
		self.assertEqual((item["key"], item["done"], item["gstin"]), ("isd_registration", False, None))
		self.assertIn("Input Service Distributor", item["detail"])
		self.assertIn("section 20", item["detail"])
		self.assertEqual(isd.view(None, TODAY)["setup"], item)
		bill = self.service("998221", cost_center=self.centre("Karnataka Branch"))
		self.assertIn("register", self.common()[bill.name]["action"].lower())

	def test_the_isd_page_says_why_an_isd_gstin_is_not_counted(self):
		def why():
			view = isd.view(None, TODAY)
			return view, [r for r in view["registrations"] if r["gstin"] == ISD_GSTIN]

		view, [row] = why()
		self.assertTrue(row["counted"] and row["isd"])
		self.assertIsNone(view["note"])
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 1)  # disabled
		_view, [row] = why()
		self.assertFalse(row["counted"])
		self.assertIn("disabled", row["why"])
		frappe.db.set_value("Address", ISD_ADDRESS, "disabled", 0)
		frappe.db.delete("Dynamic Link", {"parent": ISD_ADDRESS, "parenttype": "Address", "link_doctype": "Company"})
		_view, [row] = why()  # not linked to the company
		self.assertFalse(row["counted"])
		self.assertIn("Links", row["why"])
		# the reviewer's Delhi ISD 07AAJCK9474A2ZC: of another PAN than the company's, on the company's ISD address
		self.setUp()
		frappe.db.sql("update `tabAddress` set gstin = '' where gstin = %s and name != %s", (ISD_GSTIN, ISD_ADDRESS))
		frappe.db.set_value("Address", ISD_ADDRESS, "gstin", "07AAJCK9474A2ZC")
		view, rows = why()
		self.assertEqual(rows, [])
		[other] = [r for r in view["registrations"] if r["address"] == ISD_ADDRESS]
		self.assertIsNone(other["gstin"])  # another PAN's GSTIN is never shown, its address is
		self.assertIn("another PAN", other["why"])
		self.assertIn("No ISD registration", view["note"])
		# on no address at all
		frappe.db.delete("Dynamic Link", {"parent": ISD_ADDRESS, "parenttype": "Address"})
		frappe.db.set_value("Address", ISD_ADDRESS, "is_your_company_address", 0)
		view, rows = why()
		self.assertEqual((rows, [r for r in view["registrations"] if r["address"] == ISD_ADDRESS]), ([], []))
		self.assertIn("No ISD registration", view["note"])
		self.assertIn("Input Service Distributor", view["note"])
