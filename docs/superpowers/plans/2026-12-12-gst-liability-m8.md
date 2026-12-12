# GST M8 — GSTR-3B Every Table, RCM, Interest, Late Fee, Credit Ledger, JE Block — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Tie every table of each filed GSTR-3B to the books (not only Table 4), check RCM, interest and late fee, rebuild the electronic credit ledger, and stop GST journal entries from changing a locked period.

**Architecture:** New package `accounts_intelligence/gst/liability/` (`retsum.py` parser, `gstr3b.py` tables, `interest.py`, `ledger.py`, `block.py`), results in the `Accounts Intelligence GST Return` record (return_type "GSTR-3B", created in M7), issues L1–L6 and S3 registered in `gst/issues.py`, close step 7 enriched ("figures to file") and step 8 covering every table.

**Spec:** `docs/superpowers/specs/2026-12-12-gst-full-compliance-design.md` §2.6, §4 (L1–L6, S3), §5 (JE block), §9 (law).

## Global Constraints

Same as M6. Plus: amounts in GSTN JSON use keys `txval, iamt, camt, samt, csamt`; ours `taxable, igst, cgst, sgst, cess`.

## Facts to build on

- Raw filed GSTR-3B is stored by round 1 in `Accounts Intelligence GST Period.filed_json` (Code) — the RETSUM response as received (or the hand-entered Table 4 in GSTN shape). `tieout.parse_filed` reads Table 4 only.
- Books 3B from India Compliance: `d = frappe.new_doc("GSTR 3B Report"); d.update(company=..., company_gstin=..., month_or_quarter=<English month name>, year=<str>, filter_by="Posting Date"); d.get_data(); d.report_dict` → `sup_details.{osup_det, osup_zero, osup_nil_exmp, isup_rev, osup_nongst}`, `eco_dtls`, `inter_sup.{unreg_details, comp_details, uin_details}` (lists `{pos, txval, iamt}`), `inward_sup.isup_details` (`[{ty, inter, intra}]`). Check how the doctype treats quarterly (`month_or_quarter` may accept "April-June"); use what IC's form passes for a quarterly GSTIN.
- RETSUM 5.1 / 6.1 keys are not in IC's repo. Expected (GSTN API): `intr_ltfee.{intr_details, ltfee_details}` (heads `iamt camt samt csamt`), `tx_pmt` with liability per `trans_typ` (30002 other than reverse charge, 30003 reverse charge) and paid-in-cash rows (`ipd cpd spd cspd`, interest `i_intrpd c_intrpd s_intrpd cs_intrpd`, late fee `c_lfeepd s_lfeepd`) and paid-by-ITC rows (`i_pdi i_pdc i_pds c_pdi c_pdc s_pdi s_pds cs_pdcs`). The parser looks for these keys at any depth; a table it cannot find is `None` (Unreadable), never zero.
- GST accounts: `india_compliance.gst_india.utils.get_gst_accounts_by_type(company, "Input" | "Output" | "Purchase Reverse Charge" | "Sales Reverse Charge", throw=False)` → `{cgst_account, sgst_account, igst_account, cess_account, cess_non_advol_account}`; `get_all_gst_accounts(company)`. GL Entry carries `company_gstin` (IC); Journal Entry has `company_gstin` (IC custom field — verify).
- IC Turnover Record doctype may hold AATO; else AI setting `gst_aato_band` (Select: "Up to 1.5 Cr", "1.5 Cr to 5 Cr", "5 Cr to 10 Cr", "Above 10 Cr").

## API contract (frontend builds against this)

| Method | Args | Returns |
|---|---|---|
| `api.gstr3b_periods` | `gstin` (optional) | `[{gstin, state, period, filed: bool, filing_date, due_date, days_late, status ("Ties"\|"Differs"\|"Awaiting filed data"\|"Partly unreadable"\|"Not filed"), tables: {"3.1a": t, "3.1b": t, "3.1c": t, "3.1d": t, "3.1e": t, "3.1.1": t, "3.2": t, "4C": t, "5": t, "5.1": t, "6.1": t}, interest: {due, paid, state}, late_fee: {due, paid, state}}]` where t = `{books: heads+taxable \| null, filed: heads+taxable \| null, difference: heads \| null, state ("ties"\|"differs"\|"unreadable"\|"na")}` |
| `api.gstr3b_prepare` | `gstin, period` | `{"3.1": {...books rows}, "3.1.1", "3.2", "4": round-1 Table 4 from the register, "5", "6.1": {"liability": heads, "itc_available": heads, "suggested_itc_use": heads, "cash": heads}}` — figures to file for an open period |
| `api.credit_ledger` | `gstin` | `{"opening": heads, "rows": [{period, itc_in: heads, itc_used: heads, closing: heads, books_input: heads, difference: heads, state}], "setoff_in_books": bool}` |
| `api.set_ledger_opening` | `gstin, values (JSON heads)` POST | `{"ok": true}` |
| `api.set_due_date` | `gstin, return_type, period, due_date` POST | override for notified extensions |
| `api.set_filed_tables` | `gstin, period, tables (JSON: 5.1 / 6.1 by hand)` POST | the period row |
| Issues | — | L1–L6, S3 with `area "liability"` |
| `close_steps` | — | step 7 "GSTR-3B" (open period: figures ready from `gstr3b_prepare`; filed: done), step 8 "Tie-out" now states every table |

