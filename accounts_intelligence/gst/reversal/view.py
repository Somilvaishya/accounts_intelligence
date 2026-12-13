"""The reversals page: every reversal the law requires and every one booked, in one list (spec round 2, section 2.7).

Rows, each {rule, gstin, period_due, reference_doctype, reference_name, supplier, invoice_date, day_180, unpaid, igst,
cgst, sgst, cess, state, journal_entry, reclaim_journal_entry, why, register, ...}:
	Rule 37 / 37A   one row per bill due, booked or reclaimed (rule37.py, rule37a.py); heads = the reversal
	Rule 42 / 43    one row per period with more to reverse (state due, register None), and one per register row
	17(5)           one row per period with blocked credit: India Compliance books it itself (state booked), with the
	                filed 4(B)(1) beside it; never an issue
States: due (red or amber in "severity"), booked, reclaim due, reclaimed. Notes: what cannot be judged (a bill with no
payment ledger entry for Rule 37, bills with no GSTR-2A for Rule 37A).
"""

import frappe
from frappe import _
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods, tieout
from accounts_intelligence.gst.reversal import (
	BOOKED,
	DOCTYPE,
	DRAFT,
	DUE,
	RECLAIMED,
	RULE_17_5,
	RULE_37,
	RULE_37A,
	RULE_42,
	RULE_43,
	RULES,
	STATE_RECLAIM_DUE,
	STATE_RECLAIMED,
	add,
	heads,
	rule37,
	rule37a,
	rule42,
	zero,
)

STATES = {"due": (DUE,), "booked": (BOOKED,), "reclaim": (STATE_RECLAIM_DUE, STATE_RECLAIMED), "all": None}
SECTION_17_5 = "Ineligible As Per Section 17(5)"


def _row(rule, gstin, period_due, state, amounts, why, register=None, **extra) -> dict:
	return {
		"rule": rule,
		"gstin": gstin,
		"period_due": period_due,
		"reference_doctype": None,
		"reference_name": None,
		"supplier": None,
		"supplier_name": None,
		"bill_no": None,
		"invoice_date": None,
		"day_180": None,
		"unpaid": None,
		**heads(amounts),
		"state": state,
		"severity": None,
		"journal_entry": register.journal_entry if register else None,
		"reclaim_journal_entry": register.reclaim_journal_entry if register else None,
		"register": register.name if register else None,
		"register_status": register.status if register else None,
		"period": register.period if register else None,
		"reclaim_period": register.reclaim_period if register else None,
		"why": why,
		**extra,
	}


def _bill_fields(bill) -> dict:
	return {
		"reference_doctype": "Purchase Invoice",
		"reference_name": bill.name,
		"supplier": bill.supplier,
		"supplier_name": bill.supplier_name,
		"bill_no": bill.bill_no,
		"invoice_date": str(bill.invoice_date),
	}


def _amounts(bill):
	"""A booked row shows what was booked; a due row what is to be reversed."""
	if bill.register and bill.register.status != DRAFT:
		return bill.register
	return bill.reversal


def rule37_rows(gstins, today=None) -> tuple[list[dict], list[dict]]:
	rows, unknown = [], []
	for bill in rule37.work_out(gstins, today):
		if bill.state is None:
			unknown.append(bill)
			continue
		row = _row(RULE_37, bill.gstin, bill.period_due, bill.state, _amounts(bill), rule37.why(bill), bill.register,
				   **_bill_fields(bill), unpaid_today=bill.unpaid_today)  # fmt: skip
		row.update(day_180=str(bill.day_180), unpaid=bill.unpaid)
		if bill.state == DUE:
			row["severity"] = rule37.severity(bill.gstin, bill.period_due, today)
		rows.append(row)
	notes = []
	by_gstin = {}
	for bill in unknown:
		by_gstin.setdefault(bill.gstin, []).append(bill.name)
	for gstin, names in by_gstin.items():
		notes.append(
			{
				"rule": RULE_37,
				"gstin": gstin,
				"severity": "amber",
				"count": len(names),
				"bills": names[:50],
				"message": f"Rule 37 cannot be judged for {len(names)} claimed bill{'' if len(names) == 1 else 's'} of "
				f"{gstin} past 180 days: the payment ledger has no entry for them (what was unpaid is not known).",
			}
		)
	return rows, notes


