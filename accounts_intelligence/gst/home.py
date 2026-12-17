"""Home (round 5, plan "Home and Compare"): is GST in order; ERP vs GST portal vs IMS for one return period at a glance;
the few things that need a person (autopilot does the rest); the period's buckets, header and alerts. Every figure is
read from the code the existing page reads it from (nothing is worked out another way). Nothing here writes.

compare rows (amounts are tax: IGST + CGST + SGST + cess; "na" when the comparison does not apply yet, "unknown" when
a side should be here and is not, never 0):
	purchases  the claim register's 4(A)(5) "all other ITC" of the return (the Table 4 page's books) | GSTR-2B ITC
	           available of the return's months, not reverse charge, credit notes less, an amendment as amended less
	           original (GSTR-9 8A's rule, by month) | IMS documents of the months Accepted (the IMS page's)
	rcm        (only once the GSTIN has reverse charge: a bill ticked reverse charge or a reverse-charge document in
	           GSTR-2B, from the start period) the reverse-charge tax of the return's bills (3.1(d)) | the
	           reverse-charge documents of GSTR-2B; the gap is the registered suppliers' tax against GSTR-2B, since
	           GSTR-2B never has unregistered suppliers or imports of services (reverse_charge.home_part)
	sales      GSTR-1 books | filed (the GSTR-1 page's stored totals) once filed with its figures; before, the invoices
	           e-invoicing applies to | those with a live IRN
	gstr3b     6.1 tax payable, books | filed (the GSTR-3B page's table 6.1)
	ledger     the credit ledger's books input | closing rebuilt from the filed returns, after the latest return filed
	           up to the period (the Credit ledger page's row)
	tdstcs     (only when the company has GST TDS / TCS in the return's months) the receivable accounts' entries, net
	           (tdstcs.entries) | the GSTR-2A credit (the TDS / TCS page's rows: books per head, or the total when one
	           account holds every head); unknown while an account is not set, the books are not known (an entry with
	           no GSTIN that can be told) or GSTR-2A is not downloaded, and while a gap is one T1 still waits for (the
	           month not complete, or not settled for the books ahead): "gap" only when T1 raises it
	reversals  the Reversals page's due rows (Rules 37, 37A, 42 / 43; drafts of Rules 42 / 43 included, as it shows them)
	           due up to the period (Compare's scope)
Each compare row's note is short (at most NOTE_MAX characters); note_detail has the whole text (per GSTIN for the
company).
One scope for the buckets and Needs you: what is open up to the period, from the GST start period (header.scope_label;
Compare's scope "open"); each bucket's and Needs-you item's filter / link opens exactly the rows it counts.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import compare, periods, red, tieout

RED, AMBER = "red", "amber"
HEADS = red.HEADS
COVERED = frozenset({"R6", "R7", "R8", "V1", "V3", "V4"})  # issues another needs-you item lists
DUE_SOON = 5  # days
NOTE_MAX = 80
DID = ("linked", "accepted", "uploaded", "claimed", "drafts", "regenerated")
API = "accounts_intelligence.gst.api."


def _sum(values) -> float:
	return flt(sum(flt((values or {}).get(h)) for h in HEADS), 2)


def _add(target: dict, values, sign=1) -> dict:
	for h in HEADS:
		target[h] = flt(flt(target.get(h)) + sign * flt((values or {}).get(h)), 2)
	return target


def _plural(n, word, plural=None) -> str:
	return f"{n} {word if n == 1 else (plural or word + 's')}"


def _drill(figure, gstin, period, **args):
	from accounts_intelligence.gst import breakup

	return breakup.drill(figure, gstin, period, **args)


def _link(page, **params) -> dict:
	return {"page": page, "params": {k: v for k, v in params.items() if v not in (None, "")}}


# ── autopilot (agent A's contract) ──────────────────────────────────────────


def autopilot_status(gstin: str | None = None) -> dict:
	"""autopilot.status(gstin) when agent A's module is there; else the same shape from what is known here: off, never
	run, nothing done, the GSTINs with no valid portal session while pulls are on."""
	try:
		from accounts_intelligence.gst import autopilot
	except ImportError:
		autopilot = None
	if autopilot is not None and hasattr(autopilot, "status"):
		return autopilot.status(gstin)
	from accounts_intelligence.gst import pull

	meta = frappe.get_meta(gst.SETTINGS)
	on = bool(cint(frappe.db.get_single_value(gst.SETTINGS, "gst_autopilot"))) if meta.has_field("gst_autopilot") else False
	pulls = cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled"))
	otp = [g for g in compare.return_gstins(gstin) if pulls and not pull.session_valid(g)]
	return {"on": on, "last_run": None, "did": dict.fromkeys(DID, 0), "otp_needed": otp, "errors": []}


# ── compare rows, per GSTIN ─────────────────────────────────────────────────


def _short(text) -> str | None:
	"""A note in at most NOTE_MAX characters."""
	if not text:
		return None
	text = " ".join(str(text).split())
	return text if len(text) <= NOTE_MAX else text[: NOTE_MAX - 1].rstrip(" ,;:.") + "…"


def _part(label, erp=None, portal=None, ims=None, state=None, note=None, drill=None, link=None, detail=None,
		  unknown=()) -> dict:  # fmt: skip
	"""A compare row of one GSTIN. note: the short note; detail: the whole text (None when the note says it all);
	unknown: the sides that should be here and are not (a side None for another reason does not apply)."""
	gap = flt(erp - portal, 2) if erp is not None and portal is not None else None
	if state is None:
		state = "gap" if gap is not None and abs(gap) >= gst.tolerance() else ("ok" if gap is not None else "unknown")
	short = _short(note)
	detail = detail or (note if note and note != short else None)
	return {"label": label, "erp": erp, "portal": portal, "ims": ims, "gap": gap, "state": state, "note": short,
			"note_detail": detail if detail != short else None, "drill": drill or {}, "link": link,
			"_unknown": set(unknown) | ({"erp", "portal"} - {k for k, v in (("erp", erp), ("portal", portal)) if v is not None}
										if state == "unknown" else set())}  # fmt: skip


def gstr2b_state(gstin: str, months) -> tuple[str | None, str | None]:
	return compare.gstr2b_state(gstin, months)


def ims_accepted(gstin: str, months) -> list:
	"""The GSTIN's IMS documents of the months, each by its one month (compare.portal_period), whose action is
	Accepted."""
	return frappe.db.sql(
		f"""
		select {", ".join(compare.FIELDS)} from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_ims = 1 and ims_action = 'Accepted'
			and {compare.PORTAL_PERIOD} in %(months)s
		order by bill_date, name
		""",
		{"gstin": gstin, "months": list(months)},
		as_dict=True,
	)


def _ims_known(gstin: str) -> bool:
	return bool(frappe.db.get_value("Accounts Intelligence GSTIN Status", gstin, "last_ims_received")) or bool(
		frappe.db.exists("GST Inward Supply", {"company_gstin": gstin, "is_downloaded_from_ims": 1})
	)


def gstr2b_total(gstin: str, months) -> dict:
	from accounts_intelligence.gst import breakup

	return breakup.total_of(breakup.gstr2b_rows(gstin, months, HEADS), HEADS)


def purchases(gstin: str, period: str) -> dict:
	months = tieout.months(gstin, period)
	erp = _sum(tieout.books(gstin, period)["4A"]["OTH"])
	state, why = gstr2b_state(gstin, months)
	portal = None if state else _sum(gstr2b_total(gstin, months))
	known = _ims_known(gstin)
	ims = _sum(_ims_sum(gstin, months)) if known else None
	drill = {"erp": _drill("table4.books", gstin, period, part="4A:OTH")}
	if portal is not None:
		drill["portal"] = _drill("home.compare", gstin, period, row="purchases", side="portal")
	if ims is not None:
		drill["ims"] = _drill("home.compare", gstin, period, row="purchases", side="ims")
	notes = [why] if why else []
	if not known:
		notes.append("IMS is not downloaded.")
	short = " · ".join(_short(n).rstrip(".") for n in notes) if notes else None
	return _part("Purchases: ITC claimed (4(A)(5)) · GSTR-2B · IMS accepted", erp, portal, ims, state, short, drill,
				 _link("compare", kind="purchases", gstin=gstin, period=period), " ".join(notes) or None,
				 unknown=(("portal",) if state == "unknown" else ()) + (() if known else ("ims",)))  # fmt: skip


def _ims_sum(gstin, months) -> dict:
	total = {}
	for doc in ims_accepted(gstin, months):
		_add(total, red.signed(doc))
	return total


def sales(gstin: str, period: str, rows=None) -> dict:
	from accounts_intelligence.gst.sales import gstr1

	row = gstr1.row_of(gstin, period)
	status, month = row["status"], compare._month(period)
	link = _link("compare", kind="sales", gstin=gstin, period=period)
	if status in (gstr1.TIES, gstr1.DIFFERS):
		drill = {"erp": _drill("gstr1.books", gstin, period), "portal": _drill("gstr1.filed", gstin, period)}
		return _part("Sales: books · GSTR-1 filed", _sum(row["books"]), _sum(row["filed"]), None,
					 "ok" if status == gstr1.TIES else "gap", None, drill, link)  # fmt: skip
	books = _sum(row["books"]) if row.get("books") else None
	if status in (gstr1.FILED_NO_DATA, gstr1.NOT_COMPUTED):
		if status == gstr1.FILED_NO_DATA:
			short, note = f"GSTR-1 {month} filed: figures not downloaded", f"GSTR-1 {month} is filed; its figures are not downloaded."
		else:
			short, note = f"GSTR-1 {month}: recompute it", f"GSTR-1 {month} is not compared with the books yet: recompute it."
		return _part("Sales: books · GSTR-1 filed", books, None, None, "unknown", short,
					 {"erp": _drill("gstr1.books", gstin, period)} if books is not None else {}, link, note,
					 unknown=("portal",))  # fmt: skip
	rows = compare.sales_rows(gstin, period) if rows is None else rows
	einvoiced = [r for r in rows if r["status"] in ("matched", "missing_irn")]
	day = getdate(row["due_date"]) if row.get("due_date") else None
	due = f"due {day.strftime('%d %b %Y')}" if day else ""
	if not einvoiced:
		return _part("Sales: books · GSTR-1 filed", books, None, None, "na",
					 f"GSTR-1 {month} not filed yet ({status.lower()})" + (f", due {day.strftime('%d %b')}" if day else ""),
					 {"erp": _drill("gstr1.books", gstin, period)} if books is not None else {}, link,
					 f"GSTR-1 {month} not filed yet ({status.lower()}{', ' + due if due else ''}); no e-invoice applies.")  # fmt: skip
	erp = flt(sum(r["erp"]["tax"] for r in einvoiced), 2)
	portal = flt(sum(r["erp"]["tax"] for r in einvoiced if r["status"] == "matched"), 2)
	without = sum(1 for r in einvoiced if r["status"] == "missing_irn")
	drill = {side: _drill("home.compare", gstin, period, row="sales", side=side) for side in ("erp", "portal")}
	note = f"GSTR-1 {month} not filed yet{' (' + due + ')' if due else ''}: invoices e-invoicing applies to against their IRN"
	note += f"; {_plural(without, 'invoice')} without one." if without else "."
	short = f"GSTR-1 {month} not filed: e-invoices vs IRN" + (f", {without} without" if without else "")
	return _part("Sales: e-invoices · IRN generated", erp, portal, None, None, short, drill, link, note)


def gstr3b(gstin: str, period: str) -> dict:
	from accounts_intelligence.gst.liability import gstr3b as three

	row = three._row(gstin, period, three._load([gstin]))[0]
	month, label = compare._month(period), "GSTR-3B tax payable (6.1): books · filed"
	link = _link("gstr3b", gstin=gstin, period=period)
	if not row["filed"]:
		if row["status"] == three.UNKNOWN:
			return _part(label, state="unknown", note=f"GSTR-3B {month}: filing status not known", link=link,
						 detail=f"GSTR-3B {month}: filing status not known.")  # fmt: skip
		late = row.get("days_late")
		day = getdate(row["due_date"])
		note = f"GSTR-3B {month} not filed yet: due {day.strftime('%d %b %Y')}"
		note += f" ({_plural(late, 'day')} late)." if late else "."
		short = f"GSTR-3B {month} due {day.strftime('%d %b')}" + (f", {_plural(late, 'day')} late" if late else "")
		return _part(label, state="na", note=short, link=link, detail=note)
	if row["status"] in (three.NOT_WORKED_OUT, three.AWAITING):
		if row["status"] == three.NOT_WORKED_OUT:
			short, note = f"GSTR-3B {month} being worked out", f"GSTR-3B {month} is being worked out."
		else:
			short, note = f"GSTR-3B {month} filed: figures not downloaded", f"GSTR-3B {month} is filed; its figures are not downloaded."
		return _part(label, state="unknown", note=short, link=link, detail=note)
	table = row["tables"].get("6.1") or {}
	erp = _sum(table["books"]) if table.get("books") else None
	portal = _sum(table["filed"]) if table.get("filed") else None
	state = {three.T_TIES: "ok", three.T_DIFFERS: "gap"}.get(table.get("state"), "unknown")
	drill = {side: _drill(f"3b.{side}", gstin, period, table="6.1") for side, v in (("books", erp), ("filed", portal))
			 if v is not None}  # fmt: skip
	drill = {("erp" if k == "books" else "portal"): v for k, v in drill.items()}
	other = [t for t, v in row["tables"].items() if t != "6.1" and v.get("state") == three.T_DIFFERS]
	note = f"Also differing: {', '.join(other)}." if other else None
	return _part(label, erp, portal, None, state, note, drill, link)


def ledger(gstin: str, period: str) -> dict:
	from accounts_intelligence.gst.liability import ledger as credit

	link = _link("ledger", gstin=gstin)
	r = credit.latest_row(gstin, period)
	if not r:
		return _part("Credit ledger: books · rebuilt from the filed returns", state="na",
					 note="No GSTR-3B filed yet", link=link,
					 detail="No GSTR-3B filed yet: the credit ledger starts with the first.")  # fmt: skip
	erp = _sum(r["books_input"]) if r.get("books_input") is not None else None
	portal = _sum(r["closing"]) if r.get("closing") is not None else None
	state = {credit.T_TIES: "ok", credit.T_DIFFERS: "gap", credit.T_NA: "na"}.get(r["state"], "unknown")
	drill = {}
	if erp is not None:
		drill["erp"] = _drill("ledger.books_input", gstin, r["period"])
	if portal is not None:
		drill["portal"] = _drill("ledger.closing", gstin, r["period"])
	why = r.get("why")
	short = {credit.NO_OPENING: "Opening balance not entered", credit.FILED_LATE: "Filed late: compared at the next return"}.get(why, why)
	return _part(f"Credit ledger after GSTR-3B {compare._month(r['period'])}: books · rebuilt", erp, portal, None, state,
				 short, drill, link, (why[:1].upper() + why[1:] + ".") if why else None)  # fmt: skip


def reversals(gstin: str | None, due_rows: list, period: str) -> dict:
	from accounts_intelligence.gst.reversal import DRAFT

	total = {}
	for r in due_rows:
		_add(total, r)
	erp = _sum(total)
	drafts = sum(1 for r in due_rows if r.get("register_status") == DRAFT)
	note = detail = None
	if due_rows:
		note = f"{_plural(len(due_rows), 'reversal')} due" + (f" ({drafts} in draft)" if drafts else "")
		rules = {}
		for r in due_rows:
			rules[r["rule"]] = rules.get(r["rule"], 0) + 1
		detail = (f"{note} up to {compare._month(period)}: "
				  + ", ".join(f"{rule} ({n})" for rule, n in sorted(rules.items())) + ".")  # fmt: skip
	state = "gap" if erp >= gst.tolerance() else "ok"
	return {"label": "Reversals due (Rules 37, 37A, 42 / 43)", "erp": erp, "portal": None, "ims": None,
			"gap": erp if state == "gap" else 0.0, "state": state, "note": note, "note_detail": detail,
			"drill": {"erp": _drill("home.compare", gstin or "", period, row="reversals", side="erp")},
			"link": _link("compare", kind="reversals", gstin=gstin, period=period, view="all", status="due,draft")}  # fmt: skip


def tdstcs(gstin: str, period: str, found: list) -> dict | None:
	"""The TDS / TCS compare row of one GSTIN (found: its tdstcs rows): the months of the return, both kinds; None when
	it has none."""
	from accounts_intelligence.gst.other import tdstcs as credits

	months = tieout.months(gstin, period)
	mine = [r for r in found if r["gstin"] == gstin and r["period"] in months]
	if not mine:
		return None
	books = [(sum(r["books"].values()) if r["books"] is not None else r["total"]["books"]) for r in mine]
	erp = None if None in books else flt(sum(books), 2)
	portal = None if any(r["portal"] is None for r in mine) else flt(sum(r["total"]["portal"] for r in mine), 2)
	notes, unknown = [], []
	if portal is None:
		unknown.append("portal")
		late = sorted({r["period"] for r in mine if r["portal"] is None}, key=periods.key)
		from accounts_intelligence.gst.other import gstr2a

		notes.append("GSTR-2A is off" if not gstr2a.switched_on()
					 else f"GSTR-2A {', '.join(compare._month(p) for p in late)} not downloaded")  # fmt: skip
	if erp is None:
		unknown.append("erp")
		unset = sorted({r["kind"] for r in mine if not r["accounts_set"]})
		if unset:
			notes.append("No receivable account set for " + " / ".join(unset))
		notes += sorted({r["books_note"] for r in mine if r.get("books_note")})
	# T1's own rule (tdstcs.issues): the portal ahead counts from a GSTR-2A downloaded after the month was complete, the
	# books ahead only after it settled (a deductor may file late). A gap T1 still waits for is not known yet (amber),
	# never a red gap; a gap T1 raises is one.
	state = "unknown" if unknown else None
	if not unknown:
		tolerance = gst.tolerance()
		raised, waiting, early = False, set(), set()
		for r in mine:
			judged = credits._t1(r, tolerance)
			if not judged or not any(judged):
				continue
			if (judged[0] and r.get("complete")) or (judged[1] and r["settled"]):
				raised = True
			else:
				(early if judged[0] else waiting).add(r["period"])
		if raised:
			state = "gap"
		elif waiting or early:
			state = "unknown"
			for found, text in ((early, "downloaded before the month was complete: compared once a later download is in"),
								(waiting, "not settled: compared once it settles (a late GSTR-7 / GSTR-8 can still come)")):
				if found:
					months = ", ".join(compare._month(p) for p in sorted(found, key=periods.key))
					notes.append(f"GSTR-2A {months} {text}")
	drill = {}
	if erp is not None:
		drill["erp"] = _drill("home.compare", gstin, period, row="tdstcs", side="erp")
	if portal is not None:
		drill["portal"] = _drill("home.compare", gstin, period, row="tdstcs", side="portal")
	return _part("TDS / TCS credit", erp, portal, None, state,
				 " · ".join(notes) or None, drill, _link("tdstcs", gstin=gstin, period=period), unknown=unknown)  # fmt: skip


def _public(part: dict) -> dict:
	return {k: v for k, v in part.items() if not k.startswith("_")}


def _combine(key: str, parts: dict, gstin: str | None, period: str) -> dict:
	"""One compare row of the GSTINs' parts: one GSTIN's as it is; several summed side by side (a side not known for
	one GSTIN is not known for the company, a side that does not apply to one is left out), each GSTIN's in
	gstins; the note short, note_detail each GSTIN's."""
	if len(parts) == 1:
		(_g, p), = parts.items()
		return {"key": key, **_public(p), "gstins": []}
	out = {"key": key, "label": next(iter(parts.values()))["label"]}
	for side in ("erp", "portal", "ims"):
		values = [p[side] for p in parts.values() if p[side] is not None]
		missing = any(side in p["_unknown"] for p in parts.values())
		out[side] = None if missing or not values else flt(sum(values), 2)
	out["gap"] = flt(out["erp"] - out["portal"], 2) if out["erp"] is not None and out["portal"] is not None else None
	if key == "rcm":  # like for like: each GSTIN's registered suppliers against its GSTR-2B
		gaps = [p["gap"] for p in parts.values()]
		out["gap"] = None if out["portal"] is None or any(g is None for g in gaps) else flt(sum(gaps), 2)
	states = {p["state"] for p in parts.values()}
	out["state"] = next((s for s in ("unknown", "gap", "ok") if s in states), "na")
	pieces = {}  # each short note's parts, with how many GSTINs say it when not all do
	for p in parts.values():
		for piece in (p.get("note") or "").split(" · "):
			if piece:
				pieces[piece] = pieces.get(piece, 0) + 1
	shorts = [piece if n == len(parts) else f"{piece} ({n} of {len(parts)})" for piece, n in pieces.items()]
	out["note"] = _short(" · ".join(shorts)) if shorts else None
	details = [f"{g}: {p.get('note_detail') or p['note']}" for g, p in parts.items() if p.get("note")]
	out["note_detail"] = "\n".join(details) or None
	drill = {}
	if key in ("purchases", "tdstcs", "rcm"):
		drill = {side: _drill("home.compare", "", period, row=key, side=side) for side in ("erp", "portal", "ims")
				 if out[side] is not None}  # fmt: skip
	out["drill"] = drill
	link = dict(next(iter(parts.values()))["link"] or {})
	out["link"] = {"page": link.get("page"), "params": {k: v for k, v in (link.get("params") or {}).items() if k != "gstin"}}
	out["gstins"] = [{"gstin": g, **_public(p)} for g, p in parts.items()]
	return out


