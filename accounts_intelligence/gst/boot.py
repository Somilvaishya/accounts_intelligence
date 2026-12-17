"""What the desk needs to know about GST control at boot (hooks.boot_session)."""

import frappe

from accounts_intelligence import gst


def boot_session(bootinfo):
	"""bootinfo.ai_gst_enabled: while GST control is on, India Compliance's Purchase Reconciliation form
	leads to Accounts Intelligence's IMS page (public/js/gst_redirect.js); its IMS form opens on the desk as it
	is. Never raises: a failure here would stop the desk from loading for every user."""
	try:
		bootinfo.ai_gst_enabled = bool(gst.enabled())
	except Exception:
		bootinfo.ai_gst_enabled = False
		frappe.log_error(title="Accounts Intelligence: GST boot flag failed", defer_insert=True)
