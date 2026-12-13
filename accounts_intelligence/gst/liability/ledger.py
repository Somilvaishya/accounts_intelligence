"""The electronic credit ledger, rebuilt from the filed GSTR-3B returns, against the books (spec round 2, sections 4
and 11: L5, L6). India Compliance has no GSTN ledger API: the portal's ledger is rebuilt here.

Per GSTIN, from an opening balance entered once (the ledger before the first period under control), each filed
return in period order (a return not filed does not move the ledger):
	in      the return's net ITC, 4(C)
	used    the credit 6.1 shows used, summed per credit head (IGST credit used for IGST, CGST and SGST is IGST used)
	closing the period before's closing + in - used
An opening not entered is not zero: no closing at all until it is (D12, missing.py). A return whose 4(C) or 6.1
cannot be read has no in / used, and no closing from it on: never zero.

Books, per head, of the GL entries carrying the GSTIN (GL Entry company_gstin) up to the period's end, on its ITC
accounts (itc_accounts: India Compliance's Input accounts with the GSTIN's electronic credit ledger and unclaimed ITC
accounts of Accounts Intelligence Settings, so a move between them changes nothing, audit P1-4) and India
Compliance's Output (liability) accounts; the set-off of a period is often booked after its end, on the day its return
is filed, so journal entries that set it off (debit an Output account, or the GSTIN's tax payable account, and credit
an ITC account, or pay output tax) dated after the period's end and up to its filing date count as the period's:
	books input        ITC balance (debit - credit), less the ITC of the bills posted by the period's end that no
	                   return up to the period claims (unclaimed, or claimed in a later period): the Input account
	                   takes a bill's ITC when it is posted, the ledger when a return claims it
	L5                 closing ≠ books input, by the tolerance on a head: red per period when the books record the
	                   set-off (a journal entry debiting an Output or tax payable account and crediting an ITC
	                   account of the GSTIN, from the start period); else one amber per GSTIN: the ledger cannot be
	                   compared
	L6                 Output balance (credit - debit) ≠ 0 at a filed period's end (with its set-off) when a set-off
	                   entry is in the period: output tax left after the set-off
A return filed after the end of the next period would take that period's set-off into its own: it is not judged
(state "na", why); the next return filed on time is compared with every set-off up to its filing, as balances are
cumulative.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.liability import HEADS, add, gstr3b, issue, zero

STATUS = "Accounts Intelligence GSTIN Status"
ACCOUNT_HEADS = {
	"igst_account": "igst",
	"cgst_account": "cgst",
	"sgst_account": "sgst",
	"cess_account": "cess",
	"cess_non_advol_account": "cess",
}
T_TIES, T_DIFFERS, T_UNREADABLE, T_NA = "ties", "differs", "unreadable", "na"
NO_OPENING = "the credit ledger's opening is not entered (enter it on this page)"
FILED_LATE = "filed late; compared cumulatively at the next period that was filed on time"


def accounts(company: str, account_type: str) -> dict:
	"""{account: head} of India Compliance's GST accounts of the type ("Input", "Output") for the company."""
	from india_compliance.gst_india.utils import get_gst_accounts_by_type

	found = get_gst_accounts_by_type(company, account_type, throw=False) or {}
	return {found[field]: head for field, head in ACCOUNT_HEADS.items() if found.get(field)}


def itc_accounts(company: str, gstin: str) -> dict:
	"""{account: head} the GSTIN's books hold its input tax credit in: India Compliance's Input accounts with the GSTIN's
	electronic credit ledger and unclaimed ITC accounts (account_roles, audit P1-4): moves between them change nothing."""
	from accounts_intelligence.gst import account_roles

	return {**accounts(company, "Input"), **account_roles.itc_accounts(gstin)}


def liability_accounts(company: str, gstin: str) -> dict:
	"""{account: head} a set-off debits: India Compliance's Output accounts and the GSTIN's tax payable accounts
	(account_roles): a journal entry debiting one and crediting an ITC account uses credit."""
	from accounts_intelligence.gst import account_roles

	return {**accounts(company, "Output"), **account_roles.payable_accounts(gstin)}


def opening(gstin: str) -> dict | None:
	"""The credit ledger's opening per head; None when it is not entered (or what is stored is not a figure per
	head): never zero by default."""
	return parse_opening(frappe.db.get_value(STATUS, gstin, "ledger_opening"))


def parse_opening(value) -> dict | None:
	try:
		found = json.loads(value) if isinstance(value, str) else value
	except ValueError:
		return None
	if not isinstance(found, dict):
		return None
	return {h: flt(found.get(h), 2) for h in HEADS}


def set_opening(gstin: str, values: dict):
	"""The credit ledger's balance before the first period under control, per head."""
	_set_heads(gstin, "ledger_opening", values)


