"""Month close (spec round 2, section 6): the steps of one GSTIN's GSTR-3B period, in order, each with its state
(done / todo / blocked / missing / na), a count, what it is about, and a link to the page that does it; and the
next actions across every period of every GSTIN, most urgent first.

STEPS is a registry of functions (ctx) -> step | None, listed in step-number order; later milestones append
theirs (reversals in 6; every 3B table in 7). A step that returns None is not listed. Steps:
	1 Portal session and downloads   missing-data items of the GSTIN for the period (or the GSTIN as a whole)
	2 Sales documents ready          e-invoice, e-way bill and HSN issues (E1–E5, H1–H3) of the period
	3 GSTR-1                         the GSTR-1 period's state: Ties done, Differs blocked, Filed – no data
	                                 missing, Due / Overdue / not compared yet to do, Not due n/a
	4 Purchases matched              IMS documents with no bill, bills with no supplier document, GSTR-2B
	                                 documents not in IMS with no bill; each kind links to where it is worked on
	5 IMS decided and uploaded       documents to decide (No Action / Pending on a bill), actions to upload
	6 Claims                         bills ready to claim, bills missed in a filed return to claim late (in the
	                                 period they are claimed late in, not in the filed one)
	7 GSTR-3B filed                  done once India Compliance shows it filed, else its due date
	8 Tie-out                        Tied / Explained done; Gap blocked; filed figures missing
A quarterly filer's periods are quarter ends only: a mid-quarter month means its quarter. Every step has links:
more pages its work is on, each {label, page, params}, next to its main link. A link to a Claims tab carries the
range (from, to) that shows the period's bills only.
"""

import calendar
import json

import frappe
from frappe import _
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, ims, missing, periods, red, tieout, views

DONE, TODO, BLOCKED, MISSING, NA = "done", "todo", "blocked", "missing", "na"
URGENCY = {MISSING: 0, BLOCKED: 1, TODO: 2}
NEEDS_DOCUMENT = frozenset({bills.RD_B2B}) | chain.TWO_B_CLASSES
# GSTR-3B of a quarterly filer is due on the 22nd in these states (category X, Notification 76/2020) and on the
# 24th elsewhere: Chhattisgarh, Madhya Pradesh, Gujarat, Dadra and Nagar Haveli and Daman and Diu, Maharashtra,
# Karnataka, Goa, Lakshadweep, Kerala, Tamil Nadu, Puducherry, Andaman and Nicobar Islands, Telangana, Andhra
# Pradesh.
CATEGORY_X = frozenset(
	{"22", "23", "24", "25", "26", "27", "29", "30", "31", "32", "33", "34", "35", "36", "37"}
)


def _step(ctx, key, number, title, state, count, detail, page, **params) -> dict:
	return {
		"key": key,
		"number": number,
		"title": title,
		"state": state,
		"count": count,
		"detail": detail,
		"link": {"page": page, "params": {"gstin": ctx.gstin, "period": ctx.period, **params}},
		"links": [],
	}


def _plural(count, word) -> str:
	return f"{count} {word}{'' if count == 1 else 's'}"


def month_label(period: str) -> str:
	"""Dec 2026 for 122026."""
	return f"{calendar.month_abbr[int(period[:2])]} {period[2:]}"


def _span(found: list[str]) -> str:
	"""The first and last of periods (oldest first): Apr 2026 – Dec 2026, or one period."""
	first, last = month_label(found[0]), month_label(found[-1])
	return first if first == last else f"{first} – {last}"


def portal_step(ctx):
	items = [i for i in ctx.missing if i["period"] is None or i["period"] in ctx.months]
	if not items:
		return _step(ctx, "portal", 1, _("Portal session and downloads"), DONE, 0,
					 _("GSTR-2B, IMS and the filing status are in."), "portal")  # fmt: skip
	detail = " ".join(i["message"] for i in items[:3])
	if len(items) > 3:
		detail += f" And {len(items) - 3} more."
	return _step(ctx, "portal", 1, _("Portal session and downloads"), MISSING, len(items), detail, "portal")


