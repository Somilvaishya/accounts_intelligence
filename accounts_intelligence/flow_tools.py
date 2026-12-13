"""Accounts Intelligence's tools for Frappe Flow agents (2026-12-14): read-only, each a thin wrapper over an endpoint
the pages already use, so the figures, the role checks and the drill-downs are the same ones a person sees. Flow runs a
tool as the chat's owner; nothing here writes, posts or reaches the GST portal.

GST: gstin is one of the company's own GSTINs; a period is "MMYYYY" (October 2026 is "102026"); a financial year is
"2026-2027". Every figure the endpoints give carries a `drill` entry ({figure, gstin, period, extra}): pass it to
gst_documents to list the documents behind it. Long lists are cut to the first `most` rows with a note saying how many
there were (`trimmed`).

Inter-company: companies are named by PAN, short name (as on the dashboard, e.g. "GGIL") or part of their name.

Only Flow imports this module (the `flow_tools` / `flow_agents` hooks): it needs Frappe v16.65 or later.
"""

from typing import Annotated, Literal

import frappe
from frappe import _
from frappe.flow import ToolContext, tool

from accounts_intelligence import assistant, roles

MOST = 40
Period = Annotated[str | None, "Return period as MMYYYY, e.g. 102026 for October 2026; omit for the open period"]
Gstin = Annotated[str | None, "One of the company's own GSTINs; omit for every GSTIN"]
OneGstin = Annotated[str, "One of the company's own GSTINs"]


def trimmed(value, most: int = MOST):
	"""`value` with every list longer than `most` cut to its first `most` items, and a `<key>_note` beside it saying
	how many there were, so a tool's answer stays readable."""
	if isinstance(value, dict):
		out = {}
		for key, item in value.items():
			if isinstance(item, list) and len(item) > most:
				out[key] = [trimmed(x, most) for x in item[:most]]
				out[f"{key}_note"] = f"Only the first {most} of {len(item)} are listed; open the page for the rest."
			else:
				out[key] = trimmed(item, most)
		return out
	if isinstance(value, list):
		return [trimmed(x, most) for x in value[:most]]
	return value


def _gst():
	from accounts_intelligence.gst import api

	return api


# ── GST ─────────────────────────────────────────────────────────────────────


@tool(display_template="Checking whether GST is in order")
def gst_verdict(gstin: Gstin = None, *, ctx: ToolContext) -> dict:
	"""Say whether GST is in order for the company or one GSTIN: a one-line summary and the lines that say why not
	(returns overdue or status not known, red issues, ITC lost under section 16(4), reversals to book, data missing)."""
	return _gst().verdict(gstin)


@tool(display_template="Reading the GST dashboard")
def gst_dashboard(gstin: Gstin = None, period: Period = None, *, ctx: ToolContext) -> dict:
	"""The GST dashboard of one month: is GST in order, ERP against the GST portal and IMS per area (purchases, sales,
	GSTR-3B, ledger, reversals, TDS / TCS), what needs a person ("Needs you", most urgent first) and what the autopilot
	did. Each figure has a drill for gst_documents."""
	return trimmed(_gst().home(gstin, period))


@tool(display_template="Listing GST issues")
def gst_issues(gstin: Gstin = None, code: Annotated[str | None, "An issue code such as R9, L12, B1, T3"] = None,
			   area: Annotated[str | None, "itc, sales, liability, reversal, data, tdstcs, isd, jobwork, annual"] = None,
			   most: int = MOST, *, ctx: ToolContext) -> dict:  # fmt: skip
	"""Every open GST issue (check that failed), optionally of one code or area, most serious first: code, severity
	(red: wrong; amber: to check), GSTIN, period, the document, tax at stake, the message and what to do."""
	data = _gst().red_list(gstin)
	items = [i for i in data.get("items", []) if (not code or i.get("code") == code) and (not area or i.get("area") == area)]
	return trimmed({"count": len(items), "summary": data.get("summary"), "items": items}, most)


