"""Suppliers' compliance (spec round 2, section 4, area "suppliers"), per supplier GSTIN of the company's bills.

Bills: submitted Purchase Invoices of the company's GSTINs in the register (Unclaimed or Claimed; not Not claimable),
posted from the start period, from a supplier with a GSTIN (class RD B2B or SEZ), not reverse charge, not returns. A
bill's period is its claim period when claimed, else the GSTR-3B period it is posted in.

	A1 red    the supplier's GSTIN was cancelled on or before the bill's invoice date: GSTR-2A's registration_cancel_date
	          (any document of the supplier), else India Compliance's GSTIN master (cancelled_date); the earlier of the
	          two. A GSTIN the master shows Cancelled with no date anywhere is A1 amber (cannot be told). Cancelled after
	          the invoice date: no A1 (the bill was a tax invoice when issued)
	A2 amber  a bill not in the supplier's GSTR-1: no supplier document from GSTR-2A or GSTR-2B linked to it or carrying
	          its supplier GSTIN and bill number (letters and digits only, any case). Judged only when GSTR-2A of the
	          invoice month and the two after it were each downloaded after it was complete (gstr2a.complete_on);
	          otherwise the bill is not known (counted, never fine)
	A3 amber  a supplier period whose GSTR-2A documents (B2B, B2BA, CDNR, CDNRA) say its GSTR-3B is not filed, none saying
	          filed, judged only from a GSTR-2A of that period downloaded after the latest date that GSTR-3B can be due
	          (gstr2a.supplier_3b_due); one item per company GSTIN, supplier GSTIN and period, on its first document
With GSTR-2A off, A2 and A3 are not judged and their counts are None (not known); A1 still reads what is there.
"""

import re

import frappe
from frappe.utils import add_months, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods
from accounts_intelligence.gst.other import SUPPLIERS, gstr2a, heads, heads_text, issue

CLASSES = frozenset({bills.RD_B2B, bills.RD_SEZ})
SUPPLIER_CLASSIFICATIONS = ("B2B", "B2BA", "CDNR", "CDNRA")
SOURCE_ON = "GSTR-2A, GSTR-2B and India Compliance's GSTIN master"
SOURCE_OFF = (
	"GSTR-2B / IMS and India Compliance's GSTIN master only: GSTR-2A is off, so bills missing from suppliers' GSTR-1 "
	"and unfiled GSTR-3B are not known"
)


def _today(today=None):
	return getdate(today) if today else periods.today()


def norm(bill_no) -> str:
	return re.sub(r"[^A-Z0-9]", "", (bill_no or "").upper())


def _bills(gstins) -> dict:
	start = periods.to_date(gst.start_period())
	names = frappe.db.sql_list(
		"""
		select name from `tabPurchase Invoice`
		where company = %(company)s and company_gstin in %(gstins)s and docstatus = 1
			and ai_itc_status in %(statuses)s and ifnull(supplier_gstin, '') != ''
			and ifnull(is_reverse_charge, 0) = 0 and ifnull(is_return, 0) = 0 and ifnull(is_opening, 'No') != 'Yes'
			and posting_date >= %(start)s
		""",
		{"company": gst.site_company(), "gstins": list(gstins), "start": start,
		 "statuses": [gst.STATUS_UNCLAIMED, gst.STATUS_CLAIMED]},
	)  # fmt: skip
	return {n: b for n, b in bills.load("Purchase Invoice", names).items() if b.cls in CLASSES}


def _cancellations(supplier_gstins) -> dict:
	"""{supplier GSTIN: (cancelled on or None, source)} of GSTINs GSTR-2A or the GSTIN master shows cancelled."""
	found = {}
	if not supplier_gstins:
		return found
	for row in frappe.db.sql(
		"""select supplier_gstin, min(registration_cancel_date) as cancelled_on from `tabGST Inward Supply`
		where supplier_gstin in %(gstins)s and registration_cancel_date is not null group by supplier_gstin""",
		{"gstins": list(supplier_gstins)},
		as_dict=True,
	):
		found[row.supplier_gstin] = (getdate(row.cancelled_on), "GSTR-2A")
	for row in frappe.get_all(
		"GSTIN", filters={"name": ["in", list(supplier_gstins)]}, fields=["name", "status", "cancelled_date"]
	):
		known = found.get(row.name)
		if row.cancelled_date and (not known or getdate(row.cancelled_date) < known[0]):
			found[row.name] = (getdate(row.cancelled_date), "India Compliance's GSTIN master")
		elif row.status == "Cancelled" and not known:
			found[row.name] = (None, "India Compliance's GSTIN master")
	return found