def matched_step(ctx):
	"""Each kind counted as the page it is worked on counts it: IMS documents with no bill (IMS view unmatched),
	bills with no supplier document (Claims, Stuck at step 1), documents only in GSTR-2B with no bill, such as
	imports and ISD (Claims, Portal only). The main link is the largest count's; the others are in links."""
	in_ims = [
		r
		for r in ctx.ims
		if not r["link_name"]
		and (r["return_period_2b"] in ctx.months or r["sup_return_period"] in ctx.months)
	]
	bills_alone = [
		r
		for r in ctx.unclaimed
		if not r["document"]
		and r["cls"] in NEEDS_DOCUMENT
		and periods.period_of(r["posting_date"]) in ctx.months
	]
	only_2b = [d for d in ctx.only_2b if d["month"] in ctx.months]
	# the Claims tabs show the bills posted, and the documents of, the period's months only; no step filter on
	# Stuck (a bill of an import with no document is stuck at step 4)
	months = {"from": ctx.months[0], "to": ctx.period}
	kinds = [
		(len(in_ims), _plural(len(in_ims), "IMS document") + " with no bill", "ims", {"view": "unmatched"}),
		(len(bills_alone), _plural(len(bills_alone), "bill") + " with no supplier document", "claims",
		 {"tab": "stuck", **months}),
		(len(only_2b), _plural(len(only_2b), "GSTR-2B document") + " not in IMS with no bill", "claims",
		 {"tab": "portal", **months}),
	]  # fmt: skip
	count = sum(k[0] for k in kinds)
	detail = (
		"; ".join(k[1] for k in kinds) + "."
		if count
		else "Every bill and supplier document of the period is matched."
	)
	main = max(kinds, key=lambda k: k[0])  # the first of equal counts: IMS when nothing is left
	step = _step(ctx, "matched", 4, _("Purchases matched"), TODO if count else DONE, count, detail, main[2],
				 **main[3])  # fmt: skip
	own = {"gstin": ctx.gstin, "period": ctx.period}
	step["links"] = [
		{"label": kind[1], "page": kind[2], "params": {**own, **kind[3]}}
		for kind in kinds
		if kind[0] and kind is not main
	]
	return step


def ims_step(ctx):
	rows = [r for r in ctx.ims if r["return_period_2b"] in ctx.months or r["sup_return_period"] in ctx.months]
	decide = [r for r in rows if r["ims_action"] in ("No Action", "Pending") and r["link_name"]]
	upload = [r for r in rows if r["pending_upload"]]
	count = len(decide) + len(upload)
	detail = (
		f"{_plural(len(decide), 'document')} to decide; {_plural(len(upload), 'action')} to upload."
		if count
		else "Every IMS document on a bill is decided and uploaded."
	)
	return _step(ctx, "ims", 5, _("IMS decided and uploaded"), TODO if count else DONE, count, detail, "ims",
				 view="decide" if decide or not upload else "upload")  # fmt: skip


def claims_step(ctx):
	"""Bills ready for the period, and bills missed in a filed return whose late claim goes into the period. A
	missed bill counts only there, never in the filed period too: one count everywhere."""
	ready = [r for r in ctx.unclaimed if r["ready_kind"] == "open" and r["ready_for"] == ctx.period]
	missed = [
		r
		for r in ctx.unclaimed
		if r["ready_kind"] == "filed" and r["late_ok"] and r["late_period"] == ctx.period
	]
	count = len(ready) + len(missed)
	if not count:
		detail = "Every bill ready for the period is claimed."
	else:
		detail = (
			f"{_plural(len(ready), 'bill')} ready to claim; "
			f"{_plural(len(missed), 'bill')} missed in a filed return to claim late."
		)
	# the tab's range: bills posted up to the period (a bill ready for it may be posted earlier); the page narrows
	# Ready and Missed to the period itself
	return _step(ctx, "claims", 6, _("Claims"), TODO if count else DONE, count, detail, "claims",
				 tab="ready" if ready or not missed else "missed", to=ctx.period)  # fmt: skip


def due_date(gstin: str, period: str):
	"""GSTR-3B due date: the 20th of the next month; a quarterly filer's the 22nd (category X) or 24th."""
	day = 20
	if periods.is_quarterly(gstin, period):
		day = 22 if gstin[:2] in CATEGORY_X else 24
	return missing._following(period, day)


def filed_step(ctx):
	if ctx.filed:
		when = periods.filing_date(ctx.gstin, ctx.period)
		detail = f"Filed{' on ' + when.strftime('%d %b %Y') if when else ''}."
		return _step(ctx, "filed", 7, _("GSTR-3B filed"), DONE, 0, detail, "periods")
	due = due_date(ctx.gstin, ctx.period)
	detail = f"Due {due.strftime('%d %b %Y')}." + (" Overdue." if getdate() > due else "")
	return _step(ctx, "filed", 7, _("GSTR-3B filed"), TODO, 1, detail, "periods")


