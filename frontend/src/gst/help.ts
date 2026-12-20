// The help guide, in one place: what each page is for and what to do on it, what each duty of the compliance
// calendar means, the yearly calendar by cycle, and a glossary. Plain words for an accountant; the law is named where
// it decides something. Edit the text here; the pages and the calendar read it by key.

export interface HelpEntry {
  title: string;
  /** One line: what it is for. */
  what: string;
  /** What to do, in order. */
  steps: string[];
  /** The law or rule behind it, when one decides it. */
  rule?: string;
  /** What the system does by itself here. */
  auto?: string;
}

/** Each page's "What to do here", by the path after /gst (home is ""). */
export const PAGE_HELP: Record<string, HelpEntry> = {
  "": {
    title: "Dashboard",
    what: "Is GST in order: what is due next, books vs portal vs IMS, and the few things that need you.",
    steps: [
      "Pick the GSTIN (by its state) and the period at the top: every page shows that GSTIN and period. The Dashboard shows the last month of the period.",
      "Start with \"Now\": the duty due soonest. Its button opens the page that does it.",
      "\"Month flow\" shows the month being filed for every GSTIN, step by step from portal data to the GST ledgers. A cell opens the page that does that step; the arrows move a month.",
      "Then \"Needs you\": what the autopilot could not settle, one button each. A notice or application due soon shows as one line above it.",
      "The compliance calendar is as of today, whatever the period: it lists only steps that need action; done ones fold into one line.",
      "\"Finish setting up\" lists only what is not done yet: one button or link each. It goes away when all is done.",
      "On the purchases line, \"Why posting month ≠ claim month\" walks from the ITC of the bills posted in the month to the ITC claimed in its return.",
    ],
    auto: "The autopilot links exact matches, accepts them in IMS and uploads them, claims ready bills and drafts reversals, every hour.",
  },
  "compare:type": {
    title: "Compare by type",
    what: "Purchases or sales split by type: goods, services, capital goods, branch transfers, reverse charge, imports (sales: exempt, exports, SEZ).",
    steps: [
      "Each line is the books against GSTR-2B (purchases) or the filed GSTR-1 (sales), where the portal says it.",
      "Open a figure for its documents; open a line to see those documents in Compare.",
      "A branch transfer is a document between two GSTINs of the company's own PAN: check them on Branch transfers.",
    ],
  },
  "compare:transfers": {
    title: "Branch transfers",
    what: "Invoices one of your GSTINs raised on another of your GSTINs, against the bills the receiving GSTIN booked.",
    steps: [
      "Each line is one pair: sender to receiver, for the month shown.",
      "Sent and booked should be equal. A difference or an unmatched document means one side is missing or differs: open it for the documents.",
      "Book the missing bill at the receiver, or correct the invoice at the sender.",
    ],
    rule: "Supplies between distinct persons (s.25(4), Schedule I) are taxable even within one company; the receiver claims the credit like any other bill.",
  },
  "compare:2a": {
    title: "Compare with GSTR-2A",
    what: "Every supplier document in GSTR-2A (it keeps changing as suppliers file), with its GSTR-2B, books and IMS status.",
    steps: [
      "\"2A only\": in GSTR-2A but not in your GSTR-2B yet: the supplier filed late or after the cut-off; it moves into a later GSTR-2B.",
      "Use it to chase what is coming; claim only from GSTR-2B.",
    ],
    rule: "ITC follows GSTR-2B (s.16(2)(aa), Rule 36(4)); GSTR-2A is for information.",
  },
  compare: {
    title: "Compare",
    what: "Each document in your books next to the supplier's (GSTR-2B / IMS) or your filed GSTR-1.",
    steps: [
      "Gaps only is the default: matched rows are hidden.",
      "Use the chips (Claimable, Needs fix, Follow up, Reversal due) to narrow the list.",
      "Open a row to fix the bill, link it, or set its IMS action. \"Apply suggested IMS action\" sets every row's at once.",
      "By supplier shows who to follow up; the email lists their missing documents.",
    ],
    rule: "ITC needs the supplier's document in GSTR-2B (s.16(2)(aa)); IMS decides what goes into it.",
  },
  ims: {
    title: "IMS",
    what: "The Invoice Management System: accept, reject or keep pending each supplier document before GSTR-3B.",
    steps: [
      "Decide: Accept what matches your bill, Pending what you are checking, Reject what is not yours.",
      "Upload: send the decisions to the portal.",
      "If GSTR-2B was already generated, regenerate it on Portal data so it carries the decisions.",
    ],
    rule: "A document left without action is taken as accepted when GSTR-2B is generated (14th).",
    auto: "Exact matches are accepted and uploaded by the autopilot; Reject and Pending are always yours.",
  },
  claims: {
    title: "Claims",
    what: "The ITC claim register: which bill is claimed in which GSTR-3B, and why the others are not.",
    steps: [
      "Ready: bills whose supplier document is in GSTR-2B and accepted. Claim them in the open return.",
      "Stuck: what each bill waits for (portal, IMS, a fix). Defer one with a reason if it should wait.",
      "Missed: bills of filed returns not claimed. Claim them late while the 16(4) limit allows (30 November, or the annual return if earlier).",
    ],
    rule: "Section 16(4): ITC of a year can be claimed until 30 November after the year, or the date its annual return is filed if earlier (Finance Act 2022).",
    auto: "Ready bills are claimed by the autopilot in their open period.",
  },
  flow: {
    title: "Claim flow",
    what: "One return on one screen: every bill and supplier document at the step it has reached, from match to GSTR-3B.",
    steps: [
      "Work the cards left to right. A card's number is what is left at that step; its list has the action that moves each row on.",
      "Match, then decide in IMS (accept, reject, keep pending), then upload the decisions to the portal.",
      "GSTR-2B is what the portal lets you claim: it comes on the 14th of the next month. Pull it once it is out.",
      "Claim what is ready. GSTR-3B is what you claim and pay: the last card lists the bills in this return, and Unclaim takes one out.",
    ],
    rule: "Section 16(2)(aa): ITC can be claimed only on what the supplier reported and GSTR-2B carries.",
    auto: "Work left from an earlier month stays in the flow until it is done.",
  },
  rcm: {
    title: "Reverse charge",
    what: "The tax you pay in place of the supplier, return by return: in the books, in GSTR-2B and in 3.1(d) as filed.",
    steps: [
      "Short: reverse-charge tax in the books of a filed return that its 3.1(d) does not have. Add it to 3.1(d) of the next return and pay it in cash, with interest.",
      "Booked after filing: a bill booked after its return was filed. No later return picks it up by itself.",
      "No bill: a supplier reported a document under reverse charge and the books have no bill for it. Book it, or link its bill.",
      "No tax: a bill ticked reverse charge that carries no tax. Untick it if the supply is exempt.",
    ],
    rule: "Section 9(3) and 9(4): the recipient pays the tax. Pay it in cash in 3.1(d) and take its credit in 4(A)(3) of the same return (4(A)(2) for an import of services). GSTR-2B shows registered suppliers only.",
  },
  suppliers: {
    title: "Suppliers",
    what: "Supplier by supplier: books ITC vs GSTR-2B, what is missing, and whether they filed.",
    steps: ["Sort by the difference.", "Email the supplier its missing-in-2B list (one click, logged)."],
  },
  sales: {
    title: "Invoices & HSN",
    what: "Your sales documents ready for GSTR-1: e-invoice, e-way bill and HSN checks.",
    steps: ["Fix each document listed before filing GSTR-1.", "HSN summary: the codes and quantities GSTR-1 table 12 needs."],
    rule: "An e-invoice must be reported within 30 days when turnover is ₹10 crore or more.",
  },
  gstr1: {
    title: "GSTR-1",
    what: "Your filed GSTR-1 against the books, period by period.",
    steps: [
      "Due the 11th (quarterly: the 13th after the quarter).",
      "Open a period: table by table (4A, 4B, 5, 6A…), books against filed, then each document that differs.",
      "Amend a difference in the next GSTR-1.",
    ],
    rule: "Amendments of a year are allowed until 30 November after the year, or the date its annual return is filed if earlier (s.37(3)).",
  },
  gstr3b: {
    title: "GSTR-3B",
    what: "The return's figures to file, and the filed return tied to the books table by table.",
    steps: [
      "Before filing: tax payable (3.1), ITC (Table 4), reversals (4B), interest and late fee (5.1), set-off (6.1).",
      "After filing: each table filed vs books. Explain or fix what differs.",
    ],
    rule: "Due the 20th (quarterly: 22nd / 24th by state). Interest at 18% on tax paid late (s.50).",
  },
  reconciliations: {
    title: "Reconciliations",
    what: "Each statement walks from one figure to another, line by line, and ends at the difference nothing explains.",
    steps: [
      "Read a statement top to bottom: the start figure, what is added and taken off, the end figure.",
      "Green \"Nil\": explained to the rupee. Red: an unexplained difference: open its lines' figures for the documents and fix the cause.",
      "\"Not known\": a figure is missing (such as a return not filed or not downloaded): it says which.",
      "Keep the statements nil before you close the month: Month close checks them.",
    ],
    rule: "These are the statements an auditor asks for at GSTR-9 / 9C: books, GSTR-1, GSTR-3B and GSTR-2B tied to each other.",
  },
  cases: {
    title: "Notices & applications",
    what: "Every GST notice, order and application of the company: where it stands, when it is due, what is demanded and paid.",
    steps: [
      "New: record a notice, order or application (reference number, form, due date, the demand per head). It opens in Desk.",
      "Due dates show here and on the Dashboard: red when overdue, amber in the next seven days.",
      "When paid (DRC-03 or the cash ledger), enter the payment and whether the tax paid is claimable as ITC or an expense.",
      "Close it with the outcome: in favour, against or partly.",
    ],
    rule: "Reply by the date in the notice; an order can be appealed (APL-01) within three months of it (s.107).",
  },
  close: {
    title: "Month close",
    what: "One return period, step by step, from portal data to the tie-out.",
    steps: ["Work the steps top to bottom; each says what is open and links to where it is done.", "A period is closed when every step is done."],
  },
  ledger: {
    title: "Credit ledger",
    what: "The electronic credit ledger as the filed returns move it, against the books; and your GST accounts after each return.",
    steps: [
      "Enter the opening once.",
      "Each filed return adds its 4(C) and takes its 6.1 set-off.",
      "GST role accounts: the credit ledger, unclaimed ITC, tax payable and suspense accounts mapped to this GSTIN, after each filed return, against what the return or the claim register says they should be. Open a figure for its entries.",
      "Not mapped yet: review the roles the account names suggest (the button on the card, or Finish setting up on the Dashboard).",
    ],
    rule: "Keep one account per GSTIN and head for each ledger the portal keeps (credit, cash, RCM): then each balance can be checked against that registration's returns.",
  },
  reversals: {
    title: "Reversals",
    what: "ITC to reverse: temporary (Rule 37 unpaid at 180 days, 37A supplier not filing) and permanent (Rules 42 / 43, 17(5)).",
    steps: [
      "Reclaimable: credit reversed earlier (last year too) that can come back now. The chip opens them; book the reclaim.",
      "Due rows: book the reversal (a journal entry) in the open return's 4(B).",
      "Rule 37: the reversal is paid with interest; once the bill is paid, reclaim the credit.",
      "Rules 42 / 43: monthly, then the year's final figure before the September return (any excess with interest from 1 April).",
    ],
    auto: "The autopilot drafts the journal entries; a person submits them.",
  },
  returns: {
    title: "Returns",
    what: "Every month and GSTIN: GSTR-1, GSTR-3B and GSTR-9, filed or not, books vs filed.",
    steps: ["Red: overdue or differing. Open a cell for its page."],
  },
  annual: {
    title: "Annual (GSTR-9 / 9C)",
    what: "The year's annual return built from the filed returns and the books, and its reconciliation.",
    steps: ["Recompute the year.", "Settle each open check.", "File GSTR-9 (and 9C above ₹5 crore) by 31 December."],
  },
  portal: {
    title: "Portal data",
    what: "What has arrived from the GST portal, month by month, and the portal login.",
    steps: [
      "Log in with the OTP when the session has expired: nothing is fetched without it.",
      "Pull now fetches IMS, GSTR-2B and filed returns at once.",
      "Regenerate 2B after IMS actions were uploaded since it was generated (from the 14th until GSTR-3B is filed).",
    ],
  },
  issues: {
    title: "Issues",
    what: "Every check that is not fine, by area: fix it, or explain it with a reason.",
    steps: ["Red first.", "An explanation keeps the item listed, marked Explained."],
  },
  overview: { title: "Overview", what: "The older summary page, kept for its links.", steps: [] },
  isd: {
    title: "ISD",
    what: "Credit distributed by an Input Service Distributor (GSTR-6) and received from one.",
    steps: [
      "ISD registration: each ISD GSTIN, and every GSTIN of your PAN that is not counted, with why (such as its address disabled or not linked to the company). Fix the address to count it.",
      "Several GSTINs and no ISD: common services (audit, legal, IT, advertising, head-office rent) must come through one from 1 April 2025.",
      "Match each ISD invoice with its credit.",
    ],
    rule: "Section 20 as substituted from 1 April 2025, rule 39: the ISD distributes the credit in the month, pro rata to each unit's turnover of the previous year; GSTR-6 by the 13th.",
  },
  tdstcs: {
    title: "TDS / TCS credits",
    what: "GST deducted by a government buyer (TDS, GSTR-7) or collected by an e-commerce operator (TCS, GSTR-8), as the portal credits it, against the receivable accounts in the books; and each operator's GSTR-8 against your GSTR-1 Table 14(a).",
    steps: [
      "Set the TDS and TCS receivable accounts once in Accounts Intelligence Settings (Desk): until then the books' side is not known.",
      "Portal more than the books: book the credit to the receivable account in the month the portal shows it.",
      "Books more than the portal: ask the deductor or the operator to file or correct GSTR-7 / GSTR-8. This is judged only once the month's GSTR-2A has settled.",
      "Open a TCS row for its operators: Table 14(a) in the books and in the filed GSTR-1 against what the operator reported in GSTR-8.",
      "Where they differ: correct Table 14(a) in the next GSTR-1 (Table 14A), or ask the operator to amend GSTR-8.",
      "Accept the credit on the portal (TDS and TCS credit received) so it reaches the cash ledger.",
    ],
    rule: "CGST Act sections 51 (TDS) and 52 (TCS); GSTR-1 Table 14(a) for supplies through an operator that collects TCS.",
  },
  jobwork: {
    title: "Job work (ITC-04)",
    what: "Goods sent to job workers and back, for ITC-04.",
    steps: [
      "Goods not back within a year (capital goods: three years) are treated as supplied: pay tax on them.",
      "File ITC-04 (half-yearly above ₹5 crore turnover, else yearly) and mark it filed here.",
    ],
    rule: "Section 143 and Rule 45.",
  },
};

