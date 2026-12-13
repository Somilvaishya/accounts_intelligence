"""Tests for GSTR-3B Table 4 judged row by row (P2-2): 4(A)(1)-(4), 4(B)(1), 4(D)(1) and 4(D)(2) each with books, filed,
state and an issue code (L12), not only 4(C); 4(A)(1), 4(A)(4) and 4(D)(2) also against GSTR-2B (L13); 4(D)(1) against
the ECRS balance rebuilt from the returns (L14); every row's figures drill."""

import frappe
from frappe.utils import getdate

from accounts_intelligence.gst import breakup, tieout
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN
from accounts_intelligence.tests.test_gst_gstr3b import PERIOD, LiabilityCase

INWARD = "GST Inward Supply"
ROWS = ("4A1", "4A2", "4A3", "4A4", "4B1", "4D1", "4D2")


def H(cgst=0, sgst=0, igst=0, cess=0) -> dict:
	return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": cess}


class Table4RowsCase(LiabilityCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(INWARD, {"company_gstin": COMPANY_GSTIN})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		# rows of earlier tests of the class stay until its rollback: out of the books for this one
		frappe.db.sql("update `tabPurchase Invoice` set docstatus = 2 where company_gstin = %s", COMPANY_GSTIN)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus = 2 where company_gstin = %s
			and voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal')""",
			COMPANY_GSTIN,
		)

	def claimed_bill(self, blocked=False, period=PERIOD):
		"""A bill claimed in the return, posted in its month; blocked: a second item's tax blocked by section 17(5)."""
		from india_compliance.gst_india.utils.tests import append_item, create_purchase_invoice

		bill = create_purchase_invoice(is_in_state=1, posting_date=f"{period[2:]}-{period[:2]}-10", set_posting_time=1,
									   do_not_save=True)  # fmt: skip
		if blocked:
			append_item(bill, frappe._dict(doctype=bill.doctype, item_code="_Test Ineligible Service Item"))
		bill.insert()
		bill.submit()
		frappe.db.set_value("Purchase Invoice", bill.name, {"ai_itc_status": "Claimed", "ai_itc_claimed_in": period})
		if blocked:
			frappe.db.set_value("Purchase Invoice Item", bill.items[1].name, "is_ineligible_for_itc", 1)
		return bill

	def file(self, table4, period=PERIOD, inelg=None):
		"""Filed as the books (3.1 and the rest) with Table 4 as given ({4A: {row: heads}, 4B: ..., 4D: {RUL, OTH}})."""
		self.file_3b(period, filing_date=f"{period[2:]}-{int(period[:2]) % 12 + 1:02d}-15" if period[:2] != "12" else
					 f"{int(period[2:]) + 1}-01-15")  # fmt: skip
		data = self.filed_from_books(period)
		data["itc_elg"] = tieout.to_gstn(table4)["itc_elg"]
		back = {"igst": "iamt", "cgst": "camt", "sgst": "samt", "cess": "csamt"}
		data["itc_elg"]["itc_inelg"] = [{"ty": ty, **{back[h]: v for h, v in ((inelg or {}).get(ty) or H()).items()}}
										for ty in ("RUL", "OTH")]  # fmt: skip
		self.store(data, period)

	def downloaded_2b(self, period=PERIOD):
		frappe.get_doc({"doctype": "GSTR Import Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR2b",
						"return_period": period}).insert(ignore_permissions=True)  # fmt: skip

	def document(self, period=PERIOD, **kwargs):
		from india_compliance.gst_india.doctype.purchase_reconciliation_tool.test_purchase_reconciliation_tool import (
			create_gst_inward_supply,
		)

		args = {"company_gstin": COMPANY_GSTIN, "bill_no": frappe.generate_hash(length=6), "bill_date": getdate(),
				"is_downloaded_from_2b": 1, "return_period_2b": period, "sup_return_period": period,
				"itc_availability": "Yes", "link_doctype": None, "link_name": None}  # fmt: skip
		args.update(kwargs)
		return create_gst_inward_supply(**args)

	def items(self, code, period=PERIOD):
		return [i for i in self.found(code, period)]


