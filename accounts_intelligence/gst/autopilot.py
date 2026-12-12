"""The autopilot (round 5): the routine GST work the system does itself, so a person sees only what it cannot settle.

Setting "Autopilot" (gst_autopilot, on unless unticked). Every hour after the pull (hooks: hourly_long), and right after
each IMS or GSTR-2B download (pull.pull, ims.download, a regenerated GSTR-2B), per own GSTIN, in this order, each step in
its own savepoint (a step that fails takes back its own writes only and is recorded; the next step runs):

	link     an unmatched supplier document (GSTR-2B or IMS; B2B, CDNR or imports, not an amendment, not unlinked by
	         hand, not rejected) whose candidates (ims.candidates) have exactly one bill with the full score (bill number,
	         every tax head within the tolerance, dates within 7 days), a bill no other such document wants, is linked
	         (ims.link, behind the link guard)
	accept   an IMS document linked to one bill, "No Action" here and on the portal, an invoice or debit note (not an
	         amendment, no declaration waiting), whose bill is a submitted B2B bill under control matching it exactly —
	         supplier GSTIN, bill number after India Compliance's cleaning, taxable value and tax per head within the
	         tolerance — whose IMS period is neither filed nor locked and the guards allow, and whose bill is not deferred
	         with a reason other than "Awaiting portal", is Accepted (ims.act). Never Rejected, never Pending: those are a
	         person's
	upload   the autopilot's own acceptances not uploaded yet are sent (ims.upload), once, only with "Pull from GST
	         Portal" on and a valid session, and only when nothing else waits to be uploaded (a person's decision waiting
	         is theirs to send)
	claim    every bill ready for an open GSTR-3B (neither filed nor locked: the Ready tab, views.claims), not deferred
	         with a reason other than "Awaiting portal", is claimed in the period it is ready for (register.claim: every
	         check of the chain applies)
	draft    Rule 37 reversals due (V1) and Rules 42 / 43 differences are booked as draft journal entries in the first
	         open period from the one each is due in (reversal/book.py; never submitted); a bill or period with a
	         standing register row is left as it is

Every item is one GST Log row (source "Autopilot", user: who ran it — Administrator for the scheduler), its message
starting "<GSTIN>: ", its details (JSON) what undoing it needs; the actions' own rows are not written (register
.as_autopilot). undo() takes one back where it still can (unclaim; the IMS action back before it is uploaded; unlink;
delete the draft) and marks the row undone; what a person took back is theirs: the autopilot does not do it again.
A run with nothing new does nothing and writes nothing (but the GSTIN's last run time). A failing step is logged once a
day ("Failed"). run(dry_run=True) only reports: every write is rolled back and nothing reaches the portal.
"""

import hashlib
import json
from collections import Counter

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, strip_html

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
AFTER_SAVEPOINT = "ai_gst_autopilot_after"
# what each kind of row counts as in status()["did"]
DID = {"link": "linked", "accept": "accepted", "upload": "uploaded", "claim": "claimed", "draft": "drafts"}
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
	return frappe.get_meta(LOG).has_field("source")


def _gstins(gstin=None) -> list[str]:
	if not gst.enabled():
		return []
	return [g for g in gst.return_gstins(gstin or None) if gst.is_own_gstin(g)]


# ── running ─────────────────────────────────────────────────────────────────


def scheduled_run():
	"""Hourly, after the pull: every GSTIN, each on its own (committed one by one)."""
	if not enabled():
		return
	for gstin in _gstins():
		try:
			run(gstin)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Accounts Intelligence: autopilot failed for {gstin}")


def after_download(gstin: str):
	"""Right after an IMS or GSTR-2B download of the GSTIN. Never stops the download that called it."""
	if not enabled():
		return
	frappe.db.savepoint(AFTER_SAVEPOINT)
	try:
		run(gstin)
	except Exception:
		frappe.db.rollback(save_point=AFTER_SAVEPOINT)
		frappe.log_error(title=f"Accounts Intelligence: autopilot after a download failed for {gstin}")


