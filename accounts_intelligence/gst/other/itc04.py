"""Goods at job workers and ITC-04 (spec round 2, sections 2.8 and 4 J1–J3; area "jobwork").

Law: section 143 of the CGST Act lets a principal send inputs and capital goods to a job worker without tax under
intimation; inputs must come back (or the goods made from them be received) within one year of being sent out, capital
goods within three years (moulds and dies, jigs and fixtures, and tools excepted; the Commissioner may extend by one
and two years on sufficient cause). Otherwise they are deemed supplied by the principal on the day they were sent out
(section 143(3), (4)), the challan standing as the invoice (rule 45(4)). Rule 45(3), as amended by Notification
35/2021-Central Tax (from 1 October 2021): FORM GST ITC-04 is furnished half-yearly (April–September, October–March)
by a principal whose aggregate turnover in the preceding financial year exceeds ₹5 crore, else annually, within 25
days after the period: 25 October and 25 April.

Movements come from India Compliance's ITC-04 queries (ITC04Query, the same selection its ITC-04 report and JSON use):
	Table 4    goods sent: Stock Entries "Send to Subcontractor" and Subcontracting Receipt returns (goods sent back to
	           the job worker; India Compliance's query gives a return's negative quantity and value, its export makes
	           them positive, as here); one challan line per document and item; capital goods are items marked fixed
	           asset
	Table 5A   goods received: Material Transfer returns and Subcontracting Receipts
A receipt is matched to the challans it references (India Compliance's "Original Document References", Dynamic Link
rows doc_references), item by item, oldest challan first, never beyond what is open: a Material Transfer return by its
items; a Subcontracting Receipt by the goods it receives and by the raw materials it consumed (supplied_items,
consumed_qty: inputs received back as the goods made from them; a receipt that lists what it consumed counts only
those rows, so goods reworked, received as the item sent, are not counted twice). A receipt with no reference is
matched to the open
challans of the same GSTIN, job worker and item sent on or before it, oldest first. A receipt on another GSTIN of the
company never closes a challan: goods are back only to the registration that sent them. Quantities are India
Compliance's (each row's own unit).

Per challan line: limit = the day sent + 1 year (inputs) or + 3 years (capital goods);
	closed    everything back on or before the limit
	overdue   not all back by the limit (goods back later are still a deemed supply on the day sent)
	open      within the limit
	J1 / J2   red when overdue, amber in the last 30 days before the limit (inputs J1, capital goods J2); the tax on
	          the part not back by the limit at the challan line's rates (its taxable value × share). A limit before
	          the start period is listed (overdue) but not judged: that deemed supply fell before the periods under
	          control
ITC-04 periods of each GSTIN from the start period's financial year with movements: half-yearly ("H1 2026-27") when
the preceding year's aggregate turnover band is above ₹5 crore, annual ("2026-27") up to ₹5 crore, half-yearly when the
band is not set (the earlier due date: said in "basis" and in the issue); filed when marked on the period's Accounts
Intelligence GST Return record (return type ITC-04). J3 red: movements, not marked filed, past the due date.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, add_years, flt, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.other import HEADS, JOBWORK, heads_text, issue

RETURN_TYPE = "ITC-04"
DOCTYPE = "Accounts Intelligence GST Return"
AMBER_DAYS = 30
ABOVE_5_CR = frozenset({"5 Cr to 10 Cr", "Above 10 Cr"})
PERIOD = re.compile(r"^(H[12] )?(\d{4})-(\d{2})$")


def _today(today=None):
	return getdate(today) if today else periods.today()


def _query(today):
	from india_compliance.gst_india.utils.itc_04.itc_04_data import ITC04Query

	start = periods.to_date(gst.start_period())
	return ITC04Query({"company": gst.site_company(), "from_date": add_years(start, -3), "to_date": today})


def movements(today=None) -> tuple[list, list]:
	"""(Table 4 rows, Table 5A documents) of the company from three years before the start period to today. Read once
	per day inside periods.once() (the compliance calendar reads them for every GSTIN and every issue)."""
	today = _today(today)
	return periods.remembered(("itc04.movements", today), lambda: _movements(today))


def _movements(today) -> tuple[list, list]:
	query = _query(today)
	sent = query.get_query_table_4_se().run(as_dict=True) + query.get_query_table_4_sr().run(as_dict=True)
	received = {}
	for row in query.get_query_table_5A_se().run(as_dict=True):
		received[("Stock Entry", row.invoice_no)] = (row.company_gstin, getdate(row.posting_date))
	for row in query.get_query_table_5A_sr().run(as_dict=True):
		received[("Subcontracting Receipt", row.original_invoice_no)] = (row.company_gstin, getdate(row.posting_date))
	return sent, [(doctype, name, gstin, on) for (doctype, name), (gstin, on) in received.items()]


def _challans(sent, gstins) -> dict:
	"""{(doctype, name, item): line} of the GSTINs' Table 4 rows (an item twice on one challan is one line)."""
	lines = {}
	for row in sent:
		if row.company_gstin not in gstins:
			continue
		key = (row.invoice_type, row.invoice_no, row.item_code)
		line = lines.get(key)
		if not line:
			capital = row.item_type == "Capital Goods"
			sent_on = getdate(row.posting_date)
			line = lines[key] = frappe._dict(
				doctype=row.invoice_type, name=row.invoice_no, gstin=row.company_gstin, job_worker=row.supplier,
				sent_on=sent_on, item_code=row.item_code, qty_sent=0.0, capital_goods=capital, taxable=0.0,
				rates={"igst": flt(row.igst_rate), "cgst": flt(row.cgst_rate), "sgst": flt(row.sgst_rate)},
				limit_date=add_years(sent_on, 3 if capital else 1), back=0.0, back_in_time=0.0,
			)  # fmt: skip
		# a Subcontracting Receipt return comes negative (India Compliance's ITC-04 export applies abs)
		sign = -1 if row.invoice_type == "Subcontracting Receipt" and flt(row.qty) < 0 else 1
		line.qty_sent = flt(line.qty_sent + sign * flt(row.qty), 6)
		line.taxable = flt(line.taxable + sign * flt(row.taxable_value), 2)
	return lines


