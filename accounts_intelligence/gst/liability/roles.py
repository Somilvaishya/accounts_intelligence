"""The GSTIN's GST role accounts against the returns and the claim register (audit 2026-12-13, section 3.3): one
statement per GSTIN and filed GSTR-3B period, over the role accounts mapped in Accounts Intelligence Settings
(gst/account_roles.py). India Compliance has no portal ledger API, so the portal's side is what the app rebuilds from
the filed returns or keeps in its register.

Each line, per head (or on the total when one of its accounts holds every head, "All"):

	credit_ledger       the Electronic credit ledger accounts' closing against the credit ledger rebuilt from the
	                    filed returns (ledger.py: the opening entered + 4(C) − 6.1 credit used)                      L8
	unclaimed           the Unclaimed ITC accounts' closing against the ITC of the register's bills posted by the
	                    period's end and not claimed in a return up to it (ledger._not_claimed)                       L9
	tax_payable         the Tax payable accounts credited, net, by the GSTIN's set-off journal entries (those that
	                    also touch an Input, Output, credit ledger or unclaimed account: a payment from the bank or the
	                    cash ledger does not) dated after the previous return's cut-off up to this one's, against 6.1
	                    tax paid in cash other than reverse charge (6.1's cash paid less the reverse-charge liability,
	                    as filed: a month that adjusts a negative liability pays less than its liability less credit) L10
	negative_liability  the Negative liability accounts' closing; the negative liability carried is not read from
	                    the filed return (6.1's adjustment column, audit P1-1): shown, never compared
	suspense            the Mismatch suspense accounts' closing against nil                                          L11

A closing is the balance at the period's end with the journal entries on the accounts dated after it up to the filing
date (the moves of a return are often booked the day it is filed), as ledger.py reads the set-off; a period's cut-off
is the later of its end and its filing date. A return filed after the end of the next period is not judged (its window
takes in the next period's entries: state "na"). A line is "not known" (never nil) when no account is mapped, or the
filed figure or the credit ledger's opening cannot be had. A difference of the tolerance or more on a head (on the
total for a total-only line) is "differs".

Issues (amber, section "earlier"), one per line: at the latest period compared, when it differs (a balance carries,
and tax payable's latest period is the one to fix; the message names the first period of the run it differs in): L8,
L9, L11 and L10 alike.
statement (GET) serves the lines with a "drill" per figure (breakup figures roles.books, roles.unclaimed,
roles.payable and ledger.closing). Nothing here writes.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import account_roles, fresh, periods, tieout
from accounts_intelligence.gst.liability import HEADS, gstr3b, issue, ledger, zero

CREDIT, UNCLAIMED, PAYABLE, NEGATIVE, SUSPENSE = "credit_ledger", "unclaimed", "tax_payable", "negative_liability", "suspense"
LINES = {
	CREDIT: (account_roles.CREDIT_LEDGER, "Electronic credit ledger accounts against the credit ledger rebuilt from the "
										  "filed returns"),
	UNCLAIMED: (account_roles.UNCLAIMED, "Unclaimed ITC accounts against the register's ITC booked and not claimed"),
	PAYABLE: (account_roles.TAX_PAYABLE, "Tax payable accounts credited by the set-off against 6.1 tax paid in cash "
										 "(other than reverse charge)"),
	NEGATIVE: (account_roles.NEGATIVE_LIABILITY, "Negative liability accounts against the negative liability carried"),
	SUSPENSE: (account_roles.SUSPENSE, "Mismatch suspense accounts against nil"),
}  # fmt: skip
CODES = {CREDIT: "L8", UNCLAIMED: "L9", PAYABLE: "L10", SUSPENSE: "L11"}
BALANCES = (CREDIT, UNCLAIMED, SUSPENSE)
TIES, DIFFERS, NOT_KNOWN, NA = "ties", "differs", "not_known", "na"
NO_ACCOUNT = "No {0} account is mapped for this GSTIN (Accounts Intelligence Settings, GST account roles)."
NEGATIVE_NOT_READ = ("The negative liability carried is not read from the filed return (6.1's adjustment column): compare "
					 "the accounts with the portal's negative liability statement.")  # fmt: skip
NOT_FILED = "GSTR-3B {0} is not filed: nothing to compare with."


# ── books ───────────────────────────────────────────────────────────────────


def closing(company: str, gstin: str, names, end, until=None) -> dict:
	"""{account: debit − credit} of the GSTIN's GL entries on the accounts up to end, with the journal entries on them
	dated after end up to until."""
	if not names:
		return {}
	rows = frappe.db.sql(
		"""select account, sum(debit - credit) from `tabGL Entry`
		where company = %(company)s and company_gstin = %(gstin)s and account in %(names)s and is_cancelled = 0
			and (posting_date <= %(end)s or (voucher_type = 'Journal Entry' and posting_date > %(end)s
				and posting_date <= %(until)s))
		group by account""",
		{"company": company, "gstin": gstin, "names": list(names), "end": end, "until": until or end},
	)
	return {account: flt(amount, 2) for account, amount in rows}


def window_vouchers(company: str, gstin: str, names, end, until) -> list[str]:
	"""The journal entries of the GSTIN on the accounts dated after end up to until."""
	if not names or getdate(until) <= getdate(end):
		return []
	return frappe.db.sql_list(
		"""select distinct voucher_no from `tabGL Entry`
		where company = %s and company_gstin = %s and account in %s and is_cancelled = 0
			and voucher_type = 'Journal Entry' and posting_date > %s and posting_date <= %s""",
		(company, gstin, list(names), end, until),
	)


def gst_accounts(company: str, gstin: str) -> list[str]:
	"""The accounts a set-off journal entry touches besides tax payable: India Compliance's Input and Output, and the
	GSTIN's credit ledger and unclaimed accounts."""
	return list({**ledger.itc_accounts(company, gstin), **ledger.accounts(company, "Output")})