def run(gstin: str | None = None, dry_run: bool = False) -> dict:
	"""Do the routine work for the GSTIN (every own GSTIN when None). Returns {"gstins": {gstin: {"linked", "accepted",
	"uploaded", "claimed", "drafts": counts, "session": bool, "upload": why nothing was uploaded or None, "errors":
	{step: message}}}}, or {"skipped": why}. dry_run: the same work, then every write rolled back; nothing sent to the
	portal, nothing logged, the setting not read."""
	if not gst.enabled():
		return {"skipped": _("GST control is off on this site.")}
	if not dry_run and not enabled():
		return {"skipped": _("Autopilot is off in Accounts Intelligence Settings.")}
	out = {"gstins": {}}
	if dry_run:
		frappe.db.savepoint(DRY_SAVEPOINT)
	try:
		for one in _gstins(gstin):
			out["gstins"][one] = _run_one(one, dry_run)
	finally:
		if dry_run:
			frappe.db.rollback(save_point=DRY_SAVEPOINT)
	return out


def _lock_name(gstin) -> str:
	return "ai_gst_autopilot_" + hashlib.sha1(f"{frappe.local.site}|{gstin}".encode()).hexdigest()[:20]


def _run_one(gstin: str, dry_run: bool) -> dict:
	"""One GSTIN, under a named database lock: the pull's run and the hourly one never work on it at once (two would both
	see a bill unclaimed or a reversal not booked). A GSTIN being worked on is left to that run."""
	result = {
		**dict.fromkeys(DID.values(), 0),
		"session": bool(pull.session_valid(gstin)),
		"upload": None,
		"errors": {},
	}
	lock = _lock_name(gstin)
	if not cint(frappe.db.sql("select get_lock(%s, 0)", lock)[0][0]):
		return {**result, "busy": True}
	try:
		return _steps(gstin, result, dry_run)
	finally:
		frappe.db.sql("select release_lock(%s)", lock)


def _steps(gstin: str, result: dict, dry_run: bool) -> dict:
	result["accepted_names"] = []
	skipped = _undone(gstin) if _logged() else {k: set() for k in ("link", "accept", "claim", "draft")}
	for name, fn in (("link", _link), ("accept", _accept), ("upload", _upload), ("claim", _claim), ("draft", _draft)):
		_step(gstin, name, fn, result, skipped, dry_run)
	if not dry_run:
		_stamp(gstin)
	result.pop("accepted_names")
	return result


def _step(gstin, name, fn, result, skipped, dry_run):
	"""One step in its own savepoint: a failure takes back the step's own writes, is recorded and logged (once a day)."""
	messages = len(getattr(frappe.local, "message_log", None) or [])
	frappe.db.savepoint(STEP_SAVEPOINT)
	try:
		with register.as_autopilot():
			fn(gstin, result, skipped, dry_run)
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


def _record(kind: str, gstin: str, action: str, reference: str | None, names, message: str, period=None, **details):
	"""One autopilot row of the GST Log (reference: the Document Type of names)."""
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
			"details": json.dumps({"kind": kind, "gstin": gstin, **details}, default=str),
		}
	).insert(ignore_permissions=True)


def _error(gstin: str, step: str, why: str):
	"""A failing step or item, logged once a day (the same failure an hour later writes nothing)."""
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
			"doctype": LOG, "action": AUTOPILOT, "result": "Failed", "user": frappe.session.user,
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


def _undone(gstin) -> dict[str, set]:
	"""What a person took back from the autopilot: theirs now, never done again by it."""
	found = {k: set() for k in ("link", "accept", "claim", "draft")}
	for row in _rows(gstin, {"undone": 1}, fields=["details"]):
		d = row.details
		if d.get("kind") in ("link", "accept"):
			found[d["kind"]].add(d.get("inward"))
		elif d.get("kind") == "claim":
			found["claim"].add((d.get("doctype"), d.get("bill")))
		elif d.get("kind") == "draft":
			found["draft"].update(d.get("keys") or [])
	return found


def _stamp(gstin):
	"""When the autopilot last ran for the GSTIN (status()["last_run"]); modified, so the cached pages see it."""
	at = now_datetime()
	if frappe.db.exists(STATUS, gstin):
		frappe.db.set_value(STATUS, gstin, "last_autopilot", at)
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": gstin, "last_autopilot": at}).insert(ignore_permissions=True)


# ── 1. link ─────────────────────────────────────────────────────────────────


