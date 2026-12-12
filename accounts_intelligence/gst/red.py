"""The red list: every break of the claim chain, worked out live from the register and India Compliance's data.

Each item names the rule, the bill or supplier document, the period, the amount per tax head and what to do.
"Earlier" items belong to a period whose GSTR-3B is filed or locked; "current" ones to open periods; both are
always listed, apart. An explained item (Accounts Intelligence GST Review) stays on the list, marked
Explained: it never turns green. Rules apply from the GST start period, except R15 (Section 16(4)), which
applies to every unclaimed bill. R13 and R14 (tie-out) come from the filed-period record.

	R1  claimed bill, document Rejected in IMS (here or on the portal)
	R2  claimed bill, document Pending in IMS
	R3  claimed B2B bill not in GSTR-2B, when that period's GSTR-2B is downloaded
	R4  claimed before the period its document reached GSTR-2B
	R5  document in a filed period's GSTR-2B, bill unclaimed without a defer reason
	R6  GSTR-2B document (ITC available) with no bill
	R7  IMS action changed here and not uploaded (amber while open, red once filed); No Action here is to be
	    decided, not uploaded
Every item carries area "itc" (missing-data items carry "data").
	R8  IMS document still No Action after it reached GSTR-2B (open periods)
	R9  claimed amount differs from GSTR-2B by the tolerance or more in a head
	R10 claimed while GSTR-2B says ITC not available
	R11 supplier credit note accepted with a declared ITC reduction that does not fit the claim
	R12 claimed bill cancelled
	R15 unclaimed bill past its Section 16(4) date (amber in the days before it); amber for a bill posted before the
	    start period, whose claim in a return before it is not known
	R16 bill in a locked period whose ITC Claim Period differs from the register
"""

import calendar
import json

import frappe
from frappe.utils import add_days, cint, flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods

INWARD = "GST Inward Supply"
REVIEW = "Accounts Intelligence GST Review"
HEADS = bills.HEADS
HEAD_LABEL = {"igst": "IGST", "cgst": "CGST", "sgst": "SGST", "cess": "Cess"}
IMS_CLASSES = frozenset({"B2B", "B2BA", "CDNR", "CDNRA"})
CREDIT_NOTE_CLASSES = frozenset({"CDNR", "CDNRA"})
INWARD_FIELDS = [
	"name", "company_gstin", "bill_no", "supplier_gstin", "classification", "doc_type", "link_doctype",
	"link_name", "ims_action", "previous_ims_action", "is_downloaded_from_2b", "is_downloaded_from_ims",
	"return_period_2b", "sup_return_period", "itc_availability", "itc_reduction_required", "declared_igst",
	"declared_cgst", "declared_sgst", "declared_cess", "igst", "cgst", "sgst", "cess",
]  # fmt: skip


class _Context:
	def __init__(self, company, gstins, today):
		self.company = company
		self.gstins = gstins
		self.today = getdate(today) if today else getdate()
		self.latest = periods.latest_open_period(self.today)
		self.start_key = periods.key(gst.start_period())
		self.tolerance = gst.tolerance()
		self.amber_days = cint(frappe.db.get_single_value(gst.SETTINGS, "gst_16_4_amber_days")) or 30
		self.downloaded_2b = {
			(r.gstin, r.return_period)
			for r in frappe.get_all(
				"GSTR Import Log",
				filters={"gstin": ["in", gstins], "return_type": "GSTR2b"},
				fields=["gstin", "return_period"],
			)
		}

	def in_scope(self, period) -> bool:
		return periods.is_valid(period) and periods.key(period) >= self.start_key

	def section(self, gstin, period) -> str:
		if periods.is_valid(period) and (periods.is_filed(gstin, period) or chain.is_locked(gstin, period)):
			return "earlier"
		return "current"