def _documents(gstins, supplier_gstins) -> tuple[set, set]:
	"""(bills linked to a supplier document from GSTR-2A or GSTR-2B, {(company GSTIN, supplier GSTIN, bill number)} of
	those documents)."""
	linked, keys = set(), set()
	if not supplier_gstins:
		return linked, keys
	for row in frappe.db.sql(
		"""select company_gstin, supplier_gstin, bill_no, link_doctype, link_name from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and supplier_gstin in %(suppliers)s
			and (is_downloaded_from_2a = 1 or is_downloaded_from_2b = 1)""",
		{"gstins": list(gstins), "suppliers": list(supplier_gstins)},
		as_dict=True,
	):
		if row.link_doctype == "Purchase Invoice" and row.link_name:
			linked.add(row.link_name)
		keys.add((row.company_gstin, row.supplier_gstin, norm(row.bill_no)))
	return linked, keys


def _not_filed(gstins, got) -> tuple[list, list]:
	"""(supplier periods GSTR-2A shows not filed, judged from a late enough download; those that could not be judged)."""
	start = periods.key(gst.start_period())
	found, unknown = [], []
	for row in frappe.db.sql(
		"""
		select company_gstin, supplier_gstin, sup_return_period, max(ifnull(gstr_3b_filled, 0)) as filed,
			count(*) as documents, min(name) as first, max(supplier_name) as supplier_name,
			sum(case when ifnull(link_name, '') != '' then 1 else 0 end) as on_bills,
			sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess
		from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and is_downloaded_from_2a = 1 and classification in %(classes)s
			and ifnull(supplier_gstin, '') != ''
		group by company_gstin, supplier_gstin, sup_return_period
		""",
		{"gstins": list(gstins), "classes": SUPPLIER_CLASSIFICATIONS},
		as_dict=True,
	):
		period = row.sup_return_period
		if row.filed or not periods.is_valid(period) or periods.key(period) < start:
			continue
		if gstr2a.downloaded_after(got, row.company_gstin, period, gstr2a.supplier_3b_due(period)):
			row.downloaded_on = got[(row.company_gstin, period)]
			found.append(row)
		else:
			unknown.append(row)
	return found, unknown


def _period(bill) -> str:
	if bill.ai_itc_status == gst.STATUS_CLAIMED and periods.is_valid(bill.ai_itc_claimed_in):
		return bill.ai_itc_claimed_in
	return periods.return_period(bill.company_gstin, periods.period_of(bill.posting_date))


def work_out(gstins, today=None) -> frappe._dict:
	"""Every bill with its supplier's state, and the supplier periods not filed."""
	today = _today(today)
	gstins = list(gstins)
	on = gstr2a.switched_on()
	result = frappe._dict(on=on, bills=[], not_filed=[], not_judged=[], unknown_periods=0, cancellations={})
	if not gstins:
		return result
	with periods.cached():
		loaded = _bills(gstins)
		got = gstr2a.downloads(gstins) if on else {}
		if on:
			result.not_filed, result.not_judged = _not_filed(gstins, got)
			result.unknown_periods = len(result.not_judged)
		suppliers = {b.supplier_gstin for b in loaded.values()} | {r.supplier_gstin for r in result.not_filed}
		result.cancellations = _cancellations(suppliers)
		linked, keys = _documents(gstins, suppliers) if on else (set(), set())
		for bill in loaded.values():
			bill.invoice_date = periods.invoice_date(bill)
			bill.period = _period(bill)
			cancelled_on, source = result.cancellations.get(bill.supplier_gstin, (None, None))
			bill.cancel_source = source
			bill.cancelled_on = cancelled_on
			bill.a1 = None
			if source and cancelled_on is None:
				bill.a1 = "amber"
			elif cancelled_on and cancelled_on <= bill.invoice_date:
				bill.a1 = "red"
			bill.in_gstr1 = None  # not known
			if on:
				bill.in_gstr1 = bill.name in linked or (bill.company_gstin, bill.supplier_gstin, norm(bill.bill_no)) in keys
				if not bill.in_gstr1 and not _judged_a2(got, bill, today):
					bill.in_gstr1 = None
			bill.old = getdate(add_months(bill.invoice_date, 2)) < today
			result.bills.append(bill)
	result.bills.sort(key=lambda b: (b.supplier_gstin, b.posting_date, b.name))
	return result


