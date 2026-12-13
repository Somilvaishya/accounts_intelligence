// The GST section's top bar: brand, company, help and theme on the first row; the tabs of nav.ts on the second, each
// with the open work waiting there (a badge from the compliance calendar: red when something there is overdue). A tab
// with pages opens a menu; on a phone the tabs scroll sideways. Beside the brand, the GSTIN and the period every page
// reads (Scope.tsx).
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useSearchParams } from "react-router-dom";
import { AskAIButton } from "../components/AskAI";
import Icon from "../components/Icon";
import { acronym } from "../format";
import type { Boot, ComplianceCalendar } from "./api";
import { count, periodLabel, pullsOn, settingsRoute } from "./format";
import { NAV, counts, isAt, type NavTab } from "./nav";
import SectionSwitch, { BOTH_SECTIONS, IS_SERVER } from "./SectionSwitch";

const OPEN = new Set(["due", "overdue"]);

/** {tab key: [open count, any overdue]} from the calendar's duties. */
function badges(calendar: ComplianceCalendar | undefined | null): Record<string, [number, boolean]> {
  const out: Record<string, [number, boolean]> = {};
  if (!calendar) return out;
  for (const tab of NAV) {
    const duties = calendar.items.filter((d) => counts(tab.duties, d.key) && OPEN.has(d.state));
    const total = duties.reduce((t, d) => t + (d.count || 1), 0);
    if (total) out[tab.key] = [total, duties.some((d) => d.state === "overdue")];
  }
  const overdue = calendar.items.filter((d) => d.state === "overdue").length;
  if (overdue) out.dashboard = [overdue, true];
  return out;
}

/** `scope`: the GSTIN and period selectors (Scope.tsx), beside the brand on a wide screen, on their own row on a phone. */
export default function TopBar({ boot, calendar, query, home, user, onHelp, themeButton, scope }: {
  boot?: Boot; calendar?: ComplianceCalendar; query: string; home: string; user: string; onHelp: () => void; themeButton: ReactNode;
  scope?: ReactNode;
}) {
  const companyPages = !IS_SERVER || !!boot?.gstins.length;
  const tabs = NAV.filter((t) => (t.serverOnly ? IS_SERVER : t.companyOnly ? companyPages : true));
  const open = badges(calendar);
  // The assistant's chat is titled with what the page shows: the GSTIN and the period chosen in the top bar.
  const [params] = useSearchParams();
  const gstin = params.get("gstin");
  const to = params.get("to");
  const chatTitle = ["GST", gstin || "All GSTINs", to ? periodLabel(to) : null].filter(Boolean).join(" · ");

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-canvas/85 backdrop-blur-xl print:hidden">
      <div className="mx-auto flex h-14 max-w-[1600px] items-center justify-between gap-3 px-4 lg:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <Link to={`${IS_SERVER ? "/gst/group" : home}${query}`} className="flex shrink-0 items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent text-white"><Icon name="receipt" className="h-4 w-4" /></span>
            <span className={`hidden leading-tight ${scope ? "xl:block" : "sm:block"}`}
              title={boot ? `${boot.company ?? "Company not set"} · ${boot.gstins.length} ${boot.gstins.length === 1 ? "GSTIN" : "GSTINs"} · portal pulls ${pullsOn(boot) ? "on" : "off"}` : undefined}>
              <span className="block text-sm font-semibold">Accounts Intelligence</span>
              <span className="caps block max-w-[12rem] truncate">GST{boot?.company ? ` · ${boot.company}` : ""}</span>
            </span>
          </Link>
          {BOTH_SECTIONS && <SectionSwitch />}
          {scope && <div className="hidden min-w-0 items-center gap-2 md:flex" role="group" aria-label="GSTIN and period">{scope}</div>}
        </div>
        <div className="flex items-center gap-1.5">
          <AskAIButton kind="gst" title={chatTitle} className="btn h-8 px-2.5" />
          <button type="button" className="btn h-8 px-2.5" onClick={onHelp} title="The GST year, each duty explained, and a glossary">
            <Icon name="book" className="h-4 w-4" /> <span className="hidden sm:inline">Help</span>
          </button>
          {boot?.server_url && (
            <a className="rounded-md p-1.5 text-ink-2 hover:bg-sunken" href={boot.server_url} target="_blank" rel="noreferrer" title="Group dashboard">
              <Icon name="pair" />
            </a>
          )}
          <a className="rounded-md p-1.5 text-ink-2 hover:bg-sunken" href={settingsRoute(boot)} title="Settings"><Icon name="settings" /></a>
          {themeButton}
          {user && (
            <span className="ml-1 flex h-8 w-8 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent" title={user}>
              {acronym(user).slice(0, 2)}
            </span>
          )}
        </div>
      </div>
      {scope && (
        <div className="mx-auto flex max-w-[1600px] items-center gap-2 px-4 pb-2 md:hidden" role="group" aria-label="GSTIN and period">{scope}</div>
      )}
      <nav className="mx-auto flex max-w-[1600px] items-center gap-0.5 overflow-x-auto px-3 pb-1.5 lg:px-5" aria-label="GST pages">
        {tabs.map((tab) => <TabButton key={tab.key} tab={tab} home={home} query={query} badge={open[tab.key]} />)}
      </nav>
    </header>
  );
}

