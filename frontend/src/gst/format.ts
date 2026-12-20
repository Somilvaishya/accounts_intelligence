// Periods, amounts, links and labels for the GST pages.
import { HEADS, STATUS_UNKNOWN, type Boot, type Head, type Heads, type PageName, type StepState } from "./api";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const PERIOD = /^(0[1-9]|1[0-2])\d{4}$/;

// Periods are "MMYYYY", as India Compliance writes them. Compare them only through periodKey ("YYYYMM"):
// "122025" sorts after "012026" as a plain string.
export const isPeriod = (value: string | null | undefined): value is string => !!value && PERIOD.test(value);
export const periodKey = (period: string) => period.slice(2) + period.slice(0, 2);
export const byPeriod = (a: string, b: string) => periodKey(a).localeCompare(periodKey(b));

/** "112026" → "Nov 2026". Anything else (such as "Deferred") is shown as it is. */
export function periodLabel(period: string | null | undefined) {
  if (!period) return "—";
  return isPeriod(period) ? `${MONTHS[Number(period.slice(0, 2)) - 1]} ${period.slice(2)}` : period;
}

export function shiftPeriod(period: string, months: number) {
  const index = Number(period.slice(2)) * 12 + Number(period.slice(0, 2)) - 1 + months;
  return `${String((index % 12) + 1).padStart(2, "0")}${Math.floor(index / 12)}`;
}

/** Every period from `from` to `to`, oldest first. */
export function periodsBetween(from: string, to: string) {
  const result: string[] = [];
  for (let p = from; periodKey(p) <= periodKey(to) && result.length < 600; p = shiftPeriod(p, 1)) result.push(p);
  return result;
}

/** The financial year (April to March) a period falls in. */
export function financialYear(period: string) {
  const month = Number(period.slice(0, 2));
  const start = month >= 4 ? Number(period.slice(2)) : Number(period.slice(2)) - 1;
  return { label: `FY ${start}-${String((start + 1) % 100).padStart(2, "0")}`, from: `04${start}`, to: `03${start + 1}` };
}

/** The quarter (Apr-Jun, Jul-Sep, Oct-Dec, Jan-Mar) a period falls in. */
export function quarter(period: string) {
  const month = Number(period.slice(0, 2));
  const first = month - ((month - 1) % 3);
  const from = `${String(first).padStart(2, "0")}${period.slice(2)}`;
  const to = shiftPeriod(from, 2);
  return { label: `${MONTHS[first - 1]}–${MONTHS[first + 1]} ${period.slice(2)}`, from, to };
}

// A period standing alone in a server message: six digits MMYYYY (month 01-12, year 2017-2099), not part of a
// word, a bill number ("SI/112026", "INV-112026-1") or an amount ("112050.00", "₹112050").
const STANDALONE_PERIOD = /(?<![A-Za-z0-9/₹-])(0[1-9]|1[0-2])(20(?:1[7-9]|[2-9]\d))(?![A-Za-z0-9/-]|\.\d)/g;

/** "Filed GSTR-3B 042026 figures…" → "Filed GSTR-3B Apr 2026 figures…": periods inside server messages. */
export const humanize = (text: string | null | undefined) =>
  (text ?? "").replace(STANDALONE_PERIOD, (_, m: string, y: string) => `${MONTHS[Number(m) - 1]} ${y}`);

const twoPlaces = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const whole = new Intl.NumberFormat("en-IN");

const round = (value: number) => {
  const r = Math.round(value * 100) / 100;
  return r === 0 ? 0 : r;
};

/** 1234567.5 → "12,34,567.50"; -5 → "-5.00". */
export const amount = (value: number | null | undefined) => (value == null ? "—" : twoPlaces.format(round(value)));

/** 1234567.5 → "₹12,34,567.50"; -5 → "-₹5.00". */
export function rupees(value: number | null | undefined) {
  if (value == null) return "—";
  const r = round(value);
  return `${r < 0 ? "-" : ""}₹${twoPlaces.format(Math.abs(r))}`;
}

