"""Tests for GSTN's auto-populated GSTR-3B (AUTOLIAB, India Compliance's GSTR3bAPI.get_itc_liab_data) of the open period
(P1-6): fetched with the pull behind its setting and a valid session (a fake answer here: never the portal), kept on the
period's GSTR-3B record as received, read in the shapes known (RETSUM-like and GSTN's auto-population keys; anything
else cannot be read, never zero), and compared table by table with the books' GSTR-3B: a liability gap is L15 (correct
it through GSTR-1A before filing), an ITC gap L16 (GSTR-2B against the books)."""

import copy
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import breakup, pull
from accounts_intelligence.gst.liability import autoliab, gstr3b
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import NOV, PERIOD, LiabilityCase

RETURNS = "india_compliance.gst_india.api_classes.taxpayer_returns"


def heads(txval=None, igst=0, cgst=0, sgst=0, cess=0):
	out = {"iamt": igst, "camt": cgst, "samt": sgst, "csamt": cess}
	if txval is not None:
		out["txval"] = txval
	return out


# the auto-population keys (r3bautopop / liabitc / elgitc, each figure under "subtotal")
AUTOPOP = {
	"status_cd": "1",
	"data": {
		"r3bautopop": {
			"liabitc": {
				"gstin": COMPANY_GSTIN,
				"ret_period": PERIOD,
				"sup_details": {
					"osup_3_1a": {"subtotal": heads(100, cgst=9, sgst=9)},
					"osup_3_1b": {"subtotal": heads(0)},
					"osup_3_1c": {"subtotal": {"txval": 0}},
					"isup_3_1d": {"subtotal": heads(0)},
					"osup_3_1e": {"subtotal": {"txval": 0}},
				},
				"eco_dtls": {"eco_sup": {"subtotal": heads(0)}, "eco_reg_sup": {"subtotal": {"txval": 0}}},
				"inter_sup": {"osup_unreg_3_2": {"subtotal": []}, "osup_comp_3_2": {"subtotal": []},
							  "osup_uin_3_2": {"subtotal": []}},  # fmt: skip
				"elgitc": {
					"itc4a1": {"subtotal": heads()},
					"itc4a3": {"subtotal": heads()},
					"itc4a4": {"subtotal": heads()},
					"itc4a5": {"subtotal": heads(cgst=9, sgst=9)},
				},
			}
		}
	},
}

# the same figures in RETSUM's own keys
RETSUM_LIKE = {
	"status_cd": "1",
	"data": {
		"gstin": COMPANY_GSTIN,
		"ret_period": PERIOD,
		"sup_details": {"osup_det": heads(100, cgst=9, sgst=9), "osup_zero": heads(0), "osup_nil_exmp": {"txval": 0},
						"isup_rev": heads(0), "osup_nongst": {"txval": 0}},  # fmt: skip
		"inter_sup": {"unreg_details": [], "comp_details": [], "uin_details": []},
		"itc_elg": {"itc_avl": [{"ty": ty, **heads(cgst=9 if ty == "OTH" else 0, sgst=9 if ty == "OTH" else 0)}
								for ty in ("IMPG", "IMPS", "ISRC", "ISD", "OTH")]},  # fmt: skip
	},
}


