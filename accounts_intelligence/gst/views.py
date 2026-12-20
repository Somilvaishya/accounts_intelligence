"""What the GST pages show (spec section 12), worked out live. The endpoints in api.py check roles and call
these. Nothing here writes.

Tabs: Claimed (claimed in a period of the range), Unclaimed (bills that can carry ITC, posted in the range;
each with the period it is ready for, or the step it is stuck at and why), Not claimable (no ITC: URD,
composition, PoS-restricted), Portal only (supplier documents in GSTR-2B or IMS with no bill).
"""

import re

import frappe
from frappe.utils import cint, flt, get_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, missing, periods, red

HEADS = bills.HEADS
STEP = re.compile(r"^Step (\d)")
TABS = ("Claimed", "Unclaimed", "Not claimable", "Portal only")
# Bills whose chain needs a supplier document: B2B (IMS / GSTR-2B), and the classes GSTR-2B alone carries (imports, ISD).
NEEDS_DOCUMENT = frozenset({bills.RD_B2B}) | chain.TWO_B_CLASSES


def no_document(row) -> bool:
	"""The one test of "a bill with no supplier document" (close step 4 counts it, Claims filters by it: nodoc=1): a
	bill whose chain needs a supplier document and has none linked."""
	return row["doctype"] != "GST Inward Supply" and not row["document"] and row["cls"] in NEEDS_DOCUMENT


def _state(gstin: str) -> str:
	from india_compliance.gst_india.utils import get_state

	return get_state(gstin[:2]) or gstin[:2]


def _range(from_period, to_period):
	start = from_period if periods.is_valid(from_period) else gst.start_period()
	end = to_period if periods.is_valid(to_period) else periods.latest_open_period()
	return periods.key(start), periods.key(end)


def _gstins(gstin=None) -> list[str]:
	if not gst.enabled():
		return []
	own = gst.company_gstins(gst.site_company())
	return [gstin] if gstin in own else own


SETTINGS_ROUTE = "/app/accounts-intelligence-settings"


def boot() -> dict:
	"""What the pages need before anything else: mode, company, GSTINs, periods and what the user may do."""
	from accounts_intelligence import roles
	from accounts_intelligence.gst import codes, gstins
	from accounts_intelligence.gst.api import ACT_ROLES, EXPLAIN_ROLES

	settings = frappe.get_cached_doc(gst.SETTINGS)
	user_roles = set(frappe.get_roles())
	# A site without GST control (the group server may not even have India Compliance) answers without
	# touching anything of India Compliance's.
	enabled = gst.enabled()
	company = gst.site_company() if enabled else None
	places = gstins.state_labels(company) if enabled else {}
	return {
		"enabled": enabled,
		"mode": settings.mode or "",
		"company": company,
		# isd (round 3, R7): an input service distributor registration: no GSTR-1 / GSTR-3B, claims or GSTR-2B;
		# location: only what tells two GSTINs of one state apart (gstins.state_labels); the state names the rest
		"gstins": [{"gstin": g, "state": _state(g), "isd": gst.is_isd(g), "location": places.get(g)}
				   for g in gst.company_gstins(company)]  # fmt: skip
		if enabled
		else [],
		"start_period": gst.start_period() if enabled else None,
		"latest_period": periods.latest_open_period(),
		"can_explain": bool(user_roles & set(EXPLAIN_ROLES)) or frappe.session.user == "Administrator",
		"can_act": bool(user_roles & set(ACT_ROLES)) or frappe.session.user == "Administrator",
		# who may write Accounts Intelligence Settings (System Manager, Accounts Intelligence Manager): mapping the GST
		# account roles (account_roles.apply_suggestion) needs it
		"can_edit_settings": bool(frappe.has_permission(gst.SETTINGS, "write")),
		"server_url": roles.dashboard_url() if settings.mode == "Client" else None,
		"pull_enabled": bool(cint(settings.gst_pull_enabled)),
		# round 3: the same flag under the contract's name, every issue code's title, and where pulls are turned on
		"pulls_enabled": bool(cint(settings.gst_pull_enabled)),
		"codes": dict(codes.TITLES),
		# no PAN on the Company record: no GSTIN is the company's until it is set (company_gstins)
		"pan_missing": bool(enabled and not gst.company_pan(company)),
		"settings_route": SETTINGS_ROUTE,
	}


