"""Excel downloads of the GST pages' tables: the rows the page shows, as a real .xlsx. Text stays text — a period
("012026"), a bill number or a GSTIN is never read as a number or a date, and a cell starting with "=" is never a
formula; numbers stay numbers."""

import io
import json
import re

import frappe
from frappe import _

MAX_ROWS = 100_000
MAX_COLUMNS = 100
MAX_TEXT = 32_767  # Excel's limit for one cell


def workbook(rows: list[list]) -> bytes:
	from openpyxl import Workbook

	book = Workbook()
	sheet = book.active
	sheet.title = "Sheet1"
	for r, row in enumerate(rows, start=1):
		for c, value in enumerate(row, start=1):
			if value is None or value == "":
				continue
			cell = sheet.cell(row=r, column=c)
			if isinstance(value, bool):
				cell.value = "Yes" if value else "No"
			elif isinstance(value, int | float):
				cell.value = value
			else:
				cell.value = str(value)[:MAX_TEXT]
				cell.data_type = "s"  # never a formula
				cell.number_format = "@"  # text: Excel keeps leading zeros and does not read a date into it
	out = io.BytesIO()
	book.save(out)
	return out.getvalue()


def parse(rows) -> list[list]:
	"""The rows as sent (a JSON list of lists of text, numbers or nothing), checked."""
	try:
		found = json.loads(rows) if isinstance(rows, str) else rows
	except ValueError:
		found = None
	if not isinstance(found, list) or not all(isinstance(r, list) for r in found):
		frappe.throw(_("The rows to export are not a table."))
	if len(found) > MAX_ROWS or any(len(r) > MAX_COLUMNS for r in found):
		frappe.throw(_("At most {0} rows of {1} columns can be exported at once.").format(MAX_ROWS, MAX_COLUMNS))
	for row in found:
		if any(not (v is None or isinstance(v, str | int | float | bool)) for v in row):
			frappe.throw(_("A cell to export is neither text nor a number."))
	return found


def filename(name: str) -> str:
	stem = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "export").strip()).strip("-.") or "export"
	stem = re.sub(r"\.(csv|xlsx)$", "", stem, flags=re.I)
	return f"{stem[:80]}.xlsx"
