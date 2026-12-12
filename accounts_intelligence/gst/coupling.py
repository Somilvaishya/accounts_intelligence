"""Keep India Compliance's automatic ITC Claim Period moves off the bills the register controls.

India Compliance moves a bill's ITC Claim Period on its own when it matches the bill to a supplier document
(reconciliation or a manual link) and when an IMS action is saved. All three end in one function,
itc_claim._bulk_update(updates, doctype, source), looked up by name at call time; install() wraps it so the
bills the register controls are dropped from the update before India Compliance writes. Every other bill
moves exactly as before. The wrap is put in place at the start of every request and background job.

If India Compliance changes that function, the wrap is not installed and an error is logged once; the
sweep, every ten minutes, still sets ITC Claim Period back to the register's value on every controlled
bill in an unlocked period. In a locked period it changes nothing and reports the bill.
"""

import inspect

import frappe
from frappe import _

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods, register

EXPECTED_PARAMETERS = ["updates", "doctype", "source"]
_warned = False


def _module():
	from india_compliance.gst_india.utils import itc_claim

	return itc_claim


def ensure_installed(*args, **kwargs):
	"""before_request / before_job: install the wrap where India Compliance is installed. Never raises: a
	failure here would fail every request on the site; the sweep covers for a missing wrap."""
	try:
		if gst.ic_installed():
			install()
	except Exception:
		frappe.log_error(
			title="Accounts Intelligence: GST coupling could not be installed", defer_insert=True
		)


def install() -> bool:
	"""Wrap India Compliance's _bulk_update once per process. False when its signature is not the expected one."""
	global _warned
	module = _module()
	current = getattr(module, "_bulk_update", None)
	if getattr(current, "_ai_gst_wrapped", False):
		return True
	if current is None or list(inspect.signature(current).parameters)[:3] != EXPECTED_PARAMETERS:
		if not _warned:
			_warned = True
			frappe.log_error(
				title="Accounts Intelligence: GST coupling inactive",
				message="india_compliance.gst_india.utils.itc_claim._bulk_update is missing or its parameters "
				"changed; India Compliance's automatic ITC Claim Period moves are not filtered. The ten-minute "
				"sweep keeps the register's value meanwhile.",
				defer_insert=True,
			)
		return False

	def _bulk_update(updates, doctype, source, *args, **kwargs):
		return current(_filter(updates, doctype), doctype, source, *args, **kwargs)

	_bulk_update._ai_gst_wrapped = True
	_bulk_update._ai_gst_original = current
	module._bulk_update = _bulk_update
	return True


def is_active() -> bool:
	return gst.ic_installed() and getattr(getattr(_module(), "_bulk_update", None), "_ai_gst_wrapped", False)


def _filter(updates, doctype):
	"""India Compliance's {period: {bill names}} without the bills the register controls."""
	try:
		if not updates or doctype not in gst.DOCTYPES or not gst.enabled():
			return updates
		names = set().union(*updates.values())
		rows = bills.load(doctype, names)
		with periods.cached():  # the company's GSTINs read once (is_controlled)
			controlled = {name for name, row in rows.items() if bills.is_controlled(doctype, row)}
		if not controlled:
			return updates
		return {
			period: set(group) - controlled for period, group in updates.items() if set(group) - controlled
		}
	except Exception:
		# Never break India Compliance's own flow; the sweep repairs what slips through.
		frappe.log_error(title="Accounts Intelligence: GST coupling filter failed", defer_insert=True)
		return updates


def sweep(gstin: str | None = None) -> dict:
	"""Set ITC Claim Period back to the register's value on controlled bills where it differs.

	Returns {"fixed": [names], "locked_drift": [names]}; locked-period differences are reported, not changed."""
	result = {"fixed": [], "locked_drift": []}
	if not gst.enabled():
		return result
	company = gst.site_company()
	with periods.cached():
		for doctype in gst.DOCTYPES:
			_sweep(doctype, company, gstin, result)
	return result


def _sweep(doctype, company, gstin, result):
	"""Repair one doctype's drifted bills; locked-period drift is only reported."""
	names = _drifted(doctype, company, gstin)
	rows = bills.load(doctype, names)
	fixed = {}
	for name, row in rows.items():
		if not bills.is_controlled(doctype, row):
			continue
		target = register.mirror(row.ai_itc_status, row.ai_itc_claimed_in)
		if not target or target == row.itc_claim_period:
			continue
		touched = [p for p in (row.ai_itc_claimed_in, row.itc_claim_period) if p and p != gst.DEFERRED]
		if any(chain.is_locked(row.company_gstin, p) for p in touched):
			result["locked_drift"].append(name)
			continue
		fixed.setdefault(target, []).append(name)
	for target, group in fixed.items():
		# update_modified: a form opened before the sweep must reload before it can be saved over it.
		frappe.db.set_value(
			doctype, {"name": ["in", group]}, "itc_claim_period", target, update_modified=True
		)
		register._comment(
			doctype,
			group,
			_("ITC Claim Period set back to {0} to match the claim register (Accounts Intelligence)").format(
				target
			),
		)
		register.log("Sweep", doctype, group, message=_("ITC Claim Period set back to {0}").format(target))
		result["fixed"].extend(group)


def _drifted(doctype: str, company: str | None, gstin: str | None) -> list[str]:
	"""Submitted bills whose ITC Claim Period differs from what their register state says it should be."""
	if not company:
		return []
	conditions = ["docstatus = 1", "company = %(company)s"]
	if gstin:
		conditions.append("company_gstin = %(gstin)s")
	return frappe.db.sql_list(
		f"""
		select name from `tab{doctype}`
		where {" and ".join(conditions)}
			and (
				(ai_itc_status = %(claimed)s and ifnull(itc_claim_period, '') != ifnull(ai_itc_claimed_in, ''))
				or (ai_itc_status = %(unclaimed)s and ifnull(itc_claim_period, '') != %(deferred)s)
			)
		""",
		{
			"company": company,
			"gstin": gstin,
			"claimed": gst.STATUS_CLAIMED,
			"unclaimed": gst.STATUS_UNCLAIMED,
			"deferred": gst.DEFERRED,
		},
	)


def scheduled_sweep():
	if gst.enabled():
		sweep()
