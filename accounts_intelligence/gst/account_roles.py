"""GST account roles per GSTIN (audit 2026-12-13, section 3.3; gap P1-4): which of the company's own ledger accounts
plays which part in each registration's GST, on top of India Compliance's company-wide Input / Output / reverse-charge
accounts (GST Settings: read there, never mapped here). Kept in Accounts Intelligence Settings, table gst_account_roles,
one row per GSTIN, role, tax head and account.

Roles (ROLES) and where each sits in the standard flow (the setup note 2026-12-13-gst-account-setup.md):

	Electronic credit ledger   ITC claimed in a return: Dr from Input / Unclaimed on the claim (4A), Cr on the set-off
	                           (6.1 credit used) and on reversals
	Unclaimed ITC              ITC booked but held at the return (not in GSTR-2B, IMS pending, deferred): Dr from Input,
	                           Cr to the credit ledger on the late claim
	Electronic cash ledger     PMT-06 deposits (Dr from Bank), cash used on filing and DRC-03 (Cr)
	Tax payable                the cash part of the set-off (Cr at filing), cleared from the cash ledger
	RCM statement              the portal's RCM liability / ITC statement: Dr on 3.1(d) paid, Cr on 4A(2)/(3) claimed
	Negative liability         credit notes over supplies, carried to the next return's 6.1
	ITC reversed, reclaimable  the ECRS mirror: Rule 37 / 37A, s.16(2)(b)/(c) reversals that come back (4B(2), 4D(1))
	ITC reversed, permanent    GST expense: Rules 38 / 42 / 43 and section 17(5) (4B(1))
	Interest, Late fee,        paid in 5.1 / 6.1, by DRC-03 and on notices
	Penalty
	Mismatch suspense          an opening or books-against-return mismatch: must be nil
	Internal non-GST transfer  documents within one GSTIN, no GST

Rules (validate, on the settings' save): a row's GSTIN is one of the company's own (an ISD registration included); its
head is one the role allows (the ledgers the portal keeps per head take IGST, CGST, SGST or Cess; an internal transfer
account holds every head, All); its account is a ledger of the company, not a group, never one of India Compliance's GST
accounts or a GST TDS / TCS receivable; an account plays one role, under one head; an account that holds a
registration's balance (BALANCE roles) belongs to one GSTIN, an expense account (interest, penalty...) may serve several.

Readers: rows, accounts(gstin, *roles) ({account: head key, or None for All}), itc_accounts(gstin) (the books' ITC of
the GSTIN besides India Compliance's Input accounts, P1-4), payable_accounts(gstin). Nothing here reaches the portal.
"""

import frappe
from frappe import _

from accounts_intelligence import gst

DOCTYPE = "Accounts Intelligence GST Account Role"
FIELD = "gst_account_roles"

CREDIT_LEDGER = "Electronic credit ledger"
UNCLAIMED = "Unclaimed ITC"
CASH_LEDGER = "Electronic cash ledger"
TAX_PAYABLE = "Tax payable"
RCM_STATEMENT = "RCM statement"
NEGATIVE_LIABILITY = "Negative liability"
RECLAIMABLE = "ITC reversed, reclaimable"
PERMANENT = "ITC reversed, permanent"
INTEREST = "Interest"
LATE_FEE = "Late fee"
PENALTY = "Penalty"
SUSPENSE = "Mismatch suspense"
INTERNAL = "Internal non-GST transfer"
ROLES = (CREDIT_LEDGER, UNCLAIMED, CASH_LEDGER, TAX_PAYABLE, RCM_STATEMENT, NEGATIVE_LIABILITY, RECLAIMABLE, PERMANENT,
		 INTEREST, LATE_FEE, PENALTY, SUSPENSE, INTERNAL)  # fmt: skip

