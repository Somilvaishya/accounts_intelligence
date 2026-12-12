"""Home (round 5, plan "Home and Compare"): is GST in order; ERP vs GST portal vs IMS for one return period at a glance;
the few things that need a person (autopilot does the rest); the period's buckets, header and alerts. Every figure is
read from the code the existing page reads it from (nothing is worked out another way); TDS / TCS is left out (owner,
2026-12-12: it moves to a system of its own). Nothing here writes.

compare rows (amounts are tax: IGST + CGST + SGST + cess; "na" when the comparison does not apply yet, "unknown" when
a side should be here and is not, never 0):
	purchases  the claim register's 4(A)(5) "all other ITC" of the return (the Table 4 page's books) | GSTR-2B ITC
	           available of the return's months, not reverse charge, credit notes less, an amendment as amended less
	           original (GSTR-9 8A's rule, by month) | IMS documents of the months Accepted (the IMS page's)
	sales      GSTR-1 books | filed (the GSTR-1 page's stored totals) once filed with its figures; before, the invoices
	           e-invoicing applies to | those with a live IRN
	gstr3b     6.1 tax payable, books | filed (the GSTR-3B page's table 6.1)
	ledger     the credit ledger's books input | closing rebuilt from the filed returns, after the latest return filed
	           up to the period (the Credit ledger page's row)
	reversals  the Reversals page's due rows (Rules 37, 37A, 42 / 43; drafts of Rules 42 / 43 included, as it shows them)
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import compare, periods, red, tieout

RED, AMBER = "red", "amber"
HEADS = red.HEADS
LEFT_OUT = frozenset({"T1", "T2", "D13"})  # TDS / TCS (owner, 2026-12-12)
COVERED = frozenset({"R6", "R7", "R8", "V1", "V3", "V4"})  # issues another needs-you item lists
DUE_SOON = 5  # days
DID = ("linked", "accepted", "uploaded", "claimed", "drafts")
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


def _part(label, erp=None, portal=None, ims=None, state=None, note=None, drill=None, link=None) -> dict:
	gap = flt(erp - portal, 2) if erp is not None and portal is not None else None
	if state is None:
		state = "gap" if gap is not None and abs(gap) >= gst.tolerance() else ("ok" if gap is not None else "unknown")
	return {"label": label, "erp": erp, "portal": portal, "ims": ims, "gap": gap, "state": state, "note": note,
			"drill": drill or {}, "link": link}  # fmt: skip


def gstr2b_state(gstin: str, months) -> tuple[str | None, str | None]:
	"""(None, None) when GSTR-2B of every month is downloaded; ("na", why) while a month's is not out yet (the 14th of
	the next month); ("unknown", why) when one that is out is not downloaded."""
	from accounts_intelligence.gst import missing

	downloaded = set(frappe.get_all("GSTR Import Log", filters={"gstin": gstin, "return_type": "GSTR2b",
								  "return_period": ["in", list(months)], "request_id": ["in", ["", None]]},
								  pluck="return_period"))  # fmt: skip
	waiting = [m for m in months if m not in downloaded]
	if not waiting:
		return None, None
	label = lambda found: ", ".join(compare._month(m) for m in found)  # noqa: E731
	late = [m for m in waiting if getdate() > missing._following(m, 14)]
	if late:
		return "unknown", f"GSTR-2B {label(late)} is not downloaded."
	return "na", f"GSTR-2B {label(waiting)} comes on {missing._following(waiting[-1], 14).strftime('%d %b %Y')}."


def ims_accepted(gstin: str, months) -> list:
	"""The GSTIN's IMS documents of the months (the IMS page's period filter) whose action is Accepted."""
	return frappe.db.sql(
		f"""
		select {", ".join(compare.FIELDS)} from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_ims = 1 and ims_action = 'Accepted'
			and (return_period_2b in %(months)s or sup_return_period in %(months)s)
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
	state, note = gstr2b_state(gstin, months)
	portal = None if state else _sum(gstr2b_total(gstin, months))
	ims = _sum(_ims_sum(gstin, months)) if _ims_known(gstin) else None
	drill = {"erp": _drill("table4.books", gstin, period, part="4A:OTH")}
	if portal is not None:
		drill["portal"] = _drill("home.compare", gstin, period, row="purchases", side="portal")
	if ims is not None:
		drill["ims"] = _drill("home.compare", gstin, period, row="purchases", side="ims")
	if ims is None:
		note = " ".join(x for x in (note, "IMS is not downloaded.") if x)
	return _part("Purchases: ITC claimed (4(A)(5)) · GSTR-2B · IMS accepted", erp, portal, ims, state, note, drill,
				 _link("compare", kind="purchases", gstin=gstin, period=period))  # fmt: skip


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
		note = (f"GSTR-1 {month} is filed; its figures are not downloaded." if status == gstr1.FILED_NO_DATA
				else f"GSTR-1 {month} is not compared with the books yet: recompute it.")  # fmt: skip
		return _part("Sales: books · GSTR-1 filed", books, None, None, "unknown", note,
					 {"erp": _drill("gstr1.books", gstin, period)} if books is not None else {}, link)  # fmt: skip
	rows = compare.sales_rows(gstin, period) if rows is None else rows
	einvoiced = [r for r in rows if r["status"] in ("matched", "missing_irn")]
	due = f"due {getdate(row['due_date']).strftime('%d %b %Y')}" if row.get("due_date") else ""
	if not einvoiced:
		return _part("Sales: books · GSTR-1 filed", books, None, None, "na",
					 f"GSTR-1 {month} not filed yet ({status.lower()}{', ' + due if due else ''}); no e-invoice applies.",
					 {"erp": _drill("gstr1.books", gstin, period)} if books is not None else {}, link)  # fmt: skip
	erp = flt(sum(r["erp"]["tax"] for r in einvoiced), 2)
	portal = flt(sum(r["erp"]["tax"] for r in einvoiced if r["status"] == "matched"), 2)
	without = sum(1 for r in einvoiced if r["status"] == "missing_irn")
	drill = {side: _drill("home.compare", gstin, period, row="sales", side=side) for side in ("erp", "portal")}
	note = f"GSTR-1 {month} not filed yet{' (' + due + ')' if due else ''}: invoices e-invoicing applies to against their IRN"
	note += f"; {_plural(without, 'invoice')} without one." if without else "."
	return _part("Sales: e-invoices · IRN generated", erp, portal, None, None, note, drill, link)