def _bill_row(doctype, row, doc) -> dict:
	result = {
		"doctype": doctype,
		"name": row.name,
		"bill_no": row.get("bill_no") or row.get("bill_of_entry_no") or row.name,
		"bill_date": str(row.get("bill_date") or row.get("bill_of_entry_date") or row.posting_date),
		"posting_date": str(row.posting_date),
		"supplier": row.get("supplier"),
		"supplier_name": row.get("supplier_name") or row.get("supplier"),
		"supplier_gstin": row.get("supplier_gstin") or row.get("party_gstin"),
		"gstin": row.company_gstin,
		"cls": row.cls,
		"row_3b": row.row_3b,
		"status": row.ai_itc_status or "",
		"claimed_in": row.ai_itc_claimed_in,
		"source": row.ai_itc_claim_source,
		"ic_period": row.itc_claim_period,
		"defer_reason": row.ai_itc_defer_reason,
		"defer_note": row.ai_itc_defer_note,
		"is_return": cint(row.get("is_return")),
		"document": doc.name if doc else None,
		"ims_action": doc.ims_action if doc else None,
		"portal_action": doc.previous_ims_action if doc else None,
		"period_2b": doc.return_period_2b if doc and doc.is_downloaded_from_2b else None,
		"itc_availability": doc.itc_availability if doc else None,
		"step": None,
		"why": None,
		"ready_for": None,
		"ready_kind": None,
		"late_period": None,
		"late_ok": False,
		"late_why": None,
	}
	result.update({h: flt(row.itc.get(h), 2) for h in HEADS})
	result["taxable"] = flt(row.get("taxable"), 2)
	result["no_document"] = no_document(result)
	return result


def target_period(row, doc) -> str:
	"""The first period the bill can be claimed in without a defer reason (or this month)."""
	return chain.earliest_period(row, doc)


def _readiness(doctype, row, doc, result):
	"""Fill ready_for, or the step the bill is stuck at and why (after _late). A bill whose earliest period's
	GSTR-3B is filed or locked was missed there: it is missed (ready_kind "filed", ready_for that period) when its
	late claim passes, and stuck with the late claim's reason when it does not."""
	gstin = row.company_gstin
	latest = periods.return_period(gstin, periods.latest_open_period())
	target = target_period(row, doc)
	first_reason = None
	if periods.key(target) <= periods.key(latest) and (
		periods.is_filed(gstin, target) or chain.is_locked(gstin, target)
	):
		if result["late_ok"]:
			result["ready_for"], result["ready_kind"] = target, "filed"
			return
		first_reason = result["late_why"]
	else:
		for period in dict.fromkeys(p for p in (target, latest) if periods.key(p) <= periods.key(latest)):
			reason = chain.claim_refusal(doctype, row, doc, period)
			if reason is None:
				result["ready_for"] = period
				result["ready_kind"] = "filed" if periods.is_filed(gstin, period) else "open"
				return
			first_reason = first_reason or reason
	if first_reason:
		match = STEP.match(first_reason)
		result["step"] = int(match.group(1)) if match else None
		result["why"] = first_reason


def _late(doctype, row, doc, result):
	"""Whether the bill can be claimed late, as a bill missed in an earlier return, in the first open return
	after the filed ones (chain.late_period), and why not. Runs before _readiness, which reads it."""
	period = chain.late_period(row, doc)
	reason = chain.late_refusal(doctype, row, doc, period)
	result.update({"late_period": period, "late_ok": reason is None, "late_why": reason})


def _rows_for(doctype, status, gstins, start, end, docstatus=(1,)):
	names = frappe.get_all(
		doctype,
		filters={
			"company": gst.site_company(),
			"company_gstin": ["in", gstins],
			"ai_itc_status": status,
			"docstatus": ["in", list(docstatus)],
		},
		pluck="name",
	)
	return bills.load(doctype, names), chain.inward_for(doctype, names)


def claims(tab: str, gstin=None, from_period=None, to_period=None) -> dict:
	"""Rows of one tab and their totals."""
	if tab not in TABS:
		frappe.throw(f"{tab} is not a tab")
	gstins = _gstins(gstin)
	start, end = _range(from_period, to_period)
	inside = lambda p: periods.is_valid(p) and start <= periods.key(p) <= end  # noqa: E731
	rows = []
	with periods.cached():
		if tab == "Portal only":
			rows = _portal_only(gstins, inside)
		else:
			status = {"Claimed": gst.STATUS_CLAIMED, "Unclaimed": gst.STATUS_UNCLAIMED}.get(
				tab, gst.STATUS_NOT_CLAIMABLE
			)
			for doctype in gst.DOCTYPES:
				found, inward = _rows_for(doctype, status, gstins, start, end)
				for name, row in found.items():
					period = (
						row.ai_itc_claimed_in if tab == "Claimed" else periods.period_of(row.posting_date)
					)
					if not inside(period):
						continue
					if tab == "Unclaimed" and not bills.is_controlled(doctype, row):
						continue
					result = _bill_row(doctype, row, inward.get(name))
					if tab == "Unclaimed":
						_late(doctype, row, inward.get(name), result)
						_readiness(doctype, row, inward.get(name), result)
					rows.append(result)
	rows.sort(
		key=lambda r: (
			r["gstin"],
			(r["posting_date"] if r["doctype"] != "GST Inward Supply" else r["bill_date"]) or "",
			r["name"],
		)
	)
	totals = {"count": len(rows), **{h: flt(sum(r[h] for r in rows), 2) for h in HEADS}}
	return {"rows": rows, "totals": totals}


