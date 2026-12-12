# GST M6 — Report Fixes, Month Close, IMS in AI — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Fix the code-level findings of the KGO report, give the GST section a clear month-close flow, and move IMS decisions and matching inside Accounts Intelligence.

**Architecture:** Backend in `accounts_intelligence/gst/` (new `ims.py`, `close.py`, `fix.py`; edits to `__init__.py`, `missing.py`, `red.py`, `views.py`, `api.py`, `fields.py`, `hooks.py`). Frontend in `frontend/src/` built separately against the API contract below.

**Tech Stack:** Frappe v16, India Compliance 16.10.1, React 18 + Vite + Tailwind.

**Spec:** `docs/superpowers/specs/2026-12-12-gst-full-compliance-design.md` (round 2), on top of `docs/superpowers/specs/2026-12-11-gst-itc-claim-control-design.md` (round 1).

## Global Constraints

- Tests: `cd /home/ubuntu/frappe-bench && bench --site test.localhost run-tests --app accounts_intelligence --module accounts_intelligence.tests.<module>`; whole suite `bench --site test.localhost run-tests --app accounts_intelligence` must stay green (449 + new).
- Never call the GST portal for real. Mock IC API classes / `gstr_2` functions in tests. Never run pulls against ggil.localhost or erp16.localhost.
- Every whitelisted method: `require(...)` role check (as in `gst/api.py`), POST for writes, `_own_gstin(gstin)` for a GSTIN argument.
- Tax heads never netted together; amounts `flt(x, 2)`; tolerance `gst.tolerance()` per head.
- Messages: plain English, name the document and the fix.
- Tabs (not spaces) in Python, as the codebase.

## API contract (frontend builds against this; backend must match exactly)

All under `accounts_intelligence.gst.api.*`:

| Method | Args | Returns |
|---|---|---|
| `overview` (changed) | as now | as now, plus per-GSTIN and overall `tiles.missed` (same tile shape: count + heads), and top-level `setup: [{gstin, pan, addresses: [str]}]` (foreign GSTINs). `tiles.ready` = ready for an **open** period only; `tiles.missed` = ready only for a **filed** period; `tiles.unclaimed` = stuck. ready + missed + unclaimed = Unclaimed tab count. |
| `claims` (changed) | as now | Unclaimed rows add `ready_kind: "open" \| "filed" \| null`, `late_period: str \| null` (latest open period), `late_ok: bool`, `late_why: str \| null` (refusal for a late claim in `late_period` with reason "Missed in an earlier return"). |
| `red_list` (changed) | as now | every item adds `area` (`"itc"` for R-codes, `"data"` for D-codes); summary per rule adds `gross` heads (sum of absolute values) next to the netted ones. |
| `claim_late` | `doctype, names (JSON list)` POST | `{"claimed": [names], "refused": {name: reason}, "period": str}` — sets defer reason "Missed in an earlier return" where the bill has none or "Awaiting portal", then claims in the latest open period. |
| `fix_suggestion` | `gstin, period` | `{"gstin", "period", "status", "locked": bool, "gap": heads, "unclaim": [row], "claim": [row], "residual": heads}` where heads = `{igst, cgst, sgst, cess}` (filed − register), row = `{doctype, name, supplier, bill_no, bill_date, igst, cgst, sgst, cess, reason}` |
| `apply_fix` | `gstin, period, unclaim (JSON [{doctype,name}]), claim (JSON [{doctype,name}])` POST | `{"unclaimed": [names], "claimed": [names], "refused": {name: reason}, "status": str}` |
| `ims_rows` | `gstin, view ("all"\|"decide"\|"upload"\|"unmatched"), period (MMYYYY, optional)` | `{"rows": [ims_row], "counts": {"all", "decide", "upload", "unmatched"}}`, ims_row = `{name, supplier_gstin, supplier_name, bill_no, bill_date, doc_type, classification, return_period_2b, sup_return_period, igst, cgst, sgst, cess, taxable_value, document_value, ims_action, previous_ims_action, pending_upload: bool, is_pending_action_allowed: bool, link_doctype, link_name, match_status, bill_status (ai_itc_status or null), claimed_in, accept_ok: bool, why: str \| null}` |
| `ims_action` | `gstin, names (JSON list), action ("Accepted"\|"Rejected"\|"Pending"\|"No Action")` POST | `{"done": [names], "refused": {name: reason}}` |
| `ims_upload` | `gstin` POST | `{"message": str}` |
| `ims_download` | `gstin` POST | `{"message": str}` |
| `match_candidates` | `inward` (GST Inward Supply name) | `[{doctype, name, supplier, bill_no, bill_date, igst, cgst, sgst, cess, score, why}]` best first, at most 10 |
| `match_link` | `inward, doctype, name` POST | `{"message": str}` |
| `match_unlink` | `inward` POST | `{"message": str}` |
| `close_steps` | `gstin, period` | `{"gstin", "period", "filed": bool, "locked": bool, "steps": [step]}`, step = `{key, number, title, state ("done"\|"todo"\|"blocked"\|"missing"\|"na"), count, detail, link: {page, params}}` |
| `next_actions` | `gstin` (optional) | `[{gstin, state, period, key, title, detail, count, link}]` most urgent first |