def gstr3b(gstin: str, period: str) -> dict:
	from accounts_intelligence.gst.liability import gstr3b as three

	row = three._row(gstin, period, three._load([gstin]))[0]
	month, label = compare._month(period), "GSTR-3B tax payable (6.1): books · filed"
	link = _link("gstr3b", gstin=gstin, period=period)
	if not row["filed"]:
		if row["status"] == three.UNKNOWN:
			return _part(label, state="unknown", note=f"GSTR-3B {month}: filing status not known.", link=link)
		late = row.get("days_late")
		note = f"GSTR-3B {month} not filed yet: due {getdate(row['due_date']).strftime('%d %b %Y')}"
		note += f" ({_plural(late, 'day')} late)." if late else "."
		return _part(label, state="na", note=note, link=link)
	if row["status"] in (three.NOT_WORKED_OUT, three.AWAITING):
		note = (f"GSTR-3B {month} is being worked out." if row["status"] == three.NOT_WORKED_OUT
				else f"GSTR-3B {month} is filed; its figures are not downloaded.")  # fmt: skip
		return _part(label, state="unknown", note=note, link=link)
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
	rows = [r for r in credit.credit_ledger(gstin)["rows"] if periods.key(r["period"]) <= periods.key(period)]
	if not rows:
		return _part("Credit ledger: books · rebuilt from the filed returns", state="na",
					 note="No GSTR-3B filed yet: the credit ledger starts with the first.", link=link)  # fmt: skip
	r = rows[-1]
	erp = _sum(r["books_input"]) if r.get("books_input") is not None else None
	portal = _sum(r["closing"]) if r.get("closing") is not None else None
	state = {credit.T_TIES: "ok", credit.T_DIFFERS: "gap", credit.T_NA: "na"}.get(r["state"], "unknown")
	drill = {}
	if erp is not None:
		drill["erp"] = _drill("ledger.books_input", gstin, r["period"])
	if portal is not None:
		drill["portal"] = _drill("ledger.closing", gstin, r["period"])
	return _part(f"Credit ledger after GSTR-3B {compare._month(r['period'])}: books · rebuilt", erp, portal, None, state,
				 r.get("why"), drill, link)  # fmt: skip