def tieout_step(ctx):
	title = _("Tie-out")
	if not ctx.filed:
		return _step(ctx, "tieout", 8, title, NA, 0, "Ties out once GSTR-3B is filed.", "periods")
	record = ctx.record
	status = record.status if record else "Awaiting filed data"
	if status == "Tied":
		return _step(
			ctx, "tieout", 8, title, DONE, 0, "Filed net ITC ties with the register; locked.", "periods"
		)
	if status == "Explained":
		detail = f"Gap explained: {record.explanation or ''}".rstrip(": ") + "; locked."
		return _step(ctx, "tieout", 8, title, DONE, 0, detail, "periods")
	if status == "Gap":
		diff = json.loads(record.difference or "{}")
		heads = ", ".join(
			f"{red.HEAD_LABEL[h]} {flt(diff.get(h)):.2f}" for h in bills.HEADS if flt(diff.get(h))
		)
		gross = sum(abs(flt(diff.get(h))) for h in bills.HEADS)
		detail = (
			f"Net ITC filed differs from the register: {heads} (gross {gross:.2f}). Correct the register or "
			"explain the gap."
		)
		return _step(ctx, "tieout", 8, title, BLOCKED, 1, detail, "periods")
	if status == "Reopened":
		return _step(ctx, "tieout", 8, title, TODO, 1, "Reopened: correct the register, then lock it again.",
					 "periods")  # fmt: skip
	detail = (
		"The filed return could not be read: check it or enter its Table 4 by hand."
		if status == "Unreadable"
		else "Filed figures are not downloaded: pull the filed return or enter its Table 4 by hand."
	)
	return _step(ctx, "tieout", 8, title, MISSING, 1, detail, "periods")


def sales_step(ctx):
	found = [
		i
		for i in ctx.sales
		if (i["period"] in ctx.months or i["period"] == ctx.period) and not i["explained"]
	]
	documents = sum(1 for i in found if i["code"].startswith("E"))
	hsn = len(found) - documents
	count = len(found)
	detail = (
		f"{_plural(documents, 'e-invoice or e-way bill gap')}; {_plural(hsn, 'HSN gap')}."
		if count
		else "Every sales document of the period has its IRN, e-way bill and HSN."
	)
	params = {"code": found[0]["code"]} if count and len({i["code"] for i in found}) == 1 else {}
	return _step(ctx, "sales", 2, _("Sales documents ready"), TODO if count else DONE, count, detail, "sales",
				 **params)  # fmt: skip


def gstr1_step(ctx):
	from accounts_intelligence.gst.sales import gstr1

	row = ctx.gstr1.get(ctx.period) or gstr1.row_of(ctx.gstin, ctx.period)
	status, counts = row["status"], row["counts"] or {}
	due = getdate(row["due_date"]).strftime("%d %b %Y") if row["due_date"] else None
	title = _("GSTR-1")
	if status == gstr1.TIES:
		return _step(ctx, "gstr1", 3, title, DONE, 0, "Filed GSTR-1 ties with the books.", "gstr1")
	if status == gstr1.DIFFERS:
		rows = sum(counts.values())
		diff = row["difference"] or {}
		heads = ", ".join(f"{red.HEAD_LABEL[h]} {flt(diff.get(h)):.2f}" for h in bills.HEADS if flt(diff.get(h)))
		detail = (
			f"Filed GSTR-1 differs from the books: {_plural(rows, 'row')} ({counts.get('mismatch', 0)} mismatch, "
			f"{counts.get('missing_in_gstr1', 0)} missing in GSTR-1, {counts.get('missing_in_books', 0)} missing in "
			f"books){'; ' + heads if heads else ''}."
		)
		return _step(ctx, "gstr1", 3, title, BLOCKED, rows or 1, detail, "gstr1")
	if status == gstr1.FILED_NO_DATA:
		detail = "GSTR-1 is filed but its figures are not downloaded: the books cannot be compared with it."
		return _step(ctx, "gstr1", 3, title, MISSING, 1, detail, "gstr1")
	if status == gstr1.NOT_DUE:
		return _step(ctx, "gstr1", 3, title, NA, 0, f"Not due yet: due {due}.", "gstr1")
	if status == gstr1.NOT_COMPUTED:
		return _step(ctx, "gstr1", 3, title, TODO, 1, "Not compared with the books yet: recompute it.", "gstr1")
	detail = f"Due {due}." + (" Overdue." if status == gstr1.OVERDUE else "")
	return _step(ctx, "gstr1", 3, title, TODO, 1, detail, "gstr1")


STEPS = [portal_step, matched_step, ims_step, claims_step, filed_step, tieout_step, sales_step, gstr1_step]


def selectable(gstin: str) -> list[str]:
	"""The GSTIN's GSTR-3B periods from the start period to the open one, newest first (quarter ends for a
	quarterly filer)."""
	latest = periods.return_period(gstin, periods.latest_open_period())
	found, period = [], periods.return_period(gstin, gst.start_period())
	while periods.key(period) <= periods.key(latest):
		found.append(period)
		period = periods.return_period(gstin, periods.shift(period, 1))
	return found[::-1]


