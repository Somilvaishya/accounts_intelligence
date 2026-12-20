"""Endpoints of the GST section. Every endpoint checks roles on the server (spec section 12):

view                         Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User / Manager,
                             System Manager
explain / reopen a red item  Accounts Manager, GST Manager, Accounts Intelligence Manager, System Manager
claim, IMS, pulls            Accounts Manager, GST Manager, System Manager (plus India Compliance's own checks)
register correction          both of the above (apply_fix)

Every GET a GST page loads is served cache-first (gst/fresh.py, @fresh.cached: its check runs before the cache is
read; refresh=1 works it out now), but bill_detail, match_candidates and fix_suggestion (one record or period, read
just before a write), dashboard_boot (the user's own rights), gstin_setup (read right after an address is fixed),
regenerate_2b_check (the portal session runs out by the minute) and the CSV downloads, which are worked out live. A cached
answer whose figures a confirmation shows right before a write takes live=1 (@fresh.cached(live=True): worked out in
the request, never stored): table4 (Claim all ready), ims_rows (the IMS upload's waiting count), reversals and rule42
(a reversal's or a reclaim's amount), gstr3b_periods (the open periods a reversal may be posted in) and credit_ledger
(the opening its form starts from).
"""

import functools
import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from accounts_intelligence.gst import fresh, register
from accounts_intelligence.gst.role import GST_MANAGER

REVIEW = "Accounts Intelligence GST Review"
# GST Manager (gst/role.py): every GST action here, read only on the documents behind them
VIEW_ROLES = (
	"Accounts User",
	"Accounts Manager",
	GST_MANAGER,
	"Accounts Intelligence User",
	"Accounts Intelligence Manager",
	"System Manager",
)
EXPLAIN_ROLES = ("Accounts Manager", GST_MANAGER, "Accounts Intelligence Manager", "System Manager")
ACT_ROLES = ("Accounts Manager", GST_MANAGER, "System Manager")
# Issues a review can explain: every code of every area (R, S, E, H and later ones) but missing data (D), which
# cannot be explained away, and the tie-out gap R13, explained on its period (explain_period).
RULE = re.compile(r"^(R([1-9]|1[0-24-6])|[A-CE-QS-Z][0-9]{1,2})$")
REASONS = ("Timing difference", "Supplier to correct", "Accepted risk", "Wrong match", "Other")


def require(roles):
	"""PermissionError unless the user has one of roles (Administrator always passes)."""
	frappe.only_for(list(roles))


