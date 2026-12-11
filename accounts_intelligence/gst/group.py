"""The group server's GST pages (spec section 12): every company's GSTIN x month position, and the
inter-company GST chain (a group company's invoice → the buyer's IMS, GSTR-2B and claim)."""

import json

import frappe

from accounts_intelligence import roles
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.gst_sync import CHAIN, HEADS, SUMMARY
from accounts_intelligence.reconcile import _by_bill_no
from accounts_intelligence.sync import ENTITY

MONTHS = 12


def _status(data) -> str:
	if data["red"]:
		return "red"
	if data["missing"]:
		return "missing"
	if data["amber"]:
		return "amber"
	return "ok"


@frappe.whitelist(methods=["GET"])
def grid(latest: str | None = None) -> dict:
	"""Company rows x GSTIN rows x the last twelve months: each cell's worst status and counts."""
	roles.check()
	latest = latest if periods.is_valid(latest) else periods.latest_open_period()
	months = [periods.shift(latest, -i) for i in range(MONTHS - 1, -1, -1)]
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
		gstin["cells"][row.period] = {
			"period": row.period,
			"status": _status(data),
			"red": data["red"],
			"amber": data["amber"],
			"missing": len(data["missing"]),
			"claimed": data["claimed"],
			"unclaimed": data["unclaimed"],
			"tie": data.get("tie"),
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
						or {"period": m, "status": "none", "red": 0, "amber": 0, "missing": 0, "claimed": empty, "unclaimed": empty, "tie": None}
						for m in months
					],
				}
			)  # fmt: skip
		result.append({**company, "gstins": gstins})
	return {"months": months, "companies": result}


@frappe.whitelist(methods=["GET"])
def chain(a: str | None = None, b: str | None = None) -> dict:
	"""Bills between group companies with their claim chain; with a and b, only that pair (either way)."""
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
