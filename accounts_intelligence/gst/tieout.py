"""Filed-period tie-out: the filed GSTR-3B Table 4 against the claim register, and the lock (spec section 9).

Books figure for a GSTIN and GSTR-3B period:
	4A  ITC of the bills claimed in the period in the register, by Table 4A row (IMPG, IMPS, ISRC, ISD, OTH)
	4B  "Reversal Of ITC" journal entries posted in the period: RUL (rules 42 and 43) or OTH (others)
	    reclaims: "Reclaim of ITC Reversal" journal entries posted in the period
	4C  4A - 4B + reclaims
The tie-out compares net ITC 4C per head with the filed return's: the same claim can be filed two lawful
ways (4A(5) edited to the books figure, or 4A(5) left at the full GSTR-2B and the deferred part reversed in
4B(2), Circular 170/02/2022), and both give the same 4C. Row differences are kept as detail.

The filed return is read from GSTN's GSTR-3B JSON (itc_elg.itc_avl / itc_rev / itc_net / itc_inelg, keys
iamt / camt / samt / csamt), found at any depth of what the portal sent. What cannot be read is kept as it
came and marked Unreadable: it is never trusted. Filed figures can also be entered by hand (source Manual): 4A
and 4B, and 4D when typed; a 4D not typed is not known (None), never nil (GSTN leaves an empty section out of what
the portal sends, so there an absent 4D is nil).

Ties within the tolerance on every head lock the period: no claim moves into or out of it. An explained gap
also locks it. After a lock, any change to the books figure (a back-dated reversal, a cancelled claimed
bill) shows as drift (red R14) instead of changing the locked figures.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, get_last_day, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods

DOCTYPE = "Accounts Intelligence GST Period"
HEADS = bills.HEADS
GSTN_HEADS = {"iamt": "igst", "camt": "cgst", "samt": "sgst", "csamt": "cess"}
ROWS_4A = ("IMPG", "IMPS", "ISRC", "ISD", "OTH")
ROWS_4B = ("RUL", "OTH")
JE_HEADS = {"igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess", "cess_non_advol": "cess"}


def _zero():
	return dict.fromkeys(HEADS, 0.0)


def _add(target, values, sign=1):
	for head in HEADS:
		target[head] = flt(target[head] + sign * flt(values.get(head)), 2)


def name_of(gstin: str, period: str) -> str:
	return f"{gstin}-{period}"


# Filed return --------------------------------------------------------------------------------------------
def _find_itc(data, depth=0):
	if depth > 6:
		return None
	if isinstance(data, dict):
		if isinstance(data.get("itc_elg"), dict):
			return data["itc_elg"]
		for value in data.values():
			found = _find_itc(value, depth + 1)
			if found is not None:
				return found
	elif isinstance(data, list):
		for value in data:
			found = _find_itc(value, depth + 1)
			if found is not None:
				return found
	return None


def _gstn_heads(row) -> dict:
	return {ours: flt(row.get(theirs), 2) for theirs, ours in GSTN_HEADS.items()}


def _rows(items, allowed) -> dict | None:
	if items is None:
		return {ty: _zero() for ty in allowed}
	if not isinstance(items, list):
		return None
	result = {ty: _zero() for ty in allowed}
	for row in items:
		if not isinstance(row, dict) or row.get("ty") not in allowed:
			return None
		result[row["ty"]] = _gstn_heads(row)
	return result


def typed_by_hand(data) -> bool:
	"""What is stored is a Table 4 typed by hand (to_gstn: Table 4 alone), not a return the portal sent (which has its
	other sections too: retsum._readable)."""
	return isinstance(data, dict) and set(data) == {"itc_elg"}


def parse_filed(data) -> dict | None:
	"""Table 4 of a GSTR-3B in GSTN's JSON shape, or None when it cannot be read. "4D" is None when Table 4 was typed by
	hand without it (not known); a section the portal left out is nil (GSTN leaves empty sections out)."""
	if isinstance(data, str):
		try:
			data = json.loads(data)
		except ValueError:
			return None
	itc = _find_itc(data)
	if itc is None:
		return None
	avl, rev = _rows(itc.get("itc_avl"), ROWS_4A), _rows(itc.get("itc_rev"), ROWS_4B)
	untyped = typed_by_hand(data) and itc.get("itc_inelg") is None
	inelg = None if untyped else _rows(itc.get("itc_inelg"), ROWS_4B)
	if avl is None or rev is None or (inelg is None and not untyped):
		return None
	if isinstance(itc.get("itc_net"), dict):
		net = _gstn_heads(itc["itc_net"])
	else:
		net = _zero()
		for row in avl.values():
			_add(net, row)
		for row in rev.values():
			_add(net, row, -1)
	return {"4A": avl, "4B": rev, "4C": net, "4D": inelg}


def to_gstn(figures: dict) -> dict:
	"""Hand-entered Table 4 ({"4A": {row: heads}, "4B": {row: heads}, "4C"?: heads, "4D"?: {RUL, OTH: heads}}) in GSTN's
	JSON shape. 4D is written only when typed: left out, it is not known (parse_filed), never nil."""
	back = {ours: theirs for theirs, ours in GSTN_HEADS.items()}

	def heads(values):
		return {back[h]: flt((values or {}).get(h), 2) for h in HEADS}

	itc = {
		"itc_avl": [{"ty": ty, **heads(figures.get("4A", {}).get(ty))} for ty in ROWS_4A],
		"itc_rev": [{"ty": ty, **heads(figures.get("4B", {}).get(ty))} for ty in ROWS_4B],
	}
	if figures.get("4C"):
		itc["itc_net"] = heads(figures["4C"])
	if isinstance(figures.get("4D"), dict):
		itc["itc_inelg"] = [{"ty": ty, **heads(figures["4D"].get(ty))} for ty in ROWS_4B]
	return {"itc_elg": itc}


# Books ---------------------------------------------------------------------------------------------------
def months(gstin: str, period: str) -> list[str]:
	"""The months a GSTR-3B period covers: itself, or the quarter for a quarterly filer."""
	if periods.is_quarterly(gstin, period):
		return [periods.shift(period, -2), periods.shift(period, -1), period]
	return [period]


def books(gstin: str, period: str) -> dict:
	"""The register's Table 4 for the GSTIN and period."""
	result = {
		"4A": {ty: _zero() for ty in ROWS_4A},
		"4B": {ty: _zero() for ty in ROWS_4B},
		"reclaim": _zero(),
	}
	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={
				"company_gstin": gstin,
				"ai_itc_status": gst.STATUS_CLAIMED,
				"ai_itc_claimed_in": period,
				"docstatus": 1,  # a claimed bill cancelled after the lock shows as drift
			},
			pluck="name",
		)
		for row in bills.load(doctype, names).values():
			_add(result["4A"][row.row_3b], row.itc)

	covered = months(gstin, period)
	start, end = periods.to_date(covered[0]), get_last_day(periods.to_date(covered[-1]))
	entries = frappe.db.sql(
		"""
		select je.voucher_type, ifnull(je.ineligibility_reason, '') as reason, jea.gst_tax_type as tax_type,
			sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
		from `tabJournal Entry` je
		join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
		where je.docstatus = 1 and je.company_gstin = %(gstin)s and je.posting_date between %(start)s and %(end)s
			and je.voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal')
			and ifnull(je.is_opening, 'No') = 'No' and ifnull(jea.gst_tax_type, '') != ''
		group by je.voucher_type, reason, jea.gst_tax_type
		""",
		{"gstin": gstin, "start": start, "end": end},
		as_dict=True,
	)
	for entry in entries:
		head = JE_HEADS.get(entry.tax_type)
		if not head:
			continue
		if entry.voucher_type == "Reversal Of ITC":
			row = "RUL" if entry.reason.startswith("As per rules") else "OTH"
			_add(result["4B"][row], {head: entry.amount})
		else:
			_add(result["reclaim"], {head: -flt(entry.amount)})

	net = _zero()
	for row in result["4A"].values():
		_add(net, row)
	for row in result["4B"].values():
		_add(net, row, -1)
	_add(net, result["reclaim"])
	result["4C"] = net
	return result


