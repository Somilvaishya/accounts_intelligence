"""Tests for Accounts Intelligence's AI on Frappe Flow (2026-12-14, owner: "I will like Frappe to have the upperhand"):
the GST and inter-company assistants are Flow agents with our read-only tools and skills, started from the page's
"Ask AI" button (open_session); without Flow, or before a Flow Model exists, nothing is offered and the button says
why. No test calls an AI vendor or the flow server (Flow's FakeDaemon stands in)."""

import sys
import types
from unittest.mock import patch

import frappe
from frappe.flow import ToolContext
from frappe.flow.daemon.client import DaemonClient
from frappe.flow.lib.model import clear_enabled_cache
from frappe.flow.lib.tool import Tool
from frappe.flow.tests.test_fake_daemon import FakeDaemon

from accounts_intelligence import flow_agents, flow_tools
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

CTX = ToolContext(session_id="test", agent="test", user="Administrator")
MODEL_TITLE = "AI Test Chat Model"


def _model() -> str:
	if not frappe.db.exists("Flow Provider", "openai"):
		frappe.get_doc({"doctype": "Flow Provider", "provider": "openai", "api_key": "test-key", "enabled": 1}).insert()
	name = frappe.db.get_value("Flow Model", {"title": MODEL_TITLE})
	if not name:
		name = frappe.get_doc({"doctype": "Flow Model", "title": MODEL_TITLE, "model_id": "openai/gpt-4o-mini",
							   "enabled": 1}).insert().name  # fmt: skip
	clear_enabled_cache()
	return name