def ecrs_opening(gstin: str) -> dict | None:
	"""The ECRS (Electronic Credit Reversal and Re-claimed Statement) balance before the first period under control, per
	head: ITC reversed in 4(B)(2) before it and not reclaimed yet. None when it is not entered: never nil by default
	(the ECRS rebuilt from the returns, gstr3b._ecrs_before, starts from it)."""
	return parse_opening(frappe.db.get_value(STATUS, gstin, "ecrs_opening"))


def set_ecrs_opening(gstin: str, values: dict):
	"""The ECRS balance before the first period under control, per head (GSTN's ECRS statement of that day)."""
	_set_heads(gstin, "ecrs_opening", values)


def _set_heads(gstin: str, field: str, values: dict):
	if not isinstance(values, dict):
		frappe.throw(_("The opening is a figure per head."))
	heads = {}
	for head in HEADS:
		value = values.get(head) or 0
		if isinstance(value, bool) or not isinstance(value, int | float | str):
			frappe.throw(_("{0}: every figure must be a number.").format(head))
		try:
			heads[head] = flt(float(value), 2)
		except ValueError:
			frappe.throw(_("{0}: every figure must be a number.").format(head))
	if frappe.db.exists(STATUS, gstin):
		frappe.db.set_value(STATUS, gstin, field, json.dumps(heads))
	else:
		frappe.get_doc({"doctype": STATUS, "gstin": gstin, field: json.dumps(heads)}).insert(ignore_permissions=True)


# ── books ───────────────────────────────────────────────────────────────────


def _balance(company, gstin, names: dict, until, sign: int, vouchers=None, after=None) -> dict:
	"""Per head, sign × (debit − credit) of the GL entries of the accounts carrying the GSTIN up to until (only the
	given journal entries, after a date, when vouchers is given)."""
	result = zero()
	if not names or (vouchers is not None and not vouchers):
		return result
	conditions = ["company = %(company)s", "company_gstin = %(gstin)s", "account in %(accounts)s",
				  "is_cancelled = 0", "posting_date <= %(until)s"]  # fmt: skip
	if vouchers is not None:
		conditions += ["voucher_type = 'Journal Entry'", "voucher_no in %(vouchers)s", "posting_date > %(after)s"]
	rows = frappe.db.sql(
		f"""select account, sum(debit - credit) as amount from `tabGL Entry`
		where {' and '.join(conditions)} group by account""",
		{"company": company, "gstin": gstin, "accounts": list(names), "until": until,
		 "vouchers": list(vouchers or []) or [""], "after": after},
		as_dict=True,
	)  # fmt: skip
	for row in rows:
		head = names[row.account]
		result[head] = flt(result[head] + sign * flt(row.amount), 2)
	return result


def setoff_entries(company: str, gstin: str, inputs: dict, outputs: dict) -> dict:
	"""{journal entry: (posting date, sets off with credit)} of the GSTIN's submitted journal entries from the start
	period that debit an outputs account (Output, or the GSTIN's tax payable: liability_accounts): with credit when they
	also credit an inputs account (itc_accounts), else a cash payment."""
	if not outputs:
		return {}
	rows = frappe.db.sql(
		"""
		select je.name, je.posting_date,
			max(case when jea.account in %(outputs)s and jea.debit > 0 then 1 else 0 end) as debits_output,
			max(case when jea.account in %(inputs)s and jea.credit > 0 then 1 else 0 end) as credits_input
		from `tabJournal Entry` je
		join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
		where je.docstatus = 1 and je.company = %(company)s and je.company_gstin = %(gstin)s
			and je.posting_date >= %(start)s and ifnull(je.is_opening, 'No') = 'No'
		group by je.name, je.posting_date
		""",
		{"company": company, "gstin": gstin, "outputs": list(outputs), "inputs": list(inputs) or [""],
		 "start": periods.to_date(gst.start_period())},
		as_dict=True,
	)  # fmt: skip
	return {r.name: (getdate(r.posting_date), bool(r.credits_input)) for r in rows if r.debits_output}


