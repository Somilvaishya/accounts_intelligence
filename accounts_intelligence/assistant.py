"""The inter-company reconciliation facts the AI assistant reads (2026-12-14: the assistant is a Frappe Flow agent,
flow_agents.py, and these functions are its tools' figures, flow_tools.py). Each returns (facts, lines): facts are what
the model is given — amounts already worked out and formatted in Indian grouping, who owes whom already said — and
lines are the reconciliation lines behind them. The model never queries, never does the arithmetic and sees nothing
but a tool's facts. Before Flow, this module also made the model calls itself through the AI Interface app; Flow owns
the model, the chat and the log now.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, getdate, today

from accounts_intelligence import reconcile, rpt
from accounts_intelligence.sync import ENTITY

MAX_LINES = 50
# The words a person may use for a line's kind, as the reconciliation names it.
KINDS = {
	"invoice": "Invoice",
	"invoices": "Invoice",
	"money": "Money",
	"payment": "Money",
	"payments": "Money",
}


class Refused(frappe.ValidationError):
	pass


# ── companies ───────────────────────────────────────────────────────────────


def _companies() -> dict:
	"""Group companies by PAN, with the short name people use for them."""
	return {
		e.name: frappe._dict(pan=e.name, name=e.company_name, short=_acronym(e.company_name))
		for e in frappe.get_all(ENTITY, fields=["name", "company_name"], order_by="company_name")
	}


def _acronym(name: str) -> str:
	""" "Garg Global Innovative Limited" → "GGIL", as on the dashboard."""
	words = (name or "").split()
	return "".join(re.sub(r"[^A-Za-z]", "", w)[: None if "." in w else 1] for w in words).upper()


def _company(value, companies) -> str | None:
	"""The PAN for a company the model named by PAN, short name or (part of) its name."""
	if not value:
		return None
	text = str(value).strip().upper()
	for pan, c in companies.items():
		if text in (pan, c.short):
			return pan
	matches = [pan for pan, c in companies.items() if text in c.name.upper()]
	if len(matches) == 1:
		return matches[0]
	raise Refused(
		_("I could not tell which company {0} is. Use its short name, such as {1}.").format(
			value, ", ".join(c.short for c in companies.values())
		)
	)


# ── tools ───────────────────────────────────────────────────────────────────


def group_summary(companies) -> tuple[dict, list]:
	pairs = []
	for a, b in reconcile.pairs():
		data = reconcile.reconcile(a, b)
		pairs.append(_pair_facts(data, companies))
	return {"pairs": pairs}, []


def pair_summary(companies, a, b) -> tuple[dict, list]:
	data = reconcile.reconcile(*sorted((a, b)))
	facts = _pair_facts(data, companies)
	parts = {}
	for line in data["lines"]:
		if line["status"] != "matched":
			key = f"{line['kind']}: {_status(line['status'], data, companies)}"
			part = parts.setdefault(key, {"what": key, "lines": 0, "amount": 0.0})
			part["lines"] += 1
			part["amount"] += line["difference"]
	facts["difference_made_of"] = [
		{**p, "amount": _inr(p["amount"])} for p in sorted(parts.values(), key=lambda p: -abs(p["amount"]))
	]
	facts["open_items_by_age"] = [
		{"age": b["bucket"], "lines": b["count"], "amount": _inr(b["amount"])}
		for b in data["trend"]["ageing"]
	]
	return facts, []


def open_items(
	companies,
	a=None,
	b=None,
	kind=None,
	status=None,
	recorded_by=None,
	from_date=None,
	to_date=None,
	older_than_days=None,
	min_amount=None,
	sort="amount",
	limit=20,
) -> tuple[dict, list]:
	found = []
	for x, y in reconcile.pairs():
		if (a and a not in (x, y)) or (b and b not in (x, y)):
			continue
		data = reconcile.reconcile(x, y, from_date, to_date)
		for line in data["lines"]:
			if line["status"] == "matched" or (kind and line["kind"] != kind):
				continue
			if status and reconcile.OUTCOME[line["status"]] != status:
				continue
			if recorded_by and not _recorded_only_by(line, data, recorded_by):
				continue
			if older_than_days and getdate(line["date"]) > getdate(add_days(today(), -older_than_days)):
				continue
			if min_amount and abs(line["difference"]) < min_amount:
				continue
			found.append(_line(line, data, companies))

	if sort == "amount":
		found.sort(key=lambda line: -abs(line["difference"]))
	else:
		found.sort(key=lambda line: line["date"], reverse=sort == "newest")
	facts = {
		"lines_found": len(found),
		"total_amount": _inr(sum(abs(line["difference"]) for line in found)),
		"lines": [_line_facts(line) for line in found[:limit]],
	}
	if len(found) > limit:
		facts["note"] = f"Only the first {limit} of {len(found)} lines are listed."
	return facts, found


def find_document(companies, text) -> tuple[dict, list]:
	needle = text.strip().lower()
	found = []
	for x, y in reconcile.pairs():
		data = reconcile.reconcile(x, y)
		for line in data["lines"]:
			docs = reconcile.line_docs(line, "a") + reconcile.line_docs(line, "b")
			values = [str(d.get(k) or "").lower() for d in docs for k in ("name", "bill_no", "reference_no")]
			if any(needle in v for v in values):
				found.append(_line(line, data, companies))
	return {"lines_found": len(found), "lines": [_line_facts(line) for line in found[:MAX_LINES]]}, found


def draft_email(companies, a, b) -> tuple[dict, list]:
	"""What company `a` asks company `b` to look at: documents only in a's books, which b has to book;
	amounts or dates that differ; and documents only in b's books, which a has to book itself. Lines
	already explained are left out."""
	data = reconcile.reconcile(*sorted((a, b)))
	only_sender = "only_a" if data["a"]["pan"] == a else "only_b"
	groups = {"missing_in_your_books": [], "amount_or_date_differs": [], "in_your_books_not_ours": []}
	found = []
	for line in data["lines"]:
		if line["status"] == "matched" or (line["review"] or {}).get("status") == "Explained":
			continue
		if line["status"] == only_sender:
			group = "missing_in_your_books"
		elif reconcile.OUTCOME[line["status"]] == "differs":
			group = "amount_or_date_differs"
		else:
			group = "in_your_books_not_ours"
		item = _line(line, data, companies)
		found.append(item)
		groups[group].append(_line_facts(item))

	sender, recipient = companies[a], companies[b]
	ours, theirs = (data["balance"]["a"], data["balance"]["b"])[:: 1 if data["a"]["pan"] == a else -1]
	facts = {
		"from": sender.name,
		"to": recipient.name,
		"balance_in_our_books": _owes(ours, {"pan": a}, {"pan": b}, companies),
		"balance_in_your_books": _owes(theirs, {"pan": b}, {"pan": a}, companies),
		"balance_difference": _inr(abs(data["balance"]["difference"])),
	}
	for group, lines in groups.items():
		facts[group] = lines[:30]
		if len(lines) > 30:
			facts[f"{group}_note"] = f"Only 30 of {len(lines)} are listed; the full list follows separately."
	return facts, found


def related_party_transactions(companies, company=None, from_date=None, to_date=None) -> tuple[dict, list]:
	data = rpt.report(from_date, to_date, company)

	def balance(value):
		if value is None:
			return "not known"
		if abs(value) < 0.005:
			return "settled"
		return f"{'receivable' if value > 0 else 'payable'} {_inr(abs(value))}"

	rows = [
		{
			"company": companies[r["company"]["pan"]].short
			if r["company"]["pan"] in companies
			else r["company"]["name"],
			"related_party": r["party"]["name"],
			"relationship": r["party"]["relationship"],
			**{k: _inr(r[k]) for k in rpt.COLUMNS if r[k]},
			"closing_balance": balance(r["balance"]),
		}
		for r in data["rows"]
	]
	facts = {
		"period": f"{data['from_date']} to {data['to_date']}",
		"note": "Sales and purchases are without tax; payroll remuneration is not included.",
		"rows": rows[:MAX_LINES],
	}
	if len(rows) > MAX_LINES:
		facts["rows_note"] = f"Only the first {MAX_LINES} of {len(rows)} rows are listed."
	return facts, []


TOOLS = {
	"group_summary": group_summary,
	"pair_summary": pair_summary,
	"open_items": open_items,
	"find_document": find_document,
	"draft_email": draft_email,
	"related_party_transactions": related_party_transactions,
}


def _pair_facts(data, companies) -> dict:
	a, b, balance, summary = data["a"], data["b"], data["balance"], data["summary"]
	return {
		"pair": f"{_short(a, companies)} ↔ {_short(b, companies)}",
		f"balance_in_{_short(a, companies)}_books": _owes(balance["a"], a, b, companies),
		f"balance_in_{_short(b, companies)}_books": _owes(balance["b"], b, a, companies),
		"balance_difference": _inr(abs(balance["difference"])),
		"not_explained_by_any_line": None
		if summary["unexplained"] is None
		else _inr(abs(summary["unexplained"])),
		"invoices": _counts(summary["invoice"]),
		"payments_and_journals": _counts(summary["money"]),
		"balances_as_of": balance["as_of"],
	}


def _counts(counts) -> dict:
	return {
		"matched": counts["matched"],
		"amount_differs": counts["amount_differs"],
		"date_differs": counts["date_differs"],
		"recorded_on_one_side_only": counts["only_a"] + counts["only_b"],
	}


def _line(line, data, companies) -> dict:
	"""A line as the page shows it: the reconcile line with its pair and a readable status."""
	return {
		**line,
		"pair": {"a": data["a"], "b": data["b"]},
		"status_label": _status(line["status"], data, companies),
	}


def _line_facts(line) -> dict:
	def doc(d):
		if not d:
			return "not recorded"
		ref = f", bill {d['bill_no']}" if d.get("bill_no") else ""
		return f"{d['doctype']} {d['name']} dated {d['date']} for {_inr(abs(d['amount']))}{ref}"

	def side(name):
		# A manual match can hold several documents a side.
		docs = reconcile.line_docs(line, name)
		return [doc(d) for d in docs] if len(docs) > 1 else doc(docs[0] if docs else None)

	a, b = line["pair"]["a"], line["pair"]["b"]
	facts = {
		"date": line["date"],
		"status": line["status_label"],
		f"{_acronym(a['name'])}": side("a"),
		f"{_acronym(b['name'])}": side("b"),
		"difference": _inr(abs(line["difference"])),
	}
	match = line.get("match")
	if match:
		parts = [match.get("by_name") or match.get("by"), (match.get("on") or "")[:10], match.get("note")]
		facts["reconciled_by_hand"] = "; ".join(p for p in parts if p)
	review = line.get("review")
	if review and (review["status"] != "Open" or review["assigned_to"]):
		parts = [review["status"], review["reason"], review["note"]]
		if review["assigned_to"]:
			parts.append(f"assigned to {frappe.utils.get_fullname(review['assigned_to'])}")
		facts["review"] = "; ".join(p for p in parts if p)
	return facts


def _recorded_only_by(line, data, pan) -> bool:
	return (line["status"] == "only_a" and data["a"]["pan"] == pan) or (
		line["status"] == "only_b" and data["b"]["pan"] == pan
	)


def _status(status, data, companies) -> str:
	return {
		"matched": "matched",
		"amount_differs": "amount differs",
		"date_differs": "date differs",
		"only_a": f"only in {_short(data['a'], companies)}'s books",
		"only_b": f"only in {_short(data['b'], companies)}'s books",
	}[status]


def _short(company, companies) -> str:
	return companies.get(company["pan"], frappe._dict(short=company["pan"])).short


def _owes(balance, holder, other, companies) -> str:
	if balance is None:
		return "no balance received"
	if abs(balance) < 0.005:
		return "settled"
	debtor, creditor = (other, holder) if balance > 0 else (holder, other)
	return f"{_short(debtor, companies)} owes {_short(creditor, companies)} {_inr(abs(balance))}"


def _inr(value) -> str:
	"""₹7,75,61,783.00: Indian grouping, the way the finance team reads amounts."""
	sign = "-" if value < 0 else ""
	whole, fraction = f"{abs(value):.2f}".split(".")
	if len(whole) > 3:
		head, tail = whole[:-3], whole[-3:]
		groups = [head[max(i - 2, 0) : i] for i in range(len(head), 0, -2)]
		whole = ",".join(reversed(groups)) + "," + tail
	return f"{sign}₹{whole}.{fraction}"
