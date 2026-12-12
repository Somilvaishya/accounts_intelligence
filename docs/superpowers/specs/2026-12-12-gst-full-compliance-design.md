# GST Full Compliance in Accounts Intelligence — Design (round 2)

Date: 2026-12-12 · Branch: `development` (fork `sagarrgarg/accounts_intelligence`) · Builds on round 1 (`2026-12-11-gst-itc-claim-control-design.md`, M1–M5, ITC claim control). Owner's go-ahead, verbatim: "firstly cover all gst points not just claims itc, tightly, keep reviewing all code, and UI/UX is messy in sense that flow isn't clear, apart from company level fixtures, fix code level things, the ims tool goes to current gst invoice management it should be in accounts intelligence gst only tightly, and more". Earlier standing words: "complete the project no need for my approval", "block, keep it tighter", "100% system".

## 1. Intent

Round 1 controls input tax credit on purchase bills. A first look at a real company (KGO, report of 2026-12-11) showed three things: the rest of GST is still done by hand (GSTR-1, liability and payment, RCM, reversals, e-invoice, ITC-04, ISD, TDS/TCS, GSTR-9/9C, 2A); the screens do not show what to do next, in what order; and IMS work still happens in India Compliance's own tool. Round 2 covers every GST return and check a company files or must keep, with the same rule as round 1: every period is either proved right against the portal or listed in red, and anything that breaks a filed return is blocked.

## 2. Goals, non-goals, anti-goals

