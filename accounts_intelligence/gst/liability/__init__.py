"""GSTR-3B liability (spec round 2, sections 2.6 and 4, area "liability"): every table of each filed GSTR-3B against
the books (gstr3b.py, issues L1 and S3), RCM credit never ahead of RCM tax paid (rcm.py, L2), interest and late
fee due against paid (interest.py, L3, L4), the electronic credit ledger rebuilt from the filed returns
(ledger.py, L5, L6), the GSTIN's GST role accounts against the returns and the register (roles.py, L8–L11), and the
block on GST journal entries of a locked period (block.py).

The filed return is read from what the portal sent (retsum.py); every books figure is India Compliance's own (its
GSTR 3B Report, by posting date) or the claim register's (Table 4).
"""

from frappe.utils import flt

HEADS = ("igst", "cgst", "sgst", "cess")
GSTN_HEADS = {"iamt": "igst", "camt": "cgst", "samt": "sgst", "csamt": "cess"}
RETURN_TYPE = "GSTR-3B"


def zero() -> dict:
	return dict.fromkeys(HEADS, 0.0)


def add(target: dict, values: dict | None, sign: int = 1) -> dict:
	"""Add values (heads, and taxable when both have it) into target, in place; returns target."""
	for key in target:
		target[key] = flt(flt(target[key]) + sign * flt((values or {}).get(key)), 2)
	return target


def touches_gst(doc) -> bool:
	"""The journal entry has a row on any GST account of its company (India Compliance's get_all_gst_accounts), or on a
	GSTIN's electronic credit ledger, unclaimed ITC or tax payable account (Accounts Intelligence Settings: the books'
	ITC and set-off, audit P1-4): the one test of the lock block (block.py) and of the stale books (gstr3b.mark_stale)."""
	if not doc.get("company"):
		return False
	from india_compliance.gst_india.utils import get_all_gst_accounts

	from accounts_intelligence.gst import account_roles

	accounts = set(get_all_gst_accounts(doc.company))
	accounts |= {
		r.account for r in account_roles.rows()
		if r.role in (account_roles.CREDIT_LEDGER, account_roles.UNCLAIMED, account_roles.TAX_PAYABLE)
	}  # fmt: skip
	return any(row.get("account") in accounts for row in doc.get("accounts") or [])


def issue(code, gstin, period, message, action, **kwargs) -> dict:
	"""One issue of the liability area in the common shape."""
	from accounts_intelligence.gst.sales import issue as common

	return common(code, gstin, period, message, action, area="liability", **kwargs)


def issue_sources() -> list:
	"""The liability area's issue sources, each (gstin=None) -> [issue]."""
	from accounts_intelligence.gst.liability import autoliab, gstr3b, ledger, rcm, roles

	return [gstr3b.issues, rcm.issues, ledger.issues, roles.issues, autoliab.issues]
