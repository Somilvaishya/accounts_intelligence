"""IMS and matching inside Accounts Intelligence (spec round 2, goal 3).

The supplier documents India Compliance downloaded from IMS for a GSTIN, with the bill each is linked to and
that bill's claim; decisions (Accept / Reject / Pending / No Action), upload and download, and matching a
document to a bill. Every write goes through India Compliance's own code behind the round-1 guards
(ims_guard.py): GuardedIMS.update_action, GuardedPRT.link_documents / unlink_documents, and the guarded upload.
Decisions are checked first with ims_guard.ims_refusals, each document against its own IMS period (_refusals), so
one refused document does not stop the others.
Nothing reaches the GST portal without a valid session.

Amounts carry our sign: a supplier credit note is negative (India Compliance stores it positive).
Views: decide  - No Action or Pending, linked to a bill (a decision is due)
       upload  - decided here, not yet on the portal (India Compliance's pending_upload)
       unmatched - not linked to any bill
"""

import time

import frappe
from frappe import _
from frappe.utils import date_diff, flt, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, ims_guard, periods, pull, red, register, tieout

INWARD = "GST Inward Supply"
LOG = register.LOG
HEADS = bills.HEADS
ACTIONS = ("Accepted", "Rejected", "Pending", "No Action")
VIEWS = ("all", "decide", "upload", "unmatched")
IMPORT_CLASSES = ("IMPG", "IMPGSEZ")
FIELDS = [
	"name", "company_gstin", "supplier_gstin", "supplier_name", "bill_no", "bill_date", "doc_type", "classification",
	"return_period_2b", "sup_return_period", "igst", "cgst", "sgst", "cess", "taxable_value", "document_value",
	"ims_action", "previous_ims_action", "is_declaration_pending_upload", "is_pending_action_allowed",
	"link_doctype", "link_name", "match_status",
]  # fmt: skip


def _doc(row) -> str:
	return row.get("bill_no") or row.get("name")


def _months(gstin: str, period: str | None) -> list[str] | None:
	"""The months a GSTR-3B period covers (a quarter for a quarterly filer), or None for no filter. A document is of
	one of them by compare.portal_period."""
	if not periods.is_valid(period):
		return None
	return tieout.months(gstin, periods.return_period(gstin, period))


def _pending_upload(row) -> bool:
	"""India Compliance's rule: the portal's action differs from ours, or a declared reduction waits."""
	return bool(row.previous_ims_action) and (
		row.ims_action != row.previous_ims_action or bool(row.is_declaration_pending_upload)
	)


def _view(row, view) -> bool:
	if view == "decide":
		return row["ims_action"] in ("No Action", "Pending") and bool(row["link_name"])
	if view == "upload":
		return row["pending_upload"]
	if view == "unmatched":
		return not row["link_name"]
	return True


LOAD = [*FIELDS, "is_downloaded_from_2b", "is_downloaded_from_ims"]


def _inside(gstin: str, period, from_period, to_period):
	"""month -> whether the period asked for holds it, or None for no filter. One GSTR-3B period (its months: a quarter
	for a quarterly filer) wins over a range; a range may be open at either end (a year or a quarter picked at the top
	of the pages)."""
	months = _months(gstin, period)
	if months:
		return lambda month: month in months
	low = periods.key(from_period) if periods.is_valid(from_period) else None
	high = periods.key(to_period) if periods.is_valid(to_period) else None
	if not low and not high:
		return None
	return lambda month: (
		periods.is_valid(month)
		and (not low or periods.key(month) >= low)
		and (not high or periods.key(month) <= high)
	)


