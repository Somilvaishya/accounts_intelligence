"""GSTR-9 of one GSTIN and financial year, built from what was filed and claimed.

The form followed is Form GSTR-9 (rule 80, CGST Rules; Notification 39/2018-Central Tax as amended, last by Notification
13/2025-Central Tax of 17 September 2025, which applies from FY 2024-25) and its instructions. Each line is built
from one source:

	4, 5     GSTR-1 filed (India Compliance's download of each filed GSTR-1, IFF included, as it stores it: documents per
	         section; amendments from the return's summary, net per section, as no amendment document is downloaded);
	         4G from GSTR-3B filed 3.1(d)
	         credit / debit notes: on a supply with tax 4I / 4J; on one without tax (or under reverse charge) 5H / 5I;
	         notes on B2C large are part of 4A (B2C is declared net of its notes)
	9        GSTR-3B filed: tax payable (6.1, reverse charge included), paid in cash and through ITC (6.1), interest and
	         late fee payable (5.1) and paid in cash (6.1)

A return the year should have that is not filed, or whose figures are not here, is named in the year's missing list;
what the other returns give is still shown. A line no return of the year gives is None.
"""

import re

import frappe
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import (
	BOOKS,
	COLUMNS,
	GSTR1_FILED,
	GSTR2B,
	GSTR3B_FILED,
	HEADS,
	MANUAL,
	REGISTER,
	add,
	figures,
	heads_of,
	month_label,
	months,
	next_window,
	nothing,
	quarter_end,
	return_label,
	year_end,
	zero,
)

IC_LOG = "GST Return Log"
QUARTERLY = "Quarterly"

# ── the year's returns ──────────────────────────────────────────────────────


def logs_of(gstin: str, ic_type: str, wanted: list[str]) -> dict:
	"""{period: India Compliance's GST Return Log} of the GSTIN's returns of the type (GSTR1, GSTR3B) for the periods."""
	fields = ["name", "gstin", "return_period", "filing_status", "filing_date", "filing_preference", "filed", "modified"]
	rows = frappe.get_all(
		IC_LOG, filters={"gstin": gstin, "return_type": ic_type, "return_period": ["in", wanted]}, fields=fields
	)
	return {log.return_period: log for log in rows}


def return_periods(gstin: str, wanted: list[str], logs: dict) -> tuple[list[str], set[str], list[str]]:
	"""(the return periods the months need, oldest first; those of them that are quarters; months with an IFF of
	their own) by each month's own log: a filer may file monthly in one quarter and quarterly in another.

	A month with a log is its own return, unless the log is a quarterly filer's mid-quarter month (an IFF, optional:
	the quarter's return is due). A month with no log follows its quarter: the quarter end's log, else a monthly log
	of another month of the quarter, else the year's filing preference (periods.is_quarterly)."""
	found, quarters, iff = [], set(), []
	for month in wanted:
		end = quarter_end(month)
		log, end_log = logs.get(month), logs.get(end)
		mates = [logs.get(periods.shift(end, -i)) for i in (2, 1, 0)]
		if log and log.filing_preference == QUARTERLY and month != end:
			period, quarterly = end, True
			if log.filing_status == "Filed":
				iff.append(month)
		elif log:
			period, quarterly = month, log.filing_preference == QUARTERLY
		elif end_log:
			quarterly = end_log.filing_preference == QUARTERLY
			period = end if quarterly else month
		elif any(mate and mate.filing_preference != QUARTERLY for mate in mates):
			period, quarterly = month, False
		else:
			quarterly = periods.is_quarterly(gstin, month)
			period = end if quarterly else month
		if quarterly:
			quarters.add(period)
		if period not in found:
			found.append(period)
	return found, quarters, iff


def is_over(period: str, day) -> bool:
	"""The return period has ended."""
	return getdate(day) > getdate(get_last_day(periods.to_date(period)))


# ── GSTR-1 filed ────────────────────────────────────────────────────────────

B2CL, B2CS = "B2C (Large)", "B2C (Others)"
CDNR, CDNUR = "Credit/Debit Notes (Registered)", "Credit/Debit Notes (Unregistered)"
NIL = "Nil-Rated, Exempted, Non-GST"
DOCUMENT_LINES = {
	"B2B Regular": "4B",
	"Export With Payment of Tax": "4C",
	"SEZ With Payment of Tax": "4D",
	"Deemed Exports": "4E",
	"Advances Received": "4F",
	"Advances Adjusted": "4F",  # India Compliance keeps them negative
	B2CL: "4A",
	B2CS: "4A",
	"Export Without Payment of Tax": "5A",
	"SEZ Without Payment of Tax": "5B",
	"B2B Reverse Charge": "5C",
}
NIL_LINES = {"exempted_amount": "5D", "nil_rated_amount": "5E", "non_gst_amount": "5F"}
HSN_SECTIONS = ("HSN Summary - B2B", "HSN Summary - B2C", "HSN Summary")
OUTWARD_LINES = ("4A", "4B", "4C", "4D", "4E", "4F", "4I", "4J", "4K", "4L",
				 "5A", "5B", "5C", "5D", "5E", "5F", "5H", "5I", "5J", "5K")  # fmt: skip
# Amendments, from the filed return's summary (India Compliance's RETSUM rows "<section> (Amended)"): sections with tax
# go to 4K / 4L, those without to 5J / 5K; a category is used only when its sections are not listed one by one.
AMENDED = " (Amended)"
AMEND_TAXED = frozenset({"B2B Regular", "SEZ With Payment of Tax", "Deemed Exports", B2CL, B2CS, "Advances Received",
						 "Advances Adjusted", "Export With Payment of Tax"})  # fmt: skip
AMEND_UNTAXED = frozenset({"B2B Reverse Charge", "SEZ Without Payment of Tax", "Export Without Payment of Tax"})
AMEND_PARTS = {
	"B2B, SEZ, DE": ("B2B Regular", "B2B Reverse Charge", "Deemed Exports", "SEZ Without Payment of Tax",
					 "SEZ With Payment of Tax"),
	"Exports": ("Export With Payment of Tax", "Export Without Payment of Tax"),
}  # fmt: skip
AMEND_BY_TAX = ("B2B, SEZ, DE", "Exports", CDNR, CDNUR)


def _rows(value):
	"""The documents of a section as India Compliance stores them ({key: row} or {key: [rows]})."""
	if isinstance(value, dict):
		value = list(value.values())
	if not isinstance(value, list):
		return
	for item in value:
		if isinstance(item, list):
			yield from (row for row in item if isinstance(row, dict))
		elif isinstance(item, dict):
			yield item


def _has_tax(values: dict) -> bool:
	return any(abs(flt(values.get(h))) >= 0.005 for h in HEADS)


def outward(data: dict) -> dict:
	"""One filed GSTR-1's figures per Table 4 / 5 line ({line: {taxable, igst, cgst, sgst, cess}})."""
	found = {line: zero() for line in OUTWARD_LINES}
	for section, line in DOCUMENT_LINES.items():
		for row in _rows(data.get(section)):
			add(found[line], heads_of(row))
	for row in _rows(data.get(NIL)):
		for field, line in NIL_LINES.items():
			add(found[line], {"taxable": flt(row.get(field))})
	for section in (CDNR, CDNUR):
		for row in _rows(data.get(section)):
			values = heads_of(row)
			if section == CDNUR and row.get("document_type") == "B2CL":
				add(found["4A"], values)  # B2C is declared net of its notes
				continue
			debit = row.get("transaction_type") == "Debit Note"
			values = {c: abs(flt(v)) * (1 if debit else -1) for c, v in values.items()}
			if _has_tax(values) and row.get("reverse_charge") != "Y":
				add(found["4J" if debit else "4I"], values)
			else:
				add(found["5I" if debit else "5H"], {"taxable": values["taxable"]})
	for _name, line, values in amendment_parts(data.get("summary")):
		add(found[line], values)
	return found


