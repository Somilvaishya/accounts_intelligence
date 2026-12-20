# GST phase 0: ledgers, reconciliation and border cases (research, 2026-12-20)

**Owner's request (2026-12-20):**
- Make the GST section "less but more".
- Clean up the UI.
- Show computations step by step.
- Connect every ledger, so it is clear what each one is.
- Research how companies with several GSTIN accounts keep their GST and reconcile it.
- Cover every border case.
- "do phase 0 first then make a single large phase to cover, error prone".

**What this note holds:**
- the research;
- the border-case map against the code as it stands today;
- what is still open from the 13-12 audit;
- the one-phase plan (section 5).

**Earlier notes it builds on (not repeated here):**
- `2026-12-13-gst-line-by-line-audit.md`: every return line, the P1–P3 gaps, and the portal ledger formats.
- `2026-12-13-gst-account-setup.md`: the standard entries per GSTIN, and the account roles.

**Sources.** Mostly practitioner and vendor guides, plus two GSTN advisories; all are listed at the end. Where they disagree, this note says so. The portal's advisories and the CGST Act and Rules are the authority before any rule here is coded as a hard check. No production figures, names or GSTINs are in this note: the repository is public.

## 1. The ledgers, side by side

The books keep GST per GSTIN, with one set of role accounts per state registration. GSTN keeps its own ledgers per GSTIN. The two must tie every month.

| Books, per GSTIN (role) | Portal, per GSTIN | Ties when |
|---|---|---|
| Input tax CGST / SGST / IGST / cess (India Compliance posts it), plus the credit-ledger role | Electronic Credit Ledger (ECL) | Books ITC equals the ECL balance after the month's set-off. Blocked credit (Rule 86A) is shown apart. |
| Unclaimed ITC: not in GSTR-2B, IMS pending, deferred, or Rule 37 unpaid | nothing: it is not credit yet | It equals the register's unclaimed ITC. |
| ITC reversed and reclaimable (Rule 37, Rule 37A, other 4(B)(2)) | Electronic Credit Reversal and Re-claimed Statement (ECRS) | The reversal balance equals the ECRS closing. A 4(D)(1) reclaim is never above the closing plus this month's 4(B)(2). A negative ECRS blocks filing. |
| Output tax per head | Liability register part I (return liability) | Output booked equals GSTR-3B 3.1, which equals GSTR-1/1A (auto-populated). |
| RCM tax payable | RCM Liability/ITC Statement | RCM paid in cash (6.1) equals the RCM liability. RCM ITC (4(A)(2)/(3)) is not above it. A negative statement blocks filing. |
| Cash ledger role (ECAL), by head and minor head | Electronic Cash Ledger | Deposits equal PMT-06 challans from the bank. Cash used equals 6.1 cash, 5.1 interest and late fee, and DRC-03. |
| Tax payable per head | Liability register part II | Nil after the filing's set-off. |
| Interest, late fee, penalty | Liability register part II, cash ledger | Interest due (Rule 88B, on net cash) equals interest paid. |
| TDS / TCS receivable | TDS/TCS credit received, then the cash ledger | Credit accepted on the portal equals the books' receivable. |
| Negative liability (credit notes more than supplies) | Negative Liability Statement | Created and adjusted the same way in both. |
| GST suspense | nothing | Nil at month end. |

**Set-off (s.49, Rule 88A):**
- IGST credit goes against IGST first, then CGST or SGST.
- CGST credit goes against CGST, then IGST.
- SGST credit goes against SGST, then IGST.
- CGST credit never pays SGST, and SGST credit never pays CGST.
- RCM tax is paid in cash only.

**Several GSTINs under one PAN:**
- In ERPNext and India Compliance: one company, one address per state registration, and the GSTIN on that address.
- The GST accounts go per state in the account table of GST Settings.
- Branches trade with each other as internal customers and suppliers.
- Each GSTIN is a distinct person. A transfer between two GSTINs is a supply that needs GST, or a valid exemption.
- Each GSTIN has its own ECL, cash ledger and returns.
- Common input services are distributed by the ISD (s.20 as substituted from 1-4-2025).