def _rows(gstin: str, found) -> list[dict]:
	"""The supplier documents found as rows, each with the one month it is of (compare.portal_period), its bill's claim
	and whether it may be accepted now (never, for a document that is not in IMS)."""
	from accounts_intelligence.gst import compare

	status = _bill_status(found)
	refusals = _refusals(gstin, [r for r in found if r.is_downloaded_from_ims], "Accepted")
	refused = _portal_errors(gstin) if any(r.is_downloaded_from_ims and _pending_upload(r) for r in found) else {}
	result = []
	with periods.cached():
		for r in found:
			bill = status.get((r.link_doctype, r.link_name)) or {}
			sign = -1 if r.doc_type in red.CREDIT_NOTES else 1
			in_ims = bool(r.is_downloaded_from_ims)
			result.append(
				{
					"name": r.name, "supplier_gstin": r.supplier_gstin, "supplier_name": r.supplier_name,
					"bill_no": r.bill_no, "bill_date": str(r.bill_date) if r.bill_date else None,
					"doc_type": r.doc_type, "classification": r.classification,
					"return_period_2b": r.return_period_2b or None, "sup_return_period": r.sup_return_period or None,
					"month": compare.portal_period(r) or None, "in_ims": in_ims,
					**red.signed(r),
					"taxable_value": flt(sign * flt(r.taxable_value), 2),
					"document_value": flt(sign * flt(r.document_value), 2),
					"ims_action": r.ims_action, "previous_ims_action": r.previous_ims_action,
					"pending_upload": in_ims and _pending_upload(r),
					# why an upload left it waiting: the portal's error for it in the last answer that named it
					"portal_error": refused.get((r.supplier_gstin, r.bill_no)) if in_ims and _pending_upload(r) else None,
					"is_pending_action_allowed": bool(r.is_pending_action_allowed),
					"link_doctype": r.link_doctype or None, "link_name": r.link_name or None,
					"match_status": r.match_status or None,
					"bill_status": bill.get("ai_itc_status") or None, "claimed_in": bill.get("ai_itc_claimed_in"),
					"accept_ok": in_ims and r.name not in refusals, "why": refusals.get(r.name),
					# the return an action on it counts for (ims_period); carried over: Pending past a filed return
					"ims_period": ims_period(gstin, r) if in_ims else None,
					"carried_over": in_ims and carried_over(gstin, r),
				}
			)  # fmt: skip
	return result


def rows(
	gstin: str,
	view: str = "all",
	period: str | None = None,
	from_period: str | None = None,
	to_period: str | None = None,
) -> dict:
	"""IMS documents of the GSTIN, with counts per view and whether the GSTIN has a portal session (upload and download
	need one). Of the period asked for, when one is: a GSTR-3B period (its months), else a range of months. Each
	document is of one month, its GSTR-2B period once in a GSTR-2B, else its supplier's return period
	(compare.portal_period, as Home and Compare). outside: per view, the documents the period leaves out (all zero with
	no period): a decision due in another month is said, not just missing from the list."""
	if view not in VIEWS:
		frappe.throw(_("{0} is not an IMS view.").format(view))
	found = frappe.get_all(
		INWARD,
		filters={"company_gstin": gstin, "is_downloaded_from_ims": 1},
		fields=LOAD,
		order_by="bill_date desc, name",
	)
	every = _rows(gstin, found)
	inside = _inside(gstin, period, from_period, to_period)
	result = [row for row in every if inside(row["month"])] if inside else every
	counts = {v: sum(1 for row in result if _view(row, v)) for v in VIEWS}
	return {
		"rows": [row for row in result if _view(row, view)],
		"counts": counts,
		"outside": {v: sum(1 for row in every if _view(row, v)) - counts[v] for v in VIEWS},
		"session_valid": pull.session_valid(gstin),
	}


def others(gstin: str, names=()) -> list[dict]:
	"""Rows (as rows's) of the GSTIN's supplier documents that are not in IMS: those of a GSTR-2B with no bill (imports,
	ISD and the like: Claims's Portal only rows marked not in IMS), and the ones named (the documents of bills)."""
	found = frappe.get_all(
		INWARD,
		filters={"company_gstin": gstin, "is_downloaded_from_ims": 0},
		or_filters={"link_name": ["in", ["", None]], "name": ["in", list(names) or [""]]},
		fields=LOAD,
		order_by="bill_date desc, name",
	)
	# a document with no bill counts only once a GSTR-2B carries it (GSTR-2A alone is no ground for a claim)
	return _rows(gstin, [r for r in found if r.link_name or r.is_downloaded_from_2b])