def _only_2b(gstin) -> list[dict]:
	"""Supplier documents of the GSTIN in GSTR-2B but not in IMS (imports, ISD and the like) with no bill, with
	the month they belong to (the Claims tab Portal only's)."""
	found = []
	for doc in frappe.get_all(
		"GST Inward Supply",
		filters={
			"company_gstin": gstin,
			"link_name": ["in", ["", None]],
			"is_downloaded_from_2b": 1,
			"is_downloaded_from_ims": 0,
		},
		fields=["name", "return_period_2b", "sup_return_period"],
	):
		found.append({"name": doc.name, "month": doc.return_period_2b or doc.sup_return_period})
	return found


def _data(gstin: str):
	"""What every period's steps read, loaded once per GSTIN."""
	from accounts_intelligence.gst import sales
	from accounts_intelligence.gst.sales import gstr1

	return frappe._dict(
		sales=sales.checks(gstin)["rows"],
		gstr1={row["period"]: row for row in gstr1.periods_list(gstin)},
		missing=[i for i in missing.items(gstin) if i["gstin"] == gstin],
		unclaimed=views.claims("Unclaimed", gstin)["rows"],
		only_2b=_only_2b(gstin),
		ims=ims.rows(gstin)["rows"],
		records={
			r.period: r
			for r in frappe.get_all(
				tieout.DOCTYPE,
				filters={"gstin": gstin},
				fields=["period", "status", "locked", "difference", "explanation"],
			)
		},
	)


def _result(gstin: str, period: str, data) -> dict:
	ctx = frappe._dict(data)
	ctx.update(
		gstin=gstin,
		period=period,
		months=tieout.months(gstin, period),
		filed=periods.is_filed(gstin, period),
		locked=chain.is_locked(gstin, period),
		record=data.records.get(period),
	)
	steps = sorted((step for step in (fn(ctx) for fn in STEPS) if step), key=lambda step: step["number"])
	return {"gstin": gstin, "period": period, "filed": ctx.filed, "locked": ctx.locked, "steps": steps}


def steps(gstin: str, period: str) -> dict:
	"""The close steps of the GSTIN's GSTR-3B period (a mid-quarter month means its quarter)."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	with periods.cached():
		period = periods.return_period(gstin, period)
		result = _result(gstin, period, _data(gstin))
		result["quarterly"] = periods.is_quarterly(gstin, period)
		result["periods"] = selectable(gstin)
	return result


def next_actions(gstin: str | None = None) -> list[dict]:
	"""What to do next for every GSTIN: the first step not done of each period (start period to the open one),
	data missing first, then blocked, then work to do; earlier periods first within each. One step left in
	several periods of a GSTIN is one action (count: the periods, periods: which, link: the earliest's), except
	a blocked tie-out, which needs work in its own period. Missing-data items of no period (of the GSTIN as a
	whole) count once, on the GSTIN's latest open period."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	found = []
	with periods.cached():
		for g in gstins:
			data = _data(g)
			dated = frappe._dict(data, missing=[i for i in data.missing if i["period"]])
			listed = selectable(g)
			by_step = {}
			for period in reversed(listed):  # oldest first
				view = data if period == listed[0] else dated
				step = next((s for s in _result(g, period, view)["steps"] if s["state"] in URGENCY), None)
				if step:
					months = tieout.months(g, period)
					items = [i for i in view.missing if i["period"] is None or i["period"] in months]
					by_step.setdefault((step["key"], step["state"]), []).append((period, step, items))
			for (key, state), group in by_step.items():
				if len(group) == 1 or (key == "tieout" and state == BLOCKED):
					found += [
						_action(g, [period], step, step["detail"], step["count"])
						for period, step, _i in group
					]
				else:
					found.append(_collapsed(g, key, group))
	found.sort(key=lambda a: (URGENCY[a["state"]], periods.key(a["period"]), a["gstin"]))
	return found


def _action(gstin, found, step, detail, count) -> dict:
	return {
		"gstin": gstin, "period": found[0], "periods": found, "state": step["state"], "key": step["key"],
		"title": step["title"], "detail": detail, "count": count, "link": step["link"],
	}  # fmt: skip


def _collapsed(gstin, key, group) -> dict:
	"""One action for a step left in several periods (oldest first): the earliest's link; for missing data, each
	kind with its periods ("GSTR-2B not downloaded for 9 periods: Apr 2026 – Dec 2026")."""
	found = [period for period, _step, _items in group]
	first = group[0][1]
	if key == "portal":
		codes = {}
		for period, _step, items in group:
			for item in items:
				if period not in codes.setdefault(item["code"], []):
					codes[item["code"]].append(period)
		detail = "; ".join(
			f"{missing.LABELS.get(code, code)} for {_plural(len(on), 'period')}: {_span(on)}"
			for code, on in codes.items()
		)
	else:
		detail = f"{first['title']}: {_plural(len(found), 'period')} to do, {_span(found)}. {month_label(found[0])}: "
		detail += first["detail"] or ""
	detail = detail.rstrip(" :")
	return _action(gstin, found, first, detail if detail.endswith(".") else detail + ".", len(found))
