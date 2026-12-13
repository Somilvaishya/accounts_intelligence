"""Tests for Home and Compare (round 5, backend H): home's ERP / GST portal / IMS figures equal what the existing pages
show, needs_you counts equal the rows and issues behind them, and the Compare grid (purchases,
sales, reversals) with its match categories, filters, supplier grouping and cap."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_to_date, flt, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, breakup, compare, home, ims, periods, tieout, views
from accounts_intelligence.gst.reversal import DOCTYPE as REVERSAL
from accounts_intelligence.gst.reversal import DRAFT, RULE_42
from accounts_intelligence.gst.reversal import view as reversal_view
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.gst_helpers import (
	COMPANY,
	COMPANY_GSTIN,
	SUPPLIER_GSTIN,
	GSTTestCase,
	this_period,
)
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase

INWARD = "GST Inward Supply"
HOME_KEYS = {"verdict", "period", "compare", "needs_you", "autopilot", "note", "buckets", "header", "alerts"}
ROW_KEYS = {"key", "label", "erp", "portal", "ims", "gap", "state", "note", "note_detail", "drill", "link", "gstins"}
NEED_KEYS = {"key", "title", "detail", "count", "amount", "tone", "action", "link", "gstin"}
GRID_KEYS = {"key", "gstin", "document", "date", "party", "party_gstin", "erp", "portal", "ims", "status", "ims_status",
			 "match_rule", "mismatch_fields", "suggested_ims", "gap", "tone", "why", "auto", "autopilot_next"}  # fmt: skip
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

	def contact(self, name, email=None, suppliers=("_Test Registered Supplier",), primary=0):
		doc = frappe.get_doc({"doctype": "Contact", "first_name": name, "is_primary_contact": primary,
							  "email_ids": [{"email_id": email, "is_primary": 1}] if email else [],
							  "links": [{"link_doctype": "Supplier", "link_name": s} for s in suppliers]})  # fmt: skip
		return doc.insert(ignore_permissions=True).name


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
		self.assertEqual(
			set(result["autopilot"]["did"]), {"linked", "accepted", "uploaded", "claimed", "drafts", "regenerated"}
		)

	def test_default_period_is_the_open_month_so_home_reads_as_of_today(self):
		"""Owner 2026-12-12 (no numbers that disagree on one screen): the verdict on Home is as of today, so by default
		everything else on Home is open up to today too (the open month); an earlier month can be picked."""
		self.assertEqual(home.home(COMPANY_GSTIN)["period"], this_period())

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
		with patch.object(compare, "autopilot_on", return_value=True):
			result = home.home(COMPANY_GSTIN, self.period)
		self.assertIsNone(self.need(result, "ims_decide"))

	def test_autopilot_leaves_credit_notes_and_portal_decisions_to_a_person(self):
		self.doc(self.bill(), action="No Action")  # exact invoice: the autopilot's
		self.doc(self.bill(), action="Pending")  # pending here: a person's
		credit = self.bill(is_return=1, qty=-1)
		self.doc(credit, action="No Action", doc_type="Credit Note", classification="CDNR")
		with patch.object(compare, "autopilot_on", return_value=True):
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
		"""Home leaves no code out (since 2026-12-12), so its verdict is the one every other page shows, and every red
		issue and data item counts: TDS / TCS's (T1–T3, D13; back 2026-12-13) as any other."""
		from accounts_intelligence.gst import issues, verdict

		fake = [issues.normalise({"code": c, "area": a, "gstin": COMPANY_GSTIN, "period": self.period, "message": c,
								  "action": c, "severity": "red"})
				for c, a in (("D11", "data"), ("D12", "data"), ("D13", "data"), ("L1", "liability"), ("T1", "tdstcs"),
							 ("T3", "tdstcs"))]  # fmt: skip
		with patch("accounts_intelligence.gst.cache.issues_of", return_value={COMPANY_GSTIN: fake}):
			result = home.home(COMPANY_GSTIN, self.period)
			self.assertEqual(result["verdict"]["summary"], verdict.verdict(COMPANY_GSTIN)["summary"])
		self.assertEqual(self.need(result, "data_missing")["count"], 3)
		self.assertEqual(self.need(result, "issues")["count"], 3)
		self.assertIn("T3 (1)", self.need(result, "issues")["detail"])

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
		self.assertEqual(ours["ims_pending"], 1)  # OFF-1 to decide; FUZZY-1 (Pending) is not linked: link it first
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
						"message": f"{COMPANY_GSTIN}: claimed", "document_count": 1}).insert(ignore_permissions=True)  # fmt: skip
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
		self.assertEqual(by["claimable_now"]["count"], 0)  # EXACT-1 is claimed already: open up to the period, nothing
		self.assertEqual(by["claimable_after_fix"]["count"], 2)  # OFF-1 mismatch (claimed, IMS still open), FUZZY-1 probable
		self.assertEqual(by["ims_pending"]["count"], 1)  # OFF-1
		self.assertEqual(by["missing_in_2b"]["count"], 1)
		self.assertEqual(by["missing_in_books"]["count"], 1)

	def test_header(self):
		self.seed()
		header = home.home(COMPANY_GSTIN, self.period)["header"]
		self.assertEqual(set(header), {"period", "scope", "scope_label", "gstr2b_generated_on", "ims_not_pushed",
									   "gstr3b_filed", "due_date"})  # fmt: skip
		self.assertEqual(header["scope"], "open")
		self.assertTrue(header["scope_label"].startswith("Open up to"))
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
		# P2-6: below the rule 88D threshold it is ITC beyond GSTR-2B, not a DRC-01C notice risk
		self.assertNotIn("DRC-01C", found[0]["text"])
		self.assertIsNone(found[0]["notice"])

	def test_alert_itc_over_gstr2b_names_the_drc_01c_risk_only_near_or_past_the_threshold(self):
		from accounts_intelligence.gst import notice_risk

		self.bill(claimed=True)
		self.downloaded()
		for amount, notice, words in ((17, "red", "DRC-01C notice risk"), (19, "amber", "near the DRC-01C threshold")):
			with patch.dict(notice_risk.THRESHOLDS, {"amount": amount}):
				[found] = [a for a in home.home(COMPANY_GSTIN, self.period)["alerts"] if a["key"] == "itc_over_2b"]
			self.assertEqual((found["notice"], found["tone"]), (notice, "red"))
			self.assertIn(words, found["text"])

	def test_presets_and_suggested_ims(self):
		self.seed()
		claimable = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", preset="claimable")
		self.assertEqual(claimable["rows"], [])  # EXACT-1 matches, but it is claimed already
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
		with patch("frappe.sendmail") as sendmail, self.assertRaisesRegex(frappe.ValidationError, "No email on _Test Registered Supplier"):
			api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		sendmail.assert_not_called()
		contact = self.contact("Accounts Desk", "supplier@example.com")
		frappe.db.set_value("Supplier", "_Test Registered Supplier", "supplier_primary_contact", contact)
		with patch("frappe.sendmail") as sendmail:
			result = api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		self.assertEqual(result["documents"], 1)
		self.assertEqual((result["sent_to"], result["contact"]), ("supplier@example.com", contact))
		self.assertIn("supplier@example.com", result["message"])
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