def _link(gstin, result, skipped, dry_run):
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
		and d.name not in skipped["link"]
	]
	best = {}
	for d in docs:
		top = [c for c in ims.candidates(d.name) if c["score"] >= FULL_SCORE]
		if len(top) == 1:
			best[d.name] = (top[0]["doctype"], top[0]["name"], d)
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
				inward=inward, doctype=doctype, bill=bill,
			)  # fmt: skip
			return True

		if _item(gstin, f"link {inward}", link, result, dry_run):
			result["linked"] += 1


# ── 2. accept ───────────────────────────────────────────────────────────────


def _taxable(names) -> dict[str, float]:
	"""Each Purchase Invoice's taxable value (its items' taxable_value, India Compliance's)."""
	if not names:
		return {}
	return {
		r.parent: flt(r.taxable, 2)
		for r in frappe.db.sql(
			"""select parent, sum(taxable_value) as taxable from `tabPurchase Invoice Item`
			where parenttype = 'Purchase Invoice' and parent in %(names)s group by parent""",
			{"names": list(names)},
			as_dict=True,
		)
	}


def _not_exact(gstin, d, bill, taxable, links, refusals, tolerance) -> str | None:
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
	if abs(flt(taxable.get(bill.name)) - flt(d.taxable_value)) >= tolerance:
		return "taxable value differs"
	portal = red.signed(d)
	if any(abs(flt(bill.tax.get(h)) - portal[h]) >= tolerance for h in bills.HEADS):
		return "tax differs"
	if (bill.ai_itc_defer_reason or gst.AWAITING_PORTAL) != gst.AWAITING_PORTAL:
		return "bill deferred"
	period = ims.ims_period(gstin, d)
	if periods.is_filed(gstin, period) or chain.is_locked(gstin, period):
		return "IMS period filed or locked"
	return refusals.get(d.name)


def exact_documents(gstin: str, docs) -> list:
	"""The documents of docs (GST Inward Supply rows with INWARD_FIELDS, each linked to a Purchase Invoice) whose bill
	matches them exactly, the guards allowing: what the autopilot accepts on its own (_not_exact says why not). Reads
	only; Home asks it what the autopilot will take."""
	docs = list(docs)
	if not docs:
		return []
	names = list({d.link_name for d in docs})
	found = bills.load(PI, names)
	taxable = _taxable(names)
	links = Counter(
		frappe.get_all(INWARD, filters={"link_doctype": PI, "link_name": ["in", names]}, pluck="link_name")
	)
	refusals = ims._refusals(gstin, docs, "Accepted")
	tolerance = gst.tolerance()
	with periods.cached():
		return [
			d for d in docs
			if not _not_exact(gstin, d, found.get(d.link_name), taxable, links, refusals, tolerance)
		]  # fmt: skip


def _accept(gstin, result, skipped, dry_run):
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
		and d.name not in skipped["accept"]
	]
	exact = exact_documents(gstin, docs)
	if not exact:
		return
	done = set(ims.act(gstin, [d.name for d in exact], "Accepted")["done"])
	for d in exact:
		if d.name not in done:
			continue
		_record(
			"accept", gstin, "IMS", INWARD, [d.name],
			f"supplier document {d.bill_no or d.name} ({d.name}) accepted in IMS: it matches {d.link_name} exactly "
			"(supplier GSTIN, bill number, taxable value and tax per head).",
			inward=d.name, before="No Action", doctype=PI, bill=d.link_name,
		)  # fmt: skip
		result["accepted"] += 1
		result["accepted_names"].append(d.name)


# ── 3. upload ───────────────────────────────────────────────────────────────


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


def _to_upload(gstin, extra=()) -> tuple[list[str], set[str], set[str]]:
	"""(the autopilot's standing acceptances still waiting and never sent, every waiting action of the GSTIN, every standing
	acceptance of the autopilot). An acceptance counts as sent once an autopilot upload named it or any upload of the
	GSTIN came after it."""
	standing, uploaded = {}, set()
	if _logged():
		for row in _rows(gstin, {"undone": 0, **IMS_ROWS}, fields=["details", "documents", "creation"]):
			kind = row.details.get("kind")
			if kind == "accept":
				standing.setdefault(row.details.get("inward"), row.creation)
			elif kind == "upload":
				uploaded.update(json.loads(row.documents or "[]"))
	for name in extra:
		standing.setdefault(name, now_datetime())
	last = frappe.db.get_value(STATUS, gstin, "last_ims_upload")
	waiting = _waiting(gstin) if standing else set()
	todo = [
		name
		for name, at in standing.items()
		if name in waiting and name not in uploaded and not (last and get_datetime(last) >= get_datetime(at))
	]
	return sorted(todo), waiting, set(standing)


