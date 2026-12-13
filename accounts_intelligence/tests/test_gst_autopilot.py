"""Tests for the autopilot (round 5): the routine GST work the system does itself, per GSTIN, each step in its own
savepoint — link a supplier document to its only exact bill, accept exact matches in IMS and upload them (with a
portal session only), claim every bill ready for an open return through the register, draft Rule 37 and Rules 42 / 43
reversals (never submitted) — every item in the GST Log (source Autopilot) and undoable; a second run with nothing new
does nothing and logs nothing; the setting off does nothing; no session, no portal call (India Compliance mocked: no
GSTN call is ever made)."""

import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_to_date, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, autopilot, ims, pull, register, stamps
from accounts_intelligence.gst.reversal import DOCTYPE as REVERSAL
from accounts_intelligence.tests.gst_helpers import (
	COMPANY,
	COMPANY_GSTIN,
	GSTTestCase,
	this_period,
)
from accounts_intelligence.tests.test_gst_rule37 import INVOICE, Rule37Case
from accounts_intelligence.tests.test_gst_rule42 import Rule42Case

INWARD = "GST Inward Supply"
LOG = "Accounts Intelligence GST Log"
STATUS = "Accounts Intelligence GSTIN Status"
IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"
OTHER_SUPPLIER_GSTIN = "24AAACT2727Q1ZW"


def reset():
	frappe.db.set_single_value(
		gst.SETTINGS,
		{"gst_enabled": 1, "gst_start_period": "042026", "gst_pull_enabled": 1, "gst_autopilot": 1},
	)
	frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
	frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
	frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
	frappe.db.delete("GSTR Action", {"parenttype": "GST Return Log", "parent": f"IMS-ALL-{COMPANY_GSTIN}"})
	frappe.db.delete(REVERSAL)
	frappe.db.delete(LOG, {"source": autopilot.AUTOPILOT})
	frappe.db.delete(STATUS)
	frappe.db.sql(
		"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
		itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
	)
	stamps.reset_request_cache()
	frappe.flags.ai_gst_autopilot_portal_in_test = None


def session():
	frappe.get_doc(
		{
			"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			"parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
			"username": "test", "auth_token": "token", "session_expiry": add_to_date(now_datetime(), hours=3),
		}
	).db_insert()  # fmt: skip


def rows(kind=None) -> list:
	found = frappe.get_all(
		LOG,
		filters={"source": autopilot.AUTOPILOT},
		fields=["name", "action", "result", "reference_doctype", "documents", "period", "user", "message", "details",
				"undone", "creation"],
		order_by="creation asc",
	)  # fmt: skip
	for row in found:
		row.details = json.loads(row.details or "{}")
		row.documents = json.loads(row.documents or "[]")
	return [r for r in found if not kind or r.details.get("kind") == kind]


class AutopilotCase(GSTTestCase):
	def setUp(self):
		reset()

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		frappe.flags.ai_gst_autopilot_portal_in_test = None
		super().tearDown()

	def run_it(self, **kwargs) -> dict:
		return autopilot.run(COMPANY_GSTIN, **kwargs)["gstins"][COMPANY_GSTIN]

	def doc(self, bill=None, linked=True, ims_action="No Action", previous="No Action", **kw):
		"""An IMS document for the bill (same number, date, taxable 100, CGST 9 + SGST 9)."""
		bill = bill or self.make_pi()
		values = {
			"ims_action": ims_action, "previous_ims_action": previous, "is_downloaded_from_ims": 1,
			"is_pending_action_allowed": 1, "sup_return_period": this_period(),
			"match_status": "" if not linked else "Exact Match", **kw,
		}  # fmt: skip
		if not linked:
			values.update(link_doctype=None, link_name=None)
		return self.make_inward(bill, **values)

	def ready_doc(self, bill, previous="Accepted", **kw):
		"""A document that completes the bill's chain: accepted here and on the portal, in this period's GSTR-2B."""
		return self.doc(
			bill, ims_action="Accepted", previous=previous, return_period_2b=this_period(),
			is_downloaded_from_2b=1, **kw,
		)  # fmt: skip

	def action(self, doc):
		return frappe.db.get_value(INWARD, doc.name, "ims_action")

	def link(self, doc):
		return frappe.db.get_value(INWARD, doc.name, "link_name") or None

	def status_of(self, bill):
		return frappe.db.get_value(bill.doctype, bill.name, ["ai_itc_status", "ai_itc_claimed_in"])