`link.page` values: `"overview" "close" "issues" "ims" "claims" "periods" "portal"`; `params` are query-string keys the page reads (`gstin`, `period`, `tab`, `view`, `rule`).

## Review Focus

1. A quarterly filer's period (quarter-end month) in close steps, late claims and fix suggestions — never a mid-quarter month.
2. A filed period that is locked: `fix_suggestion` returns `locked: true` and empty lists; `apply_fix` refuses.
3. IMS action refused by the round-1 guard: `ims_action` returns the guard's reasons per name, writes nothing for those (the guard throws for the whole call — pre-check with `ims_guard.ims_refusals` and pass only the allowed ones).
4. GSTIN not the company's (foreign PAN): every GSTIN-taking endpoint refuses it.
5. No portal session: `ims_upload` / `ims_download` refuse with "log in with the OTP" and make no call.

---

### Task 1: Foreign-PAN GSTINs as setup warning D8

**Files:** Modify `gst/__init__.py` (done: `company_pan`, `company_gstins`, `foreign_gstins`, `address_gstins`), `gst/missing.py`, `gst/views.py` (`overview` adds `setup`). Test: `tests/test_gst_company.py` (exists, 3 tests green), add `test_d8_lists_foreign_gstin` in the missing-data test module.

- [ ] D8 item per foreign GSTIN: same dict keys as other D items, `code "D8"`, `gstin` = the foreign GSTIN, `period None`, message "GSTIN X on address(es) A, B belongs to PAN P, not the company's PAN Q: it is not counted as the company's.", action "Remove the GSTIN from the address, or unlink the address from the company." Only in the company-wide list (gstin arg None).
- [ ] `overview()["setup"] = gst.foreign_gstins(company)`.
- [ ] Tests RED → GREEN; commit `fix(gst): GSTINs of another PAN are a setup warning, not the company's`.

### Task 2: Issues: area, gross gap totals, R7 wording

**Files:** `gst/red.py`, `gst/missing.py`. Tests in the existing red-list test module.

- [ ] Every red item gets `area="itc"`; every D item gets `area="data"`.
- [ ] `summary(found)`: per rule add `gross` = per head sum of `abs(amount)`; existing netted totals unchanged. Test: two R13 items +100 / −100 IGST → net 0, gross 200.
- [ ] R7 when the local `ims_action` is "No Action" (portal has something else): action text "Decide {doc} in IMS: accept it if the bill is right, reject it if not. Uploading No Action does not settle it."; other R7 cases keep "Upload IMS actions for {gstin}." Test both.
- [ ] Commit `fix(gst): gross gap totals, R7 tells the user to decide, area on every issue`.

### Task 3: Late claims of bills missed in a filed return

**Files:** `gst/__init__.py` (`MISSED_EARLIER = "Missed in an earlier return"` added to `DEFER_REASONS` before "Other"), `gst/fields.py` (Select options come from `DEFER_REASONS` — verify; re-run `fields.setup()` on migrate), `gst/views.py`, `gst/api.py`. Tests in the views / api test modules.

