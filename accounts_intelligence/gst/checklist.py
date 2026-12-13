"""The setup checklist (round 6, the comparison's G1–G7): what stops Accounts Intelligence from comparing, one item each,
done or not, with what to do. The Dashboard shows the items not done in one card.

Items, each {key, gstin (null: the company as a whole), done, title, detail, action {label, method, args} | null (a
POST of api.py the page may call, or a dotted gst.<module>.<function>), link PageLink | null (a GST page), route | null
(a Desk route: settings)}:

	otp              a valid GST portal session per GSTIN that files returns (Pull from GST Portal off: one company item)
	gstr1_filed      filed GSTR-1 figures downloaded (D9) per GSTIN ("Download GSTR-1 filed data" off: one company item)
	gstr3b_filed     filed GSTR-3B figures downloaded and readable (D3) per GSTIN
	gstr2a           GSTR-2A downloaded (D10) per GSTIN ("Download GSTR-2A" off: one company item)
	ledger_opening   the credit ledger's opening entered (D12) per GSTIN
	turnover_band    the aggregate turnover band known (settings, or India Compliance's Turnover Records)
	isd              every GSTIN of the company's PAN counted, ISD registrations marked ISD (gstins.setup)
	supplier_status  every supplier's filing known (the Suppliers page: none "not known")
	common_credit    Rules 42 / 43 have common credit wherever there is exempt turnover (no V4 "no common credit")
	account_roles    every account that reads like a GST role account (credit ledger, unclaimed, cash ledger, tax
	                 payable...) is mapped to a GSTIN in Accounts Intelligence Settings (gst/account_roles.py); the
	                 action maps every suggestion (apply_suggestion, of account_roles.py); what the names cannot place
	                 is mapped by hand
	isd_registration an ISD registration when the company has more than one regular GSTIN (section 20 as substituted
	                 from 1-4-2025: common input services go through an ISD; gst/other/isd.py setup_item)

An ISD registration files no GSTR-1 / GSTR-3B and has no GSTR-2A (round 3, R7): the per-GSTIN items are of the GSTINs
that file returns. Nothing here writes; nothing reaches the GST portal.

api.setup_checklist serves the list from the GST pages' cache (up to a day old), except G1: a portal session runs out
by the hour with no record changing, so its items are read at request time (with_live_session) in their place.
"""

import frappe
from frappe.utils import cint

from accounts_intelligence import gst
from accounts_intelligence.gst import periods

SETTINGS_ROUTE = "/app/accounts-intelligence-settings"


def _item(key, title, done, detail, gstin=None, action=None, link=None, route=None) -> dict:
	return {"key": key, "gstin": gstin, "done": bool(done), "title": title, "detail": detail, "action": action,
			"link": link, "route": route}  # fmt: skip


def _link(page, **params) -> dict:
	return {"page": page, "params": {k: v for k, v in params.items() if v not in (None, "")}}


def _issues(gstins) -> list[dict]:
	"""Every issue of the GSTINs (the shared cache: the pages worked them out already)."""
	from accounts_intelligence.gst import cache

	return [i for found in cache.issues_of(gstins).values() for i in found] if gstins else []


def _suppliers() -> dict:
	from accounts_intelligence.gst.other import suppliers

	return suppliers.view()


def _setting(field) -> bool:
	return bool(cint(frappe.db.get_single_value(gst.SETTINGS, field)))


def _periods_text(found) -> str:
	listed = sorted({i["period"] for i in found if i.get("period")}, key=periods.key)
	shown = ", ".join(listed[:6]) + (f" and {len(listed) - 6} more" if len(listed) > 6 else "")
	return f"{len(listed)} period{'' if len(listed) == 1 else 's'} ({shown})"


def session_items(filing=None) -> list[dict]:
	"""G1, as it is now: Pull from GST Portal off (one company item), else each filing GSTIN's portal session."""
	if not _setting("gst_pull_enabled"):
		return [_item("otp", "Turn on pulls from the GST portal", False,
					  "Pull from GST Portal is off in Accounts Intelligence Settings: GSTR-2B, IMS, filing status and "
					  "filed returns are not downloaded, and IMS decisions are not uploaded.", route=SETTINGS_ROUTE)]  # fmt: skip
	from accounts_intelligence.gst import pull

	out = []
	for g in gst.return_gstins() if filing is None else filing:
		valid = pull.session_valid(g)
		out.append(_item("otp", f"GST portal session of {g}", valid,
						 "Logged in: pulls run." if valid else "No valid GST portal session: send an OTP and enter "
						 "it to log in; until then nothing of this GSTIN is downloaded or uploaded.", g,
						 action=None if valid else {"label": "Send OTP", "method": "request_otp", "args": {"gstin": g}}))  # fmt: skip
	return out