# ── needs you ───────────────────────────────────────────────────────────────


def _need(key, title, count, amount=None, tone=AMBER, detail=None, action=None, link=None, gstin=None) -> dict:
	return {"key": key, "title": title, "detail": detail, "count": count, "amount": amount, "tone": tone,
			"action": action, "link": link, "gstin": gstin}  # fmt: skip


def _tax_of(rows) -> float:
	total = {}
	for r in rows:
		_add(total, r)
	return _sum(total)


def _deferred_link(gstin, period, held) -> dict:
	"""The Claims rows of the bills deferred by a person: their tab (Ready, Missed or Stuck; "unclaimed": all three)
	with deferred=1 (only a person's defer reason), or the Stuck tab's defer-reason group when they are all stuck for
	one reason."""
	tabs = {("ready" if r["ready_kind"] != "filed" else "missed") if r["ready_for"] else "stuck" for r in held}
	reasons = {r["defer_reason"] for r in held}
	if tabs == {"stuck"} and len(reasons) == 1:
		return _link("claims", gstin=gstin, tab="stuck", group=f"defer:{reasons.pop()}", to=period)
	return _link("claims", gstin=gstin, tab=tabs.pop() if len(tabs) == 1 else "unclaimed", deferred=1, to=period)


def _left_why(row, on: bool, undone: set) -> str:
	"""Why an IMS document to decide is a person's: what the autopilot never does."""
	ims, portal = row["ims"] or {}, row["portal"] or {}
	if row["ims_status"] != "not_decided" or (ims.get("on_portal") or "No Action") != "No Action":
		return "pending or decided on the portal"
	if portal.get("doc_type") not in ("Invoice", "Debit Note") or portal.get("classification") not in ("B2B", "CDNR"):
		return "credit notes, amendments or e-commerce"
	if portal.get("name") in undone:
		return "taken back from the autopilot"
	return "the bill does not match exactly" if on else "the autopilot is off"