/** The compliance calendar's duties, by key (a month close step is "close.<step>"). */
export const DUTY_HELP: Record<string, HelpEntry> = {
  "close.portal": {
    title: "Portal data",
    what: "GSTR-2B, IMS and filing status downloaded for the period.",
    steps: ["Log in with the OTP if asked.", "Pull now on Portal data."],
    auto: "Pulled every hour with a valid session.",
  },
  "close.sales": {
    title: "Sales documents ready",
    what: "E-invoice, e-way bill and HSN issues of the period's sales.",
    steps: ["Fix each document listed on Invoices & HSN before GSTR-1."],
  },
  "close.gstr1": {
    title: "GSTR-1",
    what: "File GSTR-1, then compare it with the books.",
    steps: ["File on the portal by the 11th (quarterly: the 13th).", "Differences go in the next GSTR-1 as amendments."],
  },
  "close.matched": {
    title: "Purchases matched",
    what: "Every bill has its supplier document, and every document its bill.",
    steps: ["On Compare: link, fix the bill, or book the missing bill.", "Follow up suppliers whose documents are missing."],
    auto: "Exact matches are linked by the autopilot.",
  },
  "close.ims": {
    title: "IMS decided and uploaded",
    what: "Every supplier document has its IMS action, and the actions are on the portal.",
    steps: ["Decide on IMS.", "Upload.", "Regenerate GSTR-2B if it was generated before the upload."],
    auto: "Exact matches are accepted and uploaded by the autopilot.",
  },
  "close.claims": {
    title: "ITC claimed, reversals booked",
    what: "Ready bills claimed in this return; reversals of the period booked.",
    steps: ["Claims: claim the Ready tab.", "Reversals: book what is due."],
    auto: "Ready bills are claimed and reversals drafted by the autopilot.",
  },
  "close.others": {
    title: "Other returns",
    what: "Job work, ISD and TDS / TCS items of the period.",
    steps: ["Open the area with the most items."],
  },
  "close.filed": {
    title: "GSTR-3B filed",
    what: "File the period's GSTR-3B with the figures shown.",
    steps: ["Check tax payable, ITC and cash to pay on the GSTR-3B page.", "Pay and file on the portal by the due date."],
    rule: "Late: interest at 18% a year on the tax paid in cash (s.50) and a late fee per day.",
  },
  "close.tieout": {
    title: "Tie-out",
    what: "The filed return, table by table, agrees with the books.",
    steps: ["Explain or fix each table that differs.", "Lock the period when it ties."],
  },
  earlier: {
    title: "Earlier returns",
    what: "GSTR-3B of earlier periods not shown filed.",
    steps: ["Open Month close at the oldest; file or mark them filed (Portal data refreshes the status)."],
  },
  iff: {
    title: "IFF",
    what: "Quarterly filers may upload a month's B2B invoices so buyers get the credit early.",
    steps: ["Optional: upload by the 13th, or report them in the quarter's GSTR-1."],
  },
  pmt06: {
    title: "PMT-06",
    what: "Quarterly filers pay months 1 and 2's tax by challan.",
    steps: ["Pay by the 25th: 35% of the last quarter's cash tax, or the month's own tax."],
    rule: "Proviso to s.39(7) and Notification 85/2020-Central Tax (the QRMP option itself is Rule 61A).",
  },
  qrmp: {
    title: "Monthly or quarterly",
    what: "Aggregate turnover up to ₹5 crore may file GSTR-1 and GSTR-3B quarterly (QRMP).",
    steps: ["Choose on the portal: the option for a quarter is open from the 1st of the second month of the quarter before it to the last day of the quarter's first month."],
    rule: "Rule 61A(1).",
  },
  itc04: {
    title: "ITC-04",
    what: "Goods sent to and received back from job workers.",
    steps: ["File on the portal: half-yearly by 25 Oct and 25 Apr above ₹5 crore turnover, else yearly by 25 Apr.", "Mark it filed on Job work."],
  },
  rule37: {
    title: "Rule 37",
    what: "ITC of a bill not paid within 180 days of its date is reversed, with interest, in the return of the period after day 180; reclaimed once paid.",
    steps: ["Pay bills before day 180 to keep the credit.", "Book the reversal of those past it on Reversals; reclaim when paid."],
    rule: "Second proviso to s.16(2) and Rule 37(1), as amended by Notification 19/2022-Central Tax.",
  },
  rule37a: {
    title: "Rule 37A",
    what: "Credit on a bill whose supplier had not filed its GSTR-3B by 30 September after the year is reversed by 30 November; not reversed by then, it is payable with interest (s.50).",
    steps: ["Check suppliers' filing (GSTR-2A).", "Book the reversal on Reversals; reclaim once the supplier files."],
    rule: "Rule 37A.",
  },
  gstr6: {
    title: "GSTR-6",
    what: "An Input Service Distributor files GSTR-6 by the 13th and distributes its credit by ISD invoices.",
    steps: ["File on the portal; see the ISD page for the credit distributed and received."],
  },
  gstr9: {
    title: "GSTR-9 / 9C",
    what: "The annual return (and the reconciliation statement above ₹5 crore turnover).",
    steps: ["Work it out on Annual; settle the open checks.", "File by 31 December after the year."],
    rule: "Section 44 and Rule 80.",
  },
  itc_16_4: {
    title: "Section 16(4)",
    what: "The last day to claim a year's ITC: 30 November after the year, or the date its annual return is filed if earlier.",
    steps: [
      "Claim the year's unclaimed bills in a return filed by then: October's GSTR-3B, or a quarterly filer's Jul – Sep return.",
      "A bill posted before the GST start period: confirm it was claimed in an earlier return, or record it as lost.",
    ],
  },
  rule42: {
    title: "Rules 42 / 43",
    what: "Common credit used for exempt supplies is reversed monthly, then trued up for the year.",
    steps: ["Work out the year's figure and book the difference before the September return."],
  },
  lut: {
    title: "LUT",
    what: "Exports and SEZ supplies without IGST need a Letter of Undertaking each year.",
    steps: ["File RFD-11 on the portal before the year starts (only if you export or supply to SEZ)."],
  },
  cases: {
    title: "A notice, order or application",
    what: "A GST notice to reply to, a hearing to attend, a demand to pay, or an application you filed, by its due date.",
    steps: [
      "Open it under More, Notices & applications.",
      "Reply, attend or pay by the due date; record a payment with its DRC-03 reference.",
      "Update the status; close it with the outcome.",
    ],
    rule: "A demand paid after the due date carries interest (s.50); an order can be appealed within three months (s.107).",
  },
};