class TestSetting(AutopilotCase):
	def test_setting_is_a_check_on_by_default_next_to_the_pull_settings(self):
		meta = frappe.get_meta(gst.SETTINGS)
		field = meta.get_field("gst_autopilot")
		self.assertEqual((field.fieldtype, str(field.default)), ("Check", "1"))
		order = [f.fieldname for f in meta.fields]
		self.assertEqual(order.index("gst_autopilot"), order.index("gst_pull_enabled") + 1)
		frappe.db.sql("delete from `tabSingles` where doctype=%s and field='gst_autopilot'", gst.SETTINGS)
		frappe.db.value_cache.pop(gst.SETTINGS, None)
		self.assertTrue(autopilot.enabled())  # never set: on
		frappe.db.set_single_value(gst.SETTINGS, "gst_autopilot", 0)
		self.assertFalse(autopilot.enabled())
		frappe.db.set_single_value(gst.SETTINGS, {"gst_autopilot": 1, "gst_enabled": 0})
		self.assertFalse(autopilot.enabled())  # GST control off: off

	def test_off_does_nothing_and_logs_nothing(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_autopilot", 0)
		bill = self.make_pi()
		doc = self.doc(bill, linked=False)
		linked = self.doc(ims_action="No Action")
		result = autopilot.run(COMPANY_GSTIN)
		self.assertIn("off", result["skipped"])
		self.assertEqual((self.link(doc), self.action(linked)), (None, "No Action"))
		self.assertEqual(rows(), [])
		with patch("frappe.db.commit"):
			autopilot.scheduled_run()
		self.assertEqual(rows(), [])

	def test_hourly_after_the_pull(self):
		jobs = frappe.get_hooks("scheduler_events")["hourly_long"]
		self.assertIn("accounts_intelligence.gst.autopilot.scheduled_run", jobs)
		self.assertGreater(
			jobs.index("accounts_intelligence.gst.autopilot.scheduled_run"),
			jobs.index("accounts_intelligence.gst.pull.scheduled_pull"),
		)


class TestLink(AutopilotCase):
	def test_links_a_document_to_its_only_exact_bill(self):
		bill = self.make_pi()
		self.make_pi()  # another bill of the supplier: not exact
		doc = self.doc(bill, linked=False)
		self.assertEqual(self.run_it()["linked"], 1)
		self.assertEqual(self.link(doc), bill.name)
		row = rows("link")[0]
		self.assertEqual(
			(row.action, row.reference_doctype, row.documents, row.user, row.result),
			("IMS", "Purchase Invoice", [bill.name], "Administrator", "Done"),
		)
		self.assertTrue(row.message.startswith(f"{COMPANY_GSTIN}: "))
		self.assertEqual(
			(row.details["inward"], row.details["bill"], row.details["gstin"]), (doc.name, bill.name, COMPANY_GSTIN)
		)

	def test_two_exact_bills_or_two_documents_for_one_bill_are_left_to_a_person(self):
		series = frappe.generate_hash(length=6).upper()
		twin_a = self.make_pi(bill_no=f"{series}-1")
		self.make_pi(bill_no=f"{series}-1")
		doc_a = self.doc(twin_a, linked=False)
		single = self.make_pi()
		doc_b = self.doc(single, linked=False)
		doc_c = self.doc(single, linked=False)
		self.assertEqual(self.run_it()["linked"], 0)
		self.assertEqual([self.link(d) for d in (doc_a, doc_b, doc_c)], [None, None, None])
		self.assertEqual(rows(), [])

	def test_a_near_miss_is_not_linked(self):
		taxed = self.make_pi()
		late = self.make_pi()
		numbered = self.make_pi()
		docs = [
			self.doc(taxed, linked=False, items=[{"taxable_value": 100, "rate": 18, "cgst": 12, "sgst": 12}]),
			self.doc(late, linked=False, bill_date=add_days(getdate(), -10)),
			self.doc(numbered, linked=False, bill_no=f"{numbered.bill_no}X"),
		]
		self.run_it()
		self.assertEqual([self.link(d) for d in docs], [None, None, None])

	def test_a_document_unlinked_by_hand_or_rejected_is_not_linked_again(self):
		unlinked = self.make_pi()
		rejected = self.make_pi()
		docs = [
			self.doc(unlinked, linked=False, match_status="Unlinked"),
			self.doc(rejected, linked=False, ims_action="Rejected", previous="Rejected"),
		]
		self.run_it()
		self.assertEqual([self.link(d) for d in docs], [None, None])


class TestAccept(AutopilotCase):
	def test_accepts_an_exact_match(self):
		bill = self.make_pi()
		doc = self.doc(bill)
		result = self.run_it()
		self.assertEqual(result["accepted"], 1)
		self.assertEqual(self.action(doc), "Accepted")
		row = rows("accept")[0]
		self.assertEqual((row.action, row.reference_doctype, row.documents), ("IMS", INWARD, [doc.name]))
		self.assertEqual((row.details["before"], row.details["bill"]), ("No Action", bill.name))
		self.assertTrue(row.message.startswith(f"{COMPANY_GSTIN}: "))

	def test_exact_documents_is_the_accept_rule(self):
		"""The public rule Home reads (what the autopilot accepts on its next run): only the exact document; nothing is
		changed by asking."""
		exact = self.doc(self.make_pi())
		other = self.doc(self.make_pi(), items=[{"taxable_value": 100, "rate": 18, "cgst": 20, "sgst": 20}])
		docs = frappe.get_all(INWARD, filters={"name": ["in", [exact.name, other.name]]}, fields=autopilot.INWARD_FIELDS)
		self.assertEqual([d.name for d in autopilot.exact_documents(COMPANY_GSTIN, docs)], [exact.name])
		self.assertEqual(autopilot.exact_documents(COMPANY_GSTIN, []), [])
		self.assertEqual((self.action(exact), self.action(other)), ("No Action", "No Action"))

	def test_awaiting_portal_is_not_a_reason_to_hold_it(self):
		bill = self.make_pi()
		register.set_defer("Purchase Invoice", bill.name, gst.AWAITING_PORTAL)
		doc = self.doc(bill)
		self.run_it()
		self.assertEqual(self.action(doc), "Accepted")

	def test_anything_short_of_exact_is_left_to_a_person(self):
		filed_bill = self.make_pi()
		cases = {
			"tax differs": lambda b: self.doc(b, items=[{"taxable_value": 100, "rate": 18, "cgst": 20, "sgst": 20}]),
			"taxable differs": lambda b: self.doc(b, items=[{"taxable_value": 300, "rate": 18, "cgst": 9, "sgst": 9}]),
			"bill number differs": lambda b: self.doc(b, bill_no=f"{b.bill_no}-9"),
			"supplier differs": lambda b: self.doc(b, supplier_gstin=OTHER_SUPPLIER_GSTIN),
			"pending here": lambda b: self.doc(b, ims_action="Pending", previous="No Action"),
			"pending on the portal": lambda b: self.doc(b, ims_action="Pending", previous="Pending"),
			"rejected on the portal": lambda b: self.doc(b, ims_action="No Action", previous="Rejected"),
			"credit note": lambda b: self.doc(b, doc_type="Credit Note", classification="CDNR"),
			"amendment": lambda b: self.doc(b, classification="B2BA", is_amended=1),
			"deferred": lambda b: (
				register.set_defer("Purchase Invoice", b.name, "Disputed / supplier to issue CN"), self.doc(b)
			)[1],
			"filed period": lambda b: self.doc(b, return_period_2b="112026", is_downloaded_from_2b=1),
		}
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "112026",
			 "filing_status": "Filed"}
		).insert(ignore_permissions=True)  # fmt: skip
		docs = {why: make(self.make_pi() if why != "filed period" else filed_bill) for why, make in cases.items()}
		before = {why: self.action(d) for why, d in docs.items()}
		self.assertEqual(self.run_it()["accepted"], 0)
		for why, d in docs.items():
			with self.subTest(why):
				self.assertEqual(self.action(d), before[why])
		self.assertEqual(rows("accept"), [])

	def test_never_rejects_or_marks_pending(self):
		actions = []
		real = ims.act

		def spy(gstin, names, action, **kwargs):
			actions.append(action)
			return real(gstin, names, action, **kwargs)

		self.doc(self.make_pi())
		self.doc(self.make_pi(), items=[{"taxable_value": 100, "rate": 18, "cgst": 20, "sgst": 20}])
		self.doc(self.make_pi(), ims_action="Pending", previous="No Action")
		with patch.object(ims, "act", side_effect=spy):
			self.run_it()
		self.assertEqual(set(actions), {"Accepted"})


