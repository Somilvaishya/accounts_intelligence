// The GST section's frame: its own sidebar and header, the boot data, the GSTIN and period in the address (kept on
// every link to another page), the bill and breakup drawers, the action notices, and the freshness of each page's
// data (fresh.tsx). It never loads the inter-company dashboard (a company site cannot answer it) and has no
// assistant panel.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useOutletContext, useSearchParams } from "react-router-dom";
import { SERVER_MESSAGE, useLoad } from "../api";
import Icon, { type IconName } from "../components/Icon";
import { acronym } from "../format";
import { getBoot, type Boot, type DrillRef, type PageLink, type Row, type Shown } from "./api";
import BillDrawer from "./BillDrawer";
import { BreakupContext, BreakupDrawer } from "./Breakup";
import { FreshContext, FreshRegistry, useRealtime } from "./fresh";
import { humanize, isPeriod, knowCodes, pagePath, pullsOn, settingsRoute } from "./format";
import SectionSwitch, { BOTH_SECTIONS, IS_SERVER } from "./SectionSwitch";
import type { Range } from "./ui";

export interface Notice {
  tone: "good" | "bad" | "info";
  text: string;
  /** Such as the bills refused, with why. */
  details?: [string, string][];
}

export interface BillRef {
  doctype: string;
  name: string;
  /** The table's row, when the drawer is opened from one: it knows the period the bill is ready for. */
  row?: Row;
}

export interface GstShell {
  boot?: Boot;
  bootError?: string;
  /** "" for every GSTIN of the company. */
  gstin: string;
  setGstin: (gstin: string) => void;
  range: Range;
  setRange: (range: Range) => void;
  /** GSTIN and period as a query string, for links to another page. */
  query: string;
  /** A path with the shared filters (GSTIN, period range) and `extra` in its query string; a key of `extra` with no
   * value drops that filter. */
  link: (path: string, extra?: Record<string, string | undefined>) => string;
  /** The path of a server's link (next actions, month close steps): its page with its own query string. The period
   * range shown here is kept only when the link names no period of its own. */
  to: (link: PageLink) => string;
  /** Bumped after every action, so every page loads its data again (worked out afresh: refresh=1). */
  version: number;
  refresh: () => void;
  notify: (notice: Notice) => void;
  openBill: (bill: BillRef) => void;
  /** Where the overview is: /gst on a company site, /gst/overview on the group server. */
  home: string;
}

export const useGst = () => useOutletContext<GstShell>();

const USER = document.getElementById("root")?.dataset.user || "";
/** The filters every page shares: kept on the sidebar's links and on every link from one page to another. A page's own
 * `period` (a month close step's, IMS's GSTR-2B period) is not: Month close writes the month it shows there. */
const KEPT = ["gstin", "from", "to"] as const;

