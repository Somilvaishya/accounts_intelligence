"""Writes to the claim register — the only place that changes a bill's claim.

A claim sets the bill's ITC Status to Claimed, ITC Claimed In to the GSTR-3B period and India Compliance's
ITC Claim Period to the same period; an unclaim sets Unclaimed and ITC Claim Period "Deferred". Each bill is
checked against the claim chain (chain.py) first; bills that fail are listed with the reason and left
untouched while the rest go through. Every call writes one Accounts Intelligence GST Log row, and each
changed bill gets an Info comment, so the bill's timeline shows who claimed it and when.
"""

import json
from collections import defaultdict
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.model.document import bulk_insert
from frappe.utils import now, random_string

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods

LOG = "Accounts Intelligence GST Log"


def mirror(status: str | None, claimed_in: str | None) -> str | None:
	"""India Compliance's ITC Claim Period for a register state; None where the register does not decide it."""
	if status == gst.STATUS_CLAIMED:
		return claimed_in
	if status == gst.STATUS_UNCLAIMED:
		return gst.DEFERRED
	return None


def claim(doctype: str, names, period: str, source: str = gst.SOURCE_CLAIM) -> dict:
	"""Claim the bills' ITC in period. Returns {"claimed": [names], "refused": {name: reason}}."""
	names = list(dict.fromkeys(names or []))
	allowed = _permitted(doctype, names)
	rows = bills.load(doctype, names)
	inward = chain.inward_for(doctype, list(rows))
	claimed, refused = [], {}
	with periods.cached():
		for name in names:
			row = rows.get(name)
			reason = _not_controlled(doctype, row, name, allowed) or chain.claim_refusal(
				doctype, row, inward.get(name), period
			)
			if reason:
				refused[name] = reason
			else:
				claimed.append(name)
	if claimed:
		_write(doctype, claimed, gst.STATUS_CLAIMED, period, source)
		_recheck((rows[name].company_gstin, period) for name in claimed)
	log("Claim", doctype, claimed, period=period, refused=refused)
	return {"claimed": claimed, "refused": refused}


LATE_NOTE = "Late claim: missed in the return of its period"


def claim_late(doctype: str, names) -> dict:
	"""Claim bills missed in a filed GSTR-3B, each in the first open period after the filed ones up to the open
	return (chain.late_period; quarter ends for a quarterly filer). A bill that needs a reason to be claimed that late, and has none or only "Awaiting portal", gets
	"Missed in an earlier return"; a bill still refused gets its old reason back.
	Returns {"claimed": [names], "refused": {name: reason}, "period": str}."""
	names = list(dict.fromkeys(names or []))
	allowed = _permitted(doctype, names)
	rows = bills.load(doctype, names)
	inward = chain.inward_for(doctype, list(rows))
	result, groups = {"claimed": [], "refused": {}}, {}
	with periods.cached():
		for name in names:
			row = rows.get(name)
			reason = _not_found_or_forbidden(row, name, allowed)
			if reason:
				result["refused"][name] = reason
			else:
				groups.setdefault(chain.late_period(row, inward.get(name)), []).append(name)
	for period in list(groups):
		with periods.cached():
			closed = [n for n in groups[period] if chain.late_closed(rows[n].get("company_gstin"), period)]
			for name in closed:
				result["refused"][name] = chain.late_refusal(doctype, rows[name], inward.get(name), period)
		group = groups[period] = [n for n in groups[period] if n not in closed]
		if not group:
			del groups[period]
			continue
		with periods.cached():
			needs = [
				name
				for name in group
				if rows[name].ai_itc_status == gst.STATUS_UNCLAIMED
				and (rows[name].ai_itc_defer_reason or gst.AWAITING_PORTAL) == gst.AWAITING_PORTAL
				and chain.claim_refusal(doctype, rows[name], inward.get(name), period)
				and not chain.claim_refusal(doctype, chain.late_row(rows[name]), inward.get(name), period)
			]
		if needs:
			frappe.db.set_value(
				doctype, {"name": ["in", needs]},
				{"ai_itc_defer_reason": gst.MISSED_EARLIER, "ai_itc_defer_note": LATE_NOTE},
			)  # fmt: skip
			log("Defer", doctype, needs, message=f"{gst.MISSED_EARLIER}: {LATE_NOTE}")
		done = claim(doctype, group, period)
		result["claimed"] += done["claimed"]
		result["refused"].update(done["refused"])
		back = [name for name in needs if name in done["refused"]]
		for name in back:
			# Only while the reason is still the one written above: a reason someone set meanwhile stays.
			frappe.db.sql(
				f"""update `tab{doctype}` set ai_itc_defer_reason = %s, ai_itc_defer_note = %s
				where name = %s and ai_itc_defer_reason = %s and ifnull(ai_itc_defer_note, '') = %s""",
				(rows[name].ai_itc_defer_reason, rows[name].ai_itc_defer_note, name, gst.MISSED_EARLIER, LATE_NOTE),
			)
	result["period"] = ", ".join(groups) or periods.latest_open_period()
	return result


