// The GST section's frame: its top bar (TopBar.tsx: tabs from nav.ts, and the GSTIN and period every page reads,
// Scope.tsx), the help guide (a "What to do here" strip on
// every page and the Help drawer), the boot data, the GSTIN and period in the address (kept on
// every link to another page), the bill and breakup drawers, the action notices, and the freshness of each page's
// data (fresh.tsx). It never loads the inter-company dashboard (a company site cannot answer it); the AI assistant is
// Frappe Flow's panel, opened by the top bar's Ask AI (components/AskAI.tsx). The period in the address is the top bar's: `from` – `to`; a link's (or an opened address's)
// `period=MMYYYY` (with `quarter=1`, its quarter) becomes that `from` – `to`, so a link opens on its month. A page's
// own state never goes under `period` (Claims's "ready for" aside, never taken: ownPeriodPage): what GSTR-3B opens is
// its `month`, so Back, Forward and a reload never take it for a link and move the top bar.
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, Outlet, useLocation, useNavigate, useNavigationType, useOutletContext, useSearchParams } from "react-router-dom";
import { SERVER_MESSAGE, useLoad } from "../api";
import Icon from "../components/Icon";
import { getBoot, getCalendar, type Boot, type ComplianceCalendar, type DrillRef, type PageLink, type Row, type Shown } from "./api";
import BillDrawer from "./BillDrawer";
import { BreakupContext, BreakupDrawer } from "./Breakup";
import { PrintHeader } from "./Export";
import { FreshContext, FreshRegistry, useRealtime } from "./fresh";
import { gstinPlace, humanize, isPeriod, knowCodes, pagePath, periodKey, quarter } from "./format";
import { pageHelp, pageHelpKey } from "./help";
import { HelpDrawer, PageHelp } from "./HelpGuide";
import { IS_SERVER } from "./SectionSwitch";
import { GstinSelect, ISD_PAGES, PeriodSelect } from "./Scope";
import TopBar from "./TopBar";
import type { Range } from "./ui";
import { setViewMode, useViewMode } from "./view";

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

/** `month` kept between the first and the last month there is data for. */
export function clampMonth(month: string | undefined, first: string | null | undefined, last: string | null | undefined) {
  if (!month) return month;
  if (isPeriod(first) && periodKey(month) < periodKey(first)) return first;
  if (isPeriod(last) && periodKey(month) > periodKey(last)) return last;
  return month;
}

export interface GstShell {
  boot?: Boot;
  bootError?: string;
  /** "" for every GSTIN of the company. */
  gstin: string;
  setGstin: (gstin: string) => void;
  /** The period of the top bar: every page reads it. Empty: every period since the start. */
  range: Range;
  setRange: (range: Range) => void;
  /** A page of one month shows this one: the end of the period chosen, kept inside the months there is data for (the
   * GST start period to the current month); undefined with no period chosen (the page's
   * own default, such as the open period). */
  month?: string;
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
  /** Where Home is: /gst on a company site, /gst/home on the group server. */
  home: string;
  /** Open the help guide, at one duty's entry when given (gst/help.ts DUTY_HELP key). */
  openHelp: (key?: string) => void;
  /** The compliance calendar of the GSTIN shown, loaded once for the top bar's counts and the Dashboard. */
  calendar: CalendarLoad;
}

export interface CalendarLoad {
  data?: ComplianceCalendar;
  error?: string;
  loading: boolean;
}

/** The compliance calendar, read once per GSTIN for the whole section. After a write it is read again lazily, from
 * the server's cache (its freshness check decides), never forced to be worked out afresh. */
function useCalendar(boot: Boot | undefined, gstin: string, version: number): CalendarLoad {
  const [state, setState] = useState<CalendarLoad>({ loading: true });
  const companyPages = !IS_SERVER || !!boot?.gstins.length;
  useEffect(() => {
    if (!boot || !companyPages) return;
    let live = true;
    setState((s) => ({ ...s, loading: true }));
    getCalendar(gstin || undefined).then(
      (data) => live && setState({ data, loading: false }),
      (e: Error) => live && setState((s) => ({ ...s, error: e.message, loading: false })),
    );
    return () => {
      live = false;
    };
  }, [boot, companyPages, gstin, version]);
  return state;
}

export const useGst = () => useOutletContext<GstShell>();

const USER = document.getElementById("root")?.dataset.user || "";
/** The filters every page shares: kept on the top bar's links and on every link from one page to another. A link's
 * `period` becomes the top bar's `from` – `to` on arrival; a page's own month (GSTR-3B's `month`, the period it
 * opens) or Claims's "ready for" `period` is the page's own and is not kept. */
const KEPT = ["gstin", "from", "to"] as const;

