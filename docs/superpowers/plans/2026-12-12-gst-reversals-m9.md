# GST M9 — Reversals: Rules 37, 37A, 42/43, Section 17(5) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Every reversal the law requires is computed per bill (37, 37A) or per period (42/43), booked through AI as a "Reversal Of ITC" journal entry tied to a reversal register, reclaimed when the condition ends, and shown in red while due and not booked.

**Architecture:** New doctype `Accounts Intelligence GST Reversal` (the reversal register), package `accounts_intelligence/gst/reversal/` (`rule37.py`, `rule37a.py`, `rule42.py`, `book.py`, `view.py`), Purchase Invoice field `ai_itc_common`, issues V1–V4 (area `"reversal"`), close step 6 adds reversals.

**Spec:** `docs/superpowers/specs/2026-12-12-gst-full-compliance-design.md` §2.7, §4 (V1–V4), §9.

## Global Constraints

Same as M6.

## Facts to build on

- India Compliance: Journal Entry `voucher_type` "Reversal Of ITC" / "Reclaim of ITC Reversal"; JE field `ineligibility_reason` options "As per rules 42 & 43 of CGST Rules" / "Others"; IC maps them to 3B 4B(1) RUL / 4B(2) OTH and 4D(1). JE `company_gstin` (verify). Input accounts: `get_gst_accounts_by_type(company, "Input")`; reversal JE credits Input accounts and debits an expense / ITC-reversal account (company `default_gst_expense_account` or a setting `gst_reversal_account`).
- Payments: ERPNext `Payment Ledger Entry` (`voucher_type`, `voucher_no`, `against_voucher_type`, `against_voucher_no`, `amount`, `posting_date`, `delinked`): unpaid on a date = invoice amount − Σ payments with posting_date ≤ that date (signs per ERPNext; verify with a test).
- 2A field `GST Inward Supply.gstr_3b_filled` (from `cfs3b`) and `sup_return_period`.
- Round-1 tie-out books 4B already include these JEs (so a booked reversal flows into the 3B tie-out).

## Register `Accounts Intelligence GST Reversal`

Fields: `rule` (Select "Rule 37\nRule 37A\nRule 42\nRule 43"), `gstin`, `reference_doctype` / `reference_name` (bill; empty for 42/43), `period` (MMYYYY reversed in), `igst cgst sgst cess` (Currency), `journal_entry` (Link JE), `status` (Select "Draft\nReversed\nReclaim due\nReclaimed\nCancelled"), `reclaim_period`, `reclaim_journal_entry`, `note`. Autoname hash. JE `on_submit` / `on_cancel` hooks move the status (Draft → Reversed; Reversed → Cancelled on JE cancel; reclaim JE submit → Reclaimed).

## API contract

| Method | Args | Returns |
|---|---|---|
| `api.reversals` | `gstin` (optional), `rule` (optional), `state` ("due"\|"booked"\|"reclaim"\|"all") | `{"rows": [{rule, gstin, period_due, reference_doctype, reference_name, supplier, invoice_date, day_180 \| null, unpaid \| null, igst, cgst, sgst, cess, state ("due"\|"booked"\|"reclaim due"\|"reclaimed"), journal_entry, reclaim_journal_entry, why}], "counts": {...}}` |
| `api.book_reversal` | `rule, gstin, items (JSON [{doctype,name}] or [] for 42/43), period` POST | `{"journal_entry": name (draft), "rows": [register names]}` |
| `api.book_reclaim` | `register_names (JSON)` POST | `{"journal_entry": name (draft)}` |
| `api.rule42` | `gstin, fy` (e.g. "2026-2027") | `{"months": [{period, common: heads, exempt_turnover, total_turnover, ratio, required: heads, booked: heads, difference: heads}], "annual": {...}, "applicable": bool, "why"}` |
| Issues | — | V1–V4, area `"reversal"` |

New `link.page`: `"reversals"`.

## Review Focus

