"""V5 (amber, area "reversal"; P1-5, audit 2026-12-13): a "Reversal Of ITC" journal entry booked with Reversal Type
"Others" whose remark names section 17(5) or Rule 38, posted in a GSTR-3B period still open (neither filed nor locked,
from the start period).

"Others" puts the reversal in GSTR-3B 4(B)(2), which the portal carries to the reclaimable balance (ECRS); a 17(5) or
Rule 38 reversal is permanent and belongs in 4(B)(1) (Circular 170/02/2022), which India Compliance reaches only through
"As per rules 42 & 43 of CGST Rules" (reversal.REASON_RULES). Read only: the list says which entries to re-label (a draft
before it is submitted; a submitted one cancelled and amended while its period is open). A period already filed is left
out: re-labelling cannot change a filed return. Journal entries of the reversal register (Rules 37 / 37A / 42 / 43, booked
here) are left out: their type follows their rule.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.reversal import (
	DOCTYPE,
	HEADS,
	REASON_OTHERS,
	REASON_RULES,
	REVERSAL_VOUCHER,
	issue,
	permanent_named,
)

JE_HEADS = {"igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess", "cess_non_advol": "cess"}


def found(gstins) -> list[dict]:
	"""The journal entries V5 lists: [{name, docstatus, gstin, period, posting_date, remark, named, amounts}], oldest
	first."""
	from accounts_intelligence.gst.reversal.book import _period_refusal

	gstins = list(gstins)
	if not gstins:
		return []
	booked_here = set(frappe.get_all(DOCTYPE, filters={"journal_entry": ["is", "set"]}, pluck="journal_entry"))
	entries = {}
	for row in frappe.db.sql(
		"""
		select je.name, je.docstatus, je.company_gstin, je.posting_date, je.user_remark, je.title,
			jea.gst_tax_type as tax_type, sum(jea.credit_in_account_currency - jea.debit_in_account_currency) as amount
		from `tabJournal Entry` je
		left join `tabJournal Entry Account` jea on jea.parent = je.name and jea.parenttype = 'Journal Entry'
			and ifnull(jea.gst_tax_type, '') != ''
		where je.company = %(company)s and je.company_gstin in %(gstins)s and je.docstatus in (0, 1)
			and je.voucher_type = %(voucher)s and ifnull(je.ineligibility_reason, '') = %(others)s
			and ifnull(je.is_opening, 'No') = 'No' and je.posting_date >= %(start)s
		group by je.name, je.docstatus, je.company_gstin, je.posting_date, je.user_remark, je.title, jea.gst_tax_type
		order by je.posting_date, je.name
		""",
		{"company": gst.site_company(), "gstins": gstins, "voucher": REVERSAL_VOUCHER, "others": REASON_OTHERS,
		 "start": periods.to_date(gst.start_period())},
		as_dict=True,
	):  # fmt: skip
		if row.name in booked_here:
			continue
		named = permanent_named(row.user_remark) or permanent_named(row.title)
		if not named:
			continue
		entry = entries.setdefault(row.name, {
			"name": row.name, "docstatus": row.docstatus, "gstin": row.company_gstin, "posting_date": row.posting_date,
			"remark": row.user_remark or row.title or "", "named": named, "amounts": dict.fromkeys(HEADS, 0.0),
		})  # fmt: skip
		head = JE_HEADS.get(row.tax_type)
		if head:
			entry["amounts"][head] = flt(entry["amounts"][head] + flt(row.amount), 2)
	out = []
	with periods.cached():
		for entry in entries.values():
			entry["period"] = periods.return_period(entry["gstin"], periods.period_of(entry["posting_date"]))
			if _period_refusal(entry["gstin"], entry["period"]) is None:  # still open: it can be re-labelled
				out.append(entry)
	return out


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""V5 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	out = []
	for entry in found(gstins):
		what = "section 17(5)" if entry["named"] == "17(5)" else entry["named"]
		total = sum(entry["amounts"].values())
		message = (
			f"{entry['name']} reverses ITC {gst.money(total)} under {what} (remark: \"{entry['remark'][:120]}\") with "
			f"Reversal Type \"Others\": GSTR-3B {entry['period']} puts it in 4(B)(2), the reversals that can be "
			f"reclaimed (carried to the ECRS), but a {what} reversal is permanent and belongs in 4(B)(1) (Circular "
			"170/02/2022)."
		)
		if entry["docstatus"] == 0:
			action = (
				f"Set the Reversal Type of {entry['name']} to \"{REASON_RULES}\" (India Compliance's 4(B)(1) option) "
				f"before you submit it; keep {what} in the remark."
			)
		else:
			action = (
				f"Cancel {entry['name']} and amend it with Reversal Type \"{REASON_RULES}\" (India Compliance's 4(B)(1) "
				f"option) while GSTR-3B {entry['period']} is open; keep {what} in the remark."
			)
		out.append(
			issue(
				"V5", entry["gstin"], entry["period"], message, action, severity="amber", section="current",
				reference_doctype="Journal Entry", reference_name=entry["name"], document=entry["name"],
				amounts=entry["amounts"],
			)
		)  # fmt: skip
	return out