def amendment_parts(summary) -> list[tuple[str, str, dict]]:
	"""[(section, line, values)] of each amendment a filed return's summary lists (net per section): a section with tax
	goes to 4K (up) or 4L (down) with its tax, one without to 5J / 5K with its taxable value only."""
	out = []
	for name, row in _amendments(summary):
		values = heads_of(row)
		if name == "Advances Adjusted":
			values = {c: -flt(v) for c, v in values.items()}
		taxed = name in AMEND_TAXED or (name not in AMEND_UNTAXED and _has_tax(values))
		up = flt(values["taxable"]) + sum(flt(values[h]) for h in HEADS) >= 0
		if taxed:
			out.append((name, "4K" if up else "4L", values))
		else:
			out.append((name, "5J" if up else "5K", {"taxable": values["taxable"]}))
	return out


def _amendments(summary):
	"""(section, summary row) of each amendment the summary lists, a category only when its sections are not listed."""
	if not isinstance(summary, dict):
		return
	amended = {
		key[: -len(AMENDED)]: row
		for key, row in summary.items()
		if isinstance(key, str) and key.endswith(AMENDED) and isinstance(row, dict)
	}
	for name, row in amended.items():
		if name in AMEND_TAXED or name in AMEND_UNTAXED:
			yield name, row
		elif name in AMEND_BY_TAX and not any(part in amended for part in AMEND_PARTS.get(name, ())):
			yield name, row


def filed_gstr1(gstin: str, wanted: list[str], upto: str | None = None) -> dict:
	"""The GSTIN's filed GSTR-1 returns for the months: {"data": {period: filed data}, "expected": the returns the months
	need (up to upto, when given), "quarters", "logs"}."""
	from accounts_intelligence.gst.sales import gstr1

	logs = logs_of(gstin, "GSTR1", wanted)
	gstr1.has_filed_data([log for log in logs.values() if log.filing_status == "Filed"], [gstin])
	expected, quarters, iff = return_periods(gstin, wanted, logs)
	if upto:
		expected = [p for p in expected if periods.key(p) <= periods.key(upto)]
	data = {}
	for period in expected + iff:
		log = logs.get(period)
		if log and log.filing_status == "Filed" and log.has_data:
			content = gstr1.attached_json(log.name)
			if isinstance(content, dict):
				data[period] = content
	return {"data": data, "expected": expected, "quarters": quarters, "logs": logs, "gstin": gstin}


NOT_KNOWN = "filing status not known (not checked since its due date)"


def _unfiled(gstin: str, return_type: str, period: str, day, log) -> str:
	"""What is known of a return not shown filed: "not filed", or after its due date with no check since, that its
	filing status is not known (gst/filing.py)."""
	from accounts_intelligence.gst import due, filing
	from accounts_intelligence.gst.sales import gstr1

	if return_type == "GSTR-1":
		due_on = gstr1.due_date(gstin, period, log.filing_preference if log else None)
	else:
		due_on = due.gstr3b(gstin, period)
	return "not filed" if filing.is_known(gstin, return_type, period, due_on, False, day) else NOT_KNOWN


def gstr1_gaps(found: dict, day) -> tuple[bool, list[str]]:
	"""(every return filed with its figures here, a line for each ended return that is not)."""
	complete, missing = True, []
	for period in found["expected"]:
		if period in found["data"]:
			continue
		complete = False
		if not is_over(period, day):
			continue
		log = found["logs"].get(period)
		if log and log.filing_status == "Filed":
			what = "filed, its figures are not downloaded"
		else:
			what = _unfiled(found["gstin"], "GSTR-1", period, day, log)
		missing.append(f"GSTR-1 {return_label(period, period in found['quarters'])}: {what}.")
	return complete, missing


def outward_lines(data: dict) -> dict:
	"""{line: figures | None} summed over the filed returns' data (None: no return)."""
	lines = dict.fromkeys(OUTWARD_LINES)
	for period in sorted(data, key=periods.key):
		for line, values in outward(data[period]).items():
			lines[line] = add(lines[line] or zero(), values)
	return lines


def gstr1_side(gstin: str, year: int, day) -> dict:
	"""The year's filed GSTR-1 returns: {"lines": {line: figures | None}, "data": {period: filed data}, "complete": every
	return of the year filed with its figures here, "missing": [str]}."""
	found = filed_gstr1(gstin, months(year))
	complete, missing = gstr1_gaps(found, day)
	return {"lines": outward_lines(found["data"]), "data": found["data"], "complete": complete, "missing": missing}


def notes_on_the_year(gstin: str, year: int) -> tuple[dict | None, dict | None]:
	"""(debit notes, credit notes) of the next year up to October on the year's invoices (GSTR-1 Table 9B entries that
	relate to the year): the books' Sales Invoice debit notes and returns whose original invoice is dated in the year,
	per note by its sign (credit notes negative). The filed notes do not say which invoice they are on, so the books
	are read. None for a side with no note."""
	up = down = None
	for row in year_notes(gstin, year):
		values = figures(row.taxable, row)
		if row.up:
			up = add(up or zero(), values)
		else:
			down = add(down or zero(), values)
	return up, down


def year_notes(gstin: str, year: int) -> list:
	"""The notes notes_on_the_year counts, one per note: {name, posting_date, return_against, is_debit_note, taxable,
	igst, cgst, sgst, cess, up (it increases: Table 10, else 11)}."""
	window = next_window(year)
	start, end = periods.to_date(window[0]), getdate(get_last_day(periods.to_date(window[-1])))
	rows = frappe.db.sql(
		"""
		select note.name, note.posting_date, note.return_against, ifnull(note.is_debit_note, 0) as is_debit_note,
			sum(item.taxable_value) as taxable, sum(item.igst_amount) as igst,
			sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tabSales Invoice` note
		join `tabSales Invoice` original on original.name = note.return_against
		join `tabSales Invoice Item` item on item.parent = note.name and item.parenttype = 'Sales Invoice'
		where note.company_gstin = %(gstin)s and note.docstatus = 1 and ifnull(note.is_opening, 'No') = 'No'
			and (ifnull(note.is_return, 0) = 1 or ifnull(note.is_debit_note, 0) = 1)
			and note.posting_date between %(start)s and %(end)s
			and original.posting_date between %(year_start)s and %(year_end)s
		group by note.name, note.posting_date, note.return_against, is_debit_note
		order by note.posting_date, note.name
		""",
		{"gstin": gstin, "start": start, "end": end, "year_start": periods.to_date(f"04{year}"),
		 "year_end": year_end(year)},
		as_dict=True,
	)  # fmt: skip
	for row in rows:
		row.up = flt(row.taxable) + sum(flt(row[h]) for h in HEADS) >= 0
	return rows


