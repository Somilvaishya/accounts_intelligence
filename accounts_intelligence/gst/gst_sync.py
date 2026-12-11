"""The GST stream from a company site to the group server (spec section 13).

The site sends, at most every CHECK_EVERY_MINUTES and only when something changed (and at least daily):
	summary  one row per GSTIN and GSTR-3B period of the last 24: claimed / ready / unclaimed per head, red,
	         amber and explained counts, missing-data codes, tie-out status and lock
	chain    its bills from other group companies (suppliers on the watch list): bill, supplier invoice,
	         amounts, IMS action, GSTR-2B period, claim state and the step it is stuck at; red ones first,
	         capped at MAX_CHAIN rows with a "truncated" flag (the 1 MB request limit)
The server replaces the company's rows with each send, and refuses rows for any company the site does not own.
"""

import hashlib
import json
from datetime import date

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime, today

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, missing, periods, red, views
from accounts_intelligence.sync import plain

SUMMARY = "Accounts Intelligence GST Summary"
CHAIN = "Accounts Intelligence GST Chain"
CHECK_EVERY_MINUTES = 30
MONTHS = 24
MAX_CHAIN = 1500
MAX_SUMMARY = 60 * MONTHS
HEADS = bills.HEADS
TIE = {None, "Awaiting filed data", "Unreadable", "Gap", "Tied", "Explained", "Reopened"}


# ── company site ────────────────────────────────────────────────────────────


def _tile(rows) -> dict:
	return {"count": len(rows), **{h: round(sum(r[h] for r in rows), 2) for h in HEADS}}


def snapshot(company, parties) -> dict:
	latest = periods.latest_open_period()
	first = periods.shift(latest, -(MONTHS - 1))
	claimed = views.claims("Claimed", from_period=first, to_period=latest)["rows"]
	unclaimed = views.claims("Unclaimed", from_period=first, to_period=latest)["rows"]
	reds, gaps = red.items(), missing.items()
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			"Accounts Intelligence GST Period", fields=["gstin", "period", "status", "locked"]
		)
	}

	keys = set()
	for row in claimed:
		keys.add((row["gstin"], row["claimed_in"]))
	for row in unclaimed:
		keys.add((row["gstin"], periods.period_of(row["posting_date"])))
	for item in reds + gaps:
		if periods.is_valid(item.get("period")):
			keys.add((item["gstin"], item["period"]))
	keys = {k for k in keys if periods.key(first) <= periods.key(k[1]) <= periods.key(latest)}

	summary = []
	for gstin, period in sorted(keys, key=lambda k: (k[0], periods.key(k[1]))):
		mine = [
			r for r in unclaimed if r["gstin"] == gstin and periods.period_of(r["posting_date"]) == period
		]
		items = [i for i in reds if i["gstin"] == gstin and i["period"] == period]
		record = records.get((gstin, period))
		summary.append(
			{
				"gstin": gstin,
				"period": period,
				"claimed": _tile([r for r in claimed if r["gstin"] == gstin and r["claimed_in"] == period]),
				"ready": _tile([r for r in mine if r["ready_for"]]),
				"unclaimed": _tile([r for r in mine if not r["ready_for"]]),
				"red": sum(1 for i in items if i["severity"] == "red" and not i["explained"]),
				"amber": sum(1 for i in items if i["severity"] == "amber" and not i["explained"]),
				"explained": sum(1 for i in items if i["explained"]),
				"missing": sorted({i["code"] for i in gaps if i["gstin"] == gstin and i["period"] == period}),
				"tie": record.status if record else None,
				"locked": int(record.locked) if record else 0,
			}
		)

	sellers = {
		name: pan for (party_type, name), (pan, _n) in (parties or {}).items() if party_type == "Supplier"
	}
	chain = []
	for row in claimed + unclaimed:
		pan = sellers.get(row["supplier"])
		if not pan:
			continue
		bad = row["ims_action"] in ("Rejected", "Pending") or row["portal_action"] in ("Rejected", "Pending")
		chain.append(
			{
				"seller_pan": pan,
				"bill": row["name"],
				"bill_no": row["bill_no"],
				"bill_date": row["bill_date"],
				"supplier_gstin": row["supplier_gstin"],
				"buyer_gstin": row["gstin"],
				"is_return": row["is_return"],
				**{h: row[h] for h in HEADS},
				"ims_action": row["ims_action"],
				"period_2b": row["period_2b"],
				"status": row["status"],
				"claimed_in": row["claimed_in"],
				"step": row["step"],
				"state": "red" if bad or (row["status"] == gst.STATUS_UNCLAIMED and row["step"]) else "ok",
			}
		)
	chain.sort(key=lambda r: r["bill_date"] or "", reverse=True)  # newest first,
	chain.sort(key=lambda r: r["state"] != "red")  # red ones before the rest (stable)
	return {"summary": summary, "chain": chain[:MAX_CHAIN], "truncated": len(chain) > MAX_CHAIN}


