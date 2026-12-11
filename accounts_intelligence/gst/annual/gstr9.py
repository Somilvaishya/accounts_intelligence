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

import frappe
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.annual import (
	COLUMNS,
	GSTR1_FILED,
	GSTR3B_FILED,
	HEADS,
	MANUAL,
	add,
	figures,
	heads_of,
	month_label,
	months,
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
	return {
		log.return_period: log
		for log in frappe.get_all(
			IC_LOG,
			filters={"gstin": gstin, "return_type": ic_type, "return_period": ["in", wanted]},
			fields=["name", "gstin", "return_period", "filing_status", "filing_date", "filing_preference", "filed",
					"modified"],
		)  # fmt: skip
	}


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
	for name, row in _amendments(data.get("summary")):
		values = heads_of(row)
		if name == "Advances Adjusted":
			values = {c: -flt(v) for c, v in values.items()}
		taxed = name in AMEND_TAXED or (name not in AMEND_UNTAXED and _has_tax(values))
		up = flt(values["taxable"]) + sum(flt(values[h]) for h in HEADS) >= 0
		if taxed:
			add(found["4K" if up else "4L"], values)
		else:
			add(found["5J" if up else "5K"], {"taxable": values["taxable"]})
	return found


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


def gstr1_side(gstin: str, year: int, day) -> dict:
	"""The year's filed GSTR-1 returns: {"lines": {line: figures | None}, "data": {period: filed data}, "complete": every
	return of the year filed with its figures here, "missing": [str]}."""
	from accounts_intelligence.gst.sales import gstr1

	wanted = months(year)
	logs = logs_of(gstin, "GSTR1", wanted)
	gstr1.has_filed_data([log for log in logs.values() if log.filing_status == "Filed"], [gstin])
	expected, quarters, iff = return_periods(gstin, wanted, logs)
	data, missing = {}, []
	for period in expected + iff:
		log = logs.get(period)
		if log and log.filing_status == "Filed" and log.has_data:
			content = gstr1.attached_json(log.name)
			if isinstance(content, dict):
				data[period] = content
	complete = True
	for period in expected:
		if period in data:
			continue
		complete = False
		if not is_over(period, day):
			continue
		log = logs.get(period)
		what = "filed, its figures are not downloaded" if log and log.filing_status == "Filed" else "not filed"
		missing.append(f"GSTR-1 {return_label(period, period in quarters)}: {what}.")
	lines = dict.fromkeys(OUTWARD_LINES)
	for period in sorted(data, key=periods.key):
		for line, values in outward(data[period]).items():
			lines[line] = add(lines[line] or zero(), values)
	return {"lines": lines, "data": data, "complete": complete, "missing": missing}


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
		if not absent or not is_over(period, day):
			continue
		name = f"GSTR-3B {return_label(period, period in quarters)}"
		if not log or log.filing_status != "Filed":
			missing.append(f"{name}: not filed.")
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


def tax_paid_lines(side: dict) -> dict:
	"""Table 9 (and 4G) from the year's filed GSTR-3B returns."""
	tables = side["tables"]
	return {
		"4G": _sum(tables, _part("3.1d")),
		"9-payable": _sum(tables, _payable),
		"9-cash": _sum(tables, _part("6.1", "cash", "tax")),
		"9-itc": _sum(tables, _itc_paid),
		"9-interest-payable": _sum(tables, _part("5.1", "interest")),
		"9-interest-paid": _sum(tables, _part("6.1", "cash", "interest")),
		"9-late-fee-payable": _sum(tables, _part("5.1", "late_fee")),
		"9-late-fee-paid": _sum(tables, _part("6.1", "cash", "late_fee")),
	}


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
	missing += outward_side["missing"] + inward_side["missing"]
	lines = {}
	for key, values in outward_side["lines"].items():
		lines[key] = _with_source(values, GSTR1_FILED)
	for key, values in tax_paid_lines(inward_side).items():
		lines[key] = _with_source(values, GSTR3B_FILED)
	facts = {
		"over": day > year_end(year),
		"gstr1": outward_side["complete"],
		**{f"3b:{table}": done for table, done in inward_side["complete"].items()},
	}
	return {"lines": lines, "facts": facts}, missing


def _with_source(values, source) -> dict:
	return {**(values if values is not None else nothing()), "source": source}


# ── the tables ──────────────────────────────────────────────────────────────

TABLES = ("4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "17", "18")
COLUMNS_OF = {"4": COLUMNS, "5": ("taxable",), "9": HEADS}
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
}
# Lines typed by hand: nil until typed, kept when the year is worked out again.
MANUAL_KEYS: dict[str, str] = {}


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
	return tables, values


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