def reversals(gstin: str | None, due_rows: list, period: str) -> dict:
	from accounts_intelligence.gst.reversal import DRAFT

	total = {}
	for r in due_rows:
		_add(total, r)
	erp = _sum(total)
	drafts = sum(1 for r in due_rows if r.get("register_status") == DRAFT)
	note = f"{_plural(len(due_rows), 'reversal')} due" + (f" ({drafts} in draft)." if drafts else ".") if due_rows else None
	state = "gap" if erp >= gst.tolerance() else "ok"
	return {"label": "Reversals due (Rules 37, 37A, 42 / 43)", "erp": erp, "portal": None, "ims": None,
			"gap": erp if state == "gap" else 0.0, "state": state, "note": note,
			"drill": {"erp": _drill("home.compare", gstin or "", period, row="reversals", side="erp")},
			"link": _link("reversals", gstin=gstin, state="due")}  # fmt: skip


def _combine(key: str, parts: dict, gstin: str | None, period: str) -> dict:
	"""One compare row of the GSTINs' parts: one GSTIN's as it is; several summed side by side (a side not known for
	a GSTIN whose comparison applies is not known for the company), each GSTIN's in gstins."""
	if len(parts) == 1:
		(_g, p), = parts.items()
		return {"key": key, **p, "gstins": []}
	out = {"key": key, "label": next(iter(parts.values()))["label"]}
	for side in ("erp", "portal", "ims"):
		values = [p[side] for p in parts.values() if p[side] is not None]
		missing = any(p[side] is None and p["state"] != "na" for p in parts.values())
		out[side] = None if missing or not values else flt(sum(values), 2)
	out["gap"] = flt(out["erp"] - out["portal"], 2) if out["erp"] is not None and out["portal"] is not None else None
	states = {p["state"] for p in parts.values()}
	out["state"] = next((s for s in ("unknown", "gap", "ok") if s in states), "na")
	notes = [f"{g}: {p['note']}" for g, p in parts.items() if p.get("note")]
	out["note"] = " ".join(notes) or None
	drill = {}
	if key == "purchases":
		drill = {side: _drill("home.compare", "", period, row="purchases", side=side) for side in ("erp", "portal", "ims")
				 if out[side] is not None}  # fmt: skip
	out["drill"] = drill
	link = dict(next(iter(parts.values()))["link"] or {})
	out["link"] = {"page": link.get("page"), "params": {k: v for k, v in (link.get("params") or {}).items() if k != "gstin"}}
	out["gstins"] = [{"gstin": g, **p} for g, p in parts.items()]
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


