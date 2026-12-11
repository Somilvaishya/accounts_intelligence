"""E-invoice and e-way bill gaps on Sales Invoices (spec round 2, section 4, E1–E5), from India Compliance's own
fields: irn and einvoice_status, ewaybill and e_waybill_status. India Compliance sets each status to "Pending" on
submit only where e-invoicing or the e-way bill applies, "Not Applicable" otherwise, so applicability is its call.

	E1  submitted, no IRN, e-invoice Pending or Auto-Retry: amber up to 30 days after the posting date, red after
	    (the portal refuses an IRN for an invoice older than 30 days when AATO is ₹10 Cr or more)
	E2  e-invoice Failed (submitted) or Pending Cancellation
	E3  cancelled invoice whose e-invoice is still Generated / Manually Generated (a live IRN)
	E4  submitted, no e-way bill, e-way bill Pending, Failed or Auto-Retry
	E5  cancelled invoice with an e-way bill not Cancelled / Manually Cancelled
From the start period, opening invoices left out; one query for the company's GSTINs.
"""

import frappe
from frappe.utils import date_diff, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.sales import document_fields, invoice_heads, issue, section

CODES = ("E1", "E2", "E3", "E4", "E5")
E1_DAYS = 30
LIVE_IRN = ("Generated", "Manually Generated")
WAYBILL_CANCELLED = ("Cancelled", "Manually Cancelled")


def items(gstin: str | None = None, today=None) -> list[dict]:
	"""Every E1–E5 issue of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	if not gstins:
		return []
	day = getdate(today) if today else getdate()
	rows = frappe.db.sql(
		"""
		select name, company_gstin, posting_date, docstatus, customer_name, grand_total, irn, einvoice_status,
			ewaybill, e_waybill_status
		from `tabSales Invoice`
		where company_gstin in %(gstins)s and docstatus in (1, 2) and posting_date >= %(start)s
			and ifnull(is_opening, 'No') != 'Yes'
			and (
				(docstatus = 1 and ifnull(irn, '') = '' and einvoice_status in ('Pending', 'Auto-Retry'))
				or (docstatus = 1 and einvoice_status = 'Failed')
				or einvoice_status = 'Pending Cancellation'
				or (docstatus = 2 and einvoice_status in %(live_irn)s)
				or (docstatus = 1 and ifnull(ewaybill, '') = '' and e_waybill_status in ('Pending', 'Failed', 'Auto-Retry'))
				or (docstatus = 2 and ifnull(ewaybill, '') != '' and ifnull(e_waybill_status, '') not in %(cancelled)s)
			)
		order by posting_date, name
		""",
		{
			"gstins": gstins,
			"start": periods.to_date(gst.start_period()),
			"live_irn": LIVE_IRN,
			"cancelled": WAYBILL_CANCELLED,
		},
		as_dict=True,
	)
	heads = invoice_heads(r.name for r in rows)
	out = []
	for row in rows:
		gstin_, name = row.company_gstin, row.name
		period = periods.return_period(gstin_, periods.period_of(row.posting_date))

		def add(code, message, action, severity="red"):
			out.append(
				issue(
					code, gstin_, period, message, action, severity=severity, section=section(gstin_, period),
					reference_doctype="Sales Invoice", reference_name=name, document=name,
					amounts=heads.get(name), **document_fields(row),
				)
			)  # fmt: skip

		status, waybill = row.einvoice_status, row.e_waybill_status
		if row.docstatus == 1 and not row.irn and status in ("Pending", "Auto-Retry"):
			age = date_diff(day, row.posting_date)
			add(
				"E1",
				f"{name} has no IRN (e-invoice {status}, {age} days after its date).",
				f"Generate the e-invoice of {name}: the portal refuses an IRN for an invoice older than "
				f"{E1_DAYS} days when the turnover is ₹10 Cr or more.",
				severity="amber" if age <= E1_DAYS else "red",
			)
		if (row.docstatus == 1 and status == "Failed") or status == "Pending Cancellation":
			if status == "Failed":
				add("E2", f"The e-invoice of {name} failed.", f"Correct {name} and generate its e-invoice again.")
			else:
				add(
					"E2",
					f"The e-invoice cancellation of {name} is pending.",
					f"Cancel the IRN of {name} on the portal (within 24 hours of its generation), or record it as "
					"manually cancelled.",
				)
		if row.docstatus == 2 and status in LIVE_IRN:
			add(
				"E3",
				f"{name} is cancelled but its IRN{' ' + row.irn if row.irn else ''} is still live ({status}).",
				f"Cancel the IRN of {name} (the portal allows 24 hours), or issue a credit note against it.",
			)
		if row.docstatus == 1 and not row.ewaybill and waybill in ("Pending", "Failed", "Auto-Retry"):
			add(
				"E4",
				f"{name} has no e-way bill (e-way bill {waybill}).",
				f"Generate the e-way bill of {name}, or mark it not applicable if the goods did not move.",
			)
		if row.docstatus == 2 and row.ewaybill and waybill not in WAYBILL_CANCELLED:
			add(
				"E5",
				f"{name} is cancelled but its e-way bill {row.ewaybill} is not ({waybill or 'no status'}).",
				f"Cancel e-way bill {row.ewaybill} (the portal allows 24 hours), or record it as manually cancelled.",
			)
	return out
