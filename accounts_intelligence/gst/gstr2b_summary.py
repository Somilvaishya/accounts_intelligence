"""GSTR-2B's own summary against the GSTR-2B documents downloaded (P2-4): one line per GSTIN and month, "GSTR-2B
documents = GSTR-2B summary", bucket by bucket; a difference is R17 (amber): documents missing from the download, or
extra in it, are missing from (or extra in) every check that reads GSTR-2B.

The summary is GSTN's itcsumm, which India Compliance keeps as received in the month's GST Return Log (raw_gov_data,
read with its own get_raw_return_data, on India Compliance 16.10 and 16.12) and does not read. Its blocks and parts:
	itcavl.nonrevsup    4(A)(5): invoices, debit notes, e-commerce and their amendments, not reverse charge
	itcavl.revsup       4(A)(3): reverse charge
	itcavl.imports      4(A)(1): imports (IMPG, IMPGSEZ)
	itcavl.isdsup       4(A)(4): ISD
	itcavl.othersup     credit notes (and ISD credit notes), to be netted off
	itcunavl.*          ITC not available (4(D)(2)): its credit notes (othersup) apart
The documents are GST Inward Supply rows India Compliance saved from that GSTR-2B (is_downloaded_from_2b, its month in
return_period_2b), each in the bucket GSTN counts it in; an amendment counts as amended less its original (GSTR-2B's
amendment tables carry the difference), its original found by supplier GSTIN and bill number. GSTN's itcrev (rule 37A
reversals) has no documents India Compliance keeps: it is shown, not compared. Nothing here writes.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import periods

HEADS = ("igst", "cgst", "sgst", "cess")
INWARD = "GST Inward Supply"
LABEL = "GSTR-2B documents = GSTR-2B summary"
TIES, DIFFERS, NOT_KNOWN = "ties", "differs", "not_known"
CREDIT_NOTES = ("Credit Note", "ISD Credit Note")
AMENDED = {"B2BA": "B2B", "CDNRA": "CDNR", "ECOMA": "ECOM", "ISDA": "ISD"}
# key, label, the summary's (block, parts) it is read from
BUCKETS = (
	("nonrev", "4(A)(5) other than reverse charge: invoices, debit notes, e-commerce (ITC available)",
	 ("itcavl", ("nonrevsup",))),
	("rcm", "4(A)(3) reverse charge (ITC available)", ("itcavl", ("revsup",))),
	("imports", "4(A)(1) imports (ITC available)", ("itcavl", ("imports",))),
	("isd", "4(A)(4) ISD (ITC available)", ("itcavl", ("isdsup",))),
	("credit_notes", "Credit notes to net off (ITC available)", ("itcavl", ("othersup",))),
	("unavailable", "ITC not available, 4(D)(2)", ("itcunavl", ("nonrevsup", "revsup", "imports", "isdsup"))),
	("unavailable_credit_notes", "Credit notes, ITC not available", ("itcunavl", ("othersup",))),
)  # fmt: skip
BUCKET_LABEL = {key: label for key, label, _parts in BUCKETS}


def _zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def _add(target, values, sign=1):
	for h in HEADS:
		target[h] = flt(flt(target[h]) + sign * flt((values or {}).get(h)), 2)
	return target


def bucket_of(doc) -> str:
	"""The summary bucket GSTN counts a GSTR-2B document in."""
	credit_note = doc.doc_type in CREDIT_NOTES
	if doc.itc_availability == "No":
		return "unavailable_credit_notes" if credit_note else "unavailable"
	if credit_note:
		return "credit_notes"
	if doc.classification in ("IMPG", "IMPGSEZ"):
		return "imports"
	if doc.classification in ("ISD", "ISDA"):
		return "isd"
	if doc.is_reverse_charge:
		return "rcm"
	return "nonrev"


# ── the summary ─────────────────────────────────────────────────────────────


def _raw(gstin: str, month: str):
	"""GSTN's GSTR-2B of the month as India Compliance keeps it (None when it kept none), read once per log version."""
	from india_compliance.gst_india.doctype.gst_return_log.gst_return_log import get_raw_return_data

	name = f"GSTR2b-{month}-{gstin}"
	modified = frappe.db.get_value("GST Return Log", name, "modified")
	if not modified:
		return None
	key = f"ai-gst-2b-summary:{name}:{modified}"
	cached = frappe.cache.get_value(key)
	if cached is not None:
		return cached or None
	raw = get_raw_return_data(gstin, "GSTR2b", month)
	summary = {"itcsumm": (raw or {}).get("itcsumm"), "itcrev": ((raw or {}).get("itcsumm") or {}).get("itcrev")}
	frappe.cache.set_value(key, summary if summary["itcsumm"] else {}, expires_in_sec=7 * 24 * 3600)
	return summary if summary["itcsumm"] else None


def _summary_bucket(itcsumm: dict, block: str, parts) -> dict:
	found = _zero()
	for part in parts:
		_add(found, ((itcsumm or {}).get(block) or {}).get(part))
	return found


# ── the documents ───────────────────────────────────────────────────────────