def _bill_status(found) -> dict[tuple, dict]:
	by_doctype = {}
	for r in found:
		if r.link_doctype in gst.DOCTYPES and r.link_name:
			by_doctype.setdefault(r.link_doctype, set()).add(r.link_name)
	status = {}
	for doctype, names in by_doctype.items():
		for bill in frappe.get_all(
			doctype,
			filters={"name": ["in", list(names)]},
			fields=["name", "ai_itc_status", "ai_itc_claimed_in"],
		):
			status[(doctype, bill.name)] = bill
	return status


def ims_period(gstin: str, row) -> str:
	"""The GSTR-3B period an IMS action on the document counts for (a quarter end for a quarterly filer): its
	GSTR-2B period; a document in no GSTR-2B yet goes into the next one, the open period's, whatever its
	supplier's return period.

	A document Pending on the portal whose GSTR-2B period's GSTR-3B is filed counts for the next return not filed
	(carried_over): the portal keeps a Pending record in IMS after the return, and accepted later it comes in the next
	GSTR-2B once that is computed again (owner 2026-12-19: such a document could never be accepted). Accepted, Rejected
	and No Action records of that GSTR-2B left IMS with the return: they keep its period, and an action stays refused.
	row: needs return_period_2b and previous_ims_action."""
	period = row.get("return_period_2b")
	if not periods.is_valid(period):
		return periods.return_period(gstin, periods.latest_open_period())
	period = periods.return_period(gstin, period)
	if carried_over(gstin, row, period):
		return _next_open(gstin, period)
	return period


def carried_over(gstin: str, row, period: str | None = None) -> bool:
	"""A document Pending on the portal past its GSTR-2B period's filed GSTR-3B (ims_period)."""
	period = period or row.get("return_period_2b")
	return (
		row.get("previous_ims_action") == "Pending"
		and periods.is_valid(period)
		and periods.is_filed(gstin, periods.return_period(gstin, period))
	)


def _next_open(gstin: str, period: str) -> str:
	"""The first return after period whose GSTR-3B is not filed; at most the current month's."""
	last = periods.return_period(gstin, periods.latest_open_period())
	while periods.key(period) < periods.key(last):
		period = periods.return_period(gstin, periods.shift(period, 1))
		if not periods.is_filed(gstin, period):
			return period
	return last


def _refusals(gstin: str, rows, action: str) -> dict[str, str]:
	"""ims_guard.ims_refusals for the documents, each with its own IMS period (a filed one refuses)."""
	by_period = {}
	for row in rows:
		by_period.setdefault(ims_period(gstin, row), []).append(row.name)
	refusals = {}
	for period, names in by_period.items():
		refusals.update(ims_guard.ims_refusals(names, action, period))
	return refusals


