"""Input service distribution (spec round 2, sections 2.8 and 4 I1, I2; area "isd"), on India Compliance's ISD doctypes.

As distributor: a company GSTIN whose company address is of GST category "Input Service Distributor" is an ISD
registration. Per period (month) from the start period:
	received     the tax on its Purchase Invoices posted in the month, per head (all of it: ineligible credit is
	             distributed as ineligible; returns negative)
	distributed  what its submitted ISD Distribution Invoices posted in the month distributed (ISD Source Item
	             distributed_*, per head of the source; cess with non ad valorem cess; credit notes negative)
	I1 red       received − distributed at least the tolerance on a head once the month is over: rule 39(1)(a) of the
	             CGST Rules has the credit distributed in the month it is available, so a later distribution does not
	             clear the month (the later month shows the negative difference)
As recipient: ISD documents in GSTR-2B (GST Inward Supply, classification ISD / ISDA, downloaded from GSTR-2B) per
GSTIN and GSTR-2B period, against the submitted ISD Recipient Invoices linked to them (their tax rows):
	I2 red       a document with no submitted ISD Recipient Invoice linked (the register's R-codes cover the claim)
A company with no ISD registration and no ISD credit received lists nothing and raises nothing.
"""

import frappe
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.other import HEADS, ISD, add, differs, heads, heads_text, issue, zero

CATEGORY = "Input Service Distributor"
CLASSIFICATIONS = ("ISD", "ISDA")
CREDIT_NOTE = "ISD Credit Note"


def isd_gstins() -> list[str]:
	"""The company's own GSTINs registered as input service distributor (by their company address)."""
	company = gst.site_company()
	if not company:
		return []
	own = set(gst.company_gstins(company))
	found = frappe.db.sql_list(
		"""
		select distinct address.gstin
		from `tabAddress` address
		join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where link.link_doctype = 'Company' and link.link_name = %s and address.gst_category = %s
			and ifnull(address.gstin, '') != '' and address.disabled = 0
		order by address.gstin
		""",
		(company, CATEGORY),
	)
	return [g for g in found if g in own]


def _received(gstins, start) -> dict:
	found = {}
	for row in frappe.db.sql(
		"""
		select pi.company_gstin, date_format(pi.posting_date, '%%m%%Y') as period, sum(item.igst_amount) as igst,
			sum(item.cgst_amount) as cgst, sum(item.sgst_amount) as sgst,
			sum(ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0)) as cess, min(pi.name) as first
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		where pi.company = %(company)s and pi.company_gstin in %(gstins)s and pi.docstatus = 1 and pi.posting_date >= %(start)s
		group by pi.company_gstin, date_format(pi.posting_date, '%%m%%Y')
		""",
		{"company": gst.site_company(), "gstins": gstins, "start": start},
		as_dict=True,
	):  # fmt: skip
		found[(row.company_gstin, row.period)] = (heads(row), row.first)
	return found


def _distributed(gstins, start) -> dict:
	found = {}
	for row in frappe.db.sql(
		"""
		select inv.company_gstin, date_format(inv.posting_date, '%%m%%Y') as period, inv.is_credit_note,
			sum(src.distributed_igst) as igst, sum(src.distributed_cgst) as cgst, sum(src.distributed_sgst) as sgst,
			sum(ifnull(src.distributed_cess, 0) + ifnull(src.distributed_cess_non_advol, 0)) as cess
		from `tabISD Distribution Invoice` inv
		join `tabISD Source Item` src on src.parent = inv.name and src.parenttype = 'ISD Distribution Invoice'
		where inv.company = %(company)s and inv.company_gstin in %(gstins)s and inv.docstatus = 1
			and inv.posting_date >= %(start)s
		group by inv.company_gstin, date_format(inv.posting_date, '%%m%%Y'), inv.is_credit_note
		""",
		{"company": gst.site_company(), "gstins": gstins, "start": start},
		as_dict=True,
	):  # fmt: skip
		total = found.setdefault((row.company_gstin, row.period), zero())
		values = {h: abs(flt(row[h])) for h in HEADS}
		add(total, values, -1 if row.is_credit_note else 1)
	return found


def distributor(gstins, today=None) -> list[dict]:
	"""One row per ISD GSTIN and month with anything received or distributed."""
	gstins = [g for g in gstins if g in isd_gstins()]
	if not gstins:
		return []
	start = periods.to_date(gst.start_period())
	received, distributed = _received(gstins, start), _distributed(gstins, start)
	rows = []
	for gstin, period in sorted(set(received) | set(distributed), key=lambda k: (k[0], periods.key(k[1]))):
		got, first = received.get((gstin, period)) or (zero(), None)
		out = distributed.get((gstin, period)) or zero()
		rows.append({"gstin": gstin, "period": period, "received": got, "distributed": out,
					 "difference": add(heads(got), out, -1), "first_bill": first})  # fmt: skip
	return rows


