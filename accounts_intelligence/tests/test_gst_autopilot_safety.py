"""Tests for the autopilot's safety fixes (round 5 review): it uploads only its own acceptances; it never overwrites a
decision made while it works; each GSTIN is its own transaction, committed inside its lock, the upload last and
committed at once; what a person removed is not done again; "on the portal" is India Compliance's answer, not a time;
its exactness is ₹1 whatever the tolerance; its reads of the GST Log are bounded. India Compliance is mocked: no GSTN
call is ever made; no test commits (commit and rollback are mocked where the code under test commits)."""

import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, autopilot, ims, register
from accounts_intelligence.gst.reversal import DOCTYPE as REVERSAL
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_autopilot import (
	IC_IMS,
	INWARD,
	LOG,
	STATUS,
	AutopilotCase,
	reset,
	rows,
	session,
)
from accounts_intelligence.tests.test_gst_rule37 import Rule37Case
from accounts_intelligence.tests.test_gst_rule42 import Rule42Case

OTHER_GSTIN = "24AAQCA8719H2ZB"  # a second GSTIN of the company, for the per-GSTIN transaction


def portal(save=None):
	"""India Compliance's upload mocked (save, reset): nothing reaches the GST portal."""
	frappe.flags.ai_gst_autopilot_portal_in_test = True
	return patch(f"{IC_IMS}.save_ims_invoices", side_effect=save), patch(f"{IC_IMS}.reset_ims_invoices")


def upload_stamped_later():
	"""The GSTIN's last IMS upload stamped after everything the test did (a time alone proves nothing)."""
	at = add_to_date(now_datetime(), minutes=5)
	if frappe.db.exists(STATUS, COMPANY_GSTIN):
		frappe.db.set_value(STATUS, COMPANY_GSTIN, "last_ims_upload", at)
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_upload": at}).insert(ignore_permissions=True)


def held_locks() -> list[str]:
	"""The GSTINs whose autopilot lock this connection holds now."""
	return [
		g
		for g in dict.fromkeys([*autopilot._gstins(), COMPANY_GSTIN, OTHER_GSTIN])
		if frappe.db.sql("select is_used_lock(%s) = connection_id()", autopilot._lock_name(g))[0][0]
	]


class TestUploadsOnlyItsOwn(AutopilotCase):
	"""Review 1: a row is the autopilot's to upload only while it is still Accepted and no person has named it since."""

	def upload_run(self):
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch as reset_, patch("frappe.db.commit"):
			result = self.run_it(commit=True)
		return result, save, reset_

	def test_a_persons_rejection_of_its_acceptance_is_not_uploaded(self):
		session()
		doc = self.doc(self.make_pi())
		self.run_it()  # accepted; a run that does not commit sends nothing
		self.assertEqual(self.action(doc), "Accepted")
		ims.act(COMPANY_GSTIN, [doc.name], "Rejected")  # a person's decision, waiting to be uploaded
		result, save, reset_ = self.upload_run()
		save.assert_not_called()
		reset_.assert_not_called()
		self.assertEqual(result["uploaded"], 0)
		self.assertEqual(rows("upload"), [])
		self.assertEqual(self.action(doc), "Rejected")
		notes = autopilot.status(COMPANY_GSTIN)["notes"]
		self.assertTrue(any("1 IMS decision(s) made by hand" in note for note in notes), notes)

	def test_an_acceptance_a_person_changed_and_set_back_is_theirs(self):
		session()
		doc = self.doc(self.make_pi())
		self.run_it()
		ims.act(COMPANY_GSTIN, [doc.name], "Pending")
		ims.act(COMPANY_GSTIN, [doc.name], "Accepted")  # Accepted again, but by a person now
		result, save, _reset = self.upload_run()
		save.assert_not_called()
		self.assertEqual(result["uploaded"], 0)
		self.assertTrue(any("made by hand" in note for note in autopilot.status(COMPANY_GSTIN)["notes"]))

	def test_a_change_on_india_compliances_ims_page_counts_as_a_persons(self):
		session()
		doc = self.doc(self.make_pi())
		self.run_it()
		tool = frappe.get_doc("GST Invoice Management System")
		tool.company_gstin = COMPANY_GSTIN
		tool.update_action([doc.name], "Pending")
		tool.update_action([doc.name], "Accepted")
		_result, save, _reset = self.upload_run()
		save.assert_not_called()

	def test_an_acceptance_a_person_uploaded_is_not_sent_again(self):
		session()
		doc = self.doc(self.make_pi())
		self.run_it()
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			ims.upload(COMPANY_GSTIN)  # a person's upload (India Compliance's save) names it
			self.run_it(commit=True)
		self.assertEqual(save.call_count, 1)
		person = frappe.get_all(LOG, filters={"source": ["is", "not set"], "action": "IMS"}, pluck="documents")
		self.assertTrue(any(doc.name in json.loads(d or "[]") for d in person))

	def test_its_own_acceptance_is_still_uploaded(self):
		session()
		doc = self.doc(self.make_pi())
		result, save, _reset = self.upload_run()
		save.assert_called_once_with(COMPANY_GSTIN)
		self.assertEqual((result["uploaded"], result["upload"]), (1, "done"))
		self.assertEqual(rows("upload")[0].documents, [doc.name])


