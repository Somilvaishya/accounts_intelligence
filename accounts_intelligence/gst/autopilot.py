"""The autopilot (round 5): the routine GST work the system does itself, so a person sees only what it cannot settle.

Setting "Autopilot" (gst_autopilot, on unless unticked). Every hour after the pull (hooks: hourly_long), Run now
(api.autopilot_run), and after each IMS or GSTR-2B download (pull.pull, ims.download, a regenerated GSTR-2B: a run of its
own queued for when the download is committed), per own GSTIN, in this order, each step in its own savepoint (a step that
fails takes back its own writes only and is recorded; the next step runs):

	check    with "Pull from GST Portal" on and a valid session, the portal's answer to every IMS upload of the GSTIN not
	         processed yet is read and applied (ims.check_uploads: India Compliance's own check, which only its IMS page
	         runs and our pages replace); while one is still processing nothing is uploaded

	link     an unmatched supplier document (GSTR-2B or IMS; B2B, CDNR or imports, not an amendment, not unlinked by
	         hand, not rejected) whose candidates (ims.candidates) have exactly one bill with the full score (bill number,
	         every tax head within the tolerance, dates within 7 days), exact by the autopilot's own limit (every tax
	         head, the total tax and the taxable value within ₹1: _differs), a bill no other such document wants, is
	         linked (ims.link, behind the link guard)
	accept   an IMS document linked to one bill, "No Action" here and on the portal, an invoice or debit note (not an
	         amendment, no declaration waiting), whose bill is a submitted B2B bill under control matching it exactly —
	         supplier GSTIN, bill number after India Compliance's cleaning, taxable value, tax per head and total tax
	         within ₹1 — whose IMS period is neither filed nor locked and the guards allow, and whose bill is not
	         deferred with a reason other than "Awaiting portal", is Accepted (ims.act, written only where the document
	         is still No Action here and on the portal). Never Rejected, never Pending: those are a person's
	claim    every bill ready for an open GSTR-3B (neither filed nor locked: the Ready tab, views.claims), not deferred
	         with a reason other than "Awaiting portal", is claimed in the period it is ready for (register.claim: every
	         check of the chain applies)
	draft    Rule 37 reversals due (V1) and Rules 42 / 43 differences are booked as draft journal entries in the first
	         open period from the one each is due in (reversal/book.py; never submitted); a bill or period with a
	         standing register row is left as it is. Rules 42 / 43 only with the setting "Common Credit (Rules 42/43)"
	         at "Marked bills only" (common credit a person marked): never on the "Non-stock items" default's
	         estimate, never a period whose figure is in doubt (rule42.doubt: E ÷ F = 1, check the classification),
	         never a Rule 42(2) true-up (booked by hand)
	upload   last, by a run that commits only: the autopilot's own acceptances not sent yet are sent (ims.upload), once,
	         only with "Pull from GST Portal" on and a valid session, and only when nothing else waits to be uploaded
	         (a person's decision waiting is theirs to send); committed the moment the portal takes it
	regenerate  after that, by a run that commits only: once the portal has processed an upload of the autopilot (its
	         answer read by check) after the upload's GSTR-2B was generated, that period's GSTR-2B is regenerated
	         (pull.regenerate_2b, the checks of a person's click) and the two-minute poll downloads it; one period a
	         run, never one period twice a day; committed at once

Each GSTIN is its own transaction, under a named lock: its local work is committed (or, on a failure, rolled back) inside
the lock, then the upload, then a commit at once — local state never rolls back behind the portal, and the next run
never sees the GSTIN half done (_run_one).

Every item is one GST Log row (source "Autopilot", user: who ran it — Administrator for the scheduler), its message
starting "<GSTIN>: ", its details (JSON) what undoing it needs; the actions' own rows are not written (register
.as_autopilot). undo() takes one back where it still can (unclaim; the IMS action back before it is sent; unlink;
delete the draft) and marks the row undone. What a person took back — by Undo or by hand (unclaimed, reset in IMS, the
draft deleted or cancelled) — is theirs: the autopilot never does it again (a document, bill or reversal it did once).
A run with nothing new does nothing and writes nothing (but the GSTIN's last run time). A failing step is logged once a
day ("Failed"). run(dry_run=True) only reports: every write is rolled back and nothing reaches the portal.
"""

import hashlib
import json
from collections import Counter

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, now_datetime, strip_html

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, ims, periods, pull, red, register

AUTOPILOT = "Autopilot"
SETTING = "gst_autopilot"
LOG = register.LOG
STATUS = "Accounts Intelligence GSTIN Status"
INWARD = "GST Inward Supply"
PI = "Purchase Invoice"
STEP_SAVEPOINT = "ai_gst_autopilot_step"
ITEM_SAVEPOINT = "ai_gst_autopilot_item"
DRY_SAVEPOINT = "ai_gst_autopilot_dry"
QUEUED_RUN = "accounts_intelligence.gst.autopilot.queued_run"
# ₹: the autopilot's own "exact", whatever the tolerance setting (the owner's policy): every tax head, the total tax and
# the taxable value within it; a stricter setting still rules (_limit)
AUTOPILOT_LIMIT = 1.0
STILL_NO_ACTION = {"ims_action": "No Action", "previous_ims_action": "No Action"}
# what each kind of row counts as in status()["did"]
DID = {
	"link": "linked", "accept": "accepted", "upload": "uploaded", "claim": "claimed", "draft": "drafts",
	"regenerate": "regenerated",
}  # fmt: skip
# how far back an upload of the autopilot is followed by a GSTR-2B regeneration (days)
REGENERATE_LOOKBACK_DAYS = 7
LINK_CLASSES = frozenset({"B2B", "CDNR", "IMPG", "IMPGSEZ"})
ACCEPT_CLASSES = frozenset({"B2B", "CDNR"})
ACCEPT_TYPES = frozenset({"Invoice", "Debit Note"})
FULL_SCORE = 7  # ims.candidates: bill number 2, four tax heads 4, dates within 7 days 1
ON_PORTAL = "already on the portal: change it in Compare"
INWARD_FIELDS = [
	"name", "bill_no", "bill_date", "supplier_gstin", "classification", "doc_type", "is_amended", "match_status",
	"ims_action", "previous_ims_action", "is_declaration_pending_upload", "is_downloaded_from_2b",
	"is_downloaded_from_ims", "return_period_2b", "sup_return_period", "link_doctype", "link_name", "taxable_value",
	"igst", "cgst", "sgst", "cess",
]  # fmt: skip


def enabled() -> bool:
	"""GST control on and the setting ticked (never set: on). Off on a site whose settings do not have the field yet (not
	migrated)."""
	if not gst.enabled() or not frappe.get_meta(gst.SETTINGS).has_field(SETTING):
		return False
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = %s", (gst.SETTINGS, SETTING)
	)
	return True if not stored or stored[0][0] in (None, "") else bool(cint(stored[0][0]))


