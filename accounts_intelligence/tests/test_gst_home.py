"""Tests for Home and Compare (round 5, backend H): home's ERP / GST portal / IMS figures equal what the existing pages
show, needs_you counts equal the rows and issues behind them, and the Compare grid (purchases,
sales, reversals) with its match categories, filters, supplier grouping and cap."""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, flt, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, breakup, compare, home, ims, tieout, views
from accounts_intelligence.gst.reversal import DOCTYPE as REVERSAL, DRAFT, RULE_42
from accounts_intelligence.gst.reversal import view as reversal_view
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase

INWARD = "GST Inward Supply"
HOME_KEYS = {"verdict", "period", "compare", "needs_you", "autopilot", "note", "buckets", "header", "alerts"}
ROW_KEYS = {"key", "label", "erp", "portal", "ims", "gap", "state", "note", "drill", "link", "gstins"}
NEED_KEYS = {"key", "title", "detail", "count", "amount", "tone", "action", "link", "gstin"}
GRID_KEYS = {"key", "gstin", "document", "date", "party", "party_gstin", "erp", "portal", "ims", "status", "ims_status",
			 "match_rule", "mismatch_fields", "suggested_ims", "gap", "tone", "why", "auto"}  # fmt: skip
STATUS_KEYS = {"on", "last_run", "did", "otp_needed", "errors"}


def opened(entry) -> dict:
	"""The breakup a drill entry opens (what the frontend passes back to api.breakup)."""
	return breakup.breakup(entry["figure"], entry["gstin"], entry["period"], entry.get("head"), entry.get("extra"))


def tax(values) -> float:
	return flt(sum(flt((values or {}).get(h)) for h in ("igst", "cgst", "sgst", "cess")), 2)


class HomeCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_pull_enabled": 0})
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)
		frappe.db.delete(REVERSAL)
		# bills of earlier tests of the class are still there until its rollback: out of the books for this one
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)
		self.period = this_period()

	def bill(self, claimed=False, **kwargs):
		bill = self.make_pi(**kwargs)
		if claimed:
			frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": self.period})
		return bill

	def doc(self, bill, linked=True, in_2b=True, action=None, **kwargs):
		values = {"return_period_2b": self.period if in_2b else None, "is_downloaded_from_2b": int(in_2b),
				  "sup_return_period": self.period, "gen_date_2b": None}  # fmt: skip
		if action:
			values.update(is_downloaded_from_ims=1, ims_action=action, previous_ims_action=action,
						  is_pending_action_allowed=1)  # fmt: skip
		if not linked:
			values.update(link_doctype=None, link_name=None)
		values.update(kwargs)
		return self.make_inward(bill, **values)

	def downloaded(self, period=None):
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": period or self.period}).insert(ignore_permissions=True)  # fmt: skip

	def row(self, result, key):
		return next(r for r in result["compare"] if r["key"] == key)

	def need(self, result, key):
		return next((n for n in result["needs_you"] if n["key"] == key), None)