def items(gstin: str | None = None, today=None) -> list[dict]:
	"""Every red and amber item for the site's company (or one of its GSTINs)."""
	if not gst.enabled():
		return []
	company = gst.site_company()
	gstins = gst.return_gstins(gstin)  # R7: an ISD registration claims nothing
	if not company or not gstins:
		return []
	ctx = _Context(company, gstins, today)
	result = []
	with periods.cached():
		for doctype in gst.DOCTYPES:
			result += _claimed(ctx, doctype)
			result += _unclaimed(ctx, doctype)
		result += _documents(ctx)
		result += _periods(ctx)
	reviews = {
		(r.rule, r.reference_doctype, r.reference_name): r.name
		for r in frappe.get_all(
			REVIEW,
			filters={"status": "Explained"},
			fields=["name", "rule", "reference_doctype", "reference_name"],
		)
	}
	for item in result:
		item["review"] = reviews.get((item["code"], item["reference_doctype"], item["reference_name"]))
		item["explained"] = bool(item["review"])
	result.sort(
		key=lambda i: (
			i["section"] != "earlier",
			i["code"],
			periods.key(i["period"] or "000000"),
			i["reference_name"],
		)
	)
	return result


def summary(found: list[dict]) -> dict:
	"""{code: {section: {"count", "explained", "red", "amber", "igst", "cgst", "sgst", "cess", "gross"}}}.

	The heads are netted (signs kept); "gross" sums their absolute values per head, so gaps of opposite sign
	in one rule do not hide each other."""
	result = {}
	for item in found:
		bucket = result.setdefault(item["code"], {}).setdefault(
			item["section"],
			{
				"count": 0, "explained": 0, "red": 0, "amber": 0, **dict.fromkeys(HEADS, 0),
				"gross": dict.fromkeys(HEADS, 0),
			},
		)  # fmt: skip
		bucket["count"] += 1
		bucket["explained"] += 1 if item["explained"] else 0
		bucket[item["severity"]] += 1
		for head in HEADS:
			amount = flt(item["amounts"].get(head))
			bucket[head] = flt(bucket[head] + amount, 2)
			bucket["gross"][head] = flt(bucket["gross"][head] + abs(amount), 2)
	return result


def _item(ctx, code, gstin, period, reference_doctype, reference_name, message, action, *, bill=None, bill_doctype=None,
		  document=None, amounts=None, severity="red", section=None):  # fmt: skip
	return {
		"code": code,
		"area": "itc",
		"severity": severity,
		"section": section or ctx.section(gstin, period),
		"gstin": gstin,
		"period": period,
		"reference_doctype": reference_doctype,
		"reference_name": reference_name,
		"bill": bill,
		"bill_doctype": bill_doctype
		or (reference_doctype if bill and reference_doctype in gst.DOCTYPES else None),
		"document": document,
		"amounts": {h: flt((amounts or {}).get(h), 2) for h in HEADS},
		"message": message,
		"action": action,
		"explained": False,
		"review": None,
	}


def _bills(ctx, doctype, status, docstatus):
	names = frappe.get_all(
		doctype,
		filters={
			"company": ctx.company,
			"company_gstin": ["in", ctx.gstins],
			"ai_itc_status": status,
			"docstatus": ["in", docstatus],
		},
		pluck="name",
	)
	return bills.load(doctype, names), chain.inward_for(doctype, names)


CREDIT_NOTES = ("Credit Note", "ISD Credit Note")


def signed(doc) -> dict:
	"""A supplier document's tax per head with our sign: India Compliance keeps credit notes positive."""
	sign = -1 if doc.get("doc_type") in CREDIT_NOTES else 1
	return {h: flt(sign * flt(doc.get(h)), 2) for h in HEADS}


def _doc(inward):
	return inward.get("bill_no") or inward.get("name")


