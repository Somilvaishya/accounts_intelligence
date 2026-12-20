// The month's flow (owner 2026-12-20: "a proper flow based easy to navigate tight GST dashboard"): one month's close
// steps for every GSTIN side by side, in the order the work is done: portal data, sales, GSTR-1, purchases matched,
// IMS, ITC claims, GSTR-3B filed, tie-out, GST ledgers against the returns, reconciliation statements. Each cell is a
// state and a count, and opens the page that does that step for that GSTIN. One request (close_board, cached), no
// figure worked out in the browser.
import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import { getCloseBoard, type BoardCell, type PageLink } from "./api";
import { useGstLoad } from "./fresh";
import { STATE_LABEL, STATE_TONE, gstinPlace, periodLabel, shiftPeriod, type Tone } from "./format";
import type { GstShell } from "./GstLayout";

/** Short column heads, in flow order; a key not listed shows its server title. */
const SHORT: Record<string, string> = {
  portal: "Portal data",
  sales: "Sales docs",
  gstr1: "GSTR-1",
  matched: "Purchases matched",
  ims: "IMS",
  claims: "ITC claimed",
  others: "Other returns",
  filed: "GSTR-3B filed",
  tieout: "Tie-out",
  ledgers: "Ledgers",
  recon: "Reconciled",
  annual: "Annual",
};

const DOT: Partial<Record<Tone, string>> = {
  good: "bg-emerald-500",
  warn: "bg-amber-500",
  bad: "bg-rose-500",
  muted: "bg-ink-3/40",
};

// pages that read a quarter from quarter=1 (as Month close links them)
const PERIOD_PAGES = new Set<string>(["reversals", "jobwork", "isd", "tdstcs", "suppliers"]);

export default function FlowBoard({ shell, gstin }: { shell: GstShell; gstin: string }) {
  const [period, setPeriod] = useState<string | undefined>(undefined);
  const loaded = useGstLoad(() => getCloseBoard(period), `board|${period ?? ""}|${shell.version}`);
  const board = loaded.data;
  const shown = board ? board.gstins.filter((r) => !gstin || r.gstin === gstin) : [];
  const place = (g: string) => gstinPlace(shell.boot?.gstins.find((x) => x.gstin === g)) || g;
  const to = (l: PageLink, quarterly: boolean) =>
    shell.to(quarterly && l.params.period && PERIOD_PAGES.has(l.page) ? { ...l, params: { ...l.params, quarter: "1" } } : l);
  const columns = board ? board.columns.filter((c) => shown.some((r) => c.key in r.steps)) : [];
  const open = shown.reduce((n, r) => n + Object.values(r.steps).filter((c) => c.state !== "done" && c.state !== "na").length, 0);

  return (
    <section className="card overflow-hidden" aria-labelledby="flow-board-title">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2.5">
        <h2 id="flow-board-title" className="text-sm font-semibold">Month flow</h2>
        <div className="flex items-center gap-1">
          <button type="button" className="btn h-7 px-2" aria-label="Month before" disabled={!board}
            onClick={() => board && setPeriod(shiftPeriod(board.period, -1))}><Icon name="chevronLeft" className="h-3.5 w-3.5" /></button>
          <span className="min-w-[5.5rem] text-center text-sm font-medium tabular-nums">{board ? periodLabel(board.period) : "…"}</span>
          <button type="button" className="btn h-7 px-2" aria-label="Month after" disabled={!board}
            onClick={() => board && setPeriod(shiftPeriod(board.period, 1))}><Icon name="chevronRight" className="h-3.5 w-3.5" /></button>
        </div>
        <span className="text-xs text-ink-3">
          {board ? (open ? `${open} step${open === 1 ? "" : "s"} open` : "Every step done or not applicable") : "Loading…"}
          {" · left to right in the order the work is done; a cell opens its page"}
        </span>
      </header>
      {loaded.error && <p className="px-4 py-3 text-sm text-rose-700 dark:text-rose-300">The flow could not load: {loaded.error}</p>}
      {board && (
        <div className={`overflow-x-auto transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="text-left">
                <th scope="col" className="sticky left-0 z-10 bg-surface px-3 py-2 text-xs font-medium text-ink-3">GSTIN</th>
                {columns.map((c, i) => (
                  <th key={c.key} scope="col" className="px-2 py-2 text-xs font-medium text-ink-3" title={c.title}>
                    <span className="flex items-center gap-1 whitespace-nowrap">
                      <span className="tabular-nums opacity-60">{i + 1}</span> {SHORT[c.key] ?? c.title}
                    </span>
                    <span className="block whitespace-nowrap font-normal tabular-nums">
                      {c.totals.done ?? 0}/{Object.values(c.totals).reduce((a, b) => a + b, 0) - (c.totals.na ?? 0)} done
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.gstin} className="border-t border-line">
                  <th scope="row" className="sticky left-0 z-10 bg-surface px-3 py-2 text-left font-medium">
                    <span className="block whitespace-nowrap">{place(r.gstin)}</span>
                    <span className="block whitespace-nowrap text-xs font-normal tabular-nums text-ink-3">
                      {r.gstin}{r.period !== board.period ? ` · quarter to ${periodLabel(r.period)}` : ""}
                    </span>
                  </th>
                  {columns.map((c) => {
                    const cell = r.steps[c.key];
                    return (
                      <td key={c.key} className="px-2 py-2">
                        {cell ? <Cell cell={cell} href={cell.link ? to(cell.link, r.period !== board.period) : null} /> : <span className="text-ink-3">–</span>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Cell({ cell, href }: { cell: BoardCell; href: string | null }) {
  const tone = STATE_TONE[cell.state] ?? "muted";
  const label = STATE_LABEL[cell.state] ?? cell.state;
  const body = (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone] ?? DOT.muted}`} aria-hidden />
      <span className={cell.state === "na" ? "text-ink-3" : ""}>
        {cell.state === "done" ? "Done" : cell.state === "na" ? "n.a." : cell.count ? `${cell.count} · ${label}` : label}
      </span>
    </span>
  );
  const title = `${label}${cell.detail ? `: ${cell.detail}` : ""}`;
  return href ? (
    <Link to={href} title={title} className="rounded-md px-1.5 py-1 hover:bg-sunken focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">{body}</Link>
  ) : <span title={title} className="px-1.5 py-1">{body}</span>;
}
