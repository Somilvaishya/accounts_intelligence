"""Endpoints of the GST section. Every endpoint checks roles on the server (spec section 12):

view                         Accounts User, Accounts Manager, Accounts Intelligence User / Manager, System Manager
explain / reopen a red item  Accounts Manager, Accounts Intelligence Manager, System Manager
claim, IMS, pulls            Accounts Manager, System Manager (plus India Compliance's own checks)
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

REVIEW = "Accounts Intelligence GST Review"
VIEW_ROLES = (
	"Accounts User",
	"Accounts Manager",
	"Accounts Intelligence User",
	"Accounts Intelligence Manager",
	"System Manager",
)
EXPLAIN_ROLES = ("Accounts Manager", "Accounts Intelligence Manager", "System Manager")
ACT_ROLES = ("Accounts Manager", "System Manager")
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
	"""Explain an issue: it stays listed, marked Explained. Returns the review's name."""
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
def reopen(review: str):
	"""Take an explanation back: the item is red again."""
	require(EXPLAIN_ROLES)
	doc = frappe.get_doc(REVIEW, review)
	doc.status = "Reopened"
	doc.save(ignore_permissions=True)
	register.log("Reopen", doc.reference_doctype, [doc.reference_name], period=doc.period, message=doc.rule)


@frappe.whitelist(methods=["POST"])
def set_filed_figures(gstin: str, period: str, figures: str | dict):
	"""Table 4 typed from a filed GSTR-3B, when it cannot be pulled from the portal."""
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
def explain_period(gstin: str, period: str, note: str):
	"""Accept a period's tie-out gap with a note: the period locks and the gap stays listed, explained."""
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
def reopen_period(gstin: str, period: str):
	"""Unlock a tied or explained period and tie it out again."""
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
def pull_now(gstin: str):
	"""Fetch the GSTIN's portal data now, in the background."""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	# one job per GSTIN: pressing it again while one is queued or running queues nothing more
	frappe.enqueue(
		"accounts_intelligence.gst.pull.pull", queue="long", timeout=1800, gstin=gstin, force=True,
		job_id=f"ai-gst-pull-{gstin}", deduplicate=True,
	)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def regenerate_2b(gstin: str, period: str):
	"""Ask the portal to regenerate the GSTIN's GSTR-2B; a scheduled job downloads it when it is ready. Refused with a
	plain reason before any portal call (pull.regenerate_refusal: pulls off, no session, GSTN's rule for the month, one
	still pending); the portal's refusal comes back as "The GST portal refused: <code> <message>"."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import pull

	pull.regenerate_2b(gstin, period)


@frappe.whitelist(methods=["GET"])
def regenerate_2b_check(gstin: str, period: str | None = None) -> dict:
	"""Whether Regenerate 2B may go now, and why not: {"ok", "why", "period"}; without a period also "months" (each
	{"period", "ok", "why"}, newest first) and "period" the newest that can. Read live (a session runs out by the
	minute); nothing reaches the portal."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import pull

	return pull.regenerate_check(gstin, period or None)


@frappe.whitelist(methods=["POST"])
def request_otp(gstin: str):
	"""Ask the portal for an OTP to log the GSTIN in (India Compliance's own call)."""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from india_compliance.gst_india.utils.gstr_utils import request_otp as ic_request_otp

	return ic_request_otp(gstin)


@frappe.whitelist(methods=["POST"])
def authenticate_otp(gstin: str, otp: str):
	"""Log the GSTIN in with the OTP (India Compliance's own call)."""
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from india_compliance.gst_india.utils.gstr_utils import authenticate_otp as ic_authenticate_otp

	return ic_authenticate_otp(gstin, otp)


# ── dashboard ───────────────────────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
def dashboard_boot() -> dict:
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
	"""What stops the app from comparing (round 6, G1–G7), one item each, done or not, with what to do
	(gst/checklist.py): [{key, gstin, done, title, detail, action, link, route}]. Cached, except the portal session
	items (G1): read at request time."""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import checklist

	return checklist.items()


