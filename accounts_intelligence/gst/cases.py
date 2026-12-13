"""Notices, orders and applications (round 6, owner points 1 and 2): one record per case of a company GSTIN
(Accounts Intelligence GST Case) with its form, reference, periods, dates, status, outcome, the demand per head (tax,
interest, penalty, late fee) and what was paid against it (payments: date, head, amount, cash or credit ledger, DRC-03
/ challan reference, the Journal Entry or Payment Entry that booked it), whether the tax paid is claimable as ITC or
an expense, notes and Frappe's own attachments. A case is open until its status is Closed.

The date a case is due by (due_by, round 6 fix): a Pending case's due date; an order received, its due date while
the demand is unpaid or the appeal window is open (three months from the order, s.107(1); open when the order's date
is not recorded); a Replied, Hearing or Appeal case, its next date (next hearing, reply or compliance date — never
its original due date, which has passed once it is replied to); a closed case, none.

Where a case stands (state): overdue (open, due_by past: red), due_soon (open, due within DUE_DAYS: amber), open (due
later or not due by any date), closed (never on any list of things to do). Open cases with a due_by are on the
compliance calendar (cycle "notices"); overdue and due-soon ones are a line in Needs you and in the verdict.

Payments (s.49(4)): only tax may be paid from the electronic credit ledger — interest, penalty, late fee and other
amounts are refused there. Tax paid is claimable as ITC or an expense: claimable is refused when any of the tax was
paid from the credit ledger (credit used once is not claimed again) or the demand is under section 74 (fraud,
wilful misstatement or suppression: s.17(5)(i)), or under section 129 / 130 and paid before 1-11-2024 (the clause as it
stood until the Finance (No. 2) Act, 2024); chosen on a section 73 demand it is warned of, not refused. Whether the
books took such tax as ITC anyway is the 17(5) watch's (law.py, B1).

A notice whose reply window the law sets (REPLY_DAYS: GSTR-3A, REG-31, ASMT-10, DRC-01B, DRC-01C; REPLY_LAW says where
each comes from) is due that many days from the date issued when no due date is typed, so it reaches the calendar and
Needs you like any dated case; while the due date is still that default it follows later edits of the date issued and
the form (no window: no default). A section 74 case is never "Claimable as ITC", payments recorded or not.
Nothing here works anything out of the books: a case is what the accountant recorded.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods

DOCTYPE = "Accounts Intelligence GST Case"
PAYMENT = "Accounts Intelligence GST Case Payment"
ROUTE = "/app/accounts-intelligence-gst-case"
DUE_DAYS = 7
KINDS = ("Notice", "Order", "Application")
STATUSES = ("Pending", "Replied", "Hearing", "Order received", "Closed", "Appeal")
CLOSED, PENDING, ORDER_RECEIVED = "Closed", "Pending", "Order received"
BY_NEXT_DATE = ("Replied", "Hearing", "Appeal")  # due by the next hearing / reply / compliance date
APPEAL_MONTHS = 3  # s.107(1): an appeal within three months of the order's communication
SECTIONS = ("73", "74", "74A", "76", "122-125", "129", "130", "Other")
# Section 17(5)(i): tax paid under section 74 is not claimable as ITC; under sections 129 and 130 only when paid before
# 1-11-2024, from when the Finance (No. 2) Act, 2024 names section 74 alone (for periods up to FY 2023-24; section 74A
# covers FY 2024-25 on and is not in the clause).
BLOCKED_SECTIONS = ("74",)
BLOCKED_UNTIL = {"129": "2024-11-01", "130": "2024-11-01"}
# The reply window the law gives a notice, from the date it is issued: a case of the form with no due date typed is due
# by it (REPLY_LAW: where each comes from). For ASMT-10 the 30 days are the ceiling: rule 99(1) has the explanation
# within the time the notice gives, at most 30 days — the notice's own date, when it gives one, is to be typed.
REPLY_DAYS = {"GSTR-3A": 15, "REG-31": 30, "ASMT-10": 30, "DRC-01B": 7, "DRC-01C": 7}
REPLY_LAW = {
	"GSTR-3A": "section 46 and rule 68: the return within 15 days",
	"REG-31": "rule 21A(2A): the explanation within 30 days",
	"ASMT-10": "rule 99(1): the explanation (ASMT-11) within the time the notice gives, at most 30 days",
	"DRC-01B": "rule 88C(2): Part B within 7 days",
	"DRC-01C": "rule 88D(2): Part B within 7 days",
}
CLAIMABLE = "Claimable as ITC"
CREDIT_LEDGER = "Credit ledger"
OUTCOMES = ("In favour", "Against", "Partly")
TREATMENTS = ("Claimable as ITC", "Expense")
# demand / paid heads: (key, the payment row's head)
HEADS = (("tax", "Tax"), ("interest", "Interest"), ("penalty", "Penalty"), ("late_fee", "Late fee"))
OVERDUE, DUE_SOON, OPEN, STATE_CLOSED = "overdue", "due_soon", "open", "closed"
STATE_ORDER = {OVERDUE: 0, DUE_SOON: 1, OPEN: 2, STATE_CLOSED: 3}
# what api.case_save may set
FIELDS = ("kind", "form", "section", "reference_no", "gstin", "subject", "issued_on", "due_date", "next_date",
		  "period_from", "period_to", "status", "outcome", "closed_on", "authority", "demand_tax", "demand_interest",
		  "demand_penalty", "demand_late_fee", "amount_applied", "amount_granted", "tax_treatment", "notes")  # fmt: skip
PAYMENT_FIELDS = ("paid_on", "head", "amount", "paid_from", "reference", "journal_entry", "payment_entry")


def _options(fieldname: str, doctype: str = DOCTYPE) -> list[str]:
	return [o for o in (frappe.get_meta(doctype).get_field(fieldname).options or "").split("\n") if o]


def options() -> dict:
	"""The choices of each select, as the form has them (a page's dialog offers the same)."""
	return {"kind": _options("kind"), "form": _options("form"), "section": _options("section"),
			"status": _options("status"), "outcome": _options("outcome"), "tax_treatment": _options("tax_treatment"),
			"head": _options("head", PAYMENT), "paid_from": _options("paid_from", PAYMENT)}  # fmt: skip


# ── the record ──────────────────────────────────────────────────────────────


def validate(doc):
	"""The case's GSTIN is the company's, its periods MMYYYY in order, amounts not negative; only tax paid from the
	credit ledger (s.49(4)); demand and paid totalled per head; tax paid needs its treatment, claimable only when none
	of it was paid from the credit ledger and the demand is not under section 74 (warned of under section 73); a closed
	case is dated."""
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
	_default_due_date(doc)
	for field in ("demand_tax", "demand_interest", "demand_penalty", "demand_late_fee", "amount_applied", "amount_granted"):
		if flt(doc.get(field)) < 0:
			frappe.throw(_("{0} cannot be negative.").format(doc.meta.get_label(field)))
	paid = dict.fromkeys((key for key, _head in HEADS), 0.0)
	heads = {head: key for key, head in HEADS}
	from_credit = 0.0
	for row in doc.get("payments") or []:
		if flt(row.amount) <= 0:
			frappe.throw(_("Row {0}: a payment's amount must be more than zero.").format(row.idx))
		if row.paid_from == CREDIT_LEDGER and row.head != "Tax":
			frappe.throw(
				_(
					"Row {0}: {1} cannot be paid from the electronic credit ledger — only tax can (s.49(4) of the "
					"CGST Act); pay it from the cash ledger."
				).format(row.idx, (row.head or "").lower() or _("this amount"))
			)
		if row.head == "Tax" and row.paid_from == CREDIT_LEDGER:
			from_credit += flt(row.amount)
		if row.head in heads:
			paid[heads[row.head]] += flt(row.amount)
	doc.demand_total = flt(sum(flt(doc.get(f"demand_{key}")) for key, _head in HEADS), 2)
	for key, value in paid.items():
		doc.set(f"paid_{key}", flt(value, 2))
	doc.paid_total = flt(sum(flt(r.amount) for r in doc.get("payments") or []), 2)
	if doc.paid_tax > 0 and doc.tax_treatment not in TREATMENTS:
		frappe.throw(_("Tax is paid on this case: record whether it is claimable as ITC or an expense."))
	doc.section = doc.section or None
	if doc.tax_treatment == CLAIMABLE:
		if from_credit:
			frappe.throw(
				_(
					"{0} of the tax was paid from the electronic credit ledger: credit used once cannot be claimed as "
					"ITC again. Choose Expense, or record the tax paid in cash on a case of its own."
				).format(gst.money(from_credit))
			)
		if doc.section in BLOCKED_SECTIONS or blocked_tax(doc.section, doc.get("payments") or []):
			if doc.section in BLOCKED_SECTIONS:
				frappe.throw(
					_(
						"Tax paid on a demand under section 74 (fraud, wilful misstatement or suppression) cannot be "
						"claimed as ITC: section 17(5)(i). Choose Expense."
					)
				)
			frappe.throw(
				_(
					"Tax paid under section {0} before 1 November 2024 cannot be claimed as ITC: section 17(5)(i) as it "
					"stood then. Choose Expense, or record the later payments on a case of their own."
				).format(doc.section)
			)
		if doc.section == "73" and (doc.is_new() or doc.has_value_changed("tax_treatment")
									or doc.has_value_changed("section")):  # fmt: skip
			frappe.msgprint(
				_(
					"Section 73 demand marked claimable as ITC: tax paid on a demand is claimable only where you could "
					"have claimed it in the first place (e.g. tax under reverse charge), with an invoice or challan and "
					"within the time limit of section 16(4). Check before claiming it."
				),
				title=_("Claimable as ITC"),
				indicator="orange",
			)
	if doc.status == CLOSED and not doc.closed_on:
		doc.closed_on = getdate()
	doc.title = " ".join(p for p in (doc.form, doc.kind.lower() if doc.kind else None, doc.reference_no) if p)


def reply_due(form, issued_on):
	"""The due date the law's reply window gives a notice of the form issued then (REPLY_DAYS), else None."""
	if not issued_on or form not in REPLY_DAYS:
		return None
	return add_days(getdate(issued_on), REPLY_DAYS[form])


def _default_due_date(doc):
	"""Fill the due date from the law's reply window when none is typed, and keep it following the date issued and the
	form while it is still that default (unchanged since it was filled); a date typed or changed by hand stays."""
	default = reply_due(doc.form, doc.issued_on)
	before = doc.get_doc_before_save() if not doc.is_new() else None
	if before and before.due_date and doc.due_date and getdate(doc.due_date) == getdate(before.due_date):
		was = reply_due(before.form, before.issued_on)
		if was and getdate(before.due_date) == getdate(was):
			doc.due_date = default
			return
	if not doc.due_date and default:
		doc.due_date = default


def blocked_tax(section, payments) -> list:
	"""The tax payments (rows of head Tax) that section 17(5)(i) keeps from being claimed as ITC: every one under section
	74; under 129 / 130 those paid before 1-11-2024 (BLOCKED_UNTIL); none under another section."""
	taxes = [p for p in payments if p.get("head") == "Tax"]
	if section in BLOCKED_SECTIONS:
		return taxes
	until = BLOCKED_UNTIL.get(section)
	if not until:
		return []
	return [p for p in taxes if not p.get("paid_on") or getdate(p.get("paid_on")) < getdate(until)]


# ── the list ────────────────────────────────────────────────────────────────


def due_by(status, due_date, next_date, issued_on, outstanding, today):
	"""The date the case is due by (module docstring), or None: a Pending case's due date; an order received, its due
	date while the demand is unpaid or the appeal window is open; Replied / Hearing / Appeal, the next date; Closed,
	none."""
	if status == CLOSED:
		return None
	if status in BY_NEXT_DATE:
		return getdate(next_date) if next_date else None
	if status == ORDER_RECEIVED:
		appealable = not issued_on or today <= getdate(add_months(getdate(issued_on), APPEAL_MONTHS))
		if flt(outstanding) <= 0 and not appealable:
			return None
	return getdate(due_date) if due_date else None


def state_of(status, when, today) -> tuple[str, int | None]:
	"""(state, days left to when — the date the case is due by, due_by —: negative once past)."""
	days = (getdate(when) - today).days if when else None
	if status == CLOSED:
		return STATE_CLOSED, None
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
	demand = {key: flt(d.get(f"demand_{key}"), 2) for key, _head in HEADS}
	paid = {key: flt(d.get(f"paid_{key}"), 2) for key, _head in HEADS}
	demand["total"], paid["total"] = flt(d.demand_total, 2), flt(d.paid_total, 2)
	when = due_by(d.status, d.due_date, d.get("next_date"), d.issued_on, demand["total"] - paid["total"], today)
	state, days = state_of(d.status, when, today)
	return {
		"name": d.name, "kind": d.kind, "form": d.form, "section": d.get("section") or None,
		"reference_no": d.reference_no, "gstin": d.gstin, "subject": d.subject, "period_from": d.period_from,
		"period_to": d.period_to, "issued_on": str(d.issued_on) if d.issued_on else None,
		"due_date": str(d.due_date) if d.due_date else None,
		"next_date": str(d.get("next_date")) if d.get("next_date") else None,
		"due_by": str(when) if when else None, "status": d.status, "outcome": d.outcome or None,
		"closed_on": str(d.closed_on) if d.closed_on else None, "authority": d.authority, "demand": demand, "paid": paid,
		"outstanding": flt(max(demand["total"] - paid["total"], 0), 2) if state != STATE_CLOSED else 0.0,
		"amount_applied": flt(d.amount_applied, 2), "amount_granted": flt(d.amount_granted, 2),
		"tax_treatment": d.tax_treatment or None, "notes": d.notes, "payments": payments.get(d.name, []),
		"attachments": attachments.get(d.name, []), "state": state, "tone": TONE.get(state), "days_left": days,
		"open": state != STATE_CLOSED, "link": f"{ROUTE}/{d.name}",
	}  # fmt: skip


def rows_of(gstins, kind=None, status=None, today=None) -> list[dict]:
	"""The cases of the GSTINs, most urgent first (overdue, due soon, open by the date due, closed). status: a status,
	or "open" (every status but Closed)."""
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
	rows.sort(key=lambda r: (STATE_ORDER[r["state"]], r["due_by"] or "9999", r["issued_on"] or "", r["name"]))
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
	when = getdate(r["due_by"]).strftime("%d %b %Y")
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


NEXT_STEP = {
	PENDING: "Reply or pay by the due date; then update its status.",
	"Replied": "The next date of the reply: attend or answer by it; then update its status.",
	"Hearing": "Attend the hearing on its next date; then update its status.",
	ORDER_RECEIVED: "Pay the demand, or appeal within three months of the order (s.107); then update its status.",
	"Appeal": "The appeal's next date: attend or answer by it; then update its status.",
}


def calendar_items(gstin: str, today) -> list[dict]:
	"""Each open case of the GSTIN due by a date (due_by): overdue once past, else due (cycle "notices")."""
	from accounts_intelligence.gst import calendar

	out = []
	for r in rows_of([gstin], status="open", today=today):
		if not r["due_by"]:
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
								  period, getdate(r["due_by"]), calendar.OVERDUE if r["state"] == OVERDUE else calendar.DUE,
								  1, detail or NEXT_STEP.get(r["status"], NEXT_STEP[PENDING]),
								  {"page": "cases", "params": {"gstin": gstin, "case": r["name"]}}, "cases"))  # fmt: skip
	return out