def _difference(a: dict, b: dict) -> dict:
	return {h: flt(flt(a.get(h)) - flt(b.get(h)), 2) for h in HEADS}


def _within(diff: dict) -> bool:
	return all(abs(flt(diff.get(h))) < gst.tolerance() for h in HEADS)


# Record --------------------------------------------------------------------------------------------------
def _ic_return(gstin, period):
	return frappe.db.get_value(
		"GST Return Log",
		{"gstin": gstin, "return_type": "GSTR3B", "return_period": period},
		["filing_status", "acknowledgement_number", "filing_date"],
		as_dict=True,
	)


def _record(gstin, period):
	name = name_of(gstin, period)
	if frappe.db.exists(DOCTYPE, name):
		return frappe.get_doc(DOCTYPE, name)
	return frappe.get_doc(
		{"doctype": DOCTYPE, "gstin": gstin, "period": period, "status": "Awaiting filed data"}
	)


def check(gstin: str, period: str):
	"""Work out the period's tie-out again. None when India Compliance does not show the period filed."""
	ic = _ic_return(gstin, period)
	if not ic or ic.filing_status != "Filed":
		return None
	doc = _record(gstin, period)
	doc.arn = ic.acknowledgement_number
	doc.filing_date = ic.filing_date
	now = books(gstin, period)
	doc.books = frappe.as_json(now)
	doc.last_checked = now_datetime()
	# round 3, R8: a period the accountant reopened stays Reopened (never locked here) until they lock it again
	# (relock); its figures and gap are still worked out, the gap listed as R13
	reopened = doc.status == "Reopened"
	if doc.locked:
		at_lock = json.loads(doc.books_at_lock) if doc.books_at_lock else now
		drift = _difference(now["4C"], at_lock["4C"])
		doc.drift = None if _within(drift) else frappe.as_json(drift)
	elif not doc.filed_json:
		if not reopened:
			doc.status = "Awaiting filed data"
	else:
		filed = parse_filed(doc.filed_json)
		if filed is None:
			doc.filed, doc.difference = None, None
			if not reopened:
				doc.status = "Unreadable"
		else:
			diff = _difference(filed["4C"], now["4C"])
			doc.filed = frappe.as_json(filed)
			doc.difference = frappe.as_json(diff)
			if reopened:
				pass
			elif not _within(diff):
				doc.status = "Gap"
			else:
				doc.status, doc.locked, doc.books_at_lock, doc.drift = "Tied", 1, doc.books, None
	doc.save(ignore_permissions=True)
	# every other table of the period's GSTR-3B keeps this Table 4 (gst/liability/gstr3b.py)
	from accounts_intelligence.gst.liability import gstr3b

	gstr3b.after_tieout(gstin, period, now)
	return doc