def _logged() -> bool:
	"""The GST Log has the autopilot's fields (a site not migrated yet has not: a dry run there reads nothing of them)."""
	meta = frappe.get_meta(LOG)
	return meta.has_field("source") and meta.has_field("document")


def _gstins(gstin=None) -> list[str]:
	if not gst.enabled():
		return []
	return [g for g in gst.return_gstins(gstin or None) if gst.is_own_gstin(g)]


# ── running ─────────────────────────────────────────────────────────────────


def scheduled_run():
	"""Hourly, after the pull: every GSTIN, each its own transaction (committed inside its lock)."""
	if not enabled():
		return
	run(commit=True)


def after_download(gstin: str):
	"""Right after an IMS or GSTR-2B download of the GSTIN: a run of its own is queued for when the download is committed
	(one per GSTIN at a time), so that it owns its transaction (_run_one). Never stops the download that called it."""
	if not enabled():
		return
	try:
		frappe.enqueue(
			QUEUED_RUN, queue="long", timeout=1800, gstin=gstin, job_id=f"ai-gst-autopilot-{gstin}", deduplicate=True,
			enqueue_after_commit=True,
		)  # fmt: skip
	except Exception:
		frappe.log_error(title=f"Accounts Intelligence: autopilot could not be queued after a download for {gstin}")


def queued_run(gstin: str):
	"""The run a download queued (background job, as the person who downloaded)."""
	if enabled():
		run(gstin, commit=True)


def run(gstin: str | None = None, dry_run: bool = False, commit: bool = False) -> dict:
	"""Do the routine work for the GSTIN (every own GSTIN when None). Returns {"gstins": {gstin: {"linked", "accepted",
	"uploaded", "claimed", "drafts": counts, "session": bool, "upload": why nothing was uploaded or None, "errors":
	{step: message}}}}, or {"skipped": why}.
	commit: each GSTIN is its own transaction, committed inside its lock (the hourly job, Run now, a download's queued
	run); only such a run sends anything to the portal. Without it the work stays in the caller's transaction and the
	upload is left to the next run ("upload": "next run").
	dry_run: the same work, then every write rolled back; nothing sent to the portal, nothing logged, the setting not
	read."""
	if not gst.enabled():
		return {"skipped": _("GST control is off on this site.")}
	if not dry_run and not enabled():
		return {"skipped": _("Autopilot is off in Accounts Intelligence Settings.")}
	commit = commit and not dry_run
	out = {"gstins": {}}
	if dry_run:
		frappe.db.savepoint(DRY_SAVEPOINT)
	try:
		for one in _gstins(gstin):
			out["gstins"][one] = _run_one(one, dry_run, commit)
	finally:
		if dry_run:
			frappe.db.rollback(save_point=DRY_SAVEPOINT)
	return out


def _lock_name(gstin) -> str:
	return "ai_gst_autopilot_" + hashlib.sha1(f"{frappe.local.site}|{gstin}".encode()).hexdigest()[:20]


def _run_one(gstin: str, dry_run: bool, commit: bool) -> dict:
	"""One GSTIN, under a named database lock: two runs never work on it at once (both would see a bill unclaimed or a
	reversal not booked). A GSTIN being worked on is left to that run. With commit the GSTIN's work is committed — or,
	when it fails, rolled back (the GSTINs before it are committed already) — before the lock is released: the next run
	sees all of it or none of it."""
	result = {
		**dict.fromkeys(DID.values(), 0),
		"session": bool(pull.session_valid(gstin)),
		"upload": None,
		"regenerate": None,
		"errors": {},
	}
	lock = _lock_name(gstin)
	if not cint(frappe.db.sql("select get_lock(%s, 0)", lock)[0][0]):
		return {**result, "busy": True}
	try:
		_steps(gstin, result, dry_run, commit)
	except Exception as e:
		if not commit:
			raise
		frappe.db.rollback()
		frappe.log_error(title=f"Accounts Intelligence: autopilot failed for {gstin}")
		result["errors"]["run"] = _text(e)
	finally:
		result.pop("accepted_names", None)
		frappe.db.sql("select release_lock(%s)", lock)
	return result


def _steps(gstin: str, result: dict, dry_run: bool, commit: bool):
	"""The portal's answer to the last uploads first, the local steps, then — a run that commits, or a dry run — the
	upload and the GSTR-2B regeneration its processed uploads call for, last: the local work is committed before anything
	reaches the portal, and each portal call the moment the portal takes it."""
	result["accepted_names"] = []
	for name, fn in (("check", _check), ("link", _link), ("accept", _accept), ("claim", _claim), ("draft", _draft)):
		_step(gstin, name, fn, result, dry_run)
	if not dry_run:
		_stamp(gstin)
	if commit:
		frappe.db.commit()
	if commit or dry_run:
		_step(gstin, "upload", _upload, result, dry_run)
		if commit:
			frappe.db.commit()  # at once: local state never rolls back behind the portal
		_step(gstin, "regenerate", _regenerate, result, dry_run)
		if commit and (result["regenerate"] or result["regenerated"] or _regenerate_failed(result)):
			frappe.db.commit()  # the portal's reference (or its refusal) kept at once
	elif _to_upload(gstin, result["accepted_names"])[0]:
		result["upload"] = "next run"


def _step(gstin, name, fn, result, dry_run):
	"""One step in its own savepoint: a failure takes back the step's own writes, is recorded and logged (once a day)."""
	messages = len(getattr(frappe.local, "message_log", None) or [])
	frappe.db.savepoint(STEP_SAVEPOINT)
	try:
		with register.as_autopilot():
			fn(gstin, result, dry_run)
	except Exception as e:
		try:
			frappe.db.rollback(save_point=STEP_SAVEPOINT)
		except Exception:
			pass  # the step rolled back itself: nothing of its own is left to take back
		_forget_messages(messages)
		why = _text(e)
		result["errors"][name] = why
		if not dry_run:
			frappe.log_error(title=f"Accounts Intelligence: autopilot step {name} failed for {gstin}")
			_error(gstin, name, why)


def _attempt(fn):
	"""fn() in its own savepoint: (its result, None), or (None, the exception) with its writes taken back."""
	messages = len(getattr(frappe.local, "message_log", None) or [])
	frappe.db.savepoint(ITEM_SAVEPOINT)
	try:
		return fn(), None
	except Exception as e:
		try:
			frappe.db.rollback(save_point=ITEM_SAVEPOINT)
		except Exception:
			pass
		_forget_messages(messages)
		return None, e


