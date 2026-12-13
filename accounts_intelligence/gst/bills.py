"""Which chain a bill follows, and its ITC per tax head.

A bill's class decides what must be true before it can be claimed (spec section 5.1). Its ITC is the tax on
items that are not marked ineligible (17(5) and the like go into GSTR-3B 4A and 4B(1) alike and net to
zero), per head: IGST, CGST, SGST and cess (ad valorem plus non ad valorem). Returns carry negative amounts.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst

RD_B2B = "RD - B2B"
RD_SEZ = "RD - SEZ / UIN / Overseas goods"
IMPORTS = "RD - Imports"
ISD = "RD - ISD"
RCM_IMPORT_SERVICE = "RCM - import of services"
RCM_REGISTERED = "RCM - registered"
RCM_UNREGISTERED = "RCM - unregistered"
POS_RESTRICTED = "RD - PoS-restricted"
NO_ITC = "URD / Composition / no ITC"

CLAIMABLE = frozenset({RD_B2B, RD_SEZ, IMPORTS, ISD, RCM_IMPORT_SERVICE, RCM_REGISTERED, RCM_UNREGISTERED})

# India Compliance's B2B matching set (purchase_reconciliation_tool/__init__.py), plus Deemed Export, which
# GSTR-2B also reports under B2B.
B2B_CATEGORIES = frozenset(
	{"Registered Regular", "Tax Deductor", "Tax Collector", "Input Service Distributor", "Deemed Export"}
)
SEZ_CATEGORIES = frozenset({"SEZ", "Overseas", "UIN Holders"})
POS_REASON = "ITC restricted due to PoS rules"

ROW_3B = {
	"Import Of Goods": "IMPG",
	"Import Of Service": "IMPS",
	"ITC on Reverse Charge": "ISRC",
	"Input Service Distributor": "ISD",
}

HEADS = ("igst", "cgst", "sgst", "cess")

FIELDS = (
	"name",
	"docstatus",
	"company",
	"company_gstin",
	"posting_date",
	"is_opening",
	"itc_claim_period",
	"ai_itc_status",
	"ai_itc_claimed_in",
	"ai_itc_claim_source",
	"ai_itc_defer_reason",
	"ai_itc_defer_note",
	"amended_from",
	# Purchase Invoice
	"supplier",
	"supplier_name",
	"bill_no",
	"bill_date",
	"supplier_gstin",
	"gst_category",
	"is_reverse_charge",
	"is_return",
	"return_against",
	"ineligibility_reason",
	"itc_classification",
	# Bill of Entry
	"bill_of_entry_no",
	"bill_of_entry_date",
	# ISD Recipient Invoice
	"party_gstin",
	"is_ineligible_for_itc",
)

ITEM_TABLE = {"Purchase Invoice": "Purchase Invoice Item", "Bill of Entry": "Bill of Entry Item"}


def load(doctype: str, names) -> dict[str, frappe._dict]:
	"""The bills with the fields the register needs, their ITC per head, class and GSTR-3B row. Inside periods.once()
	(read-only work: Home) each bill is read once, whatever asks for it."""
	names = list(dict.fromkeys(names or []))
	if not names:
		return {}
	memo = getattr(frappe.local, "ai_gst_once", None)
	if memo is not None:
		known, gone = memo.setdefault(("bills", doctype), ({}, set()))
		wanted = [n for n in names if n not in known and n not in gone]
		if wanted:
			found = _load(doctype, wanted)
			known.update(found)
			gone.update(n for n in wanted if n not in found)
		return {n: known[n] for n in names if n in known}
	return _load(doctype, names)


def _load(doctype: str, names: list) -> dict[str, frappe._dict]:
	columns = set(frappe.get_meta(doctype).get_valid_columns())
	fields = [f for f in FIELDS if f in columns]
	rows = frappe.get_all(doctype, filters={"name": ["in", names]}, fields=fields)
	result = {}
	itc = _itc(doctype, [r.name for r in rows], {r.name: r for r in rows})
	for row in rows:
		row.doctype = doctype
		found = itc.get(row.name) or {}
		row.itc = {h: found.get(h, 0) for h in HEADS}
		row.tax = found.get("tax") or dict.fromkeys(HEADS, 0)
		row.taxable = flt(found.get("taxable"), 2)  # the taxable value of the bill's GST items (ISD: none)
		row.cls = classify(doctype, row)
		row.row_3b = row_3b(doctype, row)
		result[row.name] = row
	return result


def _itc(doctype: str, names: list[str], rows: dict) -> dict[str, dict]:
	if not names:
		return {}
	if doctype == "ISD Recipient Invoice":
		taxes = frappe.get_all(
			"ISD Tax Item",
			filters={"parenttype": doctype, "parent": ["in", names]},
			fields=["parent", "gst_tax_type", "tax_amount"],
		)
		by_parent = {}
		for tax in taxes:
			by_parent.setdefault(tax.parent, []).append(tax)
		return {
			name: {
				**isd_itc(rows[name], by_parent.get(name, [])),
				"tax": isd_itc({}, by_parent.get(name, [])),
			}
			for name in names
		}

	table = ITEM_TABLE[doctype]
	eligible = "ifnull(is_ineligible_for_itc, 0) = 0"
	sums = frappe.db.sql(
		f"""
		select parent,
			sum(case when {eligible} then igst_amount else 0 end) as igst,
			sum(case when {eligible} then cgst_amount else 0 end) as cgst,
			sum(case when {eligible} then sgst_amount else 0 end) as sgst,
			sum(case when {eligible} then ifnull(cess_amount, 0) + ifnull(cess_non_advol_amount, 0) else 0 end) as cess,
			sum(igst_amount) as tax_igst,
			sum(cgst_amount) as tax_cgst,
			sum(sgst_amount) as tax_sgst,
			sum(ifnull(cess_amount, 0) + ifnull(cess_non_advol_amount, 0)) as tax_cess,
			sum(ifnull(taxable_value, 0)) as taxable
		from `tab{table}`
		where parenttype = %(doctype)s and parent in %(names)s
		group by parent
		""",
		{"doctype": doctype, "names": names},
		as_dict=True,
	)
	return {
		s.parent: {
			**{h: flt(s[h], 2) for h in HEADS},
			"tax": {h: flt(s[f"tax_{h}"], 2) for h in HEADS},
			"taxable": flt(s.taxable, 2),
		}
		for s in sums
	}


def isd_itc(row, taxes) -> dict:
	"""ITC of an ISD Recipient Invoice from its tax rows; nothing when the whole invoice is ineligible."""
	result = dict.fromkeys(HEADS, 0)
	if row.get("is_ineligible_for_itc"):
		return result
	for tax in taxes:
		head = "cess" if tax.gst_tax_type in ("cess", "cess_non_advol") else tax.gst_tax_type
		if head in result:
			result[head] = flt(result[head] + flt(tax.tax_amount), 2)
	return result


def has_itc(row) -> bool:
	return any(abs(flt((row.get("itc") or {}).get(h))) >= 0.005 for h in HEADS)


def classify(doctype: str, row) -> str:
	"""The bill's class, in the order of spec section 5.1: the first rule that fits decides."""
	if not has_itc(row):
		return NO_ITC
	if doctype == "Bill of Entry":
		return IMPORTS
	if doctype == "ISD Recipient Invoice":
		return ISD
	if row.get("ineligibility_reason") == POS_REASON:
		return POS_RESTRICTED
	category = row.get("gst_category")
	if row.get("is_reverse_charge"):
		if category == "Overseas" or row.get("itc_classification") == "Import Of Service":
			return RCM_IMPORT_SERVICE
		if category == "Unregistered" or not row.get("supplier_gstin"):
			return RCM_UNREGISTERED
		return RCM_REGISTERED
	if category in B2B_CATEGORIES:
		return RD_B2B
	if category in SEZ_CATEGORIES:
		return RD_SEZ
	return NO_ITC


