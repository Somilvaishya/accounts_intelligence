"""Rule 37 of the CGST Rules: credit on a bill not paid within 180 days of the invoice (issues V1, V2).

Rule 37(1), as substituted by Notification 19/2022-Central Tax (28 September 2022, from 1 October 2022): a registered
person who has availed ITC on an inward supply, other than one taxed on reverse charge, and fails to pay the supplier the
value of the supply with the tax on it, wholly or partly, within the time in the second proviso to section 16(2) (180
days from the date of the invoice), "shall pay or reverse an amount equal to the input tax credit availed in respect of
such supply, proportionate to the amount not paid to the supplier, along with interest payable thereon under section
50, while furnishing the return in FORM GSTR-3B for the tax period immediately following the period of one hundred and
eighty days from the date of the issue of the invoice". Rule 37(2): when the payment is made later, the credit may be
re-availed; rule 37(4): the section 16(4) limit does not apply to that re-availment.

What is worked out here, per claimed Purchase Invoice of the company's GSTINs (not reverse charge, not a return, ITC in
4(A)(5) "All other ITC": imports, Bills of Entry and ISD credit are not supplies paid to a supplier):
	invoice date     the supplier's bill date (periods.invoice_date), else the posting date
	day 180          invoice date + 180 days; a bill is judged once that day has come
	unpaid           the bill's own amount in ERPNext's Payment Ledger (payable: credit − debit, so the bill is positive and
	                 every payment, debit note, journal or write-off against it negative) less everything against it made
	                 on or before day 180, each on its own voucher's posting date (not the date a later reconciliation
	                 takes effect on); a debit note against the bill whose ledger entry stays on the note itself (ERPNext's
	                 "update outstanding for self") counts against the bill. Then the supplier's unallocated payments
	                 (Payment or Journal Entries in the ledger against themselves) made by that day pay its bills oldest
	                 first by invoice date; what is left of this bill is unpaid. share = unpaid ÷ the bill's amount, 0 to 1
	reversal         the ITC claimed on the bill per head × share (2 decimals)
	period due       the GSTR-3B period after the one day 180 falls in ("the tax period immediately following the period
	                 of one hundred and eighty days"; a quarterly filer's next quarter), never before the bill's claim
	                 period
A bill with nothing in the Payment Ledger cannot be judged: its unpaid amount is None (a note, never zero).

V1  a bill due for reversal with none booked (no register row Reversed, Reclaim due or Reclaimed): red once the due
    period's GSTR-3B is filed or past its due date, amber before; a Draft row says which journal entry to submit
V2  a reclaim booked (Reclaimed) while the bill is still not fully paid
A booked reversal becomes "reclaim due" once the bill is fully paid (unpaid today below the tolerance).
"""

import datetime

import frappe
from frappe.utils import add_days, flt, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, due, periods
from accounts_intelligence.gst.reversal import (
	BOOKED,
	CANCELLED,
	DOCTYPE,
	DRAFT,
	DUE,
	RECLAIM_DUE,
	RECLAIMED,
	REVERSED,
	RULE_37,
	STATE_RECLAIM_DUE,
	STATE_RECLAIMED,
	heads,
	issue,
	once,
)

DAYS = 180
CLASSES = frozenset({bills.RD_B2B, bills.RD_SEZ})
REGISTER_FIELDS = [
	"name", "rule", "gstin", "reference_doctype", "reference_name", "period", "due_period", "igst", "cgst", "sgst",
	"cess", "journal_entry", "status", "reclaim_period", "reclaim_journal_entry", "note", "creation",
]  # fmt: skip


def _today(today=None) -> datetime.date:
	return getdate(today) if today else periods.today()


# ── payment ledger ──────────────────────────────────────────────────────────


