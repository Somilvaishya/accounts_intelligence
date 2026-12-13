"""Bill hooks that keep India Compliance's ITC Claim Period and the claim register as one value.

- Saving a draft or submitting a bill the register controls makes it Unclaimed, with ITC Claim Period
  "Deferred": a bill is never claimed just by being entered. Bills that carry no ITC are marked Not
  claimable and keep India Compliance's period.
- On a submitted bill, setting ITC Claim Period to a period claims the bill in it, and setting it to
  "Deferred" unclaims it, through the same chain checks as the dashboard; a refused change fails the save.
- The register fields themselves cannot be edited by hand, by import or by API.
- Cancelling a claimed bill takes the claim back while its period is not locked; in a locked period the
  claim stays and is reported (ITC must be reversed in GSTR-3B).

They run after India Compliance's own hooks (Accounts Intelligence is installed after it).
"""

import frappe
from frappe import _

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, chain, periods, register

REGISTER_FIELDS = ("ai_itc_status", "ai_itc_claimed_in", "ai_itc_claim_source")


def validate(doc, method=None):
	"""Draft save and submit."""
	if not gst.enabled():
		return
	row = bills.row_from_doc(doc)
	if row.cls not in bills.CLAIMABLE:
		_set(doc, gst.STATUS_NOT_CLAIMABLE, None, None)
		return
	if not bills.is_controlled(doc.doctype, row):
		return
	_set(doc, gst.STATUS_UNCLAIMED, None, None)
	doc.itc_claim_period = gst.DEFERRED


def before_update_after_submit(doc, method=None):
	"""Edits to a submitted bill: ITC Claim Period is a claim or an unclaim; the register is not editable."""
	if not gst.enabled():
		return
	before = doc.get_doc_before_save()
	if not before:
		return
	if any(_value(doc, f) != _value(before, f) for f in REGISTER_FIELDS):
		frappe.throw(
			_(
				"ITC Status, ITC Claimed In and ITC Claim Source are set by claiming or unclaiming the bill, or by "
				"changing ITC Claim Period; they cannot be edited directly."
			),
			title=_("ITC claim register"),
		)
	if _value(doc, "ai_itc_defer_reason") and _value(doc, "ai_itc_defer_reason") != _value(
		before, "ai_itc_defer_reason"
	):
		if before.get("ai_itc_status") == gst.STATUS_CLAIMED:
			frappe.throw(_("{0} is claimed; unclaim it before giving a defer reason.").format(doc.name))
	if _value(doc, "itc_claim_period") == _value(before, "itc_claim_period"):
		return

	row = bills.load(doc.doctype, [doc.name]).get(doc.name)
	if not row or not bills.is_controlled(doc.doctype, row):
		return
	new = doc.get("itc_claim_period")
	row.ai_itc_defer_reason = doc.get("ai_itc_defer_reason")

	doc.flags.ai_gst_recheck = [(row.company_gstin, row.ai_itc_claimed_in), (row.company_gstin, new)]
	if new == gst.DEFERRED:
		if row.ai_itc_status == gst.STATUS_CLAIMED:
			_refuse(doc, chain.unclaim_refusal(row))
			register.log("Unclaim", doc.doctype, [doc.name], message=_("ITC Claim Period set to Deferred"))
		_set(doc, gst.STATUS_UNCLAIMED, None, None)
		return

	if not periods.is_valid(new):
		_refuse(doc, _("ITC Claim Period {0} is not a valid period: use MMYYYY, or Deferred.").format(new))
	if row.ai_itc_status == gst.STATUS_CLAIMED:
		_refuse(doc, chain.unclaim_refusal(row))
		row.ai_itc_status, row.ai_itc_claimed_in = gst.STATUS_UNCLAIMED, None
	inward = chain.inward_for(doc.doctype, [doc.name]).get(doc.name)
	_refuse(doc, chain.claim_refusal(doc.doctype, row, inward, new))
	_set(doc, gst.STATUS_CLAIMED, new, gst.SOURCE_CLAIM)
	register.log("Claim", doc.doctype, [doc.name], period=new, message=_("ITC Claim Period set on the bill"))


def on_update_after_submit(doc, method=None):
	"""A claim or unclaim made on the form: tie the filed periods it touched out again. Common credit (Rules 42/43)
	changed on the form changes its period's reversal: kept in the GST Log."""
	before = doc.get_doc_before_save() if gst.enabled() else None
	for field, label in (("ai_itc_common", _("Common credit (Rules 42/43)")),
						 ("ai_itc_not_common", _("Not common credit (Rules 42/43)"))):  # fmt: skip
		if before and doc.meta.has_field(field) and bool(doc.get(field)) != bool(before.get(field)):
			state = "marked" if doc.get(field) else "cleared"
			register.log(
				"Reversal", doc.doctype, [doc.name], period=doc.get("ai_itc_claimed_in"),
				message=_("{0} {1} on the form").format(label, state),
			)  # fmt: skip
	pairs = doc.flags.ai_gst_recheck
	if pairs and gst.enabled():
		from accounts_intelligence.gst import tieout

		tieout.recheck(pairs)


def on_cancel(doc, method=None):
	"""A cancelled bill's claim is taken back unless its period is locked."""
	if not gst.enabled() or doc.get("ai_itc_status") != gst.STATUS_CLAIMED:
		return
	claimed_in = doc.get("ai_itc_claimed_in")
	if claimed_in and chain.is_locked(doc.get("company_gstin"), claimed_in):
		return
	register._write(doc.doctype, [doc.name], gst.STATUS_UNCLAIMED, None, None)
	register.log("Unclaim", doc.doctype, [doc.name], period=claimed_in, message=_("Bill cancelled"))
	register._recheck([(doc.get("company_gstin"), claimed_in)])
	_set(doc, gst.STATUS_UNCLAIMED, None, None)
	doc.itc_claim_period = gst.DEFERRED


def _value(doc, field):
	"""A field's value with blank and NULL treated alike (forms send "" where the database holds NULL)."""
	return doc.get(field) or None


def _set(doc, status, claimed_in, source):
	doc.ai_itc_status = status
	doc.ai_itc_claimed_in = claimed_in
	doc.ai_itc_claim_source = source


def _refuse(doc, reason):
	"""A claim or unclaim made on the form refused: kept in the GST Log as every block is."""
	if reason:
		register.block(
			doc.doctype, doc.name, reason, _("ITC Claim Period change on {0} refused").format(doc.name),
			_("ITC claim refused"),
		)