def _upload(gstin, result, skipped, dry_run):
	todo, waiting, standing = _to_upload(gstin, result["accepted_names"])
	if not todo:
		return
	block = portal_block(gstin)
	others = waiting - standing
	if block:
		result["upload"] = block
		return
	if others:
		result["upload"] = f"waits: {len(others)} IMS decision(s) made by hand are not uploaded yet"
		return
	if dry_run:
		result["upload"] = "would upload"
		result["uploaded"] = len(todo)
		return
	names = sorted(waiting)
	ims.upload(gstin)
	_record(
		"upload", gstin, "IMS", INWARD, names,
		f"{len(names)} IMS acceptance(s) of the autopilot sent to the portal. Download IMS and regenerate GSTR-2B to see "
		"them there.",
	)  # fmt: skip
	result["upload"] = "done"
	result["uploaded"] = len(names)


# ── 4. claim ────────────────────────────────────────────────────────────────


def _claim(gstin, result, skipped, dry_run):
	from accounts_intelligence.gst import views

	groups = {}
	for row in views.claims("Unclaimed", gstin=gstin)["rows"]:
		if row["ready_kind"] != "open" or not row["ready_for"]:
			continue  # not ready, or missed in a filed return (a late claim is a person's)
		if (row["defer_reason"] or gst.AWAITING_PORTAL) != gst.AWAITING_PORTAL:
			continue  # held back on purpose
		if (row["doctype"], row["name"]) in skipped["claim"]:
			continue
		groups.setdefault((row["doctype"], row["ready_for"]), []).append(row["name"])
	for (doctype, period), names in groups.items():
		done = register.claim(doctype, names, period)
		for name in done["claimed"]:
			_record(
				"claim", gstin, "Claim", doctype, [name],
				f"{name} claimed in {period}: every step of its claim chain is done.",
				period=period, doctype=doctype, bill=name,
			)  # fmt: skip
		result["claimed"] += len(done["claimed"])


# ── 5. reversal drafts ──────────────────────────────────────────────────────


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


def _draft(gstin, result, skipped, dry_run):
	from accounts_intelligence.gst.reversal import CANCELLED, DOCTYPE, DUE, RULE_37, RULE_42, RULE_43, rule37, view

	by_period = {}
	with periods.cached():
		for bill in rule37.work_out([gstin]):
			key = f"{RULE_37}:{bill.name}"
			if bill.state != DUE or bill.register or bill.unpaid is None or key in skipped["draft"]:
				continue  # not due, a standing row (draft included), or not judged
			period = _first_open(gstin, bill.period_due)
			if period:
				by_period.setdefault(period, []).append(({"doctype": PI, "name": bill.name}, key))
	for period, items in by_period.items():
		_book(gstin, RULE_37, items, period, result, dry_run)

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
			if row["register"] or row["state"] != DUE or due in standing or key in skipped["draft"]:
				continue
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
			period=period, rule=rule, journal_entry=entry, rows=done["rows"], keys=keys,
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


# ── status, activity, undo ──────────────────────────────────────────────────


def _iso(moment) -> str | None:
	from accounts_intelligence.gst import fresh

	return fresh._iso(moment) if moment else None