class Ledger:
	"""What the bills' suppliers were owed, from ERPNext's Payment Ledger, in four queries however many bills: every
	ledger entry of the suppliers in the company, the Purchase Invoices they are against, and the posting dates of the
	vouchers behind them.
		bills     {bill: {amount, supplier, entries: [(date, amount, voucher type, voucher)]}}: amount the bill's own
		          credit to the supplier, entries everything against it (payments, debit notes, journals, write-offs,
		          its own paid part)
		advances  {supplier: [(date, amount, voucher, voucher type)]}: Payment and Journal Entries in the ledger against
		          themselves (an advance or on-account payment, allocated to no bill), negative when paid to the
		          supplier
		order     {supplier: [bills by invoice date]}: the order unallocated payments pay them in (oldest first)"""

	def __init__(self, suppliers):
		self.bills, self.advances, self.order, self.rank, self._owed = {}, {}, {}, {}, {}
		suppliers = [s for s in dict.fromkeys(suppliers or []) if s]
		if not suppliers:
			return
		rows = frappe.db.sql(
			"""
			select party, voucher_type, voucher_no, against_voucher_type, against_voucher_no, posting_date, amount
			from `tabPayment Ledger Entry`
			where company = %(company)s and party_type = 'Supplier' and party in %(suppliers)s
				and delinked = 0 and docstatus = 1
			""",
			{"company": gst.site_company(), "suppliers": suppliers},
			as_dict=True,
		)
		invoices = {
			r.name: r
			for r in frappe.get_all(
				"Purchase Invoice",
				filters={"name": ["in", list({r.against_voucher_no for r in rows
											   if r.against_voucher_type == "Purchase Invoice"}) or [""]]},
				fields=["name", "supplier", "bill_date", "posting_date", "is_return", "return_against"],
			)
		}  # fmt: skip
		dates = _voucher_dates(rows)
		for row in rows:
			on = dates.get((row.voucher_type, row.voucher_no)) or getdate(row.posting_date)
			amount = flt(row.amount)
			if row.against_voucher_type in ("Payment Entry", "Journal Entry"):
				if row.against_voucher_no == row.voucher_no:
					self.advances.setdefault(row.party, []).append((on, amount, row.voucher_no, row.voucher_type))
				continue
			if row.against_voucher_type != "Purchase Invoice":
				continue
			invoice = invoices.get(row.against_voucher_no)
			if invoice and invoice.is_return:
				if invoice.return_against and row.voucher_no == invoice.name:
					# a debit note whose entry stays on the note itself: it settles the bill it is against
					self._bill(invoice.return_against, row.party).entries.append((on, amount, row.voucher_type, row.voucher_no))
				continue
			entry = self._bill(row.against_voucher_no, row.party)
			if (
				row.voucher_type == "Purchase Invoice"
				and row.voucher_no == row.against_voucher_no
				and amount > 0
			):
				entry.amount = flt(entry.amount + amount, 2)
			else:
				entry.entries.append((on, amount, row.voucher_type, row.voucher_no))
		self.bills = {name: entry for name, entry in self.bills.items() if entry.amount > 0}
		for name, entry in self.bills.items():
			invoice = invoices.get(name) or {}
			entry.invoice_date = periods.invoice_date(invoice) if invoice else None
			self.order.setdefault(entry.supplier, []).append(name)
		for names in self.order.values():
			names.sort(key=lambda n: (getdate(self.bills[n].invoice_date or "2000-01-01"), n))
		self.rank = {name: i for names in self.order.values() for i, name in enumerate(names)}

	def _bill(self, name, supplier):
		return self.bills.setdefault(name, frappe._dict(amount=0.0, supplier=supplier, entries=[]))

	def owed(self, name, day) -> float:
		"""What the bill's own ledger says was still owed at the end of day (never below zero; unrounded, the callers
		round what they show)."""
		key = (name, day)
		if key not in self._owed:
			entry = self.bills[name]
			self._owed[key] = max(
				entry.amount + sum(amount for on, amount, *_voucher in entry.entries if on <= day), 0.0
			)
		return self._owed[key]

	def unpaid(self, name, day) -> tuple[float | None, float, list[str]]:
		"""(what was still owed on the bill at the end of day, the part of it the supplier's unallocated payments made by
		then paid, those payments); (None, 0, []) when the ledger has no bill."""
		entry = self.bills.get(name)
		if not entry:
			return None, 0.0, []
		day = getdate(day)
		own = self.owed(name, day)
		paid = [item for item in self.advances.get(entry.supplier, []) if item[0] <= day]
		pool = -sum(amount for _on, amount, *_voucher in paid)
		if pool <= 0 or own <= 0:
			return flt(own, 2), 0.0, []
		left = pool - self._older(name, day)
		covered = flt(min(own, max(left, 0.0)), 2)
		return flt(own - covered, 2), covered, [voucher for _on, amount, voucher, _type in paid if amount < 0]

	def _older(self, name, day) -> float:
		"""What the supplier's bills older than this one still owed at the end of day: the unallocated payments pay
		them first."""
		entry = self.bills[name]
		return sum(self.owed(other, day) for other in self.order[entry.supplier][: self.rank[name]])

	def trace(self, name, day) -> frappe._dict | None:
		"""The documents behind unpaid(name, day) (the drill-down of a Rule 37 row): {amount: the bill's, unpaid,
		entries: [(voucher type, voucher, date, amount)] against the bill on or before day, one per voucher, negative
		when it paid; over: what they paid beyond the bill (owed is never below nil); pool: [(voucher type, voucher,
		date, paid, part)] the supplier's unallocated payments made by day and the part of each that pays this bill}.
		Which payment pays which bill is not in the ledger: the pool pays the supplier's bills oldest first (unpaid),
		so the payments are taken oldest first too, the older bills' part first (money back from the supplier, a
		positive entry, takes off the latest payments before it). None when the ledger has no bill."""
		entry = self.bills.get(name)
		unpaid, covered, _vouchers = self.unpaid(name, day)
		if unpaid is None:
			return None
		day = getdate(day)
		entries = {}
		for on, amount, voucher_type, voucher in entry.entries:
			if on <= day:
				found = entries.setdefault((voucher_type, voucher), [on, 0.0])
				found[0], found[1] = min(found[0], on), found[1] + amount
		owed = entry.amount + sum(amount for _on, amount in entries.values())
		pool = []
		if covered > 0:
			skip, need = self._older(name, day), covered
			for voucher_type, voucher, on, paid in _payments(self.advances.get(entry.supplier, []), day):
				if skip >= paid:
					skip -= paid
					continue
				part = min(paid - skip, need)
				skip = 0.0
				pool.append((voucher_type, voucher, on, paid, part))
				need -= part
				if need <= 1e-9:
					break
		return frappe._dict(
			amount=entry.amount, unpaid=unpaid, over=max(-owed, 0.0), pool=pool,
			entries=[(t, v, on, amount) for (t, v), (on, amount) in sorted(entries.items(), key=lambda i: (i[1][0], i[0]))],
		)  # fmt: skip