def act(gstin: str, names, action: str, expect: dict | None = None) -> dict:
	"""Set the IMS action on the GSTIN's documents. Documents the guards refuse are listed and left as they are;
	the rest go through India Compliance's update_action. Returns {"done": [names], "refused": {name: reason}}.
	expect {"ims_action", "previous_ims_action"}: a conditional write — only documents whose actions are still these
	(read with a lock, a blank previous action reading No Action) are changed; one changed meanwhile is refused and
	left as it is, so "done" is what was written."""
	if action not in ACTIONS:
		frappe.throw(_("{0} is not an IMS action.").format(action))
	names = list(dict.fromkeys(names or []))
	found = {
		r.name: r
		for r in frappe.get_all(
			INWARD,
			filters={"name": ["in", names or [""]]},
			fields=[
				"name",
				"bill_no",
				"company_gstin",
				"is_downloaded_from_ims",
				"is_pending_action_allowed",
				"return_period_2b",
				"sup_return_period",
				"previous_ims_action",
			],
		)
	}
	refused, allowed = {}, []
	for name in names:
		row = found.get(name)
		if not row:
			refused[name] = _("{0} not found.").format(name)
		elif row.company_gstin != gstin:
			refused[name] = _("{0} is a document of {1}, not {2}.").format(
				_doc(row), row.company_gstin, gstin
			)
		elif not row.is_downloaded_from_ims:
			refused[name] = _("{0} is not in IMS.").format(_doc(row))
		elif action == "Pending" and not row.is_pending_action_allowed:
			refused[name] = _("The portal does not allow Pending for {0}.").format(_doc(row))
		else:
			allowed.append(name)
	refused.update(_refusals(gstin, [found[name] for name in allowed], action))
	allowed = [name for name in allowed if name not in refused]
	if allowed and expect:
		still = _still(allowed, expect)
		for name in allowed:
			if name not in still:
				refused[name] = _("{0} changed in IMS since it was checked: left as it is.").format(_doc(found[name]))
		allowed = [name for name in allowed if name in still]
	if allowed:
		tool = frappe.get_doc("GST Invoice Management System")
		tool.company, tool.company_gstin, tool.period = gst.site_company(), gstin, None
		before = getattr(frappe.local, "ai_gst_ims_act", False)
		frappe.local.ai_gst_ims_act = True  # logged below: the guard does not log India Compliance's page action
		try:
			tool.update_action(allowed, action)
		finally:
			frappe.local.ai_gst_ims_act = before
	register.log("IMS", INWARD, allowed, refused=refused, message=_("IMS action {0}").format(action))
	return {"done": allowed, "refused": refused}


def _still(names, expect: dict) -> set[str]:
	"""The documents among names whose IMS actions are still what expect says, locked (FOR UPDATE: the latest committed
	values, held until the transaction ends), so the write that follows changes exactly these."""
	conditions = []
	for field in expect:
		if field not in ("ims_action", "previous_ims_action"):
			frappe.throw(_("{0} cannot be expected of an IMS document.").format(field))
		conditions.append(f"ifnull(nullif(`{field}`, ''), 'No Action') = %({field})s")
	return set(
		frappe.db.sql_list(
			f"select name from `tab{INWARD}` where name in %(names)s and {' and '.join(conditions)} for update",
			{"names": list(names), **expect},
		)
	)


def _session(gstin: str):
	if not pull.session_valid(gstin):
		frappe.throw(_("No valid GST portal session for {0}: log in with the OTP first.").format(gstin))


def _portal_error(gstin, response):
	"""India Compliance's OTP handler returns the portal's answer instead of raising."""
	if isinstance(response, dict) and response.get("error_type"):
		frappe.throw(
			_("The GST portal refused the call for {0} ({1}): log in with the OTP again.").format(
				gstin, response.get("error_type")
			)
		)


UPLOAD_PROCESSING = "waiting for the portal to process the last upload"
# An upload the portal has not answered (no status code) or still calls "in progress" after this many hours is closed
# as an error: India Compliance refuses every later request while one has no status, so it would block uploads for
# good. A download shows what the portal has; anything it did not take is sent again.
STALE_AFTER_HOURS = 24
# India Compliance writes what an upload sent (its Integration Request, which update_previous_ims_action reads) in a
# background job: the portal can answer before it is there. An upload or the autopilot waits for it this long, then
# closes the request without it (an IMS download brings what the portal took); a download closes it at once.
IR_WAIT_MINUTES = 15
CHECK = "upload check"  # the kind of the GST Log row of a portal answer read (details)


