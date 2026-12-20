"""Tests for the month close: the steps of a GSTIN's GSTR-3B period in order, each with its state, and the next
actions across periods (missing data first, then blocked periods, then work to do)."""

from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, close, ims, periods, tieout
from accounts_intelligence.tests.gst_helpers import (
	COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase, returns_checked, this_period,
)
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.tests.test_gst_gstr1 import GSTR1TestCase
from accounts_intelligence.tests.test_gst_tieout import retsum

INWARD = "GST Inward Supply"
ACTION_KEYS = {"gstin", "state", "period", "periods", "key", "number", "title", "detail", "count", "link", "due_date",
			   "overdue", "status_unknown"}  # fmt: skip
STEP_KEYS = {"key", "number", "title", "state", "count", "detail", "link", "links"}


class TestClose(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE)

	def tearDown(self):
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})  # a quarterly preference must not leak
		super().tearDown()

	def file(self, period):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": period, "filing_status": "Filed", "acknowledgement_number": "AA" + period}
		).insert(ignore_permissions=True)  # fmt: skip

	def file_gstr1(self, period, data=None):
		from accounts_intelligence.gst.sales import gstr1

		log = frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "return_period": period,
			 "filing_status": "Filed", "filing_date": "2026-11-11", "company": COMPANY}
		).insert(ignore_permissions=True)  # fmt: skip
		log.update_json_for("filed", data if data is not None else {})
		self.addCleanup(lambda: [frappe.delete_doc("File", f, force=True, ignore_permissions=True) for f in
								 frappe.get_all("File", {"attached_to_name": log.name}, pluck="name")])  # fmt: skip
		gstr1.compute(COMPANY_GSTIN, period)

	def downloaded(self, *months):
		for month in months:
			frappe.get_doc(
				{"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b", "return_period": month}
			).insert(ignore_permissions=True)  # fmt: skip

	def quarterly(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
			 "return_period": "062026", "filing_preference": "Quarterly"}
		).insert(ignore_permissions=True)  # fmt: skip

	def step(self, result, key):
		return next(s for s in result["steps"] if s["key"] == key)

	def test_steps_in_order_with_contract_shape(self):
		result = close.steps(COMPANY_GSTIN, this_period())
		self.assertEqual(set(result), {"gstin", "period", "filed", "locked", "quarterly", "periods", "steps"})
		self.assertFalse(result["quarterly"])
		self.assertEqual(result["periods"][0], this_period())  # newest first
		self.assertEqual(result["periods"][-1], "042026")  # from the start period
		self.assertEqual(len(result["periods"]), len(set(result["periods"])))
		self.assertEqual([s["number"] for s in result["steps"]], list(range(1, 11)))  # 10 with the GST ledgers step
		for s in result["steps"]:
			self.assertEqual(set(s), STEP_KEYS)
			self.assertIn(s["state"], ("done", "todo", "blocked", "missing", "na"))
			self.assertIn(
				s["link"]["page"],
				("overview", "close", "issues", "ims", "claims", "periods", "portal", "gstr1", "sales", "gstr3b", "ledger",
				 "reversals"),
			)
			self.assertEqual(s["link"]["params"]["gstin"], COMPANY_GSTIN)
		self.assertEqual(self.step(result, "tieout")["state"], "na")  # not filed yet
		self.assertEqual(self.step(result, "gstr1")["state"], "na")  # this month's GSTR-1: not due yet

	def test_step_titles_name_the_return_they_are_about(self):
		"""Round 3, B8: a GSTR-1 step is not headed as a GSTR-3B one: every title names its return."""
		titles = {s["key"]: s["title"] for s in close.steps(COMPANY_GSTIN, this_period())["steps"]}
		self.assertEqual(
			titles,
			{
				"portal": "Portal data: GSTR-2B, IMS and filing status",
				"sales": "GSTR-1: sales documents ready",
				"gstr1": "GSTR-1: filed and compared with the books",
				"matched": "GSTR-3B: purchases matched",
				"ims": "GSTR-3B: IMS decided and uploaded",
				"claims": "GSTR-3B: ITC claimed, reversals booked",
				"filed": "GSTR-3B: filed",
				"tieout": "GSTR-3B: tie-out",
				"ledgers": "GST ledgers: books against the returns",
				"recon": "GSTR-1 / GSTR-3B: reconciliation statements nil",
			},
		)

	def test_missing_2b_makes_step_1_missing(self):
		result = close.steps(COMPANY_GSTIN, "042026")
		portal = self.step(result, "portal")
		self.assertEqual(portal["state"], "missing")
		self.assertGreaterEqual(portal["count"], 1)
		self.assertIn("GSTR-2B 042026", portal["detail"])
		self.downloaded("042026")
		self.assertNotIn(
			"GSTR-2B 042026", self.step(close.steps(COMPANY_GSTIN, "042026"), "portal")["detail"]
		)

	def test_step_1_never_says_gstr_2b_is_in_before_it_is(self):
		"""Round 3, B6 (GGIL: November read "GSTR-2B ... in" while Portal data showed it not downloaded): with nothing
		missing, step 1 says which GSTR-2B is downloaded, and is n/a while a month's GSTR-2B is not out yet."""
		from accounts_intelligence.gst import issues

		self.downloaded("082026")
		with patch.object(issues, "SOURCES", []):
			august = self.step(close.steps(COMPANY_GSTIN, "082026"), "portal")
			november = self.step(close.steps(COMPANY_GSTIN, "112026"), "portal")
		self.assertEqual((august["state"], august["detail"]), ("done", "GSTR-2B Aug 2026 is downloaded; nothing is missing."))
		self.assertEqual(november["state"], "na")
		self.assertEqual(november["detail"], "GSTR-2B Nov 2026 is not out yet: it comes on 14 Dec 2026.")

	def test_purchases_ims_and_claims_steps_count_their_work(self):
		bill = self.make_pi()
		self.make_inward(
			bill, ims_action="No Action", previous_ims_action="No Action", is_downloaded_from_ims=1,
			sup_return_period=this_period(), return_period_2b=this_period(), is_downloaded_from_2b=1,
		)  # fmt: skip
		self.make_inward(
			self.make_pi(), link_doctype=None, link_name=None, ims_action="No Action",
			previous_ims_action="No Action", is_downloaded_from_ims=1, sup_return_period=this_period(),
		)  # fmt: skip
		result = close.steps(COMPANY_GSTIN, this_period())
		matched = self.step(result, "matched")
		self.assertEqual(matched["state"], "todo")
		self.assertGreaterEqual(matched["count"], 1)
		self.assertIn(
			{"page": "ims", "params": {"gstin": COMPANY_GSTIN, "period": this_period(), "view": "unmatched"}},
			[matched["link"]] + [{"page": l["page"], "params": l["params"]} for l in matched["links"]],
		)
		ims = self.step(result, "ims")
		self.assertEqual((ims["state"], ims["count"]), ("todo", 1))
		self.assertEqual(ims["link"]["params"]["view"], "decide")
		self.assertEqual(self.step(result, "claims")["link"]["page"], "claims")

	def test_step_4_counts_each_side_and_links_where_it_is_worked_on(self):
		"""Final review 2: IMS documents with no bill are worked on in the IMS view, bills with no supplier
		document in Claims (Stuck, step 1), documents only in GSTR-2B in Claims (Portal only). The main link is the
		largest count's; the others follow in links."""
		october = {"posting_date": "2026-10-15", "set_posting_time": 1}
		self.make_inward(
			self.make_pi(**october), link_doctype=None, link_name=None, ims_action="No Action",
			previous_ims_action="No Action", is_downloaded_from_ims=1, sup_return_period="102026",
		)  # fmt: skip
		self.make_inward(
			self.make_pi(**october), link_doctype=None, link_name=None, is_downloaded_from_2b=1,
			return_period_2b="102026", sup_return_period="102026",
		)  # fmt: skip
		# the two bills above have no supplier document of their own
		step = self.step(close.steps(COMPANY_GSTIN, "102026"), "matched")
		self.assertEqual((step["state"], step["count"]), ("todo", 4))
		self.assertEqual(
			step["detail"],
			"1 IMS document with no bill; 2 bills with no supplier document; "
			"1 GSTR-2B document not in IMS with no bill.",
		)
		params = {"gstin": COMPANY_GSTIN, "period": "102026"}
		# Claims tabs narrowed to the period by its range; no step filter (imports stuck at step 4 would hide)
		only = {"from": "102026", "to": "102026"}
		# round 3, B8: matching is worked on in IMS & matching: the main link, whatever the counts; the rest in links
		self.assertEqual(step["link"], {"page": "ims", "params": {**params, "view": "unmatched"}})
		self.assertEqual(
			step["links"],
			[
				{"label": "2 bills with no supplier document", "page": "claims",
				 "params": {**params, "tab": "stuck", **only, "nodoc": 1}},
				{"label": "1 GSTR-2B document not in IMS with no bill", "page": "claims",
				 "params": {**params, "tab": "portal", **only, "notims": 1}},
			],
		)  # fmt: skip
		self.assertEqual(ims.rows(COMPANY_GSTIN, "unmatched", "102026")["counts"]["unmatched"], 1)

	def test_step_6_counts_a_missed_bill_in_its_late_period_only(self):
		"""Final review 7: one count everywhere. A bill missed in filed October counts in November, where it is
		claimed late, and not in October as well."""

		def count(period):
			return self.step(close.steps(COMPANY_GSTIN, period), "claims")["count"]

		self.file("102026")
		october, november = count("102026"), count("112026")
		bill = self.make_pi(posting_date="2026-10-15", set_posting_time=1)
		self.make_inward(
			bill, return_period_2b="102026", ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		self.assertEqual((count("102026"), count("112026")), (october, november + 1))
		# the Missed tab of November: bills posted up to November, narrowed to it by its period
		link = self.step(close.steps(COMPANY_GSTIN, "112026"), "claims")["link"]
		self.assertEqual(link["params"]["to"], "112026")
		self.assertNotIn("from", link["params"])

	def test_next_actions_list_an_item_of_no_period_once(self):
		"""Final review 6: an item of no period (a GSTIN-wide warning) is listed once per GSTIN, on its latest
		open period; items of a period stay on their period."""
		from accounts_intelligence.gst import missing

		wide = {
			"code": "D8", "area": "data", "severity": "red", "gstin": COMPANY_GSTIN, "period": None,
			"message": "Test: a warning of the whole GSTIN.", "action": "Remove the GSTIN from the address.",
		}  # fmt: skip
		from accounts_intelligence.gst import issues

		# next actions read every area's issues (gst/cache.py): the item joins them as missing.items' would
		with patch.object(issues, "SOURCES", [*issues.SOURCES, lambda gstin=None: [wide]]):
			action = next(a for a in close.next_actions(COMPANY_GSTIN) if a["key"] == "portal")
		self.assertIn(
			f"{missing.LABELS['D8']} for 1 period: {close.month_label(this_period())}", action["detail"]
		)
		self.assertEqual(action["period"], "042026")  # the periods' own items stay on their periods

	def test_next_actions_collapse_one_step_over_periods(self):
		"""Coordinator follow-up (GGIL: 27 actions): one step left undone in several periods of a GSTIN is one
		action, counting the periods and linking to the earliest; GSTR-2B missing for months reads as one line."""
		from accounts_intelligence.gst import missing

		d1 = sorted({i["period"] for i in missing.items(COMPANY_GSTIN) if i["code"] == "D1"}, key=periods.key)
		self.assertGreater(len(d1), 1)
		actions = close.next_actions(COMPANY_GSTIN)
		portal = [a for a in actions if a["key"] == "portal"]
		self.assertEqual(len(portal), 1)
		action = portal[0]
		self.assertEqual((action["period"], action["link"]["params"]["period"]), (d1[0], d1[0]))
		self.assertEqual(action["count"], len(action["periods"]))
		self.assertEqual(action["periods"][0], d1[0])
		span = f"{close.month_label(d1[0])} – {close.month_label(d1[-1])}"
		self.assertIn(f"GSTR-2B not downloaded for {len(d1)} periods: {span}", action["detail"])
		self.assertEqual(len({(a["gstin"], a["key"], a["state"], a["overdue"]) for a in actions}), len(actions))

	def test_next_actions_list_every_open_step_not_only_the_first(self):
		"""Round 3 (GGIL: an overdue October was folded into "Data missing"): every open step of every period is an
		action; missing data never hides a period's other steps."""
		actions = close.next_actions(COMPANY_GSTIN)
		for key in ("portal", "gstr1", "filed"):
			self.assertTrue(any(a["key"] == key and "102026" in a["periods"] for a in actions), key)
		for action in actions:
			self.assertEqual(set(action), ACTION_KEYS)

	def test_next_actions_carry_due_date_and_overdue_and_sort_overdue_first(self):
		returns_checked("2026-12-01 02:00:00")  # every status checked: a return not filed after its due date is overdue
		actions = close.next_actions(COMPANY_GSTIN)
		filed = [a for a in actions if a["key"] == "filed"]
		late = next(a for a in filed if a["overdue"])
		self.assertEqual((late["period"], late["due_date"]), ("042026", "2026-05-20"))  # Apr–Oct as one action
		self.assertIn("102026", late["periods"])
		self.assertNotIn("112026", late["periods"])  # due 20 Dec: not overdue, its own action
		november = next(a for a in filed if "112026" in a["periods"])
		self.assertEqual((november["overdue"], november["due_date"]), (False, "2026-12-20"))
		gstr1_late = next(a for a in actions if a["key"] == "gstr1" and "102026" in a["periods"])
		self.assertTrue(gstr1_late["overdue"])
		self.assertEqual(gstr1_late["title"][:6], "GSTR-1")
		self.assertIn("2026-", gstr1_late["due_date"])
		flags = [a["overdue"] for a in actions]
		self.assertEqual(flags, sorted(flags, reverse=True))  # overdue first
		for group in (True, False):
			keys = [(periods.key(a["period"]), a["number"]) for a in actions if a["overdue"] == group and not a["status_unknown"]]
			self.assertEqual(keys, sorted(keys))  # then the oldest period, then the step number

	def test_next_actions_put_a_status_not_known_right_after_the_overdue(self):
		"""Coordinator (round 3): a return whose filing status is not known may be overdue: its step comes right after
		the overdue ones, before older work that is not overdue."""
		returns_checked("2026-12-01 02:00:00")  # GSTR-1 Nov (due 11 Dec) not checked since: not known
		actions = close.next_actions(COMPANY_GSTIN)
		ranks = [0 if a["overdue"] else 1 if a["status_unknown"] else 2 for a in actions]
		self.assertEqual(ranks, sorted(ranks))
		unknown = [a for a in actions if a["status_unknown"]]
		self.assertEqual([(a["key"], a["periods"]) for a in unknown], [("gstr1", ["112026"])])
		self.assertEqual(
			unknown[0]["detail"],
			"Filing status not checked since 1 Dec 2026, before its due date 11 Dec 2026: fetch it on Portal data.",
		)
		self.assertIn(2, ranks)  # older steps not overdue come after it

	def test_tie_out_gaps_stay_one_action_per_period(self):
		"""Coordinator follow-up: a blocked tie-out needs work in its own period: one action each."""
		for period in ("082026", "092026"):  # months without the October bills of the other tests
			self.file(period)
			self.downloaded(period)
			self.file_gstr1(period)
			self.assertEqual(
				tieout.store_filed(COMPANY_GSTIN, period, retsum(oth=(0, 9, 9, 0), full=True)).status, "Gap"
			)
		gaps = [a["period"] for a in close.next_actions(COMPANY_GSTIN) if a["key"] == "tieout"]
		self.assertEqual(gaps, ["082026", "092026"])

	def test_due_date_of_an_unfiled_return(self):
		filed = self.step(close.steps(COMPANY_GSTIN, "112026"), "filed")
		self.assertEqual(filed["state"], "todo")
		self.assertIn("20 Dec 2026", filed["detail"])

	def test_filed_gap_period_is_blocked_and_in_next_actions(self):
		self.file("102026")
		self.downloaded("102026")
		self.file_gstr1("102026")  # GSTR-1 filed and tying: the tie-out is the first step not done
		doc = tieout.store_filed(COMPANY_GSTIN, "102026", retsum(oth=(0, 9, 9, 0), full=True))
		self.assertEqual(doc.status, "Gap")
		result = close.steps(COMPANY_GSTIN, "102026")
		self.assertEqual((result["filed"], result["locked"]), (True, False))
		tie = self.step(result, "tieout")
		self.assertEqual(tie["state"], "blocked")
		self.assertIn("18.00", tie["detail"])  # gross gap
		self.assertEqual((tie["link"]["page"], tie["link"]["params"]["tab"]), ("gstr3b", "4"))
		self.assertEqual(self.step(result, "filed")["state"], "done")

		actions = close.next_actions(COMPANY_GSTIN)
		oct_action = next(a for a in actions if a["period"] == "102026" and a["key"] == "tieout")
		self.assertEqual((oct_action["key"], oct_action["state"]), ("tieout", "blocked"))
		self.assertEqual(set(oct_action), ACTION_KEYS)
		self.assertTrue(any(a["state"] == "missing" for a in actions))  # 042026 2B never downloaded

	def test_tied_period_is_done(self):
		self.file("102026")
		from accounts_intelligence.tests.test_gst_gstr3b import books_return

		# filed on time (without a filing date interest and late fee cannot be judged: the tie-out is not done)
		frappe.db.set_value("GST Return Log", {"gstin": COMPANY_GSTIN, "return_period": "102026"}, "filing_date", "2026-11-18")
		self.assertEqual(tieout.store_filed(COMPANY_GSTIN, "102026", books_return("102026")).status, "Tied")
		result = close.steps(COMPANY_GSTIN, "102026")
		self.assertEqual((self.step(result, "tieout")["state"], result["locked"]), ("done", True))

	def test_quarterly_filer_uses_quarter_end_periods_only(self):
		"""Review focus 1."""
		self.quarterly()
		result = close.steps(COMPANY_GSTIN, "112026")
		self.assertEqual((result["period"], result["quarterly"]), ("122026", True))
		self.assertEqual(result["periods"], ["122026", "092026", "062026"])
		with patch.object(periods, "latest_open_period", return_value="112026"):
			actions = close.next_actions(COMPANY_GSTIN)
		self.assertTrue(actions)
		self.assertTrue(all(a["period"][:2] in ("03", "06", "09", "12") for a in actions), actions)
		filed = self.step(close.steps(COMPANY_GSTIN, "122026"), "filed")
		self.assertIn("22 Jan 2027", filed["detail"])  # Gujarat: category X, the 22nd

	def test_api_and_foreign_gstin(self):
		self.assertEqual(api.close_steps(COMPANY_GSTIN, this_period())["period"], this_period())
		self.assertIsInstance(api.next_actions(), list)
		for call in (
			lambda: api.close_steps(SUPPLIER_GSTIN, this_period()),
			lambda: api.next_actions(SUPPLIER_GSTIN),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "is not a GSTIN of this company"):
				call()


class TestCloseSales(GSTR1TestCase):
	"""Steps 2 (sales documents ready) and 3 (GSTR-1)."""

	def step(self, period, key):
		return next(s for s in close.steps(COMPANY_GSTIN, period)["steps"] if s["key"] == key)

	def test_e1_makes_step_2_todo(self):
		self.assertEqual(self.step(this_period(), "sales")["state"], "done")
		invoice = self.sale(posting_date=frappe.utils.getdate())
		invoice.db_set("einvoice_status", "Pending")
		step = self.step(this_period(), "sales")
		self.assertEqual((step["state"], step["count"]), ("todo", 1))
		self.assertEqual(step["link"], {"page": "sales", "params": {"gstin": COMPANY_GSTIN, "period": this_period(),
																	"code": "E1"}})  # fmt: skip
		self.assertEqual(self.step("112026", "sales")["state"], "done")  # another period

	def test_differs_period_blocks_step_3(self):
		self.sale()
		left_out = self.sale()
		filed = self.books()
		del filed["B2B Regular"][left_out.name]
		self.gstr1_log(data=filed)
		gstr1.compute(COMPANY_GSTIN, "112026")
		step = self.step("112026", "gstr1")
		self.assertEqual((step["state"], step["count"]), ("blocked", 1))
		self.assertIn("1 missing in GSTR-1", step["detail"])
		self.assertEqual(step["link"]["page"], "gstr1")
		actions = close.next_actions(COMPANY_GSTIN)
		self.assertIn(("112026", "gstr1", "blocked"), [(a["period"], a["key"], a["state"]) for a in actions])

	def test_step_3_states(self):
		self.sale()
		self.gstr1_log()  # filed, no data
		self.assertEqual(self.step("112026", "gstr1")["state"], "missing")
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		gstr1.compute(COMPANY_GSTIN, "112026", today="2026-12-05")  # stored Due; read on the real date
		with patch.object(gstr1, "today", return_value=frappe.utils.getdate("2026-12-12")):
			step = self.step("112026", "gstr1")
			self.assertEqual(step["state"], "missing")  # its status not checked since the due date: not known
			returns_checked("2026-12-12 02:00:00")
			step = self.step("112026", "gstr1")
		self.assertEqual(step["state"], "todo")
		self.assertIn("Overdue", step["detail"])
		self.gstr1_log(data=self.books())
		gstr1.compute(COMPANY_GSTIN, "112026")
		self.assertEqual(self.step("112026", "gstr1")["state"], "done")


class TestCloseCounts(GSTTestCase):
	"""Round 2 review, counts: close steps count what the page their link opens lists."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def step(self, key, period=None):
		return next(s for s in close.steps(COMPANY_GSTIN, period or this_period())["steps"] if s["key"] == key)

	def test_reversals_to_book_are_the_reversals_pages_due_rows(self):
		"""counts a: a V4 that cannot be worked out (no common credit marked) has no row on the Reversals page; it is
		not a reversal to book."""
		from accounts_intelligence.gst import reversal

		def issue(code, severity, **extra):
			return {"code": code, "area": "reversal", "severity": severity, "gstin": COMPANY_GSTIN,
					"period": this_period(), "message": code, "action": code, **extra}  # fmt: skip

		sources = [
			lambda gstin=None, today=None: [issue("V1", "red", reversal_due=True, reference_doctype="Purchase Invoice",
												  reference_name="PINV-V1")],
			lambda gstin=None, today=None: [issue("V4", "amber", document="no common credit marked")],
		]  # fmt: skip
		with patch.object(reversal, "issue_sources", return_value=sources):
			step = self.step("claims")
		self.assertEqual(step["count"], 1)
		self.assertIn("1 reversal to book (V1)", step["detail"])


	def test_a_reversal_due_in_a_filed_return_counts_where_it_can_be_booked(self):
		"""Round 3, B7 (GGIL: filed April showed "13 reversals to book"): a reversal due in a filed or locked return is
		booked in the first open return after it (book_reversal), and counts there, not in the filed period."""
		from accounts_intelligence.gst import reversal

		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": "042026",
			 "filing_status": "Filed", "acknowledgement_number": "AA042026"}
		).insert(ignore_permissions=True)  # fmt: skip
		due = {"code": "V1", "area": "reversal", "severity": "red", "gstin": COMPANY_GSTIN, "period": "042026",
			   "message": "V1", "action": "V1", "reversal_due": True, "reference_doctype": "Purchase Invoice",
			   "reference_name": "PINV-V1"}  # fmt: skip
		with patch.object(reversal, "issue_sources", return_value=[lambda gstin=None, today=None: [due]]):
			april, may = self.step("claims", "042026"), self.step("claims", "052026")
			actions = close.next_actions(COMPANY_GSTIN)
		self.assertNotIn("reversal to book (", april["detail"])
		self.assertEqual(april["count"], 0)
		self.assertTrue(may["detail"].startswith("1 reversal to book (V1, due in Apr 2026)"), may["detail"])
		self.assertEqual(may["link"]["page"], "reversals")
		claims = [a for a in actions if a["key"] == "claims"]
		self.assertEqual([a["periods"] for a in claims], [["052026"]])


class TestNoDocument(GSTTestCase):
	"""Round 2 review, counts c: "bills with no supplier document" is one predicate, a field on every Claims row
	(no_document), that close step 4 counts and its link filters by (nodoc=1)."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})

	def test_step_4_counts_the_claims_rows_with_no_document(self):
		from accounts_intelligence.gst import views

		october = {"posting_date": "2026-10-15", "set_posting_time": 1}
		alone = self.make_pi(**october)
		matched = self.make_pi(**october)
		self.make_inward(matched, ims_action="Pending", previous_ims_action="Pending", is_downloaded_from_ims=1,
						 sup_return_period="102026")  # fmt: skip
		rows = {r["name"]: r for r in views.claims("Unclaimed", COMPANY_GSTIN, "102026", "102026")["rows"]}
		self.assertTrue(rows[alone.name]["no_document"])
		self.assertFalse(rows[matched.name]["no_document"])  # stuck too (Pending in IMS), but it has its document
		step = next(s for s in close.steps(COMPANY_GSTIN, "102026")["steps"] if s["key"] == "matched")
		link = next(l for l in [step["link"], *step["links"]] if l["page"] == "claims" and l["params"].get("tab") == "stuck")
		self.assertEqual(link["params"]["nodoc"], 1)
		shown = [r for r in rows.values() if not r["ready_for"] and r["no_document"]]  # Stuck, nodoc=1
		self.assertIn(f"{len(shown)} bill{'' if len(shown) == 1 else 's'} with no supplier document", step["detail"])


class TestStepParts(GSTTestCase):
	"""Browser QA, step against page: each step's parts are links with their counts, and the page they open can be
	narrowed to the step's rows."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})

	def ctx(self, **values):
		return frappe._dict(gstin=COMPANY_GSTIN, period="102026", months=["102026"], **values)

	def test_portal_only_rows_say_whether_in_ims_and_step_4_narrows_to_those_not(self):
		from accounts_intelligence.gst import views

		october = {"posting_date": "2026-10-15", "set_posting_time": 1}
		alone = self.make_inward(self.make_pi(**october), link_doctype=None, link_name=None, is_downloaded_from_2b=1,
								 return_period_2b="102026", sup_return_period="102026")  # fmt: skip
		both = self.make_inward(self.make_pi(**october), link_doctype=None, link_name=None, is_downloaded_from_2b=1,
								is_downloaded_from_ims=1, return_period_2b="102026", sup_return_period="102026")  # fmt: skip
		rows = {r["name"]: r for r in views.claims("Portal only", COMPANY_GSTIN, "102026", "102026")["rows"]}
		self.assertEqual((rows[alone.name]["in_ims"], rows[both.name]["in_ims"]), (False, True))
		step = next(s for s in close.steps(COMPANY_GSTIN, "102026")["steps"] if s["key"] == "matched")
		link = next(l for l in [step["link"], *step["links"]] if l["params"].get("tab") == "portal")
		self.assertEqual(link["params"]["notims"], 1)
		self.assertIn(f"{sum(1 for r in rows.values() if not r['in_ims'])} GSTR-2B document not in IMS", step["detail"])

	def test_ims_step_links_both_parts_with_counts(self):
		row = {"return_period_2b": "102026", "sup_return_period": "102026", "link_name": "PINV-1"}
		ims = [{**row, "ims_action": "No Action", "pending_upload": False} for _i in range(3)]
		ims += [{**row, "ims_action": "Accepted", "pending_upload": True} for _i in range(2)]
		step = close.ims_step(self.ctx(ims=ims))
		self.assertEqual((step["count"], step["link"]["params"]["view"]), (5, "decide"))
		parts = {l["params"]["view"]: l["count"] for l in step["links"]}
		self.assertEqual(parts, {"decide": 3, "upload": 2})
		more = close.ims_step(self.ctx(ims=ims + [{**row, "ims_action": "Rejected", "pending_upload": True}] * 2))
		self.assertEqual(more["link"]["params"]["view"], "upload")  # the larger part

	def test_claims_step_links_ready_missed_and_reversals_with_counts(self):
		ready = {"ready_kind": "open", "ready_for": "102026", "late_ok": False, "late_period": None}
		missed = {"ready_kind": "filed", "ready_for": "092026", "late_ok": True, "late_period": "102026"}
		step = close.claims_step(self.ctx(unclaimed=[ready, missed, missed], reversals=[{"code": "V1", "due": "102026", "period": "102026"}]))
		parts = {(l["page"], l["params"].get("tab") or l["params"].get("state")): (l["count"], l["params"]) for l in step["links"]}
		self.assertEqual(parts[("claims", "missed")][0], 2)
		self.assertEqual(parts[("claims", "missed")][1]["to"], "102026")
		self.assertEqual(parts[("claims", "ready")][0], 1)
		self.assertEqual(parts[("reversals", "due")][0], 1)


class TestLedgerStep(GSTTestCase):
	"""Owner 2026-12-20 ("ledger mapping reconciliations" in the flow): the GST role accounts are a step of the month,
	after the tie-out. Not mapped: data missing. An unexplained L5 / L8-L11 of the period: to do, linked to the
	credit ledger page. All tie, or explained: done."""

	def ctx(self, **values):
		return frappe._dict(gstin=COMPANY_GSTIN, period="102026", months=["102026"], **values)

	def issue(self, code, period="102026", explained=False, gstin=COMPANY_GSTIN):
		return {"code": code, "gstin": gstin, "period": period, "explained": explained, "title": code}

	def test_roles_not_mapped_is_data_missing(self):
		step = close.ledgers_step(self.ctx(roles_missing=["Electronic cash ledger", "Tax payable"], ledgers=[]))
		self.assertEqual((step["key"], step["state"], step["count"]), ("ledgers", "missing", 2))
		self.assertIn("Map the GST account roles", step["detail"])
		self.assertIn("Electronic cash ledger, Tax payable", step["detail"])
		self.assertEqual(step["link"]["page"], "ledger")

	def test_a_gstin_with_one_role_mapped_still_misses_the_others(self):
		"""Found 2026-12-20: mapped_gstins counted a GSTIN with any one role row as mapped."""
		from accounts_intelligence.gst import account_roles

		one = [frappe._dict(gstin=COMPANY_GSTIN, role=account_roles.CREDIT_LEDGER, tax_head="IGST", account="X")]
		with patch.object(account_roles, "rows", side_effect=lambda gstin=None: [r for r in one if gstin in (None, r.gstin)]):
			self.assertEqual(
				account_roles.missing_core(COMPANY_GSTIN),
				[account_roles.UNCLAIMED, account_roles.CASH_LEDGER, account_roles.TAX_PAYABLE],
			)
			self.assertEqual(len(account_roles.missing_core("29AAQCA8719H1Z2")), 4)

	def test_an_unexplained_difference_of_the_period_is_to_do(self):
		found = [self.issue("L8"), self.issue("L10"), self.issue("L9", period="092026"), self.issue("L11", explained=True),
				 self.issue("L8", gstin="29AAQCA8719H1Z2")]  # fmt: skip
		step = close.ledgers_step(self.ctx(roles_missing=[], ledgers=found))
		self.assertEqual((step["state"], step["count"]), ("todo", 2))
		self.assertIn("credit ledger", step["detail"])
		self.assertIn("tax payable", step["detail"])
		self.assertEqual(step["link"]["page"], "ledger")

	def test_all_tie_or_explained_is_done(self):
		step = close.ledgers_step(self.ctx(roles_missing=[], ledgers=[self.issue("L5", explained=True)]))
		self.assertEqual(step["state"], "done")
		self.assertIn("explained", step["detail"])
		self.assertEqual(close.ledgers_step(self.ctx(roles_missing=[], ledgers=[]))["state"], "done")

	def test_the_step_comes_after_the_tie_out(self):
		keys = [s["key"] for s in close.steps(COMPANY_GSTIN, this_period())["steps"]]
		self.assertEqual(keys.index("ledgers"), keys.index("tieout") + 1)


class TestBoard(GSTTestCase):
	"""Owner 2026-12-20 ("a proper flow based easy to navigate tight GST dashboard"): one month's close steps for every
	own GSTIN side by side, one column per step in close order, each cell a state and a count linking to the page
	that does it; a total per step."""

	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "filing_preference": "Quarterly"})

	def test_every_gstin_one_row_steps_in_close_order(self):
		board = close.board("102026")
		self.assertEqual(board["period"], "102026")
		self.assertEqual({r["gstin"] for r in board["gstins"]}, set(gst.company_gstins(gst.site_company())))
		keys = [c["key"] for c in board["columns"]]
		self.assertEqual(keys[:4], ["portal", "sales", "gstr1", "matched"])
		self.assertEqual(keys.index("ledgers"), keys.index("tieout") + 1)
		row = next(r for r in board["gstins"] if r["gstin"] == COMPANY_GSTIN)
		self.assertEqual(row["period"], "102026")
		cell = row["steps"]["ims"]
		self.assertEqual(set(cell), {"state", "count", "detail", "link"})
		self.assertEqual(cell["link"]["params"]["gstin"], COMPANY_GSTIN)

	def test_totals_count_each_state_per_step(self):
		board = close.board("102026")
		for column in board["columns"]:
			cells = [r["steps"][column["key"]] for r in board["gstins"] if column["key"] in r["steps"]]
			self.assertEqual(sum(column["totals"].values()), len(cells))
			self.assertEqual(column["totals"].get("done", 0), sum(c["state"] == "done" for c in cells))

	def test_the_default_month_is_the_one_being_filed(self):
		self.assertEqual(close.board()["period"], periods.shift(periods.latest_open_period(), -1))

	def test_a_quarterly_filers_month_is_its_quarter(self):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1",
						"return_period": "042026", "filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip
		row = next(r for r in close.board("102026")["gstins"] if r["gstin"] == COMPANY_GSTIN)
		self.assertEqual(row["period"], "122026")