Goals:
1. **Fixes from the KGO report (code only; company data is the owner's):** GSTINs of another PAN on company addresses are not counted (shown as a setup warning); filed-return gaps total gross, not netted; IMS "No Action vs Pending" tells the user to decide, not upload; one unclaimed count everywhere; claims for bills missed in a filed return go to the open return as a conscious "late claim" (or are recorded in the filed period as a register correction from the tie-out); real tabs; the Section 16(4) warning default enforced.
2. **A clear flow:** a *Month close* page per GSTIN and period that lists every step in order with its state and a button to the screen that does it; the Overview becomes "what to do next".
3. **IMS inside Accounts Intelligence:** list, decide (Accept / Reject / Pending), match and unmatch, upload and download IMS from AI's own page through the same guards; India Compliance's IMS and reconciliation tools redirect to it while GST control is on.
4. **Register correction for filed periods:** a filed period with a gap gets a suggested set of claims / unclaims that closes it, applied in one step through the chain checks.
5. **Sales side:** GSTR-1 books vs filed (India Compliance's own computation and reconciliation), GSTR-1 vs GSTR-3B liability, e-invoice (IRN) and e-way bill gaps, HSN checks, a block on posting or cancelling sales documents in a period whose GSTR-1 is filed.
6. **GSTR-3B, every table:** 3.1(a)–(e), 3.1.1, 3.2, 4, 5, 5.1 and 6.1 books vs filed; RCM liability paid before its credit is taken; interest (Section 50) and late fee (Section 47) computed and compared with what was paid; electronic credit ledger rebuilt from filed returns against the books' input tax balances; a block on GST journal entries into a locked period.
7. **Reversals:** Rule 37 (unpaid after 180 days) and its reclaim, Rule 37A (supplier's GSTR-3B not filed), Rules 42/43 (common credit against exempt turnover), Section 17(5) visibility — each as required vs booked.
8. **Other returns:** ITC-04 (job work, 1-year / 3-year return limits), ISD (credit received vs distributed; GSTR-6), TDS / TCS credits received (GSTR-7 / GSTR-8 deductors' and operators' filings, via GSTR-2A), supplier analysis from GSTR-2A (cancelled GSTINs, unfiled GSTR-1 / GSTR-3B).
9. **Annual:** GSTR-9 tables built from filed returns, the register and GSTR-2B; GSTR-9C books vs GSTR-9 with the differences listed.
10. **Group:** every new area's counts per company on the group server.

Non-goals: filing any return from AI (GSTR-1, 3B, 9 are filed on the portal or through India Compliance); the GSTN electronic ledger API (India Compliance has none; the ledger is rebuilt from filed returns); GSTR-9 offline-tool JSON (view and CSV only this round); being a TDS deductor / e-commerce operator (GSTR-7 / GSTR-8 *filing*) — only credits received are covered; the AI assistant.

Anti-goals (round 1's stay): a period shown fine while its data is missing or a red item is open; two answers to one question; a portal write that breaks the chain; live GSTN calls from local copies of production without the owner's OK; netting tax heads or signs to hide a gap; heuristics shown as facts (every computed figure says what it is computed from).

## 3. Approaches

- **A. Compute from India Compliance, store only results (chosen).** Call IC's computations headless — `GSTR1BooksData`, `ReconcileGSTR1`, the GSTR 3B Report doctype's `get_data()`, `GSTR3BOutwardInvoices`, `ITC04Query`, `validate_e_invoice_applicability`, `is_e_waybill_applicable`, `get_hsn_settings` — and keep only per-period results and issues in AI doctypes. One source of truth for figures; IC fixes flow through.
- B. Re-implement each return's computation in AI. Full control, but two answers for the same figure (anti-goal) and a large surface to keep in step with IC.
- C. Wrap IC's reports as-is. Cheap, but their filters and UI shapes do not fit per-GSTIN, per-period checks and blocks.

## 4. Areas, checks and codes

Every check yields *issues* (round 1's red items, generalised): `code`, `area`, `gstin`, `period`, `severity` (red / amber), `section` (current / earlier), message, action, amounts per head, reference. Explanations never turn an issue green. Codes by area; round 1's R1–R16 and D1–D7 keep their meaning.

| Area | Codes | Source |
|---|---|---|
| ITC claims (round 1) | R1–R16 | register, GST Inward Supply, filed 3B |
| Missing data / setup | D1–D7, **D8** GSTIN of another PAN on a company address, **D9** GSTR-1 filed figures not downloaded, **D10** GSTR-2A not downloaded (when 2A checks are on), **D11** aggregate turnover band not set where a GSTR-3B late fee cap depends on it (settings, else India Compliance's Turnover Records), **D12** Credit ledger opening not entered (per GSTIN, until the electronic credit ledger's opening is entered; no closing balance is rebuilt or compared before), **D13** TDS / TCS receivable account not set while TDS / TCS credits are on the portal (setup, per GSTIN) | |
| Sales / GSTR-1 | **S1** invoice differs books vs filed GSTR-1 (IC reconcile: Mismatch / Missing in GSTR-1 / Missing in Books), **S2** books changed after GSTR-1 filed (sales document in a filed period created or amended after the filing date), **S3** GSTR-1 tax ≠ GSTR-3B 3.1 tax for the period, per head, **S4** GSTR-1 filed late (late fee due) or not filed after its due date | IC GSTR-1 log, filed 3B |
| E-invoice / e-way bill | **E1** IRN missing on an invoice it applies to (amber up to 30 days after the invoice date, red after: portal refuses older invoices for AATO ≥ ₹10 Cr), **E2** e-invoice Failed / Pending Cancellation, **E3** cancelled invoice with a live IRN, **E4** e-way bill missing where applicable, **E5** cancelled invoice with a live e-way bill | IC fields and functions |
| HSN | **H1** HSN missing or shorter than required (IC's `get_hsn_settings`; 6 digits when AATO > ₹5 Cr), **H2** HSN not in IC's GST HSN Code master, **H3** HSN summary filed ≠ books (from the GSTR-1 reconcile) | |
| GSTR-3B liability | **L1** 3.1 / 3.1.1 / 3.2 / 5 row filed ≠ books (per head, ₹ tolerance), **L2** RCM credit (4A(3)) claimed beyond RCM tax paid (3.1(d)) to date, **L3** interest due (Section 50) more than paid, **L4** late fee due (Section 47) more than paid, **L5** electronic credit ledger (rebuilt) ≠ books input tax balance at period end, **L6** output tax left in books after the period's set-off | IC GSTR 3B Report, RETSUM |
| Reversals | **V1** Rule 37: claimed bill unpaid 180 days after invoice date with no reversal booked, **V2** Rule 37 reclaim booked without payment, **V3** Rule 37A: supplier's GSTR-3B for the invoice period not filed by 30 Sep of the next FY and credit not reversed, **V4** Rules 42/43: common credit reversal required ≠ booked (when exempt turnover exists) | register, payment ledger, JEs "Reversal Of ITC" / "Reclaim of ITC Reversal", 2A `gstr_3b_filled` |
| Job work | **J1** inputs sent not back within 1 year, **J2** capital goods not back within 3 years (deemed supply), **J3** ITC-04 period with movements and no filing mark | IC ITC04Query |
| ISD | **I1** ISD credit received in a month not fully distributed that month, **I2** ISD credit in GSTR-2B with no ISD Recipient Invoice (recipient side; register R-codes cover claims) | IC ISD doctypes |
| TDS / TCS credits | **T1** TDS / TCS credit in GSTR-2A not in the books' receivable, **T2** e-commerce sales with no TCS credit two months later | 2A rows classification TDS / TCS |
| Suppliers (2A) | **A1** claimed bill from a GSTIN cancelled on or before the invoice date, **A2** bill older than two months not in the supplier's GSTR-1 (2A), **A3** supplier's GSTR-3B for the period not filed (feeds V3) | 2A fields `registration_cancel_date`, `gstr_1_filing_date`, `gstr_3b_filled` |
| Annual | **Y1** GSTR-9 table differs from the sum of the year's filed returns beyond tolerance (shows what to report in Tables 10–14), **Y2** 9C books turnover / ITC ≠ GSTR-9, unexplained | built here |

Areas switch on by data: a company with no exempt turnover shows Rules 42/43 as "not applicable (no exempt supplies)", one with no job work shows no ITC-04 page content, and so on — never silently.

## 5. Blocks (new)

- **Sales in a filed GSTR-1 period:** submitting, cancelling or amending a Sales Invoice (and its credit / debit notes) whose posting date falls in a period whose GSTR-1 is Filed for that company GSTIN is refused, from the start period. Message names the filed period and the fix ("book it in the current period; the next GSTR-1 carries it").
- **GST journal entries in a locked period:** a Journal Entry touching any GST account (IC `get_all_gst_accounts`) with a posting date in a locked (tied or explained) GSTR-3B period of that GSTIN is refused, as are cancellations of such entries. "Reopen" on the period lifts it, as in round 1.
- **IC's IMS and reconciliation tools:** while GST control is on, their forms show only a link to AI's IMS page (client script); their server methods stay guarded (round 1).

## 6. Flow and screens

Sidebar groups: **Close** (Overview — what to do next; Month close; Issues), **Purchases** (IMS & matching; Claims; Reversals; Suppliers), **Sales** (GSTR-1; E-invoice & e-way bill), **Returns** (GSTR-3B: filed periods, every table, interest and late fee, credit ledger; Annual: GSTR-9 / 9C), **More** (Job work; ISD; TDS / TCS), then Portal data, Settings, Group.

Month close (GSTIN × period), steps in order, each with state (done / to do / blocked / data missing), count, and a button to the exact screen pre-filtered:
1. Portal session and downloads (2B, IMS, 2A, GSTR-1 filed data).
2. Sales ready: e-invoices, e-way bills, HSN.
3. GSTR-1 books vs filed, then GSTR-1 filed.
4. Purchases matched (unmatched bills and portal documents).
5. IMS decided (no No Action / Pending on bills to claim) and uploaded; 2B regenerated after the upload.
6. Claims: ready bills claimed; late claims of bills missed earlier; reversals booked (Rule 37 / 37A / 42-43).
7. GSTR-3B figures to file (3.1, 4, 6.1 from books and register), then GSTR-3B filed.
8. Tie-out: every table ties or is explained; period locks.

Claims tabs (real tabs, counts matching the Overview): Ready · Missed in a filed return · Stuck · Claimed · Not claimable · Portal only.

## 7. Data added

- Doctypes: `Accounts Intelligence GST Return` (per GSTIN × return type × period: status, filed figures JSON, books figures JSON, differences, due date, filing date, interest / late fee computed and paid, locked) — GSTR-1 and 3B liability results live here; round 1's GST Period keeps Table 4. `Accounts Intelligence GST Annual` (per GSTIN × FY: GSTR-9 tables, 9C figures, notes). Issues stay computed on read (as round 1), with explanations in GST Review.
- Settings: aggregate turnover band for late-fee caps and HSN digits (default from IC's Turnover Record when present), GST TDS / TCS receivable accounts, "Download GSTR-2A" and "Download GSTR-1 filed data" switches (off by default; portal pulls also need "Pull from GST Portal" and a valid session).
- Field: `ai_itc_common` (Check) on Purchase Invoice — "Common credit (Rules 42/43)".
- Defer reason: "Missed in an earlier return" (allows a claim later than the earliest period).

## 8. Portal pulls (additions)

Same rules as round 1 (only with "Pull from GST Portal" on and a session valid ≥ 10 minutes; failures per step; tests use recorded or mocked responses): GSTR-1 filed data per filed period through IC's `download_gstr1_json_data` (needs IC's `enable_gstr_1_api`), GSTR-2A through `download_gstr_2a` for due periods, RETSUM parsing extended to 3.1, 3.1.1, 3.2, 5, 5.1 and 6.1. RETSUM's 5.1 / 6.1 keys (`intr_ltfee`, `tx_pmt`) are not in IC's repo: parse defensively, mark only the unreadable part Unreadable (D3), allow manual entry; a real RETSUM per GSTIN must be captured before go-live (owner).

## 9. Rules used (law, as of Dec 2026)

- Due dates: GSTR-3B monthly 20th of next month; quarterly (QRMP) 22nd or 24th of the month after the quarter by the GSTIN's state (category X / Y lists in code); GSTR-1 monthly 11th, quarterly 13th. Notified extensions are entered per period (override).
- Interest (Section 50(1)): 18% p.a., per day, on tax paid in cash after the due date (net of ITC), filing date taken as payment date.
- Late fee (Section 47, Notifications 19/2021 and 20/2021): ₹50 per day (₹25 CGST + ₹25 SGST), ₹20 for nil returns; caps per return ₹500 nil, ₹2,000 AATO ≤ ₹1.5 Cr, ₹5,000 up to ₹5 Cr, ₹10,000 above.
- Rule 37: credit on an invoice not paid within 180 days of its date is reversed in proportion to the unpaid amount (4B(2)), with interest; reclaimed on payment.
- Rule 37A: credit on an invoice whose supplier has not filed GSTR-3B for that period by 30 September of the next FY is reversed by 30 November.
- Rules 42/43: common credit × exempt turnover ÷ total turnover, monthly, trued-up after the year.
- ITC-04: inputs back within 1 year, capital goods within 3 years, else a deemed supply on the day sent.
- E-invoice for AATO ≥ ₹10 Cr: IRN within 30 days of the invoice date.

## 10. Milestones

- **M6** Fixes from the report, Month close, Overview "what next", Claims tabs, late claims, register correction for filed periods, AI's IMS & matching page and redirects. (Foundation: issues registry by area, close-steps registry, sidebar groups.)
- **M7** Sales: GSTR-1, e-invoice / e-way bill, HSN, sales block.
- **M8** GSTR-3B every table, RCM, interest and late fee, credit ledger, GST JE block.
- **M9** Reversals: Rules 37, 37A, 42/43, 17(5) view.
- **M10** Job work (ITC-04), ISD, TDS / TCS credits, suppliers (2A).
- **M11** Annual GSTR-9 / 9C.
- **M12** Group roll-up of every area; whole-branch review; GGIL verification; push.

Each milestone: plan in `docs/superpowers/plans/`, TDD on test.localhost, fresh review, GGIL check, commit and push to the fork's `development` (owner pushes to Somil's main on request).

## 11. Calls made by Claude (owner to check)

- Sales block covers Sales Invoices only (not Purchase Invoices booked late into filed 3B periods, which are common practice and are covered by R/L issues instead).
- The JE block covers locked (tied / explained) 3B periods, not merely filed ones, so that a period can still be corrected until it ties.
- No GSTN ledger API: credit ledger rebuilt from filed 3B (4C in, 6.1 utilised out) from the start period; an opening balance per GSTIN is entered once.
- GSTR-2A and GSTR-1 filed-data downloads are off by default (each portal call costs India Compliance API credits).
- Turnover band defaults from IC's Turnover Record; when absent, the setting is required before late-fee caps and HSN digits are judged (shown as D-setup, not guessed).