def rule37a_rows(gstins, today=None, judged=None) -> list[dict]:
	rows = []
	for bill in rule37a.work_out(gstins, today)[0] if judged is None else judged:
		row = _row(RULE_37A, bill.gstin, bill.period_due, bill.state, _amounts(bill), rule37a.why(bill), bill.register,
				   **_bill_fields(bill), supplier_gstin=bill.supplier_gstin, sup_return_period=bill.sup_return_period,
				   supplier_filed=bill.supplier_filed)  # fmt: skip
		if bill.state == DUE or (bill.state == STATE_RECLAIMED and bill.supplier_filed is False):
			row["severity"] = rule37a.severity(bill, today)
		rows.append(row)
	return rows


def rule42_rows(gstins, today=None) -> list[dict]:
	"""A due row per period with more to reverse (applicable years from the start period's), and a row per register
	row of Rule 42 / 43."""
	rows = []
	start = periods.key(gst.start_period())
	for gstin in gstins:
		cache = {}
		for year in sorted(y for y in rule42.exempt_years(gstin) if y >= rule42.fy_of(gst.start_period())):
			result = rule42.work_out(gstin, year, cache, lazy=True)
			if not result["applicable"]:
				continue
			for month in result["rows"]:
				diff = month["difference"]
				if periods.key(month["period"]) < start or diff is None:
					continue
				more = {h: max(flt(v), 0.0) for h, v in diff.items()}
				if not any(v >= gst.tolerance() for v in more.values()):
					continue
				why = (
					f"Exempt turnover {gst.money(flt(month['exempt_turnover']))} of {gst.money(flt(month['total_turnover']))} "
					f"(ratio {flt(month['ratio']) * 100:.2f}%): required {rule37._heads_text(month['required'])} "
					f"(Rule 42 {rule37._heads_text(month['required_42'])}, Rule 43 "
					f"{rule37._heads_text(month['required_43'])}), booked {rule37._heads_text(month['booked'])}."
				)
				row = _row(RULE_42, gstin, month["period"], DUE, more, why)
				# round 6 fix: amber when the figure is not sure (rule42.doubt), as its V4; the autopilot drafts none
				row["severity"], row["doubt"] = rule42.tone(gstin, month, today)
				rows.append(row)
		rows += true_up_rows(gstin, today)
	for register in frappe.get_all(
		DOCTYPE, filters={"gstin": ["in", list(gstins)], "rule": ["in", [RULE_42, RULE_43]], "status": ["!=", "Cancelled"]},
		fields=rule37.REGISTER_FIELDS,
	):
		state = DUE if register.status == DRAFT else (STATE_RECLAIMED if register.status == RECLAIMED else BOOKED)
		rows.append(_row(register.rule, register.gstin, register.due_period, state, register, register.note or "",
						 register))  # fmt: skip
	return rows


def true_up_rows(gstin, today=None) -> list[dict]:
	"""Round 6: a finished year's Rule 42(2) true-up (rule42.true_up): more to reverse is a due row, less a claim back
	(reclaim due, until the September return after the year is filed); each {annual: True, fy}, period_due that return,
	register None."""
	rows = []
	for found in rule42.true_ups(gstin, today):
		period = found["period_due"]
		if any(v >= gst.tolerance() for v in found["due"].values()):
			why = (f"Rule 42(2): the year {found['fy']}'s exempt share of its common credit is more than the monthly "
				   f"reversals by {rule37._heads_text(found['due'])}"
				   + (f" (after {rule37._heads_text(found['booked_after'])} booked after the year)"
					  if any(found["booked_after"].values()) else "")
				   + f": reverse it, with interest, in GSTR-3B {period} at the latest.")  # fmt: skip
			row = _row(RULE_42, gstin, period, DUE, found["due"], why, annual=True, fy=found["fy"])
			row["severity"], row["doubt"] = rule42.tone(gstin, found, today, period)
			rows.append(row)
		if any(v >= gst.tolerance() for v in found["back"].values()) and not periods.is_filed(gstin, period):
			why = (f"Rule 42(2): the year {found['fy']}'s exempt share of its common credit is less than the monthly "
				   f"reversals by {rule37._heads_text(found['back'])}: claim it back as credit in GSTR-3B {period} at the "
				   "latest.")  # fmt: skip
			rows.append(_row(RULE_42, gstin, period, STATE_RECLAIM_DUE, found["back"], why, annual=True, fy=found["fy"]))
	return rows


