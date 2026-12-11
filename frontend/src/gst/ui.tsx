// Small building blocks of the GST pages: badges, dialogs, tiles and the period and GSTIN pickers.
import { useEffect, useId, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import type { Boot, ReadyBoot, Tile } from "./api";
import {
  BADGE, count, financialYear, periodKey, periodLabel, periodsBetween, quarter, rupees, shiftPeriod, taxOf, type Tone,
} from "./format";

export function Badge({ tone = "muted", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${BADGE[tone]}`}>
      {children}
    </span>
  );
}

export function PageHead({ title, caption, children }: { title: string; caption?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {caption && <p className="mt-0.5 text-sm text-ink-3">{caption}</p>}
      </div>
      {children && <div className="flex min-w-0 flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

/** A modal dialog: Escape or a click outside closes it. */
export function Dialog({ title, onClose, children, footer, wide }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean;
}) {
  const id = useId();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center p-3 sm:items-center" role="dialog" aria-modal="true" aria-labelledby={id}>
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-[2px]" onClick={onClose} />
      <div className={`card relative flex max-h-[90vh] w-full flex-col shadow-pop ${wide ? "max-w-3xl" : "max-w-md"}`}>
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
          <h2 id={id} className="font-semibold tracking-tight">{title}</h2>
          <button className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 text-sm">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-line px-4 py-3">{footer}</div>}
      </div>
    </div>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  if (!children) return null;
  return <p className="mt-2 whitespace-pre-line text-xs text-rose-700 dark:text-rose-400" role="alert">{children}</p>;
}

/** A count and its total tax, linking to the rows behind it. */
export function TileCard({ label, tile, to, tone, caption }: { label: string; tile: Tile; to: string; tone?: Tone; caption?: string }) {
  const text = tone === "good" ? "text-emerald-700 dark:text-emerald-400" : tone === "warn" ? "text-amber-700 dark:text-amber-400"
    : tone === "bad" ? "text-rose-700 dark:text-rose-400" : "";
  return (
    <Link to={to} className="card block p-4 transition-shadow hover:shadow-pop hover:ring-1 hover:ring-accent/30">
      <span className="caps">{label}</span>
      <div className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${text}`}>{count(tile.count)}</div>
      <div className="mt-0.5 text-xs tabular-nums text-ink-2" title={`IGST ${rupees(tile.igst)} · CGST ${rupees(tile.cgst)} · SGST ${rupees(tile.sgst)} · Cess ${rupees(tile.cess)}`}>
        {rupees(taxOf(tile))} tax
      </div>
      {caption && <div className="mt-0.5 text-xs text-ink-3">{caption}</div>}
    </Link>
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

export function GstinPicker({ boot, value, onChange }: { boot: Boot; value: string; onChange: (gstin: string) => void }) {
  if (boot.gstins.length < 2) {
    const only = boot.gstins[0];
    return only ? <span className="text-sm text-ink-2">{only.state} · <span className="tabular-nums">{only.gstin}</span></span> : null;
  }
  return (
    <select className="field max-w-full" value={value} onChange={(e) => onChange(e.target.value)} aria-label="GSTIN">
      <option value="">Overall · {boot.gstins.length} GSTINs</option>
      {boot.gstins.map((g) => <option key={g.gstin} value={g.gstin}>{g.state} · {g.gstin}</option>)}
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
  const [mode, setMode] = useState<Mode>(() => modeOf(value));
  useEffect(() => setMode((current) => (current === "range" && modeOf(value) !== "all" ? current : modeOf(value))), [value.from, value.to]);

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

/** "Apr 2026 – Dec 2026", or the one month. */
export function rangeLabel(boot: ReadyBoot, range: Range) {
  const from = range.from ?? boot.start_period;
  const to = range.to ?? boot.latest_period;
  return from === to ? periodLabel(from) : `${periodLabel(from)} – ${periodLabel(to)}`;
}