def setoff_vouchers(company: str, gstin: str, payables, after, until) -> list[str]:
	"""The GSTIN's journal entries on its tax payable accounts dated after after up to until that also touch an Input,
	Output, credit ledger or unclaimed account (the set-off; a payment from the bank or the cash ledger is not one)."""
	others = gst_accounts(company, gstin)
	if not payables or not others:
		return []
	return frappe.db.sql_list(
		"""select distinct gle.voucher_no from `tabGL Entry` gle
		where gle.company = %(company)s and gle.company_gstin = %(gstin)s and gle.account in %(payables)s
			and gle.is_cancelled = 0 and gle.voucher_type = 'Journal Entry'
			and gle.posting_date > %(after)s and gle.posting_date <= %(until)s
			and exists (select 1 from `tabJournal Entry Account` jea where jea.parent = gle.voucher_no
				and jea.parenttype = 'Journal Entry' and jea.account in %(others)s)""",
		{"company": company, "gstin": gstin, "payables": list(payables), "others": others, "after": after,
		 "until": until},
	)  # fmt: skip


def payable_credits(company: str, gstin: str, payables, after, until) -> dict:
	"""{account: credit − debit} of the set-off journal entries (setoff_vouchers) on the tax payable accounts."""
	vouchers = setoff_vouchers(company, gstin, payables, after, until)
	if not vouchers:
		return {}
	rows = frappe.db.sql(
		"""select account, sum(credit - debit) from `tabGL Entry`
		where company = %s and company_gstin = %s and account in %s and is_cancelled = 0
			and voucher_type = 'Journal Entry' and voucher_no in %s
		group by account""",
		(company, gstin, list(payables), vouchers),
	)
	return {account: flt(amount, 2) for account, amount in rows}


def _sum(amounts: dict, heads_of: dict) -> tuple[dict, float]:
	"""(per head, total) of {account: amount} by the accounts' heads (an account of every head: total only)."""
	found = zero()
	for account, amount in amounts.items():
		if heads_of.get(account):
			found[heads_of[account]] = flt(found[heads_of[account]] + amount, 2)
	return found, flt(sum(amounts.values()), 2)