def _claimed(ctx, doctype) -> list[dict]:
	rows, inward = _bills(ctx, doctype, gst.STATUS_CLAIMED, [1, 2])
	out = []
	for name, row in rows.items():
		period, gstin = row.ai_itc_claimed_in, row.company_gstin
		if not ctx.in_scope(period):
			continue

		def add(code, message, action, **kw):
			out.append(
				_item(
					ctx, code, gstin, period, doctype, name, message, action, bill=name, amounts=row.itc, **kw
				)
			)

		if row.docstatus == 2:
			add(
				"R12",
				f"{name} is claimed in {period} but cancelled.",
				"Reverse its ITC in GSTR-3B (Table 4B).",
			)
			continue
		if chain.is_locked(gstin, period) and row.itc_claim_period != period:
			add(
				"R16",
				f"{name} is claimed in {period} (locked) but its ITC Claim Period is {row.itc_claim_period or 'empty'}.",
				f"Set ITC Claim Period on {name} back to {period}.",
			)
		doc = inward.get(name)
		if doc:
			states = {doc.ims_action, doc.previous_ims_action}
			for code, state in (("R1", "Rejected"), ("R2", "Pending")):
				if state in states:
					add(
						code,
						f"{name} is claimed in {period} but its supplier document {_doc(doc)} is {state} in IMS.",
						f"Accept {_doc(doc)} in IMS and upload, or reverse the ITC of {name}.",
						document=doc.name,
					)
			if doc.itc_availability == "No":
				add(
					"R10",
					f"{name} is claimed in {period} but GSTR-2B says ITC is not available for {_doc(doc)}.",
					f"Reverse the ITC of {name}.",
					document=doc.name,
				)
		in_2b = doc and doc.is_downloaded_from_2b and doc.return_period_2b
		if in_2b:
			reached = periods.return_period(gstin, doc.return_period_2b)
			if periods.key(reached) > periods.key(period):
				add(
					"R4",
					f"{name} is claimed in {period} but {_doc(doc)} is in GSTR-2B of {doc.return_period_2b}: "
					f"GSTR-3B {reached} may claim it again.",
					f"Leave {_doc(doc)} out of GSTR-3B {reached} (or reverse it in 4B).",
					document=doc.name,
				)
			# GSTR-2B shows the supplier's whole tax: compare it with the bill's whole tax, ineligible items too
			portal = signed(doc)
			diffs = [h for h in HEADS if abs(flt(row.tax.get(h)) - portal[h]) >= ctx.tolerance]
			if diffs:
				text = ", ".join(
					f"{HEAD_LABEL[h]} books {gst.money(flt(row.tax.get(h)))} vs GSTR-2B {gst.money(portal[h])}"
					for h in diffs
				)
				add(
					"R9",
					f"{name} claimed amount differs from GSTR-2B: {text}.",
					f"Correct {name} or ask the supplier to amend {_doc(doc)}.",
					document=doc.name,
				)
		elif row.cls == bills.RD_B2B and (gstin, period) in ctx.downloaded_2b:
			add(
				"R3",
				f"{name} is claimed in {period} but its supplier document is in no downloaded GSTR-2B.",
				f"Match {name} to its GSTR-2B document, or reverse its ITC.",
				document=doc.name if doc else None,
			)
	return out


def _unclaimed(ctx, doctype) -> list[dict]:
	rows, inward = _bills(ctx, doctype, gst.STATUS_UNCLAIMED, [1])
	out = []
	for name, row in rows.items():
		if not bills.is_controlled(doctype, row):
			continue
		gstin = row.company_gstin
		current = row.itc_claim_period
		if periods.is_valid(current) and ctx.in_scope(current) and chain.is_locked(gstin, current):
			out.append(
				_item(
					ctx, "R16", gstin, current, doctype, name,
					f"{name} is unclaimed but its ITC Claim Period is {current} (locked).",
					f"Set ITC Claim Period on {name} back to Deferred.", bill=name, amounts=row.itc,
				)
			)  # fmt: skip
		doc = inward.get(name)
		if doc and doc.is_downloaded_from_2b and doc.return_period_2b and doc.itc_availability != "No":
			reached = periods.return_period(gstin, doc.return_period_2b)
			reason = row.ai_itc_defer_reason if row.ai_itc_defer_reason != gst.AWAITING_PORTAL else None
			if ctx.in_scope(reached) and periods.is_filed(gstin, reached) and not reason:
				out.append(
					_item(
						ctx, "R5", gstin, reached, doctype, name,
						f"{_doc(doc)} is in GSTR-2B of {doc.return_period_2b} (GSTR-3B filed) but {name} is unclaimed "
						"and has no defer reason.",
						f"Claim {name}, or give a defer reason.", bill=name, document=doc.name, amounts=row.itc,
					)
				)  # fmt: skip
		if not row.is_return:
			out += _section_16_4(ctx, doctype, name, row)
	return out