def pending_uploads(rgs) -> dict[str, int]:
	"""{GSTIN: IMS actions decided here and not on the portal yet} (India Compliance's pending upload; every period:
	an upload sends them all)."""
	from accounts_intelligence.gst import ims

	found = dict.fromkeys(rgs, 0)
	for d in frappe.get_all(compare.INWARD, filters={"company_gstin": ["in", list(rgs) or [""]], "is_downloaded_from_ims": 1,
													 "previous_ims_action": ["is", "set"]},
							fields=["company_gstin", "ims_action", "previous_ims_action", "is_declaration_pending_upload"]):  # fmt: skip
		if ims._pending_upload(d):
			found[d.company_gstin] += 1
	return found


def needs_you(gstin, period, rgs, own, status, found, page_rows, pulls, purchases_rows=(), uploads=None,
			  reverse=()) -> list[dict]:  # fmt: skip
	"""Only what autopilot cannot settle, grouped; red first, then by amount. Open up to the period (the buckets' scope):
	each item's link opens the rows it counts."""
	from accounts_intelligence.gst import cache, cases, law, pull, verdict
	from accounts_intelligence.gst import missing as missing_data
	from accounts_intelligence.gst.reversal import DOCTYPE, DRAFT

	items = []
	otp = [g for g in status.get("otp_needed") or [] if g in rgs] if pulls else []
	for g in otp:
		items.append(_need("otp", f"OTP needed for {g}", 1, None, RED,
						   "No valid GST portal session: autopilot cannot download GSTR-2B, IMS or filing status, or upload.",
						   {"label": "Send OTP", "method": API + "request_otp", "args": {"gstin": g}},
						   _link("portal", gstin=g), g))  # fmt: skip
	errors = status.get("errors") or []
	if errors:
		items.append(_need("autopilot_errors", f"Autopilot could not finish: {_plural(len(errors), 'error')} today", len(errors),
						   None, RED, " ".join(errors[:3]) + (f" And {len(errors) - 3} more." if len(errors) > 3 else ""),
						   {"label": "Run autopilot again", "method": API + "autopilot_run", "args": {"gstin": gstin}},
						   _link("portal", gstin=gstin), gstin))  # fmt: skip
	overdue, unknown = verdict.returns(rgs)
	if overdue:
		g, _kind, p = overdue[0]
		items.append(_need("overdue", f"{_plural(len(overdue), 'return')} overdue", len(overdue), None, RED,
						   verdict._named(overdue, len(rgs) > 1) + ".", None, _link("close", gstin=g, period=p)))  # fmt: skip
	if unknown:
		g = unknown[0][0]
		one = len({u[0] for u in unknown}) == 1
		action = ({"label": "Check now", "method": API + "pull_now", "args": {"gstin": g}}
				  if one and pulls and pull.session_valid(g) else None)  # fmt: skip
		items.append(_need("status_unknown", f"{_plural(len(unknown), 'return')} whose filing status is not known",
						   len(unknown), None, AMBER, verdict._named(unknown, len(rgs) > 1) + ".", action,
						   _link("portal", gstin=g if one else gstin)))  # fmt: skip
	due_cases = cases.summary(cases.due(own))  # round 6: notices and applications due within 7 days or overdue
	if due_cases:
		items.append(_need("cases", due_cases["title"], due_cases["count"], due_cases["amount"], due_cases["tone"],
						   due_cases["detail"], None, cases.link(gstin)))  # fmt: skip
	month = compare._month(period)
	if rgs:
		unclaimed = cache.claims_of("Unclaimed", rgs, None, period)
		rows = [r for g in rgs for r in unclaimed[g]["rows"]]
		held = [r for r in rows if (r["defer_reason"] or gst.AWAITING_PORTAL) != gst.AWAITING_PORTAL]
		held_keys = {(r["doctype"], r["name"]) for r in held}
		if held:
			reasons = {}
			for r in held:
				reasons[r["defer_reason"]] = reasons.get(r["defer_reason"], 0) + 1
			items.append(_need("deferred", f"{_plural(len(held), 'bill')} deferred by a person", len(held), _tax_of(held),
							   AMBER, "; ".join(f"{w} ({n})" for w, n in reasons.items()) + ": the autopilot never claims them.",
							   None, _deferred_link(gstin, period, held)))  # fmt: skip
		late = [r for r in rows if r["ready_kind"] == "filed" and r["late_ok"] and (r["doctype"], r["name"]) not in held_keys]
		if late:
			doctypes = {r["doctype"] for r in late}
			action = ({"label": "Claim late", "method": API + "claim_late",
					   "args": {"doctype": late[0]["doctype"], "names": [r["name"] for r in late]}}
					  if len(doctypes) == 1 else None)  # fmt: skip
			items.append(_need("late_claims", f"{_plural(len(late), 'bill')} missed in a filed return to claim late",
							   len(late), _tax_of(late), AMBER,
							   "Each goes into the first open GSTR-3B: the autopilot claims only bills ready for an open return.",
							   action, _link("claims", gstin=gstin, tab="missed", to=period)))  # fmt: skip
		stuck = [r for r in rows if r["no_document"] and not r["ready_for"] and (r["doctype"], r["name"]) not in held_keys]
		if stuck:
			items.append(_need("not_on_portal", f"{_plural(len(stuck), 'bill')} not on the portal: supplier has not filed",
							   len(stuck), _tax_of(stuck), AMBER,
							   f"No supplier document in GSTR-2B or IMS, up to {month}: ask the supplier to file, then autopilot "
							   "links and claims them.", None,
							   _link("claims", gstin=gstin, tab="stuck", nodoc=1, to=period)))  # fmt: skip
		portal_only = cache.claims_of("Portal only", rgs, None, period)
		alone = [r for g in rgs for r in portal_only[g]["rows"] if r.get("ims_action") != "Rejected"]
		if alone:
			items.append(_need("not_in_books", f"{_plural(len(alone), 'portal document')} not in the books", len(alone),
							   _tax_of(alone), AMBER,
							   f"In GSTR-2B or IMS up to {month} with no bill: book the bill, or reject it in IMS.", None,
							   _link("claims", gstin=gstin, tab="portal", to=period)))  # fmt: skip
	decide = compare.filtered(list(purchases_rows), "purchases", preset="ims_decide")
	if decide:
		on, why = compare.autopilot_on(), {}
		undone = set().union(*(compare.taken_back(g, [r["portal"]["name"] for r in decide if r["gstin"] == g])
							   for g in {r["gstin"] for r in decide}))  # fmt: skip
		for r in decide:
			reason = _left_why(r, on, undone)
			why[reason] = why.get(reason, 0) + 1
		items.append(_need("ims_decide", f"{_plural(len(decide), 'IMS document')} to decide", len(decide),
						   _tax_of(r["portal"]["heads"] for r in decide), AMBER,
						   "; ".join(f"{n} {w}" for w, n in why.items()) + ": accept, keep pending or reject each.", None,
						   _link("compare", **IMS_DECIDE, gstin=gstin, period=period)))  # fmt: skip
	uploads = pending_uploads(rgs) if uploads is None else uploads
	for g, n in uploads.items():
		if not n:
			continue
		action = ({"label": "Upload to IMS", "method": API + "ims_upload", "args": {"gstin": g}}
				  if pulls and pull.session_valid(g) else None)  # fmt: skip
		items.append(_need("ims_upload", f"{_plural(n, 'IMS action')} of {g} to upload", n, None, AMBER,
						   "Decided here, not on the portal yet.", action, _link("ims", gstin=g, view="upload"), g))  # fmt: skip
	drafts = frappe.get_all(DOCTYPE, filters={"gstin": ["in", rgs or [""]], "status": DRAFT},
							fields=["name", "journal_entry", *HEADS])  # fmt: skip
	if drafts:
		entries = {d.journal_entry or d.name for d in drafts}
		items.append(_need("reversal_drafts", f"{_plural(len(entries), 'reversal draft')} to post", len(entries),
						   _tax_of(drafts), AMBER,
						   "Draft journal entries of reversals (Reversal Of ITC): submit each, or delete it.", None,
						   _link("reversals", gstin=gstin, state="due")))  # fmt: skip
	due = [r for r in page_rows if r.get("register_status") != DRAFT]
	if due:
		items.append(_need("reversals_due", f"{_plural(len(due), 'reversal')} to book", len(due), _tax_of(due),
						   RED if any(r.get("severity") == RED for r in due) else AMBER,
						   f"Due up to {month} and not drafted: " + ", ".join(sorted({r["rule"] for r in due})) + ".", None,
						   _link("compare", kind="reversals", gstin=gstin, period=period, view="all", status="due")))  # fmt: skip
	issues = [i for i in found if i["area"] != "data" and i["code"] not in COVERED and not i["explained"]
			  and i["severity"] == RED]  # fmt: skip
	if issues:
		codes = {}
		for i in issues:
			codes[i["code"]] = codes.get(i["code"], 0) + 1
		items.append(_need("issues", f"{_plural(len(issues), 'red issue')} to fix or explain", len(issues), None, RED,
						   ", ".join(f"{c} ({n})" for c, n in sorted(codes.items())) + ".", None,
						   _link("issues", gstin=gstin)))  # fmt: skip
	watch = law.need(found, gstin, period)  # round 6: amber law checks (Rule 86B, 17(5), credit notes in IMS), up to the period
	if watch:
		items.append(_need("law_checks", watch["title"], watch["count"], watch["amount"], AMBER, watch["detail"], None,
						   watch["link"]))  # fmt: skip
	data = [i for i in found if i["area"] == "data" and i["code"] not in ("D8", "D2")
			and not (i["code"] == "D6" and i["gstin"] in otp)]  # fmt: skip
	if data:
		codes = {}
		for i in data:
			codes[i["code"]] = codes.get(i["code"], 0) + 1
		detail = "; ".join(f"{missing_data.LABELS.get(c, c)} ({n})" for c, n in sorted(codes.items())) + "."
		items.append(_need("data_missing", f"{_plural(len(data), 'data item')} missing", len(data), None,
						   RED if any(i["severity"] == RED for i in data) else AMBER, detail, None,
						   _link("portal", gstin=gstin)))  # fmt: skip
	items += list(reverse)  # reverse charge: tax short in a filed return, documents with no bill (reverse_charge.needs)
	items.sort(key=lambda i: (i["tone"] != RED, -flt(i["amount"]), -i["count"]))
	return items