## 2. How the reconciliations are done

1. **Purchase register against GSTR-2B and IMS** (monthly, before GSTR-3B).
   - Match on supplier GSTIN, document number, date, taxable value and tax per head.
   - Buckets: matched; in 2B, not in books; in books, not in 2B; value or head differs; duplicate in books; credit note unmatched.
   - IMS decides what reaches the next 2B.
   - A No Action document is deemed accepted when 2B is generated.
   - A Pending one stays in IMS. A credit note can stay Pending for one more tax period at most (from the October 2025 period).
   - A document Pending past a filed GSTR-3B goes into the next 2B once accepted. The app does this since 2026-12-19.
2. **GSTR-3B ITC against GSTR-2B** (Rule 88D, DRC-01C).
   - ITC claimed above 2B beyond the notified threshold draws an intimation.
   - It must be answered in 7 days.
3. **Sales against GSTR-1/1A, and GSTR-1/1A against GSTR-3B 3.1** (Rule 88C, DRC-01B).
   - 3.1 is auto-populated from GSTR-1/1A/IFF.
   - Sources differ on the hard-lock date: one says January 2025, one July 2025, and the portal FAQ still says editable.
   - Either way, a correction goes through GSTR-1A before GSTR-3B.
4. **Each ledger against the books** (section 1), monthly.
5. **Reversals and reclaims (ECRS).**
   - The opening balance is entered once.
   - The reclaim cap and the negative-balance block are as in section 1.
6. **Rule 37:** unpaid after 180 days, reverse; reclaim on payment.
   - **Rule 37A:** the supplier's GSTR-3B not filed by 30 September after the year; reverse by 30 November; reclaim when the supplier files. One source says such a reversal is permanent; that conflicts with the rule's text, so confirm before coding.
   - **Rules 42/43:** common credit.
7. **Year end: GSTR-9 and 9C.**
   - Table 8A (from 2B) is compared with 8B (3B 4(A) less reversals) and 8C (next year's claims of this year's ITC).
   - 8D = 8A − (8B + 8C) is the scrutiny trigger.
   - From FY 2024-25, Table 8A and 8B read only Table 6B.
   - A reclaim stays out of 8C, or it is counted twice.
   - GSTR-9 cannot be revised.
   - Section 16(4): the ITC of a year lapses after 30 November of the next year, or at GSTR-9 if that is earlier.

## 3. Border cases, and what the app does today

**Status:**
- **done**: a check or computation exists, with its issue code (`gst/codes.py`);
- **partial**: touched in the code, but not judged as its own case;
- **missing**: nothing yet.

