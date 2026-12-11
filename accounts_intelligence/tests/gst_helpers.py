"""Shared set-up for the GST claim register tests, on top of India Compliance's own test fixtures
(_Test Indian Registered Company, GSTIN 24AAQCA8719H1ZC, and its test suppliers)."""

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import fields, periods
from accounts_intelligence.tests.test_auth import FrappeTestCase

COMPANY = "_Test Indian Registered Company"
COMPANY_GSTIN = "24AAQCA8719H1ZC"
SUPPLIER_GSTIN = "24AABCR6898M1ZN"


def this_period() -> str:
	return periods.period_of(getdate())


class GSTTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fields.setup()
		frappe.db.set_default("company", COMPANY)
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def tearDown(self):
		# A refusal registers a callback that writes its log row after a rollback and commits it (ims_guard).
		# The class's final rollback must not commit test rows into the test database.
		frappe.db.after_rollback.reset()
		super().tearDown()

	def make_pi(self, **kwargs):
		"""A submitted Purchase Invoice from India Compliance's test helper; in-state 9% + 9% by default."""
		from india_compliance.gst_india.utils.tests import create_purchase_invoice

		if not any(
			k in kwargs for k in ("is_in_state", "is_out_state", "is_in_state_rcm", "is_out_state_rcm")
		):
			kwargs.setdefault("is_in_state", 1)
		return create_purchase_invoice(**kwargs)

	def make_inward(self, bill, **kwargs):
		"""A GST Inward Supply row for the bill's supplier document, linked to the bill."""
		from india_compliance.gst_india.doctype.purchase_reconciliation_tool.test_purchase_reconciliation_tool import (
			create_gst_inward_supply,
		)

		args = {
			"bill_no": bill.get("bill_no") or bill.name,
			"bill_date": bill.posting_date,
			"return_period_2b": None,
			"link_doctype": bill.doctype,
			"link_name": bill.name,
			"items": [{"taxable_value": 100, "rate": 18, "cgst": 9, "sgst": 9}],
			"document_value": 118,
		}
		args.update(kwargs)
		return create_gst_inward_supply(**args)

	def reload(self, bill):
		return frappe.get_doc(bill.doctype, bill.name)