def with_live_session(found: list[dict]) -> list[dict]:
	"""The checklist (a cached answer) with its G1 items read now, first, in place of the ones it was worked out with."""
	if not gst.enabled() or not found:
		return found
	return session_items() + [i for i in found if i["key"] != "otp"]


def items() -> list[dict]:
	"""The checklist of the site's company (module docstring), in the order above."""
	if not gst.enabled():
		return []
	company = gst.site_company()
	own = gst.company_gstins(company)
	filing = gst.return_gstins()
	found = _issues(own)
	by = {}
	for issue in found:
		if not issue.get("explained"):
			by.setdefault((issue["code"], issue.get("gstin")), []).append(issue)
	pulls = _setting("gst_pull_enabled")
	out = session_items(filing)  # G1: a portal session

	# G2: filed GSTR-1 figures
	if not _setting("gst_download_gstr1"):
		out.append(_item("gstr1_filed", "Download filed GSTR-1 figures", False,
						 'Turn on "Download GSTR-1 filed data" in Accounts Intelligence Settings (India Compliance\'s '
						 "GSTR-1 API must be on in GST Settings): without the filed figures GSTR-1 is not compared with "
						 "the books and GSTR-9 tables 4–5 are not known.", route=SETTINGS_ROUTE))  # fmt: skip
	else:
		for g in filing:
			missing = by.get(("D9", g), [])
			out.append(_item("gstr1_filed", f"Filed GSTR-1 figures of {g}", not missing,
							 f"Not downloaded for {_periods_text(missing)}: pull them on Portal data." if missing
							 else "Downloaded for every filed period.", g,
							 action={"label": "Pull now", "method": "pull_now", "args": {"gstin": g}} if missing and pulls
							 else None, link=_link("portal", gstin=g)))  # fmt: skip

	# G3: filed GSTR-3B figures
	for g in filing:
		missing = by.get(("D3", g), [])
		out.append(_item("gstr3b_filed", f"Filed GSTR-3B figures of {g}", not missing,
						 f"Not downloaded or not readable for {_periods_text(missing)}: the tables cannot tie and the "
						 "credit ledger is incomplete." if missing else "Downloaded for every filed period.", g,
						 action={"label": "Pull now", "method": "pull_now", "args": {"gstin": g}} if missing and pulls
						 else None, link=_link("gstr3b", gstin=g)))  # fmt: skip

	# G4: GSTR-2A
	if not _setting("gst_download_2a"):
		out.append(_item("gstr2a", "Download GSTR-2A", False,
						 'Turn on "Download GSTR-2A" in Accounts Intelligence Settings: without it Rule 37A, bills not in '
						 "the supplier's GSTR-1 (A2) and supplier GSTR-3B not filed (A3) are not known.",
						 route=SETTINGS_ROUTE))  # fmt: skip
	else:
		for g in filing:
			missing = by.get(("D10", g), [])
			out.append(_item("gstr2a", f"GSTR-2A of {g}", not missing,
							 f"Not downloaded for {_periods_text(missing)}." if missing else "Downloaded for every period.",
							 g, action={"label": "Pull now", "method": "pull_now", "args": {"gstin": g}} if missing and pulls
							 else None, link=_link("portal", gstin=g)))  # fmt: skip

	# G5: the credit ledger's opening
	for g in filing:
		missing = by.get(("D12", g), [])
		out.append(_item("ledger_opening", f"Credit ledger opening of {g}", not missing,
						 "Enter the electronic credit ledger's balance at the start period from the GST portal: until then "
						 "no closing balance is rebuilt and the books' input tax cannot be judged." if missing
						 else "Entered.", g, link=_link("ledger", gstin=g)))  # fmt: skip

	# the turnover band (late fee caps)
	from accounts_intelligence.gst.liability import interest

	band = interest.band(filing[0], periods.latest_open_period()) if filing else None
	out.append(_item("turnover_band", "Aggregate turnover band", band is not None,
					 f"{band} (late fee caps follow it)." if band else "Not set, and India Compliance's Turnover Records "
					 "of the preceding year do not cover every GSTIN: set it in Accounts Intelligence Settings, or a late "
					 "fee that depends on it is not worked out.", route=None if band else SETTINGS_ROUTE))  # fmt: skip

	# owner point 5: every GSTIN of the PAN, ISD marked
	from accounts_intelligence.gst import gstins

	rows = gstins.setup()
	left = [r for r in rows if not r["counted"]]
	noted = [r for r in rows if r["counted"] and r.get("note")]
	problems = [f"{r['gstin'] or r['address']}: {r['why']}" for r in left] + [f"{r['gstin']}: {r['note']}" for r in noted]
	out.append(_item("isd", "Every GSTIN of the company set up (ISD included)", not problems,
					 " ".join(problems) if problems else f"{sum(1 for r in rows if r['counted'])} GSTINs counted, "
					 f"{sum(1 for r in rows if r['counted'] and r.get('isd'))} of them ISD.", route=None))  # fmt: skip

	# G7: suppliers' filing known
	view = _suppliers()
	unknown = [r for r in view.get("rows") or [] if r.get("state") == "unknown"]
	if not view.get("gstr2a_on"):
		detail = (f"{len(unknown)} supplier{'' if len(unknown) == 1 else 's'} not known: GSTR-2A is not downloaded "
				  "(Accounts Intelligence Settings), so their GSTR-1 and GSTR-3B filing cannot be read.")  # fmt: skip
	elif unknown:
		detail = (f"{len(unknown)} supplier{'' if len(unknown) == 1 else 's'} not known: their GSTR-2A is not downloaded "
				  "late enough to tell, or their GSTIN shows cancelled with no date (refresh it in India Compliance).")  # fmt: skip
	else:
		detail = "Every supplier's filing is known."
	out.append(_item("supplier_status", "Suppliers' filing known", not unknown, detail,
					 link=_link("suppliers", state="unknown") if unknown else _link("suppliers"),
					 route=None if view.get("gstr2a_on") else SETTINGS_ROUTE))  # fmt: skip

	# G6: common credit (Rules 42 / 43)
	none = [i for i in found if i["code"] == "V4" and i.get("document") == "no common credit marked" and not i.get("explained")]
	from accounts_intelligence.gst.reversal import rule42

	out.append(_item("common_credit", "Common credit for Rules 42 / 43", not none,
					 (f"Exempt turnover with no common credit in {_periods_text(none)} "
					  f"({', '.join(sorted({i['gstin'] for i in none}))}): the setting is \"{rule42.basis()}\"; tick "
					  "\"Common credit (Rules 42/43)\" on the bills whose credit serves both, or explain that none does.")
					 if none else f"Common credit is worked out ({rule42.basis()}).",
					 link=_link("reversals", rule="Rule 42"), route=SETTINGS_ROUTE if none else None))  # fmt: skip

	out.append(roles_item(company))
	from accounts_intelligence.gst.other import isd

	out.append(isd.setup_item())  # section 20 from 1-4-2025: several regular GSTINs need an ISD registration
	return out