class TestOneScope(HomeCase):
	"""Round 5 fix pass (the owner's screenshot and a fresh review): one scope for the buckets and Needs you (open up to
	the period), one number for IMS to decide, reversals up to the period, links that open the rows they count, a
	document in one month, unknown never 0, what a person took back is theirs, follow-ups only once GSTR-2B is out, short
	notes, and one Rule 37 run."""

	def setUp(self):
		super().setUp()
		self.month = periods.shift(self.period, -1)  # the month before: still open up to this one
		self.month_day = str(add_days(periods.to_date(self.month), 14))

	def portal_only(self, bill_no, period=None, **kwargs):
		"""A supplier document with no bill (its bill deleted, as if it never existed)."""
		throwaway = self.bill(bill_no=f"GONE-{bill_no}")
		kwargs = {"supplier_gstin": "24AAACR5055K1Z5", "supplier_name": "Another Supplier", **kwargs}
		doc = self.doc(throwaway, linked=False, bill_no=bill_no, return_period_2b=period or self.period,
					   sup_return_period=period or self.period, **kwargs)  # fmt: skip
		frappe.db.delete("Purchase Invoice", {"name": throwaway.name})
		return doc

	def listed(self, args) -> list[dict]:
		return compare.compare(**args)["rows"]

	def test_buckets_count_what_is_open_up_to_the_period_and_open_their_rows(self):
		old = self.bill(bill_no="OLD-1", posting_date=self.month_day, set_posting_time=1)  # last month, not on the portal
		self.portal_only("OLDDOC-1", self.month)  # last month's document, no bill
		self.bill(bill_no="NOW-1")
		self.downloaded(self.month)
		self.downloaded()
		result = home.home(COMPANY_GSTIN, self.period)
		by = {b["key"]: b for b in result["buckets"]}
		self.assertEqual(by["missing_in_2b"]["count"], 2)  # OLD-1 and NOW-1: not this month's alone
		self.assertEqual(by["missing_in_books"]["count"], 1)  # OLDDOC-1
		for b in result["buckets"]:
			rows = self.listed(b["filter"])
			self.assertEqual(len(rows), b["count"], b["key"])
			self.assertEqual(b["filter"]["scope"], "open")
			self.assertIn("Open up to", b["note"])
		self.assertIn("OLD-1", {r["document"] for r in self.listed(by["missing_in_2b"]["filter"])})
		# the period's own grid keeps its month only
		self.assertNotIn("OLD-1", {r["document"] for r in compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"]})
		# Needs you counts the same span: last month's bill is one of the bills not on the portal
		stuck = [r for r in views.claims("Unclaimed", COMPANY_GSTIN, None, self.period)["rows"] if r["no_document"]]
		self.assertIn(old.name, {r["name"] for r in stuck})
		self.assertEqual(self.need(result, "not_on_portal")["count"], by["missing_in_2b"]["count"])
		self.assertTrue(result["header"]["scope_label"].startswith(f"Open up to {compare._month(self.period)}"))

	def test_ims_to_decide_is_one_number_and_its_link_opens_those_rows(self):
		self.doc(self.bill(bill_no="EXACT-9"), action="No Action")  # the autopilot accepts it
		self.doc(self.bill(bill_no="OFF-9"), action="No Action", items=[{"taxable_value": 100, "rate": 18, "cgst": 8, "sgst": 9}])
		self.doc(self.bill(bill_no="PEND-9"), action="Pending")
		self.portal_only("NOBILL-9", action="No Action")  # no bill: missing in the books, not to decide
		settled = self.bill(claimed=True, bill_no="DONE-9")
		self.doc(settled, action="Accepted")
		old = self.bill(bill_no="OLD-9", posting_date=self.month_day, set_posting_time=1)
		self.doc(old, return_period_2b=self.month, sup_return_period=self.month, action="Pending")
		self.downloaded(self.month)
		self.downloaded()
		for on, expected in ((True, {"OFF-9", "PEND-9", "OLD-9"}), (False, {"EXACT-9", "OFF-9", "PEND-9", "OLD-9"})):
			with patch.object(compare, "autopilot_on", return_value=on):
				result = home.home(COMPANY_GSTIN, self.period)
				need = self.need(result, "ims_decide")
				bucket = next(b for b in result["buckets"] if b["key"] == "ims_pending")
				opened = self.listed(need["link"]["params"])
				filtered = self.listed(bucket["filter"])
			self.assertEqual(need["count"], len(expected), on)
			self.assertEqual(bucket["count"], need["count"])
			self.assertEqual({r["document"] for r in opened}, expected)
			self.assertEqual({r["document"] for r in filtered}, expected)
			self.assertEqual(need["link"]["page"], "compare")
			self.assertEqual(need["amount"], tax({h: sum(r["portal"]["heads"][h] for r in opened) for h in ("igst", "cgst", "sgst", "cess")}))
		self.assertIn("the autopilot is off", need["detail"])

	def test_reversals_due_stop_at_the_period(self):
		for due in ("052026", self.period):
			frappe.get_doc({"doctype": REVERSAL, "gstin": COMPANY_GSTIN, "rule": RULE_42, "status": DRAFT, "due_period": due,
							"period": due, "journal_entry": f"JE-{due}", "cgst": 5, "sgst": 5}).db_insert()  # fmt: skip
		for period, expected in ((self.month, 10.0), (self.period, 20.0)):
			row = self.row(home.home(COMPANY_GSTIN, period), "reversals")
			self.assertEqual(row["erp"], expected, period)
			listed = self.listed(row["link"]["params"])
			self.assertEqual(tax({h: sum(r["erp"]["heads"][h] for r in listed) for h in ("igst", "cgst", "sgst", "cess")}), expected)
			self.assertEqual(tax(opened(row["drill"]["erp"])["total"]), expected)

	def test_deferred_bills_open_the_rows_counted(self):
		def row(name, reason, ready_for=None, kind=None):
			return {"doctype": "Purchase Invoice", "name": name, "ready_kind": kind, "late_ok": False, "ready_for": ready_for,
					"defer_reason": reason, "no_document": False, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0}  # fmt: skip

		cases = (
			([row("A", "Supplier to amend", self.period, "open")], {"tab": "ready", "deferred": 1}),
			([row("B", "Goods not received"), row("C", "Goods not received")], {"tab": "stuck", "group": "defer:Goods not received"}),
			([row("D", "Supplier to amend", self.month, "filed"), row("E", "Goods not received")], {"tab": "unclaimed", "deferred": 1}),
		)
		for rows, wanted in cases:
			tabs = {"Unclaimed": {COMPANY_GSTIN: {"rows": rows}}, "Portal only": {COMPANY_GSTIN: {"rows": []}}}
			with patch("accounts_intelligence.gst.cache.claims_of", side_effect=lambda tab, *a, **k: tabs[tab]):
				item = self.need(home.home(COMPANY_GSTIN, self.period), "deferred")
			self.assertEqual(item["count"], len(rows))
			self.assertEqual(item["link"]["page"], "claims")
			self.assertEqual({k: v for k, v in item["link"]["params"].items() if k in ("tab", "deferred", "group")}, wanted)

	def test_claimable_now_leaves_claimed_bills_out(self):
		claimed = self.bill(claimed=True, bill_no="CLM-1")
		self.doc(claimed, action="Accepted")
		ready = self.bill(bill_no="RDY-1")
		self.doc(ready, action="Accepted")
		self.downloaded()
		rows = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", preset="claimable")["rows"]
		self.assertEqual([r["document"] for r in rows], ["RDY-1"])
		bucket = next(b for b in home.home(COMPANY_GSTIN, self.period)["buckets"] if b["key"] == "claimable_now")
		self.assertEqual(bucket["count"], 1)

	def test_a_supplier_document_is_of_one_month(self):
		bill = self.bill(claimed=True, bill_no="LATE-FILED")
		# in GSTR-2B of this month, filed by the supplier for last month: this month's only
		self.doc(bill, return_period_2b=self.period, sup_return_period=self.month, action="Accepted")
		self.downloaded(self.month)
		self.downloaded()
		names = lambda p: {(r["portal"] or {}).get("name") for r in compare.compare("purchases", COMPANY_GSTIN, p, view="all")["rows"]}
		doc = frappe.db.get_value(INWARD, {"bill_no": "LATE-FILED"}, "name")
		self.assertIn(doc, names(self.period))
		self.assertNotIn(doc, names(self.month))
		self.assertEqual([d.name for d in home.ims_accepted(COMPANY_GSTIN, [self.month])], [])
		self.assertEqual([d.name for d in home.ims_accepted(COMPANY_GSTIN, [self.period])], [doc])

	def test_company_ims_figure_is_unknown_when_one_gstins_is(self):
		label = "Purchases"
		unknown = home._part(label, 10.0, None, None, "na", "GSTR-2B Dec 2026 comes on 14 Jan 2027.", unknown=("ims",))
		known = home._part(label, 5.0, None, 0.0, "na", "GSTR-2B Dec 2026 comes on 14 Jan 2027.")
		row = home._combine("purchases", {"A": unknown, "B": known}, None, self.period)
		self.assertIsNone(row["ims"])  # not 0: one GSTIN's IMS is not known
		self.assertEqual(row["erp"], 15.0)
		self.assertNotIn("_unknown", row)
		self.assertNotIn("_unknown", row["gstins"][0])
		# a GSTIN whose IMS was never downloaded says so on its own row
		self.assertIn("ims", home.purchases(COMPANY_GSTIN, self.period)["_unknown"])

	def test_documents_a_person_took_back_are_theirs(self):
		if not all(frappe.get_meta(compare.LOG).has_field(f) for f in ("source", "undone", "details", "document")):
			self.skipTest("the GST Log has no autopilot fields")
		doc = self.doc(self.bill(bill_no="BACK-1"), action="No Action")  # exact: the autopilot's, until a person undoes it
		with patch.object(compare, "autopilot_on", return_value=True):
			self.assertEqual(compare.autopilot_takes(COMPANY_GSTIN, [doc.name]), {doc.name})
			self.assertIsNone(self.need(home.home(COMPANY_GSTIN, self.period), "ims_decide"))
			frappe.get_doc({"doctype": compare.LOG, "action": "IMS", "result": "Done", "source": "Autopilot", "undone": 1,
							"reference_doctype": INWARD, "documents": frappe.as_json([doc.name]), "document_count": 1,
							"document": doc.name,
							"message": f"{COMPANY_GSTIN}: supplier document accepted",
							"details": frappe.as_json({"kind": "accept", "inward": doc.name, "gstin": COMPANY_GSTIN})}).insert(
				ignore_permissions=True
			)  # fmt: skip
			self.assertEqual(compare.autopilot_takes(COMPANY_GSTIN, [doc.name]), set())
			item = self.need(home.home(COMPANY_GSTIN, self.period), "ims_decide")
		self.assertEqual(item["count"], 1)
		self.assertIn("1 taken back from the autopilot", item["detail"])

	def test_missing_in_gstr2b_waits_for_the_gstr2b(self):
		self.bill(bill_no="WAIT-1")  # this month's GSTR-2B is not out yet
		[row] = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"]
		self.assertEqual(row["status"], "2b_not_out")
		self.assertIn("GSTR-2B", row["why"])
		bucket = next(b for b in home.home(COMPANY_GSTIN, self.period)["buckets"] if b["key"] == "missing_in_2b")
		self.assertEqual(bucket["count"], 0)
		why = f"GSTR-2B {compare._month(self.period)} is not out yet: nothing can be missing from it."
		with patch("frappe.sendmail") as sendmail, self.assertRaisesRegex(frappe.ValidationError, why):
			api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		sendmail.assert_not_called()
		[group] = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="supplier")["rows"]
		self.assertEqual(group["followup_why"], why)
		self.downloaded()
		self.assertEqual(compare.compare("purchases", COMPANY_GSTIN, self.period, view="all")["rows"][0]["status"], "missing_in_2b")

	def test_followup_goes_to_the_primary_contact_else_the_first_linked_one(self):
		supplier = "_Test Registered Supplier"
		# ERPNext 16.63 refuses a group-type Supplier Group on a supplier: a leaf one
		group = frappe.db.get_value("Supplier Group", {"is_group": 0}) or frappe.get_doc(
			{"doctype": "Supplier Group", "supplier_group_name": "AI Test Suppliers", "parent_supplier_group": "All Supplier Groups"}
		).insert(ignore_permissions=True).name  # fmt: skip
		other = frappe.get_doc({"doctype": "Supplier", "supplier_name": "AI Other Supplier", "supplier_group": group}
							   ).insert(ignore_permissions=True).name  # fmt: skip
		theirs = self.contact("Their Desk", "theirs@example.com", suppliers=(other,))
		frappe.db.set_value("Supplier", other, "supplier_primary_contact", theirs)
		# another supplier's primary contact, not linked to ours: never ours
		frappe.db.set_value("Supplier", supplier, "supplier_primary_contact", theirs)
		self.assertIsNone(compare.recipients([supplier])[supplier])
		second = self.contact("Zed Desk", "zed@example.com")
		first = self.contact("Abe Desk", "abe@example.com")
		frappe.db.set_value("Contact", first, "creation", add_to_date(now_datetime(), days=-2))
		self.assertEqual(compare.recipients([supplier])[supplier], ("abe@example.com", first))  # the oldest linked one
		mute = self.contact("Mute Desk")  # no email: the next linked contact with one
		frappe.db.set_value("Supplier", supplier, "supplier_primary_contact", mute)
		self.assertEqual(compare.recipients([supplier])[supplier], ("abe@example.com", first))
		frappe.db.set_value("Supplier", supplier, "supplier_primary_contact", second)
		self.assertEqual(compare.recipients([supplier])[supplier], ("zed@example.com", second))  # the primary contact
		# linked to ours too: another supplier's primary contact may be ours
		linked = frappe.get_doc("Contact", theirs)
		linked.append("links", {"link_doctype": "Supplier", "link_name": supplier})
		linked.save(ignore_permissions=True)
		frappe.db.set_value("Supplier", supplier, "supplier_primary_contact", theirs)
		self.assertEqual(compare.recipients([supplier])[supplier], ("theirs@example.com", theirs))

	def test_one_followup_a_day_per_supplier_and_period(self):
		self.bill(bill_no="GONE-1")
		self.downloaded()
		contact = self.contact("Accounts Desk", "desk@example.com")
		frappe.db.set_value("Supplier", "_Test Registered Supplier", "supplier_primary_contact", contact)
		[group] = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="supplier")["rows"]
		self.assertEqual((group["followup_to"], group["followup_why"]), ("desk@example.com", None))
		with patch("frappe.sendmail") as sendmail:
			result = api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
			self.assertEqual(result["sent_to"], "desk@example.com")
			with self.assertRaisesRegex(frappe.ValidationError, "went to desk@example.com on .*: the next can go after"):
				api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)
		self.assertEqual(sendmail.call_count, 1)
		[group] = compare.compare("purchases", COMPANY_GSTIN, self.period, view="all", group_by="supplier")["rows"]
		self.assertIn("went to desk@example.com", group["followup_why"])
		frappe.db.sql(f"update `tab{compare.LOG}` set creation = %s where reference_doctype = 'Supplier'",
					  add_to_date(now_datetime(), hours=-25))  # fmt: skip
		with patch("frappe.sendmail"):
			self.assertEqual(api.supplier_followup(COMPANY_GSTIN, SUPPLIER_GSTIN, self.period)["documents"], 1)

	def test_compare_notes_are_short_with_the_detail_apart(self):
		long = ("GSTR-1 Dec 2026 not filed yet (not due, due 11 Jan 2027): invoices e-invoicing applies to against their "
				"IRN; 12 invoices without one.")  # fmt: skip
		parts = {g: home._part("Sales", 1.0, 1.0, None, "ok", home._short(long), detail=long) for g in ("09A", "07A")}
		row = home._combine("sales", parts, None, self.period)
		self.assertLessEqual(len(row["note"]), home.NOTE_MAX)
		self.assertEqual(row["note_detail"].split("\n"), [f"09A: {long}", f"07A: {long}"])
		ims = {"09A": home._part("Purchases", 1.0, None, 1.0, "na", "GSTR-2B Dec 2026 comes on 14 Jan 2027"),
			   "07A": home._part("Purchases", 1.0, None, None, "na", "GSTR-2B Dec 2026 comes on 14 Jan 2027 · IMS is not downloaded",
								 unknown=("ims",))}  # fmt: skip
		self.assertEqual(home._combine("purchases", ims, None, self.period)["note"],
						 "GSTR-2B Dec 2026 comes on 14 Jan 2027 · IMS is not downloaded (1 of 2)")  # fmt: skip
		for r in home.home(COMPANY_GSTIN, self.period)["compare"]:
			self.assertTrue(r["note"] is None or len(r["note"]) <= home.NOTE_MAX, r)

	def test_home_works_rule_37_out_once_and_reads_one_ledger_row(self):
		from accounts_intelligence.gst.liability import ledger as credit
		from accounts_intelligence.gst.reversal import once, rule37

		real = rule37._work_out
		with patch.object(rule37, "_work_out", side_effect=real) as runs, \
				patch.object(credit, "credit_ledger", side_effect=AssertionError("the whole ledger")):  # fmt: skip
			home.home(COMPANY_GSTIN, self.period)
			home.home(None, self.period)
		self.assertEqual(runs.call_count, 2)  # one per Home
		with once():
			ahead = rule37.work_out([COMPANY_GSTIN], None, ahead=30)
			today = rule37.work_out([COMPANY_GSTIN])
		self.assertEqual([b.name for b in today], [b.name for b in rule37.work_out([COMPANY_GSTIN])])
		self.assertLessEqual({b.name for b in today}, {b.name for b in ahead})