@frappe.whitelist(methods=["POST"])
def explain(rule: str, reference_doctype: str, reference_name: str, reason: str, note: str, gstin: str | None = None,
			period: str | None = None) -> str:  # fmt: skip
	"""Explain an issue (reason and note): it stays listed, marked Explained, no longer red. Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Take the arguments from an item of red_list: rule is its code (R1-R12, R14-R16 or another area's code;
	never a D code, missing data, nor R13, the tie-out gap: explain that with explain_period);
	reference_doctype and reference_name its reference (a period's record that does not exist yet is made
	here); gstin and period its own (optional, kept on the review). reason: "Timing difference", "Supplier to
	correct", "Accepted risk", "Wrong match" or "Other". note: required. Writes an Accounts Intelligence GST
	Review (the issue's own, if it has one) and a GST Log row "Explain". Returns the review's name.
	"""
	require(EXPLAIN_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	if not RULE.match(rule or ""):
		frappe.throw(_("{0} is not an issue that can be explained.").format(rule))
	if reason not in REASONS:
		frappe.throw(_("{0} is not a reason.").format(reason))
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write a note: an explanation needs one."))
	if not frappe.db.exists(reference_doctype, reference_name) and not _make_reference(reference_doctype, reference_name):
		frappe.throw(_("{0} {1} not found.").format(reference_doctype, reference_name))
	values = {
		"status": "Explained",
		"reason": reason,
		"note": note,
		"explained_by": frappe.session.user,
		"explained_on": now_datetime(),
		"gstin": gstin,
		"period": period,
	}
	key = {"rule": rule, "reference_doctype": reference_doctype, "reference_name": reference_name}
	name = frappe.db.get_value(REVIEW, key)
	if name:
		review = frappe.get_doc(REVIEW, name)
		review.update(values)
		review.save(ignore_permissions=True)
	else:
		review = frappe.get_doc({"doctype": REVIEW, **key, **values}).insert(ignore_permissions=True)
	register.log(
		"Explain", reference_doctype, [reference_name], period=period, message=f"{rule}: {reason}. {note}"
	)
	return review.name


GSTR3B_RECORD = re.compile(r"^GSTR-3B-([0-9A-Z]{15})-(\d{6})$")
ANNUAL_RECORD = re.compile(r"^([0-9A-Z]{15})-(\d{4}-\d{4})$")


def _make_reference(doctype: str, name: str) -> bool:
	"""An issue of a period with no record yet (a V4 of an open period, a T1 or T3 with no document or voucher) points
	to the period's GSTR-3B record, a GSTIN-wide one (V4 with no common credit) to the GSTIN's status row, and a year's
	(the Rule 42(2) true-up's V4) to the year's GST Annual record (not worked out: the GSTR-9 page works it out): made
	here, for the explanation to keep."""
	from accounts_intelligence import gst
	from accounts_intelligence.gst import annual, periods
	from accounts_intelligence.gst.liability import gstr3b

	own = gst.company_gstins(gst.site_company()) if gst.enabled() else []
	match = GSTR3B_RECORD.match(name or "")
	if doctype == gstr3b.DOCTYPE and match and match.group(1) in own and periods.is_valid(match.group(2)):
		gstr3b._stub(match.group(1), match.group(2))
		return True
	if doctype == "Accounts Intelligence GSTIN Status" and name in own:
		frappe.get_doc({"doctype": doctype, "gstin": name}).insert(ignore_permissions=True)
		return True
	match = ANNUAL_RECORD.match(name or "")
	if doctype == annual.DOCTYPE and match and match.group(1) in own:
		fy = annual.fy_label(annual.parse_fy(match.group(2)))
		frappe.get_doc({"doctype": doctype, "gstin": match.group(1), "fy": fy}).insert(ignore_permissions=True)
		return True
	return False


@frappe.whitelist(methods=["POST"])
def reopen(review: str) -> None:
	"""Take an explanation back: its issue counts as red again. Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	review: the name of an Accounts Intelligence GST Review (the "review" of a red_list item). Sets it
	Reopened and writes a GST Log row "Reopen". Returns nothing.
	"""
	require(EXPLAIN_ROLES)
	doc = frappe.get_doc(REVIEW, review)
	doc.status = "Reopened"
	doc.save(ignore_permissions=True)
	register.log("Reopen", doc.reference_doctype, [doc.reference_name], period=doc.period, message=doc.rule)


@frappe.whitelist(methods=["POST"])
def set_filed_figures(gstin: str, period: str, figures: str | dict) -> str:
	"""Enter a filed GSTR-3B's Table 4 by hand and tie the period out again; returns its status. Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	GSTR-3B is the monthly (or quarterly) return in which input tax credit (ITC: GST paid on purchases, set
	off against GST due) is claimed; its Table 4 is the ITC table: 4A available, 4B reversed, 4C net. The
	tie-out compares the filed net ITC (4C) with the claim register's; a tie within the tolerance locks the
	period. gstin: one of the company's own GSTINs. period: the return period "MMYYYY" (a quarterly filer's
	is the quarter's last month). figures: a JSON string or object {"4A": {row: {igst, cgst, sgst, cess}},
	"4B": {row: heads}, "4C"?: heads, "4D"?: {RUL, OTH: heads}}; 4A rows IMPG, IMPS, ISRC, ISD, OTH; 4B rows RUL,
	OTH; 4D RUL (4(D)(1) reclaimed) and OTH (4(D)(2) ineligible), not known until typed (never taken as 0). Refused on a
	locked period, and where the filed figures came from the portal unless the period is Reopened, Unreadable
	or Awaiting filed data. Writes the Accounts Intelligence GST Period (source Manual) and a GST Log row
	"Tie-out". Returns "Tied", "Gap", "Unreadable", "Awaiting filed data" or "Reopened".
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import tieout

	doc = tieout.set_filed_figures(gstin, period, frappe.parse_json(figures))
	register.log(
		"Tie-out",
		"Accounts Intelligence GST Period",
		[doc.name],
		period=period,
		message="Filed figures entered by hand",
	)
	return doc.status


@frappe.whitelist(methods=["POST"])
def explain_period(gstin: str, period: str, note: str) -> None:
	"""Accept a filed period's tie-out gap (R13) with a note: it locks, the gap stays listed. Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Only a period in Gap, or Reopened with a gap, can be explained. gstin: one of the company's own GSTINs.
	period: "MMYYYY". note: required. Locked, no claim moves into or out of the period. Writes the period
	record (Explained, locked), an Explained R13 review and a GST Log row "Explain". Returns nothing.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write a note: an explanation needs one."))
	from accounts_intelligence.gst import tieout

	doc = tieout.explain(gstin, period, note)
	review = frappe.db.get_value(REVIEW, {"rule": "R13", "reference_name": doc.name})
	values = {"status": "Explained", "reason": "Other", "note": note, "explained_by": frappe.session.user,
			  "explained_on": now_datetime(), "gstin": gstin, "period": period}  # fmt: skip
	if review:
		frappe.get_doc(REVIEW, review).update(values).save(ignore_permissions=True)
	else:
		frappe.get_doc(
			{
				"doctype": REVIEW,
				"rule": "R13",
				"reference_doctype": doc.doctype,
				"reference_name": doc.name,
				**values,
			}
		).insert(ignore_permissions=True)
	register.log("Explain", doc.doctype, [doc.name], period=period, message=f"R13: {note}")


@frappe.whitelist(methods=["POST"])
def reopen_period(gstin: str, period: str) -> None:
	"""Unlock a tied or explained GSTR-3B period and tie it out again (Reopened until lock_period). Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Reopened, its claims and filed figures can be corrected (fix_suggestion, apply_fix, set_filed_figures); a
	gap meanwhile shows as R13. gstin: one of the company's own GSTINs. period: "MMYYYY". Sets its R13 review
	back to Reopened and writes the period record and a GST Log row "Reopen". Returns nothing.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import tieout

	name = tieout.name_of(gstin, period)
	review = frappe.db.get_value(REVIEW, {"rule": "R13", "reference_name": name})
	if review:
		frappe.db.set_value(REVIEW, review, "status", "Reopened")
	tieout.reopen(gstin, period)
	register.log(
		"Reopen", "Accounts Intelligence GST Period", [name], period=period, message="Period reopened"
	)


def _own_gstin(gstin: str):
	from accounts_intelligence import gst

	if not gst.enabled():
		frappe.throw(_("GST control is off on this site."))
	if gstin not in gst.company_gstins(gst.site_company()):
		frappe.throw(_("{0} is not a GSTIN of this company.").format(gstin))


def _gstin_arg(gstin: str | None):
	"""An optional GSTIN filter must be one of the company's own (a GSTIN of another PAN is refused)."""
	if gstin:
		_own_gstin(gstin)


def _names(value) -> list[str]:
	"""Document names a request sends: a list, or a JSON list, of names. Anything else is refused in words, never a
	server error (penetration test 2026-12-20: "999999" parsed to an int, text not JSON raised JSONDecodeError)."""
	if isinstance(value, str):
		try:
			value = frappe.parse_json(value)
		except ValueError:
			value = None
	if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
		frappe.throw(_("Send a list of document names."))
	return value


def _view_any(gstin: str | None = None, **_):
	"""A cached GET's checks (gst/fresh.py), run before its cache is read: the view roles and, when one is given, a GSTIN
	of the company's own."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)


def _view_own(gstin: str | None = None, **_):
	"""A cached GET's checks for one of the company's own GSTINs, run before its cache is read."""
	require(VIEW_ROLES)
	_own_gstin(gstin)


def _pulls_on():
	"""Nothing reaches the GST portal unless "Pull from GST Portal" is on (spec section 10)."""
	from accounts_intelligence import gst

	if not frappe.utils.cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled")):
		frappe.throw(
			_(
				"Pull from GST Portal is off in Accounts Intelligence Settings: nothing is sent to the GST portal."
			)
		)


@frappe.whitelist(methods=["POST"])
def pull_now(gstin: str) -> None:
	"""Queue a pull of the GSTIN's GST portal data now, as a background job; returns nothing. Accounts Manager, GST Manager or System Manager.

	Refused unless "Pull from GST Portal" is on in Accounts Intelligence Settings. gstin: one of the
	company's own GSTINs. The job (gst/pull.py, forced) downloads IMS, GSTR-2B, GSTR-2A and filed returns as
	far as the GSTIN's portal session allows, matches them to bills, and then, with Autopilot on, the
	autopilot does its routine work on the new data. One job per GSTIN: asking again while one is queued or
	running adds none.
	"""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	# one job per GSTIN: pressing it again while one is queued or running queues nothing more
	frappe.enqueue(
		"accounts_intelligence.gst.pull.pull", queue="long", timeout=1800, gstin=gstin, force=True,
		job_id=f"ai-gst-pull-{gstin}", deduplicate=True,
	)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def regenerate_2b(gstin: str, period: str) -> None:
	"""Ask the GST portal to regenerate the GSTIN's GSTR-2B of a month; a scheduled job downloads it when ready. Accounts Manager, GST Manager or System Manager.

	GSTR-2B is the portal's monthly statement of the supplier documents whose ITC the company may take;
	regenerating it takes in IMS actions uploaded since it was made. Check first with regenerate_2b_check.
	gstin: one of the company's own GSTINs. period: the month "MMYYYY" (a quarterly filer: the quarter's last
	month). Refused with a plain reason before any portal call (pull.regenerate_refusal: pulls off, no
	session, an ISD registration, GSTN's rule for the month, one still pending); the portal's refusal comes
	back as "The GST portal refused: <code> <message>" and is kept in the GST Log. Sends a request to the
	portal: call it only on the user's explicit yes. Returns nothing.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import pull

	pull.regenerate_2b(gstin, period)


@frappe.whitelist(methods=["GET"])
def regenerate_2b_check(gstin: str, period: str | None = None) -> dict:
	"""Say whether the GSTIN's GSTR-2B can be regenerated now, and why not, without any portal call. Writes nothing; Accounts Manager, GST Manager or System Manager.

	gstin: one of the company's own GSTINs. period: a month "MMYYYY"; left out, every month from the GST
	start period is checked. Returns {"ok", "why", "period"}; without a period also "months" ([{"period",
	"ok", "why"}], newest first) and "period" the newest month that can be regenerated (None when none). Read
	live, never cached: a portal session runs out by the minute.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import pull

	return pull.regenerate_check(gstin, period or None)


@frappe.whitelist(methods=["POST"])
def request_otp(gstin: str) -> dict | None:
	"""Ask the GST portal to send the GSTIN's login OTP to its registered contact (India Compliance's own call). Accounts Manager, GST Manager or System Manager.

	Refused unless "Pull from GST Portal" is on; India Compliance also needs read on Company and on GST Inward Supply for the GSTIN's company. gstin:
	one of the company's own GSTINs. Then call authenticate_otp with the OTP the user reads out: never guess
	one. Returns India Compliance's answer: {"error_type": "otp_requested", "gstin"} when the OTP was sent.
	"""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	return _start_portal_login(gstin)


def _start_portal_login(gstin: str) -> dict | None:
	"""India Compliance's own start of a login (TaxpayerAuthenticate.autheticate_with_otp without an OTP): fetch
	this server's public IP, store it on the GSTIN's credential (the portal's ip-usr header, kept for the OTP
	and the session) and ask for the OTP, under India Compliance's permission check and OTP answer handling.
	Its request_otp alone is its resend: it sends the stored IP, none before a first login or after a session
	reset, and the portal refuses it (412 GEN5001 "Missing Mandatory Params")."""
	from india_compliance.gst_india.api_classes.taxpayer_base import TaxpayerBaseAPI, otp_handler
	from india_compliance.gst_india.utils import validate_gstin_permission

	@validate_gstin_permission
	@otp_handler
	def start(company_gstin: str):
		return TaxpayerBaseAPI(company_gstin).autheticate_with_otp()

	return start(gstin)


@frappe.whitelist(methods=["POST"])
def authenticate_otp(gstin: str, otp: str) -> dict | None:
	"""Log the GSTIN in to the GST portal with the OTP the user received (India Compliance's own call), starting a portal session. Accounts Manager, GST Manager or System Manager.

	Refused unless "Pull from GST Portal" is on. gstin: one of the company's own GSTINs. otp: the code from
	request_otp, exactly as the user gives it. The session lets pulls, IMS upload and download and GSTR-2B
	regeneration reach the portal. Returns India Compliance's answer: the portal's reply on success,
	{"error_type": "invalid_otp", ...} when the OTP is wrong or has run out.
	"""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from india_compliance.gst_india.utils.gstr_utils import authenticate_otp as ic_authenticate_otp

	return ic_authenticate_otp(gstin, otp)


# ── dashboard ───────────────────────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
def dashboard_boot() -> dict:
	"""Return what the GST pages need first: whether GST control is on, the company, its GSTINs, the periods and what this user may do. Writes nothing; any GST viewer.

	Start here: it names the GSTINs and periods every other GST method takes. Returns {"enabled", "mode",
	"company", "gstins": [{"gstin", "state", "isd", "location"}], "start_period", "latest_period" (the
	current month, "MMYYYY"), "can_explain", "can_act" (this user's rights), "pull_enabled", "pulls_enabled",
	"codes" {issue code: title}, "pan_missing", "server_url", "settings_route"}. Read live, never cached. GST
	viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import views

	return views.boot()


def _session_live(endpoint):
	"""The cached checklist with each GSTIN's portal session read at request time (checklist.with_live_session): a
	session runs out by the hour with no record changing, the rest only when records change."""

	@functools.wraps(endpoint)
	def wrapper(*args, **kwargs):
		from accounts_intelligence.gst import checklist

		return checklist.with_live_session(endpoint(*args, **kwargs))

	return wrapper


@frappe.whitelist(methods=["GET"])
@_session_live
@fresh.cached(_view_any)
def setup_checklist() -> list:
	"""List what stops Accounts Intelligence from comparing GST data (setup items G1-G7), each done or not, with what to do. Writes nothing; any GST viewer.

	Returns [{"key", "gstin" (None: the company as a whole), "done", "title", "detail", "action" {label,
	method, args} | None (a POST method of gst/api.py the page may call), "link" {page, params} | None,
	"route" | None}]; keys otp, gstr1_filed, gstr3b_filed, gstr2a, ledger_opening, turnover_band, isd,
	supplier_status, common_credit. Cached: refresh=1 works the answer out now instead of serving the stored
	one (up to a day old). The portal session items (key "otp") are read at request time. GST viewers:
	Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import checklist

	return checklist.items()


@frappe.whitelist(methods=["GET"])
def gstin_setup() -> list:
	"""List every GSTIN on the company's addresses or of its PAN, with location, category and whether GST control counts it. Writes nothing; any GST viewer.

	Returns [{"gstin" (None for an address carrying another PAN's GSTIN), "address", "addresses", "state",
	"location", "category" (Regular, ISD, Composition, SEZ, ...), "isd", "counted", "why" (why it is not
	counted), "note"}], counted ones first. Read live, like dashboard_boot: a setup screen read right after
	an address is fixed. GST viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager,
	System Manager.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import gstins

	return gstins.setup()


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def overview(gstin: str | None = None, from_period: str | None = None, to_period: str | None = None) -> dict:
	"""Return the claim tiles and issue counts per GSTIN and for the company over a range of periods. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. from_period / to_period: "MMYYYY"; left
	out, the GST start period and the current month. Each tile is {count, igst, cgst, sgst, cess}: claimed,
	ready (claimable in an open GSTR-3B), missed (missed in a filed return, claimable late), unclaimed (stuck
	at a step), not_claimable, portal_only (supplier documents with no bill); ready + missed + unclaimed is
	the Unclaimed tab of claims. Returns {"gstins": [{gstin, state, tiles, red {current, earlier, amber,
	explained}, missing, session_valid, last_pull, last_pull_result, last_ims_received, last_download}],
	"overall" {tiles, red, missing}, "missing" [missing-data items], "setup" [addresses with another PAN's
	GSTIN]}; tiles.drill holds each tile's request for breakup. Cached: refresh=1 works the answer out now
	instead of serving the stored one (up to a day old). GST viewers: Accounts User, Accounts Manager, GST Manager,
	Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup, views

	return breakup.mark_overview(views.overview(gstin, from_period, to_period), gstin, from_period, to_period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def verdict(gstin: str | None = None) -> dict:
	"""Say whether GST is in order for the company or one GSTIN: a one-line summary and the lines that say why not. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, the company as a whole. Returns {"in_order": bool,
	"summary": str, "lines": [{"tone": "red" | "amber", "text", "count", "amount", "link" {page, params},
	"kind", "drill"?}]}. Lines, each only when it has something: returns overdue, returns whose filing status
	is not known, notices due, unexplained red issues, ITC lost or expiring under Section 16(4) (the legal
	limit for taking the credit, R15), bills before the start period, reversals to book, data missing. In
	order only when no line is red and no return's status is unknown; amber lines are to watch. A line's link
	names the page that shows it (close, portal, issues, reversals); drill.amount is a breakup request.
	Cached: refresh=1 works the answer out now instead of serving the stored one (up to a day old). GST
	viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst import verdict as answer

	return breakup.mark_verdict(answer.verdict(gstin or None), gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def claims(
	tab: str, gstin: str | None = None, from_period: str | None = None, to_period: str | None = None
) -> dict:
	"""Return the bills or supplier documents of one Claims tab, with their totals, over a range of periods. Writes nothing; any GST viewer.

	tab: "Claimed" (claimed in a period of the range), "Unclaimed" (bills that can carry ITC, posted in the
	range: each with the period it is ready for, or the step it is stuck at and why), "Not claimable" (no
	ITC: unregistered, composition or place-of-supply restricted) or "Portal only" (supplier documents in
	GSTR-2B or IMS with no bill). gstin: one of the company's own GSTINs; left out, every GSTIN. from_period
	/ to_period: "MMYYYY"; left out, the GST start period and the current month. Returns {"rows": [{doctype,
	name, bill_no, bill_date, posting_date, supplier_name, supplier_gstin, gstin, status, claimed_in,
	defer_reason, document (its GST Inward Supply), ims_action, period_2b, igst, cgst, sgst, cess, taxable,
	ready_for, ready_kind "open" | "filed", step, why, late_period, late_ok, late_why, ...}], "totals"
	{count, igst, cgst, sgst, cess}}. Cached: refresh=1 works the answer out now instead of serving the
	stored one (up to a day old). GST viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or
	Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.claims(tab, gstin, from_period, to_period)


@frappe.whitelist(methods=["GET"])
def bill_detail(doctype: str, name: str) -> dict:
	"""Return one bill's claim state, its claim-chain steps, its supplier document and its last 20 GST Log rows. Writes nothing; any GST viewer.

	doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient Invoice". name: the bill; only a bill of
	the company on one of its own GSTINs. Returns the bill's row as claims gives it plus "target_period" (the
	first period it can be claimed in), "controlled", "steps" (B2B bills: [{step 1-4, ok, why}]), "refusal"
	(why it cannot be claimed in target_period, unclaimed bills only), "document" (the linked GST Inward
	Supply), "tax", "document_amounts" and "log". Read live, not cached (read just before a write). GST
	viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence import gst
	from accounts_intelligence.gst import views

	if doctype not in gst.DOCTYPES:
		frappe.throw(_("{0} is not a bill doctype").format(doctype))
	bill = frappe.db.get_value(doctype, name, ["company", "company_gstin"], as_dict=True)
	if not bill:
		frappe.throw(_("{0} {1} not found").format(doctype, name))
	if bill.company != gst.site_company():
		frappe.throw(_("{0} is a bill of another company.").format(name))
	_own_gstin(bill.company_gstin)
	return views.bill(doctype, name)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def table4(gstin: str, period: str) -> dict:
	"""Return a period's GSTR-3B Table 4 (ITC) from the claim register, what claiming every ready bill adds, and the filed record. Writes nothing; any GST viewer.

	Table 4 is GSTR-3B's input tax credit table: 4A available by row (IMPG imports of goods, IMPS imports of
	services, ISRC reverse charge, ISD, OTH all other), 4B reversed (RUL Rules 42 / 43, OTH), 4C net. gstin:
	one of the company's own GSTINs. period: "MMYYYY". Returns {"gstin", "period", "books" {"4A" {row: {igst,
	cgst, sgst, cess}}, "4B" {row: heads}, "reclaim": heads, "4C": heads}, "ready" {4A row: heads}, "record"
	{status, locked, source, filed, difference, drift, explanation, arn} | None, "drill"}. Cached: refresh=1
	works the answer out now instead of serving the stored one (up to a day old). live=1 works it out in the
	request and stores nothing: use it right before claim_ready. GST viewers: Accounts User, Accounts
	Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup, views

	return breakup.mark_table4(views.table4(gstin, period))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def red_list(gstin: str | None = None) -> dict:
	"""Return every GST issue of every area (ITC chain breaks, missing data and each later area's checks) with a summary per code. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. Each item {code (R1-R16 the claim chain,
	D1-D13 missing data, other letters other areas), area, severity "red" | "amber", section "current" (an
	open period) | "earlier" (a filed or locked one), gstin, period, reference_doctype, reference_name, bill,
	bill_doctype, document, amounts {igst, cgst, sgst, cess}, message, action (what to do), explained,
	review}. An explained item stays listed, marked explained (explain, reopen). Returns {"items": [...],
	"summary": {code: {section: {count, explained, red, amber, igst, cgst, sgst, cess, gross}}}}. Cached:
	refresh=1 works the answer out now instead of serving the stored one (up to a day old). GST viewers:
	Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import cache, issues

	items = cache.issues(gstin or None)
	return {"items": items, "summary": issues.summary(items)}


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def missing_data(gstin: str | None = None) -> list:
	"""List the GST portal data the checks need but do not have (missing-data items, D codes). Writes nothing; any GST viewer.

	For example D1 GSTR-2B not downloaded, D2 a return's filing status not known, D6 no portal session, D9 a
	filed GSTR-1 not downloaded, D12 the credit ledger's opening not entered. gstin: one of the company's own
	GSTINs; left out, every GSTIN and also D8 (an address carrying another PAN's GSTIN). Returns [{"code",
	"area" "data", "severity", "gstin", "period", "message", "action", ...}]. Missing data cannot be
	explained away: an item goes when the data arrives. Cached: refresh=1 works the answer out now instead of
	serving the stored one (up to a day old). GST viewers: Accounts User, Accounts Manager, GST Manager, Accounts
	Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import missing

	return missing.items(gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def filed_periods(gstin: str | None = None) -> list:
	"""List the tie-out records of the company's filed GSTR-3B periods, each checked against the claim register. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. Returns [{"name", "gstin", "period",
	"status" (Awaiting filed data, Unreadable, Gap, Tied, Explained, Reopened), "locked", "source" (Portal |
	Manual), "difference" (JSON per head: filed net ITC less the register's), "drift", "explanation",
	"last_checked"}] by GSTIN and period. A tied or explained period is locked: no claim moves into or out of
	it. Cached: refresh=1 works the answer out now instead of serving the stored one (up to a day old). GST
	viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.periods_list(gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def portal_status(gstin: str | None = None) -> list:
	"""Return each GSTIN's GST portal session and, month by month, which portal data has arrived. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. Returns [{"gstin", "state",
	"session_valid", "session_expiry", "last_pull", "last_pull_result", "last_ims_received",
	"last_ims_upload", "last_download", "months": [{"period", "return_period", "gstr2b" (downloaded, no data,
	missing, not due), "gstr3b" (filed, not verified, unknown, not filed, not due), "figures" (the tie-out
	status), "missing" [codes]}], "items" [missing-data items]}], months from the GST start period to the
	current one. Cached: refresh=1 works the answer out now instead of serving the stored one (up to a day
	old). GST viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System
	Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.portal(gstin)


# ── actions ─────────────────────────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def claim(doctype: str, names: str | list, period: str) -> dict:
	"""Claim the ITC of the given bills in a GSTR-3B period; a bill failing a check is refused and left as it is. Accounts Manager, GST Manager or System Manager.

	doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient Invoice". names: bill names, a JSON string
	or a list. period: the GSTR-3B period to claim in, "MMYYYY". The user also needs submit permission on the
	doctype (read for a GST Manager) and must see each bill. Each bill is checked against the claim chain (matched to its supplier
	document, accepted in IMS, uploaded, in GSTR-2B; the period open, not locked). Writes each bill's ITC
	Status (Claimed), ITC Claimed In and India Compliance's ITC Claim Period, an Info comment on it and a GST
	Log row "Claim"; a filed period is tied out again. A claim goes into the return: call it only on the
	user's explicit yes. Returns {"claimed": [names], "refused": {name: reason}}.
	"""
	require(ACT_ROLES)
	return register.claim(doctype, _names(names), period)


@frappe.whitelist(methods=["POST"])
def claim_late(doctype: str, names: str | list) -> dict:
	"""Claim bills missed in a filed GSTR-3B in the first open period after the filed ones, as "Missed in an earlier return". Accounts Manager, GST Manager or System Manager.

	doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient Invoice". names: bill names, a JSON string
	or a list. The period is chosen per bill (a quarter's last month for a quarterly filer). A bill that
	needs a reason to be claimed that late, with none or only "Awaiting portal", gets "Missed in an earlier
	return"; a bill still refused gets its old reason back. Writes as claim does, plus a GST Log row "Defer"
	for the reasons set. Call it only on the user's explicit yes. Returns {"claimed": [names], "refused":
	{name: reason}, "period": the period(s) claimed in, comma-separated}.
	"""
	require(ACT_ROLES)
	return register.claim_late(doctype, _names(names))


@frappe.whitelist(methods=["POST"])
def unclaim(doctype: str, names: str | list) -> dict:
	"""Take back the ITC claims of the given bills: they become Unclaimed and India Compliance's ITC Claim Period "Deferred". Accounts Manager, GST Manager or System Manager.

	doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient Invoice". names: bill names, a JSON string
	or a list. The user also needs submit permission on the doctype (read for a GST Manager). Refused for a bill that is not claimed,
	or claimed in a locked period. Writes the bills, an Info comment on each and a GST Log row "Unclaim"; a
	filed period is tied out again. Returns {"unclaimed": [names], "refused": {name: reason}}.
	"""
	require(ACT_ROLES)
	return register.unclaim(doctype, _names(names))


@frappe.whitelist(methods=["POST"])
def defer(doctype: str, name: str, reason: str | None = None, note: str | None = None) -> None:
	"""Record why an unclaimed bill is held back (its defer reason), or clear it; returns nothing. Accounts Manager, GST Manager or System Manager.

	doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient Invoice". name: the bill. reason: one of
	"Awaiting portal", "Goods/services not received - Sec 16(2)(b)", "Payment pending over 180 days - Rule
	37", "Disputed / supplier to issue CN", "Supplier to amend", "Missed in an earlier return", "Other";
	blank clears it. note: needed with "Other". Refused for a claimed bill. The user also needs submit
	permission on the bill. Writes the bill's defer reason and note, and a GST Log row "Defer".
	"""
	require(ACT_ROLES)
	register.set_defer(doctype, name, reason or None, note)


@frappe.whitelist(methods=["POST"])
def claim_ready(gstin: str, period: str) -> dict:
	"""Claim every bill of the GSTIN that is ready for the period (the Ready tab); a bill failing a check is refused. Accounts Manager, GST Manager or System Manager.

	gstin: one of the company's own GSTINs. period: the open GSTR-3B period "MMYYYY"; none in a locked one.
	Check what it adds first with table4 (live=1: "ready"). Writes as claim does, per doctype. A claim goes
	into the return: call it only on the user's explicit yes. Returns {"claimed": [names], "refused": {name:
	reason}}.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import views

	result = {"claimed": [], "refused": {}}
	for doctype, names in views.ready_names(gstin, period).items():
		done = register.claim(doctype, names, period)
		result["claimed"] += done["claimed"]
		result["refused"].update(done["refused"])
	return result