def _item(gstin, label, fn, result, dry_run):
	"""One item of a step on its own: a refusal of one item is recorded and leaves the others. Returns fn's result, or
	None."""
	done, error = _attempt(fn)
	if error is not None:
		why = _text(error)
		result["errors"][label] = why
		if not dry_run:
			_error(gstin, label, why)
	return done


def _forget_messages(count: int):
	"""A refusal's message is not the caller's: the request that ran the autopilot does not show it."""
	log = getattr(frappe.local, "message_log", None)
	if log is not None and len(log) > count:
		del log[count:]


def _text(e) -> str:
	return (strip_html(str(e)) or type(e).__name__).strip()[:500]


# ── the log ─────────────────────────────────────────────────────────────────


def _record(
	kind: str, gstin: str, action: str, reference: str | None, names, message: str, period=None, document=None, **details
):
	"""One autopilot row of the GST Log (reference: the Document Type of names; document: the one document the row is
	about, indexed: link / accept the supplier document, claim the bill, draft the journal entry)."""
	names = list(names)
	frappe.get_doc(
		{
			"doctype": LOG,
			"action": action,
			"result": "Done",
			"reference_doctype": reference,
			"period": period,
			"user": frappe.session.user,
			"documents": json.dumps(names),
			"document_count": len(names),
			"message": f"{gstin}: {message}",
			"source": AUTOPILOT,
			"document": document,
			"details": json.dumps({"kind": kind, "gstin": gstin, **details}, default=str),
		}
	).insert(ignore_permissions=True)


def _error(gstin: str, step: str, why: str, period: str | None = None):
	"""A failing step or item, logged once a day (the same failure an hour later writes nothing). period: the return
	period it is about, when it is about one (a GSTR-2B regeneration)."""
	if not _logged():
		return
	message = f"{gstin}: {step} failed: {why}"[:1000]
	if frappe.db.exists(
		LOG,
		{"source": AUTOPILOT, "action": AUTOPILOT, "message": message, "creation": [">=", _day_start()]},
	):
		return
	frappe.get_doc(
		{
			"doctype": LOG, "action": AUTOPILOT, "result": "Failed", "user": frappe.session.user, "period": period,
			"documents": "[]", "document_count": 0, "message": message, "source": AUTOPILOT,
			"details": json.dumps({"kind": "error", "gstin": gstin, "step": step}),
		}
	).insert(ignore_permissions=True)  # fmt: skip


def _day_start():
	return get_datetime(getdate())


def _rows(gstin=None, filters=None, fields=None, order_by="creation desc", limit=None) -> list:
	"""Autopilot rows of the GSTIN (every GSTIN when None), details parsed."""
	conditions = {"source": AUTOPILOT, **(filters or {})}
	if gstin:
		conditions["message"] = ["like", f"{gstin}:%"]
	found = frappe.get_all(
		LOG,
		filters=conditions,
		fields=fields
		or ["name", "action", "result", "reference_doctype", "period", "user", "documents", "document_count",
			"message", "details", "undone", "creation"],
		order_by=order_by,
		limit=limit,
	)  # fmt: skip
	for row in found:
		row.details = json.loads(row.get("details") or "{}")
	return found


def _done_before(gstin, names, action: str, reference=None) -> set[str]:
	"""Of names, those an autopilot row of the action is about (its indexed document), undone or not: what the autopilot
	did once it never does again — when it is to do again, a person took it back (by Undo or by hand: unclaimed, reset in
	IMS, unlinked) and it is theirs. reference: the row's Document Type (a ["!=", …] filter too)."""
	names = [n for n in dict.fromkeys(names or []) if n]
	if not names or not _logged():
		return set()
	filters = {"action": action, "document": ["in", names]}
	if reference:
		filters["reference_doctype"] = reference
	return {row.document for row in _rows(gstin, filters, fields=["document"], order_by="name")}


def _drafted(gstin) -> set[str]:
	"""Every reversal (rule:bill, rule:period) the autopilot drafted once. One without a live draft or booked row any
	more was taken back by a person (Undo, or the journal entry deleted or cancelled): theirs to decide, never drafted
	again by the autopilot. A row per journal entry: few."""
	if not _logged():
		return set()
	keys = set()
	for row in _rows(gstin, {"action": "Reversal", "reference_doctype": "Journal Entry"}, fields=["details"]):
		keys.update(row.details.get("keys") or [])
	return keys


def _stamp(gstin):
	"""When the autopilot last ran for the GSTIN (status()["last_run"]); modified, so the cached pages see it."""
	at = now_datetime()
	if frappe.db.exists(STATUS, gstin):
		frappe.db.set_value(STATUS, gstin, "last_autopilot", at)
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": gstin, "last_autopilot": at}).insert(ignore_permissions=True)


# ── exactness ───────────────────────────────────────────────────────────────


def _limit() -> float:
	"""The autopilot's exact: AUTOPILOT_LIMIT, whatever the tolerance setting; a stricter setting (0: to the paisa) still
	rules, so the autopilot never calls equal what the rest of the system shows as a difference."""
	return min(AUTOPILOT_LIMIT, gst.tolerance())


def _differs(bill_tax: dict, portal_tax: dict, bill_taxable, portal_taxable, limit: float) -> str | None:
	"""Why the bill's amounts are not the supplier document's by the autopilot's exact (each within limit: the taxable
	value, every tax head, and the total tax — heads each just inside it can add up to more), or None."""

	def off(a, b) -> bool:
		return flt(abs(flt(a) - flt(b)), 2) >= limit

	if off(abs(flt(bill_taxable)), abs(flt(portal_taxable))):
		return "taxable value differs"
	if any(off(bill_tax.get(h), portal_tax.get(h)) for h in bills.HEADS):
		return "tax differs"
	if off(sum(flt(bill_tax.get(h)) for h in bills.HEADS), sum(flt(portal_tax.get(h)) for h in bills.HEADS)):
		return "total tax differs"
	return None


def _taxable(doctype: str, names) -> dict[str, float]:
	"""Each bill's taxable value (its items' taxable_value, India Compliance's)."""
	if not names:
		return {}
	return {
		r.parent: flt(r.taxable, 2)
		for r in frappe.db.sql(
			f"""select parent, sum(taxable_value) as taxable from `tab{doctype} Item`
			where parenttype = %(doctype)s and parent in %(names)s group by parent""",
			{"doctype": doctype, "names": list(names)},
			as_dict=True,
		)
	}


# ── 0. the portal's answer to the last uploads ──────────────────────────────


def _check(gstin, result, dry_run):
	"""Read and apply the portal's answer to the GSTIN's IMS uploads not processed yet (a status read: only where the
	portal may be called; never in a dry run). What it brings here (previous_ims_action) the steps after it see."""
	if dry_run or portal_block(gstin):
		return
	ims.check_uploads(gstin)


