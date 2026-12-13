"""The setup checklist (round 6, G1–G7 of the comparison): what stops the app from comparing, one item each — a portal
session per GSTIN, GSTR-1 / GSTR-3B filed figures downloaded, GSTR-2A, the credit ledger's opening, the turnover band,
every GSTIN of the PAN set up (ISD), suppliers' filing known, common credit — each done or not, with what to do."""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, checklist
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase
from accounts_intelligence.tests.test_gst_api import _user

KEYS = {"key", "gstin", "done", "title", "detail", "action", "link", "route"}
ALL = {"otp", "gstr1_filed", "gstr3b_filed", "gstr2a", "ledger_opening", "turnover_band", "isd", "supplier_status",
	   "common_credit", "account_roles", "isd_registration"}  # fmt: skip


def item(code, gstin=COMPANY_GSTIN, period="102026", **kw):
	return {"code": code, "gstin": gstin, "period": period, "message": f"{code} {period}", "explained": False,
			"severity": "red", "area": "data", **kw}  # fmt: skip


class TestSetupChecklist(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_pull_enabled": 0,
												  "gst_download_gstr1": 0, "gst_download_2a": 0, "gst_aato_band": None})  # fmt: skip
		frappe.db.delete("GST Credential", {"parenttype": "GST Settings", "gstin": COMPANY_GSTIN})

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def items(self, found=(), suppliers=(), setup=None):
		from accounts_intelligence.gst import gstins

		with (patch.object(checklist, "_issues", return_value=list(found)),
			  patch.object(checklist, "_suppliers", return_value={"gstr2a_on": True, "rows": list(suppliers)}),
			  patch.object(gstins, "setup", return_value=setup if setup is not None else
						   [{"gstin": COMPANY_GSTIN, "counted": True, "why": None, "note": None, "address": "A"}])):  # fmt: skip
			return checklist.items()

	def one(self, rows, key, gstin=None):
		found = [r for r in rows if r["key"] == key and (gstin is None or r["gstin"] == gstin)]
		self.assertEqual(len(found), 1, (key, found))
		return found[0]

	def test_shape_and_every_key(self):
		rows = self.items()
		self.assertEqual({r["key"] for r in rows}, ALL)
		for r in rows:
			self.assertEqual(set(r), KEYS, r)
			self.assertIsInstance(r["done"], bool)
			if r["action"]:
				self.assertEqual(set(r["action"]), {"label", "method", "args"})
			if r["link"]:
				self.assertEqual(set(r["link"]), {"page", "params"})

	def test_otp_follows_pulls_and_the_session(self):
		otp = self.one(self.items(), "otp")
		self.assertEqual((otp["gstin"], otp["done"], otp["action"]), (None, False, None))
		self.assertIn("Pull from GST Portal", otp["detail"])
		self.assertEqual(otp["route"], "/app/accounts-intelligence-settings")
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		otp = self.one(self.items(), "otp", COMPANY_GSTIN)
		self.assertFalse(otp["done"])
		self.assertEqual(otp["action"], {"label": "Send OTP", "method": "request_otp", "args": {"gstin": COMPANY_GSTIN}})
		frappe.get_doc(
			{"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			 "parentfield": "credentials", "company": COMPANY, "service": "Returns", "gstin": COMPANY_GSTIN,
			 "username": "x", "auth_token": "t", "session_expiry": add_to_date(now_datetime(), hours=5)}
		).db_insert()  # fmt: skip
		self.assertTrue(self.one(self.items(), "otp", COMPANY_GSTIN)["done"])

	def test_filed_figures_downloads(self):
		rows = self.items()
		self.assertFalse(self.one(rows, "gstr1_filed")["done"])  # the switch is off: one company item
		self.assertIsNone(self.one(rows, "gstr1_filed")["gstin"])
		self.assertTrue(self.one(rows, "gstr3b_filed", COMPANY_GSTIN)["done"])
		frappe.db.set_single_value(gst.SETTINGS, {"gst_download_gstr1": 1, "gst_download_2a": 1})
		rows = self.items([item("D9"), item("D9", period="112026"), item("D3", period="092026"), item("D10")])
		one = self.one(rows, "gstr1_filed", COMPANY_GSTIN)
		self.assertFalse(one["done"])
		self.assertIn("102026", one["detail"])
		self.assertIn("112026", one["detail"])
		self.assertEqual(one["link"], {"page": "portal", "params": {"gstin": COMPANY_GSTIN}})
		self.assertFalse(self.one(rows, "gstr3b_filed", COMPANY_GSTIN)["done"])
		self.assertFalse(self.one(rows, "gstr2a", COMPANY_GSTIN)["done"])
		self.assertTrue(self.one(self.items(), "gstr2a", COMPANY_GSTIN)["done"])

	def test_ledger_opening(self):
		self.assertTrue(self.one(self.items(), "ledger_opening", COMPANY_GSTIN)["done"])
		opening = self.one(self.items([item("D12")]), "ledger_opening", COMPANY_GSTIN)
		self.assertFalse(opening["done"])
		self.assertEqual(opening["link"], {"page": "ledger", "params": {"gstin": COMPANY_GSTIN}})

	def test_turnover_band(self):
		self.assertFalse(self.one(self.items(), "turnover_band")["done"])
		frappe.db.set_single_value(gst.SETTINGS, "gst_aato_band", "Up to 1.5 Cr")
		band = self.one(self.items(), "turnover_band")
		self.assertTrue(band["done"])
		self.assertIn("Up to 1.5 Cr", band["detail"])

	def test_an_isd_registration_for_common_services(self):
		"""Section 20 from 1-4-2025: several regular GSTINs and no ISD registration is a setup line (isd.setup_item)."""
		from accounts_intelligence.gst.other import isd

		line = self.one(self.items(), "isd_registration")
		self.assertEqual(line, isd.setup_item())
		missing = {**isd.setup_item(), "done": False, "detail": "no ISD", "link": {"page": "isd", "params": {}}}
		with patch.object(isd, "setup_item", return_value=missing):
			self.assertFalse(self.one(self.items(), "isd_registration")["done"])

	def test_isd_and_every_gstin_of_the_pan(self):
		self.assertTrue(self.one(self.items(), "isd")["done"])
		missing = [{"gstin": COMPANY_GSTIN, "counted": True, "why": None, "note": None, "address": "A"},
				   {"gstin": "07AAQCA8719H2Z9", "counted": False, "why": "Address X is disabled.", "note": None,
					"address": "X"}]  # fmt: skip
		isd = self.one(self.items(setup=missing), "isd")
		self.assertFalse(isd["done"])
		self.assertIn("07AAQCA8719H2Z9", isd["detail"])
		self.assertIn("disabled", isd["detail"])

	def test_supplier_status(self):
		self.assertTrue(self.one(self.items(), "supplier_status")["done"])
		unknown = [{"supplier_gstin": "24AABCR6898M1ZN", "state": "unknown"}, {"supplier_gstin": "x", "state": "ok"}]
		row = self.one(self.items(suppliers=unknown), "supplier_status")
		self.assertFalse(row["done"])
		self.assertIn("1 supplier", row["detail"])
		self.assertEqual(row["link"]["page"], "suppliers")

	def test_account_roles(self):
		"""Audit 3.3: not done while an account that reads like a GST role account is not mapped; its action maps every
		suggestion; an account the names cannot place is mapped by hand."""
		from accounts_intelligence.gst import account_roles
		from accounts_intelligence.tests.test_gst_account_roles import KA_GSTIN, kg_chart

		frappe.db.delete(account_roles.DOCTYPE)
		self.addCleanup(frappe.db.delete, account_roles.DOCTYPE)
		chart = kg_chart()
		row = self.one(self.items(), "account_roles")
		self.assertFalse(row["done"])
		self.assertEqual(row["action"], {"label": "Map the suggested roles", "method": "gst.account_roles.apply_suggestion",
										 "args": {}})  # fmt: skip
		self.assertIn("not mapped", row["detail"])
		self.assertEqual(row["route"], checklist.SETTINGS_ROUTE)
		account_roles.apply_suggestion()
		row = self.one(self.items(), "account_roles")
		self.assertFalse(row["done"])  # the Gujarat credit ledger account cannot be placed from its name
		self.assertIsNone(row["action"])
		self.assertIn("by hand", row["detail"])
		account_roles.apply_suggestion([{"gstin": KA_GSTIN, "role": account_roles.CREDIT_LEDGER, "tax_head": "CGST",
										 "account": chart["gujarat"]}])  # fmt: skip
		row = self.one(self.items(), "account_roles")
		self.assertTrue(row["done"])
		self.assertIn("redundant", row["detail"])

	def test_common_credit(self):
		self.assertTrue(self.one(self.items(), "common_credit")["done"])
		v4 = item("V4", document="no common credit marked", area="reversal", severity="amber")
		row = self.one(self.items([v4]), "common_credit")
		self.assertFalse(row["done"])
		self.assertEqual(row["link"]["page"], "reversals")

	def test_the_portal_session_is_read_live_the_rest_from_the_cache(self):
		"""A session runs out by the hour with no record changing: the endpoint's cached answer (up to a day old) carries
		each GSTIN's session as it is now; the rest is not worked out again."""
		from accounts_intelligence.gst import cache, fresh

		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		frappe.flags.ai_gst_cache_in_test = True
		fresh.clear()
		cache.bump()
		self.addCleanup(fresh.clear)
		self.addCleanup(setattr, frappe.flags, "ai_gst_cache_in_test", False)
		suppliers = patch.object(checklist, "_suppliers", return_value={"gstr2a_on": True, "rows": []}).start()
		for name in ("enqueue", "publish_realtime"):
			patch.object(frappe, name).start()
		self.addCleanup(patch.stopall)

		def otp():
			return self.one(api.setup_checklist(), "otp", COMPANY_GSTIN)

		self.assertFalse(otp()["done"])
		frappe.get_doc(
			{"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			 "parentfield": "credentials", "company": COMPANY, "service": "Returns", "gstin": COMPANY_GSTIN,
			 "username": "x", "auth_token": "t", "session_expiry": add_to_date(now_datetime(), hours=5)}
		).db_insert()  # fmt: skip
		logged_in = otp()
		self.assertEqual((logged_in["done"], logged_in["action"]), (True, None))
		frappe.db.set_value("GST Credential", {"parenttype": "GST Settings", "gstin": COMPANY_GSTIN}, "session_expiry",
							add_to_date(now_datetime(), minutes=-1))  # fmt: skip
		self.assertFalse(otp()["done"])
		self.assertEqual(suppliers.call_count, 1)  # worked out once: the rest is the cached answer
		self.assertEqual([r["key"] for r in api.setup_checklist()][0], "otp")  # in its place, first

	def test_endpoint(self):
		clerk, nobody = _user("ai-gst-clerk@example.com", ["Accounts User"]), _user("ai-gst-nobody@example.com", ["Blogger"])
		frappe.set_user(clerk)
		rows = api.setup_checklist()
		self.assertEqual({r["key"] for r in rows}, ALL)
		frappe.set_user(nobody)
		self.assertRaises(frappe.PermissionError, api.setup_checklist)