HEAD_KEY = {"IGST": "igst", "CGST": "cgst", "SGST": "sgst", "Cess": "cess", "All": None}
PER_HEAD = ("IGST", "CGST", "SGST", "Cess")
ALL = "All"
# the portal keeps these per head: one account per head
HEADED = frozenset({CREDIT_LEDGER, UNCLAIMED, CASH_LEDGER, TAX_PAYABLE, RCM_STATEMENT})
# an account of these holds one registration's balance: one GSTIN only (an expense account may serve every GSTIN)
BALANCE = frozenset({CREDIT_LEDGER, UNCLAIMED, CASH_LEDGER, TAX_PAYABLE, RCM_STATEMENT, NEGATIVE_LIABILITY, RECLAIMABLE})
# the root type each role's account should sit under (the balance sheet's side); others may sit under either
ROOT_TYPE = {CREDIT_LEDGER: "Asset", UNCLAIMED: "Asset", CASH_LEDGER: "Asset", RECLAIMABLE: "Asset",
			 TAX_PAYABLE: "Liability", PERMANENT: "Expense", INTEREST: "Expense", LATE_FEE: "Expense",
			 PENALTY: "Expense"}  # fmt: skip


def heads_of(role: str) -> tuple[str, ...]:
	"""The tax heads a role's row may take."""
	if role == INTERNAL:
		return (ALL,)
	return PER_HEAD if role in HEADED else (*PER_HEAD, ALL)


# ── readers ─────────────────────────────────────────────────────────────────


def rows(gstin: str | None = None) -> list:
	"""The role rows of Accounts Intelligence Settings (one GSTIN's, or all), in the table's order: {gstin, role,
	tax_head, account}; none on a site not migrated for them. Read once inside a periods.cached() block."""
	from accounts_intelligence.gst import periods

	cache = periods._cache()
	key = ("account_roles",)
	if cache is not None and key in cache:
		found = cache[key]
	else:
		found = []
		if frappe.db.table_exists(DOCTYPE):
			found = frappe.db.sql(
				f"""select gstin, role, tax_head, account from `tab{DOCTYPE}`
				where parent = %s and parentfield = %s order by idx""",
				(gst.SETTINGS, FIELD),
				as_dict=True,
			)
		if cache is not None:
			cache[key] = found
	return [r for r in found if gstin is None or r.gstin == gstin]


def accounts(gstin: str, *roles: str) -> dict:
	"""{account: head key ("igst" ...), or None for an account of every head} of the GSTIN's rows of the roles."""
	return {r.account: HEAD_KEY.get(r.tax_head) for r in rows(gstin) if r.role in roles and r.account}


def itc_accounts(gstin: str) -> dict:
	"""{account: head} the GSTIN's books hold input tax credit in besides India Compliance's Input accounts: its
	electronic credit ledger and unclaimed ITC accounts (P1-4: moves between them and Input change nothing)."""
	return {a: h for a, h in accounts(gstin, CREDIT_LEDGER, UNCLAIMED).items() if h}


def payable_accounts(gstin: str) -> dict:
	"""{account: head} of the GSTIN's tax payable accounts (the cash part of the set-off)."""
	return {a: h for a, h in accounts(gstin, TAX_PAYABLE).items() if h}


def mapped_gstins() -> set:
	"""The GSTINs with at least one role row."""
	return {r.gstin for r in rows()}


# ── rules ───────────────────────────────────────────────────────────────────


def ic_accounts(company: str | None) -> dict:
	"""{account: India Compliance's account type ("Input", "Output", "Purchase Reverse Charge", ...)} of the company's
	GST Settings rows: they stay there and are never a role's."""
	if not company or not gst.ic_installed():
		return {}
	from india_compliance.gst_india.constants import GST_ACCOUNT_FIELDS

	found = {}
	for row in frappe.get_all("GST Account", filters={"parent": "GST Settings", "company": company},
							  fields=["account_type", *GST_ACCOUNT_FIELDS]):  # fmt: skip
		for field in GST_ACCOUNT_FIELDS:
			if row.get(field):
				found.setdefault(row[field], row.account_type)
	return found