def upload_processing(gstin: str) -> bool:
	"""An IMS upload of the GSTIN whose answer from the portal is not read yet, or was "still processing": India
	Compliance refuses the next upload until it is processed (and so does the autopilot)."""
	return any(not r.status for r in ims_guard.ic_requests(gstin).values())


def check_uploads(gstin: str, downloading: bool = False) -> dict:
	"""Read the portal's answer to every IMS upload of the GSTIN not processed yet — India Compliance's own check, which
	only its IMS page runs and our pages replace — and apply it as India Compliance does: processed ("P"; "PE": with
	errors, the documents in error left waiting) → its update_previous_ims_action brings what the portal took here
	(previous_ims_action); error ("ER") → the request is closed, nothing changed; still processing ("IP") → left as it is,
	unless it (or a request the portal gives no answer for) is older than STALE_AFTER_HOURS: then closed as an error.
	A status read on the portal (needs a session, like a pull); done inline, not queued, so the run that reads it sees
	it. Each answer is a GST Log row ("still processing" once a request). A processed request whose record India
	Compliance has not written yet (its Integration Request) is left as it is for IR_WAIT_MINUTES, then closed without
	it; downloading (the IMS download that follows brings what the portal took) closes it at once. Returns
	{"processing": bool, "checked": [{"request_id", "request_type", "status", "error_report"}]}."""
	pending = [r for r in ims_guard.ic_requests(gstin).values() if not r.status]
	if not pending:
		return {"processing": False, "checked": []}
	_session(gstin)
	from india_compliance.gst_india.api_classes.taxpayer_returns import IMSAPI
	from india_compliance.gst_india.constants import STATUS_CODE_MAP
	from india_compliance.gst_india.doctype.gst_invoice_management_system import (
		gst_invoice_management_system as ic_ims,
	)

	api, checked = IMSAPI(gstin), []
	for request in pending:
		response = api.get_request_status(request.token) or frappe._dict()
		_portal_error(gstin, response)
		code = response.get("status_cd")
		report = response.get("error_report") or None
		if code not in ("P", "PE", "ER") and _hours_since(request.creation_time) >= STALE_AFTER_HOURS:
			code = "ER"
			report = {"note": f"no answer from the portal after {STALE_AFTER_HOURS} hours: closed so uploads go on; "
							  "download IMS to see what the portal has"}  # fmt: skip
		if code in ("P", "PE"):
			if _sent_record(request.request_id):
				ic_ims.update_previous_ims_action(request.request_id, report or {})
			elif not downloading and _hours_since(request.creation_time) * 60 < IR_WAIT_MINUTES:
				continue  # its record is still being written: read again on the next check
			else:
				report = {**(report or {}), "note": "India Compliance's record of what was sent is not there: the IMS "
							  "download brings what the portal took"}  # fmt: skip
		if code in STATUS_CODE_MAP and code != "IP":
			frappe.db.set_value("GSTR Action", request.name, "status", STATUS_CODE_MAP[code])
		_log_check(gstin, request, code, report, STATUS_CODE_MAP)
		checked.append({"request_id": request.request_id, "request_type": request.request_type, "status": code,
						"error_report": report})  # fmt: skip
	return {"processing": upload_processing(gstin), "checked": checked}


def _sent_record(request_id) -> bool:
	"""India Compliance's record of what an upload sent (an Integration Request written by a background job)."""
	return bool(request_id) and bool(frappe.db.exists("Integration Request", {"request_id": request_id}))


def _hours_since(when) -> float:
	if not when:
		return 0.0
	return (now_datetime() - get_datetime(when)).total_seconds() / 3600


PORTAL_ERRORS_READ = 50  # the GSTIN's latest answers with errors read for the documents' errors


