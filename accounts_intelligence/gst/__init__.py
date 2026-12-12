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
# A bill that was ready for a GSTR-3B already filed without it, claimed late in an open period (a conscious
# late claim; the chain allows a claim later than the earliest period only with a reason).
MISSED_EARLIER = "Missed in an earlier return"
DEFER_REASONS = [
	AWAITING_PORTAL,
	"Goods/services not received - Sec 16(2)(b)",
	"Payment pending over 180 days - Rule 37",
	"Disputed / supplier to issue CN",
	"Supplier to amend",
	MISSED_EARLIER,
	"Other",
]


def ic_installed() -> bool:
	return "india_compliance" in frappe.get_installed_apps()


def enabled() -> bool:
	"""GST control is on: India Compliance and this app are installed on the site and the setting is ticked.

	The app check comes first: a worker process serves many sites, and India Compliance's wrapped function
	(coupling.py) runs on sites without this app too."""
	apps = frappe.get_installed_apps()
	if "india_compliance" not in apps or "accounts_intelligence" not in apps:
		return False
	return bool(cint(frappe.db.get_single_value(SETTINGS, "gst_enabled")))


def site_company() -> str | None:
	"""The company this site represents: the Default Company in Global Defaults, or the only company.

	Read from the site's own settings, never through the user's defaults or permissions, so every user and
	every job sees the same set of controlled bills."""
	company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_default(
		"company"
	)
	if company:
		return company
	names = frappe.get_all("Company", pluck="name", limit=2)
	return names[0] if len(names) == 1 else None


def default_start_period() -> str:
	"""April of the current financial year."""
	today = getdate()
	return f"04{today.year if today.month >= 4 else today.year - 1}"


def start_period() -> str:
	"""The first GSTR-3B period (MMYYYY) under control. Stored when control is turned on (settings), so it
	does not move each April; the default applies only before that."""
	return frappe.db.get_single_value(SETTINGS, "gst_start_period") or default_start_period()


EXACT = 0.01


def tolerance() -> float:
	"""The difference per tax head, in rupees, from which two amounts differ (every check reads "differs" as
	>= tolerance): the setting; 0 set on purpose means exact, to the paisa (0.01: amounts are kept to two decimals); ₹1
	only when it was never set."""
	value = flt(frappe.db.get_single_value(SETTINGS, "gst_tolerance"))
	if value > 0:
		return value
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = 'gst_tolerance'", SETTINGS
	)
	return 1.0 if not stored or stored[0][0] in (None, "") else EXACT


def company_pan(company: str) -> str | None:
	"""The company's PAN (India Compliance's Company.pan), upper-cased; None when not set."""
	if not company or not frappe.get_meta("Company").has_field("pan"):
		return None
	pan = frappe.db.get_value("Company", company, "pan")
	return (pan or "").strip().upper() or None


def _pan_of(gstin: str) -> str:
	return (gstin or "")[2:12].upper()


def company_gstins(company: str) -> list[str]:
	"""The company's own GSTINs: those on its addresses that carry the PAN of its Company record. A GSTIN of
	another PAN on one of its addresses is a setup mistake (foreign_gstins), not one of its registrations.
	Without a PAN on the company none is the company's: none is guessed (owner, 2026-12-12)."""
	pan = company_pan(company)
	if not pan:
		return []
	return [g for g in address_gstins(company) if _pan_of(g) == pan]


def is_own_gstin(gstin: str | None) -> bool:
	"""The GSTIN is one of the site company's own (company_gstins): not blank, not another PAN's. Read once inside a
	periods.cached() block (bulk work), else each time."""
	if not gstin:
		return False
	from accounts_intelligence.gst import periods

	cache = periods._cache()
	key = ("own_gstins",)
	if cache is not None and key in cache:
		own = cache[key]
	else:
		own = set(company_gstins(site_company()))
		if cache is not None:
			cache[key] = own
	return gstin in own


ISD_CATEGORY = "Input Service Distributor"


def isd_gstins(company: str | None) -> list[str]:
	"""The company's own GSTINs registered as input service distributor (a company address of that GST category)."""
	if not company:
		return []
	own = set(company_gstins(company))
	found = frappe.db.sql_list(
		"""
		select distinct address.gstin
		from `tabAddress` address
		join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where link.link_doctype = 'Company' and link.link_name = %s and address.gst_category = %s
			and ifnull(address.gstin, '') != '' and address.disabled = 0
		order by address.gstin
		""",
		(company, ISD_CATEGORY),
	)
	return [g for g in found if g in own]


