// Filters on a list's columns, one set of pieces for every list of the GST section: DataTable, and the tables built by
// hand (Compare's documents, suppliers and reversals, branch transfers, TDS / TCS, Issues). A small control in a
// column's head opens its filter: a text column matches "contains", an amount (or a count) takes ≥ and ≤, a column
// with a few values (a status, a kind, a period) is picked from them. Nothing is open until asked. Each filter set is
// a chip with a × (the page's chip style, ClearChip) beside "n of m shown"; the list's totals add up the rows shown.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import Icon from "../components/Icon";
import { count, rupees } from "./format";
import { Popover } from "./Scope";

/** "amount": ≥ / ≤ in rupees; "count": ≥ / ≤ of a count (bills, documents), written with no ₹. A value not known
 * (null) matches neither. */
export type FilterKind = "text" | "amount" | "count" | "pick";

/** ≥ / ≤ of a number: an amount or a count. */
const numeric = (kind: FilterKind | undefined) => kind === "amount" || kind === "count";

export interface FilterField<T> {
  key: string;
  label: string;
  /** Default: a pick list when the rows hold a few values that repeat, else "contains". */
  kind?: FilterKind;
  /** What the filter tests: a number for an amount. */
  value: (row: T) => string | number | null | undefined;
  /** The words of the value as shown (a status's label, "Oct 2026"): what a pick list lists and "contains" also
   * searches. */
  text?: (row: T) => string | number | null | undefined;
}

/** One column's filter: "contains" text, ≥ min and ≤ max, or the values picked. */
export interface FieldFilter {
  text?: string;
  min?: string;
  max?: string;
  pick?: string[];
}

export interface ChipItem {
  key: string;
  label: string;
  /** What the × does: "Any status". */
  title: string;
  onClear: () => void;
}

export interface ColumnFilterTable<T> {
  fields: FilterField<T>[];
  kinds: Record<string, FilterKind>;
  filters: Record<string, FieldFilter>;
  /** Every row given, before these filters. */
  rows: T[];
  /** The rows every column filter lets through. */
  shown: T[];
  set: (key: string, filter: FieldFilter | null) => void;
  clearAll: () => void;
  /** The pick list of a column: each value, how many rows have it. */
  options: (key: string) => { value: string; count: number }[];
  /** Amount filters that are not a number. */
  invalid: Set<string>;
  chips: ChipItem[];
  active: boolean;
}

/** A column with this many values or fewer (each on more than one row) is picked from a list. */
const PICK_MAX = 12;
const COLLATOR = new Intl.Collator("en", { numeric: true });
const EMPTY = "(empty)";

/** "₹1,20,000" read as a number; NaN when it is not one, null when empty. */
export function readAmount(text: string | undefined): number | null {
  const t = (text ?? "").replace(/[₹,\s]/g, "").replace(/^≥|^≤|^>=|^<=/, "");
  return t ? Number(t) : null;
}

const wordsOf = <T,>(field: FilterField<T>, row: T) => {
  const shown = field.text?.(row);
  if (shown != null && shown !== "") return String(shown);
  const raw = field.value(row);
  return raw == null || raw === "" ? EMPTY : String(raw);
};

const isSet = (f: FieldFilter | undefined) => !!f && (!!f.text?.trim() || !!f.min?.trim() || !!f.max?.trim() || !!f.pick?.length);

function chipLabel(field: { label: string }, kind: FilterKind, f: FieldFilter) {
  if (kind === "pick") {
    const list = f.pick ?? [];
    return `${field.label}: ${list.slice(0, 2).join(", ")}${list.length > 2 ? ` +${list.length - 2}` : ""}`;
  }
  if (numeric(kind)) {
    const lo = readAmount(f.min);
    const hi = readAmount(f.max);
    const say = (n: number | null) => (kind === "count" ? count(n) : rupees(n));
    if (lo != null && hi != null) return `${field.label} ${say(lo)} – ${say(hi)}`;
    if (lo != null) return `${field.label} ≥ ${say(lo)}`;
    return `${field.label} ≤ ${say(hi)}`;
  }
  return `${field.label} contains “${(f.text ?? "").trim()}”`;
}