def unclaim(doctype: str, names) -> dict:
	"""Take back the bills' claims. Returns {"unclaimed": [names], "refused": {name: reason}}."""
	names = list(dict.fromkeys(names or []))
	allowed = _permitted(doctype, names)
	rows = bills.load(doctype, names)
	done, refused = [], {}
	for name in names:
		row = rows.get(name)
		reason = _not_controlled(doctype, row, name, allowed) or chain.unclaim_refusal(row)
		if reason:
			refused[name] = reason
		else:
			done.append(name)
	if done:
		_write(doctype, done, gst.STATUS_UNCLAIMED, None, None)
		_recheck((rows[name].company_gstin, rows[name].ai_itc_claimed_in) for name in done)
	log("Unclaim", doctype, done, refused=refused)
	return {"unclaimed": done, "refused": refused}


def set_defer(doctype: str, name: str, reason: str | None, note: str | None = None):
	"""Record why an unclaimed bill is held back. "Other" needs a note; a claimed bill cannot be deferred."""
	if doctype not in gst.DOCTYPES:  # before any read of it (penetration test 2026-12-20)
		frappe.throw(_("{0} is not a document the GST claim register covers.").format(doctype))
	_check_permission(doctype, name)
	if reason and reason not in gst.DEFER_REASONS:
		frappe.throw(_("{0} is not a defer reason.").format(reason))
	if reason == "Other" and not (note or "").strip():
		frappe.throw(_("Write a note when the defer reason is Other."))
	if frappe.db.get_value(doctype, name, "ai_itc_status") == gst.STATUS_CLAIMED:
		frappe.throw(_("{0} is claimed; unclaim it before giving a defer reason.").format(name))
	frappe.db.set_value(
		doctype, name, {"ai_itc_defer_reason": reason or None, "ai_itc_defer_note": note or None}
	)
	log("Defer", doctype, [name], message=reason or _("Defer reason cleared"))


@contextmanager
def as_autopilot():
	"""Inside the block the register works for the autopilot (gst/autopilot.py): the actions' own GST Log rows are not
	written (a Blocked row still is) — the autopilot writes one row of its own per item, with what undoing it needs —
	and a claim's comment on the bill names the autopilot."""
	before = getattr(frappe.local, "ai_gst_autopilot", False)
	frappe.local.ai_gst_autopilot = True
	try:
		yield
	finally:
		frappe.local.ai_gst_autopilot = before


def by_autopilot() -> bool:
	return bool(getattr(frappe.local, "ai_gst_autopilot", False))


def log(action, doctype, names, period=None, refused=None, message=None, result=None, details=None):
	"""One GST Log row: which bills an action changed, and why the others were refused (details: a dict kept as JSON).
	For the autopilot (as_autopilot) none but a Blocked row: it writes its own."""
	if by_autopilot() and action != "Blocked":
		from accounts_intelligence.gst import cache

		cache.bump()
		return
	refused = refused or {}
	if result is None:
		result = "Refused" if not names and refused else ("Partly done" if refused else "Done")
	lines = [message] if message else []
	lines += [f"{name}: {why}" for name, why in refused.items()]
	from accounts_intelligence.gst import cache

	cache.bump()  # every logged action changes what the GST pages show (a refusal changes nothing; no matter)
	frappe.get_doc(
		{
			"doctype": LOG,
			"action": action,
			"result": result,
			"reference_doctype": doctype,
			"period": period,
			"user": frappe.session.user,
			"documents": json.dumps(list(names)),
			"document_count": len(names),
			"message": "\n".join(lines) or None,
			**({"details": json.dumps(details, default=str)} if details else {}),
		}
	).insert(ignore_permissions=True)


def block(doctype: str, name: str, reason: str, message: str, title: str):
	"""Refuse an action on a document: a Blocked row in the GST Log, kept even though the refusal rolls the request
	back (written again after the rollback, as every block is), then the error."""
	from accounts_intelligence.gst import ims_guard

	entry = {"action": "Blocked", "doctype": doctype, "names": [], "refused": {name: reason}, "message": message}
	log(entry["action"], entry["doctype"], entry["names"], refused=entry["refused"], message=entry["message"])
	frappe.db.after_rollback.add(lambda: ims_guard._log_after_rollback(entry))
	frappe.throw(reason, title=title)