def _judged_a2(got, bill, today) -> bool:
	"""GSTR-2A of the invoice month and the two after it, each downloaded after it was complete."""
	month = periods.period_of(bill.invoice_date)
	for i in range(3):
		period = periods.shift(month, i)
		if not gstr2a.downloaded_after(got, bill.company_gstin, period, gstr2a.complete_on(period)):
			return False
	return True


def _section(gstin, period):
	from accounts_intelligence.gst.reversal.rule37 import section

	return section(gstin, period)


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""A1–A3 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	found = work_out(gstins, today)
	out = []
	with periods.cached():
		for bill in found.bills:
			reference = {"reference_doctype": "Purchase Invoice", "reference_name": bill.name, "bill": bill.name,
						 "bill_doctype": "Purchase Invoice", "section": _section(bill.company_gstin, bill.period),
						 "amounts": bill.itc}  # fmt: skip
			who = f"{bill.name} ({bill.supplier_name or bill.supplier}, bill {bill.bill_no or '-'} of " \
				f"{bill.invoice_date.strftime('%d %b %Y')})"  # fmt: skip
			if bill.a1 == "red":
				out.append(issue(
					"A1", bill.company_gstin, bill.period,
					f"{who} is from {bill.supplier_gstin}, whose registration was cancelled on "
					f"{bill.cancelled_on.strftime('%d %b %Y')} ({bill.cancel_source}): a document issued on or after the "
					"cancellation is not a tax invoice, and no credit can be taken on it.",
					"Unclaim it and mark it Not claimable, or get the supplier's revocation / a valid invoice.",
					SUPPLIERS, severity="red", **reference,
				))  # fmt: skip
			elif bill.a1 == "amber":
				out.append(issue(
					"A1", bill.company_gstin, bill.period,
					f"{who} is from {bill.supplier_gstin}, which {bill.cancel_source} shows Cancelled with no date: "
					"whether it was cancelled before the invoice date cannot be told.",
					"Check the GSTIN's registration on the GST portal and set its cancellation date on the GSTIN record.",
					SUPPLIERS, severity="amber", **reference,
				))  # fmt: skip
			if bill.in_gstr1 is False and bill.old:
				out.append(issue(
					"A2", bill.company_gstin, bill.period,
					f"{who} is not in the supplier's GSTR-1: no GSTR-2A or GSTR-2B document of {bill.supplier_gstin} "
					"carries it, two months after its date.",
					"Ask the supplier to report it in GSTR-1 (credit needs it in GSTR-2B, section 16(2)(aa)); check the "
					"bill number if it was reported under another.",
					SUPPLIERS, severity="amber", **reference,
				))  # fmt: skip
		for row in found.not_filed:
			period = periods.return_period(row.company_gstin, row.sup_return_period)
			out.append(issue(
				"A3", row.company_gstin, period,
				f"Supplier {row.supplier_gstin} ({row.supplier_name or '-'}) has not filed GSTR-3B for "
				f"{row.sup_return_period}: GSTR-2A downloaded {getdate(row.downloaded_on).strftime('%d %b %Y')} shows it "
				f"not filed for {row.documents} document{'' if row.documents == 1 else 's'}"
				f"{f' ({row.on_bills} on bills)' if row.on_bills else ''}, tax {heads_text(heads(row))}.",
				"Follow it up with the supplier: credit on its bills is reversed under Rule 37A if it has not filed by "
				"30 September after the year the credit was taken in (Reversals).",
				SUPPLIERS, severity="amber", section=_section(row.company_gstin, period),
				reference_doctype="GST Inward Supply", reference_name=row.first, document=row.first,
				amounts=heads(row),
			))  # fmt: skip
	return out


