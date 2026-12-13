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

	def test_an_object_without_its_figures_is_not_zero(self):
		"""Fresh review 2026-12-13: only what is positively a figure is read. An object without the table's taxable value
		(txval) or without any head of tax is not a nil figure: it cannot be read (else a red L15 for the books' whole
		figure)."""
		bad = copy.deepcopy(AUTOPOP)
		liabitc = bad["data"]["r3bautopop"]["liabitc"]
		liabitc["sup_details"]["osup_3_1a"] = {"subtotal": {"rt": 18}}
		liabitc["sup_details"]["osup_3_1b"] = {"subtotal": {"iamt": 0}}  # tax, but no taxable value
		liabitc["sup_details"]["osup_3_1c"] = {"subtotal": {}}
		liabitc["eco_dtls"]["eco_reg_sup"] = {"subtotal": {"iamt": 0}}
		liabitc["elgitc"]["itc4a5"] = {"subtotal": {"txval": 0}}  # no head of tax
		liabitc["elgitc"]["itc4a1"] = {}
		parsed = autoliab.parse(bad)
		for table in ("3.1a", "3.1b", "3.1c", "3.1.1", "4A5", "4A1"):
			self.assertIsNone(parsed[table], table)
		self.assertEqual(parsed["3.1d"]["taxable"], 0)  # the others as they are
		self.assertEqual(parsed["4A3"], {"igst": 0, "cgst": 0, "sgst": 0, "cess": 0})

	def test_3_2_is_read_only_from_its_rows(self):
		"""3.2 is by place of supply: a totals object without rows (under "subtotal") is not nil unless its figures are
		all there and zero; rows under "det" beside the totals are read; a category left out, or a row that is not an
		object, cannot be read."""

		def with_32(**categories):
			raw = copy.deepcopy(AUTOPOP)
			inter = raw["data"]["r3bautopop"]["liabitc"]["inter_sup"]
			inter.update(categories)
			for key, value in categories.items():
				if value is None:
					inter.pop(key)
			return autoliab.parse(raw)["3.2"]

		self.assertIsNone(with_32(osup_unreg_3_2={"subtotal": {"txval": 500, "iamt": 90}}))
		self.assertEqual(with_32(osup_unreg_3_2={"subtotal": {"txval": 0, "iamt": 0}}),
						 {"unreg": [], "comp": [], "uin": []})  # fmt: skip
		self.assertEqual(
			with_32(osup_unreg_3_2={"subtotal": {"txval": 500, "iamt": 90}, "det": [{"pos": "27", "txval": 500, "iamt": 90}]}),
			{"unreg": [{"pos": "27", "taxable": 500, "igst": 90}], "comp": [], "uin": []},
		)
		self.assertIsNone(with_32(osup_uin_3_2=None))
		self.assertIsNone(with_32(osup_comp_3_2={"subtotal": ["27"]}))
		self.assertIsNone(with_32(osup_comp_3_2={"subtotal": [{"pos": "27"}]}))  # a row without its figures

	def test_retsum_keys_absent_are_not_nil(self):
		"""RETSUM's rule that GSTN leaves empty sections out of a filed return (B4) is not AUTOLIAB's: in the RETSUM-like
		shape a table whose section or line is absent cannot be read, never nil."""
		raw = copy.deepcopy(RETSUM_LIKE)  # no eco_dtls: 3.1.1 is not in it
		parsed = autoliab.parse(raw)
		self.assertEqual(parsed["shape"], "retsum")
		self.assertIsNone(parsed["3.1.1"])
		raw["data"]["sup_details"].pop("osup_zero")
		raw["data"].pop("inter_sup")
		raw["data"]["itc_elg"]["itc_avl"] = [r for r in raw["data"]["itc_elg"]["itc_avl"] if r["ty"] != "ISD"]
		parsed = autoliab.parse(raw)
		for table in ("3.1b", "3.2", "4A4"):
			self.assertIsNone(parsed[table], table)
		self.assertEqual(parsed["3.1a"]["cgst"], 9)
		self.assertEqual(parsed["4A5"]["cgst"], 9)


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

	def test_issue_compares_the_answer_kept_with_the_books_now(self):
		"""Fresh review 2026-12-13: L15 compares GSTN's answer as kept with the books as they are now, the GSTR-3B page's
		own comparison, not the books on the day the answer came (the issue and the page never disagree)."""
		self.sale(posting_date=NOV)
		self.claim()
		self.keep(AUTOPOP)  # ties when kept
		self.assertEqual(self.found("L15"), [])
		self.sale(posting_date=NOV)  # the books move after: 200 / 18 / 18
		[l15] = self.found("L15")
		page = gstr3b.prepare(COMPANY_GSTIN, PERIOD)["gstn"]["tables"]["3.1a"]
		self.assertEqual((l15["amounts"]["cgst"], page["difference"]["cgst"]), (-9, -9))

	def gstr1_record(self, filed=None, rows=(), status="Ties", tables=()):
		"""The period's GSTR-1 record as gstr1.compute keeps it once the filed return is downloaded."""
		from accounts_intelligence.gst.sales import gstr1

		frappe.db.delete(gstr1.DOCTYPE, {"gstin": COMPANY_GSTIN, "return_type": gstr1.RETURN_TYPE, "period": PERIOD})
		frappe.get_doc({
			"doctype": gstr1.DOCTYPE, "gstin": COMPANY_GSTIN, "return_type": gstr1.RETURN_TYPE, "period": PERIOD,
			"status": status, "filed": frappe.as_json(filed) if filed else None, "tables": frappe.as_json(list(tables)),
			"rows": frappe.as_json({"rows": list(rows), "truncated": False, "total": len(rows)}),
		}).insert(ignore_permissions=True)  # fmt: skip

	def answer_31a(self, taxable, tax):
		raw = copy.deepcopy(AUTOPOP)
		raw["data"]["r3bautopop"]["liabitc"]["sup_details"]["osup_3_1a"] = {"subtotal": heads(taxable, cgst=tax, sgst=tax)}
		return raw

	def test_gstr1_amendments_that_are_the_difference_say_so_amber(self):
		"""GSTN adds the net amendments of earlier periods' documents in GSTR-1 to 3.1(a); the books have them in their
		own periods. When the period's filed GSTR-1 (downloaded) carries them and they are the whole difference, L15 says
		so and is amber: nothing is to be corrected through GSTR-1A."""
		self.sale(posting_date=NOV)  # books 3.1(a): 100 / 9 / 9
		self.claim()
		amendments = {"taxable": 50, "igst": 0, "cgst": 4.5, "sgst": 4.5, "cess": 0}
		self.gstr1_record(filed={"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0, "amendments": amendments})
		self.keep(self.answer_31a(150, 13.5))
		[l15] = self.found("L15")
		self.assertEqual(l15["severity"], "amber")
		self.assertIn("amendments", l15["message"])
		self.assertIn("explained", l15["message"])

	def test_gstr1_amendments_that_are_part_of_the_difference_are_named_and_l15_stays_red(self):
		self.sale(posting_date=NOV)
		self.claim()
		amendments = {"taxable": 20, "igst": 0, "cgst": 1.8, "sgst": 1.8, "cess": 0}
		self.gstr1_record(filed={"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0, "amendments": amendments})
		self.keep(self.answer_31a(150, 13.5))
		[l15] = self.found("L15")
		self.assertEqual(l15["severity"], "red")
		self.assertIn("amendments", l15["message"])
		self.assertNotIn("explained", l15["message"])

	def test_advances_filed_apart_from_the_books_are_named(self):
		self.sale(posting_date=NOV)
		self.claim()
		advance = {"taxable": 50, "igst": 0, "cgst": 4.5, "sgst": 4.5, "cess": 0}
		self.gstr1_record(
			filed={"taxable": 150, "igst": 0, "cgst": 13.5, "sgst": 13.5, "cess": 0},
			tables=[{"key": "11A", "state": "differs", "filed": advance, "books": dict.fromkeys(advance, 0),
					 "difference": advance}],
		)  # fmt: skip
		self.keep(self.answer_31a(150, 13.5))
		[l15] = self.found("L15")
		self.assertIn("advances", l15["message"])

	def s1_row(self, subcategory, number="S-9"):
		zero = dict.fromkeys(("taxable", "igst", "cgst", "sgst", "cess"), 0)
		return {"subcategory": subcategory, "key": number, "document_number": number, "document_date": NOV,
				"customer_gstin": None, "customer_name": "C", "match_status": "Missing in GSTR-1", "differences": "",
				"books": {**zero, "taxable": 100, "cgst": 9, "sgst": 9}, "filed": zero, "doctype": None, "name": None}  # fmt: skip

	def test_a_gstr1_difference_raised_as_s1_is_not_raised_red_again(self):
		"""The books against GSTR-1 as filed is S1's, document by document: the same difference of the same period seen
		again in a table GSTN fills from GSTR-1 is amber and points to S1, not a second red."""
		from accounts_intelligence.gst import issues

		self.sale(posting_date=NOV)
		self.sale(posting_date=NOV)  # books 200 / 18 / 18; GSTN's (GSTR-1): 100 / 9 / 9
		self.claim()
		self.gstr1_record(filed={"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0}, status="Differs",
						  rows=[self.s1_row("B2B Regular")])  # fmt: skip
		self.keep(AUTOPOP)
		[l15] = self.found("L15")
		self.assertEqual((l15["severity"], l15["table"]), ("amber", "3.1a"))
		self.assertIn("see S1", l15["message"])
		self.assertTrue([i for i in issues.items(COMPANY_GSTIN) if i["code"] == "S1" and i["period"] == PERIOD])

	def test_an_s1_of_another_table_leaves_l15_red(self):
		self.sale(posting_date=NOV)
		self.sale(posting_date=NOV)
		self.claim()
		self.gstr1_record(filed={"taxable": 100, "igst": 0, "cgst": 9, "sgst": 9, "cess": 0}, status="Differs",
						  rows=[self.s1_row("Export With Payment of Tax")])  # fmt: skip
		self.keep(AUTOPOP)
		[l15] = self.found("L15")
		self.assertEqual(l15["severity"], "red")
		self.assertNotIn("see S1", l15["message"])

	def test_a_figure_not_read_raises_no_l15(self):
		self.sale(posting_date=NOV)
		bad = copy.deepcopy(AUTOPOP)
		bad["data"]["r3bautopop"]["liabitc"]["sup_details"]["osup_3_1a"] = {"subtotal": {"rt": 18}}
		self.keep(bad)
		result = autoliab.comparison(COMPANY_GSTIN, PERIOD)
		self.assertEqual(result["tables"]["3.1a"]["state"], "unreadable")
		self.assertEqual(self.found("L15"), [])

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