def needs_you(gstin, period, rgs, own, status, found, page_rows, pulls) -> list[dict]:
	"""Only what autopilot cannot settle, grouped; red first, then by amount."""
	from accounts_intelligence.gst import cache, ims, pull, verdict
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
							   None, _link("claims", gstin=gstin, tab="stuck", to=period)))  # fmt: skip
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
	decide, upload = [], {}
	for g in rgs:
		found_ims = ims.rows(g, "all")
		rows = [r for r in found_ims["rows"] if ims._view(r, "decide")]
		if status.get("on"):
			taken = autopilot_takes(g, [r["name"] for r in rows])
			rows = [r for r in rows if r["name"] not in taken]
		decide += rows
		if found_ims["counts"]["upload"]:
			upload[g] = found_ims["counts"]["upload"]
	if decide:
		why = {}
		for r in decide:
			why[_left_why(r)] = why.get(_left_why(r), 0) + 1
		items.append(_need("ims_decide", f"{_plural(len(decide), 'IMS document')} to decide", len(decide),
						   _tax_of(decide), AMBER,
						   "; ".join(f"{n} {w}" for w, n in why.items()) + ": accept, keep pending or reject each.", None,
						   _link("ims", gstin=gstin, view="decide")))  # fmt: skip
	for g, n in upload.items():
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
						   "Due and not drafted: " + ", ".join(sorted({r["rule"] for r in due})) + ".", None,
						   _link("reversals", gstin=gstin, state="due")))  # fmt: skip
	issues = [i for i in found if i["area"] not in ("data", "tdstcs") and i["code"] not in LEFT_OUT | COVERED
			  and not i["explained"] and i["severity"] == RED]  # fmt: skip
	if issues:
		codes = {}
		for i in issues:
			codes[i["code"]] = codes.get(i["code"], 0) + 1
		items.append(_need("issues", f"{_plural(len(issues), 'red issue')} to fix or explain", len(issues), None, RED,
						   ", ".join(f"{c} ({n})" for c, n in sorted(codes.items())) + ".", None,
						   _link("issues", gstin=gstin)))  # fmt: skip
	data = [i for i in found if i["area"] == "data" and i["code"] not in LEFT_OUT | {"D8", "D2"}
			and not (i["code"] == "D6" and i["gstin"] in otp)]  # fmt: skip
	if data:
		codes = {}
		for i in data:
			codes[i["code"]] = codes.get(i["code"], 0) + 1
		detail = "; ".join(f"{missing_data.LABELS.get(c, c)} ({n})" for c, n in sorted(codes.items())) + "."
		items.append(_need("data_missing", f"{_plural(len(data), 'data item')} missing", len(data), None,
						   RED if any(i["severity"] == RED for i in data) else AMBER, detail, None,
						   _link("portal", gstin=gstin)))  # fmt: skip
	items.sort(key=lambda i: (i["tone"] != RED, -flt(i["amount"]), -i["count"]))
	return items


def autopilot_takes(gstin: str, names) -> set[str]:
	"""The IMS documents (of names) the autopilot accepts on its next run, by its own rule (autopilot._accept's selection
	and _not_exact): "No Action" here and on the portal, an invoice or debit note of B2B / CDNR, no amendment, no
	declaration waiting, linked to one submitted B2B bill under control that matches it exactly, not deferred for
	another reason, its IMS period open, the guards allowing."""
	from collections import Counter

	from accounts_intelligence.gst import autopilot, bills, ims

	docs = [
		d
		for d in frappe.get_all(compare.INWARD, filters={"name": ["in", list(names) or [""]], "company_gstin": gstin,
							   "ims_action": "No Action", "link_doctype": autopilot.PI, "link_name": ["is", "set"]},
							   fields=autopilot.INWARD_FIELDS)  # fmt: skip
		if (d.previous_ims_action or "No Action") == "No Action" and d.classification in autopilot.ACCEPT_CLASSES
		and d.doc_type in autopilot.ACCEPT_TYPES and not d.is_amended and not d.is_declaration_pending_upload
	]
	if not docs:
		return set()
	linked = list({d.link_name for d in docs})
	found, taxable = bills.load(autopilot.PI, linked), autopilot._taxable(linked)
	links = Counter(frappe.get_all(compare.INWARD, filters={"link_doctype": autopilot.PI, "link_name": ["in", linked]},
								   pluck="link_name"))  # fmt: skip
	refusals, tolerance = ims._refusals(gstin, docs, "Accepted"), gst.tolerance()
	with periods.cached():
		return {d.name for d in docs
				if not autopilot._not_exact(gstin, d, found.get(d.link_name), taxable, links, refusals, tolerance)}  # fmt: skip


