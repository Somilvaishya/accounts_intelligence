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
	GSTR-3B      filed figures (RETSUM) of every filed period not yet tied out, at most once a day each; and GSTN's
	             auto-populated GSTR-3B (AUTOLIAB) of the open period while it is not filed, at most once in six hours,
	             compared with the books' (P1-6, gst/liability/autoliab.py)
	GSTR-1       with "Download GSTR-1 filed data" on and India Compliance's GSTR-1 API on for the GSTIN: the filed
	             data of every filed GSTR-1 from the start period not downloaded yet, at most once a day each,
	             then the period's books are compared with it again (gst/sales/gstr1.py); with it, and for a period
	             downloaded before whose Table 14 is not known operator by operator, at most once a day each, Table 14
	             (SUPECO), which India Compliance's download of a filed return never fetches (P1-3, fetch_table14).
	             Table 14 failing never takes India Compliance's download back: it is recorded as its own step's
	             failure ("gstr1 table 14 <period>") and asked for again the next day
	autopilot    after any download step ran, the autopilot does the routine work on the new data at once (gst/autopilot.py)
A call made with an expired session makes India Compliance wipe the saved login, so nothing that needs the
session is called without it. Each step's failure is recorded and the next step runs; one GSTIN's failure
never stops another's. A GSTR-2B regeneration (a person's click, or the autopilot's after its IMS upload is processed)
is refused before any portal call when GSTN's rule or the session does not allow it (regenerate_refusal), asked for
at once, its refusal kept with GSTN's code, and followed by a job every two minutes for up to 35 minutes (India
Compliance's own screen waits about as long).
"""

from functools import partial

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, get_datetime, getdate, now_datetime, strip_html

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
	from accounts_intelligence.gst.liability import autoliab

	for period in autoliab.to_fetch(gstin, today):
		step(f"gstr3b auto-populated {period}", autoliab.fetch, gstin, period, tried=autoliab.tried)
	if cint(frappe.db.get_single_value(gst.SETTINGS, "gst_download_gstr1")) and _gstr1_api_enabled(gstin):
		for period in _gstr1_to_fetch(gstin):
			table14 = f"gstr1 table 14 {period}"
			failed = partial(result["errors"].__setitem__, table14)  # Table 14 failing keeps the download
			step(f"gstr1 {period}", partial(_fetch_gstr1, failed=failed), gstin, period, tried=_tried_gstr1)
		for period in _table14_to_fetch(gstin):
			step(f"gstr1 table 14 {period}", _fetch_gstr1_table14, gstin, period, tried=_tried_gstr1)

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


TABLE14_SAVEPOINT = "ai_gst_pull_table14"


def _fetch_gstr1(gstin, period, failed=None):
	"""India Compliance's download of the period's filed GSTR-1, then its Table 14 (fetch_table14), then the period
	compared again. Table 14 queued, refused or not answered at GSTN takes back only its own writes (a savepoint of its
	own: fetch_table14 writes nothing before GSTN's answer is read): India Compliance's download stays, the period is
	compared without Table 14, the failure is logged and given to failed(message), and _table14_to_fetch asks for Table
	14 again the next day. (Taking the download back with it lost the filed return every day, and left India
	Compliance's file on disk without its record.)"""
	from india_compliance.gst_india.utils.gstr_1.gstr_1_download import download_gstr1_json_data

	from accounts_intelligence.gst.sales import gstr1

	log = frappe.get_doc("GST Return Log", gstr1.log_name(gstin, period))
	if log.filed:
		# picked without filed data: the link is to a file gone or unreadable. India Compliance's own
		# remove_json_for takes it off, so its download attaches a new file instead of failing on the old one.
		log.remove_json_for("filed")
	download_gstr1_json_data(log)
	frappe.db.savepoint(TABLE14_SAVEPOINT)
	try:
		fetch_table14(gstin, period)
	except Exception as e:
		# raises when the transaction itself is gone (a deadlock): then the whole step fails, as it must
		frappe.db.rollback(save_point=TABLE14_SAVEPOINT)
		frappe.clear_last_message()
		frappe.log_error(title=f"Accounts Intelligence: GSTR-1 {period} Table 14 not fetched for {gstin}")
		if failed:
			failed(str(e) or type(e).__name__)
	gstr1.compute(gstin, period)  # the rest of the return compares, Table 14 fetched or not


SUPECO = "SUPECO"  # GSTN's GSTR-1 action for Table 14 (India Compliance's unfiled download asks for it too)
SUPECO_KEY = "supeco"  # its section in GSTN's answer (India Compliance's JsonKey.SUPECOM)
# GSTN's answers that Table 14 has nothing (India Compliance's error_type of the code): RETWEB_04 no documents; RTNECO-01
# supplies through e-commerce operators not applicable to the return period (the periods before Table 14)
NIL_ANSWERS = frozenset({"no_docs_found", "not_applicable"})


def _table14_to_fetch(gstin) -> list[str]:
	"""Filed GSTR-1 periods from the start period with India Compliance's filed data, whose stored record has a Table 14
	line not known operator by operator (sales/tables.py filed_basis), not tried in the last day."""
	import json

	from accounts_intelligence.gst.sales import gstr1, tables

	start = periods.key(gst.start_period())
	day_ago = add_days(now_datetime(), -1)
	logs = frappe.get_all(
		"GST Return Log",
		filters={"gstin": gstin, "return_type": "GSTR1", "filing_status": "Filed"},
		fields=["name", "gstin", "return_period", "filed", "modified"],
	)
	with_data = {log.return_period for log in gstr1.has_filed_data(logs, [gstin]) if log.has_data}
	wanted = []
	for r in frappe.db.sql(
		f"""select period, tables, last_fetch from `tab{gstr1.DOCTYPE}`
		where gstin = %(gstin)s and return_type = %(type)s and tables like %(table14)s""",
		{"gstin": gstin, "type": gstr1.RETURN_TYPE, "table14": '%"14-%'},
		as_dict=True,
	):
		if not periods.is_valid(r.period) or periods.key(r.period) < start or r.period not in with_data:
			continue
		if r.last_fetch and get_datetime(r.last_fetch) > day_ago:
			continue
		entries = json.loads(r.tables or "[]") or []
		if any(e.get("key") in tables.TABLE_14 and e.get("filed_basis") != tables.DOCUMENTS for e in entries):
			wanted.append(r.period)
	return sorted(wanted, key=periods.key)


def _fetch_gstr1_table14(gstin, period):
	from accounts_intelligence.gst.sales import gstr1

	if fetch_table14(gstin, period):
		gstr1.compute(gstin, period)


def fetch_table14(gstin, period) -> bool:
	"""Table 14 (SUPECO) of a filed GSTR-1, added to the filed data India Compliance keeps on its GST Return Log (its own
	update_json_for, merged as its download merges a queued section), where the GSTR-1 tables read it. Asked for only
	when the filed data is there and a Table 14 line is not known operator by operator; mapped with India Compliance's
	own mapper (convert_to_internal_data_format). Both Table 14 lines are written, empty when GSTN has none (no
	documents, or Table 14 not applicable to the period: NIL_ANSWERS): a line fetched is known, a line not fetched is
	not (sales/tables.py). A nil return has nothing in Table 14 (no call). Queued or refused at GSTN: raised before
	anything is written (tried again the next day). Returns whether it wrote."""
	from india_compliance.gst_india.api_classes.taxpayer_returns import GSTR1API
	from india_compliance.gst_india.utils.gstr_1.gstr_1_json_map import convert_to_internal_data_format

	from accounts_intelligence.gst.sales import gstr1, tables

	name = gstr1.log_name(gstin, period)
	log = frappe.get_doc("GST Return Log", name)
	data = gstr1.attached_json(name) if log.filed else None
	if data is None or not tables.unknown_table14(data):
		return False
	found = {}
	if not log.get("is_nil"):
		response = GSTR1API(log).get_gstr_1_data(SUPECO, period) or {}
		if response.get("token") or response.get("error_type") == "queued":
			raise frappe.ValidationError(f"GSTR-1 {period} Table 14: queued at GSTN; asked again the next day.")
		if response.get("error_type") and response.get("error_type") not in NIL_ANSWERS:
			raise frappe.ValidationError(f"GSTR-1 {period} Table 14: {response.get('error_type')}")
		if response.get(SUPECO_KEY):
			found = convert_to_internal_data_format({SUPECO_KEY: response.get(SUPECO_KEY)})
	log.update_json_for("filed", {sub: found.get(sub) or {} for sub in tables.TABLE_14.values()}, overwrite=False,
						reset_reconcile=True)  # fmt: skip
	return True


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
# GSTN's rule (IMS advisories; India Compliance's GSTR-2B error codes): GSTR-2B of a return period is generated on the
# 14th of the next month (a quarterly filer's once for the quarter, on the 14th after it; none for months 1 and 2) and
# can be regenerated from then until the period's GSTR-3B is filed, once IMS actions were saved on the portal after it
# was generated (else the portal answers IMS2005, "no changes"). Refused here before any portal call: what cannot be
# known here (an action taken on the portal itself) is left to the portal's answer, shown with its code.

GENERATED_ON_DAY = 14


class RegenerateRefused(frappe.ValidationError):
	"""Refused before any portal call; kind: off, period, session, isd, quarter, not generated, filed, pending."""

	kind = None


class PortalRefused(frappe.ValidationError):
	"""The GST portal (or India Compliance on its way to it) refused the regeneration; code: GSTN's error code, or
	None when the call never got a GSTN answer."""

	code = None


def generated_on(period: str):
	"""The day the portal generates the return period's GSTR-2B: the 14th of the next month."""
	return getdate(add_days(periods.to_date(periods.shift(period, 1)), GENERATED_ON_DAY - 1))


def _gstin_refusal(gstin: str) -> tuple[str, str] | None:
	if not gst.enabled():
		return "off", _("GST control is off on this site: nothing is sent to the GST portal.")
	if not pulls_enabled():
		return "off", _(
			"Pull from GST Portal is off in Accounts Intelligence Settings: nothing is sent to the GST portal."
		)
	return None


def _session_refusal(gstin: str) -> tuple[str, str] | None:
	if not session_valid(gstin):
		return "session", _("No valid GST portal session for {0}: log in with the OTP first.").format(gstin)
	if gst.is_isd(gstin):
		return "isd", _("{0} is an input service distributor registration: it has no GSTR-2B.").format(gstin)
	return None


def period_refusal(gstin: str, period: str, today=None) -> tuple[str, str] | None:
	"""(kind, why) the month's GSTR-2B cannot be regenerated by GSTN's rule now, or None. Reads only."""
	if not periods.is_valid(period):
		return "period", _("{0} is not a period (MMYYYY).").format(period)
	label = periods.month_label(period)
	filed_in = periods.return_period(gstin, period)
	if filed_in != period:
		return "quarter", _(
			"{0} files quarterly: its GSTR-2B is made for the quarter, not for {1}. Regenerate {2}, the quarter's."
		).format(gstin, label, periods.month_label(filed_in))
	today = getdate(today or periods.today())
	comes = generated_on(period)
	if today < comes:
		return "not generated", _(
			"GSTR-2B {0} is not generated yet: the portal generates it on {1}. It can be regenerated from then until "
			"GSTR-3B {0} is filed."
		).format(label, comes.strftime("%d %b %Y"))
	if periods.is_filed(gstin, period):
		return "filed", _("GSTR-3B {0} of {1} is filed: its GSTR-2B can no longer be regenerated.").format(
			label, gstin
		)
	return None


def _pending_refusal(gstin: str) -> tuple[str, str] | None:
	pending = frappe.db.get_value(
		STATUS, gstin, ["regen_reference", "regen_period", "regen_requested_on"], as_dict=True
	)
	if not pending or not pending.regen_reference:
		return None
	at = get_datetime(pending.regen_requested_on).strftime("%d %b %Y %H:%M") if pending.regen_requested_on else "—"
	return "pending", _(
		"The regeneration of GSTR-2B {0} of {1} asked for at {2} is still pending: it is followed every two minutes and "
		"downloaded when ready (for up to {3} minutes). Ask again after it ends."
	).format(periods.month_label(pending.regen_period), gstin, at, REGENERATION_MINUTES)


def regenerate_refusal(gstin: str, period: str, today=None) -> tuple[str, str] | None:
	"""(kind, why) GSTR-2B of the period cannot be regenerated for the GSTIN now, or None. In this order: pulls off, not
	a period, no session (or an ISD), GSTN's rule for the month, an earlier regeneration still pending. Reads only:
	nothing reaches the portal."""
	if found := _gstin_refusal(gstin):
		return found
	if not periods.is_valid(period):
		return "period", _("{0} is not a period (MMYYYY).").format(period)
	return _session_refusal(gstin) or period_refusal(gstin, period, today) or _pending_refusal(gstin)


def _months() -> list[str]:
	"""The GSTR-2B months from the GST start period to the running one, newest first."""
	found, period, latest = [], gst.start_period(), periods.latest_open_period()
	while periods.key(period) <= periods.key(latest):
		found.append(period)
		period = periods.shift(period, 1)
	return found[::-1]


def regenerate_check(gstin: str, period: str | None = None, today=None) -> dict:
	"""What the Regenerate button may do, read without a portal call. With a period: {"ok", "why", "period"}. Without:
	also "months" [{"period", "ok", "why"}] newest first, "period" the newest it can (None) and, when none, "why" in one
	line (the GSTIN's reason, else the newest month out and the next one to come)."""
	if period:
		found = regenerate_refusal(gstin, period, today)
		return {"ok": not found, "why": found[1] if found else None, "period": period}
	with periods.cached():
		whole = _gstin_refusal(gstin) or _session_refusal(gstin) or _pending_refusal(gstin)
		months = []
		for month in _months():
			found = whole or period_refusal(gstin, month, today)
			months.append({"period": month, "ok": not found, "why": found[1] if found else None, "kind": found and found[0]})
	can = next((m["period"] for m in months if m["ok"]), None)
	why = None
	if whole:
		why = whole[1]
	elif not can:
		out = next((m for m in months if m["kind"] not in ("not generated", "quarter")), None)
		coming = [m for m in months if m["kind"] == "not generated"]
		parts = [m["why"] for m in (out, coming[-1] if coming else None) if m]
		why = " ".join([_("No GSTR-2B can be regenerated now."), *parts])
	for m in months:
		m.pop("kind")
	return {"ok": bool(can), "why": why, "period": can, "months": months}


def regenerate_2b(gstin: str, period: str, today=None) -> str:
	"""Ask the portal to regenerate GSTR-2B (after IMS actions were saved there); poll_regenerations downloads it when
	ready. Refused before any portal call when regenerate_refusal says so (RegenerateRefused); the portal's refusal
	comes back with its GSTN code (PortalRefused), kept in the GST Log. Returns the portal's reference id."""
	if found := regenerate_refusal(gstin, period, today):
		e = RegenerateRefused(found[1])
		e.kind = found[0]
		frappe.throw(found[1], exc=e, title=_("GSTR-2B cannot be regenerated"))
	reference = _ask_portal(gstin, period)
	stamps.stamp(gstin, "last_pull")
	values = {"regen_reference": reference, "regen_period": period, "regen_requested_on": now_datetime()}
	if frappe.db.exists(STATUS, gstin):
		frappe.db.set_value(STATUS, gstin, values, update_modified=False)
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": gstin, **values}).insert(ignore_permissions=True)
	register.log("Pull", None, [], period=period, message=f"{gstin}: GSTR-2B {period} regeneration asked for")
	return reference


def _ask_portal(gstin: str, period: str) -> str:
	"""India Compliance's GEN2B call. Its error handling raises a GSTN error as a bare message (its code only in the
	Integration Request): the answer is watched on its way through India Compliance's handle_error_response, so the code
	is kept. Every failure becomes PortalRefused with one message, ours (India Compliance's is taken back)."""
	from india_compliance.exceptions import InvalidAuthTokenError, OTPRequestedError
	from india_compliance.gst_india.api_classes import taxpayer_returns

	log = getattr(frappe.local, "message_log", None)
	shown = len(log) if log is not None else 0
	seen = {}
	try:
		ic_api = taxpayer_returns.GSTR2bAPI(gstin)
		_watch(ic_api, seen)
		response = ic_api.regenerate(period) or {}
	except (OTPRequestedError, InvalidAuthTokenError):
		_forget(shown)
		_refused(gstin, period, seen.get("code") or "AUTH", seen.get("message") or _("the portal session has ended"),
				 _("The session has ended: log in with the OTP first."))  # fmt: skip
	except Exception as e:
		_forget(shown)
		if seen:
			_refused(gstin, period, seen.get("code"), seen.get("message") or strip_html(str(e)))
		_refused(gstin, period, None, strip_html(str(e)).strip() or type(e).__name__)
	reference = response.get("reference_id")
	if reference:
		return reference
	error = response.get("error") or {}
	_refused(
		gstin, period, error.get("error_cd") or response.get("error_type") or "",
		error.get("message") or _("the answer has no reference id"),
	)  # fmt: skip


def _watch(ic_api, seen: dict):
	"""Keep the GSTN error code and message of every answer India Compliance's handle_error_response reads."""
	handle = ic_api.handle_error_response

	def watched(response, *args, **kwargs):
		error = response.get("error") if hasattr(response, "get") else None
		if isinstance(error, dict) and (error.get("error_cd") or error.get("message")):
			seen.update(code=error.get("error_cd"), message=error.get("message"))
		return handle(response, *args, **kwargs)

	ic_api.handle_error_response = watched


def _forget(count: int):
	"""India Compliance's own message of the failure is not shown: ours says it, with the code."""
	log = getattr(frappe.local, "message_log", None)
	if log is not None and len(log) > count:
		del log[count:]


def _refused(gstin, period, code, message, then=None):
	"""Log the portal's refusal (GST Log, kept after the request's rollback) and raise it as PortalRefused."""
	label = periods.month_label(period)
	message = strip_html(str(message or "")).strip()
	if code is None:
		text = _("India Compliance could not ask the GST portal: {0}").format(message)
	else:
		text = _("The GST portal refused: {0} {1}").format(code, message).strip()
	text = text.rstrip(".") + ". " + _("GSTR-2B {0} of {1} is not regenerated.").format(label, gstin)
	if then:
		text += " " + then
	entry = {
		"message": f"{gstin}: {text}", "period": period,
		"details": {"kind": "regenerate", "gstin": gstin, "period": period, "code": code, "error": message},
	}  # fmt: skip
	_log_failure(entry)
	if not register.by_autopilot():  # the request's rollback takes the row back: written again after it
		frappe.db.after_rollback.add(lambda: _log_failure(entry, commit=True))
	e = PortalRefused(text)
	e.code = code
	frappe.throw(text, exc=e, title=_("GSTR-2B regeneration refused"))


def _log_failure(entry, commit=False):
	try:
		register.log(
			"Pull", None, [], period=entry["period"], message=entry["message"], result="Failed", details=entry["details"]
		)
		if commit:
			frappe.db.commit()
	except Exception:
		if not commit:
			raise
		frappe.log_error(title="Accounts Intelligence: could not keep a GSTR-2B regeneration log row", defer_insert=True)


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
				said = " ".join(str(x) for x in (status.get("err_cd"), status.get("err_msg")) if x) or code
				_finish(gstin, period, f"GSTR-2B {period} regeneration failed on the portal: {said}.", failed=True)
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


def _finish(gstin, period, message, failed=False):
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
	register.log(
		"Pull", None, [], period=period, message=f"{gstin}: {message}", result="Failed" if failed else None
	)
