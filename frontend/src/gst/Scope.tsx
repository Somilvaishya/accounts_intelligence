// The top bar's two filters, which every page reads: where (one GSTIN, found by its location, or every GSTIN) and
// when (a month, a quarter, a financial year, a range of months, or every period since the start). A page that works
// on one month uses the end of the period chosen. An Input Service Distributor GSTIN is listed too, marked ISD: the
// pages that have nothing for it say so (GstLayout).
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import Icon from "../components/Icon";
import { getGstinSetup, type Boot, type GstinRef, type GstinSetup } from "./api";
import { financialYear, gstinPlace, humanize, periodKey, periodLabel, periodsBetween, quarter, shiftPeriod } from "./format";
import type { Range } from "./ui";

/** The pages (their path after /gst) that have something for an ISD registration; the others say they have not. */
export const ISD_PAGES = new Set(["", "home", "isd", "cases", "issues", "jobwork", "suppliers", "reversals", "sales", "overview"]);

/** A panel under a button (above it when the button is low on the screen): Escape, a click elsewhere or a resize
 * closes it. Fixed, so a row that scrolls sideways (the phone's top bar) never clips it; never taller than the room
 * the screen has for it. */
export function Popover({ anchor, onClose, children, width, label }: {
  anchor: RefObject<HTMLElement>; onClose: () => void; children: ReactNode; width: number; label: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top?: number; bottom?: number; width: number; maxHeight: number } | null>(null);
  useLayoutEffect(() => {
    const r = anchor.current?.getBoundingClientRect();
    if (!r) return;
    const w = Math.min(width, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    const below = window.innerHeight - r.bottom - 14;
    const above = r.top - 14;
    setAt(below < 280 && above > below
      ? { left, bottom: window.innerHeight - r.top + 6, width: w, maxHeight: above }
      : { left, top: r.bottom + 6, width: w, maxHeight: below });
  }, [anchor, width]);
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!panel.current?.contains(t) && !anchor.current?.contains(t)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
        anchor.current?.focus();
      }
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", onClose);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onClose);
    };
  }, [anchor, onClose]);
  if (!at) return null;
  return createPortal(
    <div ref={panel} role="dialog" aria-label={label}
      style={{ position: "fixed", left: at.left, top: at.top, bottom: at.bottom, width: at.width, maxHeight: Math.min(at.maxHeight, 512) }}
      className="z-[70] flex max-h-[min(70vh,32rem)] flex-col overflow-hidden rounded-xl border border-line bg-surface shadow-pop">
      {children}
    </div>,
    document.body,
  );
}

const triggerClass = "flex h-9 min-w-0 items-center gap-2 rounded-lg border border-line bg-surface px-2.5 text-left text-sm shadow-card transition-colors hover:border-accent/40 hover:bg-sunken focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent";

const IsdMark = () => (
  <span className="shrink-0 rounded bg-violet-100 px-1 py-px text-[10px] font-semibold text-violet-800 ring-1 ring-inset ring-violet-200 dark:bg-violet-500/15 dark:text-violet-200 dark:ring-violet-500/30"
    title="Input Service Distributor: files GSTR-6, no GSTR-1 / GSTR-3B">ISD</span>
);