# ── 1. link ─────────────────────────────────────────────────────────────────


def _link(gstin, result, dry_run):
	docs = [
		d
		for d in frappe.get_all(
			INWARD, filters={"company_gstin": gstin, "link_name": ["in", ["", None]]}, fields=INWARD_FIELDS
		)
		if (d.is_downloaded_from_2b or d.is_downloaded_from_ims)
		and d.classification in LINK_CLASSES
		and not d.is_amended
		and d.match_status not in ("Unlinked", "Amended")
		and "Rejected" not in (d.ims_action, d.previous_ims_action)
	]
	linked_before = _done_before(gstin, [d.name for d in docs], "IMS", ["!=", INWARD])
	top = {}
	for d in docs:
		if d.name in linked_before:
			continue  # linked by the autopilot once: unlinked since by a person
		found = [c for c in ims.candidates(d.name) if c["score"] >= FULL_SCORE]
		if len(found) == 1:
			top[d.name] = (found[0], d)
	taxable = {}
	for doctype in {c["doctype"] for c, _d in top.values()}:
		taxable[doctype] = _taxable(doctype, [c["name"] for c, _d in top.values() if c["doctype"] == doctype])
	limit = _limit()
	best = {
		inward: (c["doctype"], c["name"], d)
		for inward, (c, d) in top.items()
		if not _differs(c, red.signed(d), taxable[c["doctype"]].get(c["name"]), d.taxable_value, limit)
	}
	wanted = Counter((doctype, bill) for doctype, bill, _d in best.values())
	for inward, (doctype, bill, d) in best.items():
		if wanted[(doctype, bill)] != 1:
			continue  # two documents want the bill: a person's

		def link(inward=inward, doctype=doctype, bill=bill, d=d):
			ims.link(inward, doctype, bill)
			_record(
				"link", gstin, "IMS", doctype, [bill],
				f"supplier document {d.bill_no or inward} ({inward}) linked to {bill}: bill number, every tax head and "
				"the date match, and it is the only bill that does.",
				document=inward, inward=inward, doctype=doctype, bill=bill,
			)  # fmt: skip
			return True

		if _item(gstin, f"link {inward}", link, result, dry_run):
			result["linked"] += 1


# ── 2. accept ───────────────────────────────────────────────────────────────


def _not_exact(gstin, d, bill, taxable, links, refusals, limit) -> str | None:
	"""Why the document is not accepted on its own, or None when its bill matches it exactly."""
	if not bill or bill.docstatus != 1:
		return "no submitted bill"
	if bill.cls != bills.RD_B2B or not bills.is_controlled(PI, bill) or bill.get("is_return"):
		return "not a B2B bill under control"
	if links.get(bill.name, 0) != 1:
		return "more than one document linked to the bill"
	if (bill.supplier_gstin or "").upper() != (d.supplier_gstin or "").upper():
		return "supplier GSTIN differs"
	number = ims._clean(d.bill_no, d.bill_date)
	if not number or ims._clean(bill.bill_no, periods.invoice_date(bill)) != number:
		return "bill number differs"
	if why := _differs(bill.tax, red.signed(d), taxable.get(bill.name), d.taxable_value, limit):
		return why
	if (bill.ai_itc_defer_reason or gst.AWAITING_PORTAL) != gst.AWAITING_PORTAL:
		return "bill deferred"
	period = ims.ims_period(gstin, d)
	if periods.is_filed(gstin, period) or chain.is_locked(gstin, period):
		return "IMS period filed or locked"
	return refusals.get(d.name)


def exact_documents(gstin: str, docs) -> list:
	"""The documents of docs (GST Inward Supply rows with INWARD_FIELDS, each linked to a Purchase Invoice) whose bill
	matches them exactly (supplier GSTIN, bill number, taxable value, tax per head and in all within ₹1), the guards
	allowing, and that the autopilot never accepted before (one it accepted is No Action again only when a person took
	it back: theirs): what the autopilot accepts on its own (_not_exact says why not). Reads only; Home and Compare ask
	it what the autopilot will take."""
	docs = list(docs)
	if docs:
		accepted_before = _done_before(gstin, [d.name for d in docs], "IMS", INWARD)
		docs = [d for d in docs if d.name not in accepted_before]
	if not docs:
		return []
	names = list({d.link_name for d in docs})
	found = bills.load(PI, names)
	taxable = _taxable(PI, names)
	links = Counter(
		frappe.get_all(INWARD, filters={"link_doctype": PI, "link_name": ["in", names]}, pluck="link_name")
	)
	refusals = ims._refusals(gstin, docs, "Accepted")
	limit = _limit()
	with periods.cached():
		return [
			d for d in docs
			if not _not_exact(gstin, d, found.get(d.link_name), taxable, links, refusals, limit)
		]  # fmt: skip


def _accept(gstin, result, dry_run):
	docs = [
		d
		for d in frappe.get_all(
			INWARD,
			filters={"company_gstin": gstin, "is_downloaded_from_ims": 1, "ims_action": "No Action",
					 "link_doctype": PI, "link_name": ["is", "set"]},
			fields=INWARD_FIELDS,
		)  # fmt: skip
		if (d.previous_ims_action or "No Action") == "No Action"
		and d.classification in ACCEPT_CLASSES
		and d.doc_type in ACCEPT_TYPES
		and not d.is_amended
		and not d.is_declaration_pending_upload
	]
	exact = exact_documents(gstin, docs)
	if not exact:
		return
	# written only where the document is still No Action here and on the portal (a person's decision or the portal's
	# action that came in meanwhile stays); what was written is what counts
	done = set(ims.act(gstin, [d.name for d in exact], "Accepted", expect=STILL_NO_ACTION)["done"])
	for d in exact:
		if d.name not in done:
			continue
		_record(
			"accept", gstin, "IMS", INWARD, [d.name],
			f"supplier document {d.bill_no or d.name} ({d.name}) accepted in IMS: it matches {d.link_name} exactly "
			"(supplier GSTIN, bill number, taxable value and tax per head).",
			document=d.name, inward=d.name, before="No Action", doctype=PI, bill=d.link_name,
		)  # fmt: skip
		result["accepted"] += 1
		result["accepted_names"].append(d.name)


# ── 3. claim ────────────────────────────────────────────────────────────────


