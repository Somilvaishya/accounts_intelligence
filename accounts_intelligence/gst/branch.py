"""Branches as Cost Centers (Business Needed Solutions' Cost Center branch mode).

In that mode a branch is a leaf Cost Center with a linked address, and so a
GSTIN; one branch per GSTIN may be marked primary. Everything here returns
None (or empty) in Location mode or without Business Needed Solutions, so
callers keep their own behaviour there.
"""

import frappe


def _api():
	if "business_needed_solutions" not in frappe.get_installed_apps():
		return None
	from business_needed_solutions.bns_branch_accounting import branch

	return branch if branch.is_cost_center_mode() else None


def branch_gstins(company: str) -> dict[str, str]:
	"""{branch Cost Center: the GSTIN of its address} for the company's leaf cost centres (Cost Center mode only)."""
	api = _api()
	if not api:
		return {}
	out = {}
	for name in frappe.get_all(
		"Cost Center", filters={"company": company, "is_group": 0, "disabled": 0}, pluck="name"
	):
		gstin = api.get_branch_details(name).gstin
		if gstin:
			out[name] = gstin
	return out


def primary_branch(company: str, gstin: str) -> str | None:
	"""The branch marked GSTIN primary for this GSTIN (Cost Center mode only)."""
	api = _api()
	if not api or not gstin or not frappe.get_meta("Cost Center").has_field("is_gstin_primary"):
		return None
	for name in frappe.get_all(
		"Cost Center",
		filters={"company": company, "is_group": 0, "disabled": 0, "is_gstin_primary": 1},
		pluck="name",
		order_by="name asc",
	):
		if api.get_branch_details(name).gstin == gstin:
			return name
	return None
