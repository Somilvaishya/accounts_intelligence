"""The GST stream from a company site to the group server (spec section 13).

The site sends, at most every CHECK_EVERY_MINUTES and only when something changed (and at least daily):
	summary  one row per GSTIN and GSTR-3B period of the last 24 with bills or any area's issue: claimed / ready /
	         unclaimed per head; each area's unexplained red and amber and explained issues ("areas", only the
	         areas with any; round 2, section 2 goal 10) and their sum over every area but missing data (red,
	         amber, explained); missing-data codes; the GSTR-1 and GSTR-3B status of the return the month is in,
	         as stored (gstr1 / gstr3b, None before the start period); reversals due; tie-out status and lock
	chain    its bills from other group companies (suppliers on the watch list): bill, supplier invoice,
	         amounts, IMS action, GSTR-2B period, claim state and the step it is stuck at; red ones first,
	         capped at MAX_CHAIN rows with a "truncated" flag (the 1 MB request limit)
The server replaces the company's rows with each send, and refuses rows for any company the site does not own.
"""

import hashlib
import json
import re
from datetime import date

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime, today

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, cache, periods
from accounts_intelligence.gst.liability import gstr3b
from accounts_intelligence.gst.sales import gstr1
from accounts_intelligence.sync import plain

SUMMARY = "Accounts Intelligence GST Summary"
CHAIN = "Accounts Intelligence GST Chain"
CHECK_EVERY_MINUTES = 30
MONTHS = 24
MAX_CHAIN = 1500
MAX_SUMMARY = 60 * MONTHS
# What one send may weigh, as JSON: under the server's 1 MB request limit with room for the rest of the request.
MAX_BYTES = 900_000
HEADS = bills.HEADS
TIE = {None, "Awaiting filed data", "Unreadable", "Gap", "Tied", "Explained", "Reopened"}
MISSING_CODE = re.compile(r"D[1-9][0-9]?")
# D13 (TDS / TCS receivable account not set) left GST control with TDS / TCS (owner, 2026-12-12): a site not yet
# updated still sends it, and it is dropped as no longer a GST code.
RETIRED_CODES = frozenset({"D13"})
# Issue areas, in the Issues page's order; "data" is missing data (D-codes), counted apart from the rest. TDS / TCS
# ("tdstcs") is no longer one: a site not yet updated still sends it, and it is dropped as unknown.
AREAS = ("itc", "reversal", "suppliers", "sales", "liability", "jobwork", "isd", "annual", "data")
GSTR1_STATUSES = {None, *gstr1.UNFILED, gstr1.FILED_NO_DATA, gstr1.TIES, gstr1.DIFFERS, gstr1.NOT_COMPUTED}
GSTR3B_STATUSES = {
	None, gstr3b.NOT_FILED, gstr3b.UNKNOWN, gstr3b.AWAITING, gstr3b.TIES, gstr3b.DIFFERS, gstr3b.PARTLY,
	gstr3b.NOT_WORKED_OUT,
}


# ── company site ────────────────────────────────────────────────────────────


def _tile(rows) -> dict:
	return {"count": len(rows), **{h: round(sum(r[h] for r in rows), 2) for h in HEADS}}


def _area_counts(items) -> dict:
	"""{area: {"red", "amber", "explained"}} of the items, only the areas that have any: red and amber count the
	unexplained items of that severity, explained the explained ones."""
	out = {}
	for item in items:
		key = "explained" if item["explained"] else item["severity"]
		if key in ("red", "amber", "explained"):
			counts = out.setdefault(item["area"], {"red": 0, "amber": 0, "explained": 0})
			counts[key] += 1
	return out


def _returns(company, keys) -> tuple[dict, dict]:
	"""({key: GSTR-1 status}, {key: GSTR-3B status}) of the return each (GSTIN, month) is in (a quarterly filer's
	quarter), as the GSTR-1 and GSTR-3B pages read them from what is stored: nothing is worked out here."""
	gstins = gst.company_gstins(company)
	with periods.cached():
		months = {key: periods.return_period(*key) for key in keys if key[0] in gstins}
		wanted = {(key[0], period) for key, period in months.items()}
		# the summary's own return periods only, from records and logs: no JSON field, no file
		one = gstr1.stored_statuses(wanted)
		three = gstr3b.stored_statuses(wanted)
	return (
		{key: one.get((key[0], period)) for key, period in months.items()},
		{key: three.get((key[0], period)) for key, period in months.items()},
	)