def _claim(gstin, result, dry_run):
	from accounts_intelligence.gst import views

	ready = []
	for row in views.claims("Unclaimed", gstin=gstin)["rows"]:
		if row["ready_kind"] != "open" or not row["ready_for"]:
			continue  # not ready, or missed in a filed return (a late claim is a person's)
		if (row["defer_reason"] or gst.AWAITING_PORTAL) != gst.AWAITING_PORTAL:
			continue  # held back on purpose
		ready.append(row)
	claimed_before = {
		doctype: _done_before(gstin, [r["name"] for r in ready if r["doctype"] == doctype], "Claim", doctype)
		for doctype in {r["doctype"] for r in ready}
	}
	groups = {}
	for row in ready:
		if row["name"] in claimed_before[row["doctype"]]:
			continue  # claimed by the autopilot once: unclaimed since by a person
		groups.setdefault((row["doctype"], row["ready_for"]), []).append(row["name"])
	for (doctype, period), names in groups.items():
		done = register.claim(doctype, names, period)
		for name in done["claimed"]:
			_record(
				"claim", gstin, "Claim", doctype, [name],
				f"{name} claimed in {period}: every step of its claim chain is done.",
				period=period, document=name, doctype=doctype, bill=name,
			)  # fmt: skip
		result["claimed"] += len(done["claimed"])


# ── 4. reversal drafts ──────────────────────────────────────────────────────


def _first_open(gstin, start) -> str | None:
	"""The first GSTR-3B period a reversal may be posted in from start (book._period_refusal), up to the open return."""
	from accounts_intelligence.gst.reversal import book

	latest = periods.return_period(gstin, periods.latest_open_period())
	period = periods.return_period(gstin, start)
	while periods.key(period) <= periods.key(latest):
		if book._period_refusal(gstin, period) is None:
			return period
		period = periods.return_period(gstin, periods.shift(period, 1))
	return None


def _draft(gstin, result, dry_run):
	from accounts_intelligence.gst.reversal import CANCELLED, DOCTYPE, DUE, RULE_37, RULE_42, RULE_43, rule37, view

	drafted = _drafted(gstin)
	by_period = {}
	with periods.cached():
		for bill in rule37.work_out([gstin]):
			key = f"{RULE_37}:{bill.name}"
			if bill.state != DUE or bill.register or bill.unpaid is None or key in drafted:
				continue  # not due, a standing row (draft included), not judged, or drafted once already
			period = _first_open(gstin, bill.period_due)
			if period:
				by_period.setdefault(period, []).append(({"doctype": PI, "name": bill.name}, key))
	for period, items in by_period.items():
		_book(gstin, RULE_37, items, period, result, dry_run)

	from accounts_intelligence.gst.reversal import rule42

	if rule42.basis() != rule42.MARKED_ONLY:
		return  # the "Non-stock items" default is an estimate: a person books it, the autopilot never does
	standing = set(
		frappe.get_all(
			DOCTYPE,
			filters={"gstin": gstin, "rule": ["in", [RULE_42, RULE_43]], "status": ["!=", CANCELLED]},
			pluck="due_period",
		)
	)
	by_period = {}
	with periods.cached():
		for row in view.rule42_rows([gstin]):
			due, key = row["period_due"], f"{RULE_42}:{row['period_due']}"
			if row["register"] or row["state"] != DUE or due in standing or key in drafted:
				continue
			if row.get("annual") or row.get("doubt"):
				continue  # a true-up, or a figure to check first (E ÷ F = 1): a person's to book
			period = _first_open(gstin, due)
			if period:
				by_period.setdefault(period, []).append(({"period": due}, key))
	for period, items in by_period.items():
		_book(gstin, RULE_42, items, period, result, dry_run)


def _book(gstin, rule, items, period, result, dry_run):
	"""One draft journal entry for the items; when the reversal refuses one, each on its own."""
	from accounts_intelligence.gst.reversal import book

	keys = [key for _item_, key in items]

	def draft():
		done = book.book_reversal(rule, gstin, [item for item, _key in items], period)
		entry = done["journal_entry"]
		what = ", ".join(key.split(":", 1)[1] for key in keys)
		_record(
			"draft", gstin, "Reversal", "Journal Entry", [entry],
			f"{rule} reversal drafted in journal entry {entry} for {what}, posted in {period}. Not submitted: check it "
			"and submit it.",
			period=period, document=entry, rule=rule, journal_entry=entry, rows=done["rows"], keys=keys,
		)  # fmt: skip
		return True

	if len(items) == 1:
		if _item(gstin, f"draft {keys[0]}", draft, result, dry_run):
			result["drafts"] += 1
		return
	done, _error_ = _attempt(draft)
	if done:
		result["drafts"] += 1
		return
	for item in items:  # one of them refused the lot (all or nothing): each on its own says which
		_book(gstin, rule, [item], period, result, dry_run)


# ── 5. upload ───────────────────────────────────────────────────────────────


def portal_block(gstin) -> str | None:
	"""Why nothing may be sent to the portal for the GSTIN now, or None."""
	if not pull.pulls_enabled():
		return "pulls off"
	if not pull.session_valid(gstin):
		return "no session"
	if frappe.flags.in_test and not frappe.flags.ai_gst_autopilot_portal_in_test:
		return "no portal call in tests"  # a test that wants the upload mocks India Compliance and says so
	return None


def _waiting(gstin) -> set[str]:
	"""Every IMS action of the GSTIN waiting to be sent (India Compliance's own lists for the upload)."""
	from india_compliance.gst_india.doctype.gst_invoice_management_system import InwardSupply

	return {r.name for r in InwardSupply().get_for_save(gstin) + InwardSupply().get_for_reset(gstin)}


IMS_ROWS = {"action": "IMS", "reference_doctype": INWARD}  # the autopilot's acceptances and uploads


def _ims_events(since: dict) -> dict[str, list[tuple]]:
	"""{document: [(when, by the autopilot, an upload)]}: the IMS rows of the GST Log that named each document after its
	own since — an upload of the autopilot (written only once the portal took it), or a person's IMS action (here or on
	India Compliance's IMS page) or upload. An upload whose every request the portal then answered "Error" is not one
	(nothing of it reached the portal: it is sent again). One read, bounded: the rows since the oldest since, the
	autopilot's own acceptances and links left out (indexed: action, creation)."""
	if not since:
		return {}
	rows = frappe.get_all(
		LOG,
		filters={"action": "IMS", "creation": [">", min(since.values())]},
		or_filters=[["source", "is", "not set"], ["document", "is", "not set"]],
		fields=["source", "documents", "details", "creation"],
		order_by="creation asc",
	)
	for row in rows:
		row.details = json.loads(row.details or "{}")
	failed = {r.details.get("request_id") for r in rows if r.details.get("kind") == ims.CHECK and r.details.get("status") == "ER"}
	found = {}
	for row in rows:
		mine = row.source == AUTOPILOT
		upload = row.details.get("kind") == "upload"
		if (mine and not upload) or row.details.get("kind") == ims.CHECK:
			continue
		requests = row.details.get("requests") or []
		if upload and requests and set(requests) <= failed:
			continue  # the portal refused the whole request
		for name in json.loads(row.documents or "[]"):
			if name in since and get_datetime(row.creation) > get_datetime(since[name]):
				found.setdefault(name, []).append((row.creation, mine, upload))
	return found


