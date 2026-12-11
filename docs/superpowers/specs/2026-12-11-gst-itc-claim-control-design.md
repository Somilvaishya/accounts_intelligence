# GST ITC Claim Control in Accounts Intelligence — Design

Date: 2026-12-11 · Branch: `development` of `sagarrgarg/accounts_intelligence` (fork of `Somilvaishya/accounts_intelligence`) · Status: approved by owner 2026-12-11; built in milestones M1–M5 (plans in docs/superpowers/plans/)

## 1. Intent

Accountants of the group still do most GST reconciliation by hand even though India Compliance (IC) downloads 2B/IMS and matches invoices. The claim decision per bill, the IMS action, the 2B period and the filed GSTR-3B are four separate facts that nobody keeps in step, so the same bill can be claimed in books while it is rejected or pending in IMS, claimed twice, or never claimed and lapse.

This round builds **ITC claim control**: an always-current, bill-by-bill register of what is claimed and what is not, where claiming a bill and accepting it in IMS are tied together in strict steps, every break of those steps is blocked or shown in red, and every month whose portal data is missing is shown in red. It lives inside Accounts Intelligence (AI) so the group server sees every company's position next to the existing inter-company reconciliation.

The register is AI's own (fields on the bill, Section 5.5), and IC's `itc_claim_period` is tightly coupled to it (owner: "put a new claimed/unclaimed field", then "use your own claim/unclaim also with itc_claim_period, tightly coupled"): for every bill AI controls, `itc_claim_period` always equals the register — the claimed period, or `Deferred` when unclaimed. Claiming or unclaiming in AI writes it; editing it on the bill is a claim or unclaim through the same checks; IC's own automatic moves are filtered out for those bills. IC's GSTR-3B report filtered by ITC Claim Period therefore shows exactly the register.

The owner's words that set the bar: "anytime reco, each and every bill claimed or not, URD and RD separate, tight"; "not that claimed in ERP rejected in IMS"; "block, keep it tighter"; "if any of the previous month's data not downloaded show it separately red"; "100% system, up and running without bugs, errors, logic errors"; existing AI pages must stay clean with an easy switch to the new section.

## 2. Goals, non-goals, anti-goals

Goals (this round):
1. Claimed / Unclaimed view per GSTIN and for the whole company (Overall), by month, quarter and financial year, at bill level, with registered (RD) and unregistered (URD) supplies kept apart.
2. AI's own claim register on every bill (Claimed in period P / Unclaimed / Not claimable), set only through AI's claim action and checked against the step chain (Section 5).
3. Blocks that stop any change which breaks the chain (Section 7).
4. Red list of every break, current period and earlier periods shown separately (Section 6).
5. Red panel of every missing portal download for past months (Section 8).
6. Tie-out of each filed GSTR-3B Table 4 against the register; a period's claims lock once it ties (Section 9).
7. Actions from the dashboard: claim / unclaim, defer with reason, IMS Accept / Reject / Pending, upload to portal, 2B regenerate, explain a red item — all through the same checks as the blocks; portal actions through IC's own functions.
8. Portal data pulled through IC's API classes on a schedule, with session status per GSTIN.
9. Group server: every company's GSTIN × month status, and the inter-company chain (group company's invoice → buyer's IMS / 2B / claim).

Non-goals (later rounds, each with its own design): GSTR-1 vs books table-wise; GSTR-3B liability, 6.1, cash and credit ledgers, RCM and ECRS statements; compliance engine (Rule 42/43, 86B, 37 per-bill reversal tracking, e-invoice, HSN, etc.); job work / ITC-04; GSTR-6; GSTR-9 / 9C; 2A-only analysis; TDS. The AI assistant is not extended to GST this round.

Anti-goals (failure even if it "works"):
- Showing a period as fine while any of its portal data is missing or any red item is open.
- Two different answers to "is this bill claimed, and in which period": the register and IC's `itc_claim_period` never disagree for a bill AI controls (a disagreement is fixed at once, or red where it cannot be fixed).
- Overriding IC's 3B filing status: AI reads it only.
- Any write to the GST portal that breaks the chain.
- A register that can differ from the filed 3B without showing it.
- Live GSTN calls from the local copies of production sites (real credentials; OTPs go to real phones) without the owner's explicit OK.
- Breaking or cluttering the existing inter-company pages.
- Float equality or netting tax heads together; rounding before display.

## 3. Constraints (verified in code, IC v16.10.1, AI `development` @ 0d135eb)

