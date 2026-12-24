"""Booking reversals and reclaims (draft journal entries tied to the reversal register), and the Journal Entry hooks
that move a register row's status.

	reversal journal entry submitted   Draft -> Reversed
	reversal journal entry cancelled   any -> Cancelled (the bill is due again); refused while its reclaim journal
	                                   entry stands (draft or submitted)
	reclaim journal entry submitted    -> Reclaimed
	reclaim journal entry cancelled    Reclaimed -> Reversed, the reclaim link cleared
	a draft journal entry deleted      its Draft rows go; a draft reclaim's link is cleared

The hooks run whether GST control is on or not: a row must follow its journal entry always.
"""

import frappe
from frappe import _

from accounts_intelligence.gst import branch as gst_branch
from accounts_intelligence.gst.reversal import CANCELLED, DOCTYPE, DRAFT, RECLAIMED, REVERSED


def _rows(field: str, name: str) -> list[str]:
	if not name or not frappe.db.table_exists(DOCTYPE):
		return []
	return frappe.get_all(DOCTYPE, filters={field: name}, pluck="name")


def _set(names, values):
	from accounts_intelligence.gst import cache

	for name in names:
		frappe.db.set_value(DOCTYPE, name, values)
	if names:
		cache.bump()


def on_submit(doc, method=None):
	_set(_rows("journal_entry", doc.name), {"status": REVERSED})
	_set(_rows("reclaim_journal_entry", doc.name), {"status": RECLAIMED})


def before_cancel(doc, method=None):
	"""A reversal whose reclaim journal entry stands (draft or submitted) cannot be cancelled: the credit would come back
	twice, once by the cancel and once by the reclaim."""
	if not frappe.db.table_exists(DOCTYPE):
		return
	for row in frappe.get_all(
		DOCTYPE,
		filters={"journal_entry": doc.name, "reclaim_journal_entry": ["is", "set"]},
		fields=["reference_name", "rule", "reclaim_journal_entry"],
	):
		if frappe.db.get_value("Journal Entry", row.reclaim_journal_entry, "docstatus") in (0, 1):
			from accounts_intelligence.gst import register

			register.block(
				"Journal Entry", doc.name,
				_(
					"{0} reverses the {1} credit of {2}, whose reclaim journal entry {3} stands: cancel (or delete) {3} "
					"first."
				).format(doc.name, row.rule, row.reference_name or _("the period"), row.reclaim_journal_entry),
				_("Journal Entry cancel refused: its reclaim stands"), _("Refused: the reclaim stands"),
			)  # fmt: skip


def on_cancel(doc, method=None):
	_set(_rows("journal_entry", doc.name), {"status": CANCELLED})
	_set(
		_rows("reclaim_journal_entry", doc.name),
		{"status": REVERSED, "reclaim_journal_entry": None, "reclaim_period": None},
	)


def on_trash(doc, method=None):
	"""A draft journal entry deleted: the booking never happened. Runs before Frappe's link check, so the rows do not
	stop the deletion."""
	for name in _rows("journal_entry", doc.name):
		if frappe.db.get_value(DOCTYPE, name, "status") == DRAFT:
			frappe.delete_doc(DOCTYPE, name, ignore_permissions=True, force=True)
	_set(_rows("reclaim_journal_entry", doc.name), {"reclaim_journal_entry": None, "reclaim_period": None})


# ── booking ─────────────────────────────────────────────────────────────────