class TestHomeCompareRows(HomeCase):
	def test_shape(self):
		result = home.home(COMPANY_GSTIN, self.period)
		self.assertEqual(set(result), HOME_KEYS)
		self.assertEqual(result["period"], self.period)
		self.assertEqual([r["key"] for r in result["compare"]], ["purchases", "sales", "gstr3b", "ledger", "reversals"])
		for r in result["compare"]:
			self.assertEqual(set(r), ROW_KEYS)
			self.assertIn(r["state"], ("ok", "gap", "unknown", "na"))
			self.assertIn("page", r["link"])
		self.assertLessEqual(STATUS_KEYS, set(result["autopilot"]))
		self.assertEqual(set(result["autopilot"]["did"]), {"linked", "accepted", "uploaded", "claimed", "drafts"})

	def test_default_period_is_the_last_month_over(self):
		from accounts_intelligence.gst import periods

		self.assertEqual(home.home(COMPANY_GSTIN)["period"], periods.shift(this_period(), -1))

	def test_purchases_equal_table4_the_ims_page_and_gstr2b(self):
		exact = self.bill(claimed=True)
		self.doc(exact, action="Accepted")
		pending = self.bill(claimed=True)
		self.doc(pending, action="No Action")
		credit = self.bill()
		self.doc(credit, linked=False, doc_type="Credit Note", bill_no="CN-1",
				 items=[{"taxable_value": 50, "rate": 18, "cgst": 4.5, "sgst": 4.5}])  # fmt: skip
		self.doc(self.bill(), linked=False, bill_no="NOITC", itc_availability="No")
		self.downloaded()
		row = self.row(home.home(COMPANY_GSTIN, self.period), "purchases")
		table4 = views.table4(COMPANY_GSTIN, self.period)["books"]["4A"]["OTH"]
		self.assertEqual(row["erp"], tax(table4))
		self.assertEqual(row["erp"], 36.0)
		accepted = [r for r in ims.rows(COMPANY_GSTIN, "all", self.period)["rows"] if r["ims_action"] == "Accepted"]
		self.assertEqual(row["ims"], tax({h: sum(r[h] for r in accepted) for h in ("igst", "cgst", "sgst", "cess")}))
		self.assertEqual(row["ims"], 18.0)
		self.assertEqual(row["portal"], 27.0)  # 18 + 18 - 9 (credit note); ITC not available left out
		self.assertEqual(row["gap"], 9.0)
		self.assertEqual(row["state"], "gap")
		for side in ("erp", "portal", "ims"):
			drawer = opened(row["drill"][side])
			self.assertEqual(tax(drawer["total"]), row[side])
			self.assertTrue(drawer["adds_up"])

	def test_purchases_portal_never_zero_when_gstr2b_is_not_downloaded(self):
		self.doc(self.bill(claimed=True))
		row = self.row(home.home(COMPANY_GSTIN, self.period), "purchases")
		self.assertIsNone(row["portal"])
		self.assertIsNone(row["gap"])
		self.assertIn(row["state"], ("na", "unknown"))
		self.assertIn("GSTR-2B", row["note"])
		self.assertNotIn("portal", row["drill"])

	def test_gstr3b_not_filed_is_na_and_ledger_without_a_filed_return_is_na(self):
		result = home.home(COMPANY_GSTIN, self.period)
		for key in ("gstr3b", "ledger"):
			self.assertEqual(self.row(result, key)["state"], "na")
			self.assertIsNone(self.row(result, key)["portal"])

	def test_reversals_due_equal_the_reversals_page(self):
		frappe.get_doc({"doctype": REVERSAL, "gstin": COMPANY_GSTIN, "rule": RULE_42, "status": DRAFT,
						"due_period": "052026", "period": "052026", "cgst": 10, "sgst": 10}).insert(ignore_permissions=True)  # fmt: skip
		row = self.row(home.home(COMPANY_GSTIN, self.period), "reversals")
		due = reversal_view.reversals(COMPANY_GSTIN, None, "due")["rows"]
		self.assertEqual(row["erp"], tax({h: sum(r[h] for r in due) for h in ("igst", "cgst", "sgst", "cess")}))
		self.assertEqual(row["erp"], 20.0)
		self.assertEqual(row["state"], "gap")
		drawer = opened(row["drill"]["erp"])
		self.assertEqual(tax(drawer["total"]), 20.0)

	def test_isd_gstin_has_no_purchases_or_sales(self):
		with patch.object(gst, "is_isd", side_effect=lambda g: g == COMPANY_GSTIN):
			result = home.home(COMPANY_GSTIN, self.period)
		self.assertEqual(result["compare"], [])
		self.assertIn("input service distributor", result["note"])


