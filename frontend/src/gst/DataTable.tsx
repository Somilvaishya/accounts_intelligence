// A table with a search box, a filter under every column, sorting, totals of the filtered rows, "showing x of y"
// and a CSV of the filtered rows. Text filters match "contains"; amount filters take >, <, ≥, ≤, = or a..b.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import Icon from "../components/Icon";
import { downloadCsv } from "../Layout";
import { amount, count } from "./format";

export interface Column<T> {
  key: string;
  label: string;
  /** What the column filters, sorts and exports on. */
  value: (row: T) => string | number | null | undefined;
  render?: (row: T) => ReactNode;
  /** A number: right-aligned, an amount filter, and a total under the column. */
  amount?: boolean;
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
  resetKey, minWidth = "1100px",
}: Props<T>) {
  const [text, setText] = useState("");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<{ key: string; desc: boolean } | null>(null);
  const [limit, setLimit] = useState(PAGE);

  useEffect(() => {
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
  const exportCsv = () => {
    const kept = columns.filter((c) => c.csv !== false);
    downloadCsv(csvName, [
      kept.map((c) => c.label),
      ...shown.map((row) => kept.map((c) => (typeof c.csv === "function" ? c.csv(row) : c.value(row)))),
    ]);
  };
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
          <button className="btn" disabled={!shown.length} onClick={exportCsv}>
            <Icon name="download" /> CSV
          </button>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-sm" style={{ minWidth }}>
          <thead className="bg-sunken/60 text-left">
            <tr className="caps">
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
            {shown.slice(0, limit).map((row) => (
              <tr key={rowKey(row)} onClick={onRowClick ? () => onRowClick(row) : undefined}
                className={`align-top ${onRowClick ? "cursor-pointer" : ""} hover:bg-sunken/40 ${rowClass?.(row) ?? ""}`}>
                {visible.map((c) => (
                  <td key={c.key} className={`px-3 py-2.5 ${c.amount ? "whitespace-nowrap text-right tabular-nums" : ""} ${c.className ?? ""}`}>
                    {c.render ? c.render(row) : c.amount ? <Amount value={Number(c.value(row) ?? 0)} /> : (c.value(row) ?? "—")}
                  </td>
                ))}
                {actions && (
                  <td className="whitespace-nowrap px-3 py-2 text-right" onClick={(e) => e.stopPropagation()}>{actions(row)}</td>
                )}
              </tr>
            ))}
            {!shown.length && (
              <tr>
                <td colSpan={visible.length + (actions ? 1 : 0)} className="px-4 py-10 text-center text-sm text-ink-3">
                  {rows.length ? "Nothing matches these filters." : empty ?? "Nothing here."}
                </td>
              </tr>
            )}
          </tbody>
          {shown.length > 0 && (
            <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
              <tr>
                {visible.map((c, i) => (
                  <td key={c.key} className={`px-3 py-2.5 ${c.amount ? "whitespace-nowrap text-right tabular-nums" : ""}`}>
                    {c.amount ? amount(totals[c.key]) : i === 0 ? `Total · ${count(shown.length)}` : ""}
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
          <span className="text-ink-3">{count(limit)} of {count(shown.length)} rows on screen; totals and CSV count all of them.</span>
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
