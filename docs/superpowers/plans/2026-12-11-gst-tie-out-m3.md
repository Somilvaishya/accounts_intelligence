# GST Filed-Period Tie-out and Lock — Milestone 3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** For each GSTIN × filed GSTR-3B period, compare the filed Table 4 (net ITC 4C per head) with the register's books figure; tie → lock the period's claims; gap → red R13; a locked period whose books later change → red R14; filed figures missing or unreadable → D3.

**Owner decision (2026-12-11, "M3 you decide"):** no live GSTN call is made to get a sample. The parser reads GSTN's GSTR-3B JSON (`itc_elg.itc_avl[ty]`, `itc_rev[ty]`, `itc_net`, `itc_inelg[ty]`, keys `iamt/camt/samt/csamt` — the shape India Compliance's own GSTR-3B report writes and GSTR3bAPI RETSUM returns), found at any depth of the response. Anything it cannot read is stored and shown red as "unreadable" (D3), never trusted. Filed figures can also be entered by hand from the filed return (source Manual).

**Spec:** sections 9, 6 (R13, R14), 8 (D3).

## Design

- Doctype **Accounts Intelligence GST Period** (name `{gstin}-{period}`): gstin, period, status (Awaiting filed data / Unreadable / Gap / Tied / Explained), locked, source (Portal / Manual), filed_json, filed (parsed), books (latest), books_at_lock, difference (filed 4C − books 4C), drift (books now − books at lock), explanation, explained_by, last_checked, filing_date, arn.
- `gst/tieout.py`:
  - `parse_filed(data) -> dict | None` → `{"4A": {IMPG, IMPS, ISRC, ISD, OTH}, "4B": {RUL, OTH}, "4C": heads, "4D": {RUL, OTH}}`, heads `igst/cgst/sgst/cess`; 4C from `itc_net`, else 4A − 4B.
  - `books(gstin, period) -> dict` → 4A from bills claimed in the period (register, docstatus 1 or 2) by 3B row; 4B from "Reversal Of ITC" journal entries posted in the period's months (reason "As per rules…" → RUL, else OTH); `reclaim` from "Reclaim of ITC Reversal" entries; 4C = 4A − 4B + reclaim.
  - `store_filed(gstin, period, data, source)`, `set_filed_figures(gstin, period, figures)`, `check(gstin, period)`, `check_all()` (daily), `explain(gstin, period, note)`, `reopen(gstin, period)`, `locked_periods(gstin) -> set`.
  - Tie when every head of filed 4C − books 4C is within the tolerance; on tie the period locks and books_at_lock is kept.
- `chain.is_locked` = before the start period **or** a locked GST Period (cached inside `periods.cached()`).
- Re-check after every register change touching a filed period (register claim/unclaim, form edit, cancel).
- `red`: R13 (status Gap), R14 (drift on a locked period); `missing`: D3.
- `api`: `set_filed_figures`, `explain_period`, `reopen_period` (explain roles).

## Tests (`test_gst_tieout.py`)
parse wrapped and bare RETSUM, unreadable; books per row incl. reversal and reclaim JEs; tie → Tied + locked + claim and unclaim refused; gap → R13 with amounts; both lawful filing practices (edit 4A vs reverse in 4B(2)) tie; R14 on a back-dated reversal after lock; explain locks, reopen unlocks; D3 awaiting and unreadable; manual figures; claim into a filed period re-checks.
