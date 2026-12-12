"""Shared set-up for the GST claim register tests, on top of India Compliance's own test fixtures
(_Test Indian Registered Company, GSTIN 24AAQCA8719H1ZC, and its test suppliers)."""

from unittest.mock import patch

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


def _commit_refused(*args, **kwargs):
	raise AssertionError(
		"A GST test committed the database: everything the test class wrote so far would stay in the test database. "
		'Patch it in the test (patch("frappe.db.commit")) where the code under test commits.'
	)


class GSTTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fields.setup()
		# From here to the class's final rollback nothing may commit: a commit keeps the class's rows (GST Return
		# Logs, pull logs, users, gst_enabled) in the test database for good.
		guard = patch.object(frappe.db, "commit", side_effect=_commit_refused)
		guard.start()
		cls.addClassCleanup(guard.stop)
		frappe.db.set_default("company", COMPANY)
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})

	def tearDown(self):
		# A refusal registers a callback that writes its log row after a rollback and commits it (ims_guard).
		# The class's final rollback must not commit test rows into the test database.
		frappe.db.after_rollback.reset()
		# a test's returns check (returns_checked) must not make the next test's returns known
		frappe.db.sql("update `tabAccounts Intelligence GSTIN Status` set last_returns_check=null")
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


def log_2a(period, when, gstin=COMPANY_GSTIN, queued=(), only=None):
	"""GSTR-2A of period downloaded at when, as India Compliance logs it: a GSTR Import Log per category of its
	GSTR_2A_ACTIONS (only: just those; queued: those still waiting, with a request id)."""
	from india_compliance.gst_india.utils.gstr_2 import GSTR_2A_ACTIONS

	for category in GSTR_2A_ACTIONS.values():
		if only and category.value not in only:
			continue
		frappe.get_doc(
			{"doctype": "GSTR Import Log", "gstin": gstin, "return_type": "GSTR2a", "return_period": period,
			 "classification": category.value, "last_updated_on": when,
			 "request_id": "Q1" if category.value in queued else None}
		).insert(ignore_permissions=True)  # fmt: skip


def returns_checked(when, gstin=COMPANY_GSTIN):
	"""The GSTIN's filing status fetched at when (the pull's returns check): a return not shown filed whose due date
	is on or before it reads Overdue / Not filed, not "Status not known" (gst/filing.py)."""
	status = "Accounts Intelligence GSTIN Status"
	if frappe.db.exists(status, gstin):
		frappe.db.set_value(status, gstin, "last_returns_check", when, update_modified=False)
	else:
		frappe.get_doc({"doctype": status, "gstin": gstin, "last_returns_check": when}).insert(ignore_permissions=True)
