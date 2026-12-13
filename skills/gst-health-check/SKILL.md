---
name: gst-health-check
description: "Answer \"is GST in order?\" for an Indian company in Accounts Intelligence: one of its GSTINs or all of them, for a return period. Read-only: walks the verdict, Home, the issues list, the ERP | GST portal | IMS comparison and the documents behind any figure. Use it before a month close, when a user asks why a GST figure differs, or what needs attention."
license: MIT
metadata:
  app: accounts_intelligence
  writes: "nothing"
---

# GST health check (read-only)

Every call below is a GET method. Call it with the MCP tool `call_method`, method = the full dotted path,
args = a JSON object. Nothing here writes, sends anything to the GST portal or e-mails anyone. If the user
then wants to act (claim, IMS, reversals, explanations), use the `gst-month-close` skill.

Who may call: Accounts User, Accounts Manager, Accounts Intelligence User / Manager, System Manager. On a site
with GST control off, every answer says so; stop there.

## Arguments

- `gstin`: one of the company's own GSTINs, 15 characters (e.g. `"09AAACG1234F1Z5"`). Leave it out for the
  whole company. Any other GSTIN is refused. Start with `accounts_intelligence.gst.api.dashboard_boot` `{}`:
  `enabled`, `company`, `gstins` (each `{gstin, state, isd, location}`; an `isd` one, an input service
  distributor, files no GSTR-1 / GSTR-3B), `start_period`, `latest_period`, and `can_explain` / `can_act`
  (what this user may change).
- `period`: a GST return period as `"MMYYYY"`, e.g. `"112026"` for November 2026. Left out, the open month
  (today's). A quarterly filer's period is its quarter's last month; a mid-quarter month means its quarter.
- `refresh`: `1` works the answer out now. Without it the answer may come from the cache the pages share
  (it is refreshed when records change). Pass `refresh: 1` right after the user changed something.

## The walk

1. **Verdict.** `accounts_intelligence.gst.api.verdict` `{gstin?}`
   Returns `{in_order, summary, lines}`. Each line: `tone` (`red` = wrong, `amber` = to watch), `text`,
   `count`, `amount` (₹), `kind`, `link` `{page, params}` (the page that shows it) and, when it sums
   documents, `drill`. In order means no red line and no return whose filing status is unknown. The lines
   come in this order: returns overdue, filing status not known, notices due, red issues, ITC lost or
   expiring (Section 16(4): the last date a bill's input tax credit can still be claimed), bills before the
   GST start period, reversals to book, data missing.
2. **Home.** `accounts_intelligence.gst.api.home` `{gstin?, period?}`
   Returns `verdict` (as above), `compare`, `needs_you`, `autopilot`, `buckets`, `header`, `alerts`.
   - `compare`: one row per `key` (`purchases`, `sales`, `gstr3b`, `ledger`, `tdstcs`, `reversals`), with
     `erp` (the books), `portal` (GST portal: GSTR-2B for purchases, filed GSTR-1 / e-invoices for sales),
     `ims` (Invoice Management System: the supplier documents the company accepted), `gap`, `note` and
     `state`: `ok`, `gap`, `unknown` (a side should be there and is not: usually a download missing) or
     `na` (does not apply yet). Amounts are tax (IGST + CGST + SGST + cess).
   - `needs_you`: only what the autopilot cannot settle, red first. Each item has `title`, `detail`,
     `count`, `amount`, `tone`, `link` and sometimes `action` `{label, method, args}`. An action is a write:
     show it to the user, never call it yourself (see `gst-month-close`).
   - `autopilot`: `{on, last_run, did {linked, accepted, uploaded, claimed, drafts, regenerated},
     otp_needed, errors}`. `otp_needed` lists GSTINs with no GST portal session: downloads stop there.
3. **Issues.** `accounts_intelligence.gst.api.red_list` `{gstin?}` → `{items, summary}`.
   Each item: `code` (R… ITC, S/E/H sales, V reversals, L returns, D missing data, …), `area`, `severity`,
   `gstin`, `period`, `reference_doctype` / `reference_name`, `bill`, `document`, `amounts` per head,
   `message`, `action` (what to do, in words), `explained`, `review`. An explained item is settled by a
   person's note; report it as explained, not as wrong. `summary` counts per code.
   `accounts_intelligence.gst.api.missing_data` `{gstin?}` lists the data the checks still need.
4. **Compare, document by document.** `accounts_intelligence.gst.api.compare`
   `{kind, gstin?, period?, view?, scope?, supplier?, status?, group_by?}`
   - `kind`: `purchases` (bills vs GSTR-2B / IMS), `purchases_2a`, `sales` (invoices vs filed GSTR-1 or
     e-invoice), `reversals`.
   - `view`: `gaps` (default: only rows not ok) or `all`. `scope`: `period` (default) or `open` (everything
     still open up to the period, as Home counts it). `group_by`: `supplier` or `type`.
   - Purchase statuses: `matched`, `mismatch` (see `mismatch_fields`), `probable` (looks like a match, not
     linked), `missing_in_2b`, `missing_in_books`, `period_mismatch`, `amended`, `ims_rejected`,
     `2b_not_out` (GSTR-2B of the month not downloaded yet). `ims_status`: accepted / rejected / pending /
     not_decided. Rows are capped (`truncated`); `counts` are of every row.
5. **The documents behind a figure.** Any object with a `drill` map (`{field: {figure, gstin, period, head?,
   extra?}}`) opens with `accounts_intelligence.gst.api.breakup`: pass that drill entry as the args,
   unchanged. Returns `{title, total, rows, count, truncated, rows_total, reconcile, adds_up}`: the rows plus
   the `reconcile` lines (`bridge`, `rounding`, `difference`) equal `total`. `adds_up: false` means a
   difference not traced to a document; say so plainly.

Other reads, when the question needs them: `close_steps` / `next_actions` (month close state),
`claims` `{tab: "Claimed" | "Unclaimed" | "Not claimable" | "Portal only", gstin?, from_period? (MMYYYY),
to_period?}`, `table4` `{gstin, period}` (GSTR-3B Table 4: the input tax credit), `gstr1_periods`,
`gstr3b_periods`, `reconciliations` `{gstin, period}`, `reversals`, `credit_ledger` `{gstin}`,
`compliance_calendar`, `cases` (notices and orders), `portal_status`, `filed_periods`. All are under
`accounts_intelligence.gst.api.`; `get_method_schema` gives each one's arguments.

## How to answer

Lead with the verdict's `summary`, then the red lines with their amounts, then what Home's `needs_you`
asks of a person. Name documents by their `reference_name` / `bill`. Quote figures as the answer gives
them (₹, two decimals); never add up figures from different calls yourself: drill instead. When a side is
`unknown`, say which download is missing rather than calling it a gap.