def next_year_side(gstin: str, year: int, day) -> dict:
	"""Tables 10 and 11: what the next year's returns up to October (sections 34(2) and 37(3) end them on 30 November)
	change of the year's supplies: GSTR-1 amendments of the year's documents (net per section as the summaries give
	them: the next year's first return's; any later return's amendment makes them not known, R11), and debit / credit
	notes on the year's invoices (the books, notes_on_the_year): increases to 10, reductions to 11 ({"10", "11":
	figures | None, "sources": {"10", "11": source}, "complete", "missing"})."""
	window = next_window(year)
	found = filed_gstr1(gstin, window, upto=window[-1])
	complete, gaps = gstr1_gaps(found, day)
	logs = logs_of(gstin, "GSTR3B", window)
	expected_3b, _q, _iff = return_periods(gstin, window, logs)
	unfiled_3b = [
		p for p in expected_3b
		if periods.key(p) <= periods.key(window[-1]) and (not logs.get(p) or logs[p].filing_status != "Filed")
	]  # fmt: skip
	complete = complete and not unfiled_3b
	# round 3, R11: India Compliance keeps a filed GSTR-1's amendments as summary rows per section, with no document
	# dates. What the next year's first return (April: monthly, or a quarterly filer's IFF) amends was reported before
	# it, in this year; a later return may amend a next-year document: when one does, 10 and 11 are not known
	first = window[0]
	unsure = [
		p for p in sorted(found["data"], key=periods.key)
		if p != first and any(True for _ in _amendments(found["data"][p].get("summary")))
	]  # fmt: skip
	lines = outward_lines({p: d for p, d in found["data"].items() if p == first})
	up = down = None
	sources = {"10": [], "11": []}
	if first in found["data"]:
		up = add(add(zero(), lines["4K"]), {"taxable": lines["5J"]["taxable"]})
		down = add(add(zero(), lines["4L"]), {"taxable": lines["5K"]["taxable"]})
		sources = {"10": [GSTR1_FILED], "11": [GSTR1_FILED]}
	debit_notes, credit_notes = notes_on_the_year(gstin, year)
	if debit_notes:
		up = add(up or zero(), debit_notes)
		sources["10"].append(BOOKS)
	if credit_notes:
		down = add(down or zero(), credit_notes)
		sources["11"].append(BOOKS)
	missing = []
	if unsure:
		up = down = None
		complete = False
		missing.append(
			f"Tables 10, 11 and 14: GSTR-1 {', '.join(month_label(p) for p in unsure)} amend documents, and the filed "
			"summary does not say which year's: not worked out (only amendments of this year's documents belong here)."
		)
	if getdate(day) <= getdate(f"{year + 1}-11-30"):
		missing.append(
			f"Tables 8C and 10–14 are not final until 30 Nov {year + 1}: they take in the next year's returns up to "
			f"Oct {year + 1}."
		)
	elif not complete:
		names = [g.split(":")[0] for g in gaps] + [f"GSTR-3B {month_label(p)}" for p in unfiled_3b if is_over(p, day)]
		missing.append(f"Tables 8C and 10–14: the next year's returns are not all here ({', '.join(names)}).")
	return {"10": up, "11": down, "sources": {k: " + ".join(v) or GSTR1_FILED for k, v in sources.items()},
			"complete": complete, "missing": missing}  # fmt: skip


# ── HSN (Tables 17, 18) ─────────────────────────────────────────────────────


def _hsn_key(hsn, uqc, rate) -> tuple:
	return (str(hsn or "").strip() or "(none)", str(uqc or "").strip() or "NA", flt(rate, 3))


def _hsn_line(key, values, description, quantity, source) -> dict:
	hsn, uqc, rate = key
	label = f"{description or hsn}: {flt(quantity, 3):g} {uqc} at {rate:g}%"
	return {"key": hsn_key(*key), "label": label, **values, "source": source}


def hsn_outward(gstr1_data: dict, complete_enough: bool, gstin: str, year: int) -> list[dict]:
	"""Table 17: HSN summary of the year's filed GSTR-1 returns (B2B and B2C parts together) when every ended return is
	here, else the books (Sales Invoice items of the year), per HSN, UQC and rate."""
	found = {}
	if gstr1_data and complete_enough:
		for data in gstr1_data.values():
			for section in HSN_SECTIONS:
				for row in _rows(data.get(section)):
					key = _hsn_key(row.get("hsn_code"), row.get("uom"), row.get("tax_rate"))
					entry = found.setdefault(key, {"values": zero(), "quantity": 0.0, "description": row.get("description")})
					add(entry["values"], heads_of(row))
					entry["quantity"] += flt(row.get("quantity"))
		return [_hsn_line(k, e["values"], e["description"], e["quantity"], GSTR1_FILED) for k, e in sorted(found.items())]
	return _hsn_books("Sales Invoice", gstin, year)


def hsn_items(doctype: str, gstin: str, year: int, by_document: bool = False, months_of=None) -> list:
	"""The year's submitted documents' items of the GSTIN per HSN, stock UOM and rate (India Compliance's item tax
	fields), and per document too when by_document (name, posting_date, uom: the item's own unit, as GSTR-1 reports
	it); months_of: only documents posted in those months (MMYYYY). Aliases are ai_*: a plain "rate" would group by
	the item's price column."""
	table = f"{doctype} Item"
	document = "doc.name, doc.posting_date, item.uom as ai_uom, " if by_document else ""
	grouped = "doc.name, doc.posting_date, ai_uom, " if by_document else ""
	args = {"doctype": doctype, "gstin": gstin, "start": periods.to_date(f"04{year}"), "end": year_end(year)}
	months_where = ""
	if months_of is not None:
		months_where = "and date_format(doc.posting_date, '%%m%%Y') in %(months)s"
		args["months"] = list(months_of) or [""]
	return frappe.db.sql(
		f"""
		select {document}item.gst_hsn_code as ai_hsn, item.stock_uom as ai_uqc,
			round(ifnull(item.igst_rate, 0) + ifnull(item.cgst_rate, 0) + ifnull(item.sgst_rate, 0), 3) as ai_rate,
			sum(item.stock_qty) as quantity, sum(item.qty) as ai_qty, sum(item.taxable_value) as taxable,
			sum(item.igst_amount) as igst, sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess,
			max(item.item_name) as description
		from `tab{doctype}` doc
		join `tab{table}` item on item.parent = doc.name and item.parenttype = %(doctype)s
		where doc.company_gstin = %(gstin)s and doc.docstatus = 1 and ifnull(doc.is_opening, 'No') = 'No'
			and doc.posting_date between %(start)s and %(end)s {months_where}
		group by {grouped}ai_hsn, ai_uqc, ai_rate
		{"order by doc.posting_date, doc.name" if by_document else ""}
		""",
		args,
		as_dict=True,
	)  # fmt: skip


def hsn_key(hsn, uqc, rate) -> str:
	"""The key of an HSN line as the tables show it: "8471 NOS-NUMBERS @18%"."""
	hsn, uqc, rate = _hsn_key(hsn, uqc, rate)
	return f"{hsn} {uqc} @{rate:g}%"


def _hsn_books(doctype: str, gstin: str, year: int) -> list[dict]:
	"""HSN summary of the year's submitted documents of the GSTIN from the books (hsn_items)."""
	rows = hsn_items(doctype, gstin, year)
	found = {}
	for row in rows:
		key = _hsn_key(row.ai_hsn, row.ai_uqc, row.ai_rate)
		entry = found.setdefault(key, {"values": zero(), "quantity": 0.0, "description": row.description})
		add(entry["values"], figures(row.taxable, row))
		entry["quantity"] += flt(row.quantity)
	return [_hsn_line(k, e["values"], e["description"], e["quantity"], BOOKS) for k, e in sorted(found.items())]


def hsn_inward(gstin: str, year: int) -> list[dict]:
	"""Table 18 (optional in the form): HSN summary of the year's purchase bills from the books."""
	return _hsn_books("Purchase Invoice", gstin, year)


# ── GSTR-3B filed ───────────────────────────────────────────────────────────

READABLE = (("3.1d", "3.1(d)"), ("4", "4"), ("5.1", "5.1"), ("6.1", "6.1"))


