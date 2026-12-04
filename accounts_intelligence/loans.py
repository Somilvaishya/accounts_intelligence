"""Money between group companies that no invoice accounts for: it belongs in a loan account.

In each company's own books, for each other group company, the customer and supplier entries are knocked
off oldest first (FIFO): invoices, returns and booking journals on one side, payments and refunds on the
other. Money left open after that was paid or received beyond the invoices, or with none, and from its first
day is a loan or an advance, not trade. An invoice that comes later knocks off money paid earlier.

The synced documents start at the sync start date, so the balance they do not explain comes first, as an
opening amount; it is never itself called a loan, since the documents behind it are not here. Worked out on
request from the synced rows and balances, whatever period the page shows: it is the position today.
"""

import frappe

from accounts_intelligence.sync import ACCOUNT, BALANCE, ENTITY, PARTY_TYPES, TRANSACTION

# Rupees: what is left of a document below this counts as knocked off, as two books round differently.
TOLERANCE = 1.0
# Documents listed per company and counterparty; the totals count all of them.
MAX_DOCUMENTS = 200

INVOICE, BOOKING, MONEY, OPENING = "invoice", "booking", "money", "opening"


def positions(pairs) -> dict:
	"""(entity, counterparty) → position, for both directions of each pair (a, b), from two queries."""
	wanted = {(a, b) for a, b in pairs} | {(b, a) for a, b in pairs}
	if not wanted:
		return {}
	companies = tuple({pan for pair in wanted for pan in pair})
	rows, balances = _rows(companies), _balances(companies)
	return {key: position(rows.get(key, []), *balances.get(key, (0.0, 0.0))) for key in sorted(wanted)}


def position(rows, trade_balance, account_balance) -> dict:
	"""One company's position with one other: the money to move to a loan account and the documents it
	sits in. `rows` are the company's synced customer and supplier rows with the other, `trade_balance`
	their latest balance, `account_balance` the balance on its related-party accounts for the other."""
	movements = events(rows)
	opening = round(trade_balance - sum(e["amount"] for e in movements), 2)
	if abs(opening) > TOLERANCE:
		movements.insert(0, {"kind": OPENING, "doctype": "", "name": "", "date": "", "amount": opening})
	left = knock_off(movements)
	money = [e for e in left if e["kind"] == MONEY and abs(e["open"]) > TOLERANCE]
	given = round(sum(e["open"] for e in money if e["open"] > 0), 2)
	taken = round(sum(e["open"] for e in money if e["open"] < 0), 2)
	return {
		# Paid beyond the invoices (lent to the other company) and received beyond them (borrowed), the
		# second negative, as debits in this company's books.
		"given": given,
		"taken": taken,
		"to_move": round(given - taken, 2),
		"count": len(money),
		"documents": [
			{
				"doctype": e["doctype"],
				"name": e["name"],
				"date": e["date"],
				"amount": round(e["amount"], 2),
				"open": round(e["open"], 2),
				# A journal from a site on an older app, which does not say whether it went through a bank.
				"unsure": bool(e.get("unsure")),
			}
			for e in money[:MAX_DOCUMENTS]
		],
		"unsure": sum(1 for e in money if e.get("unsure")),
		"balance": round(trade_balance, 2),
		"opening": opening if abs(opening) > TOLERANCE else 0.0,
		"accounts": round(account_balance, 2),
	}


def events(rows) -> list:
	"""Synced rows as movements, each a debit in the company's books (negative for a credit), oldest first.
	On one date, invoices and bookings come before money, so a payment meets the invoice it pays."""
	vouchers = {}
	for r in rows:
		doctype = r["source_doctype"]
		amount = r["amount"] or 0.0
		if doctype == "Sales Invoice":
			kind = INVOICE
		elif doctype == "Purchase Invoice":
			kind, amount = INVOICE, -amount
		elif doctype == "Payment Entry":
			kind = MONEY
			amount = amount if r.get("payment_type") == "Pay" else -amount
		else:
			# A journal entry moves money when it posts to a bank or cash account; one from an older client
			# does not say, and is taken as money, as the reconciliation does, but marked.
			kind = BOOKING if r.get("bank_or_cash") == "No" else MONEY
		key = (doctype, r["source_name"])
		# A journal has a row per party: a customer and a supplier of the same company in one entry add up.
		event = vouchers.setdefault(
			key,
			{
				"kind": kind,
				"doctype": doctype,
				"name": r["source_name"],
				"date": str(r["posting_date"]),
				"amount": 0.0,
				"unsure": doctype == "Journal Entry" and not r.get("bank_or_cash"),
			},
		)
		event["amount"] += amount
		if kind == MONEY:
			event["kind"] = MONEY
	order = {OPENING: 0, INVOICE: 1, BOOKING: 1, MONEY: 2}
	return sorted(
		(e for e in vouchers.values() if abs(e["amount"]) > 0.005),
		key=lambda e: (e["date"], order[e["kind"]], e["name"]),
	)


def knock_off(movements) -> list:
	"""FIFO: each movement settles the oldest open ones of the other sign, and what is left of it stays open.
	Returns the open movements, oldest first, each with `open`, the amount not yet settled."""
	left = []
	for movement in movements:
		rest = movement["amount"]
		for item in left:
			if abs(rest) < 0.005:
				break
			if item["open"] * rest < 0:
				take = min(abs(item["open"]), abs(rest)) * (1 if rest > 0 else -1)
				item["open"] = round(item["open"] + take, 2)
				rest = round(rest - take, 2)
		left = [item for item in left if abs(item["open"]) >= 0.005]
		if abs(rest) >= 0.005:
			left.append({**movement, "open": round(rest, 2)})
	return left


def _rows(companies) -> dict:
	result = {}
	for r in frappe.db.sql(
		f"""select entity, counterparty, source_doctype, source_name, posting_date, payment_type,
			bank_or_cash, base_grand_total as amount
		from `tab{TRANSACTION}`
		where is_cancelled = 0 and party_type in %(types)s and entity in %(companies)s
			and counterparty in %(companies)s and counterparty in (select name from `tab{ENTITY}`)
		order by posting_date, source_name""",
		{"types": PARTY_TYPES, "companies": companies},
		as_dict=True,
	):
		result.setdefault((r.entity, r.counterparty), []).append(r)
	return result


def _balances(companies) -> dict:
	"""(entity, counterparty) → (customer and supplier balance, related-party account balance), the latest
	of each account."""
	result = {}
	for r in frappe.db.sql(
		f"""select x.entity, x.counterparty, x.party_type, x.balance
		from `tab{BALANCE}` x
		join (select entity, party_type, party, max(as_of) as as_of from `tab{BALANCE}`
			where entity in %(companies)s and counterparty in %(companies)s
			group by entity, party_type, party) latest
			on latest.entity = x.entity and latest.party_type = x.party_type and latest.party = x.party
			and latest.as_of = x.as_of
		where x.entity in %(companies)s and x.counterparty in %(companies)s""",
		{"companies": companies},
		as_dict=True,
	):
		trade, account = result.get((r.entity, r.counterparty), (0.0, 0.0))
		if r.party_type == ACCOUNT:
			account += r.balance or 0.0
		else:
			trade += r.balance or 0.0
		result[(r.entity, r.counterparty)] = (trade, account)
	return result
