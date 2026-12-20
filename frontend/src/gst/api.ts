// The GST section's endpoints (accounts_intelligence/gst/api.py, views.py) and the shapes they return. The group
// server's grid and chain come from accounts_intelligence/gst/group.py.
import { call } from "../api";

export const HEADS = ["igst", "cgst", "sgst", "cess"] as const;
export type Head = (typeof HEADS)[number];
export type Heads = Record<Head, number>;

export interface Tile extends Heads {
  count: number;
}

export interface GstinRef {
  gstin: string;
  /** The state's name, such as "Uttar Pradesh". */
  state: string;
  /** An Input Service Distributor registration: it files only GSTR-6 (the ISD page), no GSTR-1 / GSTR-3B. */
  isd?: boolean;
  /** Where it is: the address title or the city, such as "Okhla Phase II"; absent on an older server (the state
   * stands in for it). */
  location?: string | null;
}

export interface Boot {
  enabled: boolean;
  mode: string;
  company: string | null;
  gstins: GstinRef[];
  /** "MMYYYY": the first period under control; null when GST control is off. */
  start_period: string | null;
  /** "MMYYYY": the latest period a claim can go into (the current month). */
  latest_period: string;
  can_explain: boolean;
  can_act: boolean;
  /** May write Accounts Intelligence Settings (System Manager, Accounts Intelligence Manager): maps the GST account roles. */
  can_edit_settings?: boolean;
  /** The group server's dashboard, on a connected company site. */
  server_url: string | null;
  /** Older servers: whether scheduled pulls from the GST portal are on. */
  pull_enabled?: boolean;
  /** Whether pulls from the GST portal are on (Accounts Intelligence Settings); read it through pullsOn(). */
  pulls_enabled?: boolean;
  /** Where Accounts Intelligence Settings are, in Desk. */
  settings_route?: string;
  /** Every issue code with its one-line title: R1, D2, V1… */
  codes?: Record<string, string>;
  /** No PAN on the Company record: no GSTIN is the company's until it is set. */
  pan_missing?: boolean;
}

/** The boot data of a site with GST control on: what every company page works with. */
export type ReadyBoot = Boot & { start_period: string };

/** ready + missed + unclaimed = every unclaimed bill (the Claims page's Ready, Missed and Stuck tabs). */
export interface Tiles {
  claimed: Tile;
  /** Ready for an open GSTR-3B period. */
  ready: Tile;
  /** Ready only for a filed period: missed in that return, to be claimed late. */
  missed: Tile;
  /** Stuck at a step: ready for no period. */
  unclaimed: Tile;
  not_claimable: Tile;
  portal_only: Tile;
  /** Per tile (claimed, ready, missed, unclaimed, not_claimable, portal_only): the bills behind its tax. */
  drill?: Drill;
}

export interface RedCounts {
  current: number;
  earlier: number;
  amber: number;
  explained: number;
}

export interface MissingItem {
  code: string;
  /** "data" for D-codes. */
  area?: string;
  severity: "red" | "amber";
  gstin: string;
  period: string | null;
  message: string;
  action: string;
  /** D2: the return whose filing status is not known, "GSTR-3B" or "GSTR-1". */
  return_type?: string;
}

export interface GstinOverview extends GstinRef {
  tiles: Tiles;
  red: RedCounts;
  missing: number;
  session_valid: boolean;
  last_pull: string | null;
  last_pull_result: string | null;
  last_ims_received: string | null;
  /** When portal data was last downloaded, by the pull or by India Compliance's own screens. */
  last_download?: string | null;
}

/** A GSTIN of another PAN on a company address: not counted as the company's. */
/** Company addresses that carry a GSTIN of another PAN: the addresses to fix (that GSTIN is never shown). */
export interface SetupWarning {
  addresses: string[];
}

export interface Overview {
  gstins: GstinOverview[];
  overall: { tiles: Tiles; red: RedCounts; missing: number };
  missing: MissingItem[];
  setup: SetupWarning[];
}

export const TABS = ["Claimed", "Unclaimed", "Not claimable", "Portal only"] as const;
export type Tab = (typeof TABS)[number];

/** A bill (Purchase Invoice, Bill of Entry, ISD Recipient Invoice) or, in Portal only, a GST Inward Supply. */
export interface Row extends Heads {
  doctype: string;
  name: string;
  /** The taxable value of the bill's GST items (newer servers). */
  taxable?: number;
  bill_no: string | null;
  bill_date: string | null;
  posting_date: string | null;
  supplier: string | null;
  supplier_name?: string | null;
  supplier_gstin: string | null;
  gstin: string;
  cls: string | null;
  row_3b: string | null;
  status: string;
  claimed_in: string | null;
  source: string | null;
  /** India Compliance's ITC claim period on the bill. */
  ic_period: string | null;
  defer_reason: string | null;
  defer_note: string | null;
  is_return: number;
  /** The linked GST Inward Supply. */
  document: string | null;
  ims_action: string | null;
  portal_action: string | null;
  period_2b: string | null;
  itc_availability: string | null;
  /** The first step (1-4) an unclaimed bill does not pass. */
  step: number | null;
  why: string | null;
  ready_for: string | null;
  /** Unclaimed rows: "open" when ready_for is an open period, "filed" when it is a filed one, null when not ready. */
  ready_kind?: "open" | "filed" | null;
  /** Unclaimed rows: the latest open period, where a late claim goes. */
  late_period?: string | null;
  late_ok?: boolean;
  /** Why a late claim in late_period would be refused. */
  late_why?: string | null;
  /** A bill whose chain needs a supplier document and has none linked (false on Portal only rows): what Month
   * close counts as "with no supplier document" and Claims shows with nodoc=1. */
  no_document?: boolean;
  /** Portal only rows: the document came through IMS. False: GSTR-2B only (imports, ISD and the like), what Month
   * close counts as "not in IMS" and Claims shows with notims=1. */
  in_ims?: boolean;
}

export interface ClaimsResult {
  rows: Row[];
  totals: Tile;
}

export interface Step {
  step: number;
  ok: boolean;
  why: string;
}

export interface InwardDoc extends Heads {
  name: string;
  link_name: string | null;
  bill_no: string | null;
  bill_date: string | null;
  supplier_gstin: string | null;
  classification: string | null;
  ims_action: string | null;
  previous_ims_action: string | null;
  is_downloaded_from_2b: number;
  is_downloaded_from_ims: number;
  return_period_2b: string | null;
  itc_availability: string | null;
}

export interface LogRow {
  action: string;
  result: string;
  period: string | null;
  user: string;
  creation: string;
  message: string | null;
}

export interface BillDetail extends Omit<Row, "document"> {
  target_period: string;
  controlled: boolean;
  steps: Step[];
  refusal: string | null;
  document: InwardDoc | null;
  /** The bill's whole tax per head, ineligible items too: what GSTR-2B shows (R9 compares the two). */
  tax: Heads;
  /** The GSTR-2B document's heads with our sign (credit notes negative), or null with no document. */
  document_amounts: Heads | null;
  log: LogRow[];
}

export const ROWS_4A = ["IMPG", "IMPS", "ISRC", "ISD", "OTH"] as const;
export const ROWS_4B = ["RUL", "OTH"] as const;
export type Row4A = (typeof ROWS_4A)[number];
export type Row4B = (typeof ROWS_4B)[number];

export interface PeriodRecord {
  status: string;
  locked: number;
  source: string | null;
  /** JSON: {"4A": {row: heads}, "4B": {row: heads}, "4C": heads, "4D": {...}}. */
  filed: string | null;
  /** JSON heads: filed 4C less books 4C. */
  difference: string | null;
  drift: string | null;
  explanation: string | null;
  arn: string | null;
}

export interface Table4 {
  gstin: string;
  period: string;
  books: { "4A": Record<Row4A, Heads>; "4B": Record<Row4B, Heads>; reclaim: Heads; "4C": Heads };
  ready: Record<Row4A, Heads>;
  record: PeriodRecord | null;
  /** Keyed books.4A.OTH, books.4B.RUL, books.reclaim, books.4C, ready.OTH, filed.4A.OTH, filed.4C… */
  drill?: Drill;
}

export interface FiledTable {
  "4A": Record<Row4A, Heads>;
  "4B": Record<Row4B, Heads>;
  "4C": Heads;
  /** RUL 4(D)(1) reclaimed, OTH 4(D)(2) ineligible; absent when typed by hand without it (not known, never 0). */
  "4D"?: Record<Row4B, Heads> | null;
}

export interface RedItem {
  code: string;
  /** "itc" for R-codes, "data" for D-codes; more areas come later. */
  area?: string;
  severity: "red" | "amber";
  section: "current" | "earlier";
  gstin: string;
  period: string | null;
  /** Null for an issue of a period or a GSTIN as a whole. */
  reference_doctype: string | null;
  reference_name: string | null;
  bill: string | null;
  /** Purchase Invoice, Bill of Entry or ISD Recipient Invoice: the bill's doctype, when there is a bill. */
  bill_doctype: string | null;
  document: string | null;
  amounts: Heads;
  message: string;
  action: string;
  explained: boolean;
  review: string | null;
  /** R15: a bill posted before the GST start period (not on the Claims page): claimed or not is not known. */
  before_start?: boolean;
  /** I3: false when the amount at stake (the other GSTINs' share) is not known: amounts then hold no tax at stake. */
  amount_known?: boolean;
  /** B1 by the supplier's name: every document of the supplier and period, oldest first. */
  documents?: { doctype: string; name: string; document: string | null; date: string | null; amounts?: Heads }[];
}

export interface RedBucket extends Heads {
  count: number;
  explained: number;
  red: number;
  amber: number;
  /** Per head, the sum of absolute values: plus and minus are not netted. */
  gross?: Heads;
}

/** Per rule, per section ("current" / "earlier"). */
export type RedSummary = Record<string, Partial<Record<"current" | "earlier", RedBucket>>>;

export interface FiledPeriod {
  name: string;
  gstin: string;
  period: string;
  status: string;
  locked: number;
  source: string | null;
  difference: string | null;
  drift: string | null;
  explanation: string | null;
  last_checked: string | null;
}

export interface PortalMonth {
  period: string;
  /** The GSTR-3B period the month is filed in: a quarterly filer's quarter-end month. */
  return_period?: string;
  gstr2b: "downloaded" | "no data" | "missing" | "not due" | (string & {});
  /** "not filed": known not filed after its due date (checked since); "unknown": not checked since. */
  gstr3b: "filed" | "not verified" | "unknown" | "not due" | "not filed" | (string & {});
  /** The filed-period record's status, if there is one. */
  figures: string | null;
  missing: string[];
}

export interface PortalStatus extends GstinRef {
  session_valid: boolean;
  session_expiry: string | null;
  last_pull: string | null;
  last_pull_result: string | null;
  last_ims_received: string | null;
  last_ims_upload: string | null;
  /** When portal data was last downloaded, by the pull or by India Compliance's own screens. */
  last_download?: string | null;
  months: PortalMonth[];
  items: MissingItem[];
}

// Month close, next actions ---------------------------------------------------------------------------------
export const PAGES = ["overview", "close", "issues", "ims", "claims", "periods", "portal", "gstr1", "sales", "gstr3b", "ledger", "reversals",
  "jobwork", "isd", "tdstcs", "suppliers", "annual", "home", "compare", "returns", "cases", "reconciliations", "rcm", "flow"] as const;
export type PageName = (typeof PAGES)[number];

/** A screen and its query string: gstin, period, tab, view, rule. */
export interface PageLink {
  page: PageName;
  params: Record<string, string | null | undefined>;
}

export type StepState = "done" | "todo" | "blocked" | "missing" | "na";

export interface CloseStep {
  key: string;
  number: number;
  title: string;
  state: StepState;
  count: number;
  detail: string | null;
  link: PageLink | null;
  /** More screens the step's work is on, each with its own button. */
  /** Each part of the step's count that has any, with its own count; one may be the main link again. */
  links?: (PageLink & { label: string; count?: number })[];
}

/** One GSTIN's step on the month flow board (close_board). */
export interface BoardCell {
  state: StepState;
  count: number;
  detail: string | null;
  link: PageLink | null;
}