def _period_refusal(gstin: str, period: str) -> str | None:
	"""Why a reversal or reclaim cannot be posted in period: it must be one of the GSTIN's GSTR-3B periods from the start
	period to the open return, not filed (its return would no longer show it) and not locked (the GST journal entry block
	would refuse the entry; gst/liability/block.py)."""
	from accounts_intelligence import gst
	from accounts_intelligence.gst import chain, periods

	if not periods.is_valid(period):
		return _("{0} is not a period (MMYYYY).").format(period)
	if periods.return_period(gstin, period) != period:
		return _("{0} files GSTR-3B quarterly: post it in the quarter's period {1}.").format(
			gstin, periods.return_period(gstin, period)
		)
	if periods.key(period) < periods.key(gst.start_period()):
		return _("{0} is before the GST start period {1}.").format(period, gst.start_period())
	latest = periods.return_period(gstin, periods.latest_open_period())
	if periods.key(period) > periods.key(latest):
		return _("{0} is in the future: the open GSTR-3B period is {1}.").format(period, latest)
	if chain.is_locked(gstin, period):
		return _("GSTR-3B {0} of {1} is locked: reopen it first, or post in an open period.").format(period, gstin)
	if periods.is_filed(gstin, period):
		return _("GSTR-3B {0} of {1} is filed: post it in an open period; the next GSTR-3B reports it.").format(
			period, gstin
		)
	return None


def reversal_account(company: str) -> str:
	"""The account a reversal is charged to: the setting "ITC Reversal Account", else the company's Default GST Expense
	Account (India Compliance's)."""
	from accounts_intelligence import gst

	account = frappe.db.get_single_value(gst.SETTINGS, "gst_reversal_account") or frappe.get_cached_value(
		"Company", company, "default_gst_expense_account"
	)
	if not account:
		frappe.throw(
			_(
				"Set the ITC Reversal Account in Accounts Intelligence Settings, or the Default GST Expense Account on "
				"company {0}: a reversal is charged to it."
			).format(company)
		)
	if frappe.db.get_value("Account", account, "company") != company:
		frappe.throw(_("ITC Reversal Account {0} is not an account of {1}.").format(account, company))
	return account


def _journal(company, gstin, voucher_type, reason, period, amounts, remark):
	"""A draft journal entry: Input tax accounts credited (a reversal) or debited (a reclaim) per head, against the
	reversal account."""
	from frappe.utils import flt, get_last_day

	from india_compliance.gst_india.utils import get_gst_accounts_by_type

	from accounts_intelligence.gst import periods, tieout
	from accounts_intelligence.gst.reversal import HEADS, RECLAIM_VOUCHER

	accounts = get_gst_accounts_by_type(company, "Input")
	reclaim = voucher_type == RECLAIM_VOUCHER
	tax_side, other_side = (
		("debit_in_account_currency", "credit_in_account_currency")
		if reclaim
		else ("credit_in_account_currency", "debit_in_account_currency")
	)
	rows, total = [], 0.0
	for head in HEADS:
		amount = flt(amounts.get(head), 2)
		if not amount:
			continue
		if amount < 0:
			frappe.throw(_("{0} would be negative ({1}): nothing of it can be posted.").format(head.upper(), amount))
		account = accounts.get(f"{head}_account")
		if not account:
			frappe.throw(_("No Input {0} account in GST Settings for {1}.").format(head.upper(), company))
		rows.append({"account": account, tax_side: amount})
		total = flt(total + amount, 2)
	if not total:
		frappe.throw(_("Nothing to post: every head is nil."))
	if not frappe.has_permission("Journal Entry", "create"):
		frappe.throw(
			_(
				"You ({0}) may not make journal entries: a reversal or reclaim is booked as a draft journal entry. Ask "
				"for the Accounts User or Accounts Manager role."
			).format(frappe.session.user),
			frappe.PermissionError,
		)
	rows.insert(
		0,
		{
			"account": reversal_account(company),
			# Cost Center branch mode: the GSTIN's primary branch; else (and in Location mode) the company default.
			"cost_center": gst_branch.primary_branch(company, gstin)
			or frappe.get_cached_value("Company", company, "cost_center"),
			other_side: total,
		},
	)
	doc = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"company": company,
			"company_gstin": gstin,
			"voucher_type": voucher_type,
			"ineligibility_reason": reason,
			"posting_date": get_last_day(periods.to_date(tieout.months(gstin, period)[-1])),
			"user_remark": remark,
			"accounts": rows,
		}
	)
	doc.insert()
	return doc


def _refuse_all(refused: dict):
	"""All or nothing: one item that cannot be booked refuses the call, before anything is written."""
	frappe.throw("<br>".join(f"{name}: {why}" for name, why in refused.items()), title=_("Nothing booked"))


