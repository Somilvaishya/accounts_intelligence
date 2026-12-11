"""Endpoints of the GST section. Every endpoint checks roles on the server (spec section 12):

view                         Accounts User, Accounts Manager, Accounts Intelligence User / Manager, System Manager
explain / reopen a red item  Accounts Manager, Accounts Intelligence Manager, System Manager
claim, IMS, pulls            Accounts Manager, System Manager (plus India Compliance's own checks)
"""

import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from accounts_intelligence.gst import register

REVIEW = "Accounts Intelligence GST Review"
VIEW_ROLES = (
	"Accounts User",
	"Accounts Manager",
	"Accounts Intelligence User",
	"Accounts Intelligence Manager",
	"System Manager",
)
EXPLAIN_ROLES = ("Accounts Manager", "Accounts Intelligence Manager", "System Manager")
ACT_ROLES = ("Accounts Manager", "System Manager")
RULE = re.compile(r"^(R([1-9]|1[0-6])|D[1-7])$")
REASONS = ("Timing difference", "Supplier to correct", "Accepted risk", "Wrong match", "Other")


def require(roles):
	"""PermissionError unless the user has one of roles (Administrator always passes)."""
	frappe.only_for(list(roles))


@frappe.whitelist(methods=["POST"])
def explain(rule: str, reference_doctype: str, reference_name: str, reason: str, note: str, gstin: str | None = None,
			period: str | None = None) -> str:  # fmt: skip
	"""Explain a red item: it stays listed, marked Explained. Returns the review's name."""
	require(EXPLAIN_ROLES)
	if not RULE.match(rule or ""):
		frappe.throw(_("{0} is not a GST red-list rule.").format(rule))
	if reason not in REASONS:
		frappe.throw(_("{0} is not a reason.").format(reason))
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write a note: an explanation needs one."))
	if not frappe.db.exists(reference_doctype, reference_name):
		frappe.throw(_("{0} {1} not found.").format(reference_doctype, reference_name))
	values = {
		"status": "Explained",
		"reason": reason,
		"note": note,
		"explained_by": frappe.session.user,
		"explained_on": now_datetime(),
		"gstin": gstin,
		"period": period,
	}
	key = {"rule": rule, "reference_doctype": reference_doctype, "reference_name": reference_name}
	name = frappe.db.get_value(REVIEW, key)
	if name:
		review = frappe.get_doc(REVIEW, name)
		review.update(values)
		review.save(ignore_permissions=True)
	else:
		review = frappe.get_doc({"doctype": REVIEW, **key, **values}).insert(ignore_permissions=True)
	register.log(
		"Explain", reference_doctype, [reference_name], period=period, message=f"{rule}: {reason}. {note}"
	)
	return review.name


@frappe.whitelist(methods=["POST"])
def reopen(review: str):
	"""Take an explanation back: the item is red again."""
	require(EXPLAIN_ROLES)
	doc = frappe.get_doc(REVIEW, review)
	doc.status = "Reopened"
	doc.save(ignore_permissions=True)
	register.log("Reopen", doc.reference_doctype, [doc.reference_name], period=doc.period, message=doc.rule)