export const count = (value: number | null | undefined) => (value == null ? "—" : whole.format(value));

// An amount standing alone in a server message: digits with exactly two decimals, not already grouped or after ₹,
// not part of a word, a document number ("INV-2026.01") or a rate ("18.00%"). Older servers write them bare.
const BARE_AMOUNT = /(?<![\w₹,./-])(-?\d+)\.(\d{2})(?![\w%]|\.\d)/g;

/** "tax payable 70241.63" → "tax payable ₹70,241.63": amounts inside a server message, in Indian format. */
export const moneyText = (text: string | null | undefined) =>
  (text ?? "").replace(BARE_AMOUNT, (_, units: string, paise: string) => rupees(Number(`${units}.${paise}`)));

/** "1 bill", "12 bills". */
export const bills = (n: number) => `${whole.format(n)} ${n === 1 ? "bill" : "bills"}`;

export const HEAD_LABEL: Record<Head, string> = { igst: "IGST", cgst: "CGST", sgst: "SGST", cess: "Cess" };

/** IGST + CGST + SGST + Cess. */
export const taxOf = (heads: Partial<Heads> | null | undefined) =>
  round(HEADS.reduce((t, h) => t + (heads?.[h] ?? 0), 0));

export const zeroHeads = (): Heads => ({ igst: 0, cgst: 0, sgst: 0, cess: 0 });

export function addHeads(target: Heads, values: Partial<Heads> | null | undefined, sign = 1) {
  for (const h of HEADS) target[h] = round(target[h] + sign * (values?.[h] ?? 0));
  return target;
}