/** Claims's Ready and Missed tabs read `period` as the GSTR-3B month bills are ready for (or claimed late in), over
 * bills of every posting month: as the top bar's period it would narrow them by posting month instead. There it
 * stays the tab's own filter, a chip of the page. */
function ownPeriodPage(page: string, params: URLSearchParams) {
  if (page !== "claims") return false;
  const tab = (params.get("tab") ?? "").trim().toLowerCase().replace(/[\s-]+/g, "_");
  const group = params.get("group") ?? "";
  return !tab || tab === "ready" || tab.startsWith("missed") || (tab === "unclaimed" && group !== "stuck" && !group.startsWith("step:"));
}

export default function GstLayout() {
  const boot = useLoad(getBoot, "boot");
  // Every page reads issue codes' titles from here: set before the pages render with the boot data.
  if (boot.data) knowCodes(boot.data.codes);
  const [params, setParams] = useSearchParams();
  const [help, setHelp] = useState<{ key: string | null } | null>(null);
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
    setHelp(null);
  }, [pathname]);
  useRealtime(registry.current);
  useEffect(() => {
    const onSaid = (e: Event) => setSaid((e as CustomEvent<string>).detail);
    window.addEventListener(SERVER_MESSAGE, onSaid);
    return () => window.removeEventListener(SERVER_MESSAGE, onSaid);
  }, []);

  // Only a GSTIN of the company and real MMYYYY periods are taken from the address; anything else is ignored.
  const known = boot.data?.gstins.map((g) => g.gstin) ?? [];
  const asked = params.get("gstin") ?? "";
  const gstin = known.includes(asked) ? asked : "";
  const period = (key: string) => {
    const value = params.get(key);
    return isPeriod(value) ? value : undefined;
  };
  // The page's path after /gst: "" for the Dashboard.
  const pageKey = pathname.replace(/^\/gst\/?/, "").replace(/\/$/, "");
  // A page opened or a link followed with `period` (and `quarter=1`): that month (or quarter) is the top bar's period,
  // written as `from` – `to` in place of it. Every page's own state goes under another name (GSTR-3B's `month`), so
  // an address a page wrote never holds `period`: Back, Forward or a reload to it leaves the top bar where it was.
  // Only Claims's "ready for" `period` stays the page's (ownPeriodPage); a page writing `period` in place would not
  // move the top bar at once either (a replace on the same page is no arrival).
  const location = useLocation();
  const navigation = useNavigationType();
  const seenPath = useRef<string | null>(null);
  const own = period("period");
  const opened = navigation !== "REPLACE" || seenPath.current !== pathname;
  const linked: Range | null = own && opened && !ownPeriodPage(pageKey, params)
    ? { from: params.get("quarter") === "1" ? quarter(own).from : own, to: own } : null;
  const range: Range = linked ?? { from: period("from"), to: period("to") };
  // After the router listens (a passive effect: the router subscribes in a layout effect, after its children's).
  useEffect(() => {
    seenPath.current = pathname;
    if (!linked) return;
    setParams((p) => {
      const next = new URLSearchParams(p);
      next.delete("period");
      next.delete("quarter");
      next.set("from", linked.from!);
      next.set("to", linked.to!);
      return next;
    }, { replace: true });
  }, [location.key]);

  const navigate = useNavigate();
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
  const calendar = useCalendar(boot.data, boot.data ? gstin : "", version);
  // A load that sees the version move asks the server to work its answer out again (after a write).
  registry.current.version = version;
  const home = IS_SERVER ? "/gst/home" : "/gst";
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

  const chosen = boot.data?.gstins.find((g) => g.gstin === gstin);
  // An ISD registration picked on a page that has nothing for it: its ISD page opens instead.
  const setGstin = (g: string) => {
    const isd = boot.data?.gstins.find((x) => x.gstin === g)?.isd;
    if (isd && !ISD_PAGES.has(pageKey)) navigate(link("/gst/isd", { gstin: g, period: undefined }));
    else update({ gstin: g });
  };
  // The top bar's period is every page's: a link's own period (such as Claims's "ready for") or a page's own month
  // (GSTR-3B's) gives way to it, so the two never disagree.
  const setRange = (r: Range) => update({ from: r.from, to: r.to, period: undefined, quarter: undefined, month: undefined });
  // A page of one month shows the end of the period chosen, never a month nothing is kept for: a year picked whose
  // March is still ahead shows the latest month, one before the GST start period shows the first.
  const month = clampMonth(range.to, boot.data?.start_period, boot.data?.latest_period);
  const shell: GstShell = {
    boot: boot.data, bootError: boot.error, gstin, setGstin, range, setRange, month, query, link, to, version, refresh,
    notify: setNotice, openBill: setBill, home, openHelp: (key) => setHelp({ key: key ?? null }), calendar,
  };
  // The page's "What to do here" (gst/help.ts), remembered as read by its path.
  const helpKey = pageHelpKey(pathname, params) || "home";
  const helpEntry = pageHelp(pathname, params);
  const companyPages = !!boot.data?.gstins.length;
  const scope = boot.data && companyPages ? (
    <>
      <GstinSelect boot={boot.data} value={gstin} onChange={setGstin} />
      {boot.data.start_period && <PeriodSelect boot={boot.data} value={range} onChange={setRange} />}
    </>
  ) : null;
  // A page with nothing for an ISD registration says so, instead of showing nothing or another GSTIN's figures.
  const isdOff = !!chosen?.isd && !ISD_PAGES.has(pageKey);

  return (
    <FreshContext.Provider value={registry.current}>
    <BreakupContext.Provider value={openBreakup}>
    <div className="min-h-screen">
      <TopBar boot={boot.data} calendar={calendar.data} query={query} home={home} user={USER}
        onHelp={() => setHelp({ key: null })} themeButton={<><ViewButton /><ThemeButton /></>} scope={scope} />

      <main className="mx-auto max-w-[1600px] space-y-4 p-4 lg:p-6">
        <PrintHeader shell={shell} />
        {said && <NoticeBar notice={{ tone: "info", text: said }} onClose={() => setSaid(null)} />}
        {notice && <NoticeBar notice={notice} onClose={() => setNotice(null)} />}
        {helpEntry && !isdOff && <div className="print:hidden"><PageHelp pageKey={helpKey} entry={helpEntry} /></div>}
        {isdOff && chosen ? <IsdNote place={gstinPlace(chosen)} gstin={chosen.gstin} isdPage={link("/gst/isd")} every={() => update({ gstin: undefined })} />
          : <Outlet context={shell} />}
      </main>

      {bill && <BillDrawer bill={bill} shell={shell} onClose={() => setBill(null)} />}
      {breakup && <BreakupDrawer drill={breakup.drill} shown={breakup.shown} shownAt={breakup.shownAt} onClose={() => setBreakup(null)} />}
      {help && <HelpDrawer focus={help.key} onClose={() => setHelp(null)} />}
    </div>
    </BreakupContext.Provider>
    </FreshContext.Provider>
  );
}