def _names(found, shown=3) -> str:
	names = sorted({r["account"] for r in found})
	return ", ".join(names[:shown]) + (f" and {len(names) - shown} more" if len(names) > shown else "")


def roles_item(company) -> dict:
	"""Audit 3.3: the company's GST role accounts mapped (account_roles.propose)."""
	from accounts_intelligence.gst import account_roles

	found = account_roles.propose(company)
	mapped = {r.account for r in account_roles.rows()}
	todo = [r for r in found["rows"] if not r["mapped"] and not r["mapped_as"]]
	unplaced = [r for r in found["unplaced"] if r["account"] not in mapped]
	redundant = found["redundant"]
	parts = []
	if todo:
		count = len({r["account"] for r in todo})
		parts.append(f"{count} account{'' if count == 1 else 's'} read like GST role accounts and are not mapped "
					 f"({_names(todo)}): map the suggested roles, then check them in Accounts Intelligence Settings.")  # fmt: skip
	if unplaced:
		parts.append(f"{len(unplaced)} cannot be placed from their names ({_names(unplaced)}): map them by hand.")
	if not parts:
		parts.append(f"{len(mapped)} account{'' if len(mapped) == 1 else 's'} mapped.")
	if redundant:
		parts.append(f"{len(redundant)} look redundant or legacy ({_names(redundant)}): move their balances, then disable "
					 "them (Suggest GST account roles lists why).")  # fmt: skip
	return _item("account_roles", "GST account roles mapped", not todo and not unplaced, " ".join(parts),
				 action={"label": "Map the suggested roles", "method": "gst.account_roles.apply_suggestion", "args": {}}
				 if todo else None, route=SETTINGS_ROUTE)  # fmt: skip