def _portal_only(gstins, inside) -> list[dict]:
	result = []
	for doc in frappe.get_all(
		"GST Inward Supply",
		filters={"company_gstin": ["in", gstins], "link_name": ["in", ["", None]]},
		fields=[
			"name", "bill_no", "bill_date", "supplier_name", "supplier_gstin", "company_gstin", "classification",
			"return_period_2b", "sup_return_period", "is_downloaded_from_2b", "is_downloaded_from_ims", "doc_type",
			"ims_action", "previous_ims_action", "itc_availability", "igst", "cgst", "sgst", "cess",
		],
	):  # fmt: skip
		period = doc.return_period_2b if doc.is_downloaded_from_2b else doc.sup_return_period
		if not (doc.is_downloaded_from_2b or doc.is_downloaded_from_ims) or not inside(period):
			continue
		result.append(
			{
				"doctype": "GST Inward Supply", "name": doc.name, "bill_no": doc.bill_no, "bill_date": str(doc.bill_date) if doc.bill_date else None,
				"posting_date": None, "supplier": doc.supplier_name,
				"supplier_name": doc.supplier_name, "supplier_gstin": doc.supplier_gstin,
				"gstin": doc.company_gstin, "cls": doc.classification, "row_3b": None, "status": "Portal only",
				"claimed_in": None, "source": None, "ic_period": None, "defer_reason": None, "defer_note": None,
				"is_return": 0, "document": doc.name, "ims_action": doc.ims_action,
				"portal_action": doc.previous_ims_action,
				"period_2b": doc.return_period_2b if doc.is_downloaded_from_2b else None,
				"itc_availability": doc.itc_availability, "step": None, "why": None, "ready_for": None,
				"ready_kind": None, "late_period": None, "late_ok": False, "late_why": None, "no_document": False,
				# not in IMS (GSTR-2B only: imports, ISD and the like): close step 4 links these with notims=1
				"in_ims": bool(doc.is_downloaded_from_ims),
				**red.signed(doc),
			}
		)  # fmt: skip
	return result


def _tile(rows) -> dict:
	return {"count": len(rows), **{h: flt(sum(r[h] for r in rows), 2) for h in HEADS}}