class TestTable4Rows(Table4RowsCase):
	def test_every_row_ties_when_filed_as_the_books(self):
		bill = self.claimed_bill()
		self.file({"4A": {"OTH": H(9, 9)}})
		row = self.row()
		for table in ROWS:
			self.assertEqual(row["tables"][table]["state"], "ties", table)
			self.assertIn(table, gstr3b.TABLES)
			self.assertIn(table, gstr3b.LABELS)
		self.assertEqual(row["status"], "Ties")
		self.assertEqual(self.items("L12"), [])
		self.assertTrue(bill)

	def test_row_moved_with_4c_tying_is_l12_amber(self):
		"""4(A)(5) reported under 4(A)(3): net ITC 4(C) ties (no R13), the rows do not: L12, amber."""
		self.claimed_bill()
		self.file({"4A": {"OTH": H(4, 4), "ISRC": H(5, 5)}})
		row = self.row()
		self.assertEqual(row["tables"]["4C"]["state"], "ties")
		self.assertEqual(row["tables"]["4A3"]["state"], "differs")
		self.assertEqual(row["tables"]["4A3"]["difference"]["cgst"], 5)
		self.assertEqual(row["status"], "Differs")
		[l12] = self.items("L12")
		self.assertEqual((l12["severity"], l12["table"], l12["area"]), ("amber", "4A3", "liability"))
		self.assertIn("4(A)(3)", l12["message"])
		self.assertEqual(l12["amounts"]["cgst"], 5)

	def test_row_differing_with_4c_is_l12_red(self):
		self.claimed_bill()
		self.file({"4A": {"OTH": H(9, 9), "IMPG": H(igst=50)}})
		row = self.row()
		self.assertEqual(row["tables"]["4A1"]["state"], "differs")
		[l12] = self.items("L12")
		self.assertEqual((l12["severity"], l12["table"]), ("red", "4A1"))

	def test_4b1_books_are_the_permanent_reversals_booked_and_the_blocked_tax(self):
		"""Circular 170/02/2022: 4(A)(5) at the full tax and the section 17(5) part reversed in 4(B)(1) ties; netted off
		4(A)(5) instead, 4(B)(1) is short (L12 amber: 4(C) still ties)."""
		self.claimed_bill(blocked=True)
		self.file({"4A": {"OTH": H(18, 18)}, "4B": {"RUL": H(9, 9)}})
		row = self.row()
		self.assertEqual(row["tables"]["4B1"]["books"]["cgst"], 9)
		self.assertEqual(row["tables"]["4B1"]["state"], "ties")
		self.assertEqual(row["tables"]["4C"]["state"], "ties")
		frappe.db.delete(gstr3b.DOCTYPE)
		tieout.reopen(COMPANY_GSTIN, PERIOD)
		data = self.filed_from_books()
		data["itc_elg"] = tieout.to_gstn({"4A": {"OTH": H(9, 9)}})["itc_elg"]
		self.store(data)
		row = self.row()
		self.assertEqual(row["tables"]["4B1"]["state"], "differs")
		self.assertEqual(row["tables"]["4C"]["state"], "ties")
		[l12] = self.items("L12")
		self.assertEqual((l12["table"], l12["severity"]), ("4B1", "amber"))
		self.assertIn("Circular 170", l12["action"])

	def test_4b1_drill_names_the_blocked_bill_and_the_reversals_booked(self):
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		bill = self.claimed_bill(blocked=True)
		journal = create_itc_reversal_journal_entry(posting_date="2026-11-12", tax_amount=3, company_gstin=COMPANY_GSTIN,
													ineligibility_reason="As per rules 42 & 43 of CGST Rules")  # fmt: skip
		self.file({"4A": {"OTH": H(18, 18)}, "4B": {"RUL": H(12, 12)}})
		row = self.row()
		self.assertEqual(row["tables"]["4B1"]["books"]["cgst"], 12)
		self.assertEqual(row["tables"]["4B1"]["state"], "ties")
		[marked] = breakup.mark_gstr3b([row])
		result = breakup.breakup(**{k: v for k, v in marked["tables"]["4B1"]["drill"]["books"].items() if k != "figure"},
								 figure_key="3b.books")  # fmt: skip
		self.assertTrue(result["adds_up"], result["reconcile"])
		self.assertEqual({r["name"] for r in result["rows"]}, {bill.name, journal.name})
		self.assertEqual(result["total"]["cgst"], 12)
		for table in ROWS:
			drill = marked["tables"][table]["drill"]["filed"]
			opened = breakup.breakup(drill["figure"], drill["gstin"], drill["period"], extra=drill.get("extra"))
			self.assertEqual(opened["total"]["cgst"], row["tables"][table]["filed"]["cgst"], table)

	def test_4a1_and_4a4_against_gstr2b(self):
		"""4(A)(1) against GSTR-2B's import documents (IMPG, IMPGSEZ) and 4(A)(4) against its ISD documents: L13 (amber)."""
		self.claimed_bill()
		self.downloaded_2b()
		self.document(classification="IMPG", doc_type="Bill of Entry",
					  items=[{"taxable_value": 1000, "rate": 18, "igst": 180}])  # fmt: skip
		self.document(classification="ISD", doc_type="ISD Invoice", items=[{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9}])
		self.file({"4A": {"OTH": H(9, 9), "ISD": H(9, 9)}})
		row = self.row()
		t = row["tables"]
		self.assertEqual((t["4A1"]["gstr2b"]["igst"], t["4A1"]["gstr2b_state"]), (180, "differs"))
		self.assertEqual((t["4A4"]["gstr2b"]["cgst"], t["4A4"]["gstr2b_state"]), (9, "ties"))
		[l13] = self.items("L13")
		self.assertEqual((l13["table"], l13["severity"], l13["amounts"]["igst"]), ("4A1", "amber", -180))
		self.assertIn("GSTR-2B", l13["message"])

	def test_gstr2b_not_downloaded_is_not_known(self):
		self.claimed_bill()
		self.file({"4A": {"OTH": H(9, 9)}})
		t = self.row()["tables"]
		self.assertIsNone(t["4A1"]["gstr2b"])
		self.assertEqual(t["4A1"]["gstr2b_state"], "unreadable")
		self.assertEqual(self.items("L13"), [])

	def test_4d2_against_ineligible_documents_of_gstr2b(self):
		self.claimed_bill()
		self.downloaded_2b()
		self.document(itc_availability="No", reason_itc_unavailability="Return filed post annual cut-off",
					  classification="B2B", doc_type="Invoice",
					  items=[{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9}])  # fmt: skip
		self.file({"4A": {"OTH": H(9, 9)}}, inelg={"OTH": H(9, 9)})
		t = self.row()["tables"]
		self.assertEqual((t["4D2"]["gstr2b"]["cgst"], t["4D2"]["gstr2b_state"]), (9, "ties"))
		self.assertEqual(t["4D2"]["state"], "differs")  # the books (place of supply) have none: section 16(4)
		[l12] = self.items("L12")
		self.assertEqual((l12["table"], l12["severity"]), ("4D2", "amber"))

	def test_4d1_against_the_ecrs_balance_rebuilt_from_the_returns(self):
		"""4(D)(1) reclaims at most what 4(B)(2) reversed: the ECRS balance before the return plus its own 4(B)(2)."""
		self.claimed_bill(period="102026")
		self.file({"4A": {"OTH": H(9, 9)}, "4B": {"OTH": H(4, 4)}}, period="102026")
		self.claimed_bill()
		self.file({"4A": {"OTH": H(9, 9)}}, inelg={"RUL": H(6, 6)})
		t = self.row()["tables"]
		self.assertEqual(t["4D1"]["ecrs"]["available"]["cgst"], 4)
		self.assertEqual(t["4D1"]["ecrs"]["state"], "beyond")
		[l14] = self.items("L14")
		self.assertEqual((l14["severity"], l14["amounts"]["cgst"]), ("amber", 2))
		self.assertIn("ECRS", l14["message"])
		self.assertTrue(any(i["table"] == "4D1" for i in self.items("L12")))  # no reclaim booked in the books