def _portal_errors(gstin: str) -> dict[tuple, str]:
	"""{(supplier GSTIN, document number): the portal's error} from the GSTIN's latest upload answers with errors
	(GST Log, kind CHECK): the latest answer naming a document wins."""
	found = {}
	for row in frappe.get_all(
		LOG, {"action": "IMS", "result": "Failed", "message": ["like", f"{gstin}: IMS upload %"]},
		["details"], order_by="creation desc", limit=PORTAL_ERRORS_READ,
	):  # fmt: skip
		details = frappe.parse_json(row.details or "{}") or {}
		if details.get("kind") != CHECK:
			continue
		for suppliers in (details.get("error_report") or {}).values():
			for supplier in suppliers if isinstance(suppliers, list) else ():
				text = " ".join(filter(None, (supplier.get("error_cd"), supplier.get("error_msg")))) or "refused"
				for item in supplier.get("inv") or supplier.get("nt") or []:
					number = item.get("inum") or item.get("ntnum") or item.get("nt_num")
					found.setdefault((supplier.get("stin") or supplier.get("ctin"), number), text)
	return found


def _log_check(gstin, request, code, report, names):
	"""One GST Log row of a portal answer (the autopilot's when it reads it, a person's on the IMS page): processed,
	error with its report, or still processing (once a request)."""
	what = f"IMS upload {request.request_id} ({request.request_type}, sent {request.creation_time})"
	if code in ("P", "PE", "ER"):
		text = f"{what} {names[code].lower()} by the portal"
		if report:
			text += f": {frappe.as_json(report, indent=None)}"
	else:
		text = f"the portal is still processing {what}"
	message = f"{gstin}: {text}"[:5000]
	if code not in ("P", "PE", "ER") and frappe.db.exists(LOG, {"action": "IMS", "message": message}):
		return
	from accounts_intelligence.gst import cache

	cache.bump([gstin])
	frappe.get_doc(
		{
			"doctype": LOG, "action": "IMS", "result": "Failed" if code in ("PE", "ER") else "Done",
			"reference_doctype": INWARD, "user": frappe.session.user, "documents": "[]", "document_count": 0,
			"message": message, "source": "Autopilot" if register.by_autopilot() else None,
			"details": frappe.as_json({"kind": CHECK, "gstin": gstin, "request_id": request.request_id,
									   "request_type": request.request_type, "status": code, "error_report": report},
									  indent=None),
		}
	).insert(ignore_permissions=True)  # fmt: skip


# India Compliance refuses a request while the last one has no answer from the portal: its own IMS page reads the
# save's answer before it sends the reset (owner 2026-12-19, "There is a save request in progress"). Seconds between
# reads of that answer, about ten in all, before the resets are left for the next upload.
SAVE_ANSWER_WAITS = (2, 3, 5)


def upload(gstin: str) -> dict:
	"""Send the GSTIN's waiting IMS actions to the portal (India Compliance's save, then reset for No Action),
	through the guards — after reading the portal's answer to the last upload (check_uploads): nothing is sent while it
	is still being processed. The reset goes once the portal has processed the save (read again for about ten
	seconds); while it has not, the resets wait for the next upload. What the portal took is committed at once, so a
	refusal after it never loses its record. Nothing is sent without a session. Returns {"message", "requests": India
	Compliance's request ids of what was sent, "processing": bool (nothing sent: the last upload is still being
	processed), "left": resets not sent yet}."""
	_session(gstin)
	if check_uploads(gstin)["processing"]:
		return {
			"message": _(
				"The portal is still processing the last upload of {0}: nothing is sent until it has. Try again in a "
				"few minutes."
			).format(gstin),
			"requests": [], "processing": True,
		}  # fmt: skip
	from india_compliance.gst_india.doctype.gst_invoice_management_system import InwardSupply

	saves, resets = InwardSupply().get_for_save(gstin), InwardSupply().get_for_reset(gstin)
	if not saves and not resets:
		return {"message": _("Nothing to upload: no IMS action of {0} is waiting.").format(gstin), "requests": [],
				"processing": False}  # fmt: skip
	before = ims_guard.ic_requests(gstin)
	sent = left = 0  # each call the portal took is logged by the guard, naming what it sent
	if saves:
		_portal_error(gstin, ims_guard.save_invoices(gstin))
		sent += len(saves)
		frappe.db.commit()  # nosemgrep: the portal has it; its record must outlive a refusal below
		for wait in SAVE_ANSWER_WAITS:
			if not resets or not upload_processing(gstin):
				break
			time.sleep(wait)
			check_uploads(gstin)
	if resets and upload_processing(gstin):
		left = len(resets)
	elif resets:
		_portal_error(gstin, ims_guard.reset_invoices(gstin))
		sent += len(resets)
	message = _(
		"{0} IMS action(s) of {1} sent to the portal. Download IMS in a few minutes to confirm, then regenerate GSTR-2B."
	).format(sent, gstin)
	if left:
		message += " " + _(
			"{0} reset(s) to No Action wait: the portal is still processing the decisions just sent and takes nothing "
			"else until it has. Upload again in a few minutes."
		).format(left)
	return {
		"message": message,
		"requests": [r.request_id for key, r in ims_guard.ic_requests(gstin).items() if key not in before],
		"processing": False,
		"left": left,
	}