# ── the statement ───────────────────────────────────────────────────────────


def cut_off(gstin: str, period: str):
	"""The later of the period's end and its filing date (its end when not filed)."""
	end = getdate(get_last_day(periods.to_date(period)))
	filed_on = periods.filing_date(gstin, period)
	return max(end, getdate(filed_on)) if filed_on else end


def _cash_other(filed: dict | None) -> dict | None:
	"""6.1 tax paid in cash other than reverse charge, per head: the tax 6.1 paid in cash less the reverse-charge
	liability (paid in cash only). Not the liability less the credit used: a month that sets a negative liability off
	against its tax pays less cash than that, and the books credit tax payable with what was paid."""
	payment = (filed or {}).get("6.1")
	if payment is None:
		return None
	cash, rcm = payment["cash"]["tax"], payment["liability"]["rcm"]
	return {h: flt(flt(cash.get(h)) - flt(rcm.get(h)), 2) for h in HEADS}


def _line(key: str, heads_of: dict, books: dict | None = None, expected: dict | None = None, state=None,
		  why=None) -> dict:  # fmt: skip
	"""One line: books and expected as {account: amount} / per head; compared per head when every account has its
	head, else on the total."""
	role, label = LINES[key]
	by_head = bool(heads_of) and all(heads_of.values())
	line = {"key": key, "role": role, "label": label, "accounts": sorted(heads_of), "by_head": by_head,
			"books": None, "books_total": None, "expected": None, "expected_total": None, "difference": None,
			"difference_total": None, "state": state, "why": why, "drill": {}}  # fmt: skip
	if books is not None:
		heads, total = _sum(books, heads_of)
		line["books"], line["books_total"] = (heads if by_head else None), total
	if expected is not None:
		line["expected"] = {h: flt(expected.get(h), 2) for h in HEADS} if by_head else None
		line["expected_total"] = flt(sum(flt(v) for v in expected.values()), 2)
	if state is None and line["books_total"] is not None and line["expected_total"] is not None:
		tolerance = gst.tolerance()
		if by_head:
			line["difference"] = {h: flt(line["expected"][h] - line["books"][h], 2) for h in HEADS}
			off = any(abs(v) >= tolerance for v in line["difference"].values())
		else:
			off = False
		line["difference_total"] = flt(line["expected_total"] - line["books_total"], 2)
		off = off or abs(line["difference_total"]) >= tolerance
		line["state"] = DIFFERS if off else TIES
	return line


def _period_lines(company, gstin, period, mapped, ledger_row, fact, filed, bills_found) -> list[dict]:
	end, until = fact["end"], fact["until"]
	months = tieout.months(gstin, period)
	previous = periods.return_period(gstin, periods.shift(months[0], -1))
	after = cut_off(gstin, previous)
	late = fact["late"]
	lines = []
	for key, (role, _label) in LINES.items():
		heads_of = mapped[key]
		if not heads_of:
			lines.append(_line(key, heads_of, state=NOT_KNOWN, why=NO_ACCOUNT.format(role.lower())))
			continue
		if key == PAYABLE:
			books = payable_credits(company, gstin, heads_of, after, until)
			expected, why = _cash_other(filed), f"6.1 of GSTR-3B {period} cannot be read."
		else:
			books = closing(company, gstin, heads_of, end, until)
			if key == CREDIT:
				expected, why = ledger_row["closing"], ledger_row["why"]
			elif key == UNCLAIMED:
				expected, why = ledger._not_claimed(bills_found, period, end), None
			elif key == SUSPENSE:
				expected, why = zero(), None
			else:
				expected, why = None, NEGATIVE_NOT_READ
		if late and key != SUSPENSE:
			line = _line(key, heads_of, books, expected, state=NA, why=ledger.FILED_LATE)
		elif expected is None:
			line = _line(key, heads_of, books, None, state=NOT_KNOWN, why=why)
		else:
			line = _line(key, heads_of, books, expected)
		line["window"] = {"after": str(after) if key == PAYABLE else None, "end": str(end), "until": str(until)}
		lines.append(line)
	return lines


