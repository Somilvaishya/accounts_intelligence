"""Tests for the missing-data panel: portal data a period needs that has not arrived (D1, D2, D4-D7)."""

import frappe
from frappe.utils import add_days, add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import missing, stamps
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase

STATUS = "Accounts Intelligence GSTIN Status"


class TestMissing(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		frappe.db.delete("GSTR Import Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Credential", {"gstin": COMPANY_GSTIN})
		frappe.db.delete(STATUS)
		stamps.reset_request_cache()

	def codes(self, code, period=None, today="2026-12-21"):
		return [
			i
			for i in missing.items(gstin=COMPANY_GSTIN, today=today)
			if i["code"] == code and (period is None or i["period"] == period)
		]

	def import_log(self, period, **kw):
		return frappe.get_doc(
			{
				"doctype": "GSTR Import Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR2b",
				"return_period": period,
				**kw,
			}
		).insert(ignore_permissions=True)

	def return_log(self, period, status="Filed", arn="AA2412260001"):
		frappe.get_doc(
			{
				"doctype": "GST Return Log",
				"gstin": COMPANY_GSTIN,
				"return_type": "GSTR3B",
				"return_period": period,
				"filing_status": status,
				"acknowledgement_number": arn,
			}
		).insert(ignore_permissions=True)

	def credential(self, expiry, token="token"):
		frappe.get_doc(
			{
				"doctype": "GST Credential",
				"parent": "GST Settings",
				"parenttype": "GST Settings",
				"parentfield": "credentials",
				"company": COMPANY,
				"gstin": COMPANY_GSTIN,
				"service": "Returns",
				"username": "test",
				"auth_token": token,
				"session_expiry": expiry,
			}
		).db_insert()

	def test_d1_2b_not_downloaded_after_the_14th(self):
		self.assertEqual(len(self.codes("D1", "112026", today="2026-12-14")), 0)  # not due yet
		self.assertEqual(len(self.codes("D1", "112026", today="2026-12-15")), 1)
		self.assertEqual(len(self.codes("D1", "042026")), 1)
		self.assertEqual(self.codes("D1", "032026"), [])  # before the start period

	def test_d1_data_not_found_counts_as_downloaded(self):
		self.import_log("112026", data_not_found=1)
		self.assertEqual(self.codes("D1", "112026"), [])

	def test_d2_status_unknown_after_the_20th(self):
		self.assertEqual(self.codes("D2", "112026", today="2026-12-20"), [])
		self.assertEqual(self.codes("D2", "112026", today="2026-12-21")[0]["severity"], "red")
		self.return_log("112026")
		self.assertEqual(self.codes("D2", "112026"), [])

	def test_d3_waits_for_a_due_date_extended_by_notification(self):
		"""Final review M8 3: the filed figures are missing only after the due date, a notified extension included."""
		from accounts_intelligence.gst import due

		self.return_log("102026")
		self.assertEqual(len(self.codes("D3", "102026", today="2026-12-12")), 1)  # due 20 November
		due.set_override(COMPANY_GSTIN, "GSTR-3B", "102026", "2026-12-31")
		self.assertEqual(self.codes("D3", "102026", today="2026-12-12"), [])
		self.assertEqual(len(self.codes("D3", "102026", today="2027-01-01")), 1)

	def test_d2_filed_by_hand_without_arn_is_not_verified(self):
		self.return_log("112026", arn=None)
		item = self.codes("D2", "112026")[0]
		self.assertEqual(item["severity"], "amber")
		self.assertIn("not verified", item["message"])

	def test_d4_ims_not_received_in_24_hours(self):
		self.assertEqual(len(self.codes("D4")), 1)
		frappe.get_doc(
			{"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_received": now_datetime()}
		).insert(ignore_permissions=True)
		self.assertEqual(self.codes("D4", today=None), [])
		frappe.db.set_value(STATUS, COMPANY_GSTIN, "last_ims_received", add_days(now_datetime(), -2))
		self.assertEqual(len(self.codes("D4", today=None)), 1)

	def test_d5_2b_older_than_last_ims_upload(self):
		self.import_log("112026", last_updated_on=add_days(now_datetime(), -1))
		frappe.get_doc({"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_upload": now_datetime()}).insert(
			ignore_permissions=True
		)
		self.assertEqual(len(self.codes("D5", "112026")), 1)
		frappe.db.set_value(
			"GSTR Import Log", {"gstin": COMPANY_GSTIN}, "last_updated_on", add_days(now_datetime(), 1)
		)
		self.assertEqual(self.codes("D5", "112026"), [])

	def test_d5_not_for_filed_periods(self):
		self.import_log("112026", last_updated_on=add_days(now_datetime(), -1))
		frappe.get_doc({"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_upload": now_datetime()}).insert(
			ignore_permissions=True
		)
		self.return_log("112026")
		self.assertEqual(self.codes("D5", "112026"), [])

	def test_d6_session(self):
		self.assertEqual(len(self.codes("D6")), 1)  # no credential
		self.credential(add_to_date(now_datetime(), hours=3))
		self.assertEqual(self.codes("D6", today=None), [])
		frappe.db.set_value(
			"GST Credential", {"gstin": COMPANY_GSTIN}, "session_expiry", add_days(now_datetime(), -1)
		)
		self.assertEqual(len(self.codes("D6", today=None)), 1)

	def test_d7_queued_download_older_than_24_hours(self):
		self.import_log("102026", request_id="R1", request_time=add_days(now_datetime(), -2))
		self.assertEqual(len(self.codes("D7", "102026", today=None)), 1)
		frappe.db.set_value("GSTR Import Log", {"request_id": "R1"}, "request_time", now_datetime())
		self.assertEqual(self.codes("D7", "102026", today=None), [])

	def test_d8_lists_foreign_gstin(self):
		"""A GSTIN of another PAN on a company address is a setup warning in the company-wide list only."""
		from accounts_intelligence.tests.gst_helpers import SUPPLIER_GSTIN
		from accounts_intelligence.tests.test_gst_company import _company_address

		address = _company_address(SUPPLIER_GSTIN)
		try:
			found = [i for i in missing.items(today="2026-12-21") if i["code"] == "D8"]
			self.assertEqual(len(found), 1)
			item = found[0]
			self.assertEqual((item["gstin"], item["period"], item["severity"]), (SUPPLIER_GSTIN, None, "red"))
			pan = frappe.db.get_value("Company", COMPANY, "pan").upper()
			self.assertEqual(
				item["message"],
				f"GSTIN {SUPPLIER_GSTIN} on address(es) {address} belongs to PAN {SUPPLIER_GSTIN[2:12]}, not the "
				f"company's PAN {pan}: it is not counted as the company's.",
			)
			self.assertEqual(
				item["action"], "Remove the GSTIN from the address, or unlink the address from the company."
			)
			self.assertEqual(set(item), set(self.codes("D1")[0]))  # same keys as every D item
			self.assertEqual(self.codes("D8"), [])  # not in one GSTIN's list
		finally:
			frappe.delete_doc("Address", address, force=True, ignore_permissions=True)

	def test_disabled_returns_nothing(self):
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.assertEqual(missing.items(gstin=COMPANY_GSTIN), [])