class TestHomeSales(GSTR1TestCase, HomeCase):
	def setUp(self):
		HomeCase.setUp(self)
		GSTR1TestCase.setUp(self)
		self.period = "112026"

	def test_sales_equal_the_gstr1_page_once_filed(self):
		import copy

		self.sale()
		self.sale(qty=2)
		self.gstr1_log(data=copy.deepcopy(self.books()))
		gstr1.compute(COMPANY_GSTIN, self.period)
		row = self.row(home.home(COMPANY_GSTIN, self.period), "sales")
		page = gstr1.row_of(COMPANY_GSTIN, self.period)
		self.assertEqual(row["erp"], tax(page["books"]))
		self.assertEqual(row["portal"], tax(page["filed"]))
		self.assertEqual(row["state"], "ok")
		self.assertEqual(row["drill"]["erp"]["figure"], "gstr1.books")

	def test_sales_before_filing_compare_e_invoices(self):
		with_irn = self.sale()
		without = self.sale(qty=2)
		frappe.db.set_value("Sales Invoice", with_irn.name, {"einvoice_status": "Generated", "irn": "IRN1"})
		frappe.db.set_value("Sales Invoice", without.name, {"einvoice_status": "Pending", "irn": None})
		row = self.row(home.home(COMPANY_GSTIN, self.period), "sales")
		self.assertEqual(row["erp"], 54.0)
		self.assertEqual(row["portal"], 18.0)
		self.assertEqual(row["gap"], 36.0)
		self.assertIn("e-invoice", row["label"].lower())
		e1 = [i for i in __import__("accounts_intelligence.gst.sales.einvoice", fromlist=["items"]).items(COMPANY_GSTIN)
			  if i["code"] == "E1" and i["period"] == self.period]  # fmt: skip
		self.assertEqual(row["gap"], tax({h: sum(i["amounts"][h] for i in e1) for h in ("igst", "cgst", "sgst", "cess")}))

	def test_sales_grid_matches_filed_documents(self):
		import copy

		a = self.sale()
		b = self.sale(qty=2)
		data = copy.deepcopy(self.books())
		self.gstr1_log(data=data)
		frappe.db.set_value("Sales Invoice", b.name, "docstatus", 2)  # b left the books after filing
		result = compare.compare("sales", COMPANY_GSTIN, self.period, view="all")
		by_doc = {r["document"]: r for r in result["rows"]}
		self.assertEqual(by_doc[a.name]["status"], "matched")
		self.assertEqual(by_doc[b.name]["status"], "missing_in_books")
		self.assertEqual(by_doc[b.name]["tone"], "red")