def _drill(result: dict):
	from accounts_intelligence.gst import breakup

	gstin = result["gstin"]
	for row in result["rows"]:
		for line in row["lines"]:
			found = {}
			if line["books_total"] is not None:
				found["books"] = breakup.drill("roles.books", gstin, row["period"], line=line["key"])
			if line["expected_total"] is not None:
				if line["key"] == CREDIT:
					found["expected"] = breakup.drill("ledger.closing", gstin, row["period"])
				elif line["key"] == UNCLAIMED:
					found["expected"] = breakup.drill("roles.unclaimed", gstin, row["period"])
				elif line["key"] == PAYABLE:
					found["expected"] = breakup.drill("roles.payable", gstin, row["period"])
			line["drill"] = found
	return result


def build(gstin: str, period: str | None = None) -> dict:
	"""The statement of the GSTIN (every filed GSTR-3B period, oldest first; or the return period of the one given):
	{gstin, tolerance, mapped {line: [accounts]}, rows [{period, filed_on, end, until, lines [line]}]}; a line is
	{key, role, label, accounts, by_head, books, books_total, expected, expected_total, difference, difference_total,
	state (ties, differs, not_known, na), why, window, drill}."""
	company = gst.site_company()
	with periods.cached():
		if period:
			period = periods.return_period(gstin, period)
		mapped = {key: account_roles.accounts(gstin, role) for key, (role, _l) in LINES.items()}
		result = {"gstin": gstin, "tolerance": gst.tolerance(), "rows": [],
				  "mapped": {key: sorted(found) for key, found in mapped.items()}}  # fmt: skip
		if not any(mapped.values()) or gst.is_isd(gstin):
			return result
		_start, ledger_rows, _setoff, facts, _books = ledger._rows(gstin, books=None)
		bills_found = ledger.register_bills(gstin) if mapped[UNCLAIMED] else []
		data = gstr3b._load([gstin])
		for ledger_row in ledger_rows:
			p = ledger_row["period"]
			if period and p != period:
				continue
			record = data["records"].get((gstin, p))
			filed = gstr3b.filed_tables(data["raws"].get((gstin, p)), gstr3b._json(record.hand_tables) if record else None)
			fact = facts[p]
			result["rows"].append({
				"period": p, "filed_on": str(periods.filing_date(gstin, p) or "") or None, "end": str(fact["end"]),
				"until": str(fact["until"]),
				"lines": _period_lines(company, gstin, p, mapped, ledger_row, fact, filed, bills_found),
			})  # fmt: skip
		if period and not result["rows"]:
			why = NOT_FILED.format(period)
			result["rows"].append({"period": period, "filed_on": None, "end": None, "until": None,
								   "lines": [_line(key, mapped[key], state=NOT_KNOWN, why=why) for key in LINES]})  # fmt: skip
	return _drill(result)


# ── issues L8–L11 ───────────────────────────────────────────────────────────


def _amounts_text(line: dict) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	if line["by_head"]:
		return ", ".join(f"{HEAD_LABEL[h]} {gst.money(v)}" for h, v in line["difference"].items() if flt(v)) or "nil"
	return f"{gst.money(line['difference_total'])} in all"


ACTIONS = {
	CREDIT: "Book each return as filed: the claim (Dr credit ledger, Cr Input or Unclaimed: 4A), the set-off (Cr credit "
			"ledger: 6.1 credit used) and reversals (Cr credit ledger: 4B); check the ledger's opening.",
	UNCLAIMED: "At each return, move the ITC held back (not in GSTR-2B, IMS pending, deferred) from Input to Unclaimed, "
			   "and to the credit ledger when it is claimed, so the account equals the register's unclaimed ITC.",
	PAYABLE: "Book the set-off as filed: the cash part of 6.1 (other than reverse charge) to the tax payable accounts, "
			 "cleared from the cash ledger.",
	SUSPENSE: "Find what the suspense holds and move it to the account it belongs to (Input, Unclaimed, credit ledger or "
			  "GST expense), with the GSTIN.",
}  # fmt: skip


