"""Portal pulls through India Compliance's own functions (spec section 10). No GSTN client of our own.

Every hour, when "Pull from GST Portal" is on, for each GSTIN of the company:
	status       GSTR-3B filing status from the public returns check (no login needed), once a day, for every
	             financial year from the GST start period
and, only with a portal session valid for at least ten more minutes:
	IMS          downloaded when the last IMS row is older than the refresh interval (or when forced)
	GSTR-2B      every due period never downloaded, and each open period's again once a day
	GSTR-2A      with "Download GSTR-2A" on: every complete period never downloaded, open ones again once a day,
	             and each once more after its suppliers' returns are due and after the Rule 37A deadline
	             (gst/other/gstr2a.py)
	reconcile    India Compliance's IMS and purchase reconcilers (its own nightly job does not reconcile), only after a
	             download step ran (or a forced pull)
	GSTR-3B      filed figures (RETSUM) of every filed period not yet tied out, at most once a day each
	GSTR-1       with "Download GSTR-1 filed data" on and India Compliance's GSTR-1 API on for the GSTIN: the filed
	             data of every filed GSTR-1 from the start period not downloaded yet, at most once a day each,
	             then the period's books are compared with it again (gst/sales/gstr1.py)
	autopilot    after any download step ran, the autopilot does the routine work on the new data at once (gst/autopilot.py)
A call made with an expired session makes India Compliance wipe the saved login, so nothing that needs the
session is called without it. Each step's failure is recorded and the next step runs; one GSTIN's failure
never stops another's. A GSTR-2B regeneration is asked for at once and followed by a job every two minutes
for up to 35 minutes (India Compliance's own screen waits about as long).
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, register, stamps
from accounts_intelligence.gst.other import gstr2a

STATUS = "Accounts Intelligence GSTIN Status"
PERIOD = "Accounts Intelligence GST Period"
SESSION_MARGIN_MINUTES = 10
REGENERATION_MINUTES = 35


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


STEP_SAVEPOINT = "ai_gst_pull_step"


def pulls_enabled() -> bool:
	return gst.enabled() and bool(cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled")))


def scheduled_pull():
	"""Hourly: every GSTIN of the company, each on its own."""
	if not pulls_enabled():
		return
	for gstin in gst.return_gstins():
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
	if gst.is_isd(gstin):
		return {"skipped": "an ISD registration files GSTR-6: no GSTR-2B, IMS or returns to fetch"}
	today = getdate(today) if today else getdate()
	company = gst.site_company()
	result = {"done": [], "errors": {}}

	def step(name, fn, *args, tried=None) -> bool:
		"""Run one step in its own savepoint (round 3, R14): a step that fails takes back its own writes only. tried
		(outside the savepoint) records the attempt, so a failing step is tried again the next day, not every hour."""
		if tried:
			tried(*args)
		frappe.db.savepoint(STEP_SAVEPOINT)
		try:
			fn(*args)
			result["done"].append(name)
			return True
		except Exception as e:
			try:
				frappe.db.rollback(save_point=STEP_SAVEPOINT)
			except Exception:
				pass  # the step committed or rolled back itself: nothing of its own is left to take back
			frappe.clear_last_message()
			result["errors"][name] = str(e) or type(e).__name__
			frappe.log_error(title=f"Accounts Intelligence: GST pull step {name} failed for {gstin}")
			return False

	if _returns_check_due(gstin):
		step("filing status", _returns_status, company, gstin, today)
	if not session_valid(gstin):
		_record(gstin, "Portal steps skipped: no valid portal session.")
		return {**result, "skipped": "no valid portal session"}

	downloaded = False
	if force or _ims_stale(gstin):
		downloaded = step("ims", _download_ims, gstin) or downloaded
	wanted = _2b_periods(gstin, today)
	if wanted:
		downloaded = step("gstr2b", _download_2b, gstin, wanted) or downloaded
	if gstr2a.switched_on():
		wanted_2a = gstr2a.wanted(gstin, today)
		if wanted_2a:
			downloaded = step("gstr2a", _download_2a, gstin, wanted_2a) or downloaded
	# nothing new to match: the hourly run does not reconcile again (a forced pull always does)
	if downloaded or force:
		step("reconcile ims", _reconcile_ims, company, gstin)
		step("reconcile 2b", _reconcile_2b, company, gstin, periods.to_date(gst.start_period()), today)
	for period in _filed_to_fetch(gstin):
		step(f"gstr3b {period}", _fetch_filed, gstin, period, tried=_tried_filed)
	if cint(frappe.db.get_single_value(gst.SETTINGS, "gst_download_gstr1")) and _gstr1_api_enabled(gstin):
		for period in _gstr1_to_fetch(gstin):
			step(f"gstr1 {period}", _fetch_gstr1, gstin, period, tried=_tried_gstr1)

	message = "Done: " + ", ".join(result["done"]) if result["done"] else "Nothing to fetch."
	if result["errors"]:
		message += " Failed: " + "; ".join(f"{k}: {v}" for k, v in result["errors"].items())
	_record(gstin, message)
	register.log(
		"Pull", None, [], message=f"{gstin}: {message}", result="Partly done" if result["errors"] else "Done"
	)
	if downloaded:
		from accounts_intelligence.gst import autopilot

		autopilot.after_download(gstin)  # new portal data: the routine work on it is done at once
	return result


def _record(gstin, message):
	from accounts_intelligence.gst import cache

	cache.bump([gstin])
	stamps.stamp(gstin, "last_pull")
	frappe.db.set_value(STATUS, gstin, "last_pull_result", message[:1000], update_modified=False)


def _ims_stale(gstin) -> bool:
	hours = cint(frappe.db.get_single_value(gst.SETTINGS, "gst_ims_interval")) or 6
	last = frappe.db.get_value(STATUS, gstin, "last_ims_received")
	return not last or get_datetime(last) < add_to_date(now_datetime(), hours=-hours)


def _download_ims(gstin):
	from india_compliance.gst_india.utils import gstr_2

	before = _ims_actions(gstin)
	gstr_2.download_ims_invoices(gstin)
	_take_portal_actions(gstin, before)
	stamps.stamp(gstin, "last_ims_received")  # a download with no new rows still counts as received


def _ims_actions(gstin) -> dict:
	return {
		r.name: (r.ims_action, r.previous_ims_action)
		for r in frappe.get_all(
			"GST Inward Supply", filters={"company_gstin": gstin, "is_downloaded_from_ims": 1},
			fields=["name", "ims_action", "previous_ims_action"],
		)
	}  # fmt: skip


def _take_portal_actions(gstin, before: dict):
	"""India Compliance's download sets only previous_ims_action (the portal's action) and keeps ims_action when one is
	set: a document accepted or rejected on the portal stayed "No Action" here, read as waiting to be uploaded, and an
	upload would have reset the portal. After a download the portal's action is ours, unless ours was a decision made
	here and not uploaded yet (it differed from the portal's before this download and is not "No Action")."""
	taken = []
	for name, (ours, portal) in _ims_actions(gstin).items():
		if not portal or ours == portal:
			continue
		old_ours, old_portal = before.get(name, (None, None))
		waiting = ours not in (None, "", "No Action") and old_portal is not None and old_ours != old_portal
		if not waiting:
			frappe.db.set_value("GST Inward Supply", name, "ims_action", portal)
			taken.append(name)
	if taken:
		register.log(
			"IMS", "GST Inward Supply", taken,
			message=f"{gstin}: {len(taken)} action(s) taken from the portal (decided there, not here)",
		)  # fmt: skip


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
	wanted, period = [], gst.start_period()
	while periods.key(period) < periods.key(periods.period_of(today)):
		due = getdate(add_days(periods.to_date(periods.shift(period, 1)), 13)) < today
		log = logs.get(period)
		if due:
			if not log:
				wanted.append(period)
			elif not periods.is_filed(gstin, periods.return_period(gstin, period)):  # a quarter's month: its quarter
				refreshed = log.last_updated_on or log.modified
				if not refreshed or get_datetime(refreshed) < add_days(now_datetime(), -1):
					wanted.append(period)
		period = periods.shift(period, 1)
	return wanted


def _download_2b(gstin, wanted):
	from india_compliance.gst_india.utils import gstr_2

	gstr_2.download_gstr_2b(gstin, wanted)


def _download_2a(gstin, wanted):
	from india_compliance.gst_india.utils import gstr_2

	gstr_2.download_gstr_2a(gstin, wanted)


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


def _filed_to_fetch(gstin) -> list[str]:
	"""Filed periods from the start period without readable filed figures (or reopened), not tried in a day."""
	start = periods.key(gst.start_period())
	records = {
		r.period: r
		for r in frappe.get_all(PERIOD, filters={"gstin": gstin}, fields=["period", "status", "last_fetch"])
	}
	day_ago = add_days(now_datetime(), -1)
	wanted = []
	for period in sorted(periods.filed_periods(gstin), key=periods.key):
		if periods.key(period) < start:
			continue
		record = records.get(period)
		if record and record.status not in ("Awaiting filed data", "Unreadable", "Reopened"):
			continue
		if record and record.last_fetch and get_datetime(record.last_fetch) > day_ago:
			continue
		wanted.append(period)
	return wanted


def _tried_filed(gstin, period):
	"""Recorded before the call (outside the step's savepoint): a failing or unreadable return is tried again the next
	day, not every hour."""
	from accounts_intelligence.gst import tieout

	name = tieout.name_of(gstin, period)
	if not frappe.db.exists(PERIOD, name):
		frappe.get_doc(
			{"doctype": PERIOD, "gstin": gstin, "period": period, "status": "Awaiting filed data"}
		).insert(ignore_permissions=True)
	frappe.db.set_value(PERIOD, name, "last_fetch", now_datetime(), update_modified=False)


def _fetch_filed(gstin, period):
	from india_compliance.gst_india.api_classes import taxpayer_returns

	from accounts_intelligence.gst import tieout

	response = taxpayer_returns.GSTR3bAPI(company_gstin=gstin, return_period=period).get_data()
	if isinstance(response, dict) and response.get("error_type"):
		raise frappe.ValidationError(f"GSTR-3B {period}: {response.get('error_type')}")
	tieout.store_filed(gstin, period, response)


def _gstr1_api_enabled(gstin) -> bool:
	"""India Compliance's own switch: production API, GSTR-1 API enabled and Returns credentials for the GSTIN."""
	return bool(frappe.get_cached_doc("GST Settings").is_gstr1_api_enabled(gstin))


def _gstr1_to_fetch(gstin) -> list[str]:
	"""Filed GSTR-1 periods from the start period whose filed data India Compliance has not downloaded, not tried in
	the last day."""
	from accounts_intelligence.gst.sales import gstr1

	start = periods.key(gst.start_period())
	tried = {
		r.period: r.last_fetch
		for r in frappe.get_all(
			gstr1.DOCTYPE, filters={"gstin": gstin, "return_type": gstr1.RETURN_TYPE}, fields=["period", "last_fetch"]
		)
	}
	day_ago = add_days(now_datetime(), -1)
	wanted = []
	logs = frappe.get_all(
		"GST Return Log",
		filters={"gstin": gstin, "return_type": "GSTR1", "filing_status": "Filed"},
		fields=["name", "gstin", "return_period", "filed", "modified"],
	)
	for log in gstr1.has_filed_data(logs, [gstin]):  # a link to a file gone or unreadable is no filed data
		period = log.return_period
		if not periods.is_valid(period) or periods.key(period) < start or log.has_data:
			continue
		if periods.return_period(gstin, period) != period:
			continue
		if tried.get(period) and get_datetime(tried[period]) > day_ago:
			continue
		wanted.append(period)
	return sorted(wanted, key=periods.key)


def _tried_gstr1(gstin, period):
	"""Recorded before the call (outside the step's savepoint): a failing download is tried again the next day, not
	every hour."""
	from accounts_intelligence.gst.sales import gstr1

	name = gstr1.name_of(gstin, period)
	if not frappe.db.exists(gstr1.DOCTYPE, name):
		frappe.get_doc(
			{"doctype": gstr1.DOCTYPE, "gstin": gstin, "return_type": gstr1.RETURN_TYPE, "period": period, "stale": 1}
		).insert(ignore_permissions=True)
	frappe.db.set_value(gstr1.DOCTYPE, name, "last_fetch", now_datetime(), update_modified=False)


def _fetch_gstr1(gstin, period):
	from india_compliance.gst_india.utils.gstr_1.gstr_1_download import download_gstr1_json_data

	from accounts_intelligence.gst.sales import gstr1

	log = frappe.get_doc("GST Return Log", gstr1.log_name(gstin, period))
	if log.filed:
		# picked without filed data: the link is to a file gone or unreadable. India Compliance's own
		# remove_json_for takes it off, so its download attaches a new file instead of failing on the old one.
		log.remove_json_for("filed")
	download_gstr1_json_data(log)
	gstr1.compute(gstin, period)


def _returns_check_due(gstin) -> bool:
	last = frappe.db.get_value(STATUS, gstin, "last_returns_check")
	return not last or get_datetime(last) < add_days(now_datetime(), -1)


def _returns_status(company, gstin, today):
	"""India Compliance's public returns check for every financial year a return from the start period is filed in."""
	from india_compliance.gst_india.utils.gstin_info import get_fy, update_gstr_returns_info

	years, period = [], gst.start_period()
	latest = periods.period_of(today)
	while periods.key(period) <= periods.key(latest):
		fy = get_fy(period)
		if fy not in years:
			years.append(fy)
		period = periods.shift(period, 1)
	for fy in years:
		update_gstr_returns_info(company, gstin, fy)
	stamps.stamp(gstin, "last_returns_check")


# ── GSTR-2B regeneration ────────────────────────────────────────────────────


def regenerate_2b(gstin: str, period: str):
	"""Ask the portal to regenerate GSTR-2B (after an IMS upload). poll_regenerations downloads it when ready."""
	if not session_valid(gstin):
		frappe.throw(_("No valid GST portal session for {0}: log in with the OTP first.").format(gstin))
	from india_compliance.gst_india.api_classes import taxpayer_returns

	response = taxpayer_returns.GSTR2bAPI(gstin).regenerate(period) or {}
	reference = response.get("reference_id")
	if not reference:
		frappe.throw(_("GSTR-2B {0} regeneration was not accepted by the portal.").format(period))
	stamps.stamp(gstin, "last_pull")
	frappe.db.set_value(
		STATUS,
		gstin,
		{"regen_reference": reference, "regen_period": period, "regen_requested_on": now_datetime()},
		update_modified=False,
	)
	register.log("Pull", None, [], period=period, message=f"{gstin}: GSTR-2B {period} regeneration asked for")


def poll_regenerations():
	"""Every two minutes: follow each asked-for regeneration; download when ready, give up after 35 minutes. Nothing
	reaches the portal while "Pull from GST Portal" is off."""
	if not pulls_enabled():
		return
	from india_compliance.gst_india.api_classes import taxpayer_returns

	for row in frappe.get_all(
		STATUS,
		filters={"regen_reference": ["is", "set"]},
		fields=["name", "regen_reference", "regen_period", "regen_requested_on"],
	):
		gstin, period = row.name, row.regen_period
		expired = get_datetime(row.regen_requested_on) < add_to_date(
			now_datetime(), minutes=-REGENERATION_MINUTES
		)
		try:
			status = {}
			if session_valid(gstin):
				status = taxpayer_returns.GSTR2bAPI(gstin).generation_status(row.regen_reference) or {}
			code = status.get("status_cd")
			if code == "P":
				_download_2b(gstin, [period])
				_finish(gstin, period, f"GSTR-2B {period} regenerated and downloaded.")
				from accounts_intelligence.gst import autopilot

				autopilot.after_download(gstin)
			elif code not in (None, "IP"):
				_finish(
					gstin, period, f"GSTR-2B {period} regeneration failed: {status.get('err_msg') or code}."
				)
			elif expired:
				_finish(
					gstin,
					period,
					f"GSTR-2B {period} regeneration is still in progress after 35 minutes; download it later.",
				)
		except Exception:
			frappe.log_error(title=f"Accounts Intelligence: GSTR-2B regeneration check failed for {gstin}")
			if expired:
				_finish(
					gstin, period, f"GSTR-2B {period} regeneration could not be followed. See the Error Log."
				)


def _finish(gstin, period, message):
	from accounts_intelligence.gst import cache

	cache.bump([gstin])
	frappe.db.set_value(
		STATUS,
		gstin,
		{
			"regen_reference": None,
			"regen_period": None,
			"regen_requested_on": None,
			"last_pull_result": message,
		},
		update_modified=False,
	)
	register.log("Pull", None, [], period=period, message=f"{gstin}: {message}")