def documents(gstin: str, month: str) -> list:
	"""The GSTR-2B documents of the month, each {name, bill_no, bill_date, supplier, bucket, heads, sign} (an
	amendment's original taken back with sign -1, in the amendment's bucket)."""
	rows = frappe.db.sql(
		f"""
		select name, bill_no, bill_date, supplier_name, supplier_gstin, classification, doc_type, itc_availability,
			ifnull(is_reverse_charge, 0) as is_reverse_charge, ifnull(original_bill_no, '') as original_bill_no,
			igst, cgst, sgst, cess
		from `tab{INWARD}`
		where company_gstin = %(gstin)s and is_downloaded_from_2b = 1 and return_period_2b = %(month)s
		order by bill_date, name
		""",
		{"gstin": gstin, "month": month},
		as_dict=True,
	)
	out = []
	for d in rows:
		bucket = bucket_of(d)
		out.append(frappe._dict(d, bucket=bucket, sign=1))
		if d.classification in AMENDED and d.original_bill_no:
			original = frappe.db.get_value(
				INWARD, {"company_gstin": gstin, "supplier_gstin": d.supplier_gstin, "bill_no": d.original_bill_no,
						 "classification": AMENDED[d.classification], "is_downloaded_from_2b": 1},
				["name", "bill_no", "bill_date", "supplier_name", "supplier_gstin", "igst", "cgst", "sgst", "cess"],
				as_dict=True,
			)  # fmt: skip
			if original:
				out.append(frappe._dict(original, bucket=bucket, sign=-1, original_of=d.name))
	return out


# ── the line ────────────────────────────────────────────────────────────────


def line(gstin: str, month: str) -> dict:
	"""{gstin, period, label, state: ties | differs | not_known, why, buckets: [{key, label, documents, summary,
	difference (documents − summary), state, count, drill}], itcrev (GSTN's rule 37A reversal, shown)} of one month."""
	from accounts_intelligence.gst import breakup

	out = {"gstin": gstin, "period": month, "label": LABEL, "state": NOT_KNOWN, "why": None, "buckets": [], "itcrev": None}
	raw = _raw(gstin, month)
	if raw is None:
		out["why"] = (f"GSTR-2B {periods.month_label(month)}: its summary is not kept (download GSTR-2B again: India "
					  "Compliance keeps GSTN's answer from then on).")  # fmt: skip
		return out
	docs = documents(gstin, month)
	tolerance = gst.tolerance()
	for key, label, (block, parts) in BUCKETS:
		mine = [d for d in docs if d.bucket == key]
		held = _zero()
		for d in mine:
			_add(held, d, d.sign)
		summary = _summary_bucket(raw["itcsumm"], block, parts)
		difference = {h: flt(held[h] - summary[h], 2) for h in HEADS}
		state = DIFFERS if any(abs(v) >= tolerance for v in difference.values()) else TIES
		out["buckets"].append({
			"key": key, "label": label, "documents": held, "summary": summary, "difference": difference, "state": state,
			"count": len(mine),
			"drill": {side: breakup.drill("gstr2b.summary", gstin, month, bucket=key, side=side)
					  for side in ("documents", "summary")},
		})  # fmt: skip
	rev = raw.get("itcrev") or {}
	out["itcrev"] = _summary_bucket({"itcrev": rev}, "itcrev", tuple(rev)) if isinstance(rev, dict) else None
	out["state"] = DIFFERS if any(b["state"] == DIFFERS for b in out["buckets"]) else TIES
	return out


def months(gstin: str) -> list[str]:
	"""The months from the start period whose GSTR-2B is downloaded."""
	start = periods.key(gst.start_period())
	found = frappe.get_all("GSTR Import Log", filters={"gstin": gstin, "return_type": "GSTR2b",
						   "request_id": ["in", ["", None]]}, pluck="return_period")  # fmt: skip
	return sorted({m for m in found if periods.is_valid(m) and periods.key(m) >= start}, key=periods.key)


def lines(gstin: str) -> list[dict]:
	return [line(gstin, m) for m in months(gstin)]


def issues(gstin: str | None = None) -> list[dict]:
	"""R17: a month whose GSTR-2B documents differ from its summary (amber), the differing buckets named."""
	from accounts_intelligence.gst.sales import issue

	if not gst.enabled():
		return []
	out = []
	for g in gst.return_gstins(gstin):
		for found in lines(g):
			if found["state"] != DIFFERS:
				continue
			off = [b for b in found["buckets"] if b["state"] == DIFFERS]
			total = _zero()
			for b in off:
				_add(total, b["difference"])
			detail = "; ".join(f"{b['label']}: documents {_money(b['documents'])}, summary {_money(b['summary'])}"
							   for b in off)  # fmt: skip
			out.append(issue(
				"R17", g, found["period"],
				f"GSTR-2B {periods.month_label(found['period'])} of {g}: the documents downloaded differ from GSTR-2B's own "
				f"summary (documents − summary) — {detail}.",
				"Download GSTR-2B again (Portal data): a document missing from the download is missing from every "
				"comparison with GSTR-2B. If it stays, compare the GSTR-2B Excel from the portal.",
				severity="amber", area="itc", document=found["period"], amounts=total,
				drill=off[0]["drill"]["documents"],
			))  # fmt: skip
	return out


def _money(values: dict) -> str:
	return ", ".join(f"{h.upper()} {gst.money(flt(values.get(h)))}" for h in HEADS if flt(values.get(h))) or "nil"


def figure_rows(gstin: str, month: str, bucket: str) -> list[dict]:
	"""The documents of a bucket as breakup rows (an amendment's original taken back)."""
	from accounts_intelligence.gst import breakup

	return [breakup.row(INWARD, d.name, d.bill_date, {h: d[h] for h in HEADS},
						"Original of an amendment: the amendment counts its difference" if d.sign < 0 else
						f"GSTR-2B: {d.get('doc_type') or ''} {d.get('classification') or ''}".strip(), d.sign,
						party=d.supplier_name, party_gstin=d.supplier_gstin, document_no=d.bill_no, keys=HEADS)
			for d in documents(gstin, month) if d.bucket == bucket]  # fmt: skip