@frappe.whitelist(methods=["GET"])
def gstin_setup() -> list:
	"""Every GSTIN of the company's addresses or PAN with its location, category, whether GST control counts it and why
	not (gst/gstins.py). Read live, like dashboard_boot: a setup screen read right after an address is fixed."""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import gstins

	return gstins.setup()


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def overview(gstin: str | None = None, from_period: str | None = None, to_period: str | None = None) -> dict:
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup, views

	return breakup.mark_overview(views.overview(gstin, from_period, to_period), gstin, from_period, to_period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def verdict(gstin: str | None = None) -> dict:
	"""Is GST in order: a summary and the lines that say why not (gst/verdict.py)."""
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
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.claims(tab, gstin, from_period, to_period)


@frappe.whitelist(methods=["GET"])
def bill_detail(doctype: str, name: str) -> dict:
	"""The bill drawer: only a bill of the company, on one of its own GSTINs."""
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
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup, views

	return breakup.mark_table4(views.table4(gstin, period))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def red_list(gstin: str | None = None) -> dict:
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import cache, issues

	items = cache.issues(gstin or None)
	return {"items": items, "summary": issues.summary(items)}


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def missing_data(gstin: str | None = None) -> list:
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import missing

	return missing.items(gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def filed_periods(gstin: str | None = None) -> list:
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.periods_list(gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def portal_status(gstin: str | None = None) -> list:
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import views

	return views.portal(gstin)


# ── actions ─────────────────────────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def claim(doctype: str, names: str | list, period: str) -> dict:
	require(ACT_ROLES)
	return register.claim(doctype, frappe.parse_json(names) if isinstance(names, str) else names, period)


@frappe.whitelist(methods=["POST"])
def claim_late(doctype: str, names: str | list) -> dict:
	"""Claim bills missed in a filed GSTR-3B in the latest open period, as "Missed in an earlier return"."""
	require(ACT_ROLES)
	return register.claim_late(doctype, frappe.parse_json(names) if isinstance(names, str) else names)


@frappe.whitelist(methods=["POST"])
def unclaim(doctype: str, names: str | list) -> dict:
	require(ACT_ROLES)
	return register.unclaim(doctype, frappe.parse_json(names) if isinstance(names, str) else names)


@frappe.whitelist(methods=["POST"])
def defer(doctype: str, name: str, reason: str | None = None, note: str | None = None):
	require(ACT_ROLES)
	register.set_defer(doctype, name, reason or None, note)


@frappe.whitelist(methods=["POST"])
def claim_ready(gstin: str, period: str) -> dict:
	"""Claim every bill of the GSTIN that is ready for period."""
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
	"""The claims and unclaims that would close a filed period's tie-out gap (gst/fix.py)."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import fix

	return fix.suggest(gstin, period)


@frappe.whitelist(methods=["POST"])
def apply_fix(gstin: str, period: str, unclaim: str | list, claim: str | list) -> dict:
	"""Apply a register correction to a filed, unlocked period; it is tied out again at the end. It claims and
	unclaims bills, so it needs the claim roles as well as the explain roles."""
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
def lock_period(gstin: str, period: str):
	"""Tie a reopened period out again with its stored filed figures; it locks if it ties."""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import tieout

	doc = tieout.relock(gstin, period)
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
def ims_rows(gstin: str, view: str = "all", period: str | None = None) -> dict:
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.rows(gstin, view or "all", period or None)


@frappe.whitelist(methods=["POST"])
def ims_action(gstin: str, names: str | list, action: str) -> dict:
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.act(gstin, frappe.parse_json(names) if isinstance(names, str) else names, action)


@frappe.whitelist(methods=["POST"])
def ims_upload(gstin: str) -> dict:
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.upload(gstin)


@frappe.whitelist(methods=["POST"])
def ims_download(gstin: str) -> dict:
	require(ACT_ROLES)
	_pulls_on()
	_own_gstin(gstin)
	from accounts_intelligence.gst import ims

	return ims.download(gstin)


@frappe.whitelist(methods=["GET"])
def match_candidates(inward: str) -> list:
	require(VIEW_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.candidates(inward)


@frappe.whitelist(methods=["POST"])
def match_link(inward: str, doctype: str, name: str) -> dict:
	require(ACT_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.link(inward, doctype, name)


@frappe.whitelist(methods=["POST"])
def match_unlink(inward: str) -> dict:
	require(ACT_ROLES)
	_inward_gstin(inward)
	from accounts_intelligence.gst import ims

	return ims.unlink(inward)


# ── autopilot (gst/autopilot.py) ────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def autopilot_status(gstin: str | None = None) -> dict:
	"""{"on", "last_run", "did" {linked, accepted, uploaded, claimed, drafts} (today), "otp_needed", "errors", "notes",
	"pulls_on"}."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.status(gstin or None)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def autopilot_activity(gstin: str | None = None, limit: str | int | None = 100) -> list:
	"""The autopilot's actions, newest first, each with whether it can be undone (autopilot.activity)."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.activity(gstin or None, frappe.utils.cint(limit) or 100)


@frappe.whitelist(methods=["POST"])
def autopilot_undo(log_name: str) -> dict:
	"""Take back one autopilot action (a GST Log row of source Autopilot) where it still can."""
	require(ACT_ROLES)
	from accounts_intelligence.gst import autopilot

	return autopilot.undo(log_name)


@frappe.whitelist(methods=["POST"])
def autopilot_run(gstin: str | None = None) -> dict:
	"""Run the autopilot now, in the request (every own GSTIN, or one): each GSTIN its own transaction, committed inside
	its lock, the upload last (autopilot._run_one)."""
	require(ACT_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import autopilot

	return autopilot.run(gstin or None, commit=True)


# ── month close (gst/close.py) ──────────────────────────────────────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def close_steps(gstin: str, period: str) -> dict:
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import close

	return close.steps(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def next_actions(gstin: str | None = None) -> list:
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
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	return breakup.mark_gstr1(gstr1.periods_list(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def gstr1_detail(gstin: str, period: str) -> dict:
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.sales import gstr1

	return breakup.mark_gstr1_detail(gstr1.detail(gstin, period), gstin, period)


@frappe.whitelist(methods=["POST"])
def gstr1_recompute(gstin: str, period: str) -> dict:
	"""Work the period out again from the books and India Compliance's filed data (changes no books, but stores
	the result and commits it: the claim roles)."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst.sales import gstr1

	return gstr1.recompute(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def sales_checks(gstin: str | None = None, code: str | None = None) -> dict:
	"""E-invoice, e-way bill and HSN issues (E1–E5, H1–H3) with their counts."""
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
	"""Every GSTR-3B period from the start period, newest first: status, due date, days late, every table's books
	against filed, interest and late fee due against paid."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import gstr3b

	return breakup.mark_gstr3b(gstr3b.periods_list(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def gstr3b_prepare(gstin: str, period: str) -> dict:
	"""The figures to file for a GSTR-3B: 3.1, 3.1.1, 3.2 and 5 from the books, 4 from the register, 6.1 from them."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import gstr3b

	return breakup.mark_prepare(gstr3b.prepare(gstin, period, with_warnings=True))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own)
def reconciliations(gstin: str, period: str) -> list:
	"""The return period's reconciliation statements (gst/recon.py): GSTR-1 against the books, GSTR-2B against the
	books, GSTR-3B 4(A)(5) against GSTR-2B, GSTR-1 tax against GSTR-3B 3.1, reverse-charge tax against cash paid, and
	tax payable to credit used and cash paid; each a walk from one figure to the other ending at the unexplained
	difference."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import recon

	return recon.statements(gstin, period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def credit_ledger(gstin: str) -> dict:
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.liability import ledger

	return breakup.mark_ledger(ledger.credit_ledger(gstin), gstin)


@frappe.whitelist(methods=["POST"])
def set_ledger_opening(gstin: str, values: str | dict) -> dict:
	"""The electronic credit ledger's balance before the first period under control, per head."""
	require(EXPLAIN_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.liability import ledger

	heads = frappe.parse_json(values) if isinstance(values, str) else values
	ledger.set_opening(gstin, heads)
	register.log("Tie-out", ledger.STATUS, [gstin], message=f"Credit ledger opening set: {frappe.as_json(heads)}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def set_due_date(gstin: str, return_type: str, period: str, due_date: str | None = None) -> dict:
	"""The due date of one return period as extended by notification (empty: the statutory one again). Returns the
	period's row (GSTR-1 or GSTR-3B)."""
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
	"""Tables 5.1 / 6.1 typed from the filed GSTR-3B where the portal's data cannot be read. Returns the period row."""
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
	"""ITC of the bills posted in the period against ITC claimed in its GSTR-3B, line by line to a nil difference
	(gst/bridge.py): {gstin, period, by_posting, by_claim, lines: [{key, label, sign, heads, drill}], difference, drill}."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import bridge

	return bridge.work_out(gstin, period)


# ── reversals: Rules 37, 37A, 42 / 43 and 17(5) (gst/reversal/) ─────────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_own, live=True)
def rule42(gstin: str, fy: str) -> dict:
	"""Rules 42 / 43 for one GSTIN and financial year ("2026-2027"): every period's common credit, exempt and total
	turnover, ratio, required, booked and difference, the annual true-up, and whether the rules apply."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.reversal import rule42 as rules

	return breakup.mark_rule42(rules.months(gstin, fy), gstin, fy)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any, live=True)
def reversals(gstin: str | None = None, rule: str | None = None, state: str | None = "all") -> dict:
	"""Every reversal due, booked, reclaim due or reclaimed (Rules 37, 37A, 42 / 43) and the 17(5) credit India Compliance
	books itself: {"rows", "counts", "notes"}."""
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
	"""A draft "Reversal Of ITC" journal entry for the bills (Rules 37 / 37A: [{doctype, name}]) or periods (Rules 42 / 43:
	[] for every period up to period with more to reverse, or [{period}]), posted on the last day of period (an open
	GSTR-3B period; by default the first open one from the period it is due in), tied to new register rows that keep
	the period each was due for. The user submits it. Returns {"journal_entry", "rows"}."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.reversal import book

	return book.book_reversal(rule, gstin, _json_list(items), period or None)


@frappe.whitelist(methods=["POST"])
def book_reclaim(register_names: str | list, period: str | None = None) -> dict:
	"""A draft "Reclaim of ITC Reversal" journal entry for register rows due for reclaim (period: the open return when
	not given). Returns {"journal_entry"}."""
	require(ACT_ROLES)
	from accounts_intelligence.gst.reversal import book

	return book.book_reclaim(_json_list(register_names), period or None)


# ── other returns: suppliers, TDS / TCS, ISD, job work (gst/other/) ─────────


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def suppliers(gstin: str | None = None) -> dict:
	"""Every supplier GSTIN of the company's bills: {"gstr2a_on", "source", "rows"}; a row's GSTR-2A counts are None while
	GSTR-2A is off."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import suppliers as view

	return breakup.mark_suppliers(view.view(gstin or None), gstin)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def tdstcs(gstin: str | None = None, period: str | None = None) -> dict:
	"""GST TDS / TCS credits per GSTIN, month and kind: the portal (GSTR-2A) against the receivable accounts' debits, the
	operators e-commerce sales went through, and each operator's GSTR-8 against GSTR-1 Table 14(a) (gst/other/tdstcs.py):
	{"rows"}, of one month when period is given (the top bar's), every figure with its drill."""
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
	"""ISD credit: as distributor (received against distributed per ISD GSTIN and month) and as recipient (ISD credit in
	GSTR-2B against ISD Recipient Invoices booked)."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import isd as distribution

	return breakup.mark_isd(distribution.view(gstin or None))


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def jobwork(gstin: str | None = None) -> dict:
	"""Goods at job workers: every challan line with what came back and its one- / three-year limit, and the ITC-04
	periods with movements and whether each is marked filed."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import itc04

	return breakup.mark_jobwork(itc04.view(gstin or None))


@frappe.whitelist(methods=["POST"])
def mark_itc04_filed(gstin: str, period: str, filed: str | int = 1) -> dict:
	"""Mark the GSTIN's ITC-04 for period ("H1 2026-27", "H2 2026-27" or "2026-27") filed on the portal, or not."""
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
	"""GSTR-9 and GSTR-9C of the GSTIN's financial year ("2026-2027") as stored: every line with its source, the
	checks (Y1, Y2), whether the year is complete and what it is missing. Never worked out here (annual_recompute)."""
	require(VIEW_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.annual import year

	return breakup.mark_annual(year.view(gstin, fy), gstin, fy)


@frappe.whitelist(methods=["POST"])
def annual_recompute(gstin: str, fy: str) -> dict:
	"""Work the year out again from the filed returns, the register, GSTR-2B and the books (lines typed by hand stay);
	stores the result: the claim roles."""
	require(ACT_ROLES)
	_own_gstin(gstin)
	from accounts_intelligence.gst.annual import DOCTYPE, name_of, parse_fy, year

	result = year.compute(gstin, fy)
	register.log("Tie-out", DOCTYPE, [name_of(gstin, parse_fy(fy))], message=f"GSTR-9 / 9C {fy} of {gstin} worked out")
	return result


@frappe.whitelist(methods=["POST"])
def annual_manual(gstin: str, fy: str, key: str, values: str | dict | None = None) -> dict:
	"""Type a line the returns cannot give (values: {taxable, igst, cgst, sgst, cess}; {} takes it back)."""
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
def annual_csv(gstin: str, fy: str):
	"""The year as stored, as a CSV file download."""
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
	"""The documents behind one figure a GST page shows (its "drill" entry): {title, figure, gstin, period, head, source,
	total, rows (each with its key), count, truncated, rows_total, reconcile (each line with its kind), adds_up}; rows +
	reconcile lines = total. Served from _breakup's cache; shown (the figure as the page showed it: heads as JSON, or a
	number) and shown_at (when the page's answer was worked out) are checked against it after, outside the cache key:
	differing beyond the tolerance, a difference line says so and adds_up is false (breakup.compare_shown)."""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import breakup as figures

	flags = {k: v for k, v in (("refresh", refresh), ("live", live)) if v not in (None, "")}
	return figures.compare_shown(_breakup(figure, gstin, period, head, extra, **flags), shown, shown_at)


# served from _breakup's cache: it is the cached GET (gst/fresh.py), the figure shown is compared after it
breakup.fresh_path = _breakup.fresh_path
breakup.fresh_live = getattr(_breakup, "fresh_live", False)


@frappe.whitelist(methods=["GET"])
def breakup_csv(figure: str, gstin: str | None = None, period: str | None = None, head: str | None = None,
				extra: str | None = None):  # fmt: skip
	"""The same breakup as a CSV file download: every document, up to breakup.CSV_CAP (a last line says so when it
	stops there); worked out live."""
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
	"""Home: is GST in order, ERP vs GST portal vs IMS for the period, only what needs a person, the period's buckets,
	header and alerts, and what autopilot did (gst/home.py)."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	from accounts_intelligence.gst import home as screen

	return screen.home(gstin or None, period or None)


@frappe.whitelist(methods=["POST"])
def excel(name: str, rows: str):
	"""The rows a GST page shows, as a real .xlsx (gst/excel.py): text stays text, numbers stay numbers. It writes
	nothing and reads nothing but what it is sent."""
	require(VIEW_ROLES)
	from accounts_intelligence.gst import excel as xlsx

	content = xlsx.workbook(xlsx.parse(rows))
	frappe.response["filename"] = xlsx.filename(name)
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist(methods=["GET"])
@fresh.cached(_view_any)
def compliance_calendar(gstin: str | None = None) -> dict:
	"""The Dashboard's compliance calendar: every GST duty by cycle (monthly, quarterly, half-yearly, yearly), each with
	its due date, state and page, and the one due soonest (gst/calendar.py)."""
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
	"""The document grid ERP | GST portal | IMS of a return period (purchases, sales, reversals; scope "open": what is
	open up to it; gst/compare.py)."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	if period:
		_period_arg(period)
	from accounts_intelligence.gst import compare as grid

	return grid.compare(kind, gstin or None, period or None, view or "gaps", group_by or None, supplier, status, head,
						min_gap, apply_suggested, preset, scope or None)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def supplier_followup(gstin: str, supplier_gstin: str, period: str) -> dict:
	"""E-mail the supplier its bills missing in GSTR-2B of the period, at its primary contact (else the first linked
	contact with an email); refused before the period's GSTR-2B is downloaded and within 24 h of the last; logged
	("Follow-up"). Returns {sent_to, contact, documents, supplier, message}."""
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
	"""The register of GST notices, orders and applications: {rows (most urgent first), totals {pending, due_7d,
	overdue, demand, paid, outstanding}, options (the form's choices)}; status a status or "open"."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	from accounts_intelligence.gst import cases as register

	return register.listed(gstin or None, kind or None, status or None)


@frappe.whitelist(methods=["POST"])
def case_save(values: str | dict) -> dict:
	"""Create a case, or change one (values carry its name): the form's fields (cases.FIELDS) and, when given, its
	payments (replacing the ones it had). Returns the case as api.cases lists it."""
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
	"""Per pair of the company's GSTINs, what the sender invoiced the receiver in the month against what the receiver
	booked: sent, booked, difference and the lines that explain it, each drillable (gst/classify.py)."""
	require(VIEW_ROLES)
	_gstin_arg(gstin)
	_period_arg(period)
	from accounts_intelligence.gst import classify

	return classify.branch_transfers(period, gstin or None)