/** One month's close steps for every own GSTIN (close_board): columns in close order, a row per GSTIN. */
export interface CloseBoard {
  period: string;
  columns: { key: string; title: string; totals: Partial<Record<StepState, number>> }[];
  gstins: { gstin: string; period: string; filed: boolean; isd: boolean; steps: Record<string, BoardCell> }[];
}

export interface CloseSteps {
  gstin: string;
  /** The GSTR-3B period the steps are for: a quarter-end month for a quarterly filer. */
  period: string;
  filed: boolean;
  locked: boolean;
  steps: CloseStep[];
  /** The GSTIN files GSTR-3B quarterly: its periods are quarter-end months. */
  quarterly: boolean;
  /** Every GSTR-3B period of the GSTIN from the start period to the open one, newest first. */
  periods: string[];
}

export interface NextAction {
  gstin: string;
  state: StepState;
  period: string | null;
  key: string;
  title: string;
  detail: string | null;
  count: number;
  link: PageLink | null;
  /** Every period the action covers, oldest first, when one step is left in several. */
  periods?: string[];
  /** The due date of the return the action is about ("YYYY-MM-DD"), if it has one. */
  due_date?: string | null;
  /** Its due date has passed. */
  overdue?: boolean;
  /** A return past its due date whose filing status was not checked since. */
  status_unknown?: boolean;
  /** The step's number in Month close. */
  number?: number;
}

/** One reason GST is not in order, with the screen that deals with it. */
export interface VerdictLine {
  /** What the line is about, such as "cases" (notices and applications due). */
  kind?: string | null;
  tone: "red" | "amber";
  text: string;
  count: number | null;
  amount: number | null;
  link: PageLink | null;
  /** amount: the documents behind it. */
  drill?: Drill;
}

/** Whether GST is in order: in order only with no red line and no return whose status is not known. */
export interface Verdict {
  in_order: boolean;
  /** Such as "Not in order: 2 returns overdue, 3 statuses not known, 325 red issues". */
  summary: string;
  lines: VerdictLine[];
}

/** Something to do before filing a GSTR-3B, with the screen that does it. */
export interface Warning {
  text: string;
  link: PageLink | null;
}

// IMS and matching -------------------------------------------------------------------------------------------
export const IMS_VIEWS = ["decide", "upload", "unmatched", "all"] as const;
export type ImsView = (typeof IMS_VIEWS)[number];
export type ImsDecision = "Accepted" | "Rejected" | "Pending" | "No Action";

/** A supplier document (GST Inward Supply) downloaded from IMS. Amounts carry our sign: credit notes negative. */
export interface ImsRow extends Heads {
  name: string;
  supplier_gstin: string | null;
  supplier_name: string | null;
  bill_no: string | null;
  bill_date: string | null;
  doc_type: string | null;
  classification: string | null;
  return_period_2b: string | null;
  sup_return_period: string | null;
  /** The one month the document is of: its GSTR-2B period once a GSTR-2B carries it, else its supplier's return
   * period (newer servers). */
  month?: string | null;
  /** Downloaded from IMS (newer servers; false: only in GSTR-2B, such as an import or an ISD document). */
  in_ims?: boolean;
  taxable_value: number;
  document_value: number;
  ims_action: string | null;
  /** What the portal has (the last upload or download). */
  previous_ims_action: string | null;
  /** Decided here, not uploaded yet. */
  pending_upload: boolean;
  /** Why an upload left it waiting: the portal's error for it in the last answer that named it. */
  portal_error?: string | null;
  is_pending_action_allowed: boolean;
  link_doctype: string | null;
  link_name: string | null;
  match_status: string | null;
  /** The linked bill's register status (ai_itc_status). */
  bill_status: string | null;
  claimed_in: string | null;
  accept_ok: boolean;
  /** Why accepting it would be refused. */
  why: string | null;
}

export interface ImsRows {
  rows: ImsRow[];
  counts: Record<ImsView, number>;
  /** Per view, the documents the period asked for leaves out (newer servers; all zero with no period). */
  outside?: Record<ImsView, number>;
  /** The GSTIN has a valid portal session: Upload and Download need one. */
  session_valid: boolean;
}

// The claim flow: one GSTIN and GSTR-3B period, every supply at one stage ------------------------------------
export const FLOW_STAGES = ["match", "decide", "upload", "gstr2b", "claim", "gstr3b"] as const;
export type FlowStage = (typeof FLOW_STAGES)[number];

/** One supply: a bill, its supplier document, or both. */
export interface FlowItem {
  key: string;
  /** "held": unclaimed for a reason no step names; "elsewhere": ready for another return. */
  stage: FlowStage | "held" | "elsewhere";
  bill: Row | null;
  doc: ImsRow | null;
  /** What is left to do, in words. */
  why: string | null;
  /** Missed in a filed return: claimed late in this one. */
  late: boolean;
  /** The bill's ITC; for a document with no bill here, its tax. */
  tax: number;
}

// Reverse charge ------------------------------------------------------------------------------------------------
export const RCM_KINDS = ["registered", "unregistered", "import"] as const;
export type RcmKind = (typeof RCM_KINDS)[number];
/** How many, and their tax (every head added up). */
export interface RcmSome { count: number; tax: number }

/** One GSTR-3B return's reverse charge. A side that is not known is null, never nil. */
export interface RcmMonth {
  period: string;
  /** The day the return was filed; null while it is not. */
  filed_on: string | null;
  /** The reverse-charge bills posted in the return's months: what 3.1(d) of the books is. */
  books: { count: number; taxable: number; igst: number; cgst: number; sgst: number; cess: number; tax: number };
  kinds: Record<RcmKind, RcmSome>;
  /** Of the bills, those booked after the return was filed: their tax is not in it. */
  late: RcmSome;
  /** Reverse-charge documents in GSTR-2B; null until GSTR-2B of the return's months is downloaded. */
  gstr2b: RcmSome | null;
  /** Of them, the documents with no bill. */
  no_bill: RcmSome | null;
  /** 3.1(d) as filed; null while the return is not filed or cannot be read. */
  filed: { igst: number; cgst: number; sgst: number; cess: number; tax: number } | null;
  /** Tax in the books that the filed 3.1(d) does not have, head by head. */
  short: number | null;
  /** Tax in the filed 3.1(d) that the books do not have. */
  more: number | null;
  /** Reverse-charge credit the claim register has in the return: 4(A)(2) + 4(A)(3). */
  credit: number;
}

export interface RcmBill {
  doctype: string;
  name: string;
  bill_no: string | null;
  posting_date: string;
  period: string;
  supplier_name: string | null;
  supplier_gstin: string | null;
  kind: RcmKind;
  taxable: number;
  igst: number;
  cgst: number;
  sgst: number;
  cess: number;
  tax: number;
  /** The claim register's status of its credit. */
  status: string | null;
  claimed_in: string | null;
  /** Booked after its return was filed. */
  late: boolean;
  /** Ticked reverse charge and carries no tax. */
  nil: boolean;
  /** The supplier document linked to it. */
  document: string | null;
}

export interface RcmDocument {
  name: string;
  bill_no: string | null;
  bill_date: string | null;
  period: string;
  supplier_name: string | null;
  supplier_gstin: string | null;
  taxable: number;
  igst: number;
  cgst: number;
  sgst: number;
  cess: number;
  tax: number;
  /** The bill linked; null for none. */
  bill: string | null;
  /** Whether that bill is booked under reverse charge. */
  bill_reverse_charge: boolean | null;
}

export type RcmCheckKey = "short" | "no_bill" | "not_reverse_charge" | "nil";
export interface RcmCheck { key: RcmCheckKey; title: string; detail: string; count: number; amount: number | null; tone: "red" | "amber" }

export interface ReverseCharge {
  gstin: string;
  from_period: string | null;
  to_period: string | null;
  months: RcmMonth[];
  total: {
    books: RcmMonth["books"]; kinds: Record<RcmKind, RcmSome>; late: RcmSome | null; gstr2b: RcmSome | null; no_bill: RcmSome | null;
    filed: number | null; short: number | null; more: number | null; credit: number | null;
  } | null;
  bills: RcmBill[];
  documents: RcmDocument[];
  checks: RcmCheck[];
}

export interface ClaimFlow {
  gstin: string;
  /** The GSTR-3B period answered for: a quarter-end month for a quarterly filer. */
  period: string;
  /** The period asked for, when it has no return here (before the start period, or after the open one). */
  asked: string | null;
  months: string[];
  quarterly: boolean;
  /** The periods to choose from, newest first. */
  periods: string[];
  session_valid: boolean;
  gstr2b: { month: string; state: "downloaded" | "no data" | "missing" | "not due" | (string & {}); comes: string; downloaded_on: string | null }[];
  gstr3b: { filed: boolean; locked: boolean; due: string; overdue: boolean };
  stages: { key: FlowStage; count: number; tax: number }[];
  held: number;
  elsewhere: { period: string; kind: "ready" | "late" | "missed"; count: number }[];
  items: FlowItem[];
}

export interface MatchCandidate extends Heads {
  doctype: string;
  name: string;
  supplier: string | null;
  bill_no: string | null;
  bill_date: string | null;
  score: number;
  why: string | null;
}

// Sales: GSTR-1, e-invoice, e-way bill, HSN --------------------------------------------------------------------
/** A return not shown filed whose filing status was not checked since its due date: not known to be late. */
export const STATUS_UNKNOWN = "Status not known";

export const GSTR1_STATUSES = ["Not due", "Due", "Overdue", STATUS_UNKNOWN, "Filed – no data", "Ties", "Differs", "Not computed"] as const;
export type Gstr1Status = (typeof GSTR1_STATUSES)[number];

/** Tax per head and the taxable value. */
export interface TaxableHeads extends Heads {
  taxable: number;
}

export interface Gstr1Period {
  gstin: string;
  /** The GSTIN's state, such as "Haryana". */
  state: string;
  period: string;
  status: Gstr1Status;
  due_date: string | null;
  filing_date: string | null;
  /** null until the period is worked out. */
  books: TaxableHeads | null;
  /** null until the filed GSTR-1 data is here. Amendments of earlier periods are kept out of the total. */
  filed: (TaxableHeads & { amendments?: TaxableHeads }) | null;
  /** Books − filed per head; null without filed data. */
  difference: (Heads & { taxable?: number }) | null;
  /** Missing (as zeros) until the period is worked out. */
  counts?: { mismatch?: number; missing_in_gstr1?: number; missing_in_books?: number } | null;
  checked_on: string | null;
  /** books, filed (when worked out): the documents behind each total. */
  drill?: Drill;
}

/** A row of India Compliance's GSTR-1 summary: a section (indent 0) or one of its parts (indent 1). */
export interface Gstr1SummaryRow {
  description: string;
  indent: number;
  no_of_records?: number | string | null;
  total_taxable_value?: number;
  total_igst_amount?: number;
  total_cgst_amount?: number;
  total_sgst_amount?: number;
  total_cess_amount?: number;
  /** amounts: the section's documents. */
  drill?: Drill;
}

export interface Gstr1Row {
  /** The GSTR-1 section, such as "B2B, SEZ, DE". */
  subcategory: string;
  /** The row's key in its section: the document number, or the HSN code / B2CS line for rows without one. */
  key: string;
  document_number: string | null;
  document_date: string | null;
  customer_gstin: string | null;
  customer_name: string | null;
  match_status: "Mismatch" | "Missing in GSTR-1" | "Missing in Books" | string;
  /** The fields that differ, as words: "Taxable Value, Igst Amount". */
  differences: string | null;
  books: Partial<TaxableHeads>;
  filed: Partial<TaxableHeads>;
  /** The Sales Invoice behind the row, when it is one. */
  doctype: string | null;
  name: string | null;
}

/** One GSTR-1 table's figures: the tax per head, the taxable value and how many documents. */
export type Gstr1TableHeads = Partial<TaxableHeads> & { count?: number | null };

