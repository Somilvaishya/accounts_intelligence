"""Tests for the reader of a filed GSTR-3B in GSTN's JSON shape (RETSUM): every table, each on its own; a table it
cannot read is None (unreadable), never zero, and does not spoil the others."""

import json
import os

from frappe.tests import UnitTestCase

from accounts_intelligence.gst import tieout
from accounts_intelligence.gst.liability import retsum

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "gstr3b")
TABLES = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "4", "5", "5.1", "6.1")


def fixture(name):
	with open(os.path.join(FIXTURES, name)) as f:
		return json.load(f)


def heads(igst=0, cgst=0, sgst=0, cess=0):
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class TestRetsum(UnitTestCase):
	def test_full_return_every_table(self):
		raw = fixture("full.json")
		parsed = retsum.parse(raw)
		self.assertEqual(set(parsed), set(TABLES))
		self.assertEqual(parsed["3.1a"], {"taxable": 10000, **heads(180, 810, 810)})
		self.assertEqual(parsed["3.1b"], {"taxable": 5000, **heads()})
		self.assertEqual(parsed["3.1c"], {"taxable": 200, **heads()})
		self.assertEqual(parsed["3.1d"], {"taxable": 1000, **heads(0, 90, 90)})
		self.assertEqual(parsed["3.1e"], {"taxable": 50, **heads()})
		self.assertEqual(parsed["3.1.1"], {"i": {"taxable": 0, **heads()}, "ii": {"taxable": 300, **heads()}})
		self.assertEqual(parsed["3.2"], {"unreg": [{"pos": "27", "taxable": 1000, "igst": 180}], "comp": [], "uin": []})
		self.assertEqual(parsed["4"], tieout.parse_filed(raw))
		self.assertEqual(parsed["5"], {"gst": {"inter": 0, "intra": 400}, "nongst": {"inter": 0, "intra": 25}})
		self.assertEqual(parsed["5.1"], {"interest": heads(0, 12.5, 12.5), "late_fee": heads(0, 125, 125)})
		self.assertEqual(
			parsed["6.1"],
			{
				"liability": {"other": heads(180, 810, 810), "rcm": heads(0, 90, 90)},
				"cash": {"tax": heads(80, 310, 310), "interest": heads(0, 12.5, 12.5), "late_fee": heads(0, 125, 125)},
				"itc": {"igst": heads(100), "cgst": heads(0, 590), "sgst": heads(0, 0, 590), "cess": heads()},
			},
		)

	def test_return_without_5_1_and_6_1(self):
		parsed = retsum.parse(fixture("no_payment.json"))
		self.assertIsNone(parsed["5.1"])
		self.assertIsNone(parsed["6.1"])
		for table in ("3.1a", "3.1.1", "3.2", "4", "5"):
			self.assertIsNotNone(parsed[table], table)

	def test_unexpected_type_in_3_2_spoils_3_2_only(self):
		parsed = retsum.parse(fixture("bad_3_2.json"))
		self.assertIsNone(parsed["3.2"])
		for table in TABLES:
			if table != "3.2":
				self.assertIsNotNone(parsed[table], table)

	def test_text_and_garbage(self):
		raw = fixture("full.json")
		self.assertEqual(retsum.parse(json.dumps(raw)), retsum.parse(raw))
		self.assertEqual(retsum.parse("not json"), dict.fromkeys(TABLES))
		self.assertEqual(retsum.parse(None), dict.fromkeys(TABLES))
		self.assertEqual(retsum.parse({"error": "no data"}), dict.fromkeys(TABLES))

	def test_a_figure_that_is_not_a_number_spoils_its_table(self):
		raw = fixture("full.json")
		raw["data"]["sup_details"]["osup_det"]["camt"] = "n/a"
		raw["data"]["tx_pmt"]["pdcash"][0]["cpd"] = [1]
		parsed = retsum.parse(raw)
		self.assertIsNone(parsed["3.1a"])
		self.assertIsNone(parsed["6.1"])
		self.assertIsNotNone(parsed["3.1b"])
		self.assertEqual(parsed["3.1d"]["cgst"], 90)

	def test_6_1_needs_liability_cash_and_credit(self):
		for drop in ("tx_py", "pdcash", "pditc"):
			raw = fixture("full.json")
			raw["data"]["tx_pmt"].pop(drop)
			self.assertIsNone(retsum.parse(raw)["6.1"], drop)
		raw = fixture("full.json")
		raw["data"]["tx_pmt"]["tx_py"][0]["trans_typ"] = 39999  # a liability of a kind not known here
		self.assertIsNone(retsum.parse(raw)["6.1"])

	def test_6_1_flat_heads_string_types_and_list_of_credit_rows(self):
		raw = fixture("full.json")
		pay = raw["data"]["tx_pmt"]
		pay["tx_py"] = [
			{"trans_typ": "30002", "iamt": 180, "camt": 810, "samt": 810, "csamt": 0},
			{"trans_typ": "30003", "iamt": 0, "camt": 90, "samt": 90, "csamt": 0},
		]
		pay["pditc"] = [{**pay["pditc"], "c_pdc": 500, "s_pds": 500}, {"trans_typ": 30002, "c_pdc": 90, "s_pds": 90}]
		parsed = retsum.parse(raw)["6.1"]
		self.assertEqual(parsed["liability"]["other"], heads(180, 810, 810))
		self.assertEqual(parsed["itc"]["cgst"], heads(0, 590))

	def test_6_1_credit_keys_name_the_liability_head_then_the_credit(self):
		"""GSTN's pditc key is <tax paid>_pd<credit used>: i_pdc is IGST paid with CGST credit, c_pdi CGST paid with IGST
		credit. 6.1's itc is {credit head: {head of the tax it paid}}."""
		paid_with = {
			"i_pdi": ("igst", "igst"), "i_pdc": ("cgst", "igst"), "i_pds": ("sgst", "igst"),
			"c_pdi": ("igst", "cgst"), "c_pdc": ("cgst", "cgst"),
			"s_pdi": ("igst", "sgst"), "s_pds": ("sgst", "sgst"),
			"cs_pdcs": ("cess", "cess"),
		}  # fmt: skip
		for key, (credit, tax) in paid_with.items():
			raw = fixture("full.json")
			raw["data"]["tx_pmt"]["pditc"] = {"trans_typ": 30002, key: 7}
			itc = retsum.parse(raw)["6.1"]["itc"]
			expected = {head: heads() for head in ("igst", "cgst", "sgst", "cess")}
			expected[credit][tax] = 7
			self.assertEqual(itc, expected, key)

	def test_6_1_delhi_october_2026_as_filed(self):
		"""The owner's Delhi GSTR-3B of October 2026: IGST credit paid IGST 18,16,727 and CGST 4,24,639; CGST credit paid
		CGST 4,81,774; SGST credit paid SGST 9,06,413 (not "CGST credit paid IGST 4,24,639")."""
		parsed = retsum.parse(fixture("delhi_oct_2026.json"))["6.1"]
		self.assertEqual(
			parsed["itc"],
			{"igst": heads(1816727, 424639), "cgst": heads(0, 481774), "sgst": heads(0, 0, 906413), "cess": heads()},
		)
		self.assertEqual(parsed["liability"]["other"], heads(1816727, 906413, 906413))
		self.assertEqual(parsed["cash"]["tax"], heads())

	def test_absent_lines_of_a_present_section_are_zero(self):
		raw = fixture("full.json")
		raw["data"]["sup_details"].pop("osup_nongst")
		raw["data"]["inter_sup"] = {"unreg_details": [{"pos": "27", "txval": 1000, "iamt": 180}]}
		parsed = retsum.parse(raw)
		self.assertEqual(parsed["3.1e"], {"taxable": 0, **heads()})
		self.assertEqual(parsed["3.2"]["comp"], [])

	def test_absent_section_of_a_readable_return_is_nil(self):
		"""B4 / P2-3: GSTN leaves an empty section out of RETSUM, so 3.1.1, 3.2 or 5 absent from a return whose 3.1
		(sup_details) is there is nil (Delhi Oct 2026 has no eco_dtls and no inward_sup), never unreadable."""
		raw = fixture("delhi_oct_2026.json")
		for section in ("eco_dtls", "inward_sup", "inter_sup"):
			raw["data"].pop(section)
		parsed = retsum.parse(raw)
		self.assertEqual(parsed["3.1.1"], {"i": {"taxable": 0, **heads()}, "ii": {"taxable": 0, **heads()}})
		self.assertEqual(parsed["5"], {"gst": {"inter": 0, "intra": 0}, "nongst": {"inter": 0, "intra": 0}})
		self.assertEqual(parsed["3.2"], {"unreg": [], "comp": [], "uin": []})
		self.assertEqual(parsed["3.1a"], {"taxable": 20164183.34, **heads(1816727, 906413, 906413)})
		self.assertIsNotNone(parsed["4"])
		self.assertEqual(parsed["6.1"]["itc"]["igst"], heads(1816727, 424639))

	def test_a_return_without_3_1_reads_no_table_of_supplies_as_nil(self):
		"""Fresh review 2026-12-13: 3.1 (sup_details) is in every GSTR-3B filed on the portal, so a payload without it is
		not the whole return (a partial RETSUM): 3.1 cannot be read, and 3.1.1, 3.2 and 5 are not nil either (absent is
		nil only beside a 3.1). A false nil 3.1 would raise a red L1 for every supply in the books."""
		raw = fixture("delhi_oct_2026.json")
		for section in ("sup_details", "eco_dtls", "inward_sup", "inter_sup"):
			raw["data"].pop(section)
		parsed = retsum.parse(raw)
		for table in ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "5"):
			self.assertIsNone(parsed[table], table)
		self.assertIsNotNone(parsed["4"])
		self.assertEqual(parsed["6.1"]["itc"]["igst"], heads(1816727, 424639))  # what is there is still read

	def test_payment_alone_reads_no_table_of_supplies_as_nil(self):
		"""A payload holding only 6.1 (tx_pmt) is readable for 6.1 alone: nothing else is nil."""
		raw = fixture("delhi_oct_2026.json")
		parsed = retsum.parse({"data": {"tx_pmt": raw["data"]["tx_pmt"]}})
		for table in ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "5", "5.1"):
			self.assertIsNone(parsed[table], table)
		self.assertIsNotNone(parsed["6.1"])

	def test_present_section_holding_non_numbers_stays_unreadable(self):
		raw = fixture("delhi_oct_2026.json")
		raw["data"]["eco_dtls"]["eco_sup"]["iamt"] = "n/a"
		raw["data"]["inward_sup"] = "nil"  # there, and not an object
		parsed = retsum.parse(raw)
		self.assertIsNone(parsed["3.1.1"])
		self.assertIsNone(parsed["5"])

	def test_5_1_and_6_1_absent_stay_unreadable_and_nothing_readable_is_all_none(self):
		"""5.1 / 6.1 keys are not in India Compliance's code (typed by hand when not read): absent is not nil. A payload
		with no known section at all is not a return."""
		raw = fixture("delhi_oct_2026.json")
		raw["data"].pop("intr_ltfee")
		raw["data"].pop("tx_pmt")
		parsed = retsum.parse(raw)
		self.assertIsNone(parsed["5.1"])
		self.assertIsNone(parsed["6.1"])
		self.assertEqual(retsum.parse({"status_cd": "1", "data": {"gstin": "07AAQCA8719H1ZB"}}), dict.fromkeys(TABLES))

	def test_merge_hand_tables(self):
		parsed = retsum.parse(fixture("no_payment.json"))
		hand = {"5.1": {"interest": heads(0, 1, 1), "late_fee": heads()}}
		merged = retsum.with_hand(parsed, hand)
		self.assertEqual(merged["5.1"], {"interest": heads(0, 1, 1), "late_fee": heads()})
		self.assertIsNone(merged["6.1"])
		self.assertIsNone(parsed["5.1"])  # not changed in place

	def test_table_4_typed_by_hand_alone_leaves_the_other_tables_unreadable(self):
		"""What a Table 4 typed by hand stores (tieout.to_gstn: itc_elg alone) is not a return from the portal: its other
		tables are not nil, they are not had."""
		parsed = retsum.parse(tieout.to_gstn({"4A": {"OTH": heads(10)}, "4B": {}}))
		self.assertEqual(parsed["4"]["4A"]["OTH"], heads(10))
		for table in TABLES:
			if table != "4":
				self.assertIsNone(parsed[table], table)