/** An ISD registration on a page of GSTR-1 / GSTR-3B work: said plainly, with where to go. */
function IsdNote({ place, gstin, isdPage, every }: { place: string; gstin: string; isdPage: string; every: () => void }) {
  return (
    <section className="card max-w-2xl space-y-3 p-5" aria-label="Not for an ISD registration">
      <div className="flex items-center gap-2">
        <span className="rounded bg-violet-100 px-1.5 py-0.5 text-xs font-semibold text-violet-800 dark:bg-violet-500/15 dark:text-violet-200">ISD</span>
        <h1 className="text-lg font-semibold tracking-tight">{place} · <span className="tabular-nums">{gstin}</span></h1>
      </div>
      <p className="text-sm text-ink-2">
        This GSTIN is an Input Service Distributor. It files GSTR-6 only: no GSTR-1, no GSTR-3B, no claims or GSTR-2B
        matching, so this page has nothing for it. Its credit, received and distributed, is on the ISD page; its notices
        are under More, Notices &amp; applications.
      </p>
      <div className="flex flex-wrap gap-2">
        <Link to={isdPage} className="btn-primary">Open the ISD page</Link>
        <button type="button" className="btn" onClick={every}>Show every GSTIN here</button>
      </div>
    </section>
  );
}

function NoticeBar({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  const style = {
    good: "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200",
    bad: "border-rose-200 bg-rose-50 text-rose-900 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200",
    info: "border-line bg-surface text-ink-2",
  }[notice.tone];
  return (
    <div className={`rounded-xl border px-4 py-3 text-sm print:hidden ${style}`} role={notice.tone === "bad" ? "alert" : "status"}>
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

/** Compact or detailed pages (gst/view.ts), remembered in this browser. */
function ViewButton() {
  const view = useViewMode();
  const compact = view === "compact";
  return (
    <div className="flex rounded-md border border-line p-0.5 text-xs" role="group" aria-label="How much each page shows">
      {(["compact", "detailed"] as const).map((v) => (
        <button key={v} type="button" aria-pressed={view === v} onClick={() => setViewMode(v)}
          className={`rounded px-2 py-1 ${view === v ? "bg-accent-soft font-medium text-accent" : "text-ink-2 hover:bg-sunken"}`}
          title={v === "compact" ? "Compact: where each period stands and what needs you; tables start with 25 rows"
            : "Detailed: every card, the calendar and the comparison; tables start with 100 rows"}>
          {v === "compact" ? "Compact" : "Detailed"}
        </button>
      ))}
      <span className="sr-only">{compact ? "Compact view" : "Detailed view"}</span>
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