def _sync():
	from accounts_intelligence.gst.reversal import rule37, rule37a

	rule37.sync()
	rule37a.sync()


def book_reversal(rule: str, gstin: str, items, period: str | None = None) -> dict:
	"""One draft "Reversal Of ITC" journal entry for the items (bills for Rules 37 / 37A; for Rules 42 / 43 nothing,
	meaning every period up to period with more to reverse, or [{"period": P}]), posted on the last day of period, and a
	Draft register row for each, which keeps the period it was due for (due_period). period: an open GSTR-3B period; by
	default the first open one from the period the reversal is due in (a reversal due in a filed return goes in the
	open one). Returns {"journal_entry": name, "rows": [register names]}. The user submits it."""
	from frappe.utils import flt

	from accounts_intelligence import gst
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import (
		HEADS,
		RULE_37,
		RULE_37A,
		RULES,
		REVERSAL_VOUCHER,
		add,
		reason_of,
		zero,
	)

	if rule not in RULES:
		frappe.throw(_("{0} is not a rule a reversal can be booked under ({1}).").format(rule, ", ".join(RULES)))
	with periods.cached():
		_sync()
		period = period or _default_period(rule, gstin, items)
		if why := _period_refusal(gstin, period):
			frappe.throw(why)
		planned, refused = [], {}  # [(reference doctype, reference name, due period, heads, note)]
		if rule in (RULE_37, RULE_37A):
			wanted = [(i.get("doctype"), i.get("name")) for i in items or []]
			if not wanted:
				frappe.throw(_("Choose the bills to reverse."))
			planned, refused = _bills(rule, gstin, wanted, period)
		else:
			planned, refused = _periods(gstin, items, period)
		if refused:
			_refuse_all(refused)
		if not planned:
			frappe.throw(_("Nothing to reverse under {0} up to {1}.").format(rule, period))
	total = zero()
	for _doctype, _name, _due, amounts, _note in planned:
		add(total, amounts)
	what = ", ".join(name or due for _d, name, due, _a, _n in planned)
	# 4(B)(1) for a permanent reversal, 4(B)(2) for a reclaimable one (reason_of; Circular 170/02/2022)
	entry = _journal(
		gst.site_company(), gstin, REVERSAL_VOUCHER, reason_of(rule), period, total,
		f"ITC reversal under {rule} (Accounts Intelligence): {what}",
	)  # fmt: skip
	names = []
	for doctype, name, due, amounts, note in planned:
		row = frappe.get_doc(
			{"doctype": DOCTYPE, "rule": rule, "gstin": gstin, "reference_doctype": doctype, "reference_name": name,
			 "period": period, "due_period": due, "journal_entry": entry.name, "status": DRAFT, "note": note,
			 **{h: flt(amounts.get(h), 2) for h in HEADS}}
		).insert(ignore_permissions=True)  # fmt: skip
		names.append(row.name)
	_log(f"{rule}: reversal journal entry {entry.name} (draft) for {what}", names, period)
	return {"journal_entry": entry.name, "rows": names}


def _bills(rule, gstin, wanted, period):
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import DUE, RULE_37, rule37, rule37a

	if rule == RULE_37:
		found = {b.name: b for b in rule37.work_out([gstin])}
	else:
		found = {b.name: b for b in rule37a.work_out([gstin])[0]}
	planned, refused = [], {}
	for doctype, name in dict.fromkeys(wanted):
		bill = found.get(name)
		if doctype != "Purchase Invoice":
			refused[name or "?"] = _("{0} reversals are booked on Purchase Invoices only.").format(rule)
		elif not bill or bill.state != DUE:
			refused[name] = _("{0} has no {1} reversal due on {2}.").format(name, rule, gstin) + (
				f" ({bill.state})" if bill and bill.state else ""
			)
		elif bill.register:
			refused[name] = _("{0} already has a reversal booked in journal entry {1} (draft): submit it.").format(
				name, bill.register.journal_entry
			)
		elif periods.key(period) < periods.key(_earliest(rule, gstin, bill)):
			refused[name] = _("{0}: the reversal arises in {1}; post it in {1} or later, not in {2}.").format(
				name, _earliest(rule, gstin, bill), period
			)
		else:
			why = rule37.why(bill) if rule == RULE_37 else rule37a.why(bill)
			planned.append((doctype, name, bill.period_due, bill.reversal, why[:1000]))
	return planned, refused