def reclaimable(rows) -> dict:
	"""Round 6 (owner point 3): the reversals that can be claimed back now (state reclaim due), all periods, last year's
	included: {count, amount (every head), by_fy: [{fy, count, amount}]}, a row's year being that of the period it was
	reversed for (period_due, else the period it was reversed in; a Rule 42(2) true-up's own year)."""
	by_fy = {}
	for row in rows:
		if row["state"] != STATE_RECLAIM_DUE:
			continue
		period = row["period_due"] if periods.is_valid(row["period_due"]) else row.get("period")
		fy = row.get("fy") or (rule42.fy_label(rule42.fy_of(period)) if periods.is_valid(period) else "")
		group = by_fy.setdefault(fy, {"fy": fy, "count": 0, "amount": 0.0})
		group["count"] += 1
		group["amount"] = flt(group["amount"] + sum(flt(row[h]) for h in ("igst", "cgst", "sgst", "cess")), 2)
	listed = sorted(by_fy.values(), key=lambda g: g["fy"])
	return {"count": sum(g["count"] for g in listed), "amount": flt(sum(g["amount"] for g in listed), 2), "by_fy": listed}


def section_17_5(gstins) -> list[dict]:
	"""Per GSTIN and GSTR-3B period: the ITC of items India Compliance marks ineligible under section 17(5) (posting
	date, as its GSTR-3B report), beside the filed 4(B)(1) (which also carries rules 42 / 43 reversals)."""
	rows = frappe.db.sql(
		"""
		select pi.company_gstin as gstin, date_format(pi.posting_date, '%%m%%Y') as month,
			sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		where pi.company_gstin in %(gstins)s and pi.company = %(company)s and pi.docstatus = 1
			and pi.ineligibility_reason = %(reason)s and ifnull(item.is_ineligible_for_itc, 0) = 1
			and pi.posting_date >= %(start)s and ifnull(pi.is_opening, 'No') != 'Yes'
		group by pi.company_gstin, month
		""",
		{"gstins": list(gstins), "company": gst.site_company(), "reason": SECTION_17_5,
		 "start": periods.to_date(gst.start_period())},
		as_dict=True,
	)  # fmt: skip
	found = {}
	for row in rows:
		period = periods.return_period(row.gstin, row.month)
		add(found.setdefault((row.gstin, period), zero()), row)
	filed = {
		(r.gstin, r.period): r.filed_json
		for r in frappe.get_all(tieout.DOCTYPE, filters={"gstin": ["in", list(gstins)]}, fields=["gstin", "period", "filed_json"])
	}
	out = []
	for (gstin, period), amounts in sorted(found.items(), key=lambda item: (item[0][0], periods.key(item[0][1]))):
		parsed = tieout.parse_filed(filed[(gstin, period)]) if filed.get((gstin, period)) else None
		filed_4b1 = parsed["4B"]["RUL"] if parsed else None
		why = (
			"India Compliance books the ITC of items blocked under section 17(5) itself: in 4(A) and again in 4(B)(1). "
			+ (
				f"Filed 4(B)(1): {rule37._heads_text(filed_4b1)} (it also carries rules 42/43 reversals)."
				if filed_4b1 is not None
				else "Filed 4(B)(1) not here (not filed, or its figures are not downloaded)."
			)
		)
		out.append(_row(RULE_17_5, gstin, period, BOOKED, amounts, why, filed_4b1=filed_4b1))
	return out


