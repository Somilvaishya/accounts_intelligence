"""GSTIN diagnostics (round 6, owner points 5 and 6): every GSTIN on the company's addresses — or of the company's PAN
wherever India Compliance keeps one — with where it is (location), what it is (category), whether GST control counts it
as the company's (gst.company_gstins) and, when not, why. So a registration that does not show (the owner's Delhi ISD)
names the reason:

- no PAN on the Company record: no GSTIN counts until it is set (owner, 2026-12-12);
- another PAN: its address is named, never the GSTIN (owner, 2026-12-12);
- every address carrying it is disabled;
- its enabled, linked address stores it with a space or in small letters (written past India Compliance's check):
  GST control reads a GSTIN exactly as stored;
- its address is not linked to the company (Links table), is linked to another Company of the same PAN, or belongs
  to a supplier / customer only (an ISD set up as the units' supplier for its ISD invoices);
- it is on no address at all: only on the Company record's GSTIN field, in GST Settings' portal credentials, or as the
  distributor of ISD credit in GSTR-2B / ISD Recipient Invoices.

A counted GSTIN that other GSTINs of the company receive ISD credit from while its address says another category gets a
note: GST control treats it as a regular registration (returns, claims) until its address says Input Service
Distributor (round 3, R7). Nothing here writes.
"""

import frappe
from frappe import _

from accounts_intelligence import gst

CATEGORY = {
	"Registered Regular": "Regular",
	gst.ISD_CATEGORY: "ISD",
	"Registered Composition": "Composition",
	"SEZ": "SEZ",
	"Overseas": "Overseas",
	"Deemed Export": "Deemed Export",
	"UIN Holders": "UIN holder",
	"Tax Deductor": "Tax deductor",
	"Tax Collector": "Tax collector",
	"Unregistered": "Unregistered",
}
GSTIN_LENGTH = 15


def _clean(gstin) -> str:
	return (gstin or "").strip().upper()


def _addresses(company: str, pan: str | None) -> list[dict]:
	"""Addresses with a GSTIN that are the company's (linked to it, or marked as a company address) or carry its PAN,
	each with its links [(link_doctype, link_name)]."""
	names = frappe.db.sql_list(
		"""
		select distinct address.name
		from `tabAddress` address
		left join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where ifnull(address.gstin, '') != ''
			and (address.is_your_company_address = 1
				or (link.link_doctype = 'Company' and link.link_name = %(company)s)
				or (%(pan)s != '' and upper(substring(trim(address.gstin), 3, 10)) = %(pan)s))
		""",
		{"company": company, "pan": pan or ""},
	)
	if not names:
		return []
	rows = frappe.get_all(
		"Address",
		filters={"name": ["in", names]},
		fields=["name", "address_title", "city", "state", "gstin", "gst_category", "disabled",
				"is_your_company_address", "is_primary_address"],  # fmt: skip
		order_by="is_primary_address desc, name asc",
	)
	links = {}
	for link in frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "parent": ["in", names]},
		fields=["parent", "link_doctype", "link_name"],
		order_by="idx asc",
	):
		links.setdefault(link.parent, []).append((link.link_doctype, link.link_name))
	for row in rows:
		row["typed"] = row.gstin or ""
		row["gstin"] = _clean(row.gstin)
		row["links"] = links.get(row.name, [])
		row["linked"] = ("Company", company) in row["links"]
	return rows


def location_of(address: dict | None, company: str | None) -> str | None:
	"""Where a registration is: its address's title, or its city when the title is blank or the company's name."""
	if not address:
		return None
	title = (address.get("address_title") or "").strip()
	if title and title != company:
		return title
	return (address.get("city") or "").strip() or title or None


def _state(gstin: str, address: dict | None) -> str | None:
	try:
		from india_compliance.gst_india.utils import get_state

		state = get_state(gstin[:2])
	except Exception:
		state = None
	return state or (address or {}).get("state") or None


