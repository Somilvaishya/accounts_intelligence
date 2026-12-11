"""Other returns and credits (spec round 2, sections 2.8 and 4): goods at job workers and ITC-04 (itc04.py; J1–J3,
area "jobwork"), input service distribution (isd.py; I1, I2, area "isd"), TDS / TCS credits received (tdstcs.py; T1,
T2, area "tdstcs"), suppliers' compliance from GSTR-2A (suppliers.py; A1–A3, area "suppliers"), and the GSTR-2A
downloads they read (gstr2a.py; D10).

An area with nothing to judge (no job work, no ISD registration or ISD credit, no TDS / TCS credit or e-commerce sale)
lists nothing and raises nothing. A figure that comes only with GSTR-2A is None while GSTR-2A is off or not downloaded
late enough to tell, never 0 and never "fine".
"""

from frappe.utils import flt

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

	return ", ".join(f"{HEAD_LABEL[h]} {flt(values.get(h)):.2f}" for h in HEADS if flt(values.get(h))) or "nil"


def issue(code, gstin, period, message, action, area, **kwargs) -> dict:
	"""One issue of an area here, in the common shape."""
	from accounts_intelligence.gst.sales import issue as common

	return common(code, gstin, period, message, action, area=area, **kwargs)


def issue_sources() -> list:
	"""Each area's issue source, (gstin=None) -> [issue]."""
	from accounts_intelligence.gst.other import isd, itc04, suppliers, tdstcs

	return [suppliers.issues, tdstcs.issues, isd.issues, itc04.issues]
