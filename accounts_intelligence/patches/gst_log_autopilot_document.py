"""Autopilot rows of the GST Log written before its Document field: the one document each is about, from its details
(link / accept: the supplier document; claim: the bill; draft: the journal entry), so the autopilot's indexed reads
(gst/autopilot.py: what it did once, its acceptances waiting to be uploaded) see them."""

import json

import frappe

LOG = "Accounts Intelligence GST Log"
KEYS = {"link": "inward", "accept": "inward", "claim": "bill", "draft": "journal_entry"}


def execute():
	meta = frappe.get_meta(LOG)
	if not (meta.has_field("source") and meta.has_field("document")):
		return
	for row in frappe.get_all(
		LOG, filters={"source": "Autopilot", "document": ["is", "not set"]}, fields=["name", "details"]
	):
		try:
			details = json.loads(row.details or "{}")
		except ValueError:
			continue
		document = details.get(KEYS.get(details.get("kind"), ""))
		if document:
			frappe.db.set_value(LOG, row.name, "document", document, update_modified=False)