@tool(display_template="Comparing books with the GST portal")
def gst_compare(kind: Literal["purchases", "purchases_2a", "sales", "reversals"], gstin: Gstin = None,
				period: Period = None, view: Literal["gaps", "all"] = "gaps",
				group: Annotated[str | None, "'type' for goods / services / capital / branch, 'supplier' by supplier"] = None,
				*, ctx: ToolContext) -> dict:  # fmt: skip
	"""The document grid ERP | GST portal (GSTR-2B / 2A or GSTR-1) | IMS of a return period, one status per row
	(matched, mismatch, missing in 2B, missing in books…), with counts; 'gaps' leaves the matched rows out."""
	return trimmed(_gst().compare(kind, gstin, period, view, group) if group else _gst().compare(kind, gstin, period, view))


@tool(display_template="Reading the reconciliation statements")
def gst_reconciliations(gstin: OneGstin, period: Annotated[str, "Return period as MMYYYY"], *, ctx: ToolContext) -> list:
	"""The six reconciliation statements of a return period (GSTR-1 vs books, GSTR-2B vs books, GSTR-3B vs GSTR-2B,
	GSTR-1 vs GSTR-3B, RCM vs cash, tax payable vs credit and cash), each walking from a start to an end and ending at
	the unexplained difference."""
	return trimmed(_gst().reconciliations(gstin, period))


@tool(display_template="Reading GSTR-3B periods")
def gst_gstr3b_periods(gstin: Gstin = None, *, ctx: ToolContext) -> list:
	"""Every GSTR-3B period, newest first: filed or not, each table's books against the filed return, interest and late
	fee due against paid."""
	return trimmed(_gst().gstr3b_periods(gstin))


@tool(display_template="Working out the GSTR-3B figures to file")
def gst_gstr3b_to_file(gstin: OneGstin, period: Annotated[str, "Return period as MMYYYY"], *, ctx: ToolContext) -> dict:
	"""The figures to file in a GSTIN's GSTR-3B for a period (3.1, 3.1.1, 3.2, 4, 5, 6.1) from the books and the claim
	register, what to do before filing, and GSTN's auto-populated GSTR-3B against them when fetched."""
	return trimmed(_gst().gstr3b_prepare(gstin, period))


@tool(display_template="Reading GSTR-1 periods")
def gst_gstr1(gstin: Gstin = None, period: Period = None, *, ctx: ToolContext) -> dict | list:
	"""GSTR-1: without a period, every period with the books against the filed return; with gstin and period, that
	period's summaries, table-by-table comparison and differing documents."""
	if gstin and period:
		return trimmed(_gst().gstr1_detail(gstin, period))
	return trimmed(_gst().gstr1_periods(gstin))


@tool(display_template="Reading the electronic credit ledger")
def gst_credit_ledger(gstin: OneGstin, *, ctx: ToolContext) -> dict:
	"""The electronic credit ledger rebuilt from the filed GSTR-3B returns, period by period (ITC in, credit used,
	closing) against the books' input tax, with the ECRS opening."""
	return trimmed(_gst().credit_ledger(gstin))


@tool(display_template="Explaining ITC posted against ITC claimed")
def gst_itc_bridge(gstin: OneGstin, period: Annotated[str, "Return period as MMYYYY"], *, ctx: ToolContext) -> dict:
	"""ITC of the bills posted in a period against ITC claimed in its GSTR-3B, line by line to a nil difference."""
	return trimmed(_gst().itc_bridge(gstin, period))


@tool(display_template="Reading suppliers' GST checks")
def gst_suppliers(gstin: Gstin = None, *, ctx: ToolContext) -> dict:
	"""Every supplier GSTIN of the company's bills with its checks: cancelled, not in its GSTR-1, GSTR-3B not filed,
	ITC in books against GSTR-2B, documents missing, open IMS actions, last follow-up."""
	return trimmed(_gst().suppliers(gstin))