New `link.page`: `"gstr3b"`, `"ledger"`.

Exact shapes (pinned 2026-12-12 for the frontend):
- heads = `{igst, cgst, sgst, cess}` (numbers); heads+taxable adds `taxable`.
- `interest` and `late_fee` = `{"due": heads | null, "paid": heads | null, "state": "ok" | "short" | "cannot compute" | "na", "why": str | null}` (`na` = not late; `cannot compute` names the missing input in `why`).
- table `state` words exactly: `"ties"`, `"differs"`, `"unreadable"`, `"na"`.
- `gstr3b_prepare` = `{"gstin", "period", "3.1": {"a": heads+taxable, "b": …, "c": {"taxable"}, "d": heads+taxable, "e": {"taxable"}}, "3.1.1": {"i": heads+taxable, "ii": heads+taxable}, "3.2": {"unreg": [{pos, taxable, igst}], "comp": […], "uin": […]}, "4": {"A": {"IMPG": heads, "IMPS", "ISRC", "ISD", "OTH"}, "B": {"RUL": heads, "OTH": heads}, "C": heads, "D": {"RUL": heads, "OTH": heads}}, "5": {"gst": {"inter", "intra"}, "nongst": {"inter", "intra"}}, "6.1": {"liability": {"other": heads, "rcm": heads}, "itc_available": heads, "itc_use": {"igst": heads, "cgst": heads, "sgst": heads, "cess": heads}, "cash": {"other": heads, "rcm": heads}}, "notes": [str]}` — `itc_use[credit_head]` = amounts of that credit used against each liability head.

## Review Focus

1. A RETSUM with Table 4 but no 6.1 → status "Partly unreadable", 6.1 table `unreadable`, D3 for 6.1 only; interest shows "cannot be computed (6.1 not available)", never ₹0.
2. Quarterly filer: due date 22nd / 24th by state; books for the quarter; ledger rows per quarter.
3. Nil return late fee ₹20/day, cap ₹500; non-nil cap by AATO band; a missing band → setup item, not a guess.
4. A JE with no company GSTIN in a multi-GSTIN company touching GST accounts in a month locked for any of its GSTINs → refused with "set the Company GSTIN".
5. Reopened period: JE block lifts; re-tie locks again.

---

### Task 1: RETSUM parser (`gst/liability/retsum.py`)

- [ ] `parse(raw) -> dict`: `{"3.1a","3.1b","3.1c","3.1d","3.1e": heads+taxable | None, "3.1.1": {...} | None, "3.2": {"unreg","comp","uin": [{pos, taxable, igst}]} | None, "4": tieout.parse_filed(raw) | None, "5": {"gst": {inter, intra}, "nongst": {inter, intra}} | None, "5.1": {"interest": heads, "late_fee": heads} | None, "6.1": {"liability": {"other": heads, "rcm": heads}, "cash": {"tax": heads, "interest": heads, "late_fee": heads}, "itc": {"igst": heads_used_for, "cgst": ..., "sgst": ..., "cess": ...}} | None}`. Any-depth search like `tieout._find_itc`; wrong types → None for that table only.
- [ ] Tests from fixture JSON files under `tests/fixtures/gstr3b/` that you write from the GSTN shapes above: a full one, one without 5.1/6.1, one with an unexpected type in 3.2.
- [ ] Commit `feat(gst): read every table of a filed GSTR-3B`.

### Task 2: Books vs filed for every table (`gst/liability/gstr3b.py`)

