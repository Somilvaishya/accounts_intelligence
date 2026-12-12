// Small building blocks of the GST pages: badges, dialogs, tiles and the period and GSTIN pickers.
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Link, useOutletContext, useSearchParams } from "react-router-dom";
import Icon from "../components/Icon";
import type { Boot, DrillRef, ReadyBoot, Tile } from "./api";
import { Figure } from "./Breakup";
import { Freshness } from "./fresh";
import type { GstShell } from "./GstLayout";
import {
  BADGE, count, financialYear, isPeriod, periodKey, periodLabel, periodsBetween, quarter, rupees, shiftPeriod, taxOf, type Tone,
} from "./format";

export function Badge({ tone = "muted", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${BADGE[tone] ?? BADGE.muted}`}>
      {children}
    </span>
  );
}

/** A filter the page applies, shown beside its head: what it is, and the × that clears it: the address parameters
 * it stands for are dropped, or `onClear` runs. */
export interface ActiveFilter {
  key: string;
  label: ReactNode;
  params?: string[];
  onClear?: () => void;
  /** What the × does, such as "Show every period". */
  title?: string;
}

/** The page's title, caption and controls; under them how fresh its data is (Refresh), and every filter it applies
 * as a chip with a ×: the GSTIN and, when `range`, the shared period range (both kept from page to page), then the
 * page's own `filters`. `shown`: the page's list, filtered and in all, said as "N of M" while a filter is set. */
export function PageHead({ title, caption, children, filters = [], range = false, shown }: {
  title: string; caption?: ReactNode; children?: ReactNode;
  filters?: (ActiveFilter | null | false | undefined | "")[];
  /** The page applies the shared period range (from – to) to what it shows. */
  range?: boolean;
  shown?: [number, number] | null;
}) {
  const shell = useOutletContext<GstShell | undefined>();
  const [, setParams] = useSearchParams();
  const chips: ActiveFilter[] = [];
  const boot = shell?.boot;
  if (shell && boot && shell.gstin && boot.gstins.length > 1) {
    const state = boot.gstins.find((g) => g.gstin === shell.gstin)?.state;
    chips.push({ key: "gstin", label: <>GSTIN: {state ? `${state} · ` : ""}<span className="tabular-nums">{shell.gstin}</span></>,
      params: ["gstin"], title: "Every GSTIN" });
  }
  if (range && shell && boot?.start_period && (shell.range.from || shell.range.to)) {
    chips.push({ key: "range", label: <>Period: {rangeLabel(boot as ReadyBoot, shell.range)}</>, params: ["from", "to"],
      title: `Every period since ${periodLabel(boot.start_period)}` });
  }
  for (const f of filters) if (f) chips.push(f);
  // One change of the address for every chip cleared: two changes in a row would each start from the same address.
  const drop = (list: ActiveFilter[]) => {
    const names = list.flatMap((c) => c.params ?? []);
    if (names.length) {
      setParams((p) => {
        const next = new URLSearchParams(p);
        for (const name of names) next.delete(name);
        return next;
      }, { replace: true });
    }
    for (const chip of list) if (!chip.params?.length) chip.onClear?.();
  };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {caption && <p className="mt-0.5 text-sm text-ink-3">{caption}</p>}
          <Freshness />
        </div>
        {children && <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">{children}</div>}
      </div>
      {chips.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5" aria-label="Filters">
          <span className="caps mr-0.5">Filtered</span>
          {chips.map((chip) => <Chip key={chip.key} filter={chip} onClear={() => drop([chip])} />)}
          {shown && <span className="text-xs tabular-nums text-ink-3">· {count(shown[0])} of {count(shown[1])} shown</span>}
          {chips.length > 1 && (
            <button type="button" className="text-xs text-ink-3 underline hover:text-ink" onClick={() => drop(chips)}>Clear all</button>
          )}
        </div>
      )}
    </div>
  );
}

function Chip({ filter, onClear }: { filter: ActiveFilter; onClear: () => void }) {
  return (
    <span className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-md bg-accent-soft py-0.5 pl-2 pr-0.5 text-xs font-medium text-accent">
      <span className="min-w-0 truncate">{filter.label}</span>
      <button type="button" onClick={onClear} className="shrink-0 rounded p-0.5 hover:bg-accent/15" title={filter.title ?? "Clear"}
        aria-label={`Clear the filter${filter.title ? `: ${filter.title}` : ""}`}>
        <Icon name="close" className="h-3 w-3" />
      </button>
    </span>
  );
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Keep keyboard focus inside `ref` while it is mounted: focus its first control (or `first()`), cycle Tab and
 * Shift+Tab within it, and give focus back to what had it before on close. */
export function useFocusTrap(ref: RefObject<HTMLElement>, first?: () => HTMLElement | null | undefined) {
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const controls = () => [...node.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.getClientRects().length > 0);
    (first?.() ?? controls()[0] ?? node).focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const list = controls();
      if (!list.length) {
        e.preventDefault();
        return;
      }
      const head = list[0];
      const tail = list[list.length - 1];
      if (e.shiftKey && document.activeElement === head) {
        e.preventDefault();
        tail.focus();
      } else if (!e.shiftKey && document.activeElement === tail) {
        e.preventDefault();
        head.focus();
      }
    };
    node.addEventListener("keydown", onKey);
    return () => {
      node.removeEventListener("keydown", onKey);
      if (before?.isConnected) before.focus();
    };
    // Runs once per opening: the dialog's content changes, its frame does not.
  }, []);
}

/** A modal dialog: Escape or a click outside closes it, except while `busy` (a call is on its way). Focus moves to
 * its first field (or its first button), stays inside, and goes back on close. */
export function Dialog({ title, onClose, children, footer, wide, busy = false }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean; busy?: boolean;
}) {
  const id = useId();
  const frame = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const foot = useRef<HTMLDivElement>(null);
  useFocusTrap(frame, () => body.current?.querySelector<HTMLElement>(FOCUSABLE) ?? foot.current?.querySelector<HTMLElement>(FOCUSABLE));
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, busy]);
  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center p-3 sm:items-center" role="dialog" aria-modal="true" aria-labelledby={id} aria-busy={busy}>
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-[2px]" onClick={busy ? undefined : onClose} />
      <div ref={frame} tabIndex={-1} className={`card relative flex max-h-[90vh] w-full flex-col shadow-pop outline-none ${wide ? "max-w-3xl" : "max-w-md"}`}>
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
          <h2 id={id} className="font-semibold tracking-tight">{title}</h2>
          <button className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink disabled:opacity-40" onClick={onClose} disabled={busy} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>
        <div ref={body} className="min-h-0 flex-1 overflow-y-auto px-4 py-3 text-sm">{children}</div>
        {footer && <div ref={foot} className="flex flex-wrap justify-end gap-2 border-t border-line px-4 py-3">{footer}</div>}
      </div>
    </div>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  if (!children) return null;
  return <p className="mt-2 whitespace-pre-line text-xs text-rose-700 dark:text-rose-400" role="alert">{children}</p>;
}

/** A count and its total tax, linking to the rows behind it; with `drill`, the tax opens its documents. */
export function TileCard({ label, tile, to, tone, caption, drill }: {
  label: string; tile: Tile; to: string; tone?: Tone; caption?: string; drill?: DrillRef;
}) {
  const text = tone === "good" ? "text-emerald-700 dark:text-emerald-400" : tone === "warn" ? "text-amber-700 dark:text-amber-400"
    : tone === "bad" ? "text-rose-700 dark:text-rose-400" : "";
  // The whole card opens the rows (a link stretched over it); the tax sits above that link, as its own button.
  return (
    <div className="card relative p-4 transition-shadow hover:shadow-pop hover:ring-1 hover:ring-accent/30">
      <Link to={to} className="block after:absolute after:inset-0 after:rounded-xl after:content-['']">
        <span className="caps">{label}</span>
        <div className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${text}`}>{count(tile.count)}</div>
      </Link>
      <div className="relative mt-0.5 w-fit text-xs tabular-nums text-ink-2" title={`IGST ${rupees(tile.igst)} · CGST ${rupees(tile.cgst)} · SGST ${rupees(tile.sgst)} · Cess ${rupees(tile.cess)}`}>
        {drill && taxOf(tile) ? <Figure drill={drill} shown={tile} label={`${label}: tax`}>{rupees(taxOf(tile))}</Figure> : rupees(taxOf(tile))} tax
      </div>
      {caption && <div className="mt-0.5 text-xs text-ink-3">{caption}</div>}
    </div>
  );
}