def overview(gstin=None, from_period=None, to_period=None) -> dict:
	"""Tiles per GSTIN and overall: Claimed, Ready (for an open period), Missed (in a filed or locked return,
	claimable late), Unclaimed (stuck), Not claimable, Portal only; red, amber and explained counts of every area's
	issues but missing data (the Issues page's), and missing-data counts; GSTINs of another PAN (setup, D8: counted
	nowhere else). Each GSTIN's tabs and issues are the ones its close steps and next actions read (gst/cache.py)."""
	from accounts_intelligence.gst import cache, pull

	gstins = _gstins(gstin)
	tabs = {tab: cache.claims_of(tab, gstins, from_period, to_period) for tab in TABS}
	found = cache.issues_of(gstins)
	status = {s.name: s for s in frappe.get_all("Accounts Intelligence GSTIN Status", fields=["*"])}

	def tiles(rows_of):
		unclaimed = rows_of("Unclaimed")
		return {
			"claimed": _tile(rows_of("Claimed")),
			# ready + missed + unclaimed = the Unclaimed tab
			"ready": _tile([r for r in unclaimed if r["ready_kind"] == "open"]),
			"missed": _tile([r for r in unclaimed if r["ready_kind"] == "filed"]),
			"unclaimed": _tile([r for r in unclaimed if not r["ready_for"]]),
			"not_claimable": _tile(rows_of("Not claimable")),
			"portal_only": _tile(rows_of("Portal only")),
		}

	def red_counts(items):
		return {
			"current": sum(
				1
				for i in items
				if i["section"] == "current" and not i["explained"] and i["severity"] == "red"
			),
			"earlier": sum(
				1
				for i in items
				if i["section"] == "earlier" and not i["explained"] and i["severity"] == "red"
			),
			"amber": sum(1 for i in items if i["severity"] == "amber" and not i["explained"]),
			"explained": sum(1 for i in items if i["explained"]),
		}

	reds = {g: [i for i in found[g] if i["area"] != "data"] for g in gstins}
	downloads = last_downloads(gstins)
	gaps = {g: [i for i in found[g] if i["area"] == "data" and i["code"] != "D8"] for g in gstins}
	result = []
	for g in gstins:
		s = status.get(g) or {}
		result.append(
			{
				"gstin": g,
				"state": _state(g),
				"tiles": tiles(lambda tab, g=g: tabs[tab][g]["rows"]),
				"red": red_counts(reds[g]),
				"missing": len(gaps[g]),
				"session_valid": pull.session_valid(g),
				"last_pull": str(s.get("last_pull") or "") or None,
				"last_pull_result": s.get("last_pull_result"),
				"last_ims_received": str(s.get("last_ims_received") or "") or None,
				"last_download": downloads.get(g),
			}
		)
	every = lambda what: [x for g in gstins for x in what[g]]  # noqa: E731
	return {
		"gstins": result,
		"overall": {
			"tiles": tiles(lambda tab: [r for g in gstins for r in tabs[tab][g]["rows"]]),
			"red": red_counts(every(reds)),
			"missing": len(every(gaps)),
		},
		"missing": every(gaps),
		# Addresses carrying a GSTIN of another PAN (setup warning D8): the addresses to fix, never that GSTIN (owner,
		# 2026-12-12: only GSTINs of the company's PAN are shown).
		"setup": [{"addresses": row["addresses"]} for row in gst.foreign_gstins(gst.site_company())]
		if gst.enabled()
		else [],
	}


def bill(doctype: str, name: str) -> dict:
	"""The bill drawer: its register state, steps against its target period, document and history."""
	if doctype not in gst.DOCTYPES:
		frappe.throw(f"{doctype} is not a bill doctype")
	row = bills.load(doctype, [name]).get(name)
	if not row:
		frappe.throw(f"{doctype} {name} not found")
	doc = chain.inward_for(doctype, [name]).get(name)
	result = _bill_row(doctype, row, doc)
	target = target_period(row, doc)
	result["target_period"] = target
	result["controlled"] = bills.is_controlled(doctype, row)
	result["steps"] = chain.steps(doctype, row, doc, target) if row.cls == bills.RD_B2B else []
	result["refusal"] = (
		chain.claim_refusal(doctype, row, doc, target) if row.ai_itc_status == gst.STATUS_UNCLAIMED else None
	)
	result["document"] = dict(doc) if doc else None
	# What R9 compares: the bill's whole tax (ineligible items too) and GSTR-2B with our sign.
	result["tax"] = row.tax
	result["document_amounts"] = red.signed(doc) if doc else None
	result["log"] = frappe.get_all(
		"Accounts Intelligence GST Log",
		filters={"reference_doctype": doctype, "documents": ["like", f'%"{name}"%']},
		fields=["action", "result", "period", "user", "creation", "message"],
		order_by="creation desc",
		limit=20,
	)
	return result


def ready_names(gstin: str, period: str) -> dict[str, list[str]]:
	"""{doctype: [names]} of the GSTIN's unclaimed bills ready to claim in period (none in a locked one): posted from the
	GST start period on, as the Ready tab and close step 6 list them (round 3, R13: a bill posted before it may have
	been claimed in a return before the start, R0)."""
	result = {}
	if periods.is_valid(period) and chain.is_locked(gstin, period):
		return result
	for row in claims("Unclaimed", gstin=gstin, to_period=period)["rows"]:
		if row["ready_for"] == period:
			result.setdefault(row["doctype"], []).append(row["name"])
	return result


def table4(gstin: str, period: str) -> dict:
	"""GSTR-3B Table 4 from the register for the period, what claiming every ready bill would add, and the
	filed-period record if there is one."""
	from accounts_intelligence.gst import tieout

	books = tieout.books(gstin, period)
	ready = {ty: dict.fromkeys(HEADS, 0.0) for ty in tieout.ROWS_4A}
	for doctype, names in ready_names(gstin, period).items():
		for row in bills.load(doctype, names).values():
			for h in HEADS:
				ready[row.row_3b][h] = flt(ready[row.row_3b][h] + flt(row.itc.get(h)), 2)
	record = frappe.db.get_value(
		"Accounts Intelligence GST Period",
		tieout.name_of(gstin, period),
		["status", "locked", "source", "filed", "difference", "drift", "explanation", "arn"],
		as_dict=True,
	)
	return {"gstin": gstin, "period": period, "books": books, "ready": ready, "record": record}


