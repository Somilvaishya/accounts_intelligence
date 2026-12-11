"""The opening register: the claim state of bills that existed before GST control was turned on.

A submitted bill India Compliance shows as claimed in a filed GSTR-3B period (its ITC Claim Period, mapped to
the quarter for a quarterly filer) becomes Claimed in that period, source "Opening (IC)". Every other bill
that can carry ITC becomes Unclaimed, with ITC Claim Period "Deferred"; bills that carry none are marked
Not claimable and keep India Compliance's period. Bills that already have an ITC Status are left alone, so
running it again changes nothing.

Opening claims on or after the GST start period are a starting point only: those periods stay open to
correction until their filed GSTR-3B ties out. Earlier periods are locked and shown for information.
"""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods, register

BATCH = 500


def run(company: str | None = None) -> dict:
	"""Set the register on every submitted bill of the company that has no ITC Status yet."""
	counts = {"claimed": 0, "unclaimed": 0, "not_claimable": 0}
	if not gst.enabled():
		return counts
	company = company or gst.site_company()
	if not company:
		return counts
	filed = {}
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={"company": company, "docstatus": 1, "ai_itc_status": ["in", ["", None]]},
			pluck="name",
			order_by="name",
		)
		for start in range(0, len(names), BATCH):
			groups = _groups(doctype, names[start : start + BATCH], filed)
			for (status, claimed_in), group in groups.items():
				source = gst.SOURCE_OPENING if status == gst.STATUS_CLAIMED else None
				register._write(
					doctype, group, status, claimed_in, source, comment=status != gst.STATUS_NOT_CLAIMABLE
				)
				register.log("Opening", doctype, group, period=claimed_in, message=status)
				key = {
					gst.STATUS_CLAIMED: "claimed",
					gst.STATUS_UNCLAIMED: "unclaimed",
					gst.STATUS_NOT_CLAIMABLE: "not_claimable",
				}[status]
				counts[key] += len(group)
	return counts


def _groups(doctype, names, filed) -> dict[tuple, list[str]]:
	"""Bills grouped by the register state they open with: {(status, claimed_in): [names]}."""
	groups = {}
	for name, row in bills.load(doctype, names).items():
		if row.cls not in bills.CLAIMABLE:
			state = (gst.STATUS_NOT_CLAIMABLE, None)
		elif not bills.is_controlled(doctype, row):
			continue
		else:
			state = (gst.STATUS_UNCLAIMED, None)
			period = row.itc_claim_period
			if periods.is_valid(period):
				gstin = row.company_gstin
				if gstin not in filed:
					filed[gstin] = periods.filed_periods(gstin)
				claimed_in = periods.return_period(gstin, period)
				if claimed_in in filed[gstin]:
					state = (gst.STATUS_CLAIMED, claimed_in)
		groups.setdefault(state, []).append(name)
	return groups
