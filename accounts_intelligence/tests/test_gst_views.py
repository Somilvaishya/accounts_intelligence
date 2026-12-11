"""Tests for the GST dashboard's data: boot, tabs Claimed / Unclaimed / Not claimable / Portal only, overview
tiles, the bill drawer, claim-all-ready and the GSTR-3B Table 4 preview."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, register, views
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period


class TestViews(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})

	def ready(self):
		bill = self.make_pi()
		self.make_inward(
			bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		return bill

	def row(self, tab, name):
		return next(r for r in views.claims(tab)["rows"] if r["name"] == name)

	def test_boot(self):
		boot = views.boot()
		self.assertTrue(boot["enabled"])
		self.assertEqual(boot["company"], COMPANY)
		self.assertIn(COMPANY_GSTIN, [g["gstin"] for g in boot["gstins"]])
		self.assertEqual(boot["gstins"][0]["state"], "Gujarat")
		self.assertEqual(boot["latest_period"], this_period())
		self.assertTrue(boot["can_act"])

	def test_unclaimed_row_ready_for_this_period(self):
		bill = self.ready()
		row = self.row("Unclaimed", bill.name)
		self.assertEqual(row["ready_for"], this_period())
		self.assertIsNone(row["step"])
		self.assertEqual((row["cgst"], row["sgst"]), (9, 9))
		self.assertEqual(row["supplier_gstin"], "24AABCR6898M1ZN")
		self.assertEqual(
			row["supplier_name"], frappe.db.get_value("Supplier", bill.supplier, "supplier_name")
		)

	def test_unclaimed_row_stuck_at_step(self):
		bill = self.make_pi()
		row = self.row("Unclaimed", bill.name)
		self.assertIsNone(row["ready_for"])
		self.assertEqual(row["step"], 1)
		self.assertIn("not matched", row["why"])

	def test_claimed_tab(self):
		bill = self.ready()
		register.claim("Purchase Invoice", [bill.name], this_period())
		row = self.row("Claimed", bill.name)
		self.assertEqual(
			(row["claimed_in"], row["source"], row["ic_period"]), (this_period(), "Claim", this_period())
		)
		self.assertNotIn(bill.name, [r["name"] for r in views.claims("Unclaimed")["rows"]])

	def test_not_claimable_and_portal_only_tabs(self):
		composition = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		self.assertTrue(self.row("Not claimable", composition.name))
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		self.assertEqual(self.row("Portal only", doc.name)["doctype"], "GST Inward Supply")

	def test_period_filter(self):
		bill = self.ready()
		self.assertTrue(self.row("Unclaimed", bill.name))
		rows = views.claims("Unclaimed", from_period="042026", to_period="052026")["rows"]
		self.assertNotIn(bill.name, [r["name"] for r in rows])

	def test_totals(self):
		bill = self.ready()
		result = views.claims("Unclaimed")
		self.assertEqual(result["totals"]["count"], len(result["rows"]))
		self.assertGreaterEqual(result["totals"]["cgst"], 9)
		self.assertTrue(bill)

	def test_overview_tiles(self):
		bill = self.ready()
		overview = views.overview()
		tiles = next(g for g in overview["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]
		self.assertGreaterEqual(tiles["ready"]["count"], 1)
		register.claim("Purchase Invoice", [bill.name], this_period())
		after = next(g for g in views.overview()["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]
		self.assertEqual(after["claimed"]["count"], tiles["claimed"]["count"] + 1)
		self.assertEqual(after["ready"]["count"], tiles["ready"]["count"] - 1)
		self.assertIn("missing", overview)
		self.assertIn("red", overview["gstins"][0])

	def test_overview_setup_lists_foreign_gstins(self):
		from accounts_intelligence.tests.gst_helpers import SUPPLIER_GSTIN
		from accounts_intelligence.tests.test_gst_company import _company_address

		self.assertEqual(views.overview()["setup"], [])
		address = _company_address(SUPPLIER_GSTIN)
		try:
			self.assertEqual(
				views.overview()["setup"],
				[{"gstin": SUPPLIER_GSTIN, "pan": SUPPLIER_GSTIN[2:12], "addresses": [address]}],
			)
			# a GSTIN of another PAN is not the company's: endpoints taking a GSTIN refuse it
			for call in (
				lambda: api.overview(SUPPLIER_GSTIN),
				lambda: api.claims("Unclaimed", SUPPLIER_GSTIN),
				lambda: api.red_list(SUPPLIER_GSTIN),
				lambda: api.missing_data(SUPPLIER_GSTIN),
				lambda: api.filed_periods(SUPPLIER_GSTIN),
				lambda: api.portal_status(SUPPLIER_GSTIN),
				lambda: api.table4(SUPPLIER_GSTIN, this_period()),
			):
				with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
					call()
		finally:
			frappe.delete_doc("Address", address, force=True, ignore_permissions=True)

	def test_bill_detail(self):
		bill = self.ready()
		detail = views.bill("Purchase Invoice", bill.name)
		self.assertEqual([s["step"] for s in detail["steps"]], [1, 2, 3, 4])
		self.assertTrue(all(s["ok"] for s in detail["steps"]))
		self.assertEqual(detail["target_period"], this_period())
		self.assertIsNone(detail["refusal"])
		self.assertTrue(detail["document"]["name"])

	def test_claim_ready_claims_only_ready_bills(self):
		ready, stuck = self.ready(), self.make_pi()
		result = api.claim_ready(COMPANY_GSTIN, this_period())
		self.assertIn(ready.name, result["claimed"])
		self.assertNotIn(stuck.name, result["claimed"])

	def test_table4_preview(self):
		bill = self.ready()
		register.claim("Purchase Invoice", [bill.name], this_period())
		table = views.table4(COMPANY_GSTIN, this_period())
		self.assertGreaterEqual(table["books"]["4A"]["OTH"]["cgst"], 9)
		self.assertIsNone(table["record"])

	def test_view_roles_required(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				api.dashboard_boot()
		finally:
			frappe.set_user("Administrator")

	def test_bill_detail_sends_whole_tax_and_signed_document(self):
		"""The drawer compares GSTR-2B with the bill's whole tax, credit notes negated (as R9 does)."""
		bill = self.ready()
		detail = views.bill("Purchase Invoice", bill.name)
		self.assertEqual(detail["tax"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(detail["document_amounts"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})

	def test_missing_dates_are_null_not_the_text_none(self):
		doc = self.make_inward(
			self.make_pi(), return_period_2b=this_period(), is_downloaded_from_2b=1, link_doctype=None,
			link_name=None, bill_date=None,
		)  # fmt: skip
		self.assertIsNone(self.row("Portal only", doc.name)["bill_date"])


class TestPageAccess(GSTTestCase):
	"""A company site serves /intelligence for the GST pages when GST control is on (spec section 12)."""

	def setUp(self):
		from accounts_intelligence.tests.test_roles import _user

		self.saved = frappe.db.get_value(gst.SETTINGS, gst.SETTINGS, ["mode", "server_url"], as_dict=True)
		frappe.db.set_single_value(
			gst.SETTINGS, {"mode": "Client", "server_url": "https://server.example.com", "gst_enabled": 1}
		)
		_user("ai-gst-accounts-user@example.com", ["Accounts User"])
		_user("ai-gst-nobody@example.com", [])

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value(gst.SETTINGS, self.saved)

	def page(self):
		from unittest.mock import patch

		from accounts_intelligence.tests.test_roles import _page

		with patch("frappe.db.commit"):  # the page commits its CSRF token; the test database must not
			return _page()

	def test_client_serves_gst_pages_to_accounts_user(self):
		frappe.set_user("ai-gst-accounts-user@example.com")
		self.assertIsNone(self.page())
		from accounts_intelligence import roles

		self.assertTrue(roles.check_app_permission())

	def test_client_without_gst_still_redirects(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		frappe.set_user("ai-gst-accounts-user@example.com")
		with self.assertRaises(frappe.PermissionError):
			self.page()

	def test_no_role_refused(self):
		frappe.set_user("ai-gst-nobody@example.com")
		with self.assertRaises(frappe.PermissionError):
			self.page()

	def test_page_context_tells_the_app_the_mode(self):
		from unittest.mock import patch

		from accounts_intelligence.www import intelligence

		frappe.set_user("ai-gst-accounts-user@example.com")
		with patch("frappe.db.commit"):
			context = intelligence.get_context(frappe._dict())
		self.assertEqual((context.ai_mode, context.gst_enabled), ("Client", 1))
