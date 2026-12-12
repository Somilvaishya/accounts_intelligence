# GST round 5 — autopilot and a three-screen GST section — Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development for every backend change. Steps use checkbox (`- [ ]`) syntax.

**Owner (2026-12-12):** "the overall structure is not Human Experience UX friendly, too many buttons, System should do almost all the things manual, simple showcase ERP vs GST Portal vs IMS … keep nice and tight." Decisions: "exact matches auto uploads, rule 37 and 42, draft creation, and old pages remove from menu".

**Goal:** the system does the routine GST work itself (autopilot) and the accountant sees three screens: **Home** (is GST in order · ERP vs GST portal vs IMS at a glance · the few things that need a person), **Compare** (document grid ERP | portal | IMS, matched rows hidden), **Returns** (GSTR-1 / 3B / 9 per month, filed vs books, figures to file). The 19 old pages leave the menu but stay reachable from links in these three.

## Global constraints

Rounds 2–4 stand (no live GSTN call from any test or from GGIL; GGIL read-only; Indian amount format; commits with explicit paths, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Test sites: backend A → `test.localhost`, backend H → `test2.localhost`; never both on one. Round-4 freshness (`@fresh.cached`, gst_meta) and drill-down (`drill`, `api.breakup`) apply to every new GET.

## Autopilot (backend A)

Setting `gst_autopilot` (Check, default 1, Accounts Intelligence Settings). A scheduled job `gst.autopilot.run` (hourly, after the pull; also right after any IMS / GSTR-2B download) does, per own GSTIN, in this order, each step in its own savepoint, each item logged to GST Log with `source = "Autopilot"` and undoable:

1. **Pull** — as today (pull.py), only with a valid session; without one, nothing portal-side runs and `status().otp_needed` lists the GSTIN.
2. **Link exact** — an unmatched GSTR-2B / IMS document with exactly one candidate bill scoring the maximum (ims.candidates: same supplier GSTIN, cleaned bill number, date, tax per head within tolerance) is linked.
3. **IMS accept exact + upload** — a linked document whose bill matches exactly (supplier GSTIN, bill number, taxable and tax per head within `gst.tolerance()`), IMS action No Action / Pending, pending action allowed, its period not filed or locked, and its bill not deferred with a reason other than Awaiting portal → Accepted (through ims.act, so every chain check applies); then one upload per GSTIN (ims.upload) when anything was accepted. Never Reject, never Pending — those are always the accountant's.
4. **Claim ready** — every bill ready for the open return (views.ready_names) is claimed (register.claim) — the chain's blocks apply as for a person.
5. **Reversal drafts** — Rule 37 due bills (V1) and Rules 42 / 43 differences of the open return are booked as **Draft** journal entries (reversal/book.py, draft only, never submitted); a bill or period with a standing row is skipped.

`autopilot.status(gstin=None) -> {"on": bool, "last_run": ISO|null, "did": {"linked": n, "accepted": n, "uploaded": n, "claimed": n, "drafts": n}, "otp_needed": [gstin], "errors": [str]}` (since the start of today). `api.autopilot_undo(log_name)` POST (claim roles): reverses one autopilot GST Log row where it still can (unclaim; IMS action back before upload — after upload it is refused with "already on the portal: change it in Compare"; draft JE deleted; unlink). `api.autopilot_run(gstin=None)` POST (claim roles) runs it now.

## Home and Compare (backend H)

`api.home(gstin=None, period=None)` GET cached: `{"verdict": <api.verdict shape>, "period": str, "compare": [{"key": "purchases"|"sales"|"gstr3b"|"ledger"|"reversals"|…, "label": str, "erp": float|null, "portal": float|null, "ims": float|null, "gap": float|null, "state": "ok"|"gap"|"unknown"|"na", "note": str|null, "drill": {…}, "link": PageLink}], "needs_you": [{"key": str, "title": str, "detail": str|null, "count": int, "amount": float|null, "tone": "red"|"amber", "action": {"label": str, "method": str, "args": {…}} | null, "link": PageLink}], "autopilot": <autopilot.status shape>}` — `needs_you` lists only what autopilot cannot settle, grouped (e.g. "9 bills not on the portal — supplier has not filed", "3 portal documents not in the books", "2 reversal drafts to post", "OTP needed for 09…"), each with at most ONE primary action (a POST the frontend can call with a confirm) or a link; ordered red first, then by amount.

`api.compare(kind, gstin, period, view="gaps")` GET cached: kind `purchases` (bills vs GSTR-2B vs IMS), `sales` (invoices vs GSTR-1 filed / e-invoice); `{"rows": [{"key": str, "document": str, "date": str, "party": str, "party_gstin": str|null, "erp": {doctype, name, taxable, tax}|null, "portal": {name, taxable, tax, period}|null, "ims": {action, on_portal}|null, "status": str, "tone": "ok"|"amber"|"red", "why": str|null, "auto": bool}], "counts": {"all": n, "matched": n, "gaps": n}, "truncated": bool}` — view `gaps` hides matched rows; `auto` marks rows autopilot handled.

## Frontend (agent F)

- Menu: **Home**, **Compare**, **Returns** (and the group view on the server). Old routes stay; reached from links (Compare row → bill drawer / IMS detail; Needs-you → its page; Returns → GSTR-1 / GSTR-3B / ledger / annual pages).
- Home: verdict line; the compare table (ERP · GST portal · IMS · gap, each figure drillable); Needs you list with one button each; an autopilot line ("Autopilot did 1,286 things today · last run 10:42 · OTP needed for 09… [Enter OTP]") and an activity drawer listing autopilot actions with Undo.
- Compare: tabs Purchases / Sales; three side-by-side column groups ERP | Portal | IMS; matched hidden by default ("1,240 matched automatically — show"); filters as chips.
- Returns: one list of months × GSTIN with GSTR-1 / GSTR-3B / GSTR-9 status and books vs filed, each opening the existing detail page.
- At most one primary button per card / row; everything else in a "More" menu.

## Tasks

- [ ] A autopilot (test.localhost), with tests for each step's exactness rules, skips (locked period, deferred reason, no session), logging, undo, idempotence (a second run does nothing new).
- [ ] H home + compare (test2.localhost), with tests that home's compare figures equal the existing pages' figures and needs_you counts equal the issues behind them.
- [ ] F frontend three screens + menu.
- [ ] Coordinator: suite on all sites, fresh review, GGIL read-only check (autopilot run with portal calls and writes blocked: dry-run report of what it would do), push development and Somil's main.

## Owner additions and research (2026-12-12)

Owner: "make sure flow is standard and tight, filtration process is simple, supplier wise, reversal wise or whatever, research … best single dashboard system, clear cut, no need for tds in gst system, we'll create IT and TDS system".

- **TDS / TCS removed from the GST system** (area tdstcs, T1, T2, D13, its page, settings table) — a separate IT & TDS system will be built. Removal after round-5 agents land.
- **Adopted from a survey of Clear (ClearTax), Tally Prime, Zoho Books, Sovos, Masters India, Cygnet, Suvit, India Compliance:**
  1. Home buckets in action order: Claimable now · Claimable after fix · IMS pending · Missing in 2B · Missing in books · Reversed / ineligible (count, taxable, ITC; click → filtered Compare), a header strip (period, 2B generated, IMS not pushed, 3B filed, due) and alert banners (2B stale, 3B ITC > 2B — DRC-01C risk, changed after action, due soon).
  2. One status vocabulary everywhere: matched, probable, mismatch, missing_in_2b, missing_in_books, period_mismatch, amended, ims_rejected; per row `match_rule` (irn → exact → normalised number → tolerance → manual) and `mismatch_fields`.
  3. Suggested IMS action per row (exact → Accept, done by autopilot; mismatch / probable / missing in books → Pending; never Reject), one "apply suggested to rows shown", local vs portal state always visible.
  4. Supplier view (books ITC, 2B ITC, difference, missing counts, open IMS actions, GSTR-1/3B filed, last follow-up) with one action: email the supplier its missing-in-2B list (`api.supplier_followup`, logged).
  5. Reversals split permanent (Rule 42/43, 17(5) → 4B(1)) vs temporary (Rule 37, 37A on its own rows → 4B(2), reclaimable); Rule 37 ageing warning at 150–179 days, due at 180+.
  6. Presets: Claimable · Needs fix · Follow up · Reversal due.
  - Avoid: too many status rows, two names for one bucket, an "Accept" that hides whether it reached the portal, Excel as the main path, hidden tolerances.