def _payments(advances, day) -> list[tuple]:
	"""[(voucher type, voucher, date, paid)] of the supplier's unallocated payments made by day, oldest first, each
	positive: money back from the supplier (a voucher whose net is positive in the ledger) takes off the latest
	payments before it, or the next ones when none is before it."""
	net = {}
	for on, amount, voucher, voucher_type in advances:
		if on <= day:
			found = net.setdefault((voucher_type, voucher), [on, 0.0])
			found[0], found[1] = min(found[0], on), found[1] - amount
	stream, owed_back = [], 0.0
	for (voucher_type, voucher), (on, paid) in sorted(net.items(), key=lambda i: (i[1][0], i[0][1])):
		if paid > 0:
			taken = min(paid, owed_back)
			paid, owed_back = paid - taken, owed_back - taken
			if paid > 1e-9:
				stream.append([voucher_type, voucher, on, paid])
		elif paid < 0:
			back = -paid
			while back > 1e-9 and stream:
				taken = min(stream[-1][3], back)
				stream[-1][3] -= taken
				back -= taken
				if stream[-1][3] <= 1e-9:
					stream.pop()
			owed_back += back
	return [tuple(item) for item in stream]


def _voucher_dates(rows) -> dict[tuple, datetime.date]:
	"""{(voucher type, voucher): its own posting date}: a payment reconciled later shows in the ledger on the date the
	reconciliation takes effect, but it was made on its own date."""
	wanted = {}
	for row in rows:
		wanted.setdefault(row.voucher_type, set()).add(row.voucher_no)
	found = {}
	for doctype, names in wanted.items():
		if doctype not in ("Payment Entry", "Journal Entry", "Purchase Invoice"):
			continue
		for row in frappe.get_all(
			doctype, filters={"name": ["in", list(names)]}, fields=["name", "posting_date"]
		):
			found[(doctype, row.name)] = getdate(row.posting_date)
	return found