- [ ] `views._readiness` adds `ready_kind`: `"filed"` when `ready_for` is a filed period (`periods.is_filed(gstin, ready_for)`), else `"open"`; `None` when not ready.
- [ ] Every Unclaimed row: `late_period = periods.return_period(gstin, periods.latest_open_period())`; `late_ok` / `late_why` from `chain.claim_refusal(doctype, row_with_reason, inward, late_period)` where `row_with_reason` is a copy of the row with `ai_itc_defer_reason = MISSED_EARLIER` when its reason is empty or "Awaiting portal".
- [ ] `overview` tiles: `ready` (kind open), `missed` (kind filed), `unclaimed` (no ready_for).
- [ ] `api.claim_late(doctype, names)`: ACT_ROLES; per bill whose reason is empty / Awaiting portal, `register.set_defer(doctype, name, MISSED_EARLIER, "Late claim: missed in the return of its period")`; then `register.claim(doctype, names, late_period)` per GSTIN group. Bills refused get their old reason and note back. Returns `{"claimed", "refused", "period"}`.
- [ ] Tests: a bill in 2B of a filed period → `ready_kind == "filed"`, `late_ok` true, `claim_late` claims it in the latest open period with the reason set; a bill ready for the open period → `ready_kind == "open"`; overview counts add up (ready + missed + unclaimed == Unclaimed rows).
- [ ] Commit `feat(gst): late claims for bills missed in a filed return`.

### Task 4: Register correction for a filed period (`gst/fix.py`)

**Files:** Create `gst/fix.py`; modify `gst/api.py`. Test `tests/test_gst_fix.py`.

