"""Tests for the claim flow: one GSTIN and GSTR-3B period on one screen, every supply (a bill, its supplier document,
or both) at exactly one stage of match, decide, upload, GSTR-2B, claim, GSTR-3B; and for the IMS list read for a
period range (a year or a quarter picked at the top), each document under one month."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, claim_flow, ims, periods, register, tieout
from accounts_intelligence.tests.gst_helpers import (
	COMPANY_GSTIN,
	SUPPLIER_GSTIN,
	GSTTestCase,
	this_period,
)

INWARD = "GST Inward Supply"
STAGES = ["match", "decide", "upload", "gstr2b", "claim", "gstr3b"]
OCTOBER = {"posting_date": "2026-10-15", "set_posting_time": 1}


class FlowTestCase(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		super().tearDown()

	def doc(self, bill=None, linked=True, ims_action="No Action", previous="No Action", **kw):
		"""A supplier document downloaded from IMS, linked to the bill unless told otherwise."""
		bill = bill or self.make_pi()
		values = {
			"ims_action": ims_action, "previous_ims_action": previous, "is_downloaded_from_ims": 1,
			"is_pending_action_allowed": 1, "sup_return_period": this_period(), **kw,
		}  # fmt: skip
		if not linked:
			values.update(link_doctype=None, link_name=None)
		return self.make_inward(bill, **values)

	def in_2b(self, bill, period, **kw):
		"""The bill's document accepted here and on the portal, in the downloaded GSTR-2B of period."""
		return self.doc(
			bill, ims_action="Accepted", previous="Accepted", return_period_2b=period, is_downloaded_from_2b=1,
			sup_return_period=period, **kw,
		)  # fmt: skip

	def file(self, period):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA" + period}
		).insert(ignore_permissions=True)  # fmt: skip

	def downloaded(self, *months):
		for month in months:
			frappe.get_doc(
				{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": month}
			).insert(ignore_permissions=True)  # fmt: skip


def of_bill(result, bill):
	"""The flow's item of the bill, or None."""
	return next((i for i in result["items"] if i["bill"] and i["bill"]["name"] == bill.name), None)


def of_doc(result, doc):
	"""The flow's item of the supplier document, or None."""
	return next((i for i in result["items"] if i["doc"] and i["doc"]["name"] == doc.name), None)


class TestClaimFlow(FlowTestCase):
	def test_every_supply_sits_at_one_stage(self):
		period = this_period()
		alone = self.make_pi()  # no supplier document
		undecided = self.make_pi()
		self.doc(undecided)  # No Action here
		accepted = self.make_pi()
		self.doc(accepted, ims_action="Accepted")  # the portal still has No Action
		uploaded = self.make_pi()
		self.doc(uploaded, ims_action="Accepted", previous="Accepted")  # in no GSTR-2B yet
		ready = self.make_pi()
		self.in_2b(ready, period)
		claimed = self.make_pi()
		self.in_2b(claimed, period)
		self.assertEqual(register.claim("Purchase Invoice", [claimed.name], period)["claimed"], [claimed.name])
		orphan = self.doc(linked=False)  # a supplier document with no bill

		result = claim_flow.flow(COMPANY_GSTIN, period)

		self.assertEqual(result["period"], period)
		self.assertEqual([s["key"] for s in result["stages"]], STAGES)
		stage = {
			name: of_bill(result, bill)["stage"]
			for name, bill in (("alone", alone), ("undecided", undecided), ("accepted", accepted),
							   ("uploaded", uploaded), ("ready", ready), ("claimed", claimed))
		}  # fmt: skip
		self.assertEqual(
			stage,
			{"alone": "match", "undecided": "decide", "accepted": "upload", "uploaded": "gstr2b", "ready": "claim",
			 "claimed": "gstr3b"},
		)  # fmt: skip
		self.assertEqual(of_doc(result, orphan)["stage"], "match")
		self.assertIsNone(of_doc(result, orphan)["bill"])
		# one item per supply: a bill and its document are one item, never two
		keys = [i["key"] for i in result["items"]]
		self.assertEqual(len(keys), len(set(keys)))
		# a stage's count and amount are its items'
		for s in result["stages"]:
			own = [i for i in result["items"] if i["stage"] == s["key"]]
			self.assertEqual((s["count"], s["tax"]), (len(own), frappe.utils.flt(sum(i["tax"] for i in own), 2)))
		# the bill's ITC (9 + 9), and what is left to do in words
		item = of_bill(result, undecided)
		self.assertEqual(item["tax"], 18)
		self.assertIn("Accept", item["why"])
		self.assertEqual(item["doc"]["ims_action"], "No Action")
		self.assertIn(period, of_bill(result, ready)["why"])

	def test_the_period_is_the_first_return_not_filed(self):
		self.file("042026")
		self.file("052026")
		result = claim_flow.flow(COMPANY_GSTIN)
		self.assertEqual(result["period"], "062026")
		self.assertIsNone(result["asked"])
		self.assertEqual(result["periods"][-1], "042026")
		self.assertEqual(result["periods"][0], this_period())

	def test_a_period_outside_the_returns_is_answered_for_the_nearest_and_says_so(self):
		before = claim_flow.flow(COMPANY_GSTIN, "032026")  # before the start period
		self.assertEqual((before["period"], before["asked"]), ("042026", "032026"))
		future = periods.shift(this_period(), 3)
		after = claim_flow.flow(COMPANY_GSTIN, future)
		self.assertEqual((after["period"], after["asked"]), (this_period(), future))

	def test_work_left_from_an_earlier_month_stays_in_the_flow(self):
		bill = self.make_pi(**OCTOBER)
		self.doc(bill, sup_return_period="102026")
		self.assertEqual(of_bill(claim_flow.flow(COMPANY_GSTIN, "112026"), bill)["stage"], "decide")
		self.assertEqual(of_bill(claim_flow.flow(COMPANY_GSTIN, "102026"), bill)["stage"], "decide")
		# a bill is no work of a return before the month it is posted in
		self.assertIsNone(of_bill(claim_flow.flow(COMPANY_GSTIN, "092026"), bill))

	def test_a_bill_accepted_here_but_pending_on_the_portal_waits_for_the_upload_not_a_decision(self):
		"""Owner 2026-12-19 ("claim flow doesn't actually work"): documents kept Pending on the portal and then accepted
		here stayed under Decide, asking to accept what was accepted. What is left is the upload."""
		for previous in ("Pending", "Rejected"):
			bill = self.make_pi()
			self.doc(bill, ims_action="Accepted", previous=previous)
			item = of_bill(claim_flow.flow(COMPANY_GSTIN, this_period()), bill)
			self.assertEqual(item["stage"], "upload", previous)
			self.assertIn("upload", item["why"].lower())
			self.assertIn(f"{previous} on the portal", item["why"])
		# the portal's error of the last upload that refused it says why it still waits
		request = frappe._dict(request_id="R-1", request_type="save", creation_time=frappe.utils.now_datetime())
		doc = frappe.get_all(INWARD, {"link_name": bill.name}, ["supplier_gstin", "bill_no"])[0]
		report = {"b2b": [{"error_cd": "IMSSAV0028", "error_msg": "Error! Remarks can be added for Pending or Rejected "
						   "records only.", "stin": doc.supplier_gstin, "inv": [{"inum": doc.bill_no}]}]}  # fmt: skip
		ims._log_check(COMPANY_GSTIN, request, "PE", report, {"PE": "Processed with Errors"})
		item = of_bill(claim_flow.flow(COMPANY_GSTIN, this_period()), bill)
		self.assertIn("The portal refused the last upload of it: IMSSAV0028", item["why"])

	def test_a_document_whose_bill_is_claimed_in_another_return_is_no_work(self):
		"""Owner 2026-12-19: a document left No Action whose bill a filed return already claimed (the portal took it as
		accepted when GSTR-2B was generated) filled Decide with work no claim depends on."""
		earlier = periods.shift(this_period(), -1)
		bill = self.make_pi(posting_date=frappe.utils.add_months(frappe.utils.getdate(), -1), set_posting_time=1)
		self.in_2b(bill, earlier)
		self.assertEqual(register.claim("Purchase Invoice", [bill.name], earlier)["claimed"], [bill.name])
		doc = frappe.get_all(INWARD, {"link_name": bill.name}, pluck="name")[0]
		frappe.db.set_value(INWARD, doc, {"ims_action": "No Action", "previous_ims_action": "No Action"})
		result = claim_flow.flow(COMPANY_GSTIN, this_period())
		self.assertIsNone(next((i for i in result["items"] if i["doc"] and i["doc"]["name"] == doc), None))

	def test_a_document_to_decide_whose_bill_is_outside_the_register_is_listed_by_itself(self):
		before_start = self.make_pi(posting_date="2026-03-15", set_posting_time=1)
		doc = self.doc(before_start)
		result = claim_flow.flow(COMPANY_GSTIN, this_period())
		self.assertIsNone(of_bill(result, before_start))
		item = of_doc(result, doc)
		self.assertEqual((item["stage"], item["bill"]), ("decide", None))
		self.assertEqual(item["doc"]["link_name"], before_start.name)

	def test_a_bill_ready_for_another_return_is_named_there_not_counted_here(self):
		bill = self.make_pi(**OCTOBER)
		self.in_2b(bill, "102026")
		here = claim_flow.flow(COMPANY_GSTIN, "102026")
		self.assertEqual(of_bill(here, bill)["stage"], "claim")
		later = claim_flow.flow(COMPANY_GSTIN, "112026")
		self.assertEqual(of_bill(later, bill)["stage"], "elsewhere")
		self.assertIn({"period": "102026", "kind": "ready", "count": 1}, later["elsewhere"])
		self.assertNotIn(bill.name, [i["bill"]["name"] for i in later["items"] if i["stage"] == "claim"])

	def test_a_bill_missed_in_a_filed_return_is_claimed_late_in_the_first_open_one(self):
		bill = self.make_pi(**OCTOBER)
		self.in_2b(bill, "102026")
		for period in ("042026", "052026", "062026", "072026", "082026", "092026", "102026"):
			self.file(period)
		result = claim_flow.flow(COMPANY_GSTIN, "112026")
		item = of_bill(result, bill)
		self.assertEqual((item["stage"], item["late"]), ("claim", True))
		self.assertIn("102026", item["why"])
		filed = claim_flow.flow(COMPANY_GSTIN, "102026")
		self.assertTrue(filed["gstr3b"]["filed"])
		self.assertEqual(of_bill(filed, bill)["stage"], "elsewhere")
		self.assertIn({"period": "112026", "kind": "late", "count": 1}, filed["elsewhere"])

	def test_gstr2b_of_the_month_is_downloaded_missing_or_not_out_yet(self):
		month = lambda period: claim_flow.flow(COMPANY_GSTIN, period)["gstr2b"][0]  # noqa: E731
		self.assertEqual(month("102026")["state"], "missing")  # out since 14 Nov 2026, not downloaded
		self.downloaded("102026")
		self.assertEqual((month("102026")["state"], month("102026")["month"]), ("downloaded", "102026"))
		open_month = month(this_period())
		self.assertEqual(open_month["state"], "not due")  # comes on the 14th of next month
		self.assertEqual(open_month["comes"][8:], "14")

	def test_a_document_only_in_gstr2b_with_no_bill_is_to_match(self):
		doc = self.make_inward(
			self.make_pi(), link_doctype=None, link_name=None, is_downloaded_from_2b=1, return_period_2b="102026",
			sup_return_period="102026", classification="IMPG",
		)  # fmt: skip
		item = of_doc(claim_flow.flow(COMPANY_GSTIN, "112026"), doc)
		self.assertEqual((item["stage"], item["doc"]["in_ims"]), ("match", False))
		# a document of a later month is no work of this return
		self.assertIsNone(of_doc(claim_flow.flow(COMPANY_GSTIN, "092026"), doc))

	def test_api_answers_for_an_own_gstin_only(self):
		result = api.claim_flow(COMPANY_GSTIN, this_period())
		self.assertEqual((result["gstin"], result["period"]), (COMPANY_GSTIN, this_period()))
		self.assertIs(result["session_valid"], False)
		self.assertRaises(frappe.ValidationError, lambda: api.claim_flow(SUPPLIER_GSTIN, this_period()))


class TestPendingPastAFiledReturn(FlowTestCase):
	"""Owner 2026-12-19 (bug report): a document left Pending in IMS past its GSTR-2B month's filed GSTR-3B could never be
	accepted ("GSTR-3B … is already filed …; choose an open IMS period"), so its bill sat at Decide for good. The portal
	keeps a Pending record in IMS after the return is filed; accepted later, it comes in the next GSTR-2B (once it is
	computed again), claimable until the section 16(4) limit. Accepted, Rejected and No Action records of that GSTR-2B
	left IMS with the return: an action on them stays refused."""

	def pending(self, return_period_2b, previous="Pending"):
		bill = self.make_pi()
		doc = self.doc(bill, ims_action="Pending", previous=previous, return_period_2b=return_period_2b,
					   sup_return_period=return_period_2b)  # fmt: skip
		return bill, doc

	def quarterly(self):
		for period in ("042026", "072026", "102026"):
			frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
							"return_period": period, "filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip

	def test_a_pending_document_of_a_filed_return_is_accepted_into_the_next_open_one(self):
		self.file("102026")
		bill, doc = self.pending("102026")
		self.assertEqual(ims.ims_period(COMPANY_GSTIN, frappe.get_doc(INWARD, doc.name)), "112026")
		row = next(r for r in ims.rows(COMPANY_GSTIN, "all")["rows"] if r["name"] == doc.name)
		self.assertTrue(row["accept_ok"], row["why"])
		self.assertEqual(row["ims_period"], "112026")
		item = of_bill(claim_flow.flow(COMPANY_GSTIN, this_period()), bill)
		self.assertIn("GSTR-2B of 112026", item["why"])
		result = ims.act(COMPANY_GSTIN, [doc.name], "Accepted")
		self.assertEqual((result["done"], result["refused"]), ([doc.name], {}))

	def test_the_next_open_return_skips_filed_ones(self):
		self.file("102026")
		self.file("112026")
		_, doc = self.pending("102026")
		self.assertEqual(ims.ims_period(COMPANY_GSTIN, frappe.get_doc(INWARD, doc.name)), this_period())

	def test_a_pending_document_of_an_open_return_counts_there(self):
		_, doc = self.pending("112026")
		self.assertEqual(ims.ims_period(COMPANY_GSTIN, frappe.get_doc(INWARD, doc.name)), "112026")

	def test_a_document_that_left_ims_with_the_filed_return_stays_refused(self):
		self.file("102026")
		_, doc = self.pending("102026", previous="Accepted")
		self.assertEqual(ims.ims_period(COMPANY_GSTIN, frappe.get_doc(INWARD, doc.name)), "102026")
		self.assertIn("already filed", ims.act(COMPANY_GSTIN, [doc.name], "Rejected")["refused"][doc.name])

	def test_a_quarterly_filer_goes_into_the_next_open_quarter(self):
		self.quarterly()
		self.file("092026")
		_, doc = self.pending("092026")
		self.assertEqual(ims.ims_period(COMPANY_GSTIN, frappe.get_doc(INWARD, doc.name)), "122026")

	def test_the_guard_still_refuses_an_explicit_filed_period(self):
		from accounts_intelligence.gst import ims_guard

		self.file("102026")
		_, doc = self.pending("102026", previous="Accepted")
		self.assertIn("already filed", ims_guard.ims_refusals([doc.name], "Accepted", "102026")[doc.name])

	def test_india_compliances_page_lets_a_pending_one_through_into_the_open_return(self):
		self.file("102026")
		_, pending = self.pending("102026")
		_, left = self.pending("102026", previous="No Action")
		page = frappe.get_doc("GST Invoice Management System")
		page.period = "102026"
		with self.assertRaisesRegex(frappe.ValidationError, "already filed"):
			page.update_action([left.name], "Accepted")
		page.update_action([pending.name], "Accepted")
		self.assertEqual(frappe.db.get_value(INWARD, pending.name, "ims_action"), "Accepted")


class TestImsRange(FlowTestCase):
	def listed(self, **kw):
		return {r["name"] for r in ims.rows(COMPANY_GSTIN, "all", **kw)["rows"]}

	def test_a_period_range_lists_each_document_under_its_one_month(self):
		"""A year or a quarter picked at the top: the documents of its months, each of one month (its GSTR-2B period
		once in a GSTR-2B, else its supplier's return period), as the one-month list reads it."""
		may = self.doc(sup_return_period="052026")
		october = self.doc(return_period_2b="102026", is_downloaded_from_2b=1, sup_return_period="052026")
		december = self.doc(sup_return_period="122026")
		self.assertEqual(self.listed(from_period="042026", to_period="062026"), {may.name})
		self.assertEqual(self.listed(from_period="042026", to_period="102026"), {may.name, october.name})
		self.assertEqual(self.listed(from_period="112026"), {december.name})
		self.assertEqual(self.listed(to_period="092026"), {may.name})
		self.assertEqual(self.listed(), {may.name, october.name, december.name})
		# a single period still wins over the range (a link that names one month)
		self.assertEqual(self.listed(period="102026", from_period="042026", to_period="062026"), {october.name})
		row = next(r for r in ims.rows(COMPANY_GSTIN)["rows"] if r["name"] == october.name)
		self.assertEqual((row["month"], row["in_ims"]), ("102026", True))

	def test_what_the_period_hides_is_counted(self):
		"""A document to decide outside the period chosen is said, never just missing from the list."""
		self.doc(sup_return_period="052026")
		self.doc(sup_return_period="102026")
		result = ims.rows(COMPANY_GSTIN, "decide", from_period="102026", to_period="102026")
		self.assertEqual((result["counts"]["decide"], result["outside"]["decide"]), (1, 1))
		self.assertEqual(ims.rows(COMPANY_GSTIN, "decide")["outside"]["decide"], 0)

	def test_api_takes_the_range(self):
		doc = self.doc(sup_return_period="052026")
		rows = api.ims_rows(COMPANY_GSTIN, "all", None, "042026", "062026")["rows"]
		self.assertEqual([r["name"] for r in rows], [doc.name])
