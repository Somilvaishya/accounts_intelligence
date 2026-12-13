// GSTR-3B Table 4 from the claim register for a GSTIN and period: the books now, what claiming every ready bill
// would add, and the two together. These are the figures to file.
import { useEffect, useState } from "react";
import { HEADS, ROWS_4A, ROWS_4B, getTable4, type DrillRef, type Heads, type ReadyBoot, type Table4 } from "./api";
import { Figure, drillOf } from "./Breakup";
import { useGstLoad } from "./fresh";
import { HEAD_LABEL, PERIOD_TONE, periodStatusLabel, addHeads, amount, gstinPlace, periodLabel, periodsBetween, rupees, taxOf, zeroHeads } from "./format";
import type { GstShell } from "./GstLayout";
import { Badge } from "./ui";

export const LABEL_4A: Record<string, string> = {
  IMPG: "4A(1) Import of goods",
  IMPS: "4A(2) Import of services",
  ISRC: "4A(3) Reverse charge",
  ISD: "4A(4) From ISD",
  OTH: "4A(5) All other ITC",
};
export const LABEL_4B: Record<string, string> = {
  RUL: "4B(1) Rules 38, 42, 43 and 17(5)",
  OTH: "4B(2) Others",
};

type View = "books" | "ready" | "after";

export interface Line {
  key: string;
  label: string;
  heads: Heads;
  strong?: boolean;
  /** The documents behind the line, when it is one figure of the server's (not a sum made here). */
  drill?: DrillRef;
}

/** Table 4's rows for one of the three views. */
export function table4Lines(t: Table4, view: View): Line[] {
  const ready = (row: string) => (view === "books" ? zeroHeads() : t.ready[row as keyof Table4["ready"]] ?? zeroHeads());
  const books = (heads: Heads) => (view === "ready" ? zeroHeads() : heads);
  // "Books now" and "Ready bills" are the server's own figures; "After claiming" adds the two here.
  const of = (key: string) => (view === "after" ? undefined : drillOf(t.drill, view === "books" ? `books.${key}` : `ready.${key.split(".").pop()}`));
  const lines: Line[] = [
    ...ROWS_4A.map((r) => ({ key: `4A-${r}`, label: LABEL_4A[r], heads: addHeads(addHeads(zeroHeads(), books(t.books["4A"][r])), ready(r)), drill: of(`4A.${r}`) })),
    ...ROWS_4B.map((r) => ({ key: `4B-${r}`, label: LABEL_4B[r], heads: addHeads(zeroHeads(), books(t.books["4B"][r])), drill: view === "books" ? of(`4B.${r}`) : undefined })),
    { key: "reclaim", label: "Reclaimed reversals", heads: addHeads(zeroHeads(), books(t.books.reclaim)), drill: view === "books" ? of("reclaim") : undefined },
  ];
  const net = zeroHeads();
  for (const l of lines) addHeads(net, l.heads, l.key.startsWith("4B") ? -1 : 1);
  lines.push({ key: "4C", label: "4C Net ITC available", heads: net, strong: true, drill: view === "books" ? of("4C") : undefined });
  return lines;
}

/** `initial`: the period to show, such as the one a Claims link narrows to, else the last month of the period chosen in
 * the top bar. The panel's own month and GSTIN are a sub-choice: they start from the top bar's and follow it when it
 * changes. */
