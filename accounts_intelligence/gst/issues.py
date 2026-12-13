"""Issues of every GST area in one list (spec round 2, section 4): the ITC red list (R-codes, area "itc"), missing
data (D-codes, area "data"), and each later area's checks. SOURCES is the registry: functions (gstin=None) -> list
of items; each item carries its area. Every item leaving items() has the common keys (code, area, severity,
section, gstin, period, reference, bill, document, amounts per head, message, action, explained, review), so a
screen can show any area's items the same way.
"""

import frappe
from frappe.utils import flt

from accounts_intelligence import gst
from accounts_intelligence.gst import missing, red

HEADS = red.HEADS


def _gstr1(gstin=None):
	from accounts_intelligence.gst.sales import gstr1

	return gstr1.issues(gstin)


def _sales_checks(gstin=None):
	from accounts_intelligence.gst import sales

	return [item for source in sales.check_sources() for item in source(gstin)]


def _liability(gstin=None):
	from accounts_intelligence.gst import liability

	return [item for source in liability.issue_sources() for item in source(gstin)]


def _reversal(gstin=None):
	from accounts_intelligence.gst import reversal

	return [item for source in reversal.issue_sources() for item in source(gstin)]


def _other(gstin=None):
	from accounts_intelligence.gst import other

	return [item for source in other.issue_sources() for item in source(gstin)]


def _annual(gstin=None):
	from accounts_intelligence.gst.annual import year

	return year.issues(gstin)


def _law(gstin=None):
	from accounts_intelligence.gst import law

	return law.issues(gstin)


def _notice_risk(gstin=None):
	from accounts_intelligence.gst import notice_risk

	return notice_risk.issues(gstin)


def _gstr2b_summary(gstin=None):
	from accounts_intelligence.gst import gstr2b_summary

	return gstr2b_summary.issues(gstin)


# Later areas are imported when called: they need India Compliance, which a site may not have.
SOURCES: list = [red.items, missing.items, _gstr1, _sales_checks, _liability, _reversal, _other, _annual, _law,
				 _gstr2b_summary, _notice_risk]
DEFAULTS = {
	"severity": "red",
	"section": "current",
	"reference_doctype": None,
	"reference_name": None,
	"bill": None,
	"bill_doctype": None,
	"document": None,
	"explained": False,
	"review": None,
}


def items(gstin: str | None = None) -> list[dict]:
	"""Every issue of every area for the site's company (or one of its GSTINs)."""
	if not gst.enabled():
		return []
	found = []
	for source in SOURCES:
		for item in source(gstin):
			found.append(normalise(item))
	return with_reviews(found)


def with_reviews(found: list[dict]) -> list[dict]:
	"""Mark the items an explanation covers (Accounts Intelligence GST Review, Explained; by code and reference),
	as red.items does for its own: every other area's items but missing data (D), which cannot be explained."""
	pending = [i for i in found if not i.get("review") and not i["code"].startswith("D")]
	if not pending:
		return found
	reviews = {
		(r.rule, r.reference_doctype, r.reference_name): r.name
		for r in frappe.get_all(
			red.REVIEW,
			filters={"status": "Explained", "rule": ["in", list({i["code"] for i in pending})]},
			fields=["name", "rule", "reference_doctype", "reference_name"],
		)
	}
	for item in pending:
		review = reviews.get((item["code"], item.get("reference_doctype"), item.get("reference_name")))
		if review:
			item["review"], item["explained"] = review, True
	return found


def normalise(item: dict) -> dict:
	"""The item with every common key: missing ones take their defaults, amounts every head."""
	out = {**DEFAULTS, **item}
	out["area"] = item.get("area") or ("data" if item["code"].startswith("D") else "itc")
	out["amounts"] = {h: flt((item.get("amounts") or {}).get(h), 2) for h in HEADS}
	out["explained"] = bool(out["explained"])
	return out


def summary(found: list[dict]) -> dict:
	"""{code: {section: {"count", "explained", "red", "amber", "igst", "cgst", "sgst", "cess", "gross"}}} for
	items of any code (red.summary, generalised: missing keys count as current, unexplained, red, zero)."""
	return red.summary([normalise(item) for item in found])


def counts(found: list[dict]) -> dict:
	"""{code: number of items}."""
	result = {}
	for item in found:
		result[item["code"]] = result.get(item["code"], 0) + 1
	return result
