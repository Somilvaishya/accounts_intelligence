"""Annual return GSTR-9 and reconciliation statement GSTR-9C (spec round 2, sections 2.9 and 4: Y1, Y2; area "annual").

For each GSTIN and financial year: GSTR-9 built from what was filed and claimed (gstr9.py), GSTR-9C reconciling the
books with it (gstr9c.py), where the year's returns disagree with each other or the books with GSTR-9 (Y1, Y2), kept
in an Accounts Intelligence GST Annual record per GSTIN and year (year.py: worked out on request or by the daily job,
read as stored).

Every line says what it was built from (SOURCES). A line whose source data is missing altogether is None, never 0; a
line built from part of the year (some returns not filed or not downloaded) shows what is here, and the year is not
complete, its "missing" naming each return and month absent. Lines typed by hand (Manual) are nil until typed and are
kept when the year is worked out again.
"""

import calendar
import datetime

from frappe.utils import flt

DOCTYPE = "Accounts Intelligence GST Annual"
AREA = "annual"
HEADS = ("igst", "cgst", "sgst", "cess")
COLUMNS = ("taxable", *HEADS)

GSTR1_FILED, GSTR3B_FILED, REGISTER, GSTR2B, BOOKS, MANUAL = (
	"GSTR-1 filed", "GSTR-3B filed", "Register", "GSTR-2B", "Books", "Manual",
)  # fmt: skip
SOURCES = (GSTR1_FILED, GSTR3B_FILED, REGISTER, GSTR2B, BOOKS, MANUAL)


# ── the financial year ──────────────────────────────────────────────────────


def parse_fy(fy: str) -> int:
	"""The first calendar year of "2026-2027" (or "2026-27"); refuses anything else."""
	from accounts_intelligence.gst.reversal import rule42

	return rule42.parse_fy(fy)


def fy_label(year: int) -> str:
	return f"{year}-{year + 1}"


def name_of(gstin: str, year: int) -> str:
	return f"{gstin}-{fy_label(year)}"


def months(year: int) -> list[str]:
	"""April to March of the year, as periods (MMYYYY)."""
	return [f"{m:02d}{year}" for m in range(4, 13)] + [f"{m:02d}{year + 1}" for m in range(1, 4)]


def next_window(year: int) -> list[str]:
	"""April to October of the next year: the returns that can still carry the year's supplies and credit. Section
	16(4) ends credit of the year on 30 November of the next (the October GSTR-3B, due 20 November, is the last
	return before it); sections 34(2) and 37(3) end its amendments on the same day (the October GSTR-1)."""
	return [f"{m:02d}{year + 1}" for m in range(4, 11)]


def year_end(year: int) -> datetime.date:
	return datetime.date(year + 1, 3, 31)


def due_date(year: int) -> datetime.date:
	"""GSTR-9 and GSTR-9C are due on 31 December after the year (section 44, rule 80)."""
	return datetime.date(year + 1, 12, 31)


def month_label(period: str) -> str:
	"""Nov 2026 for 112026."""
	return f"{calendar.month_abbr[int(period[:2])]} {period[2:]}"


def quarter_end(period: str) -> str:
	month = int(period[:2])
	return f"{((month - 1) // 3 + 1) * 3:02d}{period[2:]}"


def return_label(period: str, quarterly: bool) -> str:
	"""Nov 2026, or Jul–Sep 2026 for a quarter."""
	if not quarterly:
		return month_label(period)
	first = int(period[:2]) - 2
	return f"{calendar.month_abbr[first]}–{calendar.month_abbr[int(period[:2])]} {period[2:]}"


# ── figures ─────────────────────────────────────────────────────────────────


def figures(taxable=None, heads=None) -> dict:
	"""{taxable, igst, cgst, sgst, cess}: heads not given are 0, a taxable value not given is None."""
	return {"taxable": None if taxable is None else flt(taxable, 2), **{h: flt((heads or {}).get(h), 2) for h in HEADS}}


def zero(taxable: bool = True) -> dict:
	return figures(0 if taxable else None)


def nothing() -> dict:
	"""Every column None: the source data is not here."""
	return dict.fromkeys(COLUMNS)


def add(target: dict, values, sign: int = 1) -> dict:
	"""Add values into target, column by column, in place (a column None in target stays None); returns target."""
	for column in COLUMNS:
		if target.get(column) is None:
			continue
		target[column] = flt(flt(target[column]) + sign * flt((values or {}).get(column)), 2)
	return target


def heads_of(row: dict, prefix: str = "total_", suffix: str = "_amount") -> dict:
	"""India Compliance's total_* fields of a GSTR-1 row as {taxable, igst, cgst, sgst, cess}."""
	return figures(
		flt(row.get(f"{prefix}taxable_value")),
		{h: flt(row.get(f"{prefix}{h}{suffix}")) for h in HEADS},
	)


def differs(values, tolerance: float, columns=HEADS) -> bool:
	return any(abs(flt((values or {}).get(c))) >= tolerance for c in columns if (values or {}).get(c) is not None)


def issue(code, gstin, period, message, action, **kwargs) -> dict:
	"""One issue of the annual area in the common shape."""
	from accounts_intelligence.gst.sales import issue as common

	return common(code, gstin, period, message, action, area=AREA, **kwargs)