# ── buckets, header, alerts ─────────────────────────────────────────────────

IMS_DECIDE = {"kind": "purchases", "view": "all", "scope": "open", "preset": "ims_decide"}
BUCKETS = (
	("claimable_now", "Claimable now", "purchases", {"preset": "claimable"}),
	("claimable_after_fix", "Claimable after a fix", "purchases", {"preset": "needs_fix"}),
	("ims_pending", "IMS action pending", "purchases", {"preset": "ims_decide"}),
	("missing_in_2b", "Missing in GSTR-2B", "purchases", {"status": "missing_in_2b"}),
	("missing_in_books", "Missing in the books", "purchases", {"status": "missing_in_books"}),
	("reversed_ineligible", "Reversed or ineligible", "reversals", {"status": "booked,reclaim_due"}),
)


def buckets(grid: dict, gstin, period) -> list[dict]:
	"""Where the ITC stands, open up to the period (grid: Compare's scope "open" purchases, the reversals of the
	period), in the order the accountant acts on it; filter: the compare arguments that list exactly these rows."""
	out, note = [], compare.scope_label(period)
	for key, label, kind, args in BUCKETS:
		rows = compare.filtered(grid[kind], kind, status=args.get("status"), preset=args.get("preset"))
		itc, taxable = {}, 0.0
		for r in rows:
			if r["erp"]:
				_add(itc, r["erp"]["itc_heads"] or r["erp"]["heads"])
				taxable += flt(r["erp"]["taxable"])
			elif r["portal"]:
				_add(itc, r["portal"]["heads"])
				taxable += flt(r["portal"]["taxable"])
		out.append({"key": key, "label": label, "count": len(rows), "taxable": flt(taxable, 2),
					"itc": {h: flt(itc.get(h), 2) for h in HEADS}, "note": note,
					"filter": {"kind": kind, "gstin": gstin, "period": period, "view": "all", "scope": "open", **args}})  # fmt: skip
	return out


