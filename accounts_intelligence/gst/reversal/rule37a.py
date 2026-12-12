"""Rule 37A of the CGST Rules: credit on a bill whose supplier has not furnished GSTR-3B (issue V3).

Rule 37A, inserted by Notification 26/2022-Central Tax (26 December 2022): where ITC has been availed on an invoice or
debit note that the supplier furnished in GSTR-1 / IFF, "but the return in FORM GSTR-3B for the tax period corresponding
to the said statement of outward supplies has not been furnished by such supplier till the 30th day of September
following the end of financial year in which the input tax credit in respect of such invoice or debit note has been
availed, the said amount of input tax credit shall be reversed by the said registered person, while furnishing a return
in FORM GSTR-3B for a tax period, on or before the 30th day of November following the end of such financial year";
unreversed, it is payable with interest under section 50; when the supplier files later, the credit may be re-availed in
a later GSTR-3B.

Worked out per claimed Purchase Invoice of the company's GSTINs (registered supplier, not reverse charge, not a return):
	year Y          the financial year of the GSTR-3B period the bill is claimed in (the year the credit was availed,
	                as the rule reads; not the supplier's return period)
	judged          from 1 October of Y+1 (the supplier had until 30 September)
	supplier filed  India Compliance's GSTR-2A flag on the bill's supplier document (GST Inward Supply.gstr_3b_filled, from
	                the portal's cfs3b), only on a document downloaded from GSTR-2A; GSTR-2B does not carry it. "Filed"
	                counts from any download; "not filed" only from a GSTR-2A of that period downloaded after 30 September
	                of Y+1 (an earlier download says nothing about the deadline). A bill with no GSTR-2A document, or only
	                an earlier download, cannot be checked: it is counted in a note, never taken as filed or not filed
	reversal        the whole ITC claimed on the bill
	period due      the last GSTR-3B due on or before 30 November of Y+1: October (monthly, due 20 November) or the
	                July–September quarter (quarterly; the October–December return is due in January)
V3  the supplier has not filed and no reversal is booked (a Draft row names its journal entry), or the reversal is
    reclaimed while the supplier still has not filed: red after 30 November of Y+1 or once the period due is filed,
    amber from 1 October. A booked reversal becomes "reclaim due" once GSTR-2A shows the supplier's GSTR-3B filed.
"""

import datetime

import frappe
from frappe.utils import getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import bills, periods
from accounts_intelligence.gst.reversal import (
	BOOKED,
	DOCTYPE,
	DRAFT,
	DUE,
	RECLAIM_DUE,
	RECLAIMED,
	REVERSED,
	RULE_37A,
	STATE_RECLAIM_DUE,
	STATE_RECLAIMED,
	heads,
	issue,
	remembered,
)
from accounts_intelligence.gst.reversal.rule37 import _heads_text, live_row, register_rows, section

CLASSES = frozenset({bills.RD_B2B, bills.RD_SEZ})


def _today(today=None) -> datetime.date:
	return getdate(today) if today else periods.today()


def fy_start(period: str) -> int:
	"""The first calendar year of the financial year a period falls in."""
	month, year = int(period[:2]), int(period[2:])
	return year if month >= 4 else year - 1


def supplier_deadline(year: int) -> datetime.date:
	"""30 September after the financial year that starts in year."""
	return datetime.date(year + 1, 9, 30)


def reverse_by(year: int) -> datetime.date:
	"""30 November after the financial year that starts in year."""
	return datetime.date(year + 1, 11, 30)


def period_due(gstin: str, year: int) -> str:
	"""The last GSTR-3B period whose return is due on or before 30 November after the year."""
	october = f"10{year + 1}"
	return f"09{year + 1}" if periods.is_quarterly(gstin, october) else october


def _claimed(gstins) -> list[frappe._dict]:
	return frappe.db.sql(
		"""
		select name, company_gstin, ai_itc_claimed_in from `tabPurchase Invoice`
		where company = %(company)s and company_gstin in %(gstins)s and docstatus = 1 and ai_itc_status = %(claimed)s
			and ifnull(is_reverse_charge, 0) = 0 and ifnull(is_return, 0) = 0 and ifnull(is_opening, 'No') != 'Yes'
		""",
		{"company": gst.site_company(), "gstins": list(gstins), "claimed": gst.STATUS_CLAIMED},
		as_dict=True,
	)


def _documents(names) -> dict[str, list]:
	"""{bill: [its supplier documents]} with the GSTR-2A flags (one query)."""
	found = {}
	if not names:
		return found
	for row in frappe.get_all(
		"GST Inward Supply",
		filters={"link_doctype": "Purchase Invoice", "link_name": ["in", list(names)]},
		fields=["name", "link_name", "bill_no", "supplier_gstin", "sup_return_period", "is_downloaded_from_2a",
				"gstr_3b_filled"],  # fmt: skip
	):
		found.setdefault(row.link_name, []).append(row)
	return found