@tool(display_template="Reading reversals")
def gst_reversals(gstin: Gstin = None, rule: Annotated[str | None, "Rule 37, Rule 37A, Rule 42, Rule 43 or 17(5)"] = None,
				  state: Literal["all", "due", "booked", "reclaim due", "reclaimed"] = "all", *, ctx: ToolContext) -> dict:  # fmt: skip
	"""Every ITC reversal due, booked, reclaim due or reclaimed (Rules 37, 37A, 42 / 43) and the section 17(5) credit,
	with totals and what is reclaimable by financial year."""
	return trimmed(_gst().reversals(gstin, rule, state))


@tool(display_template="Reading the compliance calendar")
def gst_calendar(gstin: Gstin = None, *, ctx: ToolContext) -> dict:
	"""What is due and what to do next: the GST compliance calendar (every duty with its due date and state) and the
	next actions across the open GSTR-3B periods, most urgent first."""
	return trimmed({"calendar": _gst().compliance_calendar(gstin), "next_actions": _gst().next_actions(gstin)})


@tool(display_template="Reading GST TDS / TCS credits")
def gst_tds_tcs(gstin: Gstin = None, period: Period = None, *, ctx: ToolContext) -> dict:
	"""GST TDS (section 51) / TCS (section 52) credits per GSTIN, month and kind: GSTR-2A against the books'
	receivable, and each e-commerce operator's GSTR-8 against GSTR-1 Table 14(a)."""
	return trimmed(_gst().tdstcs(gstin, period))


@tool(display_template="Reading GST notices and applications")
def gst_notices(gstin: Gstin = None, kind: Literal["Notice", "Order", "Application"] | None = None,
				status: Annotated[str | None, "Pending, Replied, Hearing, Order received, Closed or Appeal"] = None,
				*, ctx: ToolContext) -> dict:  # fmt: skip
	"""The register of GST notices, orders and applications, most urgent first: form, reference, periods, due date,
	status, demand and paid per head, and how tax paid is treated."""
	return trimmed(_gst().cases(gstin, kind, status))


@tool(display_template="Reading GSTR-9 / 9C")
def gst_annual(gstin: OneGstin, fy: Annotated[str, "Financial year such as 2025-2026"], *, ctx: ToolContext) -> dict:
	"""One GSTIN's stored GSTR-9 and GSTR-9C for a financial year, every line with its source, and the checks."""
	return trimmed(_gst().annual(gstin, fy))


@tool(display_template="Checking what GST setup is missing")
def gst_setup(*, ctx: ToolContext) -> dict:
	"""The company, its GSTINs with their places, and what stops the app from comparing (portal sessions, downloads,
	ledger openings, account roles…), each done or not."""
	boot = _gst().dashboard_boot()
	return trimmed({"company": boot.get("company"), "gstins": boot.get("gstins"), "setup": _gst().setup_checklist()})


@tool(display_template="Opening the documents behind a figure")
def gst_documents(figure: Annotated[str, "The drill's figure, e.g. home.compare or gstr3b.table"],
				  gstin: Gstin = None, period: Period = None, head: Annotated[str | None, "igst, cgst, sgst or cess"] = None,
				  extra: Annotated[str | None, "The drill's extra, as given"] = None, most: int = MOST,
				  *, ctx: ToolContext) -> dict:  # fmt: skip
	"""The documents behind one figure (from its `drill`), with the lines that reconcile them to the figure and whether
	they add up."""
	return trimmed(_gst().breakup(figure, gstin, period, head, extra=extra) if extra else _gst().breakup(figure, gstin, period, head), most)


GST_TOOLS = [gst_verdict, gst_dashboard, gst_issues, gst_compare, gst_reconciliations, gst_gstr3b_periods,
			 gst_gstr3b_to_file, gst_gstr1, gst_credit_ledger, gst_itc_bridge, gst_suppliers, gst_reversals,
			 gst_calendar, gst_tds_tcs, gst_notices, gst_annual, gst_setup, gst_documents]  # fmt: skip


# ── inter-company ───────────────────────────────────────────────────────────


def _pan(name, companies) -> str:
	try:
		return assistant._company(name, companies)
	except assistant.Refused as e:
		frappe.throw(str(e))