- [ ] `compute(gstin, period)`: books from IC's GSTR 3B Report (Posting Date); Table 4C from round 1 (`tieout.books`); filed from `retsum.parse(GST Period.filed_json)`; per table state; store in `GST Return` ("GSTR-3B"); due date (`due.py`: monthly 20th; QRMP 22nd for state codes 22, 23, 24, 25, 26, 27, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38 → check the exact category X list in CBIC notification 76/2020 and put the list in code with that citation; 24th for the rest) with override.
- [ ] Recompute when round 1 stores filed data (`tieout.store_filed` hook point) and daily for open/recent periods; mark stale on Sales Invoice / Purchase Invoice (RCM) / GST JE submit-cancel in the period.
- [ ] Issues: L1 per table that differs (filed periods only; red, section earlier/current); S3 GSTR-1 filed tax (M7 record) ≠ 3.1(a)+(b) filed tax per head (when both available).
- [ ] Tests: identical books/filed → Ties; 3.1(a) IGST off by 100 → L1; S3 fires when the GSTR-1 record's filed tax differs.
- [ ] Commit `feat(gst): every GSTR-3B table against the books`.

### Task 3: RCM (`L2`)

- [ ] Per GSTIN, cumulative from the start period: Σ filed 4A(3) ISRC ≤ Σ filed 3.1(d) (per head, tolerance); the first period it breaks → L2 red with both sums.
- [ ] Also per period, books: register RCM claims in P whose bills' 3.1(d) period (posting period) is after P → L2 (cannot happen through the register; guard anyway for opening data).
- [ ] Tests; commit `feat(gst): RCM credit never ahead of RCM tax paid`.

### Task 4: Interest and late fee (`gst/liability/interest.py`)

- [ ] `days_late = max(0, filing_date − due_date)`; interest due per head = cash tax paid (6.1 cash tax) × 18% × days_late / 365, `flt(..., 2)`; late fee per day ₹25 CGST + ₹25 SGST (₹10 + ₹10 when nil: every 3.1 and 4 figure zero), capped by AATO band (nil ₹250+₹250; ≤1.5 Cr ₹1,000+₹1,000; ≤5 Cr ₹2,500+₹2,500; above ₹5,000+₹5,000). Compare with paid (6.1 cash interest / late fee, else 5.1): L3 when interest due − paid > tolerance; L4 likewise. When 6.1 unreadable → state "cannot compute", D3-part item, no L3. Missing AATO band → setup item D11 (add to spec table as data).
- [ ] GSTR-1 late fee (from M7 record's filing date vs due date) reported in the period's `late_fee` with source "GSTR-1"; it is levied in the next GSTR-3B — note only, not L4.
- [ ] Tests for each branch; commit `feat(gst): interest and late fee due against paid`.

### Task 5: Credit ledger (`gst/liability/ledger.py`)

- [ ] Opening per GSTIN (settings child table or GSTIN Status fields `ledger_opening` JSON); per filed period: in = filed 4C, used = 6.1 ITC rows summed per credit head, closing = previous + in − used. Books input = GL balance of Input accounts filtered by `company_gstin` at period end (sum debit − credit). `setoff_in_books` = any submitted JE in the GSTIN's periods debiting an Output account and crediting an Input account. L5 per period where closing ≠ books input (red when setoff_in_books, else one amber per GSTIN "Books do not record the GST set-off; the credit ledger cannot be compared"). L6: Output account balance at period end ≠ 0 after a set-off JE exists in the period.
- [ ] Tests; commit `feat(gst): electronic credit ledger rebuilt from filed returns`.

### Task 6: GST journal entry block (`gst/liability/block.py`)

- [ ] Journal Entry `before_submit` and `before_cancel`: when any row's account is in `get_all_gst_accounts(company)` and the JE's posting period (return period per GSTIN) is locked (GST Period `locked`) for its `company_gstin` — or, when the JE has no company GSTIN, for any company GSTIN — refuse with the period, GSTIN and fix ("reopen the period first" / "set the Company GSTIN"). Log refusals.
- [ ] Tests: refused in a locked period, allowed in a Gap / Reopened / open period, control off allowed; no-GSTIN case.
- [ ] Commit `feat(gst): GST journal entries cannot change a locked GSTR-3B period`.

### Task 7: Figures to file, close steps, suite, GGIL

- [ ] `gstr3b_prepare(gstin, period)` (contract): books 3.1 / 3.1.1 / 3.2 / 5 from IC, Table 4 from the register (round-1 `views.table4`), 6.1 liability = 3.1 tax (other) and 3.1(d) (RCM, cash only), suggested ITC use by the statutory order (IGST credit first against IGST, then CGST, then SGST; CGST credit against CGST then IGST; SGST credit against SGST then IGST; cess against cess) with cash = remainder.
- [ ] Close step 7 and 8 updates; API wrappers; full suite; GGIL smoke: compute GSTR-3B for GGIL's three GSTINs for one filed period; check 3.1 books equals IC's own GSTR 3B Report for the same filters.
- [ ] Commit.