def _after(events: dict, name: str, at, mine: bool | None = None, upload: bool | None = None) -> bool:
	"""An event of _ims_events for the document after at (by the autopilot or not, an upload or not: None either)."""
	return any(
		get_datetime(when) > get_datetime(at) and mine in (None, m) and upload in (None, u)
		for when, m, u in events.get(name, ())
	)


def _to_upload(gstin, extra=()) -> tuple[list[str], set[str], set[str]]:
	"""(its own acceptances not sent yet, every IMS action of the GSTIN waiting to be sent, its own of those).
	Its own: a waiting document the autopilot accepted (its standing acceptance row, or accepted in this run: extra)
	that is still Accepted and that no person named in an IMS row since — anything else waiting is a person's. Sent: an
	autopilot upload named it after its acceptance (written only once the portal took the upload: India Compliance's
	answer, never a time); on the portal once India Compliance shows previous_ims_action Accepted (it no longer waits).
	Reads are bounded: the waiting documents' acceptance rows (indexed by document), the IMS rows since the oldest."""
	waiting = _waiting(gstin)
	if not waiting:
		return [], waiting, set()
	accepted = {}  # document: when the autopilot last accepted it (still standing)
	if _logged():
		for row in _rows(gstin, {"undone": 0, "document": ["in", sorted(waiting)], **IMS_ROWS},
						 fields=["document", "creation"], order_by="creation asc"):  # fmt: skip
			accepted[row.document] = row.creation
	for name in extra:
		if name in waiting:
			accepted.setdefault(name, now_datetime())
	if not accepted:
		return [], waiting, set()
	actions = dict(
		frappe.get_all(INWARD, filters={"name": ["in", list(accepted)]}, fields=["name", "ims_action"], as_list=True)
	)
	events = _ims_events(accepted)
	own = {
		name
		for name, at in accepted.items()
		if actions.get(name) == "Accepted" and not _after(events, name, at, mine=False)
	}
	todo = sorted(name for name in own if not _after(events, name, accepted[name], mine=True, upload=True))
	return todo, waiting, own


def _upload(gstin, result, dry_run):
	todo, waiting, own = _to_upload(gstin, result["accepted_names"])
	if not todo:
		return
	block = portal_block(gstin)
	others = waiting - own
	if block:
		result["upload"] = block
		return
	if ims.upload_processing(gstin):
		result["upload"] = ims.UPLOAD_PROCESSING  # India Compliance refuses the next upload until it is processed
		return
	if others:
		result["upload"] = f"waits: {len(others)} IMS decision(s) made by hand are not uploaded yet"
		return
	if dry_run:
		result["upload"] = "would upload"
		result["uploaded"] = len(todo)
		return
	names = sorted(waiting)
	done = ims.upload(gstin)  # raises unless the portal took it (ims._portal_error): then nothing below is written
	if done.get("processing"):
		result["upload"] = ims.UPLOAD_PROCESSING
		return
	_record(
		"upload", gstin, "IMS", INWARD, names,
		f"{len(names)} IMS acceptance(s) of the autopilot sent to the portal. Download IMS and regenerate GSTR-2B to see "
		"them there.",
		requests=done.get("requests") or [],
	)  # fmt: skip
	result["upload"] = "done"
	result["uploaded"] = len(names)


# ── 6. GSTR-2B regeneration ─────────────────────────────────────────────────


def _regenerate_failed(result) -> bool:
	return any(step.startswith("regenerate") for step in result["errors"])


def _regenerate(gstin, result, dry_run):
	"""Once the portal has processed an IMS upload of the autopilot, its GSTR-2B is regenerated (pull.regenerate_2b:
	the same checks as by hand) and the two-minute poll downloads it when ready: the acceptances reach GSTR-2B without
	a person. One period a run (the portal follows one regeneration of a GSTIN at a time), never one period twice a day;
	a period whose GSTR-2B is not generated yet (it will carry them), whose GSTR-3B is filed, or a quarter's month needs
	none. Pulls off, no session or one still pending: the next run asks."""
	due = [p for p in _to_regenerate(gstin) if not _asked_today(gstin, p) and not pull.period_refusal(gstin, p)]
	if not due:
		return
	block = portal_block(gstin)
	if block:
		result["regenerate"] = block
		return
	period = due[0]
	refusal = pull.regenerate_refusal(gstin, period)
	if refusal:
		result["regenerate"] = refusal[1]
		return
	if dry_run:
		result["regenerate"] = f"would regenerate {period}"
		result["regenerated"] += 1
		return
	requests = _due_requests(gstin, period)
	reference, error = _attempt(lambda: pull.regenerate_2b(gstin, period))
	label = periods.month_label(period)
	if error is not None and getattr(error, "code", None) == "IMS2005":
		_record(
			"regenerate", gstin, "Pull", None, [],
			f"GSTR-2B {label}: the portal has nothing to regenerate after the processed IMS upload ({_text(error)})",
			period=period, reference_id=None, requests=requests, code="IMS2005",
		)  # fmt: skip
		result["regenerate"] = "nothing to regenerate"
		return
	if error is not None:
		why = _text(error)
		result["errors"][f"regenerate {period}"] = why
		_error(gstin, f"regenerate GSTR-2B {label}", why, period=period)
		return
	_record(
		"regenerate", gstin, "Pull", None, [],
		f"GSTR-2B {label} regeneration asked for after the portal processed the IMS upload; it is downloaded when ready.",
		period=period, reference_id=reference, requests=requests,
	)  # fmt: skip
	result["regenerate"] = "done"
	result["regenerated"] += 1