def recipient(gstins) -> list[dict]:
	"""One row per GSTIN and GSTR-2B period with ISD credit in GSTR-2B."""
	if not gstins:
		return []
	documents = frappe.db.sql(
		"""
		select name, company_gstin, return_period_2b, doc_type, link_doctype, link_name, igst, cgst, sgst, cess
		from `tabGST Inward Supply`
		where company_gstin in %(gstins)s and classification in %(classes)s and is_downloaded_from_2b = 1
		order by name
		""",
		{"gstins": list(gstins), "classes": CLASSIFICATIONS},
		as_dict=True,
	)
	start = periods.key(gst.start_period())
	documents = [d for d in documents if periods.is_valid(d.return_period_2b) and periods.key(d.return_period_2b) >= start]
	linked = {d.link_name for d in documents if d.link_doctype == "ISD Recipient Invoice" and d.link_name}
	invoices = {}
	if linked:
		for row in frappe.db.sql(
			"""
			select inv.name, inv.is_credit_note, tax.gst_tax_type, sum(tax.tax_amount) as amount
			from `tabISD Recipient Invoice` inv
			join `tabISD Tax Item` tax on tax.parent = inv.name and tax.parenttype = 'ISD Recipient Invoice'
			where inv.name in %(names)s and inv.docstatus = 1
			group by inv.name, inv.is_credit_note, tax.gst_tax_type
			""",
			{"names": list(linked)},
			as_dict=True,
		):
			found = invoices.setdefault(row.name, zero())
			head = "cess" if row.gst_tax_type in ("cess", "cess_non_advol") else row.gst_tax_type
			if head in found:
				found[head] = flt(found[head] + (-abs(flt(row.amount)) if row.is_credit_note else flt(row.amount)), 2)
	rows = {}
	for doc in documents:
		row = rows.setdefault((doc.company_gstin, doc.return_period_2b), {
			"gstin": doc.company_gstin, "period": doc.return_period_2b, "in_2b": zero(), "booked": zero(), "missing": [],
		})  # fmt: skip
		add(row["in_2b"], {h: abs(flt(doc[h])) for h in HEADS}, -1 if doc.doc_type == CREDIT_NOTE else 1)
		if doc.link_doctype == "ISD Recipient Invoice" and doc.link_name in invoices:
			add(row["booked"], invoices[doc.link_name])
		else:
			row["missing"].append(doc.name)
		row.setdefault("_documents", {})[doc.name] = doc
	return [rows[k] for k in sorted(rows, key=lambda k: (k[0], periods.key(k[1])))]


def view(gstin: str | None = None, today=None) -> dict:
	"""api.isd: {"distributor", "recipient"}."""
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	received = recipient(gstins)
	for row in received:
		row.pop("_documents", None)
	return {"distributor": distributor(gstins, today), "recipient": received}


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""I1 and I2 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	from accounts_intelligence.gst.reversal.rule37 import section

	today = getdate(today) if today else periods.today()
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	tolerance = gst.tolerance()
	out = []
	with periods.cached():
		for row in distributor(gstins, today):
			over = today > getdate(get_last_day(periods.to_date(row["period"])))
			short = {h: max(row["difference"][h], 0) for h in HEADS}
			if not over or not differs(short, tolerance):
				continue
			out.append(issue(
				"I1", row["gstin"], row["period"],
				f"ISD credit received on {row['gstin']} in {row['period']} ({heads_text(row['received'])}) is not fully "
				f"distributed that month: distributed {heads_text(row['distributed'])}, left {heads_text(short)}.",
				"Distribute it with ISD Distribution Invoices (credit is distributed in the month it is received: rule "
				"39(1)(a) of the CGST Rules), and file GSTR-6 with it.",
				ISD, severity="red", section=section(row["gstin"], periods.return_period(row["gstin"], row["period"])),
				reference_doctype="Purchase Invoice", reference_name=row["first_bill"], amounts=short,
			))  # fmt: skip
		for row in recipient(gstins):
			for name in row["missing"]:
				doc = row["_documents"][name]
				period = periods.return_period(row["gstin"], row["period"])
				amounts = {h: abs(flt(doc[h])) for h in HEADS}
				out.append(issue(
					"I2", row["gstin"], row["period"],
					f"ISD credit {name} in GSTR-2B {row['period']} ({heads_text(amounts)}) has no ISD Recipient Invoice "
					"booked: the credit is not in the books.",
					"Book an ISD Recipient Invoice for it and link it (IMS & matching).",
					ISD, severity="red", section=section(row["gstin"], period), reference_doctype="GST Inward Supply",
					reference_name=name, document=name, amounts=amounts,
				))  # fmt: skip
	return out