def gstr3b_side(gstin: str, year: int, day) -> dict:
	"""The year's filed GSTR-3B returns: {"tables": {period: filed tables | None}, "complete": {table: every return of
	the year has it}, "missing": [str]}."""
	from accounts_intelligence.gst.liability import gstr3b

	wanted = months(year)
	logs = logs_of(gstin, "GSTR3B", wanted)
	expected, quarters, _iff = return_periods(gstin, wanted, logs)
	loaded = gstr3b._load([gstin])
	tables, missing = {}, []
	complete = {table: True for table, _label in READABLE}
	for period in expected:
		log = logs.get(period)
		filed = None
		if log and log.filing_status == "Filed":
			record = loaded["records"].get((gstin, period))
			filed = gstr3b.filed_tables(
				loaded["raws"].get((gstin, period)), gstr3b._json(record.hand_tables) if record else None
			)
		tables[period] = filed
		absent = [label for table, label in READABLE if not filed or filed.get(table) is None]
		for table, _label in READABLE:
			if not filed or filed.get(table) is None:
				complete[table] = False
		if filed and filed.get("4") is not None and filed["4"]["4D"] is None:
			absent.append("4(D)")  # typed by hand without it: 6H not known
			complete["4"] = False
		if not absent or not is_over(period, day):
			continue
		name = f"GSTR-3B {return_label(period, period in quarters)}"
		if not log or log.filing_status != "Filed":
			missing.append(f"{name}: {_unfiled(gstin, 'GSTR-3B', period, day, log)}.")
		elif not filed:
			missing.append(f"{name}: filed, its figures are not downloaded.")
		else:
			missing.append(f"{name}: Table {', '.join(absent)} cannot be read (type it on the GSTR-3B page).")
	return {"tables": tables, "complete": complete, "missing": missing}


def _sum(tables: dict, pick) -> dict | None:
	"""Sum over the year's returns of pick(filed tables) ({taxable?, heads} or None when unreadable); None when no
	return gives it."""
	total = None
	for filed in tables.values():
		values = pick(filed) if filed else None
		if values is None:
			continue
		total = add(total or figures(0 if values.get("taxable") is not None else None), values)
	return total


def _part(table, *path):
	def pick(filed):
		value = filed.get(table)
		for key in path:
			if value is None:
				return None
			value = value.get(key)
		return None if value is None else figures(value.get("taxable"), value)

	return pick


def _itc_paid(filed):
	payment = filed.get("6.1")
	if payment is None:
		return None
	paid = figures()
	for credit in HEADS:
		add(paid, payment["itc"][credit])
	return paid


def _payable(filed):
	payment = filed.get("6.1")
	if payment is None:
		return None
	return add(figures(None, payment["liability"]["other"]), payment["liability"]["rcm"])


def _table4(filed, row_of):
	table = filed.get("4")
	if table is None:
		return None
	return row_of(table)


def _all_4a(table):
	total = figures()
	for values in table["4A"].values():
		add(total, values)
	return total


def tax_paid_lines(side: dict) -> dict:
	"""Table 9, 4G, 6A and 6H from the year's filed GSTR-3B returns."""
	tables = side["tables"]
	return {
		"6A": _sum(tables, lambda filed: _table4(filed, _all_4a)),
		# a Table 4 typed by hand without 4(D): 6H not known from that return (None), never 0
		"6H": _sum(tables, lambda filed: _table4(filed, lambda t: None if t["4D"] is None else figures(None, t["4D"]["RUL"]))),
		"4G": _sum(tables, _part("3.1d")),
		"9-payable": _sum(tables, _payable),
		"9-cash": _sum(tables, _part("6.1", "cash", "tax")),
		"9-itc": _sum(tables, _itc_paid),
		"9-interest-payable": _sum(tables, _part("5.1", "interest")),
		"9-interest-paid": _sum(tables, _part("6.1", "cash", "interest")),
		"9-late-fee-payable": _sum(tables, _part("5.1", "late_fee")),
		"9-late-fee-paid": _sum(tables, _part("6.1", "cash", "late_fee")),
	}


# ── the claim register (Tables 6, 7E, 8C, 13) ───────────────────────────────

SECTION_17_5 = "Ineligible As Per Section 17(5)"
KINDS = ("inputs", "capital", "services")
SPLIT_LINES = ("6B", "6C", "6D")
REGISTER_LINES = (
	"6A1", *(f"{line}-{kind}" for line in SPLIT_LINES for kind in KINDS), "6E-inputs", "6E-capital", "6F", "6G",
	"7E", "8C", "8C-lapsed",
)  # fmt: skip


def _kinds_sql(doctype: str, names: list[str]) -> dict:
	"""{bill: {kind: {"itc": heads, "blocked": heads}}}: each item's tax split by what it is (capital goods: a fixed
	asset item; input services: India Compliance's service test, HSN / SAC starting 99, on an item that is not a fixed
	asset; inputs: the rest), eligible ITC apart from tax blocked as ineligible (one query)."""
	if not names:
		return {}
	if doctype == "Purchase Invoice":
		table, join, asset = "Purchase Invoice Item", "", "ifnull(item.is_fixed_asset, 0)"
	else:
		table, join, asset = "Bill of Entry Item", "left join `tabItem` master on master.name = item.item_code", (
			"ifnull(master.is_fixed_asset, 0)"
		)
	heads = []
	for flag, prefix in (("0", "itc"), ("1", "blocked")):
		eligible = f"ifnull(item.is_ineligible_for_itc, 0) = {flag}"
		heads += [
			f"sum(case when {eligible} then item.igst_amount else 0 end) as {prefix}_igst",
			f"sum(case when {eligible} then item.cgst_amount else 0 end) as {prefix}_cgst",
			f"sum(case when {eligible} then item.sgst_amount else 0 end) as {prefix}_sgst",
			f"sum(case when {eligible} then ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) else 0 end)"
			f" as {prefix}_cess",
		]
	rows = frappe.db.sql(
		f"""
		select item.parent,
			case when {asset} = 1 then 'capital' when ifnull(item.gst_hsn_code, '') like '99%%' then 'services'
				else 'inputs' end as ai_kind,
			{", ".join(heads)}
		from `tab{table}` item {join}
		where item.parenttype = %(doctype)s and item.parent in %(names)s
		group by item.parent, ai_kind
		""",
		{"doctype": doctype, "names": names},
		as_dict=True,
	)  # fmt: skip
	found = {}
	for row in rows:
		found.setdefault(row.parent, {})[row.ai_kind] = {
			"itc": {h: flt(row[f"itc_{h}"], 2) for h in HEADS},
			"blocked": {h: flt(row[f"blocked_{h}"], 2) for h in HEADS},
		}
	return found


def _line_of(row) -> str:
	"""The Table 6 line of a bill's credit (B to G), by its class and GSTR-3B 4(A) row."""
	from accounts_intelligence.gst import bills

	if row.cls == bills.RCM_IMPORT_SERVICE:
		return "6F"
	if row.row_3b == "IMPG":
		return "6E"
	if row.row_3b == "ISD" or row.cls == bills.ISD:
		return "6G"
	if row.cls == bills.RCM_UNREGISTERED:
		return "6C"
	if row.cls == bills.RCM_REGISTERED:
		return "6D"
	if row.row_3b == "IMPS":
		return "6F"
	return "6B"


def _target(line: str, kind: str) -> str:
	if line in SPLIT_LINES:
		return f"{line}-{kind}"
	if line == "6E":
		return f"6E-{'capital' if kind == 'capital' else 'inputs'}"
	return line


def register_lines(gstin: str, year: int) -> dict:
	"""Tables 6A1, 6B–6G, 7E, 8C (and the lapsed) from the claim register: bills claimed in the year's returns by
	what they are, the year's bills claimed in the next year; and the blocked tax of the year's returns' bills as
	GSTR-3B 4(B)(1) has it (gstr3b.blocked_bills: India Compliance reports it in 4(A) and again in 4(B)(1), Circular
	170/02/2022, whatever the register says of the bill), added to 6 and reversed in 7E (register_parts)."""
	lines = {key: figures() for key in REGISTER_LINES}
	for _doctype, _bill, _note, parts in register_parts(gstin, year):
		for key, values in parts.items():
			add(lines[key], values)
	return lines


