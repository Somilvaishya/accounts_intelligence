// Drill-down: a figure that sums documents opens them. `Figure` shows a number, as a button when the server's
// `drill` names it; the click opens the breakup drawer: the documents behind the figure (each opens in Desk), their
// total, the lines that reconcile it to the figure (opening carried, journal entries, a filed figure with no
// document list…), and a CSV of every document from the server.
import { createContext, useContext, useEffect, useMemo, useRef, type ReactNode } from "react";
import Icon from "../components/Icon";
import { date } from "../format";
import {
  HEADS, breakupCsvUrl, getBreakup, type Breakup, type BreakupHeads, type BreakupRow, type Drill, type DrillRef,
} from "./api";
import DataTable, { Amount, type Column } from "./DataTable";
import { HEAD_LABEL, amount, count, deskUrl, humanize, periodLabel, rupees, taxOf } from "./format";
import { clock, useGstLoad } from "./fresh";
import { Badge, useFocusTrap } from "./ui";

/** Opens the breakup drawer; null outside the GST section (figures stay plain). */
export const BreakupContext = createContext<((drill: DrillRef) => void) | null>(null);

/** The drill entry of `field`, when the server sent one that names a figure (its GSTIN is empty for the company as a
 * whole, its period empty for a figure of no one period). */
export function drillOf(drill: Drill | null | undefined, field: string): DrillRef | undefined {
  const d = drill?.[field];
  return d && d.figure ? d : undefined;
}

/** A number that opens the documents behind it when `drill` is given; plain text otherwise. `label` says what the
 * figure is, for the button's accessible name. */
export function Figure({ drill, label, children, className = "" }: {
  drill?: DrillRef | null; label: string; children: ReactNode; className?: string;
}) {
  const open = useContext(BreakupContext);
  if (!drill || !open) return <span className={className}>{children}</span>;
  return (
    <button type="button" onClick={(e) => { e.stopPropagation(); open(drill); }} title={`${label}: open the documents behind it`}
      aria-label={`${label}: open the documents behind it`}
      className={`rounded-sm tabular-nums underline decoration-ink-3/50 decoration-dotted underline-offset-[3px] transition-colors hover:text-accent hover:decoration-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent ${className}`}>
      {children}
    </button>
  );
}

const SOURCE: Record<string, [string, string]> = {
  books: ["From the books", "Posted documents in the books"],
  filed: ["From the filed return", "What was filed on the portal"],
  register: ["From the claim register", "Bills as the ITC claim register has them"],
  portal: ["From the portal", "Documents downloaded from the portal (GSTR-2B, IMS, GSTR-2A)"],
};

const headsText = (h: Partial<BreakupHeads> | null | undefined) =>
  HEADS.filter((k) => h?.[k]).map((k) => `${HEAD_LABEL[k]} ${amount(h![k])}`).join(" · ") || "nil";