class TestNeedsYou(HomeCase):
	def test_counts_equal_the_rows_behind_them(self):
		alone = self.bill()  # a bill with no supplier document
		self.doc(self.bill(), linked=False, bill_no="PORTAL-ONLY")  # a portal document with no bill
		off = self.bill()
		self.doc(off, action="No Action", items=[{"taxable_value": 100, "rate": 18, "cgst": 8, "sgst": 9}])
		result = home.home(COMPANY_GSTIN, self.period)
		stuck = [r for r in views.claims("Unclaimed", COMPANY_GSTIN, None, self.period)["rows"]
				 if r["no_document"] and not r["ready_for"]]  # fmt: skip
		self.assertIn(alone.name, {r["name"] for r in stuck})
		self.assertEqual(self.need(result, "not_on_portal")["count"], len(stuck))
		portal_only = views.claims("Portal only", COMPANY_GSTIN, None, self.period)["rows"]
		self.assertEqual(self.need(result, "not_in_books")["count"], len(portal_only))
		decide = ims.rows(COMPANY_GSTIN, "decide")["rows"]
		self.assertEqual(self.need(result, "ims_decide")["count"], len(decide))  # none exact: the tax differs
		for item in result["needs_you"]:
			self.assertEqual(set(item), NEED_KEYS)
			self.assertIn(item["tone"], ("red", "amber"))
			self.assertTrue(item["action"] is None or set(item["action"]) == {"label", "method", "args"})
		tones = [i["tone"] for i in result["needs_you"]]
		self.assertEqual(tones, sorted(tones, key=lambda t: t != "red"))

	def test_exact_ims_documents_are_autopilots_not_yours(self):
		self.doc(self.bill(), action="No Action")  # exact: autopilot accepts it
		on = {**home.autopilot_status(COMPANY_GSTIN), "on": True}
		with patch.object(home, "autopilot_status", return_value=on):
			result = home.home(COMPANY_GSTIN, self.period)
		self.assertIsNone(self.need(result, "ims_decide"))

	def test_autopilot_leaves_credit_notes_and_portal_decisions_to_a_person(self):
		self.doc(self.bill(), action="No Action")  # exact invoice: the autopilot's
		self.doc(self.bill(), action="Pending")  # pending here: a person's
		credit = self.bill(is_return=1, qty=-1)
		self.doc(credit, action="No Action", doc_type="Credit Note", classification="CDNR")
		on = {**home.autopilot_status(COMPANY_GSTIN), "on": True}
		with patch.object(home, "autopilot_status", return_value=on):
			item = self.need(home.home(COMPANY_GSTIN, self.period), "ims_decide")
		self.assertEqual(item["count"], 2)
		self.assertIn("1 pending or decided on the portal", item["detail"])
		self.assertIn("1 credit notes, amendments or e-commerce", item["detail"])

	def test_bills_deferred_by_a_person(self):
		bill = self.bill()
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_defer_reason", "Supplier to amend")
		item = self.need(home.home(COMPANY_GSTIN, self.period), "deferred")
		held = [r for r in views.claims("Unclaimed", COMPANY_GSTIN, None, self.period)["rows"]
				if r["defer_reason"] and r["defer_reason"] != gst.AWAITING_PORTAL]  # fmt: skip
		self.assertEqual(item["count"], len(held))
		self.assertEqual(item["count"], 1)
		self.assertIn("Supplier to amend (1)", item["detail"])

	def test_late_claims_with_one_action(self):
		row = {"doctype": "Purchase Invoice", "name": "PINV-LATE", "ready_kind": "filed", "late_ok": True,
			   "ready_for": "102026", "defer_reason": None, "no_document": False, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0}  # fmt: skip
		tabs = {"Unclaimed": {COMPANY_GSTIN: {"rows": [row]}}, "Portal only": {COMPANY_GSTIN: {"rows": []}}}
		with patch("accounts_intelligence.gst.cache.claims_of", side_effect=lambda tab, *a, **k: tabs[tab]):
			item = self.need(home.home(COMPANY_GSTIN, self.period), "late_claims")
		self.assertEqual((item["count"], item["amount"]), (1, 18.0))
		self.assertEqual(item["action"]["method"], "accounts_intelligence.gst.api.claim_late")
		self.assertEqual(item["action"]["args"], {"doctype": "Purchase Invoice", "names": ["PINV-LATE"]})

	def test_reversal_drafts_counted_by_journal_entry(self):
		for je, period in (("JE-DRAFT-1", "052026"), ("JE-DRAFT-1", "062026"), ("JE-DRAFT-2", "072026")):
			frappe.get_doc({"doctype": REVERSAL, "gstin": COMPANY_GSTIN, "rule": RULE_42, "status": DRAFT, "due_period": period,
							"period": period, "journal_entry": je, "cgst": 5, "sgst": 5}).db_insert()  # fmt: skip
		item = self.need(home.home(COMPANY_GSTIN, self.period), "reversal_drafts")
		self.assertEqual(item["count"], 2)
		self.assertEqual(item["amount"], 30.0)
		self.assertEqual(item["link"]["page"], "reversals")

	def test_otp_needed_with_send_otp_action(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		item = self.need(home.home(COMPANY_GSTIN, self.period), "otp")
		self.assertEqual(item["tone"], "red")
		self.assertEqual(item["gstin"], COMPANY_GSTIN)
		self.assertEqual(item["action"]["method"], "accounts_intelligence.gst.api.request_otp")
		self.assertEqual(item["action"]["args"], {"gstin": COMPANY_GSTIN})

	def test_no_otp_item_with_a_session_or_with_pulls_off(self):
		self.assertIsNone(self.need(home.home(COMPANY_GSTIN, self.period), "otp"))
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		frappe.get_doc({"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
						"parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
						"username": "t", "auth_token": "x", "session_expiry": add_to_date(now_datetime(), hours=3)}).db_insert()  # fmt: skip
		self.assertIsNone(self.need(home.home(COMPANY_GSTIN, self.period), "otp"))

	def test_home_verdict_is_the_overviews(self):
		"""TDS / TCS left the GST system (owner, 2026-12-12): Home leaves no code out, so its verdict is the one every
		other page shows, and every red issue and data item counts."""
		from accounts_intelligence.gst import issues, verdict

		fake = [issues.normalise({"code": c, "area": a, "gstin": COMPANY_GSTIN, "period": self.period, "message": c,
								  "action": c, "severity": "red"})
				for c, a in (("D11", "data"), ("D12", "data"), ("L1", "liability"))]  # fmt: skip
		with patch("accounts_intelligence.gst.cache.issues_of", return_value={COMPANY_GSTIN: fake}):
			result = home.home(COMPANY_GSTIN, self.period)
			self.assertEqual(result["verdict"]["summary"], verdict.verdict(COMPANY_GSTIN)["summary"])
		self.assertEqual(self.need(result, "data_missing")["count"], 2)
		self.assertEqual(self.need(result, "issues")["count"], 1)

	def test_autopilot_errors_with_run_again(self):
		failing = {**home.autopilot_status(COMPANY_GSTIN), "errors": ["IMS upload failed: portal refused"]}
		with patch.object(home, "autopilot_status", return_value=failing):
			item = self.need(home.home(COMPANY_GSTIN, self.period), "autopilot_errors")
		self.assertEqual((item["tone"], item["count"]), ("red", 1))
		self.assertEqual(item["action"], {"label": "Run autopilot again", "method": "accounts_intelligence.gst.api.autopilot_run",
										  "args": {"gstin": COMPANY_GSTIN}})  # fmt: skip

	def test_autopilot_status_shape(self):
		status = home.autopilot_status(COMPANY_GSTIN)
		self.assertLessEqual(STATUS_KEYS, set(status))
		self.assertIsInstance(status["otp_needed"], list)


class TestCompareGrid(HomeCase):
	def seed(self):
		self.exact = self.bill(claimed=True, bill_no="EXACT-1")
		self.doc(self.exact, action="Accepted")
		self.off = self.bill(claimed=True, bill_no="OFF-1")
		self.doc(self.off, items=[{"taxable_value": 100, "rate": 18, "cgst": 8, "sgst": 9}], action="No Action")
		self.alone = self.bill(bill_no="ALONE-1")
		self.doc(self.bill(bill_no="UNKNOWN-1"), linked=False, bill_no="NOBILL-1", supplier_gstin="24AAACR5055K1Z5",
				 supplier_name="Another Supplier")  # fmt: skip
		self.candidate = self.bill(bill_no="FUZZY-1")
		self.doc(self.candidate, linked=False, bill_no="FUZZY-1", action="Pending")
		frappe.db.delete("Purchase Invoice", {"bill_no": "UNKNOWN-1"})  # its bill never existed
		self.downloaded()

	def test_categories_and_gaps_view(self):
		self.seed()
		result = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")
		for r in result["rows"]:
			self.assertEqual(set(r), GRID_KEYS)
		by_bill = {r["erp"]["name"]: r for r in result["rows"] if r["erp"]}
		self.assertEqual(by_bill[self.exact.name]["status"], "matched")
		self.assertEqual(by_bill[self.exact.name]["tone"], "ok")
		self.assertEqual(by_bill[self.exact.name]["ims_status"], "accepted")
		self.assertEqual(by_bill[self.off.name]["status"], "mismatch")
		self.assertEqual(by_bill[self.off.name]["tone"], "red")
		self.assertEqual(by_bill[self.alone.name]["status"], "missing_in_2b")
		self.assertEqual(by_bill[self.candidate.name]["status"], "probable")
		self.assertEqual(by_bill[self.candidate.name]["ims_status"], "pending")
		nobill = next(r for r in result["rows"] if r["document"] == "NOBILL-1")
		self.assertEqual(nobill["status"], "missing_in_books")
		self.assertIsNone(nobill["erp"])
		self.assertEqual(result["counts"]["all"], len(result["rows"]))
		gaps = compare.compare("purchases", COMPANY_GSTIN, self.period)
		self.assertEqual(len(gaps["rows"]), result["counts"]["gaps"])
		self.assertNotIn(self.exact.name, {r["erp"]["name"] for r in gaps["rows"] if r["erp"]})
		self.assertEqual(result["counts"]["matched"] + result["counts"]["gaps"], result["counts"]["all"])

	def test_filters(self):
		self.seed()
		only = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", supplier="24AAACR5055K1Z5")
		self.assertEqual([r["document"] for r in only["rows"]], ["NOBILL-1"])
		named = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", supplier="another")
		self.assertEqual(len(named["rows"]), 1)
		status = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", status="mismatch")
		self.assertEqual([r["erp"]["name"] for r in status["rows"]], [self.off.name])
		pending = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", status="ims_not_decided")
		self.assertEqual([r["erp"]["name"] for r in pending["rows"]], [self.off.name])
		gap = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", min_gap=5)
		self.assertTrue(all(abs(r["gap"]) >= 5 for r in gap["rows"]))
		self.assertNotIn(self.off.name, {r["erp"]["name"] for r in gap["rows"] if r["erp"]})  # its gap is 1
		head = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", head="igst")
		self.assertEqual(head["rows"], [])  # every document is CGST / SGST
		with self.assertRaises(frappe.ValidationError):
			compare.compare("purchases", COMPANY_GSTIN, self.period, status="nonsense")

	def test_group_by_supplier(self):
		self.seed()
		result = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="supplier")
		by = {r["party_gstin"]: r for r in result["rows"]}
		ours = by[SUPPLIER_GSTIN]
		self.assertEqual(ours["missing_in_2b"], 1)
		self.assertEqual(ours["ims_pending"], 2)  # OFF-1 not decided, FUZZY-1 pending
		self.assertEqual(ours["mismatch"], 1)
		self.assertEqual(by["24AAACR5055K1Z5"]["missing_in_books"], 1)
		self.assertEqual(ours["ims_accepted"], 18.0)
		self.assertEqual(ours["drill"]["erp"]["figure"], "compare.documents")
		self.assertEqual(ours["filter"]["supplier"], SUPPLIER_GSTIN)
		drawer = opened(ours["drill"]["erp"])
		self.assertEqual(tax(drawer["total"]), ours["erp"])

	def test_cap_truncates_with_counts(self):
		self.seed()
		with patch.object(compare, "CAP", 2):
			result = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")
		self.assertEqual(len(result["rows"]), 2)
		self.assertTrue(result["truncated"])
		self.assertEqual(result["counts"]["all"], 5)

	def test_reversals_kind(self):
		frappe.get_doc({"doctype": REVERSAL, "gstin": COMPANY_GSTIN, "rule": RULE_42, "status": DRAFT, "due_period": "052026",
						"period": "052026", "journal_entry": "JE-X", "cgst": 5, "sgst": 5}).db_insert()  # fmt: skip
		result = compare.compare("reversals", COMPANY_GSTIN, self.period, view="all")
		row = result["rows"][0]
		self.assertEqual(row["status"], "draft")
		self.assertEqual(row["erp"]["tax"], 10.0)
		self.assertEqual(row["tone"], "amber")

	def test_auto_marks_rows_autopilot_handled(self):
		if not frappe.get_meta("Accounts Intelligence GST Log").has_field("source"):
			self.skipTest("the GST Log has no source field yet (agent A)")
		self.seed()
		frappe.get_doc({"doctype": "Accounts Intelligence GST Log", "action": "IMS", "result": "Done", "source": "Autopilot",
						"reference_doctype": "Purchase Invoice", "documents": frappe.as_json([self.exact.name]),
						"document_count": 1}).insert(ignore_permissions=True)  # fmt: skip
		rows = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"]
		self.assertEqual({r["erp"]["name"] for r in rows if r["auto"] and r["erp"]}, {self.exact.name})

	def test_api_checks_roles_own_gstin_and_kind(self):
		with self.assertRaises(frappe.ValidationError):
			api.compare("purchases", "27AAQCA8719H1ZX", self.period)
		with self.assertRaises(frappe.ValidationError):
			api.compare("bananas", COMPANY_GSTIN, self.period)
		with self.assertRaises(frappe.ValidationError):
			api.home("27AAQCA8719H1ZX")
		self.assertEqual(set(api.home(COMPANY_GSTIN, self.period)), HOME_KEYS)
		user = "ai-home-nobody@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "Nobody", "send_welcome_email": 0}).insert(
				ignore_permissions=True
			)
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError):
				api.home(COMPANY_GSTIN)
			with self.assertRaises(frappe.PermissionError):
				api.compare("purchases", COMPANY_GSTIN, self.period)
		finally:
			frappe.set_user("Administrator")