| # | Case | Hits | Status |
|---|---|---|---|
| 1 | Claimed, but rejected / pending / in no 2B / before 2B | 4(A)(5), DRC-01C | done (R1–R4) |
| 2 | In a filed period's 2B, never claimed; near or past 16(4) | late claim | done (R5, R15) |
| 3 | In 2B with no bill | register | done (R6, claim flow "match") |
| 4 | IMS action not uploaded / still No Action after 2B / refused by the portal | IMS | done (R7, R8, portal error shown) |
| 5 | Pending past a filed GSTR-3B | IMS, next 2B | done (2026-12-19) |
| 6 | Claimed amount differs from 2B; 2B says ITC not available | 4(A)(5), DRC-01C | done (R9, R10, N2) |
| 7 | Credit note pending; declared ITC reduction | 4(B)(2), IMS | done (B2, R11) |
| 8 | Amendments (B2BA, CDNRA): the amended document replaces the original | 2B, claim | partial: read in compare, 2B summary and pull; no case of "claimed at the original value, amended since" |
| 9 | Duplicate bill in the books (same supplier, number, FY) | register | partial: to verify a named check exists |
| 10 | Wrong tax head: bill IGST, 2B CGST+SGST (place of supply) | 2B match, set-off | partial: heads compared in totals; no named issue per document |
| 11 | Imports: Bill of Entry against IMPG / IMPGSEZ | 4(A)(1) | partial: 4(A)(1) row judged in total; no document match |
| 12 | Reverse charge: tax paid in cash before RCM ITC | 3.1(d), 4(A)(2)/(3) | done (L2, RCM page); the portal statement's closing is not compared |
| 13 | ISD: credit not distributed; common service not through the ISD | 4(A)(4) | done (I1–I3) |
| 14 | Section 17(5) blocked credit; permanent reversal under the wrong row | 4(B)(1) | done (B1, V5) |
| 15 | Rules 37 / 37A / 42 / 43 | 4(B)(2), ECRS | done (V1–V4) |
| 16 | ECRS: reclaim beyond the balance; opening balance | 4(D)(1) | done (L14), from the opening typed; the portal closing is not compared |
| 17 | Rule 86B: 1% in cash | 6.1 | done (L7) |
| 18 | Rule 86A: credit blocked by an officer | ECL | missing |
| 19 | Negative liability statement | 6.1 | partial: 6.1 names the set-off; no statement balance |
| 20 | Cash ledger against bank challans, DRC-03 payments | cash ledger | partial: the cash role is checked against 6.1 (L10); not deposits against challans |
| 21 | Interest (Rule 88B), late fee; system interest against ours | 5.1 | done (L3, L4); portal RETINT is not compared |
| 22 | GSTR-1 against books and 3B 3.1; auto-populated liability; GSTR-1A | 3.1, DRC-01B | done (S1–S3, L15, N1) |
| 23 | E-invoice / e-way bill / HSN | GSTR-1 | done (E1–E5, H1–H3); IRNs on the portal missing in books not checked |
| 24 | TDS / TCS credit; e-commerce GSTR-8 and Table 14 | cash ledger, 14(a) | done (T1–T3) |
| 25 | Supplier GSTIN cancelled; bill not in supplier's GSTR-1; supplier's 3B not filed | eligibility | done (A1–A3) |
| 26 | Transfer between own GSTINs without GST | distinct person | done (B3) |
| 27 | Job work: inputs over 1 year, capital goods over 3 years, ITC-04 | ITC-04 | done (J1–J3) |
| 28 | Credit note issued after 30 November of the next year (s.34(2)) | GSTR-1 | partial: annual only, no per-document case |
| 29 | Debit note: 16(4) runs from the debit note's own date | 16(4) | partial: to verify R15 uses the note's date |
| 30 | Exports / SEZ with or without payment; LUT valid on the date | 3.1(b) | partial: classified, LUT dates read; no "zero-rated without a valid LUT" case |
| 31 | Capital goods ITC, Rule 43 on common capital goods | 4(A)(5), 43 | partial |
| 32 | Composition supplier's bill carrying tax | eligibility | partial: classified, no named issue |
| 33 | GSTR-9 8A / 8B / 8C / 8D; GSTR-9C | annual | done (Y1, Y2) |
| 34 | Books changed after a period was filed or locked | all | done (R14, S2) |
| 35 | GSTR-2B documents differ from 2B's own summary | 2B | done (R17) |

**Still open from the 13-12 audit:**
- P2-1: import the portal ledgers (cash, credit, liability, negative liability), and compare the ECRS and RCM closings.
- P2-5: GSTR-1 amendments as documents.
- P2-8: the Rule 42 basis.
- P2-9: GSTR-9 tables 9, 15, 16, 19 and GSTR-9C lines 6–17.
- P2-10: 2A ISDA / TDSA / TCSA.
- P3-1: 3.2 per place of supply.
- P3-2: RETINT.
- P3-3: portal e-invoices.
- P3-5: ITC-04 5B / 5C, and Table 8 columns.
- P3-6: the period in the URL.

## 4. What this means

- **Most checks exist.** Of the 35 cases, 23 are done, 11 partly done and 1 missing. The gaps are of two other kinds:
  - **One place that says what each ledger is and ties it.** Section 1's table, per GSTIN and month: books, portal and difference for each pair, each figure opening its documents. Today it is spread over Ledger, Reconciliations, RCM and Reversals.
  - **Every figure as the steps that make it.** Inputs, rule, result, each step drilling. Today some pages show the steps (Table 4 row by row, the 4(A)(5) bridge), and most show only totals.