def _default_period(rule, gstin, items) -> str:
	"""The first open GSTR-3B period (neither filed nor locked) from the one the reversal is due in: the latest due
	period of the bills (Rules 37 / 37A), or of the periods named (Rules 42 / 43), else the open return."""
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import RULE_37, RULE_37A, rule37, rule37a

	latest = periods.return_period(gstin, periods.latest_open_period())
	if rule in (RULE_37, RULE_37A):
		found = rule37.work_out([gstin]) if rule == RULE_37 else rule37a.work_out([gstin])[0]
		found = {b.name: b for b in found}
		dues = [_earliest(rule, gstin, found[i.get("name")]) for i in items or [] if i.get("name") in found]
	else:
		dues = [i.get("period") for i in items or [] if periods.is_valid(i.get("period"))]
	start = max(dues, key=periods.key) if dues else latest
	period = periods.return_period(gstin, start)
	while periods.key(period) <= periods.key(latest):
		if _period_refusal(gstin, period) is None:
			return period
		period = periods.return_period(gstin, periods.shift(period, 1))
	frappe.throw(
		_("{0} has no open GSTR-3B period from {1} to {2} to post the reversal in.").format(
			gstin, start, latest
		)
	)


def _earliest(rule, gstin, bill) -> str:
	"""The first period a reversal can be posted in: Rule 37's due period (the one after the period day 180 falls in);
	Rule 37A's return filed after 30 September of Y+1, the September return (its quarter for a quarterly filer)."""
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import RULE_37

	if rule == RULE_37:
		return bill.period_due
	return periods.return_period(gstin, f"09{bill.year + 1}")


def _periods(gstin, items, period):
	"""Rules 42 / 43: (the periods up to period with more to reverse — or those named — and their positive differences)."""
	from frappe.utils import flt

	from accounts_intelligence import gst
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import RULE_42, RULE_43, rule42

	named = [i.get("period") for i in items or [] if i.get("period")]
	if items and len(named) != len(items):
		frappe.throw(_("Rules 42 / 43: give no items, or items with a period each."))
	last = max(named, key=periods.key) if named else period
	if periods.key(last) > periods.key(period):
		frappe.throw(_("{0} is after {1}: a reversal is booked in or after the period it is for.").format(last, period))
	first_year = rule42.fy_of(gst.start_period())
	rows, cache = {}, {}
	for year in range(first_year, rule42.fy_of(last) + 1):
		result = rule42.work_out(gstin, year, cache, lazy=True)
		if result["applicable"]:
			rows.update({row["period"]: row for row in result["rows"]})
	# round 3, R1: a draft standing for the period counts as booked (rule42.booked); while it stands nothing more is
	# booked for the period, as a draft Rule 37 / 37A row refuses its bill
	drafts = {
		r.due_period: r.journal_entry
		for r in frappe.get_all(
			DOCTYPE,
			filters={"gstin": gstin, "rule": ["in", [RULE_42, RULE_43]], "status": DRAFT},
			fields=["due_period", "journal_entry"],
		)
	}
	planned, refused = [], {}
	for due in named or sorted(rows, key=periods.key):
		row = rows.get(due)
		if periods.key(due) < periods.key(gst.start_period()) or periods.key(due) > periods.key(last):
			if named:
				refused[due] = _("{0} is outside the start period to {1}.").format(due, period)
			continue
		if due in drafts and (named or _more(row)):
			refused[due] = _(
				"a Rules 42 / 43 reversal for it is already booked in journal entry {0} (draft): submit or delete it."
			).format(drafts[due])
			continue
		if not row or row["difference"] is None:
			if named:
				refused[due] = _("Rules 42 / 43 do not apply in {0}, or its turnover cannot be read.").format(due)
			continue
		more = {h: max(flt(v), 0.0) for h, v in row["difference"].items()}
		if not any(v >= gst.tolerance() for v in more.values()):
			if named:
				refused[due] = _("Nothing more to reverse for {0}.").format(due)
			continue
		note = (
			f"Rules 42/43 for {due}: required {row['required']}, booked {row['booked']} "
			f"(ratio {row['ratio']}, exempt {row['exempt_turnover']} of {row['total_turnover']})."
		)
		planned.append((None, None, due, more, note[:1000]))
	return planned, refused


