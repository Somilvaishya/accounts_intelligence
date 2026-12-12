"""Register corrections for a filed GSTR-3B period whose tie-out shows a gap (spec round 2, goal 4).

The gap is the filed net ITC (4C) minus the register's, per head. Two kinds of move change the register's
figure for the period, and nothing else:
	unclaim  a bill claimed in the period whose supplier document is in no GSTR-2B up to the period (it should
	         not have been in that return); the residual grows by the bill's ITC
	claim    an unclaimed bill the chain allows in the period; the residual shrinks by its ITC
The suggestion picks, one at a time, the move that most reduces the sum over heads of the absolute residual,
and stops when no move reduces it or every head is within the tolerance. Bills from the opening register come
first among unclaims, then larger tax first. Applying goes through the register (and so the chain checks); the
period is tied out once at the end. It is all or nothing: one bill refused and every write of the correction is
undone. A locked period (Tied or Explained) is never corrected here: reopen it.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, get_last_day

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods, register, tieout

HEADS = bills.HEADS
# Classes whose claim needs the supplier document in GSTR-2B (reverse charge needs none).
NEEDS_2B = frozenset({bills.RD_B2B}) | chain.TWO_B_CLASSES
SAVEPOINT = "ai_gst_fix_apply"


def _zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def _record(gstin: str, period: str):
	name = tieout.name_of(gstin, period)
	record = frappe.db.get_value(
		tieout.DOCTYPE, name, ["name", "status", "locked", "filed", "filed_json"], as_dict=True
	)
	filed = None
	if record and record.filed:
		filed = json.loads(record.filed)
	elif record and record.filed_json:
		filed = tieout.parse_filed(record.filed_json)
	if not record or not filed:
		frappe.throw(
			_(
				"GSTR-3B {0} of {1} has no filed figures: pull the filed return or enter its Table 4 first."
			).format(period, gstin)
		)
	record.filed_4c = {h: flt(filed["4C"].get(h), 2) for h in HEADS}
	record.is_locked = bool(record.locked) or record.status in ("Tied", "Explained")
	return record


def _row(doctype, bill, reason) -> dict:
	date = bill.get("bill_date") or bill.get("bill_of_entry_date")
	return {
		"doctype": doctype,
		"name": bill.name,
		"supplier": bill.get("supplier_name") or bill.get("supplier") or bill.get("party_gstin"),
		"bill_no": bill.get("bill_no") or bill.get("bill_of_entry_no") or bill.name,
		"bill_date": str(date) if date else None,
		**{h: flt(bill.itc.get(h), 2) for h in HEADS},
		"reason": reason,
	}


def _size(row) -> float:
	return sum(abs(row[h]) for h in HEADS)


def _unclaim_candidates(gstin, period) -> list[dict]:
	"""Bills claimed in period whose supplier document is in no GSTR-2B up to period."""
	found = []
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={
				"company": gst.site_company(),
				"company_gstin": gstin,
				"ai_itc_status": gst.STATUS_CLAIMED,
				"ai_itc_claimed_in": period,
				"docstatus": 1,
			},
			pluck="name",
		)
		rows, inward = bills.load(doctype, names), chain.inward_for(doctype, names)
		for name, bill in rows.items():
			if bill.cls not in NEEDS_2B or chain.unclaim_refusal(bill):
				continue
			doc = inward.get(name)
			if (
				doc
				and doc.is_downloaded_from_2b
				and periods.is_valid(doc.return_period_2b)
				and periods.key(periods.return_period(gstin, doc.return_period_2b)) <= periods.key(period)
			):
				continue
			row = _row(doctype, bill, f"Claimed in {period} but in no GSTR-2B up to {period}")
			row["opening"] = bill.ai_itc_claim_source == gst.SOURCE_OPENING
			found.append(row)
	found.sort(key=lambda r: (not r["opening"], -_size(r)))
	return found


def _claim_candidates(gstin, period) -> list[dict]:
	"""Unclaimed bills the chain allows in period."""
	end = get_last_day(periods.to_date(period))
	found = []
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={
				"company": gst.site_company(),
				"company_gstin": gstin,
				"ai_itc_status": gst.STATUS_UNCLAIMED,
				"docstatus": 1,
				"posting_date": ["<=", end],
			},
			pluck="name",
		)
		rows, inward = bills.load(doctype, names), chain.inward_for(doctype, names)
		for name, bill in rows.items():
			if not bills.is_controlled(doctype, bill) or not bills.has_itc(bill):
				continue
			if chain.claim_refusal(doctype, bill, inward.get(name), period) is None:
				found.append(_row(doctype, bill, f"Ready for {period} and unclaimed"))
	found.sort(key=lambda r: -_size(r))
	return found


def _greedy(gap: dict, unclaims: list, claims: list) -> tuple[list, list, dict]:
	"""Moves, one at a time, that most reduce sum(|residual|); residual = filed - register."""
	residual = dict(gap)
	pool = [(1, row) for row in unclaims] + [(-1, row) for row in claims]
	chosen = {1: [], -1: []}

	def cost(values):
		return sum(abs(values[h]) for h in HEADS)

	while pool and not tieout._within(residual):
		best, best_cost = None, cost(residual)
		for i, (sign, row) in enumerate(pool):
			trial = cost({h: residual[h] + sign * row[h] for h in HEADS})
			if trial < best_cost - 0.005:
				best, best_cost = i, trial
		if best is None:
			break
		sign, row = pool.pop(best)
		residual = {h: flt(residual[h] + sign * row[h], 2) for h in HEADS}
		chosen[sign].append(row)
	return chosen[1], chosen[-1], residual


def suggest(gstin: str, period: str) -> dict:
	"""The claims and unclaims that close the period's gap, and what is left."""
	period = periods.return_period(gstin, period)
	record = _record(gstin, period)
	with periods.cached():
		books = tieout.books(gstin, period)["4C"]
		gap = {h: flt(record.filed_4c[h] - flt(books.get(h)), 2) for h in HEADS}
		result = {"gstin": gstin, "period": period, "status": record.status, "locked": record.is_locked}
		if record.is_locked:
			return {**result, "gap": gap, "unclaim": [], "claim": [], "residual": gap}
		unclaim, claim, residual = _greedy(
			gap, _unclaim_candidates(gstin, period), _claim_candidates(gstin, period)
		)
	for row in unclaim:
		row.pop("opening", None)
	return {**result, "gap": gap, "unclaim": unclaim, "claim": claim, "residual": residual}