export default function GstLayout() {
  const boot = useLoad(getBoot, "boot");
  // Every page reads issue codes' titles from here: set before the pages render with the boot data.
  if (boot.data) knowCodes(boot.data.codes);
  const [params, setParams] = useSearchParams();
  const [menu, setMenu] = useState(false);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [bill, setBill] = useState<BillRef | null>(null);
  const [breakup, setBreakup] = useState<{ drill: DrillRef; shown?: Shown | null; shownAt?: string | null } | null>(null);
  // The figure as the page showed it, and when the page's figures were worked out (the time its head shows).
  const openBreakup = useCallback((drill: DrillRef, shown?: Shown | null) =>
    setBreakup({ drill, shown, shownAt: registry.current.summary().asOf }), []);
  // Every load of the page in view registers here: the page head's freshness line, Refresh, realtime and polling.
  const registry = useRef<FreshRegistry>(null as unknown as FreshRegistry);
  if (!registry.current) registry.current = new FreshRegistry();
  // What the server said alongside a successful answer (Frappe's msgprint), shown until dismissed.
  const [said, setSaid] = useState<string | null>(null);
  const { pathname } = useLocation();
  // A notice, a server message and the bill drawer belong to the page they were opened on.
  useEffect(() => {
    setNotice(null);
    setSaid(null);
    setBill(null);
    setBreakup(null);
    setMenu(false);
  }, [pathname]);
  useRealtime(registry.current);
  useEffect(() => {
    const onSaid = (e: Event) => setSaid((e as CustomEvent<string>).detail);
    window.addEventListener(SERVER_MESSAGE, onSaid);
    return () => window.removeEventListener(SERVER_MESSAGE, onSaid);
  }, []);
  // Escape closes the sidebar on a phone.
  useEffect(() => {
    if (!menu) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenu(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menu]);

  // Only a GSTIN of the company and real MMYYYY periods are taken from the address; anything else is ignored.
  const known = boot.data?.gstins.map((g) => g.gstin) ?? [];
  const asked = params.get("gstin") ?? "";
  const gstin = known.includes(asked) ? asked : "";
  const period = (key: string) => {
    const value = params.get(key);
    return isPeriod(value) ? value : undefined;
  };
  const range: Range = { from: period("from"), to: period("to") };

  const update = (values: Record<string, string | undefined>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next, { replace: true });
  };
  const kept = new URLSearchParams();
  // Before the boot data is in, the GSTIN cannot be checked yet: keep it as asked so links do not drop it.
  const valid: Record<(typeof KEPT)[number], string | undefined> = { gstin: boot.data ? gstin : asked, from: range.from, to: range.to };
  for (const key of KEPT) if (valid[key]) kept.set(key, valid[key]!);
  const query = kept.toString() ? `?${kept}` : "";
  const link = (path: string, extra: Record<string, string | undefined> = {}) => {
    const q = new URLSearchParams(kept);
    // A key named with no value drops a kept filter, such as `period: undefined` for a document of any period. A
    // period of its own is a month unless the link says quarter too.
    if ("period" in extra && !("quarter" in extra)) q.delete("quarter");
    for (const [key, value] of Object.entries(extra)) {
      if (value) q.set(key, value);
      else q.delete(key);
    }
    return q.toString() ? `${path}?${q}` : path;
  };
  const refresh = useCallback(() => setVersion((v) => v + 1), []);
  // A load that sees the version move asks the server to work its answer out again (after a write).
  registry.current.version = version;
  const home = IS_SERVER ? "/gst/overview" : "/gst";
  const to = (target: PageLink) => {
    const q = new URLSearchParams();
    const own = Object.fromEntries(Object.entries(target.params ?? {}).filter(([, v]) => v)) as Record<string, string>;
    // A server's link names its own period, or none: a period it does not name is never added to it.
    if (!own.period) for (const key of ["from", "to"] as const) if (valid[key]) q.set(key, valid[key]!);
    if (valid.gstin && !own.gstin) q.set("gstin", valid.gstin);
    for (const [key, value] of Object.entries(own)) q.set(key, value);
    const path = pagePath(target.page, home);
    return q.toString() ? `${path}?${q}` : path;
  };

  const shell: GstShell = {
    boot: boot.data, bootError: boot.error, gstin, setGstin: (g) => update({ gstin: g }), range,
    setRange: (r) => update({ from: r.from, to: r.to }), query, link, to, version, refresh, notify: setNotice,
    openBill: setBill, home,
  };

  return (
    <FreshContext.Provider value={registry.current}>
    <BreakupContext.Provider value={openBreakup}>
    <div className="min-h-screen lg:pl-60">
      <Sidebar boot={boot.data} query={query} home={home} open={menu} onClose={() => setMenu(false)} />

      <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-line bg-canvas/80 px-4 backdrop-blur-xl lg:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <button className="rounded-md p-1.5 text-ink-2 hover:bg-sunken lg:hidden" onClick={() => setMenu(true)} aria-label="Menu" aria-expanded={menu}>
            <Icon name="menu" className="h-5 w-5" />
          </button>
          {BOTH_SECTIONS ? <SectionSwitch /> : (
            <div className="hidden truncate text-sm text-ink-3 sm:block">
              GST control{boot.data?.company ? ` · ${boot.data.company}` : ""}
            </div>
          )}
        </div>
        <div className="flex items-center gap-2">
          <ThemeButton />
          {USER && (
            <div className="ml-1 flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent">
                {acronym(USER).slice(0, 2)}
              </span>
              <span className="hidden text-sm font-medium md:inline">{USER}</span>
            </div>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-[1600px] space-y-4 p-4 lg:p-6">
        {said && <NoticeBar notice={{ tone: "info", text: said }} onClose={() => setSaid(null)} />}
        {notice && <NoticeBar notice={notice} onClose={() => setNotice(null)} />}
        <Outlet context={shell} />
      </main>

      {bill && <BillDrawer bill={bill} shell={shell} onClose={() => setBill(null)} />}
      {breakup && <BreakupDrawer drill={breakup.drill} shown={breakup.shown} shownAt={breakup.shownAt} onClose={() => setBreakup(null)} />}
    </div>
    </BreakupContext.Provider>
    </FreshContext.Provider>
  );
}

function NoticeBar({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  const style = {
    good: "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200",
    bad: "border-rose-200 bg-rose-50 text-rose-900 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200",
    info: "border-line bg-surface text-ink-2",
  }[notice.tone];
  return (
    <div className={`rounded-xl border px-4 py-3 text-sm ${style}`} role={notice.tone === "bad" ? "alert" : "status"}>
      <div className="flex items-start gap-3">
        <Icon name={notice.tone === "bad" ? "alert" : notice.tone === "good" ? "check" : "chat"} className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">{humanize(notice.text)}</p>
          {!!notice.details?.length && (
            <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto text-xs">
              {notice.details.map(([name, why]) => (
                <li key={name}><span className="font-semibold">{name}</span>: {humanize(why)}</li>
              ))}
            </ul>
          )}
        </div>
        <button className="rounded-md p-0.5 opacity-70 hover:opacity-100" onClick={onClose} aria-label="Dismiss">
          <Icon name="close" />
        </button>
      </div>
    </div>
  );
}

function ThemeButton() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const toggle = () => {
    const next = !dark;
    document.documentElement.classList.toggle("dark", next);
    try {
      localStorage.setItem("ai-theme", next ? "dark" : "light");
    } catch {
      // The choice simply is not remembered.
    }
    setDark(next);
  };
  return (
    <button className="rounded-md p-1.5 text-ink-2 hover:bg-sunken" onClick={toggle} aria-label="Switch theme" title={dark ? "Light theme" : "Dark theme"}>
      <Icon name={dark ? "sun" : "moon"} />
    </button>
  );
}

function Sidebar({ boot, query, home, open, onClose }: { boot?: Boot; query: string; home: string; open: boolean; onClose: () => void }) {
  const item = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${
      isActive ? "bg-accent text-white" : "text-ink-2 hover:bg-sunken hover:text-ink"
    }`;
  const nav = (to: string, icon: IconName, label: ReactNode, end = false) => (
    <NavLink to={`${to}${query}`} end={end} className={item} onClick={onClose}>
      <Icon name={icon} /> <span className="flex-1">{label}</span>
    </NavLink>
  );
  const external = (href: string, icon: IconName, label: string, newTab = false) => (
    <a href={href} className={item({ isActive: false })} {...(newTab ? { target: "_blank", rel: "noreferrer" } : {})}>
      <Icon name={icon} /> <span className="flex-1">{label}</span>
      {newTab && <Icon name="external" className="h-3.5 w-3.5 text-ink-3" />}
    </a>
  );
  const group = (label: string, shown = label) => <div className="caps mt-3 px-3 pb-1 first:mt-1">{shown}</div>;
  // On the group server the company pages appear only when the server is a company's site too.
  const companyPages = !IS_SERVER || !!boot?.gstins.length;

  return (
    <>
      {open && <div className="fixed inset-0 z-40 bg-slate-900/40 lg:hidden" onClick={onClose} />}
      <aside className={`fixed inset-y-0 left-0 z-50 flex w-60 flex-col border-r border-line bg-surface transition-transform lg:translate-x-0 ${
        open ? "translate-x-0" : "-translate-x-full"}`}>
        <Link to={`${IS_SERVER ? "/gst/group" : "/gst"}${query}`} className="flex h-14 items-center gap-2.5 px-5" onClick={onClose}>
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent text-white">
            <Icon name="receipt" className="h-4 w-4" />
          </span>
          <span className="leading-tight">
            <span className="block text-sm font-semibold">Accounts</span>
            <span className="caps block">Intelligence · GST</span>
          </span>
        </Link>

        <nav className="flex flex-1 flex-col gap-0.5 overflow-y-auto px-3 py-2" aria-label="GST pages">
          {IS_SERVER && (
            <>
              {group("Group")}
              {nav("/gst/group", "table", "Group grid", true)}
              {nav("/gst/group/areas", "grid", "Areas by company")}
              {nav("/gst/group/chain", "pair", "Inter-company GST")}
            </>
          )}
          {companyPages && (
            <>
              {group("Close", IS_SERVER ? "This site · close" : undefined)}
              {nav(home, "grid", "Overview", true)}
              {nav("/gst/close", "steps", "Month close")}
              {nav("/gst/issues", "alert", "Issues")}
              {group("Purchases")}
              {nav("/gst/ims", "inbox", "IMS & matching")}
              {nav("/gst/claims", "receipt", "Claims")}
              {nav("/gst/reversals", "undo", "Reversals")}
              {nav("/gst/suppliers", "users", "Suppliers")}
              {group("Sales")}
              {nav("/gst/gstr1", "upload", "GSTR-1")}
              {nav("/gst/sales", "truck", "Invoices & HSN")}
              {group("Returns")}
              {nav("/gst/gstr3b", "calendar", "GSTR-3B")}
              {nav("/gst/ledger", "wallet", "Credit ledger")}
              {nav("/gst/annual", "book", "Annual (GSTR-9 / 9C)")}
              {group("More")}
              {nav("/gst/jobwork", "wrench", "Job work (ITC-04)")}
              {nav("/gst/isd", "share", "ISD")}
              {nav("/gst/tdstcs", "percent", "TDS / TCS credits")}
              <div className="mt-3" />
              {nav("/gst/portal", "cloud", "Portal data")}
            </>
          )}
          <div className="mt-3" />
          {boot?.server_url && external(boot.server_url, "pair", "Group dashboard", true)}
          {external(settingsRoute(boot), "settings", "Settings")}
        </nav>

        {boot && !IS_SERVER && (
          <div className="p-3">
            <div className="rounded-lg bg-sunken p-3">
              <div className="caps">Company</div>
              <p className="mt-1 text-xs text-ink-2">{boot.company ?? "Not set"}</p>
              <p className="mt-1 text-xs text-ink-3">
                {boot.gstins.length} {boot.gstins.length === 1 ? "GSTIN" : "GSTINs"} · pulls from the portal {pullsOn(boot) ? "on" : "off"}
              </p>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