- [ ] `suggest(gstin, period) -> dict` (contract shape). Needs a GST Period record with filed figures; `gap` = filed 4C − register (reuse tieout's own comparison: find the books function in `gst/tieout.py`). Locked (status Tied / Explained) → `locked: True`, empty lists.
  - Unclaim candidates: bills claimed in `period` whose supplier document is in no GSTR-2B up to `period` (no inward, or `return_period_2b` empty or later), and `chain.unclaim_refusal` is None. Order: source "Opening (IC)" first, then larger tax first.
  - Claim candidates: Unclaimed bills for which `chain.claim_refusal(doctype, bill, inward, period)` is None.
  - Greedy: repeatedly pick the candidate (either list) whose move most reduces Σ_heads |residual| (residual = filed − register; unclaim: residual += tax; claim: residual −= tax); stop when no move reduces it or every head is within tolerance. Row `reason`: "Claimed in P but in no GSTR-2B up to P" / "Ready for P and unclaimed".
- [ ] `apply(gstin, period, unclaim, claim) -> dict`: refuse when locked; `register.unclaim` per doctype, `register.claim(..., period)` per doctype (chain checks apply); the tie-out re-check runs (register re-checks filed periods — verify); return the record's new status.
- [ ] API: `fix_suggestion` (VIEW roles), `apply_fix` (EXPLAIN_ROLES, POST).
- [ ] Tests: filed IGST 18, register 36 (two claimed bills of 18, one in no 2B) → suggestion unclaims that one, residual 0; applying it makes the period Tied; a locked period → `locked` and `apply_fix` throws.
- [ ] Commit `feat(gst): suggested register corrections for filed periods`.

### Task 5: IMS and matching in AI (`gst/ims.py`)

**Files:** Create `gst/ims.py`; modify `gst/api.py`. Test `tests/test_gst_ims.py`.

- [ ] `rows(gstin, view="all", period=None)`: GST Inward Supply, `company_gstin=gstin`, `is_downloaded_from_ims=1`; period filter on `return_period_2b` or `sup_return_period`. Heads from `GST Inward Supply Item` (check field names). `pending_upload` = previous set and `ims_action != previous_ims_action`. `accept_ok` / `why` from `ims_guard.ims_refusals([name], "Accepted", period)`. Views: decide = ims_action in (No Action, Pending) and linked to a bill; upload = pending_upload; unmatched = no link_name.
- [ ] `act(gstin, names, action)`: pre-check `ims_guard.ims_refusals`; call IC's `update_action` through the guarded class for the allowed names only (read IC's `update_action` for the fields it needs). Return done / refused.
- [ ] `upload(gstin)`: `pull.session_valid(gstin)` else throw "No valid GST portal session for {gstin}: log in with the OTP first."; then `ims_guard.save_invoices(gstin)`.
- [ ] `download(gstin)`: session check; `pull._download_ims(gstin)`; `pull._reconcile_ims(gst.site_company(), gstin)`.
- [ ] `candidates(inward)`: unlinked submitted Purchase Invoices / Bills of Entry of the company with the inward's supplier GSTIN and company GSTIN; score: bill no equal after IC's cleaning (find IC's helper in the reconciliation code, else upper-case alphanumerics) +2, each head within tolerance +1, date within 7 days +1; top 10.
- [ ] `link(inward, doctype, name)` / `unlink(inward)`: through `GuardedPRT` (`frappe.get_doc("Purchase Reconciliation Tool")`, set what IC needs; call `link_documents` / `unlink_documents` with IC's argument shapes). Round-1 guards apply.
- [ ] API wrappers with roles and `_own_gstin`. Tests (portal mocked): rows / views / counts; act refuses rejecting a claimed bill's document and accepts another; upload without session throws and calls nothing; candidates ranks the exact bill first; link then unlink round-trip.
- [ ] Commit `feat(gst): IMS decisions, upload, download and matching inside Accounts Intelligence`.

### Task 6: India Compliance's IMS / reconciliation forms point to AI

**Files:** `hooks.py` (`doctype_js` for "GST Invoice Management System" and "Purchase Reconciliation Tool"; `boot_session` adding `bootinfo.ai_gst_enabled`), `public/js/gst_redirect.js`, `gst/boot.py`. Test `tests/test_gst_boot.py`.

- [ ] JS: on `refresh`, if `frappe.boot.ai_gst_enabled`, hide the form's actions, show "GST control is on: IMS decisions and matching are done in Accounts Intelligence." with a primary button to `/intelligence/gst/ims`, and navigate there.
- [ ] Commit `feat(gst): India Compliance's IMS and reconciliation tools lead to Accounts Intelligence`.

### Task 7: Month close and next actions (`gst/close.py`)

**Files:** Create `gst/close.py`; modify `gst/api.py`. Test `tests/test_gst_close.py`.

- [ ] `STEPS`: ordered list of `(ctx) -> step | None`; later milestones append theirs. ctx = `frappe._dict(gstin, period, filed, locked, missing, ims, claims)`.
- [ ] M6 steps (numbers per spec section 6): 1 "Portal session and downloads" (D items of this GSTIN for this period or period-less; `missing` if any), 4 "Purchases matched" (portal-only rows + unmatched bills of the period; link ims view unmatched), 5 "IMS decided and uploaded" (decide + upload counts; link ims), 6 "Claims" (ready-open and missed counts; link claims tab), 7 "GSTR-3B filed" (done when filed, else todo with the due date), 8 "Tie-out" (Tied / Explained → done, Gap → blocked with gross gap, Awaiting / Unreadable → missing; link periods). Areas not built yet are not listed.
- [ ] `steps(gstin, period)`; `next_actions(gstin=None)`: per GSTIN, the latest open period plus every filed period from the start with a non-done step; first non-done step of each → action; order missing, blocked (earlier periods first), todo.
- [ ] API wrappers (VIEW roles). Tests: a D1 item → step 1 missing; a filed Gap period → step 8 blocked and in `next_actions`; a quarterly GSTIN uses quarter-end periods only.
- [ ] Commit `feat(gst): month close steps and next actions`.

### Task 8: Section 16(4) warning default

**Files:** the settings doctype controller. Test in the settings test module.

- [ ] `validate`: when `gst_enabled` and `gst_16_4_amber_days` < 1 → 30; > 365 → throw.
- [ ] Commit `fix(gst): Section 16(4) warning days default to 30`.

### Task 9: Whole suite, GGIL smoke

- [ ] Full suite green; `bench --site ggil.localhost migrate`; console smoke of `overview`, `claims("Unclaimed")`, `close_steps`, `ims_rows`, `fix_suggestion` for a Gap period (read-only; no pulls, no portal).