def _issue(gstin, period, line, names, first=None) -> dict:
	reference = gstr3b._reference(names, gstin, period)
	since = f" It differs since GSTR-3B {first}." if first and first != period else ""
	return issue(
		CODES[line["key"]], gstin, period,
		f"{line['label']} of {gstin} after GSTR-3B {period} (expected − books): {_amounts_text(line)} "
		f"({', '.join(line['accounts'])}).{since}",
		ACTIONS[line["key"]],
		severity="amber", section="earlier", reference_doctype=reference[0], reference_name=reference[1],
		amounts=line["difference"] if line["by_head"] else None,
	)  # fmt: skip


def gstin_issues(gstin: str, names: set) -> list[dict]:
	"""Each line's issue at the latest period compared, when it differs there, naming the first period of the run it
	differs in: the balances (L8, L9, L11), which carry, and tax payable (L10), whose latest period is the one to fix —
	one issue per line, never one per period (a mapping made in one click would otherwise raise every period at once)."""
	found = build(gstin)
	out = []
	for key in (*BALANCES, PAYABLE):
		compared = [(row["period"], line) for row in found["rows"] for line in row["lines"]
					if line["key"] == key and line["state"] in (TIES, DIFFERS)]  # fmt: skip
		if compared and compared[-1][1]["state"] == DIFFERS:
			first = compared[-1][0]
			for p, line in reversed(compared):
				if line["state"] != DIFFERS:
					break
				first = p
			out.append(_issue(gstin, compared[-1][0], compared[-1][1], names, first))
	return out


def issues(gstin: str | None = None) -> list[dict]:
	"""L8–L11 of the company's GSTINs (or one) that have role accounts mapped."""
	if not gst.enabled():
		return []
	gstins = [g for g in gst.return_gstins(gstin) if account_roles.rows(g)]
	if not gstins:
		return []
	names = set(
		frappe.get_all(gstr3b.DOCTYPE, filters={"gstin": ["in", gstins], "return_type": gstr3b.RETURN_TYPE}, pluck="name")
	)
	out = []
	with periods.cached():
		for g in gstins:
			out += gstin_issues(g, names)
	return out


# ── endpoint ────────────────────────────────────────────────────────────────


def _check(gstin: str | None = None, period: str | None = None, **_rest):  # not **_: it would hide _()
	from accounts_intelligence.gst import api

	api.require(api.VIEW_ROLES)
	if not gstin:
		frappe.throw(_("Give the GSTIN."))
	api._own_gstin(gstin)
	if period:
		api._period_arg(period)


@frappe.whitelist(methods=["GET"])
@fresh.cached(_check)
def statement(gstin: str, period: str | None = None) -> dict:
	"""The GSTIN's GST role accounts against its filed GSTR-3B returns and the claim register, per filed period.

	Lines per period (gst/liability/roles.py): the electronic credit ledger accounts' closing against the credit ledger
	rebuilt from the filed returns (L8), the unclaimed ITC accounts against the register's ITC booked and not claimed
	(L9), the tax payable accounts credited by the set-off against 6.1 tax paid in cash other than reverse charge (L10),
	the negative liability accounts (shown; the carried figure is not read from the return), and the mismatch suspense
	accounts against nil (L11). Each line has books, expected and difference per head (or totals when an account holds
	every head), a state (ties, differs, not_known, na) with why, and a drill per figure. period (MMYYYY): that return
	period only. Accounts come from Accounts Intelligence Settings, GST account roles. Served from the cache (refresh=1
	works it out now). Roles: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User / Manager, System Manager.
	"""
	return build(gstin, period or None)