@frappe.whitelist(methods=["GET"])
def fix_suggestion(gstin: str, period: str) -> dict:
	"""Suggest the claims and unclaims that would close a filed GSTR-3B period's tie-out gap. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs. period: "MMYYYY" (worked on as its GSTR-3B period). Refused when
	the period has no filed figures. Returns {"gstin", "period", "status", "locked", "gap" {igst, cgst, sgst,
	cess} (filed net ITC less the register's), "unclaim" [rows], "claim" [rows], "residual" (the gap left
	after them)}; rows {doctype, name, supplier, bill_no, bill_date, igst, cgst, sgst, cess, reason}. A
	locked period gets no moves: reopen it first. Pass the rows to apply_fix. Read live, not cached. GST
	viewers: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import fix

	return fix.suggest(gstin, period)


@frappe.whitelist(methods=["POST"])
def apply_fix(gstin: str, period: str, unclaim: str | list, claim: str | list) -> dict:
	"""Apply a register correction to a filed, unlocked GSTR-3B period (unclaim and claim the given bills), then tie it out again. Accounts Manager, GST Manager or System Manager.

	It claims and unclaims bills, so it needs the claim roles as well as the explain roles (Accounts Manager,
	GST Manager or System Manager). gstin: one of the company's own GSTINs. period: "MMYYYY". unclaim, claim: lists of
	{doctype, name} (a JSON string or a list), usually fix_suggestion's rows. All or nothing: one bill
	refused and nothing is written. Refused on a locked period: reopen_period first. Writes the bills, the
	period record and GST Log rows. Call it only on the user's explicit yes. Returns {"unclaimed", "claimed",
	"refused": {name: reason}, "status": the period's, "applied": bool}.
	"""
	require(EXPLAIN_ROLES)
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import fix

	return fix.apply(
		gstin,
		period,
		frappe.parse_json(unclaim) if isinstance(unclaim, str) else unclaim,
		frappe.parse_json(claim) if isinstance(claim, str) else claim,
	)


@frappe.whitelist(methods=["POST"])
def lock_period(gstin: str, period: str) -> str:
	"""Tie a reopened GSTR-3B period out again with its stored filed figures; it locks if it ties. Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Only a Reopened period, and only while India Compliance shows its GSTR-3B filed (else refused, nothing
	written). gstin: one of the company's own GSTINs. period: "MMYYYY". Writes the period record and a GST Log
	row "Tie-out". Returns its status: "Tied" (locked), "Gap", "Unreadable" or "Awaiting filed data".
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import tieout

	# tieout.check works a period out only while India Compliance's GST Return Log shows it Filed (relock gives None
	# otherwise, after setting the record aside): refused here first, so the period stays Reopened
	status = frappe.db.get_value(
		"GST Return Log", {"gstin": gstin, "return_type": "GSTR3B", "return_period": period}, "filing_status"
	)
	if status != "Filed":
		frappe.throw(
			_(
				"GSTR-3B {0} of {1} is not filed as India Compliance shows it (GST Return Log: {2}): a period is locked "
				"against its filed return. Check the filing status (Portal data), then lock it again."
			).format(period, gstin, status or _("none"))
		)
	doc = tieout.relock(gstin, period)
	if doc is None:  # India Compliance stopped showing it filed meanwhile
		frappe.throw(_("GSTR-3B {0} of {1} is not filed: it cannot be locked.").format(period, gstin))
	register.log(
		"Tie-out",
		"Accounts Intelligence GST Period",
		[doc.name],
		period=period,
		message=f"Locked again: {doc.status}",
	)
	return doc.status