def register_parts(gstin: str, year: int) -> list[tuple]:
	"""[(doctype, bill (bills.load), note, {line: figures})] behind register_lines, bill by bill (the drill opens
	them): a bill claimed in the year's returns in its Table 6 line by what it bought (6A1 when dated before the year);
	a bill of the year claimed in the next year in 8C (or lapsed); the blocked tax of every bill of the year's returns
	(gstr3b.blocked_bills, the same bills and figures as the year's GSTR-3B 4(B)(1)) in its Table 6 line and in 7E."""
	from accounts_intelligence.gst import bills
	from accounts_intelligence.gst.liability import gstr3b

	this_year = set(months(year))
	first, window_end = periods.key(f"04{year}"), periods.key(f"10{year + 1}")
	wanted = months(year) + months(year + 1)
	start = periods.to_date(f"04{year}")
	found = {}

	def part(doctype, row, note):
		key = (doctype, row.name)
		if key not in found:
			found[key] = (doctype, row, note, {})
		return found[key][3]

	def put(parts, key, values):
		add(parts.setdefault(key, figures()), figures(None, values))

	for doctype in gst.DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={"company_gstin": gstin, "docstatus": 1, "ai_itc_status": gst.STATUS_CLAIMED,
					 "ai_itc_claimed_in": ["in", wanted]},
			pluck="name",
		)  # fmt: skip
		rows = bills.load(doctype, names)
		kinds = _kinds_sql(doctype, list(rows)) if doctype != "ISD Recipient Invoice" else {}
		for name, row in rows.items():
			if (row.is_opening or "No") == "Yes":
				continue
			split = kinds.get(name) or {"inputs": {"itc": row.itc}}
			claimed_in = row.ai_itc_claimed_in
			dated = getdate(periods.invoice_date(row))
			if claimed_in in this_year:
				line = "6A1" if dated < start else _line_of(row)
				parts = part(doctype, row, f"Claimed in {claimed_in}")
				for kind, values in split.items():
					put(parts, "6A1" if line == "6A1" else _target(line, kind), values["itc"])
			elif first <= periods.key(periods.period_of(dated)) and dated <= year_end(year):
				later = "8C" if periods.key(claimed_in) <= window_end else "8C-lapsed"
				if later == "8C" and _line_of(row) != "6B":
					continue  # 8C: other than imports and reverse charge (services from SEZs included)
				parts = part(doctype, row, f"Claimed in {claimed_in}")
				for values in split.values():
					put(parts, later, values["itc"])
	# the blocked tax, as the year's GSTR-3B returns report it in 4(A) and 4(B)(1): a bill claimed in one of them, or
	# one the register does not hold (Not claimable: every line blocked) in India Compliance's ITC claim period (its
	# report's default filter; its own claim period of such a bill is its posting month, or a later GSTR-2B month)
	blocked = gstr3b.blocked_bills(gstin, months(year), months(year))
	split_of = {}
	for doctype in ("Purchase Invoice", "Bill of Entry"):
		split_of[doctype] = _kinds_sql(doctype, [b.name for b in blocked if b.doctype == doctype])
	for row in blocked:
		kinds = split_of.get(row.doctype, {}).get(row.name) or {"inputs": {"blocked": row.blocked}}
		dated = getdate(periods.invoice_date(row))
		line = "6A1" if dated < start else _line_of(row)
		status = (f"Claimed in {row.ai_itc_claimed_in}" if row.ai_itc_status == gst.STATUS_CLAIMED else
				  f"{row.ai_itc_status or 'Not in the claim register'}, ITC claim period {row.itc_claim_period}")  # fmt: skip
		parts = part(row.doctype, row, status)
		for kind, values in kinds.items():
			put(parts, "6A1" if line == "6A1" else _target(line, kind), values["blocked"])
			put(parts, "7E", values["blocked"])
	return list(found.values())


# ── reversals (Table 7, 12) ─────────────────────────────────────────────────

REVERSAL_RULE_LINES = {"Rule 37": "7A", "Rule 37A": "7A1", "Rule 42": "7C", "Rule 43": "7D"}
RULE_LINES = ("7A", "7A1", "7A2", "7C", "7D")  # Table 7's rule lines a journal entry outside the register can reach
JE_HEADS = {"igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess", "cess_non_advol": "cess"}
RULES_42_43 = "As per rules 42 & 43 of CGST Rules"  # India Compliance's only 4(B)(1) Reversal Type
# the rule a remark (or title) names, the first that matches: rule 37A before rule 37; "rules 42 & 43" names neither
_RULE_NAMED = (
	("7A1", re.compile(r"\brules?\s*37\s*\(?\s*a\b", re.IGNORECASE)),
	("7A", re.compile(r"\brules?\s*37\b(?!\s*\(?\s*a\b)", re.IGNORECASE)),
	("both", re.compile(r"\brules?\s*42\s*(?:&|and|,|/)\s*(?:rules?\s*)?43\b", re.IGNORECASE)),
	("7C", re.compile(r"\brules?\s*42\b", re.IGNORECASE)),
	("7D", re.compile(r"\brules?\s*43\b", re.IGNORECASE)),
)


def rule_line(text) -> str | None:
	"""The Table 7 line of the rule a journal entry's remark or title names (7A rule 37, 7A1 rule 37A, 7C rule 42, 7D
	rule 43); None when it names none, or both rules 42 and 43."""
	for line, pattern in _RULE_NAMED:
		if text and pattern.search(str(text)):
			return None if line == "both" else line
	return None


def entry_line(remark, title, reason) -> tuple[str, str | None]:
	"""(Table 7 line, note) of a "Reversal Of ITC" journal entry outside the reversal register: 7E when its remark or
	title names section 17(5) (whatever its Reversal Type), 7A2 when it names rule 38; 7A1 / 7A when it names rule 37A /
	37; 7C / 7D when it names rule 42 / 43; Reversal Type "As per rules 42 & 43" naming neither: 7C, said in the note
	(India Compliance's 4(B)(1) type holds both rules); 7H for every other."""
	from accounts_intelligence.gst.reversal import RULE_17_5, RULE_38, permanent_named

	named = {permanent_named(remark), permanent_named(title)}
	if RULE_17_5 in named:
		return "7E", None
	if RULE_38 in named:
		return "7A2", None
	line = rule_line(remark) or rule_line(title)
	if line:
		return line, None
	if reason == RULES_42_43:
		return "7C", ("Reversal Type \"As per rules 42 & 43\"; its remark names neither rule 42 nor rule 43: taken as "
					  "rule 42 (7C)")  # fmt: skip
	return "7H", None


def reversal_entries(gstin: str, year: int) -> dict:
	"""{journal entry: {"date", "line", "values" per head, "note"}} of every submitted "Reversal Of ITC" journal entry of
	the GSTIN posted in the year, other than those of the reversal register's Rules 37 / 37A / 42 / 43 (7A / 7A1 / 7C /
	7D), each in the line of what it names (entry_line): 7E section 17(5), 7A2 rule 38, 7A1 rule 37A, 7A rule 37, 7C
	rule 42 (and Reversal Type "As per rules 42 & 43" naming neither), 7D rule 43, else 7H. The form followed (FY
	2024-25 on, Notification 13/2025-Central Tax) has 7A1 for rule 37A and 7A2 for rule 38."""
	from accounts_intelligence.gst.reversal import DOCTYPE as REGISTER

	ruled = frappe.get_all(REGISTER, filters={"gstin": gstin, "rule": ["in", list(REVERSAL_RULE_LINES)],
											  "journal_entry": ["is", "set"]}, pluck="journal_entry")  # fmt: skip
	found = {}
	for entry in frappe.db.sql(
		"""
		select je.name, je.posting_date, je.user_remark, je.title, ifnull(je.ineligibility_reason, '') as reason,
			jea.gst_tax_type as tax_type, sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
		from `tabJournal Entry` je
		join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
		where je.docstatus = 1 and je.company_gstin = %(gstin)s and je.voucher_type = 'Reversal Of ITC'
			and je.posting_date between %(start)s and %(end)s and ifnull(je.is_opening, 'No') = 'No'
			and ifnull(jea.gst_tax_type, '') != '' and je.name not in %(ruled)s
		group by je.name, je.posting_date, je.user_remark, je.title, reason, jea.gst_tax_type
		""",
		{"gstin": gstin, "start": periods.to_date(f"04{year}"), "end": year_end(year), "ruled": ruled or [""]},
		as_dict=True,
	):  # fmt: skip
		head = JE_HEADS.get(entry.tax_type)
		if not head:
			continue
		if entry.name not in found:
			line, note = entry_line(entry.user_remark, entry.title, entry.reason)
			found[entry.name] = {"date": entry.posting_date, "line": line, "note": note,
								 "values": dict.fromkeys(("igst", "cgst", "sgst", "cess"), 0.0)}  # fmt: skip
		values = found[entry.name]["values"]
		values[head] = flt(values[head] + flt(entry.amount), 2)
	return found