India Compliance:
- `Purchase Invoice.itc_claim_period` (Autocomplete, MMYYYY or `Deferred`), also on Bill of Entry and ISD Recipient Invoice. IC sets it on submit (posting month), on match (later of posting month and 2B period, or `Deferred`), on IMS action (Accepted: IMS period; Rejected/Pending: `Deferred`), skipping bills in filed periods; its form script also sets it on drafts; IC's migration back-filled the posting month on old bills (`patches/v15/update_itc_claim_period.py`). Every automatic move (match `purchase_reconciliation_tool/__init__.py:1003`, manual link `purchase_reconciliation_utils.py:49`, IMS action `gst_invoice_management_system.py:194`) ends in one function, `itc_claim._bulk_update(updates, doctype, source)`, which writes with `frappe.db.set_value` and adds an Info comment per bill; it is looked up at call time, so wrapping it covers every caller. Form path: `set_or_validate_itc_claim_period` on validate (PI `overrides/purchase_invoice.py:74`, BoE `bill_of_entry.py:72`, ISD `isd_recipient_invoice.py:46`) and `validate_itc_claim_period_on_update_after_submit` (warns only). Unlinking does not reset it. Quarterly filers: `GST Return Log` period = quarter-end month, while IC's report filter accepts any month of the quarter. Frappe runs `before_request` (`frappe/app.py:244`) and `before_job` (`utils/background_jobs.py:269`) hooks in every request and job.
- `GST Inward Supply`: one row per portal document; `is_downloaded_from_2b/2a/ims`, `return_period_2b`, `sup_return_period`, `itc_availability` (Yes/No/Temporary), `ims_action` (local wish), `previous_ims_action` (portal value at last download; differ ⇒ pending upload), `link_doctype/link_name`, `match_status`, declared ITC reduction fields (`itc_reduction_required`, `declared_igst/cgst/sgst/cess`, `is_itc_reduction_blocked`), `is_pending_action_allowed`, `is_supplier_return_filed`. Merge key excludes `company_gstin`. IC writes `ims_action` by raw SQL in `update_action`, unlink, declared overrides; only `create_inward_supply` saves the doc.
- IMS covers B2B, B2BA, B2B-DN, DNA, CN, CNA only. Downloads: `download_gstr_2b(gstin, periods)`, `download_gstr_2a`, `download_ims_invoices(gstin)` (utils/gstr_2), wrapper `download_gstr` (PRT, skips already-logged periods unless `force`). 2A/2B downloads write `GSTR Import Log` (gstin, return_type `GSTR2b`/`GSTR2a`, return_period, classification, `data_not_found`, `dont_redownload`, `request_id` for queued); a 2B that is `not_generated` or fails writes nothing. **IMS downloads write no import log** unless queued, and `IMS-ALL-<gstin>` (GST Return Log) is created once and never updated — IC keeps no "last IMS download" time. `create_inward_supply` saves each row (doc events fire). Queued tokens are processed by IC's `*/5` cron.
- 2B regenerate: `GSTR2bAPI.regenerate` (GEN2B) + `generation_status`; IC polls only from the browser, so a server job must poll and re-download itself.
- IC schedules: 2A/2B auto-download at 02:00 on chosen weekdays (needs `enable_auto_reconciliation` and a valid session); **IMS is never auto-downloaded; the 04:00 auto-reconcile does not actually reconcile** (only saves the PRT single). Reconciliation runs only through `Reconciler(...).reconcile()` / `IMSReconciler().reconcile()`.
- Session: unattended calls work while the `GST Credential` auth token is valid. A call with an expired token inside a job **wipes the token** (`reset_auth_token`) and raises — so our jobs must check `session_expiry` first and never call with an expired session. IC refreshes tokens every 10 min only when auto-reconciliation is enabled. OTP endpoints: `india_compliance.gst_india.utils.gstr_utils.request_otp(company_gstin)` / `authenticate_otp(company_gstin, otp)`.
- `GSTR3bAPI(gstin, period)`: `get_data` (RETSUM, filed/saved 3B), `get_itc_liab_data` (AUTOLIAB), `get_system_calc_interest`, `get_itc_reversal_bal`, `get_rcm_bal`. **IC never calls them and the repo has no sample response.**
- IC's 3B ITC rules (`utils/gstr3b/gstr3b_inward_data.py`): row by sub-category — Import Of Goods → 4A(1) IMPG, Import Of Service → 4A(2) IMPS, ITC on Reverse Charge → 4A(3) ISRC, Input Service Distributor → 4A(4), All Other ITC → 4A(5); item-level `is_ineligible_for_itc` (17(5) etc.) goes in 4A **and** 4B(1) (nets to zero); PoS-restricted ITC goes to 4D(2) only; Journal Entries of voucher type "Reversal Of ITC" → 4B(1)/(2) by reason, "Reclaim of ITC Reversal" → 4D(1), by posting date. Output keys `iamt/camt/samt/csamt`.
- 3B filing status: `update_gstr_returns_info(company, gstin)` (public API RETTRACK, no session) → `GST Return Log` `GSTR3B-MMYYYY-gstin`, `filing_status` "Filed" with ARN and filing date. A user can also mark a period Filed / Unfiled by hand (`itc_claim.update_gstr3b_filing_status`, no ARN). AI reads this; it does not override it. Quarterly 3B period = quarter-end month (`get_period`).
- IC's category sets are not consistent: its B2B matching query uses Registered Regular / Tax Deductor / Tax Collector / Input Service Distributor and puts UIN Holders with SEZ / Overseas (`purchase_reconciliation_tool/__init__.py:394-403`), while `guess_classification` maps UIN Holders to B2B. We follow the matching query, because it decides which bills IC can link.
- Reverse-charge bills from registered suppliers appear in 2B (`GST Inward Supply.is_reverse_charge`) but not in IMS.
- Permissions: `validate_company_access`, `validate_company_gstin_access`, `@validate_gstin_permission`. IC roles = Accounts Manager / Accounts User (no IC-specific roles).