def download(gstin: str) -> dict:
	"""Download the GSTIN's IMS documents now and match them to bills (India Compliance's reconciler), after reading
	the portal's answer to the last upload (check_uploads)."""
	_session(gstin)
	check_uploads(gstin, downloading=True)
	pull._download_ims(gstin)
	pull._reconcile_ims(gst.site_company(), gstin)
	register.log("Pull", None, [], message=f"{gstin}: IMS downloaded and matched")
	from accounts_intelligence.gst import autopilot

	autopilot.after_download(gstin)
	return {"message": _("IMS of {0} downloaded and matched to bills.").format(gstin)}


# Matching ------------------------------------------------------------------------------------------------
def _inward(name: str):
	row = frappe.db.get_value(
		INWARD,
		name,
		["name", "company_gstin", "supplier_gstin", "bill_no", "bill_date", "doc_type", "classification",
		 "link_doctype", "link_name", "igst", "cgst", "sgst", "cess"],
		as_dict=True,
	)  # fmt: skip
	if not row:
		frappe.throw(_("Supplier document {0} not found.").format(name))
	return row


def _clean(bill_no, date) -> str:
	"""India Compliance's own bill-number cleaning (financial year, separators, leading zeros), any case."""
	from india_compliance.gst_india.doctype.purchase_reconciliation_tool import BaseUtil

	if not bill_no:
		return ""
	fy = BaseUtil.get_fy(getdate(date)) if date else None
	cleaned = BaseUtil.get_cleaner_bill_no(bill_no, fy) if fy else " ".join(bill_no.split())
	return cleaned.upper()


def _unlinked(doctype, inward) -> list[str]:
	"""Submitted bills of the company with the document's GSTINs that no supplier document is linked to."""
	if doctype == "Bill of Entry":
		match, values = "", {}
	else:
		match = "and bill.supplier_gstin = %(supplier)s and ifnull(bill.is_return, 0) = %(is_return)s"
		values = {"supplier": inward.supplier_gstin, "is_return": int(inward.doc_type == "Credit Note")}
	return frappe.db.sql_list(
		f"""
		select bill.name from `tab{doctype}` bill
		where bill.docstatus = 1 and bill.company = %(company)s and bill.company_gstin = %(gstin)s {match}
			and not exists (
				select 1 from `tabGST Inward Supply` gis
				where gis.link_doctype = %(doctype)s and gis.link_name = bill.name
			)
		""",
		{"company": gst.site_company(), "gstin": inward.company_gstin, "doctype": doctype, **values},
	)