def snapshot(company, parties) -> dict:
	from accounts_intelligence.gst.reversal import view as reversals

	latest = periods.latest_open_period()
	first = periods.shift(latest, -(MONTHS - 1))
	claimed = cache.claims("Claimed", from_period=first, to_period=latest)["rows"]
	unclaimed = cache.claims("Unclaimed", from_period=first, to_period=latest)["rows"]
	found = [i for i in cache.issues() if i.get("gstin") and periods.is_valid(i.get("period"))]
	due = reversals.due_counts([i for i in found if i["area"] == "reversal"], gst.company_gstins(company))
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			"Accounts Intelligence GST Period", fields=["gstin", "period", "status", "locked"]
		)
	}

	by_key = {}
	for item in found:
		by_key.setdefault((item["gstin"], item["period"]), []).append(item)
	keys = set(by_key) | {key for key, n in due.items() if n}
	for row in claimed:
		keys.add((row["gstin"], row["claimed_in"]))
	for row in unclaimed:
		keys.add((row["gstin"], periods.period_of(row["posting_date"])))
	keys = {
		k for k in keys
		if k[0] and periods.is_valid(k[1]) and periods.key(first) <= periods.key(k[1]) <= periods.key(latest)
	}  # fmt: skip
	one, three = _returns(company, keys)

	summary = []
	for gstin, period in sorted(keys, key=lambda k: (k[0], periods.key(k[1]))):
		mine = [
			r for r in unclaimed if r["gstin"] == gstin and periods.period_of(r["posting_date"]) == period
		]
		items = by_key.get((gstin, period), [])
		areas = _area_counts(items)
		others = [n for area, n in areas.items() if area != "data"]
		record = records.get((gstin, period))
		summary.append(
			{
				"gstin": gstin,
				"period": period,
				"claimed": _tile([r for r in claimed if r["gstin"] == gstin and r["claimed_in"] == period]),
				"ready": _tile([r for r in mine if r["ready_for"]]),
				"unclaimed": _tile([r for r in mine if not r["ready_for"]]),
				"red": sum(n["red"] for n in others),
				"amber": sum(n["amber"] for n in others),
				"explained": sum(n["explained"] for n in others),
				"missing": sorted({i["code"] for i in items if i["area"] == "data"}),
				"areas": areas,
				"gstr1": one.get((gstin, period)),
				"gstr3b": three.get((gstin, period)),
				"reversals_due": due.get((gstin, period), 0),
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
	_cap(payload)
	notes = post(settings, gst=payload)
	state.update(gst=digest, gst_on=today())
	return notes


def _size(payload) -> int:
	return len(json.dumps(payload, default=str, separators=(",", ":")).encode())


def _cap(payload):
	"""Keep the payload under MAX_BYTES: drop chain rows, the ones not red first (the oldest of each kind first: rows are
	newest first), and set truncated. The summary is never cut."""
	size = _size(payload)
	if size < MAX_BYTES or not payload["chain"]:
		return
	rows = payload["chain"]
	drop = [i for i, r in enumerate(rows) if r.get("state") != "red"][::-1] + [
		i for i, r in enumerate(rows) if r.get("state") == "red"
	][::-1]
	weights = {i: len(json.dumps(rows[i], default=str, separators=(",", ":")).encode()) + 1 for i in drop}
	gone = set()
	for i in drop:
		if size < MAX_BYTES:
			break
		gone.add(i)
		size -= weights[i]
	payload["chain"] = [r for i, r in enumerate(rows) if i not in gone]
	payload["truncated"] = True


# ── group server ────────────────────────────────────────────────────────────


def _number(value) -> float:
	number = float(value or 0)
	if number != number or number in (float("inf"), float("-inf")) or abs(number) > 1e13:
		raise ValueError("amount is not a number")
	return round(number, 2)


def _count(value) -> int:
	"""A count the site sent: a whole number from 0 to ten million (None: 0). Text, a flag, a fraction, NaN or
	infinity are refused, never rounded or read."""
	if value is None:
		return 0
	if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value % 1:
		raise ValueError("count is not a whole number")
	number = int(value)
	if not 0 <= number <= 10_000_000:
		raise ValueError("count is out of range")
	return number


def _areas(value) -> dict:
	"""{area: {"red", "amber", "explained"}} of the known areas the site sent; unknown areas, and unknown keys in an
	area, are dropped; an area without one of the three counts is refused (a site sends all three)."""
	if not isinstance(value, dict):
		raise ValueError("areas is not a mapping")
	out = {}
	for area in AREAS:
		if area not in value:
			continue
		counts = value[area]
		if not isinstance(counts, dict):
			raise ValueError(f"area {area} is not a mapping")
		if any(key not in counts for key in ("red", "amber", "explained")):
			raise ValueError(f"area {area} lacks a count")
		out[area] = {key: _count(counts[key]) for key in ("red", "amber", "explained")}
	return out


def _one_of(value, allowed: set, what: str):
	if not (value is None or isinstance(value, str)) or value not in allowed:
		raise ValueError(f"{what} status is not allowed")
	return value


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
	# every missing-data code, D1 to D12 today (round 3, R6: two characters dropped D10–D13); a newer site's too; a
	# retired one is dropped
	codes = [
		c for c in row.get("missing") or []
		if isinstance(c, str) and MISSING_CODE.fullmatch(c) and c not in RETIRED_CODES
	]  # fmt: skip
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
		# None when an older site did not send it: not known, never 0
		"gstr1": _one_of(row.get("gstr1"), GSTR1_STATUSES, "GSTR-1"),
		"gstr3b": _one_of(row.get("gstr3b"), GSTR3B_STATUSES, "GSTR-3B"),
		"reversals_due": None if row.get("reversals_due") is None else _count(row["reversals_due"]),
	}
	if row.get("areas") is not None:  # an older site sends none: its counts are ITC claims' only
		data["areas"] = _areas(row["areas"])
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