/** GSTR-1 table by table (4A, 4B, 5, 6A, 6B, 7, 8, 9B, 12…): books against filed. */
export interface Gstr1TableRow {
  /** Unique: "4A-intra", "6A-wp"… */
  key?: string;
  /** The form's table: 4A, 4B, 5, 6A… */
  table: string;
  /** What the line holds, such as "B2B intra-state". */
  label?: string | null;
  books: Gstr1TableHeads | null;
  /** Null while the return is not filed (or its filed data is not here). */
  filed: Gstr1TableHeads | null;
  /** Filed less books, per head, taxable value and count; null when not filed. */
  difference: Gstr1TableHeads | null;
  state?: "ties" | "differs" | "na" | (string & {});
  /** books, filed: the documents behind each. */
  drill?: Drill | DrillRef | null;
  /** Table 14 (14(a), 14(b)) only: how the filed figure is known. "documents": line by line, per operator; "total": the
   * return's summary total only; null: not known (filed is null, never nil). Absent on other tables. */
  filed_basis?: "documents" | "total" | null;
  /** Table 14 only: why the filed figure is not known, or is a total only. */
  note?: string | null;
}

export interface Gstr1Detail {
  /** Table by table; null until the period is recomputed with them; absent on an older server. */
  tables?: Gstr1TableRow[] | null;
  summary_books: Gstr1SummaryRow[];
  summary_filed: Gstr1SummaryRow[] | null;
  /** Why the stored result may not hold: never worked out, or the books changed since. */
  note?: string | null;
  /** At most 2,000 rows: when the period's counts add up to more, the list is cut. */
  rows: Gstr1Row[];
}

export const SALES_CODES = ["E1", "E2", "E3", "E4", "E5", "H1", "H2", "H3"] as const;
export type SalesCode = (typeof SALES_CODES)[number];

/** An issue of the sales area: the common issue, and what a sales document adds when the server sends it. */
export interface SalesIssue extends RedItem {
  posting_date?: string | null;
  document_date?: string | null;
  customer?: string | null;
  customer_name?: string | null;
  grand_total?: number | null;
}

export interface SalesChecks {
  counts: Partial<Record<SalesCode, number>>;
  rows: SalesIssue[];
}