def apply(gstin: str, period: str, unclaim: list, claim: list) -> dict:
	"""Unclaim and claim the given bills ({doctype, name}) for the period, then tie it out once. All or nothing:
	when any bill is refused, nothing is written ("applied": false, the refusals listed, the status unchanged)."""
	period = periods.return_period(gstin, period)
	record = _record(gstin, period)
	if record.is_locked:
		frappe.throw(
			_("GSTR-3B {0} of {1} is locked ({2}): reopen it before correcting its claims.").format(
				period, gstin, record.status
			)
		)
	result = {"unclaimed": [], "claimed": [], "refused": {}}
	frappe.db.savepoint(SAVEPOINT)
	with register.deferred_recheck() as pairs:
		for doctype, names in _by_doctype(unclaim, result["refused"]).items():
			names = _belonging(doctype, names, gstin, period, result["refused"])
			done = register.unclaim(doctype, names) if names else {"unclaimed": [], "refused": {}}
			result["unclaimed"] += done["unclaimed"]
			result["refused"].update(done["refused"])
		for doctype, names in _by_doctype(claim, result["refused"]).items():
			names = _belonging(doctype, names, gstin, None, result["refused"])
			done = register.claim(doctype, names, period) if names else {"claimed": [], "refused": {}}
			result["claimed"] += done["claimed"]
			result["refused"].update(done["refused"])
	if result["refused"]:
		frappe.db.rollback(save_point=SAVEPOINT)
		register.log(
			"Tie-out",
			tieout.DOCTYPE,
			[],
			period=period,
			refused=result["refused"],
			message=f"Register correction of {record.name} not applied: {len(result['refused'])} bill(s) refused",
		)
		return {"unclaimed": [], "claimed": [], "refused": result["refused"], "status": record.status,
				"applied": False}  # fmt: skip
	tieout.recheck([*pairs, (gstin, period)])
	register.log(
		"Tie-out",
		tieout.DOCTYPE,
		[record.name],
		period=period,
		message=f"Register correction: {len(result['unclaimed'])} unclaimed, {len(result['claimed'])} claimed",
	)
	result["status"] = frappe.db.get_value(tieout.DOCTYPE, record.name, "status")
	result["applied"] = True
	return result


def _by_doctype(items, refused) -> dict[str, list[str]]:
	grouped = {}
	for item in items or []:
		doctype, name = item.get("doctype"), item.get("name")
		if doctype not in gst.DOCTYPES:
			refused[name or "?"] = _("{0} is not a bill the GST claim register covers.").format(doctype)
			continue
		grouped.setdefault(doctype, []).append(name)
	return grouped


def _belonging(doctype, names, gstin, claimed_in, refused) -> list[str]:
	"""The bills of the GSTIN (and, for an unclaim, claimed in claimed_in); the rest are refused."""
	values = {
		r.name: r
		for r in frappe.get_all(
			doctype,
			filters={"name": ["in", names]},
			fields=["name", "company_gstin", "ai_itc_claimed_in", "ai_itc_status"],
		)
	}
	kept = []
	for name in names:
		row = values.get(name)
		if not row:
			refused[name] = _("{0} not found.").format(name)
		elif row.company_gstin != gstin:
			refused[name] = _("{0} is a bill of {1}, not {2}.").format(name, row.company_gstin, gstin)
		elif claimed_in and (row.ai_itc_status != gst.STATUS_CLAIMED or row.ai_itc_claimed_in != claimed_in):
			refused[name] = _("{0} is not claimed in {1}.").format(name, claimed_in)
		else:
			kept.append(name)
	return kept
