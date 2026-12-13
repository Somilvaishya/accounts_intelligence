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
		self.assertTrue(boot["can_edit_settings"])

	def test_boot_says_who_may_edit_the_settings(self):
		"""Fresh review fix pass: mapping GST account roles needs the Settings' write permission (System Manager,
		Accounts Intelligence Manager), not an Accounts Manager's: the page shows "Map these" only to them."""
		from accounts_intelligence.tests.test_gst_api import _user

		manager = _user("gst-settings-am@example.com", ["Accounts Manager"])
		ai_manager = _user("gst-settings-aim@example.com", ["Accounts Intelligence Manager"])
		try:
			frappe.set_user(manager)
			self.assertFalse(views.boot()["can_edit_settings"])
			frappe.set_user(ai_manager)
			self.assertTrue(views.boot()["can_edit_settings"])
		finally:
			frappe.set_user("Administrator")

	def test_boot_titles_every_issue_code_and_says_where_pulls_are_turned_on(self):
		"""Round 3, B4: every code the GST code can raise has a one-line title; pulls on or off and where to turn them on."""
		import os
		import re

		root = os.path.dirname(gst.__file__)
		raised = set()
		for folder, _dirs, files in os.walk(root):
			for name in files:
				if name.endswith(".py"):
					with open(os.path.join(folder, name)) as source:
						raised |= set(re.findall(r'"([RDSEHLVJITAY][0-9]{1,2})"', source.read()))
		boot = views.boot()
		self.assertTrue(raised)
		# a retired code is named only to be dropped from an older site's snapshot: never raised (none today; D13, TDS /
		# TCS, is back since 2026-12-13)
		from accounts_intelligence.gst.gst_sync import RETIRED_CODES

		self.assertEqual(raised - set(boot["codes"]) - RETIRED_CODES, set())
		self.assertEqual(RETIRED_CODES & set(boot["codes"]), set())
		self.assertTrue(all(isinstance(t, str) and t and "\n" not in t for t in boot["codes"].values()))
		self.assertEqual(boot["codes"]["D2"], "Filing status not known")
		self.assertIsInstance(boot["pulls_enabled"], bool)
		self.assertEqual(boot["settings_route"], "/app/accounts-intelligence-settings")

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
				[{"addresses": [address]}],  # owner 2026-12-12: the other PAN's GSTIN is never shown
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

	def test_claim_ready_starts_at_the_start_period(self):
		"""Round 3, R13: claim-all-ready (and the Table 4 preview's "if every ready bill is claimed") take the bills the
		Ready tab and close step 6 list: posted from the GST start period on. A bill posted before it is not claimed in
		bulk (whether a return before the start claimed it is not known, R0)."""
		from accounts_intelligence.gst import periods

		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", this_period())
		before = self.make_pi(posting_date=periods.to_date(periods.shift(this_period(), -1)), set_posting_time=1)
		self.make_inward(
			before, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		ready = self.ready()
		self.assertNotIn(before.name, [r["name"] for r in views.claims("Unclaimed")["rows"]])
		names = views.ready_names(COMPANY_GSTIN, this_period()).get("Purchase Invoice", [])
		self.assertIn(ready.name, names)
		self.assertNotIn(before.name, names)
		result = api.claim_ready(COMPANY_GSTIN, this_period())
		self.assertNotIn(before.name, result["claimed"])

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


class TestLateClaims(GSTTestCase):
	"""Bills missed in a filed GSTR-3B: Ready (open period) vs Missed (filed period) vs Stuck, and late claims
	into the latest open period with the defer reason "Missed in an earlier return"."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("Accounts Intelligence GST Period")

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})  # a quarterly preference must not leak
		super().tearDown()

	def file(self, period):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA" + period}
		).insert(ignore_permissions=True)  # fmt: skip

	def quarterly(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
			 "return_period": "062026", "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip

	def bill(self, posted, period_2b):
		bill = self.make_pi(posting_date=posted, set_posting_time=1)
		self.make_inward(
			bill, return_period_2b=period_2b, ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		return bill

	def row(self, name, **kw):
		return next(r for r in views.claims("Unclaimed", **kw)["rows"] if r["name"] == name)

	def test_bill_missed_in_a_filed_return_is_claimed_late(self):
		bill = self.bill("2026-10-15", "102026")
		self.file("102026")
		row = self.row(bill.name)
		self.assertEqual((row["ready_for"], row["ready_kind"]), ("102026", "filed"))
		# the first open return after the filed one (November, not filed yet), not the current month
		self.assertEqual((row["late_period"], row["late_ok"], row["late_why"]), ("112026", True, None))
		result = api.claim_late("Purchase Invoice", frappe.as_json([bill.name]))
		self.assertEqual(result, {"claimed": [bill.name], "refused": {}, "period": "112026"})
		self.assertEqual(
			frappe.db.get_value(
				"Purchase Invoice", bill.name,
				["ai_itc_status", "ai_itc_claimed_in", "ai_itc_defer_reason", "ai_itc_defer_note"],
			),
			(gst.STATUS_CLAIMED, "112026", gst.MISSED_EARLIER, "Late claim: missed in the return of its period"),
		)  # fmt: skip

	def test_late_claim_skips_every_filed_return(self):
		bill = self.bill("2026-10-15", "102026")
		self.file("102026")
		self.file("112026")
		self.assertEqual(self.row(bill.name)["late_period"], this_period())
		self.assertEqual(api.claim_late("Purchase Invoice", [bill.name])["period"], this_period())

	def test_bill_ready_for_the_open_period(self):
		bill = self.bill(frappe.utils.getdate(), this_period())
		row = self.row(bill.name)
		self.assertEqual((row["ready_for"], row["ready_kind"], row["late_ok"]), (this_period(), "open", True))

	def test_stuck_bill_late_claim_refused_and_reason_kept(self):
		bill = self.make_pi()
		register.set_defer("Purchase Invoice", bill.name, gst.AWAITING_PORTAL)
		row = self.row(bill.name)
		self.assertIsNone(row["ready_kind"])
		self.assertFalse(row["late_ok"])
		self.assertIn("not matched", row["late_why"])
		result = api.claim_late("Purchase Invoice", [bill.name])
		self.assertEqual(result["claimed"], [])
		self.assertIn(bill.name, result["refused"])
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", bill.name, "ai_itc_defer_reason"), gst.AWAITING_PORTAL
		)

	def test_overview_ready_missed_and_unclaimed_add_up(self):
		self.bill("2026-10-15", "102026")
		self.file("102026")
		self.bill(frappe.utils.getdate(), this_period())
		self.make_pi()
		tiles = next(g for g in views.overview()["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]
		rows = [r for r in views.claims("Unclaimed")["rows"] if r["gstin"] == COMPANY_GSTIN]
		self.assertGreaterEqual(tiles["missed"]["count"], 1)
		self.assertGreaterEqual(tiles["ready"]["count"], 1)
		self.assertGreaterEqual(tiles["unclaimed"]["count"], 1)
		self.assertEqual(
			tiles["ready"]["count"] + tiles["missed"]["count"] + tiles["unclaimed"]["count"], len(rows)
		)
		self.assertEqual(tiles["missed"]["count"], sum(1 for r in rows if r["ready_kind"] == "filed"))

	def lock(self, period):
		"""File the period and lock it: its tie-out gap explained."""
		from accounts_intelligence.gst import tieout
		from accounts_intelligence.tests.test_gst_tieout import retsum

		self.file(period)
		self.assertEqual(
			tieout.store_filed(COMPANY_GSTIN, period, retsum(oth=(0, 999, 999, 0))).status, "Gap"
		)
		tieout.explain(COMPANY_GSTIN, period, "Test: gap accepted")

	def test_bill_missed_in_a_locked_return_is_missed_not_stuck(self):
		"""Final review 1: a locked filed return refuses any claim into it, so the late claim is the way to claim
		the bill: it is missed (ready for its locked period, kind "filed"), not stuck, and every count agrees."""
		bill = self.bill("2026-10-15", "102026")
		self.lock("102026")
		row = self.row(bill.name)
		self.assertEqual(
			(row["ready_for"], row["ready_kind"], row["step"], row["why"]), ("102026", "filed", None, None)
		)
		self.assertEqual((row["late_period"], row["late_ok"]), ("112026", True))
		tiles = next(g for g in views.overview()["gstins"] if g["gstin"] == COMPANY_GSTIN)["tiles"]
		rows = [r for r in views.claims("Unclaimed")["rows"] if r["gstin"] == COMPANY_GSTIN]
		self.assertEqual(tiles["missed"]["count"], sum(1 for r in rows if r["ready_kind"] == "filed"))
		self.assertEqual(
			tiles["ready"]["count"] + tiles["missed"]["count"] + tiles["unclaimed"]["count"], len(rows)
		)
		# nothing can go into the locked return itself: claim-all-ready and Table 4 leave it out
		self.assertEqual(views.ready_names(COMPANY_GSTIN, "102026"), {})
		self.assertEqual(api.claim_late("Purchase Invoice", [bill.name])["claimed"], [bill.name])

	def test_missed_bill_whose_late_claim_is_refused_is_stuck(self):
		"""Final review 1: missed means it can be claimed late (late_ok). A bill of a filed return whose late
		claim is refused is stuck, with the late claim's reason."""
		from unittest.mock import patch

		from accounts_intelligence.gst import chain

		bill = self.bill("2026-10-15", "102026")
		self.file("102026")
		real, refusal = chain.claim_refusal, "Step 4: refused in 112026 (test)."

		def refuse_november(doctype, row, doc, period):
			return refusal if period == "112026" else real(doctype, row, doc, period)

		with patch.object(chain, "claim_refusal", side_effect=refuse_november):
			row = self.row(bill.name)
		self.assertEqual((row["ready_for"], row["ready_kind"], row["late_ok"]), (None, None, False))
		self.assertEqual((row["step"], row["why"]), (4, refusal))

	def test_quarterly_filer_claims_late_in_the_quarter_end_period(self):
		"""Review focus 1: mid-quarter (November) the late claim goes into the quarter's period 122026."""
		from unittest.mock import patch

		from accounts_intelligence.gst import periods

		self.quarterly()
		bill = self.bill("2026-08-10", "082026")
		self.file("092026")
		with patch.object(periods, "latest_open_period", return_value="112026"):
			row = self.row(bill.name)
			self.assertEqual((row["ready_for"], row["ready_kind"]), ("092026", "filed"))
			self.assertEqual((row["late_period"], row["late_ok"]), ("122026", True), row["late_why"])
			result = api.claim_late("Purchase Invoice", [bill.name])
		self.assertEqual((result["claimed"], result["period"]), ([bill.name], "122026"))

	def test_locked_refusal_says_why_it_is_locked(self):
		"""Round 3 (deferred minor 9): a period locked by its tie-out is not 'before the GST start period'."""
		from accounts_intelligence.gst import bills, chain

		bill = self.bill("2026-10-15", "102026")
		self.lock("102026")
		row = bills.load("Purchase Invoice", [bill.name])[bill.name]
		why = chain.claim_refusal("Purchase Invoice", row, None, "102026")
		self.assertIn("tied out", why)
		self.assertNotIn("before the GST start period", why)
		self.assertIn("before the GST start period", chain.claim_refusal("Purchase Invoice", row, None, "032026"))

	def test_late_claim_refused_when_no_return_is_open(self):
		"""Round 3 (deferred minor 9): with every return up to the open one filed, a late claim must not go into a
		filed return that was filed without the bill; it is refused with that reason and the bill keeps its own."""
		bill = self.bill("2026-10-15", "102026")
		for period in ("102026", "112026", this_period()):
			self.file(period)
		result = api.claim_late("Purchase Invoice", [bill.name])
		self.assertEqual(result["claimed"], [])
		self.assertIn("No open GSTR-3B", result["refused"][bill.name])
		status, reason = frappe.db.get_value("Purchase Invoice", bill.name, ["ai_itc_status", "ai_itc_defer_reason"])
		self.assertEqual(status, gst.STATUS_UNCLAIMED)
		self.assertNotEqual(reason, gst.MISSED_EARLIER)
		self.assertFalse(self.row(bill.name)["late_ok"])

	def test_refused_late_claim_keeps_a_reason_set_meanwhile(self):
		"""Round 3 (deferred minor 8): the reason set for the late claim is taken back only while it is still the
		one this call wrote; a reason someone set in between stays."""
		from unittest.mock import patch

		bill = self.bill("2026-10-15", "102026")
		self.file("102026")
		other = "Goods/services not received - Sec 16(2)(b)"

		def concurrent_edit_then_refuse(doctype, names, period):
			frappe.db.set_value(doctype, bill.name, {"ai_itc_defer_reason": other, "ai_itc_defer_note": "set by a colleague"})
			return {"claimed": [], "refused": {bill.name: "refused (test)"}}

		with patch.object(register, "claim", side_effect=concurrent_edit_then_refuse):
			result = register.claim_late("Purchase Invoice", [bill.name])
		self.assertEqual(result["refused"], {bill.name: "refused (test)"})
		self.assertEqual(
			frappe.db.get_value("Purchase Invoice", bill.name, ["ai_itc_defer_reason", "ai_itc_defer_note"]),
			(other, "set by a colleague"),
		)


class TestPortalMatrix(GSTTestCase):
	"""Round 2 review, minors: a quarterly filer's month shows its quarter's GSTR-3B (the month is filed with it)."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def test_a_month_of_a_quarter_shows_the_quarters_return(self):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
						"return_period": "092026", "filing_status": "Filed", "acknowledgement_number": "AAQ",
						"filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip
		months = {m["period"]: m for m in views.portal(COMPANY_GSTIN)[0]["months"]}
		for month in ("072026", "082026", "092026"):
			self.assertEqual((months[month]["gstr3b"], months[month]["return_period"]), ("filed", "092026"), month)

	def test_last_download_shows_downloads_made_outside_the_pull(self):
		"""Round 3, B6 (GGIL: "Last pull: never" next to downloaded months): the pull's own time (last_pull) is kept
		apart from the latest download of the GSTIN's portal data by anyone (India Compliance's own screens too)."""
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		row = views.portal(COMPANY_GSTIN)[0]
		self.assertIsNone(row["last_download"])
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": "082026", "last_updated_on": "2026-10-16 15:18:55"}).insert(ignore_permissions=True)  # fmt: skip
		row = views.portal(COMPANY_GSTIN)[0]
		self.assertEqual(row["last_download"], "2026-10-16 15:18:55")
		self.assertIsNone(row.get("last_pull"))
		overview = views.overview(COMPANY_GSTIN)["gstins"][0]
		self.assertEqual(overview["last_download"], "2026-10-16 15:18:55")
