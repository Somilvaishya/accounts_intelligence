"""Tests for the claim chain: what must be true before a bill's ITC can be claimed in a GSTR-3B period."""

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase

P = "112026"  # the claim period used throughout; the bill is posted in it
LATER = "122026"
EARLIER = "102026"


def _bill(**kw):
	row = frappe._dict(
		doctype="Purchase Invoice",
		name="PINV-TEST-1",
		docstatus=1,
		company_gstin=COMPANY_GSTIN,
		posting_date="2026-11-10",
		cls=bills.RD_B2B,
		ai_itc_status=gst.STATUS_UNCLAIMED,
		ai_itc_claimed_in=None,
		ai_itc_defer_reason=None,
		is_return=0,
	)
	row.update(kw)
	return row


def _inward(**kw):
	row = frappe._dict(
		name="GST-IS-1",
		bill_no="SUP/1",
		ims_action="Accepted",
		previous_ims_action="Accepted",
		is_downloaded_from_2b=1,
		is_downloaded_from_ims=1,
		return_period_2b=P,
		itc_availability="Yes",
		classification="B2B",
	)
	row.update(kw)
	return row


def _refusal(bill=None, inward="default", period=P):
	bill = bill or _bill()
	inward = _inward() if inward == "default" else inward
	return chain.claim_refusal(bill.doctype, bill, inward, period)