/** Each GST account role of Accounts Intelligence Settings, in one plain line: what its account holds. */
export const ROLE_HELP: Record<string, string> = {
  "Electronic credit ledger": "ITC claimed in a return: goes up when a return claims it (4A), down when it pays tax (6.1) or is reversed (4B). Equals the portal's credit ledger.",
  "Unclaimed ITC": "ITC booked but held back at the return (not in GSTR-2B, pending in IMS, deferred): moves to the credit ledger when claimed.",
  "Electronic cash ledger": "Cash deposited on the portal (PMT-06), used when a return or a DRC-03 is paid.",
  "Tax payable": "The part of each return's tax paid in cash (6.1): credited at filing, cleared from the cash ledger.",
  "RCM statement": "The portal's reverse charge statement: up when RCM tax is paid (3.1(d)), down when its credit is claimed (4A(2), 4A(3)).",
  "Negative liability": "Credit notes larger than the month's tax, carried to the next return's 6.1.",
  "ITC reversed, reclaimable": "Reversals that come back (Rules 37, 37A; s.16(2)): the portal's ECRS balance, out in 4B(2), back in 4D(1).",
  "ITC reversed, permanent": "GST expense: credit that never comes back (section 17(5), Rules 38, 42, 43), reversed in 4B(1).",
  Interest: "Interest paid on GST: in 5.1, by DRC-03 or on a notice.",
  "Late fee": "Late fee paid for a return filed late.",
  Penalty: "Penalty paid on a notice or order.",
  "Mismatch suspense": "Holds a difference until it is found and moved where it belongs: should be nil.",
  "Internal non-GST transfer": "Documents within one GSTIN, with no GST. Never between two GSTINs: that is a supply that needs GST.",
};

