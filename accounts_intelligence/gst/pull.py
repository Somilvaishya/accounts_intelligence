"""Portal pulls through India Compliance's own functions (spec section 10). No GSTN client of our own.

Every hour, when "Pull from GST Portal" is on, for each GSTIN of the company with a valid portal session:
	IMS          downloaded when the last IMS row is older than the refresh interval (or when forced)
	GSTR-2B      every due period never downloaded, and each open period's again once a day
	reconcile    India Compliance's IMS and purchase reconcilers (its own nightly job does not reconcile)
	GSTR-3B      filed figures (RETSUM) of every filed period not yet tied out, then tied out
	status       GSTR-3B filing status from the public returns check, once a day
A call made with an expired session makes India Compliance wipe the saved login, so nothing is called unless
the session is valid for at least ten more minutes. Each step's failure is recorded and the next step runs;
one GSTIN's failure never stops another's.
"""

import time

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register, stamps

STATUS = "Accounts Intelligence GSTIN Status"
SESSION_MARGIN_MINUTES = 10
POLL_SECONDS = (5, 10, 15, 30, 60, 60)


def session_valid(gstin: str) -> bool:
	"""A saved Returns login with a token valid for at least ten more minutes."""
	credential = frappe.db.get_value(
		"GST Credential",
		{"gstin": gstin, "service": "Returns", "parenttype": "GST Settings"},
		["auth_token", "session_expiry"],
		as_dict=True,
	)
	if not credential or not credential.auth_token or not credential.session_expiry:
		return False
	return get_datetime(credential.session_expiry) > add_to_date(
		now_datetime(), minutes=SESSION_MARGIN_MINUTES
	)


def scheduled_pull():
	"""Hourly: every GSTIN of the company, each on its own."""
	if not gst.enabled() or not cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled")):
		return
	for gstin in gst.company_gstins(gst.site_company()):
		try:
			pull(gstin)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Accounts Intelligence: GST pull failed for {gstin}")


def pull(gstin: str, force: bool = False, today=None) -> dict:
	"""Fetch what the GSTIN's portal data is missing. Returns {"done": [steps], "errors": {step: message}}."""
	if not gst.enabled():
		return {"skipped": "GST control is off"}
	if not session_valid(gstin):
		_record(gstin, "Skipped: no valid portal session.")
		return {"skipped": "no valid portal session"}
	today = getdate(today) if today else getdate()
	company = gst.site_company()
	result = {"done": [], "errors": {}}

	def step(name, fn, *args):
		try:
			fn(*args)
			result["done"].append(name)
		except Exception as e:
			frappe.clear_last_message()
			result["errors"][name] = str(e) or type(e).__name__
			frappe.log_error(title=f"Accounts Intelligence: GST pull step {name} failed for {gstin}")

	if force or _ims_stale(gstin):
		step("ims", _download_ims, gstin)
	wanted = _2b_periods(gstin, today)
	if wanted:
		step("gstr2b", _download_2b, gstin, wanted)
	step("reconcile ims", _reconcile_ims, company, gstin)
	step("reconcile 2b", _reconcile_2b, company, gstin, periods.to_date(gst.start_period()), today)
	for period in _filed_without_figures(gstin):
		step(f"gstr3b {period}", _fetch_filed, gstin, period)
	if _returns_check_due(gstin):
		step("filing status", _returns_status, company, gstin)

	message = "Done: " + ", ".join(result["done"]) if result["done"] else "Nothing to fetch."
	if result["errors"]:
		message += " Failed: " + "; ".join(f"{k}: {v}" for k, v in result["errors"].items())
	_record(gstin, message)
	register.log(
		"Pull", None, [], message=f"{gstin}: {message}", result="Partly done" if result["errors"] else "Done"
	)
	return result


def _record(gstin, message):
	stamps.stamp(gstin, "last_pull")
	frappe.db.set_value(STATUS, gstin, "last_pull_result", message[:1000], update_modified=False)


def _ims_stale(gstin) -> bool:
	hours = cint(frappe.db.get_single_value(gst.SETTINGS, "gst_ims_interval")) or 6
	last = frappe.db.get_value(STATUS, gstin, "last_ims_received")
	return not last or get_datetime(last) < add_to_date(now_datetime(), hours=-hours)


def _download_ims(gstin):
	from india_compliance.gst_india.utils import gstr_2

	gstr_2.download_ims_invoices(gstin)
	stamps.stamp(gstin, "last_ims_received")  # a download with no new rows still counts as received