# ── candidates ──────────────────────────────────────────────────────────────


def day_180(invoice_date) -> datetime.date:
	return add_days(getdate(invoice_date), DAYS)


def period_due(gstin: str, invoice_date, claimed_in: str | None = None) -> str:
	"""The GSTR-3B period the reversal is due in: the one after the period day 180 falls in (Notification 19/2022: "the
	tax period immediately following the period of one hundred and eighty days"; a quarterly filer's next quarter), and
	never before the bill's claim period."""
	falls_in = periods.return_period(gstin, periods.period_of(day_180(invoice_date)))
	due_in = periods.return_period(gstin, periods.shift(falls_in, 1))
	if periods.is_valid(claimed_in):
		due_in = max(due_in, periods.return_period(gstin, claimed_in), key=periods.key)
	return due_in


def _claimed(gstins, last_invoice_date) -> list[str]:
	"""Names of the claimed, submitted, non-reverse-charge, non-return Purchase Invoices of the GSTINs whose invoice date
	can be on or before last_invoice_date (exactly judged later with periods.invoice_date)."""
	return frappe.db.sql_list(
		"""
		select name from `tabPurchase Invoice`
		where company = %(company)s and company_gstin in %(gstins)s and docstatus = 1
			and ai_itc_status = %(claimed)s and ifnull(is_reverse_charge, 0) = 0 and ifnull(is_return, 0) = 0
			and ifnull(is_opening, 'No') != 'Yes'
			and least(ifnull(bill_date, posting_date), posting_date) <= %(last)s
		""",
		{"company": gst.site_company(), "gstins": list(gstins), "claimed": gst.STATUS_CLAIMED, "last": last_invoice_date},
	)


def register_rows(gstins, rule=RULE_37) -> dict[str, list]:
	"""{bill: [register rows of the rule, newest first]} of the GSTINs."""
	found = {}
	for row in frappe.get_all(
		DOCTYPE,
		filters={"rule": rule, "gstin": ["in", list(gstins)]},
		fields=REGISTER_FIELDS,
		order_by="creation desc",
	):
		found.setdefault(row.reference_name, []).append(row)
	return found


def live_row(rows):
	"""The bill's standing register row (Draft, Reversed, Reclaim due or Reclaimed), newest first; None when every row
	is Cancelled."""
	return next((r for r in rows or [] if r.status != CANCELLED), None)


def work_out(gstins, today=None, ahead: int = 0) -> list[frappe._dict]:
	"""Every claimed bill of the GSTINs whose day 180 has come and that was not fully paid by then, plus every bill with
	a standing Rule 37 register row, each with its figures, state and register row. Bills the payment ledger cannot
	judge come with unpaid None and state None. ahead: also the claimed bills whose day 180 comes within that many days
	after today (a warning; unpaid as known today: as of their day 180, which has not come), every other bill as in the
	run without it. Inside reversal.once(), read from the day's first run that covers the call."""
	gstins = list(gstins)
	if not gstins:
		return []
	today = _today(today)
	runs = getattr(frappe.local, "ai_gst_rule37_runs", None)
	if runs is not None:
		for have, day, days, found in runs:
			if day == today and days >= ahead and set(gstins) <= have:
				limit = add_days(today, ahead)
				return [b for b in found if b.gstin in gstins and (b.register or b.day_180 <= limit)]
	found = _work_out(gstins, today, ahead)
	if runs is not None:
		runs.append((frozenset(gstins), today, ahead, found))
	return list(found)