def reversal_lines(gstin: str, year: int) -> dict:
	"""7A, 7A1, 7C, 7D from the reversal register (rows booked: their journal entry submitted, by the return it is
	posted in) and the reversal journal entries outside it naming their rule (reversal_entries: 7A2 rule 38 among them),
	7E's section 17(5) journal entries and 7H every other submitted "Reversal Of ITC" journal entry posted in the year,
	and Table 12: the year's credit reversed in the next year's returns up to October (Rule 37 / 37A rows of bills
	claimed in the year, Rule 42 / 43 rows due for a period of the year). "books": the lines a journal entry outside
	the register is in."""
	from accounts_intelligence.gst.reversal import DOCTYPE as REGISTER

	this_year, window = set(months(year)), set(next_window(year))
	lines = {key: figures() for key in (*RULE_LINES, "7E", "7H", "12")}
	rows = frappe.get_all(
		REGISTER,
		filters={"gstin": gstin, "status": ["in", ["Reversed", "Reclaim due", "Reclaimed"]]},
		fields=["rule", "period", "due_period", "reference_doctype", "reference_name", "journal_entry", *HEADS],
	)
	claimed = {}
	for doctype in {r.reference_doctype for r in rows if r.reference_doctype in gst.DOCTYPES}:
		names = [r.reference_name for r in rows if r.reference_doctype == doctype]
		claimed.update(
			{(doctype, n): c for n, c in frappe.get_all(doctype, filters={"name": ["in", names]},
														 fields=["name", "ai_itc_claimed_in"], as_list=True)}
		)  # fmt: skip
	for row in rows:
		if row.period in this_year and row.rule in REVERSAL_RULE_LINES:
			add(lines[REVERSAL_RULE_LINES[row.rule]], figures(None, row))
		elif row.period in window:
			of_year = (
				row.due_period in this_year
				if row.rule in ("Rule 42", "Rule 43")
				else claimed.get((row.reference_doctype, row.reference_name)) in this_year
			)
			if of_year:
				add(lines["12"], figures(None, row))
	books = set()
	for entry in reversal_entries(gstin, year).values():
		add(lines[entry["line"]], figures(None, entry["values"]))
		books.add(entry["line"])
	lines["books"] = books
	return lines


# ── GSTR-2B (8A) and Bills of Entry (8G) ────────────────────────────────────

CLASSES_8A = ("B2B", "B2BA", "CDNR", "CDNRA", "ECOM", "ECOMA")
CREDIT_NOTES = ("Credit Note", "ISD Credit Note")


def gstr2b_side(gstin: str, year: int, day) -> dict:
	"""8A: ITC in the year's GSTR-2B (Notification 13/2025-Central Tax: 8A is read from GSTR-2B, no longer 2A): supplier
	documents of B2B / B2BA / CDNR / CDNRA (and e-commerce) not under reverse charge, ITC available, credit notes
	taken off, an amendment by its difference from the original; ISD and imports are other lines (6G, 8G).
	{"line": figures | None, "complete", "missing"}."""
	wanted = months(year)
	downloaded = {
		log.return_period
		for log in frappe.get_all(
			"GSTR Import Log",
			filters={"gstin": gstin, "return_type": "GSTR2b", "return_period": ["in", wanted]},
			fields=["return_period", "request_id"],
		)
		if not log.request_id  # queued, not downloaded
	}
	# GSTR-2B of a month is generated on the 14th of the next
	late = [m for m in wanted if m not in downloaded and getdate(day) > periods.to_date(periods.shift(m, 1)).replace(day=14)]
	missing = [f"GSTR-2B not downloaded: {', '.join(month_label(m) for m in late)}."] if late else []
	rows = frappe.db.sql(
		"""
		select doc_type, sum(igst) as igst, sum(cgst) as cgst, sum(sgst) as sgst, sum(cess) as cess
		from `tabGST Inward Supply`
		where company_gstin = %(gstin)s and is_downloaded_from_2b = 1 and return_period_2b in %(months)s
			and classification in %(classes)s and ifnull(is_reverse_charge, 0) = 0 and itc_availability = 'Yes'
		group by doc_type
		""",
		{"gstin": gstin, "months": wanted, "classes": CLASSES_8A},
		as_dict=True,
	)
	# India Compliance keeps an amendment (B2BA, CDNRA, ECOMA) as a row of its own beside the original (GST Inward Supply
	# is keyed by bill, date, classification and supplier): the amendment counts as amended - original, the original's
	# figures being in the GSTR-2B it came in. An original not downloaded leaves the amendment counted as it stands.
	originals = frappe.db.sql(
		"""
		select original.doc_type, sum(original.igst) as igst, sum(original.cgst) as cgst, sum(original.sgst) as sgst,
			sum(original.cess) as cess
		from `tabGST Inward Supply` amended
		join `tabGST Inward Supply` original
			on original.company_gstin = amended.company_gstin and original.supplier_gstin = amended.supplier_gstin
			and original.bill_no = amended.original_bill_no and original.is_downloaded_from_2b = 1
			and original.classification = (case amended.classification when 'B2BA' then 'B2B' when 'CDNRA' then 'CDNR'
				else 'ECOM' end)
		where amended.company_gstin = %(gstin)s and amended.is_downloaded_from_2b = 1
			and amended.return_period_2b in %(months)s and amended.classification in ('B2BA', 'CDNRA', 'ECOMA')
			and ifnull(amended.is_reverse_charge, 0) = 0 and amended.itc_availability = 'Yes'
			and ifnull(amended.original_bill_no, '') != ''
		group by original.doc_type
		""",
		{"gstin": gstin, "months": wanted},
		as_dict=True,
	)  # fmt: skip
	line = None
	if downloaded:
		line = figures()
		for row in rows:
			add(line, figures(None, row), -1 if row.doc_type in CREDIT_NOTES else 1)
		for row in originals:
			add(line, figures(None, row), 1 if row.doc_type in CREDIT_NOTES else -1)
	return {"line": line, "complete": len(downloaded) == len(wanted), "missing": missing}


def imports_paid(gstin: str, year: int) -> dict:
	"""8G: IGST (and cess) paid on imports of goods in the year: the Bills of Entry posted in it (all their tax, eligible
	or not)."""
	row = frappe.db.sql(
		"""
		select sum(item.igst_amount) as igst, sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess
		from `tabBill of Entry` boe
		join `tabBill of Entry Item` item on item.parent = boe.name and item.parenttype = 'Bill of Entry'
		where boe.company_gstin = %(gstin)s and boe.docstatus = 1 and boe.posting_date between %(start)s and %(end)s
		""",
		{"gstin": gstin, "start": periods.to_date(f"04{year}"), "end": year_end(year)},
		as_dict=True,
	)[0]  # fmt: skip
	return figures(None, {"igst": row.igst, "cess": row.cess})


# ── build ───────────────────────────────────────────────────────────────────


