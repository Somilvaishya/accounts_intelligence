# GST line-by-line audit — every return, statement and ledger (13-12-2026)

> Status on 2026-12-20, with the online research and the next phase: `2026-12-20-gst-phase0-research.md`.

Read-only audit of the GST tool against the law and the GSTN formats. Sources: the code, the round 2–6 plans, `2026-12-13-gst-tdstcs-back-table14.md`, the round-2 rulings, the reviewer's "erp16 GST Status Check 13-12-2026" (B1–B5, R1–R10), India Compliance (IC) v16.10.1 and `origin/version-16` (16.12.0), and the GGIL copy (`_ggil_local`, read-only SELECTs).

Path prefixes: `gst/` = `apps/accounts_intelligence/accounts_intelligence/gst/`; `IC/` = `apps/india_compliance/india_compliance/gst_india/`. IC's GSTN API surface is the same in 16.10.1 and 16.12.0: `IC/api_classes/taxpayer_returns.py` is byte-identical in both.

Status key:
- **COMPARED**: books against portal, line by line or document by document.
- **TOTAL ONLY**: only a table or period total is compared, or the line is compared only inside a larger total.
- **NOT COMPARED**: both sides could be had, but no comparison is made.
- **PDNA** (portal data not available): IC has no API for the data, or does not fetch it.
- **BUG**: built, but the result is wrong.

## 0. Headline

1. **6.1 of every filed GSTR-3B is misread in two ways.**
   - The tax payable reads as nil (reviewer B1). The root cause is not confirmed: no real filed JSON is held locally.
   - The credit-used keys are mapped the wrong way round (B2, root cause confirmed below).
   - Eight checks consume 6.1 and inherit both errors: L1 6.1, the 6.1 statement, Rule 86B (L7, which passes silently), the late-fee nil test, the rebuilt credit ledger (L5), GSTR-9 Table 9, Y1 "4N–9" and Y1 "9 unpaid".
2. **GSTR-1 Table 14 as filed is never downloaded.** IC skips SUPECO for filed returns. Every period with e-commerce sales gets a false 14(a)/(b) "differs", a false S1 "Missing in GSTR-1" per operator and a false red T3.
3. **17(5) reversals are booked to 4(B)(2).** On the portal, 4(B)(2) feeds the ECRS (reclaimable balance), so permanently blocked credit shows as reclaimable. Circular 170/02/2022 puts 17(5) (and Rules 38/42/43) in 4(B)(1).
4. **The books side of the credit ledger (L5) and of GSTR-9C 12A reads only IC's company-wide "Input" accounts.** The owner moves claimed ITC into "Electronic Credit Ledger-…-<state>" and "Unclaimed…" accounts, which these checks cannot see. GGIL's year-end transfer (₹48.7 lakh for Haryana alone) would show as a false gap.
5. **IC downloads no portal ledger at all** (cash, credit, liability, negative liability). It has no GSTR-6/6A, GSTR-9 or GSTR-1A download either.
   - IC's `GSTR3bAPI` does hold uncalled methods for the auto-populated 3B (AUTOLIAB), system interest (RETINT), ECRS closing (CLOSINGBAL) and the RCM statement closing (RCMCLOSINGBAL).
   - We already call one method of that class: `gst/pull.py:_fetch_filed` uses `get_data`, which is RETSUM.

## 1. Coverage matrix

### 1.1 What IC can fetch from GSTN (both versions)

| Data | IC call | Stored in | Notes |
|---|---|---|---|
| GSTR-1 filed / unfiled | `IC/utils/gstr_1/gstr_1_download.py:download_gstr1_json_data` (GSTR1API RETSUM + sections) | `GST Return Log` attachments `filed`, `unfiled`, `authenticated_summary` | For a **filed** return, `get_sections_to_download` (:127) maps only B2B, B2CL, B2CS, CDNR, CDNUR, EXP, NIL, AT, TXPD, HSN, DOC_ISSUE. SUPECO (Table 14) is not fetched. No amendment section (B2BA, CDNRA, B2CSA, EXPA, ATA, TXPA, SUPECOMA) is fetched: amendments exist only as RETSUM nets. There is no GSTR-1A anywhere. |
| GSTR-2A | `IC/utils/gstr_2/__init__.py:download_gstr_2a`, `GSTR_2A_ACTIONS` (:28) | `GST Inward Supply` (`is_downloaded_from_2a`), raw in `GST Return Log.raw_gov_data` | B2B, B2BA, CDN, CDNA, ISD, IMPG, IMPGSEZ, ECOM, ECOMA, TDS, TCS. ISDA, TDSA and TCSA are not fetched. |
| GSTR-2B | `download_gstr_2b`, `save_gstr_2b` (:299) | `GST Inward Supply` (`is_downloaded_from_2b`, `itc_availability`, `reason_itc_unavailability`) | `docdata` is parsed. `docRejdata` is used only to delete rows (`IC/utils/gstr_2/gstr_2b.py:handle_missing_transactions` :31). `itcrev`, `itcsumm` and `cpsumm` are not parsed: they survive only in `raw_gov_data`, and 16.12's `GST Return Export` shows them. |
| IMS | `IMSAPI` (:337–394) | `GST Inward Supply` (`ims_action`, `itc_reduction_required`, `declared_*`) | B2B, B2BA, CN, CNA, DN, DNA. |
| Filing status | `PublicAPI.get_returns_info` RETTRACK | `GST Return Log` status / ARN / date | |
| GSTR-3B | `GSTR3bAPI` (:187) | IC stores nothing for it | IC itself never calls this class. **We** call `get_data` (RETSUM) in `gst/pull.py:_fetch_filed` and store the result in `Accounts Intelligence GST Period.filed_json`. AUTOLIAB (:244), RETINT (:262), CLOSINGBAL / ECRS (:287), RCMCLOSINGBAL (:295), OPENINGBAL (:303) and RCMOPNBAL (:311) exist and are uncalled. Whether IC's GSP passes these actions through is to be confirmed with one live call. |
| Ledgers, negative liability, GSTR-6/6A, GSTR-7/8 returns, GSTR-9/9C/8A, ITC-04, notices | none | — | Not found in either version. |

### 1.2 GSTR-1

Books for every row are IC's `GSTR1BooksData` (`gst/sales/gstr1.py:books_data`). The portal side is IC's filed download (`GST Return Log` "filed"). It is compared only when the "Download GSTR-1 filed data" setting is on; on erp16 it is off (reviewer G2), so every row is "not known" today.

