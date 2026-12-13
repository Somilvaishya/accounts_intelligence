---
name: gst-month-close
description: "Walk an Indian GSTIN's GST month close in Accounts Intelligence: portal data, sales (GSTR-1), purchases matched, IMS decided and uploaded, input tax credit claimed, reversals booked, GSTR-3B filed and tied out. Says what the autopilot already does by itself and which actions change books, registers or the GST portal and so need the user's explicit yes before each call."
license: MIT
metadata:
  app: accounts_intelligence
  writes: "only with the user's explicit yes"
---

# GST month close

Methods are under `accounts_intelligence.gst.api.`; call them with the MCP tool `call_method`. Arguments:
`gstin` is one of the company's own GSTINs (15 characters); `period` is the GSTR-3B return period
`"MMYYYY"` (`"112026"` = November 2026; a quarterly filer's period is the quarter's last month, a mid-quarter
month means its quarter). Read first with the `gst-health-check` skill if the user has not seen the state.

## Rule: reads freely, writes only on a yes

Every read may be called at any time. Every call in the Write column (and `autopilot_run`, `autopilot_undo`)
changes the claim register, India Compliance's records or the books (draft journal entries), reaches the GST
portal or e-mails a supplier. The ones that reach the portal, and only with "Pull from GST Portal" on:
`request_otp`, `authenticate_otp`, `pull_now`, `regenerate_2b`, `ims_upload`, `ims_download`, `autopilot_run`.
For each one: show the user exactly what will happen (the documents, amounts and period, read just before
with the `live: 1` read named next to it), ask, and call it only after the user's explicit yes to that
action. A yes to one action is not a yes to the next. Never call a write to "fix" a figure on your own.
Returns are filed on the GST portal by a person; this app never files them.

## 1. Where the close stands

- `next_actions` `{gstin?}` → every open step of every period, overdue first: `{gstin, period, periods,
  state, key, number, title, detail, count, link, due_date, overdue, status_unknown}`.
- `close_steps` `{gstin, period}` → `{gstin, period, filed, locked, quarterly, periods, steps}`. Each step:
  `{key, number, title, state, count, detail, link, links}`; `state` is `done`, `todo`, `blocked` (a
  difference stops it), `missing` (data not downloaded yet) or `na`. Step keys, in order: `portal`, `sales`,
  `gstr1`, `matched`, `ims`, `claims`, `others` (job work, ISD, GST TDS / TCS, only when there are any),
  `filed`, `tieout`, `recon`, and on a March period `annual` (GSTR-9 / 9C of the year). Work the first step
  that is not done.
- `autopilot_status` `{gstin?}` → `{on, last_run, did {linked, accepted, uploaded, claimed, drafts,
  regenerated}, otp_needed, errors, notes, pulls_on}`; `autopilot_activity` `{gstin?, limit?}` lists what it
  did, newest first, each with whether it can be undone.

## 2. What the autopilot does by itself (setting "Autopilot", hourly and after each download)