// GSTR-3B every table, interest and late fee, credit ledger ------------------------------------------------------
export const GSTR3B_TABLES = ["3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "4C", "5", "5.1", "6.1"] as const;
/** Table 4 row by row (P2-2): judged on their own (L12); 4(A)(1), 4(A)(4) and 4(D)(2) also against GSTR-2B (L13);
 *  4(D)(2) is shown against the books for information only (state "na"), GSTR-2B being its one reference. */
export const TABLE4_ROWS = ["4A1", "4A2", "4A3", "4A4", "4B1", "4D1", "4D2"] as const;
export type Gstr3bTable = (typeof GSTR3B_TABLES)[number] | (typeof TABLE4_ROWS)[number];
export type TableState = "ties" | "differs" | "unreadable" | "na";

/** One table of a period: books, filed and their difference, and whether they tie. */
export interface Gstr3bTableRow {
  books: TaxableHeads | null;
  filed: TaxableHeads | null;
  difference: (Heads & { taxable?: number }) | null;
  state: TableState;
  /** 4(A)(1), 4(A)(4), 4(D)(2): GSTR-2B's own figure, filed − GSTR-2B and its state (null while GSTR-2B is missing). */
  gstr2b?: Heads | null;
  gstr2b_difference?: Heads | null;
  gstr2b_state?: TableState;
  /** books, filed: the documents behind each side. */
  drill?: Drill;
}

/** Interest or late fee: what is due for the period against what was paid, per head. "na": not late; "cannot
 * compute": `why` names the missing input. */
export interface DueVsPaid {
  due: Heads | null;
  paid: Heads | null;
  state: "ok" | "short" | "cannot compute" | "na";
  /** Why it cannot be worked out; on the late fee also a late GSTR-1's note, whatever the state. */
  why: string | null;
  /** Interest: what this return and the ones filed after it paid against it, per head. */
  settled?: Heads | null;
  /** Interest: the GSTR-3B periods that paid it. */
  settled_in?: string[];
  /** Interest: a GSTR-3B was filed after this one (where the portal puts a late return's interest). */
  later_filed?: boolean;
  /** Interest: such as a quarterly filer's PMT-06 deposits not being known. */
  note?: string | null;
  /** due, paid: the returns and documents behind each. */
  drill?: Drill;
  /** Late fee only: the GSTR-1 of the period filed late (levied with the next GSTR-3B). */
  gstr1?: { source: string; period: string; filing_date: string; due_date: string; days_late: number; due: Heads | null; why: string | null; note: string } | null;
}

export const GSTR3B_STATUSES = ["Ties", "Differs", "Awaiting filed data", "Partly unreadable", "Not filed", STATUS_UNKNOWN] as const;

export interface Gstr3bPeriod {
  gstin: string;
  state: string;
  period: string;
  filed: boolean;
  filing_date: string | null;
  due_date: string | null;
  days_late: number | null;
  status: (typeof GSTR3B_STATUSES)[number] | string;
  tables: Partial<Record<Gstr3bTable, Gstr3bTableRow>>;
  interest: DueVsPaid | null;
  late_fee: DueVsPaid | null;
  checked_on?: string | null;
  /** An open period: what to do before filing it (reversals to book, bills to claim). */
  warnings?: Warning[];
}

/** A 3.2 line: supplies to one place of supply. */
export interface PosRow {
  pos: string;
  taxable: number;
  igst: number;
}

/** Inter-state and intra-state values of Table 5. */
export interface InterIntra {
  inter: number;
  intra: number;
}

/** Figures to file for an open period, from the books (3.1, 3.1.1, 3.2, 5) and the claim register (4). */
export interface Gstr3bPrepare {
  gstin: string;
  period: string;
  "3.1": { a: TaxableHeads; b: TaxableHeads; c: { taxable: number }; d: TaxableHeads; e: { taxable: number } };
  "3.1.1": { i: TaxableHeads; ii: TaxableHeads };
  "3.2": { unreg: PosRow[]; comp: PosRow[]; uin: PosRow[] };
  "4": { A: Record<Row4A, Heads>; B: Record<Row4B, Heads>; C: Heads; D: Record<Row4B, Heads> };
  "5": { gst: InterIntra; nongst: InterIntra };
  "6.1": {
    liability: { other: Heads; rcm: Heads };
    itc_available: Heads;
    /** Per credit head: the amounts of that credit used against each liability head. */
    itc_use: Record<Head, Heads>;
    cash: { other: Heads; rcm: Heads };
  };
  notes: string[];
  /** What to do before filing: reversals to book, bills ready and not claimed, missed bills to claim late in it. */
  warnings?: Warning[];
  /** Keyed by the line's path: 3.1.a, 3.1.1.ii, 3.2.unreg.<pos>, 4.A.OTH, 4.C, 4.D.RUL, 5.gst, 6.1.itc_use.igst… */
  drill?: Drill;
  /** GSTN's auto-populated GSTR-3B (from GSTR-1 / 1A and GSTR-2B, as fetched) against these figures; null until fetched. */
  gstn?: GstnComparison | null;
}

/** One table of GSTN's auto-populated GSTR-3B against the books: GSTN − books; a side not readable is null. */
export interface GstnTable {
  books: Partial<TaxableHeads> | null;
  gstn: Partial<TaxableHeads> | null;
  difference: Partial<TaxableHeads> | null;
  state: "ties" | "differs" | "unreadable";
}

export interface GstnComparison {
  received: string | null;
  note: string;
  tables: Record<string, GstnTable>;
  /** The liability tables (3.1–3.2) and the ITC tables (4A) as a whole. */
  liability: "ties" | "differs" | "unreadable";
  itc: "ties" | "differs" | "unreadable";
}

/** A period of the credit ledger. A figure that cannot be read from the filed return is null, never zero. */
export interface LedgerRow {
  period: string;
  itc_in: Heads | null;
  itc_used: Heads | null;
  closing: Heads | null;
  books_input: Heads | null;
  difference: Heads | null;
  state: "ties" | "differs" | "unreadable" | "na" | string;
  /** Why a row is not compared, such as "filed late; compared at the next period filed on time". */
  why?: string | null;
  /** itc_in, itc_used, books_input, closing: the documents behind each. */
  drill?: Drill;
}

export interface CreditLedger {
  /** null until entered. */
  opening: Heads | null;
  /** The opening balance is entered: only then are closing balances worked out and judged. */
  opening_set?: boolean;
  rows: LedgerRow[];
  /** The books record the GST set-off (output against input): only then is the ledger judged against them. */
  setoff_in_books: boolean;
  /** The ECRS opening (reversed in 4(B)(2) before the start period, not reclaimed yet); null until entered: until then a
   *  4(D)(1) reclaim is not judged (L14). */
  ecrs_opening?: Heads | null;
}

/** 5.1 and 6.1 typed from the filed GSTR-3B when the portal's summary could not be read. */
export interface HandTables {
  "5.1"?: { interest: Heads; late_fee: Heads };
  "6.1"?: {
    liability: { other: Heads; rcm: Heads };
    cash: { tax: Heads; interest: Heads; late_fee: Heads };
    itc: { igst: Heads; cgst: Heads; sgst: Heads; cess: Heads };
  };
}

// Reversals: Rules 37, 37A, 42/43, Section 17(5) ---------------------------------------------------------------
/** "Rule 37", "Rule 37A", "Rule 42", "Rule 43" or "17(5)". */
export type ReversalRule = string;
export type ReversalState = "due" | "booked" | "reclaim due" | "reclaimed";

export interface ReversalRow extends Heads {
  rule: ReversalRule;
  gstin: string;
  /** The GSTR-3B period the reversal (or reclaim) belongs in. */
  period_due: string | null;
  /** The bill; empty for Rules 42/43, which reverse a period's common credit. */
  reference_doctype: string | null;
  reference_name: string | null;
  supplier: string | null;
  invoice_date: string | null;
  /** Rule 37: the 180th day after the invoice date. */
  day_180: string | null;
  /** Rule 37: what is still unpaid. */
  unpaid: number | null;
  state: ReversalState | string;
  journal_entry: string | null;
  reclaim_journal_entry: string | null;
  why: string | null;
  /** The reversal register row (null for a due row with nothing booked): what a reclaim reverses. */
  register: string | null;
  register_status: string | null;
  severity: "red" | "amber" | null;
  /** The period the reversal was booked in, and the reclaim's. */
  period: string | null;
  reclaim_period: string | null;
  supplier_name: string | null;
  bill_no: string | null;
  /** Rule 37: unpaid now (unpaid is at day 180). */
  unpaid_today?: number | null;
  /** Rule 37A: whether the supplier filed GSTR-3B for the bill's period; null when not known. */
  supplier_filed?: boolean | null;
  /** 17(5): what the filed GSTR-3B shows in 4B(1); null when not filed. */
  filed_4b1?: Heads | null;
  /** amounts: the documents behind the reversal. */
  drill?: Drill;
  /** To reverse in this GSTR-3B, reversed so far, and what can be reclaimed (newer servers). */
  due_now?: number | null;
  reversed?: number | null;
  reclaimable?: number | null;
  /** Rule 37: days since the invoice date. */
  age_days?: number | null;
}

/** The reversals listed, per rule and state, with the documents behind each total. */
export interface ReversalTotal extends Heads {
  rule: string;
  state: string;
  count: number;
  drill?: Drill;
}

/** A bill the rules cannot judge yet, such as one with no payment ledger entry. */
export interface ReversalNote {
  rule: string;
  gstin: string;
  severity: "red" | "amber";
  count: number;
  bills: string[];
  message: string;
}

/** Reversed credit that can come back (reclaim due), every period including last year's, by financial year. */
export interface Reclaimable {
  count: number;
  amount: number;
  /** fy such as "2025-2026". */
  by_fy: { fy: string; count: number; amount: number }[];
}

export interface Reversals {
  /** Absent on an older server. */
  reclaimable?: Reclaimable | null;
  rows: ReversalRow[];
  /** Every row whatever the state asked: due, booked, reclaim due, reclaimed, and per rule. */
  counts: Record<string, number> & { rules?: Record<string, number> };
  notes: ReversalNote[];
  totals?: ReversalTotal[];
}

export interface Rule42Month {
  period: string;
  common: Heads;
  exempt_turnover: number | null;
  total_turnover: number | null;
  ratio: number | null;
  /** The period the ratio is taken from, when not this one. */
  ratio_from: string | null;
  required: Heads | null;
  required_42: Heads | null;
  required_43: Heads | null;
  common_43: Heads | null;
  booked: Heads;
  difference: Heads | null;
  /** na, unreadable, due, over, no common credit, booked, ties. */
  state: string;
  /** common, required, booked, difference, exempt_turnover, total_turnover: the documents behind each. */
  drill?: Drill;
}

export interface Rule42 {
  months: Rule42Month[];
  /** The year's true-up (Rule 42(2)): the same figures over the financial year; required against the monthly ones,
   * and the return it goes in by. */
  annual: (Partial<Omit<Rule42Month, "period">> & { monthly_required?: Heads | null; due_by?: string | null; fy?: string | null; why?: string | null }) | null;
  applicable: boolean;
  why: string | null;
}

// Other returns: job work (ITC-04), ISD, TDS / TCS credits, suppliers ------------------------------------------
export interface Challan {
  doctype: string;
  name: string;
  gstin: string;
  job_worker: string | null;
  sent_on: string | null;
  item_code: string | null;
  qty_sent: number;
  qty_back: number;
  qty_open: number;
  capital_goods: boolean | number;
  /** One year after sending (inputs), three (capital goods): past it, a deemed supply on the day sent. */
  limit_date: string | null;
  state: "open" | "overdue" | "closed";
}

export interface Itc04Period {
  /** "H1 2026-27" (half-yearly) or "2026-27" (annual). */
  period: string;
  movements: number;
  /** movements: the challans behind the count. */
  drill?: Drill;
  filed: boolean;
  due_date: string | null;
  gstin?: string;
  /** Why half-yearly or yearly, such as "half-yearly: turnover band not set". */
  basis?: string | null;
}

export interface Jobwork {
  challans: Challan[];
  itc04: Itc04Period[];
}

export interface IsdDistributor {
  gstin: string;
  period: string;
  received: Heads;
  distributed: Heads;
  difference: Heads;
  /** received, distributed. */
  drill?: Drill;
}

export interface IsdRecipient {
  gstin: string;
  period: string;
  in_2b: Heads;
  booked: Heads;
  /** GST Inward Supply documents with no ISD Recipient Invoice. */
  missing: string[];
  /** in_2b, booked. */
  drill?: Drill;
}

export interface Isd {
  distributor: IsdDistributor[];
  recipient: IsdRecipient[];
  /** The company's ISD GSTINs and every GSTIN of its PAN that is not counted, each with why (address disabled, not
   * linked, another company's, a supplier's address, another PAN's: then the GSTIN is null and the address named). */
  registrations?: GstinSetup[];
  /** Why no ISD registration is known: no address of the PAN carries one. Null when one is. */
  note?: string | null;
  /** The setup line "An ISD registration for common services" (key isd_registration): not done when the company has
   * several regular GSTINs and no ISD (section 20 from 1-4-2025). */
  setup?: SetupItem | null;
}

/** An e-commerce operator a TCS row's sales went through: its TCS credit, and its GSTR-8 against GSTR-1 Table 14(a).
 * A figure that is not known is null, never zero. */
export interface TdsTcsOperator {
  /** The operator's GSTIN. */
  etin: string;
  /** Taxable value of the period's sales through the operator (Sales Invoices with its GSTIN, not reverse charge). */
  sales_value: number;
  /** Its TCS credit on the portal (GSTR-2A); null when the period's GSTR-2A is not known. */
  credit: number | null;
  first_invoice?: string | null;
  /** Table 14(a) taxable value in the books (the GSTR-1 books computation, net of returns). */
  books_14a: number | null;
  /** The same in the filed GSTR-1; null before it is filed with its figures. */
  filed_14a: number | null;
  /** The operator's net value in its GSTR-8 (GSTR-2A TCS rows); null when the period's GSTR-2A is not downloaded. */
  reported: number | null;
  /** reported − (filed_14a, else books_14a); null when either side is not known. */
  difference: number | null;
  state: "ties" | "differs" | "not_known" | (string & {});
  /** books_14a, filed_14a, reported, credit, difference (sales_value on an older server): the documents behind each. */
  drill?: Drill;
}

export interface TdsTcsRow {
  gstin: string;
  period: string;
  kind: "TDS" | "TCS";
  /** The period's GSTR-2A credit of the kind, per head; null while GSTR-2A is off or the period not downloaded. */
  portal: Heads | null;
  /** Per head only when each head has its own receivable account ("compared": "heads"); else null. */
  books: Heads | null;
  difference: Heads | null;
  /** One account for every head: the comparison is of totals. */
  total: { portal: number | null; books: number | null; difference: number | null };
  compared: "heads" | "total";
  /** The kind has a receivable account in Accounts Intelligence Settings. */
  accounts_set: boolean;
  operators: TdsTcsOperator[];
  /** The period's GSTR-2A was downloaded after it settled (books ahead of the portal is judged only then). */
  settled?: boolean;
  /** … after the month was complete (portal ahead of the books is judged only then). */
  complete?: boolean;
  downloaded_on?: string | null;
  first_document?: string | null;
  first_voucher?: string | null;
  /** portal, books, difference (the totals columns open the same). */
  drill?: Drill;
}

export interface TdsTcs {
  rows: TdsTcsRow[];
}

export interface SupplierRow {
  supplier_gstin: string;
  supplier: string | null;
  supplier_name?: string | null;
  bills: number;
  claimed_tax: number;
  cancelled_on: string | null;
  /** Bills dated on or after the GSTIN's cancellation. */
  a1: number;
  /** Bills whose date against the cancellation cannot be told. */
  a1_unknown?: number | null;
  /** A1 bills an explanation covers. */
  a1_explained?: number;
  /** GSTR-3B periods GSTR-2A was not downloaded late enough to judge: not known, never fine. */
  gstr3b_not_known?: number | null;
  /** null when GSTR-2A is off: not known. */
  not_in_gstr1: number | null;
  gstr3b_not_filed: number | null;
  /** Bills GSTR-2A cannot settle yet. */
  not_known: number | null;
  state: "cancelled" | "amber" | "unknown" | "ok" | string;
  /** The GSTR-3B periods of its bills from a cancelled GSTIN (A1, red or amber), oldest first: the periods Month
   * close counts them in. */
  periods?: string[];
  /** Its bills from a cancelled GSTIN per GSTR-3B period. */
  bills_by_period?: Record<string, number>;
  /** Those of them not explained, per period: what Month close counts for the period. */
  open_by_period?: Record<string, number>;
  /** claimed_tax, bills. */
  drill?: Drill;
}

export interface Suppliers {
  gstr2a_on: boolean;
  /** What the supplier data comes from, in words. */
  source: string;
  rows: SupplierRow[];
}

// Annual: GSTR-9 and GSTR-9C ------------------------------------------------------------------------------------
/** A line of GSTR-9 or 9C: a figure that cannot be built from what is here is null, never zero. */
export interface AnnualLine {
  key: string;
  label: string;
  taxable: number | null;
  igst: number | null;
  cgst: number | null;
  sgst: number | null;
  cess: number | null;
  /** "GSTR-1 filed", "GSTR-3B filed", "Register", "GSTR-2B", "Books" or "Manual". */
  source: string | null;
  /** Typed by hand (a line the returns cannot give). */
  manual: boolean;
  /** amounts: the documents or returns the line is built from. */
  drill?: Drill;
}

export interface Annual {
  gstin: string;
  fy: string;
  computed_on: string | null;
  tables: Record<string, AnnualLine[]>;
  gstr9c: Record<string, AnnualLine[]>;
  checks: RedItem[];
  /** Every check of the year: differs (an issue is raised), ok, or not known with why. */
  check_states?: { code: string; check: string; state: "ok" | "differs" | "not known" | (string & {}); why: string | null }[];
  complete: boolean;
  /** What the year is missing, in words: months or returns not filed or not downloaded. */
  missing: string[];
  /** Below this an unreconciled figure is not flagged. */
  tolerance?: number;
}

// Register correction of a filed period ------------------------------------------------------------------------
export interface FixRow extends Heads {
  doctype: string;
  name: string;
  supplier: string | null;
  bill_no: string | null;
  bill_date: string | null;
  reason: string;
}

export interface FixSuggestion {
  gstin: string;
  period: string;
  status: string;
  locked: boolean;
  /** Filed − register, per head. */
  gap: Heads;
  unclaim: FixRow[];
  claim: FixRow[];
  /** What is left of the gap after every suggestion. */
  residual: Heads;
}

export interface FixResult {
  unclaimed: string[];
  claimed: string[];
  refused: Record<string, string>;
  status: string;
}

export type Outcome = { claimed?: string[]; unclaimed?: string[]; refused: Record<string, string> };

export const DEFER_REASONS = [
  "Awaiting portal",
  "Goods/services not received - Sec 16(2)(b)",
  "Payment pending over 180 days - Rule 37",
  "Disputed / supplier to issue CN",
  "Supplier to amend",
  "Missed in an earlier return",
  "Other",
];

export const EXPLAIN_REASONS = ["Timing difference", "Supplier to correct", "Accepted risk", "Wrong match", "Other"];

// Drill-down: the documents behind a figure -------------------------------------------------------------------
/** What api.breakup needs to list the documents behind one figure. */
export interface DrillRef {
  figure: string;
  gstin: string;
  period: string;
  head?: string | null;
  extra?: string | null;
}

/** On an object or row that holds figures summing documents: per field (or column), how to open its documents. A
 * server without drill-down sends none, and the figures stay plain numbers. */
export type Drill = Partial<Record<string, DrillRef>>;

export interface BreakupRow {
  /** Unique within the breakup (a document can be listed twice, such as a bill on two lines). */
  key?: string;
  doctype: string;
  name: string;
  date: string | null;
  party: string | null;
  party_gstin: string | null;
  document_no: string | null;
  taxable: number;
  igst: number;
  cgst: number;
  sgst: number;
  cess: number;
  note: string | null;
}

export type BreakupHeads = Heads & { taxable?: number };

/** A reconcile line: "bridge" accounts for part of the figure (opening carried, journal entries, a filed figure with
 * no document list…); "rounding" is paise; "difference" is what nothing accounts for, such as the figure the page
 * showed against the documents now. Older servers send no kind: a bridge. */
export type ReconcileKind = "bridge" | "rounding" | "difference";

export interface ReconcileLine {
  label: string;
  heads: BreakupHeads;
  kind?: ReconcileKind;
  /** A difference with the figure the page showed as one number (heads nil): shown less now. */
  amount?: number;
  /** A difference with the count the page showed: shown less now. */
  count?: number;
}

/** The figure as the page showed it: its heads, or one number (a count, an amount). */
export type Shown = number | Partial<Record<keyof BreakupHeads, number | null>>;

/** The documents behind a figure: rows (at most 2,000) whose total plus the reconcile lines (opening carried,
 * journal entries, a filed figure with no document list…) is the figure shown. */
export interface Breakup {
  title: string;
  figure: string;
  gstin: string;
  period: string;
  head: string | null;
  /** Where the figure comes from: "books", "filed", "register" or "portal". */
  source: string;
  total: BreakupHeads;
  rows: BreakupRow[];
  /** Every document behind the figure, also those past the 2,000 rows listed. */
  count: number;
  truncated: boolean;
  rows_total: BreakupHeads;
  reconcile: ReconcileLine[];
  /** The documents and the lines add up to the figure shown, with no difference line. Absent on older servers. */
  adds_up?: boolean;
}

const KEPT_SHOWN = ["taxable", ...HEADS] as const;

/** `shown` as the server takes it: a number, or the heads as JSON (rounded to paise, only those the page had). */
export function shownParam(shown: Shown | null | undefined): string | undefined {
  if (shown == null) return undefined;
  if (typeof shown === "number") return Number.isFinite(shown) ? String(Math.round(shown * 100) / 100) : undefined;
  const heads: Record<string, number> = {};
  for (const k of KEPT_SHOWN) {
    const v = shown[k];
    if (typeof v === "number" && Number.isFinite(v)) heads[k] = Math.round(v * 100) / 100;
  }
  return Object.keys(heads).length ? JSON.stringify(heads) : undefined;
}

/** `shownAt`: when the page's answer was worked out (its gst_meta.as_of), sent with `shown` only. */
const drillParams = (d: DrillRef, shown?: Shown | null, shownAt?: string | null) => {
  const figure = shownParam(shown);
  return {
    figure: d.figure, gstin: d.gstin, period: d.period, head: d.head ?? undefined, extra: d.extra ?? undefined, shown: figure,
    shown_at: figure ? shownAt ?? undefined : undefined,
  };
};

const m = (name: string) => `gst.api.${name}`;

/** `shown`: the figure as the page showed it, worked out at `shownAt`, so the drawer says whether the documents add
 * up to that. */
export const getBreakup = (d: DrillRef, shown?: Shown | null, shownAt?: string | null) =>
  call<Breakup>(m("breakup"), drillParams(d, shown, shownAt));
/** Every document behind the figure as CSV: a file download, not JSON. */
export const breakupCsvUrl = (d: DrillRef, shown?: Shown | null, shownAt?: string | null) => {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(drillParams(d, shown, shownAt))) if (value) q.set(key, value);
  return `/api/method/accounts_intelligence.gst.api.breakup_csv?${q}`;
};