def _isd_sources(company: str, pan: str) -> dict[str, set]:
	"""{GSTIN of the company's PAN: the company GSTINs receiving ISD credit from it} — GSTR-2B / IMS ISD documents and
	ISD Recipient Invoices."""
	found = {}
	for row in frappe.db.sql(
		"""
		select distinct upper(trim(supplier_gstin)) as source, company_gstin as target
		from `tabGST Inward Supply`
		where classification in ('ISD', 'ISDA') and upper(substring(trim(supplier_gstin), 3, 10)) = %s
		""",
		pan,
		as_dict=True,
	):
		found.setdefault(row.source, set()).add(row.target)
	if frappe.db.exists("DocType", "ISD Recipient Invoice"):
		for row in frappe.db.sql(
			"""
			select distinct upper(trim(party_gstin)) as source, company_gstin as target
			from `tabISD Recipient Invoice`
			where docstatus < 2 and company = %s and upper(substring(trim(party_gstin), 3, 10)) = %s
			""",
			(company, pan),
			as_dict=True,
		):
			found.setdefault(row.source, set()).add(row.target)
	return found


def _elsewhere(company: str, pan: str) -> dict[str, str]:
	"""{GSTIN of the company's PAN: where India Compliance keeps it} on no address: the Company record's GSTIN field and
	GST Settings' portal credentials of the company."""
	found = {}
	if frappe.get_meta("Company").has_field("gstin"):
		gstin = _clean(frappe.db.get_value("Company", company, "gstin"))
		if gstin and gstin[2:12] == pan:
			found[gstin] = _("It is only on the Company record {0} (its GSTIN field), on no company address.").format(company)
	if frappe.db.exists("DocType", "GST Credential"):
		for gstin in frappe.get_all(
			"GST Credential", filters={"parenttype": "GST Settings", "company": company}, pluck="gstin"
		):
			gstin = _clean(gstin)
			if gstin and gstin[2:12] == pan:
				found.setdefault(
					gstin, _("It has GST portal credentials in GST Settings but is on no company address.")
				)
	return found


def _why_not(gstin: str, addresses: list[dict], company: str) -> str:
	"""Why a GSTIN of the company's PAN with these addresses is not counted (gst.company_gstins: an enabled address
	linked to the company)."""
	if len(gstin) != GSTIN_LENGTH:
		return _("{0} is not a valid GSTIN ({1} characters): correct it on address {2}.").format(
			gstin, GSTIN_LENGTH, ", ".join(a.name for a in addresses)
		)
	linked = [a for a in addresses if a.linked]
	mistyped = [a for a in linked if not a.disabled and a.typed != gstin]
	if mistyped:
		# counted GSTINs are read exactly as stored: one written past India Compliance's check (a space, small letters)
		return _("Address {0} carries the GSTIN as \"{1}\": retype it as {2}, in capitals with no spaces (GST control "
				 "reads it exactly as stored).").format(", ".join(a.name for a in mistyped), mistyped[0].typed, gstin)  # fmt: skip
	if linked:
		return _("Address {0} is disabled: enable it (or link an enabled address carrying {1} to {2}).").format(
			", ".join(a.name for a in linked), gstin, company
		)
	companies = sorted({n for a in addresses for d, n in a.links if d == "Company"})
	if companies:
		return _("Address {0} is linked to company {1}, not to {2} (the company this site controls): add {2} to its "
				 "Links table.").format(", ".join(a.name for a in addresses), ", ".join(companies), company)  # fmt: skip
	marked = [a for a in addresses if a.is_your_company_address]
	if marked:
		return _("Address {0} is marked as a company address but is not linked to {1}: add {1} to its Links table.").format(
			", ".join(a.name for a in marked), company
		)
	parties = sorted({f"{d} {n}" for a in addresses for d, n in a.links}) or [_("no one")]
	return _("Address {0} belongs to {1} only, not to {2}: if {3} is the company's own registration, add {2} to the "
			 "address's Links table and tick \"Is Your Company Address\".").format(
		", ".join(a.name for a in addresses), ", ".join(parties), company, gstin
	)  # fmt: skip


def _row(gstin, address, addresses, company, category, counted, why, note=None) -> dict:
	return {
		"gstin": gstin,
		"address": address.name if address else None,
		"addresses": [a.name for a in addresses],
		"state": _state(gstin, address) if gstin else (address.state if address else None),
		"location": location_of(address, company),
		"category": category,
		"isd": category == "ISD",
		"counted": counted,
		"why": why,
		"note": note,
	}


