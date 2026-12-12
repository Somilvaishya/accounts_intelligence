// A table with a search box, a filter under every column, sorting, totals of the filtered rows, "showing x of y"
// and an Excel file (.xlsx, gst/excel.py) of the filtered rows. Text filters match "contains"; amount filters take >, <, ≥, ≤, = or a..b.
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../components/Icon";
import { downloadExcel } from "./api";
import { amount, count } from "./format";

export interface Column<T> {
  key: string;
  label: string;
  /** What the column filters, sorts and exports on. */
  value: (row: T) => string | number | null | undefined;
  render?: (row: T) => ReactNode;
  /** A number: right-aligned, an amount filter, and a total under the column. */
  amount?: boolean;
  /** The total under an amount column, when not the rupee sum of its values: a count, a quantity, or a sum that
   * leaves out what is not known. */
  total?: (rows: T[]) => ReactNode;
  /** What the CSV gets, when not the value; false leaves the column out. */
  csv?: false | ((row: T) => string | number | null | undefined);
  /** Width or other classes for the cells. */
  className?: string;
  /** In the CSV only, not on screen. */
  hidden?: boolean;
}

interface Props<T> {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  /** Text the search box looks in. */
  search: (row: T) => string;
  searchPlaceholder?: string;
  csvName: string;
  onRowClick?: (row: T) => void;
  rowClass?: (row: T) => string;
  /** The last column: buttons for the row. Not exported. */
  actions?: (row: T) => ReactNode;
  /** More controls in the toolbar, before the CSV button. */
  toolbar?: ReactNode;
  empty?: string;
  /** Clears the filters when it changes (another tab, another dataset). */
  resetKey?: string;
  minWidth?: string;
  /** Tick boxes in the first column: the keys ticked, and what a tick changes. The header box ticks every row the
   * filters let through. */
  selection?: { selected: Set<string>; onChange: (next: Set<string>) => void };
  /** A line under the row, across every column, such as why an action on it was refused. */
  rowNote?: (row: T) => ReactNode;
  /** The CSV comes from the server (every row, also those not listed): a link instead of the rows on screen. */
  csvHref?: string;
  /** The server CSV link's text and title, such as "CSV · all 2,431 rows". */
  csvLabel?: string;
  csvTitle?: string;
  /** The search text lives in the address under this name, so a link or a reload keeps it. */
  searchParam?: string;
}

const PAGE = 100;

/** One collator for every sort: "PI-2" before "PI-10". Building one per comparison is slow on thousands of rows. */
const COLLATOR = new Intl.Collator("en", { numeric: true });

type Test = (value: number) => boolean;

/** ">1000", "≤ 5", "=0", "100..500", or a number for "equals". null when empty; "invalid" when it cannot be read. */
export function amountTest(text: string): Test | null | "invalid" {
  const t = text.replace(/[₹,\s]/g, "").replace("≥", ">=").replace("≤", "<=");
  if (!t) return null;
  const between = t.match(/^(-?\d*\.?\d+)\.\.(-?\d*\.?\d+)$/);
  if (between) {
    const [lo, hi] = [Number(between[1]), Number(between[2])].sort((a, b) => a - b);
    return (v) => v >= lo - 0.005 && v <= hi + 0.005;
  }
  const compare = t.match(/^(>=|<=|>|<|=)?(-?\d*\.?\d+)$/);
  if (!compare) return "invalid";
  const n = Number(compare[2]);
  switch (compare[1]) {
    case ">=": return (v) => v >= n - 0.005;
    case "<=": return (v) => v <= n + 0.005;
    case ">": return (v) => v > n + 0.005;
    case "<": return (v) => v < n - 0.005;
    default: return (v) => Math.abs(v - n) < 0.005;
  }
}