def _work_out(gstins, today, ahead) -> list[frappe._dict]:
	start = periods.key(gst.start_period())
	registered = register_rows(gstins)
	names = set(_claimed(gstins, add_days(today, ahead - DAYS)))
	names |= {bill for bill, rows in registered.items() if live_row(rows)}
	if not names:
		return []
	rows = bills.load("Purchase Invoice", names)
	paid = Ledger(row.supplier for row in rows.values())
	found = []
	with periods.cached():
		for name, row in rows.items():
			if row.company_gstin not in gstins:
				continue
			register = live_row(registered.get(name))
			invoice_date = periods.invoice_date(row)
			day = day_180(invoice_date)
			if not register:
				if row.cls not in CLASSES or row.row_3b != "OTH" or row.is_reverse_charge or row.is_return:
					continue
				if day > add_days(today, ahead) or row.ai_itc_status != gst.STATUS_CLAIMED or row.docstatus != 1:
					continue
			due_in = period_due(row.company_gstin, invoice_date, row.ai_itc_claimed_in)
			if not register and periods.key(due_in) < start:
				continue
			entry = paid.bills.get(name)
			unpaid, advanced, advances = paid.unpaid(name, day)
			unpaid_today = paid.unpaid(name, today)[0]
			share = None if unpaid is None else min(1.0, unpaid / entry.amount)
			reversal = None if share is None else {h: flt(flt(row.itc[h]) * share, 2) for h in bills.HEADS}
			if not register and unpaid is not None and not any(abs(v) >= 0.01 for v in reversal.values()):
				continue  # paid in full by day 180
			found.append(
				frappe._dict(
					name=name, gstin=row.company_gstin, supplier=row.supplier, supplier_name=row.supplier_name,
					bill_no=row.bill_no, invoice_date=invoice_date, day_180=day, period_due=due_in,
					claimed_in=row.ai_itc_claimed_in, itc=heads(row.itc),
					amount=entry.amount if entry else None, unpaid=unpaid, unpaid_today=unpaid_today,
					share=share, reversal=reversal, register=register, advanced=advanced, advances=advances,
					state=_state(register, unpaid, unpaid_today),
				)
			)  # fmt: skip
	found.sort(key=lambda r: (r.day_180, r.name))
	return found


def paid_in_full(unpaid_today) -> bool:
	return unpaid_today is not None and unpaid_today < gst.tolerance()


def _state(register, unpaid, unpaid_today) -> str | None:
	if not register:
		return None if unpaid is None else DUE
	if register.status == DRAFT:
		return DUE
	if register.status == RECLAIMED:
		return STATE_RECLAIMED
	return STATE_RECLAIM_DUE if paid_in_full(unpaid_today) else BOOKED


def sync(gstins=None, today=None) -> int:
	"""Keep the register's stored status in step with payments: Reversed -> Reclaim due once the bill is paid in full,
	back to Reversed if a payment is cancelled. Returns how many rows moved. (The reversals view and issues work the
	state out live; this keeps the register's own list honest.)"""
	gstins = gstins or gst.company_gstins(gst.site_company())
	moved = 0
	for bill in work_out(gstins, today):
		row = bill.register
		if not row or row.status not in (REVERSED, RECLAIM_DUE):
			continue
		wanted = RECLAIM_DUE if bill.state == STATE_RECLAIM_DUE else REVERSED
		if row.status != wanted:
			frappe.db.set_value(DOCTYPE, row.name, "status", wanted)
			moved += 1
	if moved:
		from accounts_intelligence.gst import cache

		cache.bump(gstins)
	return moved


# ── issues ──────────────────────────────────────────────────────────────────


