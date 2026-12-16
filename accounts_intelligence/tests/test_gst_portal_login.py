"""Logging a GSTIN in to the GST portal (api.request_otp / authenticate_otp), without any portal call: India
Compliance's API class runs for real, only its public IP lookup and its HTTP post are replaced.

Owner 2026-12-16: "Request OTP" answered 412 GEN5001 "Missing Mandatory Params". India Compliance's request_otp alone
is its resend: it sends the stored session IP as the portal's ip-usr header, and there is none before a first
login (or after a session reset)."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

BASE = "india_compliance.gst_india.api_classes.base"
TAXPAYER = "india_compliance.gst_india.api_classes.taxpayer_base"
SERVER_IP = "203.0.113.7"


class TestPortalLogin(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		frappe.db.set_single_value("GST Settings", "sandbox_mode", 0)
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.get_doc(
			{"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			 "parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
			 "username": "test-user"}
		).db_insert()  # fmt: skip
		frappe.clear_document_cache("GST Settings")
		self.sent = []

	def tearDown(self):
		frappe.clear_document_cache("GST Settings")
		super().tearDown()

	def portal(self):
		"""The portal as India Compliance's API class meets it: every post answers success and is recorded with the
		ip-usr header it carried."""
		sent = self.sent

		def post(api_self, *args, **kwargs):
			sent.append((kwargs["json"]["action"], api_self.default_headers.get("ip-usr")))
			return frappe._dict(status_cd=1)

		return (
			patch(f"{BASE}.is_api_enabled", return_value=True),
			patch(f"{BASE}.BaseAPI.post", post),
			patch(f"{TAXPAYER}.TaxpayerAuthenticate.get_public_ip", return_value=SERVER_IP),
		)

	def test_first_otp_request_sends_the_server_ip(self):
		enabled, post, ip = self.portal()
		with enabled, post, ip:
			answer = api.request_otp(COMPANY_GSTIN)
		self.assertEqual(self.sent, [("OTPREQUEST", SERVER_IP)])
		self.assertEqual(answer["error_type"], "otp_requested")
		self.assertEqual(answer["gstin"], COMPANY_GSTIN)

	def test_otp_then_login_use_the_same_ip(self):
		enabled, post, ip = self.portal()
		with enabled, post, ip:
			api.request_otp(COMPANY_GSTIN)
			api.authenticate_otp(COMPANY_GSTIN, "123456")
		self.assertEqual([header for _action, header in self.sent], [SERVER_IP, SERVER_IP])
		self.assertEqual(self.sent[1][0], "AUTHTOKEN")
