# GST round 4 — every figure opens its documents, cache-first data that says how fresh it is, filters shared across tabs — Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development for every backend change. Steps use checkbox (`- [ ]`) syntax.

**Owner (2026-12-12):** "in credit ledger, and used column - it should be clickable to see invoice level breakup, find all such parts in whole gst tool, also make sure caching is used instead of refresh on every refresh, refresh button, and show if data shown older than few new records added … Learn computer applications design architecture for security, fast access, reliable and new data, still cpu efficiency, also globally on all tabs filtered data wherever filter is set show".

**Goal:** (1) every amount or count on a GST page that sums documents opens the documents behind it; (2) pages are served from a cache, say when their data was worked out and how many records changed since, refresh only when asked (or in the background), and never cost a full recompute on a plain browser reload; (3) filters (GSTIN, period / range, page filters) are shared across tabs and always shown when set.

**Architecture principles (binding):** stale-while-revalidate — serve the cached answer at once, say how old it is, recompute in the background (deduplicated, debounced) when records changed, push "fresh" to the page; writes always work on live rows; permission checks before any cache read; cache keys carry site + endpoint + normalised arguments (+ user when an answer depends on the user's permissions); bounded work per request (row caps, indexed queries on `modified`); no recompute storms (one job per key, minimum interval).

## Global constraints

Same as rounds 2–3: no live GSTN call on any site; GGIL read-only; commits with explicit paths, `git diff --cached --stat` checked, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; Indian amount format. **Two test sites:** backend agent C uses `test.localhost`, backend agent D uses `test2.localhost` (a clone, own DB); never both on one site. The working tree is shared: stage only your own files; if a test fails in a file another agent is editing, re-run once before debugging.

## Pinned contract

### Freshness (backend C produces)

| Item | Contract |
|---|---|
| Meta on every cached GET | `frappe.response["gst_meta"] = {"key": str, "as_of": ISO datetime, "new_since": int, "refreshing": bool}` — beside `message`, so no endpoint's `message` shape changes. `new_since` = records that change GST pages (Purchase / Sales Invoice, Journal Entry with GST, Bill of Entry, GST Inward Supply, GST Return Log, GST Log, reversal register, GST Period) of the company's GSTINs modified after `as_of` (one cheap query, itself cached ≤ 10 s). |
| `refresh=1` on any cached GET | recompute now and store; at most once per 15 s per key (else served cached with `refreshing: true` and a job queued). |
| Background | when `new_since > 0` and the entry is older than 30 s: one deduplicated job per key (queue `short`), then `frappe.publish_realtime("ai_gst_fresh", {"key": key}, after_commit=True)` to users with the GST view roles. |
| Lifetime | an entry lives until replaced (max 24 h); no 60 s expiry. Writes (claim, IMS action, explain, booking…) never read the cache; after a write the page reloads with `refresh=1`. |

### Drill-down (backend D produces)

| Item | Contract |
|---|---|
| `api.breakup(figure, gstin, period, head=None, extra=None)` GET, view roles, own-GSTIN check, cached as above | `{"title": str, "figure": str, "gstin": str, "period": str, "head": str \| null, "source": "books" \| "filed" \| "register" \| "portal", "total": heads, "rows": [{"doctype": str, "name": str, "date": str, "party": str \| null, "party_gstin": str \| null, "document_no": str \| null, "taxable": float, "igst": float, "cgst": float, "sgst": float, "cess": float, "note": str \| null}], "count": int, "truncated": bool, "rows_total": heads, "reconcile": [{"label": str, "heads": heads}]}` — rows capped at 2000 (`truncated`); `reconcile` lines explain `total − rows_total` (opening carried, journal entries, filed figure with no document list…), so the drawer always adds up. `api.breakup_csv` same args → CSV download. |
| `drill` on responses | an object or row holding drillable figures adds `"drill": {"<field>": {"figure": str, "gstin": str, "period": str, "head"?: str, "extra"?: str}}`, one entry per drillable field / column (e.g. credit ledger row: `drill.itc_in`, `drill.itc_used`, `drill.books_input`, `drill.closing`). |
| Figures | at least: credit ledger in / used / books input / closing; GSTR-3B every books-side table line (3.1 a–e, 3.2, 4A1–5, 4B1/2, 4D, 5.1, 6.1 tax / credit / cash); GSTR-1 section totals (books and filed where the filed JSON lists documents); RCM liability and credit; interest and late fee (per return, days × amount); Rules 37 / 37A / 42 / 43 amounts; Claims and Overview tile amounts; verdict amounts; Annual table lines; TDS / TCS books vs portal; ISD received / distributed; ITC-04 movements; Suppliers claimed tax; reversals totals. Backend D inventories every page's figures (frontend `src/pages/gst/*`) and covers every one that sums documents; it lists what it covered and what it ruled out (with why) in its ledger. |

### Frontend (agent E consumes)

- `call()` keeps `gst_meta`; a `Freshness` line on every page under its head: "Worked out 10:42 · 3 records changed since · Refresh" / "Updating…"; Refresh calls with `refresh=1`; subscribe to `ai_gst_fresh` and reload silently for the page's keys; never `refresh=1` on mount.
- A generic `Figure` renders a number as a button when `drill` names it, opening a `Breakup` drawer (rows table, totals, reconcile lines, CSV); wired on every page wherever `drill` is present.
- Global filters: GSTIN and period (or range) live in the shell and the address, kept when moving between tabs; page filters (tab, state, code, area, search) stay in the address; every page shows the active filters as chips with a clear (×) next to its head, and lists say "N of M" when filtered.

## Tasks

- [ ] C — freshness layer (backend, `test.localhost`): contract "Freshness"; tests for meta, refresh rate limit, background job dedupe (enqueue mocked), realtime event, permission-before-cache, a per-user key where an answer depends on user permissions; GGIL timing before/after (cold vs cached) read-only.
- [ ] D — drill-down (backend, `test2.localhost`): `gst/breakup.py` registry + endpoints + `drill` fields; tests per figure that rows (+ reconcile) add up to the figure shown; GGIL smoke: ledger used/in for one GSTIN, a 3.1(a) line, a Rule 37 total.
- [ ] E — frontend: Freshness, Figure + Breakup drawer, global filters and chips; typecheck, build, read-only GGIL browser check.
- [ ] Coordinator: full suite on both sites green, fresh review of the round, GGIL check, push development and Somil's main.
