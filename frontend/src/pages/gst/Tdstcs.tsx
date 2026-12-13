// TDS / TCS credits: tax deducted by a government buyer (TDS, GSTR-7) or collected by an e-commerce operator (TCS,
// GSTR-8) that the portal credits to the company, against what the books record as receivable, per GSTIN, month and
// kind. A TCS row opens to its operators: Table 14(a) of GSTR-1 (books and filed) against what the operator reported
// in GSTR-8, and its TCS credit. GSTIN and period are the top bar's; a figure that is not known reads "not known",
// never zero.
import { Fragment, useState, type ReactNode } from "react";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { HEADS, getTdsTcs, type DrillRef, type Heads, type TdsTcsOperator, type TdsTcsRow } from "../../gst/api";
import { Figure, drillOf } from "../../gst/Breakup";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, amount, byPeriod, gstinPlace, humanize, periodLabel, settingsRoute, taxOf, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, PageHead, periodChip, usePeriodFilter } from "../../gst/ui";

const PORTAL_UNKNOWN = "GSTR-2A is off, or the month's GSTR-2A is not downloaded";
const rowKey = (r: TdsTcsRow) => `${r.gstin}|${r.period}|${r.kind}`;

export default function Tdstcs() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  // The top bar's period range, and the GSTR-3B period of a month close step that opened the page.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getTdsTcs(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  // TCS rows opened by hand; a row with an operator that differs is open until closed.
  const [toggled, setToggled] = useState<Set<string>>(new Set());
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const every = loaded.data?.rows ?? [];
  const rows = every.filter((r) => only.has(r.period)).sort((a, b) => byPeriod(b.period, a.period) || a.gstin.localeCompare(b.gstin) || a.kind.localeCompare(b.kind));
  const place = (g: string) => gstinPlace(boot.gstins.find((x) => x.gstin === g)) || g;
  const showGstin = !gstin && boot.gstins.length > 1;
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
        range filters={[periodChip(only)]} shown={loaded.data && only.active ? [rows.length, every.length] : null} />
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
      {!!every.length && !rows.length && <Message>No TDS or TCS credit on the portal or in the books in {only.period ? only.label : "the period chosen"}.</Message>}
      {!!rows.length && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead className="bg-sunken/60">
                <tr className="caps">
                  {showGstin && <th className="px-4 py-2 text-left font-semibold">GSTIN</th>}
                  <th className={`py-2 text-left font-semibold ${showGstin ? "px-3" : "px-4"}`}>Period</th>
                  <th className="px-3 py-2 text-left font-semibold">Kind</th>
                  <th className="px-3 py-2 text-right font-semibold">On the portal</th>
                  <th className="px-3 py-2 text-right font-semibold">In the books</th>
                  <th className="px-4 py-2 text-right font-semibold">Portal − books</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rows.map((r) => (
                  <Row key={rowKey(r)} row={r} place={showGstin ? place(r.gstin) : null} open={isOpen(r)} onToggle={() => toggle(r)} />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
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
            const against = o.filed_14a != null ? "the filed GSTR-1" : "the books (GSTR-1 not filed)";
            return (
              <tr key={o.etin}>
                <td className="px-3 py-1.5 tabular-nums">{o.etin}</td>
                <Num value={o.books_14a} drill={drillOf(o.drill, "books_14a")} label={`Table 14(a) in the books for ${o.etin}, ${period}`}
                  why="The GSTR-1 books computation has no Table 14(a) for this operator yet" />
                <Num value={o.filed_14a} drill={drillOf(o.drill, "filed_14a")} label={`Table 14(a) in the filed GSTR-1 for ${o.etin}, ${period}`}
                  why="GSTR-1 not filed, or its filed figures not downloaded" />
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
function Num({ value, drill, label, why, strong, title }: {
  value: number | null | undefined; drill?: DrillRef; label: string; why: string; strong?: boolean; title?: string;
}) {
  return (
    <td className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${strong ? "font-semibold text-rose-700 dark:text-rose-400" : ""}`} title={title}>
      {value == null ? <NotKnown why={why} /> : <Amount value={value} drill={drill} label={label} />}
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