def header(rgs, period, uploads=None) -> dict:
	from accounts_intelligence.gst import due, filing

	generated, filed, dues = [], [], []
	for g in rgs:
		rp = periods.return_period(g, period)
		months = tieout.months(g, rp)
		logs = frappe.get_all("GSTR Import Log", filters={"gstin": g, "return_type": "GSTR2b", "return_period": ["in", months],
								"request_id": ["in", ["", None]]}, fields=["return_period", "last_updated_on", "modified"])  # fmt: skip
		generated.append(max(get_datetime(log.last_updated_on or log.modified) for log in logs)
						 if {log.return_period for log in logs} >= set(months) else None)  # fmt: skip
		due_on = due.gstr3b(g, rp)
		dues.append(due_on)
		if periods.is_filed(g, rp):
			filed.append(True)
		else:
			filed.append(False if filing.is_known(g, "GSTR-3B", rp, due_on, False, getdate()) else "unknown")
	uploads = pending_uploads(rgs) if uploads is None else uploads
	return {
		"period": period,
		"scope": "open",
		"scope_label": compare.scope_label(period),
		"gstr2b_generated_on": str(min(generated)) if generated and None not in generated else None,
		"ims_not_pushed": sum(uploads.values()),
		"gstr3b_filed": ("unknown" if "unknown" in filed else all(filed)) if filed else False,
		"due_date": str(min(dues)) if dues else None,
	}