Per GSTIN, only exact matches (every tax head, total tax and taxable value within ₹1): links a supplier
document to its one matching bill; accepts it in IMS (Invoice Management System: where the company accepts,
rejects or keeps pending each supplier invoice before GSTR-2B is final), never Rejected or Pending; claims
every bill ready for an open GSTR-3B; drafts Rule 37 reversals (supplier unpaid 180 days) and, only under
"Marked bills only", Rules 42 / 43 (common credit) as draft journal entries, never submitted; uploads its own
IMS acceptances when nothing else waits; regenerates GSTR-2B after its upload is processed. What a person
took back it never does again. So: tell the user what is left after it, do not redo its work.
Writes here too, each on a yes: `autopilot_run {gstin?}` runs it now in the request (it may upload to the
GST portal and regenerate GSTR-2B); `autopilot_undo {log_name}` takes back one action listed in
`autopilot_activity` (`log_name` is the row's `name`) where `undo_ok` is true.

## 3. The steps and their calls

| Step | Read (GET) | Write (POST, needs a yes) |
|---|---|---|
| portal | `portal_status {gstin?}`, `missing_data {gstin?}`, `regenerate_2b_check {gstin, period?}` | `request_otp {gstin}` then `authenticate_otp {gstin, otp}` (an OTP goes to the GSTIN's registered mobile: only when the person has it to hand); `pull_now {gstin}`; `regenerate_2b {gstin, period}` |
| sales | `sales_checks {gstin?, code?}`, `gstr1_periods {gstin?}`, `gstr1_detail {gstin, period}`, `compare {kind: "sales"}` | `gstr1_recompute {gstin, period}` |
| matched | `compare {kind: "purchases", gstin, period}`, `match_candidates {inward}` | `match_link {inward, doctype, name}`, `match_unlink {inward}`, `supplier_followup {gstin, supplier_gstin, period}` (e-mails the supplier) |
| ims | `ims_rows {gstin, view: "decide" \| "upload" \| "unmatched" \| "all", period?, live?}` | `ims_action {gstin, names, action}` (`Accepted`, `Rejected`, `Pending`, `No Action`; local until uploaded), `ims_upload {gstin}` (sends to the portal), `ims_download {gstin}` |
| claims | `table4 {gstin, period, live: 1}`, `claims {tab: "Unclaimed", gstin, from_period, to_period}`, `bill_detail {doctype, name}`, `reversals {gstin?, rule?, state?, live: 1}`, `rule42 {gstin, fy, live: 1}` | `claim_ready {gstin, period}`, `claim {doctype, names, period}`, `claim_late {doctype, names}`, `unclaim {doctype, names}`, `defer {doctype, name, reason, note?}`, `book_reversal {rule, gstin, items, period?}`, `book_reclaim {register_names, period?}` |
| others | `jobwork {gstin?}`, `isd {gstin?}`, `tdstcs {gstin?, period?}` | `mark_itc04_filed {gstin, period, filed}` |
| filed | `gstr3b_prepare {gstin, period}` (the figures to file) | none: the person files on the GST portal |
| tieout | `gstr3b_periods {gstin?}`, `fix_suggestion {gstin, period}`, `credit_ledger {gstin}` | `apply_fix {gstin, period, unclaim, claim}`, `explain_period {gstin, period, note}`, `lock_period`, `reopen_period`, `set_filed_figures`, `set_filed_tables` |
| recon | `reconciliations {gstin, period}` | `explain {rule, reference_doctype, reference_name, reason, note, gstin?, period?}` |
| annual | `annual {gstin, fy}` | `annual_recompute {gstin, fy}`, `annual_manual {gstin, fy, key, values}` |

Argument notes: `names` / `items` / `register_names` are lists (or JSON strings of lists). `doctype` of a
bill is `Purchase Invoice`, `Bill of Entry` or `ISD Recipient Invoice`. `inward` is a `GST Inward Supply`
name (a supplier document). `rule` for reversals is `Rule 37`, `Rule 37A`, `Rule 42` or `Rule 43`; `items`
are `[{doctype, name}]` bills for Rules 37 / 37A and `[]` or `[{period}]` for Rules 42 / 43. `fy` is
`"2026-2027"`. `defer` reasons: `Awaiting portal`, `Goods/services not received - Sec 16(2)(b)`,
`Payment pending over 180 days - Rule 37`, `Disputed / supplier to issue CN`, `Supplier to amend`,
`Missed in an earlier return`, `Other` (needs a note). `explain` reasons: `Timing difference`,
`Supplier to correct`, `Accepted risk`, `Wrong match`, `Other`; a note is always required, and `rule` is the
issue's `code` from `red_list` with its `reference_doctype` / `reference_name`.

Each claim write returns `{claimed | unclaimed, refused {name: reason}}`: report every refusal with its
reason; the register blocks any claim or IMS action that breaks the chain (bill, supplier document, IMS
action, GSTR-2B, period). Reversals and reclaims are drafts: the user reviews and submits the journal entry
in ERPNext. A filed and locked period refuses changes; reopening it is an explicit person's decision.

## Who may call

Reads: Accounts User, Accounts Manager, Accounts Intelligence User / Manager, System Manager. Claims, IMS,
pulls, reversals: Accounts Manager or System Manager. Explanations, filed figures, locking: Accounts
Manager, Accounts Intelligence Manager or System Manager. `dashboard_boot` says `can_act` / `can_explain`
for the current user; do not offer a write the user cannot make.
