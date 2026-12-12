"""Sales side of GST control (spec round 2, section 4, area "sales"): GSTR-1 books against the filed return
(gstr1.py), e-invoice and e-way bill gaps (einvoice.py), HSN checks (hsn.py) and the block on sales documents of
a filed GSTR-1 period (block.py). Everything reads India Compliance's own fields and computations.

Helpers shared by those modules: the common issue dict, the GSTIN's filed GSTR-1 periods, an issue's section
(earlier once the GSTR-1 of its period is filed) and Sales Invoice tax per head (India Compliance's item fields).
"""

import frappe
from frappe.utils import flt, getdate

from accounts_intelligence.gst import periods

HEADS = ("igst", "cgst", "sgst", "cess")
IC_LOG = "GST Return Log"
GSTR1 = "GSTR1"  # India Compliance's return_type for GSTR-1 on GST Return Log


def issue(code, gstin, period, message, action, *, severity="red", section="current", reference_doctype=None,
		  reference_name=None, document=None, amounts=None, area="sales", **extra) -> dict:  # fmt: skip
	"""One issue in the common shape (red.py's items, issues.py's keys)."""
	return {
		"code": code,
		"area": area,
		"severity": severity,
		"section": section,
		"gstin": gstin,
		"period": period,
		"reference_doctype": reference_doctype,
		"reference_name": reference_name,
		"bill": None,
		"bill_doctype": None,
		"document": document,
		"amounts": {h: flt((amounts or {}).get(h), 2) for h in HEADS},
		"message": message,
		"action": action,
		"explained": False,
		"review": None,
		**extra,
	}


def filed_gstr1(gstin: str) -> dict:
	"""{GSTR-1 period: filing date (or None)} of the GSTIN's GSTR-1 returns India Compliance shows as Filed."""
	cache = getattr(frappe.local, "ai_gst_period_cache", None)
	key = ("gstr1_filed", gstin)
	if cache is not None and key in cache:
		return cache[key]
	value = {
		row.return_period: getdate(row.filing_date) if row.filing_date else None
		for row in frappe.get_all(
			IC_LOG,
			filters={"gstin": gstin, "return_type": GSTR1, "filing_status": "Filed"},
			fields=["return_period", "filing_date"],
		)
	}
	if cache is not None:
		cache[key] = value
	return value


def section(gstin: str, period: str | None) -> str:
	""""earlier" once the GSTR-1 of the period (its quarter for a quarterly filer) is filed, else "current"."""
	if not periods.is_valid(period):
		return "current"
	return "earlier" if periods.return_period(gstin, period) in filed_gstr1(gstin) else "current"


def invoice_heads(names) -> dict[str, dict]:
	"""{Sales Invoice: {igst, cgst, sgst, cess}} from India Compliance's per-item tax fields (one query; credit
	notes come out negative, as their items are)."""
	names = list(names)
	if not names:
		return {}
	rows = frappe.db.sql(
		"""
		select parent, sum(igst_amount) as igst, sum(cgst_amount) as cgst, sum(sgst_amount) as sgst,
			sum(cess_amount + cess_non_advol_amount) as cess
		from `tabSales Invoice Item`
		where parenttype = 'Sales Invoice' and parent in %(names)s
		group by parent
		""",
		{"names": names},
		as_dict=True,
	)
	return {r.parent: {h: flt(r[h], 2) for h in HEADS} for r in rows}


def document_fields(row) -> dict:
	"""What a screen shows of the Sales Invoice behind an issue: posting date, customer and grand total."""
	return {
		"posting_date": str(row.posting_date) if row.get("posting_date") else None,
		"customer_name": row.get("customer_name"),
		"grand_total": flt(row.get("grand_total"), 2),
	}


CHECK_CODES = ("E1", "E2", "E3", "E4", "E5", "H1", "H2", "H3")


def check_sources() -> list:
	"""The sales checks' sources (E1–E5, H1–H3), in screen order."""
	from accounts_intelligence.gst.sales import einvoice, hsn

	return [einvoice.items, hsn.items]


def checks(gstin: str | None = None, code: str | None = None) -> dict:
	"""{"counts": {E1..H3: n}, "rows": [issue]} of the company's GSTINs (or one); rows only of code when given,
	counts always whole."""
	from accounts_intelligence.gst import issues

	found = issues.with_reviews(
		[issues.normalise(item) for source in check_sources() for item in source(gstin)]
	)
	counts = dict.fromkeys(CHECK_CODES, 0)
	for item in found:
		counts[item["code"]] += 1
	return {"counts": counts, "rows": [i for i in found if not code or i["code"] == code]}