// Where: the GSTIN ------------------------------------------------------------------------------------------------
/** One GSTIN, or "" for every GSTIN of the company: a button with the place; the list opens with a search box. */
export function GstinSelect({ boot, value, onChange }: { boot: Boot; value: string; onChange: (gstin: string) => void }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const list = boot.gstins;
  const chosen = list.find((g) => g.gstin === value);
  if (list.length < 2) {
    const only = list[0];
    if (!only) return null;
    return (
      <span className="flex min-w-0 items-center gap-2 text-sm" title={`${gstinPlace(only)} · ${only.gstin}`}>
        <Icon name="pin" className="h-4 w-4 shrink-0 text-ink-3" />
        <span className="truncate font-medium">{gstinPlace(only)}</span>
        <span className="hidden tabular-nums text-ink-3 xl:inline">{only.gstin}</span>
        {only.isd && <IsdMark />}
      </span>
    );
  }
  return (
    <>
      <button ref={button} type="button" className={`${triggerClass} flex-1 sm:max-w-[22rem] sm:flex-none`} onClick={() => setOpen(!open)}
        aria-haspopup="dialog" aria-expanded={open} aria-label={`GSTIN: ${chosen ? `${gstinPlace(chosen)}, ${chosen.gstin}` : "every GSTIN"}. Change`}
        title={chosen ? `${gstinPlace(chosen)} · ${chosen.gstin}` : `Every GSTIN of ${boot.company ?? "the company"}`}>
        <Icon name="pin" className="h-4 w-4 shrink-0 text-accent" />
        <span className="min-w-0 flex-1 truncate">
          {chosen ? (
            <>
              <span className="font-medium">{gstinPlace(chosen)}</span>
              <span className="ml-1.5 hidden tabular-nums text-ink-3 lg:inline">{chosen.gstin}</span>
            </>
          ) : <><span className="font-medium">All GSTINs</span> <span className="text-ink-3">· {list.length}</span></>}
        </span>
        {chosen?.isd && <IsdMark />}
        <Icon name="chevronDown" className={`h-3.5 w-3.5 shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <Popover anchor={button} onClose={() => setOpen(false)} width={380} label="Choose a GSTIN">
          <GstinList boot={boot} value={value} onPick={(g) => { setOpen(false); onChange(g); }} />
        </Popover>
      )}
    </>
  );
}

function GstinList({ boot, value, onPick }: { boot: Boot; value: string; onPick: (gstin: string) => void }) {
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  const [why, setWhy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLUListElement>(null);
  // Effects return nothing: a DOM call's result (scrollIntoView now returns a Promise in Chrome) taken for a clean-up
  // function crashes the page when the list closes.
  useEffect(() => {
    input.current?.focus();
  }, []);
  const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const hay = (g: GstinRef) => `${g.location ?? ""} ${g.state} ${g.gstin} ${g.isd ? "isd" : ""}`.toLowerCase();
  // Every GSTIN first (when nothing is typed), then each by place; ISD registrations last.
  const options: (GstinRef | null)[] = [
    ...(words.length ? [] : [null]),
    ...[...boot.gstins].sort((a, b) => Number(!!a.isd) - Number(!!b.isd) || gstinPlace(a).localeCompare(gstinPlace(b)))
      .filter((g) => words.every((w) => hay(g).includes(w))),
  ];
  useEffect(() => setAt(0), [text]);
  useEffect(() => {
    box.current?.querySelector<HTMLElement>(`[data-at="${at}"]`)?.scrollIntoView({ block: "nearest" });
  }, [at]);
  const onKey = (e: ReactKeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setAt((i) => (options.length ? (i + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length : 0));
    } else if (e.key === "Enter" && options[at] !== undefined) {
      e.preventDefault();
      onPick(options[at]?.gstin ?? "");
    }
  };
  return (
    <>
      <div className="border-b border-line p-2">
        <label className="relative block">
          <span className="sr-only">Find a GSTIN by place, state or number</span>
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-ink-3" />
          <input ref={input} className="field h-9 w-full pl-8" placeholder="Place, state or GSTIN" value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey} role="combobox" aria-expanded="true" aria-controls="gstin-options" aria-activedescendant={`gstin-option-${at}`} />
        </label>
      </div>
      <ul ref={box} id="gstin-options" role="listbox" aria-label="GSTINs" className="min-h-0 flex-1 overflow-y-auto p-1.5">
        {options.map((g, i) => {
          const selected = (g?.gstin ?? "") === value;
          return (
            <li key={g?.gstin ?? "all"} id={`gstin-option-${i}`} data-at={i} role="option" aria-selected={selected}
              onMouseEnter={() => setAt(i)} onClick={() => onPick(g?.gstin ?? "")}
              className={`flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 ${i === at ? "bg-sunken" : ""}`}>
              <span className={`flex h-4 w-4 shrink-0 items-center justify-center ${selected ? "text-accent" : "text-transparent"}`}><Icon name="check" className="h-4 w-4" /></span>
              {g ? (
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-sm font-medium">{g.location?.trim() || g.state}</span>
                    {g.isd && <IsdMark />}
                  </span>
                  <span className="block truncate text-xs tabular-nums text-ink-3">
                    {g.location?.trim() && g.location.trim().toLowerCase() !== g.state.toLowerCase() ? `${g.state} · ` : ""}{g.gstin}
                  </span>
                </span>
              ) : (
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">All GSTINs</span>
                  <span className="block text-xs text-ink-3">Every registration of {boot.company ?? "the company"} · {boot.gstins.length}</span>
                </span>
              )}
            </li>
          );
        })}
        {!options.length && <li className="px-3 py-4 text-sm text-ink-3">No GSTIN matches “{text}”.</li>}
      </ul>
      <div className="border-t border-line px-3 py-2">
        {why ? <NotCounted /> : (
          <button type="button" className="text-xs font-medium text-accent hover:underline" onClick={() => setWhy(true)}>
            A GSTIN is missing? See why
          </button>
        )}
      </div>
    </>
  );
}

/** Every GSTIN on the company's addresses that is not counted here, with why, and a counted one with something to
 * know (such as an ISD whose address does not say ISD): api.gstin_setup. */
function NotCounted() {
  const [rows, setRows] = useState<GstinSetup[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    getGstinSetup().then((r) => live && setRows(r ?? []), (e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, []);
  if (error) return <p className="text-xs text-rose-700 dark:text-rose-400">{humanize(error)}</p>;
  if (!rows) return <p className="text-xs text-ink-3">Looking at the company's addresses…</p>;
  const listed = rows.filter((r) => !r.counted || r.note);
  if (!listed.length) return <p className="text-xs text-ink-3">Every GSTIN on the company's addresses is listed above.</p>;
  return (
    <div className="max-h-48 space-y-2 overflow-y-auto text-xs">
      {listed.map((r, i) => (
        <p key={`${r.gstin ?? ""}|${r.address ?? ""}|${i}`}>
          <span className="font-medium tabular-nums">{r.gstin ?? r.address ?? "An address"}</span>
          {(r.location || r.state) && <span className="text-ink-3"> · {[r.location, r.state].filter(Boolean).join(" · ")}</span>}
          {(r.isd || r.category === "ISD") && <> <IsdMark /></>}
          <span className="text-ink-3">{r.counted ? " · listed" : " · not counted"}</span>
          <span className={`block ${r.counted ? "text-ink-2" : "text-amber-700 dark:text-amber-400"}`}>{humanize(r.counted ? r.note : r.why) || "Not counted."}</span>
        </p>
      ))}
    </div>
  );
}

// When: the period ------------------------------------------------------------------------------------------------
type Mode = "month" | "quarter" | "year" | "range" | "all";

function modeOf(range: Range): Mode {
  const { from, to } = range;
  if (!from && !to) return "all";
  if (from && to && from === to) return "month";
  if (from && to) {
    const q = quarter(from);
    if (q.from === from && q.to === to) return "quarter";
    const fy = financialYear(from);
    if (fy.from === from && fy.to === to) return "year";
  }
  return "range";
}

/** The period chosen, short: "Nov 2026", "Oct–Dec 2026", "FY 2026-27", "Apr – Nov 2026", "All periods". */
export function periodShort(boot: Boot, range: Range) {
  const mode = modeOf(range);
  const start = boot.start_period ?? range.from ?? boot.latest_period;
  if (mode === "all") return "All periods";
  if (mode === "month") return periodLabel(range.to);
  if (mode === "quarter") return quarter(range.from!).label;
  if (mode === "year") return financialYear(range.from!).label;
  return `${periodLabel(range.from ?? start)} – ${periodLabel(range.to ?? boot.latest_period)}`;
}

const MODES: [Exclude<Mode, "all">, string][] = [["month", "Month"], ["quarter", "Quarter"], ["year", "Year"], ["range", "From – to"]];

/** The period every page reads: a button with what is chosen (and ‹ › to step a month); the panel picks the kind
 * and the month, quarter, year or range. */
export function PeriodSelect({ boot, value, onChange }: { boot: Boot; value: Range; onChange: (range: Range) => void }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const latest = boot.latest_period;
  const start = boot.start_period ?? latest;
  // A year before the start too: last year's reversals and notices are looked at from here.
  const first = shiftPeriod(start, -12);
  const mode = modeOf(value);
  const step = (by: number) => {
    if (mode !== "month" || !value.to) return;
    const next = shiftPeriod(value.to, by);
    if (periodKey(next) < periodKey(first) || periodKey(next) > periodKey(latest)) return;
    onChange({ from: next, to: next });
  };
  const canStep = (by: number) => mode === "month" && !!value.to && periodKey(shiftPeriod(value.to, by)) >= periodKey(first)
    && periodKey(shiftPeriod(value.to, by)) <= periodKey(latest);
  // The arrows step a month; on a phone the GSTIN needs the room more.
  const arrow = "hidden h-9 w-7 shrink-0 items-center justify-center rounded-md text-ink-2 hover:bg-sunken hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent sm:flex";
  return (
    <div className="flex shrink-0 items-center">
      {mode === "month" && (
        <button type="button" className={arrow} onClick={() => step(-1)} disabled={!canStep(-1)} aria-label="The month before" title="The month before">
          <Icon name="chevronLeft" className="h-4 w-4" />
        </button>
      )}
      <button ref={button} type="button" className={triggerClass} onClick={() => setOpen(!open)} aria-haspopup="dialog" aria-expanded={open}
        aria-label={`Period: ${periodShort(boot, value)}. Change`}
        title={mode === "all" ? `Every period since ${periodLabel(start)}` : "Every page shows this period; a page of one month shows its last month, with the others one click away on the page"}>
        <Icon name="calendar" className="h-4 w-4 shrink-0 text-accent" />
        <span className="whitespace-nowrap font-medium tabular-nums">{periodShort(boot, value)}</span>
        {mode === "all" && <span className="hidden whitespace-nowrap text-xs text-ink-3 sm:inline">since {periodLabel(start)}</span>}
        <Icon name="chevronDown" className={`h-3.5 w-3.5 shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {mode === "month" && (
        <button type="button" className={arrow} onClick={() => step(1)} disabled={!canStep(1)} aria-label="The month after" title="The month after">
          <Icon name="chevronRight" className="h-4 w-4" />
        </button>
      )}
      {open && (
        <Popover anchor={button} onClose={() => setOpen(false)} width={360} label="Choose a period">
          <PeriodPanel first={first} start={start} latest={latest} value={value} mode={mode}
            onPick={(r) => { setOpen(false); onChange(r); }} />
        </Popover>
      )}
    </div>
  );
}

function PeriodPanel({ first, start, latest, value, mode, onPick }: {
  first: string; start: string; latest: string; value: Range; mode: Mode; onPick: (range: Range) => void;
}) {
  const [tab, setTab] = useState<Exclude<Mode, "all">>(mode === "all" ? "month" : mode);
  const months = useMemo(() => periodsBetween(first, latest).reverse(), [first, latest]);
  const years = useMemo(() => [...new Map(months.map((p) => [financialYear(p).from, financialYear(p)])).values()], [months]);
  const quarters = useMemo(() => [...new Map(months.map((p) => [quarter(p).from, quarter(p)])).values()], [months]);
  const [from, setFrom] = useState(value.from ?? start);
  const [to, setTo] = useState(value.to ?? latest);
  const cell = (active: boolean, muted = false) => `rounded-md px-2 py-1.5 text-sm tabular-nums transition-colors ${
    active ? "bg-accent font-medium text-white" : muted ? "text-ink-3 hover:bg-sunken" : "text-ink hover:bg-sunken"}`;
  const before = (p: string) => periodKey(p) < periodKey(start);
  return (
    <>
      <div className="flex gap-0.5 border-b border-line p-1.5" role="tablist" aria-label="Kind of period">
        {MODES.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key}
            className={`flex-1 whitespace-nowrap rounded-md px-1.5 py-1 text-xs font-medium transition-colors ${tab === key ? "bg-accent-soft text-accent" : "text-ink-2 hover:bg-sunken hover:text-ink"}`}
            onClick={() => setTab(key)}>
            {label}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-2">
        {tab === "month" && years.map((y) => {
          const inYear = months.filter((p) => financialYear(p).from === y.from).reverse();
          return (
            <div key={y.from} className="mb-2">
              <p className="caps px-1 pb-1">{y.label}</p>
              <div className="grid grid-cols-4 gap-1">
                {inYear.map((p) => (
                  <button key={p} type="button" className={cell(mode === "month" && value.to === p, before(p))} onClick={() => onPick({ from: p, to: p })}
                    title={before(p) ? "Before the GST start period: only what was brought in shows" : undefined}>
                    {periodLabel(p).slice(0, 3)}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
        {tab === "quarter" && (
          <div className="grid grid-cols-2 gap-1">
            {quarters.map((q) => (
              <button key={q.from} type="button" className={cell(mode === "quarter" && value.from === q.from, before(q.to))}
                onClick={() => onPick({ from: q.from, to: q.to })}>{q.label}</button>
            ))}
          </div>
        )}
        {tab === "year" && (
          <div className="grid grid-cols-2 gap-1">
            {years.map((y) => (
              <button key={y.from} type="button" className={cell(mode === "year" && value.from === y.from, before(y.to))}
                onClick={() => onPick({ from: y.from, to: y.to })}>{y.label}</button>
            ))}
          </div>
        )}
        {tab === "range" && (
          <div className="space-y-3 p-1 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <select className="field" value={from} aria-label="From"
                onChange={(e) => { setFrom(e.target.value); if (periodKey(e.target.value) > periodKey(to)) setTo(e.target.value); }}>
                {months.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
              </select>
              <span className="text-ink-3">to</span>
              <select className="field" value={to} aria-label="To"
                onChange={(e) => { setTo(e.target.value); if (periodKey(e.target.value) < periodKey(from)) setFrom(e.target.value); }}>
                {months.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
              </select>
            </div>
            <button type="button" className="btn-primary h-8 px-3 text-xs" onClick={() => onPick({ from, to })}>Show {periodLabel(from)} – {periodLabel(to)}</button>
          </div>
        )}
      </div>
      <div className="border-t border-line px-2 py-2">
        <button type="button" className={`${cell(mode === "all")} w-full text-left`} onClick={() => onPick({})} aria-pressed={mode === "all"}>
          All periods <span className={mode === "all" ? "opacity-80" : "text-ink-3"}>· since {periodLabel(start)}</span>
        </button>
        <p className="px-2 pt-1.5 text-[11px] text-ink-3">
          Every page shows this period. A page of one month (Dashboard, Compare, Reconciliations) shows its last month, and lists
          the other months to pick from.
        </p>
      </div>
    </>
  );
}
