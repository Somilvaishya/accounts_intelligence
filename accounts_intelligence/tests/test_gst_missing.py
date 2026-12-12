"""Tests for the missing-data panel: portal data a period needs that has not arrived (D1, D2, D4-D7)."""

import frappe
from frappe.utils import add_days, add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import missing, stamps
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, GSTTestCase, returns_checked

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
		"""The items of code (D2: GSTR-3B's only; a GSTR-1's D2 is tested apart) of period, or of any."""
		return [
			i
			for i in missing.items(gstin=COMPANY_GSTIN, today=today)
			if i["code"] == code and (period is None or i["period"] == period) and i.get("return_type", "GSTR-3B") == "GSTR-3B"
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

	def test_no_d1_or_d2_for_months_before_the_gstin_was_registered(self):
		"""Round 3, R14: a GSTIN registered in August 2026 (India Compliance's GSTIN registration_date) owes no GSTR-2B,
		GSTR-1 or GSTR-3B for April to July: no D1 / D2 for them, nor return periods."""
		from accounts_intelligence.gst.liability import gstr3b
		from accounts_intelligence.gst.sales import gstr1

		if frappe.db.exists("GSTIN", COMPANY_GSTIN):
			frappe.db.set_value("GSTIN", COMPANY_GSTIN, "registration_date", "2026-08-10")
		else:
			frappe.get_doc(
				{"doctype": "GSTIN", "gstin": COMPANY_GSTIN, "status": "Active", "registration_date": "2026-08-10"}
			).insert(ignore_permissions=True)
		found = missing.items(gstin=COMPANY_GSTIN, today="2026-12-21")
		months = {i["period"] for i in found if i["code"] in ("D1", "D2")}
		self.assertTrue(months)
		self.assertFalse(months & {"042026", "052026", "062026", "072026"}, months)
		self.assertIn("082026", months)
		self.assertEqual(gstr3b.return_periods(COMPANY_GSTIN)[0], "082026")
		self.assertEqual(gstr1.return_periods(COMPANY_GSTIN)[0], "082026")

	def test_d1_data_not_found_counts_as_downloaded(self):
		self.import_log("112026", data_not_found=1)
		self.assertEqual(self.codes("D1", "112026"), [])

	def test_d2_status_unknown_after_the_20th(self):
		self.assertEqual(self.codes("D2", "112026", today="2026-12-20"), [])
		self.assertEqual(self.codes("D2", "112026", today="2026-12-21")[0]["severity"], "red")
		returns_checked("2026-12-21 02:00:00")  # checked since its due date: known not filed, not D2
		self.assertEqual(self.codes("D2", "112026", today="2026-12-21"), [])
		returns_checked("2026-12-01 02:00:00")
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
			# owner 2026-12-12: only GSTINs of the company's PAN are shown: the item names the address, not the GSTIN
			self.assertEqual((item["gstin"], item["period"], item["severity"]), (None, None, "red"))
			pan = frappe.db.get_value("Company", COMPANY, "pan").upper()
			self.assertEqual(
				item["message"],
				f"Address(es) {address} of the company carry a GSTIN of another PAN, not the company's PAN {pan}: it "
				"is left out of GST control and shown nowhere.",
			)
			self.assertNotIn(SUPPLIER_GSTIN, frappe.as_json(item))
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


class TestMissingRoundTwo(GSTTestCase):
	"""Round 2 review: missing data reads the period records in one query, filed figures only where a table is
	parsed (item 1), and judges a quarterly filer's month by its quarter's return (item 4)."""

	setUp, codes, import_log, return_log = TestMissing.setUp, TestMissing.codes, TestMissing.import_log, TestMissing.return_log

	def test_period_records_in_one_query_filed_figures_only_when_parsed(self):
		from unittest.mock import patch

		from accounts_intelligence.gst import tieout
		from accounts_intelligence.tests.test_gst_tieout import retsum

		frappe.db.delete(tieout.DOCTYPE, {"gstin": COMPANY_GSTIN})
		for period in ("042026", "052026", "062026"):
			self.return_log(period)
		for period in ("042026", "052026"):
			frappe.get_doc({"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": period,
							"status": "Awaiting filed data"}).insert(ignore_permissions=True)  # fmt: skip
		frappe.get_doc({"doctype": tieout.DOCTYPE, "gstin": COMPANY_GSTIN, "period": "062026", "status": "Tied",
						"filed_json": frappe.as_json(retsum(full=True))}).insert(ignore_permissions=True)  # fmt: skip
		reads, real_get_value, real_get_all = [], frappe.db.get_value, frappe.get_all

		def get_value(doctype, *args, **kwargs):
			if doctype == tieout.DOCTYPE:
				reads.append(("get_value", args))
			return real_get_value(doctype, *args, **kwargs)

		def get_all(doctype, *args, **kwargs):
			if doctype == tieout.DOCTYPE:
				reads.append(("get_all", str(kwargs.get("fields")), str(kwargs.get("filters"))))
			return real_get_all(doctype, *args, **kwargs)

		with patch.object(frappe.db, "get_value", side_effect=get_value), patch.object(frappe, "get_all", side_effect=get_all):
			found = missing.items(gstin=COMPANY_GSTIN, today="2026-12-21")
		self.assertEqual({i["period"] for i in found if i["code"] == "D3"}, {"042026", "052026"})
		self.assertFalse([r for r in reads if r[0] == "get_value"], reads)
		with_json = [r for r in reads if "filed_json" in r[1]]
		self.assertEqual(len(with_json), 1, reads)  # one query, for the one period a table is read from
		self.assertIn("062026", with_json[0][2])
		self.assertNotIn("042026", with_json[0][2])

	def quarterly(self):
		frappe.get_doc({"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
						"return_period": "122026", "filing_status": "Filed", "acknowledgement_number": "AAQ",
						"filing_preference": "Quarterly"}).insert(ignore_permissions=True)  # fmt: skip

	def test_d5_not_for_a_month_of_a_filed_quarter(self):
		self.import_log("102026", last_updated_on=add_days(now_datetime(), -1))
		frappe.get_doc({"doctype": STATUS, "gstin": COMPANY_GSTIN, "last_ims_upload": now_datetime()}).insert(
			ignore_permissions=True
		)
		self.quarterly()
		self.assertEqual(self.codes("D5", "102026", today="2027-01-25"), [])