/** The filters of a list's columns, kept until `resetKey` changes (another tab or dataset). */
export function useColumnFilters<T>(rows: T[], fields: FilterField<T>[], resetKey?: string): ColumnFilterTable<T> {
  const [filters, setFilters] = useState<Record<string, FieldFilter>>({});
  const reset = useRef(resetKey);
  useEffect(() => {
    if (reset.current === resetKey) return;
    reset.current = resetKey;
    setFilters({});
  }, [resetKey]);

  // Each column's values once per dataset: a pick list for a column with a few that repeat.
  const values = useMemo(() => {
    const out: Record<string, Map<string, number>> = {};
    for (const field of fields) {
      if (numeric(field.kind) || field.kind === "text") continue;
      const seen = new Map<string, number>();
      for (const row of rows) {
        const w = wordsOf(field, row);
        seen.set(w, (seen.get(w) ?? 0) + 1);
        if (seen.size > PICK_MAX && !field.kind) break;
      }
      out[field.key] = seen;
    }
    return out;
  }, [rows, fields]);
  const kinds = useMemo(() => {
    const out: Record<string, FilterKind> = {};
    for (const field of fields) {
      const seen = values[field.key];
      out[field.key] = field.kind ?? (seen && seen.size > 1 && seen.size <= PICK_MAX && seen.size < rows.length ? "pick" : "text");
    }
    return out;
  }, [fields, values, rows.length]);

  const { tests, invalid } = useMemo(() => {
    const list: ((row: T) => boolean)[] = [];
    const bad = new Set<string>();
    for (const field of fields) {
      const f = filters[field.key];
      if (!isSet(f)) continue;
      const kind = kinds[field.key];
      if (numeric(kind)) {
        const lo = readAmount(f.min);
        const hi = readAmount(f.max);
        if ((lo != null && Number.isNaN(lo)) || (hi != null && Number.isNaN(hi))) {
          bad.add(field.key);
          continue;
        }
        list.push((row) => {
          const v = field.value(row);
          if (v == null || v === "") return false;
          const n = Number(v);
          return (lo == null || n >= lo - 0.005) && (hi == null || n <= hi + 0.005);
        });
      } else if (kind === "pick") {
        const picked = new Set(f.pick ?? []);
        if (picked.size) list.push((row) => picked.has(wordsOf(field, row)));
      } else {
        const needle = (f.text ?? "").trim().toLowerCase();
        list.push((row) => `${field.value(row) ?? ""} ${field.text?.(row) ?? ""}`.toLowerCase().includes(needle));
      }
    }
    return { tests: list, invalid: bad };
  }, [fields, filters, kinds]);

  const shown = useMemo(() => (tests.length ? rows.filter((row) => tests.every((t) => t(row))) : rows), [rows, tests]);
  const set = (key: string, filter: FieldFilter | null) => setFilters((all) => {
    const next = { ...all };
    if (filter && isSet(filter)) next[key] = filter;
    else delete next[key];
    return next;
  });
  const chips = fields.filter((field) => isSet(filters[field.key]) && !invalid.has(field.key)).map((field) => ({
    key: field.key, label: chipLabel(field, kinds[field.key], filters[field.key]), title: `Any ${field.label.toLowerCase()}`,
    onClear: () => set(field.key, null),
  }));
  const options = (key: string) => {
    const field = fields.find((x) => x.key === key);
    if (!field) return [];
    let seen = values[key];
    // A column named a pick list by hand, with more values than the first pass counted.
    if (!seen || seen.size > PICK_MAX) {
      seen = new Map();
      for (const row of rows) {
        const w = wordsOf(field, row);
        seen.set(w, (seen.get(w) ?? 0) + 1);
      }
    }
    return [...seen.entries()].map(([value, n]) => ({ value, count: n })).sort((a, b) => COLLATOR.compare(a.value, b.value));
  };
  return {
    fields, kinds, filters, rows, shown, set, clearAll: () => setFilters({}), options, invalid, chips, active: chips.length > 0,
  };
}

/** A filter's chip: what it is, and the × that clears it. The style of every filter chip of the section. */
export function ClearChip({ label, title, onClear }: { label: ReactNode; title?: string; onClear: () => void }) {
  return (
    <span className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-md bg-accent-soft py-0.5 pl-2 pr-0.5 text-xs font-medium text-accent">
      <span className="min-w-0 truncate">{label}</span>
      <button type="button" onClick={onClear} className="shrink-0 rounded p-0.5 hover:bg-accent/15 print:hidden" title={title ?? "Clear"}
        aria-label={`Clear the filter${title ? `: ${title}` : ""}`}>
        <Icon name="close" className="h-3 w-3" />
      </button>
    </span>
  );
}

