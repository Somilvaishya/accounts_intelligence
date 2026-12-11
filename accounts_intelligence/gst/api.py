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


@frappe.whitelist(methods=["POST"])
def set_filed_figures(gstin: str, period: str, figures: str | dict):
	"""Table 4 typed from a filed GSTR-3B, when it cannot be pulled from the portal."""
	require(EXPLAIN_ROLES)
	from accounts_intelligence.gst import tieout

	doc = tieout.set_filed_figures(gstin, period, frappe.parse_json(figures))
	register.log(
		"Tie-out",
		"Accounts Intelligence GST Period",
		[doc.name],
		period=period,
		message="Filed figures entered by hand",
	)
	return doc.status


@frappe.whitelist(methods=["POST"])
def explain_period(gstin: str, period: str, note: str):
	"""Accept a period's tie-out gap with a note: the period locks and the gap stays listed, explained."""
	require(EXPLAIN_ROLES)
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write a note: an explanation needs one."))
	from accounts_intelligence.gst import tieout

	doc = tieout.explain(gstin, period, note)
	review = frappe.db.get_value(REVIEW, {"rule": "R13", "reference_name": doc.name})
	values = {"status": "Explained", "reason": "Other", "note": note, "explained_by": frappe.session.user,
			  "explained_on": now_datetime(), "gstin": gstin, "period": period}  # fmt: skip
	if review:
		frappe.get_doc(REVIEW, review).update(values).save(ignore_permissions=True)
	else:
		frappe.get_doc(
			{
				"doctype": REVIEW,
				"rule": "R13",
				"reference_doctype": doc.doctype,
				"reference_name": doc.name,
				**values,
			}
		).insert(ignore_permissions=True)
	register.log("Explain", doc.doctype, [doc.name], period=period, message=f"R13: {note}")


@frappe.whitelist(methods=["POST"])
def reopen_period(gstin: str, period: str):
	"""Unlock a tied or explained period and tie it out again."""
	require(EXPLAIN_ROLES)
	from accounts_intelligence.gst import tieout

	name = tieout.name_of(gstin, period)
	review = frappe.db.get_value(REVIEW, {"rule": "R13", "reference_name": name})
	if review:
		frappe.db.set_value(REVIEW, review, "status", "Reopened")
	tieout.reopen(gstin, period)
	register.log(
		"Reopen", "Accounts Intelligence GST Period", [name], period=period, message="Period reopened"
	)


def _own_gstin(gstin: str):
	from accounts_intelligence import gst

	if gstin not in gst.company_gstins(gst.site_company()):
		frappe.throw(_("{0} is not a GSTIN of this company.").format(gstin))


@frappe.whitelist(methods=["POST"])
def pull_now(gstin: str):
	"""Fetch the GSTIN's portal data now, in the background."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	frappe.enqueue("accounts_intelligence.gst.pull.pull", queue="long", timeout=1800, gstin=gstin, force=True)


@frappe.whitelist(methods=["POST"])
def regenerate_2b(gstin: str, period: str):
	"""Regenerate the GSTIN's GSTR-2B for the period and download it again, in the background."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	frappe.enqueue(
		"accounts_intelligence.gst.pull.regenerate_2b", queue="long", timeout=900, gstin=gstin, period=period
	)


@frappe.whitelist(methods=["POST"])
def request_otp(gstin: str):
	"""Ask the portal for an OTP to log the GSTIN in (India Compliance's own call)."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from india_compliance.gst_india.utils.gstr_utils import request_otp as ic_request_otp

	return ic_request_otp(gstin)


@frappe.whitelist(methods=["POST"])
def authenticate_otp(gstin: str, otp: str):
	"""Log the GSTIN in with the OTP (India Compliance's own call)."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from india_compliance.gst_india.utils.gstr_utils import authenticate_otp as ic_authenticate_otp

	return ic_authenticate_otp(gstin, otp)