1. Part payment: reversal proportional to the unpaid share of (value + tax); later full payment → reclaim due.
2. RCM bills, Bills of Entry and ISD invoices are outside Rule 37.
3. A reversal JE cancelled → register row Cancelled and V1 due again.
4. Rule 42 with zero exempt turnover → not applicable, no V4; with exempt but no common-credit bills flagged → V4 info "no common credit marked" (amber).
5. Quarterly filers: periods are quarter-end months.

---

### Task 1: Register doctype, `ai_itc_common` field, JE hooks

- [ ] Doctype as above; Custom Field `ai_itc_common` (Check, label "Common credit (Rules 42/43)", on Purchase Invoice after `ai_itc_status` fields, allow_on_submit 1, no_copy 0) via `fields.setup()`. JE hooks move register status. Tests; commit `feat(gst): reversal register`.

### Task 2: Rule 37 (`rule37.py`)

- [ ] Claimed Purchase Invoices (not RCM, not return) of company GSTINs, invoice date (round-1 `periods.invoice_date`) + 180 days ≤ today. Unpaid share = unpaid amount at day 180 ÷ grand total; reversal per head = claimed ITC per head × share (`flt(…, 2)`). Period due = return period following the period in which day 180 falls. Booked = register rows rule "Rule 37" Reversed for the bill. V1 red when the due period's 3B is filed (or past due date) and not booked, amber before. When later fully paid: register row → "Reclaim due"; V2 when a reclaim JE exists while still unpaid.
- [ ] Tests: unpaid bill → V1; part-paid → proportional amount; paid before day 180 → nothing; booked → no V1; paid after reversal → reclaim due; commit.

### Task 3: Rule 37A (`rule37a.py`)

- [ ] Claimed bills whose inward row has `gstr_3b_filled = 0` (2A) and `sup_return_period` in FY Y, today > 30 Sep of Y+1: reversal = full claimed ITC, due by the 3B filed by 30 Nov of Y+1 (period October Y+1). When `gstr_3b_filled` becomes 1 → reclaim due. Without 2A data → D10 (from M10's pull; here: an amber note that 37A cannot be checked without GSTR-2A).
- [ ] Tests; commit.

### Task 4: Rules 42 / 43 (`rule42.py`)

- [ ] Per period: exempt turnover = books 3.1(c) taxable + 3.1(e) taxable (from M8's GSTR-3B record books, else IC GSTR 3B Report); total = 3.1(a) + (b) + (c) + (e) taxable. Common credit = ITC of bills claimed in the period with `ai_itc_common` and items not fixed assets (Rule 42); required D1 = common × exempt ÷ total. Rule 43: common bills with fixed-asset items: monthly Tm = ITC ÷ 60 for 60 months from the invoice month, Te = Tm × ratio. Booked = submitted "Reversal Of ITC" JEs with reason "As per rules 42 & 43…" in the period. V4 when required − booked beyond tolerance. Annual true-up over the FY shown in `rule42()`.
- [ ] Tests (ratios, zero exempt, Rule 43 spread); commit.

### Task 5: Booking (`book.py`), view, 17(5)

- [ ] `book_reversal`: one draft JE per call: voucher_type "Reversal Of ITC", `ineligibility_reason` per rule (42/43 → rules option, others → "Others"), posting date = last day of the period, company_gstin, credit Input accounts per head, debit `gst_reversal_account` setting (default company `default_gst_expense_account`; throw if neither), user_remark listing bills; register rows Draft linked. `book_reclaim`: "Reclaim of ITC Reversal" JE reversing the rows. Users submit the JE themselves (status moves via hooks).
- [ ] 17(5) view: per period, IC's ineligible ITC (bills with `ineligibility_reason` "Ineligible As Per Section 17(5)") books vs filed 4B(1) (from M8's parse) — shown in `reversals` as rule "17(5)" rows with state "booked" (IC books these automatically); no V code.
- [ ] Close step 6 adds "Reversals booked" counts. Tests; suite; GGIL smoke (read-only): Rule 37 candidates count for GGIL.
- [ ] Commit.