def _receipt_lines(documents) -> tuple[dict, dict]:
	"""({(doctype, name): [(item, qty)]}, {(doctype, name): [(challan doctype, challan name)]}) of the receipts."""
	by_type = {}
	for doctype, name, _gstin, _on in documents:
		by_type.setdefault(doctype, []).append(name)
	items, references = {}, {}
	for doctype, names in by_type.items():
		consumed = {}
		if doctype == "Subcontracting Receipt":
			for row in frappe.db.sql(
				"""select parent, rm_item_code, consumed_qty from `tabSubcontracting Receipt Supplied Item`
				where parenttype = 'Subcontracting Receipt' and parent in %s order by idx""",
				(names,),
				as_dict=True,
			):
				consumed.setdefault((doctype, row.parent), []).append(
					(row.rm_item_code, flt(row.consumed_qty))
				)
		items.update(consumed)
		table = "Stock Entry Detail" if doctype == "Stock Entry" else "Subcontracting Receipt Item"
		for row in frappe.db.sql(
			f"select parent, item_code, qty from `tab{table}` where parenttype = %s and parent in %s order by idx",
			(doctype, names),
			as_dict=True,
		):
			if (doctype, row.parent) in consumed:
				continue  # a receipt that lists what it consumed counts those rows only
			items.setdefault((doctype, row.parent), []).append((row.item_code, flt(row.qty)))
		for row in frappe.db.sql(
			"""select parent, link_doctype, link_name from `tabDynamic Link`
			where parenttype = %s and parentfield = 'doc_references' and parent in %s order by idx""",
			(doctype, names),
			as_dict=True,
		):
			found = references.setdefault((doctype, row.parent), [])
			if (row.link_doctype, row.link_name) not in found:
				found.append((row.link_doctype, row.link_name))
	return items, references


def _suppliers(documents) -> dict:
	"""{(doctype, name): job worker} of the receipts."""
	found = {}
	for doctype in {d[0] for d in documents}:
		names = [d[1] for d in documents if d[0] == doctype]
		for row in frappe.get_all(doctype, filters={"name": ["in", names]}, fields=["name", "supplier"]):
			found[(doctype, row.name)] = row.supplier
	return found


def match(lines: dict, documents) -> None:
	"""Allocate every receipt's quantities to the challan lines (oldest receipt first)."""
	items, references = _receipt_lines(documents)
	workers = _suppliers(documents)
	by_item = {}
	for line in lines.values():
		by_item.setdefault((line.gstin, line.item_code), []).append(line)
	for group in by_item.values():
		group.sort(key=lambda line: (line.sent_on, line.name))
	for doctype, name, gstin, on in sorted(documents, key=lambda d: (d[3], d[1])):
		refs = set(references.get((doctype, name)) or [])
		for item, qty in items.get((doctype, name)) or []:
			candidates = [
				line for line in by_item.get((gstin, item)) or []
				if ((line.doctype, line.name) in refs if refs else
					line.job_worker == workers.get((doctype, name)) and line.sent_on <= on)
			]  # fmt: skip
			for line in candidates:
				if qty <= 0:
					break
				take = min(qty, flt(line.qty_sent - line.back, 6))
				if take <= 0:
					continue
				line.back = flt(line.back + take, 6)
				if on <= line.limit_date:
					line.back_in_time = flt(line.back_in_time + take, 6)
				qty = flt(qty - take, 6)


