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
	                 every payment, debit note, journal or write-off against it negative) less everything against it posted
	                 on or before day 180; share = unpaid ÷ the bill's amount, between 0 and 1
	reversal         the ITC claimed on the bill per head × share (2 decimals)
	period due       the GSTR-3B period day 180 falls in (a quarterly filer's quarter). The rule's "tax period immediately
	                 following the period of 180 days" can be read as that period or the one after it; the earlier is
	                 taken (ledger Ruling), so the reversal is never shown late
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


def ledger(names) -> dict[str, frappe._dict]:
	"""{bill: {amount, entries: [(posting_date, amount)]}} from ERPNext's Payment Ledger (one query): amount is the bill's
	own credit to the supplier, entries everything else against it (payments, debit notes, journals, the bill's own
	paid part). A bill with no own entry is left out."""
	names = list(dict.fromkeys(names or []))
	if not names:
		return {}
	rows = frappe.db.sql(
		"""
		select against_voucher_no as bill, voucher_type, voucher_no, posting_date, amount
		from `tabPayment Ledger Entry`
		where against_voucher_type = 'Purchase Invoice' and against_voucher_no in %(names)s
			and delinked = 0 and docstatus = 1
		""",
		{"names": names},
		as_dict=True,
	)
	found = {}
	for row in rows:
		entry = found.setdefault(row.bill, frappe._dict(amount=0.0, entries=[]))
		if row.voucher_type == "Purchase Invoice" and row.voucher_no == row.bill and flt(row.amount) > 0:
			entry.amount = flt(entry.amount + flt(row.amount), 2)
		else:
			entry.entries.append((getdate(row.posting_date), flt(row.amount)))
	return {bill: entry for bill, entry in found.items() if entry.amount > 0}


def unpaid_on(entry, day) -> float | None:
	"""What was still owed on the bill at the end of day (never below zero), or None when the ledger has no bill."""
	if not entry:
		return None
	day = getdate(day)
	owed = entry.amount + sum(amount for posted, amount in entry.entries if posted <= day)
	return max(flt(owed, 2), 0.0)


# ── candidates ──────────────────────────────────────────────────────────────


def day_180(invoice_date) -> datetime.date:
	return add_days(getdate(invoice_date), DAYS)


def period_due(gstin: str, invoice_date) -> str:
	"""The GSTR-3B period the reversal is due in: the one day 180 falls in (its quarter for a quarterly filer)."""
	return periods.return_period(gstin, periods.period_of(day_180(invoice_date)))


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


def work_out(gstins, today=None) -> list[frappe._dict]:
	"""Every claimed bill of the GSTINs whose day 180 has come and that was not fully paid by then, plus every bill with
	a standing Rule 37 register row, each with its figures, state and register row. Bills the payment ledger cannot
	judge come with unpaid None and state None."""
	gstins = list(gstins)
	if not gstins:
		return []
	today = _today(today)
	start = periods.key(gst.start_period())
	registered = register_rows(gstins)
	names = set(_claimed(gstins, add_days(today, -DAYS)))
	names |= {bill for bill, rows in registered.items() if live_row(rows)}
	if not names:
		return []
	rows = bills.load("Purchase Invoice", names)
	paid = ledger(rows)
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
				if day > today or row.ai_itc_status != gst.STATUS_CLAIMED or row.docstatus != 1:
					continue
			due_in = period_due(row.company_gstin, invoice_date)
			if not register and periods.key(due_in) < start:
				continue
			entry = paid.get(name)
			unpaid = unpaid_on(entry, day)
			unpaid_today = unpaid_on(entry, today)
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
					share=share, reversal=reversal, register=register,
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
	return moved


# ── issues ──────────────────────────────────────────────────────────────────


def _money(value) -> str:
	return f"{flt(value):,.2f}"


def _heads_text(values) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	return ", ".join(f"{HEAD_LABEL[h]} {flt(values.get(h)):.2f}" for h in bills.HEADS if flt(values.get(h))) or "nil"


def why(bill) -> str:
	"""How the bill's reversal is worked out, in a line."""
	if bill.unpaid is None:
		return (
			f"Invoice {bill.invoice_date.strftime('%d %b %Y')}, day 180 {bill.day_180.strftime('%d %b %Y')}: the bill has "
			"no entry in the payment ledger, so what was unpaid cannot be worked out."
		)
	return (
		f"Invoice {bill.invoice_date.strftime('%d %b %Y')}; day 180 {bill.day_180.strftime('%d %b %Y')}: "
		f"{_money(bill.unpaid)} of {_money(bill.amount)} unpaid (payment ledger, on or before day 180), so "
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
						section=section(bill.gstin, bill.period_due), amounts=bill.reversal, **reference,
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
