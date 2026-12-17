"""India Compliance's Purchase Reconciliation Tool leads to Accounts Intelligence's IMS page while GST control
is on: the desk boot says so, and the form loads the redirect script. Its GST Invoice Management System opens
on the desk as it is, for now: it leads nowhere."""

import os
import re

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import boot
from accounts_intelligence.tests.gst_helpers import GSTTestCase

SCRIPT = "public/js/gst_redirect.js"
FORMS = ("Purchase Reconciliation Tool",)
OPEN_ON_DESK = "GST Invoice Management System"


class TestBoot(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_boot_says_whether_gst_control_is_on(self):
		info = frappe._dict()
		boot.boot_session(info)
		self.assertIs(info.ai_gst_enabled, True)
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		boot.boot_session(info)
		self.assertIs(info.ai_gst_enabled, False)

	def test_boot_hook_registered(self):
		self.assertIn("accounts_intelligence.gst.boot.boot_session", frappe.get_hooks("boot_session"))

	def test_ims_opens_on_the_desk(self):
		self.assertNotIn(SCRIPT, frappe.get_hooks("doctype_js").get(OPEN_ON_DESK, []))
		path = os.path.join(frappe.get_app_path("accounts_intelligence"), SCRIPT)
		with open(path) as f:
			forms = re.search(r"const FORMS = \[(.*?)\];", f.read()).group(1)
		self.assertNotIn(OPEN_ON_DESK, forms)

	def test_reconciliation_form_loads_the_redirect(self):
		scripts = frappe.get_hooks("doctype_js")
		for form in FORMS:
			self.assertIn(SCRIPT, scripts.get(form, []), form)
		path = os.path.join(frappe.get_app_path("accounts_intelligence"), SCRIPT)
		with open(path) as f:
			text = f.read()
		self.assertIn("/intelligence/gst/ims", text)
		self.assertIn("ai_gst_enabled", text)
		for form in FORMS:
			self.assertIn(form, text)
