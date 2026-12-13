# GST TDS / TCS back, with the e-commerce Table 14 match — Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development for every backend change.

**Owner (2026-12-13):** "E-commerce TCS against GSTR-1 Table 14 … add them back for the sake of GST matching." This reverses the round-5 removal (981a2f8 server, 3077c83 UI) for **GST** TDS (CGST s.51, GSTR-7) and TCS (s.52, GSTR-8) credits only. Income-tax TDS stays out (the separate IT & TDS system). Supersedes the round-5 plan's "TDS / TCS removed" line and the round-6 plan's deferral of "e-commerce TCS vs Table 14".

## What comes back (as it was before 981a2f8, fitted to rounds 5–6)

- `gst/other/tdstcs.py` (portal 2A TDS / TCS credit vs books receivable accounts, per GSTIN, month, kind; operators), issues **T1** (red) / **T2** (amber), area `"tdstcs"`, **D13** (missing.py), code titles, `api.tdstcs` (`@fresh.cached`), the `tdstcs.*` breakup figures (every figure drills), month close "Other returns" part, group server area, gst_sync / gstr2a bits, the child doctype **Accounts Intelligence GST TDS TCS Account** and settings field **gst_tds_tcs_accounts**, tests (`test_gst_tdstcs.py`). Take the code from `git show 981a2f8^:<path>`; keep everything 981a2f8 did that is not TDS / TCS (GST Log action "Follow-up", `autopilot.exact_documents`, Home verdict = Overview's, group server reading old rows).
- Patch `remove_gst_tds_tcs`: becomes a no-op (docstring: retired 2026-12-13, TDS / TCS back) and stays in patches.txt, so a site that has not run it never loses the table; a site that ran it gets the doctype back from model sync (accounts to be set again — D13 says so).
- `test_gst_no_tdstcs.py` goes; anything it pinned that is still true (Follow-up action, exact_documents) moves to its own test file.
- Home: a compare row `key "tdstcs"` (label "TDS / TCS credit": erp = books receivable, portal = GSTR-2A credit, gap) only when the company has a TDS / TCS row in the period; T1 / T2 / T3 reach Needs you as other issues do.

## New: Table 14(a) against the operator's GSTR-8 (issue **T3**)

Per GSTIN, month and e-commerce operator (GSTIN), each TCS row's `operators[]` entry adds:

| field | meaning |
|---|---|
| `books_14a` | Table 14(a) taxable value in the books: the GSTR-1 books computation's "Liable to collect tax u/s 52(TCS)" rows of that operator (the source `gst/sales/tables.py` uses), net of returns |
| `filed_14a` | the same from the filed GSTR-1 India Compliance downloaded; `None` before it is filed with its figures |
| `reported` | the operator's net value in its GSTR-8 = GSTR-2A TCS rows' `taxable_value` (sum over the operator's rows of the period); `None` when the period's 2A is not downloaded |
| `difference` | `reported − (filed_14a if not None else books_14a)`; `None` when either side is `None` |
| `state` | `"ties"` (abs(difference) < `gst.tolerance()`), `"differs"`, `"not_known"` |
| `drill` | breakup figures: `tdstcs.table14` side books / filed (the invoices), `tdstcs.reported` (GST Inward Supply rows) |

T3 "E-commerce: operator's GSTR-8 differs from GSTR-1 Table 14(a)" — `state == "differs"` and the 2A of the period downloaded after it settled (`gstr2a.settled_on`): **red** when compared with the filed GSTR-1, **amber** when only books are known (GSTR-1 not filed). Message names operator GSTIN, both values, the difference; action: "Correct Table 14(a) in the next GSTR-1 (Table 14A) or ask the operator to amend GSTR-8." Table 14(b) (s.9(5)) has no TCS and is not matched here. T2 stays (sales through an operator, no TCS credit at all).

## Pinned contract

`api.tdstcs(gstin=None, period=None)` GET cached → `{"rows": [row], "gst_meta": …}` where row is the pre-981a2f8 shape (`gstin, period, kind, portal, books, difference, total{portal,books,difference}, compared, accounts_set, operators[], settled, complete, downloaded_on, first_document, first_voucher`) plus `drill` on portal / books / difference, and each `operators[]` entry `{etin, sales_value, credit, first_invoice, books_14a, filed_14a, reported, difference, state, drill}`. `period` (from the top-bar selector) filters rows to that month; `gstin` to that GSTIN (location).

## Frontend

- Page "TDS / TCS credits" under **More** (no new top-level tab), route as before (`tdstcs`), reading the top-bar GSTIN + period (Scope), fresh note + Refresh, rows: kind · portal · books · difference (each drillable); TCS rows expand to operators: books 14(a) · GSTR-1 filed 14(a) · operator GSTR-8 · TCS credit · state chip. One primary action at most (Set accounts → Desk settings when `accounts_set` false).
- T1 / T2 / T3 titles in `format.ts`, page label, Close "Other returns" part, Group areas, `help.ts` "What to do here", api.ts types.

## Tasks

- [ ] B (test2.localhost): restore + T3 + patch no-op + Home row + tests.
- [ ] F: page + titles + help + build.
- [ ] Coordinator: full suite, IC version-16 import check, fresh review, GGIL read-only smoke, push development and Somil's main.
