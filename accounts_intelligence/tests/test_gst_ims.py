"""Tests for IMS inside Accounts Intelligence: the rows and their views, decisions through the round-1 guards,
upload and download (portal mocked, never called without a session), and matching a supplier document to a
bill (candidates, link, unlink)."""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import api, ims, pull, register
from accounts_intelligence.tests.gst_helpers import (
	COMPANY,
	COMPANY_GSTIN,
	SUPPLIER_GSTIN,
	GSTTestCase,
	this_period,
)

INWARD = "GST Inward Supply"
IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"
ROW_KEYS = {
	"name", "supplier_gstin", "supplier_name", "bill_no", "bill_date", "doc_type", "classification",
	"return_period_2b", "sup_return_period", "month", "in_ims", "igst", "cgst", "sgst", "cess", "taxable_value",
	"document_value", "ims_action", "previous_ims_action", "pending_upload", "portal_error", "ims_period", "carried_over", "is_pending_action_allowed", "link_doctype",
	"link_name", "match_status", "bill_status", "claimed_in", "accept_ok", "why",
}  # fmt: skip


class TestIMS(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(
			gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026", "gst_pull_enabled": 1}
		)
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def tearDown(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		super().tearDown()

	def doc(self, bill=None, linked=True, ims_action="No Action", previous="No Action", **kw):
		bill = bill or self.make_pi()
		values = {
			"ims_action": ims_action, "previous_ims_action": previous, "is_downloaded_from_ims": 1,
			"is_pending_action_allowed": 1, "sup_return_period": this_period(), **kw,
		}  # fmt: skip
		if not linked:
			values.update(link_doctype=None, link_name=None)
		return self.make_inward(bill, **values)

	def session(self):
		frappe.get_doc(
			{
				"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
				"parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
				"username": "test", "auth_token": "token", "session_expiry": add_to_date(now_datetime(), hours=3),
			}
		).db_insert()  # fmt: skip

	# rows --------------------------------------------------------------------------------------------
	def test_rows_views_and_counts(self):
		decide = self.doc()
		upload = self.doc(ims_action="Accepted")
		unmatched = self.doc(linked=False)
		result = ims.rows(COMPANY_GSTIN)
		self.assertEqual(result["counts"], {"all": 3, "decide": 1, "upload": 1, "unmatched": 1})
		self.assertEqual([r["name"] for r in ims.rows(COMPANY_GSTIN, "decide")["rows"]], [decide.name])
		self.assertEqual([r["name"] for r in ims.rows(COMPANY_GSTIN, "upload")["rows"]], [upload.name])
		self.assertEqual([r["name"] for r in ims.rows(COMPANY_GSTIN, "unmatched")["rows"]], [unmatched.name])
		row = next(r for r in result["rows"] if r["name"] == decide.name)
		self.assertEqual(set(row), ROW_KEYS)
		self.assertEqual(
			(row["bill_status"], row["pending_upload"], row["accept_ok"], row["why"], row["cgst"]),
			(gst.STATUS_UNCLAIMED, False, True, None, 9),
		)
		self.assertTrue(next(r for r in result["rows"] if r["name"] == upload.name)["pending_upload"])
		self.assertIs(result["session_valid"], False)
		self.session()
		self.assertIs(ims.rows(COMPANY_GSTIN)["session_valid"], True)
		self.assertEqual(ims.rows(COMPANY_GSTIN, period="012026")["counts"]["all"], 0)
		self.assertEqual(ims.rows(COMPANY_GSTIN, period=this_period())["counts"]["all"], 3)

	def test_a_document_is_listed_in_one_month_only(self):
		"""Its GSTR-2B period once it is in a GSTR-2B, else its supplier's return period (compare.portal_period, as Home
		and Compare): a document in GSTR-2B of Oct that its supplier filed for May is October's, never May's too."""
		in_2b = self.doc(return_period_2b="102026", is_downloaded_from_2b=1, sup_return_period="052026")
		not_yet = self.doc(sup_return_period="052026")  # in no GSTR-2B yet: its supplier's month

		def listed(period):
			return {r["name"] for r in ims.rows(COMPANY_GSTIN, "all", period)["rows"]}

		self.assertEqual(listed("102026"), {in_2b.name})
		self.assertEqual(listed("052026"), {not_yet.name})

	def test_accept_not_ok_for_a_filed_period(self):
		self.doc()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": this_period(), "filing_status": "Filed"}
		).insert(ignore_permissions=True)  # fmt: skip
		row = ims.rows(COMPANY_GSTIN, period=this_period())["rows"][0]
		self.assertFalse(row["accept_ok"])
		self.assertIn("already filed", row["why"])

	# decisions ---------------------------------------------------------------------------------------
	def test_act_refuses_rejecting_a_claimed_bills_document_and_does_the_rest(self):
		bill = self.make_pi()
		claimed = self.doc(
			bill,
			ims_action="Accepted",
			previous="Accepted",
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
		)
		self.assertEqual(
			register.claim("Purchase Invoice", [bill.name], this_period())["claimed"], [bill.name]
		)
		other = self.doc()
		result = api.ims_action(COMPANY_GSTIN, frappe.as_json([claimed.name, other.name]), "Rejected")
		self.assertEqual(result["done"], [other.name])
		self.assertIn(f"Unclaim {bill.name} first", result["refused"][claimed.name])
		self.assertEqual(frappe.db.get_value(INWARD, claimed.name, "ims_action"), "Accepted")
		self.assertEqual(frappe.db.get_value(INWARD, other.name, "ims_action"), "Rejected")

	def test_act_accepts(self):
		doc = self.doc()
		self.assertEqual(ims.act(COMPANY_GSTIN, [doc.name], "Accepted"), {"done": [doc.name], "refused": {}})
		self.assertEqual(frappe.db.get_value(INWARD, doc.name, "ims_action"), "Accepted")

	def test_act_refuses_a_document_of_a_filed_period(self):
		"""Final review 5: each document is checked against its own IMS period: a decision on a document in the
		GSTR-2B of a filed GSTR-3B is refused on this page too, and accept_ok says so before the click. A document
		in no GSTR-2B yet goes into the next one (the open period), whatever its supplier's return period."""
		in_2b = self.doc(return_period_2b="102026", is_downloaded_from_2b=1, sup_return_period="102026")
		by_supplier = self.doc(sup_return_period="102026")
		later_2b = self.doc(sup_return_period="102026", return_period_2b="112026", is_downloaded_from_2b=1)
		open_doc = self.doc()
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": "102026", "filing_status": "Filed"}
		).insert(ignore_permissions=True)  # fmt: skip
		ok = {r["name"]: r["accept_ok"] for r in ims.rows(COMPANY_GSTIN)["rows"]}
		self.assertEqual(
			[ok[d.name] for d in (in_2b, by_supplier, later_2b, open_doc)], [False, True, True, True]
		)
		names = [in_2b.name, by_supplier.name, later_2b.name, open_doc.name]
		result = ims.act(COMPANY_GSTIN, names, "Accepted")
		self.assertEqual(result["done"], [by_supplier.name, later_2b.name, open_doc.name])
		self.assertEqual(list(result["refused"]), [in_2b.name])
		self.assertIn("already filed", result["refused"][in_2b.name])
		self.assertEqual(frappe.db.get_value(INWARD, in_2b.name, "ims_action"), "No Action")

	def test_act_refuses_pending_where_the_portal_does_not_allow_it(self):
		doc = self.doc(is_pending_action_allowed=0)
		result = ims.act(COMPANY_GSTIN, [doc.name], "Pending")
		self.assertEqual(result["done"], [])
		self.assertIn("Pending", result["refused"][doc.name])

	def test_act_refuses_an_unknown_action(self):
		with self.assertRaises(frappe.ValidationError):
			ims.act(COMPANY_GSTIN, [self.doc().name], "Ignore")

	# portal ------------------------------------------------------------------------------------------
	def test_upload_and_download_without_a_session_call_nothing(self):
		self.doc(ims_action="Accepted")
		with (
			patch(f"{IC_IMS}.save_ims_invoices") as save,
			patch(f"{IC_IMS}.reset_ims_invoices") as reset,
			patch("india_compliance.gst_india.utils.gstr_2.download_ims_invoices") as download,
		):
			for call in (lambda: api.ims_upload(COMPANY_GSTIN), lambda: api.ims_download(COMPANY_GSTIN)):
				with self.assertRaisesRegex(frappe.ValidationError, "log in with the OTP"):
					call()
			save.assert_not_called()
			reset.assert_not_called()
			download.assert_not_called()

	def test_upload_sends_actions_and_resets(self):
		self.session()
		self.doc(ims_action="Accepted")
		self.doc(ims_action="No Action", previous="Pending")
		with (
			patch(f"{IC_IMS}.save_ims_invoices") as save,
			patch(f"{IC_IMS}.reset_ims_invoices") as reset,
			patch("frappe.db.commit"),
		):
			message = api.ims_upload(COMPANY_GSTIN)["message"]
		save.assert_called_once_with(COMPANY_GSTIN)
		reset.assert_called_once_with(COMPANY_GSTIN)
		self.assertIn("2 IMS", message)

	def portal(self, *codes):
		"""India Compliance's own save and reset run (its refusal of a request while another is in progress too); only the
		portal is mocked: each upload gets a reference, each status read answers the next code (the last one again)."""
		from unittest.mock import MagicMock

		from accounts_intelligence.tests.test_gst_autopilot_safety import ims_log

		ims_log()
		# the class shares one transaction: an earlier test's request still waiting would hold this upload back
		frappe.db.delete("GSTR Action", {"parenttype": "GST Return Log", "parent": f"IMS-ALL-{COMPANY_GSTIN}"})
		from accounts_intelligence.tests.test_gst_autopilot_safety import integration_request

		api_ = MagicMock()
		api_.return_value.request_id = "R-UPLOAD"
		integration_request("R-UPLOAD")
		api_.return_value.save.return_value = {"reference_id": "T-SAVE"}
		api_.return_value.reset.return_value = {"reference_id": "T-RESET"}
		answers = list(codes)
		api_.return_value.get_request_status.side_effect = lambda token: frappe._dict(
			status_cd=answers.pop(0) if len(answers) > 1 else answers[0])  # fmt: skip
		return api_

	def upload_with(self, api_):
		with (
			patch(f"{IC_IMS}.IMSAPI", api_),
			patch("india_compliance.gst_india.api_classes.taxpayer_returns.IMSAPI", api_),
			patch(f"{IC_IMS}.update_previous_ims_action"),
			patch.object(ims.time, "sleep") as sleep,
			patch("frappe.db.commit"),
		):
			return api.ims_upload(COMPANY_GSTIN), sleep

	def test_upload_sends_the_resets_once_the_portal_has_processed_the_decisions(self):
		"""Owner 2026-12-19 ("There is a save request in progress"): India Compliance refuses a reset while its save
		has no answer from the portal (its own IMS page waits for that answer first). The upload sent both at once, so
		with decisions and resets waiting the reset was refused and the whole upload failed."""
		self.session()
		self.doc(ims_action="Accepted")
		self.doc(ims_action="No Action", previous="Pending")
		portal = self.portal("IP", "P")
		result, sleep = self.upload_with(portal)
		portal.return_value.save.assert_called_once()
		portal.return_value.reset.assert_called_once()
		self.assertEqual(sleep.call_count, 2)  # read again until the portal had processed the save
		self.assertIn("2 IMS", result["message"])
		self.assertEqual((result["processing"], result["left"]), (False, 0))

	def test_upload_leaves_the_resets_for_later_while_the_portal_processes_the_decisions(self):
		self.session()
		self.doc(ims_action="Accepted")
		self.doc(ims_action="No Action", previous="Pending")
		portal = self.portal("IP")
		result, _sleep = self.upload_with(portal)
		portal.return_value.save.assert_called_once()
		portal.return_value.reset.assert_not_called()
		self.assertFalse(result["processing"])  # the decisions went: this is no "nothing sent"
		self.assertEqual(result["left"], 1)
		self.assertIn("Upload again", result["message"])
		# the next upload, once the portal has processed the decisions, sends the reset
		portal.return_value.get_request_status.side_effect = lambda token: frappe._dict(status_cd="P")
		again, _sleep = self.upload_with(portal)
		portal.return_value.reset.assert_called_once()
		self.assertEqual(again["left"], 0)

	def test_an_upload_the_portal_never_answers_stops_blocking_after_a_day(self):
		"""An upload whose answer the portal does not give (no status code) or that is still "in progress" a day later
		held every later upload back for good: India Compliance refuses a request while another has no status. After a
		day it is closed as an error (a download shows what the portal has) and uploads go on."""
		from accounts_intelligence.tests.test_gst_autopilot_safety import ims_log

		self.session()
		portal = self.portal("")
		ims_log(("save", "T-OLD", "R-OLD"), ("save", "T-NEW", "R-NEW"))
		frappe.db.set_value("GSTR Action", {"token": "T-OLD"}, "creation_time", add_to_date(now_datetime(), hours=-25))
		with patch("india_compliance.gst_india.api_classes.taxpayer_returns.IMSAPI", portal):
			result = ims.check_uploads(COMPANY_GSTIN)
		self.assertEqual(frappe.db.get_value("GSTR Action", {"token": "T-OLD"}, "status"), "Error")
		self.assertFalse(frappe.db.get_value("GSTR Action", {"token": "T-NEW"}, "status"))  # an hour is not a day
		self.assertTrue(result["processing"])
		frappe.db.delete("GSTR Action", {"token": "T-NEW"})
		self.assertFalse(ims.upload_processing(COMPANY_GSTIN))

	def test_a_document_the_portal_refused_says_why_it_still_waits(self):
		"""Owner 2026-12-19 ("even after upload shows in pending to upload"): the portal processed the upload with errors
		and the documents in error stayed waiting with no word why. Each says the portal's own error."""
		waiting = self.doc(ims_action="Accepted", previous="Pending")
		other = self.doc(ims_action="Accepted", previous="Pending")
		report = {"b2b": [{"error_cd": "IMSSAV0028", "stin": waiting.supplier_gstin,
						   "error_msg": "Error! Remarks can be added for Pending or Rejected records only.",
						   "inv": [{"inum": waiting.bill_no, "rtnprd": this_period()}]}]}  # fmt: skip
		request = frappe._dict(request_id="R-1", request_type="save", creation_time=now_datetime())
		ims._log_check(COMPANY_GSTIN, request, "PE", report, {"PE": "Processed with Errors"})
		rows = {r["name"]: r for r in ims.rows(COMPANY_GSTIN, "upload")["rows"]}
		self.assertIn("Remarks can be added for Pending or Rejected records only", rows[waiting.name]["portal_error"])
		self.assertIsNone(rows[other.name]["portal_error"])

	def test_an_upload_whose_record_is_not_written_yet_does_not_stop_the_download(self):
		"""Owner 2026-12-19, Download IMS: "Integration Request linked with data upload not found for request id ...".
		India Compliance writes what an upload sent (its Integration Request) in a background job; the portal can answer
		before it is there, and its update_previous_ims_action then throws, so the whole download failed. A download
		closes the request (the download itself brings what the portal took); an upload or the autopilot waits for the
		record, at most IR_WAIT_MINUTES, then closes it too."""
		from accounts_intelligence.tests.test_gst_autopilot_safety import ims_log

		self.session()
		portal = self.portal("P")  # clears the requests earlier tests left
		ims_log(("save", "T-NEW", None))
		frappe.db.set_value("GSTR Action", {"token": "T-NEW"}, "request_id", "R-NO-RECORD")
		with patch("india_compliance.gst_india.api_classes.taxpayer_returns.IMSAPI", portal):
			waiting = ims.check_uploads(COMPANY_GSTIN)
			self.assertTrue(waiting["processing"])  # an upload waits for the record
			self.assertFalse(frappe.db.get_value("GSTR Action", {"token": "T-NEW"}, "status"))
			frappe.db.set_value("GSTR Action", {"token": "T-NEW"}, "creation_time",
								add_to_date(now_datetime(), minutes=-ims.IR_WAIT_MINUTES - 1))  # fmt: skip
			self.assertFalse(ims.check_uploads(COMPANY_GSTIN)["processing"])  # waited long enough: closed
		self.assertEqual(frappe.db.get_value("GSTR Action", {"token": "T-NEW"}, "status"), "Processed")
		frappe.db.set_value("GSTR Action", {"token": "T-NEW"}, {"status": None, "creation_time": now_datetime()})
		with (
			patch("india_compliance.gst_india.api_classes.taxpayer_returns.IMSAPI", portal),
			patch.object(ims.pull, "_download_ims") as download,
			patch.object(ims.pull, "_reconcile_ims"),
		):
			ims.download(COMPANY_GSTIN)  # no error: the download brings the portal's actions itself
		download.assert_called_once()
		self.assertEqual(frappe.db.get_value("GSTR Action", {"token": "T-NEW"}, "status"), "Processed")

	def test_upload_with_nothing_waiting_calls_nothing(self):
		self.session()
		self.doc()
		with patch(f"{IC_IMS}.save_ims_invoices") as save:
			self.assertIn("Nothing", ims.upload(COMPANY_GSTIN)["message"])
		save.assert_not_called()

	def test_download_with_a_session(self):
		self.session()
		with patch.object(pull, "_download_ims") as download, patch.object(pull, "_reconcile_ims") as rec:
			self.assertTrue(api.ims_download(COMPANY_GSTIN)["message"])
		download.assert_called_once_with(COMPANY_GSTIN)
		rec.assert_called_once_with(COMPANY, COMPANY_GSTIN)

	def test_download_takes_the_portals_action_unless_ours_waits_to_be_uploaded(self):
		"""Owner 2026-12-12 ("ims portal accepted still shows not accepted"): India Compliance's download sets only
		previous_ims_action (the portal's) and keeps ims_action when one is set, so a document accepted on the portal
		stayed "No Action" here, read as waiting to be uploaded, and an upload would have reset the portal. After a
		download the portal's action is ours, unless ours was a decision made here and not uploaded yet."""
		from accounts_intelligence.gst import pull

		accepted_there = self.doc(ims_action="No Action", previous="No Action")
		decided_here = self.doc(ims_action="Rejected", previous="No Action")  # waits to be uploaded
		already_wrong = self.doc(ims_action="No Action", previous="Accepted")  # a download before this fix

		def ic_download(gstin):  # what India Compliance does: only the portal's action moves
			for name in (accepted_there.name, decided_here.name):
				frappe.db.set_value(INWARD, name, "previous_ims_action", "Accepted")

		with patch("india_compliance.gst_india.utils.gstr_2.download_ims_invoices", side_effect=ic_download):
			pull._download_ims(COMPANY_GSTIN)
		action = lambda d: frappe.db.get_value(INWARD, d.name, "ims_action")  # noqa: E731
		self.assertEqual(action(accepted_there), "Accepted")
		self.assertEqual(action(already_wrong), "Accepted")
		self.assertEqual(action(decided_here), "Rejected")
		upload = {r["name"] for r in ims.rows(COMPANY_GSTIN, "upload")["rows"]}
		self.assertEqual(upload, {decided_here.name})

	def test_portal_calls_refused_when_pulls_are_off(self):
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		for call in (lambda: api.ims_upload(COMPANY_GSTIN), lambda: api.ims_download(COMPANY_GSTIN)):
			with self.assertRaisesRegex(frappe.ValidationError, "Pull from GST Portal"):
				call()

	# matching ----------------------------------------------------------------------------------------
	def test_candidates_rank_the_exact_bill_first(self):
		# India Compliance's cleaning drops the financial year and separators: "x/0042/2026-27" is "x-0042"
		series = frappe.generate_hash(length=6).upper()
		exact = self.make_pi(bill_no=f"{series}/0042/2026-27", bill_date=getdate())
		self.make_pi(bill_no=f"{series}-OTHER-7", bill_date=getdate())
		doc = self.doc(exact, linked=False, bill_no=f"{series}-0042", bill_date=getdate())
		found = api.match_candidates(doc.name)
		self.assertEqual(found[0]["name"], exact.name)
		self.assertEqual(found[0]["score"], 7)  # bill no 2, four heads 4, date 1
		self.assertEqual(
			set(found[0]),
			{
				"doctype",
				"name",
				"supplier",
				"bill_no",
				"bill_date",
				"igst",
				"cgst",
				"sgst",
				"cess",
				"score",
				"why",
			},
		)
		self.assertLess(found[1]["score"], 7)
		self.assertLessEqual(len(found), 10)
		self.assertNotIn(doc.name, [r["name"] for r in found])

	def test_linked_bills_are_not_candidates(self):
		linked = self.make_pi()
		self.doc(linked)
		spare = self.doc(linked=False)
		self.assertNotIn(linked.name, [r["name"] for r in ims.candidates(spare.name)])

	def test_link_then_unlink(self):
		bill = self.make_pi()
		doc = self.doc(bill, linked=False)
		self.assertIn(bill.name, api.match_link(doc.name, "Purchase Invoice", bill.name)["message"])
		self.assertEqual(
			frappe.db.get_value(INWARD, doc.name, ["link_name", "match_status"]), (bill.name, "Manual Match")
		)
		self.assertTrue(api.match_unlink(doc.name)["message"])
		self.assertEqual(
			frappe.db.get_value(INWARD, doc.name, ["link_name", "match_status"]), ("", "Unlinked")
		)

	def test_unlink_of_a_claimed_bills_document_refused(self):
		bill = self.make_pi()
		doc = self.doc(
			bill,
			ims_action="Accepted",
			previous="Accepted",
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
		)
		register.claim("Purchase Invoice", [bill.name], this_period())
		with self.assertRaisesRegex(frappe.ValidationError, f"Unclaim {bill.name} first"):
			ims.unlink(doc.name)
		self.assertEqual(frappe.db.get_value(INWARD, doc.name, "link_name"), bill.name)

	def test_foreign_gstin_refused(self):
		for call in (
			lambda: api.ims_rows(SUPPLIER_GSTIN),
			lambda: api.ims_action(SUPPLIER_GSTIN, "[]", "Accepted"),
			lambda: api.ims_upload(SUPPLIER_GSTIN),
			lambda: api.ims_download(SUPPLIER_GSTIN),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
				call()