def build(gstin: str, year: int, day) -> tuple[dict, list[str]]:
	"""The year's GSTR-9 source lines ({"lines": {key: {figures, source}}, "facts": {...}}) and what it is missing."""
	day = getdate(day)
	missing = []
	if day <= year_end(year):
		missing.append(f"The year is not over: it runs to {year_end(year).strftime('%d %b %Y')}.")
	start = gst.start_period()
	before = [m for m in months(year) if periods.key(m) < periods.key(start)]
	if before:
		missing.append(
			f"{month_label(before[0])} – {month_label(before[-1])} are before the start period ({month_label(start)}): "
			"the claim register has nothing for them."
		)
	outward_side = gstr1_side(gstin, year, day)
	inward_side = gstr3b_side(gstin, year, day)
	portal_side = gstr2b_side(gstin, year, day)
	later_side = next_year_side(gstin, year, day)
	missing += outward_side["missing"] + inward_side["missing"] + portal_side["missing"] + later_side["missing"]
	lines = {}
	for key, values in outward_side["lines"].items():
		lines[key] = _with_source(values, GSTR1_FILED)
	for key, values in tax_paid_lines(inward_side).items():
		lines[key] = _with_source(values, GSTR3B_FILED)
	for key, values in register_lines(gstin, year).items():
		lines[key] = _with_source(values, REGISTER)
	reversals = reversal_lines(gstin, year)
	for key in RULE_LINES:  # the register, and the books where a reversal journal entry outside it names the rule
		if key == "7A2":
			lines[key] = _with_source(reversals[key], BOOKS)
		else:
			lines[key] = _with_source(reversals[key], f"{REGISTER} + {BOOKS}" if key in reversals["books"] else REGISTER)
	lines["7H"] = _with_source(reversals["7H"], BOOKS)
	# India Compliance's blocked items of the bills, and the section 17(5) reversal journal entries
	add(lines["7E"], figures(None, reversals["7E"]))
	lines["7E"]["source"] = BOOKS
	lines["8A"] = _with_source(portal_side["line"], GSTR2B)
	lines["8G"] = _with_source(imports_paid(gstin, year), BOOKS)
	lines["10"] = _with_source(later_side["10"], later_side["sources"]["10"])
	lines["11"] = _with_source(later_side["11"], later_side["sources"]["11"])
	lines["12"] = _with_source(reversals["12"], REGISTER)
	ended = not any(m.startswith("GSTR-1 ") for m in outward_side["missing"])
	hsn = {
		"17": hsn_outward(outward_side["data"], ended, gstin, year),
		"18": hsn_inward(gstin, year),
	}
	facts = {
		# the claim and reversal registers have the whole year: 6J and 12F are judged only then
		"register": not before,
		"over": day > year_end(year),
		"gstr1": outward_side["complete"],
		"2b": portal_side["complete"],
		"next": later_side["complete"],
		**{f"3b:{table}": done for table, done in inward_side["complete"].items()},
	}
	return {"lines": lines, "hsn": hsn, "facts": facts}, missing


def _with_source(values, source) -> dict:
	return {**(values if values is not None else nothing()), "source": source}


# ── the tables ──────────────────────────────────────────────────────────────