function Badge({ badge }: { badge?: [number, boolean] }) {
  if (!badge) return null;
  const [n, overdue] = badge;
  return (
    <span className={`ml-1 rounded-full px-1.5 text-[10px] font-semibold tabular-nums ${overdue ? "bg-rose-600 text-white" : "bg-amber-500 text-white"}`}
      title={overdue ? `${count(n)} open, some overdue` : `${count(n)} open`}>
      {n > 99 ? "99+" : n}
    </span>
  );
}

const tabClass = (active: boolean) =>
  `flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-sm transition-colors ${
    active ? "bg-accent text-white" : "text-ink-2 hover:bg-sunken hover:text-ink"}`;

function TabButton({ tab, home, query, badge }: { tab: NavTab; home: string; query: string; badge?: [number, boolean] }) {
  const { pathname } = useLocation();
  const [search] = useSearchParams();
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => setOpen(false), [pathname, search]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!menu.current?.contains(e.target as Node) && !button.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!tab.pages) {
    const to = tab.path === "" ? home : tab.path!;
    return (
      <NavLink to={`${to}${query}`} end className={({ isActive }) => tabClass(isActive)}>
        <Icon name={tab.icon} className="h-4 w-4" /> {tab.label} <Badge badge={badge} />
      </NavLink>
    );
  }
  const active = tab.pages.some((p) => isAt(p, pathname, search));
  const toggle = () => {
    const rect = button.current?.getBoundingClientRect();
    // A fixed menu: the tab row scrolls sideways on a phone and would clip one placed inside it.
    if (rect) setAt({ left: Math.min(rect.left, window.innerWidth - 300), top: rect.bottom + 4 });
    setOpen(!open);
  };
  const href = (path: string, params?: Record<string, string>) => {
    const q = new URLSearchParams(query.replace(/^\?/, ""));
    for (const [k, v] of Object.entries(params ?? {})) q.set(k, v);
    return q.toString() ? `${path}?${q}` : path;
  };
  return (
    <>
      <button ref={button} type="button" className={tabClass(active)} onClick={toggle} aria-expanded={open} aria-haspopup="menu">
        <Icon name={tab.icon} className="h-4 w-4" /> {tab.label} <Badge badge={badge} />
        <Icon name="chevronDown" className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && at && (
        <div ref={menu} role="menu" className="fixed z-50 w-72 rounded-xl border border-line bg-surface p-1.5 shadow-lg" style={{ left: Math.max(8, at.left), top: at.top }}>
          {tab.pages.map((p) => (
            <Link key={p.label} role="menuitem" to={href(p.path, p.params)}
              className={`block rounded-lg px-3 py-2 hover:bg-sunken ${isAt(p, pathname, search) ? "bg-accent-soft" : ""}`}>
              <span className="block text-sm font-medium">{p.label}</span>
              <span className="block text-xs text-ink-3">{p.hint}</span>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}