class TestAcceptIsConditional(AutopilotCase):
	"""Review 2: the acceptance is written only where the document is still No Action here and on the portal."""

	def meanwhile(self, doc, **values):
		real = autopilot.exact_documents

		def exact(gstin, docs):
			found = real(gstin, docs)
			frappe.db.set_value(INWARD, doc.name, values)  # a person or a download, between the read and the write
			return found

		return patch.object(autopilot, "exact_documents", side_effect=exact)

	def test_a_decision_made_while_it_works_is_not_overwritten(self):
		doc = self.doc(self.make_pi())
		with self.meanwhile(doc, ims_action="Rejected"):
			result = self.run_it()
		self.assertEqual((self.action(doc), result["accepted"]), ("Rejected", 0))
		self.assertEqual(rows("accept"), [])

	def test_a_portal_action_arriving_meanwhile_is_not_overwritten(self):
		doc = self.doc(self.make_pi())
		with self.meanwhile(doc, previous_ims_action="Pending"):
			result = self.run_it()
		self.assertEqual((self.action(doc), result["accepted"]), ("No Action", 0))

	def test_ims_act_with_expect_changes_and_counts_only_what_still_matches(self):
		still = self.doc(self.make_pi())
		changed = self.doc(self.make_pi(), ims_action="Rejected")
		done = ims.act(
			COMPANY_GSTIN, [still.name, changed.name], "Accepted",
			expect={"ims_action": "No Action", "previous_ims_action": "No Action"},
		)  # fmt: skip
		self.assertEqual(done["done"], [still.name])
		self.assertIn(changed.name, done["refused"])
		self.assertEqual((self.action(still), self.action(changed)), ("Accepted", "Rejected"))