def _uploads_processed(gstin) -> dict[str, list]:
	"""{period: [(when the portal's answer was read, the upload's request ids)]} of the autopilot's IMS uploads of the
	last REGENERATE_LOOKBACK_DAYS days whose every request has a final answer read (processed, with errors or error) and
	at least one was processed; the period: each document's IMS period (ims.ims_period). Bounded reads: the uploads, the
	answers since the oldest, their documents."""
	if not _logged():
		return {}
	since = add_days(_day_start(), -REGENERATE_LOOKBACK_DAYS)
	uploads = [
		u for u in _rows(gstin, {"creation": [">=", since], **IMS_ROWS}, fields=["documents", "details", "creation"],
						 order_by="creation asc")
		if u.details.get("kind") == "upload" and u.details.get("requests")
	]  # fmt: skip
	if not uploads:
		return {}
	answers = {}  # request id: (status, when read), the latest answer
	for row in frappe.get_all(
		LOG,
		filters={"action": "IMS", "reference_doctype": INWARD, "creation": [">=", uploads[0].creation],
				 "message": ["like", f"{gstin}: IMS upload %"]},
		fields=["details", "creation"], order_by="creation asc",
	):  # fmt: skip
		details = json.loads(row.details or "{}")
		if details.get("kind") == ims.CHECK and details.get("status") in ("P", "PE", "ER"):
			answers[details.get("request_id")] = (details["status"], row.creation)
	names = {n for u in uploads for n in json.loads(u.documents or "[]")}
	docs = {
		d.name: d
		for d in frappe.get_all(INWARD, filters={"name": ["in", list(names)]},
								fields=["name", "return_period_2b", "previous_ims_action"])
	} if names else {}  # fmt: skip
	found = {}
	for u in uploads:
		requests = u.details["requests"]
		read = [answers.get(r) for r in requests]
		if not all(read) or not any(status in ("P", "PE") for status, _at in read):
			continue
		at = max(get_datetime(when) for _status, when in read)
		for period in {ims.ims_period(gstin, docs[n]) for n in json.loads(u.documents or "[]") if n in docs}:
			found.setdefault(period, []).append((at, requests))
	return found


def _regenerations(gstin) -> dict[str, object]:
	"""{period: when the autopilot last had the portal's answer to a regeneration (asked for, or nothing to regenerate)}
	over the lookback. A failure is not one: it is tried again the next day (_asked_today), within the lookback."""
	if not _logged():
		return {}
	since = add_days(_day_start(), -REGENERATE_LOOKBACK_DAYS)
	last = {}
	for row in _rows(gstin, {"creation": [">=", since], "action": "Pull", "period": ["is", "set"]},
					 fields=["period", "details", "creation"], order_by="creation asc"):  # fmt: skip
		if row.details.get("kind") == "regenerate":
			last[row.period] = row.creation
	return last


def _to_regenerate(gstin) -> list[str]:
	"""The periods whose GSTR-2B a processed upload of the autopilot calls for, oldest first: the answer was read on or
	after the day the portal generated that GSTR-2B (one generated later carries the actions), and no regeneration of
	the period was asked for since."""
	asked = _regenerations(gstin)
	due = []
	for period, processed in _uploads_processed(gstin).items():
		if not periods.is_valid(period):
			continue
		generated = get_datetime(pull.generated_on(period))
		latest = max(at for at, _requests in processed)
		if latest < generated:
			continue
		if asked.get(period) and get_datetime(asked[period]) >= latest:
			continue
		due.append(period)
	return sorted(due, key=periods.key)


def _due_requests(gstin, period) -> list[str]:
	return sorted({r for _at, requests in _uploads_processed(gstin).get(period, []) for r in requests})


def _asked_today(gstin, period) -> bool:
	"""A regeneration of the period asked for (or refused by the portal) today: never twice a day."""
	if not _logged():
		return False
	return bool(frappe.db.exists(
		LOG, {"source": AUTOPILOT, "period": period, "action": ["in", ["Pull", AUTOPILOT]],
			  "message": ["like", f"{gstin}:%"], "creation": [">=", _day_start()]},
	))  # fmt: skip


# ── status, activity, undo ──────────────────────────────────────────────────


def _iso(moment) -> str | None:
	from accounts_intelligence.gst import fresh

	return fresh._iso(moment) if moment else None


def status(gstin: str | None = None) -> dict:
	"""{"on", "last_run" (ISO or None), "did" {linked, accepted, uploaded, claimed, drafts} (since the start of today, what
	still stands), "otp_needed" [GSTINs with no valid session while Pull from GST Portal is on], "errors" [today's
	failures, newest first], "notes" [what the autopilot leaves and why], "pulls_on"} of the GSTIN, or every own one.
	Reads today's rows and the waiting documents' only."""
	gstins = _gstins(gstin)
	on = enabled()
	pulls_on = pull.pulls_enabled()
	did, errors = dict.fromkeys(DID.values(), 0), []
	if _logged():
		for row in _rows(gstin or None, {"creation": [">=", _day_start()]},
						 fields=["message", "details", "undone", "document_count"]):  # fmt: skip
			if row.details.get("gstin") not in gstins:
				continue
			kind = row.details.get("kind")
			if kind == "error" and row.message not in errors:
				errors.append(row.message)
			elif kind == "regenerate" and not row.details.get("reference_id"):
				continue  # the portal had nothing to regenerate
			elif kind in DID and not row.undone:
				did[DID[kind]] += cint(row.document_count) if kind == "upload" else 1
	last = None
	if gstins and frappe.get_meta(STATUS).has_field("last_autopilot"):
		last = frappe.db.sql(
			f"select max(last_autopilot) from `tab{STATUS}` where gstin in %(gstins)s", {"gstins": gstins}
		)[0][0]
	notes = []
	if on and not pulls_on:
		notes.append(_("Pull from GST Portal is off: the autopilot sends nothing to the portal (IMS acceptances wait here)."))
	if on and _logged():
		for one in gstins:
			if ims.upload_processing(one):
				notes.append(
					_("{0}: {1}: nothing more is sent to IMS until the portal has processed it.").format(
						one, ims.UPLOAD_PROCESSING
					)
				)
			todo, waiting, own = _to_upload(one)
			others = waiting - own
			if not others:
				continue
			note = _(
				"{0}: {1} IMS decision(s) made by hand wait to be uploaded: the autopilot never sends a person's decision, "
				"and sends nothing while one waits. Upload them on the IMS page."
			).format(one, len(others))
			if todo:
				note += " " + _("{0} IMS acceptance(s) of the autopilot wait behind them.").format(len(todo))
			notes.append(note)
	return {
		"on": on,
		"last_run": _iso(last),
		"did": did,
		"otp_needed": [g for g in gstins if pulls_on and not pull.session_valid(g)],
		"errors": errors,
		"notes": notes,
		"pulls_on": pulls_on,
	}


def activity(gstin: str | None = None, limit: int = 100) -> list[dict]:
	"""The autopilot's rows, newest first (at most limit, up to 500): {"name", "at", "kind", "action", "gstin", "period",
	"documents", "count", "message", "actor" "Autopilot", "run_by", "undone", "undo_ok", "why"}."""
	gstins = set(_gstins(gstin))
	if not _logged():
		return []
	found = [
		row for row in _rows(gstin, limit=max(1, min(cint(limit) or 100, 500))) if row.details.get("gstin") in gstins
	]
	context = _undo_context(found)
	out = []
	for row in found:
		why = None if row.undone else _undo_refusal(row, row.details, context)
		out.append(
			{
				"name": row.name, "at": _iso(row.creation), "kind": row.details.get("kind"), "action": row.action,
				"gstin": row.details.get("gstin"), "period": row.period, "documents": json.loads(row.documents or "[]"),
				"count": cint(row.document_count), "message": row.message, "actor": AUTOPILOT, "run_by": row.user,
				"undone": bool(row.undone), "undo_ok": not row.undone and why is None,
				"why": _("Undone.") if row.undone else why,
			}
		)  # fmt: skip
	return out