| Table | Where compared (`gst/…`) | How | Status |
|---|---|---|---|
| 4A B2B regular (inter / intra) | `sales/tables.py:compare` (4A-inter/intra); `sales/gstr1.py:reconcile` (IC `ReconcileGSTR1`) → `_s1` S1; `compare.py:sales_rows` grid | Totals per split plus each document (fields that differ) | COMPARED |
| 4B B2B reverse charge | same | same | COMPARED |
| 5 B2C large | same | per document | COMPARED |
| 6A exports with / without tax | same (6A-wp/wop) | per document; shipping-bill fields only as far as IC's reconcile compares them | COMPARED |
| 6B SEZ with / without tax | same | per document | COMPARED |
| 6C deemed exports | same | per document | COMPARED |
| 7 B2C others (inter / intra) | `tables.py` + IC reconcile summary rows (POS × rate) → S1 | per POS and rate row | COMPARED |
| 8 nil / exempt / non-GST (8A–8D) | `tables.py` (8A–8D); IC reconcile → S1 | `tables.figures` compares only `total_taxable_value`, which sums nil, exempt and non-GST. The separate columns are compared only through IC reconcile rows. | COMPARED (columns via S1 only) |
| 9A amendments B2B / B2CL / EXP | `sales/gstr1.py:totals` (RETSUM "Net Liability from Amendments", kept apart); `recon.py:gstr1_3b` "amendments" line; `annual/gstr9.py:amendment_parts` (4K/4L, 5J/5K, 10/11) | net per section from RETSUM | TOTAL ONLY (no amendment document is downloaded) |
| 9B CDNR / CDNUR | `tables.py` (9B-r/ur); S1 | per note | COMPARED |
| 9C amended notes | as 9A | net | TOTAL ONLY |
| 10 B2C others amendments | as 9A | net | TOTAL ONLY |
| 11A(1) / 11B(1) advances received / adjusted | `tables.py` (11A, 11B); S1 rows per POS / rate | totals plus rows; no inter / intra split | COMPARED |
| 11A(2) / 11B(2) amendments | as 9A | net | TOTAL ONLY |
| 12 HSN, B2B and B2C parts | IC reconcile on `HSN Summary - B2B` / `- B2C` → `sales/hsn.py:_h3` H3. H1 (missing or short code) and H2 (not in the master) check the books only. | per HSN × UQC × rate row | COMPARED |
| 13 documents issued | IC reconcile `Document Issued` → S1 | per series row | COMPARED |
| 14(a) u/s 52 / 14(b) u/s 9(5) | `tables.py` (14-52, 14-9-5, per-operator `operators`); `other/tdstcs.py` T3 | The filed side is always empty: IC never downloads SUPECO for a filed return. The filed RETSUM does carry SUPECOM_14A/14B totals (`IC/utils/gstr_1/gstr_1_json_map.py`:1731), but they are unused. | **BUG** (false "differs", false S1, false red T3) |
| 14A amendments | — | — | PDNA |
| 15 / 15A (ECO's own 9(5) supplies) | — | Not applicable: K.G. Overseas is not an e-commerce operator | NOT COMPARED (n/a) |
| Return totals | `sales/gstr1.py:compute` (status Differs / Ties) | per head, IC "Total Liability" rule | COMPARED |
| GSTR-1A | — | Since the 2025 hard-lock (confirm dates) 3B liability follows GSTR-1 + 1A, but IC has no GSTR-1A at all | PDNA |
| E-invoice auto-population | `sales/einvoice.py` E1–E5 (IC IRN fields); `compare.py` `missing_irn` | Status fields only. `GSTR1API.get_einvoice_data` (:143) is never called. | NOT COMPARED |

### 1.3 GSTR-2B (incl. IMS-driven parts)

Books for every row are Purchase Invoices and Bills of Entry with the claim register (`gst/bills.py`, `register.py`). The portal side is `GST Inward Supply` rows from 2B and IMS.

| Section | Where compared | How | Status |
|---|---|---|---|
| B2B | `compare.py` purchases grid (`_purchase_row`: matched / mismatch / probable / missing_in_2b / missing_in_books / period_mismatch); `red.py` R1–R12; `recon.py:two_b_books`, `three_b_two_b`; `annual/gstr9.py:gstr2b_side` (8A) | per document, per head | COMPARED |
| B2BA | grid `amended`; `recon` "amendment" line; 8A as amended less original | per document | COMPARED |
| CDNR / CDNRA | as B2B. R11 checks a credit note's declared ITC reduction (`itc_reduction_required`, `declared_*`); `law.py` B2 flags pending supplier credit notes. | per note | COMPARED |
| ECO (ECOM / ECOMA) | grid (all classes, `compare.py:supplier_documents`); 8A (`CLASSES_8A`) | per document; not auto-linked (`autopilot.py:LINK_CLASSES` excludes it) | COMPARED |
| ISD / ISDA | `other/isd.py:recipient` I2 (document against a submitted ISD Recipient Invoice) | per document; no 4A(4) total | COMPARED (documents only) |
| IMPG / IMPGSEZ | grid against Bills of Entry (`ims.py:IMPORT_CLASSES`) | per Bill of Entry; 2B import total against 4A(1) is not compared | COMPARED (documents only) |
| ITC not available (`itc_availability` No, with reason) | R10; left out of 8A and of the `recon` start ("doc_not_counted") | per document | COMPARED |
| ITC reversal section (`itcrev`) | — | IC does not parse it; it is in `raw_gov_data` only | NOT COMPARED |
| 2B summary (`itcsumm`, `cpsumm`) | — | The sum of documents is never checked against GSTN's summary or against the auto-populated 4A | NOT COMPARED |
| Rejected (IMS) | IC deletes the row on `docRejdata`; the IMS row keeps `Rejected` → grid `ims_rejected`, R1 | per document, through IMS | COMPARED (via IMS) |
| IMS pending / no action (kept out of 2B) | R2, R8, B2; `compare.py:to_decide`; `ims.py` decide / upload | per document | COMPARED |
| 2B regeneration after IMS | `pull.py:regenerate_2b` (GEN2B) | process, not a line | — |

### 1.4 GSTR-2A

Only when "Download GSTR-2A" is on, which it is not on erp16 (reviewer G4).

| Section | Where compared | How | Status |
|---|---|---|---|
| B2B / B2BA / CDN / CDNA | `compare.py:purchase_2a_rows` ("2a_only"); `other/suppliers.py` A1 cancelled GSTIN, A2 bill not in supplier's GSTR-1, A3 supplier's 3B not filed; `reversal/rule37a.py` V3 (`gstr_3b_filled`) | per document and per supplier period | COMPARED |
| ISD | 2A list only; I2 reads 2B | listed | TOTAL ONLY (list) |
| ISDA | — | Not fetched by IC's API (only from an uploaded JSON) | PDNA |
| IMPG / IMPGSEZ / ECOM / ECOMA | 2A list | listed | COMPARED (list) |
| TDS (GSTR-7 credit) | `other/tdstcs.py` T1 (2A against `gst_tds_tcs_accounts` debits) | per head if every account names its head, else total | COMPARED (needs accounts set, D13) |
| TCS (GSTR-8 credit) | T1, T2 (ECO sales with no TCS), T3 (operator's net value against Table 14(a)) | per operator | COMPARED; T3 **BUG** (see 14(a)) |
| TDSA / TCSA | — | Not fetched | PDNA |

### 1.5 GSTR-3B

Books: IC `GSTR 3B Report` by posting date (`gst/liability/gstr3b.py:ic_report`, `books`) and the claim register's Table 4 (`gst/tieout.py:books`).
Filed: RETSUM via `pull.py:_fetch_filed`, parsed by `gst/liability/retsum.py:parse`.

| Line | Where compared | How | Status |
|---|---|---|---|
| 3.1(a) | `gstr3b.py:work_out` / `compare` → L1 (`_l1`); `recon.py:gstr1_3b`; S3 (`gstr3b.py:_s3`) | table total (taxable + 4 heads); drill to documents (`breakup.py:table_rows`) | COMPARED |
| 3.1(b) | same | same | COMPARED |
| 3.1(c) | same | taxable value | COMPARED |
| 3.1(d) | L1; L2 (`liability/rcm.py:_filed`: cumulative 4A(2)+4A(3) ≤ 3.1(d)); `recon.py:rcm_cash` | total; cumulative | COMPARED |
| 3.1(e) | L1 | taxable value | COMPARED |
| 3.1.1(i) / (ii) | L1 (`_lines` "3.1.1") | each line | COMPARED. Delhi Oct is unreadable (B4): `retsum._section` returns None, never zero, when a section is absent. |
| 3.2 by place of supply | L1, per category × POS (`_lines` "3.2") | line by line against books | COMPARED. Not compared with GSTR-1, although the portal fills 3.2 from GSTR-1 (non-editable from 2025, confirm date). |
| 4A(1) import of goods | inside 4C only (`tieout.check` R13); 2B IMPG documents in the grid | row parsed (`tieout.parse_filed`), not judged | TOTAL ONLY |
| 4A(2) import of services | 4C; L2 | | TOTAL ONLY |
| 4A(3) inward RCM | 4C; L2 | | TOTAL ONLY |
| 4A(4) ISD | 4C | | TOTAL ONLY |
| 4A(5) all other ITC | `recon.py:three_b_two_b` (2B → filed 4A(5), walk by document); R-codes | line by line | COMPARED. Delhi Oct leaves −14,560.90 unexplained (B3). |
| 4B(1) rules 38/42/43, s.17(5) | 4C only; booked rows come from JE `ineligibility_reason` "As per rules…" (`tieout.books`) | 17(5) reversals are booked "Others", so they land in 4B(2) (`reversal/book.py`:253) | TOTAL ONLY + **BUG** |
| 4B(2) others | `recon.py:_reversal_lines` (filed against booked, both ways, Circular 170) | per head | COMPARED |
| 4C net ITC | `tieout.check` → R13, lock; drift R14 | per head | COMPARED |
| 4D(1) reclaimed | books are the reclaims (`gstr3b.prepare`); filed `4D` RUL is parsed | not judged; not checked against the ECRS balance (CLOSINGBAL not fetched) | NOT COMPARED |
| 4D(2) 16(4) / POS-ineligible | books: IC report `itc_inelg` OTH (`gstr3b.books` "4D"); filed is parsed | not judged | NOT COMPARED |
| 5 exempt / nil / non-GST inward | L1 (GST / non-GST × inter / intra) | per line | COMPARED (B4: unreadable on Delhi Oct) |
| 5.1 interest, late fee | `liability/interest.py` L3 / L4 (worked out due against paid; `settlement` across returns) | per head | COMPARED. The late fee's "nil return" test reads 6.1 payable, so it inherits B1. |
| 6.1 tax payable (other than RC / RC) | L1 "6.1": books 3.1(a)+(b) and 3.1(d) (`gstr3b.liability`) against `retsum._61` `tx_py` | per head | **BUG B1** (payable read as nil on a real return) |
| 6.1 paid through ITC (credit head × liability head) | `recon.py:liability`; `liability/ledger.py:_rows` (:228 used per credit head); `annual/gstr9.py:_itc_paid` | not compared with the books' set-off JE | **BUG B2** (below) + NOT COMPARED with books |
| 6.1 paid in cash (tax / interest / fee) | `recon.py:liability`, `rcm_cash`; `law.py` L7; interest | against the return's own figures; not against the cash ledger or bank | TOTAL ONLY |
| 6.1 negative-liability adjustment / net payable | — | not parsed | NOT COMPARED |
| Auto-populated (system) 3B against filed | — | `GSTR3bAPI.get_itc_liab_data` AUTOLIAB exists and is uncalled | NOT COMPARED (data reachable) |
| System interest (RETINT) | — | uncalled | NOT COMPARED |

**B2 root cause (confirmed from code plus the reviewer's figures).** `gst/liability/retsum.py:41` `CREDIT_USED` reads `c_pdi` as "CGST credit paid IGST" and `i_pdc` as "IGST credit paid CGST".

GSTN names these keys `<liability>_pd<credit>`. So `c_pdi` = CGST paid with IGST credit, and `i_pdc` = IGST paid with CGST credit; the same holds for `s_pdi` / `i_pds`.

Evidence, Delhi Oct: the app shows "paid with CGST credit: IGST 4,24,639 + CGST 4,81,774". The truth is IGST credit paid CGST 4,24,639. That fits `c_pdi` = 4,24,639 under GSTN's naming.

The inversion feeds three places: the 6.1 statement, the rebuilt credit ledger's "used" per head (so L5 is false), and GSTR-9 Table 9 "paid through ITC" by head (so Y1 "9 unpaid" is false).

**B1 (unconfirmed).** `_61` finds `tx_py` rows but reads zero heads. Copy one real `filed_json` (Delhi 102026) from erp16 into `tests/fixtures/gstr3b/`, then read its key names. Real 6.1 also carries the negative-liability adjustment and net payable, which the parser ignores.

### 1.6 GSTR-9 (`gst/annual/gstr9.py` LAYOUT; checks `annual/year.py:judge`)

The portal's auto-drafted GSTR-9 and Table 8A have no IC API, so the portal side of **every** line is **PDNA**. The app builds each line from the returns and books, then cross-checks.

| Line | Built from | Internal check |
|---|---|---|
| 4A B2C | filed GSTR-1 B2CL + B2CS, net of notes (`outward`) | — |
| 4B B2B | filed GSTR-1 B2B | — |
| 4C exports with tax, 4D SEZ with tax, 4E deemed exports | filed GSTR-1 | — |
| 4F advances (received − adjusted) | filed GSTR-1 AT / TXP | — |
| 4G inward RCM | filed 3B 3.1(d) | — |
| 4I credit notes, 4J debit notes | filed GSTR-1 CDN (with tax) | — |
| 4K / 4L amendments + / − | RETSUM nets (`amendment_parts`) | — |
| 4H, 4M, 4N | computed | Y1 "4N–9": 4N against Table 9 payable (B1 makes it false) |
| 5A–5F | filed GSTR-1 (exports / SEZ without tax, RCM outward, exempt, nil, non-GST) | — |
| 5H–5K | GSTR-1 notes / RETSUM nets | — |
| 5G, 5L, 5M, 5N | computed | feeds 9C 5Q, Y2 5R |
| 6A | sum of filed 3B 4A | — |
| 6A1 / 6A2 | register: bills of the previous year claimed this year (Notification 13/2025) | — |
| 6B (inputs / capital / services) | register by item class | — |
| 6C / 6D RCM from unregistered / registered | register | — |
| 6E import of goods, 6F import of services, 6G ISD | register rows IMPG / IMPS / ISD | — |
| 6H reclaimed | filed 3B 4D(1) | — |
| 6I, 6J | computed | Y1 6J |
| 6K–6M TRAN / other | typed by hand | — |
| 6N, 6O | computed | — |
| 7A Rule 37, 7C Rule 42, 7D Rule 43 | reversal register | — |
| 7B Rule 39, 7F / 7G TRAN | typed by hand | — |
| 7E s.17(5) | items blocked on the year's bills | Excludes 17(5) reversal JEs, which `book.py` labels "Others"; those land in 7H |
| 7H other (37A included) | other reversal JEs | — |
| 7I, 7J | computed | 7J feeds 9C 12E |
| 8A ITC as per 2B | `gstr2b_side` (B2B / B2BA / CDNR / CDNRA / ECOM / ECOMA, not RCM, ITC available) | not checked against the portal's 8A (PDNA) |
| 8B, 8D | computed | Y1 8D (8D < 0) |
| 8C availed in next year to October; 8C-lapsed | register | — |
| 8E / 8F | typed by hand | — |
| 8G IGST on imports | Bills of Entry in the books (not 2B IMPG) | — |
| 8H, 8I, 8J, 8K | computed | — |
| 9 tax payable / paid cash / paid ITC | filed 3B 6.1 | Y1 "9 unpaid"; **B1 / B2 make it false** |
| 9 interest / late fee payable and paid | 5.1 / 6.1 | — |
| 9 penalty / others rows | not built | — |
| 10 / 11 next-year increases / decreases | next year's GSTR-1 nets + notes in the books | — |
| 12 next-year reversals | reversal register | — |
| 13 next-year ITC (= 8C) | computed | — |
| 14 differential tax payable / paid | computed / typed by hand | — |
| 15 demands and refunds (15A–15G) | **not built** (`GST Case` holds demand and paid) | — |
| 16 composition / deemed supply s.143 / goods on approval | **not built** (16B could come from `other/itc04.py`) | — |
| 17 HSN outward | filed GSTR-1 HSN when complete, else books (`hsn_outward`) | — |
| 18 HSN inward | books (`hsn_inward`) | — |
| 19 late fee of GSTR-9 | **not built** | — |

### 1.7 GSTR-9C (`gst/annual/gstr9c.py`)

| Table | Built from | Check | Status vs portal |
|---|---|---|---|
| 5A turnover per books | Sales Invoices of the year | — | PDNA |
| 5B–5O adjustments | typed by hand | — | PDNA |
| 5P, 5Q (= GSTR-9 5N), 5R | computed | Y2 5R | PDNA |
| 6 reasons for 5R | **not built** | — | PDNA |
| 7A–7G taxable turnover | books + GSTR-9 | 7G shown, **not judged** | PDNA |
| 8 reasons | **not built** | — | PDNA |
| 9 rate-wise tax, 9P / 9Q / 9R | books by rate; 9Q = GSTR-9 Table 9 (B1 / B2) | 9R shown, **not judged** | PDNA |
| 10 reasons, 11 additional payable | **not built** | — | PDNA |
| 12A ITC per books | `books_itc` (:224): IC Input accounts only (see P1-4) | Y2 12F | PDNA |
| 12B / 12C | typed by hand | — | PDNA |
| 12D, 12E (= 7J), 12F | computed | Y2 12F | PDNA |
| 13 reasons; 14 ITC by expense head (optional, confirm); 15; 16 tax on unreconciled ITC; 17 additional payable | **not built** | — | PDNA |

### 1.8 GSTR-6 / 6A (ISD), ITC-04, GSTR-7/8 credits

| Item | Books | Portal | Where / how | Status |
|---|---|---|---|---|
| GSTR-6 (ISD distribution) | IC `ISD Distribution Invoice` / `ISD Source Item` | No API, no doctype (only a comment at `IC/doctype/isd_distribution_invoice/isd_distribution_invoice.py`:109) | `other/isd.py:distributor` I1: received against distributed, books only. The ISD GSTIN 07AAJCK9474A2ZC is not counted (reviewer U5); see `gstins.py`. | PDNA |
| GSTR-6A (ISD's inward) | ISD GSTIN's Purchase Invoices | none | — | PDNA |
| ISD credit received (recipient) | `ISD Recipient Invoice` | 2B ISD / ISDA | I2, per document | COMPARED (documents only) |
| ITC-04 Table 4 (sent) / 5A (received back) | IC `ITC04Query` (`other/itc04.py`) | none (IC export only, `IC/utils/itc_04/itc_04_export.py`) | J1 / J2 (1-year / 3-year limits); J3 not marked filed (by hand) | PDNA (books law checks only; n/a since Apr 2025) |
| ITC-04 5B / 5C | not built | none | — | NOT COMPARED |
| GSTR-7 TDS credit | receivable accounts (`gst_tds_tcs_accounts`) | 2A TDS | T1 | COMPARED |
| GSTR-8 TCS credit | same | 2A TCS | T1 / T2 / T3 | COMPARED (T3 BUG) |
| TDS / TCS credit acceptance → cash ledger | — | no API | — | PDNA |

### 1.9 Portal ledgers and statements

| Ledger | IC API | App | Status |
|---|---|---|---|
| Electronic cash ledger | none | not imported (said in `recon.py:rcm_cash`) | PDNA |
| Electronic credit ledger | none | **rebuilt** from filed 3B (`liability/ledger.py:credit_ledger`): opening (D12) + 4C − 6.1 credit used. It misses DRC-03 paid by ITC, refunds, Rule 86A blocking and PMT-03. Hit by B2. | TOTAL ONLY (rebuilt, not portal) |
| Electronic liability register | none | — | PDNA |
| ECRS (credit reversal and reclaim) | `GSTR3bAPI.get_itc_reversal_bal` CLOSINGBAL (:287), balance only, uncalled | reversal register `reversal/*` (reclaimable rows) | NOT COMPARED (closing reachable) |
| RCM liability / ITC statement | `GSTR3bAPI.get_rcm_bal` RCMCLOSINGBAL (:295), uncalled | L2 cumulative (`liability/rcm.py`) | NOT COMPARED (closing reachable) |
| Negative liability statement | none | — | PDNA |

### 1.10 Notices

| Notice | What triggers it | App | Status |
|---|---|---|---|
| GSTR-3A (s.46, return not filed) | GSTR-1 / 3B overdue | S4, D2 flag the cause. The `GST Case` form list (`accounts_intelligence_gst_case.json`:74) has no GSTR-3A or REG-31. | NOT COMPARED (manual register) |
| ASMT-10 (s.61 scrutiny) | GSTR-1 against 3B, 3B against 2B, 9 against 9C | the six statements (`recon.py`), Y1 / Y2; `GST Case` by hand | TOTAL ONLY (no portal feed) |
| DRC-01B (Rule 88C: GSTR-1 tax > 3B tax beyond the notified amount and %) | GSTR-1 against 3.1 | `recon.py:gstr1_3b`; S3 flags any difference ≥ tolerance. No threshold, no reply deadline, no "GSTR-1 blocked" (Rule 59(6)(e)). | TOTAL ONLY |
| DRC-01C (Rule 88D: 3B ITC > 2B beyond the notified amount and %) | 4A against 2B | `home.py:alerts` "itc_over_2b" (:616–624, all heads summed), Y1 8D. No threshold, no Part B tracking, no "GSTR-1 blocked" (Rule 59(6)(f)). | TOTAL ONLY |

## 2. Gaps ranked

### P1 — wrong or missing; an officer or auditor would hit these

| # | Gap | Done when |
|---|---|---|
| P1-1 | **6.1 payable read as nil (B1).** Every filed period gets a false L1. The 6.1 statement ends at the full payable. L7 Rule 86B passes silently, the late fee uses nil rates, and Y1 4N–9 / 9 unpaid are false. Negative-liability adjustment and net payable are not read. | A real Delhi Oct `filed_json` is a test fixture. The Delhi Oct 6.1 statement ends nil. All 18 L1 6.1 items are rechecked. 6.1 reads total payable, the negative-liability adjustment and net payable. |
| P1-2 | **6.1 credit heads inverted (B2):** `retsum.CREDIT_USED` cross keys. | `c_pdi`→(igst, cgst), `i_pdc`→(cgst, igst), `s_pdi`→(igst, sgst), `i_pds`→(sgst, igst). The Delhi Oct test gives IGST credit: IGST 18,16,727 + CGST 4,24,639; CGST credit: CGST 4,81,774; SGST credit: SGST 9,06,413. Ledger and GSTR-9 Table 9 are rerun. |
| P1-3 | **GSTR-1 Table 14 filed never downloaded.** False 14(a)/(b) differs, false S1 per operator, false red T3. | `pull._fetch_gstr1` also fetches `GSTR1API.get_gstr_1_data("SUPECO", period)` for a filed return, mapped with IC's `SUPECOM` mapper. Failing that, the RETSUM SUPECOM_14A/14B totals are compared and marked "total only". Erp16 has no false S1 / T3 for an ECO period. |
| P1-4 | **Books ITC reads only IC's "Input" accounts.** `liability/ledger.py:accounts`, `annual/gstr9c.py:books_itc`. The owner's ECL and Unclaimed accounts are invisible. On GGIL, ACC-JV-2026-05663 (HR: IGST 25,27,194, CGST 10,94,987, SGST 12,51,534) and 05664 / 05666 move Input to ECL on 31-03-2026. L5 and Y2 12F go false by those amounts. | Account roles per GSTIN (section 3). Books ITC = Input + Unclaimed + ECL of the GSTIN. Transfer JEs between them are neutral. GGIL FY 2025-26 12A is unchanged by the year-end transfer. |
| P1-5 | **17(5) reversals go to 4B(2).** `reversal/book.py`:253 uses `REASON_OTHERS`; `tieout.books` maps "Others" to OTH. ECRS is inflated, GSTR-9 7E / 7H and 4B(1) are wrong. | A 17(5) (and Rule 38) reversal is posted with IC's 4B(1) option ("As per rules 42 & 43", the only 4B(1) value IC has; the remark says 17(5)). Existing 17(5) JEs are listed for re-labelling in an open period. 7E includes them. |
| P1-6 | **No pre-filing check of 3B liability against GSTR-1 / 1A.** Since the 2025 hard-lock (Table 3.2 from Apr-2025, Table 3 liability from Jul-2025 periods; confirm against GSTN advisories), a books-vs-GSTR-1 error can be fixed only through GSTR-1A before 3B. The app has no GSTR-1A and does not fetch AUTOLIAB. | For the open period: AUTOLIAB is fetched (`GSTR3bAPI.get_itc_liab_data`) and compared table by table with the books' 3B. Any gap says "file GSTR-1A". A hand-entered GSTR-1A record per period until an API exists. |
| P1-7 | **Data prerequisites (G1, G2, G4, G5).** No portal session on any of the 9 GSTINs, GSTR-1 filed download off, 2A off, ledger opening not entered. Most lines above are "not known" on erp16. | Setup checklist shows 0. Delhi GSTR-1 statements are no longer "not known". Rule 37A / A2 / A3 are judged. |
| P1-8 | **3B 4A(5) against 2B unexplained (B3, −14,560.90).** `recon.py:three_b_two_b` walks only 4B(2) (`_reversal_lines`). There is no line for ITC reported in 4A(5) at the 2B value and reversed in 4B(1) (17(5) under Circular 170). The counts of claimed-without-2B (4 vs 3) and earlier-period 2B (1 vs 12) differ from the dashboard. | The Delhi Oct statement ends nil, or each residual document is named. A 4B(1) line is added. |

### P2

| # | Gap | Done when |
|---|---|---|
| P2-1 | Portal ledgers: import the cash, credit and liability registers and the negative-liability statement (upload). Fetch ECRS and RCM closings through IC `GSTR3bAPI` CLOSINGBAL / RCMCLOSINGBAL (reviewer R5). | Delhi Oct ECL closing 0 / 11,82,763 / 5,49,806; RCM 1,49,615.84; ECRS IGST 12,46,779.71 shown against books; month-close step "ledgers imported". |
| P2-2 | 3B rows 4A(1)–(4), 4B(1), 4D(1), 4D(2) judged line by line, not only 4C. 4D(1) checked against the ECRS balance; 4A(1) against 2B IMPG + Bills of Entry; 4A(4) against 2B ISD. | Each row has a books / filed / state and an issue code. |
| P2-3 | B4: an absent RETSUM section in an otherwise readable return is nil, not unreadable. | Delhi Oct 3.1.1 and 5 read. |
| P2-4 | 2B summary and ITC reversal: read `itcsumm` / `itcrev` from `GST Return Log.raw_gov_data`. Check the sum of documents against the 2B summary and against AUTOLIAB 4A. | A per-period "2B documents = 2B summary" line. |
| P2-5 | GSTR-1 amendments (9A, 9C, 10, 11(2), 14A) as documents, not nets (GSTR1API actions B2BA, CDNRA, B2CSA, EXPA, ATA, TXPA, SUPECOMA). | Amendment documents listed and matched to books corrections. |
| P2-6 | DRC-01B / DRC-01C: apply the notified thresholds (Rules 88C / 88D, confirm amounts). Track Part B reply and the GSTR-1 block. Add GSTR-3A and REG-31 to the `GST Case` forms. | "Notice risk" shows only past the threshold; a filed case links to its S3 / alert. |
| P2-7 | ISD check (section 4). Count the ISD GSTIN (reviewer U5). | Issue I3 lists common services received at a regular GSTIN from 1-4-2025. |
| P2-8 | Rule 42 common-credit basis: 15.92 vs dashboard 18.42 (R6). | Delhi Oct 18.42, or a written basis. |
| P2-9 | GSTR-9 Tables 9 (penalty / other), 15, 16, 19. GSTR-9C 6, 8, 10, 11, 13, 16, 17. Judge 9C 7G and 9R. | Every form line has a row: source, typed, or "n/a" with reason. |
| P2-10 | 2A ISDA, TDSA, TCSA not fetched (IC gap). | Raised with IC, or fetched through our own call. |

### P3

| # | Gap | Done when |
|---|---|---|
| P3-1 | 3.2 against GSTR-1's POS-wise B2C / CDN (the portal fills 3.2 from it). | 3.2 line per POS: books, GSTR-1, filed. |
| P3-2 | System interest (RETINT) against `interest.py`. | Both shown; a difference flagged. |
| P3-3 | E-invoice data on the portal against books before GSTR-1 (`get_einvoice_data`). | IRNs missing in books listed. |
| P3-4 | "Internal Non GST" documents must stay within one GSTIN. On GGIL every one does: 06→06 20 DN, 09→09 1,099 DN. | An issue if `company_gstin ≠ party GSTIN`. |
| P3-5 | ITC-04 5B / 5C; Table 8 nil / exempt / non-GST columns separately in `tables.py`. | Rows present. |
| P3-6 | B5: honour the period in the URL. | `?period=102026` opens October. |

## 3. Accounts

### 3.1 What the books do today (GGIL, same pattern as K.G. Overseas)

| Fact | Evidence |
|---|---|
| IC's GST Settings has **one row per type per company**: Input / Output / Purchase Reverse Charge / Sales Reverse Charge, all company-wide ("Input Tax CGST - GGIL", …). | `tabGST Account` has 4 rows. `IC/utils/__init__.py:get_gst_accounts_by_type` (:761) returns the first match. State-wise accounts are outside IC. |
| Input Tax accounts carry all ITC: Purchase Invoice 7,069 rows; Bill of Entry 3; JE 454 (credits ₹9.18 Cr of set-off and transfers). | GL by voucher type |
| ECL per state (9 accounts): 9 rows in total, one JE per GSTIN on 31-03-2026 (Dr ECL / Cr Input), never credited. | ACC-JV-2026-05663 / 05664 / 05666 |
| Electronic Cash Ledger per state (9 accounts): **0 rows**. Cash is paid through company-wide "GST PAYABLE" (Dr GST PAYABLE / Cr Bank). One payment has no `company_gstin`. | ACC-JV-2026-02279-1 ₹2,70,241; ACC-JV-2026-03031 ₹2,50,075 (no GSTIN) |
| "Unclaim <head> <state>": 48 JE rows (Dr Unclaim / Cr Input, or Cr "ITC Mismatch Books Vs 3B-<state>"). | ACC-JV-2026-05652-1 / 05653-2 / 05654-1 |
| Set-off: Dr Output Tax / Cr Input Tax, and Cr "<x> Gst Payable - <place>" for cash (25 JEs on Output IGST). | e.g. ACC-JV-2026-05313 |
| Negative liability: "GST Negative Liability-DL/HR", year-end only (HR 29,492.10; DL 3,569.50). | ACC-JV-2026-05038 / 05046 |
| IC Purchase Reverse Charge = "Input Tax <head> RCM" is the **RCM payable** (credited by Purchase Invoices ₹6,14,562). Balance CGST −3,80,810.18, SGST −3,80,810.18, IGST −66,877.85: RCM liability not cleared in the books. | GL |
| Year-end write-off of book-vs-3B ITC differences to GST Expense, ₹12,73,052.96, with no GSTIN and no document trail. | ACC-JV-2026-05677 |

### 3.2 Standard flow with this chart (per GSTIN; every JE carries `company_gstin`)

| Event | Entry | Return line it ties to |
|---|---|---|
| Purchase, forward charge | Dr expense / stock; Dr **Input Tax <head>** (IC). Ineligible tax goes to expense by IC. | books ITC pending claim |
| Not claimable this month (not in 2B, IMS pending, deferred) | at 3B: Dr **Unclaimed <head>-<state>** / Cr Input Tax | register "Unclaimed" |
| Claimed in the 3B month | Dr **Electronic Credit Ledger-<head>-<state>** / Cr Input Tax (and Cr Unclaimed for late claims) = 4A per head; reclaims likewise | 4A, 4C |
| Output | Cr **Output Tax <head>** (IC) | 3.1(a)/(b) |
| Set-off on filing | Dr Output Tax (6.1 other-than-RC per head); Cr ECL (credit used, per credit head as GSTN keys say); Cr **<head> Payable - <state>** (cash part) | 6.1 |
| Negative liability (notes > supplies) | Dr **Output GST Negative Liability-<state>** / Cr Output Tax. Next month: Dr Output Tax / Cr Negative Liability. | negative-liability statement, 6.1 adjustment column |
| Cash deposit PMT-06 (CPIN) | Dr **ECAL-<head>-<state>** (by minor head: tax, interest, fee, penalty) / Cr Bank | cash ledger credit |
| Cash used on filing / DRC-03 | Dr <head> Payable (tax), Interest on Gst Liability, GST late fee, GST Penalty / Cr ECAL | 6.1 cash, 5.1, DRC-03 |
| RCM purchase | Dr expense; Dr Input Tax (ITC, once paid); Cr **Input Tax <head> RCM** (IC Purchase Reverse Charge = RCM payable) | 3.1(d) |
| RCM paid | Dr Input Tax <head> RCM / Cr ECAL. Track the portal RCM statement in **E-RCM-<head>-Delhi**: Dr on 3.1(d) paid, Cr on 4A(2)/(3) claimed. | RCM statement, L2 |
| Temporary reversal (Rule 37, 37A, s.16(2)(b)/(c)) | Dr **ITC reversed – reclaimable** (ECRS mirror; "Gst Reverse Ac" if that is its use) / Cr ECL; interest to Interest on Gst Liability | 4B(2), ECRS |
| Reclaim | Dr ECL / Cr ECRS mirror | 4A(5) + 4D(1) |
| Permanent reversal (Rules 38/42/43, 17(5)) | Dr **GST Expense** / Cr ECL (or Cr Input if never claimed) | 4B(1) |
| GST TDS / TCS credit | Dr GST TDS/TCS Receivable / Cr Debtors; once accepted on the portal: Dr ECAL / Cr Receivable | 2A TDS / TCS, cash ledger |
| Demand / penalty (DRC-07, DRC-03) | Dr GST Penalty / Interest / tax payable or GST Expense / Cr ECAL | `GST Case` paid |

### 3.3 Account roles to map per GSTIN

The app should map roles per GSTIN × head, in a new child table in Accounts Intelligence Settings.

| Role | K.G. accounts | Read today? | Reconciliation it enables |
|---|---|---|---|
| ITC booked (IC Input) | Input Tax CGST/SGST/IGST | yes: `ledger.py:accounts`, `reversal/book.py:_journal`, `gstr9c.py:books_itc`, `liability/__init__.py:touches_gst` | after the 3B JE, nil per GSTIN (or = unclaimed when no Unclaimed role) |
| ITC unclaimed / deferred | Unclaimed IGST-<state>, Unclaimed CGST/SGST-Delhi | no | = register Unclaimed ITC at period end (`ledger.py:_not_claimed` already works it out) |
| Credit ledger (claimed) | Electronic Credit Ledger-<head>-<state> | no | = portal credit ledger closing per head (rebuilt or imported) |
| Cash ledger | ECAL-<head>-<state> | no | = portal cash ledger closing; deposits = CPINs; debits = 6.1 cash + DRC-03 |
| Output tax (IC Output) | Output Tax <head> | yes: `ledger.py` L6, `setoff_entries` | nil after set-off (L6) |
| Tax payable (cash part) | <head> Payable - <state> | no | = 6.1 cash other than RC at period end; nil after payment; liability register |
| RCM payable (IC Purchase Reverse Charge) | Input Tax <head> RCM (+ legacy Input Igst Rcm 5%) | lock block only | = 3.1(d) unpaid; nil after the 3B |
| RCM statement mirror | E-RCM-<head>-Delhi | no | = portal RCM statement closing |
| Output RCM (IC Sales Reverse Charge) | Output Tax <head> RCM | lock block only | = 4B outward RCM (normally nil) |
| Negative liability | Output GST Negative Liability-<state> | no | = negative-liability statement closing; next 6.1 adjustment |
| Reversal, reclaimable (ECRS) | new, or Gst Reverse Ac | partly: `gst_reversal_account` (one account, company-wide, both kinds) | = ECRS closing (CLOSINGBAL) |
| Reversal, permanent / blocked | GST Expense | yes: `gst_reversal_account` → `default_gst_expense_account` | = 4B(1) + ineligible (GSTR-9 7A–7H; 9C 12) |
| Interest / late fee / penalty | Interest on Gst Liability, GST Penalty (add a late-fee account) | no | = 5.1 / 6.1 paid + DRC-03 + `GST Case` paid |
| GST TDS / TCS receivable | (per settings) | yes: `gst_tds_tcs_accounts` (`other/tdstcs.py:accounts`) | = 2A credit not yet in cash ledger (T1) |
| Suspense, must be nil | Opening Gst Liability Mismatch(-Faridabad) | no | balance ≠ 0 is an issue |
| Same-GSTIN transfers | Internal Non GST Purchase/Sales | no | documents within one GSTIN only (P3-4) |

### 3.4 Redundant or legacy accounts (merge or disable after balances are moved; never delete)

| Account(s) | Why | Move to |
|---|---|---|
| Gst Payable - <state> Old | legacy | <head> Payable - <state> |
| GST Payable, Gst Payable A/c, Igst Payable A/c, Gst Balance, GST | company-wide; no GSTIN or head, so cash cannot be tied per GSTIN (GGIL: a payment with no GSTIN) | per-state, per-head Payable / ECAL. Keep "GST Payable - <state>" only as a group. |
| Un-Claimed GST, Unclaimed <head> Input | company-wide duplicates of the state Unclaimed accounts | Unclaimed <head>-<state> |
| Input Igst Rcm 5% | rate-specific legacy | Input Tax IGST RCM |
| Gst Reverse Ac | unclear use | ECRS mirror (temporary) or GST Expense (permanent), by its entries |
| Opening Gst Liability Mismatch(-Faridabad) | suspense | clear against the April 2025 opening reconciliation, then disable |
| Unclaimed CGST/SGST exist only for Delhi; E-RCM only for Delhi | gap, not redundancy | add for the other states when used |

## 4. ISD (section 20 as substituted from 1-4-2025)

**Obligation.**
- From 1-4-2025, an office that receives tax invoices for input services, including those taxed under RCM (s.9(3)/(4)), for or on behalf of distinct persons (s.25(4): the other GSTINs of the same PAN) **must** be registered as an ISD.
- It must distribute that credit through the ISD. Cross-charge is no longer an alternative for this credit.
- Rule 39 as amended governs distribution:
  - Credit is distributed in the month it is available. GSTR-6 is due by the 13th of the next month.
  - Credit of one recipient goes only to that recipient.
  - Common credit is shared pro rata on each recipient's turnover in its State in the previous financial year.
  - RCM credit is passed by the normal registration to the ISD on an invoice (Rule 39(1A)).
- Exposure if this is not done:
  - Credit kept at the receiving GSTIN that belongs to other units is excess ITC there, recoverable with interest (s.73/74, s.50).
  - The other units lose that credit.
  - Credit wrongly distributed by an ISD is recoverable from the recipients (s.21).
- K.G. has an ISD GSTIN (07AAJCK9474A2ZC) that the app does not count yet.

**Detecting a breach from the books (proposed check I3, per month from 04-2025):**
1. **Candidates.** Submitted Purchase Invoices (RCM included) at a regular GSTIN with service lines: SAC 99…, non-stock, not a fixed asset, not blocked.
2. **Signals that a line is common:**
   - The line's cost centre or branch belongs to another GSTIN. This needs a cost centre → GSTIN map in settings.
   - Its expense account is on a "common services" list: audit, legal, consultancy, software / IT, insurance, advertising, HO rent.
   - The receiving GSTIN's share of service ITC is well above its share of company turnover. Turnover per GSTIN comes from its Sales Invoices.
   - The supplier billed the HO for services delivered to another state.
3. **Measure.** The common credit C, less the receiver's own share (previous-year turnover ratio), is the credit that should have gone through the ISD.
4. **Compare** with ISD Distribution Invoices at the ISD GSTIN and ISD credit in the recipients' 2B.
5. **Raise I3** (amber, red once the GSTR-6 date has passed). Suggest the invoice be taken in the ISD GSTIN's name going forward.

**GSTR-6 / 6A through IC: not available.** IC has no API class, no doctype and no report for them. It has only the books doctypes (`ISD Distribution Invoice`, `ISD Recipient Invoice`) and recipient-side 2A/2B ISD rows (2A ISDA not fetched).

What it would take:
- **(a) Our own API class.** Write a `ReturnsAPI` subclass (endpoint `returns/gstr6`: GSTR-6A get, GSTR-6 sections, RETSUM). It needs the ISD GSTIN's API credentials in GST Settings and GSP support, both to confirm with IC or its GSP. Results would go to our own doctype; IC's `GST Inward Supply` classifications do not fit an ISD's inward B2B.
- **(b) No API.** Upload the portal's GSTR-6A Excel / JSON and the filed GSTR-6 JSON, then parse them.

Either way, the comparisons are: 6A against the ISD's Purchase Invoices; GSTR-6 against ISD Distribution Invoices; GSTR-6 against the recipients' 2B ISD credit.

## 5. Portal ledgers

**API.** None of cash, credit, liability or negative liability is in IC (either version). IC's `GSTR3bAPI` has **balance-only** calls, all uncalled; GSP pass-through is to be confirmed with one live call:
- ECRS closing (CLOSINGBAL, :287)
- RCM statement closing (RCMCLOSINGBAL, :295)
- ECRS / RCM openings (OPENINGBAL :303, RCMOPNBAL :311)

GSTN has a separate ledgers API (cash, ITC, liability, balances), but IC does not implement it. Using it means our own API class plus GSP support (to confirm).

**Portal downloads** (Services → Ledgers / Returns → statements). All of the following are **to confirm with a sample file**.

| Ledger | Format | Columns |
|---|---|---|
| Electronic cash ledger | date range; PDF / Excel | Sr No; date of deposit / debit; time; reporting date (bank); reference no (CPIN / return ARN / DRC-03 ARN); tax period; description; type (Dr / Cr); per head IGST / CGST / SGST / Cess × minor head Tax / Interest / Penalty / Fee / Others / Total; balance in the same grid |
| Electronic credit ledger | date range; PDF / Excel | Sr No; date; reference no; tax period; description; type (Dr / Cr); IGST / CGST / SGST / Cess / Total; balance per head. Blocked credit (Rule 86A) is shown separately. |
| Electronic liability register, Part II (return-related) | date range | Sr No; date; reference no; ledger used for discharging; description; type; tax / interest / penalty / fee / others per head; closing payable per head |
| ECRS | by period | Sr No; date; ARN; return period; description (opening / reversed 4B(2) / reclaimed 4D(1)); IGST / CGST / SGST / Cess; closing per head |
| RCM liability / ITC statement | by period | Sr No; date; ARN; return period; description (opening / liability 3.1(d) / ITC 4A(2)+(3)); IGST / CGST / SGST / Cess; closing per head |
| Negative liability statement | by period | Sr No; date; ARN; tax period; description (created / adjusted); IGST / CGST / SGST / Cess; closing per head |

**Import shape (proposed).** One doctype of ledger rows: GSTIN, ledger, date, reference, tax period, description, Dr/Cr, head, minor head, amount, balance. Fill it from an uploaded Excel per ledger and GSTIN. Each row ties to a return line (ARN / CPIN) and to the role accounts in 3.3. Add a month-close step "portal ledgers imported" (reviewer U12).
