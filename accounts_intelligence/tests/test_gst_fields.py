"""Tests for the GST claim register's fields and settings: the five register fields on every bill doctype
India Compliance claims ITC on, and the GST section of Accounts Intelligence Settings."""

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import fields
from accounts_intelligence.tests.test_auth import FrappeTestCase

READ_ONLY = {"ai_itc_status", "ai_itc_claimed_in", "ai_itc_claim_source"}
ALL = [
	"ai_itc_status",
	"ai_itc_claimed_in",
	"ai_itc_claim_source",
	"ai_itc_defer_reason",
	"ai_itc_defer_note",
]


DEFAULTS = {"gst_enabled": 0, "gst_start_period": None, "gst_tolerance": 1, "gst_pull_enabled": 0}


class TestGSTFields(FrappeTestCase):
	# fields.setup() alters tables, and MariaDB commits on that: the settings these tests change must be back
	# to their defaults around every test, or a commit in the middle of the class keeps them.
	def setUp(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", DEFAULTS)

	def tearDown(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", DEFAULTS)

	def test_fields_exist_on_all_three_doctypes(self):
		fields.setup()
		for doctype in gst.DOCTYPES:
			meta = frappe.get_meta(doctype, cached=False)
			for fieldname in ALL:
				df = meta.get_field(fieldname)
				self.assertIsNotNone(df, f"{doctype}.{fieldname} missing")
				self.assertEqual(df.no_copy, 1, f"{doctype}.{fieldname} must be no_copy")
				self.assertEqual(df.allow_on_submit, 1, f"{doctype}.{fieldname} must allow on submit")
				self.assertEqual(df.read_only, 1 if fieldname in READ_ONLY else 0, f"{doctype}.{fieldname}")

	def test_status_and_source_options(self):
		meta = frappe.get_meta("Purchase Invoice", cached=False)
		self.assertEqual(
			meta.get_field("ai_itc_status").options.split("\n"), ["", "Unclaimed", "Claimed", "Not claimable"]
		)
		self.assertEqual(
			meta.get_field("ai_itc_claim_source").options.split("\n"), ["", "Claim", "Opening (IC)"]
		)

	def test_defer_reason_options_verbatim(self):
		options = frappe.get_meta("Bill of Entry", cached=False).get_field("ai_itc_defer_reason").options
		self.assertEqual(
			options.split("\n"),
			[
				"",
				"Awaiting portal",
				"Goods/services not received - Sec 16(2)(b)",
				"Payment pending over 180 days - Rule 37",
				"Disputed / supplier to issue CN",
				"Supplier to amend",
				"Missed in an earlier return",
				"Other",
			],
		)
		self.assertEqual(gst.DEFER_REASONS, options.split("\n")[1:])

	def test_setup_is_idempotent(self):
		fields.setup()
		fields.setup()
		for doctype in gst.DOCTYPES:
			for fieldname in ALL:
				self.assertEqual(frappe.db.count("Custom Field", {"dt": doctype, "fieldname": fieldname}), 1)

	def test_start_period_default(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_start_period", None)
		today = getdate()
		fy_start_year = today.year if today.month >= 4 else today.year - 1
		self.assertEqual(gst.start_period(), f"04{fy_start_year}")
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_start_period", "072026")
		self.assertEqual(gst.start_period(), "072026")

	def test_enabled_follows_setting(self):
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_enabled", 0)
		self.assertFalse(gst.enabled())
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_enabled", 1)
		self.assertTrue(gst.enabled())

	def test_tolerance_default_is_one_rupee(self):
		"""Round 2 review, minors: ₹1 only when the tolerance was never set; 0 is a tolerance (exact, to the paisa: every
		check reads "differs" as >= tolerance)."""
		frappe.db.delete("Singles", {"doctype": "Accounts Intelligence Settings", "field": "gst_tolerance"})
		self.assertEqual(gst.tolerance(), 1.0)
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_tolerance", 0)
		self.assertEqual(gst.tolerance(), 0.01)
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_tolerance", 2.5)
		self.assertEqual(gst.tolerance(), 2.5)
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_tolerance", 1)

	def test_site_company_ignores_user_defaults(self):
		"""Review #2: the site's company must not change with the logged-in user's own defaults."""
		company = gst.site_company()
		frappe.defaults.set_user_default("company", "Some Other Company")
		try:
			self.assertEqual(gst.site_company(), company)
		finally:
			frappe.defaults.clear_user_default("company")

	def test_enabled_false_without_accounts_intelligence(self):
		"""Review #3: on a site with India Compliance but not this app, enabled() is False and never raises."""
		frappe.db.set_single_value("Accounts Intelligence Settings", "gst_enabled", 1)
		apps = [a for a in frappe.get_installed_apps() if a != "accounts_intelligence"]
		missing = frappe.DoesNotExistError("DocType Accounts Intelligence Settings not found")
		with (
			patch("frappe.get_installed_apps", return_value=apps),
			patch("frappe.db.get_single_value", side_effect=missing),
		):
			self.assertFalse(gst.enabled())
