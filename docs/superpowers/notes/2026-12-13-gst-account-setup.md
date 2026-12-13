# GST accounts: how to set them up, what each one is for (13-12-2026)

Advice for the owner. Nothing in either company's books was changed to write it. Sources:

- the line-by-line audit, section 3 (`2026-12-13-gst-line-by-line-audit.md`);
- GGIL's chart and GL (`_ggil_local`, read-only SELECTs, and a dry run of the app's own "Suggest GST account roles" on it);
- K.G. Overseas' account names as the owner listed them (its books are not on this bench).

Owner's question: "there are some lines like GST PAYABLE, Unclaimed CGST/SGST/IGST, GST Expense … either tell me how to setup, or if not built properly know if we're overdoing stuff".

## 0. Short answer

1. **The chart is not overdone.** One credit ledger, cash ledger and payable account per GSTIN and head is the standard. It is the only way the books can be tied to the portal per registration. Very few charts have it.
2. **It is used only half-way.**
   - The credit ledger accounts are filled once a year. On 31-03-2026 GGIL moved Input Tax into them: ACC-JV-2026-05663 / 05664 / 05666.
   - The cash ledger accounts have never had an entry. Cash goes through one company-wide "GST PAYABLE", sometimes with no GSTIN.
   - Differences go to a suspense with no head ("ITC Mismatch Books Vs 3B-<state>"). At year end they are written off to GST Expense with no GSTIN: ACC-JV-2026-05677, ₹12,73,052.96.
3. **The real excess is the company-wide duplicates and the legacy accounts.** See section 5: GST PAYABLE, Un-Claimed GST, Unclaimed <head> with no state, Gst Payable … Old, Gst Balance, Input Igst Rcm 5%. Move their balances to the per-GSTIN accounts, then disable them. Never delete.
4. **The app now knows the roles** (Accounts Intelligence Settings → GST Account Roles):
   - It suggests them from the names ("Suggest GST account roles"). Mapping them is one click. The Home setup card has the same action.
   - Books ITC of a GSTIN is now Input + Unclaimed + Electronic Credit Ledger together, so the year-end move no longer shows as a gap in the credit ledger check (L5) or GSTR-9C 12A.
   - The role accounts are checked against the returns and the register every month (L8–L11, section 7).
5. **India Compliance's own accounts stay where they are.** These are Input Tax, Output Tax and the reverse-charge accounts in GST Settings. IC posts invoices to them, and they are never mapped as roles.

## 1. The standard flow with this chart

Per GSTIN. Every journal entry carries **Company GSTIN**; an entry without it cannot be tied to a return.