class TestUpload(AutopilotCase):
	def portal(self):
		frappe.flags.ai_gst_autopilot_portal_in_test = True
		return (
			patch(f"{IC_IMS}.save_ims_invoices"),
			patch(f"{IC_IMS}.reset_ims_invoices"),
		)

	def test_uploads_its_acceptances_once_with_a_session(self):
		session()
		doc = self.doc(self.make_pi())
		save_patch, reset_patch = self.portal()
		with save_patch as save, reset_patch as reset, patch("frappe.db.commit"):
			result = self.run_it(commit=True)
			self.assertEqual((result["accepted"], result["uploaded"]), (1, 1))
			save.assert_called_once_with(COMPANY_GSTIN)
			reset.assert_not_called()
			again = self.run_it(commit=True)
			self.assertEqual(save.call_count, 1)  # nothing new: no second upload
		self.assertEqual(again["uploaded"], 0)
		row = rows("upload")[0]
		self.assertEqual((row.documents, row.action), ([doc.name], "IMS"))

	def test_no_session_no_portal_call_and_otp_needed(self):
		doc = self.doc(self.make_pi())
		save_patch, reset_patch = self.portal()
		with save_patch as save, reset_patch as reset, patch("frappe.db.commit"):
			result = self.run_it(commit=True)
		save.assert_not_called()
		reset.assert_not_called()
		self.assertEqual((self.action(doc), result["uploaded"], result["session"]), ("Accepted", 0, False))
		self.assertEqual(autopilot.status(COMPANY_GSTIN)["otp_needed"], [COMPANY_GSTIN])
		self.assertEqual(rows("upload"), [])

	def test_no_portal_call_while_pulls_are_off(self):
		session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		self.doc(self.make_pi())
		save_patch, reset_patch = self.portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			self.assertEqual(self.run_it(commit=True)["upload"], "pulls off")
		save.assert_not_called()
		self.assertEqual(autopilot.status(COMPANY_GSTIN)["otp_needed"], [])

	def test_a_persons_waiting_decision_is_not_uploaded_by_the_autopilot(self):
		session()
		self.doc(self.make_pi())
		self.doc(self.make_pi(), ims_action="Rejected", previous="No Action")  # a person's, not uploaded yet
		save_patch, reset_patch = self.portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			result = self.run_it(commit=True)
		save.assert_not_called()
		self.assertEqual((result["accepted"], result["uploaded"]), (1, 0))
		self.assertTrue(any("by hand" in note for note in autopilot.status(COMPANY_GSTIN)["notes"]))