def tds_tcs_accounts() -> set:
	"""The GST TDS / TCS receivable accounts of Accounts Intelligence Settings (gst_tds_tcs_accounts)."""
	table = "Accounts Intelligence GST TDS TCS Account"
	if not frappe.db.table_exists(table):
		return set()
	return set(frappe.db.sql_list(f"select account from `tab{table}` where parent = %s", gst.SETTINGS))


def validate(table: list, company: str | None, tds_tcs: set | None = None):
	"""Refuse a role table that breaks the rules of the module's docstring (one message per first problem found)."""
	if not table:
		return
	own = set(gst.company_gstins(company)) if company else set()
	ic = ic_accounts(company)
	tds_tcs = tds_tcs_accounts() if tds_tcs is None else tds_tcs
	seen, roles_of, heads_of_account, gstins_of = set(), {}, {}, {}
	for row in table:
		idx = row.get("idx") or len(seen) + 1
		gstin = (row.get("gstin") or "").strip().upper()
		role, head, account = row.get("role"), row.get("tax_head") or ALL, row.get("account")
		if isinstance(row, dict):
			row["gstin"] = gstin
		else:
			row.gstin = gstin
		if gstin not in own:
			frappe.throw(_("GST account roles, row {0}: {1} is not a GSTIN of this company.").format(idx, gstin or "''"))
		if role not in ROLES:
			frappe.throw(_("GST account roles, row {0}: {1} is not a role.").format(idx, role or "''"))
		if head not in HEAD_KEY:
			frappe.throw(_("GST account roles, row {0}: {1} is not a tax head.").format(idx, head))
		if head not in heads_of(role):
			frappe.throw(
				_("GST account roles, row {0}: the portal keeps the {1} per head: give its account IGST, CGST, SGST or "
				  "Cess, one account per head.").format(idx, role)
				if role in HEADED
				else _("GST account roles, row {0}: an {1} account holds every head: give it All.").format(idx, role)
			)  # fmt: skip
		if not account:
			frappe.throw(_("GST account roles, row {0}: give the account.").format(idx))
		details = frappe.db.get_value("Account", account, ["company", "is_group"], as_dict=True)
		if not details or (company and details.company != company):
			frappe.throw(_("GST account roles, row {0}: {1} is not an account of {2}.").format(idx, account, company))
		if details.is_group:
			frappe.throw(_("GST account roles, row {0}: {1} is a group; a role takes a ledger account.").format(idx, account))
		if account in ic:
			frappe.throw(
				_("GST account roles, row {0}: {1} is India Compliance's {2} account in GST Settings; it stays there and "
				  "takes no role here.").format(idx, account, ic[account])
			)  # fmt: skip
		if account in tds_tcs:
			frappe.throw(_("GST account roles, row {0}: {1} is a GST TDS / TCS receivable account.").format(idx, account))
		key = (gstin, role, head, account)
		if key in seen:
			frappe.throw(_("GST account roles, row {0}: {1} is listed twice for {2} {3}.").format(idx, account, gstin, role))
		seen.add(key)
		roles_of.setdefault(account, set()).add(role)
		heads_of_account.setdefault(account, set()).add(head)
		gstins_of.setdefault(account, set()).add(gstin)
	for account, found in roles_of.items():
		if len(found) > 1:
			frappe.throw(_("GST account roles: {0} plays one role only, not {1}.").format(account, ", ".join(sorted(found))))
	for account, found in heads_of_account.items():
		if len(found) > 1:
			frappe.throw(_("GST account roles: {0} holds one head only, not {1}.").format(account, ", ".join(sorted(found))))
	for account, found in gstins_of.items():
		if len(found) > 1 and next(iter(roles_of[account])) in BALANCE:
			frappe.throw(
				_("GST account roles: {0} holds one registration's balance and belongs to one GSTIN, not {1}.").format(
					account, ", ".join(sorted(found))
				)
			)