def register_bills(gstin: str, period: str | None = None) -> list[tuple]:
	"""[(posting date, key of the GSTR-3B period it is claimed in or None, ITC per head)] of the GSTIN's bills under
	the register (Unclaimed or Claimed) that carry ITC: the books' Input account takes a bill's ITC when it is posted,
	the credit ledger when a return claims it (round 3, R4). period: only those _not_claimed can count for it (posted by
	its end, unclaimed or claimed from its quarter on), for one row's books input."""
	from accounts_intelligence.gst import bills

	company, out = gst.site_company(), []
	for doctype in gst.DOCTYPES:
		filters = {"company": company, "company_gstin": gstin, "docstatus": 1,
				   "ai_itc_status": ["in", [gst.STATUS_UNCLAIMED, gst.STATUS_CLAIMED]]}  # fmt: skip
		if period:
			filters["posting_date"] = ["<=", get_last_day(periods.to_date(period))]
		names = frappe.get_all(doctype, filters=filters, fields=["name", "ai_itc_status", "ai_itc_claimed_in"])
		if period:
			since = periods.key(periods.shift(period, -3))
			names = [r for r in names if r.ai_itc_status == gst.STATUS_UNCLAIMED or not periods.is_valid(r.ai_itc_claimed_in)
					 or periods.key(r.ai_itc_claimed_in) > since]  # fmt: skip
		names = [r.name for r in names]
		for first in range(0, len(names), 500):
			for row in bills.load(doctype, names[first : first + 500]).values():
				if not bills.has_itc(row):
					continue
				claimed = row.ai_itc_claimed_in if row.ai_itc_status == gst.STATUS_CLAIMED else None
				key = periods.key(periods.return_period(gstin, claimed)) if periods.is_valid(claimed) else None
				out.append((getdate(row.posting_date), key, row.itc))
	return out


def _not_claimed(found: list[tuple], period: str, end) -> dict:
	"""ITC per head of the bills posted by end and not claimed in a return up to period (unclaimed, or claimed later)."""
	total, key = zero(), periods.key(period)
	for posted, claimed, itc in found:
		if posted <= end and (claimed is None or claimed > key):
			add(total, itc)
	return total


# ── the ledger ──────────────────────────────────────────────────────────────


def _rows(gstin: str, books: bool | str = True, upto: str | None = None):
	"""(opening, rows, set-off in books, per-period set-off facts) of the GSTIN's credit ledger. Without books, a row's
	books_input is read only where it is compared (a closing is known and the return was not filed late): the issues
	need nothing else. upto: only the returns of that period and before; books "last": books_input of the last row
	only (Home); books None: no books_input at all (the role statement, roles.py, reads the closings only)."""
	company = gst.site_company()
	filed_periods = [p for p in gstr3b.return_periods(gstin) if periods.is_filed(gstin, p)
					 and (upto is None or periods.key(p) <= periods.key(upto))]  # fmt: skip
	last = filed_periods[-1] if filed_periods else None
	inputs, outputs = itc_accounts(company, gstin), accounts(company, "Output")
	entries = setoff_entries(company, gstin, inputs, liability_accounts(company, gstin))
	with_credit = {name: day for name, (day, credit) in entries.items() if credit}
	data = gstr3b._load([gstin])
	start = opening(gstin)
	closing = None if start is None else dict(start)
	broken = None  # the first return whose 4(C) or 6.1 cannot be read
	rows, facts = [], {}
	bills_of = None  # read once, when a books input is first worked out

	for period in filed_periods:
		wanted = books is True or (books == "last" and period == last)
		end = getdate(get_last_day(periods.to_date(period)))
		filed_on = periods.filing_date(gstin, period)
		until = max(end, filed_on) if filed_on else end
		next_end = getdate(
			get_last_day(periods.to_date(periods.return_period(gstin, periods.shift(period, 1))))
		)
		late = bool(filed_on and filed_on > next_end)  # its window would take in the next period's set-off
		later = [n for n, day in with_credit.items() if end < day <= until]

		def books_input(end=end, until=until, later=later, period=period):
			balance = add(_balance(company, gstin, inputs, end, 1), _balance(company, gstin, inputs, until, 1, later, end))
			return add(balance, _not_claimed(bills_of, period, end), -1)

		record = data["records"].get((gstin, period))
		filed = gstr3b.filed_tables(
			data["raws"].get((gstin, period)), gstr3b._json(record.hand_tables) if record else None
		)
		itc_in = filed["4"]["4C"] if filed and filed.get("4") is not None else None
		itc_used = None
		if filed and filed.get("6.1") is not None:
			itc_used = {credit: flt(sum(filed["6.1"]["itc"][credit].values()), 2) for credit in HEADS}
		if itc_in is None or itc_used is None:
			broken = broken or period
		if closing is not None and itc_in is not None and itc_used is not None:
			closing = add(add(dict(closing), itc_in), itc_used, -1)
		else:
			closing = None
		difference, why = None, None
		compared = closing is not None and not late
		wanted = wanted or (books is False and compared)
		if wanted and bills_of is None:
			bills_of = register_bills(gstin, last if books == "last" else None)
		book = books_input() if wanted else None
		if closing is None:
			state = T_UNREADABLE
			why = NO_OPENING if start is None else f"4(C) or 6.1 of GSTR-3B {broken} cannot be read"
		elif late:
			state, why = T_NA, FILED_LATE
		elif book is None:  # books "last": a row before the last is not compared here
			state = T_NA
		else:
			difference = {h: flt(closing[h] - book[h], 2) for h in HEADS}
			state = T_DIFFERS if any(abs(difference[h]) >= gst.tolerance() for h in HEADS) else T_TIES
		rows.append({
			"period": period, "itc_in": itc_in, "itc_used": itc_used, "closing": None if closing is None else dict(closing),
			"books_input": book, "difference": difference, "state": state, "why": why,
		})  # fmt: skip
		payments = [n for n, (day, _credit) in entries.items() if end < day <= until]
		in_period = any(periods.to_date(period) <= day <= until for day in with_credit.values())
		facts[period] = {
			"until": until,
			"end": end,
			"payments": payments,
			"in_period": in_period,
			"late": late,
		}
	return start, rows, bool(with_credit), facts, (company, outputs)