def _2b_periods(gstin, today) -> list[str]:
	"""Due GSTR-2B periods never downloaded, and open ones not refreshed in the last day."""
	logs = {
		log.return_period: log
		for log in frappe.get_all(
			"GSTR Import Log",
			filters={"gstin": gstin, "return_type": "GSTR2b"},
			fields=["return_period", "last_updated_on", "modified"],
		)
	}
	filed = periods.filed_periods(gstin)
	wanted, period = [], gst.start_period()
	while periods.key(period) < periods.key(periods.period_of(today)):
		due = getdate(add_days(periods.to_date(periods.shift(period, 1)), 13)) < today
		log = logs.get(period)
		if due:
			if not log:
				wanted.append(period)
			elif period not in filed:
				refreshed = log.last_updated_on or log.modified
				if not refreshed or get_datetime(refreshed) < add_days(now_datetime(), -1):
					wanted.append(period)
		period = periods.shift(period, 1)
	return wanted


def _download_2b(gstin, wanted):
	from india_compliance.gst_india.utils import gstr_2

	gstr_2.download_gstr_2b(gstin, wanted)


def _reconcile_ims(company, gstin):
	from india_compliance.gst_india.doctype.gst_invoice_management_system import IMSReconciler

	IMSReconciler().reconcile(frappe._dict(company=company, company_gstin=gstin))


def _reconcile_2b(company, gstin, from_date, to_date):
	from india_compliance.gst_india.constants import ORIGINAL_VS_AMENDED
	from india_compliance.gst_india.doctype.purchase_reconciliation_tool import Reconciler

	reconciler = Reconciler(
		company=company,
		company_gstin=gstin,
		gst_return="GSTR 2B",
		from_date=from_date,
		to_date=to_date,
		include_ignored=0,
	)
	for row in ORIGINAL_VS_AMENDED:
		reconciler.reconcile(row["original"], row["amended"])


def _filed_without_figures(gstin) -> list[str]:
	start = periods.key(gst.start_period())
	have = {
		r.period
		for r in frappe.get_all(
			"Accounts Intelligence GST Period",
			filters={"gstin": gstin, "status": ["not in", ["Awaiting filed data", "Unreadable"]]},
			fields=["period"],
		)
	}
	return sorted(
		(p for p in periods.filed_periods(gstin) if periods.key(p) >= start and p not in have),
		key=periods.key,
	)


def _fetch_filed(gstin, period):
	from india_compliance.gst_india.api_classes import taxpayer_returns

	from accounts_intelligence.gst import tieout

	response = taxpayer_returns.GSTR3bAPI(company_gstin=gstin, return_period=period).get_data()
	if isinstance(response, dict) and response.get("error_type"):
		raise frappe.ValidationError(f"GSTR-3B {period}: {response.get('error_type')}")
	tieout.store_filed(gstin, period, response)


def _returns_check_due(gstin) -> bool:
	last = frappe.db.get_value(STATUS, gstin, "last_returns_check")
	return not last or get_datetime(last) < add_days(now_datetime(), -1)


def _returns_status(company, gstin):
	from india_compliance.gst_india.utils.gstin_info import update_gstr_returns_info

	update_gstr_returns_info(company, gstin)
	stamps.stamp(gstin, "last_returns_check")


def regenerate_2b(gstin: str, period: str):
	"""Regenerate GSTR-2B (after an IMS upload), wait for the portal, then download it again. Background job."""
	if not session_valid(gstin):
		frappe.throw(_("No valid GST portal session for {0}: log in with the OTP first.").format(gstin))
	from india_compliance.gst_india.api_classes import taxpayer_returns

	api = taxpayer_returns.GSTR2bAPI(gstin)
	response = api.regenerate(period) or {}
	reference = response.get("reference_id")
	if not reference:
		frappe.throw(_("GSTR-2B {0} regeneration was not accepted by the portal.").format(period))
	for seconds in POLL_SECONDS:
		time.sleep(seconds)
		status = api.generation_status(reference) or {}
		if status.get("status_cd") == "IP":
			continue
		if status.get("status_cd") == "P":
			_download_2b(gstin, [period])
			register.log(
				"Pull",
				None,
				[],
				period=period,
				message=f"{gstin}: GSTR-2B {period} regenerated and downloaded",
			)
			return
		frappe.throw(
			_("GSTR-2B {0} regeneration failed: {1}").format(period, status.get("err_msg") or status)
		)
	frappe.throw(_("GSTR-2B {0} regeneration is still in progress; download it later.").format(period))
