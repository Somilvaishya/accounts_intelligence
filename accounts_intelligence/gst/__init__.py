"""GST ITC claim control.

Accounts Intelligence keeps its own register of which bills' input tax credit is claimed, and in which
GSTR-3B period, on every Purchase Invoice, Bill of Entry and ISD Recipient Invoice. India Compliance's
ITC Claim Period on the same bill always follows the register: the claimed period, or "Deferred" while the
bill is unclaimed. A bill is claimed only when the steps before it are complete (matched to the supplier's
document, accepted in IMS, uploaded, in GSTR-2B), and an IMS action that would break a claim is refused.

Everything here needs India Compliance; without it, or with GST control off in Accounts Intelligence
Settings, every hook returns at once and India Compliance works as before.
"""

import frappe
from frappe.utils import cint, flt, getdate

SETTINGS = "Accounts Intelligence Settings"
DOCTYPES = ("Purchase Invoice", "Bill of Entry", "ISD Recipient Invoice")

# India Compliance's value for "not claimed yet" (itc_claim.ITC_CLAIM_PERIOD_DEFERRED).
DEFERRED = "Deferred"

STATUS_UNCLAIMED = "Unclaimed"
STATUS_CLAIMED = "Claimed"
STATUS_NOT_CLAIMABLE = "Not claimable"
STATUSES = [STATUS_UNCLAIMED, STATUS_CLAIMED, STATUS_NOT_CLAIMABLE]

SOURCE_CLAIM = "Claim"
SOURCE_OPENING = "Opening (IC)"
SOURCES = [SOURCE_CLAIM, SOURCE_OPENING]

AWAITING_PORTAL = "Awaiting portal"
DEFER_REASONS = [
	AWAITING_PORTAL,
	"Goods/services not received – Sec 16(2)(b)",
	"Payment pending over 180 days – Rule 37",
	"Disputed / supplier to issue CN",
	"Supplier to amend",
	"Other",
]


def ic_installed() -> bool:
	return "india_compliance" in frappe.get_installed_apps()


def enabled() -> bool:
	"""GST control is on: India Compliance is installed and the setting is ticked."""
	return ic_installed() and bool(cint(frappe.db.get_single_value(SETTINGS, "gst_enabled")))


def site_company() -> str | None:
	"""The company this site represents: the Default Company in Global Defaults, or the only company."""
	company = frappe.defaults.get_global_default("company")
	if company:
		return company
	names = frappe.get_all("Company", pluck="name", limit=2)
	return names[0] if len(names) == 1 else None


def start_period() -> str:
	"""The first GSTR-3B period (MMYYYY) under control. Default: April of the current financial year."""
	value = frappe.db.get_single_value(SETTINGS, "gst_start_period")
	if value:
		return value
	today = getdate()
	return f"04{today.year if today.month >= 4 else today.year - 1}"


def tolerance() -> float:
	"""Largest difference per tax head treated as equal, in rupees. Default ₹1."""
	return flt(frappe.db.get_single_value(SETTINGS, "gst_tolerance")) or 1.0
