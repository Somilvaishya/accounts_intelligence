"""Tests for the red list: every break of the claim chain, current and earlier periods apart."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import chain, periods, red, register
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

INWARD = "GST Inward Supply"


class TestRed(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})

	# helpers -------------------------------------------------------------------------------------
	def ready(self, **pi):
		bill = self.make_pi(**pi)
		doc = self.make_inward(
			bill,
			return_period_2b=this_period(),
			ims_action="Accepted",
			previous_ims_action="Accepted",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		return bill, doc

	def claimed(self, **pi):
		bill, doc = self.ready(**pi)
		self.assertEqual(
			register.claim("Purchase Invoice", [bill.name], this_period())["claimed"], [bill.name]
		)
		return bill, doc

	def file(self, period):
		frappe.get_doc(
			{
				"doctype": "GST Return Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR3B",
				"return_period": period,
				"filing_status": "Filed",
				"acknowledgement_number": "AA" + period,
			}
		).insert(ignore_permissions=True)

	def downloaded_2b(self, period):
		frappe.get_doc(
			{
				"doctype": "GSTR Import Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR2b",
				"return_period": period,
			}
		).insert(ignore_permissions=True)

	@contextmanager
	def locked(self):
		"""This period locked by its tie-out (milestone 3) while still inside the GST start period."""
		real = chain.is_locked
		with patch.object(chain, "is_locked", side_effect=lambda g, p: p == this_period() or real(g, p)):
			yield

	def find(self, code, name, **kw):
		return [i for i in red.items(**kw) if i["code"] == code and name in (i["reference_name"], i["bill"])]

	def one(self, code, name, **kw):
		found = self.find(code, name, **kw)
		self.assertEqual(len(found), 1, f"{code} for {name}: {found}")
		return found[0]

	# rules ---------------------------------------------------------------------------------------
	def test_r1_claimed_bill_rejected_in_ims(self):
		bill, doc = self.claimed()
		self.assertEqual(self.find("R1", bill.name), [])
		frappe.db.set_value(INWARD, doc.name, "previous_ims_action", "Rejected")
		item = self.one("R1", bill.name)
		self.assertEqual(
			(item["severity"], item["section"], item["period"]), ("red", "current", this_period())
		)
		self.assertEqual(item["amounts"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})

	def test_r2_claimed_bill_pending_in_ims(self):
		bill, doc = self.claimed()
		frappe.db.set_value(INWARD, doc.name, "ims_action", "Pending")
		self.one("R2", bill.name)

	def test_r3_claimed_b2b_not_in_2b_only_when_that_2b_is_downloaded(self):
		bill, doc = self.claimed()
		frappe.db.set_value(INWARD, doc.name, "is_downloaded_from_2b", 0)
		self.assertEqual(self.find("R3", bill.name), [])  # 2B not downloaded: a data gap (D1), not a break
		self.downloaded_2b(this_period())
		self.one("R3", bill.name)

	def test_r4_claimed_before_its_2b_period(self):
		bill, doc = self.claimed()
		frappe.db.set_value(INWARD, doc.name, "return_period_2b", periods.shift(this_period(), 1))
		self.assertIn(periods.shift(this_period(), 1), self.one("R4", bill.name)["message"])

	def test_r5_unclaimed_in_filed_2b_without_reason(self):
		bill, _ = self.ready()
		self.assertEqual(self.find("R5", bill.name), [])  # period still open: ready to claim, not red
		self.file(this_period())
		self.assertEqual(self.one("R5", bill.name)["section"], "earlier")
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_defer_reason", "Supplier to amend")
		self.assertEqual(self.find("R5", bill.name), [])

	def test_r6_2b_document_without_bill(self):
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		item = self.one("R6", doc.name)
		self.assertEqual(item["reference_doctype"], INWARD)
		self.assertEqual(item["amounts"]["cgst"], 9)
		frappe.db.set_value(INWARD, doc.name, "itc_availability", "No")
		self.assertEqual(self.find("R6", doc.name), [])

	def test_r7_pending_upload_amber_then_red_once_filed(self):
		_, doc = self.ready()
		frappe.db.set_value(INWARD, doc.name, {"ims_action": "Rejected", "previous_ims_action": "No Action"})
		self.assertEqual(self.one("R7", doc.name)["severity"], "amber")
		self.file(this_period())
		item = self.one("R7", doc.name)
		self.assertEqual((item["severity"], item["section"]), ("red", "earlier"))

	def test_r7_no_action_here_tells_the_user_to_decide(self):
		"""KGO report: No Action here vs Pending on the portal is settled by a decision, not an upload."""
		_, doc = self.ready()
		frappe.db.set_value(INWARD, doc.name, {"ims_action": "No Action", "previous_ims_action": "Pending"})
		self.assertEqual(
			self.one("R7", doc.name)["action"],
			f"Decide {doc.bill_no} in IMS: accept it if the bill is right, reject it if not. Uploading No "
			"Action does not settle it.",
		)
		frappe.db.set_value(INWARD, doc.name, {"ims_action": "Accepted", "previous_ims_action": "Pending"})
		self.assertEqual(self.one("R7", doc.name)["action"], f"Upload IMS actions for {COMPANY_GSTIN}.")

	def test_r8_no_action_after_2b(self):
		_, doc = self.ready()
		frappe.db.set_value(INWARD, doc.name, {"ims_action": "No Action", "previous_ims_action": "No Action"})
		self.assertEqual(self.one("R8", doc.name)["section"], "current")
		self.file(this_period())
		self.assertEqual(self.find("R8", doc.name), [])  # deemed accepted once the period is filed

	def test_r9_claimed_amount_differs_from_2b(self):
		bill, doc = self.claimed()
		self.assertEqual(self.find("R9", bill.name), [])
		frappe.db.set_value(INWARD, doc.name, "cgst", 8.5)  # within ₹1
		self.assertEqual(self.find("R9", bill.name), [])
		frappe.db.set_value(INWARD, doc.name, "cgst", 7)
		self.assertIn("CGST", self.one("R9", bill.name)["message"])

	def test_r10_claimed_while_itc_not_available(self):
		bill, doc = self.claimed()
		frappe.db.set_value(INWARD, doc.name, "itc_availability", "No")
		self.one("R10", bill.name)

	def test_r11_credit_note_declaration(self):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		original, _ = self.claimed()
		ret = make_return_doc("Purchase Invoice", original.name)
		ret.insert()
		ret.submit()
		cn = self.make_inward(
			ret,
			classification="CDNR",
			doc_type="Credit Note",
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
			ims_action="Accepted",
			previous_ims_action="Accepted",
			itc_reduction_required=1,
			items=[{"taxable_value": -100, "rate": 18, "cgst": -9, "sgst": -9}],
			document_value=-118,
		)
		self.assertIn("9", self.one("R11", cn.name)["message"])  # declared 0, original claimed: must be 9 + 9
		frappe.db.set_value(INWARD, cn.name, {"declared_cgst": 9, "declared_sgst": 9})
		self.assertEqual(self.find("R11", cn.name), [])

	def test_r11_unmatched_credit_note_needs_explanation(self):
		cn = self.make_inward(
			self.make_pi(),
			classification="CDNR",
			doc_type="Credit Note",
			link_doctype=None,
			link_name=None,
			is_downloaded_from_ims=1,
			ims_action="Accepted",
			previous_ims_action="Accepted",
			itc_reduction_required=1,
		)
		self.assertIn("cannot be worked out", self.one("R11", cn.name)["message"])

	def test_r12_claimed_bill_cancelled_in_locked_period(self):
		bill, _ = self.claimed()
		with self.locked():
			self.reload(bill).cancel()
			self.assertEqual(self.one("R12", bill.name)["section"], "earlier")

	def test_r15_of_a_bill_posted_before_the_start_period_says_the_claims_page_does_not_list_it(self):
		"""Round 3, B6 (GGIL: R15 311 vs Claims / Overview unclaimed 274, no bill in both): R15 judges every unclaimed
		bill, the Claims page lists those posted from the GST start period; the item says which side it is on."""
		before = self.make_pi(posting_date="2026-03-10", set_posting_time=1, bill_date="2025-04-10")
		item = self.one("R15", before.name, today="2026-12-11")
		self.assertTrue(item["before_start"])
		after = self.make_pi(bill_date="2025-04-10")
		self.assertFalse(self.one("R15", after.name, today="2026-12-11")["before_start"])

	def test_r15_before_the_start_period_is_amber_claimed_or_not_not_known(self):
		"""Round 3, R0 (GGIL: 311 bills Apr 2025 - Mar 2026, ITC Claim Period Deferred at the opening): whether a bill
		posted before the start period was claimed in a return before it is not known (no register then): never
		"its ITC is lost"."""
		before = self.make_pi(posting_date="2026-03-10", set_posting_time=1, bill_date="2025-04-10")
		item = self.one("R15", before.name, today="2026-12-11")
		self.assertEqual((item["severity"], item["area"]), ("amber", "itc"))
		self.assertEqual(
			item["message"],
			f"{before.name} was posted before the GST start period and India Compliance shows its ITC deferred: "
			"whether it was claimed in a return before Apr 2026 is not known. Its Section 16(4) limit was 30 Nov 2026.",
		)
		self.assertEqual(
			item["action"], "Confirm it was claimed (explain this issue with the return), or record it as lost."
		)
		# near its limit: still claimable here (from the start period on), so the claim is the other way out
		near_bill = self.make_pi(posting_date="2026-03-10", set_posting_time=1, bill_date="2026-03-01")
		near = self.one("R15", near_bill.name, today="2026-11-15")
		self.assertEqual(near["severity"], "amber")
		self.assertIn("is not known. Its Section 16(4) limit is 30 Nov 2026 (GSTR-3B 102026 at the latest).", near["message"])
		self.assertEqual(
			near["action"],
			"Confirm it was claimed (explain this issue with the return), or claim it in GSTR-3B 102026 filed by "
			"30 Nov 2026.",
		)
		# from the start period on the register knows: past the limit its ITC is lost
		after = self.make_pi(bill_date="2025-04-10")
		self.assertEqual(self.one("R15", after.name, today="2026-12-11")["severity"], "red")

	def test_r15_past_section_16_4_and_amber_before_it(self):
		old = self.make_pi(
			supplier="_Test Unregistered Supplier",
			is_reverse_charge=1,
			is_in_state_rcm=1,
			bill_date="2025-04-10",
		)
		lost = self.one("R15", old.name, today="2026-12-11")
		self.assertEqual(lost["severity"], "red")  # deadline 30 Nov 2026 passed
		self.assertIn("its ITC is lost", lost["message"])
		# round 3, B5: never a claim deadline in the past
		self.assertEqual(
			lost["action"],
			f"Mark {old.name} not claimable (Section 16(4) passed) by explaining this issue, or record why its ITC is "
			"not lost.",
		)
		self.assertNotIn("Claim", lost["action"])
		recent = self.make_pi(
			supplier="_Test Unregistered Supplier",
			is_reverse_charge=1,
			is_in_state_rcm=1,
			bill_date="2026-12-01",
		)
		self.assertEqual(self.find("R15", recent.name, today="2026-12-11"), [])
		near = self.one("R15", recent.name, today="2027-11-15")
		self.assertEqual(near["severity"], "amber")  # deadline 30 Nov 2027
		self.assertIn("by 30 Nov 2027", near["action"])

	def test_r16_locked_period_drift(self):
		bill, _ = self.claimed()
		frappe.db.set_value("Purchase Invoice", bill.name, "itc_claim_period", gst.DEFERRED)
		with self.locked():
			self.assertEqual(self.one("R16", bill.name)["section"], "earlier")
		self.assertEqual(self.find("R16", bill.name), [])  # unlocked drift is the sweep's to repair, not red

	def test_locked_before_start_is_information_only(self):
		bill, _ = self.claimed()
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", periods.shift(this_period(), 1))
		frappe.db.set_value("Purchase Invoice", bill.name, "itc_claim_period", gst.DEFERRED)
		self.assertEqual(self.find("R16", bill.name), [])

	# behaviour -----------------------------------------------------------------------------------
	def test_explained_item_stays_listed(self):
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		review = frappe.get_doc(
			{
				"doctype": "Accounts Intelligence GST Review",
				"rule": "R6",
				"reference_doctype": INWARD,
				"reference_name": doc.name,
				"reason": "Accepted risk",
				"note": "not ours",
				"status": "Explained",
			}
		).insert(ignore_permissions=True)
		item = self.one("R6", doc.name)
		self.assertTrue(item["explained"])
		self.assertEqual(item["review"], review.name)

	def test_periods_before_start_ignored(self):
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b="032026",
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		self.assertEqual(self.find("R6", doc.name), [])

	def test_gstin_filter(self):
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		self.one("R6", doc.name, gstin=COMPANY_GSTIN)
		self.assertEqual(self.find("R6", doc.name, gstin="29ZZZZZ9999Z1Z5"), [])

	def test_summary(self):
		doc = self.make_inward(
			self.make_pi(),
			return_period_2b=this_period(),
			is_downloaded_from_2b=1,
			link_doctype=None,
			link_name=None,
		)
		items = [i for i in red.items() if i["reference_name"] == doc.name]
		summary = red.summary(items)
		self.assertEqual(summary["R6"]["current"]["count"], 1)
		self.assertEqual(summary["R6"]["current"]["cgst"], 9)
		self.assertEqual(summary["R6"]["current"]["explained"], 0)

	def test_summary_gross_next_to_net(self):
		"""Gaps of opposite sign are not netted away: gross is the sum of absolute values per head."""
		items = [
			{"code": "R13", "section": "earlier", "explained": False, "severity": "red",
			 "amounts": {"igst": amount, "cgst": 0, "sgst": 0, "cess": 0}}
			for amount in (100, -100)
		]  # fmt: skip
		bucket = red.summary(items)["R13"]["earlier"]
		self.assertEqual(bucket["igst"], 0)
		self.assertEqual(bucket["gross"], {"igst": 200, "cgst": 0, "sgst": 0, "cess": 0})

	def test_every_item_has_an_area(self):
		from accounts_intelligence.gst import missing

		self.make_inward(
			self.make_pi(), return_period_2b=this_period(), is_downloaded_from_2b=1, link_doctype=None,
			link_name=None,
		)  # fmt: skip
		found = red.items()
		self.assertTrue(found)
		self.assertEqual({i["area"] for i in found}, {"itc"})
		gaps = missing.items(gstin=COMPANY_GSTIN)
		self.assertTrue(gaps)
		self.assertEqual({i["area"] for i in gaps}, {"data"})

	def debit_note(self, original):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		ret = make_return_doc("Purchase Invoice", original.name)
		ret.insert()
		ret.submit()
		return ret

	def test_r9_claimed_debit_note_against_positive_credit_note_is_not_red(self):
		"""Review M2-M5 #2: India Compliance keeps supplier credit notes positive in GSTR-2B."""
		original, _ = self.claimed()
		ret = self.debit_note(original)
		self.make_inward(
			ret, classification="CDNR", doc_type="Credit Note", return_period_2b=this_period(),
			is_downloaded_from_2b=1, is_downloaded_from_ims=1, ims_action="Accepted", previous_ims_action="Accepted",
			itc_reduction_required=1, declared_cgst=9, declared_sgst=9,
		)  # fmt: skip
		self.assertEqual(register.claim("Purchase Invoice", [ret.name], this_period())["claimed"], [ret.name])
		self.assertEqual(self.find("R9", ret.name), [])

	def test_r9_ignores_blocked_credit_items(self):
		"""Review M2-M5 #2: GSTR-2B shows the supplier's full tax; a 17(5) item is not a difference."""
		bill, _ = self.claimed()
		item = frappe.get_all("Purchase Invoice Item", filters={"parent": bill.name}, pluck="name")[0]
		frappe.db.set_value("Purchase Invoice Item", item, "is_ineligible_for_itc", 1)
		self.assertEqual(self.find("R9", bill.name), [])

	def test_r11_accepted_credit_note_without_declaration(self):
		"""Review M2-M5 #3: accepted with no reduction declared while the original is claimed."""
		original, _ = self.claimed()
		ret = self.debit_note(original)
		cn = self.make_inward(
			ret, classification="CDNR", doc_type="Credit Note", return_period_2b=this_period(),
			is_downloaded_from_2b=1, is_downloaded_from_ims=1, ims_action="Accepted", previous_ims_action="Accepted",
			itc_reduction_required=0,
		)  # fmt: skip
		self.assertIn("should be ₹9.00", self.one("R11", cn.name)["message"])

	def test_r5_awaiting_portal_is_no_reason(self):
		bill, _ = self.ready()
		self.file(this_period())
		frappe.db.set_value("Purchase Invoice", bill.name, "ai_itc_defer_reason", gst.AWAITING_PORTAL)
		self.one("R5", bill.name)

	def test_r6_and_portal_amounts_of_a_credit_note_are_negative(self):
		doc = self.make_inward(
			self.make_pi(), classification="CDNR", doc_type="Credit Note", return_period_2b=this_period(),
			is_downloaded_from_2b=1, link_doctype=None, link_name=None,
		)  # fmt: skip
		self.assertEqual(self.one("R6", doc.name)["amounts"]["cgst"], -9)

	def test_items_name_the_bill_doctype(self):
		bill, doc = self.claimed()
		frappe.db.set_value(INWARD, doc.name, {"ims_action": "Rejected", "previous_ims_action": "No Action"})
		self.assertEqual(self.one("R7", doc.name)["bill_doctype"], "Purchase Invoice")
		self.assertEqual(self.one("R1", bill.name)["bill_doctype"], "Purchase Invoice")
