"""The claim flow of one GSTIN and GSTR-3B period on one screen (owner, 2026-12-17: "IMS, accept, then 2B, then 3B",
with our own steps in it: match and unmatch, claim and unclaim).

Every supply the period's claim depends on (a bill, its supplier document, or both) is one item, at exactly one stage:

  match    a bill with no supplier document, or a supplier document with no bill
  decide   linked, and the document is not accepted in IMS (chain step 2)
  upload   accepted here; the portal does not have the decision yet (chain step 3)
  gstr2b   on the portal; no downloaded GSTR-2B carries it with ITC available for the period yet (chain step 4)
  claim    passes every step: ready to claim in the period, or missed in a filed return and claimed late in it
  gstr3b   claimed in the period: in Table 4 of its GSTR-3B

and two more that are no work of the period: held (unclaimed for a reason no step names, such as a defer reason) and
elsewhere (ready for another return, or missed in a filed one whose late claim goes into another).

Nothing is worked out here that another page does not already say. The bills are the Claims page's (views.claims):
every unclaimed bill the register controls posted up to the period, at the stage of the first chain step it does not
pass, and the bills claimed in the period. The documents are the IMS page's (ims.rows), and the GSTR-2B documents not
in IMS with no bill (Claims, Portal only): each of one month (compare.portal_period), from the start period to the
period. Work left from an earlier month stays in the flow until it is done: it is not hidden under its own month.
"""

from collections import Counter

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, close, ims, missing, periods, tieout

INWARD = ims.INWARD
HEADS = bills.HEADS
STAGES = ("match", "decide", "upload", "gstr2b", "claim", "gstr3b")
HELD, ELSEWHERE = "held", "elsewhere"
# the stage of an unclaimed bill that is not ready: the first chain step (chain.steps) it does not pass
BY_STEP = {1: "match", 2: "decide", 3: "upload", 4: "gstr2b"}


def default_period(gstin: str) -> str:
	"""The first GSTR-3B period from the start period that is not filed: the return to work on. The open period when
	every earlier one is filed."""
	choices = close.selectable(gstin)
	for period in reversed(choices):
		if not periods.is_filed(gstin, period):
			return period
	return choices[0] if choices else periods.return_period(gstin, periods.latest_open_period())


def _period(gstin: str, asked) -> tuple[str, str | None, list[str]]:
	"""(the period answered for, the period asked for when it is not that one, the periods to choose from). A month in
	a quarterly filer's quarter means the quarter. A period before the start period or after the open one has no
	return here: the nearest one is answered for, and the answer says which was asked."""
	choices = close.selectable(gstin)
	if not periods.is_valid(asked):
		return default_period(gstin), None, choices
	period = periods.return_period(gstin, asked)
	if choices and period not in choices:
		nearest = choices[-1] if periods.key(period) < periods.key(choices[-1]) else choices[0]
		return nearest, asked, choices
	return period, None, choices


def _bill_stage(row, period: str) -> tuple[str, bool, str | None]:
	"""(stage, claimed late, what is left to do) of an unclaimed bill, as Month close counts its claims step: ready is
	ready for this period; missed is a bill whose late claim goes into this period."""
	ready_for = row["ready_for"]
	if not ready_for:
		reason = row["why"] or (f"Deferred: {row['defer_reason']}." if row["defer_reason"] else "Not ready to claim.")
		return BY_STEP.get(row["step"], HELD), False, reason
	if row["ready_kind"] == "filed":
		if row["late_ok"] and row["late_period"] == period:
			return "claim", True, f"Missed in GSTR-3B {ready_for}, which is filed: claim it late in {period}."
		if row["late_ok"]:
			return ELSEWHERE, True, (
				f"Missed in GSTR-3B {ready_for}, which is filed: its late claim goes into {row['late_period']}."
			)
		return ELSEWHERE, False, row["late_why"] or f"Missed in GSTR-3B {ready_for}, which is filed."
	if ready_for == period:
		return "claim", False, f"Ready to claim in GSTR-3B {period}."
	return ELSEWHERE, False, f"Ready to claim in GSTR-3B {ready_for}, not in {period}."


def _doc_stage(doc) -> tuple[str, str] | None:
	"""(stage, what is left to do) of a supplier document that is no bill's item here: one with no bill, or one whose
	bill is outside the lists (claimed in another return, not claimable, posted before the start period or after the
	period). None when nothing is left to do on it."""
	if not doc["link_name"]:
		return "match", "No bill is linked to this document: link its bill, or book the bill first."
	if not doc["in_ims"]:
		return None
	if doc["pending_upload"]:
		return "upload", (
			f"{doc['ims_action'] or 'No Action'} here, {doc['previous_ims_action'] or 'No Action'} on the portal: "
			"upload the decisions."
		)
	if doc.get("bill_status") == gst.STATUS_CLAIMED:
		# its bill is claimed in another return: no claim of the period depends on a decision on it (No Action is taken
		# as accepted when GSTR-2B is generated), owner 2026-12-19
		return None
	if doc["ims_action"] in ("No Action", "Pending"):
		return "decide", f"{doc['ims_action']} in IMS: accept it, or reject it if its bill is wrong."
	return None


