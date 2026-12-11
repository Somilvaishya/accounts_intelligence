"""Tests for the GST endpoints: explaining and reopening red items, with role checks."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, red
from accounts_intelligence.tests.gst_helpers import GSTTestCase, this_period

INWARD = "GST Inward Supply"
REVIEW = "Accounts Intelligence GST Review"
CLERK = "ai-gst-clerk@example.com"


def _user(email, roles):
	if not frappe.db.exists("User", email):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "GST", "send_welcome_email": 0}
		)
		user.insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	user.add_roles(*roles)
	return email


class TestAPI(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def tearDown(self):
		frappe.set_user("Administrator")

	def unbilled(self):
		return self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)

	def r6(self, doc):
		return next(i for i in red.items() if i["code"] == "R6" and i["reference_name"] == doc.name)

	def test_explain_keeps_item_listed_as_explained(self):
		doc = self.unbilled()
		name = api.explain("R6", INWARD, doc.name, "Accepted risk", "freight bill booked under another GSTIN")
		item = self.r6(doc)
		self.assertTrue(item["explained"])
		self.assertEqual(item["review"], name)
		self.assertEqual(frappe.db.get_value(REVIEW, name, "explained_by"), "Administrator")
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Explain")

	def test_explain_again_updates_the_same_review(self):
		doc = self.unbilled()
		first = api.explain("R6", INWARD, doc.name, "Accepted risk", "one")
		second = api.explain("R6", INWARD, doc.name, "Other", "two")
		self.assertEqual(first, second)
		self.assertEqual(frappe.db.get_value(REVIEW, first, ["reason", "note"]), ("Other", "two"))

	def test_note_required(self):
		doc = self.unbilled()
		with self.assertRaisesRegex(frappe.ValidationError, "note"):
			api.explain("R6", INWARD, doc.name, "Accepted risk", "  ")

	def test_unknown_rule_refused(self):
		doc = self.unbilled()
		with self.assertRaises(frappe.ValidationError):
			api.explain("R99", INWARD, doc.name, "Accepted risk", "x")

	def test_reopen_clears_explanation(self):
		doc = self.unbilled()
		name = api.explain("R6", INWARD, doc.name, "Accepted risk", "x")
		api.reopen(name)
		self.assertFalse(self.r6(doc)["explained"])
		self.assertEqual(frappe.db.get_value(REVIEW, name, "status"), "Reopened")

	def test_accounts_user_cannot_explain(self):
		doc = self.unbilled()
		frappe.set_user(_user(CLERK, ["Accounts User"]))
		with self.assertRaises(frappe.PermissionError):
			api.explain("R6", INWARD, doc.name, "Accepted risk", "x")

	def test_accounts_manager_can_explain(self):
		doc = self.unbilled()
		frappe.set_user(_user("ai-gst-manager@example.com", ["Accounts Manager"]))
		self.assertTrue(api.explain("R6", INWARD, doc.name, "Accepted risk", "x"))
