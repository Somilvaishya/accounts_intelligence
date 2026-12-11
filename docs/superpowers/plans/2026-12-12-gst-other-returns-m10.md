# GST M10 — Job Work (ITC-04), ISD, TDS / TCS Credits, Suppliers (GSTR-2A) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Cover the remaining returns and credits: job-work goods and ITC-04, ISD distribution (GSTR-6) and receipt, GST TDS / TCS credits received, and supplier compliance from GSTR-2A.

**Architecture:** Package `accounts_intelligence/gst/other/` (`itc04.py`, `isd.py`, `tdstcs.py`, `suppliers.py`), GSTR-2A pull step, settings for TDS / TCS receivable accounts, issues J1–J3, I1–I2, T1–T2, A1–A3, D10 (areas `"jobwork"`, `"isd"`, `"tdstcs"`, `"suppliers"`).

**Spec:** `docs/superpowers/specs/2026-12-12-gst-full-compliance-design.md` §2.8, §4, §8.

## Global Constraints

Same as M6.

## Facts to build on

- ITC-04: `india_compliance.gst_india.utils.itc_04.itc_04_data.ITC04Query(filters)` (`company, company_gstin, from_date, to_date`): `get_query_table_4_se()` (Stock Entry "Send to Subcontractor"), `get_query_table_4_sr()` (Subcontracting Receipt is_return), `get_query_table_5A_se()` (Stock Entry Material Transfer is_return), `get_query_table_5A_sr()` (Subcontracting Receipt); each `.run(as_dict=True)`. Original challan in child table `doc_references` (Dynamic Link) on Stock Entry / Subcontracting Receipt. Item `is_fixed_asset` → capital goods.
- ISD: `ISD Distribution Invoice` / `ISD Recipient Invoice` (fields `company_gstin`, `party_gstin`, `purchase_invoice`, `source_items` with `total_*` and `distributed_*`, `taxes`); a company GSTIN whose address `gst_category` is "Input Service Distributor" is an ISD registration.
- TDS / TCS: GSTR-2A rows saved as `GST Inward Supply` with `classification` "TDS" / "TCS" (`gstin_deductor` / `etin`, amounts); sales through operators carry `ecommerce_gstin` on Sales Invoice.
- 2A: `india_compliance.gst_india.utils.gstr_2.download_gstr_2a(gstin, return_periods)` (needs a valid session; writes `GSTR Import Log` return_type "GSTR2a"); `GST Inward Supply` fields `is_downloaded_from_2a`, `gstr_1_filing_date`, `gstr_3b_filled`, `registration_cancel_date`, `sup_return_period`. IC `GSTIN` doctype: `status`, `cancelled_date` (verify names).

## API contract

| Method | Args | Returns |
|---|---|---|
| `api.jobwork` | `gstin` (optional) | `{"challans": [{doctype, name, gstin, job_worker, sent_on, item_code, qty_sent, qty_back, qty_open, capital_goods, limit_date, state ("open"\|"overdue"\|"closed")}], "itc04": [{period ("H1 2026-27" \| "2026-27"), movements, filed: bool, due_date}]}` |
| `api.mark_itc04_filed` | `gstin, period, filed (0/1)` POST | ok |
| `api.isd` | `gstin` (optional) | `{"distributor": [{gstin, period, received: heads, distributed: heads, difference: heads}], "recipient": [{gstin, period, in_2b: heads, booked: heads, missing: [inward names]}]}` |
| `api.tdstcs` | `gstin` (optional) | `[{gstin, period, kind ("TDS"\|"TCS"), portal: heads, books: heads, difference: heads, operators: [{etin, sales_value, credit}]}]` |
| `api.suppliers` | `gstin` (optional) | `[{supplier_gstin, supplier, bills, claimed_tax, cancelled_on, not_in_gstr1: n, gstr3b_not_filed: n, state}]` |
| Issues | — | J1–J3, I1–I2, T1–T2, A1–A3, D10 |

New `link.page`: `"jobwork"`, `"isd"`, `"tdstcs"`, `"suppliers"`.

Pinned additions (2026-12-12, for the frontend): `api.suppliers` returns `{"gstr2a_on": bool, "rows": [...]}` (rows as above; counts null when 2A is off); every `api.tdstcs` row carries `accounts_set: bool`; every `itc04` row carries `gstin`.

## Review Focus

1. Partial returns of a challan over several receipts; returns referencing a challan of another GSTIN.
2. Capital goods 3-year vs inputs 1-year limit, counted from the challan date.
3. A company with no ISD registration / no e-commerce sales / no job work: the page says not applicable; no issues.
4. 2A download off: suppliers page states its data source (2B / IMS only) and A2 / A3 / 37A show as unknown, not fine.
5. Supplier GSTIN cancelled after the invoice date → no A1.

---

### Task 1: GSTR-2A pull and D10

- [ ] Setting `gst_download_2a` (Check, default 0). Pull step "gstr2a" for due periods from the start (2A for a month is complete after the 11th/13th of the next month; refresh open ones daily) with `download_gstr_2a` mocked in tests. D10 per GSTIN × due period without a GSTR2a import log, only when the setting is on; when off, one amber data item per GSTIN "GSTR-2A checks off". Commit.

### Task 2: Suppliers (A1–A3)

- [ ] A1 red: bills (any status except Not claimable) whose supplier GSTIN's `registration_cancel_date` (2A) or IC GSTIN `cancelled_date` ≤ the invoice date. A2 amber: PI with supplier GSTIN, not RCM, invoice date older than two months, no inward row from 2A or 2B. A3 amber: inward rows with `gstr_3b_filled = 0` whose supplier period's GSTR-3B is due (20th next month). `api.suppliers` aggregates per supplier GSTIN. Tests; commit.

### Task 3: TDS / TCS credits (T1, T2)

- [ ] Settings table `gst_tds_tcs_accounts` (child doctype `Accounts Intelligence GST TDS TCS Account`: `kind` TDS/TCS, `account`). T1 per GSTIN × period: portal credit (2A TDS/TCS rows) vs books debit to the kind's accounts in the period (GL by `company_gstin`), per head, red beyond tolerance (and when accounts are not set but credits exist → setup item). T2 amber: Sales Invoices with `ecommerce_gstin` in period P and no TCS row from that operator (`etin`) for P by the end of P+2. Tests; commit.

### Task 4: ISD (I1, I2)

- [ ] Distributor side for ISD GSTINs: received = ITC of Purchase Invoices on the ISD GSTIN per period; distributed = ISD Distribution Invoices' distributed amounts per period; I1 red when received − distributed beyond tolerance after the period ends. Recipient side: inward rows classification "ISD" in 2B with no linked ISD Recipient Invoice → I2 red. Tests; commit.

### Task 5: Job work (J1–J3)

- [ ] Challans from `get_query_table_4_se` / `_4_sr`; returns from `_5A_se` / `_5A_sr` matched through `doc_references` (and item code); qty open per challan item; limit = challan date + 1 year (inputs) or + 3 years (capital goods); J1 / J2 red when open past the limit (deemed supply on the challan date — message says so), amber within 30 days of it. J3: ITC-04 periods (half-yearly when AATO band above ₹5 Cr, else annual; due 25 Oct / 25 Apr) with movements and not marked filed (GST Return record return_type "ITC-04" — add the option) past due → red. Tests; commit.

### Task 6: Close steps, suite, GGIL

- [ ] Close step 4 adds suppliers' A1 counts; a new step after 6 "Other returns" lists J/I/T counts when the company has them. Full suite; GGIL smoke (read-only); commit.
