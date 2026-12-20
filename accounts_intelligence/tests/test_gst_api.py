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

	def test_any_issue_but_missing_data_can_be_explained(self):
		"""Final review M7 9: sales issues (S, E, H) and later areas' can be explained; the item shows explained on
		the issues list and on the sales checks."""
		from unittest.mock import patch

		from accounts_intelligence.gst import issues, sales

		doc = self.unbilled()

		def e1(gstin=None):
			return [{"code": "E1", "area": "sales", "gstin": doc.company_gstin, "period": this_period(),
					 "reference_doctype": INWARD, "reference_name": doc.name, "message": "No IRN.", "action": "x"}]  # fmt: skip

		name = api.explain("E1", INWARD, doc.name, "Other", "IRN made on the portal by hand")
		with patch.object(sales, "check_sources", return_value=[e1]):
			listed = next(i for i in issues.items() if i["code"] == "E1")
			checked = sales.checks(code="E1")["rows"][0]
		self.assertEqual((listed["explained"], listed["review"]), (True, name))
		self.assertEqual((checked["explained"], checked["review"]), (True, name))
		# browser QA: every sales_checks row says whether it is explained (the page hides those by default)
		with patch.object(sales, "check_sources", return_value=[e1, lambda gstin=None: [{**e1()[0], "reference_name": "x"}]]):
			rows = api.sales_checks()["rows"]
		self.assertEqual(sorted(r["explained"] for r in rows), [False, True])
		self.assertTrue(all(isinstance(r["explained"], bool) for r in rows))
		self.assertTrue(api.explain("S1", INWARD, doc.name, "Timing difference", "amended in December"))

	def test_generic_explain_refuses_r13_and_d_codes(self):
		doc = self.unbilled()
		for rule in ("R13", "D1"):
			with self.assertRaises(frappe.ValidationError):
				api.explain(rule, INWARD, doc.name, "Other", "x")

	def test_boot_when_control_is_off_does_not_touch_india_compliance(self):
		"""Review M2-M5 #10: the group server may have no India Compliance."""
		from unittest.mock import patch

		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		with patch.object(gst, "company_gstins", side_effect=RuntimeError("no gstin column")):
			boot = api.dashboard_boot()
		self.assertFalse(boot["enabled"])
		self.assertEqual(boot["gstins"], [])

	def test_portal_endpoints_refused_when_pulls_are_off(self):
		"""Review M2-M5 #4: nothing reaches the GST portal unless Pull from GST Portal is on."""
		from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN

		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		for call in (
			lambda: api.pull_now(COMPANY_GSTIN),
			lambda: api.regenerate_2b(COMPANY_GSTIN, this_period()),
			lambda: api.request_otp(COMPANY_GSTIN),
			lambda: api.authenticate_otp(COMPANY_GSTIN, "123456"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Pull from GST Portal"):
				call()


class TestAPIArguments(GSTTestCase):
	"""Round 2 review, items 6 and 7: every endpoint that takes a GSTIN or a period checks it, and the bill drawer shows
	only the company's own bills."""

	FOREIGN = "29AAAAA0000A1Z5"

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_period_endpoints_refuse_another_gstin_and_a_bad_period(self):
		from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN

		calls = {
			"set_filed_figures": lambda g, p: api.set_filed_figures(g, p, "{}"),
			"explain_period": lambda g, p: api.explain_period(g, p, "note"),
			"reopen_period": lambda g, p: api.reopen_period(g, p),
			"lock_period": lambda g, p: api.lock_period(g, p),
			"explain": lambda g, p: api.explain("R6", INWARD, "x", "Other", "note", gstin=g, period=p),
		}
		for name, call in calls.items():
			with self.subTest(name), self.assertRaisesRegex(frappe.ValidationError, "not a GSTIN of this company"):
				call(self.FOREIGN, this_period())
			with self.subTest(name), self.assertRaisesRegex(frappe.ValidationError, "is not a period"):
				call(COMPANY_GSTIN, "2026-13")

	def test_lock_period_refuses_a_period_india_compliance_does_not_show_filed(self):
		"""tieout.relock gives None when India Compliance's GST Return Log does not show the GSTR-3B filed: lock_period
		refuses in plain words (no AttributeError) and leaves the period Reopened."""
		from accounts_intelligence.gst import tieout
		from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN

		period = this_period()
		frappe.db.delete(tieout.DOCTYPE, {"gstin": COMPANY_GSTIN, "period": period})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": period})
		frappe.get_doc({"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": period, "status": "Reopened"}).insert(
			ignore_permissions=True
		)
		for status in (None, "Not Filed"):
			if status:
				frappe.get_doc({"doctype": "GST Return Log", "return_type": "GSTR3B", "gstin": COMPANY_GSTIN,
								"company": COMPANY, "return_period": period, "filing_status": status}).insert(
					ignore_permissions=True
				)  # fmt: skip
			with self.subTest(status), self.assertRaisesRegex(frappe.ValidationError, "not filed"):
				api.lock_period(COMPANY_GSTIN, period)
			self.assertEqual(frappe.db.get_value(tieout.DOCTYPE, tieout.name_of(COMPANY_GSTIN, period), "status"), "Reopened")

	def test_explain_without_gstin_or_period_still_works(self):
		doc = TestAPI.unbilled(self)
		self.assertTrue(api.explain("R6", INWARD, doc.name, "Accepted risk", "freight"))

	def test_bill_detail_refuses_another_company_or_gstin(self):
		bill = self.make_pi()
		self.assertEqual(api.bill_detail("Purchase Invoice", bill.name)["name"], bill.name)
		frappe.db.set_value("Purchase Invoice", bill.name, "company_gstin", self.FOREIGN)
		with self.assertRaisesRegex(frappe.ValidationError, "not a GSTIN of this company"):
			api.bill_detail("Purchase Invoice", bill.name)
		frappe.db.set_value("Purchase Invoice", bill.name, "company", "_Test Company")
		with self.assertRaisesRegex(frappe.ValidationError, "another company"):
			api.bill_detail("Purchase Invoice", bill.name)


class TestStableReferences(GSTTestCase):
	"""Round 2 review, item 8: a V4 of an open period and a T1 / T3 with no document or voucher carry a reference an
	explanation can point to (the period's GSTR-3B record, made when it is explained)."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		from accounts_intelligence.gst import tieout
		from accounts_intelligence.gst.liability import gstr3b

		frappe.db.delete(gstr3b.DOCTYPE)
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.delete("Accounts Intelligence GSTIN Status")

	def explained(self, item):
		from accounts_intelligence.gst import issues

		self.assertTrue(item["reference_doctype"] and item["reference_name"], item)
		api.explain(item["code"], item["reference_doctype"], item["reference_name"], "Other", "checked by hand",
					gstin=item["gstin"], period=item["period"])  # fmt: skip
		return issues.with_reviews([issues.normalise(dict(item))])[0]["explained"]

	def test_v4_of_an_open_period(self):
		from accounts_intelligence.gst.reversal import rule42
		from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN

		heads = lambda v: {"igst": v, "cgst": 0, "sgst": 0, "cess": 0}  # noqa: E731
		row = {"period": this_period(), "required": heads(500), "booked": heads(0), "difference": heads(500),
			   "exempt_turnover": 100, "total_turnover": 1000, "ratio": 0.1, "ratio_from": None,
			   "common": heads(5000), "common_43": heads(0)}  # fmt: skip
		short = rule42._items(COMPANY_GSTIN, row, None)[0]
		self.assertTrue(self.explained(short))
		none_common = rule42._items(COMPANY_GSTIN, {**row, "difference": heads(0), "common": heads(0)}, None)[0]
		self.assertEqual(none_common["document"], "no common credit marked")
		self.assertTrue(self.explained(none_common))

	def test_t1_and_t3_with_no_document_or_voucher(self):
		from accounts_intelligence.gst.other import tdstcs
		from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN

		row = {"gstin": COMPANY_GSTIN, "period": this_period(), "first_document": None, "first_voucher": None}
		item = {"code": "T1", "area": "tdstcs", "severity": "red", "gstin": COMPANY_GSTIN, "period": this_period(),
				"message": "T1", "action": "x", **tdstcs._reference(row)}  # fmt: skip
		self.assertTrue(self.explained(item))
		operator = {"etin": "24AAACI1681G1ZY", "first_reported": None, "first_invoice": None}
		item = {**item, "code": "T3", "message": "T3", **tdstcs._t3_reference(row, operator)}
		self.assertEqual(item["document"], "24AAACI1681G1ZY")
		self.assertTrue(self.explained(item))


class TestHardening(GSTTestCase):
	"""Penetration test, 2026-12-20: what came back as a server error or reached the database before its check."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_the_role_statement_refuses_a_blank_gstin_in_words(self):
		"""Its check took extra arguments as **_ and so hid _(): a blank GSTIN raised TypeError ('dict' object is not
		callable), a server error, in place of the refusal."""
		from accounts_intelligence.gst.liability import roles

		with self.assertRaisesRegex(frappe.ValidationError, "Give the GSTIN"):
			roles.statement(gstin="")

	def test_defer_refuses_a_doctype_the_register_does_not_cover_before_reading_it(self):
		"""defer put any doctype into a query (a missing table came back as ProgrammingError); claim and unclaim refuse
		it first."""
		with self.assertRaisesRegex(frappe.ValidationError, "not a document the GST claim register covers"):
			api.defer("Sales Invoice", "x")
		with self.assertRaisesRegex(frappe.ValidationError, "not a document the GST claim register covers"):
			api.defer("999999", "x")

	def test_bill_lists_that_are_not_a_list_of_names_are_refused_in_words(self):
		"""names "999999" parsed to an int (TypeError), and text that is not JSON raised JSONDecodeError: both server
		errors."""
		for endpoint, args in ((api.claim, ("Purchase Invoice", None, this_period())), (api.claim_late, ("Purchase Invoice", None)),
							   (api.unclaim, ("Purchase Invoice", None))):  # fmt: skip
			for bad in ("999999", "' OR 1=1 -- ", '{"a": 1}', "[1, 2]"):
				call = list(args)
				call[1] = bad
				with self.subTest(endpoint=endpoint.__name__, names=bad):
					with self.assertRaisesRegex(frappe.ValidationError, "list of document names"):
						endpoint(*call)

	def test_an_ims_override_checks_write_permission_before_its_own_work(self):
		"""A user who may only read India Compliance's IMS page reached the claim guard, and its GST Log refusal row,
		before India Compliance's own write check."""
		from unittest.mock import patch

		from accounts_intelligence.gst import ims_guard

		def no_write(doctype, ptype="read", *args, **kwargs):
			if ptype == "write":
				raise frappe.PermissionError
			return True

		page = frappe.get_doc("GST Invoice Management System")
		with patch.object(frappe, "has_permission", side_effect=no_write), \
				patch.object(ims_guard, "_page_refusals") as guard, patch.object(ims_guard.register, "log") as log:  # fmt: skip
			with self.assertRaises(frappe.PermissionError):
				page.update_action(["x"], "Accepted")
			with self.assertRaises(frappe.PermissionError):
				page.link_documents("x", "y", "Purchase Invoice")
			with self.assertRaises(frappe.PermissionError):
				page.unlink_documents("[]")
		guard.assert_not_called()
		log.assert_not_called()