def _left_why(row) -> str:
	"""Why a document to decide is a person's: what the autopilot never does."""
	if row["ims_action"] != "No Action" or (row.get("previous_ims_action") or "No Action") != "No Action":
		return "pending or decided on the portal"
	if row["doc_type"] not in ("Invoice", "Debit Note") or row["classification"] not in ("B2B", "CDNR"):
		return "credit notes, amendments or e-commerce"
	return "the bill does not match exactly"


# ── buckets, header, alerts ─────────────────────────────────────────────────

BUCKETS = (
	("claimable_now", "Claimable now", "purchases", {"preset": "claimable"}),
	("claimable_after_fix", "Claimable after a fix", "purchases", {"preset": "needs_fix"}),
	("ims_pending", "IMS action pending", "purchases", {"status": "ims_pending"}),
	("missing_in_2b", "Missing in GSTR-2B", "purchases", {"status": "missing_in_2b"}),
	("missing_in_books", "Missing in the books", "purchases", {"status": "missing_in_books"}),
	("reversed_ineligible", "Reversed or ineligible", "reversals", {"status": "booked,reclaim_due"}),
)


def buckets(grid: dict, gstin, period) -> list[dict]:
	"""The period's documents in the order the accountant acts on them; filter: the compare arguments that list exactly
	these rows."""
	out = []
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
					"itc": {h: flt(itc.get(h), 2) for h in HEADS},
					"filter": {"kind": kind, "gstin": gstin, "period": period, "view": "all", **args}})  # fmt: skip
	return out


