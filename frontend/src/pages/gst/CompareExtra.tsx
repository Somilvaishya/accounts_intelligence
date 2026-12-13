// Two views inside Compare. By type: purchases or sales split into goods, services, capital goods, branch transfers,
// reverse charge and imports (sales: exempt, exports, SEZ), the books against the portal where it tells the type; a line
// opens its documents. Branch transfers: each pair of the company's own GSTINs, the sender's invoices against the
// receiver's bills for the month shown, and the lines that explain a difference.
import { useContext, useMemo } from "react";
import Icon from "../../components/Icon";
import { Message } from "../../Layout";
import {
  downloadExcel, getBranchTransfers, type BranchPair, type CompareByType, type CompareKind, type CompareTypeRow, type ReadyBoot, type ValueFigure,
} from "../../gst/api";
import { whenBoot } from "../../gst/actions";
import { BreakupContext, Figure, drillOf } from "../../gst/Breakup";
import { FilterChips, FilterHead, sumOf, useColumnFilters, type FilterField } from "../../gst/ColumnFilters";
import { ExportMenu } from "../../gst/Export";
import { useGstLoad } from "../../gst/fresh";
import { count, gstinPlace, humanize, periodLabel, rupees } from "../../gst/format";
import type { GstShell } from "../../gst/GstLayout";

const taxOfFig = (f: ValueFigure | null | undefined) => (f ? f.tax ?? (f.igst ?? 0) + (f.cgst ?? 0) + (f.sgst ?? 0) + (f.cess ?? 0) : null);
const gapTone = (v: number | null | undefined) => (v != null && Math.abs(v) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "");

// By type ------------------------------------------------------------------------------------------------------------
export function ByType({ shell, tab, data }: { shell: GstShell; tab: CompareKind; data: CompareByType }) {
  const open = useContext(BreakupContext);
  const rows = data.rows ?? [];
  const totals = data.totals;
  const portal = tab === "sales" ? "GSTR-1" : "GSTR-2B";
  const tax = tab === "sales" ? "tax" : "ITC";
  const fig = (label: string, f: ValueFigure | null | undefined, value: number | null | undefined, drill: Parameters<typeof drillOf>[0], field: string, tone = "") => {
    if (value == null || !f) return <span className="text-ink-3" title="Not known: the portal does not tell this type">—</span>;
    const d = drillOf(drill, field);
    return d ? <Figure drill={d} shown={f} label={label} className={tone}>{rupees(value)}</Figure> : <span className={tone}>{rupees(value)}</span>;
  };
  const openRow = (r: CompareTypeRow) => {
    const d = drillOf(r.drill, "erp");
    if (d && open) open(d, r.erp);
  };
  const excel = () => downloadExcel(`compare-${tab}-by-type${data.period ? `-${data.period}` : ""}`, [
    ["Type", "Documents", "Books taxable", `Books ${tax}`, `${portal} taxable`, `${portal} ${tax}`, "Gap"],
    ...rows.map((r) => [r.label, r.documents, r.erp?.taxable, taxOfFig(r.erp), r.portal?.taxable, taxOfFig(r.portal), r.gap]),
    ...(totals ? [["Total", null, totals.erp?.taxable, taxOfFig(totals.erp), totals.portal?.taxable, taxOfFig(totals.portal), null]] : []),
  ]);
  if (!rows.length) return <Message>Nothing to split by type for these filters.</Message>;
  return (
    <section className="card overflow-hidden" aria-label="By type">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <p className="text-xs text-ink-3">
          {periodLabel(data.period)} · the books against {portal} where it tells the type · a line opens its documents
          {!shell.gstin && (shell.boot?.gstins.length ?? 0) > 1 ? " · every GSTIN" : ""}
        </p>
        <ExportMenu name={`compare-${tab}-by-type${data.period ? `-${data.period}` : ""}`} excel={excel} json={() => data} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps text-right">
              <th className="px-4 py-2 text-left font-semibold">Type</th>
              <th className="px-3 py-2 font-semibold">Documents</th>
              <th className="px-3 py-2 font-semibold">Books taxable</th>
              <th className="px-3 py-2 font-semibold">Books {tax}</th>
              <th className="px-3 py-2 font-semibold">{portal} {tax}</th>
              <th className="px-4 py-2 font-semibold">Gap</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r) => (
              <tr key={r.key} className={`${r.documents ? "cursor-pointer hover:bg-sunken/40" : "text-ink-3"}`} onClick={() => r.documents && openRow(r)}>
                <td className="px-4 py-2.5">
                  <span className={r.documents ? "font-medium" : ""}>{r.label}</span>
                  {/* A row's note is a warning only when the row is off; "not in GSTR-2B" on a row that has no portal side is plain information. */}
                  {r.why && <span className={`block text-xs ${r.tone === "amber" || r.tone === "red" ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}`}>{humanize(r.why)}</span>}
                </td>
                <td className="px-3 py-2.5 text-right tabular-nums">{count(r.documents ?? 0)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(`${r.label}: books taxable`, r.erp, r.erp?.taxable, r.drill, "erp")}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(`${r.label}: books ${tax}`, r.erp, taxOfFig(r.erp), r.drill, "erp")}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(`${r.label}: ${portal} ${tax}`, r.portal, taxOfFig(r.portal), r.drill, "portal")}</td>
                <td className={`whitespace-nowrap px-4 py-2.5 text-right tabular-nums ${gapTone(r.gap)}`}>{r.gap == null ? <span className="text-ink-3">—</span> : rupees(r.gap)}</td>
              </tr>
            ))}
          </tbody>
          {totals && (
            <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
              <tr className="text-right tabular-nums">
                <td className="px-4 py-2 text-left">Total</td>
                <td className="px-3 py-2">{count(rows.reduce((t, r) => t + (r.documents ?? 0), 0))}</td>
                <td className="whitespace-nowrap px-3 py-2">{fig("Total: books taxable", totals.erp, totals.erp?.taxable, totals.drill, "erp")}</td>
                <td className="whitespace-nowrap px-3 py-2">{fig(`Total: books ${tax}`, totals.erp, taxOfFig(totals.erp), totals.drill, "erp")}</td>
                <td className="whitespace-nowrap px-3 py-2">{fig(`Total: ${portal} ${tax}`, totals.portal, taxOfFig(totals.portal), totals.drill, "portal")}</td>
                <td className="px-4 py-2" />
              </tr>
              {totals.portal_not_typed && (
                <tr className="text-right text-xs font-normal tabular-nums text-ink-2">
                  <td colSpan={4} className="px-4 py-1.5 text-left">of which {portal} does not say goods, services or capital goods</td>
                  <td className="whitespace-nowrap px-3 py-1.5">{fig(`${portal} not typed`, totals.portal_not_typed, taxOfFig(totals.portal_not_typed), totals.drill, "portal_not_typed")}</td>
                  <td />
                </tr>
              )}
            </tfoot>
          )}
        </table>
      </div>
    </section>
  );
}