def _recheck(pairs):
	"""A filed period whose claims changed is tied out again (tieout.py), or later inside deferred_recheck()."""
	from accounts_intelligence.gst import tieout

	pairs = list(pairs)
	waiting = getattr(frappe.local, "ai_gst_deferred_recheck", None)
	if waiting is not None:
		waiting.extend(pairs)
		return
	tieout.recheck(pairs)


@contextmanager
def deferred_recheck():
	"""Inside the block, claims and unclaims do not tie their periods out; the (gstin, period) pairs are
	collected in the list yielded, for the caller to tie out once at the end. A correction that unclaims and
	claims in one period must not lock it half-way (a tied period refuses the next claim)."""
	frappe.local.ai_gst_deferred_recheck = pairs = []
	try:
		yield pairs
	finally:
		frappe.local.ai_gst_deferred_recheck = None


def _claim_right(doctype: str) -> str:
	"""The right on the bills a claim, an unclaim or a defer reason needs: submit, but read for a GST Manager, whose
	claims are GST actions on bills they may only read (gst/role.py)."""
	from accounts_intelligence.gst.role import GST_MANAGER

	return "read" if GST_MANAGER in frappe.get_roles() else "submit"


def _permitted(doctype: str, names) -> set[str]:
	"""The bills the user may claim or unclaim: submit right on the doctype (read for a GST Manager), and each bill
	visible to them (user permissions), in two queries however many bills there are."""
	if doctype not in gst.DOCTYPES:
		frappe.throw(_("{0} is not a document the GST claim register covers.").format(doctype))
	frappe.has_permission(doctype, _claim_right(doctype), throw=True)
	if not names:
		return set()
	return set(
		frappe.get_list(doctype, filters={"name": ["in", list(names)]}, pluck="name", limit_page_length=0)
	)


def _not_found_or_forbidden(row, name, allowed) -> str | None:
	if not row:
		return _("{0} not found.").format(name)
	if name not in allowed:
		return _("You do not have permission to change the ITC claim of {0}.").format(name)
	return None


def _not_controlled(doctype, row, name, allowed) -> str | None:
	reason = _not_found_or_forbidden(row, name, allowed)
	if reason:
		return reason
	if row.cls in bills.CLAIMABLE and not bills.is_controlled(doctype, row):
		return _(
			"{0} is not under GST claim control (another company, an opening entry, a company GSTIN that is blank or "
			"of another PAN, or control is off)."
		).format(name)
	return None


def _check_permission(doctype, name):
	frappe.has_permission(doctype, _claim_right(doctype), doc=name, throw=True)


def _write(
	doctype: str, names, status: str, claimed_in: str | None, source: str | None, comment: bool = True
):
	"""Set the register and India Compliance's ITC Claim Period on the bills, with a comment on each."""
	values = {"ai_itc_status": status, "ai_itc_claimed_in": claimed_in, "ai_itc_claim_source": source}
	period = mirror(status, claimed_in)
	if period:
		values["itc_claim_period"] = period
	frappe.db.set_value(doctype, {"name": ["in", list(names)]}, values, update_modified=True)
	from accounts_intelligence.gst import cache

	cache.bump()
	if not comment:
		return
	text = (
		_("ITC claimed in {0} (Accounts Intelligence)").format(claimed_in)
		if status == gst.STATUS_CLAIMED
		else _("ITC unclaimed (Accounts Intelligence)")
		if status == gst.STATUS_UNCLAIMED
		else _("ITC status set to {0} (Accounts Intelligence)").format(status)
	)
	if by_autopilot():
		text = text.replace("(Accounts Intelligence)", "(Accounts Intelligence Autopilot)")
	_comment(doctype, names, text)


def _comment(doctype, names, text):
	user, at = frappe.session.user, now()
	comments = []
	for name in names:
		comment = frappe.new_doc("Comment")
		comment.update(
			{
				"name": random_string(10),
				"comment_type": "Info",
				"comment_email": user,
				"comment_by": user,
				"creation": at,
				"modified": at,
				"modified_by": user,
				"owner": user,
				"reference_doctype": doctype,
				"reference_name": name,
				"content": text,
			}
		)
		comments.append(comment)
	if comments:
		bulk_insert("Comment", comments, ignore_duplicates=True)