class TestClaim(AutopilotCase):
	def test_claims_every_ready_bill_in_its_open_period(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		result = self.run_it()
		self.assertEqual(result["claimed"], 1)
		self.assertEqual(self.status_of(bill), (gst.STATUS_CLAIMED, this_period()))
		row = rows("claim")[0]
		self.assertEqual(
			(row.action, row.reference_doctype, row.documents, row.period),
			("Claim", "Purchase Invoice", [bill.name], this_period()),
		)
		comment = frappe.get_all(
			"Comment", filters={"reference_name": bill.name, "comment_type": "Info"}, pluck="content"
		)
		self.assertTrue(any("Autopilot" in c for c in comment))

	def test_a_deferred_bill_or_one_the_chain_refuses_is_not_claimed(self):
		deferred = self.make_pi()
		self.ready_doc(deferred)
		register.set_defer("Purchase Invoice", deferred.name, "Goods/services not received - Sec 16(2)(b)")
		blocked = self.make_pi()
		self.ready_doc(blocked, previous="Rejected")  # Rejected on the portal: the chain blocks
		result = self.run_it()
		self.assertEqual(result["claimed"], 0)
		self.assertEqual(self.status_of(deferred)[0], gst.STATUS_UNCLAIMED)
		self.assertEqual(self.status_of(blocked)[0], gst.STATUS_UNCLAIMED)

	def test_claims_only_through_the_register(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		with patch.object(register, "claim", wraps=register.claim) as claim:
			self.run_it()
		claim.assert_called_once_with("Purchase Invoice", [bill.name], this_period())

	def test_a_failing_step_keeps_the_others(self):
		linked_bill = self.make_pi()
		doc = self.doc(linked_bill, linked=False)
		self.ready_doc(self.make_pi())
		with patch.object(autopilot, "_claim", side_effect=frappe.ValidationError("claim broke")):
			result = self.run_it()
			self.run_it()  # the same error again: logged once a day
		self.assertEqual(self.link(doc), linked_bill.name)
		self.assertIn("claim broke", result["errors"]["claim"])
		self.assertEqual(len(rows("error")), 1)
		self.assertTrue(any("claim broke" in e for e in autopilot.status(COMPANY_GSTIN)["errors"]))


class TestUndo(AutopilotCase):
	def test_undo_a_claim_and_it_is_not_claimed_again(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		self.run_it()
		row = rows("claim")[0]
		api.autopilot_undo(row.name)
		self.assertEqual(self.status_of(bill)[0], gst.STATUS_UNCLAIMED)
		self.assertTrue(frappe.db.get_value(LOG, row.name, "undone"))
		with self.assertRaisesRegex(frappe.ValidationError, "already undone"):
			api.autopilot_undo(row.name)
		self.assertEqual(self.run_it()["claimed"], 0)  # a person took it back: theirs now
		self.assertEqual(self.status_of(bill)[0], gst.STATUS_UNCLAIMED)

	def test_undo_a_link_and_it_is_not_linked_again(self):
		bill = self.make_pi()
		doc = self.doc(bill, linked=False)
		self.run_it()
		self.assertEqual(self.action(doc), "Accepted")  # linked, then accepted in the same run
		api.autopilot_undo(rows("link")[0].name)
		self.assertEqual(
			frappe.db.get_value(INWARD, doc.name, ["link_name", "match_status", "ims_action"]),
			("", "Unlinked", "No Action"),
		)
		self.assertTrue(frappe.db.get_value(LOG, rows("accept")[0].name, "undone"))  # its acceptance went with it
		self.run_it()
		self.assertIsNone(self.link(doc))

	def test_undo_an_acceptance_before_upload_and_it_is_not_accepted_again(self):
		doc = self.doc(self.make_pi())
		self.run_it()
		api.autopilot_undo(rows("accept")[0].name)
		self.assertEqual(self.action(doc), "No Action")
		self.run_it()
		self.assertEqual(self.action(doc), "No Action")

	def test_an_acceptance_on_the_portal_cannot_be_undone_here(self):
		session()
		doc = self.doc(self.make_pi())
		frappe.flags.ai_gst_autopilot_portal_in_test = True
		with patch(f"{IC_IMS}.save_ims_invoices"), patch(f"{IC_IMS}.reset_ims_invoices"), patch("frappe.db.commit"):
			self.run_it(commit=True)
		frappe.db.set_value(INWARD, doc.name, "previous_ims_action", "Accepted")  # India Compliance processed it
		for kind in ("accept", "upload"):
			with self.assertRaisesRegex(frappe.ValidationError, "already on the portal: change it in Compare"):
				api.autopilot_undo(rows(kind)[0].name)
		self.assertEqual(self.action(doc), "Accepted")

	def test_undo_of_a_claimed_bills_acceptance_is_refused_by_the_guard(self):
		bill = self.make_pi()
		doc = self.doc(bill, return_period_2b=this_period(), is_downloaded_from_2b=1)
		self.run_it()
		self.assertEqual(self.status_of(bill)[0], gst.STATUS_CLAIMED)  # in GSTR-2B: confirmed without upload
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {bill.name} first"):
			api.autopilot_undo(rows("accept")[0].name)
		self.assertEqual(self.action(doc), "Accepted")

	def test_undo_needs_an_autopilot_row_and_the_claim_roles(self):
		register.log("Claim", "Purchase Invoice", [], message="by hand")
		mine = frappe.get_last_doc(LOG)
		with self.assertRaisesRegex(frappe.ValidationError, "not an autopilot action"):
			api.autopilot_undo(mine.name)
		user = "ap-viewer@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "AP", "send_welcome_email": 0,
							"roles": [{"role": "Accounts User"}]}).insert(ignore_permissions=True)  # fmt: skip
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError):
				api.autopilot_undo(mine.name)
			with self.assertRaises(frappe.PermissionError):
				api.autopilot_run(COMPANY_GSTIN)
			self.assertIn("did", api.autopilot_status())
		finally:
			frappe.set_user("Administrator")