def row_3b(doctype: str, row) -> str:
	"""The GSTR-3B Table 4A row the bill's ITC is reported in."""
	if doctype == "Bill of Entry":
		return "IMPG"
	if doctype == "ISD Recipient Invoice":
		return "ISD"
	return ROW_3B.get(row.get("itc_classification"), "OTH")


def is_controlled(doctype: str, row) -> bool:
	"""The register decides this bill's claim, and India Compliance's ITC Claim Period follows it: a claimable bill of
	the site company, not an opening entry, whose company GSTIN is one of the company's own (round 3, R5: a blank one,
	or another PAN's GSTIN on a company address, is left to India Compliance) and not an input service distributor's
	(R7)."""
	return (
		row.get("cls") in CLAIMABLE
		and (row.get("is_opening") or "No") != "Yes"
		and row.get("company") == gst.site_company()
		and gst.enabled()
		and gst.is_own_gstin(row.get("company_gstin"))
		and not gst.is_isd(row.get("company_gstin"))  # R7: an ISD distributes its credit, it does not claim it
	)


def row_from_doc(doc) -> frappe._dict:
	"""The same row load() gives, built from a bill in memory (during its own save, before the database has it)."""
	row = frappe._dict({f: doc.get(f) for f in FIELDS})
	row.doctype = doc.doctype
	if doc.doctype == "ISD Recipient Invoice":
		row.itc = isd_itc(row, doc.get("taxes") or [])
	else:
		itc = dict.fromkeys(HEADS, 0)
		for item in doc.get("items") or []:
			if item.get("is_ineligible_for_itc"):
				continue
			itc["igst"] += flt(item.get("igst_amount"))
			itc["cgst"] += flt(item.get("cgst_amount"))
			itc["sgst"] += flt(item.get("sgst_amount"))
			itc["cess"] += flt(item.get("cess_amount")) + flt(item.get("cess_non_advol_amount"))
		row.itc = {h: flt(v, 2) for h, v in itc.items()}
	row.cls = classify(doc.doctype, row)
	row.row_3b = row_3b(doc.doctype, row)
	return row