def _item(stage: str, bill, doc, why, late: bool = False) -> dict:
	source = bill or doc
	if stage == "upload" and doc and doc.get("portal_error"):
		why = f"{why} The portal refused the last upload of it: {doc['portal_error']}"
	if stage == "decide" and doc and doc.get("carried_over") and doc.get("accept_ok"):
		why = (
			f"{why} Accept in IMS now: it will come in the GSTR-2B of {doc['ims_period']} after the 2B is recomputed; "
			f"claim it in that GSTR-3B."
		)
	return {
		"key": f"{bill['doctype']}|{bill['name']}" if bill else f"{INWARD}|{doc['name']}",
		"stage": stage,
		"bill": bill,
		"doc": doc,
		"why": why,
		"late": late,
		# the bill's ITC; for a document with no bill here, its tax (a credit note negative)
		"tax": flt(sum(flt(source.get(h)) for h in HEADS), 2),
	}


def _gstr2b(gstin: str, months) -> list[dict]:
	"""Per month of the period: its GSTR-2B downloaded, downloaded with no data, missing (out since the 14th of the next
	month, as the missing-data item D1 reads it) or not due yet; when it comes, and when it was downloaded."""
	logs = {}
	for log in frappe.get_all(
		"GSTR Import Log",
		filters={"gstin": gstin, "return_type": "GSTR2b", "return_period": ["in", list(months)]},
		fields=["return_period", "data_not_found", "last_updated_on", "modified", "request_id"],
	):
		# a log with a request id waits for the portal's file: not downloaded yet (compare.gstr2b_state)
		if not log.request_id:
			logs[log.return_period] = log
	today, result = getdate(), []
	for month in months:
		log, comes = logs.get(month), missing._following(month, 14)
		if log:
			state = "no data" if log.data_not_found else "downloaded"
		else:
			state = "missing" if today > comes else "not due"
		result.append(
			{
				"month": month,
				"state": state,
				"comes": str(comes),
				"downloaded_on": str(log.last_updated_on or log.modified) if log else None,
			}
		)
	return result


def _gstr3b(gstin: str, period: str) -> dict:
	filed, due_on = periods.is_filed(gstin, period), close.due_date(gstin, period)
	return {
		"filed": filed,
		"locked": chain.is_locked(gstin, period),
		"due": str(due_on),
		"overdue": not filed and getdate() > due_on,
	}


def flow(gstin: str, period: str | None = None) -> dict:
	"""The claim flow of the GSTIN's GSTR-3B period (the module docstring): the stages with their counts and amounts,
	every item with its stage, and the state of the period's GSTR-2B and GSTR-3B. No period asked: the first return
	not filed (default_period)."""
	from accounts_intelligence.gst import cache

	with periods.cached():
		period, asked, choices = _period(gstin, period)
		months = tieout.months(gstin, period)
		end, start = periods.key(period), periods.key(gst.start_period())
		in_scope = lambda month: periods.is_valid(month) and start <= periods.key(month) <= end  # noqa: E731

		unclaimed = [
			row
			for row in cache.claims("Unclaimed", gstin)["rows"]
			if periods.key(periods.period_of(row["posting_date"])) <= end
		]
		claimed = cache.claims("Claimed", gstin, period, period)["rows"]

		found = ims.rows(gstin)
		docs = {row["name"]: row for row in found["rows"]}
		linked = {row["document"] for row in (*unclaimed, *claimed) if row["document"]}
		for row in ims.others(gstin, linked - set(docs)):
			docs[row["name"]] = row

		items, used = [], set()
		for row in unclaimed:
			stage, late, why = _bill_stage(row, period)
			items.append(_item(stage, row, docs.get(row["document"]), why, late))
			used.add(row["document"])
		for row in claimed:
			items.append(_item("gstr3b", row, docs.get(row["document"]), f"Claimed in GSTR-3B {period}."))
			used.add(row["document"])
		for doc in docs.values():
			if doc["name"] in used or not in_scope(doc["month"]):
				continue
			placed = _doc_stage(doc)
			if placed:
				items.append(_item(placed[0], None, doc, placed[1]))

		stages = []
		for key in STAGES:
			own = [i for i in items if i["stage"] == key]
			stages.append({"key": key, "count": len(own), "tax": flt(sum(i["tax"] for i in own), 2)})
		where = Counter()
		for i in items:
			if i["stage"] != ELSEWHERE:
				continue
			bill = i["bill"]
			if bill["ready_kind"] != "filed":
				where[(bill["ready_for"], "ready")] += 1
			elif bill["late_ok"]:
				where[(bill["late_period"], "late")] += 1
			else:
				where[(bill["ready_for"], "missed")] += 1
		return {
			"gstin": gstin,
			"period": period,
			"asked": asked,
			"months": months,
			"quarterly": periods.is_quarterly(gstin, period),
			"periods": choices,
			"session_valid": found["session_valid"],
			"gstr2b": _gstr2b(gstin, months),
			"gstr3b": _gstr3b(gstin, period),
			"stages": stages,
			"held": sum(1 for i in items if i["stage"] == HELD),
			"elsewhere": [
				{"period": p, "kind": kind, "count": count}
				for (p, kind), count in sorted(where.items(), key=lambda entry: (periods.key(entry[0][0]), entry[0][1]))
			],
			"items": items,
		}
