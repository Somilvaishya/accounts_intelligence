"""Tests for the IMS guards: an IMS action or upload that would leave a claimed bill's supplier document
Rejected, Pending or No Action is refused, and nothing is sent to the portal (IC's upload is mocked)."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import ims_guard, register
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"


class TestIMSGuard(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def claimed(self, classification="B2B"):
		pi = self.make_pi()
		doc = self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="Accepted",
			previous_ims_action="Accepted",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		self.assertEqual(register.claim("Purchase Invoice", [pi.name], this_period())["claimed"], [pi.name])
		if classification != "B2B":
			frappe.db.set_value("GST Inward Supply", doc.name, "classification", classification)
		return pi, doc

	def unclaimed(self):
		pi = self.make_pi()
		doc = self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="No Action",
			previous_ims_action="No Action",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		return pi, doc

	def ims(self, period=None):
		doc = frappe.get_doc("GST Invoice Management System")
		doc.period = period
		return doc

	def action(self, doc):
		return frappe.db.get_value("GST Inward Supply", doc.name, "ims_action")

	def test_override_registered(self):
		self.assertIsInstance(frappe.get_doc("GST Invoice Management System"), ims_guard.GuardedIMS)

	def test_reject_of_claimed_bill_refused(self):
		pi, doc = self.claimed()
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {pi.name} first"):
			self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Accepted")
		self.assertEqual(frappe.get_last_doc("Accounts Intelligence GST Log").action, "Blocked")

	def test_pending_and_no_action_of_claimed_bill_refused(self):
		_, doc = self.claimed()
		for action in ("Pending", "No Action"):
			with self.assertRaises(frappe.ValidationError):
				self.ims().update_action([doc.name], action)
		self.assertEqual(self.action(doc), "Accepted")

	def test_accept_allowed(self):
		_, doc = self.claimed()
		self.ims().update_action([doc.name], "Accepted")
		self.assertEqual(self.action(doc), "Accepted")

	def test_reject_of_unclaimed_bill_allowed_and_ic_runs(self):
		_, doc = self.unclaimed()
		self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Rejected")

	def test_amendment_row_not_blocked(self):
		_, doc = self.claimed(classification="B2BA")
		self.ims().update_action([doc.name], "Pending")
		self.assertEqual(self.action(doc), "Pending")

	def test_credit_note_row_blocked(self):
		_, doc = self.claimed(classification="CDNR")
		with self.assertRaises(frappe.ValidationError):
			self.ims().update_action([doc.name], "Rejected")

	def test_filed_ims_period_refused(self):
		_, doc = self.unclaimed()
		frappe.get_doc(
			{
				"doctype": "GST Return Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR3B",
				"return_period": "032026",
				"filing_status": "Filed",
			}
		).insert(ignore_permissions=True)
		with self.assertRaisesRegex(frappe.ValidationError, "032026"):
			self.ims(period="032026").update_action([doc.name], "Accepted")

	def test_a_month_of_a_filed_quarter_is_refused(self):
		"""Round 2 review, item 5: India Compliance's IMS period is a month; a quarterly filer's month is filed once its
		quarter's GSTR-3B is."""
		_, doc = self.unclaimed()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "122026",
			 "filing_status": "Filed", "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip
		with self.assertRaisesRegex(frappe.ValidationError, "122026"):
			self.ims(period="102026").update_action([doc.name], "Accepted")

	def test_guards_off_when_disabled(self):
		_, doc = self.claimed()
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.ims().update_action([doc.name], "Rejected")
		self.assertEqual(self.action(doc), "Rejected")

	def test_upload_refused_lists_rows(self):
		pi, doc = self.claimed()
		frappe.db.set_value(
			"GST Inward Supply", doc.name, "ims_action", "Rejected"
		)  # changed outside the guard
		with patch(f"{IC_IMS}.save_ims_invoices") as upload:
			with self.assertRaisesRegex(frappe.ValidationError, doc.bill_no):
				ims_guard.save_invoices(COMPANY_GSTIN)
			upload.assert_not_called()

	def test_upload_allowed_calls_ic(self):
		# rows other tests in this class left waiting for upload are not this test's subject
		frappe.db.sql(
			"update `tabGST Inward Supply` set previous_ims_action = ims_action where company_gstin = %s",
			COMPANY_GSTIN,
		)
		_, doc = self.unclaimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "Rejected")
		with patch(f"{IC_IMS}.save_ims_invoices", return_value="ok") as upload:
			self.assertEqual(ims_guard.save_invoices(COMPANY_GSTIN), "ok")
			upload.assert_called_once_with(COMPANY_GSTIN)

	def test_upload_sends_no_remark_with_an_acceptance(self):
		"""Owner 2026-12-19: three documents kept Pending with the remark "NEXT MONTH", then accepted, stayed waiting
		for upload: the portal refused every upload of them (IMSSAV0028 "Remarks can be added for Pending or Rejected
		records only"), and India Compliance sends the remark with any action. The remark of a document sent as
		Accepted is dropped before India Compliance's save; a Rejected or Pending one keeps its remark."""
		frappe.db.sql(
			"update `tabGST Inward Supply` set previous_ims_action = ims_action where company_gstin = %s",
			COMPANY_GSTIN,
		)
		_, accepted = self.unclaimed()
		_, rejected = self.unclaimed()
		frappe.db.set_value("GST Inward Supply", accepted.name, {
			"ims_action": "Accepted", "previous_ims_action": "Pending", "remarks": "NEXT MONTH"})  # fmt: skip
		frappe.db.set_value("GST Inward Supply", rejected.name, {"ims_action": "Rejected", "remarks": "not ours"})
		seen = {}

		def save(gstin):
			seen.update(frappe.get_all("GST Inward Supply", {"name": ["in", [accepted.name, rejected.name]]},
				["name", "remarks"], as_list=True))  # fmt: skip

		with patch(f"{IC_IMS}.save_ims_invoices", side_effect=save):
			ims_guard.save_invoices(COMPANY_GSTIN)
		self.assertEqual(seen, {accepted.name: None, rejected.name: "not ours"})

	def test_reupload_and_reset_guarded(self):
		_, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "No Action")
		with patch(f"{IC_IMS}.reset_ims_invoices") as reset, patch(f"{IC_IMS}.frappe.enqueue") as enqueue:
			with self.assertRaises(frappe.ValidationError):
				ims_guard.reset_invoices(COMPANY_GSTIN)
			with self.assertRaises(frappe.ValidationError):
				ims_guard.sync_with_gstn_and_reupload(COMPANY_GSTIN)
			reset.assert_not_called()
			enqueue.assert_not_called()

	def test_a_request_reaches_ic_with_only_what_ic_takes(self):
		"""Fresh review 2026-12-13: Frappe hands a whitelisted function taking **kwargs the whole form_dict, cmd
		included; India Compliance's save_invoices, reset_invoices and sync_with_gstn_and_reupload take company_gstin
		alone, so every click on its IMS page failed with a TypeError. Called the way a request calls them (frappe.call
		with the form_dict), each reaches India Compliance with company_gstin only."""
		frappe.db.sql(
			"update `tabGST Inward Supply` set previous_ims_action = ims_action where company_gstin = %s", COMPANY_GSTIN
		)

		def as_a_request(method):
			form = frappe._dict(cmd=f"{IC_IMS}.{method}", company_gstin=COMPANY_GSTIN)
			kept, frappe.local.form_dict = frappe.local.form_dict, form
			try:
				return frappe.call(getattr(ims_guard, method), **frappe.form_dict)
			finally:
				frappe.local.form_dict = kept

		for method, inner in (("save_invoices", "save_ims_invoices"), ("reset_invoices", "reset_ims_invoices")):
			with patch(f"{IC_IMS}.{inner}", return_value=None) as sent:
				self.assertIsNone(as_a_request(method))
			sent.assert_called_once_with(COMPANY_GSTIN)
		with patch(f"{IC_IMS}.TaxpayerBaseAPI") as api, patch(f"{IC_IMS}.frappe.enqueue") as enqueue:
			as_a_request("sync_with_gstn_and_reupload")
		api.assert_called_once_with(COMPANY_GSTIN)
		self.assertEqual(enqueue.call_args.kwargs["company_gstin"], COMPANY_GSTIN)

	def test_whitelisted_overrides_registered(self):
		overrides = frappe.get_hooks("override_whitelisted_methods")
		for method in ("save_invoices", "reset_invoices", "sync_with_gstn_and_reupload"):
			self.assertEqual(
				overrides[f"{IC_IMS}.{method}"], [f"accounts_intelligence.gst.ims_guard.{method}"]
			)

	def row(self, pi, doc):
		return [
			{
				"inward_supply_name": doc.name,
				"purchase_invoice_name": pi.name,
				"purchase_doctype": "Purchase Invoice",
			}
		]

	def test_unlink_of_claimed_bill_refused(self):
		"""Review #4: unlinking resets the document's IMS action to No Action, which a later upload would send."""
		pi, doc = self.claimed()
		for tool in ("GST Invoice Management System", "Purchase Reconciliation Tool"):
			with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {pi.name} first"):
				frappe.get_doc(tool).unlink_documents(self.row(pi, doc))
		self.assertEqual(
			frappe.db.get_value("GST Inward Supply", doc.name, ["link_name", "ims_action"]),
			(pi.name, "Accepted"),
		)

	def test_unlink_of_unclaimed_bill_allowed(self):
		pi, doc = self.unclaimed()
		frappe.get_doc("Purchase Reconciliation Tool").unlink_documents(self.row(pi, doc))
		self.assertFalse(frappe.db.get_value("GST Inward Supply", doc.name, "link_name"))

	def test_relinking_a_claimed_bills_document_refused(self):
		"""Review #4: linking a claimed bill's document to another bill unlinks it first."""
		pi, doc = self.claimed()
		other = self.make_pi()
		for tool in ("GST Invoice Management System", "Purchase Reconciliation Tool"):
			with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {pi.name} first"):
				frappe.get_doc(tool).link_documents(other.name, doc.name, "Purchase Invoice")
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {pi.name} first"):
			spare = self.make_inward(other, ims_action="No Action", previous_ims_action="No Action")
			frappe.get_doc("Purchase Reconciliation Tool").link_documents(
				pi.name, spare.name, "Purchase Invoice"
			)
		self.assertEqual(frappe.db.get_value("GST Inward Supply", doc.name, "link_name"), pi.name)

	def as_a_button(self, doctype, method, **args):
		"""Call a tool's method the way its button does: a POST to run_doc_method with the arguments as JSON."""
		import frappe.handler

		kept = getattr(frappe.local, "request", None)
		frappe.local.request = frappe._dict(method="POST")
		try:
			return frappe.handler.run_doc_method(method, dt=doctype, args=frappe.as_json(args))
		finally:
			frappe.local.request = kept

	def test_the_buttons_reach_the_guards(self):
		"""2026-12-19, from production: every IMS action button failed with "update_action() missing 1 required
		positional argument: 'action'". run_doc_method passes the arguments as one positional dict when the method has
		a parameter named `args`, and the guards took *args. Called as the buttons call them, each guard gets its
		arguments: it refuses a claimed bill and lets India Compliance act on any other."""
		ims, prt = "GST Invoice Management System", "Purchase Reconciliation Tool"
		pi, doc = self.unclaimed()
		self.as_a_button(ims, "update_action", invoice_names=[doc.name], action="Pending")
		self.assertEqual(self.action(doc), "Pending")
		self.as_a_button(prt, "unlink_documents", data=self.row(pi, doc))
		self.assertFalse(frappe.db.get_value("GST Inward Supply", doc.name, "link_name"))
		self.as_a_button(ims, "link_documents", purchase_invoice_name=pi.name, inward_supply_name=doc.name,
			link_doctype="Purchase Invoice")  # fmt: skip
		self.assertEqual(frappe.db.get_value("GST Inward Supply", doc.name, "link_name"), pi.name)

		claimed_pi, claimed = self.claimed()
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {claimed_pi.name} first"):
			self.as_a_button(ims, "update_action", invoice_names=[claimed.name], action="Rejected")
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {claimed_pi.name} first"):
			self.as_a_button(prt, "unlink_documents", data=self.row(claimed_pi, claimed))

	def test_no_guard_takes_a_parameter_named_args(self):
		"""The same bug for any whitelisted method this app defines on the two tools, present or future."""
		from inspect import signature

		for cls in (ims_guard.LinkGuard, ims_guard.GuardedIMS, ims_guard.GuardedPRT):
			for name, fn in vars(cls).items():
				if callable(fn) and fn in frappe.whitelisted:
					params = signature(fn).parameters
					self.assertNotIn("args", params, f"{cls.__name__}.{name}")
					self.assertFalse(
						any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in params.values()),
						f"{cls.__name__}.{name} takes *args or **kwargs",
					)

	def test_prt_override_registered(self):
		self.assertIsInstance(frappe.get_doc("Purchase Reconciliation Tool"), ims_guard.GuardedPRT)

	def test_blocked_log_survives_the_request_rollback(self):
		"""Review #5: a refusal rolls the request back; its GST Log row must still be kept."""
		_, doc = self.claimed()
		with patch(
			"frappe.db.commit"
		):  # keep the test database clean: the row is checked before class rollback
			with self.assertRaises(frappe.ValidationError):
				self.ims().update_action([doc.name], "Rejected")
			frappe.db.rollback()
			self.assertTrue(
				frappe.db.exists(
					"Accounts Intelligence GST Log", {"action": "Blocked", "message": ["like", "%Rejected%"]}
				)
			)

	def test_upload_guard_checks_permission_first(self):
		"""Review #10: a user without IMS rights learns nothing about claimed bills from the refusal."""
		_, doc = self.claimed()
		frappe.db.set_value("GST Inward Supply", doc.name, "ims_action", "Rejected")
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				ims_guard.save_invoices(COMPANY_GSTIN)
		finally:
			frappe.set_user("Administrator")