def setup() -> list[dict]:
	"""Every GSTIN of the site's company (module docstring): counted ones first in GSTIN order, then the rest."""
	if not gst.ic_installed():
		return []
	company = gst.site_company()
	if not company:
		return []
	pan = gst.company_pan(company)
	own = set(gst.company_gstins(company))
	isd = set(gst.isd_gstins(company))
	addresses = _addresses(company, pan)
	rows = []
	by_gstin = {}
	for address in addresses:
		if pan and address.gstin[2:12] != pan:
			if address.linked or address.is_your_company_address:
				# owner, 2026-12-12: the address to fix, never the other PAN's GSTIN
				rows.append(_row(None, address, [address], company, CATEGORY.get(address.gst_category, address.gst_category),
								 False, _("Address {0} carries a GSTIN of another PAN, not the company's PAN {1}: it is "
										  "left out. Remove the GSTIN from the address, or unlink the address from {2}.")
								 .format(address.name, pan, company)))  # fmt: skip
			continue
		by_gstin.setdefault(address.gstin, []).append(address)
	sources = _isd_sources(company, pan) if pan else {}
	for gstin, found in by_gstin.items():
		counting = [a for a in found if a.linked and not a.disabled]
		shown = (counting or found)[0]
		if gstin in isd:
			category = "ISD"
		else:
			category = CATEGORY.get(shown.gst_category, shown.gst_category or None)
		if not pan:
			why = _("The Company record {0} has no PAN: no GSTIN counts as the company's until it is set (Company › "
					"PAN).").format(company)  # fmt: skip
			rows.append(_row(gstin, shown, found, company, category, False, why))
			continue
		if gstin in own:
			note = None
			if gstin in sources and gstin not in isd:
				note = _("{0} of the company receive ISD credit from it, but its address's GST category is {1}, not "
						 "Input Service Distributor: it is treated as a regular registration (returns, claims) until "
						 "the category is set on {2}.").format(", ".join(sorted(sources[gstin])),
																 shown.gst_category or _("blank"), shown.name)  # fmt: skip
			rows.append(_row(gstin, shown, found, company, category, True, None, note))
		else:
			rows.append(_row(gstin, shown, found, company, category, False, _why_not(gstin, found, company)))
	if pan:
		elsewhere = _elsewhere(company, pan)
		for gstin, targets in sources.items():
			if gstin not in by_gstin:
				elsewhere[gstin] = _("{0} of the company receive ISD credit from it (GSTR-2B / ISD Recipient Invoices), "
									 "but it is on no company address: add an address with GST category Input Service "
									 "Distributor linked to {1}.").format(", ".join(sorted(targets)), company)  # fmt: skip
		for gstin, why in elsewhere.items():
			if gstin not in by_gstin:
				category = "ISD" if gstin in sources else None
				rows.append(_row(gstin, None, [], company, category, False, why))
	rows.sort(key=lambda r: (not r["counted"], r["gstin"] or "~", r["address"] or ""))
	return rows


def locations(company: str | None) -> dict[str, str | None]:
	"""{own GSTIN: location} (boot.gstins[].location)."""
	if not company:
		return {}
	own = set(gst.company_gstins(company))
	found = {}
	for address in _addresses(company, gst.company_pan(company)):
		if address.gstin in own and address.linked and not address.disabled and address.gstin not in found:
			found[address.gstin] = location_of(address, company)
	return found


def state_labels(company: str | None) -> dict[str, str | None]:
	"""{own GSTIN: what tells it apart from the company's other GSTINs of its state} (boot.gstins[].location).

	Owner 2026-12-20: the GSTIN filter named a registration by one of up to 20 addresses of its state (locations);
	the state names it. Two GSTINs of one state differ by "ISD" or by the registration number, the GSTIN's 13th
	character (the entity number under the PAN in that state); a GSTIN alone in its state has none."""
	if not company:
		return {}
	own = gst.company_gstins(company)
	isd = {gstin for gstin in own if gst.is_isd(gstin)}
	count, isds = {}, {}
	for gstin in own:
		count[gstin[:2]] = count.get(gstin[:2], 0) + 1
		isds[gstin[:2]] = isds.get(gstin[:2], 0) + (gstin in isd)
	labels = {}
	for gstin in own:
		state = gstin[:2]
		registration = _("Registration {0}").format(gstin[12])
		if count[state] < 2:
			labels[gstin] = None
		elif gstin in isd:
			labels[gstin] = "ISD" if isds[state] == 1 else f"ISD · {registration}"
		else:
			labels[gstin] = registration
	return labels