# ── ITC-04 periods ──────────────────────────────────────────────────────────


def frequency(gstin: str, fy: int) -> tuple[bool, str]:
	"""(half-yearly, basis) of the GSTIN's ITC-04 for the financial year starting in fy."""
	from accounts_intelligence.gst.liability import interest

	band = interest.band(gstin, f"04{fy}")
	if not band:
		return True, ("the aggregate turnover band of the preceding year is not set: taken as above ₹5 crore "
					  "(half-yearly, the earlier due date)")  # fmt: skip
	if band in ABOVE_5_CR:
		return True, f"aggregate turnover of the preceding year {band}: half-yearly"
	return False, f"aggregate turnover of the preceding year {band}: annual"


def label(fy: int, half: int | None) -> str:
	year = f"{fy}-{(fy + 1) % 100:02d}"
	return f"H{half} {year}" if half else year


def parse(period: str) -> tuple[int, int | None] | None:
	"""(financial year's first year, half or None) of an ITC-04 period label, or None."""
	found = PERIOD.match(period or "")
	if not found or (int(found.group(2)) + 1) % 100 != int(found.group(3)):
		return None
	return int(found.group(2)), (int(found.group(1)[1]) if found.group(1) else None)


def due_date(fy: int, half: int | None):
	return getdate(f"{fy}-10-25") if half == 1 else getdate(f"{fy + 1}-04-25")


def period_of(gstin: str, on) -> str:
	on = getdate(on)
	fy = on.year if on.month >= 4 else on.year - 1
	half_yearly, _basis = frequency(gstin, fy)
	return label(fy, (1 if on.month in range(4, 10) else 2) if half_yearly else None)


def _filed(gstins) -> dict:
	return {
		(r.gstin, r.period): r
		for r in frappe.get_all(
			DOCTYPE, filters={"gstin": ["in", list(gstins)], "return_type": RETURN_TYPE},
			fields=["name", "gstin", "period", "status", "filing_date"],
		)
	}  # fmt: skip


def returns(gstins, sent, received, today=None) -> list[dict]:
	"""The ITC-04 periods of the GSTINs with movements (or marked filed), from the start period's financial year."""
	start = periods.to_date(periods.fy_periods(gst.start_period())[0])
	found = {}
	documents = [(r.invoice_type, r.invoice_no, r.company_gstin, getdate(r.posting_date)) for r in sent] + list(received)
	for doctype, name, gstin, on in documents:
		if gstin not in gstins or on < start:
			continue
		key = (gstin, period_of(gstin, on))
		found.setdefault(key, {})[(doctype, name)] = on
	filed = _filed(gstins)
	out = []
	for gstin, period in sorted(set(found) | set(filed), key=lambda k: (k[0], parse(k[1]) or (0, 0))):
		parsed = parse(period)
		if not parsed:
			continue
		fy, half = parsed
		docs = found.get((gstin, period)) or {}
		record = filed.get((gstin, period))
		first = min(docs.items(), key=lambda d: (d[1], d[0][1]))[0] if docs else None
		out.append({
			"gstin": gstin, "period": period, "movements": len(docs), "filed": bool(record and record.status == "Filed"),
			"due_date": str(due_date(fy, half)), "basis": frequency(gstin, fy)[1],
			"filing_date": str(record.filing_date) if record and record.filing_date else None,
			"first_document": first,
		})  # fmt: skip
	return out


def view(gstin: str | None = None, today=None, moved=None) -> dict:
	"""api.jobwork: {"challans", "itc04"} (moved: movements(), when already read)."""
	today = _today(today)
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return {"challans": [], "itc04": []}
	sent, received = moved or movements(today)
	lines = _challans(sent, set(gstins))
	match(lines, received)
	rows = []
	for line in challans_of(lines, today):
		rows.append({
			"doctype": line.doctype, "name": line.name, "gstin": line.gstin, "job_worker": line.job_worker,
			"sent_on": str(line.sent_on), "item_code": line.item_code, "qty_sent": line.qty_sent, "qty_back": line.back,
			"qty_open": line.qty_open, "capital_goods": bool(line.capital_goods), "limit_date": str(line.limit_date),
			"state": line.state,
		})  # fmt: skip
	periods_ = [{k: v for k, v in p.items() if k != "first_document"} for p in returns(gstins, sent, received, today)]
	return {"challans": rows, "itc04": periods_}


def challans_of(lines: dict, today) -> list:
	for line in lines.values():
		line.qty_open = flt(max(line.qty_sent - line.back, 0), 6)
		line.open_at_limit = flt(max(line.qty_sent - line.back_in_time, 0), 6)
		if line.open_at_limit <= 0:
			line.state = "closed"
		elif today > line.limit_date:
			line.state = "overdue"
		else:
			line.state = "open"
	return sorted(lines.values(), key=lambda line: (line.sent_on, line.name, line.item_code or ""))