/** The column filters in force as chips, "n of m shown" and Clear all; nothing when none is set. */
export function FilterChips<T>({ table, shown, total, className = "" }: {
  table: ColumnFilterTable<T>; shown?: number; total?: number; className?: string;
}) {
  if (!table.active) return null;
  return (
    <div className={`flex flex-wrap items-center gap-1.5 ${className}`} aria-label="Column filters">
      <span className="caps mr-0.5">Filtered</span>
      {table.chips.map((chip) => <ClearChip key={chip.key} label={chip.label} title={chip.title} onClear={chip.onClear} />)}
      {shown != null && total != null && <span className="text-xs tabular-nums text-ink-3">· {count(shown)} of {count(total)} shown</span>}
      {table.chips.length > 1 && (
        <button type="button" className="text-xs text-ink-3 underline hover:text-ink print:hidden" onClick={table.clearAll}>Clear all</button>
      )}
    </div>
  );
}

/** The filter of one column: its control (a small funnel in the column's head) and the panel it opens. */
export function ColumnFilterButton<T>({ table, field: key }: { table: ColumnFilterTable<T>; field: string }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const field = table.fields.find((f) => f.key === key);
  if (!field) return null;
  const on = isSet(table.filters[key]);
  const chip = table.chips.find((c) => c.key === key);
  return (
    <>
      <button ref={button} type="button" aria-expanded={open} aria-haspopup="dialog"
        onClick={(e) => { e.stopPropagation(); setOpen(!open); }}
        title={chip ? `${chip.label}: change or clear` : `Filter ${field.label.toLowerCase()}`}
        aria-label={chip ? `Filter on: ${chip.label}` : `Filter ${field.label}`}
        className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded normal-case transition-colors print:hidden ${
          on ? "bg-accent text-white" : table.invalid.has(key) ? "text-rose-600" : "text-ink-3/70 hover:bg-sunken hover:text-ink"}`}>
        <Icon name="filter" className="h-3 w-3" />
      </button>
      {open && (
        <Popover anchor={button} onClose={() => setOpen(false)} width={264} label={`Filter ${field.label}`}>
          <FilterPanel table={table} field={field} onDone={() => setOpen(false)} />
        </Popover>
      )}
    </>
  );
}

/** "Filter": every column of a list without a table head (a phone's cards, Issues), one picked at a time. */
export function FilterMenu<T>({ table, className = "" }: { table: ColumnFilterTable<T>; className?: string }) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const field = at ? table.fields.find((f) => f.key === at) : undefined;
  const close = () => {
    setOpen(false);
    setAt(null);
  };
  return (
    <>
      <button ref={button} type="button" className={`btn print:hidden ${className}`} aria-expanded={open} aria-haspopup="dialog"
        onClick={() => (open ? close() : setOpen(true))} title="Filter the list by a column">
        <Icon name="filter" className="h-3.5 w-3.5" /> Filter{table.chips.length ? <span className="tabular-nums text-accent">· {table.chips.length}</span> : null}
      </button>
      {open && (
        <Popover anchor={button} onClose={close} width={280} label="Filter by a column">
          {field ? <FilterPanel table={table} field={field} onDone={() => setAt(null)} back /> : (
            <ul className="min-h-0 overflow-y-auto p-1 text-sm">
              {table.fields.map((f) => {
                const chip = table.chips.find((c) => c.key === f.key);
                return (
                  <li key={f.key}>
                    <button type="button" onClick={() => setAt(f.key)}
                      className="flex w-full items-center justify-between gap-3 rounded-md px-2.5 py-1.5 text-left hover:bg-sunken">
                      <span className="min-w-0 truncate">{chip ? <span className="font-medium text-accent">{chip.label}</span> : f.label}</span>
                      <Icon name="chevronRight" className="h-3.5 w-3.5 shrink-0 text-ink-3" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </Popover>
      )}
    </>
  );
}

function FilterPanel<T>({ table, field, onDone, back = false }: { table: ColumnFilterTable<T>; field: FilterField<T>; onDone: () => void; back?: boolean }) {
  const kind = table.kinds[field.key];
  const value = table.filters[field.key] ?? {};
  const on = isSet(value);
  const set = (next: FieldFilter) => table.set(field.key, next);
  const enter = (e: KeyboardEvent) => e.key === "Enter" && onDone();
  const options = kind === "pick" ? table.options(field.key) : [];
  const picked = new Set(value.pick ?? []);
  const pick = (v: string) => {
    const next = new Set(picked);
    if (next.has(v)) next.delete(v);
    else next.add(v);
    set({ pick: [...next] });
  };
  return (
    <div className="flex min-h-0 flex-col text-sm">
      <div className="flex items-center gap-1.5 border-b border-line px-3 py-2">
        {back && (
          <button type="button" className="rounded p-0.5 text-ink-3 hover:bg-sunken hover:text-ink" onClick={onDone} aria-label="Back to the columns">
            <Icon name="chevronLeft" className="h-4 w-4" />
          </button>
        )}
        <span className="font-semibold">{field.label}</span>
        <span className="text-xs text-ink-3">{numeric(kind) ? "between" : kind === "pick" ? "is any of" : "contains"}</span>
      </div>
      <div className="min-h-0 overflow-y-auto p-3">
        {kind === "text" && (
          <input autoFocus className="field w-full" placeholder="Contains…" value={value.text ?? ""} aria-label={`${field.label} contains`}
            onChange={(e) => set({ text: e.target.value })} onKeyDown={enter} />
        )}
        {numeric(kind) && (
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="block text-xs text-ink-3">≥ at least</span>
              <input autoFocus className="field w-full tabular-nums" inputMode="decimal" placeholder={kind === "count" ? "0" : "₹0"} value={value.min ?? ""}
                aria-label={`${field.label} at least`} onChange={(e) => set({ ...value, min: e.target.value })} onKeyDown={enter} />
            </label>
            <label className="space-y-1">
              <span className="block text-xs text-ink-3">≤ at most</span>
              <input className="field w-full tabular-nums" inputMode="decimal" placeholder="any" value={value.max ?? ""}
                aria-label={`${field.label} at most`} onChange={(e) => set({ ...value, max: e.target.value })} onKeyDown={enter} />
            </label>
            {table.invalid.has(field.key) && <p className="col-span-2 text-xs text-rose-700 dark:text-rose-400">Type a number, such as 1000.</p>}
          </div>
        )}
        {kind === "pick" && (
          <ul className="-m-1 space-y-0.5" aria-label={`Values of ${field.label}`}>
            {options.map((o) => (
              <li key={o.value}>
                <label className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 hover:bg-sunken">
                  <input type="checkbox" className="h-4 w-4 rounded border-line accent-[rgb(var(--accent))]" checked={picked.has(o.value)} onChange={() => pick(o.value)} />
                  <span className={`min-w-0 flex-1 truncate ${o.value === EMPTY ? "text-ink-3" : ""}`}>{o.value}</span>
                  <span className="shrink-0 text-xs tabular-nums text-ink-3">{count(o.count)}</span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="flex items-center justify-between gap-2 border-t border-line px-3 py-2">
        <button type="button" className="text-xs text-ink-3 underline hover:text-ink disabled:no-underline disabled:opacity-50" disabled={!on}
          onClick={() => table.set(field.key, null)}>
          Clear
        </button>
        <span className="text-xs tabular-nums text-ink-3">{count(table.shown.length)} of {count(table.rows.length)}</span>
        <button type="button" className="btn h-7 px-2.5 text-xs" onClick={onDone}>Done</button>
      </div>
    </div>
  );
}

/** Totals of the rows shown, for a list of cards (a phone): "Total of 12 shown · Books ₹… · Portal ₹…"; `note` says
 * what a total leaves out. */
export function TotalsLine({ n, items, note, className = "" }: { n: number; items: [string, number | null][]; note?: ReactNode; className?: string }) {
  return (
    <p className={`flex flex-wrap gap-x-3 gap-y-0.5 border-t-2 border-line bg-sunken/40 px-4 py-2 text-xs font-semibold tabular-nums ${className}`}>
      <span>Total of {count(n)} shown</span>
      {items.map(([label, value]) => <span key={label}><span className="font-normal text-ink-3">{label} </span>{rupees(value)}</span>)}
      {note && <span className="basis-full font-normal text-amber-700 dark:text-amber-400">{note}</span>}
    </p>
  );
}

/** The sum of a column over the rows, leaving out what is not known; null when nothing is known. */
export function sumOf<T>(rows: T[], value: (row: T) => number | null | undefined) {
  let known = false;
  let total = 0;
  for (const row of rows) {
    const v = value(row);
    if (v == null || Number.isNaN(Number(v))) continue;
    known = true;
    total += Number(v);
  }
  return known ? Math.round(total * 100) / 100 : null;
}

/** A column's head with its filter control beside the label. */
export function FilterHead<T>({ table, field, children }: { table: ColumnFilterTable<T>; field: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1">
      {children}
      <ColumnFilterButton table={table} field={field} />
    </span>
  );
}