export const getBoot = () => call<Boot>(m("dashboard_boot"), {});
export const getOverview = (gstin: string, from?: string, to?: string) =>
  call<Overview>(m("overview"), { gstin, from_period: from, to_period: to });
export const getClaims = (tab: Tab, gstin: string, from?: string, to?: string) =>
  call<ClaimsResult>(m("claims"), { tab, gstin, from_period: from, to_period: to });
export const getBill = (doctype: string, name: string) => call<BillDetail>(m("bill_detail"), { doctype, name });
/** `live`: worked out now, past the cache, for figures a confirmation shows right before a write. Only the endpoints
 * that take it (table4, ims_rows, reversals, rule42, gstr3b_periods, credit_ledger); any other refuses live=1. */
const liveArg = (live: boolean) => (live ? "1" : undefined);

export const getTable4 = (gstin: string, period: string, live = false) =>
  call<Table4>(m("table4"), { gstin, period, live: liveArg(live) });
export const getRedList = (gstin: string) => call<{ items: RedItem[]; summary?: RedSummary }>(m("red_list"), { gstin });
export const getFiledPeriods = (gstin: string) => call<FiledPeriod[]>(m("filed_periods"), { gstin });
export const getPortal = (gstin: string) => call<PortalStatus[]>(m("portal_status"), { gstin });

export const claimBills = (doctype: string, names: string[], period: string) =>
  call<Outcome>(m("claim"), { doctype, names: JSON.stringify(names), period }, true);
export const unclaimBills = (doctype: string, names: string[]) =>
  call<Outcome>(m("unclaim"), { doctype, names: JSON.stringify(names) }, true);
/** An empty reason clears the bill's defer reason. */
export const deferBill = (doctype: string, name: string, reason: string, note: string) =>
  call<null>(m("defer"), { doctype, name, reason, note }, true);
export const claimReady = (gstin: string, period: string) => call<Outcome>(m("claim_ready"), { gstin, period }, true);

export const explainItem = (item: RedItem, reason: string, note: string) =>
  call<string>(
    m("explain"),
    {
      rule: item.code, reference_doctype: item.reference_doctype ?? undefined, reference_name: item.reference_name ?? undefined, reason, note,
      gstin: item.gstin, period: item.period ?? undefined,
    },
    true,
  );
export const reopenReview = (review: string) => call<null>(m("reopen"), { review }, true);
export const explainPeriod = (gstin: string, period: string, note: string) =>
  call<null>(m("explain_period"), { gstin, period, note }, true);
export const reopenPeriod = (gstin: string, period: string) => call<null>(m("reopen_period"), { gstin, period }, true);
/** Tie a reopened period out again with its stored filed figures; it locks if it ties. Returns its status. */
export const lockPeriod = (gstin: string, period: string) => call<string>(m("lock_period"), { gstin, period }, true);
export const setFiledFigures = (gstin: string, period: string, figures: { "4A": Record<Row4A, Heads>; "4B": Record<Row4B, Heads>; "4D"?: Record<Row4B, Heads> }) =>
  call<string>(m("set_filed_figures"), { gstin, period, figures: JSON.stringify(figures) }, true);

/** Claim bills missed in a filed return late, each in the first open period after its filed one, with the reason
 * "Missed in an earlier return". The answer's `period` lists every period used, joined with ", ". */
export const claimLate = (doctype: string, names: string[]) =>
  call<Outcome & { period: string }>(m("claim_late"), { doctype, names: JSON.stringify(names) }, true);
export const getFixSuggestion = (gstin: string, period: string) => call<FixSuggestion>(m("fix_suggestion"), { gstin, period });
export const applyFix = (gstin: string, period: string, unclaim: { doctype: string; name: string }[], claim: { doctype: string; name: string }[]) =>
  call<FixResult>(m("apply_fix"), { gstin, period, unclaim: JSON.stringify(unclaim), claim: JSON.stringify(claim) }, true);

export const getGstr1Periods = (gstin?: string) => call<Gstr1Period[]>(m("gstr1_periods"), { gstin });
export const getGstr1Detail = (gstin: string, period: string) => call<Gstr1Detail>(m("gstr1_detail"), { gstin, period });
/** Work the period's books against the filed GSTR-1 again. Reads the books; writes only the stored result. */
export const recomputeGstr1 = (gstin: string, period: string) => call<Gstr1Period>(m("gstr1_recompute"), { gstin, period }, true);
export const getSalesChecks = (gstin?: string, code?: string) => call<SalesChecks>(m("sales_checks"), { gstin, code });

export const getGstr3bPeriods = (gstin?: string, live = false) => call<Gstr3bPeriod[]>(m("gstr3b_periods"), { gstin, live: liveArg(live) });
export const getGstr3bPrepare = (gstin: string, period: string) => call<Gstr3bPrepare>(m("gstr3b_prepare"), { gstin, period });
export const getCreditLedger = (gstin: string, live = false) => call<CreditLedger>(m("credit_ledger"), { gstin, live: liveArg(live) });
export const setLedgerOpening = (gstin: string, values: Heads) =>
  call<{ ok: boolean }>(m("set_ledger_opening"), { gstin, values: JSON.stringify(values) }, true);
/** The ECRS opening: ITC reversed in 4(B)(2) before the start period and not reclaimed yet (the portal's ECRS). */
export const setEcrsOpening = (gstin: string, values: Heads) =>
  call<{ ok: boolean }>(m("set_ecrs_opening"), { gstin, values: JSON.stringify(values) }, true);
/** A notified extension: the due date the period is judged by (days late, interest, late fee). Empty clears it. */
export const setDueDate = (gstin: string, returnType: string, period: string, dueDate: string) =>
  call<Gstr3bPeriod | null>(m("set_due_date"), { gstin, return_type: returnType, period, due_date: dueDate || undefined }, true);
export const setFiledTables = (gstin: string, period: string, tables: HandTables) =>
  call<Gstr3bPeriod>(m("set_filed_tables"), { gstin, period, tables: JSON.stringify(tables) }, true);

export const getReversals = (gstin?: string, rule?: string, state = "all", live = false) =>
  call<Reversals>(m("reversals"), { gstin, rule, state, live: liveArg(live) });
/** Creates a DRAFT "Reversal Of ITC" journal entry for the period; someone checks and submits it in Desk. */
export const bookReversal = (rule: string, gstin: string, items: ({ doctype: string; name: string } | { period: string })[], period: string) =>
  call<{ journal_entry: string; rows: string[] }>(m("book_reversal"), { rule, gstin, items: JSON.stringify(items), period }, true);
/** Creates a DRAFT "Reclaim of ITC Reversal" journal entry for the register rows. */
export const bookReclaim = (registerNames: string[], period?: string) =>
  call<{ journal_entry: string }>(m("book_reclaim"), { register_names: JSON.stringify(registerNames), period }, true);
export const getRule42 = (gstin: string, fy: string, live = false) => call<Rule42>(m("rule42"), { gstin, fy, live: liveArg(live) });

export const getJobwork = (gstin?: string) => call<Jobwork>(m("jobwork"), { gstin });
export const markItc04Filed = (gstin: string, period: string, filed: boolean) =>
  call<unknown>(m("mark_itc04_filed"), { gstin, period, filed: filed ? "1" : "0" }, true);
export const getIsd = (gstin?: string) => call<Isd>(m("isd"), { gstin });
/** api.tdstcs: { rows }; an older server answered the list itself. `period` narrows to one month on the server. */
export const getTdsTcs = (gstin?: string, period?: string) =>
  call<TdsTcs | TdsTcsRow[]>(m("tdstcs"), { gstin, period }).then((d): TdsTcs => (Array.isArray(d) ? { rows: d } : { rows: d?.rows ?? [] }));
export const getSuppliers = (gstin?: string) => call<Suppliers>(m("suppliers"), { gstin });

export const getAnnual = (gstin: string, fy: string) => call<Annual>(m("annual"), { gstin, fy });
export const recomputeAnnual = (gstin: string, fy: string) => call<Annual>(m("annual_recompute"), { gstin, fy }, true);
/** Empty values clear the line. */
export const setAnnualManual = (gstin: string, fy: string, key: string, values: Partial<Record<"taxable" | Head, number>>) =>
  call<Annual>(m("annual_manual"), { gstin, fy, key, values: JSON.stringify(values) }, true);
/** The year as CSV: a file download, not JSON. */
export const annualCsvUrl = (gstin: string, fy: string) =>
  `/api/method/accounts_intelligence.gst.api.annual_csv?${new URLSearchParams({ gstin, fy })}`;

export const getCloseSteps = (gstin: string, period: string) => call<CloseSteps>(m("close_steps"), { gstin, period });
export const getCloseBoard = (period?: string) => call<CloseBoard>(m("close_board"), { period });
export const getNextActions = (gstin?: string) => call<NextAction[]>(m("next_actions"), { gstin });
export const getVerdict = (gstin?: string) => call<Verdict>(m("verdict"), { gstin });

/** `period`: one GSTR-3B period's months; else `range`, the months from one to the other (either may be left out). */
export const getImsRows = (gstin: string, view: ImsView, period?: string, live = false, range: { from?: string; to?: string } = {}) =>
  call<ImsRows>(m("ims_rows"), { gstin, view, period, from_period: range.from, to_period: range.to, live: liveArg(live) });
export const getClaimFlow = (gstin: string, period?: string) => call<ClaimFlow>(m("claim_flow"), { gstin, period });
export const getReverseCharge = (gstin: string, from?: string, to?: string) =>
  call<ReverseCharge>(m("reverse_charge"), { gstin, from_period: from, to_period: to });
/** Saved here; the portal gets it on the next upload. */
export const imsAction = (gstin: string, names: string[], action: ImsDecision) =>
  call<{ done: string[]; refused: Record<string, string> }>(m("ims_action"), { gstin, names: JSON.stringify(names), action }, true);
export const getMatchCandidates = (inward: string) => call<MatchCandidate[]>(m("match_candidates"), { inward });
export const matchLink = (inward: string, doctype: string, name: string) =>
  call<{ message: string }>(m("match_link"), { inward, doctype, name }, true);
export const matchUnlink = (inward: string) => call<{ message: string }>(m("match_unlink"), { inward }, true);

// Portal calls: each reaches the GST portal through India Compliance. Only ever on a person's click.
export const pullNow = (gstin: string) => call<null>(m("pull_now"), { gstin }, true);
export const regenerate2b = (gstin: string, period: string) => call<null>(m("regenerate_2b"), { gstin, period }, true);
/** Whether Regenerate 2B may go now, and why not: read live, without a portal call. */
export interface Regenerate2bCheck {
  ok: boolean;
  /** Why not, in words (null when it may). */
  why: string | null;
  /** The month asked about; without one, the newest month that can be regenerated now (null: none). */
  period: string | null;
  /** Asked without a month: every GSTR-2B month from the GST start period, newest first. */
  months?: { period: string; ok: boolean; why: string | null }[];
}
export const regenerate2bCheck = (gstin: string, period?: string) =>
  call<Regenerate2bCheck>(m("regenerate_2b_check"), { gstin, period });
export const requestOtp = (gstin: string) => call<unknown>(m("request_otp"), { gstin }, true);
export const authenticateOtp = (gstin: string, otp: string) => call<unknown>(m("authenticate_otp"), { gstin, otp }, true);
/** Send the IMS decisions made here to the portal. */
export const imsUpload = (gstin: string) => call<{ message: string }>(m("ims_upload"), { gstin }, true);
/** Fetch IMS from the portal and match it to bills. */
export const imsDownload = (gstin: string) => call<{ message: string }>(m("ims_download"), { gstin }, true);