def candidates(inward_name: str) -> list[dict]:
	"""Bills the supplier document may belong to, best first (at most 10). Score: bill number equal after
	India Compliance's cleaning +2, each tax head within the tolerance +1, invoice dates within 7 days +1."""
	inward = _inward(inward_name)
	doctype = "Bill of Entry" if inward.classification in IMPORT_CLASSES else "Purchase Invoice"
	portal = red.signed(inward)
	wanted = _clean(inward.bill_no, inward.bill_date)
	tolerance = gst.tolerance()
	found = []
	for bill in bills.load(doctype, _unlinked(doctype, inward)).values():
		bill_no = bill.get("bill_no") or bill.get("bill_of_entry_no")
		date = periods.invoice_date(bill)
		same_no = bool(wanted) and _clean(bill_no, date) == wanted
		equal = [h for h in HEADS if abs(flt(bill.tax.get(h)) - portal[h]) < tolerance]
		days = abs(date_diff(date, inward.bill_date)) if inward.bill_date else None
		near = days is not None and days <= 7
		why = [f"bill no {bill_no} {'matches' if same_no else 'differs'}"]
		why.append(
			"tax equal in every head"
			if len(equal) == len(HEADS)
			else "tax differs in " + ", ".join(red.HEAD_LABEL[h] for h in HEADS if h not in equal)
		)
		why.append(f"dates {days} day(s) apart" if days is not None else "no document date")
		found.append(
			{
				"doctype": doctype, "name": bill.name,
				"supplier": bill.get("supplier_name") or bill.get("supplier"), "bill_no": bill_no,
				"bill_date": str(date), **{h: flt(bill.tax.get(h), 2) for h in HEADS},
				"score": 2 * same_no + len(equal) + near, "why": "; ".join(why).capitalize() + ".",
				"_days": days if days is not None else 10**6,
			}
		)  # fmt: skip
	found.sort(key=lambda r: (-r["score"], r["_days"], r["name"]))
	for row in found:
		row.pop("_days")
	return found[:10]


def _tool():
	"""India Compliance's Purchase Reconciliation Tool, behind the round-1 link guard (GuardedPRT)."""
	return frappe.get_doc("Purchase Reconciliation Tool")


def link(inward_name: str, doctype: str, name: str) -> dict:
	"""Link the supplier document to the bill (India Compliance's manual match)."""
	inward = _inward(inward_name)
	if doctype not in gst.DOCTYPES:
		frappe.throw(_("{0} is not a bill the GST claim register covers.").format(doctype))
	bill = frappe.db.get_value(doctype, name, ["name", "company", "company_gstin", "docstatus"], as_dict=True)
	if not bill or bill.docstatus != 1:
		frappe.throw(_("{0} {1} is not a submitted bill.").format(doctype, name))
	if bill.company != gst.site_company() or bill.company_gstin != inward.company_gstin:
		frappe.throw(
			_("{0} is a bill of {1}; {2} is a document of {3}.").format(
				name, bill.company_gstin, _doc(inward), inward.company_gstin
			)
		)
	_tool().link_documents(name, inward.name, doctype)
	register.log(
		"IMS", doctype, [name], message=f"Linked to supplier document {_doc(inward)} ({inward.name})"
	)
	return {"message": _("{0} is linked to {1}.").format(_doc(inward), name)}


def unlink(inward_name: str) -> dict:
	"""Unlink the supplier document from its bill and keep it out of automatic matching (India Compliance's
	"Unlinked"), so the next reconciliation does not link it again."""
	inward = _inward(inward_name)
	if not inward.link_name:
		frappe.throw(_("{0} is not linked to a bill.").format(_doc(inward)))
	row = {
		"inward_supply_name": inward.name,
		"purchase_invoice_name": inward.link_name,
		"purchase_doctype": inward.link_doctype,
	}
	_tool().unlink_documents([row], exclude_from_reconciliation=True)
	register.log(
		"IMS",
		inward.link_doctype,
		[inward.link_name],
		message=f"Unlinked from supplier document {_doc(inward)} ({inward.name})",
	)
	return {"message": _("{0} is unlinked from {1}.").format(_doc(inward), inward.link_name)}
