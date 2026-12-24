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

Section 20 as substituted by the Finance Act, 2024, from 1-4-2025 (audit 2026-12-13, section 4): an office receiving
invoices for input services (reverse charge included) for or on behalf of the company's other registrations — distinct
persons, s.25(4) — must be registered as an ISD and distribute that credit (rule 39: in the month, pro rata to each
unit's turnover of the previous year; GSTR-6 by the 13th); cross-charge is no longer an alternative for it. Credit kept
at the receiving GSTIN that belongs to the others is excess credit there (s.73 / 74, interest s.50) and lost to them.
	I3 amber    a submitted Purchase Invoice posted from 1-4-2025 (and the start period) at a regular GSTIN of a company
	            with more than one regular GSTIN, with credit on service lines (not a stock item, not a fixed asset, not
	            ineligible; the supplier not one of the company's own GSTINs) that are a common service:
	            (a) a line of an ISD-able SAC (COMMON_SACS: legal / accounting / audit, management and IT consulting and
	                IT services, advertising, market research, software licences — each in India Compliance's GST HSN
	                Code list) booked to a cost centre the company's data places at another of its GSTINs and not at
	                this one (centre_gstins: its name gives that GSTIN's state or a city of its addresses, or the GSTIN
	                itself; a cost centre placed nowhere is not judged, and two-letter state codes never place one:
	                "HR" is a department as often as Haryana); or
	            (b) the bill says so (COMMON_WORDS in its remarks or a service line's item name or description: "common
	                to all", "shared services", "all branches"...; "common area" is the building's, not the units').
	            Never by an expense account's name (ERPNext's own "Legal Expenses" takes every professional bill), never
	            by "head office" (the head office's own rent at its own GSTIN), never because a bill is split over cost
	            centres (more than one cost centre is not more than one GSTIN). Rent is not ISD-able by its SAC (every
	            unit pays its own): only by (b). The other units' share is not known: the issue carries no amount
	            (amount_known false; the lines' ITC in itc, as context) and Needs you's law-check total leaves it out.
	            Amber: each bill is checked and, where it serves only its GSTIN, explained.
setup_item  the company has more than one regular GSTIN and no ISD registration: one setup line (key
	        "isd_registration"), on the ISD page (view "setup") for the setup checklist to list.
view        also "registrations" — the ISD rows of gstins.setup and every GSTIN of the PAN not counted, each with why
	        (address disabled, not linked, another company, a supplier's address, another PAN's address) — and "note"
	        when no ISD registration is on any address of the company's PAN at all (the address is missing).
"""

import datetime
import re

import frappe
from frappe.utils import flt, get_last_day, getdate

from accounts_intelligence import gst
from accounts_intelligence.gst import periods
from accounts_intelligence.gst.other import HEADS, ISD, add, differs, heads, heads_text, issue, zero

CATEGORY = gst.ISD_CATEGORY
CLASSIFICATIONS = ("ISD", "ISDA")
CREDIT_NOTE = "ISD Credit Note"
SECTION_20_FROM = datetime.date(2025, 4, 1)  # section 20 as substituted by the Finance Act, 2024 (Notification 16/2024-CT)
# (SAC prefix, what): input services a head office typically receives for every unit — India Compliance's GST HSN Code
# list (the same on 16.10 and version-16) has each: 9982xx legal and accounting (998221 financial auditing), 99831x
# management, business and IT consulting and IT services, 99836x advertising, 99837x market research and polling,
# 997331 licensing of the right to use software
COMMON_SACS = (
	("9982", "legal, accounting or audit services"),
	("99831", "management, business or IT consulting / IT services"),
	("99836", "advertising services"),
	("99837", "market research"),
	("997331", "a software licence"),
)
# words on a bill that say its service is shared by the units (its remarks, a service line's item name or description;
# never an account's name): whole words or phrases, any case, punctuation read as spaces. "common area" (a building's)
# is not one.
COMMON_WORDS = re.compile(
	r"\b(common (?!area)(to all|for all|services?|expenses?|costs?|charges)|shared (services?|costs?|expenses?|charges)"
	r"|cost shar(e|ing)|all (branches|units|locations|offices|sites|plants|gstins|registrations|states))\b"
)


def isd_gstins() -> list[str]:
	"""The company's own GSTINs registered as input service distributor (by their company address)."""
	return gst.isd_gstins(gst.site_company())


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
	"""api.isd: {"distributor", "recipient", "registrations", "note", "setup"} (module docstring)."""
	gstins = [gstin] if gstin else gst.company_gstins(gst.site_company())
	received = recipient(gstins)
	for row in received:
		row.pop("_documents", None)
	rows, note = registrations()
	return {"distributor": distributor(gstins, today), "recipient": received, "registrations": rows, "note": note,
			"setup": setup_item()}  # fmt: skip


def registrations() -> tuple[list[dict], str | None]:
	"""(the ISD rows of gstins.setup and every row not counted, each with its why; a note when no ISD registration is
	on any address of the company's PAN)."""
	from accounts_intelligence.gst import gstins

	rows = [r for r in gstins.setup() if r.get("isd") or r.get("category") == "ISD" or not r.get("counted")]
	if any(r["gstin"] and (r.get("isd") or r.get("category") == "ISD") for r in rows):
		return rows, None  # an ISD GSTIN of the PAN is on an address: its row says whether it counts, and why not
	company = gst.site_company()
	note = (
		f"No ISD registration is on the company's addresses: no address carrying the company's PAN "
		f"({gst.company_pan(company) or 'not set on the Company record'}) has GST category {CATEGORY}, and no GSTIN of "
		"the PAN gives the company's GSTINs ISD credit. If the company has one, add its address: GST category "
		f"{CATEGORY}, the ISD GSTIN, linked to {company} (Links table) and marked Is Your Company Address."
	)
	return rows, note


def regular_gstins() -> list[str]:
	"""The company's own GSTINs that are not its ISD registration (gst.return_gstins)."""
	return gst.return_gstins()


def setup_item() -> dict:
	"""The setup line "an ISD registration": done unless the company has more than one regular GSTIN and no ISD
	registration. In the setup checklist's shape ({key, gstin, done, title, detail, action, link, route})."""
	company = gst.site_company()
	regular = regular_gstins()
	isd = gst.isd_gstins(company)
	done = len(regular) < 2 or bool(isd)
	if isd:
		detail = f"ISD registration {', '.join(isd)} for the common services of {len(regular)} GSTINs."
	elif len(regular) < 2:
		detail = "One regular GSTIN: no other registration to distribute common credit to."
	else:
		detail = (
			f"The company has {len(regular)} regular GSTINs and no {CATEGORY} registration: from 1 April 2025 input "
			"services received for more than one of them (audit, legal, IT, advertising, head-office rent and the like) "
			"must be received and distributed through an ISD (section 20 as substituted by the Finance Act, 2024; rule "
			"39). Register one (REG-01, as Input Service Distributor); if it exists, add its address: GST category "
			f"{CATEGORY}, linked to {company}."
		)
	return {"key": "isd_registration", "gstin": None, "done": done, "title": "An ISD registration for common services",
			"detail": detail, "action": None, "link": None if done else {"page": "isd", "params": {}}, "route": None}  # fmt: skip


def section_20_from() -> datetime.date:
	"""The first day I3 judges: 1-4-2025 (section 20 as substituted), or the start period's first day if later."""
	return max(SECTION_20_FROM, getdate(periods.to_date(gst.start_period())))


def _words(*texts) -> str | None:
	"""The first phrase of COMMON_WORDS in the texts, else None."""
	for text in texts:
		found = COMMON_WORDS.search(" ".join(re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).split()))
		if found:
			return found.group(0)
	return None


def centre_gstins(company: str, regular: list[str]) -> dict[str, set]:
	"""{cost centre: the GSTINs of the company its name places it at}: a regular GSTIN whose state, or a city of whose
	addresses, its name gives (account_roles.places' names, without the two-letter codes), or the GSTIN written in it.
	A cost centre placed nowhere is left out: which unit it serves is not known.
	Cost Center branch mode: a branch whose address carries a regular GSTIN is at that GSTIN, before any name match."""
	from accounts_intelligence.gst import account_roles
	from accounts_intelligence.gst import branch as branches

	by_address = branches.branch_gstins(company)
	found_places = [{**p, "abbrs": set()} for p in account_roles.places(company, regular)]
	out = {}
	for centre in frappe.get_all("Cost Center", filters={"company": company, "is_group": 0},
								 fields=["name", "cost_center_name"]):  # fmt: skip
		if by_address.get(centre.name) in regular:
			out[centre.name] = {by_address[centre.name]}
			continue
		label = centre.cost_center_name or centre.name
		gstins = set(account_roles._placed(label, found_places))
		gstins |= {g for g in regular if g in (label or "").upper()}
		if gstins:
			out[centre.name] = gstins
	return out


def common_services(gstins) -> list[dict]:
	"""I3 of the GSTINs (module docstring)."""
	regular = regular_gstins()
	wanted = [g for g in gstins if g in regular]
	if len(regular) < 2 or not wanted:
		return []
	company = gst.site_company()
	pan = gst.company_pan(company) or ""
	lines = frappe.db.sql(
		"""
		select pi.name, pi.posting_date, pi.bill_no, pi.supplier_name, pi.supplier_gstin, pi.company_gstin,
			pi.ai_itc_status, pi.ai_itc_claimed_in, pi.remarks, item.gst_hsn_code, item.item_name, item.description,
			item.cost_center, item.igst_amount as igst, item.cgst_amount as cgst, item.sgst_amount as sgst,
			ifnull(item.cess_amount, 0) + ifnull(item.cess_non_advol_amount, 0) as cess
		from `tabPurchase Invoice` pi
		join `tabPurchase Invoice Item` item on item.parent = pi.name and item.parenttype = 'Purchase Invoice'
		left join `tabItem` i on i.name = item.item_code
		where pi.company = %(company)s and pi.company_gstin in %(gstins)s and pi.docstatus = 1
			and pi.posting_date >= %(start)s and ifnull(pi.is_opening, 'No') != 'Yes'
			and ifnull(pi.ai_itc_status, '') != %(not_claimable)s and ifnull(item.is_ineligible_for_itc, 0) = 0
			and ifnull(item.is_fixed_asset, 0) = 0 and ifnull(i.is_stock_item, 0) = 0
			and (item.gst_hsn_code like '99%%' or trim(ifnull(item.gst_hsn_code, '')) = '')
			and upper(substring(trim(ifnull(pi.supplier_gstin, '')), 3, 10)) != %(pan)s
		order by pi.posting_date, pi.name, item.idx
		""",
		{"company": company, "gstins": wanted, "start": section_20_from(), "not_claimable": gst.STATUS_NOT_CLAIMABLE,
		 "pan": pan},
		as_dict=True,
	)  # fmt: skip
	placed = centre_gstins(company, regular) if lines else {}
	bills = {}
	for line in lines:
		if not any(abs(flt(line[h])) >= 0.005 for h in HEADS):
			continue
		bill = bills.setdefault(line.name, {"line": line, "reasons": [], "services": zero(), "words": None})
		add(bill["services"], heads(line))
		code = (line.gst_hsn_code or "").strip()
		what = next((what for prefix, what in COMMON_SACS if code.startswith(prefix)), None)
		others = sorted(placed.get(line.cost_center) or ())
		if what and others and line.company_gstin not in others:
			reason = f"{what} (SAC {code}) booked to cost centre {line.cost_center}, of {', '.join(others)}"
			if reason not in bill["reasons"]:
				bill["reasons"].append(reason)
		bill["words"] = bill["words"] or _words(line.item_name, line.description)
	isd = gst.isd_gstins(company)
	others = len(regular) - 1
	out = []
	for name, bill in bills.items():
		line = bill["line"]
		words = bill["words"] or _words(line.remarks)
		reasons = list(bill["reasons"])
		if words:
			reasons.append(f'"{words}" on the bill')
		if not reasons:
			continue
		period = line.ai_itc_claimed_in if line.ai_itc_status == gst.STATUS_CLAIMED else periods.period_of(line.posting_date)
		message = (
			f"{line.bill_no or name} of {line.supplier_name or line.supplier_gstin or 'the supplier'}: "
			f"{'; '.join(reasons)} — a service for the company's other registrations, taken at {line.company_gstin} "
			f"(ITC on its service lines {heads_text(bill['services'])}; the other units' share is not known). From 1 "
			f"April 2025 input services received for the company's other registrations ({others} other regular GSTIN"
			f"{'s' if others != 1 else ''}, distinct persons under section 25(4)) must come through an Input Service "
			"Distributor (section 20 as substituted by the Finance Act, 2024; rule 39): credit kept here that belongs "
			"to them is excess credit here (sections 73 / 74, interest under section 50), and they lose it."
		)
		if isd:
			action = (
				f"Check whether the service is used by the other GSTINs too. If it is, have the supplier invoice the ISD "
				f"registration {', '.join(isd)} from now on and distribute the credit by ISD Distribution Invoices and "
				"GSTR-6 by the 13th of the next month (rule 39: pro rata to each unit's turnover of the previous year); "
				"for this bill, reverse the share of the other units here. If it serves only "
				f"{line.company_gstin}, explain it here."
			)
		else:
			action = (
				f"The company has no {CATEGORY} registration: register one (REG-01) and have common services invoiced "
				"to it from now on. Check whether this service is used by the other GSTINs too: if it is, reverse the "
				f"share of the other units here; if it serves only {line.company_gstin}, explain it here."
			)
		out.append(issue(
			"I3", line.company_gstin, period, message, action, ISD, severity="amber", section="current",
			reference_doctype="Purchase Invoice", reference_name=name, document=line.bill_no or name, amounts=None,
			amount_known=False, itc=heads(bill["services"]),
		))  # fmt: skip
	return out


def issues(gstin: str | None = None, today=None) -> list[dict]:
	"""I1, I2 and I3 of the company's GSTINs (or one)."""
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
		out += common_services(gstins)
	return out
