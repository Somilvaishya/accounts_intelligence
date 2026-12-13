"""Tests for the GST stream to the group server: what a company site sends (summary per GSTIN and period, and
its bills from group companies), how the server stores it, and the group pages' data."""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.auth import keys
from accounts_intelligence.auth.server import Rejected
from accounts_intelligence.gst import group, gst_sync, issues, periods, register, tieout
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.sync import ENTITY
from accounts_intelligence.sync import server as sync_server
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, this_period
from accounts_intelligence.tests.test_auth import _reset_settings, _row
from accounts_intelligence.tests.test_sync import OTHER_PAN, OWN_PAN, _register_other_company, _request

SUPPLIER = "_Test Registered Supplier"
PARTIES = {("Supplier", SUPPLIER): (OTHER_PAN, "Other Co")}
SUMMARY_ROW = {
	"gstin": "24AAACA1111A1Z5",
	"period": "112026",
	"claimed": {"count": 2, "igst": 0, "cgst": 18, "sgst": 18, "cess": 0},
	"ready": {"count": 1, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0},
	"unclaimed": {"count": 0, "igst": 0, "cgst": 0, "sgst": 0, "cess": 0},
	"red": 1,
	"amber": 0,
	"explained": 0,
	"missing": ["D1"],
	"tie": "Gap",
	"locked": 0,
}
CHAIN_ROW = {
	"seller_pan": OTHER_PAN,
	"bill": "PINV-1",
	"bill_no": "SINV-9",
	"bill_date": "2026-11-05",
	"supplier_gstin": "24AAACB2222B1Z1",
	"buyer_gstin": "24AAACA1111A1Z5",
	"igst": 0,
	"cgst": 9,
	"sgst": 9,
	"cess": 0,
	"ims_action": "Pending",
	"period_2b": "112026",
	"status": "Unclaimed",
	"claimed_in": None,
	"step": 2,
	"state": "red",
}

COMPANY_PAN = COMPANY_GSTIN[2:12]


def _source(*specs):
	"""A fake issue source: one item of the company GSTIN per (code, area, severity, period, explained[, extra])."""

	def source(gstin=None):
		return [
			{"code": code, "area": area, "severity": severity, "gstin": COMPANY_GSTIN, "period": period,
			 "message": "Fake.", "action": "None.", "explained": explained, "review": "R" if explained else None,
			 **(extra[0] if extra else {})}
			for code, area, severity, period, explained, *extra in specs
		]  # fmt: skip

	return source


def _row_of(snap, period):
	return next(r for r in snap["summary"] if r["gstin"] == COMPANY_GSTIN and r["period"] == period)