/** The forms of the notices register with a line of help (the doctype keeps the list; these are the ones a reader
 * may not know). */
export const FORM_HELP: Record<string, string> = {
  "ASMT-10": "Scrutiny of returns: explain the discrepancies within 30 days (s.61)",
  "DRC-01": "Show cause notice with the demand (s.73 / 74 / 74A)",
  "DRC-01A": "Intimation of tax before a show cause notice: pay or object",
  "DRC-01B": "GSTR-1 tax above GSTR-3B tax (Rule 88C): pay the difference or explain within 7 days",
  "DRC-01C": "GSTR-3B ITC above GSTR-2B (Rule 88D): pay back or explain within 7 days",
  "DRC-07": "Demand order: pay, or appeal within three months",
  "GSTR-3A": "Return not filed: file it within 15 days, or the tax is assessed (s.62)",
  "REG-17": "Show cause notice to cancel the registration: reply within 7 working days",
  "REG-31": "Registration suspended (Rule 21A): reply within 30 days",
};

/** The year by cycle, for the help drawer. */
export const CALENDAR_HELP: { cycle: string; lines: string[] }[] = [
  {
    cycle: "Monthly",
    lines: [
      "11th: GSTR-1 (sales) for last month.",
      "13th: IFF (optional) for quarterly filers, months 1 and 2.",
      "14th: GSTR-2B generated. Decide in IMS, match, claim, book reversals.",
      "20th: GSTR-3B filed and tax paid.",
      "25th: PMT-06 tax payment for quarterly filers, months 1 and 2.",
      "Rule 37: bills unpaid at 180 days reversed, with interest, in the next return.",
      "After filing: tie the return to the books and lock the month.",
      "13th: GSTR-6 for an Input Service Distributor.",
    ],
  },
  {
    cycle: "Quarterly (QRMP)",
    lines: [
      "13th after the quarter: GSTR-1.",
      "14th: the quarter's GSTR-2B.",
      "22nd / 24th (by state): GSTR-3B.",
      "By the end of the quarter's first month: choose monthly or quarterly.",
    ],
  },
  {
    cycle: "Half-yearly",
    lines: ["25 Oct and 25 Apr: ITC-04 (turnover above ₹5 crore)."],
  },
  {
    cycle: "Yearly",
    lines: [
      "Before 1 April: LUT for exports without IGST.",
      "25 April: ITC-04 for the year (turnover up to ₹5 crore).",
      "Before the September return: Rules 42 / 43 final reversal for last year.",
      "30 September: suppliers' GSTR-3B for last year; Rule 37A reversal by 30 November.",
      "30 November (or the annual return's filing, if earlier): last day for last year's ITC (s.16(4)) and its amendments (s.37(3)).",
      "31 December: GSTR-9 and GSTR-9C for last year.",
    ],
  },
];