def _downloaded_2a(gstins) -> dict:
	"""{(gstin, period): when its GSTR-2A was last downloaded (the latest of its sections)}."""
	found = {}
	for r in frappe.get_all(
		"GSTR Import Log",
		filters={"gstin": ["in", list(gstins)], "return_type": "GSTR2a"},
		fields=["gstin", "return_period", "last_updated_on"],
	):
		key = (r.gstin, r.return_period)
		if r.last_updated_on and (key not in found or r.last_updated_on > found[key]):
			found[key] = r.last_updated_on
	return found


def filed_flag(documents, downloaded_on=None, deadline=None) -> bool | None:
	"""Whether the supplier's GSTR-3B is filed, by the bill's GSTR-2A documents: True when any says filed; False when
	every one says not and that GSTR-2A was downloaded after the deadline; None otherwise (cannot be told)."""
	from_2a = [d for d in documents or [] if d.is_downloaded_from_2a]
	if not from_2a:
		return None
	if any(d.gstr_3b_filled for d in from_2a):
		return True
	if deadline and (not downloaded_on or getdate(downloaded_on) <= deadline):
		return None
	return False


def work_out(gstins, today=None) -> tuple[list[frappe._dict], list[frappe._dict]]:
	"""(bills judged under Rule 37A with their state, bills that cannot be checked for want of GSTR-2A). A bill is
	judged from 1 October after the year its credit was availed in, when its due period is from the start period on;
	bills with a standing Rule 37A register row are always listed. Once per GSTINs and day inside reversal.once()."""
	gstins = list(gstins)
	return remembered(("rule37a", tuple(sorted(gstins)), _today(today)), lambda: _work_out(gstins, today))


def _work_out(gstins, today=None) -> tuple[list[frappe._dict], list[frappe._dict]]:
	if not gstins:
		return [], []
	today = _today(today)
	start = periods.key(gst.start_period())
	registered = register_rows(gstins, RULE_37A)
	in_scope = {}
	with periods.cached():
		for row in _claimed(gstins):
			if not periods.is_valid(row.ai_itc_claimed_in):
				continue
			year = fy_start(row.ai_itc_claimed_in)
			if today > supplier_deadline(year) and periods.key(period_due(row.company_gstin, year)) >= start:
				in_scope[row.name] = year
		names = set(in_scope) | {bill for bill, rows in registered.items() if live_row(rows)}
		if not names:
			return [], []
		loaded = bills.load("Purchase Invoice", names)
		documents = _documents(names)
		downloaded = _downloaded_2a(gstins)
		judged, unknown = [], []
		for name, row in loaded.items():
			register = live_row(registered.get(name))
			if not register and (row.cls not in CLASSES or name not in in_scope):
				continue
			year = in_scope.get(name) or fy_start(row.ai_itc_claimed_in or register.period)
			docs = documents.get(name) or []
			sup_period = next((d.sup_return_period for d in docs if d.is_downloaded_from_2a), None) or next(
				(d.sup_return_period for d in docs), None
			)
			downloaded_on = downloaded.get((row.company_gstin, sup_period))
			filed = filed_flag(docs, downloaded_on, supplier_deadline(year))
			bill = frappe._dict(
				name=name, gstin=row.company_gstin, supplier=row.supplier, supplier_name=row.supplier_name,
				supplier_gstin=row.supplier_gstin, bill_no=row.bill_no, invoice_date=periods.invoice_date(row),
				claimed_in=row.ai_itc_claimed_in, year=year, sup_return_period=sup_period, supplier_filed=filed,
				two_a_downloaded_on=downloaded_on, has_2a=any(d.is_downloaded_from_2a for d in docs),
				period_due=period_due(row.company_gstin, year), reversal=heads(row.itc), register=register,
			)  # fmt: skip
			bill.state = _state(register, filed)
			if bill.state is None and filed is None:
				unknown.append(bill)
			elif bill.state:
				judged.append(bill)
	judged.sort(key=lambda b: (b.period_due, b.name))
	return judged, unknown


def _state(register, filed) -> str | None:
	if not register:
		return DUE if filed is False else None
	if register.status == DRAFT:
		return DUE
	if register.status == RECLAIMED:
		return STATE_RECLAIMED
	return STATE_RECLAIM_DUE if filed else BOOKED


def sync(gstins=None, today=None) -> int:
	"""Reversed -> Reclaim due once GSTR-2A shows the supplier's GSTR-3B filed, and back. Returns how many rows moved."""
	gstins = gstins or gst.company_gstins(gst.site_company())
	moved = 0
	for bill in work_out(gstins, today)[0]:
		row = bill.register
		if not row or row.status not in (REVERSED, RECLAIM_DUE):
			continue
		wanted = RECLAIM_DUE if bill.state == STATE_RECLAIM_DUE else REVERSED
		if row.status != wanted:
			frappe.db.set_value(DOCTYPE, row.name, "status", wanted)
			moved += 1
	if moved:
		from accounts_intelligence.gst import cache

		cache.bump(gstins)
	return moved