def _section_16_4(ctx, doctype, name, row) -> list[dict]:
	invoice_date = periods.invoice_date(row)
	deadline = periods.deadline_16_4(invoice_date)
	last = periods.last_claim_period_16_4(invoice_date)
	when = deadline.strftime("%d %b %Y")
	past = ctx.today > deadline
	if not past and ctx.today < add_days(deadline, -ctx.amber_days):
		return []
	# R15 judges every unclaimed bill; the Claims page (and the Overview's tiles) lists those posted from the start period
	before_start = periods.key(periods.period_of(row.posting_date)) < ctx.start_key
	if before_start:
		# Round 3, R0: Unclaimed because India Compliance's ITC Claim Period was Deferred at the opening; the app kept no
		# register before the start period, so whether a return before it claimed the bill is not known: never "lost".
		start = gst.start_period()
		severity = "amber"
		message = (
			f"{name} was posted before the GST start period and India Compliance shows its ITC deferred: whether it was "
			f"claimed in a return before {calendar.month_abbr[int(start[:2])]} {start[2:]} is not known. "
		)
		if past:
			message += f"Its Section 16(4) limit was {when}."
			action = "Confirm it was claimed (explain this issue with the return), or record it as lost."
		else:
			message += f"Its Section 16(4) limit is {when} (GSTR-3B {last} at the latest)."
			action = f"Confirm it was claimed (explain this issue with the return), or claim it in GSTR-3B {last} filed by {when}."
	elif past:
		severity = "red"
		message = f"{name} is unclaimed and past its Section 16(4) limit ({when}): its ITC is lost."
		# never a claim deadline in the past: the claim cannot be made any more
		action = (
			f"Mark {name} not claimable (Section 16(4) passed) by explaining this issue, or record why its ITC is not "
			"lost."
		)
	else:
		severity = "amber"
		message = f"{name} is unclaimed; its Section 16(4) limit is {when} (GSTR-3B {last} at the latest)."
		action = f"Claim {name} in GSTR-3B {last} filed by {when}, or record why not."
	item = _item(
		ctx, "R15", row.company_gstin, last, doctype, name, message, action, bill=name, amounts=row.itc,
		severity=severity,
	)  # fmt: skip
	item["before_start"] = before_start
	return [item]


def _documents(ctx) -> list[dict]:
	rows = frappe.get_all(INWARD, filters={"company_gstin": ["in", ctx.gstins]}, fields=INWARD_FIELDS)
	credit_links = [
		r.link_name
		for r in rows
		if r.classification in CREDIT_NOTE_CLASSES and r.link_doctype == "Purchase Invoice" and r.link_name
	]
	originals = _credit_note_originals(credit_links)
	out = []
	for doc in rows:
		gstin = doc.company_gstin
		in_2b = doc.is_downloaded_from_2b and doc.return_period_2b
		period_2b = periods.return_period(gstin, doc.return_period_2b) if in_2b else None
		amounts = signed(doc)

		def add(code, period, message, action, **kw):
			out.append(_item(ctx, code, gstin, period, INWARD, doc.name, message, action, document=doc.name,
							 bill=doc.link_name or None, bill_doctype=doc.link_doctype or None, amounts=amounts, **kw))  # fmt: skip

		if in_2b and doc.itc_availability != "No" and not doc.link_name and ctx.in_scope(period_2b):
			add(
				"R6",
				period_2b,
				f"{_doc(doc)} from {doc.supplier_gstin} is in GSTR-2B of {doc.return_period_2b} with no bill.",
				f"Book or match the bill for {_doc(doc)}, or keep it out of GSTR-3B {period_2b}.",
			)
		if doc.previous_ims_action and doc.ims_action != doc.previous_ims_action:
			period = period_2b or (
				periods.return_period(gstin, doc.sup_return_period)
				if periods.is_valid(doc.sup_return_period)
				else ctx.latest
			)
			if ctx.in_scope(period):
				filed = periods.is_filed(gstin, period)
				# No Action here is not a decision: uploading it only resets the portal's (KGO report).
				action = (
					f"Decide {_doc(doc)} in IMS: accept it if the bill is right, reject it if not. Uploading No "
					"Action does not settle it."
					if doc.ims_action == "No Action"
					else f"Upload IMS actions for {gstin}."
				)
				add(
					"R7",
					period,
					f"IMS action on {_doc(doc)} is {doc.ims_action} here but {doc.previous_ims_action} on the portal.",
					action,
					severity="red" if filed else "amber",
				)
		if (
			doc.classification in IMS_CLASSES
			and in_2b
			and doc.ims_action == "No Action"
			and ctx.in_scope(period_2b)
			and ctx.section(gstin, period_2b) == "current"
		):
			add(
				"R8",
				period_2b,
				f"{_doc(doc)} is still No Action in IMS after reaching GSTR-2B of {doc.return_period_2b}.",
				f"Accept, reject or keep pending {_doc(doc)} in IMS.",
			)
		if (
			doc.classification in CREDIT_NOTE_CLASSES
			and doc.doc_type == "Credit Note"
			and doc.ims_action == "Accepted"
		):
			period = period_2b or (
				periods.return_period(gstin, doc.sup_return_period)
				if periods.is_valid(doc.sup_return_period)
				else ctx.latest
			)
			if ctx.in_scope(period):
				out += _credit_note(ctx, doc, period, originals, add)
	return out


