"""Tests for the claim register's writes: claim, unclaim, defer, and India Compliance's ITC Claim Period
following the register."""

import json

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import register
from accounts_intelligence.tests.gst_helpers import GSTTestCase, this_period

LOG = "Accounts Intelligence GST Log"


class TestRegister(GSTTestCase):
	def ready_bill(self):
		"""A bill whose chain is complete for this period: matched, accepted, uploaded, in 2B."""
		pi = self.make_pi()
		self.make_inward(
			pi,
			return_period_2b=this_period(),
			ims_action="Accepted",
			previous_ims_action="Accepted",
			is_downloaded_from_2b=1,
			is_downloaded_from_ims=1,
		)
		return pi

	def values(self, pi):
		return frappe.db.get_value(
			"Purchase Invoice",
			pi.name,
			["ai_itc_status", "ai_itc_claimed_in", "ai_itc_claim_source", "itc_claim_period"],
			as_dict=True,
		)

	def test_claim_sets_register_and_itc_claim_period(self):
		pi = self.ready_bill()
		result = register.claim("Purchase Invoice", [pi.name], this_period())
		self.assertEqual(result, {"claimed": [pi.name], "refused": {}})
		self.assertEqual(
			self.values(pi),
			{
				"ai_itc_status": gst.STATUS_CLAIMED,
				"ai_itc_claimed_in": this_period(),
				"ai_itc_claim_source": gst.SOURCE_CLAIM,
				"itc_claim_period": this_period(),
			},
		)

	def test_unclaim_sets_deferred(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		result = register.unclaim("Purchase Invoice", [pi.name])
		self.assertEqual(result, {"unclaimed": [pi.name], "refused": {}})
		self.assertEqual(
			self.values(pi),
			{
				"ai_itc_status": gst.STATUS_UNCLAIMED,
				"ai_itc_claimed_in": None,
				"ai_itc_claim_source": None,
				"itc_claim_period": gst.DEFERRED,
			},
		)

	def test_bulk_claim_partial(self):
		a, b = self.ready_bill(), self.ready_bill()
		c = self.make_pi()  # not matched
		before = self.values(c)
		result = register.claim("Purchase Invoice", [a.name, b.name, c.name], this_period())
		self.assertEqual(sorted(result["claimed"]), sorted([a.name, b.name]))
		self.assertEqual(list(result["refused"]), [c.name])
		self.assertIn("Step 1", result["refused"][c.name])
		self.assertEqual(self.values(c), before)

	def test_claim_twice_refused(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		result = register.claim("Purchase Invoice", [pi.name], this_period())
		self.assertEqual(result["claimed"], [])
		self.assertIn("already claimed", result["refused"][pi.name])

	def test_unknown_and_uncontrolled_bills_refused(self):
		pi = self.make_pi(supplier="_Test Registered Composition Supplier", is_in_state=0)
		result = register.claim("Purchase Invoice", [pi.name, "NO-SUCH-BILL"], this_period())
		self.assertEqual(result["claimed"], [])
		self.assertIn("not found", result["refused"]["NO-SUCH-BILL"])
		self.assertIn("no ITC to claim", result["refused"][pi.name])

	def test_one_log_row_per_call_with_documents(self):
		a, b = self.ready_bill(), self.make_pi()
		register.claim("Purchase Invoice", [a.name, b.name], this_period())
		log = frappe.get_last_doc(LOG)
		self.assertEqual(log.action, "Claim")
		self.assertEqual(log.result, "Partly done")
		self.assertEqual(log.period, this_period())
		self.assertEqual(log.reference_doctype, "Purchase Invoice")
		self.assertEqual(json.loads(log.documents), [a.name])
		self.assertEqual(log.document_count, 1)
		self.assertIn(b.name, log.message)
		self.assertEqual(log.user, frappe.session.user)

	def test_refused_call_logs_refused(self):
		pi = self.make_pi()
		register.claim("Purchase Invoice", [pi.name], this_period())
		log = frappe.get_last_doc(LOG)
		self.assertEqual(log.result, "Refused")
		self.assertEqual(json.loads(log.documents), [])

	def test_comment_added_per_bill(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		comments = frappe.get_all(
			"Comment",
			filters={
				"reference_doctype": "Purchase Invoice",
				"reference_name": pi.name,
				"comment_type": "Info",
			},
			pluck="content",
		)
		self.assertIn(f"ITC claimed in {this_period()} (Accounts Intelligence)", comments)

	def test_defer_sets_reason_and_note(self):
		pi = self.make_pi()
		register.set_defer("Purchase Invoice", pi.name, "Supplier to amend", "rate wrong on invoice")
		values = frappe.db.get_value(
			"Purchase Invoice", pi.name, ["ai_itc_defer_reason", "ai_itc_defer_note"]
		)
		self.assertEqual(values, ("Supplier to amend", "rate wrong on invoice"))
		self.assertEqual(frappe.get_last_doc(LOG).action, "Defer")

	def test_defer_refused_on_claimed(self):
		pi = self.ready_bill()
		register.claim("Purchase Invoice", [pi.name], this_period())
		with self.assertRaisesRegex(frappe.ValidationError, "claimed"):
			register.set_defer("Purchase Invoice", pi.name, "Supplier to amend")

	def test_defer_other_needs_note_and_reason_must_be_known(self):
		pi = self.make_pi()
		with self.assertRaisesRegex(frappe.ValidationError, "note"):
			register.set_defer("Purchase Invoice", pi.name, "Other")
		with self.assertRaisesRegex(frappe.ValidationError, "not a defer reason"):
			register.set_defer("Purchase Invoice", pi.name, "Because")

	def test_mirror_values(self):
		self.assertEqual(register.mirror(gst.STATUS_CLAIMED, "112026"), "112026")
		self.assertEqual(register.mirror(gst.STATUS_UNCLAIMED, None), gst.DEFERRED)
		self.assertIsNone(register.mirror(gst.STATUS_NOT_CLAIMABLE, None))
		self.assertIsNone(register.mirror(None, None))

	def test_bulk_claim_checks_permission_once(self):
		"""Review #8: one permission check per call, not one document load per bill."""
		from unittest.mock import patch

		names = [self.ready_bill().name for _ in range(3)]
		with patch("frappe.has_permission", wraps=frappe.has_permission) as has_permission:
			result = register.claim("Purchase Invoice", names, this_period())
		self.assertEqual(sorted(result["claimed"]), sorted(names))
		per_bill = [c for c in has_permission.call_args_list if c.kwargs.get("doc") or len(c.args) > 2]
		self.assertEqual(per_bill, [])