def alerts(rgs, period, parts, found) -> list[dict]:
	from accounts_intelligence.gst import due
	from accounts_intelligence.gst.sales import gstr1

	out, today = [], getdate()
	stale = [i for i in found if i["code"] == "D5" and i["gstin"] in rgs]
	for i in stale:
		out.append({"key": "gstr2b_stale", "tone": AMBER, "text": i["message"], "gstin": i["gstin"], "period": i["period"],
					"amounts": None, "link": _link("portal", gstin=i["gstin"])})  # fmt: skip
	from accounts_intelligence.gst import notice_risk

	for g, p in (parts.get("purchases") or {}).items():
		if p["portal"] is not None and flt(p["erp"] - p["portal"]) >= gst.tolerance():
			rp = periods.return_period(g, period)
			# P2-6: a DRC-01C notice risk only near or past the rule 88D threshold (notice_risk.THRESHOLDS)
			notice = notice_risk.judge(p["erp"] - p["portal"], p["portal"])
			limit = f"₹{notice_risk.THRESHOLDS['amount'] / 100_000:g} lakh and {notice_risk.THRESHOLDS['percent']}%"
			risk = {"red": f"DRC-01C notice risk (rule 88D: past {limit}).",
					"amber": f"near the DRC-01C threshold (rule 88D: {limit}).",
					None: "ITC beyond GSTR-2B (section 16(2)(aa))."}[notice]  # fmt: skip
			out.append({"key": "itc_over_2b", "tone": RED, "gstin": g, "period": rp, "notice": notice,
						"text": f"ITC claimed in GSTR-3B {compare._month(rp)} 4(A)(5) {gst.money(p['erp'])} is more than GSTR-2B "
								f"{gst.money(p['portal'])} by {gst.money(p['erp'] - p['portal'])}: {risk}",
						"amounts": {"claimed": p["erp"], "gstr2b": p["portal"], "excess": flt(p["erp"] - p["portal"], 2)},
						"link": _link("compare", kind="purchases", gstin=g, period=rp, status="missing_in_2b")})  # fmt: skip
	changed = [i for i in found if i["code"] in ("R14", "S2", "R16") and not i["explained"] and i["gstin"] in rgs]
	if changed:
		out.append({"key": "document_changed", "tone": AMBER, "gstin": None, "period": None, "amounts": None,
					"text": f"{_plural(len(changed), 'document')} changed after it was claimed, filed or locked.",
					"link": _link("issues")})  # fmt: skip
	for g in rgs:
		rp = periods.return_period(g, period)
		one = gstr1.row_of(g, rp)
		soon = []
		if one["status"] in (gstr1.NOT_DUE, gstr1.DUE) and one.get("due_date"):
			soon.append(("GSTR-1", getdate(one["due_date"])))
		if not periods.is_filed(g, rp):
			soon.append(("GSTR-3B", due.gstr3b(g, rp)))
		for kind, day in soon:
			days = (day - today).days
			if 0 <= days <= DUE_SOON:
				out.append({"key": "due_soon", "tone": AMBER, "gstin": g, "period": rp, "amounts": None,
							"text": f"{kind} {compare._month(rp)} of {g} is due on {day.strftime('%d %b %Y')} "
									f"({'today' if not days else _plural(days, 'day')}).",
							"link": _link("gstr1" if kind == "GSTR-1" else "gstr3b", gstin=g, period=rp)})  # fmt: skip
	out.sort(key=lambda a: a["tone"] != RED)
	return out