TABLES = ("4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "17", "18")
COLUMNS_OF = {"4": COLUMNS, "5": ("taxable",), "6": HEADS, "7": HEADS, "8": HEADS, "9": HEADS, "10": COLUMNS,
			  "11": COLUMNS, "12": HEADS, "13": HEADS, "14": HEADS, "17": COLUMNS, "18": COLUMNS}  # fmt: skip
HSN_TABLES = ("17", "18")
BASE = "base"


def total(*keys):
	"""A line worked out from others: "4A" adds, "-4G" takes off."""
	return ("total", keys)


LAYOUT = {
	"4": [
		("4A", "Supplies to unregistered persons (B2C): B2C large and others, net of their credit / debit notes", BASE),
		("4B", "Supplies to registered persons (B2B), other than reverse charge", BASE),
		("4C", "Zero-rated supply (export) on payment of tax, except supplies to SEZs", BASE),
		("4D", "Supply to SEZs on payment of tax", BASE),
		("4E", "Deemed exports", BASE),
		("4F", "Advances on which tax was paid but no invoice issued (received less adjusted)", BASE),
		("4G", "Inward supplies on which tax is paid on reverse charge (GSTR-3B 3.1(d))", BASE),
		("4H", "Sub-total (A to G)", total("4A", "4B", "4C", "4D", "4E", "4F", "4G")),
		("4I", "Credit notes issued in respect of B to E (−)", BASE),
		("4J", "Debit notes issued in respect of B to E (+)", BASE),
		("4K", "Supplies / tax declared through amendments (+): the GSTR-1 summary, net per section", BASE),
		("4L", "Supplies / tax reduced through amendments (−): the GSTR-1 summary, net per section", BASE),
		("4M", "Sub-total (I to L)", total("4I", "4J", "4K", "4L")),
		("4N", "Supplies and advances on which tax is to be paid (H + M)", total("4H", "4M")),
	],
	"5": [
		("5A", "Zero-rated supply (export) without payment of tax", BASE),
		("5B", "Supply to SEZs without payment of tax", BASE),
		("5C", "Supplies on which the recipient pays tax on reverse charge", BASE),
		("5D", "Exempted", BASE),
		("5E", "Nil rated", BASE),
		("5F", "Non-GST supply", BASE),
		("5G", "Sub-total (A to F)", total("5A", "5B", "5C", "5D", "5E", "5F")),
		("5H", "Credit notes issued in respect of A to F (−)", BASE),
		("5I", "Debit notes issued in respect of A to F (+)", BASE),
		("5J", "Supplies declared through amendments (+)", BASE),
		("5K", "Supplies reduced through amendments (−)", BASE),
		("5L", "Sub-total (H to K)", total("5H", "5I", "5J", "5K")),
		("5M", "Turnover on which tax is not to be paid (G + L)", total("5G", "5L")),
		("5N", "Total turnover, advances included (4N + 5M − 4G)", total("4N", "5M", "-4G")),
	],
	"6": [
		("6A", "Total ITC availed through GSTR-3B (sum of Table 4(A))", BASE),
		("6A1", "ITC of the preceding year availed in this year's returns (bills dated before 1 April)", BASE),
		("6A2", "Net ITC of the year (A − A1)", total("6A", "-6A1")),
		("6B-inputs", "Inward supplies other than imports and reverse charge (services from SEZs included): inputs", BASE),
		("6B-capital", "Inward supplies other than imports and reverse charge: capital goods", BASE),
		("6B-services", "Inward supplies other than imports and reverse charge: input services", BASE),
		("6C-inputs", "Reverse charge, from unregistered persons: inputs", BASE),
		("6C-capital", "Reverse charge, from unregistered persons: capital goods", BASE),
		("6C-services", "Reverse charge, from unregistered persons: input services", BASE),
		("6D-inputs", "Reverse charge, from registered persons: inputs", BASE),
		("6D-capital", "Reverse charge, from registered persons: capital goods", BASE),
		("6D-services", "Reverse charge, from registered persons: input services", BASE),
		("6E-inputs", "Import of goods (supplies from SEZs included): inputs", BASE),
		("6E-capital", "Import of goods (supplies from SEZs included): capital goods", BASE),
		("6F", "Import of services (other than from SEZs)", BASE),
		("6G", "Input tax credit received from ISD", BASE),
		("6H", "ITC reclaimed under the Act (GSTR-3B 4(D)(1))", BASE),
		("6I", "Sub-total (B to H)", total("6B-inputs", "6B-capital", "6B-services", "6C-inputs", "6C-capital",
										   "6C-services", "6D-inputs", "6D-capital", "6D-services", "6E-inputs",
										   "6E-capital", "6F", "6G", "6H")),
		("6J", "Difference (I − A2)", total("6I", "-6A2")),
		("6K", "Transition credit through TRAN-I (typed by hand)", MANUAL),
		("6L", "Transition credit through TRAN-II (typed by hand)", MANUAL),
		("6M", "Any other ITC availed but not specified above (typed by hand)", MANUAL),
		("6N", "Sub-total (K to M)", total("6K", "6L", "6M")),
		("6O", "Total ITC availed (I + N)", total("6I", "6N")),
	],
	"7": [
		("7A", "As per rule 37 (not paid within 180 days): the reversal register and reversal journal entries naming it",
		 BASE),
		("7A1", "As per rule 37A (supplier's GSTR-3B not filed): the reversal register and reversal journal entries "
				"naming it", BASE),
		("7A2", "As per rule 38 (banking company's 50%): reversal journal entries naming it", BASE),
		("7B", "As per rule 39 (typed by hand)", MANUAL),
		("7C", "As per rule 42: the reversal register and reversal journal entries naming it (\"As per rules 42 & 43\" "
			   "naming neither rule included)", BASE),
		("7D", "As per rule 43: the reversal register and reversal journal entries naming it", BASE),
		("7E", "As per section 17(5): items blocked on the year's bills and 17(5) reversal journal entries", BASE),
		("7F", "Reversal of TRAN-I credit (typed by hand)", MANUAL),
		("7G", "Reversal of TRAN-II credit (typed by hand)", MANUAL),
		("7H", "Other reversals: ITC reversal journal entries of the year not in A to E", BASE),
		("7I", "Total ITC reversed (A to H)", total("7A", "7A1", "7A2", "7B", "7C", "7D", "7E", "7F", "7G", "7H")),
		("7J", "Net ITC available for utilisation (6O − 7I)", total("6O", "-7I")),
	],
	"8": [
		(
			"8A",
			"ITC as per GSTR-2B: B2B and credit / debit notes (amendments by their difference), not reverse charge, "
			"ITC available",
			BASE,
		),
		("8B", "ITC as per 6(B) and 6(H)", total("6B-inputs", "6B-capital", "6B-services", "6H")),
		(
			"8C",
			"ITC on the year's inward supplies (other than imports and reverse charge) availed in April–October of the "
			"next year",
			BASE,
		),
		(
			"8C-lapsed",
			"The year's bills claimed after October of the next year: lapsed under section 16(4), not in 8C",
			BASE,
		),
		("8D", "Difference A − (B + C)", total("8A", "-8B", "-8C")),
		("8E", "ITC available but not availed (typed by hand)", MANUAL),
		("8F", "ITC available but ineligible (typed by hand)", MANUAL),
		("8G", "IGST paid on import of goods, SEZ included: the year's Bills of Entry", BASE),
		("8H", "IGST credit availed on import of goods (as 6(E))", total("6E-inputs", "6E-capital")),
		("8I", "Difference (G − H)", total("8G", "-8H")),
		("8J", "ITC available but not availed on import of goods (equal to I)", total("8I")),
		("8K", "Total ITC to be lapsed in the year (E + F + J)", total("8E", "8F", "8J")),
	],
	"9": [
		("9-payable", "Tax payable (column 2): GSTR-3B 6.1, reverse charge included", BASE),
		("9-cash", "Paid through cash (column 3)", BASE),
		("9-itc", "Paid through ITC (columns 4–7), by the head of the tax paid", BASE),
		("9-unpaid", "Payable not paid: payable − cash − ITC", total("9-payable", "-9-cash", "-9-itc")),
		("9-interest-payable", "Interest payable (GSTR-3B 5.1)", BASE),
		("9-interest-paid", "Interest paid in cash (GSTR-3B 6.1)", BASE),
		("9-late-fee-payable", "Late fee payable (GSTR-3B 5.1)", BASE),
		("9-late-fee-paid", "Late fee paid in cash (GSTR-3B 6.1)", BASE),
	],
	"10": [
		(
			"10",
			"Supplies / tax increased in the next year up to October (+): GSTR-1 amendments (net per section) and "
			"debit notes on the year's invoices (the books)",
			BASE,
		)
	],
	"11": [
		(
			"11",
			"Supplies / tax reduced in the next year up to October (−): GSTR-1 amendments (net per section) and "
			"credit notes on the year's invoices (the books)",
			BASE,
		)
	],
	"12": [
		(
			"12",
			"Reversal of the year's ITC in the next year's returns up to October: the reversal register",
			BASE,
		)
	],
	"13": [("13", "The year's ITC availed in the next year up to October (as 8C)", total("8C"))],
	"14": [
		("14-payable", "Differential tax payable on 10 and 11 (10 + 11)", total("10", "11")),
		("14-paid", "Differential tax paid on 10 and 11 (typed by hand)", MANUAL),
	],
}
# Lines typed by hand: nil until typed, kept when the year is worked out again.
MANUAL_KEYS = frozenset({"6K", "6L", "6M", "7B", "7F", "7G", "8E", "8F", "14-paid"})


def _parse(ref: str) -> tuple[str, int]:
	return (ref[1:], -1) if ref.startswith("-") else (ref, 1)


def _combine(parts, sign_of) -> tuple[dict, str]:
	"""Column by column sum of the parts ({figures, source}); a column None in any part is None. The source names
	every part's ("Manual total" when all were typed by hand; never "Manual" alone: that marks a line to type)."""
	result = dict.fromkeys(COLUMNS, 0.0)
	sources = []
	for ref, part in parts:
		for column in COLUMNS:
			if result[column] is None:
				continue
			value = part.get(column)
			result[column] = None if value is None else flt(result[column] + sign_of(ref) * flt(value), 2)
		for source in (part.get("source") or "").split(" + "):
			if source and source not in sources:
				sources.append(source)
	named = [s for s in sources if s != MANUAL]
	source = " + ".join(named) if named else ("Manual total" if sources else None)
	if named and MANUAL in sources:
		source += " + Manual"
	return result, source


def resolve(spec, key: str, base_lines: dict, manual: dict, values: dict, lookup=None) -> dict:
	"""One line's figures and source: from the stored source lines, typed by hand, or worked out from lines before it
	(values; lookup(ref) for a line of another form)."""
	if spec == BASE:
		line = base_lines.get(key)
		return dict(line) if line else {**nothing(), "source": None}
	if spec == MANUAL:
		typed = manual.get(key)
		return {**figures(flt((typed or {}).get("taxable")), typed), "source": MANUAL, "manual": typed is not None}
	parts = [(ref, (lookup or values.get)(_parse(ref)[0]) or {**nothing(), "source": None}) for ref in spec[1]]
	result, source = _combine(parts, lambda ref: _parse(ref)[1])
	return {**result, "source": source}


def assemble(base: dict | None, manual: dict | None) -> tuple[dict, dict]:
	"""({table: [line]} in the form's order, {key: line}) from the stored source lines and the lines typed by hand."""
	base_lines = (base or {}).get("lines") or {}
	manual = manual or {}
	values, tables = {}, {}
	for table, layout in LAYOUT.items():
		columns = COLUMNS_OF.get(table, COLUMNS)
		out = []
		for key, label, spec in layout:
			line = resolve(spec, key, base_lines, manual, values)
			values[key] = line
			out.append(shape(key, label, line, columns))
		tables[table] = out
	hsn = (base or {}).get("hsn") or {}
	for table in HSN_TABLES:
		tables[table] = [shape(line["key"], line["label"], line, COLUMNS_OF[table]) for line in hsn.get(table) or []]
	return {table: tables[table] for table in TABLES}, values


def shape(key: str, label: str, line: dict, columns) -> dict:
	"""A line as the page reads it: {key, label, taxable, igst, cgst, sgst, cess, source, manual}; a column the table
	does not have is None."""
	return {
		"key": key,
		"label": label,
		**{c: (line.get(c) if c in columns else None) for c in COLUMNS},
		"source": line.get("source"),
		"manual": bool(line.get("manual")),
	}
