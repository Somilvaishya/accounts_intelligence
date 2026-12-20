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

suggest (GET) proposes rows from the account names (propose: role words, head words, and the state, state code or city
of the company's addresses for the GSTIN; with one GSTIN every account is its), lists what it cannot place, what looks
redundant or legacy (advice: move the balance, then disable; never delete) and accounts under the wrong root type; it
writes nothing; an account it lists as redundant (a duplicate included) is never one of its rows. apply_suggestion
(POST) writes chosen rows (or every suggested one not mapped yet) into the table, under the same rules, never a row of
an account the suggestion lists as redundant, and only for whoever may write the settings (their doctype's write
permission: System Manager, Accounts Intelligence Manager). The settings form has a "Suggest GST account roles" button
for both.
"""

import re

import frappe
from frappe import _
from frappe.utils import flt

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


_table = rows  # apply_suggestion's argument is named rows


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


# The roles every regular GSTIN needs before its ledgers can be tied to the returns (phase 0 note, section 6)
CORE = (CREDIT_LEDGER, UNCLAIMED, CASH_LEDGER, TAX_PAYABLE)


def missing_core(gstin: str) -> list[str]:
	"""The core roles (CORE) the GSTIN has no account mapped to, in CORE's order."""
	have = {r.role for r in rows(gstin) if r.account}
	return [role for role in CORE if role not in have]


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


# ── suggest: roles from the account names ───────────────────────────────────

# the usual two-letter codes of the states (vehicle registration style), as account names write them: HR, DL, UP...
STATE_ABBR = {
	"Andaman and Nicobar Islands": ("AN",), "Andhra Pradesh": ("AP",), "Arunachal Pradesh": ("AR",), "Assam": ("AS",),
	"Bihar": ("BR",), "Chandigarh": ("CH",), "Chhattisgarh": ("CG", "CT"),
	"Dadra and Nagar Haveli and Daman and Diu": ("DN", "DD"), "Delhi": ("DL",), "Goa": ("GA",), "Gujarat": ("GJ",),
	"Haryana": ("HR",), "Himachal Pradesh": ("HP",), "Jammu and Kashmir": ("JK",), "Jharkhand": ("JH",),
	"Karnataka": ("KA",), "Kerala": ("KL",), "Ladakh": ("LA",), "Lakshadweep Islands": ("LD",),
	"Madhya Pradesh": ("MP",), "Maharashtra": ("MH",), "Manipur": ("MN",), "Meghalaya": ("ML",), "Mizoram": ("MZ",),
	"Nagaland": ("NL",), "Odisha": ("OD", "OR"), "Puducherry": ("PY",), "Punjab": ("PB",), "Rajasthan": ("RJ",),
	"Sikkim": ("SK",), "Tamil Nadu": ("TN",), "Telangana": ("TS", "TG"), "Tripura": ("TR",), "Uttar Pradesh": ("UP",),
	"Uttarakhand": ("UK", "UT"), "West Bengal": ("WB",),
}  # fmt: skip
GST_WORD = re.compile(r"\b(gst|igst|cgst|sgst|utgst|cess|itc|i gst|c gst|s gst|e rcm|ecl|ecal)\b")
TDS_WORD = re.compile(r"\b(tds|tcs)\b")
HEAD_WORDS = {
	"IGST": re.compile(r"\b(igst|i gst|integrated tax)\b"),
	"CGST": re.compile(r"\b(cgst|c gst|central tax)\b"),
	"SGST": re.compile(r"\b(sgst|s gst|utgst|ut gst|state tax)\b"),
	"Cess": re.compile(r"\bcess\b"),
}
# (role, pattern, needs a GST word): the first that matches the name wins
ROLE_WORDS = (
	(INTERNAL, re.compile(r"\binternal non ?gst\b"), False),
	(CREDIT_LEDGER, re.compile(r"\b(electronic credit ledger|credit ledger|ecl)\b"), False),
	(CASH_LEDGER, re.compile(r"\b(electronic cash ledger|cash ledger|ecal)\b"), False),
	(RCM_STATEMENT, re.compile(r"\be ?rcm\b"), False),
	(NEGATIVE_LIABILITY, re.compile(r"\bnegative liab"), False),
	(SUSPENSE, re.compile(r"\b(mismatch|suspense)\b"), True),
	(UNCLAIMED, re.compile(r"\bun ?claim"), True),
	(RECLAIMABLE, re.compile(r"\b(ecrs|reclaim)"), True),
	(PERMANENT, re.compile(r"\b(gst expense|itc expense|ineligible itc|itc written off|blocked credit)\b"), False),
	(PENALTY, re.compile(r"\bpenalt"), True),
	(LATE_FEE, re.compile(r"\blate fee"), True),
	(INTEREST, re.compile(r"\binterest\b"), True),
	(TAX_PAYABLE, re.compile(r"\bpayable\b"), True),
)
OLD_WORD = re.compile(r"\b(old|legacy)\b")
RATE_WORD = re.compile(r"\d+(\.\d+)? ?%")
UNCLEAR_WORD = re.compile(r"\brevers")
IC_ROOT = {"Input": "Asset", "Output": "Liability", "Purchase Reverse Charge": "Liability",
		   "Sales Reverse Charge": "Liability"}  # fmt: skip
MOVE = "Move its balance to {0} by a journal entry carrying the GSTIN, then disable it (never delete: its history stays)."


def _norm(text: str) -> str:
	return " " + " ".join(re.sub(r"[^a-z0-9%.]+", " ", (text or "").lower()).replace(" . ", " ").split()) + " "


def read_name(name: str) -> dict:
	"""What an account's name says: {gst (a GST word), role, heads, old, rate, unclear, tds}."""
	norm = _norm(name)
	gst_word = bool(GST_WORD.search(norm))
	role = next((r for r, pattern, needs in ROLE_WORDS if pattern.search(norm) and (gst_word or not needs)), None)
	return {
		"gst": gst_word or role is not None,
		"role": role,
		"heads": [head for head, pattern in HEAD_WORDS.items() if pattern.search(norm)],
		"old": bool(OLD_WORD.search(norm)),
		"rate": bool(RATE_WORD.search(norm)) and gst_word,
		"unclear": role is None and gst_word and bool(UNCLEAR_WORD.search(norm)),
		"tds": bool(TDS_WORD.search(norm)),
	}


def places(company: str, own: list) -> list[dict]:
	"""Per own GSTIN, the words an account name places it by: {gstin, state, isd, phrases (state names and cities,
	normalised), abbrs (state codes, upper case)}."""
	from india_compliance.gst_india.constants import STATE_NUMBERS

	state_of = {number: state for state, number in STATE_NUMBERS.items()}
	addresses = frappe.db.sql(
		"""
		select address.gstin, address.state, address.gst_state, address.city
		from `tabAddress` address
		join `tabDynamic Link` link on link.parent = address.name and link.parenttype = 'Address'
		where link.link_doctype = 'Company' and link.link_name = %s and address.disabled = 0
			and ifnull(address.gstin, '') != ''
		""",
		company,
		as_dict=True,
	)
	isd = set(gst.isd_gstins(company))
	out = []
	for gstin in own:
		state = state_of.get(gstin[:2])
		names = {state} | {v for a in addresses if a.gstin == gstin for v in (a.state, a.gst_state)}
		cities = {a.city for a in addresses if a.gstin == gstin}
		phrases = {_norm(v).strip() for v in names | cities if v and _norm(v).strip()}
		abbrs = {code for n in names if n for code in STATE_ABBR.get(n, ())}
		out.append({"gstin": gstin, "state": state, "isd": gstin in isd, "phrases": phrases, "abbrs": abbrs})
	return out


def _placed(name: str, found: list[dict]) -> list[str]:
	norm, tokens = _norm(name), set(re.split(r"[^A-Za-z0-9]+", name or ""))
	return [p["gstin"] for p in found
			if any(f" {phrase} " in norm for phrase in p["phrases"]) or p["abbrs"] & tokens]  # fmt: skip


def _gl(company: str, names: list) -> dict:
	"""{account: (GL entries, balance debit − credit)} of the accounts (cancelled entries left out)."""
	if not names:
		return {}
	return {
		r.account: (int(r.entries), flt(r.balance, 2))
		for r in frappe.db.sql(
			"""select account, count(*) as entries, sum(debit - credit) as balance from `tabGL Entry`
			where company = %s and is_cancelled = 0 and account in %s group by account""",
			(company, names),
			as_dict=True,
		)
	}


def propose(company: str | None = None) -> dict:
	"""The suggestion for the company (the site's): {company, gstins [{gstin, state, isd}], rows [{gstin, role, tax_head,
	account, why, mapped, mapped_as, gl_entries, balance}], unplaced [{account, role, tax_head, why, gstins}],
	redundant [{account, why, advice, gl_entries, balance}], classification [{account, root_type, expected, why}],
	india_compliance {account type: [accounts]}}. Writes nothing."""
	company = company or gst.site_company()
	own = gst.company_gstins(company)
	found_places = places(company, own) if own else []
	ic = ic_accounts(company)
	skip = set(ic) | tds_tcs_accounts()
	chart = frappe.get_all(
		"Account",
		filters={"company": company, "disabled": 0},
		fields=["name", "account_name", "root_type", "is_group"],
		order_by="name",
	)
	read = {a.name: read_name(a.account_name) for a in chart if a.name not in skip}
	read = {n: r for n, r in read.items() if r["gst"] and not r["tds"]}
	gl = _gl(company, [n for n, r in read.items()])
	accounts_by = {a.name: a for a in chart}
	mapped = rows()
	exact = {(r.gstin, r.role, r.tax_head, r.account) for r in mapped}
	mapped_as = {}
	for r in mapped:
		mapped_as.setdefault(r.account, f"{r.role} ({r.tax_head}) of {r.gstin}")

	suggestions, unplaced, redundant = [], [], {}

	def flag(name, why, advice):
		entries, balance = gl.get(name, (0, 0.0))
		redundant.setdefault(name, {"account": name, "why": why, "advice": advice, "gl_entries": entries,
									"balance": balance})  # fmt: skip

	for name, what in read.items():
		account = accounts_by[name]
		role, heads = what["role"], what["heads"]
		entries, balance = gl.get(name, (0, 0.0))
		if account.is_group:
			if role:
				flag(name, f"A group that reads like a {role} account.",
					 "A role takes ledger accounts: map its ledgers and keep this as a group with no postings.")
			continue
		if what["old"]:
			flag(name, "Legacy (\"Old\" in its name).", MOVE.format(f"the current {role or 'GST'} account of its GSTIN"))
			continue
		if what["rate"]:
			flag(name, "Rate-specific: GST accounts are kept per head, not per rate.",
				 MOVE.format("the account of its head (India Compliance's for reverse charge)"))
			continue
		if what["unclear"] or not role:
			if what["unclear"]:
				flag(name, "Its use is unclear from its name (a reversal account).",
					 "If it holds reversals that come back (Rule 37, 37A), map it as \"ITC reversed, reclaimable\"; if "
					 "they never come back (17(5), Rules 38/42/43), move its balance to GST expense; then disable it.")  # fmt: skip
			elif not entries:
				flag(name, "A GST account with no entries.", "Disable it if nothing is to be booked to it.")
			else:
				flag(name, f"No GST role fits its name; it has {entries} entries.",
					 "Find what it holds: " + MOVE.format("the role account (or India Compliance's Input / Output) it "
														  "belongs to"))  # fmt: skip
			continue
		head = ALL if role == INTERNAL or not heads else heads[0]
		if len(heads) > 1 and role != INTERNAL:
			unplaced.append({"account": name, "role": role, "tax_head": ALL, "gstins": [],
							 "why": f"Its name gives more than one head ({', '.join(heads)}): one account per head."})
			continue
		gstins = _placed(account.account_name, found_places)
		if not gstins and len(own) == 1:
			gstins = list(own)
		if not gstins and role in BALANCE:
			every = " and every head in one account" if head == ALL and role in HEADED else ""
			flag(name, f"Company-wide {role} account: no state or city in its name ties it to a GSTIN{every}, so its "
					   "balance cannot be compared with one registration's.",
				 MOVE.format(f"the {role} account of each GSTIN" + (" and head" if every else "")))  # fmt: skip
			continue
		if head == ALL and role in HEADED:
			flag(name, f"Every head in one {role} account: the portal keeps it per head.",
				 MOVE.format(f"the {role} account of each head"))
			continue
		if not gstins:
			gstins = list(own)
			why = f"\"{role}\" in its name and no state: an expense account that serves every GSTIN"
		elif len(gstins) > 1 and role in BALANCE:
			unplaced.append({"account": name, "role": role, "tax_head": head, "gstins": gstins,
							 "why": f"Its name places it in a state with {len(gstins)} GSTINs ({', '.join(gstins)}): "
									"pick the one it belongs to."})  # fmt: skip
			continue
		else:
			where = ", ".join(sorted({p["state"] or p["gstin"] for p in found_places if p["gstin"] in gstins}))
			why = f"\"{role}\" in its name, {where} ({', '.join(gstins)})"
		why += f"; head {head}" if head != ALL else "; every head"
		if not entries:
			why += "; no entries yet"
		for gstin in gstins:
			key = (gstin, role, head, name)
			suggestions.append({"gstin": gstin, "role": role, "tax_head": head, "account": name, "why": why + ".",
								"mapped": key in exact, "mapped_as": None if key in exact else mapped_as.get(name),
								"gl_entries": entries, "balance": balance})  # fmt: skip

	# two accounts for one registration's ledger: keep the busier, merge the other (listed as redundant only: a row
	# the suggestion would map is never one of an account it says to merge and disable)
	groups = {}
	for row in suggestions:
		if row["role"] in BALANCE:
			groups.setdefault((row["gstin"], row["role"], row["tax_head"]), []).append(row)
	for group in groups.values():
		if len(group) > 1:
			group = sorted(group, key=lambda r: (-r["gl_entries"], r["account"]))
			for row in group[1:]:
				flag(row["account"], f"A duplicate of {group[0]['account']} ({row['role']}, {row['tax_head']} of "
									 f"{row['gstin']}).", MOVE.format(group[0]["account"]))  # fmt: skip
	suggestions = [row for row in suggestions if row["account"] not in redundant]

	classification, seen = [], set()
	for row in suggestions:
		expected, account = ROOT_TYPE.get(row["role"]), accounts_by[row["account"]]
		if expected and account.root_type != expected and account.name not in seen:
			seen.add(account.name)
			classification.append({"account": account.name, "root_type": account.root_type, "expected": expected,
								   "why": f"A {row['role']} account belongs under {expected}."})  # fmt: skip
	for name, kind in ic.items():
		account = accounts_by.get(name)
		expected = IC_ROOT.get(kind)
		if account and expected and account.root_type != expected and name not in seen:
			seen.add(name)
			classification.append({"account": name, "root_type": account.root_type, "expected": expected,
								   "why": f"India Compliance's {kind} account belongs under {expected}."})  # fmt: skip
	by_type = {}
	for name, kind in ic.items():
		by_type.setdefault(kind, []).append(name)
	return {
		"company": company,
		"gstins": [{"gstin": p["gstin"], "state": p["state"], "isd": p["isd"]} for p in found_places],
		"rows": suggestions,
		"unplaced": unplaced,
		"redundant": sorted(redundant.values(), key=lambda r: r["account"]),
		"classification": classification,
		"india_compliance": by_type,
	}


def _company(company: str | None) -> str:
	if not gst.enabled():
		frappe.throw(_("GST control is off on this site."))
	site = gst.site_company()
	if company and company != site:
		frappe.throw(_("GST account roles are kept for this site's company ({0}) only.").format(site))
	return site


@frappe.whitelist(methods=["GET"])
def suggest(company: str | None = None) -> dict:
	"""Propose which GST role each of the company's ledger accounts plays for which GSTIN, read from the names; writes nothing.

	Reads the chart of accounts of the site's company (company: the same, or empty) and proposes rows for the GST account
	roles table of Accounts Intelligence Settings: the role from words in the name ("Electronic Credit Ledger", "ECAL",
	"Unclaim", "Payable", "Negative Liability", "E-RCM", "Penalty", "Interest", "Late Fee", "GST Expense", "Mismatch"),
	the head from IGST / CGST / SGST / Cess, the GSTIN from the state, its code (HR, DL) or a city of the company's
	addresses. Returns {company, gstins, rows [{gstin, role, tax_head, account, why, mapped, mapped_as, gl_entries,
	balance}], unplaced [accounts whose GSTIN or head the name cannot tell], redundant [{account, why, advice}: legacy
	"Old", company-wide duplicates, rate-specific, unused, groups: move the balance, then disable; never delete],
	classification [{account, root_type, expected, why}], india_compliance {type: [accounts]} (they stay in GST
	Settings)}. Roles: Accounts User, Accounts Manager, GST Manager, Accounts Intelligence User / Manager, System Manager.
	"""
	from accounts_intelligence.gst.api import VIEW_ROLES, require

	require(VIEW_ROLES)
	return propose(_company(company))


@frappe.whitelist(methods=["POST"])
def apply_suggestion(rows: str | list | None = None) -> dict:
	"""Write chosen GST account role rows, or every suggested row not mapped yet, into Accounts Intelligence Settings.

	rows: a list (or its JSON) of {gstin, role, tax_head, account}, as suggest returns them; empty: every row suggest
	proposes whose account is not mapped yet (accounts it cannot place are left for a person). Rows already in the
	table are skipped, and so are rows of an account the suggestion lists as redundant (legacy, a duplicate...: move
	its balance, then disable it), returned in skipped [{account, why}]; the table's rules apply (one role and one head
	per account, a GSTIN of the company, the heads a role allows) and a row that breaks one refuses the whole write.
	Nothing else in the settings changes. Returns {added, rows, skipped}. Roles: whoever may write Accounts
	Intelligence Settings (System Manager, Accounts Intelligence Manager): the rows are the settings' own.
	"""
	# exactly the settings' own write permission: these rows drive the JE lock and the role checks (L5, L8-L11, 9C)
	frappe.has_permission(gst.SETTINGS, "write", throw=True)
	_company(None)
	if isinstance(rows, str):
		rows = frappe.parse_json(rows) if rows.strip() else None
	suggestion = propose()
	if rows is None:
		rows = [r for r in suggestion["rows"] if not r["mapped"] and not r["mapped_as"]]
	if not isinstance(rows, list):
		frappe.throw(_("rows must be a list of {gstin, role, tax_head, account}."))
	redundant = {r["account"]: r["why"] for r in suggestion["redundant"]}
	wanted, skipped = [], {}
	for row in rows:
		if not isinstance(row, dict) or not all(row.get(k) for k in ("gstin", "role", "tax_head", "account")):
			frappe.throw(_("Each row needs gstin, role, tax_head and account."))
		row = {k: row[k].strip() if isinstance(row[k], str) else row[k] for k in ("gstin", "role", "tax_head", "account")}
		if row["account"] in redundant:
			skipped.setdefault(row["account"], {"account": row["account"], "why": redundant[row["account"]]})
			continue
		wanted.append(row)
	table = [dict(r) for r in _table()]
	have = {(r["gstin"], r["role"], r["tax_head"], r["account"]) for r in table}
	added = []
	for row in wanted:
		row["gstin"] = str(row["gstin"]).upper()
		key = (row["gstin"], row["role"], row["tax_head"], row["account"])
		if key not in have:
			have.add(key)
			added.append(row)
	if not added:
		return {"added": 0, "rows": [], "skipped": list(skipped.values())}
	# the table's rules on the whole table as it will be; the rest of the settings is not touched (a full save would
	# also re-check the site's connection fields, which have nothing to do with these rows)
	validate([*table, *added], gst.site_company())
	last = len(table)
	for idx, row in enumerate(added, last + 1):
		frappe.get_doc({"doctype": DOCTYPE, "parent": gst.SETTINGS, "parenttype": gst.SETTINGS, "parentfield": FIELD,
						"idx": idx, **row}).db_insert()  # fmt: skip
	frappe.get_doc({
		"doctype": "Version", "ref_doctype": gst.SETTINGS, "docname": gst.SETTINGS,
		"data": frappe.as_json({"added": [[FIELD, row] for row in added], "changed": [], "removed": [], "row_changed": []}),
	}).insert(ignore_permissions=True)  # fmt: skip
	frappe.db.set_single_value(gst.SETTINGS, "modified", frappe.utils.now_datetime(), update_modified=False)
	from accounts_intelligence.gst import cache

	cache.on_settings_change()
	return {"added": len(added), "rows": added, "skipped": list(skipped.values())}