- **The UI has 27 GST pages.** Several answer the same question from different sides (Overview, Home, Close, Returns; Claims, Flow, IMS, Compare).

## 5. The one phase (owner: "a single large phase to cover, error prone")

One phase, built in this order, because each part relies on the one before it. Every part is test-first and the full suite runs between parts. It is committed part by part, and pushed (fork and upstream) when the suite is green.

1. **Ledger map (back end).** `gst/ledgers.py`: `ledger_map(gstin, period)` returns section 1's rows. For each row:
   - books: from the role accounts (`account_roles`);
   - portal: rebuilt from the returns, the typed ECRS / RCM openings, or an imported statement;
   - difference;
   - the issue code that explains the difference.
   
   Cache-first, like `fresh.py`. Read-only. No live GSTN call.
2. **Portal ledger import (P2-1).**
   - A child-less doctype of ledger rows, filled from the portal's Excel download per GSTIN and ledger. The columns are as in the audit's section 5.
   - The month-close step "portal ledgers imported".
   - The ledger map prefers imported rows over rebuilt ones, and says which one it shows.
3. **Steps.**
   - `gst/steps.py`: `steps(gstin, period, figure)` returns an ordered list of `{label, rule, inputs, amount, drill}`.
   - Figures covered: 3.1 per table, 4(A)(1)–(5), 4(B)(1)/(2), 4(C), 4(D)(1)/(2), 6.1 per head (liability, credit used per the set-off order, cash), the ECRS and RCM closings, the interest, and the GSTR-9 8D.
   - Each step's amount must add up to the figure. A test asserts this for every figure, so a step that drifts from the total fails.