def is_isd(gstin: str | None) -> bool:
	"""The GSTIN is the company's input service distributor registration (round 3, R7): it files GSTR-6 and distributes
	its credit, so it has no GSTR-1 / GSTR-3B, claims or GSTR-2B. Read once inside a periods.cached() block."""
	if not gstin:
		return False
	from accounts_intelligence.gst import periods

	cache = periods._cache()
	key = ("isd_gstins",)
	if cache is not None and key in cache:
		found = cache[key]
	else:
		found = set(isd_gstins(site_company()))
		if cache is not None:
			cache[key] = found
	return gstin in found


def registered_from(gstin: str | None) -> str | None:
	"""The month (MMYYYY) the GSTIN was registered in, by India Compliance's GSTIN record (registration_date), or None
	when not known (round 3, R14: no return, GSTR-2B or filing status is owed before it). Read once inside a
	periods.cached() block."""
	if not gstin:
		return None
	from accounts_intelligence.gst import periods

	cache = periods._cache()
	key = ("registered_from", gstin)
	if cache is not None and key in cache:
		return cache[key]
	value = None
	if frappe.db.exists("DocType", "GSTIN") and frappe.get_meta("GSTIN").has_field("registration_date"):
		day = frappe.db.get_value("GSTIN", gstin, "registration_date")
		value = periods.period_of(day) if day else None
	if cache is not None:
		cache[key] = value
	return value


def first_period(gstin: str | None) -> str:
	"""The first month the GSTIN is under control: the GST start period, or its registration month when later."""
	from accounts_intelligence.gst import periods

	start, registered = start_period(), registered_from(gstin)
	return registered if registered and periods.key(registered) > periods.key(start) else start


def return_gstins(gstin: str | None = None) -> list[str]:
	"""The GSTINs that file GSTR-1 and GSTR-3B: the one given, or the company's own, without an input service
	distributor registration (is_isd)."""
	found = [gstin] if gstin else company_gstins(site_company())
	return [g for g in found if not is_isd(g)]


def foreign_gstins(company: str) -> list[dict]:
	"""GSTINs on the company's addresses that belong to another PAN, with the addresses carrying them."""
	pan = company_pan(company)
	if not pan:
		return []
	rows = frappe.db.sql(
		"""
		select address.gstin, address.name as address
		from `tabAddress` address
		join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where link.link_doctype = 'Company' and link.link_name = %s
			and ifnull(address.gstin, '') != '' and address.disabled = 0
		order by address.gstin, address.name
		""",
		company,
		as_dict=True,
	)
	found = {}
	for row in rows:
		if _pan_of(row.gstin) != pan:
			found.setdefault(row.gstin, {"gstin": row.gstin, "pan": _pan_of(row.gstin), "addresses": []})
			found[row.gstin]["addresses"].append(row.address)
	return list(found.values())


def address_gstins(company: str) -> list[str]:
	"""Every GSTIN on the company's addresses (read directly: no user permission applies)."""
	if not company:
		return []
	return frappe.db.sql_list(
		"""
		select distinct address.gstin
		from `tabAddress` address
		join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where link.link_doctype = 'Company' and link.link_name = %s
			and ifnull(address.gstin, '') != '' and address.disabled = 0
		order by address.gstin
		""",
		company,
	)


def moved_from(doc):
	"""(posting_date, company_gstin) the document had before this save when either changed (a change after
	submit), else None: the period it left is changed as well as the one it is in."""
	before = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
	if not before or not before.get("posting_date"):
		return None
	old = (before.get("posting_date"), before.get("company_gstin"))
	if (str(old[0]), old[1]) == (str(doc.get("posting_date")), doc.get("company_gstin")):
		return None
	return old


def money(amount) -> str:
	"""An amount in a message, as the pages show money: ₹ and Indian grouping (₹12,34,567.89; -₹1,000.00)."""
	value = round(flt(amount), 2)
	whole, paise = f"{abs(value):.2f}".split(".")
	head, tail = whole[:-3], whole[-3:]
	groups = []
	while len(head) > 2:
		groups.insert(0, head[-2:])
		head = head[:-2]
	if head:
		groups.insert(0, head)
	text = ",".join([*groups, tail]) if groups else tail
	return f"{'-' if value < 0 else ''}₹{text}.{paise}"