class TestSnapshot(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def test_summary_and_chain(self):
		bill = self.make_pi()
		self.make_inward(
			bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
			is_downloaded_from_2b=1, is_downloaded_from_ims=1,
		)  # fmt: skip
		register.claim("Purchase Invoice", [bill.name], this_period())
		snap = gst_sync.snapshot(gst.site_company(), PARTIES)
		row = next(r for r in snap["summary"] if r["gstin"] == COMPANY_GSTIN and r["period"] == this_period())
		self.assertGreaterEqual(row["claimed"]["count"], 1)
		chain = next(r for r in snap["chain"] if r["bill"] == bill.name)
		self.assertEqual((chain["seller_pan"], chain["status"], chain["state"]), (OTHER_PAN, "Claimed", "ok"))
		self.assertFalse(snap["truncated"])

	def test_send_is_gated_by_digest_and_day(self):
		sent = []
		state = {}
		post = lambda settings, **data: sent.append(data) or []  # noqa: E731
		companies = {gst.site_company(): OWN_PAN}
		gst_sync.send(None, state, companies, PARTIES, post)
		self.assertEqual(len(sent), 1)
		self.assertEqual(sent[0]["gst"]["entity"], OWN_PAN)
		state["gst_checked"] = None  # due again, nothing changed: not sent twice the same day
		gst_sync.send(None, state, companies, PARTIES, post)
		self.assertEqual(len(sent), 1)

	def test_every_area_counts_in_its_period_row(self):
		"""M12 Task 1: a sales issue and a liability issue of a period are in its row's areas (red and amber
		unexplained, explained apart), a period with nothing but an area's issue has a row, and the row's own counts
		are every area's but missing data's (codes in "missing")."""
		quiet = periods.shift(this_period(), -2)
		source = _source(
			("S9", "sales", "red", quiet, False),
			("L9", "liability", "amber", quiet, False),
			("L8", "liability", "red", quiet, True),
			("D99", "data", "red", quiet, False),
		)
		before = next(
			(r for r in gst_sync.snapshot(gst.site_company(), PARTIES)["summary"]
			 if r["gstin"] == COMPANY_GSTIN and r["period"] == quiet),
			{"areas": {}},
		)["areas"]  # fmt: skip
		with patch.object(issues, "SOURCES", [*issues.SOURCES, source]):
			row = _row_of(gst_sync.snapshot(gst.site_company(), PARTIES), quiet)
		zero = {"red": 0, "amber": 0, "explained": 0}

		def added(area):
			return {k: row["areas"][area][k] - before.get(area, zero)[k] for k in zero}

		self.assertEqual(added("sales"), {"red": 1, "amber": 0, "explained": 0})
		self.assertEqual(added("liability"), {"red": 0, "amber": 1, "explained": 1})
		self.assertNotIn("jobwork", row["areas"])  # only the areas with any
		self.assertTrue(all(any(n.values()) for n in row["areas"].values()))
		others = [n for area, n in row["areas"].items() if area != "data"]
		self.assertEqual(
			(row["red"], row["amber"], row["explained"]),
			tuple(sum(n[k] for n in others) for k in ("red", "amber", "explained")),
		)
		self.assertIn("D99", row["missing"])
		self.assertGreaterEqual(row["areas"]["data"]["red"], 1)

	def test_an_area_count_that_changes_is_sent(self):
		"""M12 Task 1: the digest covers the area counts: a new sales issue sends the snapshot again the same day."""
		sent, state = [], {}
		post = lambda settings, **data: sent.append(data) or []  # noqa: E731
		companies = {gst.site_company(): COMPANY_PAN}
		gst_sync.send(None, state, companies, PARTIES, post)
		state["gst_checked"] = None
		with patch.object(issues, "SOURCES", [*issues.SOURCES, _source(("S9", "sales", "red", this_period(), False))]):
			gst_sync.send(None, state, companies, PARTIES, post)
		self.assertEqual(len(sent), 2)
		row = next(r for r in sent[1]["gst"]["summary"] if r["period"] == this_period())
		self.assertEqual(row["areas"]["sales"]["red"], 1)

	def test_return_statuses_are_read_never_worked_out(self):
		"""M12 Task 1: each row carries its GSTR-1 and GSTR-3B status as stored: a filed GSTR-3B's record status,
		Filed – no data for a GSTR-1 filed without its figures, Not filed / Not due for the running month; nothing is
		worked out."""
		filed = periods.shift(this_period(), -2)
		for return_type in ("GSTR3B", "GSTR1"):
			frappe.get_doc(
				{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": return_type, "company": COMPANY,
				 "return_period": filed, "filing_status": "Filed", "filing_date": periods.to_date(this_period()),
				 "filing_preference": "Monthly", "acknowledgement_number": f"AA{return_type}{filed}"}
			).insert(ignore_permissions=True)  # fmt: skip
		frappe.get_doc(
			{"doctype": gstr3b.DOCTYPE, "gstin": COMPANY_GSTIN, "return_type": "GSTR-3B", "period": filed,
			 "status": "Differs", "stale": 0, "checked_on": now_datetime()}
		).insert(ignore_permissions=True)  # fmt: skip
		source = _source(("S9", "sales", "red", filed, False), ("S9", "sales", "red", this_period(), False))
		refuse = AssertionError("a return was worked out in the sync")
		with (
			patch.object(issues, "SOURCES", [*issues.SOURCES, source]),
			patch.object(gstr3b, "books", side_effect=refuse),
			patch.object(gstr1, "compute", side_effect=refuse),
		):
			snap = gst_sync.snapshot(gst.site_company(), PARTIES)
		returns = {period: (_row_of(snap, period)["gstr1"], _row_of(snap, period)["gstr3b"]) for period in (filed, this_period())}
		self.assertEqual(returns[filed], ("Filed – no data", "Differs"))
		self.assertEqual(returns[this_period()], ("Not due", "Not filed"))

	def test_stored_gstr3b_status_only_while_fresh(self):
		"""M12 Task 1: the GSTR-3B status the sync reads is the record's only while it is fresh: stale, or worked out
		before the filed figures were last fetched, or "Awaiting filed data" with figures here, reads Not worked out
		yet; without figures, Awaiting filed data; not filed, Not filed."""
		filed, unfiled = periods.shift(this_period(), -2), periods.shift(this_period(), -1)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(gstr3b.DOCTYPE, {"gstin": COMPANY_GSTIN})
		frappe.db.delete(tieout.DOCTYPE, {"gstin": COMPANY_GSTIN})
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "company": COMPANY,
			 "return_period": filed, "filing_status": "Filed", "filing_date": periods.to_date(this_period()),
			 "acknowledgement_number": f"AA{filed}"}
		).insert(ignore_permissions=True)  # fmt: skip
		record = frappe.get_doc(
			{"doctype": gstr3b.DOCTYPE, "gstin": COMPANY_GSTIN, "return_type": "GSTR-3B", "period": filed,
			 "status": "Differs", "stale": 0, "checked_on": add_to_date(now_datetime(), hours=-1)}
		).insert(ignore_permissions=True)  # fmt: skip

		def status(period=filed):
			return gstr3b.stored_statuses({(COMPANY_GSTIN, period)}).get((COMPANY_GSTIN, period))

		self.assertEqual((status(), status(unfiled)), ("Differs", "Not filed"))
		record.db_set("stale", 1)
		self.assertEqual(status(), "Awaiting filed data")  # no figures here
		frappe.get_doc(
			{"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": filed, "status": "Gap", "filed_json": "{}",
			 "last_fetch": add_to_date(now_datetime(), hours=-2)}
		).insert(ignore_permissions=True)  # fmt: skip
		self.assertEqual(status(), "Not worked out yet")
		record.db_set("stale", 0)
		self.assertEqual(status(), "Differs")
		frappe.db.set_value(tieout.DOCTYPE, tieout.name_of(COMPANY_GSTIN, filed), "last_fetch", now_datetime())
		self.assertEqual(status(), "Not worked out yet")  # fetched again after it was worked out
		record.db_set({"status": "Awaiting filed data", "checked_on": add_to_date(now_datetime(), hours=1)})
		self.assertEqual(status(), "Not worked out yet")  # figures came after "awaiting" was worked out

	def test_a_draft_row_without_a_valid_due_period_does_not_stop_the_snapshot(self):
		"""M12 final review 1: a draft Rules 42 / 43 register row whose due period is empty or not MMYYYY is not
		counted, and the snapshot is still made."""
		from accounts_intelligence.gst.reversal import DOCTYPE, view

		for due in (None, "2026-11"):
			doc = frappe.get_doc({"doctype": DOCTYPE, "rule": "Rule 42", "status": "Draft", "gstin": COMPANY_GSTIN,
								  "due_period": due}).insert(ignore_permissions=True)  # fmt: skip
			self.addCleanup(frappe.db.delete, DOCTYPE, doc.name)
		self.assertEqual(view.due_counts([], [COMPANY_GSTIN]), {})
		snap = gst_sync.snapshot(gst.site_company(), PARTIES)
		self.assertTrue(all(periods.is_valid(r["period"]) for r in snap["summary"]))

	def test_the_payload_stays_under_the_byte_cap(self):
		"""M12 final review 2: the site measures what it sends and drops chain rows, the ones not red first, until it is
		under the cap; truncated says so."""
		sent = []
		post = lambda settings, **data: sent.append(data) or []  # noqa: E731
		row = {"seller_pan": OTHER_PAN, "bill_no": "X" * 400, "bill_date": "2026-11-05", "supplier_gstin": "",
			   "buyer_gstin": COMPANY_GSTIN, "state": "ok"}  # fmt: skip
		chain = [{**row, "bill": f"B{i}", "state": "red" if i < 5 else "ok"} for i in range(60)]
		with patch.object(gst_sync, "snapshot", return_value={"summary": [], "chain": chain, "truncated": False}), \
				patch.object(gst_sync, "MAX_BYTES", 8000):  # fmt: skip
			gst_sync.send(None, {}, {gst.site_company(): COMPANY_GSTIN[2:12]}, PARTIES, post)
		payload = sent[0]["gst"]
		self.assertLess(len(frappe.as_json(payload, indent=None).encode()), 8000)
		self.assertTrue(payload["truncated"])
		self.assertEqual(sum(1 for r in payload["chain"] if r["state"] == "red"), 5)  # red rows kept
		self.assertLess(len(payload["chain"]), 60)

	def test_return_statuses_read_only_the_wanted_periods_without_files(self):
		"""M12 final review 3 and 4: the GSTR-1 and GSTR-3B statuses the snapshot reads are of its own periods only,
		from records and logs: no filed JSON read, no file opened (round 3: whether the file is on disk is checked, as
		the page does, so both read Filed – no data for a link to a file gone)."""
		filed = periods.shift(this_period(), -2)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(gstr1.DOCTYPE, {"gstin": COMPANY_GSTIN})
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR1", "company": COMPANY,
			 "return_period": filed, "filing_status": "Filed", "filing_date": periods.to_date(this_period()),
			 "filing_preference": "Monthly"}
		).insert(ignore_permissions=True)  # fmt: skip
		wanted = {(COMPANY_GSTIN, filed), (COMPANY_GSTIN, this_period())}
		refuse = AssertionError("a file or the whole list was read")
		with patch.object(gstr1, "attached_json", side_effect=refuse), patch.object(gstr1, "periods_list", side_effect=refuse):
			one = gstr1.stored_statuses(wanted)
		self.assertEqual(one, {(COMPANY_GSTIN, filed): "Filed – no data", (COMPANY_GSTIN, this_period()): "Not due"})
		three = gstr3b.stored_statuses(wanted)
		self.assertEqual(set(three), wanted)
		self.assertEqual(three[(COMPANY_GSTIN, this_period())], "Not filed")

	def test_reversals_due_per_period(self):
		"""M12 Task 1: reversals due (issues marked reversal_due, explained or not) counted in their period's row;
		0 where none."""
		quiet = periods.shift(this_period(), -2)
		source = _source(
			("V1", "reversal", "red", quiet, False, {"reversal_due": True}),
			("V3", "reversal", "amber", quiet, True, {"reversal_due": True}),
			("V2", "reversal", "red", quiet, False),
			("S9", "sales", "red", this_period(), False),
		)
		with patch.object(issues, "SOURCES", [*issues.SOURCES, source]):
			snap = gst_sync.snapshot(gst.site_company(), PARTIES)
		self.assertEqual(_row_of(snap, quiet)["reversals_due"], 2)
		self.assertEqual(_row_of(snap, this_period())["reversals_due"], 0)

	def test_nothing_sent_when_control_off(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		sent = []
		gst_sync.send(None, {}, {gst.site_company(): OWN_PAN}, PARTIES, lambda s, **d: sent.append(d) or [])
		self.assertEqual(sent, [])


class ServerCase(GSTTestCase):
	"""The group server: this site's company (OWN_PAN, sent through the sync) and another group company."""

	def setUp(self):
		frappe.set_user("Administrator")
		_reset_settings(row_status="Active", row_key=keys.generate_keypair()[1])
		for doctype in (ENTITY, gst_sync.SUMMARY, gst_sync.CHAIN, "Accounts Intelligence Transaction"):
			frappe.db.delete(doctype)
		_register_other_company()
		sync_server.config_handler(_request({"companies": [{"company": "Alpha", "pan": OWN_PAN}]}))

	def _sync(self, data):
		return sync_server.sync_handler(_request({"gst": data}, row_name=_row().name))


class TestStore(ServerCase):
	def test_store_replaces_rows(self):
		reply = self._sync(
			{"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [CHAIN_ROW], "truncated": False}
		)
		self.assertEqual(reply["gst"], {"summary": 1, "chain": 1})
		self._sync({"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [], "truncated": False})
		self.assertEqual(frappe.db.count(gst_sync.CHAIN), 0)
		self.assertEqual(frappe.db.count(gst_sync.SUMMARY), 1)

	def test_none_clears(self):
		self._sync({"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [CHAIN_ROW], "truncated": False})
		self._sync({"entity": OWN_PAN, "summary": None})
		self.assertEqual(frappe.db.count(gst_sync.SUMMARY), 0)
		self.assertEqual(frappe.db.count(gst_sync.CHAIN), 0)

	def test_refused(self):
		bad = [
			{"entity": OTHER_PAN, "summary": [SUMMARY_ROW], "chain": []},
			{"entity": OWN_PAN, "summary": [{**SUMMARY_ROW, "period": "2026-11"}], "chain": []},
			{"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [CHAIN_ROW] * (gst_sync.MAX_CHAIN + 1)},
			{"entity": OWN_PAN, "summary": "x"},
		]
		for data in bad:
			with self.subTest(data=str(data)[:60]), self.assertRaises(Rejected):
				self._sync(data)

	def _stored(self, **row):
		self._sync({"entity": OWN_PAN, "summary": [{**SUMMARY_ROW, **row}], "chain": [], "truncated": False})
		return frappe.parse_json(frappe.db.get_value(gst_sync.SUMMARY, {"entity": OWN_PAN}, "data"))

	def test_areas_statuses_and_reversals_due_are_stored(self):
		"""M12 Task 2: known areas kept with their counts, an unknown area dropped (and unknown keys inside an
		area), statuses from the lists kept, reversals due kept."""
		data = self._stored(
			areas={"sales": {"red": 2, "amber": 1, "explained": 0, "rows": 9},
				   "liability": {"red": 0, "amber": 3, "explained": 0}, "bogus": {"red": 5}},
			gstr1="Overdue", gstr3b="Not worked out yet", reversals_due=4,
		)  # fmt: skip
		self.assertEqual(
			data["areas"],
			{"sales": {"red": 2, "amber": 1, "explained": 0}, "liability": {"red": 0, "amber": 3, "explained": 0}},
		)
		self.assertEqual((data["gstr1"], data["gstr3b"], data["reversals_due"]), ("Overdue", "Not worked out yet", 4))
		self.assertEqual(self._stored(areas={}, gstr1=None, gstr3b=None, reversals_due=0)["areas"], {})

	def test_an_older_site_without_areas_is_accepted(self):
		"""M12 Task 2: a row without areas, statuses or reversals due is stored as before; what it did not send is
		None (not known), never 0 or {}."""
		data = self._stored()
		self.assertNotIn("areas", data)
		self.assertEqual((data["gstr1"], data["gstr3b"], data["reversals_due"]), (None, None, None))
		self.assertEqual((data["red"], data["missing"]), (1, ["D1"]))

	def test_every_missing_data_code_is_kept(self):
		"""Round 3, R6: D10–D13 are missing-data codes as D1–D9 are; anything not D and a number is dropped."""
		data = self._stored(missing=["D1", "D10", "D13", "D9", "X1", "D", "Dx", "D1a", "D123", "D1\n", 5, None, "D10"])
		self.assertEqual(data["missing"], ["D1", "D10", "D13", "D9"])

	def test_tds_tcs_is_an_area_again_and_an_unknown_area_is_dropped(self):
		"""Owner, 2026-12-13: TDS / TCS is back. A site sends a "tdstcs" area and D13 (TDS / TCS receivable account not
		set): both are stored; an area the server does not know is still dropped."""
		data = self._stored(
			areas={"tdstcs": {"red": 2, "amber": 1, "explained": 0}, "sales": {"red": 1, "amber": 0, "explained": 0},
				   "retired": {"red": 3, "amber": 0, "explained": 0}},
			missing=["D1", "D13"],
		)  # fmt: skip
		self.assertEqual(data["areas"], {"tdstcs": {"red": 2, "amber": 1, "explained": 0},
										 "sales": {"red": 1, "amber": 0, "explained": 0}})  # fmt: skip
		self.assertEqual(data["missing"], ["D1", "D13"])

	def test_bad_area_counts_and_statuses_are_refused(self):
		"""M12 Task 2: never trust the client: a count that is negative, not a whole number, text or a flag; areas
		or an area that is not a mapping; a status outside the GSTR-1 / GSTR-3B lists."""
		bad = [
			{"areas": {"sales": {"red": -1}}},
			{"areas": {"sales": {"amber": 1.5}}},
			{"areas": {"sales": {"explained": "3"}}},
			{"areas": {"sales": {"red": True}}},
			{"areas": {"sales": {"red": float("nan")}}},
			{"areas": {"sales": 3}},
			{"areas": [["sales", {"red": 1}]]},
			{"areas": {"sales": {"red": 1, "amber": 0}}},  # M12 final review, minors: a count missing in an area
			{"gstr1": "Filed"},
			{"gstr1": "Differs "},
			{"gstr3b": "Overdue"},
			{"gstr3b": 1},
			{"reversals_due": -2},
			{"reversals_due": 0.5},
			{"red": 2.5},
		]
		for row in bad:
			with self.subTest(row=str(row)), self.assertRaises(Rejected):
				self._stored(**row)

	def test_grid(self):
		self._sync({"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [], "truncated": False})
		data = group.grid(latest="112026")
		self.assertEqual(data["months"][-1], "112026")
		[company] = [c for c in data["companies"] if c["pan"] == OWN_PAN]
		[gstin] = company["gstins"]
		cell = next(c for c in gstin["cells"] if c["period"] == "112026")
		self.assertEqual((cell["status"], cell["red"], cell["missing"]), ("red", 1, 1))
		self.assertEqual(next(c for c in gstin["cells"] if c["period"] == "102026")["status"], "none")

	def test_chain_matches_the_sellers_invoice(self):
		self._sync({"entity": OWN_PAN, "summary": [SUMMARY_ROW], "chain": [CHAIN_ROW], "truncated": False})
		frappe.get_doc(
			{
				"doctype": "Accounts Intelligence Transaction", "entity": OTHER_PAN, "counterparty": OWN_PAN,
				"source_doctype": "Sales Invoice", "source_name": "SINV-9", "posting_date": "2026-11-05",
				"grand_total": 118,
			}
		).insert(ignore_permissions=True)  # fmt: skip
		[row] = group.chain()["rows"]
		self.assertEqual((row["matched_sale"], row["state"]), ("SINV-9", "red"))
		self.assertEqual(row["buyer"]["pan"], OWN_PAN)
		self.assertEqual(row["seller"]["pan"], OTHER_PAN)

	def test_rows_of_another_pan_refused(self):
		"""Review M2-M5 #9: a GSTIN's PAN must be the company's."""
		for data in (
			{"entity": OWN_PAN, "summary": [{**SUMMARY_ROW, "gstin": "24AAACB2222B1Z1"}], "chain": []},
			{
				"entity": OWN_PAN,
				"summary": [SUMMARY_ROW],
				"chain": [{**CHAIN_ROW, "buyer_gstin": "24AAACB2222B1Z1"}],
			},
		):
			with self.subTest(data=str(data)[:60]), self.assertRaises(Rejected):
				self._sync(data)

	def test_chain_uses_the_bill_number_pairing(self):
		"""Review M2-M5 #11: "SINV 9" names the seller's SI-2026-SINV9? no: "0262" names SI090126-0262."""
		self._sync(
			{
				"entity": OWN_PAN,
				"summary": [SUMMARY_ROW],
				"chain": [{**CHAIN_ROW, "bill_no": "0262"}],
				"truncated": False,
			}
		)
		frappe.get_doc(
			{
				"doctype": "Accounts Intelligence Transaction", "entity": OTHER_PAN, "counterparty": OWN_PAN,
				"source_doctype": "Sales Invoice", "source_name": "SI090126-0262", "posting_date": "2026-11-05",
				"grand_total": 118,
			}
		).insert(ignore_permissions=True)  # fmt: skip
		[row] = group.chain()["rows"]
		self.assertEqual(row["matched_sale"], "SI090126-0262")


OWN_GSTIN, OWN_GSTIN_2, OTHER_GSTIN = "24AAACA1111A1Z5", "27AAACA1111A1Z1", "24AAACB2222B1Z1"
EMPTY = {"count": 0, "igst": 0, "cgst": 0, "sgst": 0, "cess": 0}


def _summary(gstin, period, **values):
	"""A summary row as a site sends it: every area with all three counts (gst_sync._area_counts)."""
	if values.get("areas") is not None:
		values["areas"] = {area: {"red": 0, "amber": 0, "explained": 0, **n} for area, n in values["areas"].items()}
	return {"gstin": gstin, "period": period, "claimed": EMPTY, "ready": EMPTY, "unclaimed": EMPTY, "red": 0,
			"amber": 0, "explained": 0, "missing": [], "tie": None, "locked": 0, **values}  # fmt: skip


class TestGroup(ServerCase):
	"""M12 Task 3: the group grid by area and the company × area table, on the server fake: two companies, mixed
	areas, one row of an older site (no area counts)."""

	def setUp(self):
		super().setUp()
		self.latest = this_period()
		self.p1, self.p2, self.old = (periods.shift(self.latest, -n) for n in (1, 2, 12))
		self._sync(
			{
				"entity": OWN_PAN,
				"summary": [
					_summary(OWN_GSTIN, self.p1, red=1, missing=["D1"], gstr1="Overdue", gstr3b="Not filed",
							 areas={"itc": {"red": 1}, "sales": {"red": 2}, "data": {"red": 1}}),
					_summary(OWN_GSTIN, self.p2, amber=2, areas={"liability": {"amber": 2}}),
					_summary(OWN_GSTIN_2, self.p1, red=1, areas={"sales": {"red": 1}}),
					_summary(OWN_GSTIN, self.old, red=9, areas={"sales": {"red": 9}}),  # outside the 12 months
				],
				"chain": [],
				"truncated": False,
			}
		)  # fmt: skip
		gst_sync.store(
			{
				"entity": OTHER_PAN,
				"summary": [
					_summary(OTHER_GSTIN, self.p1, areas={"reversal": {"red": 1, "explained": 1}}),
					_summary(OTHER_GSTIN, self.p2, red=1, explained=2),  # an older site: ITC claims' counts only
				],
			},
			{OTHER_PAN},
		)

	def cell(self, data, pan, gstin, period):
		[company] = [c for c in data["companies"] if c["pan"] == pan]
		[row] = [g for g in company["gstins"] if g["gstin"] == gstin]
		return next(c for c in row["cells"] if c["period"] == period)

	def test_grid_counts_every_area_but_missing_data(self):
		data = group.grid()
		cell = self.cell(data, OWN_PAN, OWN_GSTIN, self.p1)
		self.assertEqual((cell["status"], cell["red"], cell["amber"], cell["missing"]), ("red", 3, 0, 1))
		self.assertEqual(cell["areas"]["sales"], {"red": 2, "amber": 0, "explained": 0})
		self.assertEqual((cell["gstr1"], cell["gstr3b"]), ("Overdue", "Not filed"))
		self.assertEqual(self.cell(data, OWN_PAN, OWN_GSTIN, self.p2)["status"], "amber")
		other = self.cell(data, OTHER_PAN, OTHER_GSTIN, self.p1)
		self.assertEqual((other["status"], other["red"]), ("red", 1))
		old = self.cell(data, OTHER_PAN, OTHER_GSTIN, self.p2)
		self.assertEqual((old["status"], old["red"], old["gstr1"]), ("red", 1, None))
		self.assertNotIn("areas", old)
		none = self.cell(data, OWN_PAN, OWN_GSTIN, periods.shift(self.latest, -3))
		self.assertEqual((none["status"], none["gstr1"], none["gstr3b"]), ("none", None, None))

	def test_grid_cells_carry_reversals_due(self):
		"""M12 final review, minors: a cell carries the reversals due its site sent (None from an older site or with no
		row)."""
		self._sync({"entity": OWN_PAN, "summary": [_summary(OWN_GSTIN, self.p1, reversals_due=3, areas={})],
					"chain": [], "truncated": False})  # fmt: skip
		data = group.grid()
		self.assertEqual(self.cell(data, OWN_PAN, OWN_GSTIN, self.p1)["reversals_due"], 3)
		self.assertIsNone(self.cell(data, OTHER_PAN, OTHER_GSTIN, self.p2)["reversals_due"])
		self.assertIsNone(self.cell(data, OWN_PAN, OWN_GSTIN, periods.shift(self.latest, -3))["reversals_due"])

	def test_a_stored_area_without_a_count_reads_as_zero(self):
		"""M12 final review, minors: the grid sums with .get(k, 0) (rows stored before the server refused a missing
		count)."""
		name = frappe.db.get_value(gst_sync.SUMMARY, {"entity": OWN_PAN, "period": self.p1})
		data = frappe.parse_json(frappe.db.get_value(gst_sync.SUMMARY, name, "data"))
		data["areas"]["sales"] = {"red": 2}
		frappe.db.set_value(gst_sync.SUMMARY, name, "data", frappe.as_json(data))
		cell = self.cell(group.grid(), OWN_PAN, OWN_GSTIN, self.p1)
		self.assertEqual(cell["red"], 3)

	def test_a_stored_area_the_server_does_not_know_is_not_counted(self):
		"""Owner, 2026-12-12: a row stored before an area was retired may still carry it: the grid and the company ×
		area table read past it. TDS / TCS ("tdstcs") is an area again since 2026-12-13 and counts."""
		name = frappe.db.get_value(gst_sync.SUMMARY, {"entity": OWN_PAN, "period": self.p2})
		data = frappe.parse_json(frappe.db.get_value(gst_sync.SUMMARY, name, "data"))
		data["areas"]["retired"] = {"red": 4, "amber": 0, "explained": 0}
		frappe.db.set_value(gst_sync.SUMMARY, name, "data", frappe.as_json(data))
		cell = self.cell(group.grid(), OWN_PAN, OWN_GSTIN, self.p2)
		self.assertEqual((cell["status"], cell["red"], cell["amber"]), ("amber", 0, 2))
		self.assertNotIn("retired", cell["areas"])
		own = next(c for c in group.areas()["companies"] if c["pan"] == OWN_PAN)
		self.assertNotIn("retired", own["cells"])
		data["areas"]["tdstcs"] = {"red": 4, "amber": 0, "explained": 0}
		frappe.db.set_value(gst_sync.SUMMARY, name, "data", frappe.as_json(data))
		cell = self.cell(group.grid(), OWN_PAN, OWN_GSTIN, self.p2)
		self.assertEqual((cell["status"], cell["red"], cell["areas"]["tdstcs"]["red"]), ("red", 4, 4))
		own = next(c for c in group.areas()["companies"] if c["pan"] == OWN_PAN)
		self.assertIn("tdstcs", own["cells"])

	def test_grid_of_one_area(self):
		sales = group.grid(area="sales")
		cell = self.cell(sales, OWN_PAN, OWN_GSTIN, self.p1)
		self.assertEqual((cell["status"], cell["red"], cell["amber"]), ("red", 2, 0))
		self.assertEqual(self.cell(sales, OWN_PAN, OWN_GSTIN, self.p2)["status"], "ok")  # nothing of sales that month
		old = self.cell(sales, OTHER_PAN, OTHER_GSTIN, self.p2)
		self.assertEqual((old["status"], old["red"]), ("none", 0))  # an older site cannot tell sales apart
		itc = self.cell(group.grid(area="itc"), OTHER_PAN, OTHER_GSTIN, self.p2)
		self.assertEqual((itc["status"], itc["red"]), ("red", 1))  # its counts are ITC claims'
		liability = self.cell(group.grid(area="liability"), OWN_PAN, OWN_GSTIN, self.p2)
		self.assertEqual((liability["status"], liability["amber"]), ("amber", 2))
		data = self.cell(group.grid(area="data"), OWN_PAN, OWN_GSTIN, self.p1)
		self.assertEqual((data["status"], data["red"]), ("missing", 1))
		with self.assertRaises(frappe.ValidationError):
			group.grid(area="bogus")

	def test_areas_by_company_over_twelve_months(self):
		data = group.areas()
		self.assertEqual(data["areas"], list(gst_sync.AREAS))
		own = next(c for c in data["companies"] if c["pan"] == OWN_PAN)
		self.assertEqual(own["name"], frappe.db.get_value(ENTITY, OWN_PAN, "company_name"))
		self.assertEqual(set(own["cells"]), set(gst_sync.AREAS))
		zero = {"red": 0, "amber": 0, "explained": 0, "periods_red": 0}
		self.assertEqual(own["cells"]["sales"], {"red": 3, "amber": 0, "explained": 0, "periods_red": 1})  # 2 GSTINs
		self.assertEqual(own["cells"]["liability"], {**zero, "amber": 2})
		self.assertEqual(own["cells"]["data"], {**zero, "red": 1, "periods_red": 1})
		self.assertEqual(own["cells"]["jobwork"], zero)
		other = next(c for c in data["companies"] if c["pan"] == OTHER_PAN)
		self.assertEqual((other["name"], other["site_url"]), ("Other Co", "https://other.example.com"))
		self.assertEqual(other["cells"]["reversal"], {"red": 1, "amber": 0, "explained": 1, "periods_red": 1})
		self.assertEqual(other["cells"]["itc"], {"red": 1, "amber": 0, "explained": 2, "periods_red": 1})

	def test_areas_need_a_role(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				group.areas()
		finally:
			frappe.set_user("Administrator")