// Autopilot: the routine work the system does by itself (gst/autopilot.py) ----------------------------------------
/** What autopilot did since the start of today, per kind of action. */
export interface AutopilotDid {
  linked: number;
  accepted: number;
  uploaded: number;
  claimed: number;
  drafts: number;
  /** GSTR-2B regenerations asked for after the portal processed its IMS upload (a server before them: absent). */
  regenerated?: number;
}

export interface AutopilotStatus {
  on: boolean;
  /** ISO datetime of the last run; null when it never ran. */
  last_run: string | null;
  did: AutopilotDid;
  /** GSTINs whose portal session has expired: nothing portal-side runs for them until someone enters an OTP. */
  otp_needed: string[];
  /** Today's failures, newest first. */
  errors: string[];
  /** What autopilot leaves and why, such as "Pull from GST Portal is off". */
  notes?: string[];
  pulls_on?: boolean;
}

/** One thing autopilot did: a GST Log row with source "Autopilot". */
export interface AutopilotAction {
  /** The GST Log row: what Undo takes. */
  name: string;
  /** ISO datetime. */
  at: string | null;
  /** link, accept, upload, claim, draft, regenerate, error. */
  kind: string | null;
  /** The log's action, such as "Claim", "IMS Action". */
  action: string;
  gstin: string | null;
  period: string | null;
  /** The documents: bills (claim), supplier documents (link, accept, upload) or the journal entry (draft). */
  documents: string[];
  count: number;
  /** "<GSTIN>: what was done". */
  message: string | null;
  undone: boolean;
  /** Undo can still take it back; null when not checked (a row read from the log itself): Undo asks the server. */
  undo_ok: boolean | null;
  /** Why it cannot be undone (or "Undone."). */
  why: string | null;
}

/** What one GSTIN's run did. */
export interface AutopilotRunOne extends AutopilotDid {
  session: boolean;
  /** Why nothing was uploaded, or null. */
  upload: string | null;
  /** The GSTR-2B regeneration after a processed upload: "done", "would regenerate <period>", "nothing to
   * regenerate", or why it waits (pulls off, no session, one still pending); null when none was due. */
  regenerate?: string | null;
  errors: Record<string, string>;
  /** Another run holds the GSTIN: nothing was done for it. */
  busy?: boolean | string | null;
}

export const getAutopilotStatus = (gstin?: string) => call<AutopilotStatus>(m("autopilot_status"), { gstin });
/** The autopilot's actions, newest first (the server lists 500 at most). */
export const getAutopilotActivity = (gstin?: string, limit = 200) =>
  call<AutopilotAction[]>(m("autopilot_activity"), { gstin, limit: String(limit) });

/** The most rows autopilot_activity lists; older rows are read from the GST Log itself. */
export const ACTIVITY_CAP = 500;
const LOG_DOCTYPE = "Accounts Intelligence GST Log";

/** Autopilot rows past the first `start`, newest first, read from the GST Log (readable by whoever may undo):
 * the same rows and order autopilot_activity lists, without its undo check (undo_ok null: Undo asks the server). */
export async function getAutopilotLog(gstin: string | undefined, start: number, limit: number): Promise<AutopilotAction[]> {
  const filters: [string, string, string][] = [["source", "=", "Autopilot"]];
  if (gstin) filters.push(["message", "like", `${gstin}:%`]);
  const query = new URLSearchParams({
    fields: JSON.stringify(["name", "creation", "action", "period", "documents", "document_count", "message", "details", "undone"]),
    filters: JSON.stringify(filters), order_by: "creation desc", limit_start: String(start), limit_page_length: String(limit),
  });
  const response = await fetch(`/api/resource/${encodeURIComponent(LOG_DOCTYPE)}?${query}`, { headers: { Accept: "application/json" }, credentials: "same-origin" });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`The GST Log could not be read (the server answered ${response.status}).`);
  const parse = <T,>(text: unknown, empty: T): T => {
    try {
      return typeof text === "string" && text ? (JSON.parse(text) as T) : empty;
    } catch {
      return empty;
    }
  };
  return ((body.data ?? []) as Record<string, unknown>[]).map((row) => {
    const details = parse<Record<string, unknown>>(row.details, {});
    const undone = !!Number(row.undone);
    const kind = typeof details.kind === "string" ? details.kind : null;
    return {
      name: String(row.name), at: typeof row.creation === "string" ? row.creation : null, kind, action: String(row.action ?? ""),
      gstin: typeof details.gstin === "string" ? details.gstin : null, period: typeof row.period === "string" ? row.period : null,
      documents: parse<string[]>(row.documents, []), count: Number(row.document_count) || 0,
      message: typeof row.message === "string" ? row.message : null, undone,
      undo_ok: undone || kind === "upload" || kind === "error" || kind === "regenerate" ? false : null,
      why: undone ? "Undone." : kind === "upload" ? "An upload cannot be taken back: it is on the portal."
        : kind === "regenerate" ? "A GSTR-2B regeneration cannot be taken back: the portal makes it." : null,
    };
  });
}
/** Run autopilot now: link and accept exact matches, upload its own acceptances (with a valid session), claim ready
 * bills, draft reversals. It never pulls from the portal (the pull is its own job, and Portal data's Pull now). */
export const autopilotRun = (gstin?: string) =>
  call<{ gstins?: Record<string, AutopilotRunOne>; skipped?: string }>(m("autopilot_run"), { gstin }, true);
/** Take back one autopilot action where it still can. */
export const autopilotUndo = (logName: string) => call<{ message?: string }>(m("autopilot_undo"), { log_name: logName }, true);

// Home and Compare (gst/home.py, gst/compare.py) -----------------------------------------------------------------
export type CompareState = "ok" | "gap" | "unknown" | "na";

/** One line of Home's comparison: the same figure in the books (ERP), on the GST portal and in IMS. */
export interface HomeCompareRow {
  key: "purchases" | "sales" | "gstr3b" | "ledger" | "reversals" | (string & {});
  label: string;
  erp: number | null;
  portal: number | null;
  ims: number | null;
  gap: number | null;
  state: CompareState;
  /** One short line (80 characters at most). */
  note: string | null;
  /** The longer why, per GSTIN; absent on an older server (its `note` may then be the whole paragraph). */
  note_detail?: string | null;
  /** erp, portal, ims, gap: the documents behind each figure. */
  drill?: Drill;
  link: PageLink | null;
}

/** A POST the frontend can call (with a confirm) to settle a Needs-you item. */
export interface HomeAction {
  label: string;
  /** The whitelisted method, such as "gst.api.claim_ready" (with or without the "accounts_intelligence." prefix). */
  method: string;
  args: Record<string, unknown>;
}

/** Something autopilot cannot settle: a person decides it. */
export interface NeedsYou {
  key: string;
  title: string;
  detail: string | null;
  count: number;
  amount: number | null;
  tone: "red" | "amber";
  action: HomeAction | null;
  link: PageLink | null;
  /** The GSTIN the item is about, when one. */
  gstin?: string | null;
  /** amount: the documents behind it. */
  drill?: Drill;
}

/** Home's header strip: where the period stands. */
export interface HomeHeader {
  period?: string | null;
  /** When the period's GSTR-2B was last downloaded for every month of the return; null when a month is not here. */
  gstr2b_generated_on?: string | null;
  /** IMS actions saved here and not uploaded to the portal yet. */
  ims_not_pushed?: number | null;
  /** "unknown": not shown filed, and not checked since the due date. */
  gstr3b_filed?: boolean | "unknown" | null;
  due_date?: string | null;
  /** What the buckets and Needs you cover, said once: "Open up to Nov 2026 (from Apr 2026)" (cumulative). Absent on
   * an older server, whose buckets are of the period alone. */
  scope_label?: string | null;
}

/** A banner on Home: gstr2b_stale, itc_over_2b (DRC-01C risk), document_changed, due_soon. */
export interface HomeAlert {
  key: string;
  tone: "red" | "amber";
  text: string;
  gstin?: string | null;
  period?: string | null;
  /** itc_over_2b: {claimed, gstr2b, excess}. */
  amounts?: Record<string, number> | null;
  link?: PageLink | null;
}

/** Where the period's ITC stands: claimable_now, claimable_after_fix, ims_pending, missing_in_2b, missing_in_books,
 * reversed_ineligible. `filter` is Compare's arguments (kind, gstin, period, view, preset or status) for exactly its
 * rows. */
export interface HomeBucket {
  key: string;
  label: string;
  count: number;
  taxable: number | null;
  /** The ITC per head. */
  itc: Partial<Heads> | number | null;
  filter: Record<string, string | null | undefined> | null;
  drill?: Drill;
  /** What the bucket covers (the same for each: header.scope_label). */
  note?: string | null;
}

export interface Home {
  note?: string | null;
  header?: HomeHeader | null;
  alerts?: HomeAlert[];
  buckets?: HomeBucket[];
  verdict: Verdict;
  /** The period the comparison is of ("MMYYYY"). */
  period: string;
  compare: HomeCompareRow[];
  needs_you: NeedsYou[];
  autopilot: AutopilotStatus;
}

/** purchases_2a: every GSTR-2A document with its GSTR-2B / books / IMS status and the supplier's filing. */
export type CompareKind = "purchases" | "sales" | "reversals" | "purchases_2a";
export type CompareView = "gaps" | "all";

/** The books' side of a row: a bill (purchases), a Sales Invoice, or the reversal's bill or journal entry. */
export interface CompareErp {
  doctype: string;
  name: string;
  bill_no?: string | null;
  date?: string | null;
  supplier?: string | null;
  taxable: number | null;
  tax: number;
  /** Purchases: the bill's eligible ITC (tax counts ineligible items too). */
  itc?: number | null;
  heads?: Partial<Heads> | null;
  itc_heads?: Partial<Heads> | null;
  itc_status?: string | null;
  claimed_in?: string | null;
}

/** The portal's side: the supplier document (GSTR-2B / IMS) or the filed GSTR-1 / e-invoice document. */
export interface ComparePortal {
  name: string;
  bill_no?: string | null;
  date?: string | null;
  taxable: number | null;
  tax: number | null;
  heads?: Partial<Heads> | null;
  /** Its GSTR-2B (GSTR-1) return period. */
  period: string | null;
  in_2b?: boolean;
  itc_available?: boolean;
  classification?: string | null;
  /** Sales: "GSTR-1" or "e-invoice". */
  source?: string | null;
  gstr1_filed?: boolean | null;
  gstr3b_filed?: boolean | null;
}

/** A document side by side: the books, the portal (GSTR-2B / GSTR-1), and IMS. Statuses are keys of one vocabulary
 * (format.STATUS_LABEL): matched, probable, mismatch, missing_in_2b, missing_in_books, period_mismatch, amended,
 * ims_rejected; sales missing_in_gstr1, missing_irn, in_summary, not_filed, filed_no_data; reversals warning, due,
 * draft, booked, reclaim_due, reclaimed. */
export interface CompareRow {
  key: string;
  gstin?: string | null;
  document: string;
  date: string | null;
  party: string | null;
  party_gstin: string | null;
  erp: CompareErp | null;
  portal: ComparePortal | null;
  /** IMS: our action and the portal's (the last uploaded or downloaded; null when it has none). */
  ims: { action: string | null; on_portal: string | null; pending_upload?: boolean; pending_allowed?: boolean } | null;
  status: string;
  /** accepted, rejected, pending, not_decided; null when the document is not in IMS. */
  ims_status?: string | null;
  /** manual, exact, normalised_number, tolerance. */
  match_rule?: string | null;
  mismatch_fields?: string[] | null;
  /** The IMS action the row should have: "Accepted" or "Pending" (never Rejected); null when none. */
  suggested_ims?: string | null;
  /** Books less portal, signed; null when one side is missing. */
  gap: number | null;
  tone: "ok" | "amber" | "red";
  why: string | null;
  /** Autopilot handled the row. */
  auto: boolean;
  /** Autopilot (on) accepts the row's IMS document on its next run: not a person's to decide. */
  autopilot_next?: boolean;
  /** Reversals: the rule, temporary (37, 37A: 4(B)(2)) or permanent (42 / 43, 17(5): 4(B)(1)), the period due,
   * day 180 (Rule 37) and the journal entry. */
  rule?: string | null;
  type?: "temporary" | "permanent" | null;
  table?: string | null;
  period_due?: string | null;
  day_180?: string | null;
  journal_entry?: string | null;
  /** Reversals, when the server sends them: due in this GSTR-3B, reversed so far, reclaimable. */
  due_now?: number | null;
  reversed?: number | null;
  reclaimable?: number | null;
  /** Sales: the e-invoice. */
  einvoice?: { status: string | null; irn: string | null } | null;
  /** GSTR-2A list: the supplier's filing as GSTR-2A has it. */
  supplier_filing?: { gstr1_filed: boolean; gstr1_filed_on: string | null; gstr3b_filed: boolean; cancelled_on: string | null } | null;
}