def periods_list(gstin=None) -> list[dict]:
	return frappe.get_all(
		"Accounts Intelligence GST Period",
		filters={"gstin": ["in", _gstins(gstin)]},
		fields=[
			"name",
			"gstin",
			"period",
			"status",
			"locked",
			"source",
			"difference",
			"drift",
			"explanation",
			"last_checked",
		],
		order_by="gstin, period",
	)


def last_downloads(gstins) -> dict:
	"""{GSTIN: when its portal data (GSTR-2B, GSTR-2A, any GSTR Import Log) was last downloaded, by the pull or by India
	Compliance's own screens}: the pull's own time (last_pull) says nothing of downloads made outside it."""
	if not gstins:
		return {}
	found = {}
	for row in frappe.get_all(
		"GSTR Import Log", filters={"gstin": ["in", list(gstins)]}, fields=["gstin", "last_updated_on", "modified"]
	):
		at = get_datetime(row.last_updated_on or row.modified)
		if row.gstin not in found or at > found[row.gstin]:
			found[row.gstin] = at
	return {g: str(at) for g, at in found.items()}


def _unfiled_3b(gstin, period) -> str:
	"""A GSTR-3B not shown filed whose status is known: "not filed" after its due date (checked since), else "not due"."""
	from accounts_intelligence.gst import due

	return "not filed" if periods.today() > due.gstr3b(gstin, period) else "not due"


def portal(gstin=None) -> list[dict]:
	"""Per GSTIN: session, stamps and a month-by-month matrix of what has arrived."""
	from accounts_intelligence.gst import pull

	gaps = missing.items(gstin)
	result = []
	downloads = last_downloads(_gstins(gstin))
	for g in _gstins(gstin):
		logs = {
			log.return_period: log
			for log in frappe.get_all(
				"GSTR Import Log",
				filters={"gstin": g, "return_type": "GSTR2b"},
				fields=["return_period", "data_not_found", "last_updated_on"],
			)
		}
		returns = {
			r.return_period: r
			for r in frappe.get_all(
				"GST Return Log",
				filters={"gstin": g, "return_type": "GSTR3B"},
				fields=["return_period", "filing_status", "acknowledgement_number"],
			)
		}
		records = {
			r.period: r.status
			for r in frappe.get_all(
				"Accounts Intelligence GST Period", filters={"gstin": g}, fields=["period", "status"]
			)
		}
		months, period = [], gst.start_period()
		latest = periods.latest_open_period()
		with periods.cached():
			while periods.key(period) <= periods.key(latest):
				# GSTR-2B is monthly; GSTR-3B is the return the month is in (a quarterly filer's quarter end)
				filed_in = periods.return_period(g, period)
				log, ret = logs.get(period), returns.get(filed_in)
				codes = sorted({i["code"] for i in gaps if i["gstin"] == g and i["period"] == period})
				unknown = any(
					i["code"] == "D2" and i.get("return_type") == "GSTR-3B" and i["gstin"] == g and i["period"] == filed_in
					for i in gaps
				)
				months.append(
					{
						"period": period,
						"return_period": filed_in,
						"gstr2b": ("no data" if log.data_not_found else "downloaded") if log else ("missing" if "D1" in codes else "not due"),
						"gstr3b": (
							("filed" if ret.acknowledgement_number else "not verified")
							if ret and ret.filing_status == "Filed"
							else ("unknown" if unknown else _unfiled_3b(g, filed_in))
						),
						"figures": records.get(filed_in),
						"missing": codes,
					}
				)  # fmt: skip
				period = periods.shift(period, 1)
		credential = frappe.db.get_value(
			"GST Credential",
			{"gstin": g, "service": "Returns", "parenttype": "GST Settings"},
			"session_expiry",
		)
		status = (
			frappe.db.get_value(
				"Accounts Intelligence GSTIN Status",
				g,
				["last_pull", "last_pull_result", "last_ims_received", "last_ims_upload"],
				as_dict=True,
			)
			or {}
		)
		result.append(
			{
				"gstin": g, "state": _state(g), "session_valid": pull.session_valid(g),
				"session_expiry": str(credential) if credential else None,
				**{k: (str(v) if v else None) for k, v in status.items()},
				"last_download": downloads.get(g),
				"months": months,
				"items": [i for i in gaps if i["gstin"] == g],
			}
		)  # fmt: skip
	return result
