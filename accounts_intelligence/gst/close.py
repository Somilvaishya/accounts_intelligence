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
	                                 documents not in IMS with no bill, bills from a supplier GSTIN cancelled on or
	                                 before their date (A1); each kind links to where it is worked on
	5 IMS decided and uploaded       documents to decide (No Action / Pending on a bill), actions to upload
	6 Claims                         bills ready to claim, bills missed in a filed return to claim late (in the
	                                 period they are claimed late in, not in the filed one), and reversals to book
	                                 (V1–V4 of the period: Rules 37, 37A, 42 / 43; linked to the Reversals page)
	  Other returns                  (only when the GSTIN has job work, ISD or TDS / TCS) the period's unexplained J1–J3,
	                                 I1, I2, T1–T3, linked to the area with the most
	7 GSTR-3B                        done once India Compliance shows it filed (with how late), else its due date and
	                                 the figures to file (tax payable, credit to use, cash to pay)
	8 Tie-out                        every table of the filed return: Table 4 tied / explained and every other table
	                                 tying or explained (L1), interest and late fee paid in full or explained (L3 / L4),
	                                 done; a gap or a differing table or a short payment not explained blocked; filed
	                                 figures or a table that cannot be read missing
	  GST ledgers                    the GST role accounts (account_roles) against the returns and the register: not
	                                 mapped missing; an unexplained L5, L6 or L8-L11 of the period to do; else done
	9 Reconciliation statements      (one period's steps only) every statement of gst/recon.py nil: done; one with an
	                                 unexplained difference to do; one not known (a side not here) n/a
Steps are numbered by position: with "Other returns" listed, GSTR-3B is 8 and the tie-out 9. A quarterly filer's
periods are quarter ends only: a mid-quarter month means its quarter. Every step has links:
more pages its work is on, each {label, page, params}, next to its main link. A link to a Claims tab carries the
range (from, to) that shows the period's bills only.
"""

import calendar
import json

import frappe
from frappe import _
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import (
	account_roles,
	bills,
	chain,
	filing,
	ims,
	missing,
	periods,
	red,
	tieout,
	views,
)

DONE, TODO, BLOCKED, MISSING, NA = "done", "todo", "blocked", "missing", "na"
# Each title names the return its step is about (round 3): a next action is headed by its own step's title.
TITLES = {
	"portal": "Portal data: GSTR-2B, IMS and filing status",
	"sales": "GSTR-1: sales documents ready",
	"gstr1": "GSTR-1: filed and compared with the books",
	"matched": "GSTR-3B: purchases matched",
	"ims": "GSTR-3B: IMS decided and uploaded",
	"claims": "GSTR-3B: ITC claimed, reversals booked",
	"others": "Other returns: job work, ISD, TDS / TCS",
	"filed": "GSTR-3B: filed",
	"tieout": "GSTR-3B: tie-out",
	"ledgers": "GST ledgers: books against the returns",
	"recon": "GSTR-1 / GSTR-3B: reconciliation statements nil",
	"annual": "Annual return: GSTR-9 / 9C",
}
URGENCY = {MISSING: 0, BLOCKED: 1, TODO: 2}
NEEDS_DOCUMENT = views.NEEDS_DOCUMENT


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
	"""Missing-data items of the period (or of the GSTIN as a whole); with none, what is downloaded, and n/a while a
	month's GSTR-2B is not out yet (it comes on the 14th of the next month): never "in" before it is."""
	items = [i for i in ctx.missing if i["period"] is None or i["period"] in ctx.months]
	if not items:
		downloaded = ctx.get("downloaded_2b") or set()
		waiting = [m for m in ctx.months if m not in downloaded]
		names = lambda found: ", ".join(month_label(m) for m in found)  # noqa: E731
		if waiting:
			comes = missing._following(waiting[-1], 14).strftime("%d %b %Y")
			return _step(ctx, "portal", 1, TITLES["portal"], NA, 0,
						 f"GSTR-2B {names(waiting)} is not out yet: it comes on {comes}.", "portal")  # fmt: skip
		return _step(ctx, "portal", 1, TITLES["portal"], DONE, 0,
					 f"GSTR-2B {names(ctx.months)} is downloaded; nothing is missing.", "portal")  # fmt: skip
	detail = " ".join(i["message"] for i in items[:3])
	if len(items) > 3:
		detail += f" And {len(items) - 3} more."
	return _step(ctx, "portal", 1, TITLES["portal"], MISSING, len(items), detail, "portal")


def matched_step(ctx):
	"""Each kind counted as the page it is worked on counts it: IMS documents with no bill (IMS view unmatched),
	bills with no supplier document (Claims, Stuck at step 1), documents only in GSTR-2B with no bill, such as
	imports and ISD (Claims, Portal only). Bills with no supplier document are views.no_document's, linked with nodoc=1
	(Claims filters its rows by their no_document). The main link is IMS & matching (unmatched); the other kinds that
	have any are in links."""
	in_ims = [
		r
		for r in ctx.ims
		if not r["link_name"]
		and (r["return_period_2b"] in ctx.months or r["sup_return_period"] in ctx.months)
	]
	# views.no_document, on the Stuck tab (every such bill is stuck) of the period's months: what Claims shows with nodoc=1
	bills_alone = [
		r
		for r in ctx.unclaimed
		if r["no_document"] and not r["ready_for"] and periods.period_of(r["posting_date"]) in ctx.months
	]
	only_2b = [d for d in ctx.only_2b if d["month"] in ctx.months]
	cancelled = [
		i for i in ctx.get("suppliers") or []
		if i["code"] == "A1" and not i["explained"] and (i["period"] == ctx.period or i["period"] in ctx.months)
	]  # fmt: skip
	# the Claims tabs show the bills posted, and the documents of, the period's months only; no step filter on
	# Stuck (a bill of an import with no document is stuck at step 4)
	months = {"from": ctx.months[0], "to": ctx.period}
	kinds = [
		(len(in_ims), _plural(len(in_ims), "IMS document") + " with no bill", "ims", {"view": "unmatched"}),
		(len(bills_alone), _plural(len(bills_alone), "bill") + " with no supplier document", "claims",
		 {"tab": "stuck", **months, "nodoc": 1}),
		(len(only_2b), _plural(len(only_2b), "GSTR-2B document") + " not in IMS with no bill", "claims",
		 {"tab": "portal", **months, "notims": 1}),
	]  # fmt: skip
	if cancelled:
		# the Suppliers page counts every A1 bill and its explained ones apart (a1_explained): here only those to work on
		kinds.append((len(cancelled), _plural(len(cancelled), "bill") + " from a cancelled supplier GSTIN, not explained",
					  "suppliers", {"show": "problems"}))  # fmt: skip
	count = sum(k[0] for k in kinds)
	detail = (
		"; ".join(k[1] for k in kinds) + "."
		if count
		else "Every bill and supplier document of the period is matched."
	)
	main = kinds[0]  # matching is worked on in IMS & matching (unmatched view); the other kinds are in links
	step = _step(ctx, "matched", 4, TITLES["matched"], TODO if count else DONE, count, detail, main[2],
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
	# the main link is the larger part (decide on a tie); links has both parts that have any, each with its count
	step = _step(ctx, "ims", 5, TITLES["ims"], TODO if count else DONE, count, detail, "ims",
				 view="decide" if len(decide) >= len(upload) else "upload")  # fmt: skip
	own = {"gstin": ctx.gstin, "period": ctx.period}
	step["links"] = [
		{"label": label, "page": "ims", "params": {**own, "view": view}, "count": len(rows)}
		for label, view, rows in (
			(_plural(len(decide), "document") + " to decide", "decide", decide),
			(_plural(len(upload), "action") + " to upload", "upload", upload),
		)
		if rows
	]
	return step


def claims_step(ctx):
	"""Bills ready for the period, and bills missed in a filed return whose late claim goes into the period. A
	missed bill counts only there, never in the filed period too: one count everywhere. Reversals to book are the
	due rows of the Reversals page (_reversals), each counted in the period book_reversal books it in: the one it is due
	in, or the first open return after it when that one is filed or locked. The detail leads with what is left; with
	nothing to claim, the main link is the Reversals page, else it is in links."""
	ready = [r for r in ctx.unclaimed if r["ready_kind"] == "open" and r["ready_for"] == ctx.period]
	missed = [
		r
		for r in ctx.unclaimed
		if r["ready_kind"] == "filed" and r["late_ok"] and r["late_period"] == ctx.period
	]
	reversals = [i for i in ctx.get("reversals") or [] if i["period"] == ctx.period]
	claims = len(ready) + len(missed)
	count = claims + len(reversals)
	left, done = [], []
	if ready:
		left.append(f"{_plural(len(ready), 'bill')} ready to claim")
	if missed:
		left.append(f"{_plural(len(missed), 'bill')} missed in a filed return to claim late")
	if reversals:
		codes = ", ".join(sorted({i["code"] for i in reversals}))
		earlier = sorted({i["due"] for i in reversals if i["due"] != ctx.period}, key=periods.key)
		due = f", due in {_span(earlier)}" if earlier else ""
		left.append(f"{_plural(len(reversals), 'reversal')} to book ({codes}{due})")
	if not claims:
		done.append("every ready bill is claimed")
	if not reversals:
		done.append("no reversal to book")
	detail = "; ".join(left + done)
	detail = detail[0].upper() + detail[1:] + "."
	own = {"gstin": ctx.gstin, "period": ctx.period}
	# every part that has any, each with its count: ready and missed (the tab's range: bills posted up to the period,
	# a bill ready for it may be posted earlier; the page narrows Ready and Missed to the period itself), reversals
	parts = [
		(ready, {"label": _plural(len(ready), "bill") + " ready to claim", "page": "claims",
				 "params": {**own, "tab": "ready", "to": ctx.period}}),
		(missed, {"label": _plural(len(missed), "bill") + " missed in a filed return to claim late", "page": "claims",
				  "params": {**own, "tab": "missed", "to": ctx.period}}),
		(reversals, {"label": _plural(len(reversals), "reversal") + " to book", "page": "reversals",
					 "params": {**own, "state": "due"}}),
	]  # fmt: skip
	links = [{**link, "count": len(rows)} for rows, link in parts if rows]
	if reversals and not claims:
		step = _step(ctx, "claims", 6, TITLES["claims"], TODO, count, detail, "reversals")
		step["link"]["params"]["state"] = "due"
	else:
		step = _step(ctx, "claims", 6, TITLES["claims"], TODO if count else DONE, count, detail, "claims",
					 tab="ready" if ready or not missed else "missed", to=ctx.period)  # fmt: skip
	step["links"] = links
	return step


OTHER_PAGES = {"jobwork": "Job work", "isd": "ISD", "tdstcs": "TDS / TCS"}


def others_step(ctx):
	"""Job work, ISD and TDS / TCS: listed only when the GSTIN has any of them; the period's unexplained issues of
	those areas, the main link to the area with the most (else the first the GSTIN has)."""
	other = ctx.get("other") or {}
	areas = other.get("areas") or []
	if not areas:
		return None
	found = [
		i for i in other.get("issues") or []
		if not i["explained"] and (i["period"] == ctx.period or i["period"] in ctx.months)
	]  # fmt: skip
	by_area = {area: [i for i in found if i["area"] == area] for area in areas}
	if found:
		detail = "; ".join(
			f"{OTHER_PAGES[area]}: {len(items)} ({', '.join(sorted({i['code'] for i in items}))})"
			for area, items in by_area.items() if items
		) + "."  # fmt: skip
	else:
		detail = f"Nothing due for {', '.join(OTHER_PAGES[a] for a in areas)} in the period."
	main = max(areas, key=lambda area: len(by_area[area]))  # the first of equal counts
	step = _step(ctx, "others", 6, TITLES["others"], TODO if found else DONE, len(found), detail, main)
	own = {"gstin": ctx.gstin, "period": ctx.period}
	step["links"] = [
		{"label": f"{OTHER_PAGES[area]}: {len(by_area[area])}", "page": area, "params": own}
		for area in areas if area != main
	]  # fmt: skip
	return step


def due_date(gstin: str, period: str):
	"""GSTR-3B due date: the 20th of the next month; a quarterly filer's the 22nd (category X) or 24th; or the
	date set for the period when a notification extended it (due.py)."""
	from accounts_intelligence.gst import due

	return due.gstr3b(gstin, period)


def filed_step(ctx):
	"""Step 7: a filed return is done (how late it was, if it was); an open one is to do, with its figures to file
	(worked out only for one period's steps, not for next actions)."""
	from accounts_intelligence.gst.liability import gstr3b

	title = TITLES["filed"]
	due = due_date(ctx.gstin, ctx.period)
	if ctx.filed:
		when = periods.filing_date(ctx.gstin, ctx.period)
		detail = f"Filed{' on ' + when.strftime('%d %b %Y') if when else ''}."
		late = (when - due).days if when else 0
		if late > 0:
			detail += f" {_plural(late, 'day')} late: interest and late fee are checked in the tie-out."
		return _step(ctx, "filed", 7, title, DONE, 0, detail, "gstr3b")
	if not filing.is_known(ctx.gstin, "GSTR-3B", ctx.period, due, False, getdate()):
		return _step(ctx, "filed", 7, title, MISSING, 1, filing.not_checked(ctx.gstin, "GSTR-3B", ctx.period, due),
					 "portal")  # fmt: skip
	detail = f"Due {due.strftime('%d %b %Y')}." + (" Overdue." if getdate() > due else "")
	if ctx.get("detailed"):
		try:
			figures = gstr3b.prepare(ctx.gstin, ctx.period)["6.1"]
		except Exception as error:  # the step says it; the rest of the close still shows
			frappe.clear_last_message()
			detail += f" Figures to file could not be worked out: {error}"
			return _step(ctx, "filed", 7, title, TODO, 1, detail.rstrip(".") + ".", "gstr3b")
		tax = sum(figures["liability"][kind][h] for kind in ("other", "rcm") for h in bills.HEADS)
		used = sum(sum(heads.values()) for heads in figures["itc_use"].values())
		cash = sum(figures["cash"][kind][h] for kind in ("other", "rcm") for h in bills.HEADS)
		detail += f" Figures to file: tax payable {gst.money(tax)}, credit to use {gst.money(used)}, cash to pay {gst.money(cash)}."
	else:
		detail += " Figures to file are on the GSTR-3B page."
	return _step(ctx, "filed", 7, title, TODO, 1, detail, "gstr3b")


DUE_CODE = {"interest": "L3", "late_fee": "L4"}
TAB_OF = {"4C": "4", "3.1a": "3.1", "3.1b": "3.1", "3.1c": "3.1", "3.1d": "3.1", "3.1e": "3.1", "3.1.1": "3.1",
		  "3.2": "3.1", "5": "5", "5.1": "5.1", "6.1": "6.1"}  # fmt: skip


def _table4_state(ctx):
	"""(state, detail) of Table 4, round 1's tie-out."""
	record = ctx.record
	status = record.status if record else "Awaiting filed data"
	if status == "Tied":
		return DONE, "Table 4 (net ITC) ties with the register."
	if status == "Explained":
		return DONE, f"Table 4 gap explained: {record.explanation or ''}".rstrip(": ") + "."
	if status == "Gap":
		diff = json.loads(record.difference or "{}")
		heads = ", ".join(
			f"{red.HEAD_LABEL[h]} {gst.money(flt(diff.get(h)))}" for h in bills.HEADS if flt(diff.get(h))
		)
		gross = sum(abs(flt(diff.get(h))) for h in bills.HEADS)
		return BLOCKED, (
			f"Net ITC filed differs from the register: {heads} (gross {gst.money(gross)}). Correct the register or explain "
			"the gap."
		)
	if status == "Reopened":
		return TODO, "Reopened: correct the register, then lock it again."
	if status == "Unreadable":
		return MISSING, "The filed return could not be read: check it or enter its Table 4 by hand."
	return MISSING, "Filed figures are not downloaded: pull the filed return or enter its Table 4 by hand."


def tieout_step(ctx):
	"""Step 8: every table of the filed return against the books: Table 4 (round 1's tie-out, which locks the
	period), 3.1 to 6.1 (gstr3b.py), and interest and late fee paid against due."""
	from accounts_intelligence.gst.liability import gstr3b

	title = TITLES["tieout"]
	if not ctx.filed:
		return _step(ctx, "tieout", 8, title, NA, 0, "Ties out once GSTR-3B is filed.", "gstr3b")
	state, detail = _table4_state(ctx)
	if state == MISSING and not (ctx.record and ctx.record.status == "Unreadable"):
		return _step(ctx, "tieout", 8, title, MISSING, 1, detail, "gstr3b", tab="4")
	# worked out now for the period's own steps; next actions read what is stored (a background job does the rest)
	row = gstr3b._row(ctx.gstin, ctx.period, ctx.gstr3b, compute=bool(ctx.get("detailed")))[0]
	problems = [] if state == DONE else [("4C", state)]
	parts = [detail]
	if row["status"] == gstr3b.NOT_WORKED_OUT:
		parts.append(
			"Tables 3.1 to 6.1 are not worked out yet: open the period, or wait for the background job."
		)
		problems.append(("3.1a", TODO))
	differing = [t for t in gstr3b.L1_TABLES if row["tables"].get(t, {}).get("state") == gstr3b.T_DIFFERS]
	unreadable = [
		t for t in gstr3b.TABLES if t != "4C" and row["tables"].get(t, {}).get("state") == gstr3b.T_UNREADABLE
	]
	short = [key for key in ("interest", "late_fee") if (row.get(key) or {}).get("state") == "short"]
	# round 3, R3 (spec: every table ties or is explained): an explained L1 / L3 / L4 of the period does not block
	explained = {
		(i["code"], i.get("table"))
		for i in ctx.get("liability") or []
		if i["explained"] and i["gstin"] == ctx.gstin and i["period"] == ctx.period
	}
	explained_codes = {code for code, _table in explained}
	tables_explained = [t for t in differing if ("L1", t) in explained]
	differing = [t for t in differing if t not in tables_explained]
	dues_explained = [k for k in short if DUE_CODE[k] in explained_codes]
	short = [k for k in short if k not in dues_explained]
	if differing:
		parts.append(f"{', '.join(differing)} differ{'s' if len(differing) == 1 else ''} from the books.")
		problems += [(t, BLOCKED) for t in differing]
	if tables_explained:
		parts.append(
			f"{', '.join(tables_explained)} differ{'s' if len(tables_explained) == 1 else ''} from the books, explained."
		)
	if short:
		parts.append(f"{' and '.join(k.replace('_', ' ') for k in short).capitalize()} paid short.")
		problems += [("5.1", BLOCKED) for _k in short]
	if dues_explained:
		parts.append(f"{' and '.join(k.replace('_', ' ') for k in dues_explained).capitalize()} paid short, explained.")
	if unreadable:
		parts.append(f"{', '.join(unreadable)} could not be read from the filed return.")
		problems += [(t, MISSING) for t in unreadable]
	if not problems:
		done = "Every table ties with the books; locked."
		if tables_explained or dues_explained:
			done = " ".join([*parts, "Every other table ties with the books."])
		step = _step(ctx, "tieout", 8, title, DONE, 0, done, "gstr3b")
	else:
		states = {s for _t, s in problems}
		worst = BLOCKED if BLOCKED in states else (MISSING if MISSING in states else TODO)
		first = next(t for t, s in problems if s == worst)
		step = _step(ctx, "tieout", 8, title, worst, len(problems), " ".join(parts), "gstr3b", tab=TAB_OF[first])
	own = {"gstin": ctx.gstin, "period": ctx.period}
	step["links"] = [{"label": "Credit ledger", "page": "ledger", "params": own}]
	return step


# What each ledger check is about, for the step's detail (owner 2026-12-20: ledger mapping in the month's flow)
LEDGER_CODES = {
	"L5": "credit ledger against the books' input tax",
	"L6": "output tax left in the books after the set-off",
	"L8": "credit ledger accounts against the ledger rebuilt from the returns",
	"L9": "unclaimed ITC accounts against the register",
	"L10": "tax payable accounts against 6.1 cash",
	"L11": "GST suspense not nil",
}


def ledgers_step(ctx):
	"""The GST ledgers of the period: the core role accounts mapped (account_roles.missing_core) and each of L5, L6, L8-L11 of the period
	tying or explained. Comes after the tie-out: it reads the filed return."""
	title = TITLES["ledgers"]
	missing_roles = ctx.get("roles_missing") or []
	if missing_roles:
		return _step(ctx, "ledgers", 8, title, MISSING, len(missing_roles),
					 f"Map the GST account roles of this GSTIN first: no account for {', '.join(missing_roles)}. Until "
					 "then its ledgers cannot be tied to the returns.", "ledger")  # fmt: skip
	own = [i for i in ctx.get("ledgers") or [] if i["gstin"] == ctx.gstin and i.get("period") in (ctx.period, None)]
	open_ = [i for i in own if not i["explained"]]
	if not open_:
		detail = "Every GST ledger ties with the returns and the register."
		if own:
			detail = f"Every GST ledger ties, or its difference is explained ({len(own)} explained)."
		return _step(ctx, "ledgers", 8, title, DONE, 0, detail, "ledger")
	about = sorted({LEDGER_CODES[i["code"]] for i in open_})
	detail = f"{_plural(len(open_), 'difference')} not explained: {'; '.join(about)}."
	return _step(ctx, "ledgers", 8, title, TODO, len(open_), detail, "ledger")


def recon_step(ctx):
	"""After the tie-out (round 6, U12): the period's reconciliation statements (gst/recon.py) each end at a nil
	unexplained difference. To do while one shows a difference; n/a while one is not known (a side not downloaded, a
	return not filed: never "nil" for what is not known); done when all six are nil. Worked out for one period's steps
	only (it reads every bill and supplier document of the period), not for next actions."""
	if not ctx.get("detailed"):
		return None
	from accounts_intelligence.gst import recon

	title = TITLES["recon"]
	try:
		found = recon.statements(ctx.gstin, ctx.period)
	except Exception as error:  # the step says it; the rest of the close still shows
		frappe.clear_last_message()
		return _step(ctx, "recon", 8, title, NA, 0, f"The statements could not be worked out: {error}", "gstr3b",
					 tab="reconciliations")  # fmt: skip
	differ = [s for s in found if s["state"] == recon.DIFFERENCE]
	unknown = [s for s in found if s["state"] == recon.NOT_KNOWN]
	if differ:
		parts = []
		for s in differ:
			heads = ", ".join(f"{red.HEAD_LABEL[h]} {gst.money(flt(s['unexplained'][h]))}" for h in bills.HEADS
							  if abs(flt(s["unexplained"][h])) >= 0.005)  # fmt: skip
			parts.append(f"{s['title']}: {heads}")
		detail = f"Unexplained difference in {_plural(len(differ), 'statement')}: " + "; ".join(parts) + "."
		if unknown:
			detail += f" Not known: {', '.join(s['title'] for s in unknown)}."
		return _step(ctx, "recon", 8, title, TODO, len(differ), detail, "gstr3b", tab="reconciliations")
	if unknown:
		detail = "Not known: " + "; ".join(f"{s['title']} ({s['why'].rstrip('.')})" for s in unknown) + "."
		nil = len(found) - len(unknown)
		if nil:
			detail = f"{_plural(nil, 'statement')} nil. " + detail
		return _step(ctx, "recon", 8, title, NA, 0, detail, "gstr3b", tab="reconciliations")
	return _step(ctx, "recon", 8, title, DONE, 0, "Every reconciliation statement ends at a nil unexplained difference.",
				 "gstr3b", tab="reconciliations")  # fmt: skip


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
	return _step(ctx, "sales", 2, TITLES["sales"], TODO if count else DONE, count, detail, "sales",
				 **params)  # fmt: skip


def gstr1_step(ctx):
	from accounts_intelligence.gst.sales import gstr1

	row = ctx.gstr1.get(ctx.period) or gstr1.row_of(ctx.gstin, ctx.period)
	status, counts = row["status"], row["counts"] or {}
	due = getdate(row["due_date"]).strftime("%d %b %Y") if row["due_date"] else None
	title = TITLES["gstr1"]
	if status == gstr1.TIES:
		return _step(ctx, "gstr1", 3, title, DONE, 0, "Filed GSTR-1 ties with the books.", "gstr1")
	if status == gstr1.DIFFERS:
		rows = sum(counts.values())
		diff = row["difference"] or {}
		heads = ", ".join(f"{red.HEAD_LABEL[h]} {gst.money(flt(diff.get(h)))}" for h in bills.HEADS if flt(diff.get(h)))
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
	if status == gstr1.UNKNOWN:
		return _step(ctx, "gstr1", 3, title, MISSING, 1,
					 filing.not_checked(ctx.gstin, "GSTR-1", ctx.period, row["due_date"]), "portal")  # fmt: skip
	detail = f"Due {due}." + (" Overdue." if status == gstr1.OVERDUE else "")
	return _step(ctx, "gstr1", 3, title, TODO, 1, detail, "gstr1")


def annual_step(ctx):
	"""March's GSTR-3B period (the year's last; a quarterly filer's Jan–Mar): the year's annual return, GSTR-9 / 9C, due
	31 December after the year. To do while it is not worked out or a check (Y1 / Y2) is open; n/a while the year is
	not complete (its returns, and the next year's up to October, are not all here); done when complete with no check
	open. Read as stored: nothing is worked out here."""
	if ctx.period[:2] != "03":
		return None
	from accounts_intelligence.gst.annual import year as annual

	state = annual.state(ctx.gstin, int(ctx.period[2:]) - 1)
	title = TITLES["annual"]
	fy = state["fy"]
	head = f"GSTR-9 / 9C for FY {fy} due {state['due'].strftime('%d %b %Y')}."
	if state["open"]:
		codes = ", ".join(sorted({f"{i['code']} {i['document']}" for i in state["open"]}))
		detail = f"{head} {_plural(len(state['open']), 'check')} open: {codes}."
		return _step(ctx, "annual", 9, title, TODO, len(state["open"]), detail, "annual", fy=fy)
	if not state["computed"]:
		if int(ctx.period[2:]) - 1 not in annual.years_due():
			# past the daily job's years (the current one, and the one before until its due date): not asked any more
			return _step(ctx, "annual", 9, title, NA, 0, f"{head} It was never worked out, and the daily job no longer "
						 "works it out: Recompute it on the Annual page if it is still to be filed.", "annual", fy=fy)  # fmt: skip
		return _step(ctx, "annual", 9, title, TODO, 1, f"{head} Not worked out yet: Recompute it on the Annual page.",
					 "annual", fy=fy)  # fmt: skip
	if not state["complete"]:
		first = state["missing"][0] if state["missing"] else ""
		return _step(ctx, "annual", 9, title, NA, 0, f"{head} Not final yet: {first}", "annual", fy=fy)
	if state.get("not_known"):
		# a check that could not be made is not known, never fine (round 3, B11)
		names = "; ".join(f"{c['check']}: {c['why'].rstrip('.')}" for c in state["not_known"])
		return _step(ctx, "annual", 9, title, NA, 0, f"{head} Complete, no check open; not known: {names}.", "annual",
					 fy=fy)  # fmt: skip
	return _step(ctx, "annual", 9, title, DONE, 0, f"{head} Complete, every check made, none open.", "annual", fy=fy)


STEPS = [portal_step, matched_step, ims_step, claims_step, others_step, filed_step, tieout_step, ledgers_step, recon_step,
		 sales_step,
		 gstr1_step, annual_step]  # fmt: skip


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
		# the month the Claims tab Portal only reads for a GSTR-2B document: its GSTR-2B period
		found.append({"name": doc.name, "month": doc.return_period_2b})
	return found


def gstr3b_data(gstin: str) -> dict:
	from accounts_intelligence.gst.liability import gstr3b

	return gstr3b._load([gstin])


def _reversals(gstin: str, found: list[dict]) -> list[dict]:
	"""The reversals to book of the GSTIN, each {code, due, period}, as the Reversals page lists its due rows
	(view.due_counts): the reversal issues that are a reversal to book (V1, V3 not reclaimed, V4 short; explained or not:
	an explanation books nothing) and the Rules 42 / 43 register rows still in draft. A V4 that cannot be worked out (no
	common credit marked) is not a reversal to book. "due" is the period it is due in; "period" the one it is booked in
	(book_reversal): the due period, or when that return is filed or locked the first open one after it."""
	from accounts_intelligence.gst.reversal import DOCTYPE, DRAFT, RULE_42, RULE_43

	due = [
		(i["code"], i["period"], i.get("amounts") or {})
		for i in found
		if i["area"] == "reversal" and i.get("reversal_due")
	]
	for row in frappe.get_all(
		DOCTYPE,
		filters={"gstin": gstin, "rule": ["in", [RULE_42, RULE_43]], "status": DRAFT},
		fields=["due_period", *bills.HEADS],
	):
		if periods.is_valid(row.due_period):
			due.append(("V4", row.due_period, {h: flt(row[h]) for h in bills.HEADS}))
	return [
		{"code": code, "due": period, "period": booked_in(gstin, period), "amounts": amounts}
		for code, period, amounts in due
	]


def booked_in(gstin: str, period: str) -> str:
	"""The period a reversal due in period is booked in (book_reversal's default): the first GSTR-3B period from it that
	is neither filed nor locked, up to the open return; the period itself when there is none."""
	from accounts_intelligence.gst.reversal import book

	if not periods.is_valid(period):
		return period
	latest = periods.return_period(gstin, periods.latest_open_period())
	found = periods.return_period(gstin, period)
	while periods.key(found) <= periods.key(latest):
		if book._period_refusal(gstin, found) is None:
			return found
		found = periods.return_period(gstin, periods.shift(found, 1))
	return period


def _other(gstin: str) -> dict:
	from accounts_intelligence.gst import other

	return other.close_data(gstin)


def _data(gstin: str, found: list[dict] | None = None):
	"""What every period's steps read, loaded once per GSTIN. Its issues (found, when already read) and its Unclaimed
	tab are the ones overview and the issues list read (gst/cache.py)."""
	from accounts_intelligence.gst import cache
	from accounts_intelligence.gst.sales import CHECK_CODES, gstr1

	found = cache.issues(gstin) if found is None else found
	return frappe._dict(
		# A1 issues, explanations marked
		suppliers=[i for i in found if i["code"] == "A1"],
		other=_other(gstin),
		sales=[i for i in found if i["code"] in CHECK_CODES],
		# L1 / L3 / L4, explanations marked: an explained one does not block the tie-out (step 8)
		liability=[i for i in found if i["code"] in ("L1", "L3", "L4")],
		ledgers=[i for i in found if i["code"] in LEDGER_CODES],
		roles_missing=account_roles.missing_core(gstin),
		gstr1={row["period"]: row for row in gstr1.periods_list(gstin)},
		missing=[i for i in found if i["area"] == "data" and i["gstin"] == gstin],
		unclaimed=cache.claims("Unclaimed", gstin)["rows"],
		only_2b=_only_2b(gstin),
		downloaded_2b=set(
			frappe.get_all("GSTR Import Log", filters={"gstin": gstin, "return_type": "GSTR2b"}, pluck="return_period")
		),
		ims=ims.rows(gstin)["rows"],
		gstr3b=gstr3b_data(gstin),
		reversals=_reversals(gstin, found),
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
	# round 3, R7: an ISD registration files GSTR-6, not GSTR-1 / GSTR-3B: its own area (Other returns) only
	listed = [others_step] if gst.is_isd(gstin) else STEPS
	# stable: "Other returns" (6) comes after the claims (6); then each step is numbered by its position
	steps = sorted((step for step in (fn(ctx) for fn in listed) if step), key=lambda step: step["number"])
	for number, step in enumerate(steps, 1):
		step["number"] = number
	return {"gstin": gstin, "period": period, "filed": ctx.filed, "locked": ctx.locked, "steps": steps}


def steps(gstin: str, period: str) -> dict:
	"""The close steps of the GSTIN's GSTR-3B period (a mid-quarter month means its quarter)."""
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	with periods.cached():
		period = periods.return_period(gstin, period)
		result = _result(gstin, period, frappe._dict(_data(gstin), detailed=True))
		result["quarterly"] = periods.is_quarterly(gstin, period)
		result["periods"] = selectable(gstin)
	return result


# The board's columns, in close order (a step's number moves with "Other returns"; its key does not)
BOARD_ORDER = ("portal", "sales", "gstr1", "matched", "ims", "claims", "others", "filed", "tieout", "ledgers", "recon",
			   "annual")  # fmt: skip


def board(period: str | None = None) -> dict:
	"""One month's close steps for every own GSTIN side by side (owner 2026-12-20: a flow-based dashboard): a column per
	step in close order, with how many GSTINs are in each state, and a row per GSTIN at its own return period of the
	month (a quarterly filer's quarter end). period: MMYYYY; left out, the month being filed (the one before the open
	month). Reads what the pages read (_data: the shared caches), one period per GSTIN."""
	if period and not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	period = period or periods.shift(periods.latest_open_period(), -1)
	rows, titles = [], {}
	with periods.cached():
		for gstin in gst.company_gstins(gst.site_company()):
			own = periods.return_period(gstin, period)
			result = _result(gstin, own, _data(gstin))
			cells = {}
			for step in result["steps"]:
				titles.setdefault(step["key"], step["title"])
				cells[step["key"]] = {k: step[k] for k in ("state", "count", "detail", "link")}
			rows.append({"gstin": gstin, "period": own, "filed": result["filed"], "isd": gst.is_isd(gstin),
						 "steps": cells})  # fmt: skip
	columns = []
	for key in sorted(titles, key=lambda k: BOARD_ORDER.index(k) if k in BOARD_ORDER else len(BOARD_ORDER)):
		totals = {}
		for row in rows:
			if key in row["steps"]:
				state = row["steps"][key]["state"]
				totals[state] = totals.get(state, 0) + 1
		columns.append({"key": key, "title": titles[key], "totals": totals})
	return {"period": period, "columns": columns, "gstins": rows}


# The return each step is about: its due date is the action's due date. Every other step is about the GSTR-3B.
GSTR1_STEPS = frozenset({"sales", "gstr1"})


def _due_of(gstin: str, period: str, step: dict, data, day) -> tuple:
	"""(due date, overdue, status not known) of a step: the due date of the return it is about; overdue when that return
	is known not to be filed after it (gst/filing.py: its status checked since). A step of a filed return, of a return
	whose status is not known, or of the annual return (whose filing India Compliance does not keep) is never overdue.
	Status not known: the step is the return's own (GSTR-1 step 3, GSTR-3B step 7) and says its status is not known."""
	if step["key"] == "annual":
		return f"{period[2:]}-12-31", False, False
	if step["key"] in GSTR1_STEPS:
		from accounts_intelligence.gst.sales import gstr1

		row = data.gstr1.get(period) or gstr1.row_of(gstin, period)
		unknown = step["key"] == "gstr1" and row["status"] == gstr1.UNKNOWN
		return row["due_date"], row["status"] == gstr1.OVERDUE, unknown
	due_on = due_date(gstin, period)
	if periods.is_filed(gstin, period) or day <= due_on:
		return str(due_on), False, False
	checked = filing.checked_since(gstin, "GSTR-3B", period, due_on)
	return str(due_on), checked, step["key"] == "filed" and not checked


def next_actions(gstin: str | None = None) -> list[dict]:
	"""What to do next for every GSTIN: every open step (to do, blocked, missing) of every period from the start period
	to the open one, each with the due date of the return it is about and whether it is overdue; overdue first, then
	the oldest period, then the step number. One step left in several periods of a GSTIN (overdue in each, or in none)
	is one action (count: the periods, periods: which, link: the earliest's), except a blocked tie-out, which needs
	work in its own period. Missing-data items of no period (of the GSTIN as a whole) count once, on the GSTIN's
	latest open period; missing data never hides a period's other steps."""
	if not gst.enabled():
		return []
	from accounts_intelligence.gst import cache

	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	issues = cache.issues_of(gstins)
	found, day = [], getdate()
	with periods.cached():
		for g in gstins:
			data = _data(g, issues[g])
			dated = frappe._dict(data, missing=[i for i in data.missing if i["period"]])
			listed = selectable(g)
			by_step = {}
			for period in reversed(listed):  # oldest first
				view = data if period == listed[0] else dated
				months = tieout.months(g, period)
				for step in _result(g, period, view)["steps"]:
					if step["state"] not in URGENCY:
						continue
					due_on, overdue, unknown = _due_of(g, period, step, data, day)
					items = (
						[i for i in view.missing if i["period"] is None or i["period"] in months]
						if step["key"] == "portal"
						else []
					)
					by_step.setdefault((step["key"], step["state"], overdue, unknown), []).append(
						(period, step, items, due_on)
					)
			for (key, state, overdue, unknown), group in by_step.items():
				if len(group) == 1 or (key == "tieout" and state == BLOCKED):
					found += [
						_action(g, [period], step, step["detail"], step["count"], due_on, overdue, unknown)
						for period, step, _i, due_on in group
					]
				else:
					found.append(_collapsed(g, key, group, overdue, unknown))
	# overdue first; then a return whose status is not known (it may be overdue); then the oldest period, step number
	found.sort(
		key=lambda a: (not a["overdue"], not a["status_unknown"], periods.key(a["period"]), a["number"], a["gstin"])
	)
	return found


def _action(gstin, found, step, detail, count, due_on=None, overdue=False, unknown=False) -> dict:
	return {
		"gstin": gstin, "period": found[0], "periods": found, "state": step["state"], "key": step["key"],
		"number": step["number"], "title": step["title"], "detail": detail, "count": count, "link": step["link"],
		"due_date": str(due_on) if due_on else None, "overdue": bool(overdue), "status_unknown": bool(unknown),
	}  # fmt: skip


def _collapsed(gstin, key, group, overdue, unknown=False) -> dict:
	"""One action for a step left in several periods (oldest first): the earliest's link and due date; for missing
	data, each kind with its periods ("GSTR-2B not downloaded for 9 periods: Apr 2026 – Dec 2026")."""
	found = [period for period, _step, _items, _due in group]
	first, due_on = group[0][1], group[0][3]
	if key == "portal":
		codes = {}
		for period, _step, items, _due in group:
			for item in items:
				if period not in codes.setdefault(item["code"], []):
					codes[item["code"]].append(period)
		detail = "; ".join(
			f"{missing.LABELS.get(code, code)} for {_plural(len(on), 'period')}: {_span(on)}"
			for code, on in codes.items()
		)
	else:
		# the action is headed by the step's title: the detail says which periods, then the earliest's detail
		detail = f"{_plural(len(found), 'period')} to do, {_span(found)}. {month_label(found[0])}: "
		detail += first["detail"] or ""
	detail = detail.rstrip(" :")
	return _action(
		gstin, found, first, detail if detail.endswith(".") else detail + ".", len(found), due_on, overdue, unknown
	)
