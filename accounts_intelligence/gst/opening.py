"""The opening register: the claim state of bills that existed before GST control was turned on.

A submitted bill whose India Compliance ITC Claim Period (mapped to the quarter for a quarterly filer) is a
filed GSTR-3B period, or any period before the GST start period, becomes Claimed in that period, source
"Opening (IC)": history before control is taken as India Compliance has it, never wiped, even where its
filing status was never fetched. Every other bill that can carry ITC becomes Unclaimed, with ITC Claim
Period "Deferred"; the value India Compliance had is kept in the GST Log. Bills that carry no ITC are marked
Not claimable and keep India Compliance's period. Bills that already have an ITC Status are left alone, so
running it again changes nothing.

Opening claims on or after the GST start period are a starting point only: those periods stay open to
correction until their filed GSTR-3B ties out. Earlier periods are locked and shown for information.
"""

import json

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
	start_key = periods.key(gst.start_period())
	with periods.cached():
		for doctype in gst.DOCTYPES:
			names = frappe.get_all(
				doctype,
				filters={"company": company, "docstatus": 1, "ai_itc_status": ["in", ["", None]]},
				pluck="name",
				order_by="name",
			)
			for start in range(0, len(names), BATCH):
				_open(doctype, names[start : start + BATCH], start_key, counts)
	return counts


def _open(doctype, names, start_key, counts):
	groups = _groups(doctype, names, start_key)
	for (status, claimed_in), group in groups.items():
		names_only = [name for name, _old in group]
		source = gst.SOURCE_OPENING if status == gst.STATUS_CLAIMED else None
		register._write(
			doctype, names_only, status, claimed_in, source, comment=status != gst.STATUS_NOT_CLAIMABLE
		)
		message = status
		if status == gst.STATUS_UNCLAIMED:
			was = {name: old for name, old in group if old != gst.DEFERRED}
			if was:
				message += "; ITC Claim Period before: " + json.dumps(was)
		register.log("Opening", doctype, names_only, period=claimed_in, message=message)
		key = {
			gst.STATUS_CLAIMED: "claimed",
			gst.STATUS_UNCLAIMED: "unclaimed",
			gst.STATUS_NOT_CLAIMABLE: "not_claimable",
		}[status]
		counts[key] += len(group)


def _groups(doctype, names, start_key) -> dict[tuple, list[tuple]]:
	"""Bills grouped by the register state they open with: {(status, claimed_in): [(name, IC's period)]}."""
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
				claimed_in = periods.return_period(gstin, period)
				if periods.key(claimed_in) < start_key or claimed_in in periods.filed_periods(gstin):
					state = (gst.STATUS_CLAIMED, claimed_in)
		groups.setdefault(state, []).append((name, row.itc_claim_period))
	return groups