export interface CompareCounts {
  all: number;
  matched: number;
  gaps: number;
  /** Rows per status, of every row the filters keep (matched ones too, also past the rows listed). */
  by_status?: Record<string, number>;
}

export interface CompareResult {
  kind?: CompareKind;
  /** The return period compared ("MMYYYY"): the one asked for, else the open one. */
  period?: string;
  gstins?: string[];
  rows: CompareRow[];
  counts: CompareCounts;
  /** More rows than the server lists: narrow the filters. */
  truncated: boolean;
  note?: string | null;
  /** The scope answered ("period" or "open") and what it covers, such as "Open up to Nov 2026 (from Apr 2026)". */
  scope?: string | null;
  scope_label?: string | null;
}

/** Compare grouped by supplier (group_by=supplier): one row per party. */
export interface CompareSupplierRow {
  key: string;
  party: string | null;
  party_gstin: string | null;
  documents: number;
  /** ITC in the books (tax for sales), in GSTR-2B with ITC available (GSTR-1 for sales), accepted in IMS. */
  erp: number;
  portal: number;
  ims_accepted: number;
  gap: number;
  missing_in_2b: number;
  missing_in_books: number;
  mismatch: number;
  probable: number;
  /** IMS actions still open: pending or not decided. */
  ims_pending: number;
  tone: "ok" | "amber" | "red";
  /** The supplier's latest GSTR-1 / GSTR-3B filing as GSTR-2B has it; null when not known. */
  gstr1_filed: boolean | null;
  gstr3b_filed: boolean | null;
  last_followup: string | null;
  /** Bills whose GSTR-2B is not out yet (status 2b_not_out): not missing yet. */
  "2b_not_out"?: number;
  /** Where the follow-up goes: the supplier's email, else its primary contact's; null when it has none. Absent on an
   * older server. */
  followup_to?: string | null;
  /** Why the follow-up cannot be sent now (no GSTIN picked, GSTR-2B not out yet, nothing missing, sent in the last
   * 24 hours, no email); null when it can. Absent on an older server. */
  followup_why?: string | null;
  /** erp, portal, ims: the documents behind each. */
  drill?: Drill;
  /** Compare's filters for this party's documents. */
  filter?: Record<string, string | null>;
}

export interface CompareFilters {
  supplier?: string;
  /** A status, or an IMS filter (ims_accepted, ims_pending, ims_not_decided); comma-separated for several. */
  status?: string;
  head?: string;
  min_gap?: string;
  preset?: string;
  /** Purchases: "period" (the return period's grid, the default) or "open" (what is still open up to the period, from
   * the GST start period: Home's buckets and Needs you). */
  scope?: string;
}

export const getHome = (gstin?: string, period?: string) => call<Home>(m("home"), { gstin, period });

/** Where following a GSTIN's last IMS upload stands (gst/follow.py). */
export interface UploadFollow {
  step: "waiting" | "slow" | "downloading" | "done" | "error";
  message: string;
  at: string;
}

/** The pages' 10-second check: a stamp that moves with every change they show, and the IMS uploads being followed. */
export interface Pulse {
  v: string;
  follow: Record<string, UploadFollow>;
}

export const getPulse = () => call<Pulse>(m("pulse"), {});

/** A figure of the classification and of branch transfers: taxable value, the heads, their tax and the value (taxable
 * + tax); a branch side also counts its documents. */
export type ValueFigure = Partial<Heads> & { taxable?: number | null; tax?: number | null; value?: number | null; count?: number | null };

/** Compare grouped by type (group_by=type, gst/classify.py): goods, services, capital goods, branch transfers in, reverse
 * charge, imports and SEZ (purchases); goods, services, branch transfers out, exempt, exports, SEZ (sales). */
export interface CompareTypeRow {
  key: string;
  type?: string | null;
  label: string;
  documents?: number | null;
  /** The books. */
  erp: ValueFigure;
  /** GSTR-2B (purchases) or the filed GSTR-1 (sales), for the types the portal tells; null when it does not. */
  portal: ValueFigure | null;
  /** Books less portal tax; null when the portal side is not known. */
  gap: number | null;
  tone?: "ok" | "amber" | "red";
  why?: string | null;
  /** erp, portal: the documents behind each. */
  drill?: Drill;
}

export interface CompareTypeTotals {
  erp: ValueFigure;
  portal: ValueFigure | null;
  /** The portal's part that does not say goods, services or capital goods. */
  portal_not_typed: ValueFigure | null;
  drill?: Drill;
}

export type CompareByType = Omit<CompareResult, "rows"> & { rows: CompareTypeRow[]; totals?: CompareTypeTotals | null };

export const getCompareByType = (kind: CompareKind, gstin: string | undefined, period: string | undefined, view: CompareView, filters: CompareFilters = {}) =>
  call<CompareByType>(m("compare"), { kind, gstin, period, view, group_by: "type", ...filters });
export const getCompare = (kind: CompareKind, gstin: string | undefined, period: string | undefined, view: CompareView, filters: CompareFilters = {}) =>
  call<CompareResult>(m("compare"), { kind, gstin, period, view, ...filters });
export const getCompareBySupplier = (kind: CompareKind, gstin: string | undefined, period: string | undefined, view: CompareView, filters: CompareFilters = {}) =>
  call<Omit<CompareResult, "rows"> & { rows: CompareSupplierRow[] }>(m("compare"), { kind, gstin, period, view, group_by: "supplier", ...filters });

/** Email the supplier its bills missing in GSTR-2B of the period, at its primary contact (logged). */
export const supplierFollowup = (gstin: string, supplierGstin: string, period: string) =>
  call<{ sent_to?: string; documents?: number; supplier?: string; contact?: string; message?: string }>(m("supplier_followup"),
    { gstin, supplier_gstin: supplierGstin, period }, true);

/** A Needs-you action: only the app's GST methods are called; the arguments go as the server gave them. */
export function runHomeAction(action: HomeAction) {
  // A bare name ("pull_now", from the setup checklist) is one of api.py's.
  const named = action.method.replace(/^accounts_intelligence\./, "");
  const method = /^[a-z_]+$/.test(named) ? `gst.api.${named}` : named;
  if (!/^gst\.[a-z_.]+$/.test(method)) return Promise.reject(new Error(`Not an action this page can run: ${action.method}`));
  const args: Record<string, string | undefined> = {};
  for (const [key, value] of Object.entries(action.args ?? {})) {
    args[key] = value == null ? undefined : typeof value === "string" ? value : JSON.stringify(value);
  }
  return call<unknown>(method, args, true);
}

// Group server -----------------------------------------------------------------------------------------------
export type CellStatus = "ok" | "red" | "amber" | "missing" | "none";

/** Unexplained red and amber issues of an area, and the explained ones. */
export interface AreaCount {
  red: number;
  amber: number;
  explained: number;
}

export interface GridCell {
  period: string;
  /** With an area asked for, the status and counts are that area's only. */
  status: CellStatus;
  red: number;
  amber: number;
  missing: number;
  claimed: Tile;
  unclaimed: Tile;
  /** Every area's counts (older company sites send none). */
  areas?: Record<string, AreaCount>;
  /** The period's GSTR-1 and GSTR-3B status, as the company site has them. */
  gstr1?: string | null;
  gstr3b?: string | null;
}

export interface GridGstin extends GstinRef {
  received_on: string | null;
  cells: GridCell[];
}

export interface GridCompany {
  pan: string;
  name: string | null;
  site_url: string | null;
  gstins: GridGstin[];
}

export interface Grid {
  months: string[];
  companies: GridCompany[];
}

export interface ChainRow extends Heads {
  buyer: { pan: string; name: string | null };
  seller: { pan: string; name: string | null };
  bill: string;
  bill_no: string | null;
  bill_date: string | null;
  supplier_gstin: string | null;
  buyer_gstin: string | null;
  /** The seller's sales invoice the bill was matched to. */
  matched_sale: string | null;
  ims_action: string | null;
  period_2b: string | null;
  status: string | null;
  claimed_in: string | null;
  step: number | null;
  state: "ok" | "red";
}

export const getGrid = (area?: string) => call<Grid>("gst.group.grid", { area });

/** Company × area over the last twelve months. */
export interface GroupAreas {
  areas: string[];
  companies: { pan: string; name: string | null; site_url: string | null; cells: Record<string, AreaCount & { periods_red: number }> }[];
}
export const getGroupAreas = () => call<GroupAreas>("gst.group.areas", {});
export const getChain = (a?: string, b?: string) => call<{ rows: ChainRow[]; truncated: boolean }>("gst.group.chain", { a, b });

// Compliance calendar (gst/calendar.py) ------------------------------------------------------------------------------
/** notices: a notice, order or application with a due date (key case.<name>, help "cases"). */
export type DutyCycle = "monthly" | "quarterly" | "half_yearly" | "yearly" | "notices";
/** done (known done); due (open, its date not past); overdue (open, known late); unknown (not known: status not
 * checked, bills that cannot be judged, a filing not recorded); not_yet (not due to start); na (does not apply);
 * info (a date to keep, not tracked here). */
export type DutyState = "done" | "due" | "overdue" | "unknown" | "not_yet" | "na" | "info";

/** One GST duty of a GSTIN: a month close step, a return, a payment or a yearly limit. */
export interface Duty {
  /** close.<step> for a month close step; earlier, iff, pmt06, gstr6, qrmp, itc04, rule37, rule37a, rule42, lut;
   * gstr9.<year> and itc_16_4.<year> (one per year). */
  key: string;
  cycle: DutyCycle;
  gstin: string;
  title: string;
  /** What it is for: "Nov 2026", "Jul – Sep 2026", "H1 2026-27", "2026-27"; null when it is the GSTIN's as a whole. */
  period: string | null;
  /** ISO date. */
  due_date: string | null;
  state: DutyState;
  /** How many things are open. */
  count: number;
  detail: string | null;
  link: PageLink | null;
  /** The help guide's entry for it (gst/help.ts). */
  help: string;
}

export interface ComplianceCalendar {
  today: string;
  /** The open duty due soonest (overdue first on the same day); null when nothing is open. */
  now: Duty | null;
  items: Duty[];
}

export const getCalendar = (gstin?: string) => call<ComplianceCalendar>(m("compliance_calendar"), { gstin });

