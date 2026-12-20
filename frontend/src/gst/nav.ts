// The GST section's top bar, as data: each tab, the pages under it, and which duties of the compliance calendar count
// in its badge (open work waiting there). The bar (TopBar.tsx) only draws this list.
import type { IconName } from "../components/Icon";

export interface NavPage {
  label: string;
  /** Path under the app, such as /gst/ims. */
  path: string;
  /** Query parameters the page opens with (Compare's tab). */
  params?: Record<string, string>;
  /** One line under the label in the menu. */
  hint: string;
}

export interface NavTab {
  key: string;
  label: string;
  icon: IconName;
  /** A tab that is one page. */
  path?: string;
  /** A tab that opens a menu of pages. */
  pages?: NavPage[];
  /** Calendar duty keys whose open count shows on the tab ("gstr9" also counts gstr9.<year>). */
  duties: string[];
  /** Shown on the group server only. */
  serverOnly?: boolean;
  /** Shown on a company's site only. */
  companyOnly?: boolean;
}

export const NAV: NavTab[] = [
  // Owner 2026-12-20 ("flow based, easy to navigate"): the tabs in the order a month's work is done: purchases (claim
  // flow first), sales, GSTR-3B, the ledgers it moves, then the year and the rest. The Dashboard's Month flow board
  // links each step to its page here.
  { key: "dashboard", label: "Dashboard", icon: "home", path: "", duties: [], companyOnly: true },
  {
    key: "purchases", label: "Purchases", icon: "inbox", companyOnly: true,
    duties: ["close.matched", "close.ims", "close.claims", "itc_16_4", "rule37", "rule37a"],
    pages: [
      { label: "Claim flow", path: "/gst/flow", hint: "Each bill from match to claim, one step at a time" },
      { label: "IMS", path: "/gst/ims", hint: "Accept, reject or keep pending; upload" },
      { label: "Compare purchases", path: "/gst/compare", params: { tab: "purchases" }, hint: "Books vs GSTR-2B (or 2A) vs IMS, gaps first; by type" },
      { label: "Claims", path: "/gst/claims", hint: "ITC claimed, ready, stuck, missed" },
      { label: "Reverse charge", path: "/gst/rcm", hint: "Tax you pay for the supplier: books vs GSTR-2B vs 3.1(d) filed" },
      { label: "Reversals", path: "/gst/reversals", hint: "Rules 37, 37A, 42 / 43 and 17(5): to reverse, reclaim" },
      { label: "Suppliers", path: "/gst/suppliers", hint: "Supplier-wise gaps and follow-up email" },
    ],
  },
  {
    key: "sales", label: "Sales", icon: "receipt", companyOnly: true,
    duties: ["close.sales", "close.gstr1"],
    pages: [
      { label: "GSTR-1", path: "/gst/gstr1", hint: "Filed GSTR-1 against the books, by period" },
      { label: "Compare sales", path: "/gst/compare", params: { tab: "sales" }, hint: "Books vs filed GSTR-1; by type" },
      { label: "Invoices & HSN", path: "/gst/sales", hint: "E-invoice, e-way bill and HSN checks" },
      { label: "Branch transfers", path: "/gst/compare", params: { tab: "transfers" }, hint: "Invoices between own GSTINs vs bills booked" },
    ],
  },
  {
    key: "gstr3b", label: "GSTR-3B", icon: "calendar", companyOnly: true,
    duties: ["close.filed", "close.tieout", "earlier"],
    pages: [
      { label: "Month close", path: "/gst/close", hint: "One GSTIN's period, step by step" },
      { label: "GSTR-3B", path: "/gst/gstr3b", hint: "Figures to file, and the filed return tied out" },
      { label: "Reconciliations", path: "/gst/reconciliations", hint: "Statements walked to the difference nothing explains" },
      { label: "Returns", path: "/gst/returns", hint: "Every return of every period: due, filed, late" },
    ],
  },
  {
    key: "ledgers", label: "Ledgers", icon: "book", companyOnly: true,
    duties: ["close.portal"],
    pages: [
      { label: "GST ledgers", path: "/gst/ledger", hint: "Credit, cash, payable and unclaimed accounts against the returns" },
      { label: "Portal data", path: "/gst/portal", hint: "What is downloaded from the GST portal, and when" },
    ],
  },
  { key: "annual", label: "Annual", icon: "table", path: "/gst/annual", duties: ["gstr9"], companyOnly: true },
  {
    key: "more", label: "More", icon: "more", companyOnly: true,
    duties: ["close.others", "itc04", "case"],
    pages: [
      { label: "Issues", path: "/gst/issues", hint: "Every check that is not fine, by area" },
      { label: "Notices & applications", path: "/gst/cases", hint: "Notices, orders and applications: due dates, demand, paid" },
      { label: "Job work (ITC-04)", path: "/gst/jobwork", hint: "Goods sent to job workers and back" },
      { label: "ISD", path: "/gst/isd", hint: "Input Service Distributor credit" },
      { label: "TDS / TCS credits", path: "/gst/tdstcs", hint: "Portal TDS / TCS credit vs books; GSTR-8 vs Table 14(a)" },
      { label: "Overview", path: "/gst/overview", hint: "The older summary page" },
    ],
  },
  {
    key: "group", label: "Group", icon: "pair", serverOnly: true, duties: [],
    pages: [
      { label: "Group grid", path: "/gst/group", hint: "Every company's GST at a glance" },
      { label: "Areas by company", path: "/gst/group/areas", hint: "Each area across the companies" },
      { label: "Inter-company GST", path: "/gst/group/chain", hint: "Sales of one company vs purchases of another" },
    ],
  },
];

/** Whether a duty key belongs to a tab's list: itself, or one of its years (gstr9.2026 under gstr9). */
export const counts = (duties: string[], key: string) => duties.some((d) => key === d || key.startsWith(`${d}.`));

/** Whether the page at pathname (and its query) belongs to the page entry. */
export function isAt(page: Pick<NavPage, "path" | "params">, pathname: string, search: URLSearchParams): boolean {
  if (pathname !== page.path) return false;
  return Object.entries(page.params ?? {}).every(([k, v]) => (search.get(k) ?? (k === "tab" ? "purchases" : "")) === v);
}
