// TDS / TCS credits: tax deducted by a government buyer (TDS, GSTR-7) or collected by an e-commerce operator (TCS,
// GSTR-8) that the portal credits to the company, against what the books record as receivable, per GSTIN, month and
// kind. A TCS row opens to its operators: Table 14(a) of GSTR-1 (books and filed) against what the operator reported
// in GSTR-8, and its TCS credit. GSTIN and period are the top bar's; a figure that is not known reads "not known",
// never zero.
import { Fragment, useMemo, useState, type ReactNode } from "react";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { HEADS, downloadExcel, getTdsTcs, type DrillRef, type Heads, type TdsTcsOperator, type TdsTcsRow } from "../../gst/api";
import { Figure, drillOf } from "../../gst/Breakup";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { FilterChips, FilterHead, sumOf, useColumnFilters, type FilterField } from "../../gst/ColumnFilters";
import { ExportMenu } from "../../gst/Export";
import { useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, amount, byPeriod, count, gstinPlace, humanize, periodLabel, settingsRoute, taxOf, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, PageHead, periodChip, usePeriodFilter } from "../../gst/ui";

const PORTAL_UNKNOWN = "GSTR-2A is off, or the month's GSTR-2A is not downloaded";
/** Table 14(a) as filed is not known operator by operator (sales/tables.py filed_basis): the GSTR-1 is not filed, or
 * its Table 14 is not downloaded (India Compliance's download of a filed GSTR-1 leaves it out), or only the return's
 * total is known. Never nil. */
const FILED_14A_UNKNOWN = "Not known operator by operator: GSTR-1 not filed yet, or Table 14 of the filed GSTR-1 not downloaded "
  + "(India Compliance does not fetch it for a filed return; with \"Download GSTR-1 filed data\" on, the next pull does), or only "
  + "its total is known (GSTR-1 page). Compared with the books meanwhile.";
const rowKey = (r: TdsTcsRow) => `${r.gstin}|${r.period}|${r.kind}`;
/** A row's totals: per head summed when compared head by head; null when not known. */
const totalOf = (r: TdsTcsRow, side: "portal" | "books" | "difference") => r.total?.[side] ?? (r[side] ? taxOf(r[side]!) : null);

