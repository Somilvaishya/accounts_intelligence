"""Tests for the inter-company assistant's facts, through its Frappe Flow tools (flow_tools.py; the model, the chat
and the log are Flow's since 2026-12-14). These check what the model is given: figures worked out, formatted, and
only what the question asks."""

import json
import re

import frappe
from frappe.flow import ToolContext

from accounts_intelligence import assistant, flow_tools, open_items
from accounts_intelligence.reconcile import OPEN_ITEM
from accounts_intelligence.sync import RELATED_PARTY
from accounts_intelligence.tests.test_auth import FrappeTestCase
from accounts_intelligence.tests.test_reconcile import A, B, _add, _balance, two_companies
from accounts_intelligence.tests.test_rpt import DIRECTOR, _tx

CTX = ToolContext(session_id="test", agent="test", user="Administrator")


def _documents(lines) -> list[str]:
	"""The document numbers in the lines the model is given."""
	return [re.search(r"\b(SI|PI|PAY)-\d+\b", json.dumps(line)).group(0) for line in lines]


class TestAssistant(FrappeTestCase):
	def setUp(self):
		two_companies()
		frappe.db.delete(OPEN_ITEM)
		frappe.db.delete(RELATED_PARTY)
		_add(A, "Sales Invoice", "SI-1", "2026-10-01", 100)
		_add(B, "Purchase Invoice", "PI-1", "2026-10-02", 250, bill_no="SI-7")
		_add(A, "Payment Entry", "PAY-1", "2026-10-05", 5000, payment_type="Pay")
		_balance(A, "Customer", "2026-10-31", 1000)
		_balance(B, "Supplier", "2026-10-31", -900)

	def test_open_items_are_found_and_the_figures_come_worked_out(self):
		facts = flow_tools.intercompany_open_items(recorded_by="AL", status="missing", sort="oldest", ctx=CTX)
		self.assertEqual(_documents(facts["lines"]), ["SI-1", "PAY-1"])
		self.assertIn("₹5,000.00", json.dumps(facts, ensure_ascii=False), "amounts reach the model already formatted")
		self.assertNotIn("PI-1", json.dumps(facts), "Beta's own document is not one Alpha recorded")
		money = flow_tools.intercompany_open_items(kind="money", ctx=CTX)
		self.assertEqual(_documents(money["lines"]), ["PAY-1"])

	def test_a_pair_summary_says_who_owes_whom(self):
		facts = json.dumps(flow_tools.intercompany_pair(company_a="Beta", company_b=A, ctx=CTX), ensure_ascii=False)
		self.assertIn("BL owes AL ₹1,000.00", facts)
		self.assertIn("BL owes AL ₹900.00", facts)
		self.assertIn("₹100.00", facts, "the balance difference")

	def test_a_document_is_found_by_its_bill_number(self):
		facts = flow_tools.intercompany_find_document(text="si-7", ctx=CTX)
		self.assertEqual(_documents(facts["lines"]), ["PI-1"])
		self.assertRaises(frappe.ValidationError, flow_tools.intercompany_find_document, text="s", ctx=CTX)

	def test_a_company_not_known_or_named_twice_is_refused(self):
		for a, b in (("AL", "Nobody"), ("AL", "AL")):
			self.assertRaises(frappe.ValidationError, flow_tools.intercompany_pair, company_a=a, company_b=b, ctx=CTX)

	def test_amounts_use_indian_grouping(self):
		self.assertEqual(assistant._inr(77561783), "₹7,75,61,783.00")
		self.assertEqual(assistant._inr(-14040), "-₹14,040.00")
		self.assertEqual(assistant._inr(5), "₹5.00")

	def test_only_the_dashboards_users_can_ask(self):
		in_test, frappe.flags.in_test = frappe.flags.in_test, False  # only_for lets everyone through in tests
		frappe.set_user("Guest")
		try:
			self.assertRaises(frappe.PermissionError, flow_tools.intercompany_summary, ctx=CTX)
		finally:
			frappe.set_user("Administrator")
			frappe.flags.in_test = in_test

	def test_the_email_facts_list_what_the_other_company_has_to_look_at(self):
		facts = flow_tools.intercompany_email_facts(from_company="AL", to_company="BL", ctx=CTX)
		self.assertEqual(_documents(facts["missing_in_your_books"]), ["SI-1", "PAY-1"])
		self.assertEqual(_documents(facts["in_your_books_not_ours"]), ["PI-1"])
		self.assertEqual(facts["balance_in_our_books"], "BL owes AL ₹1,000.00")
		self.assertEqual((facts["from"], facts["to"]), ("Alpha Ltd", "Beta Ltd"))

	def test_an_explained_line_is_left_out_of_the_email_and_shown_in_open_items(self):
		key = next(i["key"] for i in open_items.items()["items"] if (i["a"] or {}).get("name") == "SI-1")
		open_items.review(A, B, key, status="Explained", reason="Will be booked", note="in November")
		facts = flow_tools.intercompany_email_facts(from_company="AL", to_company="BL", ctx=CTX)
		self.assertEqual(len(facts["missing_in_your_books"]), 1, "only PAY-1 is left to ask about")
		self.assertIn("Explained; Will be booked; in November", json.dumps(flow_tools.intercompany_open_items(ctx=CTX)))

	def test_related_party_transactions_come_from_the_rpt_report(self):
		frappe.get_doc(
			{
				"doctype": RELATED_PARTY,
				"pan": DIRECTOR,
				"party_name": "Director One",
				"relationship": "Key managerial personnel",
			}
		).insert(ignore_permissions=True)
		_tx(A, DIRECTOR, "Sales Invoice", "SI-D", "2026-08-01", 1000, tax=180)
		facts = json.dumps(
			flow_tools.intercompany_related_parties(company="AL", from_date="2026-04-01", ctx=CTX), ensure_ascii=False
		)
		self.assertIn("Director One", facts)
		self.assertIn('"sales": "₹1,000.00"', facts, "without tax")