| # | Event | Entry | Return line |
|---|---|---|---|
| 1 | Purchase, forward charge | Dr expense / stock; Dr **Input Tax <head>** (IC posts it). Ineligible tax (17(5)) goes to the expense by IC, not to Input. | ITC booked, pending claim |
| 2 | At the 3B, ITC not claimable this month (not in GSTR-2B, IMS pending, deferred, Rule 37 unpaid) | Dr **Unclaimed <head>-<state>** / Cr Input Tax <head> | the register's "Unclaimed" |
| 3 | At the 3B, ITC claimed | Dr **Electronic Credit Ledger-<head>-<state>** / Cr Input Tax <head> (and Cr Unclaimed for a late claim) | 4(A), 4(C) |
| 4 | Sale | Cr **Output Tax <head>** (IC posts it) | 3.1(a) / (b) |
| 5 | Filing, set-off (6.1) | Dr Output Tax <head> (6.1 liability other than RC); Cr ECL <credit head> (credit used, by the head GSTN keys say); Cr **<head> Payable - <state>** (cash part) | 6.1 |
| 6 | Cash deposit (PMT-06, CPIN) | Dr **ECAL-<head>-<state>** / Cr Bank, by minor head (tax, interest, fee, penalty) | cash ledger credit |
| 7 | Cash used on filing / DRC-03 | Dr <head> Payable (tax), Interest on Gst Liability, GST Late Fee, GST Penalty / Cr ECAL-<head> | 6.1 cash, 5.1, DRC-03 |
| 8 | RCM purchase | Dr expense; Dr Input Tax <head> (ITC); Cr **Input Tax <head> RCM** (IC's "Purchase Reverse Charge" = the RCM payable) | 3.1(d), 4(A)(2)/(3) |
| 9 | RCM tax paid (cash only, s.49(4)) | Dr Input Tax <head> RCM / Cr ECAL-<head>. Mirror the portal's RCM statement in **E-RCM-<head>-<state>**: Dr on 3.1(d) paid, Cr on 4(A)(2)/(3) claimed. | RCM liability / ITC statement |
| 10 | Credit notes more than supplies in a month | Dr **Output GST Negative Liability-<state>** / Cr Output Tax. Next month, when the portal adjusts it: Dr Output Tax / Cr Negative Liability. | negative liability statement, 6.1 |
| 11 | Temporary reversal (Rule 37 at 180 days, Rule 37A, s.16(2)(b)/(c)) | Dr **ITC reversed – reclaimable** (the ECRS mirror) / Cr ECL; interest (s.50, 18%) to Interest on Gst Liability | 4(B)(2), ECRS |
| 12 | Reclaim once paid / received | Dr ECL / Cr ECRS mirror | 4(A)(5) + 4(D)(1) |
| 13 | Permanent reversal (Rules 38 / 42 / 43; 17(5) taken in 4(A)) | Dr **GST Expense** / Cr ECL (or Cr Input when never claimed) | 4(B)(1) (Circular 170/02/2022) |
| 14 | GST TDS / TCS credit | Dr GST TDS/TCS Receivable / Cr Debtors; once accepted on the portal: Dr ECAL / Cr Receivable | 2A TDS / TCS, cash ledger |
| 15 | Demand, interest, penalty (DRC-07, DRC-03) | Dr GST Penalty / Interest on Gst Liability / tax (Payable, or GST Expense if not recoverable) / Cr ECAL | `GST Case` paid |

Rules of thumb the app now checks:
- Input Tax <head> is nil after each 3B move. Unclaimed equals the register's unclaimed ITC.
- ECL equals the portal's credit ledger. Output Tax is nil after the set-off.
- Payable takes the cash part of 6.1 and is nil after payment. The suspense is nil.

## 2. The roles in the app

Accounts Intelligence Settings → **GST Account Roles**: one row per GSTIN, role, head and account.

| Role | Head | One GSTIN only | What the app does with it |
|---|---|---|---|
| Electronic credit ledger | per head | yes | books ITC (with Input and Unclaimed); closing against the credit ledger rebuilt from the filed returns (L8) |
| Unclaimed ITC | per head | yes | books ITC; closing against the register's unclaimed ITC (L9) |
| Electronic cash ledger | per head | yes | mapped; no portal cash ledger to compare yet (IC has no API; import planned, audit P2-1) |
| Tax payable | per head | yes | credits by the set-off against 6.1 cash other than RC (L10); a set-off through it is credit used |
| RCM statement | per head | yes | mapped; portal RCM closing not fetched yet (P2-1) |
| Negative liability | per head or All | yes | balance shown; the carried figure is not read from the return yet (P1-1) |
| ITC reversed, reclaimable | per head or All | yes | mapped (ECRS closing not fetched yet) |
| ITC reversed, permanent | All or per head | may serve every GSTIN | mapped |
| Interest / Late fee / Penalty | All or per head | may serve every GSTIN | mapped |
| Mismatch suspense | All or per head | may serve every GSTIN | must be nil (L11) |
| Internal non-GST transfer | All | may serve every GSTIN | mapped (P3-4: documents within one GSTIN) |

The settings refuse:
- an account in two roles, or under two heads;
- a GSTIN that is not the company's;
- an "All" head where the portal keeps the ledger per head;
- a group account;
- one of India Compliance's GST Settings accounts;
- a GST TDS / TCS receivable.

## 3. GGIL — what each account should be (from the dry run of "Suggest" on its chart)

GSTINs: 06AANCR5086K1ZR Haryana (Faridabad), 07AANCR5086K1ZP Delhi, 09AANCR5086K1ZL Uttar Pradesh (Hathras, Lucknow).

The suggestion has 59 rows, nothing it cannot place, 19 redundant or unclear accounts and 21 under the wrong root type.

| Account(s) | Role | Balance today |
|---|---|---|
| Electronic Credit Ledger-<I/C/S>GST-<HR/DL/UP> (9) | Electronic credit ledger, per head and state | one entry each (31-03-2026). HR 25,27,194 / 10,94,987 / 12,51,534; DL 1,95,251 / 2,76,892 / 2,76,892; UP 3,39,874 / 1,83,735 / **65,56,585** |
| Electronic Cash Ledger-<head>-<state> (9) | Electronic cash ledger | **never used** |
| Unclaim <head> <HR/DL/UP> (9) | Unclaimed ITC | HR 4,88,591 / 1,49,626.64 / 1,49,626.64; DL 1,678 / 12,332 / 12,332; UP 5,88,901 / 1,06,977 / 1,06,977 |
| C / I / S Gst Payable - Delhi, - Faridabad; Cgst / Igst / Sgst Payable - Hathras | Tax payable, per head | Faridabad CGST and SGST 1,75,297.53 Dr each, IGST 1,39,988.12 Cr; Hathras IGST 2,69,840.65 Cr |
| IGST Payable-HR | Tax payable IGST (HR): a **duplicate** of I Gst Payable - Faridabad | nil |
| GST Negative Liability-DL / -HR | Negative liability (All) | DL 3,569.50; HR 29,492.10 |
| ITC Mismatch Books Vs 3B-<state> | Mismatch suspense | nil after ACC-JV-2026-05677 |
| Opening GST Mismatch | Mismatch suspense (every GSTIN) | 30,230.60 Cr: not nil |
| GST Expense | ITC reversed, permanent (every GSTIN; also IC's default GST expense) | 13,01,271.96 |
| GST Late Fees | Late fee (every GSTIN) | 650 |
| GST Penalty-HR / -UP | Penalty | 25,000 / 17,334 |
| Internal Non GST Purchase / Sales | Internal non-GST transfer | — |

Points to look at before mapping:

- **UP's credit ledger SGST 65,56,585 against CGST 1,83,735.** The Input Tax balances before the move were the same: SGST 65,59,735, CGST 1,86,885. The monthly set-off journals took far more CGST credit than SGST credit; Feb-26 ACC-JV-2026-05057 took CGST 1,06,07,697 against SGST 42,34,847.
  - Using CGST credit for IGST ahead of SGST credit is allowed.
  - But SGST credit can pay only SGST and IGST, so check the balance against the portal's credit ledger before relying on it.
- **Faridabad's payables run in the wrong direction.** Credit used is booked as Dr Payable / Cr Input (ACC-JV-2026-05313), and output as Cr Payable / Dr Output. The app now counts the first as credit used, so 12A and L5 are right. Still, a payable with a debit balance (1.75 lakh) is either cash paid twice or a set-off booked twice: L10 will show which month.
- **Cash.** GST cash is paid from the bank straight to a payable, never through the cash ledger accounts.
  - Since April 2026 most payments go to the company-wide "GST PAYABLE - GGIL", which has a balance of 5,23,810 Dr. Four of them have no GSTIN: ACC-JV-2026-03031 / 03172 / 03524 / 05731.
  - Hathras and HR also pay their own head payables (e.g. ACC-JV-2025-00307-1).
  - They should go Bank → ECAL-<head>-<state> (PMT-06), then ECAL → Payable on filing.
- **RCM payable not cleared** (IC's "Input Tax <head> RCM"): CGST −3,80,810.18, SGST −3,80,810.18, IGST −66,877.85 (audit 3.1). Hathras moves RCM to "Igst Payable - Hathras" and pays it from the bank: fine, but the RCM account must then be nil.

## 4. K.G. Overseas — from the names (map with "Suggest" on its site)

| Account | Role |
|---|---|
| Electronic Credit Ledger-<IGST/CGST/SGST>-<state> | Electronic credit ledger |
| ECAL-<head>-<state> | Electronic cash ledger |
| E-RCM-<head>-Delhi | RCM statement (Delhi only; add for other states when RCM arises there) |
| <head> Payable - <state> | Tax payable |
| GST Payable - <state> | keep as the **group** over the three head payables; post nothing to it |
| Gst Payable - <state> Old | legacy: move the balance to <head> Payable - <state>, then disable |
| Unclaimed IGST-<state>; Unclaimed CGST-Delhi, Unclaimed SGST-Delhi | Unclaimed ITC (other states need CGST / SGST unclaimed accounts once they hold intra-state ITC) |
| Output GST Negative Liability-<state> | Negative liability |
| Input Tax / Output Tax / … RCM | India Compliance (GST Settings): no role |
| GST Expense | ITC reversed, permanent |
| GST Penalty; Interest on Gst Liability | Penalty; Interest (add a GST late fee account) |
| Opening Gst Liability Mismatch(-Faridabad) | Mismatch suspense: clear against the April-2025 opening reconciliation, then disable |
| Un-Claimed GST, Gst Balance, GST Payable / Gst Payable A/c / Igst Payable A/c (company-wide) | redundant (section 5) |
| Input Igst Rcm 5% | legacy, rate-specific: move to Input Tax IGST RCM |
| Gst Reverse Ac | unclear: map as "ITC reversed, reclaimable" if it holds Rule 37 / 37A reversals; else move to GST Expense |

Where one state has more than one GSTIN (K.G. has an ISD in Delhi, 07AAJCK9474A2ZC), the name cannot say which GSTIN an account belongs to. "Suggest" lists it as "cannot be placed" for a person to map. The checklist item stays open until it is mapped.

## 5. Redundant or legacy (GGIL; the same pattern at K.G.) — move the balance, then disable; never delete

| Account | Why | Move to |
|---|---|---|
| GST PAYABLE - GGIL (5,23,810 Dr) | company-wide, every head, payments without GSTIN | ECAL / <head> Payable of each GSTIN |
| Unclaimed IGST - GGIL (21,343.41, HR entry ACC-JV-2026-05280-1), Unclaimed CGST / SGST - GGIL (nil) and their group Un - Claimed GST | company-wide copies of the state Unclaim accounts | Unclaim <head> <state> |
| IGST Payable-HR | duplicate of I Gst Payable - Faridabad | I Gst Payable - Faridabad |
| CGST / SGST / IGST Receivable - GGIL | no GST role fits; only opening entries of 01-04-2025, now nil | disable |
| Output Tax <head> Refund - GGIL | never used | disable |
| Gst Payable - <place>, Gst Payable A/c, Gst Payable-HR, GST - Payable (groups) | groups: keep them as groups only, with no postings | — |

Disabling keeps the history. An account with a balance must first be moved to nil by a journal entry carrying the GSTIN.

## 6. Wrong classification on GGIL

- ITC-type accounts belong under **Assets**: Input, Electronic Credit / Cash Ledger, Unclaimed, the ECRS mirror, and Negative liability as an amount carried forward.
- Output, the RCM payable and tax payable belong under **Liabilities** (Duties and Taxes).
- Interest, late fee, penalty and GST expense belong under **Indirect Expenses**.

| Account | Is under | Belongs under |
|---|---|---|
| Output Tax CGST / SGST / IGST (IC) | Asset ("GST - Payable" in Tax Assets) | Liability |
| Input Tax <head> RCM (IC Purchase Reverse Charge) | Asset ("GST - Payable") | Liability |
| Unclaim <head> <state> (9) | Liability (Duties and Taxes) | Asset (with Input) |
| C / I / S Gst Payable - Delhi; Cgst / Igst / Sgst Payable - Hathras | Asset ("Gst Payable - Delhi / Hathras" under "GST - Payable") | Liability |

Fix: change the Parent Account to the right group. ERPNext takes the root type from the parent. Do it with the auditor's agreement, because past balance sheets regroup. "Gst Payable - Faridabad" is already under a Liability group.

## 7. What the app checks now (per GSTIN and filed GSTR-3B)

- **L5 / GSTR-9C 12A.** Books ITC is Input + Unclaimed + Electronic Credit Ledger of the GSTIN. Moves between them change nothing. A set-off from the credit ledger account, or through a tax payable account, is credit used. Journal entries on these accounts in a locked period are blocked like Input ones.
- **L8.** Credit ledger accounts' closing (period end, plus entries up to the filing date) against the credit ledger rebuilt from the filed returns: opening + 4(C) − 6.1 credit used. The issue is raised at the latest period, naming the first period it differed in.
- **L9.** Unclaimed accounts against the register's ITC booked and not claimed up to the return.
- **L10.** Tax payable credited by the period's set-off against 6.1 tax paid in cash other than reverse charge. Payments from the bank or the cash ledger are left out.
- **L11.** Mismatch suspense not nil.
- **Not known, said so:**
  - every line whose role is not mapped;
  - the credit ledger without its opening (D12);
  - a return whose 6.1 cannot be read;
  - the negative liability carried (6.1's adjustment column is not read yet);
  - the cash ledger and the RCM statement (no portal data yet).
- Every figure opens its documents (drill), and the setup checklist has "GST account roles mapped".

## 8. Setting it up — in order

1. Accounts Intelligence Settings → **Suggest GST account roles**. Read the dialog: the rows to map, those it cannot place, the redundant ones and the misclassified ones.
2. Press **Map the N rows**. Add the ones it could not place by hand, in the GST Account Roles table.
3. Enter the credit ledger opening per GSTIN on the Credit ledger page (from the portal at the start period). L8 needs it.
4. With the auditor: fix the parents in section 6, then move the balances of section 5 (journal entries with the GSTIN) and disable those accounts.
5. From the next return on, book steps 2, 3, 5 and 7 of section 1 every month, dated within the period or on the filing day, never only at year end. L8 to L11 then stay clear, and any difference points to the month and the documents.