def view(gstin: str | None = None, today=None) -> dict:
	"""{"gstr2a_on", "source", "rows"}: one row per supplier GSTIN, troubled first; "periods" of a row: the GSTR-3B
	periods of its A1 bills (red or amber), the periods its A1 issues and close step 4 count them in; "bills_by_period":
	{period: how many A1 bills}; "a1_explained": how many of them an explanation covers, "open_by_period": {period: A1
	bills not explained} (what close step 4 counts)."""
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	found = work_out(gstins, today)
	on = found.on
	rows = {}
	# A1 bills an explanation covers (by bill): counted apart, as close step 4 counts only the others
	explained = set(
		frappe.get_all(
			"Accounts Intelligence GST Review",
			filters={"rule": "A1", "status": "Explained", "reference_doctype": "Purchase Invoice",
					 "reference_name": ["in", [b.name for b in found.bills if b.a1] or [""]]},
			pluck="reference_name",
		)
	)  # fmt: skip

	def row_of(supplier_gstin, supplier=None, supplier_name=None):
		if supplier_gstin not in rows:
			cancelled_on = found.cancellations.get(supplier_gstin, (None, None))[0]
			rows[supplier_gstin] = {
				"supplier_gstin": supplier_gstin, "supplier": supplier, "supplier_name": None, "bills": 0, "claimed_tax": 0.0,
				"cancelled_on": str(cancelled_on) if cancelled_on else None, "a1": 0, "a1_unknown": 0, "a1_explained": 0,
				"not_in_gstr1": 0 if on else None, "gstr3b_not_filed": 0 if on else None, "not_known": 0 if on else None,
				"gstr3b_not_known": 0 if on else None,
				"periods": set(), "bills_by_period": {}, "open_by_period": {},
			}  # fmt: skip
		row = rows[supplier_gstin]
		row["supplier"] = row["supplier"] or supplier
		row["supplier_name"] = row["supplier_name"] or supplier_name
		return row

	for bill in found.bills:
		row = row_of(bill.supplier_gstin, bill.supplier, bill.get("supplier_name"))
		row["bills"] += 1
		if bill.ai_itc_status == gst.STATUS_CLAIMED:
			row["claimed_tax"] = round(row["claimed_tax"] + sum(bill.itc.values()), 2)
		row["a1"] += 1 if bill.a1 == "red" else 0  # cancelled on or before the invoice date
		row["a1_unknown"] += 1 if bill.a1 == "amber" else 0  # shown cancelled with no date: cannot be told
		if bill.a1:
			row["periods"].add(bill.period)  # the A1 issue's period: what the close step's link filters by
			row["bills_by_period"][bill.period] = row["bills_by_period"].get(bill.period, 0) + 1
			if bill.name in explained:
				row["a1_explained"] += 1
			else:  # what close step 4 counts for the period
				row["open_by_period"][bill.period] = row["open_by_period"].get(bill.period, 0) + 1
		if on and bill.old:
			if bill.in_gstr1 is False:
				row["not_in_gstr1"] += 1
			elif bill.in_gstr1 is None:
				row["not_known"] += 1
	for period in found.not_filed:
		row_of(period.supplier_gstin, supplier_name=period.supplier_name)["gstr3b_not_filed"] += 1
	for period in found.not_judged:  # GSTR-2A not downloaded late enough to tell: not known, never fine
		row_of(period.supplier_gstin, supplier_name=period.supplier_name)["gstr3b_not_known"] += 1
	# the Supplier's own name where a bill did not carry it
	unnamed = {r["supplier"] for r in rows.values() if r["supplier"] and not r["supplier_name"]}
	names = dict(
		frappe.get_all("Supplier", filters={"name": ["in", list(unnamed)]}, fields=["name", "supplier_name"], as_list=True)
	) if unnamed else {}  # fmt: skip
	for row in rows.values():
		row["supplier_name"] = row["supplier_name"] or names.get(row["supplier"]) or row["supplier"]
	for row in rows.values():
		row["state"] = _state(row, on)
		row["periods"] = sorted(row["periods"], key=periods.key)
	order = {"cancelled": 0, "amber": 1, "unknown": 2, "ok": 3}
	listed = sorted(rows.values(), key=lambda r: (order[r["state"]], -r["claimed_tax"], r["supplier_gstin"]))
	return {"gstr2a_on": on, "source": SOURCE_ON if on else SOURCE_OFF, "rows": listed}


def _state(row, on) -> str:
	if row["a1"]:
		return "cancelled"
	if row["a1_unknown"] or (on and (row["not_in_gstr1"] or row["gstr3b_not_filed"])):
		return "amber"
	if not on or row["not_known"] or row["gstr3b_not_known"]:
		return "unknown"
	return "ok"