def status(gstin: str | None = None) -> dict:
	"""{"on", "last_run" (ISO or None), "did" {linked, accepted, uploaded, claimed, drafts} (since the start of today, what
	still stands), "otp_needed" [GSTINs with no valid session while Pull from GST Portal is on], "errors" [today's
	failures, newest first], "notes" [what the autopilot leaves and why], "pulls_on"} of the GSTIN, or every own one."""
	gstins = _gstins(gstin)
	on = enabled()
	pulls_on = pull.pulls_enabled()
	did, errors = dict.fromkeys(DID.values(), 0), []
	if _logged():
		for row in _rows(filters={"creation": [">=", _day_start()]}):
			if row.details.get("gstin") not in gstins:
				continue
			kind = row.details.get("kind")
			if kind == "error" and row.message not in errors:
				errors.append(row.message)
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
			todo, waiting, standing = _to_upload(one)
			others = waiting - standing
			if todo and others:
				notes.append(
					_(
						"{0}: {1} IMS acceptance(s) of the autopilot wait to be uploaded behind {2} IMS decision(s) made by "
						"hand and not uploaded yet: the autopilot sends only its own. Upload them on the IMS page."
					).format(one, len(todo), len(others))
				)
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
	"""The autopilot's rows, newest first: {"name", "at", "kind", "action", "gstin", "period", "documents", "count",
	"message", "actor" "Autopilot", "run_by", "undone", "undo_ok", "why"}."""
	gstins = set(_gstins(gstin))
	out = []
	if not _logged():
		return out
	for row in _rows(gstin, limit=max(1, min(cint(limit) or 100, 500))):
		if row.details.get("gstin") not in gstins:
			continue
		why = None if row.undone else _undo_refusal(row, row.details)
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


def _on_portal(inward, since) -> bool:
	"""The document's acceptance reached the portal: the portal shows it, or an upload of its GSTIN came after since."""
	doc = frappe.db.get_value(INWARD, inward, ["company_gstin", "ims_action", "previous_ims_action"], as_dict=True)
	if not doc:
		return False
	if doc.ims_action == "Accepted" and doc.previous_ims_action == "Accepted":
		return True
	last = frappe.db.get_value(STATUS, doc.company_gstin, "last_ims_upload")
	if last and get_datetime(last) >= get_datetime(since):
		return True
	for row in _rows(doc.company_gstin, {"creation": [">=", since], **IMS_ROWS}, fields=["details", "documents"]):
		if row.details.get("kind") == "upload" and inward in json.loads(row.documents or "[]"):
			return True
	return False


def _undo_refusal(row, details) -> str | None:
	"""Why the row cannot be undone now, or None."""
	kind = details.get("kind")
	if kind == "upload":
		return _("An upload cannot be taken back: it is {0}.").format(ON_PORTAL)
	if kind == "error":
		return _("A failure: nothing to undo.")
	if kind == "claim":
		bill = frappe.db.get_value(
			details["doctype"], details["bill"], ["name", "ai_itc_status", "ai_itc_claimed_in", "company_gstin"],
			as_dict=True,
		)  # fmt: skip
		if not bill or bill.ai_itc_status != gst.STATUS_CLAIMED or bill.ai_itc_claimed_in != row.period:
			return _("{0} is no longer claimed in {1}: nothing to undo.").format(details["bill"], row.period)
		return chain.unclaim_refusal(bill)
	if kind in ("accept", "link"):
		doc = frappe.db.get_value(INWARD, details["inward"], ["ims_action", "link_name"], as_dict=True)
		if not doc:
			return _("Supplier document {0} is gone.").format(details["inward"])
		if kind == "accept" and doc.ims_action != "Accepted":
			return _("{0} is no longer Accepted: nothing to undo.").format(details["inward"])
		if kind == "link" and doc.link_name != details["bill"]:
			return _("{0} is no longer linked to {1}: nothing to undo.").format(details["inward"], details["bill"])
		if doc.ims_action == "Accepted" and _on_portal(details["inward"], row.creation):
			return _("The acceptance of {0} is {1}.").format(details["inward"], ON_PORTAL)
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
	"""Take back one autopilot row where it still can: unclaim; the IMS action back before it is uploaded; unlink (and its
	acceptance with it, before upload); delete the draft journal entry. A person's now: the autopilot leaves it."""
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
		done = ims.act(gstin, [details["inward"]], details.get("before") or "No Action")
		if done["refused"]:
			frappe.throw(done["refused"][details["inward"]])
		message = _("{0} is {1} in IMS again.").format(details["inward"], details.get("before") or "No Action")
	elif kind == "link":
		ims.unlink(details["inward"])
		for accepted in _rows(gstin, {"undone": 0, **IMS_ROWS}, fields=["name", "details"]):
			if accepted.details.get("kind") == "accept" and accepted.details.get("inward") == details["inward"]:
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
