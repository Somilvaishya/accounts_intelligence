"""Tests for the GST stream to the group server: what a company site sends (summary per GSTIN and period, and
its bills from group companies), how the server stores it, and the group pages' data."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.auth import keys
from accounts_intelligence.auth.server import Rejected
from accounts_intelligence.gst import group, gst_sync, register
from accounts_intelligence.sync import ENTITY
from accounts_intelligence.sync import server as sync_server
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period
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

	def test_nothing_sent_when_control_off(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		sent = []
		gst_sync.send(None, {}, {gst.site_company(): OWN_PAN}, PARTIES, lambda s, **d: sent.append(d) or [])
		self.assertEqual(sent, [])


class TestStore(GSTTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		_reset_settings(row_status="Active", row_key=keys.generate_keypair()[1])
		for doctype in (ENTITY, gst_sync.SUMMARY, gst_sync.CHAIN, "Accounts Intelligence Transaction"):
			frappe.db.delete(doctype)
		_register_other_company()
		sync_server.config_handler(_request({"companies": [{"company": "Alpha", "pan": OWN_PAN}]}))

	def _sync(self, data):
		return sync_server.sync_handler(_request({"gst": data}, row_name=_row().name))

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