def why(bill) -> str:
	parts = [
		f"Credit availed in {bill.claimed_in} (financial year {bill.year}-{(bill.year + 1) % 100:02d}); the supplier "
		f"{bill.supplier_gstin or ''} had to file GSTR-3B for {bill.sup_return_period or 'the invoice period'} by "
		f"{supplier_deadline(bill.year).strftime('%d %b %Y')}."
	]
	if bill.supplier_filed is None and bill.has_2a:
		parts.append(
			"GSTR-2A shows it not filed, but it was downloaded "
			+ (f"on {getdate(bill.two_a_downloaded_on).strftime('%d %b %Y')}, " if bill.two_a_downloaded_on else "at an unknown time, ")
			+ "not after the deadline: download it again to check."
		)
	elif bill.supplier_filed is None:
		parts.append("No GSTR-2A document of the bill: whether the supplier filed cannot be checked.")
	else:
		parts.append(
			f"GSTR-2A shows it {'filed' if bill.supplier_filed else 'not filed'}"
			+ (f" (GSTR-2A downloaded {getdate(bill.two_a_downloaded_on).strftime('%d %b %Y')})." if bill.two_a_downloaded_on else ".")
		)
		if not bill.supplier_filed:
			parts.append(
				f"The whole ITC claimed ({_heads_text(bill.reversal)}) is reversed in a GSTR-3B filed by "
				f"{reverse_by(bill.year).strftime('%d %b %Y')} (period {bill.period_due} at the latest; Rule 37A)."
			)
	return " ".join(parts)


def severity(bill, today=None) -> str:
	today = _today(today)
	return "red" if today > reverse_by(bill.year) or periods.is_filed(bill.gstin, bill.period_due) else "amber"


NOTE_TEXT = {
	False: "whether the supplier filed GSTR-3B comes only with GSTR-2A, which is not downloaded for them",
	True: "their GSTR-2A shows the supplier's GSTR-3B not filed, but was downloaded before the 30 September deadline "
	"passed: download GSTR-2A of those periods again",
}


def notes(gstins, today=None, unknown=None) -> list[dict]:
	"""Amber notes per GSTIN with bills Rule 37A should judge but cannot: no GSTR-2A, or only one downloaded before the
	deadline (unknown: work_out's second part, when already worked out)."""
	if unknown is None:
		unknown = work_out(gstins, today)[1]
	found = {}
	for bill in unknown:
		found.setdefault((bill.gstin, bool(bill.has_2a)), []).append(bill.name)
	return [
		{
			"rule": RULE_37A,
			"gstin": gstin,
			"severity": "amber",
			"count": len(names),
			"bills": names[:50],
			"message": f"Rule 37A cannot be checked for {len(names)} claimed bill{'' if len(names) == 1 else 's'} of "
			f"{gstin}: {NOTE_TEXT[stale]}.",
		}
		for (gstin, stale), names in found.items()
	]


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""V3 of the company's GSTINs (or one)."""
	if not gst.enabled():
		return []
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	out = []
	with periods.cached():
		for bill in work_out(gstins, today)[0]:
			reclaimed = bill.state == STATE_RECLAIMED and bill.supplier_filed is False
			if bill.state != DUE and not reclaimed:
				continue
			draft = bill.register.journal_entry if bill.register and bill.state == DUE else None
			if reclaimed:
				message = (
					f"The Rule 37A reversal of {bill.name} is reclaimed (journal entry "
					f"{bill.register.reclaim_journal_entry}) but GSTR-2A still shows the supplier's GSTR-3B for "
					f"{bill.sup_return_period} not filed."
				)
				action = f"Cancel the reclaim journal entry {bill.register.reclaim_journal_entry}, or download GSTR-2A again."
			else:
				message = (
					f"{bill.name} ({bill.supplier_name or bill.supplier}, bill {bill.bill_no or '-'}) is claimed in "
					f"{bill.claimed_in} but its supplier {bill.supplier_gstin or ''} has not filed GSTR-3B for "
					f"{bill.sup_return_period} by {supplier_deadline(bill.year).strftime('%d %b %Y')}: reverse "
					f"{_heads_text(bill.reversal)} by {reverse_by(bill.year).strftime('%d %b %Y')} (Rule 37A)."
				)
				action = (
					f"Submit journal entry {draft} (the reversal booked for {bill.name})."
					if draft
					else f"Book the reversal of {bill.name} on the Reversals page and submit its journal entry, or "
					"download GSTR-2A again if the supplier has filed since."
				)
			out.append(
				issue(
					"V3", bill.gstin, bill.period_due, message, action, severity=severity(bill, today),
					section=section(bill.gstin, bill.period_due), reference_doctype="Purchase Invoice",
					reference_name=bill.name, bill=bill.name, bill_doctype="Purchase Invoice",
					amounts=heads(bill.register) if reclaimed else bill.reversal, reversal_due=not reclaimed,
				)
			)  # fmt: skip
	return out
