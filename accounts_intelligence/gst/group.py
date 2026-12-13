"""The group server's GST pages (spec section 12; round 2, section 2 goal 10): every company's GSTIN x month
position, for every area or one, each company's areas over the last twelve months, and the inter-company GST chain
(a group company's invoice → the buyer's IMS, GSTR-2B and claim).

A row of a site older than area counts (gst_sync: no "areas") has ITC claims' counts only: it counts for the ITC
area and for every area together, and is not known ("none") for any other area."""

import json

import frappe
from frappe import _

from accounts_intelligence import roles
from accounts_intelligence.gst import fresh, periods
from accounts_intelligence.gst.gst_sync import AREAS, CHAIN, HEADS, SUMMARY
from accounts_intelligence.reconcile import _by_bill_no
from accounts_intelligence.sync import ENTITY

MONTHS = 12
ZERO = {"red": 0, "amber": 0, "explained": 0}


def _status(red, missing, amber) -> str:
	if red:
		return "red"
	if missing:
		return "missing"
	if amber:
		return "amber"
	return "ok"


def _areas_of(data) -> dict:
	"""{area: {"red", "amber", "explained"}} of a stored row: what the site sent of the known areas (a row stored before
	an area was retired may still carry it), or for an older site its own counts as ITC claims'."""
	if data.get("areas") is not None:
		return {area: counts for area, counts in data["areas"].items() if area in AREAS}
	return {"itc": {k: data.get(k, 0) for k in ZERO}}


def _counts(data, area=None) -> tuple[str, dict]:
	"""(status, {"red", "amber", "explained"}) of a stored row for one area, or for every area but missing data
	(whose codes make a month "missing")."""
	areas = _areas_of(data)
	if area is None:
		counts = {k: sum(n.get(k, 0) for a, n in areas.items() if a != "data") for k in ZERO}
		return _status(counts["red"], data["missing"], counts["amber"]), counts
	if data.get("areas") is None and area != "itc":
		return "none", dict(ZERO)  # an older site cannot tell this area apart
	counts = {**ZERO, **areas.get(area, {})}
	if area == "data":
		return ("missing" if data["missing"] or counts["red"] or counts["amber"] else "ok"), counts
	return _status(counts["red"], None, counts["amber"]), counts


def _check(**_):
	"""The group pages' check, run before their cache is read (gst/fresh.py: served cache-first, the records the
	company sites sent are what new_since counts)."""
	roles.check()


def _months(latest=None) -> list[str]:
	latest = latest if periods.is_valid(latest) else periods.latest_open_period()
	return [periods.shift(latest, -i) for i in range(MONTHS - 1, -1, -1)]


@frappe.whitelist(methods=["GET"])
@fresh.cached(_check, scope="group", roles=roles.ROLES)
def grid(latest: str | None = None, area: str | None = None) -> dict:
	"""Return each group company's GST status per GSTIN and month, last twelve months; read-only.

	Company rows x GSTIN rows x the last twelve months: each cell's worst status and counts, of every area or
	of area; each cell also has every area's counts (areas, from sites that send them), the period's GSTR-1
	and GSTR-3B status and its reversals due (None when not known). From what the company sites sent with
	their sync, on the group server; Accounts Intelligence User or Manager, or System Manager. Served from the
	cache (gst/fresh.py); refresh=1 works it out now.

	latest: the last month shown, "MMYYYY" (e.g. "112026"); default the latest open period.
	area: one of itc, reversal, suppliers, sales, liability, jobwork, isd, tdstcs, annual, data; default every
	area but missing data.

	Returns {"months": ["MMYYYY", ...], "companies": [{pan, name, site_url, "gstins": [{gstin, state,
	received_on, "cells": [{period, status ("red" | "missing" | "amber" | "ok" | "none": not sent / not
	known), red, amber, missing, claimed, unclaimed, tie, areas, gstr1, gstr3b, reversals_due}]}]}]}.
	"""
	roles.check()
	if area and area not in AREAS:
		frappe.throw(_("{0} is not a GST area ({1}).").format(area, ", ".join(AREAS)))
	months = _months(latest)
	entities = {e.name: e for e in frappe.get_all(ENTITY, fields=["name", "company_name", "site_url"])}
	rows = frappe.get_all(
		SUMMARY,
		filters={"period": ["in", months]},
		fields=["entity", "gstin", "period", "data", "received_on"],
	)
	companies = {}
	for row in rows:
		entity = entities.get(row.entity)
		if not entity:
			continue
		company = companies.setdefault(
			row.entity,
			{"pan": row.entity, "name": entity.company_name, "site_url": entity.site_url, "gstins": {}},
		)
		gstin = company["gstins"].setdefault(
			row.gstin, {"gstin": row.gstin, "received_on": None, "cells": {}}
		)
		gstin["received_on"] = str(max(filter(None, [gstin["received_on"], str(row.received_on)])))
		data = json.loads(row.data)
		status, counts = _counts(data, area or None)
		gstin["cells"][row.period] = {
			"period": row.period,
			"status": status,
			"red": counts["red"],
			"amber": counts["amber"],
			"missing": len(data["missing"]),
			"claimed": data["claimed"],
			"unclaimed": data["unclaimed"],
			"tie": data.get("tie"),
			**({"areas": _areas_of(data)} if data.get("areas") is not None else {}),
			"gstr1": data.get("gstr1"),
			"gstr3b": data.get("gstr3b"),
			"reversals_due": data.get("reversals_due"),  # None from an older site: not known
		}
	empty = {"count": 0, **dict.fromkeys(HEADS, 0)}
	result = []
	for company in sorted(companies.values(), key=lambda c: c["name"] or c["pan"]):
		gstins = []
		for gstin in sorted(company["gstins"].values(), key=lambda g: g["gstin"]):
			from accounts_intelligence.gst.views import _state

			gstins.append(
				{
					"gstin": gstin["gstin"],
					"state": _state(gstin["gstin"]) if "india_compliance" in frappe.get_installed_apps() else gstin["gstin"][:2],
					"received_on": gstin["received_on"],
					"cells": [
						gstin["cells"].get(m)
						or {"period": m, "status": "none", "red": 0, "amber": 0, "missing": 0, "claimed": empty, "unclaimed": empty,
							"tie": None, "gstr1": None, "gstr3b": None, "reversals_due": None}
						for m in months
					],
				}
			)  # fmt: skip
		result.append({**company, "gstins": gstins})
	return {"months": months, "companies": result}