def _undo_context(rows) -> dict:
	"""What _undo_refusal needs for the rows' IMS documents, read once: each document now, and what the GST Log says
	happened to it after the row (_ims_events) — only for one still Accepted here and not on the portal yet."""
	standing = [r for r in rows if not r.get("undone") and r.details.get("kind") in ("accept", "link")]
	names = list({r.details.get("inward") for r in standing} - {None})
	docs = {
		d.name: d
		for d in frappe.get_all(
			INWARD, filters={"name": ["in", names]}, fields=["name", "ims_action", "previous_ims_action", "link_name"]
		)
	} if names else {}  # fmt: skip
	since = {}
	for r in standing:
		d = docs.get(r.details.get("inward"))
		if d and d.ims_action == "Accepted" and d.previous_ims_action != "Accepted":
			since[d.name] = min(since.get(d.name, r.creation), r.creation, key=get_datetime)
	return {"docs": docs, "events": _ims_events(since)}


def _undo_refusal(row, details, context=None) -> str | None:
	"""Why the row cannot be undone now, or None. context: _undo_context of the rows (read for this row when None)."""
	kind = details.get("kind")
	if kind == "upload":
		return _("An upload cannot be taken back: it is {0}.").format(ON_PORTAL)
	if kind == "error":
		return _("A failure: nothing to undo.")
	if kind == "regenerate":
		return _("A GSTR-2B regeneration cannot be taken back: the portal makes it.")
	if kind == "claim":
		bill = frappe.db.get_value(
			details["doctype"], details["bill"], ["name", "ai_itc_status", "ai_itc_claimed_in", "company_gstin"],
			as_dict=True,
		)  # fmt: skip
		if not bill or bill.ai_itc_status != gst.STATUS_CLAIMED or bill.ai_itc_claimed_in != row.period:
			return _("{0} is no longer claimed in {1}: nothing to undo.").format(details["bill"], row.period)
		return chain.unclaim_refusal(bill)
	if kind in ("accept", "link"):
		if context is None:
			context = _undo_context([frappe._dict(row, details=details)])
		inward = details["inward"]
		doc = context["docs"].get(inward)
		if not doc:
			return _("Supplier document {0} is gone.").format(inward)
		if kind == "accept" and doc.ims_action != "Accepted":
			return _("{0} is no longer Accepted: nothing to undo.").format(inward)
		if kind == "link" and doc.link_name != details["bill"]:
			return _("{0} is no longer linked to {1}: nothing to undo.").format(inward, details["bill"])
		if doc.ims_action != "Accepted":
			return None
		if doc.previous_ims_action == "Accepted":  # India Compliance's answer: the portal shows it
			return _("The acceptance of {0} is {1}.").format(inward, ON_PORTAL)
		if _after(context["events"], inward, row.creation, upload=True):
			return _(
				"The acceptance of {0} was sent to the portal and is not confirmed there yet: change it in Compare once "
				"IMS is downloaded again."
			).format(inward)
		if kind == "accept" and _after(context["events"], inward, row.creation, mine=False):
			return _("A person changed {0} in IMS after the autopilot accepted it: it is theirs (change it in Compare).").format(
				inward
			)
		return None
	if kind == "draft":
		docstatus = frappe.db.get_value("Journal Entry", details["journal_entry"], "docstatus")
		if docstatus is None:
			return _("Journal entry {0} is deleted already.").format(details["journal_entry"])
		if cint(docstatus) != 0:
			return _("Journal entry {0} is submitted: cancel it on the journal entry (the autopilot never submits).").format(
				details["journal_entry"]
			)
		return None
	return _("Nothing to undo.")


def undo(log_name: str) -> dict:
	"""Take back one autopilot row where it still can: unclaim; the IMS action back before it is sent; unlink (and its
	acceptance with it, before it is sent); delete the draft journal entry. A person's now: the autopilot leaves it."""
	from accounts_intelligence.gst.api import _own_gstin

	row = frappe.db.get_value(
		LOG, log_name, ["name", "source", "undone", "details", "creation", "period", "documents"], as_dict=True
	)
	if not row:
		frappe.throw(_("GST Log {0} not found.").format(log_name))
	if row.source != AUTOPILOT:
		frappe.throw(_("{0} is not an autopilot action.").format(log_name))
	if row.undone:
		frappe.throw(_("{0} is already undone.").format(log_name))
	details = json.loads(row.details or "{}")
	gstin = details.get("gstin")
	_own_gstin(gstin)
	if why := _undo_refusal(row, details):
		frappe.throw(why)
	kind = details["kind"]
	if kind == "claim":
		done = register.unclaim(details["doctype"], [details["bill"]])
		if done["refused"]:
			frappe.throw(done["refused"][details["bill"]])
		message = _("{0} unclaimed.").format(details["bill"])
	elif kind == "accept":
		before = details.get("before") or "No Action"
		# only while it is still the autopilot's acceptance, not on the portal (a change meanwhile is refused)
		done = ims.act(
			gstin, [details["inward"]], before, expect={"ims_action": "Accepted", "previous_ims_action": "No Action"}
		)
		if done["refused"]:
			frappe.throw(done["refused"][details["inward"]])
		message = _("{0} is {1} in IMS again.").format(details["inward"], before)
	elif kind == "link":
		ims.unlink(details["inward"])
		for accepted in _rows(gstin, {"undone": 0, "document": details["inward"], **IMS_ROWS}, fields=["name", "details"]):
			if accepted.details.get("kind") == "accept":
				_mark_undone(accepted.name, accepted.details)  # India Compliance's unlink took the acceptance back
		message = _("{0} is unlinked from {1}.").format(details["inward"], details["bill"])
	else:
		entry = details["journal_entry"]
		frappe.delete_doc("Journal Entry", entry)
		register.log(
			"Reversal", "Journal Entry", [entry], period=row.period,
			message=f"{gstin}: draft journal entry {entry} of the autopilot deleted ({details.get('rule')} reversal undone)",
		)  # fmt: skip
		message = _("Draft journal entry {0} deleted.").format(entry)
	_mark_undone(row.name, details)
	return {"message": message}


def _mark_undone(name, details):
	details = {**details, "undone_by": frappe.session.user, "undone_on": str(now_datetime())}
	frappe.db.set_value(LOG, name, {"undone": 1, "details": json.dumps(details, default=str)}, update_modified=False)
	from accounts_intelligence.gst import cache

	cache.bump([details.get("gstin")])
