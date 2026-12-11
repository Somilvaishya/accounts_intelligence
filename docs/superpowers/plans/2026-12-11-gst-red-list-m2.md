# GST Red List and Missing Data — Milestone 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Every break of the claim chain (red list R1–R12, R15, R16) and every missing portal download (D1, D2, D4–D7), computed live per GSTIN, current and earlier periods apart, with explanations that keep an item listed but marked Explained.

**Architecture:** `gst/red.py` (rules, one SQL pass per source, no per-bill queries), `gst/missing.py` (data panel), doctypes **Accounts Intelligence GST Review** (explanations) and **Accounts Intelligence GSTIN Status** (per-GSTIN stamps: last IMS row received, last IMS upload, last pull). `gst/api.py` gets explain / reopen endpoints. R13/R14 and D3 come with the tie-out (M3).

**Spec:** `docs/superpowers/specs/2026-12-11-gst-itc-claim-control-design.md` sections 6, 8, 11.

## Global Constraints

- Item shape: `{"code", "severity" ("red"|"amber"), "section" ("current"|"earlier"), "gstin", "period", "reference_doctype", "reference_name", "bill", "document", "amounts": {"igst","cgst","sgst","cess"}, "message", "action", "explained", "review"}`.
- "earlier" = the item's period is filed (IC `GST Return Log`) or locked (`chain.is_locked`); otherwise "current".
- Red rules apply to periods from the GST start period; R15 to every bill.
- Tolerance `gst.tolerance()` per head; never float equality.
- An explanation never turns an item green: it stays listed with `explained=True`.
- No GSTN calls; IC pending-upload rows are those with `ims_action != previous_ims_action` and `previous_ims_action` set.

## Tasks

### Task 1: Doctypes and stamps
- Create GST Review (fields: `rule`, `gstin`, `reference_doctype`, `reference_name`, `period`, `reason` Select [Timing difference, Supplier to correct, Accepted risk, Wrong match, Other], `note` (mandatory), `status` Select [Explained, Reopened], `explained_by`, `explained_on`; unique key `rule + reference_doctype + reference_name`; track_changes).
- Create GSTIN Status (autoname `field:gstin`; `last_ims_received`, `last_ims_upload`, `last_pull`, `last_pull_result`).
- `gst.company_gstins(company) -> list[str]` (Address via Dynamic Link to Company, gstin set, distinct; no permission check).
- `gst/stamps.py`: `stamp(gstin, field)`; doc_events on GST Inward Supply `after_insert`/`on_update` stamp `last_ims_received` when `is_downloaded_from_ims`; `ims_guard` upload wrappers stamp `last_ims_upload` after IC returns.
- Tests: `test_gst_stamps.py` — inward with IMS flag stamps; without does not; upload success stamps; refused upload does not; company_gstins returns the test company's GSTIN.

### Task 2: Red rules
- `red.items(gstin=None) -> list[dict]`, `red.summary(items) -> dict` (counts and amounts per code × section × explained).
- One query each: controlled claimed bills with their linked inward row; unclaimed controlled bills with inward row; unlinked 2B rows; pending-upload rows; No Action rows in 2B; credit-note rows; cancelled claimed bills; reviews.
- Tests `test_gst_red.py`: positive and negative case per rule; section current vs earlier; explained flag; start-period cut-off; R15 amber window.

### Task 3: Missing data
- `missing.items(gstin=None, today=None) -> list[dict]` with codes D1, D2 (unknown / not verified), D4, D5, D6, D7; due dates: D1 after the 14th of the following month; D2 after the 20th (monthly) / 24th (quarterly) of the following month.
- Tests `test_gst_missing.py`: each code positive and negative; not due yet → absent; `data_not_found` counts as downloaded.

### Task 4: Explain / reopen endpoints
- `gst/api.py`: `explain(rule, reference_doctype, reference_name, reason, note)`, `reopen(review)`; roles: Accounts Manager, Accounts Intelligence Manager, System Manager; log in GST Log (`Explain`, `Reopen` actions added).
- Tests `test_gst_api.py`: allowed roles; Accounts User refused; note required; explained item stays in `red.items` with `explained=True`; reopen clears it.

### Task 5: GGIL cross-check and suite
- Full suite green; on `ggil.localhost` an independent SQL recount of each rule's count equals `red.summary`.