export function CountCard({ label, value, to, tone, caption }: { label: string; value: number; to: string; tone: Tone; caption: string }) {
  const text = value === 0 ? "text-ink-3"
    : { good: "text-emerald-700 dark:text-emerald-400", warn: "text-amber-700 dark:text-amber-400", bad: "text-rose-700 dark:text-rose-400",
      explained: "text-accent", muted: "" }[tone];
  return (
    <Link to={to} className="card block p-4 transition-shadow hover:shadow-pop hover:ring-1 hover:ring-accent/30">
      <span className="caps">{label}</span>
      <div className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${text}`}>{count(value)}</div>
      <div className="mt-0.5 text-xs text-ink-3">{caption}</div>
    </Link>
  );
}

/** An ISD registration on a page of GSTR-1 / GSTR-3B work: shown, not chosen. */
const ISD_NOTE = "ISD: see the ISD page";
const gstinOption = (g: Boot["gstins"][number], noIsd: boolean) => (
  <option key={g.gstin} value={g.gstin} disabled={noIsd && !!g.isd}>
    {g.state} · {g.gstin}{noIsd && g.isd ? ` · ${ISD_NOTE}` : ""}
  </option>
);

/** `noIsd`: the page is about GSTR-1 / GSTR-3B work, which an ISD registration does not have. */
export function GstinPicker({ boot, value, onChange, noIsd = false }: { boot: Boot; value: string; onChange: (gstin: string) => void; noIsd?: boolean }) {
  if (boot.gstins.length < 2) {
    const only = boot.gstins[0];
    return only ? <span className="text-sm text-ink-2">{only.state} · <span className="tabular-nums">{only.gstin}</span></span> : null;
  }
  return (
    <select className="field max-w-full" value={value} onChange={(e) => onChange(e.target.value)} aria-label="GSTIN">
      <option value="">Overall · {boot.gstins.length} GSTINs</option>
      {boot.gstins.map((g) => gstinOption(g, noIsd))}
    </select>
  );
}

export interface Range {
  from?: string;
  to?: string;
}

type Mode = "all" | "month" | "quarter" | "year" | "range";

function modeOf(range: Range): Mode {
  const { from, to } = range;
  if (!from || !to) return "all";
  if (from === to) return "month";
  const q = quarter(from);
  if (q.from === from && q.to === to) return "quarter";
  const fy = financialYear(from);
  if (fy.from === from && fy.to === to) return "year";
  return "range";
}

/** Month, quarter, financial year or any range of periods; "all" is the server's default range (start to now). */
export function PeriodPicker({ boot, value, onChange }: { boot: ReadyBoot; value: Range; onChange: (range: Range) => void }) {
  const latest = boot.latest_period;
  const first = shiftPeriod(boot.start_period, -12);
  const months = periodsBetween(first, latest).reverse();
  // Only an end (a link "up to this period"): a range from the start period, not "since the start".
  const filled: Range = value.to && !value.from ? { from: boot.start_period, to: value.to } : value;
  const [mode, setMode] = useState<Mode>(() => modeOf(filled));
  useEffect(() => setMode((current) => (current === "range" && modeOf(filled) !== "all" ? current : modeOf(filled))), [filled.from, filled.to]);

  const quarters = [...new Map(months.map((p) => [quarter(p).from, quarter(p)])).values()];
  const years = [...new Map(months.map((p) => [financialYear(p).from, financialYear(p)])).values()];

  const choose = (next: Mode) => {
    setMode(next);
    if (next === "all") onChange({});
    if (next === "month") onChange({ from: latest, to: latest });
    if (next === "quarter") onChange({ from: quarter(latest).from, to: quarter(latest).to });
    if (next === "year") onChange({ from: financialYear(latest).from, to: financialYear(latest).to });
    if (next === "range") onChange({ from: value.from ?? boot.start_period, to: value.to ?? latest });
  };
  const from = value.from ?? boot.start_period;
  const to = value.to ?? latest;

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <select className="field" value={mode} onChange={(e) => choose(e.target.value as Mode)} aria-label="Period type">
        <option value="all">Since {periodLabel(boot.start_period)}</option>
        <option value="month">Month</option>
        <option value="quarter">Quarter</option>
        <option value="year">Financial year</option>
        <option value="range">From – to</option>
      </select>
      {mode === "month" && (
        <select className="field" value={from} onChange={(e) => onChange({ from: e.target.value, to: e.target.value })} aria-label="Month">
          {months.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
        </select>
      )}
      {mode === "quarter" && (
        <select className="field" value={quarter(from).from} aria-label="Quarter"
          onChange={(e) => onChange({ from: e.target.value, to: quarter(e.target.value).to })}>
          {quarters.map((q) => <option key={q.from} value={q.from}>{q.label}</option>)}
        </select>
      )}
      {mode === "year" && (
        <select className="field" value={financialYear(from).from} aria-label="Financial year"
          onChange={(e) => onChange({ from: e.target.value, to: financialYear(e.target.value).to })}>
          {years.map((y) => <option key={y.from} value={y.from}>{y.label}</option>)}
        </select>
      )}
      {mode === "range" && (
        <>
          <select className="field" value={from} aria-label="From"
            onChange={(e) => onChange({ from: e.target.value, to: periodKey(e.target.value) > periodKey(to) ? e.target.value : to })}>
            {months.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
          </select>
          <span className="text-ink-3">to</span>
          <select className="field" value={to} aria-label="To"
            onChange={(e) => onChange({ from: periodKey(e.target.value) < periodKey(from) ? e.target.value : from, to: e.target.value })}>
            {months.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
          </select>
        </>
      )}
    </div>
  );
}

/** The GSTR-3B period a page was opened for, such as by a month close step: `period` in the address, with
 * `quarter=1` when it is a quarterly filer's quarter (its last month); and the shared period range (`from` – `to`,
 * kept from page to page). Without either the page shows every period. */
export interface PeriodFilter {
  /** Null: every period. */
  period: string | null;
  /** "Nov 2026", or "Oct–Dec 2026 (quarter)". */
  label: string;
  /** Whether a month ("MMYYYY") falls in the period and the range; always true when neither is set. */
  has: (month: string | null | undefined) => boolean;
  /** The period alone: true when none is set. */
  inPeriod: (month: string | null | undefined) => boolean;
  /** The shared range alone: true when none is set. */
  inRange: (month: string | null | undefined) => boolean;
  /** Whether any month from `first` to `last` falls in the shared range (true when none is set). */
  overlapsRange: (first: string, last: string) => boolean;
  /** The shared range is set. */
  ranged: boolean;
  /** The period or the range narrows the rows. */
  active: boolean;
  /** Show every period again (the range stays: its chip clears it). */
  clear: () => void;
}

export function usePeriodFilter(): PeriodFilter {
  const [params, setParams] = useSearchParams();
  const asked = params.get("period");
  const period = isPeriod(asked) ? asked : null;
  const quarterly = !!period && params.get("quarter") === "1";
  const from = isPeriod(params.get("from")) ? params.get("from") : null;
  const to = isPeriod(params.get("to")) ? params.get("to") : null;
  // The same functions while the period and range stay: pages memoise their rows on them.
  const { has, inPeriod, inRange: ranged, overlapsRange } = useMemo(() => {
    const months = new Set(!period ? [] : quarterly ? periodsBetween(quarter(period).from, period) : [period]);
    const low = from ? periodKey(from) : null;
    const high = to ? periodKey(to) : null;
    const inPeriod = (month: string | null | undefined) => !period || (!!month && months.has(month));
    const inRange = (month: string | null | undefined) => {
      if (!low && !high) return true;
      if (!isPeriod(month)) return false;
      const k = periodKey(month);
      return (!low || k >= low) && (!high || k <= high);
    };
    const overlapsRange = (first: string, last: string) =>
      (!low && !high) || ((!high || periodKey(first) <= high) && (!low || periodKey(last) >= low));
    return { has: (month: string | null | undefined) => inPeriod(month) && inRange(month), inPeriod, inRange, overlapsRange };
  }, [period, quarterly, from, to]);
  return {
    period,
    label: !period ? "" : quarterly ? `${quarter(period).label} (quarter)` : periodLabel(period),
    has,
    inPeriod,
    inRange: ranged,
    overlapsRange,
    ranged: !!from || !!to,
    active: !!period || !!from || !!to,
    clear: () => setParams((p) => {
      const n = new URLSearchParams(p);
      n.delete("period");
      n.delete("quarter");
      return n;
    }, { replace: true }),
  };
}

/** The `period` of a PeriodFilter as a chip for PageHead's `filters`. */
export const periodChip = (filter: PeriodFilter): ActiveFilter | null =>
  filter.period ? { key: "period", label: <>Return period: {filter.label}</>, params: ["period", "quarter"], title: "Show every period" } : null;

/** "<what> · show all": the page shows only some rows, such as one period's (the link that opened it asked for
 * them); the button shows every row again. */
export function FilterChip({ children, onClear, title, action = "show all" }: {
  children: ReactNode; onClear: () => void; title: string; action?: string;
}) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent">
      {children}
      <button type="button" onClick={onClear} className="inline-flex items-center gap-1 hover:underline" title={title}>
        · {action} {action === "show all" && <Icon name="close" className="h-3 w-3" />}
      </button>
    </span>
  );
}

/** Whether a period ("MMYYYY") falls in the shared range; always true with no range set. */
export function inRange(range: Range, month: string | null | undefined) {
  if (!range.from && !range.to) return true;
  if (!isPeriod(month)) return false;
  const k = periodKey(month);
  return (!range.from || k >= periodKey(range.from)) && (!range.to || k <= periodKey(range.to));
}

/** "Apr 2026 – Dec 2026", or the one month. */
export function rangeLabel(boot: ReadyBoot, range: Range) {
  const from = range.from ?? boot.start_period;
  const to = range.to ?? boot.latest_period;
  return from === to ? periodLabel(from) : `${periodLabel(from)} – ${periodLabel(to)}`;
}

export interface TabItem<T extends string> {
  key: T;
  label: string;
  /** Shown beside the label; undefined while it loads, null for none. */
  count?: number | null;
  /** Colours the count when it is not zero, such as red for a tab of problems. */
  tone?: Tone;
  title?: string;
}

/** A row of real tabs: one is selected, its panel is what the page shows. Left and right arrows move between
 * them. On a phone the strip scrolls sideways by itself; the page does not. */
export function Tabs<T extends string>({ tabs, value, onChange, label, wrap = false }: {
  tabs: TabItem<T>[]; value: T; onChange: (key: T) => void; label: string;
  /** Many tabs: on a wide screen they wrap onto a second row instead of scrolling. */
  wrap?: boolean;
}) {
  const strip = useRef<HTMLDivElement>(null);
  // The selected tab stays in view inside the strip on a phone; only the strip scrolls, never the page.
  useEffect(() => {
    const box = strip.current?.parentElement;
    const tab = strip.current?.querySelector<HTMLElement>(`[data-tab="${value}"]`);
    if (!box || !tab) return;
    const left = tab.offsetLeft - box.offsetLeft;
    if (left < box.scrollLeft) box.scrollLeft = left - 16;
    else if (left + tab.offsetWidth > box.scrollLeft + box.clientWidth) box.scrollLeft = left + tab.offsetWidth - box.clientWidth + 16;
  }, [value]);
  const onKey = (e: ReactKeyboardEvent, index: number) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const next = tabs[(index + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    onChange(next.key);
    strip.current?.querySelector<HTMLElement>(`[data-tab="${next.key}"]`)?.focus();
  };
  const countTone = (tab: TabItem<T>, active: boolean) => {
    if (active) return "bg-accent text-white";
    if (!tab.count || !tab.tone) return "bg-sunken text-ink-2";
    return BADGE[tab.tone];
  };
  return (
    <div className="-mx-4 overflow-x-auto px-4 lg:mx-0 lg:px-0">
      <div ref={strip} role="tablist" aria-label={label}
        className={`flex min-w-max gap-1 border-b border-line ${wrap ? "lg:min-w-0 lg:flex-wrap lg:gap-y-0" : ""}`}>
        {tabs.map((tab, i) => {
          const active = tab.key === value;
          return (
            <button key={tab.key} type="button" role="tab" data-tab={tab.key} aria-selected={active} tabIndex={active ? 0 : -1}
              title={tab.title} onClick={() => onChange(tab.key)} onKeyDown={(e) => onKey(e, i)}
              className={`-mb-px flex items-center gap-2 whitespace-nowrap border-b-2 px-3 pb-2.5 pt-2 text-sm transition-colors ${
                active ? "border-accent font-semibold text-ink" : "border-transparent text-ink-2 hover:border-line hover:text-ink"}`}>
              {tab.label}
              {tab.count !== null && (
                <span className={`min-w-[1.5rem] rounded-full px-1.5 py-0.5 text-center text-xs font-medium tabular-nums ring-inset ${countTone(tab, active)}`}>
                  {tab.count === undefined ? "…" : count(tab.count)}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** A page that works on one GSTIN at a time: the GSTIN in the address, or the only one the company has. */
export function oneGstin(boot: Boot, gstin: string) {
  return gstin || (boot.gstins.length === 1 ? boot.gstins[0].gstin : "");
}

/** The GSTIN picker of a page that needs one GSTIN (no "Overall"). */
export function OneGstinPicker({ boot, value, onChange, noIsd = false }: { boot: Boot; value: string; onChange: (gstin: string) => void; noIsd?: boolean }) {
  if (boot.gstins.length < 2) return <GstinPicker boot={boot} value={value} onChange={onChange} noIsd={noIsd} />;
  return (
    <select className="field max-w-full" value={value} onChange={(e) => onChange(e.target.value)} aria-label="GSTIN">
      {!value && <option value="">Choose a GSTIN…</option>}
      {boot.gstins.map((g) => gstinOption(g, noIsd))}
    </select>
  );
}

/** "Pick a GSTIN": every GSTIN of the company as a card, with what `note` says about it. */
export function GstinChooser({ boot, title, onPick, note, noIsd = false }: {
  boot: Boot; title: string; onPick: (gstin: string) => void; note?: (gstin: string) => ReactNode; noIsd?: boolean;
}) {
  return (
    <section className="card p-4">
      <h2 className="font-semibold tracking-tight">{title}</h2>
      <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {boot.gstins.map((g) => (
          <button key={g.gstin} type="button" onClick={() => onPick(g.gstin)} disabled={noIsd && !!g.isd} title={noIsd && g.isd ? ISD_NOTE : undefined}
            className="flex items-center justify-between gap-3 rounded-lg border border-line px-3 py-2.5 text-left transition-colors enabled:hover:border-accent/50 enabled:hover:bg-sunken disabled:opacity-50">
            <span className="min-w-0">
              <span className="block font-medium">{g.state}</span>
              <span className="block text-xs tabular-nums text-ink-3">{g.gstin}</span>
            </span>
            <span className="shrink-0 text-right text-xs">{noIsd && g.isd ? <span className="text-ink-3">{ISD_NOTE}</span> : note?.(g.gstin)}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

// More menu: the secondary actions of a card or a row ---------------------------------------------------------------
export interface MoreItem {
  key: string;
  label: ReactNode;
  /** A page of the section. */
  to?: string;
  /** Elsewhere, such as a document in Desk: opens in a new tab. */
  href?: string;
  onSelect?: () => void;
  danger?: boolean;
  disabled?: boolean;
  title?: string;
}

/** "More": a button that opens a short list of links and actions under it (above it near the bottom of the
 * screen). Escape, a click elsewhere, a scroll or a resize closes it; arrows move between its items. Nothing shows
 * when no item is given. */
export function MoreMenu({ items, label = "More", iconOnly = false, className = "" }: {
  items: (MoreItem | null | false | undefined | "" | 0)[]; label?: string; iconOnly?: boolean; className?: string;
}) {
  const list = items.filter(Boolean) as MoreItem[];
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ top?: number; bottom?: number; right: number } | null>(null);
  const id = useId();

  useLayoutEffect(() => {
    if (!open || !button.current) return;
    const r = button.current.getBoundingClientRect();
    const right = Math.max(8, window.innerWidth - r.right);
    const below = window.innerHeight - r.bottom;
    setPlace(below < 240 && r.top > below ? { bottom: window.innerHeight - r.top + 4, right } : { top: r.bottom + 4, right });
  }, [open]);
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLElement>("[role=menuitem]:not([aria-disabled=true])")?.focus();
    const close = () => setOpen(false);
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!menu.current?.contains(t) && !button.current?.contains(t)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close();
        button.current?.focus();
      }
    };
    const onScroll = (e: Event) => {
      if (!menu.current?.contains(e.target as Node)) close();
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);
  if (!list.length) return null;

  const onMenuKey = (e: ReactKeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const nodes = [...(menu.current?.querySelectorAll<HTMLElement>("[role=menuitem]:not([aria-disabled=true])") ?? [])];
    const at = nodes.indexOf(document.activeElement as HTMLElement);
    nodes[(at + (e.key === "ArrowDown" ? 1 : nodes.length - 1)) % nodes.length]?.focus();
  };
  const itemClass = (item: MoreItem) => `flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm transition-colors ${
    item.disabled ? "cursor-not-allowed text-ink-3" : item.danger ? "text-rose-700 hover:bg-rose-50 focus:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-500/10 dark:focus:bg-rose-500/10"
      : "text-ink hover:bg-sunken focus:bg-sunken"} focus:outline-none`;
  const done = () => setOpen(false);

  return (
    <>
      <button ref={button} type="button" aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={(e) => { e.stopPropagation(); setOpen(!open); }} title={label}
        className={`inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs font-medium text-ink-2 hover:bg-sunken hover:text-ink ${open ? "bg-sunken text-ink" : ""} ${className}`}>
        <Icon name="more" className="h-4 w-4" />
        {iconOnly ? <span className="sr-only">{label}</span> : <span>{label}</span>}
      </button>
      {open && place && createPortal(
        <div ref={menu} id={id} role="menu" aria-label={label} onKeyDown={onMenuKey} onClick={(e) => e.stopPropagation()}
          style={{ position: "fixed", top: place.top, bottom: place.bottom, right: place.right }}
          className="z-[70] w-max min-w-[12rem] max-w-[calc(100vw-16px)] rounded-lg border border-line bg-surface p-1 shadow-pop">
          {list.map((item) => {
            if (item.disabled) {
              return <span key={item.key} role="menuitem" aria-disabled="true" tabIndex={-1} title={item.title} className={itemClass(item)}>{item.label}</span>;
            }
            if (item.to) {
              return <Link key={item.key} role="menuitem" to={item.to} title={item.title} className={itemClass(item)} onClick={done}>{item.label}</Link>;
            }
            if (item.href) {
              return (
                <a key={item.key} role="menuitem" href={item.href} target="_blank" rel="noreferrer" title={item.title} className={itemClass(item)} onClick={done}>
                  {item.label}<Icon name="external" className="ml-auto h-3.5 w-3.5 text-ink-3" />
                </a>
              );
            }
            return (
              <button key={item.key} type="button" role="menuitem" title={item.title} className={itemClass(item)}
                onClick={() => { done(); item.onSelect?.(); }}>
                {item.label}
              </button>
            );
          })}
        </div>,
        document.body,
      )}
    </>
  );
}

// Count chips: counts that filter in one click ------------------------------------------------------------------
export interface CountChip<T extends string> {
  key: T;
  label: string;
  /** Undefined while it loads; null for none shown. */
  count?: number | null;
  /** Colours the count when it is not zero. */
  tone?: Tone;
  title?: string;
}

/** "Missing in portal 9": each chip a filter, one click on, one click off. The same style on every page. */
export function CountChips<T extends string>({ chips, value, onChange, label }: {
  chips: CountChip<T>[]; value: T | ""; onChange: (key: T | "") => void; label: string;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={label}>
      {chips.map((c) => {
        const active = c.key === value;
        const toned = !active && c.tone && c.count ? BADGE[c.tone] : "";
        return (
          <button key={c.key} type="button" aria-pressed={active} title={c.title} onClick={() => onChange(active ? "" : c.key)}
            className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium ring-1 ring-inset transition-colors ${
              active ? "bg-accent text-white ring-accent" : toned || "bg-surface text-ink-2 ring-line hover:bg-sunken hover:text-ink"}`}>
            {c.label}
            {c.count !== null && <span className="tabular-nums opacity-90">{c.count === undefined ? "…" : count(c.count)}</span>}
          </button>
        );
      })}
    </div>
  );
}