export default function Tdstcs() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  // The top bar's period range, and the GSTR-3B period of a month close step that opened the page.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getTdsTcs(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  // TCS rows opened by hand; a row with an operator that differs is open until closed.
  const [toggled, setToggled] = useState<Set<string>>(new Set());
  const every = useMemo(() => loaded.data?.rows ?? [], [loaded.data]);
  const inPeriod = useMemo(() => every.filter((r) => only.has(r.period))
    .sort((a, b) => byPeriod(b.period, a.period) || a.gstin.localeCompare(b.gstin) || a.kind.localeCompare(b.kind)), [every, only.has]);
  const place = (g: string) => gstinPlace(boot?.gstins.find((x) => x.gstin === g)) || g;
  const showGstin = !gstin && (boot?.gstins.length ?? 0) > 1;
  const fields = useMemo((): FilterField<TdsTcsRow>[] => [
    ...(showGstin ? [{ key: "gstin", label: "GSTIN", kind: "pick", value: (r) => r.gstin,
      text: (r) => `${gstinPlace(boot?.gstins.find((x) => x.gstin === r.gstin)) || r.gstin} · ${r.gstin}` }] as FilterField<TdsTcsRow>[] : []),
    { key: "period", label: "Period", kind: "pick", value: (r) => r.period, text: (r) => periodLabel(r.period) },
    { key: "kind", label: "Kind", kind: "pick", value: (r) => r.kind },
    { key: "portal", label: "On the portal", kind: "amount", value: (r) => totalOf(r, "portal") },
    { key: "books", label: "In the books", kind: "amount", value: (r) => totalOf(r, "books") },
    { key: "difference", label: "Portal − books", kind: "amount", value: (r) => totalOf(r, "difference") },
  ], [showGstin, boot]);
  const table = useColumnFilters(inPeriod, fields);
  const rows = table.shown;
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const excel = () => downloadExcel("tds-tcs-credits", [
    ["GSTIN", "Place", "Period", "Kind", "On the portal", "In the books", "Portal − books", "Compared"],
    ...rows.map((r) => [r.gstin, place(r.gstin), periodLabel(r.period), r.kind, totalOf(r, "portal"), totalOf(r, "books"), totalOf(r, "difference"),
      r.compared === "total" ? "totals" : "per head"]),
  ]);
  const noAccounts = every.some((r) => !r.accounts_set);
  const isOpen = (r: TdsTcsRow) => toggled.has(rowKey(r)) !== r.operators.some((o) => o.state === "differs");
  const toggle = (r: TdsTcsRow) => setToggled((t) => {
    const n = new Set(t);
    if (n.has(rowKey(r))) n.delete(rowKey(r));
    else n.add(rowKey(r));
    return n;
  });

  return (
    <div className="space-y-5">
      <PageHead title="TDS / TCS credits"
        caption="GST deducted by a government buyer (TDS) or collected by an e-commerce operator (TCS) as the portal credits it, against the books; for TCS, each operator's GSTR-8 against GSTR-1 Table 14(a)."
        range filters={[periodChip(only)]} shown={loaded.data && only.active ? [inPeriod.length, every.length] : null}>
        <ExportMenu name="tds-tcs-credits" disabled={!every.length} excel={excel} json={() => (table.active ? rows : inPeriod)}
          filters={table.chips.map((c) => c.label)} />
      </PageHead>
      {noAccounts && (
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100" role="note">
          <p className="min-w-0 flex-1 basis-72">
            <b>Set the receivable accounts.</b> The books' side is not known until the TDS and TCS receivable accounts are set in
            Accounts Intelligence Settings (GST TDS / TCS accounts).
          </p>
          <a className="btn-primary shrink-0" href={settingsRoute(boot)} target="_blank" rel="noreferrer">
            Set the accounts in Desk <Icon name="external" className="h-3.5 w-3.5" />
          </a>
        </section>
      )}
      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && !every.length && <Message>Not applicable: no TDS or TCS credit on the portal, none in the books and no sale through an e-commerce operator since the start period.</Message>}
      {!!every.length && !inPeriod.length && <Message>No TDS or TCS credit on the portal or in the books in {only.period ? only.label : "the period chosen"}.</Message>}
      <FilterChips table={table} shown={rows.length} total={inPeriod.length} />
      {!!inPeriod.length && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead className="bg-sunken/60">
                <tr className="caps">
                  {showGstin && <th className="px-4 py-2 text-left font-semibold"><FilterHead table={table} field="gstin">GSTIN</FilterHead></th>}
                  <th className={`py-2 text-left font-semibold ${showGstin ? "px-3" : "px-4"}`}><FilterHead table={table} field="period">Period</FilterHead></th>
                  <th className="px-3 py-2 text-left font-semibold"><FilterHead table={table} field="kind">Kind</FilterHead></th>
                  <th className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field="portal">On the portal</FilterHead></th>
                  <th className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field="books">In the books</FilterHead></th>
                  <th className="px-4 py-2 text-right font-semibold"><FilterHead table={table} field="difference">Portal − books</FilterHead></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rows.map((r) => (
                  <Row key={rowKey(r)} row={r} place={showGstin ? place(r.gstin) : null} open={isOpen(r)} onToggle={() => toggle(r)} />
                ))}
                {!rows.length && (
                  <tr><td colSpan={showGstin ? 6 : 5} className="px-4 py-6 text-sm text-ink-3">No row matches the column filters.</td></tr>
                )}
              </tbody>
              {rows.length > 0 && (
                <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                  <tr className="tabular-nums">
                    <td colSpan={showGstin ? 3 : 2} className="px-4 py-2.5">Total of {count(rows.length)} shown</td>
                    <KnownTotal rows={rows} side="portal" />
                    <KnownTotal rows={rows} side="books" />
                    <KnownTotal rows={rows} side="difference" last />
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

/** The total of a column over the rows shown; the rows whose figure is not known are left out, and said so. */
function KnownTotal({ rows, side, last = false }: { rows: TdsTcsRow[]; side: "portal" | "books" | "difference"; last?: boolean }) {
  const unknown = rows.filter((r) => totalOf(r, side) == null).length;
  return (
    <td className={`whitespace-nowrap py-2.5 text-right ${last ? "px-4" : "px-3"}`}>
      {amount(sumOf(rows, (r) => totalOf(r, side)))}
      {unknown > 0 && <div className="text-[11px] font-normal text-amber-700 dark:text-amber-400">{count(unknown)} not known, left out</div>}
    </td>
  );
}

function Row({ row: r, place, open, onToggle }: { row: TdsTcsRow; place: string | null; open: boolean; onToggle: () => void }) {
  const when = periodLabel(r.period);
  const operators = r.operators ?? [];
  const differs = operators.filter((o) => o.state === "differs").length;
  const span = place == null ? 5 : 6;
  return (
    <Fragment>
      <tr className="align-top">
        {place != null && <td className="px-4 py-2"><div>{place}</div><div className="text-xs tabular-nums text-ink-3">{r.gstin}</div></td>}
        <td className={`whitespace-nowrap py-2 ${place == null ? "px-4" : "px-3"}`}>{when}</td>
        <td className="px-3 py-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone="muted" title={r.kind === "TDS" ? "Deducted by a government buyer (s.51, GSTR-7)" : "Collected by an e-commerce operator (s.52, GSTR-8)"}>{r.kind}</Badge>
            {!!operators.length && (
              <button type="button" aria-expanded={open} onClick={onToggle}
                className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium text-accent hover:underline">
                {operators.length} {operators.length === 1 ? "operator" : "operators"}
                {differs > 0 && <span className="text-rose-700 dark:text-rose-400">· {differs} {differs === 1 ? "differs" : "differ"}</span>}
                <Icon name="chevronDown" className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`} />
              </button>
            )}
          </div>
        </td>
        {r.compared === "total" ? (
          <>
            <Cell value={r.total?.portal} missing="not known" missingWhy={PORTAL_UNKNOWN} drill={drillOf(r.drill, "portal")} label={`${r.kind} on the portal ${when}`}
              note={<Downloaded row={r} />} />
            <Cell value={r.total?.books} missing={r.accounts_set ? "not known" : "accounts not set"} drill={drillOf(r.drill, "books")} label={`${r.kind} in the books ${when}`}
              note={<span title="One receivable account for every head: totals only">totals only</span>} />
            <Cell value={r.total?.difference} strong missing="not known" drill={drillOf(r.drill, "difference")} label={`${r.kind} portal − books ${when}`} last />
          </>
        ) : (
          <>
            <Cell heads={r.portal} missing="not known" missingWhy={PORTAL_UNKNOWN} drill={drillOf(r.drill, "portal")} label={`${r.kind} on the portal ${when}`}
              note={<Downloaded row={r} />} />
            <Cell heads={r.books} missing={r.accounts_set ? "not known" : "accounts not set"} drill={drillOf(r.drill, "books")} label={`${r.kind} in the books ${when}`} />
            <Cell heads={r.difference} strong missing="not known" drill={drillOf(r.drill, "difference")} label={`${r.kind} portal − books ${when}`} last />
          </>
        )}
      </tr>
      {open && !!operators.length && (
        <tr className="!border-t-0">
          <td colSpan={span} className="px-4 pb-3">
            <Operators operators={operators} period={when} />
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/** When the month's GSTR-2A was downloaded, and whether it is late enough to judge. */
function Downloaded({ row: r }: { row: TdsTcsRow }) {
  if (!r.downloaded_on) return null;
  const title = r.settled ? "GSTR-2A downloaded after the month settled: final"
    : r.complete ? "GSTR-2A downloaded after the month was complete; a deductor or operator filing late may still add to it"
      : "GSTR-2A downloaded during the month: not complete yet";
  return <span title={title}>2A of {date(r.downloaded_on)}{r.settled ? "" : r.complete ? " · not settled" : " · not complete"}</span>;
}

/** A TCS row's operators: Table 14(a) in the books and in the filed GSTR-1 against the operator's GSTR-8, and its TCS
 * credit. */
function Operators({ operators, period }: { operators: TdsTcsOperator[]; period: string }) {
  const head = ["Operator (GSTIN)", "Books 14(a)", "GSTR-1 filed 14(a)", "Operator's GSTR-8", "GSTR-8 − 14(a)", "TCS credit", ""];
  return (
    <div className="overflow-x-auto rounded-lg border border-line">
      <table className="w-full min-w-[680px] text-xs">
        <thead className="bg-sunken/60">
          {/* Not upper case: "14(a)" must not read as Table 14A (the amendments). */}
          <tr className="caps normal-case">
            {head.map((h, i) => <th key={h || "state"} className={`px-3 py-1.5 font-semibold ${i === 0 || i === head.length - 1 ? "text-left" : "text-right"}`}>{h}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {operators.map((o) => {
            const against = o.filed_14a != null ? "the filed GSTR-1" : "the books (filed Table 14(a) not known)";
            return (
              <tr key={o.etin}>
                <td className="px-3 py-1.5 tabular-nums">{o.etin}</td>
                <Num value={o.books_14a} drill={drillOf(o.drill, "books_14a")} label={`Table 14(a) in the books for ${o.etin}, ${period}`}
                  why="The GSTR-1 books computation has no Table 14(a) for this operator yet" />
                <Num value={o.filed_14a} drill={drillOf(o.drill, "filed_14a")} label={`Table 14(a) in the filed GSTR-1 for ${o.etin}, ${period}`}
                  why={FILED_14A_UNKNOWN} note="not filed, or Table 14 not downloaded" />
                <Num value={o.reported} drill={drillOf(o.drill, "reported")} label={`${o.etin}'s GSTR-8, ${period}`}
                  why="The month's GSTR-2A is not downloaded" />
                <Num value={o.difference} drill={drillOf(o.drill, "difference")} label={`GSTR-8 − Table 14(a) for ${o.etin}, ${period}`} strong={o.state === "differs"}
                  why="One side is not known" title={`What the operator reported less ${against}`} />
                <td className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${o.credit === 0 ? "font-semibold text-amber-700 dark:text-amber-400" : ""}`}>
                  {o.credit == null ? <NotKnown why={PORTAL_UNKNOWN} /> : o.credit === 0 ? <span title="No TCS credit from this operator on the portal">none yet</span>
                    : <Amount value={o.credit} drill={drillOf(o.drill, "credit")} label={`TCS credit from ${o.etin}, ${period}`} />}
                </td>
                <td className="px-3 py-1.5"><StateChip state={o.state} against={against} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const STATE: Record<string, [Tone, string]> = { ties: ["good", "ties"], differs: ["bad", "differs"], not_known: ["warn", "not known"] };

function StateChip({ state, against }: { state: string; against: string }) {
  const [tone, label] = STATE[state] ?? ["muted", humanize(state)];
  const title = state === "ties" ? `GSTR-8 agrees with ${against}`
    : state === "differs" ? `GSTR-8 differs from ${against}: correct Table 14(a) in the next GSTR-1 (Table 14A) or ask the operator to amend GSTR-8`
      : "GSTR-8 or Table 14(a) is not known yet";
  return <Badge tone={tone} title={title}>{label}</Badge>;
}

const NotKnown = ({ why }: { why?: string }) => (
  <span className="text-amber-700 dark:text-amber-400" title={why}>not known</span>
);

function Amount({ value, drill, label }: { value: number; drill?: DrillRef; label: string }) {
  return drill && value ? <Figure drill={drill} shown={value} label={label}>{amount(value)}</Figure> : <>{amount(value)}</>;
}

/** An operator's figure: the amount (opening its documents), or "not known" with why. */
function Num({ value, drill, label, why, strong, title, note }: {
  value: number | null | undefined; drill?: DrillRef; label: string; why: string; strong?: boolean; title?: string;
  /** Said under "not known", in a few words (why says it all in the tooltip). */
  note?: string;
}) {
  return (
    <td className={`px-3 py-1.5 text-right tabular-nums ${value == null && note ? "" : "whitespace-nowrap"} ${strong ? "font-semibold text-rose-700 dark:text-rose-400" : ""}`} title={title}>
      {value == null ? <NotKnown why={why} /> : <Amount value={value} drill={drill} label={label} />}
      {value == null && note && <div className="ml-auto max-w-[9rem] text-[10px] leading-tight text-ink-3" title={why}>{note}</div>}
    </td>
  );
}

/** A row's figure: a total, or heads shown as their tax with each head in the tooltip. Null: `missing`. */
function Cell({ value, heads, strong, missing, missingWhy, drill, label, note, last }: {
  value?: number | null; heads?: Heads | null; strong?: boolean; missing: string; missingWhy?: string; drill?: DrillRef; label: string;
  note?: ReactNode; last?: boolean;
}) {
  const pad = last ? "px-4" : "px-3";
  const total = heads !== undefined ? (heads ? taxOf(heads) : null) : value ?? null;
  if (total == null) {
    return (
      <td className={`${pad} py-2 text-right text-xs ${missing === "accounts not set" ? "text-ink-3" : "text-amber-700 dark:text-amber-400"}`} title={missingWhy}>
        {missing}
      </td>
    );
  }
  const off = strong && (heads ? HEADS.some((k) => Math.abs(heads[k]) >= 1) : Math.abs(total) >= 1);
  return (
    <td className={`whitespace-nowrap ${pad} py-2 text-right tabular-nums ${off ? "font-semibold text-rose-700 dark:text-rose-400" : strong ? "text-ink-3" : ""}`}
      title={heads ? HEADS.map((k) => `${HEAD_LABEL[k]} ${amount(heads[k])}`).join(" · ") : undefined}>
      {drill && total ? <Figure drill={drill} shown={heads ?? total} label={label}>{amount(total)}</Figure> : amount(total)}
      {note && <div className="text-[10px] font-normal text-ink-3">{note}</div>}
    </td>
  );
}