class TestChain(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", "042026")
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})

	def test_full_chain_allowed(self):
		self.assertIsNone(_refusal())

	def test_unmatched_b2b_refused_step_1(self):
		reason = _refusal(inward=None)
		self.assertIn("Step 1", reason)
		self.assertIn("PINV-TEST-1", reason)

	def test_no_action_refused_step_2(self):
		reason = _refusal(
			inward=_inward(ims_action="No Action", previous_ims_action="No Action", is_downloaded_from_2b=0)
		)
		self.assertIn("Step 2", reason)
		self.assertIn("Accept", reason)

	def test_accepted_not_uploaded_refused_step_3(self):
		reason = _refusal(
			inward=_inward(previous_ims_action="No Action", is_downloaded_from_2b=0, return_period_2b=None)
		)
		self.assertIn("Step 3", reason)
		self.assertIn("upload", reason.lower())

	def test_accepted_not_uploaded_but_in_2b_passes_step_3(self):
		self.assertIsNone(_refusal(inward=_inward(previous_ims_action="No Action")))

	def test_rejected_refused_by_name(self):
		reason = _refusal(inward=_inward(ims_action="Rejected", previous_ims_action="Rejected"))
		self.assertIn("Rejected", reason)
		self.assertIn("SUP/1", reason)

	def test_rejected_on_portal_refused_even_if_accepted_locally(self):
		reason = _refusal(inward=_inward(ims_action="Accepted", previous_ims_action="Rejected"))
		self.assertIn("Rejected", reason)

	def test_pending_refused_by_name(self):
		reason = _refusal(inward=_inward(ims_action="Pending", previous_ims_action="Pending"))
		self.assertIn("Pending", reason)

	def test_rejected_refused_for_sez_class_too(self):
		reason = _refusal(bill=_bill(cls=bills.RD_SEZ), inward=_inward(ims_action="Rejected"))
		self.assertIn("Rejected", reason)

	def test_never_in_ims_but_in_2b_allowed(self):
		inward = _inward(ims_action=None, previous_ims_action=None, is_downloaded_from_ims=0)
		self.assertIsNone(_refusal(inward=inward))

	def test_not_in_2b_refused_step_4(self):
		reason = _refusal(inward=_inward(is_downloaded_from_2b=0, return_period_2b=None))
		self.assertIn("Step 4", reason)

	def test_in_2b_of_later_period_refused_step_4(self):
		reason = _refusal(inward=_inward(return_period_2b=LATER))
		self.assertIn("Step 4", reason)
		self.assertIn(LATER, reason)

	def test_itc_availability_no_refused(self):
		reason = _refusal(inward=_inward(itc_availability="No"))
		self.assertIn("Step 4", reason)
		self.assertIn("not available", reason)

	def test_posted_after_2b_month_claims_in_posting_month_without_reason(self):
		self.assertIsNone(_refusal(inward=_inward(return_period_2b=EARLIER)))

	def test_claim_after_2b_and_posting_month_needs_defer_reason(self):
		bill = _bill(posting_date="2026-10-05")
		inward = _inward(return_period_2b=EARLIER)
		self.assertIn("defer reason", _refusal(bill=bill, inward=inward))
		self.assertIn(
			"defer reason",
			_refusal(
				bill=_bill(posting_date="2026-10-05", ai_itc_defer_reason=gst.AWAITING_PORTAL), inward=inward
			),
		)
		self.assertIsNone(
			_refusal(
				bill=_bill(posting_date="2026-10-05", ai_itc_defer_reason="Supplier to amend"), inward=inward
			)
		)

	def test_before_posting_month_refused(self):
		reason = _refusal(period=EARLIER, inward=_inward(return_period_2b=EARLIER))
		self.assertIn("posted in 112026", reason)

	def test_rcm_from_posting_month_without_2b(self):
		bill = _bill(cls=bills.RCM_UNREGISTERED)
		self.assertIsNone(_refusal(bill=bill, inward=None))
		self.assertIsNone(_refusal(bill=bill, inward=None, period=LATER))
		self.assertIn("posted in", _refusal(bill=bill, inward=None, period=EARLIER))

	def test_imports_need_2b(self):
		bill = _bill(doctype="Bill of Entry", cls=bills.IMPORTS)
		self.assertIn("Step 4", _refusal(bill=bill, inward=None))
		self.assertIsNone(
			_refusal(
				bill=bill,
				inward=_inward(
					classification="IMPG", ims_action=None, previous_ims_action=None, is_downloaded_from_ims=0
				),
			)
		)

	def test_past_16_4_refused(self):
		"""A FY 2025-26 bill: last claim in the October 2026 return, filed by 30 November 2026."""
		bill = _bill(posting_date="2025-05-10", cls=bills.RCM_UNREGISTERED)
		with patch.object(periods, "today", return_value=getdate("2026-11-15")):
			self.assertIsNone(_refusal(bill=bill, inward=None, period=EARLIER))
			self.assertIn(
				"16(4)", _refusal(bill=bill, inward=None, period=P)
			)  # November's return is filed in December
		with patch.object(periods, "today", return_value=getdate("2026-12-01")):
			self.assertIn("16(4)", _refusal(bill=bill, inward=None, period=EARLIER))  # 30 November has passed

	def test_return_not_held_by_16_4(self):
		bill = _bill(posting_date="2025-05-10", cls=bills.RCM_UNREGISTERED, is_return=1)
		with patch.object(periods, "today", return_value=getdate("2026-12-11")):
			self.assertIsNone(_refusal(bill=bill, inward=None, period=LATER))

	def test_before_start_period_refused(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", LATER)
		self.assertIn("locked", _refusal())
		self.assertTrue(chain.is_locked(COMPANY_GSTIN, P))
		self.assertFalse(chain.is_locked(COMPANY_GSTIN, LATER))

	def test_future_period_refused(self):
		future = periods.shift(periods.latest_open_period(), 1)
		reason = _refusal(bill=_bill(cls=bills.RCM_UNREGISTERED), inward=None, period=future)
		self.assertIn("future", reason)

	def test_invalid_period_refused(self):
		for bad in ("13-2026", "Deferred", ""):
			self.assertIn("not a valid", _refusal(period=bad))

	def test_draft_cancelled_claimed_and_not_claimable_refused(self):
		self.assertIn("Submit", _refusal(bill=_bill(docstatus=0)))
		self.assertIn("cancelled", _refusal(bill=_bill(docstatus=2)))
		self.assertIn(
			"already claimed in 102026",
			_refusal(bill=_bill(ai_itc_status=gst.STATUS_CLAIMED, ai_itc_claimed_in=EARLIER)),
		)
		self.assertIn("no ITC to claim", _refusal(bill=_bill(cls=bills.NO_ITC)))

	def test_steps_report_each_step(self):
		result = chain.steps(
			"Purchase Invoice", _bill(), _inward(previous_ims_action="No Action", is_downloaded_from_2b=0), P
		)
		self.assertEqual([s["step"] for s in result], [1, 2, 3, 4])
		self.assertEqual([s["ok"] for s in result], [True, True, False, False])
		self.assertTrue(all(s["why"] for s in result))

	def test_unclaim_refusal(self):
		self.assertIn("not claimed", chain.unclaim_refusal(_bill()))
		self.assertIsNone(chain.unclaim_refusal(_bill(ai_itc_status=gst.STATUS_CLAIMED, ai_itc_claimed_in=P)))
		frappe.db.set_single_value(gst.SETTINGS, "gst_start_period", LATER)
		self.assertIn(
			"locked", chain.unclaim_refusal(_bill(ai_itc_status=gst.STATUS_CLAIMED, ai_itc_claimed_in=P))
		)

	def test_inward_for_reads_linked_rows(self):
		pi = self.make_pi()
		self.assertEqual(chain.inward_for("Purchase Invoice", [pi.name]), {})
		row = self.make_inward(pi, return_period_2b=P, ims_action="Accepted", previous_ims_action="Accepted")
		found = chain.inward_for("Purchase Invoice", [pi.name])
		self.assertEqual(found[pi.name].name, row.name)
		self.assertEqual(found[pi.name].return_period_2b, P)
		self.assertEqual(found[pi.name].ims_action, "Accepted")

	def test_quarterly_filer_2b_month_maps_to_quarter(self):
		frappe.get_doc(
			{
				"doctype": "GST Return Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR1",
				"return_period": "042026",
				"filing_preference": "Quarterly",
			}
		).insert(ignore_permissions=True)
		try:
			# 2B of November belongs to the October-December quarter, whose 3B period is 122026
			bill = _bill(posting_date="2026-10-05")
			self.assertIsNone(_refusal(bill=bill, inward=_inward(return_period_2b="112026"), period=LATER))
			self.assertIn("quarter", _refusal(bill=bill, inward=_inward(return_period_2b="112026"), period=P))
		finally:
			frappe.db.delete(
				"GST Return Log", {"gstin": COMPANY_GSTIN, "return_period": "042026", "return_type": "GSTR1"}
			)

	def test_16_4_counts_from_invoice_date_not_posting_date(self):
		"""Review #6: a March 2026 invoice booked in April 2026 has the FY 2025-26 limit (October 2026 return)."""
		bill = _bill(posting_date="2026-04-05", bill_date="2026-03-20", cls=bills.RCM_UNREGISTERED)
		with patch.object(periods, "today", return_value=getdate("2026-11-15")):
			self.assertIsNone(_refusal(bill=bill, inward=None, period=EARLIER))
			self.assertIn("16(4)", _refusal(bill=bill, inward=None, period=P))

	def test_16_4_claim_into_a_period_filed_in_time_is_allowed_after_the_deadline(self):
		"""Review M2-M5 #1: correcting the register of a return filed by 30 November stays possible later."""
		bill = _bill(posting_date="2025-05-10", cls=bills.RCM_UNREGISTERED)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})
		for period, filed_on in (("092026", "2026-10-20"), ("102026", "2026-12-05")):
			frappe.get_doc(
				{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B", "return_period": period,
				 "filing_status": "Filed", "acknowledgement_number": "AA", "filing_date": filed_on}
			).insert(ignore_permissions=True)  # fmt: skip
		with patch.object(periods, "today", return_value=getdate("2026-12-11")):
			self.assertIsNone(_refusal(bill=bill, inward=None, period="092026"))
			self.assertIn("16(4)", _refusal(bill=bill, inward=None, period="102026"))  # filed after 30 Nov