class TestStatusAndIdempotence(AutopilotCase):
	def test_a_second_run_with_nothing_new_does_nothing_and_logs_nothing(self):
		session()
		frappe.flags.ai_gst_autopilot_portal_in_test = True
		bill = self.make_pi()
		self.doc(bill, linked=False, return_period_2b=this_period(), is_downloaded_from_2b=1)
		self.ready_doc(self.make_pi())
		with (
			patch(f"{IC_IMS}.save_ims_invoices") as save,
			patch(f"{IC_IMS}.reset_ims_invoices"),
			patch("frappe.db.commit"),
		):
			first = self.run_it(commit=True)
			count = frappe.db.count(LOG)
			second = self.run_it(commit=True)
		self.assertEqual(
			{k: first[k] for k in autopilot.DID.values()},
			{"linked": 1, "accepted": 1, "uploaded": 1, "claimed": 2, "drafts": 0, "regenerated": 0},
		)
		self.assertEqual({k: second[k] for k in autopilot.DID.values()}, dict.fromkeys(autopilot.DID.values(), 0))
		self.assertEqual(frappe.db.count(LOG), count)
		self.assertEqual(save.call_count, 1)

	def test_status_shape_and_counts_of_today(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		self.assertEqual(
			autopilot.status(COMPANY_GSTIN),
			{"on": True, "last_run": None, "did": dict.fromkeys(autopilot.DID.values(), 0), "otp_needed": [COMPANY_GSTIN],
			 "errors": [], "notes": [], "pulls_on": True},
		)  # fmt: skip
		self.run_it()
		result = api.autopilot_status(COMPANY_GSTIN)
		self.assertEqual(result["did"]["claimed"], 1)
		self.assertTrue(result["last_run"])
		api.autopilot_undo(rows("claim")[0].name)
		self.assertEqual(autopilot.status(COMPANY_GSTIN)["did"]["claimed"], 0)  # what stands

	def test_activity_lists_its_rows_with_undo(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		self.run_it()
		found = api.autopilot_activity(COMPANY_GSTIN)
		self.assertEqual(len(found), 1)
		row = found[0]
		self.assertEqual(
			(row["kind"], row["actor"], row["run_by"], row["gstin"], row["documents"], row["undo_ok"], row["undone"]),
			("claim", "Autopilot", "Administrator", COMPANY_GSTIN, [bill.name], True, False),
		)

	def test_a_gstin_being_worked_on_is_left_to_that_run(self):
		"""The pull's run and the hourly one never work on one GSTIN at once (a named lock, another connection's here)."""
		from frappe.database import get_db

		db = frappe.db
		other = get_db(socket=db.socket, host=db.host, user=db.user, password=db.password, port=db.port,
					   cur_db_name=db.cur_db_name)  # fmt: skip
		other.connect()
		lock = autopilot._lock_name(COMPANY_GSTIN)
		try:
			self.assertEqual(other.sql("select get_lock(%s, 0)", lock)[0][0], 1)
			bill = self.make_pi()
			self.ready_doc(bill)
			result = self.run_it()
			self.assertEqual((result.get("busy"), result["claimed"]), (True, 0))
			self.assertEqual(self.status_of(bill)[0], gst.STATUS_UNCLAIMED)
		finally:
			other.sql("select release_lock(%s)", lock)
			other.close()
		self.assertEqual(self.run_it()["claimed"], 1)

	def test_scheduled_run_commits_each_gstin_as_administrator(self):
		self.ready_doc(self.make_pi())
		with patch("frappe.db.commit") as commit:
			autopilot.scheduled_run()
		self.assertTrue(commit.called)
		self.assertEqual(rows("claim")[0].user, "Administrator")

	def test_run_now_needs_the_claim_roles_and_an_own_gstin(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
			api.autopilot_run(OTHER_SUPPLIER_GSTIN)
		self.ready_doc(self.make_pi())
		with patch("frappe.db.commit") as commit:
			self.assertEqual(api.autopilot_run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["claimed"], 1)
		self.assertTrue(commit.called)

	def test_dry_run_reports_and_keeps_nothing(self):
		bill = self.make_pi()
		doc = self.doc(bill, linked=False, return_period_2b=this_period(), is_downloaded_from_2b=1)
		count = frappe.db.count(LOG)
		result = self.run_it(dry_run=True)
		self.assertEqual(
			{k: result[k] for k in ("linked", "accepted", "claimed")}, {"linked": 1, "accepted": 1, "claimed": 1}
		)
		self.assertEqual(result["upload"], "no session")
		self.assertEqual((self.link(doc), self.action(doc), self.status_of(bill)[0]),
						 (None, "No Action", gst.STATUS_UNCLAIMED))  # fmt: skip
		self.assertEqual(frappe.db.count(LOG), count)
		self.assertIsNone(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_autopilot"))


class TestDownloadPaths(AutopilotCase):
	def test_an_ims_download_runs_the_autopilot(self):
		session()
		with (
			patch.object(pull, "_download_ims"),
			patch.object(pull, "_reconcile_ims"),
			patch.object(autopilot, "after_download") as after,
		):
			ims.download(COMPANY_GSTIN)
		after.assert_called_once_with(COMPANY_GSTIN)

	def test_a_pull_that_downloaded_runs_the_autopilot(self):
		session()
		with (
			patch("india_compliance.gst_india.utils.gstr_2.download_ims_invoices"),
			patch("india_compliance.gst_india.utils.gstr_2.download_gstr_2b"),
			patch.object(pull, "_reconcile_ims"),
			patch.object(pull, "_reconcile_2b"),
			patch.object(pull, "_returns_status"),
			patch.object(pull, "_filed_to_fetch", return_value=[]),
			patch.object(autopilot, "after_download") as after,
		):
			pull.pull(COMPANY_GSTIN, force=True)
		after.assert_called_once_with(COMPANY_GSTIN)

	def test_a_pull_without_a_session_does_not(self):
		with patch.object(pull, "_returns_status"), patch.object(autopilot, "after_download") as after:
			pull.pull(COMPANY_GSTIN)
		after.assert_not_called()


class TestRule37Drafts(Rule37Case):
	def setUp(self):
		super().setUp()
		reset()
		frappe.db.set_single_value(gst.SETTINGS, "gst_reversal_account", None)

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		super().tearDown()

	def test_drafts_a_rule_37_reversal_never_submitted_once(self):
		bill = self.bill()
		result = autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]
		self.assertEqual(result["drafts"], 1)
		row = frappe.get_all(REVERSAL, filters={"reference_name": bill.name}, fields=["status", "journal_entry", "rule"])
		self.assertEqual([(r.status, r.rule) for r in row], [("Draft", "Rule 37")])
		self.assertEqual(frappe.db.get_value("Journal Entry", row[0].journal_entry, "docstatus"), 0)
		log = rows("draft")[0]
		self.assertEqual((log.action, log.reference_doctype, log.documents), ("Reversal", "Journal Entry",
																			   [row[0].journal_entry]))  # fmt: skip
		count = frappe.db.count(LOG)
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)  # a standing row
		self.assertEqual(frappe.db.count(LOG), count)

	def test_undo_deletes_the_draft_and_it_is_not_drafted_again(self):
		bill = self.bill()
		autopilot.run(COMPANY_GSTIN)
		log = rows("draft")[0]
		entry = log.documents[0]
		api.autopilot_undo(log.name)
		self.assertFalse(frappe.db.exists("Journal Entry", entry))
		self.assertFalse(frappe.db.exists(REVERSAL, {"reference_name": bill.name}))
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)

	def test_a_submitted_draft_cannot_be_undone(self):
		self.bill()
		autopilot.run(COMPANY_GSTIN)
		log = rows("draft")[0]
		frappe.get_doc("Journal Entry", log.documents[0]).submit()
		with self.assertRaisesRegex(frappe.ValidationError, "submitted"):
			api.autopilot_undo(log.name)

	def test_a_bill_with_a_standing_row_is_skipped(self):
		bill = self.bill(invoice_date=INVOICE)
		self.booked(bill)
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)