export default function DataTable<T>({
  rows, columns, rowKey, search, searchPlaceholder = "Search", csvName, onRowClick, rowClass, actions, toolbar, empty,
  resetKey, minWidth = "1100px", selection, rowNote, csvHref, csvLabel, csvTitle, searchParam,
}: Props<T>) {
  const [params, setParams] = useSearchParams();
  const [own, setOwn] = useState("");
  const text = searchParam ? params.get(searchParam) ?? "" : own;
  const setText = (value: string) => {
    if (!searchParam) return setOwn(value);
    setParams((p) => {
      const next = new URLSearchParams(p);
      if (value) next.set(searchParam, value);
      else next.delete(searchParam);
      return next;
    }, { replace: true });
  };
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<{ key: string; desc: boolean } | null>(null);
  const [limit, setLimit] = useState(PAGE);

  // Another tab or dataset starts with no filter; the first render keeps the search the address came with.
  const reset = useRef(resetKey);
  useEffect(() => {
    if (reset.current === resetKey) return;
    reset.current = resetKey;
    setText("");
    setFilters({});
    setSort(null);
  }, [resetKey]);
  useEffect(() => setLimit(PAGE), [rows, text, filters, sort]);

  const tests = useMemo(() => {
    const result: { column: Column<T>; test: Test | ((value: string) => boolean) }[] = [];
    const invalid = new Set<string>();
    for (const column of columns) {
      const value = filters[column.key]?.trim();
      if (!value) continue;
      if (column.amount) {
        const test = amountTest(value);
        if (test === "invalid") invalid.add(column.key);
        else if (test) result.push({ column, test });
      } else {
        const needle = value.toLowerCase();
        result.push({ column, test: (v: string) => v.toLowerCase().includes(needle) });
      }
    }
    return { result, invalid };
  }, [columns, filters]);

  const shown = useMemo(() => {
    const needle = text.trim().toLowerCase();
    const list = rows.filter((row) => {
      if (needle && !search(row).toLowerCase().includes(needle)) return false;
      return tests.result.every(({ column, test }) => {
        const value = column.value(row);
        return column.amount ? (test as Test)(Number(value ?? 0)) : (test as (v: string) => boolean)(String(value ?? ""));
      });
    });
    if (!sort) return list;
    const column = columns.find((c) => c.key === sort.key);
    if (!column) return list;
    const sign = sort.desc ? -1 : 1;
    return [...list].sort((a, b) => {
      const x = column.value(a);
      const y = column.value(b);
      if (column.amount) return sign * (Number(x ?? 0) - Number(y ?? 0));
      return sign * COLLATOR.compare(String(x ?? ""), String(y ?? ""));
    });
  }, [rows, text, tests, sort, columns, search]);

  const totals = useMemo(() => {
    const result: Record<string, number> = {};
    for (const column of columns) {
      if (column.amount) result[column.key] = Math.round(shown.reduce((t, row) => t + Number(column.value(row) ?? 0), 0) * 100) / 100;
    }
    return result;
  }, [shown, columns]);

  const visible = columns.filter((c) => !c.hidden);
  const filtered = !!text.trim() || Object.values(filters).some((v) => v.trim());
  const [exportError, setExportError] = useState("");
  const exportExcel = () => {
    const kept = columns.filter((c) => c.csv !== false);
    setExportError("");
    downloadExcel(csvName, [
      kept.map((c) => c.label),
      ...shown.map((row) => kept.map((c) => (typeof c.csv === "function" ? c.csv(row) : c.value(row)))),
    ]).catch((e: Error) => setExportError(e.message));
  };
  const shownKeys = useMemo(() => shown.map(rowKey), [shown, rowKey]);
  const tickedShown = selection ? shownKeys.filter((k) => selection.selected.has(k)).length : 0;
  const tickAll = () => {
    if (!selection) return;
    const next = new Set(selection.selected);
    if (tickedShown === shownKeys.length) for (const k of shownKeys) next.delete(k);
    else for (const k of shownKeys) next.add(k);
    selection.onChange(next);
  };
  const tick = (key: string) => {
    if (!selection) return;
    const next = new Set(selection.selected);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    selection.onChange(next);
  };
  const span = visible.length + (actions ? 1 : 0) + (selection ? 1 : 0);
  const toggleSort = (key: string) =>
    setSort((s) => (s?.key !== key ? { key, desc: false } : s.desc ? null : { key, desc: true }));

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
        <div className="relative min-w-0 basis-full sm:max-w-xs sm:flex-1 sm:basis-auto">
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-3" />
          <input className="field w-full pl-8" placeholder={searchPlaceholder} value={text} onChange={(e) => setText(e.target.value)}
            aria-label="Search" />
        </div>
        <span className="text-sm tabular-nums text-ink-3">Showing {count(shown.length)} of {count(rows.length)}</span>
        {filtered && (
          <button className="text-xs text-ink-3 underline hover:text-ink" onClick={() => { setText(""); setFilters({}); }}>
            Clear filters
          </button>
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {toolbar}
          {csvHref ? (
            <a className="btn" href={csvHref} download title={csvTitle ?? "Every row, as CSV, whatever the search"}>
              <Icon name="download" /> {csvLabel ?? "CSV · every row"}
            </a>
          ) : (
            <button className="btn" disabled={!shown.length} onClick={exportExcel} title={exportError || "The rows shown, as an Excel file"}>
              <Icon name="download" /> Excel
            </button>
          )}
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-sm" style={{ minWidth }}>
          <thead className="bg-sunken/60 text-left">
            <tr className="caps">
              {selection && (
                <th className="w-8 px-3 py-2">
                  <Tick checked={!!shownKeys.length && tickedShown === shownKeys.length} mixed={tickedShown > 0 && tickedShown < shownKeys.length}
                    disabled={!shownKeys.length} onChange={tickAll} label="Tick every row shown" />
                </th>
              )}
              {visible.map((c) => (
                <th key={c.key} className={`px-3 py-2 font-semibold ${c.amount ? "text-right" : ""} ${c.className ?? ""}`}
                  aria-sort={sort?.key === c.key ? (sort.desc ? "descending" : "ascending") : "none"}>
                  <button className={`inline-flex items-center gap-1 uppercase hover:text-ink ${c.amount ? "flex-row-reverse" : ""}`}
                    onClick={() => toggleSort(c.key)} title="Sort">
                    {c.label}
                    {sort?.key === c.key && <span aria-hidden="true">{sort.desc ? "▼" : "▲"}</span>}
                  </button>
                </th>
              ))}
              {actions && <th className="px-3 py-2 text-right font-semibold">Actions</th>}
            </tr>
            <tr>
              {selection && <th />}
              {visible.map((c) => (
                <th key={c.key} className="px-2 pb-2 font-normal">
                  <input
                    className={`field h-7 w-full min-w-[4.5rem] px-2 text-xs ${c.amount ? "text-right" : ""} ${tests.invalid.has(c.key) ? "border-rose-400 dark:border-rose-500" : ""}`}
                    value={filters[c.key] ?? ""}
                    placeholder={c.amount ? ">, <, ≥, a..b" : "contains"}
                    title={c.amount ? "Amount: >1000, <500, ≥100, ≤100, =0, or 100..500" : "Rows whose text contains this"}
                    aria-label={`Filter ${c.label}`}
                    onChange={(e) => setFilters((f) => ({ ...f, [c.key]: e.target.value }))}
                  />
                </th>
              ))}
              {actions && <th />}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {shown.slice(0, limit).map((row) => {
              const key = rowKey(row);
              const note = rowNote?.(row);
              return (
              <Fragment key={key}>
              <tr onClick={onRowClick ? () => onRowClick(row) : undefined}
                className={`align-top ${onRowClick ? "cursor-pointer" : ""} hover:bg-sunken/40 ${selection?.selected.has(key) ? "bg-accent-soft/40" : ""} ${rowClass?.(row) ?? ""}`}>
                {selection && (
                  <td className="px-3 py-2.5" onClick={(e) => e.stopPropagation()}>
                    <Tick checked={selection.selected.has(key)} onChange={() => tick(key)} label="Tick this row" />
                  </td>
                )}
                {visible.map((c) => (
                  <td key={c.key} className={`px-3 py-2.5 ${c.amount ? "whitespace-nowrap text-right tabular-nums" : ""} ${c.className ?? ""}`}>
                    {c.render ? c.render(row) : c.amount ? <Amount value={Number(c.value(row) ?? 0)} /> : (c.value(row) ?? "—")}
                  </td>
                ))}
                {actions && (
                  <td className="whitespace-nowrap px-3 py-2 text-right" onClick={(e) => e.stopPropagation()}>{actions(row)}</td>
                )}
              </tr>
              {note && (
                <tr className="!border-t-0">
                  <td colSpan={span} className="px-3 pb-2.5 pt-0">{note}</td>
                </tr>
              )}
              </Fragment>
              );
            })}
            {!shown.length && (
              <tr>
                <td colSpan={span} className="px-4 py-10 text-sm text-ink-3">
                  {/* On a phone the table is wider than the screen: the message stays in view at the left. */}
                  <div className="sticky left-4 max-w-[calc(100vw-5rem)] sm:static sm:max-w-none sm:text-center">
                    {rows.length ? "Nothing matches these filters." : empty ?? "Nothing here."}
                  </div>
                </td>
              </tr>
            )}
          </tbody>
          {shown.length > 0 && (
            <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
              <tr>
                {selection && <td />}
                {visible.map((c, i) => (
                  <td key={c.key} className={`px-3 py-2.5 ${c.amount ? "whitespace-nowrap text-right tabular-nums" : ""}`}>
                    {c.amount ? (c.total ? c.total(shown) : amount(totals[c.key])) : i === 0 ? `Total · ${count(shown.length)}` : ""}
                  </td>
                ))}
                {actions && <td />}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      {shown.length > limit && (
        <div className="flex flex-wrap items-center justify-center gap-3 border-t border-line px-4 py-3 text-sm">
          <span className="text-ink-3">
            {count(limit)} of {count(shown.length)} rows on screen; {csvHref ? "the totals count all of them, and the CSV has every row." : "totals and CSV count all of them."}
          </span>
          <button className="btn" onClick={() => setLimit((l) => l + PAGE * 5)}>Show {count(Math.min(PAGE * 5, shown.length - limit))} more</button>
          <button className="btn" onClick={() => setLimit(shown.length)}>Show all</button>
        </div>
      )}
    </div>
  );
}

export function Amount({ value }: { value: number | null | undefined }) {
  return <span className={value ? "" : "text-ink-3"}>{amount(value)}</span>;
}

/** A tick box; `mixed` shows some, not all, ticked. */
function Tick({ checked, mixed = false, disabled, onChange, label }: {
  checked: boolean; mixed?: boolean; disabled?: boolean; onChange: () => void; label: string;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = mixed;
  }, [mixed]);
  return (
    <input ref={ref} type="checkbox" className="h-4 w-4 cursor-pointer rounded border-line accent-[rgb(var(--accent))]" checked={checked}
      disabled={disabled} onChange={onChange} aria-label={label} />
  );
}
