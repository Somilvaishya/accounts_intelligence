# GST round 6 — notices and applications, reconciliation statements, classification, and the comparison's fixes — Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development for every backend change. Steps use checkbox (`- [ ]`) syntax.

**Owner (2026-12-13):** "keep our important and correct pointers, fix all bugs, and make sure easiness is the key", with seven points:
1. GST notices and orders: status pending / closed, due date, in favour / against, penalty amount, settled, tax paid claimable or expense.
2. Application requests filed: the same.
3. Reversals made for last year or a period that are reclaimable.
4. Dashboard needs period selection, effective evenly over all tabs, near the GST (GSTIN) selection.
5. Delhi ISD GSTIN not added.
6. Filter on the basis of location — GSTIN.
7. Purchases and sales bifurcation: goods, services, capital goods, branch transfers.

and the comparison "/media/psf/Shared/erp16 GST vs Dashboard Comparison.pdf" (Value Square Advisor, 13-12-2026, erp16 = the owner's live site, 9 GSTINs of K.G. Overseas, India Compliance 16.12).

**Kept from the comparison (correct and important):** U2 Rules 42/43 at 0 (a bug), U3 reconciliation statements, U5 law checks (Rule 86B, interest unpaid, Sec 17(5) watch, pending supplier credit notes — Sec 16(4) lapse exists as R15), U6 branch-transfer match and goods / services / capital / branch classification (= owner point 7), U7 a GSTR-2A list, U10 the ITC-by-posting-month vs ITC-by-claim-period bridge, U11 GSTR-1 table-wise comparison, U12 month-close steps for the statements, G7 supplier GSTIN status unknown, G8 noise (79,205 red issues; 72,390 "documents changed after claim / filing"), and G1–G5 as a setup checklist.
**Not taken, already in the app:** U9 drill-down and column filters, U8 job work / ITC-04 page, the ISD page, Excel export, 2A download (a setting). **Deferred:** U4 portal ledger import (needs sample CSVs from the owner), e-commerce TCS vs Table 14 (owner moved TDS / TCS out of GST), PDF / JSON export (Excel is enough; easiness).

**Easiness rules (binding):** no new top-level tab unless unavoidable — new things live where the accountant already looks: Notices & applications under More with a Dashboard line when something is due; Reconciliations under GSTR-3B; Classification as a "By type" switch inside Compare (Purchases / Sales); law checks as issues that surface in Needs you; setup gaps as one Dashboard card. One period selector and one GSTIN (location) selector in the top bar drive every page.

## Global constraints

Rounds 2–5 stand (no live GSTN call from tests or GGIL; GGIL read-only; Indian amount format; commits with explicit paths, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; every figure drills to its documents and adds up; cache-first `@fresh.cached`; one status vocabulary). Test sites: backend A → `test.localhost`, B → `test2.localhost`, C → `test3.localhost`. India Compliance on the owner's site is 16.12: any new IC import must resolve on IC `origin/version-16` too.

## Pinned contract (backends produce, frontend consumes)

| Where | Contract |
|---|---|
| Setup checklist (A) | `api.setup_checklist()` GET cached → `[{key: "otp" \| "gstr1_filed" \| "gstr3b_filed" \| "gstr2a" \| "ledger_opening" \| "turnover_band" \| "isd" \| "supplier_status" \| "common_credit", gstin \| null, done: bool, title, detail, action: {label, method, args} \| null, link: PageLink \| null}]`; Dashboard shows the not-done ones in one card. |
| GSTIN diagnostics (A) | `api.gstin_setup()` GET → every GSTIN on the company's addresses: `{gstin, address, state, location (address title / city), category (Regular / ISD / SEZ…), counted: bool, why: str \| null}` — so a missing Delhi ISD GSTIN shows why (other PAN, address disabled, not linked to the company, no PAN on Company). `boot.gstins[]` adds `location` (address title or city) and keeps `isd`. |
| ITC bridge (A) | `api.itc_bridge(gstin, period)` → `{by_posting: heads, by_claim: heads, lines: [{label, heads, drill}]}`: books ITC of bills posted in the month vs ITC claimed in the month's return, the bridge lines (posted earlier claimed now, posted now claimed later / deferred / not claimable, reversals) ending at a nil difference. |
| Reversals reclaimable (A) | `api.reversals` rows already carry `reclaim due`; add `reclaimable: {count, amount, by_fy: [{fy, count, amount}]}` to the response, all periods incl. last FY. |
| Notices & applications (B) | Doctype `Accounts Intelligence GST Case` (kind Notice / Order / Application; form e.g. ASMT-10, DRC-01, DRC-01A, DRC-07, RFD-01, REG-14, LUT, APL-01, Other; reference no; GSTIN; periods; issued / filed on; due date; status Pending / Replied / Hearing / Order received / Closed / Appeal; outcome In favour / Against / Partly / —; demand per head tax / interest / penalty / late fee; paid / settled per head with payment references (DRC-03, cash ledger); treatment of tax paid: Claimable as ITC / Expense; notes; attachments). `api.cases(gstin=None, kind=None, status=None)` GET → `{rows: [...], totals: {pending, due_7d, overdue, demand, paid}}`; create / edit via Desk form or `api.case_save` (claim roles). Due dates feed the compliance calendar and Needs you ("2 notices due this week"). |
| Classification (B) | `api.compare(kind="purchases" \| "sales", …, group_by="type")` → one row per type: purchases goods / services / capital goods / branch transfer in / RCM / import; sales goods / services / branch transfer out / exempt / export / SEZ — books value, tax, 2B / GSTR-1 side where known, drill. A branch transfer = a document between two GSTINs of the same PAN (company's own). `api.branch_transfers(period)` → sender invoices vs receiver bills per pair of own GSTINs: sent, booked, difference, unmatched documents, drill. |
| Law checks (B) | New issue codes, each a normal issue (area "liability" / "itc") so they appear in Issues and Needs you: Rule 86B (≥ 1% of output tax in cash when taxable supplies in the month exceed ₹50 lakh, "check exemption" amber when exemptions may apply), interest unpaid (L3 exists — confirm and surface), Sec 17(5) watch (amber: books or portal documents whose HSN / SAC or supplier points to blocked credit — motor vehicles 8703 / 8711, food and beverages, club, health / life insurance, works contract for immovable property), pending supplier credit notes in IMS (ITC reduction exposure). Titles in `gst/codes.py`. |
| Reconciliation statements (C) | `api.reconciliations(gstin, period)` GET cached → `[{key: "gstr1_books" \| "2b_books" \| "3b_2b" \| "gstr1_3b" \| "rcm_cash" \| "liability", title, start: {label, heads}, lines: [{label, sign "+"\|"-", heads, drill}], end: {label, heads}, unexplained: heads, state: "nil" \| "difference" \| "not_known", why}]`; each statement ends at "Unexplained difference" (nil within rounding). Month close adds a step "Reconciliation statements nil". |
| GSTR-2A list (C) | `api.compare(kind="purchases_2a", …)` → every 2A document with 2B / books / IMS status and supplier filing; "2A only" status. |
| GSTR-1 tables (C) | `api.gstr1_detail` adds `tables: [{table: "4A" \| "4B" \| "5" \| "6A"…, books: heads + taxable + count, filed: …, difference, drill}]` incl. B2B inter / intra, B2CS inter / intra, exports and SEZ with / without tax, CDN, exempt. |
| Rules 42/43 (A) | Common credit no longer depends only on bills marked by hand: default C2 = ITC of claimed bills' items that are not stock items for resale (services, expenses, consumables) unless the bill / item is marked exclusively taxable or non-business; a setting `gst_common_credit_basis` ("Marked bills only" / "Non-stock items" default). Rule 42(2) annual true-up row. Acceptance: Delhi Oct C2 1,33,222.37 × E 10,020 / F 7,24,82,407.45 = 18.42 (1.08 / 8.67 / 8.67) when the bills are classed as in the comparison. |
| Noise (A) | "Changed after claimed / filed / locked" counts only GST-relevant changes (GSTIN, posting date, party GSTIN, place of supply, item tax amounts / taxable / HSN, is_return, RCM) — never payment status, outstanding, or other modified bumps; Issues groups by code with counts first. Acceptance on GGIL: the count drops from the noisy figure to only real edits (report before / after). |

## Frontend (agent F)

- Top bar: GSTIN selector shows **location** (address title / city · state · GSTIN), searchable, includes ISD GSTINs (marked ISD); one **Period** selector (month / quarter / FY / range) next to it that every page reads — Dashboard included (owner point 4); pages that work on one month use the end of the range.
- Dashboard: setup checklist card (only not-done items); Notices line when due / overdue; ITC bridge on demand from the purchases row.
- New screens, inside existing menus: More → Notices & applications (list with status chips, due dates, demand / paid / treatment, "New" button opening the Desk form or a dialog); GSTR-3B → Reconciliations (statements as Add / Less walks ending at the unexplained difference, every line drillable); Compare → "By type" switch (classification) and a Branch transfers view; Compare Purchases source switch 2B / 2A.
- Reversals: "Reclaimable" chip with amount by FY (incl. last year).
- GSTR-1 page: table-wise comparison.
- Easiness: every new view keeps one primary action; plain-language "What to do here" entries in `help.ts`.

## Tasks

- [ ] A (test.localhost): setup checklist, GSTIN diagnostics + location + ISD, ITC bridge, reversals reclaimable, Rules 42/43 common-credit default + annual row, noise fix.
- [ ] B (test2.localhost): GST Case doctype + API + calendar / Needs you, classification + branch transfers, law checks.
- [ ] C (test3.localhost): reconciliation statements + month-close step, 2A list, GSTR-1 tables.
- [ ] F: top-bar GSTIN (location) + period for every page, setup card, new screens, help text.
- [ ] Coordinator: full suite, fresh review, IC version-16 import check, GGIL read-only check, push development and Somil's main.