def mark_filed(gstin: str, period: str, filed: bool):
	"""Mark the GSTIN's ITC-04 for period filed on the portal (or not)."""
	if not parse(period):
		frappe.throw(_("{0} is not an ITC-04 period (H1 2026-27, H2 2026-27 or 2026-27).").format(period))
	name = f"{RETURN_TYPE}-{gstin}-{period}"
	if frappe.db.exists(DOCTYPE, name):
		doc = frappe.get_doc(DOCTYPE, name)
	else:
		doc = frappe.get_doc({"doctype": DOCTYPE, "gstin": gstin, "return_type": RETURN_TYPE, "period": period})
	doc.status = "Filed" if filed else "Not filed"
	doc.filing_date = getdate() if filed else None
	doc.checked_on = now_datetime()
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
	return doc


# ── issues ──────────────────────────────────────────────────────────────────


def _tax(line) -> dict:
	"""The tax of the part not back by the limit, at the challan line's rates."""
	share = line.open_at_limit / line.qty_sent if line.qty_sent else 0
	value = line.taxable * share
	return {h: flt(value * line.rates.get(h, 0) / 100, 2) for h in HEADS}


def issues(gstin: str | None = None, today=None, moved=None) -> list[dict]:
	"""J1–J3 of the company's GSTINs (or one) (moved: movements(), when already read)."""
	if not gst.enabled():
		return []
	from accounts_intelligence.gst.reversal.rule37 import section

	today = _today(today)
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return []
	sent, received = moved or movements(today)
	if not sent and not received:
		return []
	lines = _challans(sent, set(gstins))
	match(lines, received)
	latest = periods.period_of(today)
	start = periods.to_date(gst.start_period())
	out = []
	with periods.cached():
		for line in challans_of(lines, today):
			if line.limit_date < start:  # deemed supplied before the periods under control: shown, not judged
				continue
			code = "J2" if line.capital_goods else "J1"
			kind, years = ("capital goods", 3) if line.capital_goods else ("inputs", 1)
			sent_on, limit = line.sent_on.strftime("%d %b %Y"), line.limit_date.strftime("%d %b %Y")
			what = f"{line.item_code} ({kind}) sent to {line.job_worker or 'the job worker'} on {line.name} on {sent_on}"
			if line.state == "overdue":
				late = " (what came back after it does not undo that)" if line.qty_open < line.open_at_limit else ""
				period = min(periods.return_period(line.gstin, periods.period_of(line.limit_date)), latest,
							 key=periods.key)  # fmt: skip
				severity = "red"
				message = (
					f"{what}: {line.open_at_limit:g} of {line.qty_sent:g} not back within {years} year"
					f"{'s' if years > 1 else ''} (by {limit}){late}: a deemed supply by the company on {sent_on} "
					f"(section 143), tax {heads_text(_tax(line))}."
				)
				action = ("Pay the tax with interest from the day sent (the challan is the invoice, rule 45(4)), or "
						  "explain an extension by the Commissioner, or moulds, dies, jigs, fixtures or tools.")  # fmt: skip
			elif line.state == "open" and today >= add_days(line.limit_date, -AMBER_DAYS):
				period, severity = periods.return_period(line.gstin, latest), "amber"
				message = (f"{what}: {line.qty_open:g} of {line.qty_sent:g} still at the job worker; the {years}-year "
						   f"limit is {limit}, after which it is a deemed supply on {sent_on}.")  # fmt: skip
				action = "Bring the goods back, or receive the goods made from them, by the limit."
			else:
				continue
			out.append(issue(
				code, line.gstin, period, message, action, JOBWORK, severity=severity,
				section=section(line.gstin, period), reference_doctype=line.doctype, reference_name=line.name,
				document=line.item_code, amounts=_tax(line) if severity == "red" else None,
			))  # fmt: skip
		for row in returns(gstins, sent, received, today):
			fy, half = parse(row["period"])
			due = due_date(fy, half)
			if row["filed"] or not row["movements"] or today <= due:
				continue
			period = periods.return_period(row["gstin"], periods.period_of(due))
			doctype, name = row["first_document"]
			out.append(issue(
				"J3", row["gstin"], period,
				f"ITC-04 {row['period']} of {row['gstin']} ({row['movements']} movement"
				f"{'' if row['movements'] == 1 else 's'}) was due on {due.strftime('%d %b %Y')} and is not marked filed "
				f"({row['basis']}).",
				"File ITC-04 on the portal (India Compliance's ITC-04 report makes the JSON), then mark it filed on the "
				"Job work page.",
				JOBWORK, severity="red", section=section(row["gstin"], period), reference_doctype=doctype,
				reference_name=name,
			))  # fmt: skip
	return out