def credit_ledger(gstin: str) -> dict:
	"""{"opening": heads | None, "opening_set": bool, "rows": [{period, itc_in, itc_used, closing, books_input,
	difference, state, why}], "setoff_in_books": bool, "ecrs_opening": heads | None (ecrs_opening)}; a figure that
	cannot be had (no opening, 4C or 6.1 unreadable, or after one) is None; why says why a row is not compared."""
	with periods.cached():
		start, rows, setoff, _facts, _books = _rows(gstin)
	return {"opening": start, "opening_set": start is not None, "rows": rows, "setoff_in_books": setoff,
			"ecrs_opening": ecrs_opening(gstin)}  # fmt: skip


def latest_row(gstin: str, period: str) -> dict | None:
	"""The credit ledger's row of the latest return filed up to the period (the Credit ledger page's row), its books
	input worked out for it alone (Home: not the whole history's)."""
	with periods.cached():
		_start, rows, _setoff, _facts, _books = _rows(gstin, books="last", upto=period)
	return rows[-1] if rows else None


# ── issues L5, L6 ───────────────────────────────────────────────────────────


def _text(heads: dict) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	return ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(heads[h]))}" for h in HEADS if flt(heads[h]))


def _gstin_issues(gstin: str, names: set) -> list[dict]:
	start, rows, setoff, facts, (company, outputs) = _rows(gstin, books=False)
	out = []
	differing = [r for r in rows if r["state"] == T_DIFFERS]
	if setoff:
		for row in differing:
			reference = gstr3b._reference(names, gstin, row["period"])
			out.append(
				issue(
					"L5", gstin, row["period"],
					f"Credit ledger of {gstin} after GSTR-3B {row['period']} (rebuilt from the filed returns) differs "
					f"from the books' input tax (ledger − books): {_text(row['difference'])}.",
					"Find the credit booked but not filed (or filed but not booked) and the set-off not booked as filed; "
					"correct the books or the next return.",
					section="earlier", reference_doctype=reference[0], reference_name=reference[1],
					amounts=row["difference"],
				)
			)  # fmt: skip
	elif differing:
		row = differing[-1]
		reference = gstr3b._reference(names, gstin, row["period"])
		out.append(
			issue(
				"L5", gstin, row["period"],
				f"Books of {gstin} do not record the GST set-off (no journal entry moves output tax against input "
				"tax): the credit ledger rebuilt from the filed returns cannot be compared with them.",
				"Book each period's set-off (output tax against input tax, the rest paid in cash) as filed in 6.1.",
				severity="amber", section="earlier", reference_doctype=reference[0], reference_name=reference[1],
			)
		)  # fmt: skip
	for period, fact in facts.items():
		if not fact["in_period"] or fact["late"]:  # a late return's window holds the next period's set-off
			continue
		left = add(
			_balance(company, gstin, outputs, fact["end"], -1),
			_balance(company, gstin, outputs, fact["until"], -1, fact["payments"], fact["end"]),
		)
		if any(abs(left[h]) >= gst.tolerance() for h in HEADS):
			reference = gstr3b._reference(names, gstin, period)
			out.append(
				issue(
					"L6", gstin, period,
					f"Output tax of {gstin} is left in the books after the set-off of GSTR-3B {period}: {_text(left)}.",
					"Book the rest of the set-off (credit used and cash paid as in 6.1) so the output tax accounts "
					"close at nil.",
					section="earlier", reference_doctype=reference[0], reference_name=reference[1], amounts=left,
				)
			)  # fmt: skip
	return out


def issues(gstin: str | None = None) -> list[dict]:
	"""L5 and L6 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = gst.return_gstins(gstin)
	if not gstins:
		return []
	names = set(
		frappe.get_all(gstr3b.DOCTYPE, filters={"gstin": ["in", gstins], "return_type": gstr3b.RETURN_TYPE}, pluck="name")
	)
	out = []
	with periods.cached():
		for g in gstins:
			out += _gstin_issues(g, names)
	return out