# ── IMS and matching (gst/ims.py) ───────────────────────────────────────────


def _inward_gstin(inward: str) -> str:
	"""The supplier document's company GSTIN, which must be one of the company's own."""
	gstin = frappe.db.get_value("GST Inward Supply", inward, "company_gstin")
	if not gstin:
		frappe.throw(_("Supplier document {0} not found.").format(inward))
	_own_gstin(gstin)
	return gstin


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def ims_rows(
	gstin: str,
	view: str = "all",
	period: str | None = None,
	from_period: str | None = None,
	to_period: str | None = None,
) -> dict:
	"""Return the GSTIN's IMS documents with the bill each is linked to, counts per view and whether a portal session is on. Writes nothing; any GST viewer.

	IMS (Invoice Management System) is where, on the GST portal, the buyer accepts, rejects or keeps pending
	each supplier document before it reaches GSTR-2B. gstin: one of the company's own GSTINs. view: "all",
	"decide" (No Action or Pending, linked to a bill), "upload" (decided here, not on the portal yet) or
	"unmatched" (linked to no bill). period: "MMYYYY"; the documents of that GSTR-3B period's months.
	from_period, to_period: "MMYYYY"; the documents of the months from one to the other (either may be left
	out), read only when period is not given. Each document is of one month: its GSTR-2B period once a
	GSTR-2B carries it, else its supplier's return period (the row's month). Returns
	{"rows": [{name (GST Inward Supply), supplier_gstin, supplier_name, bill_no, bill_date, doc_type,
	classification, return_period_2b, month, in_ims, igst, cgst, sgst, cess (a credit note negative),
	taxable_value, ims_action, previous_ims_action (the portal's), pending_upload, link_doctype, link_name,
	bill_status, claimed_in, accept_ok, why}], "counts" {all, decide, upload, unmatched}, "outside" (the same
	counts for the documents the period leaves out), "session_valid"}. Cached:
	refresh=1 works the answer out now instead of serving the stored one (up to a day old). live=1 works it
	out in the request and stores nothing: use it right before ims_upload. GST viewers: Accounts User,
	Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.rows(gstin, view or "all", period or None, from_period or None, to_period or None)


@frappe.whitelist(methods=["POST"])
def ims_action(gstin: str, names: str | list, action: str) -> dict:
	"""Set an IMS action on the GSTIN's supplier documents here, not yet on the portal (ims_upload sends it). Accounts Manager, GST Manager or System Manager.

	Refused ones are left as they are. gstin: one of the company's own GSTINs. names: GST Inward Supply
	names, a JSON string or a list. action: "Accepted", "Rejected", "Pending" or "No Action". Refused: a
	document of another GSTIN or not in IMS, Pending where the portal does not allow it, Rejected / Pending /
	No Action on a B2B or CDNR (credit or debit note) document linked to a claimed bill (unclaim it first), a
	document whose period's GSTR-3B is filed. Writes through India Compliance's IMS and a GST Log row "IMS".
	Call it only on the user's explicit yes. Returns {"done": [names], "refused": {name: reason}}.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.act(gstin, frappe.parse_json(names) if isinstance(names, str) else names, action)


