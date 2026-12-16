"""The GST Manager role: every GST action of the GST section (portal login, pulls, IMS, claims, explanations,
notices) and read only access to what GST work reads: the sales and purchase documents behind the returns, India
Compliance's GST records and its GST reports (the GST Sales and Purchase Registers among them).

It makes, changes, submits and cancels no document: a GST Manager who should also make invoices or journal entries
(a reversal is booked as a draft journal entry) needs Accounts User or another role for that. GST settings stay with
Accounts Manager and System Manager. Two exceptions are GST actions, not document edits: claiming or deferring a
bill's ITC (register.py: read on the bill is enough for this role) and the write right India Compliance checks on
its IMS and matching tools, which change no document themselves.

setup runs after install and every migrate where India Compliance is installed: it makes the role, adds one Custom
DocPerm per doctype (the Role Permissions Manager's way, so the doctype's other rules stay as they are) and adds the
role to each report's Custom Role. A rule the role already has is left as it is, so a narrower rule made by hand
stays. remove (before uninstall) takes every grant back."""

import frappe

from accounts_intelligence import gst

GST_MANAGER = "GST Manager"

RIGHTS = ("read", "write", "create", "delete", "submit", "cancel", "amend", "report", "export", "import", "share",
		  "print", "email", "select")  # fmt: skip
DOCUMENT = ("read", "report", "export", "print")  # see it, run reports on it, export or print it
RECORD = ("read", "report", "export")
GRANTS = {
	# India Compliance finds a GSTIN's company only for a user who may read Company (get_party_for_gstin), before a
	# portal login or anything else of that GSTIN
	"Company": ("read",),
	# ERPNext documents behind the returns
	"Sales Invoice": DOCUMENT,
	"Purchase Invoice": DOCUMENT,
	"Payment Entry": DOCUMENT,  # GST on advances
	"Journal Entry": DOCUMENT,  # reversals, reclaims, GST payments
	"GL Entry": RECORD,  # GST Balance
	"Subcontracting Order": DOCUMENT,  # job work (ITC-04)
	# India Compliance's GST documents and records
	"Bill of Entry": DOCUMENT,
	"ISD Distribution Invoice": DOCUMENT,
	"ISD Recipient Invoice": DOCUMENT,
	"GST Inward Supply": RECORD,  # also India Compliance's check on a portal login (validate_gstin_permission)
	"GSTR Import Log": RECORD,
	"GSTIN": RECORD,
	"PAN": RECORD,
	"e-Invoice Log": RECORD,
	"e-Waybill Log": RECORD,
	"Turnover Record": ("read", "report"),
	"GSTR 3B Report": ("read",),
	"GST Settings": ("read",),
	"GSTR-1": ("read",),
	"GST Return Export": ("read",),
	# India Compliance checks write on these before an IMS action, an upload or a match
	"GST Invoice Management System": ("read", "write"),
	"Purchase Reconciliation Tool": ("read", "write"),
	"GST Return Log": ("read", "write", "report", "export"),
}
# India Compliance's GST reports (not its TDS reports, the audit trail or the API usage)
REPORTS = (
	"GST Sales Register",
	"GST Purchase Register",
	"GSTR-3B Details",
	"GST Balance",
	"GST Account-wise Summary",
	"GST Advance Detail",
	"GST Tax Rate-wise Summary",
	"HSN-wise-summary of outward supplies",
	"HSN-wise-summary of inward supplies",
	"Summary of ITC Availed",
	"Bill of Entry Summary",
	"ISD Invoice Register",
	"e-Invoice Summary",
	"GSTIN Status",
	"GST Job Work Stock Movement",
)


def setup():
	"""Make the role and its grants where India Compliance is installed. Safe to repeat."""
	if not gst.ic_installed():
		return
	if not frappe.db.exists("Role", GST_MANAGER):
		frappe.get_doc({"doctype": "Role", "role_name": GST_MANAGER, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	for doctype, rights in GRANTS.items():
		if frappe.db.exists("DocType", doctype):
			_grant(doctype, rights)
	for report in REPORTS:
		if frappe.db.exists("Report", report):
			_open_report(report)


def remove():
	"""Take back the grants setup made (the role itself stays: users may hold it)."""
	for doctype in GRANTS:
		if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": GST_MANAGER}):
			frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": GST_MANAGER})
			frappe.clear_cache(doctype=doctype)
	for report in REPORTS:
		custom = frappe.db.get_value("Custom Role", {"report": report})
		if custom:
			frappe.db.delete("Has Role", {"parent": custom, "parenttype": "Custom Role", "role": GST_MANAGER})


def _grant(doctype: str, rights: tuple):
	from frappe.permissions import setup_custom_perms

	if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": GST_MANAGER, "permlevel": 0}):
		return
	setup_custom_perms(doctype)  # the first custom rule on a doctype copies its own rules first
	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": GST_MANAGER,
			"permlevel": 0,
			**{right: int(right in rights) for right in RIGHTS},
		}
	).insert(ignore_permissions=True)


def _open_report(report: str):
	"""Add the role to the report's Custom Role, made from the report's own roles when there is none (a Custom Role
	replaces them). A report open to everyone (no roles) is left as it is."""
	name = frappe.db.get_value("Custom Role", {"report": report})
	if name:
		doc = frappe.get_doc("Custom Role", name)
		if any(row.role == GST_MANAGER for row in doc.roles):
			return
	else:
		roles = frappe.get_all("Has Role", {"parent": report, "parenttype": "Report"}, pluck="role")
		if not roles:
			return
		doc = frappe.get_doc(
			{"doctype": "Custom Role", "report": report, "roles": [{"role": r} for r in roles]}
		)
	doc.append("roles", {"role": GST_MANAGER})
	doc.save(ignore_permissions=True)