def _periods(ctx) -> list[dict]:
	"""R13 (tie-out gap; of a reopened period too, round 3 R8) and R14 (books changed after the period locked) from the
	filed-period records."""
	out = []
	for doc in frappe.get_all(
		"Accounts Intelligence GST Period",
		filters={"gstin": ["in", ctx.gstins]},
		fields=["name", "gstin", "period", "status", "locked", "difference", "drift"],
	):
		if not ctx.in_scope(doc.period):
			continue
		reopened_gap = (
			doc.status == "Reopened"
			and doc.difference
			and any(abs(flt(v)) >= ctx.tolerance for v in json.loads(doc.difference).values())
		)
		if (doc.status in ("Gap", "Explained") and doc.difference) or reopened_gap:
			diff = json.loads(doc.difference)
			out.append(
				_item(
					ctx, "R13", doc.gstin, doc.period, "Accounts Intelligence GST Period", doc.name,
					f"GSTR-3B {doc.period} of {doc.gstin}: net ITC (4C) filed differs from the register by "
					+ ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(diff.get(h)))}" for h in HEADS if flt(diff.get(h))) + ".",
					"Correct the register to what was filed (claim or unclaim), or explain the gap.",
					amounts=diff, section="earlier",
				)
			)  # fmt: skip
		if doc.locked and doc.drift:
			drift = json.loads(doc.drift)
			out.append(
				_item(
					ctx, "R14", doc.gstin, doc.period, "Accounts Intelligence GST Period", doc.name,
					f"GSTR-3B {doc.period} of {doc.gstin} is locked but the books changed since: "
					+ ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(drift.get(h)))}" for h in HEADS if flt(drift.get(h))) + ".",
					"Find the back-dated entry (reversal journal or cancelled claimed bill) and report it in the next GSTR-3B.",
					amounts=drift, section="earlier",
				)
			)  # fmt: skip
	return out


def _credit_note_originals(return_names) -> dict[str, str | None]:
	"""{return bill: status of the bill it is against} for our debit notes linked to supplier credit notes."""
	if not return_names:
		return {}
	returns = frappe.get_all(
		"Purchase Invoice",
		filters={"name": ["in", return_names], "is_return": 1},
		fields=["name", "return_against"],
	)
	against = [r.return_against for r in returns if r.return_against]
	status = dict(
		frappe.get_all(
			"Purchase Invoice",
			filters={"name": ["in", against or [""]]},
			fields=["name", "ai_itc_status"],
			as_list=True,
		)
	)
	return {r.name: status.get(r.return_against) for r in returns if r.return_against}


def _credit_note(ctx, doc, period, originals, add) -> list:
	if doc.link_name not in originals:
		add(
			"R11",
			period,
			f"Credit note {_doc(doc)} is accepted with an ITC reduction that cannot be worked out: it is not matched "
			"to a debit note against the original bill.",
			"Match it, or explain the declared reduction with a note.",
		)
		return []
	claimed = originals[doc.link_name] == gst.STATUS_CLAIMED
	expected = {h: abs(flt(doc.get(h))) if claimed else 0 for h in HEADS}
	# without the supplier's reduction flag nothing was declared
	declared = {h: flt(doc.get(f"declared_{h}")) if doc.itc_reduction_required else 0.0 for h in HEADS}
	diffs = [h for h in HEADS if abs(declared[h] - expected[h]) >= ctx.tolerance]
	if diffs:
		text = ", ".join(
			f"{HEAD_LABEL[h]} declared {gst.money(declared[h])}, should be {gst.money(expected[h])}" for h in diffs
		)
		add(
			"R11",
			period,
			f"Credit note {_doc(doc)}: {text} (the original bill is {'claimed' if claimed else 'not claimed'}).",
			f"Correct the declared ITC reduction of {_doc(doc)} in IMS and upload.",
		)
	return []