/** A JSON string of heads from the server, or null when it is empty or cannot be read. */
export function parseJson<T>(text: string | null | undefined): T | null {
  if (!text) return null;
  try {
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

/** A document in Desk, on this site. */
export const deskUrl = (doctype: string | null | undefined, name: string | null | undefined) =>
  `/app/${(doctype ?? "").toLowerCase().replace(/ /g, "-")}/${encodeURIComponent(name ?? "")}`;

/** The GST section's own records open on their page here, never in Desk (owner 2026-12-13): a GSTR-1 / GSTR-3B record
 * on its return page for that GSTIN and period, ITC-04 on Job work, a GST Period on the GSTR-3B tie-out, a GST Annual on
 * Annual. Null for any other doctype (an ERPNext document: Desk). */
export function ownPage(doctype: string | null | undefined, name: string | null | undefined):
  { path: string; params: Record<string, string>; label: string } | null {
  if (!doctype || !name) return null;
  if (doctype === "Accounts Intelligence GST Return") {
    const m = /^(GSTR-1|GSTR-3B|ITC-04)-([0-9A-Z]{15})-(\d{6})$/.exec(name);
    if (!m) return null;
    const [, type, gstin, period] = m;
    if (type === "ITC-04") return { path: "/gst/jobwork", params: { gstin }, label: `ITC-04 · ${gstin}` };
    return { path: type === "GSTR-1" ? "/gst/gstr1" : "/gst/gstr3b", params: { gstin, period }, label: `${type} ${periodLabel(period)}` };
  }
  if (doctype === "Accounts Intelligence GST Period") {
    const m = /^([0-9A-Z]{15})-(\d{6})$/.exec(name);
    return m ? { path: "/gst/gstr3b", params: { gstin: m[1], period: m[2], tab: "4" }, label: `GSTR-3B ${periodLabel(m[2])} · Table 4` } : null;
  }
  if (doctype === "Accounts Intelligence GST Annual") {
    const m = /^([0-9A-Z]{15})-(.+)$/.exec(name);
    return m ? { path: "/gst/annual", params: { gstin: m[1], fy: m[2] }, label: `GSTR-9 ${m[2]}` } : null;
  }
  if (doctype === "Accounts Intelligence GST Reversal") return { path: "/gst/reversals", params: {}, label: "Reversal register" };
  return null;
}

/** Where each page of the GST section lives. The overview is `home` (it differs on the group server). */
export function pagePath(page: PageName, home: string) {
  if (page === "overview" || page === "home") return home;
  // Filed periods became the GSTR-3B page; its Table 4 tab is the tie-out.
  return page === "periods" ? "/gst/gstr3b" : `/gst/${page}`;
}

export const PAGE_LABEL: Record<PageName, string> = {
  overview: "Overview",
  close: "Month close",
  issues: "Issues",
  ims: "IMS & matching",
  claims: "Claims",
  periods: "GSTR-3B",
  portal: "Portal data",
  gstr1: "GSTR-1",
  sales: "Invoices & HSN",
  gstr3b: "GSTR-3B",
  ledger: "Credit ledger",
  reversals: "Reversals",
  jobwork: "Job work (ITC-04)",
  isd: "ISD",
  tdstcs: "TDS / TCS credits",
  suppliers: "Suppliers",
  annual: "Annual (GSTR-9 / 9C)",
  home: "Home",
  compare: "Compare",
  returns: "Returns",
  cases: "Notices & applications",
  reconciliations: "Reconciliations",
  rcm: "Reverse charge",
  flow: "Claim flow",
};

/** Which registration a GSTIN is, for a person: its state, then what tells it apart from another GSTIN of the same
 * state ("Registration 2", "ISD"; boot sends none when it is alone in its state, owner 2026-12-20). */
export function gstinPlace(g: { state: string; location?: string | null } | undefined | null) {
  if (!g) return "";
  const place = g.location?.trim();
  return place && place.toLowerCase() !== g.state.toLowerCase() ? `${g.state} · ${place}` : g.state;
}

/** "Delhi · 07AAACK1234F1Z5", or "Delhi · ISD · 07…" for one of two Delhi registrations. */
export const gstinLabel = (g: { gstin: string; state: string; location?: string | null }) => `${gstinPlace(g)} · ${g.gstin}`;


export const STATE_LABEL: Record<StepState, string> = {
  done: "Done",
  todo: "To do",
  blocked: "Blocked",
  missing: "Data missing",
  na: "Not applicable",
};

/** A return step (GSTR-1, GSTR-3B) whose filing status was not checked since its due date: the server marks it
 * "missing" with the detail "Filing status not checked since …". Shown amber as "Status not known", never late. */
export const statusUnknownStep = (s: { key: string; state: StepState; detail: string | null; status_unknown?: boolean }) =>
  s.status_unknown ?? (s.state === "missing" && (s.key === "gstr1" || s.key === "filed") && /^Filing status (not|never) checked/.test(s.detail ?? ""));

/** A label and tone for a server value: the map's, else the value itself, muted (a value a newer server adds). */
export const lookup = (map: Record<string, [Tone | "none", string]>, value: string): [Tone | "none", string] => map[value] ?? ["muted", value];

/** A step's state badge: its label and tone. */
export function stepBadge(s: { key: string; state: StepState; detail: string | null; status_unknown?: boolean }): [string, Tone] {
  if (statusUnknownStep(s)) return [STATUS_UNKNOWN, "warn"];
  return [STATE_LABEL[s.state] ?? s.state, STATE_TONE[s.state] ?? "muted"];
}

export const STATE_TONE: Record<StepState, Tone> = {
  done: "good",
  todo: "warn",
  blocked: "bad",
  missing: "bad",
  na: "muted",
};

export const isBill = (doctype: string | null | undefined) => !!doctype && ["Purchase Invoice", "Bill of Entry", "ISD Recipient Invoice"].includes(doctype);

/** Whether pulls from the GST portal are on; an older server calls it pull_enabled. */
export const pullsOn = (boot: Boot | undefined) => !!(boot?.pulls_enabled ?? boot?.pull_enabled);

/** Accounts Intelligence Settings in Desk. */
export const settingsRoute = (boot: Boot | undefined) => boot?.settings_route || "/app/accounts-intelligence-settings";

export const STEP_LABEL: Record<number, string> = {
  1: "Matched",
  2: "IMS decided",
  3: "Portal confirms",
  4: "In GSTR-2B",
};

export const RULES: Record<string, string> = {
  R1: "Claimed, but rejected in IMS",
  R2: "Claimed, but pending in IMS",
  R3: "Claimed, but in no GSTR-2B",
  R4: "Claimed before it reached GSTR-2B",
  R5: "In a filed period's GSTR-2B, not claimed",
  R6: "In GSTR-2B with no bill",
  R7: "IMS action not uploaded",
  R8: "Still No Action in IMS after GSTR-2B",
  R9: "Claimed amount differs from GSTR-2B",
  R10: "Claimed, but GSTR-2B says ITC not available",
  R11: "Credit note: declared reduction is wrong",
  R12: "Claimed bill cancelled in a locked period",
  R13: "Filed GSTR-3B does not tie to the books",
  R14: "Books changed after the period locked",
  R15: "Unclaimed near or past the Section 16(4) date",
  R16: "ITC claim period changed outside the register",
  R17: "GSTR-2B documents downloaded differ from GSTR-2B's own summary",
  S1: "Invoice differs between books and filed GSTR-1",
  S2: "Sales books changed after GSTR-1 was filed",
  S3: "GSTR-1 tax differs from GSTR-3B 3.1",
  S4: "GSTR-1 not filed by its due date",
  E1: "E-invoice (IRN) missing",
  E2: "E-invoice failed or cancellation pending",
  E3: "Cancelled invoice with a live IRN",
  E4: "E-way bill missing",
  E5: "Cancelled invoice with a live e-way bill",
  H1: "HSN code missing or too short",
  H2: "HSN code not in the HSN master",
  H3: "HSN summary filed differs from the books",
  L1: "Filed GSTR-3B table differs from the books",
  L2: "RCM credit taken ahead of RCM tax paid",
  L3: "Interest due is more than interest paid",
  L4: "Late fee due is more than late fee paid",
  L5: "Credit ledger differs from the books' input tax",
  L6: "Output tax left in the books after the set-off",
  L7: "Rule 86B: less than 1% of output tax paid in cash",
  L8: "Credit ledger accounts differ from the credit ledger rebuilt from the returns",
  L9: "Unclaimed ITC accounts differ from the register's unclaimed ITC",
  L10: "Tax payable accounts differ from 6.1 tax paid in cash",
  L11: "GST suspense account not nil",
  L12: "Filed GSTR-3B Table 4 row differs from the books (4(A)(1)-(4), 4(B)(1), 4(D)(1))",
  L13: "Filed GSTR-3B 4(A)(1), 4(A)(4) or 4(D)(2) differs from GSTR-2B",
  L14: "4(D)(1) reclaim beyond the ECRS balance (the opening entered and the returns since)",
  L15: "Books' GSTR-3B liability differs from GSTN's auto-populated liability (GSTR-1 / 1A)",
  L16: "Books' GSTR-3B ITC differs from GSTN's auto-populated ITC (GSTR-2B)",
  N1: "DRC-01B notice risk (Rule 88C): GSTR-1 tax above GSTR-3B tax",
  N2: "DRC-01C notice risk (Rule 88D): GSTR-3B ITC above GSTR-2B",
  B1: "Section 17(5): bill may carry blocked credit",
  B2: "Supplier credit note pending in IMS: ITC to reduce",
  B3: "Internal non-GST transfer between two GSTINs: a supply that needs GST",
  V1: "Rule 37: unpaid after 180 days, credit not reversed",
  V2: "Rule 37: credit reclaimed while still unpaid",
  V3: "Rule 37A: supplier's GSTR-3B not filed, credit not reversed",
  V4: "Rules 42/43: common credit reversal not as required",
  V5: "Section 17(5) / Rule 38 reversal booked as Others: 4(B)(2), not 4(B)(1)",
  J1: "Inputs at a job worker for over a year",
  J2: "Capital goods at a job worker for over three years",
  J3: "ITC-04 not marked filed after its due date",
  I1: "ISD credit received and not distributed",
  I2: "ISD credit in GSTR-2B with no ISD invoice booked",
  I3: "Common input service received at a regular GSTIN, not through the ISD",
  T1: "TDS / TCS credit on the portal differs from the books",
  T2: "E-commerce sales with no TCS credit",
  T3: "E-commerce: operator's GSTR-8 differs from GSTR-1 Table 14(a)",
  A1: "Bill from a supplier whose GSTIN was cancelled",
  A2: "Bill not in the supplier's GSTR-1",
  A3: "Supplier's GSTR-3B not filed",
  Y1: "GSTR-9 table differs from the year's returns",
  Y2: "GSTR-9C: books and GSTR-9 not reconciled",
};

export const MISSING: Record<string, string> = {
  D1: "GSTR-2B not downloaded",
  D2: "GSTR-3B filing not confirmed",
  D3: "Filed GSTR-3B figures not downloaded",
  D4: "IMS not received in the last 24 hours",
  D5: "GSTR-2B older than the last IMS upload",
  D6: "Portal session expired",
  D7: "Download queued for over 24 hours",
  D8: "GSTIN of another PAN on a company address",
  D9: "GSTR-1 filed figures not downloaded",
  D10: "GSTR-2A not downloaded",
  D11: "Turnover band not set",
  D12: "Credit ledger opening not entered",
  D13: "TDS / TCS receivable account not set",
};

// The server's titles of every issue code (boot.codes), known once the boot data is in.
let serverCodes: Record<string, string> = {};

export function knowCodes(codes: Record<string, string> | undefined) {
  if (codes) serverCodes = codes;
}

/** "V1" → "Rule 37: unpaid after 180 days, credit not reversed": the server's title, else the one kept here. */
export const codeTitle = (code: string) => serverCodes[code] ?? RULES[code] ?? MISSING[code] ?? "";

/** Words the pages use that need a line of help, shown as a tooltip. */
export const HELP: Record<string, string> = {
  "RD - B2B": "Registered supplier, business to business: the bill goes through IMS and GSTR-2B before it can be claimed",
  "RD - SEZ / UIN / Overseas goods": "From an SEZ unit, a UIN holder or overseas: claimed once it is in GSTR-2B, with no IMS step",
  "RD - Imports": "Import of goods (Bill of Entry): claimed once it is in GSTR-2B",
  "RD - ISD": "Credit distributed by an Input Service Distributor: claimed once it is in GSTR-2B",
  "RD - PoS-restricted": "Place-of-supply rules block the credit: it goes to 4(D)(2), not claimed",
  "RCM - import of services": "Reverse charge on imported services: credit once the tax is paid in GSTR-3B",
  "RCM - registered": "Reverse charge from a registered supplier: credit once the tax is paid in GSTR-3B",
  "RCM - unregistered": "Reverse charge from an unregistered supplier: credit once the tax is paid in GSTR-3B",
  "URD / Composition / no ITC": "Unregistered or composition supplier, or no ITC on the bill: nothing to claim",
  "4A IMPG": "GSTR-3B Table 4A(1): import of goods",
  "4A IMPS": "GSTR-3B Table 4A(2): import of services",
  "4A ISRC": "GSTR-3B Table 4A(3): inward supplies liable to reverse charge",
  "4A ISD": "GSTR-3B Table 4A(4): inward supplies from an ISD",
  "4A OTH": "GSTR-3B Table 4A(5): all other ITC (ordinary bills from registered suppliers)",
  "Tie-out": "After filing: the filed GSTR-3B (Table 4 and the other tables) checked against the books and the claim register",
  "Filed – no data": "The GSTR-1 is filed, but what was filed is not downloaded yet: the books cannot be compared with it",
  [STATUS_UNKNOWN]: "Not shown filed, and its filing status was not checked since the due date: fetch it on Portal data",
  Desk: "Open the document in ERPNext (Desk), in a new tab",
};

/** Issue areas: what the Issues page filters on. More come with later milestones. */
export const AREAS: [string, string][] = [
  ["itc", "ITC claims"], ["reversal", "Reversals"], ["suppliers", "Suppliers"], ["sales", "Sales"], ["liability", "Liability"],
  ["jobwork", "Job work"], ["isd", "ISD"], ["tdstcs", "TDS / TCS"], ["annual", "Annual"], ["data", "Missing data"],
];
export const AREA_LABEL: Record<string, string> = Object.fromEntries(AREAS);

export const codeOrder = (a: string, b: string) =>
  a.charAt(0).localeCompare(b.charAt(0)) || Number(a.slice(1)) - Number(b.slice(1));

/** Colour carries meaning only: green fine, amber look soon, red wrong, indigo explained (never green). */
export const BADGE = {
  good: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:ring-emerald-500/30",
  warn: "bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-500/30",
  bad: "bg-rose-50 text-rose-800 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/30",
  explained: "bg-accent-soft text-accent ring-accent/30",
  muted: "bg-sunken text-ink-2 ring-line",
};
export type Tone = keyof typeof BADGE;

/** A tie-out status in words: a reopened period stays reopened, gap or not, until someone locks it again. */
export const periodStatusLabel = (status: string) => (status === "Reopened" ? "Reopened — lock again when done" : status);

export const PERIOD_TONE: Record<string, Tone> = {
  Tied: "good",
  Gap: "bad",
  Explained: "explained",
  "Awaiting filed data": "warn",
  Unreadable: "bad",
  Reopened: "warn",
};

export const GSTR1_TONE: Record<string, Tone> = {
  "Not due": "muted",
  Due: "warn",
  Overdue: "bad",
  "Filed – no data": "warn",
  Ties: "good",
  Differs: "bad",
  "Not computed": "warn",
  [STATUS_UNKNOWN]: "warn",
};

export const GSTR3B_TONE: Record<string, Tone> = {
  Ties: "good",
  Differs: "bad",
  "Awaiting filed data": "warn",
  "Partly unreadable": "bad",
  "Not filed": "warn",
  [STATUS_UNKNOWN]: "warn",
};

export const TABLE_TONE: Record<string, Tone> = { ties: "good", differs: "bad", unreadable: "warn", na: "muted" };
export const TABLE_STATE_LABEL: Record<string, string> = { ties: "ties", differs: "differs", unreadable: "unreadable", na: "n.a." };

/** What each GSTR-3B table holds, in the return's own words, shortened. */
export const TABLE_LABEL: Record<string, string> = {
  "3.1a": "3.1(a) Outward taxable supplies",
  "3.1b": "3.1(b) Zero-rated supplies",
  "3.1c": "3.1(c) Nil-rated and exempt supplies",
  "3.1d": "3.1(d) Inward supplies under reverse charge",
  "3.1e": "3.1(e) Non-GST supplies",
  "3.1.1": "3.1.1 Supplies through e-commerce operators",
  "3.2": "3.2 Inter-state supplies to unregistered, composition and UIN holders",
  "4A1": "4(A)(1) Import of goods",
  "4A2": "4(A)(2) Import of services",
  "4A3": "4(A)(3) Inward supplies liable to reverse charge",
  "4A4": "4(A)(4) Inward supplies from ISD",
  "4B1": "4(B)(1) ITC reversed: rules 38, 42 and 43 and section 17(5)",
  "4C": "4(C) Net ITC available",
  "4D1": "4(D)(1) ITC reclaimed, reversed in 4(B)(2) earlier",
  "4D2": "4(D)(2) Ineligible ITC: section 16(4) and place of supply",
  "5": "5 Exempt, nil-rated and non-GST inward supplies",
  "5.1": "5.1 Interest and late fee",
  "6.1": "6.1 Payment of tax",
};

/** Interest and late fee: due against paid. */
export const DUE_TONE: Record<string, Tone> = { ok: "good", short: "bad", "cannot compute": "warn", na: "muted" };
export const DUE_LABEL: Record<string, string> = { ok: "paid in full", short: "short", "cannot compute": "cannot compute", na: "not late" };

/** GST state codes (the first two digits of a GSTIN, and a place of supply). */
const STATE_CODES: Record<string, string> = {
  "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
  "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh",
  "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
  "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "25": "Daman and Diu",
  "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "28": "Andhra Pradesh (before 2014)", "29": "Karnataka",
  "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman and Nicobar Islands",
  "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "96": "Other country", "97": "Other territory",
};

/** "07" or "07-Delhi" → "07 Delhi": a place of supply with its state's name. */
export function placeOfSupply(pos: string | null | undefined) {
  const code = (pos ?? "").slice(0, 2);
  return STATE_CODES[code] ? `${code} ${STATE_CODES[code]}` : pos ?? "—";
}

export function imsTone(action: string | null | undefined): Tone {
  if (action === "Accepted") return "good";
  if (action === "Rejected") return "bad";
  if (action === "Pending") return "warn";
  return "muted";
}

/** One vocabulary for a document's state: the same words and colours on every screen, never renamed. Keys are the
 * server's. */
export const STATUS_VOCAB: [string, string, Tone][] = [
  ["matched", "Matched", "good"],
  ["probable", "Probable", "warn"],
  ["mismatch", "Mismatch", "bad"],
  ["missing_in_2b", "Missing in 2B", "bad"],
  ["2b_not_out", "2B not out yet", "muted"],
  ["missing_in_books", "Missing in books", "warn"],
  ["period_mismatch", "Period mismatch", "warn"],
  ["amended", "Amended", "warn"],
  ["ims_rejected", "IMS rejected", "bad"],
  // Purchases against GSTR-2A: in 2A, not in a GSTR-2B yet.
  ["2a_only", "2A only", "warn"],
  // Sales.
  ["missing_in_gstr1", "Missing in GSTR-1", "bad"],
  ["missing_irn", "No IRN", "bad"],
  ["in_summary", "In B2C summary", "good"],
  ["not_filed", "GSTR-1 not filed", "muted"],
  ["filed_no_data", "Filed, no data", "warn"],
  // Reversals.
  ["warning", "Warning", "warn"],
  ["due", "Due", "bad"],
  ["draft", "Draft", "warn"],
  ["booked", "Booked", "good"],
  ["reclaim_due", "Reclaim due", "warn"],
  ["reclaimed", "Reclaimed", "muted"],
];
const VOCAB = new Map(STATUS_VOCAB.map(([k, label, tone]) => [k, { label, tone }]));
const statusKey = (status: string) => status.trim().toLowerCase().replace(/[\s-]+/g, "_");
/** A status key in words: "missing_in_2b" → "Missing in 2B"; a word the vocabulary lacks, as the server wrote it. */
export const statusLabel = (status: string | null | undefined) =>
  !status ? "—" : VOCAB.get(statusKey(status))?.label ?? status.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
/** A status's colour: the vocabulary's, else the row's own tone. */
export const statusTone = (status: string | null | undefined, fallback?: "ok" | "amber" | "red" | null): Tone =>
  (status ? VOCAB.get(statusKey(status))?.tone : undefined) ?? (fallback === "ok" ? "good" : fallback === "red" ? "bad" : fallback === "amber" ? "warn" : "muted");