class TestFlowAI(GSTTestCase):
	def tearDown(self):
		clear_enabled_cache()
		super().tearDown()

	def test_without_flow_nothing_is_offered_and_the_button_says_why(self):
		with patch.object(flow_agents, "flow_installed", return_value=False):
			self.assertEqual(flow_agents.agents(), [])
			result = flow_agents.open_session("gst")
		self.assertFalse(result["ok"])
		self.assertIn("Frappe v16.65", result["reason"])

	def test_an_older_flow_without_the_v16_65_api_says_update_frappe(self):
		older = types.ModuleType("frappe.flow.lib.model")  # Flow before 16.65: frappe.flow is there, is_enabled is not
		with patch.dict(sys.modules, {"frappe.flow.lib.model": older}):
			self.assertFalse(flow_agents.flow_installed())
			self.assertEqual(flow_agents.agents(), [])
			result = flow_agents.open_session("gst")
		self.assertFalse(result["ok"])
		self.assertIn("Frappe v16.65", result["reason"])

	def test_without_a_flow_model_the_button_says_how_to_set_it_up(self):
		with patch.object(flow_agents, "default_model", return_value=None), \
			 patch("frappe.flow.lib.model.is_enabled", return_value=False):  # fmt: skip
			self.assertEqual(flow_agents.agents(), [])
			result = flow_agents.open_session("gst")
		self.assertFalse(result["ok"])
		self.assertIn("Flow Provider", result["reason"])
		self.assertEqual(result["setup"], "/app/flow-provider")

	def test_two_agents_with_their_tools_and_skills(self):
		model = _model()
		with patch.object(flow_agents, "default_model", return_value=model):
			found = {a.name: a for a in flow_agents.agents()}
		self.assertEqual(set(found), {"accounts_intelligence/GST Assistant", "accounts_intelligence/Inter-company Assistant"})
		gst, inter = found["accounts_intelligence/GST Assistant"], found["accounts_intelligence/Inter-company Assistant"]
		self.assertTrue(all(isinstance(t, Tool) for t in gst.tools + inter.tools))
		self.assertTrue(all(t.name.startswith("gst_") for t in gst.tools))
		self.assertGreaterEqual(len(gst.tools), 15)
		self.assertIn("gst-health-check", gst.skills)
		self.assertFalse(any(t.requires_confirmation for t in gst.tools + inter.tools))  # read-only: no writes
		self.assertIn("never invent", gst.instructions)
		# the hook lists every tool, for agents made in the desk too
		hooked = set(frappe.get_hooks("flow_tools"))
		for t in gst.tools + inter.tools:
			self.assertIn(f"accounts_intelligence.flow_tools.{t.func.__name__}", hooked)

	def test_open_session_syncs_the_page_agent_and_starts_a_chat(self):
		model = _model()
		daemon = FakeDaemon()
		with patch.object(DaemonClient, "for_site", return_value=daemon), \
			 patch.object(flow_agents, "default_model", return_value=model):  # fmt: skip
			result = flow_agents.open_session("gst", f"GST · {COMPANY_GSTIN} · Oct 2026")
		self.assertTrue(result["ok"], result)
		session = frappe.get_doc("Flow Session", result["session"])
		self.assertEqual(session.agent, "accounts_intelligence/GST Assistant")
		self.assertEqual(session.title, f"GST · {COMPANY_GSTIN} · Oct 2026")
		agent = frappe.get_doc("Flow Agent", "accounts_intelligence/GST Assistant")
		self.assertTrue(agent.is_system_generated)
		self.assertIn("accounts_intelligence/gst_verdict", [row.tool for row in agent.tools])
		self.assertRaises(frappe.ValidationError, flow_agents.open_session, "sales")
		self.assertFalse(frappe.db.exists("Flow Run", {"session": result["session"]}))  # nothing asked: no run

	def test_a_user_without_the_flow_user_role_is_told_before_any_chat_is_made(self):
		"""Flow's panel streams a chat only to a user who may read the Flow Session (Flow User or System Manager). A GST
		user without the role got a chat made anyway, then "Live updates are unavailable for this conversation" (prod,
		2026-12-20). Now the button says which role to ask for, and no session is written."""
		model = _model()
		email = "ai-gst-no-flow@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": "GST", "send_welcome_email": 0}).insert(
				ignore_permissions=True)  # fmt: skip
		user = frappe.get_doc("User", email)
		user.set("roles", [])
		user.add_roles("Accounts User")
		before = frappe.db.count("Flow Session")
		frappe.set_user(email)
		try:
			with patch.object(DaemonClient, "for_site", return_value=FakeDaemon()), \
				 patch.object(flow_agents, "default_model", return_value=model):  # fmt: skip
				result = flow_agents.open_session("gst")
		finally:
			frappe.set_user("Administrator")
		self.assertFalse(result["ok"])
		self.assertIn("Flow User", result["reason"])
		self.assertEqual(frappe.db.count("Flow Session"), before)

	def test_a_question_asked_from_a_page_is_the_chats_first_message(self):
		model = _model()
		with patch.object(DaemonClient, "for_site", return_value=FakeDaemon()), \
			 patch.object(flow_agents, "default_model", return_value=model):  # fmt: skip
			result = flow_agents.open_session("intercompany", "Open items", question="Why is SI-1 open?")
		self.assertTrue(result["ok"], result)
		self.assertEqual(frappe.db.get_value("Flow Run", {"session": result["session"]}, "input"), "Why is SI-1 open?")

	def test_a_gst_tool_answers_from_the_endpoint_as_the_user(self):
		result = flow_tools.gst_verdict(gstin=COMPANY_GSTIN, ctx=CTX)
		self.assertEqual(set(result), {"in_order", "summary", "lines"})
		in_test, frappe.flags.in_test = frappe.flags.in_test, False  # only_for lets everyone through in tests
		frappe.set_user("Guest")
		try:
			self.assertRaises(frappe.PermissionError, flow_tools.gst_verdict, gstin=COMPANY_GSTIN, ctx=CTX)
		finally:
			frappe.set_user("Administrator")
			frappe.flags.in_test = in_test

	def test_long_lists_are_cut_with_a_note(self):
		data = {"rows": list(range(250)), "nested": {"items": list(range(5))}}
		cut = flow_tools.trimmed(data, most=40)
		self.assertEqual(len(cut["rows"]), 40)
		self.assertIn("40 of 250", cut["rows_note"])
		self.assertEqual(cut["nested"]["items"], [0, 1, 2, 3, 4])