def store_filed(gstin: str, period: str, data, source: str = "Portal"):
	"""Keep the filed return as received and tie the period out. Refused on a locked period."""
	doc = _record(gstin, period)
	if doc.locked:
		frappe.throw(
			_("GSTR-3B {0} of {1} is locked; reopen it before replacing its filed figures.").format(
				period, gstin
			)
		)
	doc.filed_json = data if isinstance(data, str) else frappe.as_json(data)
	doc.source = source
	if doc.status != "Reopened":  # round 3, R8: new figures never lock a reopened period (relock does)
		doc.status = "Awaiting filed data"
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
	return check(gstin, period) or doc


def set_filed_figures(gstin: str, period: str, figures: dict):
	"""Table 4 typed from the filed return (when it cannot be fetched from the portal). Figures that came from
	the portal are not replaced by typed ones unless the period was reopened or could not be read."""
	doc = _record(gstin, period)
	if doc.source == "Portal" and doc.status not in ("Reopened", "Unreadable", "Awaiting filed data"):
		frappe.throw(
			_(
				"The filed figures of GSTR-3B {0} came from the portal; reopen the period to replace them."
			).format(period)
		)
	return store_filed(gstin, period, to_gstn(figures), source="Manual")


def relock(gstin: str, period: str):
	"""Tie a reopened period out again with the filed figures it already has."""
	doc = frappe.get_doc(DOCTYPE, name_of(gstin, period))
	if doc.status != "Reopened":
		frappe.throw(_("Only a reopened period can be locked again; this one is {0}.").format(doc.status))
	doc.status = "Awaiting filed data"
	doc.save(ignore_permissions=True)
	return check(gstin, period)


def explain(gstin: str, period: str, note: str):
	"""Accept the period's gap with a reason: it locks, and stays listed as explained."""
	doc = frappe.get_doc(DOCTYPE, name_of(gstin, period))
	reopened_gap = doc.status == "Reopened" and doc.difference and not _within(json.loads(doc.difference))
	if doc.status not in ("Gap", "Explained") and not reopened_gap:
		frappe.throw(_("Only a period with a gap can be explained; this one is {0}.").format(doc.status))
	doc.status, doc.locked, doc.explanation = "Explained", 1, note
	doc.explained_by = frappe.session.user
	doc.books_at_lock = doc.books
	doc.save(ignore_permissions=True)
	return doc


def reopen(gstin: str, period: str):
	"""Unlock the period so its claims or filed figures can be corrected. It stays unlocked and Reopened (a gap meanwhile
	is R13) until the accountant locks it again (relock): new filed figures, a register change or the daily check
	never lock it (round 3, R8)."""
	doc = frappe.get_doc(DOCTYPE, name_of(gstin, period))
	doc.locked, doc.books_at_lock, doc.drift, doc.explanation, doc.explained_by = 0, None, None, None, None
	doc.status = "Reopened"
	doc.save(ignore_permissions=True)
	return check(gstin, period)


def locked_periods(gstin: str) -> set[str]:
	"""Periods locked by their tie-out (read once per bulk run inside periods.cached())."""
	cache = periods._cache()
	key = ("locked", gstin)
	if cache is not None and key in cache:
		return cache[key]
	value = set(frappe.get_all(DOCTYPE, filters={"gstin": gstin, "locked": 1}, pluck="period"))
	if cache is not None:
		cache[key] = value
	return value


def recheck(pairs):
	"""Tie out again each (gstin, period) whose register changed, when that period is filed."""
	for gstin, period in {p for p in pairs if p[0] and periods.is_valid(p[1])}:
		if periods.is_filed(gstin, period):
			check(gstin, period)


def check_all():
	"""Daily (long queue): every filed period of the company from the GST start period, each on its own; each GSTIN's
	filing preference and filed periods read once."""
	if not gst.enabled():
		return
	start = periods.key(gst.start_period())
	for gstin in gst.return_gstins():
		with periods.cached():
			for period in sorted(periods.filed_periods(gstin), key=periods.key):
				if periods.key(period) < start:
					continue
				try:
					check(gstin, period)
					frappe.db.commit()  # one failure does not undo the others
				except Exception:
					frappe.db.rollback()
					frappe.log_error(title=f"Accounts Intelligence: tie-out of {gstin} {period} failed")