def _pair(company_a, company_b, companies) -> tuple[str, str]:
	a, b = _pan(company_a, companies), _pan(company_b, companies)
	if not a or not b or a == b:
		frappe.throw(_("Name two different group companies."))
	return a, b


@tool(display_template="Summarising every inter-company pair")
def intercompany_summary(*, ctx: ToolContext) -> dict:
	"""Every pair of group companies: each one's balance with the other, the difference, how much of it no line
	explains, and the matched / differing / one-sided documents."""
	roles.check()
	return assistant.group_summary(assistant._companies())[0]


@tool(display_template="Reconciling {{ company_a }} with {{ company_b }}")
def intercompany_pair(company_a: Annotated[str, "A group company"], company_b: Annotated[str, "The other company"],
					  *, ctx: ToolContext) -> dict:  # fmt: skip
	"""One pair of group companies: who owes whom in each one's books, the difference, what it is made of, and the open
	items by age."""
	roles.check()
	companies = assistant._companies()
	return assistant.pair_summary(companies, *_pair(company_a, company_b, companies))[0]


@tool(display_template="Finding open inter-company items")
def intercompany_open_items(company_a: str | None = None, company_b: str | None = None,
							kind: Literal["invoice", "money"] | None = None,
							status: Literal["missing", "differs"] | None = None,
							recorded_by: Annotated[str | None, "Only lines in this company's books alone"] = None,
							from_date: str | None = None, to_date: str | None = None, older_than_days: int | None = None,
							min_amount: float | None = None, sort: Literal["amount", "oldest", "newest"] = "amount",
							limit: int = 20, *, ctx: ToolContext) -> dict:  # fmt: skip
	"""Open inter-company lines (not matched), filtered and sorted, with the documents on each side and the review."""
	roles.check()
	companies = assistant._companies()
	a = _pan(company_a, companies) if company_a else None
	b = _pan(company_b, companies) if company_b else None
	by = _pan(recorded_by, companies) if recorded_by else None
	return assistant.open_items(companies, a=a, b=b, kind=assistant.KINDS.get(kind) if kind else None, status=status, recorded_by=by, from_date=from_date,
								to_date=to_date, older_than_days=older_than_days, min_amount=min_amount, sort=sort,
								limit=max(1, min(int(limit or 20), 50)))[0]  # fmt: skip


@tool(display_template="Finding {{ text }}")
def intercompany_find_document(text: Annotated[str, "A document number, bill number or reference"],
							   *, ctx: ToolContext) -> dict:  # fmt: skip
	"""The inter-company lines whose documents carry this number (document name, bill number or reference)."""
	roles.check()
	if len((text or "").strip()) < 3:
		frappe.throw(_("Give at least three characters of the document number."))
	return assistant.find_document(assistant._companies(), text)[0]


@tool(display_template="Gathering what {{ from_company }} asks {{ to_company }}")
def intercompany_email_facts(from_company: str, to_company: str, *, ctx: ToolContext) -> dict:
	"""What one group company should ask the other to look at, for a reconciliation e-mail the user sends themselves:
	documents missing in their books, amounts or dates that differ, documents only in theirs, and both balances.
	Lines already explained are left out. Draft the e-mail from these facts only; never add bank details."""
	roles.check()
	companies = assistant._companies()
	return assistant.draft_email(companies, *_pair(from_company, to_company, companies))[0]


@tool(display_template="Reading related-party transactions")
def intercompany_related_parties(company: str | None = None, from_date: str | None = None,
								 to_date: str | None = None, *, ctx: ToolContext) -> dict:  # fmt: skip
	"""Related-party transactions (sales, purchases, payments, balances) per company and party over a period."""
	roles.check()
	companies = assistant._companies()
	pan = _pan(company, companies) if company else None
	return assistant.related_party_transactions(companies, pan, from_date, to_date)[0]


INTERCOMPANY_TOOLS = [intercompany_summary, intercompany_pair, intercompany_open_items, intercompany_find_document,
					  intercompany_email_facts, intercompany_related_parties]  # fmt: skip