def _more(row) -> bool:
	"""A Rules 42 / 43 period with more to reverse than booked, by the tolerance or more on a head."""
	from frappe.utils import flt

	from accounts_intelligence import gst

	return bool(row) and row["difference"] is not None and any(
		flt(v) >= gst.tolerance() for v in row["difference"].values()
	)


def book_reclaim(register_names, period: str | None = None) -> dict:
	"""One draft "Reclaim of ITC Reversal" journal entry for register rows whose reversal may be reclaimed (Rule 37:
	the bill paid in full; Rule 37A: the supplier's GSTR-3B filed), posted on the last day of period (default: the
	GSTIN's open return period). Returns {"journal_entry": name}."""
	from accounts_intelligence import gst
	from accounts_intelligence.gst import periods
	from accounts_intelligence.gst.reversal import (
		RECLAIM_VOUCHER,
		RULE_37,
		RULE_37A,
		STATE_RECLAIM_DUE,
		add,
		rule37,
		rule37a,
		zero,
	)

	names = list(dict.fromkeys(register_names or []))
	if not names:
		frappe.throw(_("Choose the reversals to reclaim."))
	rows = {r.name: r for r in frappe.get_all(DOCTYPE, filters={"name": ["in", names]}, fields=["*"])}
	gstins = {r.gstin for r in rows.values()}
	if len(gstins) > 1:
		frappe.throw(_("Reclaim one GSTIN's reversals at a time."))
	gstin = next(iter(gstins), None)
	from accounts_intelligence.gst.api import _own_gstin

	refused = {name: _("not found") for name in names if name not in rows}
	if not rows:
		_refuse_all(refused)
	_own_gstin(gstin)
	with periods.cached():
		period = period or periods.return_period(gstin, periods.latest_open_period())
		if why := _period_refusal(gstin, period):
			frappe.throw(why)
		_sync()
		live = {b.register.name: b for b in rule37.work_out([gstin]) if b.register}
		live.update({b.register.name: b for b in rule37a.work_out([gstin])[0] if b.register})
		for name, row in rows.items():
			bill = live.get(name)
			if row.rule not in (RULE_37, RULE_37A):
				refused[name] = _(
					"{0} reversals are trued up for the year, not reclaimed row by row."
				).format(row.rule)
			elif row.reclaim_journal_entry:
				refused[name] = _("already reclaimed in journal entry {0}.").format(row.reclaim_journal_entry)
			elif row.period and periods.key(period) < periods.key(row.period):
				refused[name] = _(
					"{0} is before the reversal's period {1}: a reclaim is posted in it or later."
				).format(period, row.period)
			elif not bill or bill.state != STATE_RECLAIM_DUE:
				refused[name] = _("{0} of {1} is not due for reclaim ({2}).").format(
					row.rule, row.reference_name, bill.state if bill else row.status
				)
	if refused:
		_refuse_all(refused)
	total = zero()
	for row in rows.values():
		add(total, row)
	what = ", ".join(f"{r.rule} {r.reference_name}" for r in rows.values())
	entry = _journal(gst.site_company(), gstin, RECLAIM_VOUCHER, None, period, total,
					 f"ITC reclaim (Accounts Intelligence): {what}")  # fmt: skip
	for name in rows:
		frappe.db.set_value(DOCTYPE, name, {"reclaim_journal_entry": entry.name, "reclaim_period": period})
	_log(f"Reclaim journal entry {entry.name} (draft) for {what}", list(rows), period)
	return {"journal_entry": entry.name}


def _log(message, names, period):
	from accounts_intelligence.gst import register

	register.log("Reversal", DOCTYPE, names, period=period, message=message)