export default function Table4Panel({ shell, boot, initial }: { shell: GstShell; boot: ReadyBoot; initial?: string }) {
  const regular = boot.gstins.filter((g) => !g.isd);
  const [gstin, setGstin] = useState(shell.gstin || regular[0]?.gstin || "");
  const start = initial || boot.latest_period;
  const [period, setPeriod] = useState(start);
  useEffect(() => setPeriod(start), [start]);
  const [view, setView] = useState<View>("books");
  useEffect(() => {
    if (shell.gstin) setGstin(shell.gstin);
  }, [shell.gstin]);
  // No GSTIN, no call: the panel shows nothing then (below).
  const loaded = useGstLoad(() => (gstin ? getTable4(gstin, period) : new Promise<Table4>(() => {})), `${gstin}|${period}|${shell.version}`);
  const t = loaded.data;
  const readyTotal = t ? ROWS_4A.reduce((sum, r) => sum + taxOf(t.ready[r]), 0) : 0;
  const periods = periodsBetween(boot.start_period, boot.latest_period).reverse();

  if (!gstin) return null;
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="font-semibold tracking-tight">GSTR-3B Table 4 for {periodLabel(period)}</h2>
          <p className="text-xs text-ink-3">
            {!initial && period === boot.latest_period ? "No month chosen at the top: the latest month. " : ""}
            From the register: bills claimed in the period and ITC reversal journals posted in it
            {readyTotal ? <> · claiming every ready bill adds <b className="tabular-nums">{rupees(readyTotal)}</b></> : null}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!shell.gstin && regular.length > 1 && (
            <select className="field" value={gstin} onChange={(e) => setGstin(e.target.value)} aria-label="GSTIN for Table 4">
              {regular.map((g) => <option key={g.gstin} value={g.gstin}>{gstinPlace(g)} · {g.gstin}</option>)}
            </select>
          )}
          <select className="field" value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="GSTR-3B period">
            {periods.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
          </select>
          <div className="flex rounded-lg bg-sunken p-0.5 text-xs">
            {([["books", "Books now"], ["ready", "Ready bills"], ["after", "After claiming"]] as const).map(([value, label]) => (
              <button key={value} onClick={() => setView(value)} aria-pressed={view === value}
                className={`rounded-md px-2.5 py-1 transition-colors ${view === value ? "bg-surface font-medium shadow-card" : "text-ink-2 hover:text-ink"}`}>
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>
      {loaded.error && <p className="px-4 py-6 text-sm text-rose-700 dark:text-rose-400">{loaded.error}</p>}
      {!t && !loaded.error && <p className="px-4 py-6 text-sm text-ink-3">Loading…</p>}
      {t && (
        <div className={`transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {t.record && (
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-xs text-ink-2">
              Filed return: <Badge tone={PERIOD_TONE[t.record.status] ?? "muted"}>{periodStatusLabel(t.record.status)}</Badge>
              {!!t.record.locked && <Badge tone="muted">Locked</Badge>}
              {t.record.arn && <span className="text-ink-3">ARN {t.record.arn}</span>}
            </div>
          )}
          <HeadsTable lines={table4Lines(t, view)} />
        </div>
      )}
    </section>
  );
}

export function HeadsTable({ lines }: { lines: Line[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-sm">
        <thead className="bg-sunken/60">
          <tr className="caps">
            <th className="px-4 py-2 text-left font-semibold">Row</th>
            {HEADS.map((h) => <th key={h} className="px-4 py-2 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
            <th className="px-4 py-2 text-right font-semibold">Total</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {lines.map((l) => (
            <tr key={l.key} className={l.strong ? "bg-sunken/40 font-semibold" : ""}>
              <td className="px-4 py-2">{l.label}</td>
              {HEADS.map((h) => (
                <td key={h} className={`px-4 py-2 text-right tabular-nums ${l.heads[h] ? "" : "text-ink-3"}`}>
                  {l.drill && l.heads[h] ? <Figure drill={l.drill} shown={l.heads} label={`${l.label} ${HEAD_LABEL[h]}`}>{amount(l.heads[h])}</Figure> : amount(l.heads[h])}
                </td>
              ))}
              <td className="px-4 py-2 text-right font-semibold tabular-nums">
                {l.drill && taxOf(l.heads) ? <Figure drill={l.drill} shown={l.heads} label={l.label}>{amount(taxOf(l.heads))}</Figure> : amount(taxOf(l.heads))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
