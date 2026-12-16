"""The GST Manager role: every GST action of the GST section, read only on the documents and reports GST work reads,
and no right to make, change, submit or cancel an invoice or a journal entry (owner 2026-12-16: "complete access
to gst related documents including gst sales and purchase register but in read only ... keep it tight")."""

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import api, ims_guard, role, views
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period

GST_USER = "ai-gst-manager-role@example.com"
CLERK = "ai-gst-role-clerk@example.com"
DOCUMENTS = (
	"Sales Invoice",
	"Purchase Invoice",
	"Journal Entry",
	"Payment Entry",
	"Bill of Entry",
	"GST Inward Supply",
)
CHANGES = ("create", "write", "submit", "cancel", "delete", "amend")


def _user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "GST", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	user.add_roles(*roles)
	return email


def _report_permitted(report):
	return bool(frappe.get_doc("Report", report).is_permitted())


class TestGSTManagerRole(GSTTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		role.setup()

	def setUp(self):
		frappe.set_user(_user(GST_USER, [role.GST_MANAGER]))

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_role_has_desk_access(self):
		self.assertEqual(frappe.db.get_value("Role", role.GST_MANAGER, "desk_access"), 1)

	def test_every_gst_action_of_the_gst_section(self):
		for roles in (api.VIEW_ROLES, api.EXPLAIN_ROLES, api.ACT_ROLES):
			api.require(roles)
		boot = views.boot()
		self.assertTrue(boot["can_act"])
		self.assertTrue(boot["can_explain"])

	def test_settings_stay_closed(self):
		self.assertFalse(views.boot()["can_edit_settings"])
		for doctype in (gst.SETTINGS, "GST Settings"):
			self.assertFalse(frappe.has_permission(doctype, "write"), doctype)

	def test_documents_read_only(self):
		for doctype in DOCUMENTS:
			for right in ("read", "report", "export"):
				self.assertTrue(frappe.has_permission(doctype, right), f"{doctype} {right}")
			for right in CHANGES:
				self.assertFalse(frappe.has_permission(doctype, right), f"{doctype} {right}")

	def test_ims_and_matching_tools_open(self):
		"""India Compliance checks write on these before an IMS action, an upload or a match; they change no document."""
		for doctype in ("GST Invoice Management System", "Purchase Reconciliation Tool", "GST Return Log"):
			self.assertTrue(frappe.has_permission(doctype, "write"), doctype)
		ims_guard._check_upload_permission()

	def test_portal_login_passes_india_compliances_check(self):
		"""India Compliance's login start needs read on Company and on GST Inward Supply for the GSTIN's company
		(validate_gstin_permission); no portal call is made here."""
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		with patch("india_compliance.gst_india.api_classes.taxpayer_base.TaxpayerBaseAPI") as taxpayer:
			taxpayer.return_value.autheticate_with_otp.return_value = {"error_type": "otp_requested"}
			self.assertEqual(api.request_otp(COMPANY_GSTIN), {"error_type": "otp_requested"})
		taxpayer.assert_called_once_with(COMPANY_GSTIN)

	def test_reads_the_apps_gst_records(self):
		for doctype in frappe.get_all(
			"DocType",
			{"module": "Accounts Intelligence", "istable": 0, "name": ("like", "%GST%")},
			pluck="name",
		):
			self.assertTrue(frappe.has_permission(doctype, "read"), doctype)
			self.assertFalse(frappe.has_permission(doctype, "delete"), doctype)

	def test_records_a_notice(self):
		from frappe.utils import add_days

		row = api.case_save({"kind": "Notice", "form": "DRC-01", "reference_no": "ZD0712260009", "gstin": COMPANY_GSTIN,
							 "issued_on": str(add_days(getdate(), -5)), "status": "Pending", "subject": "Short payment"})  # fmt: skip
		self.assertEqual(api.case_save({"name": row["name"], "status": "Replied"})["status"], "Replied")

	def test_claims_without_submit_right(self):
		frappe.set_user("Administrator")
		pi = self.make_pi()
		self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="Accepted",
			previous_ims_action="Accepted",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		frappe.set_user(GST_USER)
		self.assertFalse(frappe.has_permission("Purchase Invoice", "submit"))
		result = api.claim("Purchase Invoice", [pi.name], this_period())
		self.assertEqual(result["claimed"], [pi.name], result)

	def test_defer_reason_without_submit_right(self):
		frappe.set_user("Administrator")
		pi = self.make_pi()
		frappe.set_user(GST_USER)
		api.defer("Purchase Invoice", pi.name, "Other", "waiting for the supplier")
		self.assertEqual(frappe.db.get_value("Purchase Invoice", pi.name, "ai_itc_defer_reason"), "Other")

	def test_gst_registers_run(self):
		from frappe.desk.query_report import run

		today = getdate()
		filters = {"company": COMPANY, "date_range": [today, today], "from_date": today, "to_date": today}
		for report, extra in (
			("GST Sales Register", {}),
			(
				"GST Purchase Register",
				{"filter_by": "Posting Date", "summary_by": "Summary by Item", "sub_section": "4"},
			),
		):
			self.assertIn("result", run(report, filters={**filters, **extra}), report)

	def test_every_gst_report_open(self):
		for report in role.REPORTS:
			if not frappe.db.exists("Report", report):
				continue
			self.assertTrue(_report_permitted(report), report)
			ref = frappe.db.get_value("Report", report, "ref_doctype")
			self.assertTrue(frappe.has_permission(ref, "report"), f"{report}: {ref}")

	def test_other_reports_stay_closed(self):
		for report in ("Tax Withholding Details-India", "Accounts Receivable", "General Ledger"):
			if frappe.db.exists("Report", report):
				self.assertFalse(_report_permitted(report), report)

	def test_other_roles_keep_their_rights(self):
		"""The first custom rule on a doctype copies its own rules: an Accounts User still makes invoices."""
		frappe.set_user("Administrator")
		frappe.set_user(_user(CLERK, ["Accounts User"]))
		for doctype in ("Sales Invoice", "Purchase Invoice", "Journal Entry"):
			for right in ("read", "create", "submit"):
				self.assertTrue(frappe.has_permission(doctype, right), f"{doctype} {right}")
		self.assertTrue(_report_permitted("GST Sales Register"))

	def test_setup_repeats_and_keeps_a_narrowed_rule(self):
		frappe.set_user("Administrator")
		rule = {"parent": "Sales Invoice", "role": role.GST_MANAGER, "permlevel": 0}
		frappe.db.set_value("Custom DocPerm", rule, "export", 0)
		role.setup()
		self.assertEqual(frappe.db.count("Custom DocPerm", rule), 1)
		self.assertEqual(frappe.db.get_value("Custom DocPerm", rule, "export"), 0)
		custom = frappe.db.get_value("Custom Role", {"report": "GST Sales Register"})
		self.assertEqual(
			frappe.db.count(
				"Has Role", {"parent": custom, "parenttype": "Custom Role", "role": role.GST_MANAGER}
			),
			1,
		)

	def test_remove_takes_every_grant_back(self):
		frappe.set_user("Administrator")
		try:
			role.remove()
			frappe.set_user(GST_USER)
			self.assertFalse(frappe.has_permission("Sales Invoice", "read"))
			self.assertFalse(_report_permitted("GST Sales Register"))
		finally:
			frappe.set_user("Administrator")
			role.setup()