/** The documents behind one figure, in a drawer from the right. */
export function BreakupDrawer({ drill, onClose }: { drill: DrillRef; onClose: () => void }) {
  const loaded = useGstLoad(() => getBreakup(drill), JSON.stringify(drill), { track: false });
  const panel = useRef<HTMLElement>(null);
  useFocusTrap(panel);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const data = loaded.data;
  const meta = loaded.metas[0];
  const [source, sourceHelp] = SOURCE[data?.source ?? ""] ?? [data?.source ?? "", ""];

  return (
    <div className="fixed inset-0 z-[55]" role="dialog" aria-modal="true" aria-label={data?.title ?? "Documents behind the figure"}>
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-[2px]" onClick={onClose} />
      <aside ref={panel} tabIndex={-1} className="absolute inset-y-0 right-0 flex w-full max-w-4xl flex-col border-l border-line bg-surface shadow-pop outline-none">
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            <div className="caps">Documents behind</div>
            <h2 className="text-lg font-semibold tracking-tight">{data ? humanize(data.title) : "Loading…"}</h2>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-3">
              <span className="tabular-nums">{drill.gstin || "Every GSTIN"}</span>
              {drill.period && <span>· {periodLabel(drill.period)}</span>}
              {drill.head && <span>· {HEAD_LABEL[drill.head as keyof typeof HEAD_LABEL] ?? drill.head}</span>}
              {source && <Badge tone="muted" title={sourceHelp}>{source}</Badge>}
              {meta && (
                <span title={`Worked out by the server at ${meta.as_of}`}>
                  · worked out {clock(meta.as_of)}{meta.new_since > 0 ? ` · ${count(meta.new_since)} changed since` : ""}
                </span>
              )}
              {data && !loaded.loading && (
                <button type="button" className="inline-flex items-center gap-1 font-medium text-accent hover:underline" onClick={() => loaded.reload("refresh")}>
                  <Icon name="refresh" className="h-3 w-3" /> Refresh
                </button>
              )}
            </div>
          </div>
          <button className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>

        <div className={`min-h-0 flex-1 space-y-4 overflow-y-auto py-4 text-sm transition-opacity ${loaded.loading && data ? "opacity-60" : ""}`}>
          {loaded.error && <p className="px-4 text-rose-700 dark:text-rose-400" role="alert">{humanize(loaded.error)}</p>}
          {!data && !loaded.error && <p className="px-4 text-ink-3">Finding the documents…</p>}
          {data && <Body data={data} drill={drill} />}
        </div>
      </aside>
    </div>
  );
}

function Body({ data, drill }: { data: Breakup; drill: DrillRef }) {
  const columns = useMemo(() => breakupColumns(data.rows), [data.rows]);
  return (
    <>
      <div className="px-4">
        <Reconcile data={data} />
      </div>
      {data.truncated && (
        <p className="mx-4 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          The first {count(data.rows.length)} of {count(data.count)} documents are listed here; their total and the lines
          above cover every one. The CSV has all {count(data.count)}.
        </p>
      )}
      <section className="mx-4 overflow-hidden rounded-xl border border-line">
        <DataTable
          rows={data.rows}
          columns={columns}
          rowKey={(r) => `${r.doctype}|${r.name}`}
          search={(r) => [r.name, r.document_no, r.party, r.party_gstin, r.doctype, r.note].join(" ")}
          searchPlaceholder="Document, party, GSTIN"
          csvName="breakup.csv"
          csvHref={breakupCsvUrl(drill)}
          empty="No document is behind this figure: the lines above account for all of it."
          minWidth="880px"
        />
      </section>
    </>
  );
}