class TestEachGstinItsOwnTransaction(AutopilotCase):
	"""Review 3 and 6: each GSTIN commits (or rolls back) inside its own lock; the upload is the last step and is
	committed the moment the portal takes it."""

	def test_commits_inside_the_lock_and_a_failure_rolls_back_only_its_gstin(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		events = []
		real_steps, real_rollback = autopilot._steps, frappe.db.rollback

		def steps(gstin, *args, **kwargs):
			if gstin == OTHER_GSTIN:
				raise frappe.ValidationError("broke")
			return real_steps(gstin, *args, **kwargs)

		def rollback(*args, **kwargs):
			if kwargs.get("save_point"):
				return real_rollback(*args, **kwargs)
			events.append(("rollback", held_locks()))

		with (
			patch.object(autopilot, "_gstins", return_value=[COMPANY_GSTIN, OTHER_GSTIN]),
			patch.object(autopilot, "_steps", side_effect=steps),
			patch("frappe.db.commit", side_effect=lambda *a, **k: events.append(("commit", held_locks()))),
			patch("frappe.db.rollback", side_effect=rollback),
		):
			result = autopilot.run(commit=True)["gstins"]
		self.assertEqual(result[COMPANY_GSTIN]["claimed"], 1)
		self.assertIn("broke", result[OTHER_GSTIN]["errors"]["run"])
		self.assertIn(("commit", [COMPANY_GSTIN]), events)
		self.assertEqual([e for e in events if e[0] == "rollback"], [("rollback", [OTHER_GSTIN])])
		self.assertTrue(all(len(locks) == 1 for _kind, locks in events), events)  # never outside its lock
		self.assertEqual(held_locks(), [])

	def test_run_now_and_the_hourly_job_commit_each_gstin_inside_its_lock(self):
		for call in (lambda: api.autopilot_run(COMPANY_GSTIN), autopilot.scheduled_run):
			with self.subTest(call):
				reset()
				self.ready_doc(self.make_pi())
				events = []
				with patch("frappe.db.commit", side_effect=lambda *a, **k: events.append(held_locks())):
					call()
				self.assertTrue(events)
				self.assertTrue(all(len(locks) == 1 for locks in events), events)
				self.assertIn([COMPANY_GSTIN], events)
				self.assertEqual(held_locks(), [])

	def test_upload_is_the_last_step_and_is_committed_at_once(self):
		session()
		self.ready_doc(self.make_pi())  # to claim
		self.doc(self.make_pi())  # to accept and upload
		events = []
		real_claim = register.claim

		def claim(*args, **kwargs):
			events.append("claim")
			return real_claim(*args, **kwargs)

		save_patch, reset_patch = portal(save=lambda gstin: events.append("upload"))
		with (
			save_patch,
			reset_patch,
			patch.object(register, "claim", side_effect=claim),
			patch("frappe.db.commit", side_effect=lambda *a, **k: events.append("commit")),
		):
			result = self.run_it(commit=True)
		self.assertEqual(result["uploaded"], 1)
		# nothing between the portal's answer and a commit (the upload commits what the portal took, then the run its record)
		self.assertEqual(events[events.index("upload") + 1], "commit")
		self.assertEqual(events[-1], "commit")
		self.assertLess(events.index("claim"), events.index("upload"))
		self.assertIn("commit", events[events.index("claim") : events.index("upload")])  # local work kept first

	def test_a_run_that_does_not_commit_sends_nothing(self):
		session()
		doc = self.doc(self.make_pi())
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch:
			result = self.run_it()
		save.assert_not_called()
		self.assertEqual((self.action(doc), result["upload"], result["uploaded"]), ("Accepted", "next run", 0))

	def test_a_download_queues_a_run_of_its_own_after_the_download_commits(self):
		with patch("frappe.enqueue") as enqueue:
			autopilot.after_download(COMPANY_GSTIN)
		enqueue.assert_called_once()
		args, kwargs = enqueue.call_args
		self.assertEqual(args[0], "accounts_intelligence.gst.autopilot.queued_run")
		self.assertEqual(kwargs["gstin"], COMPANY_GSTIN)
		self.assertTrue(kwargs["enqueue_after_commit"])
		self.assertTrue(kwargs["deduplicate"])

	def test_the_queued_run_commits(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		with patch("frappe.db.commit") as commit:
			autopilot.queued_run(COMPANY_GSTIN)
		self.assertTrue(commit.called)
		self.assertEqual(self.status_of(bill)[0], gst.STATUS_CLAIMED)


class TestOnThePortal(AutopilotCase):
	"""Review 5: "sent" and "on the portal" come from India Compliance's answer, never from a time."""

	def test_a_refused_upload_does_not_stamp_or_count_as_sent(self):
		session()
		self.doc(self.make_pi())
		frappe.flags.ai_gst_autopilot_portal_in_test = True
		with (
			patch(f"{IC_IMS}.save_invoices", return_value={"error_type": "otp_requested"}),
			patch("frappe.db.commit"),
		):
			result = self.run_it(commit=True)
		self.assertIn("upload", result["errors"])
		self.assertFalse(frappe.db.get_value(STATUS, COMPANY_GSTIN, "last_ims_upload"))
		self.assertEqual(rows("upload"), [])
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			self.assertEqual(self.run_it(commit=True)["uploaded"], 1)  # still its own and not sent: sent now
		save.assert_called_once_with(COMPANY_GSTIN)

	def test_an_upload_stamp_after_it_does_not_make_it_sent(self):
		session()
		self.doc(self.make_pi())
		self.run_it()
		upload_stamped_later()
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			self.assertEqual(self.run_it(commit=True)["uploaded"], 1)
		save.assert_called_once_with(COMPANY_GSTIN)

	def test_undo_reads_the_portal_from_india_compliance(self):
		session()
		doc = self.doc(self.make_pi())
		save_patch, reset_patch = portal()
		with save_patch, reset_patch, patch("frappe.db.commit"):
			self.run_it(commit=True)
		accept = rows("accept")[0]
		with self.assertRaisesRegex(frappe.ValidationError, "sent to the portal"):
			api.autopilot_undo(accept.name)
		frappe.db.set_value(INWARD, doc.name, "previous_ims_action", "Accepted")  # India Compliance processed it
		with self.assertRaisesRegex(frappe.ValidationError, "already on the portal: change it in Compare"):
			api.autopilot_undo(accept.name)
		self.assertEqual(self.action(doc), "Accepted")

	def test_an_upload_stamp_alone_does_not_refuse_undo(self):
		doc = self.doc(self.make_pi())
		self.run_it()
		upload_stamped_later()
		api.autopilot_undo(rows("accept")[0].name)
		self.assertEqual(self.action(doc), "No Action")


class TestWhatAPersonTookBack(AutopilotCase):
	"""What a person took back outside Undo is theirs too: the autopilot does not do it again."""

	def test_a_claim_unclaimed_by_hand_is_not_claimed_again(self):
		bill = self.make_pi()
		self.ready_doc(bill)
		self.run_it()
		register.unclaim("Purchase Invoice", [bill.name])
		self.assertEqual(self.run_it()["claimed"], 0)
		self.assertEqual(self.status_of(bill)[0], gst.STATUS_UNCLAIMED)

	def test_an_acceptance_reset_by_hand_is_not_accepted_again(self):
		doc = self.doc(self.make_pi())
		self.run_it()
		ims.act(COMPANY_GSTIN, [doc.name], "No Action")
		self.assertEqual(self.run_it()["accepted"], 0)
		self.assertEqual(self.action(doc), "No Action")


class TestDraftsAPersonRemoved(Rule37Case):
	"""Review 4: a Rule 37 draft a person deleted or cancelled outside Undo is not drafted again."""

	def setUp(self):
		super().setUp()
		reset()
		frappe.db.set_single_value(gst.SETTINGS, "gst_reversal_account", None)

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		super().tearDown()

	def drafted(self, bill) -> str:
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 1)
		return rows("draft")[0].documents[0]

	def again(self, bill):
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)
		live = frappe.get_all(
			REVERSAL, filters={"reference_name": bill.name, "status": ["!=", "Cancelled"]}, pluck="name"
		)
		self.assertEqual(live, [])
		self.assertEqual(len(rows("draft")), 1)

	def test_a_draft_deleted_by_hand_is_not_drafted_again(self):
		bill = self.bill()
		frappe.delete_doc("Journal Entry", self.drafted(bill))
		self.again(bill)

	def test_a_draft_submitted_then_cancelled_is_not_drafted_again(self):
		bill = self.bill()
		entry = frappe.get_doc("Journal Entry", self.drafted(bill))
		entry.submit()
		entry.cancel()
		self.again(bill)