@frappe.whitelist(methods=["GET"])
def pulse() -> dict:
	"""Return whether anything the GST pages show changed, and where each GSTIN's last IMS upload stands.

	The pages check it every 10 seconds, so it is kept light (owner 2026-12-19: the data is huge, the check must not
	be): one cache read, and the uploads being followed. Writes nothing; any GST viewer. Not cached.

	Returns {"v": a stamp that moves with every write that changes what the GST pages show (a page loads again only
	when it moved), "follow": {gstin: {"step": "waiting" | "slow" | "downloading" | "done" | "error", "message",
	"at"}} for the GSTINs whose last upload was followed in the last six hours}.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence import gst
	from accounts_intelligence.gst import cache, follow

	own = gst.company_gstins(gst.site_company()) if gst.enabled() else []
	return {"v": cache.stamp(), "follow": {g: s for g in own if (s := follow.state(g))}}


@frappe.whitelist(methods=["POST"])
def ims_upload(gstin: str) -> dict:
	"""Send the GSTIN's waiting IMS actions to the GST portal (India Compliance's save, then reset), behind the claim guards. Accounts Manager, GST Manager or System Manager.

	Refused unless "Pull from GST Portal" is on and the GSTIN has a valid portal session. It reads the
	portal's answer to the last upload first: nothing is sent while that one is still processing. gstin: one
	of the company's own GSTINs. Sends to the portal and cannot be taken back: call it only on the user's
	explicit yes. Then download IMS in a few minutes to confirm, and regenerate GSTR-2B. Resets to No Action go once
	the portal has processed the decisions (read again for about ten seconds), else at the next upload. Returns
	{"message", "requests": India Compliance's request ids of what was sent, "processing": bool (nothing sent), "left":
	resets not sent yet}.
	"""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.upload(gstin)


@frappe.whitelist(methods=["POST"])
def ims_download(gstin: str) -> dict:
	"""Download the GSTIN's IMS documents from the GST portal now and match them to bills (India Compliance's reconciler). Accounts Manager, GST Manager or System Manager.

	Refused unless "Pull from GST Portal" is on and the GSTIN has a valid portal session. gstin: one of the
	company's own GSTINs. Reads the portal's answer to the last upload first, writes the documents, the
	matches and a GST Log row "Pull", and queues an autopilot run on the new data. Returns {"message"}.
	"""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.download(gstin)


@frappe.whitelist(methods=["GET"])
def match_candidates(inward: str) -> list:
	"""Return up to 10 bills a supplier document may belong to, best first, with a score and why. Writes nothing; any GST viewer.

	inward: the GST Inward Supply name (a supplier document of one of the company's GSTINs). Only submitted
	bills of the company with the document's GSTINs that no document is linked to. Score: bill number equal
	after India Compliance's cleaning +2, each tax head within the tolerance +1, invoice dates within 7 days
	+1 (best 7). Returns [{"doctype", "name", "supplier", "bill_no", "bill_date", "igst", "cgst", "sgst",
	"cess", "score", "why"}]. Read live, not cached (read just before match_link). GST viewers: Accounts
	User, Accounts Manager, GST Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.candidates(inward)


@frappe.whitelist(methods=["POST"])
def match_link(inward: str, doctype: str, name: str) -> dict:
	"""Link a supplier document to a bill (India Compliance's manual match). Accounts Manager, GST Manager or System Manager.

	inward: the GST Inward Supply name. doctype: "Purchase Invoice", "Bill of Entry" or "ISD Recipient
	Invoice". name: a submitted bill of the company on the document's GSTIN (match_candidates lists them).
	Refused where it would re-link a claimed bill's document. Writes the link and a GST Log row "IMS".
	Returns {"message"}.
	"""
	require(ACT_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.link(inward, doctype, name)


@frappe.whitelist(methods=["POST"])
def match_unlink(inward: str) -> dict:
	"""Unlink a supplier document from its bill and keep it out of automatic matching (India Compliance's "Unlinked"). Accounts Manager, GST Manager or System Manager.

	inward: the GST Inward Supply name. Refused where it would unlink a claimed bill's document. Writes the
	document and a GST Log row "IMS". Returns {"message"}.
	"""
	require(ACT_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.unlink(inward)


# ── autopilot (gst/autopilot.py) ────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def autopilot_status(gstin: str | None = None) -> dict:
	"""Return what the autopilot (the routine GST work the system does itself) did today, what failed and what it leaves to a person. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. Returns {"on", "last_run" (ISO or None),
	"did" {linked, accepted, uploaded, claimed, drafts} (since the start of today, what still stands),
	"otp_needed" [GSTINs with no valid session while Pull from GST Portal is on], "errors" [today's failures,
	newest first], "notes" [what the autopilot leaves and why], "pulls_on"}. Cached: refresh=1 works the
	answer out now instead of serving the stored one (up to a day old). GST viewers: Accounts User, Accounts
	Manager, Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.status(gstin or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def autopilot_activity(gstin: str | None = None, limit: str | int | None = 100) -> list:
	"""List the autopilot's actions, newest first, each with whether it can be undone and why not. Writes nothing; any GST viewer.

	gstin: one of the company's own GSTINs; left out, every GSTIN. limit: at most this many (default 100, up
	to 500). Returns [{"name" (the GST Log row: pass it to autopilot_undo), "at", "kind" (link, accept,
	upload, claim, draft, regenerate, error), "action", "gstin", "period", "documents", "count", "message",
	"actor" "Autopilot", "run_by", "undone", "undo_ok", "why"}]. Cached: refresh=1 works the answer out now
	instead of serving the stored one (up to a day old). GST viewers: Accounts User, Accounts Manager, GST Manager,
	Accounts Intelligence User or Manager, System Manager.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.activity(gstin or None, frappe.utils.cint(limit) or 100)


@frappe.whitelist(methods=["POST"])
def autopilot_undo(log_name: str) -> dict:
	"""Take back one autopilot action where it still can: unclaim, put the IMS action back, unlink or delete the draft. Accounts Manager, GST Manager or System Manager.

	log_name: the GST Log row of the action (source Autopilot; autopilot_activity's "name"). Refused where
	undo_ok is false: an upload or a regeneration (made on the portal), an IMS action already sent, a
	submitted journal entry. What is undone is a person's from then on: the autopilot never does it again.
	Writes the change, marks the row undone. Returns {"message"}.
	"""
	require(ACT_ROLES)
	from accounts_intelligence.gst import autopilot

	return autopilot.undo(log_name)


@frappe.whitelist(methods=["POST"])
def autopilot_run(gstin: str | None = None) -> dict:
	"""Run the autopilot now for every own GSTIN or one: link, accept in IMS, claim, draft reversals, upload to the portal. Accounts Manager, GST Manager or System Manager.

	Each GSTIN is its own transaction, committed inside its lock, the upload last (autopilot._run_one). The
	steps: read the portal's answer to earlier uploads; link exact matches; accept exactly matching IMS
	documents; claim bills ready for an open GSTR-3B; book Rule 37 and Rules 42 / 43 reversals as draft
	journal entries; with "Pull from GST Portal" on and a session, upload its own acceptances and regenerate
	GSTR-2B. It never rejects, never submits a journal entry and never sends a person's decision. Changes the
	return and reaches the portal: call it only on the user's explicit yes. Returns {"gstins": {gstin:
	{linked, accepted, uploaded, claimed, drafts, session, upload, regenerate, errors, busy?}}} or
	{"skipped": why}.
	"""
	require(ACT_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.run(gstin or None, commit=True)


# ── month close (gst/close.py) ──────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def close_steps(gstin: str, period: str) -> dict:
	"""Return the month-close steps of one GSTIN's GSTR-3B period, in order, each with its state and the page that does it; read-only, any role that may view GST.

	GSTR-3B is the monthly (or quarterly) return that pays the tax and claims input tax credit (ITC).
	gstin: one of the company's own GSTINs (15 characters); any other is refused. period: the return period
	"MMYYYY" (e.g. "042026"); a quarterly filer's mid-quarter month means its quarter (the answer's period).
	Step keys, in order: portal, sales, gstr1, matched, ims, claims, others (only with job work, ISD or
	TDS / TCS), filed, tieout, ledgers (the GST role accounts against the returns), recon, annual (March's
	period only); numbered by position.
	Each step: {key, number, title, state: done | todo | blocked | missing | na, count, detail,
	link: {page, params}, links: [{label, page, params}]}.
	Returns {gstin, period, filed, locked, quarterly, periods (the selectable periods, newest first), steps}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import close

	return close.steps(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def close_board(period: str | None = None) -> dict:
	"""Return one month's close steps for every own GSTIN side by side, a column per step; read-only, any role that may view GST.

	period: "MMYYYY"; left out, the month being filed (the one before the open month). Each GSTIN is shown at
	its own return period of that month (a quarterly filer's quarter end).
	Returns {period, columns: [{key, title, totals: {state: GSTIN count}}] in close order (see close_steps),
	gstins: [{gstin, period, filed, isd, steps: {key: {state, count, detail, link: {page, params}}}}]}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import close

	return close.board(period or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def claim_flow(gstin: str, period: str | None = None) -> dict:
	"""Return the claim flow of one GSTIN's GSTR-3B period: every bill and supplier document at the one stage it waits at, from matching to GSTR-3B; read-only, any role that may view GST.

	Input tax credit (ITC) on a purchase is claimed in GSTR-3B only after its supplier document is matched to
	the bill, accepted in IMS (the portal's Invoice Management System), uploaded, and carried by GSTR-2B (the
	portal's monthly statement of ITC available). gstin: one of the company's own GSTINs (15 characters); any
	other is refused. period: the GSTR-3B period "MMYYYY" (e.g. "112026"); a quarterly filer's mid-quarter
	month means its quarter; omitted, the first return not filed. A period before the start period or after
	the open one is answered for the nearest return, and "asked" says which was asked.
	Stage keys, in order: match, decide, upload, gstr2b, claim, gstr3b. Each item is one supply:
	{key, stage (a stage key, or "held": unclaimed for a reason no step names, or "elsewhere": ready for
	another return), bill (a row of claims, or null), doc (a row of ims_rows, or null), why (what is left to
	do), late (a bill missed in a filed return, claimed late in this one), tax (the bill's ITC, or the
	document's tax)}. The bills are every unclaimed bill posted up to the period and the bills claimed in it;
	the documents are of a month from the start period to the period.
	Returns {gstin, period, asked, months, quarterly, periods (the periods to choose from, newest first),
	session_valid, gstr2b [{month, state: downloaded | no data | missing | not due, comes, downloaded_on}],
	gstr3b {filed, locked, due, overdue}, stages [{key, count, tax}], held, elsewhere [{period, kind: ready |
	late | missed, count}], items}. refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import claim_flow as flow

	return flow.flow(gstin, period or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def reverse_charge(gstin: str, from_period: str | None = None, to_period: str | None = None) -> dict:
	"""Return one GSTIN's reverse charge, GSTR-3B return by return: tax in the books, in GSTR-2B and in 3.1(d) as filed, its bills and what needs a person; read-only, any role that may view GST.

	Under reverse charge the buyer pays the supplier's GST in cash in 3.1(d) of the GSTR-3B and takes its credit
	in 4(A)(3) (4(A)(2) for an import of services). GSTR-2B has only what registered suppliers reported under
	reverse charge: tax on bills of unregistered suppliers and imports of services is in the books alone.
	gstin: one of the company's own GSTINs. from_period, to_period: "MMYYYY", by return period (a month of a
	quarterly filer counts as its quarter); left out, from the GST start period to the current return.
	Returns {gstin, from_period, to_period,
	months: one row per return {period, filed_on (date, or null while not filed),
	books {count, taxable, igst, cgst, sgst, cess, tax}: the reverse-charge bills posted in the return's months,
	kinds {registered | unregistered | import: {count, tax}}: the same by the supplier,
	late {count, tax}: of them, bills booked after the return was filed (their tax is not in it),
	gstr2b {count, tax}: reverse-charge documents in GSTR-2B (null until GSTR-2B of the months is downloaded),
	no_bill {count, tax}: of them, documents with no bill linked,
	filed {igst, cgst, sgst, cess, tax}: 3.1(d) as filed (null while not filed or not readable),
	short: tax in the books that the filed 3.1(d) does not have, head by head (null while filed is),
	more: tax in the filed 3.1(d) that the books do not have,
	credit: reverse-charge credit the claim register has in the return (4(A)(2) + 4(A)(3))},
	total: the rows added up,
	bills [{doctype, name, bill_no, posting_date, period, supplier_name, supplier_gstin,
	kind registered | unregistered | import, taxable, igst, cgst, sgst, cess, tax, status (claim register),
	claimed_in, late, nil (ticked reverse charge with no tax), document (the supplier document linked)}],
	documents: the reverse-charge documents of GSTR-2B [{name, bill_no, bill_date, period, supplier_name,
	supplier_gstin, taxable, igst, cgst, sgst, cess, tax, bill (linked bill, or null), bill_reverse_charge}],
	checks: what needs a person [{key short | no_bill | not_reverse_charge | nil, title, detail, count, amount,
	tone red | amber}]}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	for period in (from_period, to_period):
		if period:
			_period_arg(period)
	from accounts_intelligence.gst import reverse_charge as page

	return page.statement(gstin, from_period or None, to_period or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def next_actions(gstin: str | None = None) -> list:
	"""Return what to do next across every open GSTR-3B period of every own GSTIN (or one), most urgent first; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN of the company.
	Each action is an open month-close step (state todo, blocked or missing; see close_steps) of a period
	from the GST start period to the open one: {gstin, period, periods, key, number, title, state, detail,
	count, link: {page, params}, due_date, overdue, status_unknown}. Sorted overdue first, then status not
	known, then the oldest period, then the step number. A step open in several periods of a GSTIN is one
	action (count: how many periods; link: the earliest's), except a blocked tie-out, listed per period.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import close

	return close.next_actions(gstin or None)


# ── sales: GSTR-1 (gst/sales/gstr1.py) ──────────────────────────────────────


def _period_arg(period: str):
	from accounts_intelligence.gst import periods

	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def gstr1_periods(gstin: str | None = None) -> list:
	"""Return every GSTR-1 period of the company's GSTINs (or one), newest first, with the books against the filed return; read-only, any role that may view GST.

	GSTR-1 is the return of outward supplies (sales). gstin: one of the company's own GSTINs; left out,
	every GSTIN. Read from the stored records: nothing is worked out here (gstr1_recompute does that).
	Each row: {gstin, state, period, status, due_date, filing_date, books, filed, difference (books - filed),
	counts {mismatch, missing_in_gstr1, missing_in_books}, checked_on, drill {books, filed}}; figures are
	{taxable, igst, cgst, sgst, cess}. status: Not due, Due, Overdue, Status not known, Filed – no data,
	Ties, Differs, Not computed (never worked out, or sales changed since).
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	return breakup.mark_gstr1(gstr1.periods_list(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def gstr1_detail(gstin: str, period: str) -> dict:
	"""Return one GSTR-1 period's stored summaries and differing rows, with a note when not worked out or stale; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs. period: "MMYYYY"; a quarterly filer's month means its quarter.
	Never worked out here (a GSTIN may have thousands of invoices a month): when the note asks for it, call
	gstr1_recompute. Returns {summary_books, summary_filed, rows (the rows India Compliance's reconciliation
	finds differing), tables (table by table; None when not worked out with them), note}; figures carry
	"drill" entries for breakup.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	return breakup.mark_gstr1_detail(gstr1.detail(gstin, period), gstin, period)


@frappe.whitelist(methods=["POST"])
def gstr1_recompute(gstin: str, period: str) -> dict:
	"""Work one GSTR-1 period out again from the books and India Compliance's filed data and store the result; Accounts Manager, GST Manager or System Manager only.

	Changes no books and nothing of India Compliance's; writes the period's Accounts Intelligence GST Return
	record and commits it with the request (the claim roles). gstin: one of the company's own GSTINs.
	period: "MMYYYY"; a quarterly filer's month means its quarter.
	Returns the period's row as gstr1_periods lists it.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst.sales import gstr1

	return gstr1.recompute(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def sales_checks(gstin: str | None = None, code: str | None = None) -> dict:
	"""Return the e-invoice, e-way bill and HSN issues of sales (E1–E5, H1–H3) with their counts; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN. code: one of E1, E2, E3, E4, E5, H1,
	H2, H3 lists only its rows (the counts stay whole).
	Returns {counts: {E1 .. H3: n}, rows: [issue, each with whether it is explained]}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import sales

	if code and code not in sales.CHECK_CODES:
		frappe.throw(_("{0} is not a sales check.").format(code))
	return sales.checks(gstin or None, code or None)


# ── GSTR-3B every table, interest and late fee, credit ledger (gst/liability/) ───


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any, live=True)
def gstr3b_periods(gstin: str | None = None) -> list:
	"""Return every GSTR-3B period from the GST start period, newest first, with each table's books against filed; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN.
	Each row: {gstin, state, period, filed, filing_date, due_date, days_late, status, tables: {3.1a, 3.1b,
	3.1c, 3.1d, 3.1e, 3.1.1, 3.2, 4C, 5, 5.1, 6.1: books against filed, state ties | differs | unreadable |
	na}, interest, late_fee (due against paid), checked_on}, with "drill" entries.
	status: Not filed, Status not known, Awaiting filed data, Not worked out yet (worked out in the
	background), Differs, Partly unreadable, Ties.
	refresh=1 works the answer out now instead of serving the cached one; live=1 works it out in the
	request and stores nothing (the open periods a reversal may be posted in, read right before a write).
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import gstr3b

	return breakup.mark_gstr3b(gstr3b.periods_list(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def gstr3b_prepare(gstin: str, period: str) -> dict:
	"""Return the figures to file in one GSTIN's GSTR-3B for a period, with what the return would leave out; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs. period: "MMYYYY"; a quarterly filer's month means its quarter.
	3.1, 3.1.1, 3.2 and 5 come from the books (India Compliance's report by posting date), Table 4 from the
	claim register, 6.1 from them (credit used in the order of section 49(5) and rule 88A).
	Returns {gstin, period, 3.1, 3.1.1, 3.2, 4: {A, B, C, D}, 5, 6.1: {liability, itc_available, itc_use,
	cash}, notes, warnings}; figures carry "drill" entries.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import gstr3b

	return breakup.mark_prepare(gstr3b.prepare(gstin, period, with_warnings=True))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def reconciliations(gstin: str, period: str) -> list:
	"""Return the six reconciliation statements of one GSTIN's return period, each ending at its unexplained difference; read-only, any role that may view GST.

	GSTR-2B is the monthly statement of ITC the suppliers' returns make available. period: "MMYYYY".
	Statements (key): gstr1_books (GSTR-1 books to as filed), 2b_books (ITC in GSTR-2B to the books),
	3b_2b (GSTR-2B to GSTR-3B 4(A)(5)), gstr1_3b (GSTR-1 tax to 3.1(a) + 3.1(b) tax), rcm_cash
	(reverse-charge tax to the cash paid), liability (tax payable to credit used and cash paid).
	Each: {key, title, start: {label, heads, drill}, lines: [{key, label, sign, heads, count, drill}],
	end: {label, heads, drill}, unexplained, state: nil | difference | not_known, why}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import recon

	return recon.statements(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def credit_ledger(gstin: str) -> dict:
	"""Return the electronic credit ledger rebuilt from the filed returns, period by period, against the books' input; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs. The ledger needs an opening (set_ledger_opening).
	Returns {opening (heads, or None until set), opening_set, rows: [{period, itc_in, itc_used, closing,
	books_input, difference, state, why}], setoff_in_books, ecrs_opening (heads, or None until set_ecrs_opening)},
	with "drill" entries; a figure that cannot be had (no opening, 4C or 6.1 unreadable, or after one) is None and
	why says why.
	refresh=1 works the answer out now instead of serving the cached one; live=1 works it out in the
	request and stores nothing (the opening a form starts from, read right before a write).
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import ledger

	return breakup.mark_ledger(ledger.credit_ledger(gstin), gstin)


@frappe.whitelist(methods=["POST"])
def set_ledger_opening(gstin: str, values: str | dict) -> dict:
	"""Set the credit ledger's opening balance per head and log it in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	The opening is the electronic credit ledger's balance before the first period under control.
	gstin: one of the company's own GSTINs. values: {igst, cgst, sgst, cess} in rupees, as a JSON string or
	an object; a head left out is 0. Returns {"ok": true}.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.liability import ledger

	heads = frappe.parse_json(values) if isinstance(values, str) else values
	ledger.set_opening(gstin, heads)
	register.log("Tie-out", ledger.STATUS, [gstin], message=f"Credit ledger opening set: {frappe.as_json(heads)}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def set_ecrs_opening(gstin: str, values: str | dict) -> dict:
	"""Set the ECRS opening balance per head and log it in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	The ECRS (Electronic Credit Reversal and Re-claimed Statement) opening is ITC reversed in GSTR-3B 4(B)(2) before
	the first period under control and not reclaimed yet, as the portal's ECRS statement shows it. Until it is entered
	the ECRS balance is not known and a 4(D)(1) reclaim is not judged against it (L14). gstin: one of the company's own
	GSTINs. values: {igst, cgst, sgst, cess} in rupees, as a JSON string or an object; a head left out is 0. Returns
	{"ok": true}.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.liability import ledger

	heads = frappe.parse_json(values) if isinstance(values, str) else values
	ledger.set_ecrs_opening(gstin, heads)
	register.log("Tie-out", ledger.STATUS, [gstin], message=f"ECRS opening set: {frappe.as_json(heads)}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def set_due_date(gstin: str, return_type: str, period: str, due_date: str | None = None) -> dict:
	"""Set or clear a return period's due date as extended by notification, logged in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	gstin: one of the company's own GSTINs. return_type: "GSTR-1" or "GSTR-3B". period: "MMYYYY" (a
	quarterly filer's month means its quarter). due_date: "YYYY-MM-DD", after the period ends; empty or left
	out puts the statutory due date back.
	Returns the period's row as gstr1_periods or gstr3b_periods lists it.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import due

	doc = due.set_override(gstin, return_type, period, due_date or None)
	register.log(
		"Tie-out", doc.doctype, [doc.name], period=doc.period,
		message=f"{return_type} due date set by hand: {due_date or 'statutory again'}",
	)  # fmt: skip
	if return_type == "GSTR-1":
		from accounts_intelligence.gst.sales import gstr1

		return gstr1.row_of(gstin, doc.period)
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b.row_of(gstin, doc.period)


@frappe.whitelist(methods=["POST"])
def set_filed_tables(gstin: str, period: str, tables: str | dict) -> dict:
	"""Store GSTR-3B tables 5.1 / 6.1 typed from the filed return, logged in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Only for a table the portal's data cannot give.
	gstin: one of the company's own GSTINs. period: a filed GSTR-3B period "MMYYYY".
	tables: a JSON string or object with "5.1" ({interest, late_fee}) and / or "6.1" ({liability: {other,
	rcm}, cash: {tax, interest, late_fee}, itc: {credit head: heads}}); heads are {igst, cgst, sgst, cess}.
	A table that came from the portal cannot be replaced.
	Returns the period's row as gstr3b_periods lists it.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst.liability import gstr3b

	values = frappe.parse_json(tables) if isinstance(tables, str) else tables
	row = gstr3b.set_hand_tables(gstin, period, values)
	register.log(
		"Tie-out", gstr3b.DOCTYPE, [gstr3b.name_of(gstin, row["period"])], period=row["period"],
		message=f"Filed tables entered by hand: {', '.join(sorted(values))}",
	)  # fmt: skip
	return row


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def itc_bridge(gstin: str, period: str) -> dict:
	"""Return ITC of the bills posted in a period against ITC claimed in its GSTR-3B, line by line to a nil difference; read-only, any role that may view GST.

	ITC (input tax credit) is the GST paid on purchases that may be set off against the tax payable.
	gstin: one of the company's own GSTINs. period: "MMYYYY".
	Returns {gstin, period (the return period), by_posting, by_claim, lines: [{key, label, sign "+" | "-",
	heads, drill}], difference, drill: {by_posting, by_claim}}; every line is listed, nil or not.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import bridge

	return bridge.work_out(gstin, period)


# ── reversals: Rules 37, 37A, 42 / 43 and 17(5) (gst/reversal/) ─────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def rule42(gstin: str, fy: str) -> dict:
	"""Return Rules 42 / 43 of one GSTIN's financial year: each period's reversal required against booked, and the true-up; read-only, any role that may view GST.

	Rules 42 / 43 reverse the share of common ITC (inputs, capital goods) that goes to exempt supplies.
	gstin: one of the company's own GSTINs. fy: "2026-2027" (or "2026-27").
	Returns {months: [{period, common credit, exempt and total turnover, ratio, required, booked,
	difference, state, ...}], annual (the true-up), applicable, why}, with "drill" entries.
	refresh=1 works the answer out now instead of serving the cached one; live=1 works it out in the
	request and stores nothing (a reversal's amount, read right before booking it).
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.reversal import rule42 as rules

	return breakup.mark_rule42(rules.months(gstin, fy), gstin, fy)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any, live=True)
def reversals(gstin: str | None = None, rule: str | None = None, state: str | None = "all") -> dict:
	"""Return every ITC reversal due, booked, reclaim due or reclaimed (Rules 37, 37A, 42 / 43) and the 17(5) credit; read-only, any role that may view GST.

	Rule 37: ITC of a bill not paid within 180 days is reversed, and reclaimed once paid. Rule 37A: ITC of a
	bill whose supplier has not filed its GSTR-3B by 30 September after the year. 17(5): blocked credit,
	booked by India Compliance itself.
	gstin: one of the company's own GSTINs; left out, every GSTIN. rule: "Rule 37", "Rule 37A", "Rule 42",
	"Rule 43" or "17(5)". state: "due", "booked", "reclaim" (reclaim due and reclaimed) or "all" (default).
	Returns {rows: [{rule, gstin, period_due, reference_doctype, reference_name, supplier, invoice_date,
	day_180, unpaid, igst, cgst, sgst, cess, state, journal_entry, reclaim_journal_entry, register, why,
	...}],
	counts, notes, reclaimable {count, amount, by_fy}}; counts and reclaimable ignore the state filter.
	refresh=1 works the answer out now instead of serving the cached one; live=1 works it out in the
	request and stores nothing (a reversal's or a reclaim's amount, read right before booking it).
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.reversal import view

	return breakup.mark_reversals(view.reversals(gstin or None, rule or None, state or "all"), gstin)


def _json_list(value) -> list:
	value = frappe.parse_json(value) if isinstance(value, str) else value
	if value is None:
		return []
	if not isinstance(value, list):
		frappe.throw(_("Expected a list."))
	return value


@frappe.whitelist(methods=["POST"])
def book_reversal(rule: str, gstin: str, items: str | list, period: str | None = None) -> dict:
	"""Book a draft "Reversal Of ITC" journal entry with Draft reversal register rows (Rules 37, 37A, 42, 43); Accounts Manager, GST Manager or System Manager only.

	Nothing is submitted: a person reviews and submits the journal entry. Logged in the GST Log.
	rule: "Rule 37", "Rule 37A", "Rule 42" or "Rule 43". gstin: one of the company's own GSTINs.
	items: a JSON string or list. Rules 37 / 37A: [{doctype, name}] of the bills (a reversals row's
	reference_doctype and reference_name). Rules 42 / 43: [] for every period up to period with more to
	reverse, or [{period}].
	period: an open GSTR-3B period "MMYYYY", the entry posted on its last day; by default the first open
	one from the period the reversal is due in. Each register row keeps the period it was due for.
	Returns {journal_entry, rows: [register names]}.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.reversal import book

	return book.book_reversal(rule, gstin, _json_list(items), period or None)


@frappe.whitelist(methods=["POST"])
def book_reclaim(register_names: str | list, period: str | None = None) -> dict:
	"""Create one draft "Reclaim of ITC Reversal" journal entry for reversal register rows due for reclaim; Accounts Manager, GST Manager or System Manager only.

	Nothing is submitted: a person reviews and submits the journal entry. Logged in the GST Log.
	register_names: a JSON string or list of reversal register names (a reversals row's "register"), of one
	GSTIN at a time. A reclaim is due once a Rule 37 bill is paid in full, or a Rule 37A supplier's GSTR-3B
	is filed. period: "MMYYYY", the entry posted on its last day; default the GSTIN's open return period.
	Returns {journal_entry}.
	"""
	require(ACT_ROLES)
	from accounts_intelligence.gst.reversal import book

	return book.book_reclaim(_json_list(register_names), period or None)


# ── other returns: suppliers, TDS / TCS, ISD, job work (gst/other/) ─────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def suppliers(gstin: str | None = None) -> dict:
	"""Return every supplier GSTIN of the company's bills with its checks A1 (cancelled), A2 (not in GSTR-1), A3 (no GSTR-3B); read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN. GSTR-2A is the statement built from the
	suppliers' GSTR-1 as they file it; while it is off, A2 and A3 are not judged and a row's GSTR-2A counts
	are None.
	Returns {gstr2a_on, source, rows: one per supplier GSTIN, troubled first, with periods, bills_by_period,
	a1_explained, open_by_period}, with "drill" entries.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import suppliers as view

	return breakup.mark_suppliers(view.view(gstin or None), gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def tdstcs(gstin: str | None = None, period: str | None = None) -> dict:
	"""Return GST TDS / TCS credits per GSTIN, month and kind, the portal (GSTR-2A) against the books; read-only, any role that may view GST.

	Books: debits to the receivable accounts set in Accounts Intelligence Settings.
	GST TDS: tax a government buyer deducts from its payments (section 51, GSTR-7). GST TCS: tax an
	e-commerce operator collects on sales through it (section 52, GSTR-8). Income-tax TDS is not here.
	gstin: one of the company's own GSTINs; left out, every GSTIN. period: "MMYYYY" for one month only.
	Returns {rows: [{gstin, period, kind TDS | TCS, portal, books, difference, accounts_set, compared heads |
	total, operators (TCS: sales through each operator, its credit, Table 14(a) against its GSTR-8), ...}]},
	every figure with its "drill" entry; a side that is not known is None.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import tdstcs as credits

	return {"rows": breakup.mark_tdstcs(credits.rows(gstin or None, period=period or None))}


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def isd(gstin: str | None = None) -> dict:
	"""Return ISD credit as distributor (received against distributed) and as recipient (GSTR-2B against ISD invoices booked); read-only, any role that may view GST.

	As distributor per ISD GSTIN and month; as recipient, ISD credit in GSTR-2B against the ISD Recipient
	Invoices booked, per GSTIN and GSTR-2B period.
	An ISD (Input Service Distributor) registration receives bills for common services and passes the credit
	on to the company's other GSTINs. gstin: one of the company's own GSTINs; left out, every GSTIN.
	Returns {distributor: [...], recipient: [...]} with "drill" entries, registrations (the ISD GSTINs and every
	GSTIN of the PAN not counted, each with why), note (why no ISD registration is known, or null) and setup (the
	setup line "an ISD registration": done unless the company has several GSTINs and no ISD).
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import isd as distribution

	return breakup.mark_isd(distribution.view(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def jobwork(gstin: str | None = None) -> dict:
	"""Return goods at job workers, each challan line with what came back and its limit, and the ITC-04 periods; read-only, any role that may view GST.

	ITC-04 is the statement of goods sent to and received back from job workers: half-yearly above ₹5 crore
	turnover, else yearly. Inputs must come back within one year, capital goods within three, or they count
	as supplied on the day they were sent. gstin: one of the company's own GSTINs; left out, every GSTIN.
	Returns {challans, itc04 (periods with movements, each marked filed or not)}, with "drill" entries.
	Mark a period filed with mark_itc04_filed.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import itc04

	return breakup.mark_jobwork(itc04.view(gstin or None))


@frappe.whitelist(methods=["POST"])
def mark_itc04_filed(gstin: str, period: str, filed: str | int = 1) -> dict:
	"""Mark one GSTIN's ITC-04 for a period filed on the portal, or not, and log it in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	Nothing is sent to the portal: it records what was filed there. gstin: one of the company's own GSTINs.
	period: "H1 2026-27", "H2 2026-27" or "2026-27" (yearly). filed: 1 (default) filed, 0 not filed.
	Returns {"ok": true, "filed": bool}.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.other import itc04

	done = frappe.utils.cint(filed)
	doc = itc04.mark_filed(gstin, period, bool(done))
	register.log("Tie-out", doc.doctype, [doc.name], message=f"ITC-04 {period} of {gstin} marked {'filed' if done else 'not filed'}")
	return {"ok": True, "filed": bool(done)}


# ── annual: GSTR-9 and GSTR-9C (gst/annual/) ─────────────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def annual(gstin: str, fy: str) -> dict:
	"""Return one GSTIN's stored GSTR-9 and GSTR-9C for a financial year, every line with its source and the checks; read-only, any role that may view GST.

	GSTR-9 is the annual return; GSTR-9C reconciles the books with it. gstin: one of the company's own
	GSTINs. fy: "2026-2027" (or "2026-27"). Never worked out here (annual_recompute does that): a year never
	worked out reads with no tables and "missing" says so.
	Returns {gstin, fy, computed_on, tables, gstr9c, checks (Y1, Y2), check_states, complete, missing (what
	the year lacks), tolerance}, with "drill" entries.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.annual import year

	return breakup.mark_annual(year.view(gstin, fy), gstin, fy)


@frappe.whitelist(methods=["POST"])
def annual_recompute(gstin: str, fy: str) -> dict:
	"""Work one GSTIN's GSTR-9 / 9C year out again and store it, logged in the GST Log; Accounts Manager, GST Manager or System Manager only.

	Worked out from the filed returns, the register, GSTR-2B and the books. Lines typed by hand
	(annual_manual) stay. Changes no books. gstin: one of the company's own GSTINs.
	fy: "2026-2027" (or "2026-27"). Returns the year as annual returns it.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.annual import DOCTYPE, name_of, parse_fy, year

	result = year.compute(gstin, fy)
	register.log("Tie-out", DOCTYPE, [name_of(gstin, parse_fy(fy))], message=f"GSTR-9 / 9C {fy} of {gstin} worked out")
	return result


@frappe.whitelist(methods=["POST"])
def annual_manual(gstin: str, fy: str, key: str, values: str | dict | None = None) -> dict:
	"""Type one GSTR-9 / 9C line the returns cannot give, or take it back, logged in the GST Log; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	gstin: one of the company's own GSTINs. fy: "2026-2027". key: GSTR-9 6K, 6L, 6M, 7B, 7F, 7G, 8E, 8F or
	14-paid; GSTR-9C 5B to 5O, 12B or 12C. values: {taxable, igst, cgst, sgst, cess} in rupees, a JSON
	string or an object (a column left out is 0); {} or left out takes the typed line back.
	Kept when the year is worked out again; a year never worked out is worked out first.
	Returns the year as annual returns it.
	"""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.annual import DOCTYPE, name_of, parse_fy, year

	parsed = frappe.parse_json(values) if isinstance(values, str) else values
	result = year.set_manual(gstin, fy, key, parsed)
	register.log(
		"Tie-out", DOCTYPE, [name_of(gstin, parse_fy(fy))], message=f"GSTR-9 / 9C {fy} of {gstin}: line {key} typed by hand"
	)
	return result


@frappe.whitelist(methods=["GET"])
def annual_csv(gstin: str, fy: str) -> None:
	"""Send one GSTIN's stored GSTR-9 / 9C year as a CSV file download; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs. fy: "2026-2027". Every line (form, table, line, label, taxable
	value and tax per head, source, typed by hand), then what the year is missing and its checks. Read as
	stored, never worked out. The answer is the file (filename, filecontent, type "download"); returns None.
	"""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.annual import fy_label, parse_fy, year

	content = year.csv_content(gstin, fy)
	frappe.response["filename"] = f"GSTR-9 {gstin} {fy_label(parse_fy(fy))}.csv"
	frappe.response["filecontent"] = content
	frappe.response["type"] = "download"


# ── drill-down: the documents behind a figure (gst/breakup.py) ───────────────


@fresh.cached(_view_any)
def _breakup(figure: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
			 extra: str | None = None) -> dict:  # fmt: skip
	"""The breakup as worked out, cached (api.breakup checks the figure the page showed against it, after the cache)."""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import breakup as figures

	return figures.worked_out(figure, gstin or None, period or None, head or None, extra or None)


@frappe.whitelist(methods=["GET"])
def breakup(figure: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
			extra: str | None = None, shown: str | float | dict | None = None, shown_at: str | None = None,
			refresh: str | int | None = None, live: str | int | None = None) -> dict:  # fmt: skip
	"""Return the documents behind one figure a GST page shows, with the lines that reconcile them to the figure; read-only, any role that may view GST.

	Every figure that opens its documents comes with a "drill" entry on the object that holds it in a GST
	page's answer: drill: {field: {figure, gstin, period, head?, extra?}}. Pass that entry's values here as
	they are: figure (e.g. "home.compare", "compare.documents", "recon.line"), gstin (blank: the company),
	period, head (igst, cgst, sgst or cess), extra ("key=value;key=value").
	shown: the figure as the page showed it (a number, or heads as JSON); shown_at: when that answer was
	worked out. Both are checked after the cache: differing beyond the tolerance, a difference line says so.
	Returns {title, figure, gstin, period, head, source, total, rows (at most 2000, each with its key),
	count, truncated, rows_total, reconcile: [{label, kind bridge | rounding | difference, heads}],
	adds_up}; rows_total + reconcile = total, and adds_up is false when a difference line has an amount.
	refresh=1 works the answer out now instead of serving the cached one (no live=1 here).
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import breakup as figures

	flags = {k: v for k, v in (("refresh", refresh), ("live", live)) if v not in (None, "")}
	return figures.compare_shown(_breakup(figure, gstin, period, head, extra, **flags), shown, shown_at)


# served from _breakup's cache: it is the cached GET (gst/fresh.py), the figure shown is compared after it
breakup.fresh_path = _breakup.fresh_path
breakup.fresh_live = getattr(_breakup, "fresh_live", False)


@frappe.whitelist(methods=["GET"])
def breakup_csv(figure: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
				extra: str | None = None) -> None:  # fmt: skip
	"""Send the documents behind one figure as a CSV file download, worked out live, every document up to 200,000; read-only, any role that may view GST.

	Arguments as breakup's (from a page's "drill" entry). A last line says so when the rows stop at the cap
	(the totals still cover every document). The answer is the file (filename, filecontent, type
	"download"); returns None.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import breakup as figures

	result = figures.worked_out(figure, gstin or None, period or None, head or None, extra or None, cap=figures.CSV_CAP)
	name = " ".join(x for x in (result["title"], result["gstin"], result["period"]) if x)
	frappe.response["filename"] = f"{re.sub(r'[^A-Za-z0-9 ._()-]+', ' ', name).strip()}.csv"
	frappe.response["filecontent"] = figures.csv_content(result)
	frappe.response["type"] = "download"


# ── Home and Compare (gst/home.py, gst/compare.py) ──────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def home(gstin: str | None = None, period: str | None = None) -> dict:
	"""Return GST Home: is GST in order, ERP vs GST portal vs IMS for the period, what needs a person, and what autopilot did; read-only, any role that may view GST.

	IMS (Invoice Management System): where the buyer accepts, rejects or keeps pending each supplier document
	before its GSTR-2B. gstin: one of the company's own GSTINs; left out, the company. period: "MMYYYY";
	default the open month. Buckets and needs_you cover what is open up to the period, from the GST start.
	Returns {verdict (as verdict returns it), period, compare: [{key purchases | sales | gstr3b | ledger |
	tdstcs | reversals, label, erp, portal, ims, gap, state ok | gap | unknown | na, note, note_detail,
	drill, link, gstins}], needs_you: [{key, title, detail, count, amount, tone red | amber, action
	{label, method, args} or None, link, gstin}], autopilot {on, last_run, did, otp_needed, errors},
	buckets: [{key, label, count, taxable, itc, note, filter (compare arguments listing these rows)}],
	header, alerts, note}. A needs_you action names a write of this API: a person confirms it first.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	from accounts_intelligence.gst import home as screen

	return screen.home(gstin or None, period or None)


@frappe.whitelist(methods=["POST"])
def excel(name: str, rows: str) -> None:
	"""Turn the rows a GST page shows into a real .xlsx file download (text stays text, numbers stay numbers); writes nothing, any role that may view GST.

	It reads nothing but what it is sent. name: the file's name (".xlsx" is added). rows: a JSON list of
	lists of text, numbers or nothing, at most 100,000 rows of 100 columns. The answer is the file
	(filename, filecontent, type "binary"); returns None.
	"""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import excel as xlsx

	content = xlsx.workbook(xlsx.parse(rows))
	frappe.response["filename"] = xlsx.filename(name)
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def compliance_calendar(gstin: str | None = None) -> dict:
	"""Return the GST compliance calendar: every duty by cycle with its due date, state and page, and the one due soonest; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN. Cycles: monthly, quarterly, half_yearly,
	yearly, notices. States: done, due, overdue, unknown, not_yet, na, info.
	Returns {today, now (the open item due soonest, or None), items: [{key, cycle, gstin, title, period,
	due_date, state, count, detail, link, help}]}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import calendar

	return calendar.calendar(gstin or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def compare(kind: str, gstin: str | None = None, period: str | None = None, view: str | None = "gaps",
			group_by: str | None = None, supplier: str | None = None, status: str | None = None, head: str | None = None,
			min_gap: str | float | None = None, apply_suggested: str | int | None = None,
			preset: str | None = None, scope: str | None = None) -> dict:  # fmt: skip
	"""Return the document grid ERP | GST portal | IMS of a return period, one status per row, with counts; read-only, any role that may view GST.

	kind: purchases (bills against GSTR-2B / IMS documents), sales (Sales Invoices against the filed GSTR-1,
	or the e-invoice before), reversals, purchases_2a (every GSTR-2A document). period: "MMYYYY"; default
	the open month. view: "gaps" (default: rows not ok) or "all". scope (purchases): "period" (default) or
	"open" (everything open up to the period: Home's scope). group_by: "supplier" (or "party"), or "type".
	Filters: supplier (GSTIN or part of a name), status (comma-separated statuses, or ims_accepted /
	ims_pending / ims_not_decided), head (igst, cgst, sgst, cess), min_gap (rupees), apply_suggested=1
	(rows whose suggested IMS action is not the current one), preset (claimable, needs_fix, follow_up,
	ims_decide, reversal_due).
	Statuses: purchases matched, mismatch, probable, missing_in_2b, 2b_not_out, missing_in_books,
	period_mismatch, amended, ims_rejected (purchases_2a adds 2a_only); sales matched, mismatch,
	missing_in_gstr1, missing_in_books, missing_irn, in_summary, not_filed, filed_no_data; reversals warning,
	due, draft, booked, reclaim_due, reclaimed.
	Returns {kind, period, scope, scope_label, gstins, rows (at most 500: {key, gstin, document, date, party,
	party_gstin, erp, portal, ims, status, ims_status, suggested_ims, gap, tone red | amber | ok, why, ...}),
	counts {all, matched, gaps, by_status}, truncated, note}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	from accounts_intelligence.gst import compare as grid

	return grid.compare(kind, gstin or None, period or None, view or "gaps", group_by or None, supplier, status, head,
						min_gap, apply_suggested, preset, scope or None)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def supplier_followup(gstin: str, supplier_gstin: str, period: str) -> dict:
	"""E-mail one supplier its bills missing in the period's GSTR-2B and log it in the GST Log ("Follow-up"); Accounts Manager, GST Manager or System Manager only.

	A real e-mail goes to the supplier's primary contact (else the first linked contact with an e-mail).
	Refused before the period's GSTR-2B is downloaded, when nothing of it is missing, and within 24 h of the
	last follow-up. gstin: one of the company's own GSTINs. supplier_gstin: the supplier's GSTIN.
	period: "MMYYYY". Returns {sent_to, contact, documents, supplier, message}.
	"""
	require(ACT_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import compare as grid

	return grid.followup(gstin, supplier_gstin, period)


# ── notices, orders and applications (round 6, gst/cases.py) ────────────────

CASE_ROLES = tuple(dict.fromkeys((*ACT_ROLES, *EXPLAIN_ROLES)))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def cases(gstin: str | None = None, kind: str | None = None, status: str | None = None) -> dict:
	"""Return the register of GST notices, orders and applications, most urgent first, with totals; read-only, any role that may view GST.

	gstin: one of the company's own GSTINs; left out, every GSTIN. kind: Notice, Order or Application.
	status: Pending, Replied, Hearing, Order received, Closed, Appeal, or "open" (not Closed).
	Returns {rows (most urgent first), totals {pending, due_7d, overdue, demand, paid, outstanding},
	options (the form's choices)}.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import cases as register

	return register.listed(gstin or None, kind or None, status or None)


@frappe.whitelist(methods=["POST"])
def case_save(values: str | dict) -> dict:
	"""Create a GST case (notice, order or application) or change one, with its payments; Accounts Manager, GST Manager, Accounts Intelligence Manager or System Manager.

	values: a JSON string or object of the case's fields: kind, form, section, reference_no, gstin, subject,
	issued_on, due_date, next_date, period_from, period_to, status, outcome, closed_on, authority,
	demand_tax, demand_interest, demand_penalty, demand_late_fee, amount_applied, amount_granted,
	tax_treatment, notes. With "name" it changes that case (write permission on it needed). "payments":
	[{paid_on, head, amount, paid_from, reference, journal_entry, payment_entry}] replaces the ones it had.
	Saved with the user's document permissions. Returns the case as cases lists it.
	"""
	require(CASE_ROLES)
	from accounts_intelligence.gst import cases as register

	values = frappe.parse_json(values) if isinstance(values, str) else dict(values or {})
	if not isinstance(values, dict):
		frappe.throw(_("values must be an object."))
	unknown = set(values) - {"name", "payments", *register.FIELDS}
	if unknown:
		frappe.throw(_("{0}: not a field of a case.").format(", ".join(sorted(unknown))))
	if values.get("gstin"):
		_own_gstin(values["gstin"])
	if values.get("name"):
		doc = frappe.get_doc(register.DOCTYPE, values["name"])
		doc.check_permission("write")
	else:
		doc = frappe.new_doc(register.DOCTYPE)
	doc.update({k: values[k] for k in register.FIELDS if k in values})
	if "payments" in values:
		rows = values["payments"] or []
		if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
			frappe.throw(_("payments must be a list of objects."))
		doc.set("payments", [{k: r.get(k) for k in register.PAYMENT_FIELDS} for r in rows])
	doc.save()
	return next(r for r in register.rows_of([doc.gstin]) if r["name"] == doc.name)


# ── classification: branch transfers (round 6, gst/classify.py) ─────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def branch_transfers(period: str, gstin: str | None = None) -> dict:
	"""Return, per pair of the company's GSTINs, what one invoiced the other in a month against what the other booked; read-only, any role that may view GST.

	period: the month "MMYYYY" (required). gstin: one of the company's own GSTINs, for only the pairs it
	sends or receives. Returns {period, gstins, pairs: [{sender, receiver, receiver_books, sent, booked,
	difference, lines (what explains the difference, each with its documents), tone, why, ...}], totals
	{sent, booked, difference}}, every figure drillable.
	refresh=1 works the answer out now instead of serving the cached one.
	"""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import classify

	return classify.branch_transfers(period, gstin or None)