class TestRule42Drafts(Rule42Case):
	"""Rules 42 / 43 drafts only on common credit a person marked (setting "Marked bills only"): never on the "Non-stock
	items" default's estimate, never on a figure whose classification is to be checked (E ÷ F = 1), never a Rule 42(2)
	true-up (booked by hand)."""

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, {"gst_autopilot": 1, "gst_reversal_account": None,
												  "gst_common_credit_basis": "Marked bills only"})  # fmt: skip
		frappe.db.delete(LOG, {"source": autopilot.AUTOPILOT})

	def test_drafts_the_rules_42_43_difference(self):
		self.sales()
		self.common()
		result = autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]
		self.assertEqual(result["drafts"], 1)
		row = frappe.get_all(REVERSAL, filters={"rule": "Rule 42"}, fields=["status", "due_period", "cgst"])
		self.assertEqual([(r.status, r.due_period, r.cgst) for r in row], [("Draft", "112026", 4.5)])
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)

	def test_never_drafts_on_the_non_stock_default(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_common_credit_basis", "Non-stock items")
		self.sales()
		self.common()  # marked, but the basis is the default: the autopilot books nothing on it
		self.claimed()
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)
		self.assertEqual(frappe.get_all(REVERSAL, filters={"rule": "Rule 42"}), [])

	def test_never_drafts_when_every_sale_is_exempt(self):
		self.sales(taxable=0)  # E ÷ F = 1: check the classification first
		self.common()
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)
		self.assertEqual(frappe.get_all(REVERSAL, filters={"rule": "Rule 42"}), [])