// Branch transfers ----------------------------------------------------------------------------------------------------
export function BranchTransfersView({ shell, boot, period }: { shell: GstShell; boot: ReadyBoot; period: string }) {
  // One month: the last of the period chosen at the top, else last month (the return being prepared).
  const month = period || boot.latest_period;
  const loaded = useGstLoad(() => whenBoot(shell, () => getBranchTransfers(month, shell.gstin || undefined)), `${month}|${shell.gstin}|${shell.version}|${!!boot}`);
  const answer = loaded.data;
  const every = useMemo(() => answer?.pairs ?? [], [answer]);
  const shown = answer?.period || month;
  const place = (gstin: string) => gstinPlace(boot.gstins.find((g) => g.gstin === gstin)) || gstin;
  const fields = useMemo((): FilterField<BranchPair>[] => {
    const name = (g: string) => gstinPlace(boot.gstins.find((x) => x.gstin === g)) || g;
    return [
      { key: "pair", label: "Sender → receiver", kind: "text", value: (r) => `${name(r.sender)} → ${name(r.receiver)}`, text: (r) => `${r.sender} ${r.receiver}` },
      { key: "sent", label: "Sent", kind: "amount", value: (r) => taxOfFig(r.sent) },
      { key: "booked", label: "Booked", kind: "amount", value: (r) => taxOfFig(r.booked) },
      { key: "difference", label: "Difference", kind: "amount", value: (r) => taxOfFig(r.difference) },
    ];
  }, [boot]);
  const table = useColumnFilters(every, fields);
  const pairs = table.shown;
  const fig = (r: BranchPair, f: ValueFigure | null | undefined, field: string, tone = "") => {
    const value = taxOfFig(f);
    if (value == null || !f) return <span className="text-ink-3" title={r.why ?? "Not known"}>—</span>;
    const d = drillOf(r.drill ?? undefined, field);
    return (
      <span className="block">
        {d ? <Figure drill={d} shown={f} label={`${place(r.sender)} to ${place(r.receiver)}: ${field}`} className={tone}>{rupees(value)}</Figure> : <span className={tone}>{rupees(value)}</span>}
        <span className="block text-[11px] font-normal text-ink-3">{f.count != null ? `${count(f.count)} docs · ` : ""}value {rupees(f.value ?? null)}</span>
      </span>
    );
  };
  const off = (r: BranchPair) => r.tone !== "ok";
  const excel = () => downloadExcel(`branch-transfers-${shown}`, [
    ["Sender GSTIN", "Sender", "Receiver GSTIN", "Receiver", "Sent tax", "Sent value", "Booked tax", "Booked value", "Difference tax", "Line", "Line documents", "Line tax"],
    ...pairs.flatMap((r) => [
      [r.sender, place(r.sender), r.receiver, place(r.receiver), taxOfFig(r.sent), r.sent?.value, taxOfFig(r.booked), r.booked?.value, taxOfFig(r.difference), null, null, null],
      ...(r.lines ?? []).map((l) => [r.sender, place(r.sender), r.receiver, place(r.receiver), null, null, null, null, null, l.label, l.count, taxOfFig(l)]),
    ]),
  ]);
  return (
    <div className={`space-y-3 transition-opacity ${loaded.loading && answer ? "opacity-60" : ""}`}>
      {answer?.note && <p className="text-sm text-amber-700 dark:text-amber-400">{humanize(answer.note)}</p>}
      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !answer && <Message>Loading…</Message>}
      {answer && !every.length && <Message>No invoice between the company's own GSTINs in {periodLabel(shown)}.</Message>}
      {every.length > 0 && (
        <section className="card overflow-hidden" aria-label="Branch transfers">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
            <p className="text-xs text-ink-3">
              {periodLabel(shown)} · tax on the sender's invoices against the receiver's bills · {count(every.filter(off).length)} of{" "}
              {count(every.length)} {every.length === 1 ? "pair" : "pairs"} differ · open a figure for its documents
            </p>
            <ExportMenu name={`branch-transfers-${shown}`} excel={excel} json={() => (table.active ? { ...answer, pairs } : answer)}
              filters={table.chips.map((c) => c.label)} />
          </div>
          <FilterChips table={table} shown={pairs.length} total={every.length} className="border-b border-line px-4 py-2" />
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead className="bg-sunken/60">
                <tr className="caps text-right">
                  <th className="px-4 py-2 text-left font-semibold">
                    <FilterHead table={table} field="pair">Sender → receiver</FilterHead>
                  </th>
                  <th className="px-3 py-2 font-semibold"><FilterHead table={table} field="sent">Sent</FilterHead></th>
                  <th className="px-3 py-2 font-semibold"><FilterHead table={table} field="booked">Booked</FilterHead></th>
                  <th className="px-4 py-2 font-semibold"><FilterHead table={table} field="difference">Difference</FilterHead></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {pairs.map((r) => (
                  <tr key={`${r.sender}|${r.receiver}`} className="align-top">
                    <td className="px-4 py-2.5">
                      <span className="flex flex-wrap items-center gap-1.5 font-medium">
                        {place(r.sender)} <Icon name="arrowRight" className="h-3.5 w-3.5 text-ink-3" /> {place(r.receiver)}
                      </span>
                      <span className="block text-[11px] tabular-nums text-ink-3">{r.sender} → {r.receiver}</span>
                      {r.why && <span className={`block text-xs ${off(r) ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}`}>{humanize(r.why)}</span>}
                      {!!r.lines?.length && (
                        <ul className="mt-1.5 space-y-0.5 text-xs">
                          {r.lines.map((l) => (
                            <li key={l.key} className="flex items-baseline justify-between gap-3 text-ink-2">
                              <span className="min-w-0">{humanize(l.label)}{l.count ? <span className="text-ink-3"> · {count(l.count)}</span> : null}</span>
                              <span className="shrink-0 tabular-nums">
                                {l.drill ? <Figure drill={l.drill} shown={l} label={`${place(r.sender)} to ${place(r.receiver)}: ${l.label}`}>{rupees(taxOfFig(l))}</Figure> : rupees(taxOfFig(l))}
                              </span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(r, r.sent, "sent")}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(r, r.booked, "booked")}</td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">
                      {fig(r, r.difference, "difference", off(r) ? "font-semibold text-rose-700 dark:text-rose-400" : "text-emerald-700 dark:text-emerald-400")}
                    </td>
                  </tr>
                ))}
                {!pairs.length && (
                  <tr><td colSpan={4} className="px-4 py-6 text-sm text-ink-3">No pair matches the column filters.</td></tr>
                )}
              </tbody>
              {pairs.length > 0 && (
                <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                  <tr className="text-right tabular-nums">
                    <td className="px-4 py-2.5 text-left">Total of {count(pairs.length)} shown</td>
                    <KnownTotal pairs={pairs} side="sent" />
                    <KnownTotal pairs={pairs} side="booked" />
                    <KnownTotal pairs={pairs} side="difference" last />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

/** A column's total over the pairs shown; the pairs whose figure is not known (the receiver's bills not read, say) are
 * left out, and said so, never added as nil. */
function KnownTotal({ pairs, side, last = false }: { pairs: BranchPair[]; side: "sent" | "booked" | "difference"; last?: boolean }) {
  const unknown = pairs.filter((r) => taxOfFig(r[side]) == null).length;
  return (
    <td className={`whitespace-nowrap py-2.5 ${last ? "px-4" : "px-3"}`}>
      {unknown === pairs.length ? <span className="text-ink-3">—</span> : rupees(sumOf(pairs, (r) => taxOfFig(r[side])))}
      {unknown > 0 && <div className="text-[11px] font-normal text-amber-700 dark:text-amber-400">{count(unknown)} not known, left out</div>}
    </td>
  );
}
