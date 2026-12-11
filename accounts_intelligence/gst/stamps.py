"""Per-GSTIN stamps: when IMS rows last arrived and when IMS actions were last sent to the portal.

India Compliance keeps no time of the last IMS download, so the missing-data panel (missing.py) reads
these: a GST Inward Supply row saved from an IMS download stamps "last IMS row received", whether the
download came from our pull or from India Compliance's own tool; a successful upload through the IMS
guard stamps "last IMS upload". Each GSTIN is stamped at most once per request.
"""

import frappe
from frappe.utils import now_datetime

from accounts_intelligence import gst

STATUS = "Accounts Intelligence GSTIN Status"


def reset_request_cache():
	frappe.local.ai_gst_stamped = set()


def stamp(gstin: str, field: str):
	"""Set field to now on the GSTIN's status row, creating the row the first time."""
	if not gstin:
		return
	done = getattr(frappe.local, "ai_gst_stamped", None)
	if done is None:
		done = frappe.local.ai_gst_stamped = set()
	if (gstin, field) in done:
		return
	done.add((gstin, field))
	from accounts_intelligence.gst import cache

	cache.bump([gstin])
	at = now_datetime()
	if frappe.db.exists(STATUS, gstin):
		frappe.db.set_value(STATUS, gstin, field, at, update_modified=False)
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": gstin, field: at}).insert(ignore_permissions=True)


def on_inward_update(doc, method=None):
	"""GST Inward Supply on_update: a row an IMS download created or changed stamps its GSTIN. A row saved by a
	GSTR-2B download (its IMS values unchanged) does not. Never stops India Compliance's own save."""
	try:
		if not doc.get("is_downloaded_from_ims") or not gst.enabled():
			return
		before = doc.get_doc_before_save()
		if (
			before is None
			or not before.get("is_downloaded_from_ims")
			or before.get("previous_ims_action") != doc.get("previous_ims_action")
		):
			stamp(doc.company_gstin, "last_ims_received")
	except Exception:
		frappe.log_error(title="Accounts Intelligence: GSTIN stamp failed", defer_insert=True)