Accounts Intelligence:
- One company per site (Default Company); modes Client / Server on one Select; signed sync over `accounts_intelligence.api.sync` (1 MB body cap); "internal transfers" is the template for a computed stream (hash-gated, on change and at least daily, server replaces the entity's copy).
- `/intelligence` is a React 18 + Vite + Tailwind SPA built into `public/frontend` (bundle committed), served **only on the server**; on client sites `roles.page_access` redirects to the server. Boot data has no mode or roles. Header label "Inter-company reconciliation" is static; sidebar is reconciliation-only. Indian number format already in `format.ts`; GSTIN→state helper exists. No frontend tests; `tsc` strict.
- Roles: Accounts Intelligence Manager / User; `roles.check()`, `check_manager()`.
- Tests: `bench --site <test-site> run-tests --app accounts_intelligence`, two sites faked in one DB.
- AI is not yet installed on any site of this bench. The build installs it locally on `test.localhost` (tests), `ggil.localhost` and `erp16.localhost` (local copies, client mode, pulls off) and a new local group site (server mode). Hook order (AI after IC) holds because AI is installed after IC on each site; a test asserts it.

Local data (copies of production): GGIL on `ggil.localhost` (3 GSTINs 06/07/09, IC API enabled, 2B gaps: Haryana Sep-26, Delhi May–Aug-26; filed 3B values never downloaded), GGSPL on `erp16.localhost` (07/09). A first count on GGIL using IC's back-filled claim periods found 5 bills claimed while IMS Pending, 862 claimed bills with no 2B link, 119 claimed before their 2B month, 655 2B documents without a bill, 242 IMS records on No Action, 56 IMS actions not uploaded — the first run will be very red.

## 4. Approaches considered

Where the code lives:
- **A. Inside `accounts_intelligence` in the fork, PRs to Somil's `development` (chosen by owner).** One app, one `/intelligence`; IC is an optional dependency handled like BNS (feature off when IC is absent).
- B. Separate app plugged into AI — rejected: owner asked for it inside AI; would still need extension points upstream.

Where "claimed" is recorded:
- **A. AI's own register fields on the bill, with IC's `itc_claim_period` tightly coupled to it (chosen by owner).** One decision (claim / unclaim) writes both; IC's automatic moves are filtered out for bills AI controls, so nothing has to be undone afterwards. The register can be corrected until the filed 3B ties out, then locks.
- B. IC's `itc_claim_period` alone as the register, with blocks on every change and a sweep after IC's raw-SQL moves — rejected: it fights IC after every match and IMS action, and IC's back-filled history (posting month on every old bill) could not be corrected once periods were filed.
- C. Own register with IC's field left uncoupled — rejected by owner: two answers to the same question, and IC's 3B report would disagree with the register.

How the state is kept:
- **A. Live computation from IC's data and the register on every request, plus one stored record per GSTIN × filed period (chosen).** Anytime reconciliation needs no "Compute" step; the stored period record freezes what was filed and the tie-out result.
- B. The spec's monthly "Reco Run" snapshots (Draft/Computed/Locked) — rejected: month-end batch, stale between runs, owner wants anytime.

How tight:
- **Block (owner's choice)** — refuse changes that break the chain: at claim, at IMS action save, and at IMS upload; flag in red what cannot be blocked (history, portal-side facts).
- Flag only — rejected by owner.

Portal data:
- **IC's API classes and download functions (owner's choice)**, called by our jobs; never our own GSTN client, no credentials in AI.

## 5. The chain, the bill states and the register

### 5.1 Which bills follow which chain

Bills = submitted Purchase Invoice, Bill of Entry, ISD Recipient Invoice with a `company_gstin` of this site's company, `is_opening = "No"`. Rules are applied in this order; the first that fits decides.

| Class | Rule (IC fields) | Chain | 3B row |
|---|---|---|---|
| URD / Composition / no ITC | eligible ITC tax = 0, or `gst_category` Unregistered / Registered Composition and not RCM | No ITC ever; listed separately; never "Unclaimed" | — |
| RD – PoS-restricted | `ineligibility_reason` = "ITC restricted due to PoS rules" | Never claimable; own block | 4D(2) info |
| RD – Imports | Bill of Entry | 2B (IMPG/IMPGSEZ) → claim | 4A(1) |
| RD – ISD | ISD Recipient Invoice | 2B (ISD) → claim | 4A(4) |
| RCM – import of services | PI `is_reverse_charge = 1`, `gst_category` Overseas | No portal document; claim from the RCM tax period | 4A(2) |
| RCM – registered | PI `is_reverse_charge = 1`, registered supplier | 2B row shown for information; claim from the RCM tax period | 4A(3) |
| RCM – unregistered | PI `is_reverse_charge = 1`, unregistered supplier | No portal document; claim from the RCM tax period | 4A(3) |
| **RD – B2B (IMS chain)** | PI, `gst_category` in Registered Regular / Tax Deductor / Tax Collector / Input Service Distributor (IC's B2B matching set), not RCM | Full chain 5.2 (`is_return = 1` ⇒ supplier credit-note chain, 5.3) | 4A(5) |
| RD – SEZ / UIN / Overseas goods | PI, `gst_category` in SEZ / Overseas / UIN Holders (IC's second matching set), not RCM | 2B → claim (no IMS) | 4A(5) (IC's sub-category decides IMPG where it applies) |

"RCM tax period" = the bill's posting month (RCM tax is paid in the same 3B, so ITC can be taken in it or later). Category sets follow IC's matching query, because that decides which bills IC can link. The 3B row of each bill is taken from IC's own sub-category logic so our figures line up with IC's.

### 5.2 Steps for an RD – B2B bill

| Step | Passed when |
|---|---|
| ① Matched | a `GST Inward Supply` row has `link_doctype` = the bill's doctype and `link_name` = the bill |
| ② IMS decided | the linked row's `ims_action` = Accepted (No Action is not a decision) — or the row was never in IMS but is in 2B |
| ③ Portal confirms | `previous_ims_action` = `ims_action` (uploaded), or the row is in a downloaded 2B |
| ④ In 2B by P | `is_downloaded_from_2b = 1`, `itc_availability` ≠ "No", and `return_period_2b` = P — or an earlier period Q when the bill carries a defer reason other than "Awaiting portal" (claimed later because goods arrived later, Rule 37 paid, dispute settled; the law allows a later claim up to Sec 16(4)) |
| ⑤ Claimed in P | AI register: `ai_itc_claimed_in` = P (5.5) |
| ⑥ Filed and tied | 3B for P is Filed and the period tie-out (Section 9) has no gap |

Other classes use only the steps that apply to them: the 2B step (④) where the class has a portal document that the chain requires (Imports, ISD, SEZ / UIN / Overseas goods), the RCM tax period for RCM classes, then ⑤ and ⑥.

"P" for a quarterly filer = the quarter's 3B period (quarter-end month); any month inside the quarter maps to it.

States (derived on every request from the register and IC's data):
- **Claimed** — register says claimed in P. Shown with the period's position: awaiting filing / filed, not tied / tied (locked). Breaks are red items, not a different state.
- **Ready for 3B P** — not claimed, and every step up to ④ passes for open period P.
- **Unclaimed** — everything else that can carry ITC, grouped by the first step not passed and by defer reason.
- **Not claimable** — URD / Composition / no ITC and PoS-restricted, in their own block.
- **Portal only** — a 2B or IMS document with no bill (step ① fails from the portal side).

### 5.3 Supplier credit notes (our debit notes)

The supplier's CN in IMS links (when IC matches it) to our PI with `is_return = 1`, whose `return_against` is the original bill. Declared ITC reduction on accepting the CN must be: full CN tax if the original bill is Claimed in the AI register; zero ("nothing claimed") if it is not. The dashboard pre-fills `declared_*` from this. Unmatched CN or no `return_against` ⇒ cannot be computed: the user declares and must enter a note. Our debit note (PI `is_return = 1`) is itself claimed through the register like any bill, with negative amounts, in the period its CN is in 2B.

### 5.4 Amount per bill

ITC of a bill = sum of item `igst/cgst/sgst/cess_amount` on items with `is_ineligible_for_itc = 0` (returns negative), heads kept separate. Ineligible items (17(5) etc.) are not part of the register; they appear in 4A and 4B(1) alike and net to zero, so they do not affect the tie-out. Portal amount = the linked row's `igst/cgst/sgst/cess` (credit notes negative, as IC does).

### 5.5 The register

Fields on Purchase Invoice, Bill of Entry and ISD Recipient Invoice (Section 11): `ai_itc_status` (Unclaimed / Claimed / Not claimable), `ai_itc_claimed_in` (MMYYYY), `ai_itc_claim_source` (Claim / Opening (IC)), `ai_itc_defer_reason`, `ai_itc_defer_note`. Status and period are read-only in the form and written only by AI code; all five are `no_copy`.

- **On submit**: status = Not claimable for those classes, else Unclaimed. Never refuses a submit.
- **Claim** (dashboard, single or bulk "Claim all ready for 3B P"): each bill is re-checked (Section 7, B1) and, if it passes, gets `ai_itc_claimed_in` = P, status Claimed, source Claim. Refused bills are listed with the reason; the rest go through.
- **Unclaim**: allowed while P is not locked; clears period, status back to Unclaimed. Required before rejecting or pending the bill's document in IMS (B2).
- **Defer**: set a reason (and note) on an unclaimed bill; refused on a claimed bill.
- **Lock**: a period is locked once its tie-out is Tied or Explained (Section 9), and every period before the GST start period is locked. No claim into or out of a locked period. Reopening an explained tie-out (Accounts Manager) unlocks it; logged.
- **Cancel**: a claimed bill in an unlocked period is unclaimed automatically (logged); in a locked period it stays claimed and shows red (R12).
- **Opening register** (once, when GST control is first enabled, as a background job, logged): for bills submitted before that moment, if IC's `itc_claim_period` is a period IC shows as filed (quarterly mapped to quarter end) ⇒ Claimed in that period, source "Opening (IC)"; otherwise Unclaimed (or Not claimable). Opening claims in periods on or after the GST start period are a starting point only: those periods stay unlocked until their filed 3B is pulled and ties, so the accountant can correct them (unclaim, or claim through B1) to match what was really filed. Opening claims before the start period are shown for information and never raised as red.
- Every register change writes one `Accounts Intelligence GST Log` row (user, time, action, period, bills, result) and an Info comment on the bill. Writes go through one function; a `validate` / `before_update_after_submit` hook refuses register changes made any other way (form, import, API).

**Coupling with IC's `itc_claim_period`** ("controlled bill" = a bill in a claimable class, GST control on, its company GSTIN in scope):
- Mirror rule: Claimed in P ⇒ `itc_claim_period` = P; Unclaimed ⇒ `Deferred`. Not claimable bills keep IC's own value (they carry no ITC in 4A).
- Claim / unclaim in AI writes the register and `itc_claim_period` in the same transaction.
- Editing `itc_claim_period` on a submitted bill (form, import, API) is a claim (new value P) or an unclaim (new value `Deferred`) and runs the same checks (B1); if refused, the save fails with the reason. Any other value is refused.
- On save of a draft and on submit, our `validate` (after IC's) sets `Deferred` on controlled bills: a bill is never claimed just by being entered.
- IC's automatic moves (match, manual link, IMS action) are filtered at `itc_claim._bulk_update`: controlled bills are removed from IC's update list before IC writes, so IC never moves them; other bills pass through unchanged (B5).
- Safety net: a sweep compares the mirror rule with the stored value for every controlled bill — every 10 minutes, after each AI action, and on dashboard load for the GSTIN shown. A difference in an unlocked period is set back to the mirror (logged); in a locked period it is red (R16), never changed silently.

## 6. Red list

Each rule has a code, the bills/documents it lists, the amount (per head) and an action text. A red item stays red until fixed, or until someone **explains** it (reason + note, audit trail); explained items stay listed under "Explained" and are counted separately — they never turn green. "Earlier periods" = items whose period is a filed 3B period; "Current" = open periods. Both sections show on every view; earlier periods in their own red block. Red rules apply to periods from the GST start period onward; R15 applies to every bill.

| Code | Rule | Section |
|---|---|---|
| R1 | Claimed bill, linked document IMS Rejected (local or portal) | both |
| R2 | Claimed bill, linked document IMS Pending | both |
| R3 | Claimed RD – B2B bill with no linked document in any downloaded 2B (if the 2B of its claim period is not downloaded the item moves to the data panel as "cannot verify") | both |
| R4 | Claimed in P but its document is in the 2B of a later period Q (claimed before it reached 2B; Q's auto-filled 3B may claim it again) | both |
| R5 | Document in the 2B of a filed period (ITC available) whose bill is unclaimed with no defer reason | earlier |
| R6 | 2B document (ITC available) with no bill | both |
| R7 | IMS action changed locally and not uploaded — amber while the period is open, red once its 3B is filed | both |
| R8 | IMS record still No Action after the 2B of its period was generated | current |
| R9 | Claimed amount ≠ 2B amount by ₹1 or more in any head (matched bill) | both |
| R10 | Claimed bill whose 2B row says ITC not available (`itc_availability` = No) | both |
| R11 | Supplier CN accepted with a declared reduction that differs from 5.3 | both |
| R12 | Claimed bill cancelled in a locked period (ITC must be reversed) | earlier |
| R13 | Period tie-out gap (Section 9), per head | earlier |
| R14 | Drift: a tied period's books figure changed after it locked (back-dated reversal JE, cancelled claimed bill) | earlier |
| R15 | Unclaimed bill that can carry ITC, past the Sec 16(4) date (30 Nov after its FY); amber within 30 days | both |
| R16 | Controlled bill in a locked period whose `itc_claim_period` differs from the register (changed outside AI, e.g. by direct SQL or with the filter not active) | earlier |

R1–R4 and R9–R10 cannot arise from AI's own claim action (B1 refuses them); they catch opening claims and portal changes after a claim (supplier amendment, IMS action changed on the portal directly).

All comparisons use a tolerance of ₹1 per head (setting), never float equality; nothing is rounded before display.

## 7. Blocks

One module (`gst/chain.py`) holds every check; the claim action, the `itc_claim_period` form edit, the IMS overrides and our endpoints all call it. The only IC field AI writes directly is `itc_claim_period` (5.5 coupling); IMS actions and uploads go through IC's own functions.

B1 — **Claim** (register write for bill X into period P), refused when:
- P is locked, or before the GST start period, or later than the latest open 3B period;
- X is cancelled, already claimed, or in a Not claimable class;
- RD – B2B: any of steps ①–④ fails for P, or X's document is Rejected or Pending (local or portal);
- Imports / ISD / SEZ / UIN / Overseas goods: step ④ fails for P;
- RCM: P is before the bill's posting month;
- P is after the Sec 16(4) date for X.
Unclaim is refused when P is locked. The same rules apply when the user edits `itc_claim_period` on the bill (5.5). Register changes made outside the claim function are refused by the bill's `validate` / `before_update_after_submit` hook. No manager override: blocks are hard stops; each refusal says what to do first.

B2 — **IMS action save**: override `GST Invoice Management System.update_action` (`override_doctype_class`, subclass calling `super()`): refuse Rejected / Pending on a B2B or B2B-DN/CN record linked to a Claimed bill (unclaim first, if its period is not locked); refuse Accept with an IMS period that is already filed. Amendment records (B2BA, DNA, CNA) are checked by the declaration rule (5.3, R11) instead, because the portal itself allows them to stay pending.

B3 — **IMS upload**: override the whitelisted `...gst_invoice_management_system.save_invoices` (`override_whitelisted_methods`): re-run B2 over every row pending upload; refuse the whole upload and list the offending documents. Then call IC's function unchanged.

B4 — Our own endpoints (claim, unclaim, defer, IMS action, upload, regenerate) call the same checks and write a log row.

B5 — **IC's automatic claim-period moves**: wrap `india_compliance.gst_india.utils.itc_claim._bulk_update` so that controlled bills are dropped from `updates` before IC's original runs (no write, no comment for them). The wrap is applied idempotently from `before_request` and `before_job` hooks and in test setup; it checks it is wrapping the expected signature and, if IC ever renames or changes the function, logs an error and shows a red "coupling inactive" banner — the 10-minute sweep (5.5) keeps the mirror right meanwhile. A test fails if the wrap is not in place.

Not blocked (red instead): cancelling a claimed bill (R12) — a cancellation is sometimes the only way to correct a bill, and the ITC reversal is a 3B entry, not an ERPNext state. Portal-side facts (supplier amendments, 2B contents, IMS actions taken directly on the portal) cannot be blocked. IC's filing-status toggle is read, not blocked.

Every refusal names the step, the document and what to do first (e.g. "Accept SUP/123 in IMS and upload, then claim").

## 8. Missing portal data (red panel)

For each GSTIN and each period from the **GST start period** (setting) up to the last due period:

| Code | Missing | Due |
|---|---|---|
| D1 | 2B not downloaded (no `GSTR Import Log` GSTR2b row; a `data_not_found` row counts as downloaded) | after the 14th of the next month |
| D2 | 3B status unknown (no Filed `GST Return Log`), Filed by hand without ARN ("not verified"), or IC now says Unfiled for a period AI already holds as filed | after the 3B due date (20th/22nd/24th of next month; quarterly per state) |
| D3 | Filed 3B figures not downloaded (period record has no filed JSON) | once D2 says Filed |
| D4 | IMS not received in the last 24 h (IC keeps no timestamp: our pull log, plus a `GST Inward Supply` doc event that stamps the GSTIN's last IMS row received, so downloads made from IC's own tool count too) | always, for open periods |
| D5 | 2B of an open period older than the last IMS upload (needs regenerate / re-download) | open periods |
| D6 | Portal session expired or missing for the GSTIN — pulls stopped | always |
| D7 | Queued download older than 24 h | always |

Any D item on a period means that period cannot show as fine; its tiles show "data missing".

## 9. Filed-period record, 3B tie-out and lock

New doctype **Accounts Intelligence GST Period** (one per GSTIN × 3B period; created when IC shows the period Filed):
- gstin, period, filing date, ARN (from `GST Return Log`), filed JSON (RETSUM), books figures (per Table 4 row and head), tie-out result, status (Awaiting filed data / Gap / Tied / Explained), locked flag, last checked.
- **Books figures for P**: 4A rows = ITC (5.4) of bills claimed in P in the register, by 3B row (5.1); 4B = "Reversal Of ITC" Journal Entries posted in P (IC's reason split); reclaims = "Reclaim of ITC Reversal" Journal Entries posted in P. Books net 4C = 4A − 4B + reclaims.
- **Tie-out**: filed net 4C (`itc_net`) vs books net 4C, per head: difference ≥ ₹1 ⇒ status Gap, red R13 with the amount. Row-level differences are shown beside it as detail, not as separate red items, because the same claim can be filed two lawful ways: editing 4A(5) to the register figure, or leaving 4A(5) at the full 2B and reversing in 4B(2), then reclaiming in 4A(5) + 4D(1) later (Circular 170/02/2022). Both give the same 4C.
- **Lock**: status Tied or Explained ⇒ the period's claims lock (5.5). While Gap or Awaiting filed data, the register for P can still be corrected through B1; the tie-out reruns after every change.
- Drift: after lock, books figures recomputed now vs at lock ⇒ R14.
- Before filing, the Claims page shows the open period's books Table 4 from the register — the figures to file.
- Filed JSON format: the GSTN RETSUM structure. Because no sample exists anywhere, **one real RETSUM response per return format must be captured (read-only) before go-live** and committed as a test fixture (Section 14).

## 10. Portal pulls

New module `gst/pull.py`, scheduled on company sites, all off unless **"Pull from GST portal"** (setting) is on:
- Hourly: for each GSTIN with a valid session (`session_expiry` > now + 10 min and token present; never call otherwise — an expired call wipes the session): IMS download if older than the configured interval; 2B download for every due period with no log (D1) and re-download of open periods' 2B; IC `IMSReconciler().reconcile()` and `Reconciler(...).reconcile()` for open periods (IC's own 04:00 job does not reconcile); RETSUM for filed periods without filed JSON; 3B filing status via `update_gstr_returns_info` (public API, no session) daily.
- 2B regenerate from the dashboard: call GEN2B, poll status in a background job, then re-download that period.
- Each run writes a pull log (per GSTIN: what was fetched, errors). Errors never stop other GSTINs.
- Manual "Pull now" per GSTIN and OTP entry from the dashboard (IC's `request_otp` / `authenticate_otp`).
- Tests and local copies: the setting stays off; API classes are mocked.

## 11. Data added

Doctypes (module "Accounts Intelligence", names prefixed like existing ones):
- **Accounts Intelligence GST Period** (Section 9).
- **Accounts Intelligence GST Review** — explanation of a red item: gstin, rule code, document type + name (or period), reason (Select), note, status (Explained / Reopened), assigned to, with version tracking. Keyed by rule + document.
- **Accounts Intelligence GST Log** — every register change, dashboard action and block (user, time, action, period, documents, result, message).
- Server only: **Accounts Intelligence GST Summary** (entity, gstin, period, JSON summary) and **Accounts Intelligence GST Chain** (inter-company bill rows).

Custom fields on Purchase Invoice / Bill of Entry / ISD Recipient Invoice, in an "ITC claim (Accounts Intelligence)" section (created in `after_migrate` only when IC is installed, removed when IC is absent, like AI's Account fields; all `no_copy`, allow on submit, indexed where filtered):
- `ai_itc_status` (Select: Unclaimed / Claimed / Not claimable; read-only)
- `ai_itc_claimed_in` (Data, MMYYYY; read-only)
- `ai_itc_claim_source` (Select: Claim / Opening (IC); read-only)
- `ai_itc_defer_reason` (Select: Awaiting portal; Goods/services not received – Sec 16(2)(b); Payment pending over 180 days – Rule 37; Disputed / supplier to issue CN; Supplier to amend; Other)
- `ai_itc_defer_note` (Small Text)

Settings (new "GST" section on AI Settings, visible when IC is installed): Enable GST control (first enable runs the opening register); GST start period (default: April of the current financial year); Pull from GST portal; IMS refresh interval; tolerance (default ₹1); 16(4) amber days (default 30).

## 12. Screens

Company site — `/intelligence` now serves the SPA on client sites when GST control is on (`roles.page_access` change; boot data adds mode, sections available, roles, server URL, GSTINs). Routes under `/intelligence/gst/...`:
1. **Overview**: GSTIN selector (Overall + each GSTIN with state), period selector (month / quarter / FY); tiles per GSTIN: Claimed, Ready for 3B, Unclaimed, Not claimable, Portal only, red count current / earlier, data-missing count; red block "Missing portal data" first when non-empty.
2. **Claims** with tabs **Claimed | Unclaimed**: totals by class, Unclaimed grouped by stuck step and defer reason; "Claim all ready for 3B P" and per-row Claim / Unclaim / Defer; the open period's Table 4 from the register; bill table with search, a filter under every column (text contains; amounts >, <, ≥, ≤, =, a..b), totals of filtered rows, "showing x of y", CSV / Excel download of filtered rows; each row shows IC's claim period for information and links to the bill, the GST Inward Supply and IC's IMS tool.
3. **Red list**: Current and Earlier periods as separate blocks, by rule, with amount per head; Explain / Reopen.
4. **Bill drawer**: the six steps with pass/fail and why; register history; actions allowed for that bill with confirmation.
5. **Periods**: each filed period's tie-out (filed vs books per row and head), status, lock.
6. **Portal data**: missing-data matrix (GSTIN × month × source), session status, Pull now, OTP, pull log, 2B regenerate.

Group server — header gets a section switch **Inter-company | GST** (existing pages unchanged under Inter-company). GST section: group grid (company × GSTIN rows × last 12 months; cell = worst status with red count; click opens that company site's GST page), and **Inter-company GST** per pair (seller's invoice → buyer's bill: matched / IMS action / in 2B / claimed, red when a step fails).

Who may do what on a company site (checked server-side on every endpoint, plus IC's own checks inside IC's functions and IC's per-GSTIN `validate_gstin_permission`):

| Action | Roles |
|---|---|
| View GST pages | Accounts User, Accounts Manager, Accounts Intelligence User / Manager, System Manager |
| Explain / reopen a red item or a tie-out | Accounts Manager, Accounts Intelligence Manager, System Manager |
| Claim / unclaim / defer, IMS action, upload, 2B regenerate, Pull now, OTP | Accounts Manager, System Manager (IC additionally requires write on GST Invoice Management System / GST Return Log, and GST Settings for OTP) |
| GST settings | Accounts Intelligence Manager, System Manager |

Client sites show only the GST section plus a "Group dashboard" link when connected. The assistant panel is hidden in the GST section this round. Light/dark themes, mobile width, Indian number format, negatives with a minus sign, two decimals.

## 13. Group sync

Client adds a `gst` stream modelled on internal transfers (hash-gated, on change and at least daily, server replaces the entity's copy, refused unless every GSTIN's PAN equals the site's entity PAN):
- **summary**: per GSTIN × period (last 24 periods): totals per state, class and head; red counts and amounts per rule (current / earlier / explained); missing-data codes; tie-out status and lock; session state; last pull times.
- **chain**: bills whose supplier PAN is a group company (watch list): bill, bill_no, bill_date, supplier GSTIN, heads, step results, IMS action, 2B period, register status and period, state. Capped at 1,500 rows with a `truncated` flag (1 MB body cap).
Server matches chain rows to the seller's synced sales invoices with the existing bill-number pairing, and stores both in the new server doctypes.

## 14. Verification (definition of done)

1. Python tests (`accounts_intelligence/tests/test_gst_*.py`) on the IC test site: every class rule (5.1), every step (5.2), CN declaration (5.3), amounts (5.4), every register path (5.5: submit, claim, bulk claim with refusals, unclaim, defer, lock, cancel, opening register, writes outside the claim function refused, `no_copy` on amend), the coupling (mirror after every path; `itc_claim_period` edit = claim / unclaim with the same refusals; IC match, manual link and IMS action leave controlled bills untouched and still move other bills; sweep fixes unlocked drift and raises R16 in locked periods; wrap present), every red rule R1–R16 with a positive and a negative case, every block B1–B5 (refused and allowed paths; IC's IMS flow still works), every D rule, tie-out (both filing practices give Tied), lock and drift, pulls with mocked IC API classes (valid / expired session — never wipes a token / queued / not generated / no docs), sync stream (store, PAN refusal, truncation), permissions.
2. All existing AI tests pass unchanged except the one asserting a client redirects (updated for the GST case).
3. GGIL dry run on `ggil.localhost` with pulls off: every count and amount the dashboard shows is reproduced by an independently written SQL script; both must agree to the paisa.
4. Frontend: `yarn typecheck` and `yarn build` clean; browser check of every page on a client and on the server site, light and dark, desktop and 375 px wide, no console errors, every number clickable to its rows.
5. Code review by a separate reviewer agent; every finding fixed or answered.
6. Captured RETSUM fixtures (one per GSTIN) pass the tie-out parser — requires the owner's OK for one read-only call per GSTIN, or responses captured on production.

## 15. What is left to the builder

Exact file layout under `accounts_intelligence/gst/`; query shapes (frappe.qb, aggregates first, rows only for lists); React component split; test fixtures; how the section switch looks within the existing header style; which local site plays the group server; batch size of bulk claims (background job above a threshold).

## 16. Calls made by Claude (owner to check)

Made during the build (2026-12-11):
- Section 16(4): ITC is taken in a GSTR-3B filed by 30 November after the invoice's financial year, so the last claim period is October (November's return is filed in December). India Compliance's helper allows November; AI does not. The invoice date is the supplier's bill date (bill-of-entry date), unless it is before July 2017 or after posting (a typing error), then the posting date.
- Opening register: India Compliance's period before the GST start period counts as claimed there even without a fetched filing status (information only, locked). Values changed to Deferred are listed in the Opening log row.
- Reopening a tied period holds it unlocked ("Reopened") until new filed figures are stored; a reopened gap goes back to Gap.
- No live GSTN call to get a filed-return sample: the parser reads GSTN's GSTR-3B JSON shape at any depth; anything else is stored, marked Unreadable and shown as D3. Filed Table 4 can be typed in by hand.
- IMS actions and uploads are done in India Compliance's IMS tool (the dashboard links to it); AI's guards apply there. Unlinking or re-linking a claimed bill's document, and setting it to No Action, are refused too.
- Red rules R12/R16 and every other rule apply from the start period; locks before it are information only.

- Coupling: unclaimed controlled bills carry `itc_claim_period` = `Deferred` (also on drafts and at submit); IC's automatic moves are filtered for them at `_bulk_update` (wrap of an IC internal function, guarded by a test, a banner and the 10-minute sweep).
- Editing `itc_claim_period` on the bill is the same as Claim / Unclaim in the dashboard, with the same refusals.
- Not claimable bills keep IC's own `itc_claim_period`.
- Quarterly filers: claimed period and `itc_claim_period` = quarter-end month.

- Opening register: bills whose IC claim period is a filed period start as Claimed in it ("Opening (IC)"); periods from the GST start period stay correctable until their filed 3B ties out, then lock. Periods before the start period are information only, never red.
- GST start period defaults to April of the current financial year.
- Claiming is an explicit action (one click for all ready bills), not automatic, so a bill the accountant holds back is not claimed silently.
- Claims in a filed period can still be added or removed until it ties, so the register can be made to match what was really filed; a tied (or explained) period locks.
- Tie-out on net 4C per head, books = register claims − reversal JEs + reclaim JEs; row differences are detail (both lawful ways of filing deferrals give the same 4C).
- Ineligible items are left out of the register (they net to zero on the return); PoS-restricted bills are Not claimable.
- RCM bills are claimable from their posting month and do not need 2B.
- Rejecting or pending a claimed bill's document in IMS needs an unclaim first (B2).
- No Action is not a decision; still No Action after 2B generation is red (R8).
- Cancelling a claimed bill: auto-unclaim if its period is unlocked, red (R12) if locked.
- Blocks have no manager override; reopening an explained tie-out (Accounts Manager) is logged.
- A bill may be claimed after its 2B month only with a defer reason (step ④).
- IC's manual Filed / Unfiled toggle is read, not overridden; a hand-marked Filed shows "not verified".
- Roles table in Section 12.
- Explained red items stay visible and never turn green.
- Assistant not extended to GST this round; 2A not used this round.