function breakupColumns(rows: BreakupRow[]): Column<BreakupRow>[] {
  const taxable = rows.some((r) => r.taxable);
  const notes = rows.some((r) => r.note);
  return [
    {
      key: "doc", label: "Document", value: (r) => `${r.name} ${r.document_no ?? ""} ${r.doctype}`, csv: (r) => r.name, className: "min-w-[10rem]",
      render: (r) => (
        <>
          <a href={deskUrl(r.doctype, r.name)} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
            className="inline-flex items-center gap-1 whitespace-nowrap font-medium text-accent hover:underline" title={`Open ${r.doctype} ${r.name} in Desk`}>
            {r.name}<Icon name="external" className="h-3 w-3" />
          </a>
          <div className="text-xs text-ink-3">{r.doctype}{r.document_no && r.document_no !== r.name ? ` · ${r.document_no}` : ""}</div>
        </>
      ),
    },
    { key: "date", label: "Date", value: (r) => r.date, className: "whitespace-nowrap", render: (r) => date(r.date) },
    {
      key: "party", label: "Party", value: (r) => `${r.party ?? ""} ${r.party_gstin ?? ""}`,
      render: (r) => (
        <>
          <div className="max-w-[14rem] truncate" title={r.party ?? ""}>{r.party || "—"}</div>
          {r.party_gstin && <div className="text-xs tabular-nums text-ink-3">{r.party_gstin}</div>}
        </>
      ),
    },
    ...(taxable ? [{ key: "taxable", label: "Taxable", amount: true, value: (r: BreakupRow) => r.taxable }] : []),
    ...HEADS.map((h): Column<BreakupRow> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
    { key: "tax", label: "Tax", amount: true, value: (r) => taxOf(r), render: (r) => <b><Amount value={taxOf(r)} /></b> },
    ...(notes ? [{ key: "note", label: "Note", value: (r: BreakupRow) => r.note, render: (r: BreakupRow) => <span className="text-xs text-ink-2">{humanize(r.note) || "—"}</span> }] : []),
  ];
}

/** The documents' total, each reconcile line, and the figure shown: they add up on every key of the figure, or the
 * drawer says by how much not. Taxable value is a column only when the figure has one (such as 3.1(c), nil-rated and
 * exempt supplies): a figure of tax alone has none, though its documents show theirs. */
function Reconcile({ data }: { data: Breakup }) {
  const lines: { label: string; heads: BreakupHeads }[] = [
    { label: `${count(data.count)} ${data.count === 1 ? "document" : "documents"}`, heads: data.rows_total },
    ...(data.reconcile ?? []).map((r) => ({ label: humanize(r.label), heads: r.heads })),
  ];
  const cols = (["taxable", ...HEADS] as (keyof BreakupHeads)[]).filter((c) => data.total?.[c] != null);
  // A count (such as ITC-04 movements, a supplier's bills): the documents are the figure.
  if (!cols.length) {
    return (
      <p className="rounded-xl border border-line px-3 py-2 text-sm text-ink-2">
        <Icon name="check" className="mr-1 inline h-3.5 w-3.5 text-emerald-600" />
        {count(data.count)} {data.count === 1 ? "document" : "documents"}: the figure counts them.
      </p>
    );
  }
  const label = (c: keyof BreakupHeads) => (c === "taxable" ? "Taxable" : HEAD_LABEL[c as keyof typeof HEAD_LABEL]);
  // Tax is a column when the figure has tax heads; the table is only as wide as its columns (a phone scrolls it).
  const withTax = cols.some((c) => c !== "taxable");
  const width = 150 + (cols.length + (withTax ? 1 : 0)) * 105;
  const gap = cols.reduce((t, c) => t + Math.abs((data.total?.[c] ?? 0) - lines.reduce((s, l) => s + (l.heads?.[c] ?? 0), 0)), 0);
  const adds = gap < 0.05;
  return (
    <section className="card overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-sm" style={{ minWidth: `${width}px` }}>
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-3 py-2 text-left font-semibold" />
              {cols.map((c) => <th key={c} className="px-3 py-2 text-right font-semibold">{label(c)}</th>)}
              {withTax && <th className="px-3 py-2 text-right font-semibold">Tax</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {lines.map((l, i) => (
              <tr key={`${l.label}|${i}`}>
                <td className="px-3 py-1.5 text-ink-2">{i > 0 && <span className="mr-1 text-ink-3">+</span>}{l.label}</td>
                {cols.map((c) => <td key={c} className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums"><Amount value={l.heads?.[c]} /></td>)}
                {withTax && <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums">{amount(taxOf(l.heads))}</td>}
              </tr>
            ))}
          </tbody>
          <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
            <tr>
              <td className="px-3 py-2">= Figure shown</td>
              {cols.map((c) => <td key={c} className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{amount(data.total?.[c])}</td>)}
              {withTax && <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{amount(taxOf(data.total))}</td>}
            </tr>
          </tfoot>
        </table>
      </div>
      <p className={`border-t border-line px-3 py-2 text-xs ${adds ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400"}`}>
        {adds ? <><Icon name="check" className="mr-1 inline h-3.5 w-3.5" />The documents and the lines above add up to the figure.</>
          : <>The documents and the lines above are {rupees(gap)} away from the figure ({headsText(data.total)}).</>}
      </p>
    </section>
  );
}
