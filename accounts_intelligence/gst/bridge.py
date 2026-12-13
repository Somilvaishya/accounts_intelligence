"""The ITC bridge (round 6, U10 of the comparison): ITC by posting month against ITC by claim period.

The comparison read Delhi's October "ITC as per books" two ways — the ITC of the bills posted in October, and the ITC
claimed in October's GSTR-3B — and could not say why they differ. Here, per GSTIN and GSTR-3B period (a quarterly
filer's quarter):

	by posting   the ITC (bills.load: items not marked ineligible) of every submitted Purchase Invoice, Bill of Entry and
	             ISD Recipient Invoice of the GSTIN posted in the period's months, whatever its claim status
	by claim     Table 4(C) of the claim register (tieout.books): bills claimed in the period, less "Reversal Of ITC"
	             journal entries posted in it, plus "Reclaim of ITC Reversal" ones

and the lines from one to the other, each opening its documents (breakup figure "itc_bridge.line"):

	less  posted in the period, claimed in a later return
	less  posted in the period, not claimed yet (deferred or waiting for the portal)
	less  posted in the period, not claimable (URD, composition, PoS-restricted: Not claimable)
	less  posted in the period, claimed in an earlier return
	less  posted in the period, outside the claim register (no ITC status: not under control)
	add   posted before the period, claimed in this return
	add   posted after the period, claimed in this return
	less  reversals posted in the period (4(B))
	add   reclaims posted in the period

ending at by claim with a nil difference (difference: what no line explains, always nil by construction; kept so a
change that breaks it shows). Nothing here writes.
"""

import frappe
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods, tieout

HEADS = bills.HEADS
FIGURE = "itc_bridge.line"
# key, label, sign
LINES = (
	("claimed_later", "Posted in the period, claimed in a later return", -1),
	("not_claimed", "Posted in the period, not claimed yet (deferred, or waiting for the GST portal)", -1),
	("not_claimable", "Posted in the period, not claimable (unregistered, composition or PoS-restricted)", -1),
	("claimed_earlier", "Posted in the period, claimed in an earlier return", -1),
	("outside", "Posted in the period, outside the claim register (no ITC status)", -1),
	("posted_earlier", "Posted before the period, claimed in this return", 1),
	("posted_later", "Posted after the period, claimed in this return", 1),
	("reversals", "Reversals posted in the period (GSTR-3B 4(B))", -1),
	("reclaims", "Reclaims of reversals posted in the period", 1),
)
LABEL = {key: label for key, label, _sign in LINES}
SIGN = {key: sign for key, _label, sign in LINES}


def _zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def _add(target: dict, values: dict, sign: int = 1):
	for h in HEADS:
		target[h] = flt(target[h] + sign * flt(values.get(h)), 2)


def _range(gstin: str, period: str):
	covered = tieout.months(gstin, period)
	return periods.to_date(covered[0]), get_last_day(periods.to_date(covered[-1]))


def documents(gstin: str, period: str) -> dict[str, list]:
	"""{part: [bill row]} of the GSTIN's return period: "both" (posted in it and claimed in it) and each bill line of
	LINES. period is a return period (a quarterly filer's quarter end)."""
	start, end = _range(gstin, period)
	out = {"both": [], **{key: [] for key, _l, _s in LINES if key not in ("reversals", "reclaims")}}
	for doctype in gst.DOCTYPES:
		posted = frappe.get_all(
			doctype,
			filters={"company_gstin": gstin, "docstatus": 1, "posting_date": ["between", [start, end]]},
			pluck="name",
		)
		claimed = frappe.get_all(
			doctype,
			filters={"company_gstin": gstin, "docstatus": 1, "ai_itc_status": gst.STATUS_CLAIMED,
					 "ai_itc_claimed_in": period},
			pluck="name",
		)  # fmt: skip
		for row in bills.load(doctype, [*posted, *claimed]).values():
			day = getdate(row.posting_date)
			here = row.ai_itc_status == gst.STATUS_CLAIMED and row.ai_itc_claimed_in == period
			if start <= day <= end:
				if here:
					part = "both"
				elif row.ai_itc_status == gst.STATUS_CLAIMED and periods.is_valid(row.ai_itc_claimed_in):
					later = periods.key(periods.return_period(gstin, row.ai_itc_claimed_in)) > periods.key(period)
					part = "claimed_later" if later else "claimed_earlier"
				elif row.ai_itc_status == gst.STATUS_UNCLAIMED:
					part = "not_claimed"
				elif row.ai_itc_status == gst.STATUS_NOT_CLAIMABLE:
					part = "not_claimable"
				else:
					part = "outside"
			elif here:
				part = "posted_earlier" if day < start else "posted_later"
			else:
				continue
			out[part].append(row)
	return out