export const GLOSSARY: [string, string][] = [
  ["GSTR-1", "Your sales return: what you supplied, invoice by invoice for B2B."],
  ["GSTR-2B", "Your purchases as your suppliers reported them: the credit you may claim. Generated on the 14th."],
  ["IMS", "Invoice Management System: accept, reject or keep pending each supplier document before GSTR-2B."],
  ["GSTR-3B", "The monthly summary return: tax payable, ITC claimed, tax paid."],
  ["Table 4", "GSTR-3B's ITC table: 4(A) available, 4(B) reversed, 4(C) net, 4(D) other."],
  ["ITC", "Input tax credit: GST paid on purchases, set off against GST on sales."],
  ["RCM", "Reverse charge: the buyer pays the tax instead of the supplier."],
  ["Rule 37", "ITC reversed, with interest, when a bill is not paid within 180 days; reclaimed on payment."],
  ["Rule 37A", "ITC reversed when the supplier had not filed GSTR-3B by 30 September after the year."],
  ["Rules 42 / 43", "ITC on inputs and capital goods used for exempt or non-business supplies, reversed."],
  ["Section 17(5)", "Blocked credits: ITC not allowed at all (such as motor vehicles, food, personal use)."],
  ["Section 16(4)", "The last day to claim a year's ITC: 30 November after the year, or the date its annual return is filed if earlier."],
  ["QRMP", "Quarterly returns with monthly payment, for turnover up to ₹5 crore."],
  ["PMT-06", "The challan that pays tax; quarterly filers pay months 1 and 2 by it (proviso to s.39(7))."],
  ["ITC-04", "The return of goods sent to and back from job workers."],
  ["GSTR-7 / GSTR-8", "Returns of a government buyer deducting GST (TDS) and of an e-commerce operator collecting it (TCS): what they file reaches you as credit."],
  ["Table 14(a)", "GSTR-1's table of supplies made through an e-commerce operator that collects TCS, by operator; it should agree with the operator's GSTR-8."],
  ["GSTR-9 / 9C", "The annual return, and its reconciliation with the audited books above ₹5 crore."],
  ["DRC-01B", "A portal notice when GSTR-1 shows more tax than GSTR-3B paid (Rule 88C): reply or pay within 7 days."],
  ["DRC-01C", "A portal notice when GSTR-3B claims more ITC than GSTR-2B shows (Rule 88D): reply or pay within 7 days."],
  ["GSTR-3A", "A notice for a return not filed: file it within 15 days, or the tax is assessed for you (s.62)."],
  ["REG-31", "A notice that the registration is suspended (Rule 21A): reply within 30 days."],
  ["Tie-out", "The filed return checked table by table against the books."],
  ["Autopilot", "The routine work the system does itself, every action logged and undoable."],
];

/** The help entry's key of the page at a path under /gst: Compare's views have their own. */
export function pageHelpKey(pathname: string, search?: URLSearchParams): string {
  const key = pathname.replace(/^\/gst\/?/, "").replace(/\/$/, "");
  if (key === "home") return "";
  if (key === "compare" && search) {
    const tab = (search.get("tab") ?? "").toLowerCase();
    if (tab === "transfers") return "compare:transfers";
    if (search.get("by") === "type" && (tab === "" || tab === "purchases" || tab === "sales")) return "compare:type";
    if (search.get("source") === "2a" && (tab === "" || tab === "purchases")) return "compare:2a";
  }
  return key;
}

/** The help entry of the page at a path under /gst. */
export function pageHelp(pathname: string, search?: URLSearchParams): HelpEntry | undefined {
  return PAGE_HELP[pageHelpKey(pathname, search)];
}