class TestRefinements(HomeCase):
	"""Product-research refinements: buckets, header, alerts, presets, suggested IMS action, match rule, supplier
	follow-up, reversal types."""

	seed = TestCompareGrid.seed

	def test_buckets_equal_the_rows_their_filter_lists(self):
		self.seed()
		result = home.home(COMPANY_GSTIN, self.period)
		self.assertEqual([b["key"] for b in result["buckets"]], ["claimable_now", "claimable_after_fix", "ims_pending",
																 "missing_in_2b", "missing_in_books", "reversed_ineligible"])  # fmt: skip
		for b in result["buckets"]:
			listed = compare.compare(**b["filter"])
			self.assertEqual(b["count"], listed["counts"]["all"], b["key"])
			self.assertEqual(set(b["itc"]), {"igst", "cgst", "sgst", "cess"})
		by = {b["key"]: b for b in result["buckets"]}
		self.assertEqual(by["claimable_now"]["count"], 1)  # EXACT-1
		self.assertEqual(by["claimable_after_fix"]["count"], 2)  # OFF-1 mismatch, FUZZY-1 probable
		self.assertEqual(by["missing_in_2b"]["count"], 1)
		self.assertEqual(by["missing_in_books"]["count"], 1)
		self.assertEqual(by["claimable_now"]["itc"]["cgst"], 9.0)

	def test_header(self):
		self.seed()
		header = home.home(COMPANY_GSTIN, self.period)["header"]
		self.assertEqual(set(header), {"period", "gstr2b_generated_on", "ims_not_pushed", "gstr3b_filed", "due_date"})
		self.assertIsNotNone(header["gstr2b_generated_on"])
		self.assertIs(header["gstr3b_filed"], False)
		self.doc(self.bill(), action="Rejected", previous_ims_action="No Action")
		self.assertEqual(home.home(COMPANY_GSTIN, self.period)["header"]["ims_not_pushed"], 1)

	def test_alert_itc_claimed_over_gstr2b(self):
		self.bill(claimed=True)  # claimed, in no GSTR-2B
		self.downloaded()
		found = [a for a in home.home(COMPANY_GSTIN, self.period)["alerts"] if a["key"] == "itc_over_2b"]
		self.assertEqual(len(found), 1)
		self.assertEqual(found[0]["tone"], "red")
		self.assertEqual(found[0]["amounts"], {"claimed": 18.0, "gstr2b": 0.0, "excess": 18.0})

	def test_presets_and_suggested_ims(self):
		self.seed()
		claimable = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", preset="claimable")
		self.assertEqual([r["erp"]["name"] for r in claimable["rows"]], [self.exact.name])
		fix = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", preset="needs_fix")
		self.assertEqual({r["status"] for r in fix["rows"]}, {"mismatch", "probable"})
		follow = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", preset="follow_up")
		self.assertEqual([r["erp"]["name"] for r in follow["rows"]], [self.alone.name])
		with self.assertRaises(frappe.ValidationError):
			compare.compare("sales", COMPANY_GSTIN, self.period, preset="claimable")
		rows = {r["document"]: r for r in compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"]}
		self.assertEqual(rows["EXACT-1"]["suggested_ims"], "Accepted")
		self.assertEqual(rows["OFF-1"]["suggested_ims"], "Pending")
		self.assertEqual(rows["OFF-1"]["mismatch_fields"], ["cgst"])
		self.assertEqual(rows["EXACT-1"]["match_rule"], "exact")
		apply = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", apply_suggested=1)
		self.assertEqual({r["document"] for r in apply["rows"]}, {"OFF-1"})  # FUZZY-1 is Pending already

	def test_normalised_number_matches(self):
		bill = self.bill(claimed=True, bill_no="INV-42")
		self.doc(bill, bill_no="INV/42")
		self.downloaded()
		row = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"][0]
		self.assertEqual((row["status"], row["match_rule"]), ("matched", "normalised_number"))

	def test_supplier_followup(self):
		self.seed()
		frappe.db.set_value("Supplier", "_Test Registered Supplier", "email_id", None)
		with patch("frappe.contacts.doctype.contact.contact.get_default_contact", return_value=None):
			with self.assertRaisesRegex(frappe.ValidationError, "No email on _Test Registered Supplier"):
				api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		frappe.db.set_value("Supplier", "_Test Registered Supplier", "email_id", "supplier@example.com")
		with patch("frappe.sendmail") as sendmail:
			result = api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		self.assertEqual(result["documents"], 1)
		self.assertEqual(sendmail.call_args.kwargs["recipients"], ["supplier@example.com"])
		self.assertIn("ALONE-1", sendmail.call_args.kwargs["message"])
		grouped = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="supplier")["rows"]
		ours = next(g for g in grouped if g["party_gstin"] == SUPPLIER_GSTIN)
		self.assertIsNotNone(ours["last_followup"])
		self.assertIn("gstr1_filed", ours)
		[log] = frappe.get_all(compare.LOG, filters={"reference_doctype": "Supplier"}, fields=["name", "action", "documents"],
							   order_by="creation desc", limit=1)  # fmt: skip
		self.assertEqual((log.action, frappe.parse_json(log.documents)), ("Follow-up", ["_Test Registered Supplier"]))
		# a follow-up logged before it had an action of its own (action IMS on the Supplier) still reads back
		frappe.db.delete(compare.LOG, {"reference_doctype": "Supplier", "name": ["!=", log.name]})
		frappe.db.set_value(compare.LOG, log.name, "action", "IMS")
		self.assertIn("_Test Registered Supplier", compare.last_followups({"_Test Registered Supplier"}))
		with self.assertRaises(frappe.ValidationError):  # nothing of that supplier missing
			api.supplier_followup(COMPANY_GSTIN, "24AAACR5055K1Z5", self.period)

	def test_reversal_types(self):
		frappe.get_doc({"doctype": REVERSAL, "gstin": COMPANY_GSTIN, "rule": RULE_42, "status": DRAFT, "due_period": "052026",
						"period": "052026", "journal_entry": "JE-Y", "cgst": 5, "sgst": 5}).db_insert()  # fmt: skip
		row = compare.compare("reversals", COMPANY_GSTIN, self.period, view="all", preset="reversal_due")["rows"][0]
		self.assertEqual((row["type"], row["table"]), ("permanent", "4(B)(1)"))