def work_out(gstin: str, period: str) -> dict:
	"""{gstin, period (the return period), by_posting, by_claim, lines: [{key, label, sign "+" | "-", heads, drill}],
	difference, drill: {by_posting, by_claim}} (module docstring). Every line is listed, nil or not."""
	from accounts_intelligence.gst import breakup

	period = periods.return_period(gstin, period)
	parts = documents(gstin, period)
	books = tieout.books(gstin, period)
	by_posting = _zero()
	for part, rows in parts.items():
		if part in ("both", "claimed_later", "not_claimed", "not_claimable", "claimed_earlier", "outside"):
			for row in rows:
				_add(by_posting, row.itc)
	by_claim = {h: flt(books["4C"][h], 2) for h in HEADS}
	lines, made = [], dict(by_posting)
	for key, label, sign in LINES:
		heads = _zero()
		if key == "reversals":
			for row in books["4B"].values():
				_add(heads, row, -1)
		elif key == "reclaims":
			_add(heads, books["reclaim"])
		else:
			for row in parts[key]:
				_add(heads, row.itc, sign)
		_add(made, heads)
		lines.append({"key": key, "label": label, "sign": "+" if sign > 0 else "-", "heads": heads,
					  "drill": breakup.drill(FIGURE, gstin, period, line=key)})  # fmt: skip
	return {
		"gstin": gstin,
		"period": period,
		"by_posting": by_posting,
		"by_claim": by_claim,
		"lines": lines,
		"difference": {h: flt(by_claim[h] - made[h], 2) for h in HEADS},
		"drill": {"by_posting": breakup.drill(FIGURE, gstin, period, line="by_posting"),
				  "by_claim": breakup.drill("table4.books", gstin, period, part="4C")},  # fmt: skip
	}


def figure(ask) -> dict:
	"""breakup figure "itc_bridge.line": the documents of one line (line in extra), or of by_posting."""
	from accounts_intelligence.gst import breakup

	key = ask.args.get("line")
	if key not in (*LABEL, "by_posting"):
		frappe.throw(frappe._("{0} is not a line of the ITC bridge.").format(key))
	gstin, period = ask.gstin, ask.period
	if key in ("reversals", "reclaims"):
		part = "4B" if key == "reversals" else "reclaim"
		rows = breakup.register_rows(gstin, period, part)
		sign = -1 if key == "reversals" else 1
		for r in rows:
			for h in HEADS:
				r[h] = flt(sign * r[h], 2)
		books = tieout.books(gstin, period)
		total = _zero()
		if key == "reversals":
			for row in books["4B"].values():
				_add(total, row, -1)
		else:
			_add(total, books["reclaim"])
		return {"total": total, "rows": rows, "title": f"ITC bridge {period}: {LABEL[key].lower()}"}
	parts = documents(gstin, period)
	wanted = ("both", "claimed_later", "not_claimed", "not_claimable", "claimed_earlier", "outside") if key == "by_posting" else (key,)
	sign = 1 if key == "by_posting" else SIGN[key]
	rows, total = [], _zero()
	for part in wanted:
		by_doctype = {}
		for row in parts[part]:
			by_doctype.setdefault(row.doctype, []).append(row)
			_add(total, row.itc, sign)
		for doctype, found in by_doctype.items():
			note = {r.name: _note(part, r) for r in found}
			rows += breakup.bill_rows(doctype, [r.name for r in found], note=lambda b, note=note: note[b.name], sign=sign,
									  tag=part)  # fmt: skip
	title = "ITC of the bills posted in the period" if key == "by_posting" else LABEL[key].lower()
	return {"total": total, "rows": rows, "title": f"ITC bridge {period}: {title}"}


def _note(part: str, row) -> str:
	posted = getdate(row.posting_date).strftime("%d %b %Y")
	if row.ai_itc_status == gst.STATUS_CLAIMED:
		return f"Posted {posted}, claimed in {row.ai_itc_claimed_in}"
	return f"Posted {posted}, {(row.ai_itc_status or 'no ITC status').lower()}" + (
		f" ({row.ai_itc_defer_reason})" if row.get("ai_itc_defer_reason") else ""
	)