4. **New border cases** (from section 3), each its own issue code, test and drill:
   - 18 (86A blocked credit, from the imported ECL);
   - 19 (negative liability statement);
   - 20 (cash deposits against bank challans);
   - 8 (claimed at an amended-away value);
   - 9 (duplicate bill);
   - 10 (head differs from 2B per document);
   - 11 (Bill of Entry against IMPG);
   - 28 (credit note past s.34(2));
   - 29 (debit note 16(4) date);
   - 30 (zero-rated without a valid LUT);
   - 32 (tax on a composition supplier's bill).
   
   Rules whose sources conflict are coded from the portal's advisory, or left amber with the reason.
5. **UI, "less but more".** The 27 pages fold into six places, as tabs. No feature is dropped: the old routes redirect.
   - **Dashboard**: Home, Overview, Close.
   - **Purchases**: Flow, IMS, Claims, Compare, Suppliers, Reversals, ISD, Job work.
   - **Sales**: GSTR-1, Sales, TDS/TCS.
   - **Returns**: GSTR-3B, Returns, Annual, Reconciliations.
   - **Ledgers**: the new ledger map, Ledger, RCM, Portal.
   - **Issues**: Issues, Cases, group views.
   
   Compact stays the default. Every figure opens its steps, then its documents.
6. **Verify.**
   - Full suite, typecheck and build.
   - A headless browser pass over the six places in compact and detailed, on the read-only GGIL preview.
   - Push.

**Error-prone points (each gets a test):**
- set-off heads: CGST never against SGST;
- RCM in cash only;
- a quarterly filer's period;
- a GSTIN with no portal session ("not known", never nil);
- an imported statement overlapping a rebuilt one (no double count);
- a reclaim already in 8B kept out of 8C;
- 3B periods filed late or out of order;
- old routes and bookmarks.

## 6. How many GST accounts: per GSTIN, and common (owner 2026-12-20)

**What the sources say.**
- Tally: 4 tax ledgers (IGST, CGST, SGST, cess), with the GSTIN switched on the voucher. Tally.ERP 9 needed one company per GSTIN.
- Alankit and the CA institute: inward/outward, reverse-charge, ITC-reversal and interest accounts per registration (per state), one per tax head.
- No ICAI standard chart exists. The split below follows the rule that decides it.

**The rule.**
- An account whose balance must tie to a **portal ledger** is kept **per GSTIN**, because each portal ledger is per GSTIN.
- A common account can be split by GSTIN only through the GSTIN on each entry, and one entry without it breaks the tie.
- An account that only collects cost, or that India Compliance posts on every invoice, can be **common** to the company. India Compliance itself allows only one Input, Output and Reverse Charge row per company in GST Settings (`gst_settings.py`, "Duplicate Account Types for each Company"), and tells GSTINs apart by the invoice's Company GSTIN.

**Heads.**
- IGST, CGST and SGST.
- SGST becomes UTGST in a union territory without a legislature, booked in the SGST column.
- Cess only where a supply carries it.
- Below, "×3" means one account per head; add one more per head that carries cess.

### Common to the company (once, whatever the number of GSTINs)

| Account | Count | Note |
|---|---|---|
| Input Tax (India Compliance, "Input") | ×3 | ITC booked on bills, before the claim |
| Output Tax ("Output") | ×3 | tax on sales |
| Input Tax RCM ("Purchase Reverse Charge") | ×3 | RCM tax payable on purchases |
| Sales Reverse Charge, Output Refund | ×3 each, only if used | e-commerce operator under s.9(5); exports with tax paid, refund claimed |
| GST Expense (ITC not available or reversed for good: 17(5), Rules 38/42/43) | 1 | cost, nothing to tie |
| Interest on GST, GST Late Fee, GST Penalty | 1 each | cost; each entry carries the GSTIN |

**Minimum:** 9 tax accounts plus 4 cost accounts, so **13**; **16** with cess.

### Per GSTIN (one set per registration)

| Account (role in Accounts Intelligence) | Count | Ties to | Needed |
|---|---|---|---|
| Electronic Credit Ledger | ×3 | portal credit ledger | always |
| Electronic Cash Ledger (ECAL) | ×3 | portal cash ledger | always |
| Tax Payable | ×3 | liability register; nil after filing | always |
| Unclaimed ITC | ×3 | the register's unclaimed ITC | always (a head with no intra-state purchases may stay unused) |
| ITC reversed, reclaimable | ×3 | ECRS | if Rule 37 / 37A / other 4(B)(2) reversals happen |
| RCM statement | ×3 | RCM Liability/ITC Statement | if the GSTIN pays RCM |
| Negative liability | 1 | Negative Liability Statement | if credit notes can exceed sales in a month |
| GST mismatch suspense | 1 | nil at month end | always |

- **Minimum:** 13 per GSTIN.
- **Full:** 20 per GSTIN, or 27 with cess.
- **ISD GSTIN:** only its credit ledger (×3) for credit received and distributed. It has no cash, payable or unclaimed accounts.

### Totals

| GSTINs | Minimum (13 common + 13 each) | Full (13 common + 20 each) |
|---|---|---|
| 1 | 26 | 33 |
| 2 | 39 | 53 |
| 3 | 52 | 73 |
| 5 | 78 | 113 |
| 9 | 130 | 193 |

**Not needed (they make things messier, not safer):**
- a company-wide "GST Payable" that is posted to;
- company-wide "Unclaimed" accounts next to the per-GSTIN ones;
- accounts per tax rate ("Input IGST 5%"): the rate is on the line already;
- "Receivable" GST accounts.

Groups such as "GST Payable - <state>" over the head accounts are fine, as long as nothing is posted to the group.

**In the app.** These are the roles in Accounts Intelligence Settings → GST Account Roles (`gst/account_roles.py`). "Suggest GST account roles" maps them from the names. The checks L5 and L8–L11 tie each one every month.

## Sources

- [ClearTax: GSTR-3B vs GL reconciliation](https://cleartax.in/s/gstr-3b-vs-gl-reconciliation)
- [ClearTax: accounting entries under GST](https://cleartax.in/s/accounting-entries-under-gst)
- [IndiaFilings: GST ledgers](https://www.indiafilings.com/learn/gst-ledgers)
- [Tally: e-ledger explained](https://tallysolutions.com/gst/e-ledger/)
- [Tally: IMS and GSTR-2B mechanism](https://tallysolutions.com/gst/gst-ims-and-gstr-2b-new-mechanism-to-correct-itc-mismatches-in-gstr-3b/)
- [Tally: GSTR-2B reconciliation mismatches](https://tallysolutions.com/gst/gstr-2b-reconciliation-mismatches-how-to-fix/)
- [ClearTax: IMS vs purchase register](https://cleartax.in/s/ims-vs-pr-gst)
- [CAclubindia: GSTR-2B mismatch playbook 2026](https://www.caclubindia.com/articles/gstr-2b-mismatch-and-itc-protection-the-complete-2026-playbook-55807.asp)
- [GST portal manual: ECL and re-claimed statement](https://tutorial.gst.gov.in/userguide/ledgers/How_can_I_view_the_ITC_balance_as_on_date_.htm)
- [GSTN advisory: ECRS and RCM Liability/ITC statement FAQ](https://www.mahagst.gov.in/public/uploads/gstnadvisory/1768891569_389%20Advisory%20%20FAQ%20on%20Electronic%20Credit%20Reversal%20and%20Re-claimed%20Statement%20%20RCM%20Liability%20or%20ITC%20Statement.pdf)
- [ClearTax: ECRS](https://cleartax.in/s/gst-electronic-credit-reversal-and-reclaimed-statement)
- [ICAI journal: ITC reversal and re-availment](https://cajournal.icai.org/article-details/itc-reversal-and-re-availment-under-gst-gstr-3b-guide)
- [Taxmann: GSTR-9 Table 8A / 8C / 13](https://www.taxmann.com/post/blog/itc-in-gstr-9-table-8a-8c-13)
- [GSTN advisory: Table 8A vs 8C, FY 23-24](https://www.mahagst.gov.in/public/uploads/gstnadvisory/1760530133_307.Advisory%20on%20difference%20in%20value%20of%20Table%208A%20and%208C%20of%20Annual%20Returns%20FY%2023-24.pdf)
- [TaxGuru: GSTR-9/9C reconciliation mistakes](https://taxguru.in/goods-and-service-tax/12-critical-gstr-9-gstr-9c-reconciliation-mistakes-gst-taxpayer-avoid.html)
- [Computax: Rule 37A, FY 2025-26](https://computaxonline.com/blog/post/2026/11/02/gst-rule-37a-itc-reversal-fy-2025-26)
- [ClearTax: Rule 88D / DRC-01C](https://cleartax.in/s/rule-88d-cgst-itc-mismatch-gstr-2b-vs-gstr-3b)
- [Tally: GSTR-1 vs GSTR-3B mismatch](https://tallysolutions.com/gst/how-to-fix-a-mismatch-between-gstr-1-and-gstr-3b/)
- [GST portal FAQ: GSTR-3B](https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm)
- [Frappe docs: GST for multiple branches](https://docs.frappe.io/erpnext/user/manual/en/gst-for-multiple-branches)
- [Tally: set up tax ledgers for GST](https://help.tallysolutions.com/set-up-tax-ledgers-for-gst/)
- [Tally FAQ: one GSTIN per company in Tally.ERP 9](https://help.tallysolutions.com/docs/te9rel64/Tax_India/gst/gst_faq.htm)
- [Alankit: accounting ledgers in GST](https://www.alankitgst.com/blog/accounting-ledgers-in-goods-and-service-tax)
- [CA institute: accounts and records under GST](https://www.cainindia.org/news/4_2018/accounts_and_records_including_accounting_ledgers_under_gst.html)
- [Tally: multi-state, one set of books](https://tallysolutions.com/smart-moves/expert-insights/multi-state-multi-branch-one-set-of-books-what-changes-the-day-you-open-a-second-location/)
- [NACIN: ITC e-book](https://www.nacin.gov.in/Documents/e-Books/ITC-V1-26-03-2025-F3.pdf)