def send(settings, state, companies, parties, post) -> list:
	"""Send the snapshot when it changed, and at least once a day. `post` sends one batch."""
	if len(companies) != 1:
		return []
	company, pan = next(iter(companies.items()))
	if not gst.enabled():
		if state.get("gst"):
			state.update(gst=None, gst_on=None)
			return post(settings, gst={"entity": pan, "summary": None})
		return []
	checked = state.get("gst_checked")
	if checked and get_datetime(checked) > add_to_date(now_datetime(), minutes=-CHECK_EVERY_MINUTES):
		return []
	state["gst_checked"] = str(now_datetime())
	payload = {"entity": pan, **snapshot(company, parties)}
	digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
	if state.get("gst") == digest and state.get("gst_on") == today():
		return []
	# Only this company's own GSTINs (the server refuses any other PAN's).
	payload["summary"] = [r for r in payload["summary"] if (r["gstin"] or "")[2:12] == pan]
	payload["chain"] = [r for r in payload["chain"] if (r["buyer_gstin"] or "")[2:12] == pan]
	notes = post(settings, gst=payload)
	state.update(gst=digest, gst_on=today())
	return notes


# ── group server ────────────────────────────────────────────────────────────


def _number(value) -> float:
	number = float(value or 0)
	if number != number or number in (float("inf"), float("-inf")) or abs(number) > 1e13:
		raise ValueError("amount is not a number")
	return round(number, 2)


def _count(value) -> int:
	number = int(value or 0)
	if not 0 <= number <= 10_000_000:
		raise ValueError("count is out of range")
	return number


def _tile_clean(value) -> dict:
	value = value or {}
	return {"count": _count(value.get("count")), **{h: _number(value.get(h)) for h in HEADS}}


def _period(value, allow_none=False):
	if value in (None, "") and allow_none:
		return None
	if not periods.is_valid(value):
		raise ValueError("period is not MMYYYY")
	return value


def _summary_row(entity, row, received) -> dict:
	gstin = plain(row["gstin"], 15)
	if gstin[2:12] != entity:
		raise ValueError(f"GSTIN {gstin} is not of this company's PAN")
	period = _period(row["period"])
	codes = [c for c in row.get("missing") or [] if isinstance(c, str) and len(c) == 2 and c[0] == "D"]
	if row.get("tie") not in TIE:
		raise ValueError("tie-out status is not allowed")
	data = {
		"claimed": _tile_clean(row.get("claimed")),
		"ready": _tile_clean(row.get("ready")),
		"unclaimed": _tile_clean(row.get("unclaimed")),
		"red": _count(row.get("red")),
		"amber": _count(row.get("amber")),
		"explained": _count(row.get("explained")),
		"missing": sorted(set(codes)),
		"tie": row.get("tie"),
		"locked": 1 if row.get("locked") else 0,
	}
	return {
		"name": f"{entity}-{gstin}-{period}",
		"entity": entity,
		"gstin": gstin,
		"period": period,
		"received_on": received,
		"data": json.dumps(data),
	}


def _chain_row(entity, row) -> dict:
	values = {
		"entity": entity,
		"seller_pan": plain(row["seller_pan"], 10),
		"bill": plain(row["bill"]),
		"bill_no": plain(row.get("bill_no")),
		"bill_date": date.fromisoformat(str(row["bill_date"])[:10]) if row.get("bill_date") else None,
		"supplier_gstin": plain(row.get("supplier_gstin"), 15),
		"buyer_gstin": plain(row.get("buyer_gstin"), 15),
		**{h: _number(row.get(h)) for h in HEADS},
		"ims_action": plain(row.get("ims_action"), 20),
		"period_2b": _period(row.get("period_2b"), allow_none=True),
		"status": plain(row.get("status"), 20),
		"claimed_in": _period(row.get("claimed_in"), allow_none=True),
		"step": int(row["step"]) if row.get("step") is not None and 0 <= int(row["step"]) <= 9 else None,
		"is_return": 1 if row.get("is_return") else 0,
		"state": row["state"] if row.get("state") in ("ok", "red") else "ok",
	}
	if not values["bill"] or not values["seller_pan"]:
		raise ValueError("bill or seller is missing")
	if (values["buyer_gstin"] or "")[2:12] != entity:
		raise ValueError("the buyer GSTIN is not of this company's PAN")
	values["name"] = hashlib.sha256(f"{entity}|{values['bill']}".encode()).hexdigest()[:20]
	return values


def store(data, own) -> dict:
	"""Replace one company's GST rows with what its site sent. A summary of None clears them."""
	from accounts_intelligence.auth.server import Rejected
	from accounts_intelligence.sync.server import _upsert

	if not isinstance(data, dict) or not isinstance(data.get("entity"), str) or data["entity"] not in own:
		raise Rejected("GST data is not for a company of this site")
	entity, summary, chain = data["entity"], data.get("summary"), data.get("chain") or []
	if summary is not None and (not isinstance(summary, list) or len(summary) > MAX_SUMMARY):
		raise Rejected("GST summary is not valid")
	if not isinstance(chain, list) or len(chain) > MAX_CHAIN:
		raise Rejected("GST chain is not valid")
	received = now_datetime()
	try:
		summary_rows = [_summary_row(entity, r, received) for r in summary or []]
		chain_rows = [_chain_row(entity, r) for r in chain] if summary is not None else []
	except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as e:
		raise Rejected(f"GST data is not valid: {str(e)[:100]}")
	frappe.db.delete(SUMMARY, {"entity": entity})
	frappe.db.delete(CHAIN, {"entity": entity})
	_upsert(SUMMARY, list({r["name"]: r for r in summary_rows}.values()))
	_upsert(CHAIN, list({r["name"]: r for r in chain_rows}.values()))
	return {"summary": len(summary_rows), "chain": len(chain_rows)}