def header(rgs, period) -> dict:
	from accounts_intelligence.gst import due, filing, ims

	generated, filed, dues, pushed = [], [], [], 0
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
		pushed += sum(1 for d in frappe.get_all(compare.INWARD, filters={"company_gstin": g, "is_downloaded_from_ims": 1,
												 "previous_ims_action": ["is", "set"]},
												 fields=["ims_action", "previous_ims_action", "is_declaration_pending_upload"])
					  if ims._pending_upload(d))  # fmt: skip
	return {
		"period": period,
		"gstr2b_generated_on": str(min(generated)) if generated and None not in generated else None,
		"ims_not_pushed": pushed,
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
	for g, p in (parts.get("purchases") or {}).items():
		if p["portal"] is not None and flt(p["erp"] - p["portal"]) >= gst.tolerance():
			rp = periods.return_period(g, period)
			out.append({"key": "itc_over_2b", "tone": RED, "gstin": g, "period": rp,
						"text": f"ITC claimed in GSTR-3B {compare._month(rp)} 4(A)(5) {gst.money(p['erp'])} is more than GSTR-2B "
								f"{gst.money(p['portal'])} by {gst.money(p['erp'] - p['portal'])}: DRC-01C risk.",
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
	from accounts_intelligence.gst import breakup, cache, views
	from accounts_intelligence.gst import verdict as answer
	from accounts_intelligence.gst.reversal import RULES
	from accounts_intelligence.gst.reversal import view as reversal_view

	period = period or compare.default_period()
	if not periods.is_valid(period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(period))
	enabled = gst.enabled()
	verdict = breakup.mark_verdict(
		cache.get("verdict_home", gstin, (), lambda: answer.work_out(gstin, leave_out=LEFT_OUT))
		if enabled else answer.verdict(gstin), gstin,
	)  # fmt: skip
	own, rgs = views._gstins(gstin), compare.return_gstins(gstin)
	status = autopilot_status(gstin)
	note = None
	if gstin and enabled and gst.is_isd(gstin):
		note = _("{0} is an input service distributor: it files no GSTR-1 / GSTR-3B; its credit is on the ISD page.").format(gstin)
	result = {"verdict": verdict, "period": period, "compare": [], "needs_you": [], "autopilot": status, "note": note,
			  "buckets": [], "header": None, "alerts": []}  # fmt: skip
	if not enabled:
		return result
	found = [i for items in cache.issues_of(own).values() for i in items if i["code"] not in LEFT_OUT] if own else []
	pulls = bool(cint(frappe.db.get_single_value(gst.SETTINGS, "gst_pull_enabled")))
	page_rows, grid, parts = [], {"purchases": [], "sales": [], "reversals": []}, {}
	with periods.cached():
		for g in rgs:
			rp = periods.return_period(g, period)
			listed = reversal_view.reversals(g, None, "all")["rows"]
			due_rows = [r for r in listed if r["state"] == "due" and r["rule"] in RULES]
			page_rows += due_rows
			grid["purchases"] += compare.rows_of("purchases", [g], rp)
			sales_rows = compare.sales_rows(g, rp)
			grid["sales"] += sales_rows
			grid["reversals"] += compare.reversal_rows(g, rp, listed=listed)
			for key, fn in (("purchases", lambda: purchases(g, rp)), ("sales", lambda: sales(g, rp, sales_rows)),
							("gstr3b", lambda: gstr3b(g, rp)), ("ledger", lambda: ledger(g, rp)),
							("reversals", lambda: reversals(g, due_rows, rp))):  # fmt: skip
				parts.setdefault(key, {})[g] = fn()
	if rgs:
		result["compare"] = [_combine(key, parts[key], gstin, period) for key in ("purchases", "sales", "gstr3b", "ledger")]
		row = reversals(rgs[0] if len(rgs) == 1 else None, page_rows, period)
		result["compare"].append({"key": "reversals", **row, "gstins": []})
		result["buckets"] = buckets(grid, gstin, period)
		result["header"] = header(rgs, period)
		result["alerts"] = alerts(rgs, period, parts, found)
	result["needs_you"] = needs_you(gstin, period, rgs, own, status, found, page_rows, pulls)
	return result


# ── drill: breakup figure "home.compare" ────────────────────────────────────


def figure(ask) -> dict:
	"""The documents behind a home compare figure (row, side in extra): purchases erp (the register's 4(A)(5)),
	portal (GSTR-2B), ims (IMS accepted); sales erp / portal (invoices e-invoicing applies to / with a live IRN);
	reversals erp (the Reversals page's due rows)."""
	from accounts_intelligence.gst import breakup
	from accounts_intelligence.gst.reversal import RULES
	from accounts_intelligence.gst.reversal import view as reversal_view

	row, side = ask.args.get("row"), ask.args.get("side")
	rows, total = [], {}
	if row == "reversals" and side == "erp":
		for g in ask.gstins:
			for r in reversal_view.reversals(g, None, "due")["rows"]:
				if r["rule"] not in RULES:
					continue
				doctype = r["reference_doctype"] or ("Journal Entry" if r["journal_entry"] else "")
				rows.append(breakup.row(doctype, r["reference_name"] or r["journal_entry"] or r["period_due"], r.get("invoice_date"),
										r, f"{r['rule']} due in {r['period_due']}: {r['why']}"[:300], party=r.get("supplier_name"),
										party_gstin=r.get("supplier_gstin"), document_no=r.get("bill_no"), keys=HEADS))  # fmt: skip
		return {"total": breakup.total_of(rows, HEADS), "rows": rows, "title": "Reversals due"}
	if not periods.is_valid(ask.period):
		frappe.throw(_("{0} is not a period (MMYYYY).").format(ask.period))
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
	title = {"erp": "books", "portal": "GSTR-2B" if row == "purchases" else "IRN generated", "ims": "IMS accepted"}[side]
	return {"total": total if row == "purchases" and side == "erp" else breakup.total_of(rows, HEADS), "rows": rows,
			"title": f"Home: {row}, {title}"}  # fmt: skip
