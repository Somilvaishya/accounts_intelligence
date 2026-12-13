"""Other returns and credits (spec round 2, sections 2.8 and 4): goods at job workers and ITC-04 (itc04.py; J1–J3,
area "jobwork"), input service distribution (isd.py; I1, I2, area "isd"), GST TDS / TCS credits received and the
e-commerce operators' GSTR-8 against GSTR-1 Table 14(a) (tdstcs.py; T1–T3, area "tdstcs"; back 2026-12-13, GST only:
income-tax TDS is not here), suppliers' compliance from GSTR-2A (suppliers.py; A1–A3, area "suppliers"), and the
GSTR-2A downloads they read (gstr2a.py; D10).

An area with nothing to judge (no job work, no ISD registration or ISD credit, no TDS / TCS credit, e-commerce sale or
Table 14(a)) lists nothing and raises nothing. A figure that comes only with GSTR-2A is None while GSTR-2A is off or
not downloaded late enough to tell, never 0 and never "fine".
"""

from frappe.utils import flt

from accounts_intelligence import gst

HEADS = ("igst", "cgst", "sgst", "cess")
JOBWORK, ISD, TDSTCS, SUPPLIERS = "jobwork", "isd", "tdstcs", "suppliers"


def zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def heads(values) -> dict:
	return {h: flt((values or {}).get(h), 2) for h in HEADS}


def add(target: dict, values, sign: int = 1) -> dict:
	for h in HEADS:
		target[h] = flt(flt(target[h]) + sign * flt((values or {}).get(h)), 2)
	return target


def differs(values, tolerance: float) -> bool:
	"""Some head of values is at least the tolerance away from zero."""
	return any(abs(flt((values or {}).get(h))) >= tolerance for h in HEADS)


def heads_text(values) -> str:
	from accounts_intelligence.gst.red import HEAD_LABEL

	return ", ".join(f"{HEAD_LABEL[h]} {gst.money(flt(values.get(h)))}" for h in HEADS if flt(values.get(h))) or "nil"


def issue(code, gstin, period, message, action, area, **kwargs) -> dict:
	"""One issue of an area here, in the common shape."""
	from accounts_intelligence.gst.sales import issue as common

	return common(code, gstin, period, message, action, area=area, **kwargs)


def issue_sources() -> list:
	"""Each area's issue source, (gstin=None) -> [issue]."""
	from accounts_intelligence.gst.other import isd, itc04, suppliers, tdstcs

	return [suppliers.issues, tdstcs.issues, isd.issues, itc04.issues]


def close_data(gstin: str) -> dict:
	"""What the month close reads of job work, ISD and TDS / TCS for one GSTIN: {"areas": the areas the GSTIN has
	anything in, "issues": their issues (normalised, explanations marked)}. Nothing is worked out for an area the
	GSTIN has nothing in."""
	from accounts_intelligence import gst
	from accounts_intelligence.gst import issues as registry
	from accounts_intelligence.gst.other import isd, itc04, tdstcs

	if not gst.enabled():
		return {"areas": [], "issues": []}
	areas, found = [], []
	moved = itc04.movements()  # read once for the view and the issues
	jobwork = itc04.view(gstin, moved=moved)
	if jobwork["challans"] or jobwork["itc04"]:
		areas.append(JOBWORK)
		found += itc04.issues(gstin, moved=moved)
	distributed = isd.issues(gstin)  # I1, I2 and I3 (common services received here, not through the ISD)
	if isd.distributor([gstin]) or isd.recipient([gstin]) or distributed:
		areas.append(ISD)
		found += distributed
	credits = tdstcs.work_out([gstin])  # worked out once for the area and the issues
	if credits:
		areas.append(TDSTCS)
		found += tdstcs.issues(gstin, found=credits)
	return {"areas": areas, "issues": registry.with_reviews([registry.normalise(i) for i in found])}