/** Download rows as a real Excel file (.xlsx, made on the server: text stays text, numbers stay numbers). */
export async function downloadExcel(name: string, rows: (string | number | boolean | null | undefined)[][]) {
  const body = new URLSearchParams({ name, rows: JSON.stringify(rows.map((r) => r.map((v) => (v === undefined ? null : v)))) });
  const response = await fetch(`/api/method/accounts_intelligence.${m("excel")}`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", "X-Frappe-CSRF-Token": window.csrf_token ?? "" },
    body,
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error(`The Excel file could not be made (the server answered ${response.status}).`);
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name.replace(/\.(csv|xlsx)$/i, "") + ".xlsx";
  link.click();
  URL.revokeObjectURL(link.href);
}

// Round 6: setup checklist, GSTIN diagnostics, ITC bridge (gst/setup.py…), notices and applications, branch
// transfers, reconciliation statements -------------------------------------------------------------------------------
export type SetupKey = "otp" | "gstr1_filed" | "gstr3b_filed" | "gstr2a" | "ledger_opening" | "turnover_band" | "isd" | "supplier_status"
  | "common_credit" | "account_roles" | "isd_registration";

/** One thing to set up once: done or not, and its one action (a POST, confirmed first) or link. */
export interface SetupItem {
  key: SetupKey | (string & {});
  gstin: string | null;
  done: boolean;
  title: string;
  detail: string | null;
  /** A POST of api.py ("pull_now", "request_otp"…), confirmed first. */
  action: HomeAction | null;
  /** A GST page. */
  link: PageLink | null;
  /** A Desk route, such as Accounts Intelligence Settings. */
  route?: string | null;
}

export const getSetupChecklist = () => call<SetupItem[]>(m("setup_checklist"), {});

// GST account roles (gst/account_roles.py): which ledger account plays which part in each GSTIN's GST --------------
/** The roles of Accounts Intelligence Settings' GST account roles table, in its order. */
export const ACCOUNT_ROLES = [
  "Electronic credit ledger", "Unclaimed ITC", "Electronic cash ledger", "Tax payable", "RCM statement", "Negative liability",
  "ITC reversed, reclaimable", "ITC reversed, permanent", "Interest", "Late fee", "Penalty", "Mismatch suspense",
  "Internal non-GST transfer",
] as const;
/** IGST, CGST, SGST, Cess, or All (an account of every head). */
export type RoleHead = "IGST" | "CGST" | "SGST" | "Cess" | "All";

/** One row the account names suggest: the account plays the role, under the head, for the GSTIN. */
export interface RoleRow {
  gstin: string;
  role: string;
  tax_head: RoleHead | (string & {});
  account: string;
}

export interface SuggestedRole extends RoleRow {
  /** What in the name placed it ("Electronic credit ledger" in its name, Haryana (06…); head IGST). */
  why: string;
  /** Already in the settings' table, as suggested. */
  mapped: boolean;
  /** The account is in the table under another role, head or GSTIN: "Unclaimed ITC (IGST) of 06…". */
  mapped_as: string | null;
  gl_entries: number;
  /** Debit − credit of its GL entries. */
  balance: number;
}

export interface RoleSuggestion {
  company: string;
  gstins: { gstin: string; state: string | null; isd: boolean }[];
  rows: SuggestedRole[];
  /** Accounts whose GSTIN or head the name cannot tell: mapped by hand. */
  unplaced: { account: string; role: string | null; tax_head: string; why: string; gstins: string[] }[];
  /** Legacy, duplicate, rate-specific, unused or group accounts: move the balance, then disable (never delete). */
  redundant: { account: string; why: string; advice: string; gl_entries: number; balance: number }[];
  /** Accounts under the wrong root type (balance sheet side). */
  classification: { account: string; root_type: string; expected: string; why: string }[];
  /** India Compliance's own GST accounts by type ("Input", "Output"…): they stay in GST Settings. */
  india_compliance: Record<string, string[]>;
}

/** The suggestion read from the account names; writes nothing. */
export const getRoleSuggestion = () => call<RoleSuggestion>("gst.account_roles.suggest", {});
/** Write the rows into Accounts Intelligence Settings (Accounts Manager, System Manager); rows already there are
 * skipped, and a row that breaks the table's rules refuses the whole write. */
export const applyRoleSuggestion = (rows: RoleRow[]) =>
  call<{ added: number; rows: RoleRow[] }>("gst.account_roles.apply_suggestion", {
    rows: JSON.stringify(rows.map(({ gstin, role, tax_head, account }) => ({ gstin, role, tax_head, account }))),
  }, true);

export type RoleLineKey = "credit_ledger" | "unclaimed" | "tax_payable" | "negative_liability" | "suspense";

/** One line of the role statement: the role's accounts in the books against what the returns or the register say. */
export interface RoleLine {
  key: RoleLineKey | (string & {});
  role: string;
  label: string;
  accounts: string[];
  /** Every account has its head: compared per head. Else on the total (an account of every head). */
  by_head: boolean;
  books: Heads | null;
  books_total: number | null;
  expected: Heads | null;
  expected_total: number | null;
  /** Expected − books. */
  difference: Heads | null;
  difference_total: number | null;
  /** ties, differs, not_known (with why), na (filed after the next period ended: not compared). */
  state: "ties" | "differs" | "not_known" | "na" | (string & {});
  why: string | null;
  window?: { after: string | null; end: string; until: string } | null;
  /** books, expected: the documents behind each. */
  drill?: Drill;
}

export interface RoleStatement {
  gstin: string;
  tolerance?: number;
  /** Per line, its accounts mapped for the GSTIN (none: the line is not known). */
  mapped: Partial<Record<RoleLineKey, string[]>>;
  /** Every filed GSTR-3B period, oldest first. */
  rows: { period: string; filed_on: string | null; end: string | null; until: string | null; lines: RoleLine[] }[];
}

/** The GSTIN's role accounts against its filed GSTR-3B returns and the claim register, per filed period. */
export const getRoleStatement = (gstin: string, period?: string) =>
  call<RoleStatement>("gst.liability.roles.statement", { gstin, period });

/** Every GSTIN on the company's addresses, and whether it is counted here: when not, why (another PAN, the address
 * disabled, not linked to the company, no PAN on Company). */
export interface GstinSetup {
  /** Null for an address carrying another PAN's GSTIN (its address is named, never the GSTIN). */
  gstin: string | null;
  address: string | null;
  addresses?: string[];
  state: string | null;
  location: string | null;
  /** ISD, or the address's GST category. */
  category: string | null;
  isd?: boolean;
  counted: boolean;
  /** Why it is not counted. */
  why: string | null;
  /** Something to know about a counted one, such as an ISD whose address does not say so. */
  note?: string | null;
}

export const getGstinSetup = () => call<GstinSetup[]>(m("gstin_setup"), {});

/** A walk from one figure to another: each line adds or takes off, signed per head. */
export interface WalkLine {
  key?: string;
  label: string;
  /** "+" or "-" (the heads are then as the line shows them, under Add or Less); absent: the heads carry the sign. */
  sign?: "+" | "-" | null;
  heads: Partial<Heads>;
  /** How many documents make the line, when it is documents. */
  count?: number | null;
  drill?: DrillRef | Drill | null;
  note?: string | null;
}

/** ITC of the bills posted in the month (books) against the ITC claimed in the month's return, and the lines between. */
export interface ItcBridge {
  gstin?: string | null;
  period?: string | null;
  by_posting: Partial<Heads>;
  /** Table 4(C) of the claim register for the month's return. */
  by_claim: Partial<Heads>;
  /** Each signed as it adds to by_posting (claimed later, not claimed, not claimable, claimed earlier, outside the
   * register, posted earlier or later, reversals, reclaims); with them by_posting reaches by_claim. */
  lines: WalkLine[];
  /** by_claim less by_posting and the lines: nil. */
  difference?: Partial<Heads> | null;
  /** by_posting and by_claim: the documents behind each. */
  drill?: Drill | null;
  note?: string | null;
}

/** One GSTIN's month (gst/bridge.py). */
export const getItcBridge = (gstin: string, period: string | undefined) => call<ItcBridge>(m("itc_bridge"), { gstin, period });

// Notices and applications (Accounts Intelligence GST Case) ---------------------------------------------------------
export const CASE_DOCTYPE = "Accounts Intelligence GST Case";
export type CaseKind = "Notice" | "Order" | "Application";
export const CASE_STATUSES = ["Pending", "Replied", "Hearing", "Order received", "Closed", "Appeal"] as const;

/** Per head: tax, interest, penalty, late fee, and their total. */
export type CaseHeads = Partial<Record<"tax" | "interest" | "penalty" | "late_fee" | "total", number | null>>;

export interface CasePayment {
  paid_on: string | null;
  head: string | null;
  amount: number;
  /** Cash or credit ledger. */
  paid_from: string | null;
  /** DRC-03 / challan (CIN) reference. */
  reference: string | null;
  journal_entry: string | null;
  payment_entry: string | null;
}

/** One notice, order or application (gst/cases.py). */
export interface GstCase {
  name: string;
  kind: CaseKind | (string & {});
  /** ASMT-10, DRC-01, DRC-01A, DRC-01B, DRC-01C, DRC-07, GSTR-3A, REG-14, REG-31, RFD-01, LUT, APL-01… Other (the
   * doctype's list: never hard-coded here). */
  form: string | null;
  reference_no: string | null;
  gstin: string | null;
  subject?: string | null;
  /** MMYYYY: the periods it is about. */
  period_from?: string | null;
  period_to?: string | null;
  issued_on?: string | null;
  due_date: string | null;
  /** Next hearing, reply or compliance date: a Replied, Hearing or Appeal case is due by it. */
  next_date?: string | null;
  /** The date the case is due by (state, days_left): Pending its due date; an order its due date while unpaid or open
   * to appeal; Replied / Hearing / Appeal its next date; closed none. */
  due_by?: string | null;
  /** CGST Act section of the demand: 73, 74, 74A, 76, 122-125, 129, 130, Other. */
  section?: string | null;
  status: string;
  /** In favour, Against, Partly; null while open. */
  outcome?: string | null;
  closed_on?: string | null;
  authority?: string | null;
  demand?: CaseHeads | null;
  paid?: CaseHeads | null;
  /** Demand less paid of an open case; 0 once closed. */
  outstanding?: number | null;
  /** Refund and other applications. */
  amount_applied?: number | null;
  amount_granted?: number | null;
  /** Tax paid: "Claimable as ITC" or "Expense". */
  tax_treatment?: string | null;
  notes?: string | null;
  payments?: CasePayment[];
  attachments?: { name: string; file_name: string | null; file_url: string | null }[];
  /** overdue, due_soon, open, closed. */
  state?: "overdue" | "due_soon" | "open" | "closed" | (string & {});
  tone?: "red" | "amber" | null;
  /** Days to the due date (negative once past). */
  days_left?: number | null;
  open?: boolean;
  /** The Desk form. */
  link?: string | null;
}

export interface CasesTotals {
  pending: number;
  due_7d: number;
  overdue: number;
  demand: number;
  paid: number;
  outstanding?: number;
}

export interface Cases {
  rows: GstCase[];
  totals: CasesTotals;
  /** The form's choices: kind, form, status, outcome, tax_treatment, head, paid_from. */
  options?: Record<string, string[]>;
}

export const getCases = (gstin?: string, kind?: string, status?: string) => call<Cases>(m("cases"), { gstin, kind, status });

/** A line that explains a branch pair's difference: booked for another amount, in another month, not booked, no
 * sender invoice. */
export interface BranchLine extends ValueFigure {
  key: string;
  label: string;
  drill?: DrillRef | null;
}

/** Branch transfers between two of the company's own GSTINs: the sender's invoices against the receiver's bills. */
export interface BranchPair {
  sender: string;
  receiver: string;
  /** Whether the receiver's books are here (one of the company's GSTINs on this site). */
  receiver_books?: boolean;
  sent: ValueFigure;
  /** Null when the receiver's books are not here. */
  booked: ValueFigure | null;
  difference: ValueFigure | null;
  matched?: number | null;
  lines?: BranchLine[];
  tone?: "ok" | "amber" | "red";
  why?: string | null;
  /** sent, booked, difference: the documents behind each. */
  drill?: Drill | null;
}

export interface BranchTransfers {
  period?: string | null;
  gstins?: string[];
  pairs: BranchPair[];
  totals?: { sent: ValueFigure; booked: ValueFigure; difference: ValueFigure } | null;
  note?: string | null;
}

export const getBranchTransfers = (period: string, gstin?: string) =>
  call<BranchTransfers>(m("branch_transfers"), { period, gstin });

// Reconciliation statements ------------------------------------------------------------------------------------------
export type ReconKey = "gstr1_books" | "2b_books" | "3b_2b" | "gstr1_3b" | "rcm_cash" | "liability";

/** A statement: a start figure, the lines that add or take off, the end figure, and what nothing explains. */
export interface ReconStatement {
  key: ReconKey | (string & {});
  title: string;
  /** heads null: not known (state not_known). */
  start: { label: string; heads: Partial<Heads> | null; drill?: DrillRef | Drill | null };
  /** Only the lines that move the figure. */
  lines: WalkLine[];
  end: { label: string; heads: Partial<Heads> | null; drill?: DrillRef | Drill | null };
  /** End less start less the lines; null when not known. */
  unexplained: Partial<Heads> | null;
  /** nil: explained to the rupee; difference: something unexplained; not_known: a figure is missing (why). */
  state: "nil" | "difference" | "not_known";
  why: string | null;
}

export const getReconciliations = (gstin: string | undefined, period: string | undefined) =>
  call<ReconStatement[] | { statements: ReconStatement[]; period?: string | null }>(m("reconciliations"), { gstin, period });
