"""Notices, orders and applications (round 6, owner points 1 and 2): one record per case of a company GSTIN
(Accounts Intelligence GST Case) with its form, reference, periods, dates, status, outcome, the demand per head (tax,
interest, penalty, late fee) and what was paid against it (payments: date, head, amount, cash or credit ledger, DRC-03
/ challan reference, the Journal Entry or Payment Entry that booked it), whether the tax paid is claimable as ITC or
an expense, notes and Frappe's own attachments. A case is open until its status is Closed.

Where a case stands (state): overdue (open, its due date past: red), due_soon (open, due within DUE_DAYS: amber), open
(due later or no due date), closed (never on any list of things to do). Open cases with a due date are on the
compliance calendar (cycle "notices"); overdue and due-soon ones are a line in Needs you and in the verdict.
Nothing here works anything out of the books: a case is what the accountant recorded.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods

DOCTYPE = "Accounts Intelligence GST Case"
PAYMENT = "Accounts Intelligence GST Case Payment"
ROUTE = "/app/accounts-intelligence-gst-case"
DUE_DAYS = 7
KINDS = ("Notice", "Order", "Application")
STATUSES = ("Pending", "Replied", "Hearing", "Order received", "Closed", "Appeal")
CLOSED = "Closed"
OUTCOMES = ("In favour", "Against", "Partly")
TREATMENTS = ("Claimable as ITC", "Expense")
# demand / paid heads: (key, the payment row's head)
HEADS = (("tax", "Tax"), ("interest", "Interest"), ("penalty", "Penalty"), ("late_fee", "Late fee"))
OVERDUE, DUE_SOON, OPEN, STATE_CLOSED = "overdue", "due_soon", "open", "closed"
STATE_ORDER = {OVERDUE: 0, DUE_SOON: 1, OPEN: 2, STATE_CLOSED: 3}
# what api.case_save may set
FIELDS = ("kind", "form", "reference_no", "gstin", "subject", "issued_on", "due_date", "period_from", "period_to",
		  "status", "outcome", "closed_on", "authority", "demand_tax", "demand_interest", "demand_penalty",
		  "demand_late_fee", "amount_applied", "amount_granted", "tax_treatment", "notes")  # fmt: skip
PAYMENT_FIELDS = ("paid_on", "head", "amount", "paid_from", "reference", "journal_entry", "payment_entry")


def _options(fieldname: str, doctype: str = DOCTYPE) -> list[str]:
	return [o for o in (frappe.get_meta(doctype).get_field(fieldname).options or "").split("\n") if o]


def options() -> dict:
	"""The choices of each select, as the form has them (a page's dialog offers the same)."""
	return {"kind": _options("kind"), "form": _options("form"), "status": _options("status"),
			"outcome": _options("outcome"), "tax_treatment": _options("tax_treatment"),
			"head": _options("head", PAYMENT), "paid_from": _options("paid_from", PAYMENT)}  # fmt: skip


# ── the record ──────────────────────────────────────────────────────────────


def validate(doc):
	"""The case's GSTIN is the company's, its periods MMYYYY in order, amounts not negative; demand and paid totalled
	per head; tax paid needs its treatment; a closed case is dated."""
	doc.gstin = (doc.gstin or "").strip().upper()
	if not gst.is_own_gstin(doc.gstin):
		frappe.throw(_("{0} is not a GSTIN of this company.").format(doc.gstin or "''"))
	doc.reference_no = (doc.reference_no or "").strip() or None
	for field in ("period_from", "period_to"):
		value = (doc.get(field) or "").strip() or None
		if value and not periods.is_valid(value):
			frappe.throw(_("{0} is not a period (MMYYYY).").format(value))
		doc.set(field, value)
	if doc.period_from and not doc.period_to:
		doc.period_to = doc.period_from
	if doc.period_to and not doc.period_from:
		doc.period_from = doc.period_to
	if doc.period_from and periods.key(doc.period_from) > periods.key(doc.period_to):
		frappe.throw(_("Period From {0} is after Period To {1}.").format(doc.period_from, doc.period_to))
	for field in ("demand_tax", "demand_interest", "demand_penalty", "demand_late_fee", "amount_applied", "amount_granted"):
		if flt(doc.get(field)) < 0:
			frappe.throw(_("{0} cannot be negative.").format(doc.meta.get_label(field)))
	paid = dict.fromkeys((key for key, _head in HEADS), 0.0)
	heads = {head: key for key, head in HEADS}
	for row in doc.get("payments") or []:
		if flt(row.amount) <= 0:
			frappe.throw(_("Row {0}: a payment's amount must be more than zero.").format(row.idx))
		if row.head in heads:
			paid[heads[row.head]] += flt(row.amount)
	doc.demand_total = flt(sum(flt(doc.get(f"demand_{key}")) for key, _head in HEADS), 2)
	for key, value in paid.items():
		doc.set(f"paid_{key}", flt(value, 2))
	doc.paid_total = flt(sum(flt(r.amount) for r in doc.get("payments") or []), 2)
	if doc.paid_tax > 0 and doc.tax_treatment not in TREATMENTS:
		frappe.throw(_("Tax is paid on this case: record whether it is claimable as ITC or an expense."))
	if doc.status == CLOSED and not doc.closed_on:
		doc.closed_on = getdate()
	doc.title = " ".join(p for p in (doc.form, doc.kind.lower() if doc.kind else None, doc.reference_no) if p)


# ── the list ────────────────────────────────────────────────────────────────


def state_of(status, due_date, today) -> tuple[str, int | None]:
	"""(state, days left to the due date: negative once past)."""
	days = (getdate(due_date) - today).days if due_date else None
	if status == CLOSED:
		return STATE_CLOSED, days
	if days is None:
		return OPEN, None
	if days < 0:
		return OVERDUE, days
	return (DUE_SOON if days <= DUE_DAYS else OPEN), days


TONE = {OVERDUE: "red", DUE_SOON: "amber"}


def _attachments(names) -> dict:
	found = {}
	if not names:
		return found
	for f in frappe.get_all("File", filters={"attached_to_doctype": DOCTYPE, "attached_to_name": ["in", list(names)]},
							fields=["name", "file_name", "file_url", "attached_to_name"], order_by="creation"):  # fmt: skip
		found.setdefault(f.attached_to_name, []).append({"name": f.name, "file_name": f.file_name, "file_url": f.file_url})
	return found


def _payments(names) -> dict:
	found = {}
	if not names:
		return found
	for p in frappe.get_all(PAYMENT, filters={"parenttype": DOCTYPE, "parent": ["in", list(names)]},
							fields=["parent", *PAYMENT_FIELDS], order_by="parent, idx"):  # fmt: skip
		found.setdefault(p.pop("parent"), []).append({**p, "paid_on": str(p.paid_on) if p.paid_on else None,
													  "amount": flt(p.amount, 2)})  # fmt: skip
	return found


def _row(d, today, payments, attachments) -> dict:
	state, days = state_of(d.status, d.due_date, today)
	demand = {key: flt(d.get(f"demand_{key}"), 2) for key, _head in HEADS}
	paid = {key: flt(d.get(f"paid_{key}"), 2) for key, _head in HEADS}
	demand["total"], paid["total"] = flt(d.demand_total, 2), flt(d.paid_total, 2)
	return {
		"name": d.name, "kind": d.kind, "form": d.form, "reference_no": d.reference_no, "gstin": d.gstin,
		"subject": d.subject, "period_from": d.period_from, "period_to": d.period_to,
		"issued_on": str(d.issued_on) if d.issued_on else None, "due_date": str(d.due_date) if d.due_date else None,
		"status": d.status, "outcome": d.outcome or None, "closed_on": str(d.closed_on) if d.closed_on else None,
		"authority": d.authority, "demand": demand, "paid": paid,
		"outstanding": flt(max(demand["total"] - paid["total"], 0), 2) if state != STATE_CLOSED else 0.0,
		"amount_applied": flt(d.amount_applied, 2), "amount_granted": flt(d.amount_granted, 2),
		"tax_treatment": d.tax_treatment or None, "notes": d.notes, "payments": payments.get(d.name, []),
		"attachments": attachments.get(d.name, []), "state": state, "tone": TONE.get(state), "days_left": days,
		"open": state != STATE_CLOSED, "link": f"{ROUTE}/{d.name}",
	}  # fmt: skip


def rows_of(gstins, kind=None, status=None, today=None) -> list[dict]:
	"""The cases of the GSTINs, most urgent first (overdue, due soon, open by due date, closed). status: a status, or
	"open" (every status but Closed)."""
	today = getdate(today) if today else periods.today()
	if not gstins or not frappe.db.table_exists(DOCTYPE):  # a site not migrated yet has no cases
		return []
	filters = {"gstin": ["in", list(gstins)]}
	if kind:
		if kind not in KINDS:
			frappe.throw(_("{0} is not a kind of case: {1}.").format(kind, ", ".join(KINDS)))
		filters["kind"] = kind
	if status:
		if status == "open":
			filters["status"] = ["!=", CLOSED]
		elif status in STATUSES:
			filters["status"] = status
		else:
			frappe.throw(_("{0} is not a status: open, {1}.").format(status, ", ".join(STATUSES)))
	found = frappe.get_all(DOCTYPE, filters=filters, fields=["*"], order_by="due_date, creation")
	names = [d.name for d in found]
	payments, attachments = _payments(names), _attachments(names)
	rows = [_row(d, today, payments, attachments) for d in found]
	rows.sort(key=lambda r: (STATE_ORDER[r["state"]], r["due_date"] or "9999", r["issued_on"] or "", r["name"]))
	return rows


def totals(rows) -> dict:
	"""pending: open cases; due_7d: open, due within DUE_DAYS; overdue: open, past their due date; demand / paid: of the
	rows listed; outstanding: demand less paid of the open ones."""
	open_ = [r for r in rows if r["open"]]
	return {
		"pending": len(open_),
		"due_7d": sum(1 for r in open_ if r["state"] == DUE_SOON),
		"overdue": sum(1 for r in open_ if r["state"] == OVERDUE),
		"demand": flt(sum(r["demand"]["total"] for r in rows), 2),
		"paid": flt(sum(r["paid"]["total"] for r in rows), 2),
		"outstanding": flt(sum(r["outstanding"] for r in open_), 2),
	}


def _gstins(gstin=None) -> list[str]:
	own = gst.company_gstins(gst.site_company())
	return [gstin] if gstin else own


def listed(gstin: str | None = None, kind: str | None = None, status: str | None = None, today=None) -> dict:
	"""api.cases: {"rows", "totals", "options"}."""
	rows = rows_of(_gstins(gstin), kind, status, today)
	return {"rows": rows, "totals": totals(rows), "options": options() if frappe.db.table_exists(DOCTYPE) else {}}


def due(gstins, today=None) -> list[dict]:
	"""The open cases of the GSTINs that are overdue or due within DUE_DAYS (Needs you, the verdict)."""
	return [r for r in rows_of(gstins, status="open", today=today) if r["state"] in (OVERDUE, DUE_SOON)]


def _noun(rows) -> tuple[str, str]:
	kinds = {"application" if r["kind"] == "Application" else "notice" for r in rows}
	if kinds == {"application"}:
		return "application", "applications"
	if kinds == {"notice"}:
		return "notice", "notices"
	return "notice or application", "notices and applications"


def _named(r) -> str:
	what = " ".join(p for p in (r["form"], r["reference_no"]) if p)
	when = getdate(r["due_date"]).strftime("%d %b %Y")
	return f"{what} of {r['gstin']}: " + (f"{-r['days_left']} days past {when}" if r["days_left"] < 0 else f"due {when}")


def summary(rows) -> dict | None:
	"""What Needs you and the verdict say of the due cases: {tone, title, detail, count, amount} or None."""
	if not rows:
		return None
	overdue = [r for r in rows if r["state"] == OVERDUE]
	one, many = _noun(rows)
	parts = ([f"{len(overdue)} overdue"] if overdue else []) + (
		[f"{len(rows) - len(overdue)} due within {DUE_DAYS} days"] if len(rows) > len(overdue) else [])  # fmt: skip
	title = f"{len(rows)} {one if len(rows) == 1 else many}: {', '.join(parts)}"
	detail = "; ".join(_named(r) for r in rows[:5]) + (f"; and {len(rows) - 5} more" if len(rows) > 5 else "") + "."
	return {"tone": "red" if overdue else "amber", "title": title, "detail": detail, "count": len(rows),
			"amount": flt(sum(r["outstanding"] for r in rows), 2) or None}  # fmt: skip


def link(gstin=None) -> dict:
	return {"page": "cases", "params": {"gstin": gstin} if gstin else {}}


# ── the compliance calendar ─────────────────────────────────────────────────


def calendar_items(gstin: str, today) -> list[dict]:
	"""Each open case of the GSTIN with a due date: overdue once past, else due (cycle "notices")."""
	from accounts_intelligence.gst import calendar

	out = []
	for r in rows_of([gstin], status="open", today=today):
		if not r["due_date"]:
			continue
		period = None
		if r["period_from"]:
			period = periods.month_label(r["period_from"]) + (
				f" – {periods.month_label(r['period_to'])}" if r["period_to"] != r["period_from"] else "")  # fmt: skip
		what = " ".join(p for p in (r["form"], r["kind"].lower(), r["reference_no"]) if p)
		detail = (r["subject"] or "").strip()
		if r["demand"]["total"]:
			detail = (detail + ". " if detail else "") + f"Demand {gst.money(r['demand']['total'])}, paid {gst.money(r['paid']['total'])}."
		out.append(calendar._item(f"case.{r['name']}", "notices", gstin, f"{what}: {r['status'].lower()}, due",
								  period, getdate(r["due_date"]), calendar.OVERDUE if r["state"] == OVERDUE else calendar.DUE,
								  1, detail or "Reply, attend the hearing or pay by the due date; then update its status.",
								  {"page": "cases", "params": {"gstin": gstin, "case": r["name"]}}, "cases"))  # fmt: skip
	return out