def reversals(gstin: str | None = None, rule: str | None = None, state: str | None = "all", today=None) -> dict:
	"""{"rows": [...], "counts": {"due", "booked", "reclaim due", "reclaimed", "rules": {rule: n}}, "notes": [...],
	"reclaimable": {count, amount, by_fy}} of the company's GSTINs (or one); counts and reclaimable are of every row of
	the GSTIN / rule filter, whatever the state filter."""
	state = state or "all"
	if state not in STATES:
		frappe.throw(_("{0} is not a reversal state (due, booked, reclaim, all).").format(state))
	if rule and rule not in (*RULES, RULE_17_5):
		frappe.throw(_("{0} is not a reversal rule.").format(rule))
	if not gst.enabled():
		return {"rows": [], "counts": _counts([]), "notes": [], "reclaimable": reclaimable([])}
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	rows, notes = [], []
	with periods.cached():
		if rule in (None, RULE_37):
			found, notes37 = rule37_rows(gstins, today)
			rows += found
			notes += notes37
		if rule in (None, RULE_37A):
			judged, unknown = rule37a.work_out(gstins, today)  # once for the rows and the notes
			rows += rule37a_rows(gstins, today, judged)
			notes += rule37a.notes(gstins, today, unknown)
		if rule in (None, RULE_42, RULE_43):
			rows += [r for r in rule42_rows(gstins, today) if not rule or r["rule"] == rule or r["register"] is None]
		if rule in (None, RULE_17_5):
			rows += section_17_5(gstins)
	counts = _counts(rows)
	claim_back = reclaimable(rows)
	wanted = STATES[state]
	if wanted:
		rows = [r for r in rows if r["state"] in wanted]
	rows.sort(key=lambda r: (r["state"] != DUE, periods.key(r["period_due"] or "000000"), r["rule"], r["reference_name"] or ""))
	return {"rows": rows, "counts": counts, "notes": notes, "reclaimable": claim_back}


def _counts(rows) -> dict:
	counts = {DUE: 0, BOOKED: 0, STATE_RECLAIM_DUE: 0, STATE_RECLAIMED: 0}
	rules = dict.fromkeys((*RULES, RULE_17_5), 0)
	for row in rows:
		counts[row["state"]] += 1
		rules[row["rule"]] += 1
	return {**counts, "rules": rules}


def due_counts(found: list[dict], gstins) -> dict:
	"""{(gstin, period due): reversals due} as the view counts its due rows, without working the view out (the group
	sync): the reversal issues already worked out (issues.items()) that are a reversal to book — "reversal_due": V1,
	V3 not yet reclaimed, V4 short; explained or not, as an explanation books nothing — and the Rules 42 / 43 register
	rows still in draft (one query). V2, a reclaim without payment, is not a reversal due."""
	counts = {}
	for item in found:
		if item.get("reversal_due") and item.get("gstin") in gstins and periods.is_valid(item.get("period")):
			key = (item["gstin"], item["period"])
			counts[key] = counts.get(key, 0) + 1
	if gstins:
		for row in frappe.get_all(
			DOCTYPE,
			filters={"gstin": ["in", list(gstins)], "rule": ["in", [RULE_42, RULE_43]], "status": DRAFT},
			fields=["gstin", "due_period"],
		):
			if not periods.is_valid(row.due_period):
				continue  # a row with no due period (or not MMYYYY) has no period to count in
			key = (row.gstin, row.due_period)
			counts[key] = counts.get(key, 0) + 1
	return counts


def open_issues(gstin: str) -> list[dict]:
	"""Unexplained reversal issues (V1–V4) of the GSTIN (close step 6 counts them in their period)."""
	from accounts_intelligence.gst import issues as registry
	from accounts_intelligence.gst import reversal

	found = registry.with_reviews(
		[registry.normalise(item) for source in reversal.issue_sources() for item in source(gstin)]
	)
	return [i for i in found if not i["explained"]]


def scheduled_sync():
	"""Daily: the register's stored status follows payments (Rule 37) and GSTR-2A (Rule 37A)."""
	if not gst.enabled():
		return
	try:
		rule37.sync()
		rule37a.sync()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Accounts Intelligence: reversal register status sync failed")