class TestAutoliabParse(LiabilityCase):
	def test_both_known_shapes_read_alike(self):
		for raw in (AUTOPOP, RETSUM_LIKE):
			parsed = autoliab.parse(raw)
			self.assertEqual(parsed["3.1a"], {"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
			self.assertEqual(parsed["3.1c"]["taxable"], 0)
			self.assertEqual(parsed["3.2"], {"unreg": [], "comp": [], "uin": []})
			self.assertEqual(parsed["4A5"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
			self.assertIn(parsed["shape"], ("autopop", "retsum"))

	def test_anything_else_cannot_be_read_never_zero(self):
		for raw in (None, "not json", {"status_cd": "0", "error": {"message": "not generated"}}, {}):
			parsed = autoliab.parse(raw)
			self.assertIsNone(parsed["shape"])
			for table in autoliab.TABLES:
				self.assertIsNone(parsed[table], table)
		bad = copy.deepcopy(AUTOPOP)
		bad["data"]["r3bautopop"]["liabitc"]["sup_details"]["osup_3_1a"]["subtotal"]["camt"] = "n/a"
		parsed = autoliab.parse(bad)
		self.assertIsNone(parsed["3.1a"])
		self.assertIsNotNone(parsed["3.1b"])


class TestAutoliabPull(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(gst.SETTINGS, {"gst_pull_enabled": 1, "gst_download_gstr1": 0})
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("Accounts Intelligence GSTIN Status")

	def session(self):
		frappe.get_doc(
			{"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			 "parentfield": "credentials", "company": COMPANY, "gstin": COMPANY_GSTIN, "service": "Returns",
			 "username": "test", "auth_token": "token", "session_expiry": add_to_date(now_datetime(), hours=3)}
		).db_insert()  # fmt: skip

	def run_pull(self, answer=AUTOPOP, today="2026-12-13"):
		with (
			patch(f"{RETURNS}.GSTR3bAPI") as api,
			patch("india_compliance.gst_india.utils.gstr_2.download_ims_invoices"),
			patch("india_compliance.gst_india.utils.gstr_2.download_gstr_2b"),
			patch.object(pull, "_reconcile_ims"),
			patch.object(pull, "_reconcile_2b"),
			patch.object(pull, "_returns_check_due", return_value=False),
		):
			api.return_value.get_itc_liab_data.return_value = answer
			result = pull.pull(COMPANY_GSTIN, today=today)
		return api, result

	def stored(self, period=PERIOD):
		return frappe.db.get_value(gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, period),
								   ["autoliab", "autoliab_received", "autoliab_last_fetch"], as_dict=True)  # fmt: skip

	def test_open_period_fetched_with_a_session_and_kept_as_received(self):
		self.session()
		api, result = self.run_pull()
		api.assert_any_call(company_gstin=COMPANY_GSTIN, return_period=PERIOD)
		api.return_value.get_itc_liab_data.assert_called_once_with()
		self.assertIn(f"gstr3b auto-populated {PERIOD}", result["done"])
		record = self.stored()
		self.assertEqual(frappe.parse_json(record.autoliab), AUTOPOP)
		self.assertTrue(record.autoliab_received)

	def test_not_fetched_without_a_session_or_with_pulls_off_or_once_filed(self):
		api, _result = self.run_pull()
		api.return_value.get_itc_liab_data.assert_not_called()
		self.session()
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 0)
		with patch(f"{RETURNS}.GSTR3bAPI") as off:
			pull.scheduled_pull()
		off.return_value.get_itc_liab_data.assert_not_called()
		frappe.db.set_single_value(gst.SETTINGS, "gst_pull_enabled", 1)
		self.file_3b(PERIOD)
		api, _result = self.run_pull()
		self.assertNotIn(PERIOD, [c.kwargs.get("return_period") for c in api.call_args_list
								  if api.return_value.get_itc_liab_data.called])  # fmt: skip

	def test_not_asked_again_within_hours_and_an_error_keeps_what_was_had(self):
		self.session()
		self.run_pull()
		api, _result = self.run_pull()
		api.return_value.get_itc_liab_data.assert_not_called()
		frappe.db.set_value(gstr3b.DOCTYPE, gstr3b.name_of(COMPANY_GSTIN, PERIOD), "autoliab_last_fetch",
							add_to_date(now_datetime(), hours=-7))  # fmt: skip
		api, result = self.run_pull(answer={"error_type": "invalid_otp", "error": "x"})
		self.assertIn(f"gstr3b auto-populated {PERIOD}", result["errors"])
		self.assertEqual(frappe.parse_json(self.stored().autoliab), AUTOPOP)


class TestAutoliabCompare(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)

	def keep(self, answer, period=PERIOD):
		autoliab.store(COMPANY_GSTIN, period, answer)

	def found(self, code, period=PERIOD):
		return [i for i in autoliab.issues(COMPANY_GSTIN) if i["code"] == code and i["period"] == period]

	def claim(self):
		from india_compliance.gst_india.utils.tests import create_purchase_invoice

		bill = create_purchase_invoice(is_in_state=1, posting_date=NOV, set_posting_time=1)
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": PERIOD})
		return bill

	def test_books_as_gstn_ties_and_raises_nothing(self):
		self.sale(posting_date=NOV)
		self.claim()
		self.keep(AUTOPOP)
		result = autoliab.comparison(COMPANY_GSTIN, PERIOD)
		self.assertEqual((result["liability"], result["itc"]), ("ties", "ties"))
		self.assertEqual(result["tables"]["3.1a"]["state"], "ties")
		self.assertEqual(result["tables"]["4A5"]["gstn"]["cgst"], 9)
		self.assertEqual(self.found("L15") + self.found("L16"), [])

	def test_liability_gap_is_l15_correct_through_gstr_1a(self):
		self.sale(posting_date=NOV)
		self.sale(posting_date=NOV)  # books 3.1(a): 200 / 18 / 18; GSTN's (GSTR-1): 100 / 9 / 9
		self.claim()
		self.keep(AUTOPOP)
		result = autoliab.comparison(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["liability"], "differs")
		self.assertEqual(result["tables"]["3.1a"]["difference"]["cgst"], -9)  # GSTN − books
		[l15] = self.found("L15")
		self.assertEqual((l15["severity"], l15["area"], l15["table"]), ("red", "liability", "3.1a"))
		self.assertIn("GSTR-1A before filing GSTR-3B", l15["action"])
		self.assertIn("periods GSTN has locked; check the GSTN advisory", l15["action"])

	def test_itc_gap_is_l16_gstr_2b_against_the_books(self):
		self.sale(posting_date=NOV)
		self.keep(AUTOPOP)  # GSTR-2B gives 9 / 9 in 4(A)(5); nothing claimed in the books
		[l16] = self.found("L16")
		self.assertEqual((l16["severity"], l16["table"], l16["amounts"]["cgst"]), ("amber", "4A5", 9))
		self.assertIn("GSTR-2B", l16["message"])

	def test_unreadable_answer_is_not_known_not_a_gap(self):
		self.sale(posting_date=NOV)
		self.keep({"status_cd": "1", "data": {"something": "else"}})
		result = autoliab.comparison(COMPANY_GSTIN, PERIOD)
		self.assertEqual((result["liability"], result["itc"]), ("unreadable", "unreadable"))
		self.assertEqual(self.found("L15") + self.found("L16"), [])

	def test_prepare_shows_the_comparison_and_each_side_drills(self):
		self.sale(posting_date=NOV)
		self.sale(posting_date=NOV)
		self.keep(AUTOPOP)
		prepared = gstr3b.prepare(COMPANY_GSTIN, PERIOD)
		self.assertEqual(prepared["gstn"]["tables"]["3.1a"]["state"], "differs")
		marked = breakup.mark_prepare(prepared)
		drill = marked["gstn"]["tables"]["3.1a"]["drill"]["gstn"]
		opened = breakup.breakup(drill["figure"], drill["gstin"], drill["period"], extra=drill.get("extra"))
		self.assertEqual(opened["total"]["cgst"], 9)
		for h in ("igst", "cgst", "sgst", "cess"):
			self.assertAlmostEqual(opened["rows_total"][h] + sum(x["heads"].get(h, 0) for x in opened["reconcile"]),
								   opened["total"][h], places=2)  # fmt: skip

	def test_not_fetched_is_none_on_prepare(self):
		self.sale(posting_date=NOV)
		self.assertIsNone(gstr3b.prepare(COMPANY_GSTIN, PERIOD)["gstn"])