def _money(value) -> str:
	return f"{gst.money(flt(value))}"


def _heads_text(values) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	return ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(values.get(h)))}" for h in bills.HEADS if flt(values.get(h))) or "nil"


def why(bill) -> str:
	"""How the bill's reversal is worked out, in a line."""
	if bill.unpaid is None:
		return (
			f"Invoice {bill.invoice_date.strftime('%d %b %Y')}, day 180 {bill.day_180.strftime('%d %b %Y')}: the bill has "
			"no entry in the payment ledger, so what was unpaid cannot be worked out."
		)
	advanced = ""
	if bill.get("advances"):
		names = ", ".join(bill.advances[:5]) + (
			f" and {len(bill.advances) - 5} more" if len(bill.advances) > 5 else ""
		)
		advanced = (
			f" after the supplier's unallocated payments made by then ({names}), applied to its bills oldest first, "
			f"paid {_money(bill.advanced)} of it"
		)
	return (
		f"Invoice {bill.invoice_date.strftime('%d %b %Y')}; day 180 {bill.day_180.strftime('%d %b %Y')}: "
		f"{_money(bill.unpaid)} of {_money(bill.amount)} unpaid (payment ledger, on or before day 180{advanced}), so "
		f"{flt(bill.share * 100, 2):g}% of the ITC claimed ({_heads_text(bill.itc)}) is reversed in GSTR-3B "
		f"{bill.period_due} (Rule 37(1)); unpaid today {_money(bill.unpaid_today)}."
	)


def severity(gstin: str, period: str, today=None) -> str:
	"""Red once the period's GSTR-3B is filed or past its due date, amber before."""
	today = _today(today)
	return "red" if periods.is_filed(gstin, period) or today > due.gstr3b(gstin, period) else "amber"


def section(gstin: str, period: str) -> str:
	return "earlier" if periods.is_filed(gstin, period) or chain.is_locked(gstin, period) else "current"


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""V1 and V2 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	out = []
	with periods.cached():
		for bill in work_out(gstins, today):
			reference = {"reference_doctype": "Purchase Invoice", "reference_name": bill.name, "bill": bill.name,
						 "bill_doctype": "Purchase Invoice"}  # fmt: skip
			if bill.state == DUE:
				draft = bill.register.journal_entry if bill.register else None
				action = (
					f"Submit journal entry {draft} (the reversal booked for {bill.name})."
					if draft
					else f"Book the reversal of {bill.name} on the Reversals page and submit its journal entry, or record "
					f"the payment if it was made by {bill.day_180.strftime('%d %b %Y')}."
				)
				out.append(
					issue(
						"V1", bill.gstin, bill.period_due,
						f"{bill.name} ({bill.supplier_name or bill.supplier}, bill {bill.bill_no or '-'}) is claimed in "
						f"{bill.claimed_in} but {_money(bill.unpaid)} of {_money(bill.amount)} was unpaid 180 days after "
						f"the invoice date ({bill.day_180.strftime('%d %b %Y')}): reverse {_heads_text(bill.reversal)} "
						f"in GSTR-3B {bill.period_due} (Rule 37).",
						action, severity=severity(bill.gstin, bill.period_due, today),
						section=section(bill.gstin, bill.period_due), amounts=bill.reversal, reversal_due=True, **reference,
					)
				)  # fmt: skip
			elif bill.state == STATE_RECLAIMED and not paid_in_full(bill.unpaid_today):
				row = bill.register
				period = row.reclaim_period or row.period
				out.append(
					issue(
						"V2", bill.gstin, period,
						f"The Rule 37 reversal of {bill.name} is reclaimed (journal entry {row.reclaim_journal_entry}) "
						f"but {_money(bill.unpaid_today)} of it is still unpaid.",
						f"Cancel the reclaim journal entry {row.reclaim_journal_entry}, or record the payment to the "
						"supplier.",
						section=section(bill.gstin, period), amounts=heads(row), **reference,
					)
				)  # fmt: skip
	return out