@frappe.whitelist(methods=["GET"])
@fresh.cached(_check, scope="group", roles=roles.ROLES)
def areas() -> dict:
	"""Return each group company's GST issues per area over the last twelve months; read-only.

	Company x area over the last twelve months: each area's unexplained red and amber and explained issues of
	every GSTIN and month added up, and periods_red, the months with red in the area (on any GSTIN). Every area
	is there for every company (zeros when nothing); an older site's rows count for ITC claims only. Accounts
	Intelligence User or Manager, or System Manager. Served from the cache; refresh=1 works it out now.

	Returns {"areas": [area, ...], "companies": [{pan, name, site_url, "cells": {area: {red, amber, explained,
	periods_red}}}]}.
	"""
	roles.check()
	months = _months()
	entities = {e.name: e for e in frappe.get_all(ENTITY, fields=["name", "company_name", "site_url"])}
	companies = {}
	for row in frappe.get_all(SUMMARY, filters={"period": ["in", months]}, fields=["entity", "period", "data"]):
		entity = entities.get(row.entity)
		if not entity:
			continue
		company = companies.setdefault(
			row.entity,
			{"pan": row.entity, "name": entity.company_name, "site_url": entity.site_url,
			 "cells": {a: {**ZERO, "periods_red": set()} for a in AREAS}},
		)  # fmt: skip
		for area, counts in _areas_of(json.loads(row.data)).items():
			cell = company["cells"].get(area)
			if cell is None:
				continue
			for key in ZERO:
				cell[key] += counts.get(key, 0)
			if counts.get("red"):
				cell["periods_red"].add(row.period)
	result = []
	for company in sorted(companies.values(), key=lambda c: c["name"] or c["pan"]):
		for cell in company["cells"].values():
			cell["periods_red"] = len(cell["periods_red"])
		result.append(company)
	return {"areas": list(AREAS), "companies": result}


@frappe.whitelist(methods=["GET"])
@fresh.cached(_check, scope="group", roles=roles.ROLES)
def chain(a: str | None = None, b: str | None = None) -> dict:
	"""Return bills between group companies with their GST claim chain (sale, IMS, GSTR-2B, claim); read-only.

	A group company's invoice to another, followed into the buyer's IMS action, GSTR-2B and ITC claim. On the
	group server; Accounts Intelligence User or Manager, or System Manager. Served from the cache; refresh=1
	works it out now.

	a, b: two group companies' PANs: with both, only bills between that pair (either way); otherwise all.

	Returns {"rows": [{buyer, seller ({pan, name}), bill, bill_no, bill_date, supplier_gstin, buyer_gstin, the
	tax heads, matched_sale (the seller's sales invoice, or null), ims_action, period_2b, status, claimed_in,
	step, state}], "truncated": true when over 5000 rows}.
	"""
	roles.check()
	filters = {}
	if a and b:
		filters = {"entity": ["in", [a, b]], "seller_pan": ["in", [a, b]]}
	limit = 5000
	rows = frappe.get_all(
		CHAIN, filters=filters, fields=["*"], order_by="state desc, bill_date desc", limit=limit + 1
	)
	truncated = len(rows) > limit
	rows = rows[:limit]
	names = {e.name: e.company_name for e in frappe.get_all(ENTITY, fields=["name", "company_name"])}
	result = []
	sales = _sellers_invoices({r.seller_pan for r in rows})
	for r in rows:
		# The inter-company reconciliation's own bill-number pairing: spaces and case ignored, and "0262"
		# names SI090126-0262 (a number after a separator).
		sale = _by_bill_no(
			frappe._dict(bill_no=r.bill_no, is_return=r.is_return), sales.get(r.seller_pan, {})
		)
		result.append(
			{
				"buyer": {"pan": r.entity, "name": names.get(r.entity)},
				"seller": {"pan": r.seller_pan, "name": names.get(r.seller_pan)},
				"bill": r.bill, "bill_no": r.bill_no, "bill_date": str(r.bill_date) if r.bill_date else None,
				"supplier_gstin": r.supplier_gstin, "buyer_gstin": r.buyer_gstin,
				**{h: r.get(h) for h in HEADS},
				"matched_sale": sale.name if sale else None,
				"ims_action": r.ims_action, "period_2b": r.period_2b, "status": r.status, "claimed_in": r.claimed_in,
				"step": r.step, "state": r.state,
			}
		)  # fmt: skip
	return {"rows": result, "truncated": truncated}


def _sellers_invoices(sellers) -> dict:
	"""{seller PAN: {bill number without spaces, upper case: invoice}} of the synced sales invoices."""
	result = {}
	if not sellers:
		return result
	for t in frappe.get_all(
		"Accounts Intelligence Transaction",
		filters={"entity": ["in", list(sellers)], "source_doctype": "Sales Invoice", "is_cancelled": 0},
		fields=["entity", "source_name", "is_return"],
	):
		key = "".join((t.source_name or "").split()).upper()
		result.setdefault(t.entity, {})[key] = frappe._dict(name=t.source_name, is_return=t.is_return)
	return result