class TestRule42DraftsAPersonRemoved(Rule42Case):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, {"gst_autopilot": 1, "gst_reversal_account": None,
												  "gst_common_credit_basis": "Marked bills only"})  # fmt: skip
		frappe.db.delete(LOG, {"source": autopilot.AUTOPILOT})

	def test_a_rules_42_43_draft_deleted_by_hand_is_not_drafted_again(self):
		self.sales()
		self.common()
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 1)
		frappe.delete_doc("Journal Entry", rows("draft")[0].documents[0])
		self.assertEqual(autopilot.run(COMPANY_GSTIN)["gstins"][COMPANY_GSTIN]["drafts"], 0)
		self.assertEqual(frappe.get_all(REVERSAL, filters={"rule": "Rule 42", "status": ["!=", "Cancelled"]}), [])


class TestStrictLimit(AutopilotCase):
	"""Review 7: the autopilot's exact is every head, the total tax and the taxable value within ₹1, whatever the
	tolerance setting (never looser than the setting either)."""

	def off_by(self, bill, linked=True, **item):
		return self.doc(bill, linked=linked, items=[{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9, **item}])

	def test_accept_is_within_one_rupee_whatever_the_tolerance(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_tolerance", 5)
		exact = self.off_by(self.make_pi(), cgst=9.4, sgst=9.4)  # 0.4 a head, 0.8 in all
		docs = {
			"a head": self.off_by(self.make_pi(), cgst=11),
			"the total": self.off_by(self.make_pi(), cgst=9.6, sgst=9.6),
			"taxable": self.off_by(self.make_pi(), taxable_value=103),
		}
		self.assertEqual(self.run_it()["accepted"], 1)
		self.assertEqual(self.action(exact), "Accepted")
		for why, doc in docs.items():
			with self.subTest(why):
				self.assertEqual(self.action(doc), "No Action")

	def test_link_is_within_one_rupee_whatever_the_tolerance(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_tolerance", 5)
		exact_bill, near_bill = self.make_pi(), self.make_pi()
		exact = self.off_by(exact_bill, linked=False)
		near = self.off_by(near_bill, linked=False, cgst=11)
		self.run_it()
		self.assertEqual((self.link(exact), self.link(near)), (exact_bill.name, None))

	def test_a_stricter_tolerance_still_rules(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_tolerance", 0)  # exact to the paisa
		doc = self.off_by(self.make_pi(), cgst=9.5)
		self.run_it()
		self.assertEqual(self.action(doc), "No Action")


class TestBoundedReads(AutopilotCase):
	"""Review 8: status, the upload and activity read a bounded number of GST Log rows, however many there are."""

	def many(self, count=3000, doc=None):
		old = add_days(now_datetime(), -40)
		fields = ["name", "creation", "modified", "owner", "modified_by", "docstatus", "action", "result",
				  "reference_doctype", "user", "documents", "document_count", "message", "source", "undone", "details",
				  "document"]  # fmt: skip
		values = []
		for i in range(count):
			name = f"OLD-{i}"
			kind = "upload" if i % 10 == 0 else "accept"
			documents = [doc] if kind == "upload" and doc else [name]  # an old upload naming today's document too
			values.append(
				(f"ai-gst-log-old-{i}", old, old, "Administrator", "Administrator", 0, "IMS", "Done", INWARD,
				 "Administrator", json.dumps(documents), len(documents), f"{COMPANY_GSTIN}: old", autopilot.AUTOPILOT, 0,
				 json.dumps({"kind": kind, "gstin": COMPANY_GSTIN, "inward": name}), None if kind == "upload" else name)
			)  # fmt: skip
		frappe.db.bulk_insert(LOG, fields, values)

	def test_reads_are_bounded_with_many_rows(self):
		session()
		doc = self.doc(self.make_pi())
		self.many(doc=doc.name)
		self.run_it()  # today's acceptance, waiting (not uploaded: the old upload came before it)
		read = []
		real = frappe.get_all

		def spy(doctype, *args, **kwargs):
			found = real(doctype, *args, **kwargs)
			if doctype == LOG:
				read.append(len(found))
			return found

		with patch("frappe.get_all", side_effect=spy):
			status = autopilot.status(COMPANY_GSTIN)
			activity = autopilot.activity(COMPANY_GSTIN, limit=20)
			todo = autopilot._to_upload(COMPANY_GSTIN)[0]
		self.assertTrue(read)
		self.assertLessEqual(max(read), 20, read)
		self.assertLessEqual(sum(read), 60, read)
		self.assertEqual(todo, [doc.name])
		self.assertEqual(status["did"]["accepted"], 1)
		self.assertEqual(activity[0]["kind"], "accept")
		self.assertTrue(activity[0]["undo_ok"])


IC_API = "india_compliance.gst_india.api_classes.taxpayer_returns.IMSAPI"
UPDATE = f"{IC_IMS}.update_previous_ims_action"
WAITING = "waiting for the portal to process the last upload"


def ims_log(*requests):
	"""India Compliance's IMS log of the GSTIN with upload requests (request_type, token, request_id) not processed
	yet: what its save / reset leaves until someone reads the portal's answer."""
	from india_compliance.gst_india.doctype.gstr_action.gstr_action import set_gstr_actions

	name = f"IMS-ALL-{COMPANY_GSTIN}"
	if not frappe.db.exists("GST Return Log", name):
		frappe.get_doc(
			{"doctype": "GST Return Log", "return_type": "IMS", "return_period": "ALL", "gstin": COMPANY_GSTIN}
		).insert(ignore_permissions=True)
	log = frappe.get_doc("GST Return Log", name)
	for request_type, token, request_id in requests:
		set_gstr_actions(log, request_type, token, request_id)
		integration_request(request_id)
	return log


def integration_request(request_id):
	"""The Integration Request India Compliance's job writes for an upload: what it sent, read back once the portal
	processed it."""
	if request_id and not frappe.db.exists("Integration Request", {"request_id": request_id}):
		frappe.get_doc({"doctype": "Integration Request", "integration_request_service": "India Compliance API",
						"request_id": request_id, "status": "Completed",
						"data": frappe.as_json({"body": {"data": {"invdata": {}}}})}).insert(ignore_permissions=True)  # fmt: skip


def answer(*codes, report=None):
	"""India Compliance's IMS API mocked: get_request_status answers each call with the next status code."""
	api = patch(IC_API)
	mock = api.start()
	mock.return_value.get_request_status.side_effect = [
		frappe._dict(status_cd=code, **({"error_report": report} if report else {})) for code in codes
	]
	return api, mock


def request_status(request_id):
	return frappe.db.get_value("GSTR Action", {"request_id": request_id}, "status")


def check_rows():
	return [r for r in frappe.get_all(LOG, filters={"action": "IMS"}, fields=["message", "result", "details", "source"],
									  order_by="creation asc")
			if json.loads(r.details or "{}").get("kind") == "upload check"]  # fmt: skip


class TestUploadStatus(AutopilotCase):
	"""Coordinator ruling: our pages replace India Compliance's IMS page, so we read the portal's answer to each IMS
	upload ourselves (India Compliance's update_previous_ims_action) — at the start of every autopilot run and on the IMS
	page's download / upload — record it, and send nothing while one is still being processed."""

	def tearDown(self):
		patch.stopall()
		super().tearDown()

	def upload_run(self):
		save_patch, reset_patch = portal()
		with save_patch as save, reset_patch, patch("frappe.db.commit"):
			result = self.run_it(commit=True)
		return result, save

	def test_a_processed_upload_is_read_first_and_brings_the_portals_actions_here(self):
		session()
		ims_log(("save", "T1", "R1"))
		doc = self.doc(self.make_pi())
		events = []
		_api, mock = answer("P")
		mock.return_value.get_request_status.side_effect = lambda token: (
			events.append("check"), frappe._dict(status_cd="P"))[1]  # fmt: skip
		real_link = autopilot._link

		def link(*args):
			events.append("link")
			return real_link(*args)

		with patch(UPDATE) as update, patch.object(autopilot, "_link", side_effect=link):
			result, save = self.upload_run()
		mock.return_value.get_request_status.assert_called_once_with("T1")
		update.assert_called_once_with("R1", {})
		self.assertEqual(events[:2], ["check", "link"])  # before anything else of the run
		self.assertEqual(request_status("R1"), "Processed")
		self.assertEqual((result["uploaded"], self.action(doc)), (1, "Accepted"))  # nothing in progress: sent
		save.assert_called_once()
		rows_ = check_rows()
		self.assertEqual(len(rows_), 1)
		self.assertIn("processed", rows_[0].message)
		self.assertEqual((rows_[0].result, rows_[0].source), ("Done", autopilot.AUTOPILOT))

	def test_still_processing_skips_the_upload_with_a_note(self):
		session()
		ims_log(("save", "T1", "R1"))
		self.doc(self.make_pi())
		answer("IP", "IP")
		with patch(UPDATE) as update:
			result, save = self.upload_run()
			again, _save = self.upload_run()
		save.assert_not_called()
		update.assert_not_called()
		self.assertEqual((result["upload"], result["uploaded"]), (WAITING, 0))
		self.assertEqual(again["upload"], WAITING)
		self.assertIsNone(request_status("R1"))
		self.assertTrue(any(WAITING in note for note in autopilot.status(COMPANY_GSTIN)["notes"]))
		self.assertEqual(len(check_rows()), 1)  # "still processing" once per request
		self.assertIn("still processing", check_rows()[0].message)

	def test_an_error_is_recorded_with_its_report_and_the_request_closed(self):
		session()
		ims_log(("save", "T1", "R1"))
		self.doc(self.make_pi())
		answer("ER", report={"error_cd": "RET191", "message": "bad request"})
		with patch(UPDATE) as update:
			result, save = self.upload_run()
		update.assert_not_called()
		self.assertEqual(request_status("R1"), "Error")
		row = check_rows()[0]
		self.assertEqual(row.result, "Failed")
		self.assertIn("RET191", row.message)
		self.assertEqual(json.loads(row.details)["error_report"]["error_cd"], "RET191")
		save.assert_called_once()  # the request is closed: the next upload may go
		self.assertEqual(result["uploaded"], 1)

	def test_processed_with_errors_hands_the_report_to_india_compliance(self):
		session()
		ims_log(("save", "T1", "R1"))
		report = {"b2b": [{"stin": "24AABCR6898M1ZN", "inv": [{"inum": "X-1"}]}]}
		answer("PE", report=report)
		with patch(UPDATE) as update:
			self.upload_run()
		update.assert_called_once_with("R1", report)
		self.assertEqual(request_status("R1"), "Processed with Errors")
		self.assertEqual(check_rows()[0].result, "Failed")
		self.assertIn("X-1", check_rows()[0].message)

	def test_every_pending_request_is_read_and_none_without_a_session(self):
		ims_log(("save", "T1", "R1"), ("reset", "T2", "R2"))
		_api, mock = answer("P", "P")
		with patch(UPDATE):
			self.upload_run()  # no session: no portal call at all
			mock.return_value.get_request_status.assert_not_called()
			session()
			self.upload_run()
		self.assertEqual(
			[c.args for c in mock.return_value.get_request_status.call_args_list], [("T1",), ("T2",)]
		)
		self.assertEqual((request_status("R1"), request_status("R2")), ("Processed", "Processed"))

	def test_an_upload_the_portal_failed_is_sent_again(self):
		from india_compliance.gst_india.doctype.gstr_action.gstr_action import set_gstr_actions

		session()
		log = ims_log()
		doc = self.doc(self.make_pi())
		sent = iter(["R1", "R2"])

		def save(gstin):
			request = next(sent)
			set_gstr_actions(frappe.get_doc("GST Return Log", log.name), "save", f"T-{request}", request)

		answer("ER")
		save_patch, reset_patch = portal(save=save)
		with save_patch as saved, reset_patch, patch(UPDATE), patch("frappe.db.commit"):
			self.run_it(commit=True)  # sent: request R1
			self.assertEqual(rows("upload")[0].details["requests"], ["R1"])
			self.run_it(commit=True)  # R1 failed on the portal: its acceptance is sent again
		self.assertEqual(saved.call_count, 2)
		self.assertEqual(self.action(doc), "Accepted")

	def test_the_ims_pages_upload_and_download_read_the_answer_first(self):
		session()
		ims_log(("save", "T1", "R1"))
		self.doc(self.make_pi(), ims_action="Rejected")  # a person's decision to send
		answer("IP", "P")
		with (
			patch(UPDATE),
			patch(f"{IC_IMS}.save_ims_invoices") as save,
			patch(f"{IC_IMS}.reset_ims_invoices"),
			patch("frappe.db.commit"),
		):
			self.assertIn("processing the last upload", api.ims_upload(COMPANY_GSTIN)["message"])
			save.assert_not_called()
			with patch.object(ims.pull, "_download_ims") as download, patch.object(ims.pull, "_reconcile_ims"):
				api.ims_download(COMPANY_GSTIN)
			download.assert_called_once()
		self.assertEqual(request_status("R1"), "Processed")
		self.assertFalse(check_rows()[-1].source)  # the page's: a person's row