# ── home ────────────────────────────────────────────────────────────────────


def home(gstin: str | None = None, period: str | None = None) -> dict:
	"""The Home screen (module docstring)."""
	from accounts_intelligence.gst import breakup, cache, reverse_charge, views
	from accounts_intelligence.gst import verdict as answer
	from accounts_intelligence.gst.reversal import RULES, rule37
	from accounts_intelligence.gst.reversal import view as reversal_view

	period = period or compare.default_period()
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	enabled = gst.enabled()
	with periods.once():
		if enabled:
			# read-only: each reversal rule worked out once for the issues behind the verdict, the reversal rows and the
			# warnings, Rule 37 with the warnings' days ahead first so that its one run serves every call (periods.once)
			rule37.work_out(gst.company_gstins(gst.site_company()), None, ahead=compare.WARNING_DAYS)
		verdict = breakup.mark_verdict(answer.verdict(gstin), gstin)
		own, rgs = views._gstins(gstin), compare.return_gstins(gstin)
		status = autopilot_status(gstin)
		note = None
		if gstin and enabled and gst.is_isd(gstin):
			note = _("{0} is an input service distributor: it files no GSTR-1 / GSTR-3B; its credit is on the ISD page.").format(gstin)
		result = {"verdict": verdict, "period": period, "compare": [], "needs_you": [], "autopilot": status, "note": note,
				  "buckets": [], "header": None, "alerts": []}  # fmt: skip
		if not enabled:
			return result
		found = [i for items in cache.issues_of(own).values() for i in items] if own else []
		pulls = bool(cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled")))
		page_rows, grid, parts, reverse = [], {"purchases": [], "sales": [], "reversals": []}, {}, {}
		if rgs:
			listed_all = reversal_view.reversals(gstin if len(rgs) == 1 and gstin else None, None, "all")["rows"]
			warned = compare.warnings(rgs)
			grid["purchases"] = compare.rows_of("purchases", rgs, period, "open")
		for g in rgs:
			rp = periods.return_period(g, period)
			listed = [r for r in listed_all if r.get("gstin") == g]
			due_rows = [r for r in listed if r["state"] == "due" and r["rule"] in RULES and compare.up_to(r, rp)]
			page_rows += due_rows
			sales_rows = compare.sales_rows(g, rp)
			grid["sales"] += sales_rows
			grid["reversals"] += compare.reversal_rows(g, rp, listed=listed, warned=warned[g])
			for key, fn in (("purchases", lambda: purchases(g, rp)), ("sales", lambda: sales(g, rp, sales_rows)),
							("gstr3b", lambda: gstr3b(g, rp)), ("ledger", lambda: ledger(g, rp)),
							("reversals", lambda: reversals(g, due_rows, rp))):  # fmt: skip
				parts.setdefault(key, {})[g] = fn()
			reverse[g] = reverse_charge.statement(g, None, rp)
			part = reverse_charge.home_part(g, rp, reverse[g])
			if part:
				parts.setdefault("rcm", {})[g] = part
		uploads = pending_uploads(rgs)
		if rgs:
			from accounts_intelligence.gst.other import tdstcs as credits

			found_credits = credits.work_out(rgs)
			for g in rgs:
				part = tdstcs(g, periods.return_period(g, period), found_credits)
				if part:
					parts.setdefault("tdstcs", {})[g] = part
			keys = ("purchases", *(("rcm",) if parts.get("rcm") else ()), "sales", "gstr3b", "ledger",
					*(("tdstcs",) if parts.get("tdstcs") else ()))  # fmt: skip
			result["compare"] = [_combine(key, parts[key], gstin, period) for key in keys]
			row = reversals(rgs[0] if len(rgs) == 1 else None, page_rows, period)
			result["compare"].append({"key": "reversals", **row, "gstins": []})
			result["buckets"] = buckets(grid, gstin, period)
			result["header"] = header(rgs, period, uploads)
			result["alerts"] = alerts(rgs, period, parts, found)
		result["needs_you"] = needs_you(gstin, period, rgs, own, status, found, page_rows, pulls, grid["purchases"], uploads,
										 reverse_charge.needs(reverse, gstin))  # fmt: skip
	return result


# ── drill: breakup figure "home.compare" ────────────────────────────────────


def figure(ask) -> dict:
	"""The documents behind a home compare figure (row, side in extra): purchases erp (the register's 4(A)(5)),
	portal (GSTR-2B), ims (IMS accepted); sales erp / portal (invoices e-invoicing applies to / with a live IRN);
	reversals erp (the Reversals page's due rows up to the period); tdstcs erp / portal (tdstcs_figure); rcm erp (the
	return's reverse-charge bills, their tax) / portal (the reverse-charge documents of GSTR-2B)."""
	from accounts_intelligence.gst import breakup, reverse_charge
	from accounts_intelligence.gst.reversal import RULES
	from accounts_intelligence.gst.reversal import view as reversal_view

	row, side = ask.args.get("row"), ask.args.get("side")
	rows, total = [], {}
	if row == "reversals" and side == "erp":
		for g in ask.gstins:
			rp = periods.return_period(g, ask.period) if periods.is_valid(ask.period) else None
			for r in reversal_view.reversals(g, None, "due")["rows"]:
				if r["rule"] not in RULES or (rp and not compare.up_to(r, rp)):
					continue
				doctype = r["reference_doctype"] or ("Journal Entry" if r["journal_entry"] else "")
				rows.append(breakup.row(doctype, r["reference_name"] or r["journal_entry"] or r["period_due"], r.get("invoice_date"),
										r, f"{r['rule']} due in {r['period_due']}: {r['why']}"[:300], party=r.get("supplier_name"),
										party_gstin=r.get("supplier_gstin"), document_no=r.get("bill_no"), keys=HEADS))  # fmt: skip
		return {"total": breakup.total_of(rows, HEADS), "rows": rows, "title": "Reversals due"}
	if not periods.is_valid(ask.period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(ask.period))
	if row == "tdstcs" and side in ("erp", "portal"):
		return tdstcs_figure(ask, side)
	for g in ask.gstins:
		rp = periods.return_period(g, ask.period)
		months = tieout.months(g, rp)
		if row == "purchases" and side == "erp":
			rows += breakup.register_rows(g, rp, "4A:OTH")
			_add(total, tieout.books(g, rp)["4A"]["OTH"])
		elif row == "purchases" and side == "portal":
			rows += breakup.gstr2b_rows(g, months, HEADS)
		elif row == "purchases" and side == "ims":
			rows += [breakup.row(compare.INWARD, d.name, d.bill_date, red.signed(d), f"IMS Accepted: {d.doc_type}",
								 party=d.supplier_name, party_gstin=d.supplier_gstin, document_no=d.bill_no, keys=HEADS)
					 for d in ims_accepted(g, months)]  # fmt: skip
		elif row == "rcm" and side == "erp":
			rows += breakup.bill_rows("Purchase Invoice", reverse_charge.bill_names(g, months), pick=lambda b: b.tax,
									  note="3.1(d): tax to pay under reverse charge", tag="rcm")  # fmt: skip
		elif row == "rcm" and side == "portal":
			rows += reverse_charge.document_rows(g, months)
		elif row == "sales" and side in ("erp", "portal"):
			wanted = ("matched",) if side == "portal" else ("matched", "missing_irn")
			for r in compare.sales_rows(g, rp):
				if r["status"] in wanted:
					e = r["erp"]
					rows.append(breakup.row("Sales Invoice", e["name"], e["date"], {"taxable": e["taxable"], **e["heads"]},
											f"IRN {r['einvoice']['irn']}" if r["status"] == "matched" else r["why"],
											party=r["party"], party_gstin=r["party_gstin"], keys=HEADS))  # fmt: skip
		else:
			frappe.throw(_("{0} {1} is not a figure of Home.").format(row, side))
	title = {"erp": "books", "portal": "GSTR-2B" if row in ("purchases", "rcm") else "IRN generated",
			 "ims": "IMS accepted"}[side]  # fmt: skip
	return {"total": total if row == "purchases" and side == "erp" else breakup.total_of(rows, HEADS), "rows": rows,
			"title": f"Home: {row}, {title}"}  # fmt: skip


def tdstcs_figure(ask, side) -> dict:
	"""Home's TDS / TCS figures: erp, the receivable accounts' entries of the return's months, net, voucher by voucher
	(tdstcs.books_rows: the same entries the row sums), both kinds; portal, the GSTR-2A documents. Every amount is in
	one column (the value column) once a kind is compared on its total (one account holds every head), as the TDS / TCS
	page's figure is; else per head."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.other import tdstcs as credits

	rows, by_head = [], True
	found = credits.work_out(ask.gstins)
	for g in ask.gstins:
		months = tieout.months(g, periods.return_period(g, ask.period))
		for r in found:
			if r["gstin"] != g or r["period"] not in months:
				continue
			if side == "portal":
				breakup._need(r["portal"], f"{r['kind']} on the portal (GSTR-2A of {r['period']})")
				rows += breakup.tdstcs_portal_rows(g, r["period"], r["kind"])
			elif r["accounts_set"]:
				breakup._need(r["total"]["books"], f"{r['kind']} in the books ({r['period']})")
				got, heads = credits.books_rows(g, r["period"], r["kind"])
				rows += got
				by_head = by_head and heads
	if not by_head:
		for r in rows:
			r["taxable"] = flt(flt(r["taxable"]) + sum(flt(r[h]) for h in HEADS), 2)
			r.update(dict.fromkeys(HEADS, 0.0))
	keys = HEADS if by_head else ("taxable",)
	title = "receivable in the books" if side == "erp" else "credit in GSTR-2A"
	return {"total": breakup.total_of(rows, keys), "rows": rows, "title": f"Home: TDS / TCS {title}"}
