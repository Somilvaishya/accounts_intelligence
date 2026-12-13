// GSTR-3B: per GSTIN the periods, each with its status, how late it was filed, every table's state against the
// books, and interest and late fee due against paid. A filed period opens into tabs: Table 4 (the ITC tie-out with
// Fix register), outward and reverse-charge supplies, exempt supplies, interest and late fee, and payment. An open
// period opens into the figures to file.
import { Fragment, useMemo, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { ago, date } from "../../format";
import { Message } from "../../Layout";
import {
  GSTR3B_STATUSES, GSTR3B_TABLES, TABLE4_ROWS, HEADS, type GstnComparison, ROWS_4A, STATUS_UNKNOWN, ROWS_4B, getFiledPeriods, getGstr3bPeriods, getGstr3bPrepare, setDueDate,
  setFiledTables, type DueVsPaid, type FiledPeriod, type Gstr3bPeriod, type Gstr3bPrepare, type Gstr3bTable, type HandTables,
  type Drill, type Heads, type PosRow, type Shown, type TaxableHeads, type Warning,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  BADGE, DUE_LABEL, DUE_TONE, GSTR3B_TONE, HEAD_LABEL, HELP, PAGE_LABEL, TABLE_LABEL, TABLE_STATE_LABEL, TABLE_TONE, amount, byPeriod, count,
  gstinPlace, humanize, isPeriod, periodLabel, placeOfSupply, rupees, taxOf, zeroHeads, type Tone,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodedText, StatusUnknownHint } from "../../gst/hints";
import { LABEL_4A, LABEL_4B } from "../../gst/Table4";
import TieOut from "../../gst/TieOut";
import { Figure, drillOf } from "../../gst/Breakup";
import { Badge, Dialog, ErrorText, PageHead, Tabs, inRange } from "../../gst/ui";

type DetailTab = "4" | "4rows" | "3.1" | "5" | "5.1" | "6.1";
const DETAIL_TABS: [DetailTab, string, Gstr3bTable[]][] = [
  ["4", "Table 4 (ITC)", ["4C"]],
  ["4rows", "Table 4 row by row", [...TABLE4_ROWS]],
  ["3.1", "Outward & RCM (3.1, 3.1.1, 3.2)", ["3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2"]],
  ["5", "Exempt (5)", ["5"]],
  ["5.1", "Interest & late fee (5.1)", ["5.1"]],
  ["6.1", "Payment (6.1)", ["6.1"]],
];

type Dialogs = { kind: "due"; period: Gstr3bPeriod } | { kind: "hand"; period: Gstr3bPeriod; table: "5.1" | "6.1" };

/** GSTR-3B's Reconciliations (Month close's step links tab=reconciliations): the Reconciliations page, with the
 * link's GSTIN and period. */
export default function Gstr3b() {
  const [params] = useSearchParams();
  if (params.get("tab") === "reconciliations") {
    const q = new URLSearchParams(params);
    q.delete("tab");
    return <Navigate to={`/gst/reconciliations${q.toString() ? `?${q}` : ""}`} replace />;
  }
  return <Gstr3bPeriods />;
}

function Gstr3bPeriods() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params] = useSearchParams();
  // The period opened here (a tab picked writes it as `month`, the page's own: never the top bar's), else a link's
  // period (the top bar's month once it has arrived), else, with one month chosen at the top, that month.
  const mine = params.get("month");
  const wanted = (isPeriod(mine) ? mine : null) ?? params.get("period") ?? (shell.range.from && shell.range.from === shell.range.to ? shell.range.to : null);
  const [openRow, setOpenRow] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialogs | null>(null);
  const loaded = useGstLoad(() => whenBoot(shell, () => getGstr3bPeriods(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  // The Table 4 tie-out records (round 1): the Table 4 tab of a filed period.
  const tieouts = useGstLoad(() => whenBoot(shell, () => getFiledPeriods(gstin)), `${gstin}|${shell.version}|${!!boot}`);
  const byKey = useMemo(() => new Map((tieouts.data ?? []).map((t) => [`${t.gstin}|${t.period}`, t])), [tieouts.data]);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const every = loaded.data ?? [];
  // The shared period range narrows the periods listed (each still judged on its own).
  const list = every.filter((p) => inRange(shell.range, p.period));
  const byGstin = new Map<string, Gstr3bPeriod[]>();
  for (const p of list) byGstin.set(p.gstin, [...(byGstin.get(p.gstin) ?? []), p]);
  const expanded = openRow ?? (wanted && gstin ? `${gstin}|${wanted}` : null);

  return (
    <div className="space-y-5">
      <PageHead title="GSTR-3B" caption="Every table of each GSTR-3B against the books, how late it was filed, and interest and late fee due against paid. Open a period for its tables, or for an open one, the figures to file."
        range shown={loaded.data && (shell.range.from || shell.range.to) ? [list.length, every.length] : null}>
      </PageHead>

      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {GSTR3B_STATUSES.map((s) => <Badge key={s} tone={GSTR3B_TONE[s]} title={HELP[s]}>{s}</Badge>)}
        <span className="ml-1">Tables:</span>
        {Object.entries(TABLE_STATE_LABEL).map(([state, label]) => <TableChip key={state} label={label} state={state} />)}
      </div>

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && list.length === 0 && (
        <Message>{every.length ? "No GSTR-3B period in the period chosen." : `No GSTR-3B period from ${periodLabel(boot.start_period)} yet.`}</Message>
      )}
      {loaded.data && list.length > 0 && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {[...byGstin.entries()].map(([g, periods]) => (
            <section key={g} className="card overflow-hidden">
              <GstinHead gstin={g} periods={periods} state={gstinPlace(boot.gstins.find((x) => x.gstin === g)) || periods[0]?.state || g} />
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1040px] text-sm">
                  <thead className="bg-sunken/60 text-left">
                    <tr className="caps">
                      <th className="px-4 py-2.5 font-semibold">Period</th>
                      <th className="px-4 py-2.5 font-semibold">Status</th>
                      <th className="px-3 py-2.5 font-semibold">Tables, books against filed</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Interest due · paid</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Late fee due · paid</th>
                      <th className="px-4 py-2.5" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {[...periods].sort((a, b) => byPeriod(b.period, a.period)).map((p) => {
                      const key = `${p.gstin}|${p.period}`;
                      const isOpen = expanded === key;
                      return (
                        <Fragment key={key}>
                          <PeriodRow period={p} open={isOpen} onToggle={() => setOpenRow(isOpen ? "" : key)}
                            portal={shell.to({ page: "portal", params: { gstin: p.gstin, period: p.period } })} />
                          {isOpen && (
                            <tr>
                              <td colSpan={6} className="bg-sunken/30 p-0">
                                {p.filed
                                  ? <Detail period={p} tieout={byKey.get(key)} tieoutsLoading={!tieouts.data && !tieouts.error} shell={shell} onDialog={setDialog} />
                                  : <OpenPeriod period={p} shell={shell} onDialog={setDialog} />}
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
        </div>
      )}

      {dialog?.kind === "due" && <DueDateDialog shell={shell} period={dialog.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "hand" && <HandDialog shell={shell} period={dialog.period} table={dialog.table} onClose={() => setDialog(null)} />}
    </div>
  );
}

function GstinHead({ gstin, periods, state }: { gstin: string; periods: Gstr3bPeriod[]; state: string }) {
  const n = (s: string) => periods.filter((p) => p.status === s).length;
  // Every differing table of every period, plus and minus alike: a gap is never netted away.
  let gross = 0;
  for (const p of periods) {
    for (const t of Object.values(p.tables)) {
      if (t?.state !== "differs") continue;
      const d = diffOf(t.books, t.filed, t.difference);
      if (d) for (const h of HEADS) gross += Math.abs(d[h] ?? 0);
    }
  }
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
      <h2 className="font-semibold tracking-tight">{state} <span className="text-sm font-normal tabular-nums text-ink-3">{gstin}</span></h2>
      <span className="text-xs text-ink-3">
        {count(n("Ties"))} tie · {count(n("Differs"))} differ · {count(n("Awaiting filed data") + n("Partly unreadable"))} need filed data ·{" "}
        {count(n("Not filed"))} not filed{n(STATUS_UNKNOWN) > 0 && <> · {count(n(STATUS_UNKNOWN))} status not known</>}
        {gross >= 1 && <span className="font-medium text-rose-700 dark:text-rose-400" title="Every differing table and head counted, plus and minus alike"> · gross difference {rupees(gross)}</span>}
      </span>
    </div>
  );
}

function TableChip({ label, state, title }: { label: string; state: string; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium tabular-nums ring-1 ring-inset ${BADGE[TABLE_TONE[state] ?? "muted"]}`}>
      {label}
    </span>
  );
}

/** Interest or late fee as one amount: the sum of its heads. */
const total = (x: Heads | null | undefined) => (x == null ? null : taxOf(x));

/** Interest is paid by this return and the ones filed after it (settled); the late fee by its own return. */
const paidOf = (v: DueVsPaid) => v.settled ?? v.paid;

/** Interest short with no GSTR-3B filed after it is paid in the next one: amber, not an error; a quarterly filer's
 * interest is the most it can be (PMT-06 deposits not known): amber too. */
function dueBadge(v: DueVsPaid): [Tone, string] {
  if (v.state === "short" && v.later_filed === false) return ["warn", "pay in the next return"];
  if (v.state === "short" && v.note) return ["warn", "short at most"];
  return [DUE_TONE[v.state] ?? "muted", DUE_LABEL[v.state] ?? v.state];
}

function DueCell({ value, filed, what }: { value: DueVsPaid | null; filed: boolean; what: string }) {
  if (!filed || !value) return <span className="text-ink-3">—</span>;
  if (value.state === "na") {
    return (
      <div className="text-ink-3" title={humanize(value.why) || undefined}>
        not late{value.why && <div className="text-[11px] text-amber-700 dark:text-amber-400">GSTR-1 late: see the 5.1 tab</div>}
      </div>
    );
  }
  const due = total(value.due);
  const paid = total(paidOf(value));
  const [tone, label] = dueBadge(value);
  const text = { good: "", warn: "text-amber-700 dark:text-amber-400", bad: "font-semibold text-rose-700 dark:text-rose-400", explained: "", muted: "text-ink-3" }[tone];
  return (
    <div className={`whitespace-nowrap tabular-nums ${text}`} title={humanize(value.why || value.note) || label}>
      {due == null ? "—" : <Figure drill={drillOf(value.drill, "due")} shown={value.due} label={`${what} due`}>{rupees(due)}</Figure>} ·{" "}
      {paid == null ? "—" : <Figure drill={drillOf(value.drill, "paid")} shown={paidOf(value)} label={`${what} paid`}>{rupees(paid)}</Figure>}
      <div className="text-[11px] font-normal text-ink-3">{label}{value.gstr1 ? " · GSTR-1 late" : ""}</div>
    </div>
  );
}

function PeriodRow({ period: p, open, onToggle, portal }: { period: Gstr3bPeriod; open: boolean; onToggle: () => void; portal: string }) {
  // Not known to be filed or late: never "days late".
  const unknown = p.status === STATUS_UNKNOWN;
  return (
    <tr className="cursor-pointer align-top hover:bg-sunken/40" onClick={onToggle}>
      <td className="whitespace-nowrap px-4 py-3 font-medium">
        <button type="button" aria-expanded={open} className="inline-flex items-center gap-1.5 hover:text-accent"
          onClick={(e) => { e.stopPropagation(); onToggle(); }}>
          {periodLabel(p.period)}
          <span className="sr-only">{open ? "Hide" : "Show"} its tables</span>
        </button>
      </td>
      <td className="px-4 py-3">
        <Badge tone={GSTR3B_TONE[p.status] ?? "muted"} title={HELP[p.status]}>{p.status}</Badge>
        <div className="mt-0.5 whitespace-nowrap text-[11px] text-ink-3">
          {p.filed && p.filing_date ? `filed ${date(p.filing_date)}` : p.due_date ? `due ${date(p.due_date)}` : ""}
          {!unknown && (p.days_late ?? 0) > 0 && <span className="font-medium text-rose-700 dark:text-rose-400"> · {count(p.days_late!)} {p.days_late === 1 ? "day" : "days"} late</span>}
        </div>
        {p.checked_on && <div className="whitespace-nowrap text-[11px] text-ink-3">checked {ago(p.checked_on)}</div>}
        {unknown && <StatusUnknownHint to={portal} />}
      </td>
      <td className="px-3 py-3">
        <div className="flex flex-wrap gap-1">
          {[...GSTR3B_TABLES, ...TABLE4_ROWS].map((k) => {
            const t = p.tables[k];
            if (!t) return null;
            // Table 4's rows show only when one is off: 4(C) already says whether the net ties.
            const row = (TABLE4_ROWS as readonly string[]).includes(k);
            if (row && t.state !== "differs" && t.state !== "unreadable" && t.gstr2b_state !== "differs") return null;
            const state = row && t.state !== "differs" && t.gstr2b_state === "differs" ? "differs" : t.state;
            return <TableChip key={k} label={k} state={state} title={`${TABLE_LABEL[k] ?? k}: ${TABLE_STATE_LABEL[state] ?? state}${t.gstr2b_state === "differs" ? " (against GSTR-2B)" : ""}`} />;
          })}
          {!Object.keys(p.tables).length && (
            <span className="text-xs text-ink-3">
              {p.filed ? "not worked out yet" : unknown ? "filing status not known: open it for the figures to file" : "not filed: open it for the figures to file"}
            </span>
          )}
        </div>
      </td>
      <td className="px-3 py-3 text-right text-xs"><DueCell value={p.interest} filed={p.filed} what={`Interest ${periodLabel(p.period)}`} /></td>
      <td className="px-3 py-3 text-right text-xs"><DueCell value={p.late_fee} filed={p.filed} what={`Late fee ${periodLabel(p.period)}`} /></td>
      <td className="px-4 py-3 text-right">
        <span aria-hidden="true"><Icon name="chevronDown" className={`ml-auto block h-4 w-4 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} /></span>
      </td>
    </tr>
  );
}

/** A filed period: its tables in tabs, the first with a problem open unless the address names one. */
function Detail({ period: p, tieout, tieoutsLoading, shell, onDialog }: {
  period: Gstr3bPeriod; tieout?: FiledPeriod; tieoutsLoading: boolean; shell: GstShell; onDialog: (d: Dialogs) => void;
}) {
  const [params, setParams] = useSearchParams();
  const problems = (keys: Gstr3bTable[]) =>
    keys.filter((k) => p.tables[k]?.state === "differs" || p.tables[k]?.state === "unreadable" || p.tables[k]?.gstr2b_state === "differs").length;
  const asked = params.get("tab") as DetailTab | null;
  const first = DETAIL_TABS.find(([, , keys]) => problems(keys) > 0)?.[0] ?? "4";
  const [tab, setTab] = useState<DetailTab>(DETAIL_TABS.some(([k]) => k === asked) ? asked! : first);
  const choose = (t: DetailTab) => {
    setTab(t);
    setParams((old) => {
      const n = new URLSearchParams(old);
      n.set("tab", t);
      // The page's own month, not `period`: Back or a reload to this address reopens it, and the top bar stays.
      n.set("month", p.period);
      return n;
    }, { replace: true });
  };
  const keys = DETAIL_TABS.find(([k]) => k === tab)![2];
  return (
    <div className="space-y-3 py-4" onClick={(e) => e.stopPropagation()}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4">
        <p className="text-sm text-ink-2">
          {p.status === "Ties" ? "Every table ties with the books." : p.status === "Awaiting filed data"
            ? "The filed figures are not here yet: pull them on Portal data."
            : "Open a tab with a count: those tables differ from the books or could not be read."}
        </p>
        {shell.boot?.can_explain && <button className="btn" onClick={() => onDialog({ kind: "due", period: p })}><Icon name="calendar" /> Due date…</button>}
      </div>
      <div className="px-4">
        <Tabs label="GSTR-3B tables" value={tab} onChange={choose}
          tabs={DETAIL_TABS.map(([k, label, ks]) => ({ key: k, label, count: problems(ks) || null, tone: "bad" as const }))} />
      </div>
      <div role="tabpanel" aria-label={DETAIL_TABS.find(([k]) => k === tab)![1]}>
        {tab === "4" && (
          tieout ? <TieOut period={tieout} shell={shell} />
            : <p className="px-4 text-sm text-ink-3">{tieoutsLoading ? "Loading…" : "No Table 4 tie-out for this period yet: it starts once the filed figures are pulled."}</p>
        )}
        {tab !== "4" && (
          <div className="space-y-3 px-4">
            {tab === "5.1" && <InterestCard period={p} />}
            <TablesView period={p} keys={keys} canHand={!!shell.boot?.can_explain} onHand={(t) => onDialog({ kind: "hand", period: p, table: t })} />
          </div>
        )}
      </div>
    </div>
  );
}

/** Filed − books per head: from the two sides when both are here, else the server's difference. */
function diffOf(books: TaxableHeads | null, filed: TaxableHeads | null, difference: (Heads & { taxable?: number }) | null): Partial<TaxableHeads> | null {
  if (books && filed) {
    const d = { ...zeroHeads(), taxable: 0 };
    for (const k of ["taxable", ...HEADS] as const) d[k] = Math.round(((filed[k] ?? 0) - (books[k] ?? 0)) * 100) / 100;
    return d;
  }
  return difference ?? null;
}

const COLS = ["taxable", ...HEADS] as const;
const COL_LABEL: Record<(typeof COLS)[number], string> = { taxable: "Taxable", ...HEAD_LABEL };

/** Each table of the tab: books, filed and filed − books per head, its state, and why when it cannot be read. */
function TablesView({ period: p, keys, canHand, onHand }: { period: Gstr3bPeriod; keys: Gstr3bTable[]; canHand: boolean; onHand: (t: "5.1" | "6.1") => void }) {
  return (
    <div className="card overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-3 py-2 text-left font-semibold">Table</th>
              <th className="px-3 py-2 text-left font-semibold" />
              {COLS.map((c) => <th key={c} className="px-3 py-2 text-right font-semibold">{COL_LABEL[c]}</th>)}
              <th className="px-3 py-2 text-right font-semibold">Tax</th>
            </tr>
          </thead>
          {keys.map((k) => {
            const t = p.tables[k];
            const handable = k === "5.1" || k === "6.1";
            if (!t) {
              return (
                <tbody key={k} className="border-t border-line">
                  <tr><td className="px-3 py-2.5 font-medium">{TABLE_LABEL[k] ?? k}</td><td colSpan={7} className="px-3 py-2.5 text-ink-3">Not worked out for this period.</td></tr>
                </tbody>
              );
            }
            const d = diffOf(t.books, t.filed, t.difference);
            // 4(D)(2): its one reference is GSTR-2B; the books are shown for information, never judged.
            const info = t.state === "na" && (!!t.books || !!t.filed);
            const shown = t.state !== "na" || info;
            const vs2b = t.gstr2b !== undefined;
            // A books or filed line that sums documents opens them from any of its figures.
            const line = (label: string, v: Partial<TaxableHeads> | null, strong = false, why?: string, side?: string) => {
              const d = side ? drillOf(t.drill, side) : undefined;
              const fig = (text: string, value: number) => (d && value ? <Figure drill={d} shown={v} label={`${TABLE_LABEL[k] ?? k}, ${label.toLowerCase()}`}>{text}</Figure> : text);
              return (
              <tr className={strong ? "font-semibold" : ""}>
                <td className="px-3 py-1.5 text-xs text-ink-2">{label}</td>
                {v ? (
                  <>
                    {COLS.map((c) => {
                      const value = v[c] ?? 0;
                      const off = strong && Math.abs(value) >= 1;
                      return <td key={c} className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${off ? "text-rose-700 dark:text-rose-400" : value ? "" : "text-ink-3"}`}>{fig(amount(value), value)}</td>;
                    })}
                    <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums">{fig(amount(taxOf(v as Partial<Heads>)), taxOf(v as Partial<Heads>) || (v.taxable ?? 0))}</td>
                  </>
                ) : <td colSpan={6} className="px-3 py-1.5 text-xs text-ink-3">{why ?? "—"}</td>}
              </tr>
              );
            };
            return (
              <tbody key={k} className="border-t border-line align-top">
                <tr>
                  <td rowSpan={!shown ? 1 : 4 + (vs2b ? 2 : 0)} className="w-56 px-3 py-2">
                    <div className="font-medium">{TABLE_LABEL[k] ?? k}</div>
                    <div className="mt-1">{info ? <Badge tone="muted" title="Shown against the books for information: GSTR-2B is the figure GSTN expects">for information</Badge>
                      : <TableChip label={TABLE_STATE_LABEL[t.state] ?? t.state} state={t.state} />}</div>
                    {vs2b && t.gstr2b_state && <div className="mt-1"><TableChip label={`GSTR-2B: ${TABLE_STATE_LABEL[t.gstr2b_state] ?? t.gstr2b_state}`} state={t.gstr2b_state} /></div>}
                    {t.state === "unreadable" && handable && canHand && !t.filed && p.status !== "Awaiting filed data" && (
                      <button className="btn mt-2 h-7 px-2 text-xs" onClick={() => onHand(k)}>Enter by hand</button>
                    )}
                  </td>
                  {!shown && <td colSpan={7} className="px-3 py-2 text-xs text-ink-3">Not applicable to this period.</td>}
                </tr>
                {shown && (
                  <>
                    {line("Books", t.books, false, k === "5.1"
                      ? humanize(p.interest?.why) || humanize(p.late_fee?.why) || "Interest and late fee due cannot be worked out yet."
                      : "No books figure for this table.", "books")}
                    {line("Filed", t.filed, false, t.state !== "unreadable" ? "Not in the filed figures yet."
                      : p.status === "Awaiting filed data"
                        ? "The filed figures are not here yet: pull them on Portal data (Pull now, with a valid session)."
                        : `The portal's summary of the filed return has this table in a form that could not be read, so it is not compared.${handable ? " Type it from the filed return with “Enter by hand”." : ""}`, "filed")}
                    {line("Filed − books", info ? null : d, !info, info ? "For information: not judged against the books." : "Nothing to compare.")}
                    {vs2b && line("GSTR-2B", t.gstr2b ?? null, false, "GSTR-2B of the period is not downloaded.", "gstr2b")}
                    {vs2b && line("Filed − GSTR-2B", t.gstr2b_difference ?? null, true, "Nothing to compare.")}
                  </>
                )}
              </tbody>
            );
          })}
        </table>
      </div>
    </div>
  );
}

/** Interest and late fee of the period, due against paid, and how they are worked out. */
function InterestCard({ period: p }: { period: Gstr3bPeriod }) {
  const row = (label: string, v: DueVsPaid | null) => {
    const due = v?.due;
    const paid = v ? paidOf(v) : null;
    const [tone, state] = v ? dueBadge(v) : ["muted" as Tone, ""];
    const heads = (x: Heads | null | undefined) => (x ? HEADS.filter((h) => x[h]).map((h) => `${HEAD_LABEL[h]} ${amount(x[h])}`).join(" · ") : "");
    return (
      <div className="min-w-0">
        <div className="caps">{label}</div>
        {v ? (
          <>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-semibold tabular-nums">
                {total(due) == null ? "—" : <Figure drill={drillOf(v.drill, "due")} shown={due} label={`${label} due`}>{rupees(total(due))}</Figure>}
              </span>
              <span className="text-xs text-ink-3">due</span>
              <span className="font-semibold tabular-nums">
                {total(paid) == null ? "—" : <Figure drill={drillOf(v.drill, "paid")} shown={paid} label={`${label} paid`}>{rupees(total(paid))}</Figure>}
              </span>
              <span className="text-xs text-ink-3">paid</span>
              <Badge tone={tone}>{state}</Badge>
            </div>
            {!!v.settled_in?.length && (
              <p className="mt-0.5 text-xs text-ink-2">Paid against it in GSTR-3B {v.settled_in.map(periodLabel).join(", ")}.</p>
            )}
            {v.state === "short" && v.later_filed === false && (
              <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">
                No GSTR-3B is filed after this one yet: pay it with the next GSTR-3B (the portal puts it in 5.1).
              </p>
            )}
            {v.note && <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">{humanize(v.note)}</p>}
            {v.why && v.why !== v.gstr1?.note && <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">{humanize(v.why)}</p>}
            {v.gstr1?.note && <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">{humanize(v.gstr1.note)}</p>}
            {(heads(due) || heads(paid)) && <div className="mt-0.5 text-[11px] tabular-nums text-ink-3">{heads(due) && `due ${heads(due)}`}{heads(paid) && ` · paid ${heads(paid)}`}</div>}
          </>
        ) : <div className="mt-1 text-sm text-ink-3">Not worked out.</div>}
      </div>
    );
  };
  return (
    <section className="card space-y-3 p-4">
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <span>Due <b>{p.due_date ? date(p.due_date) : "—"}</b></span>
        <span>Filed <b>{p.filing_date ? date(p.filing_date) : "—"}</b></span>
        <span className={(p.days_late ?? 0) > 0 ? "text-rose-700 dark:text-rose-400" : ""}>
          <b>{count(p.days_late ?? 0)}</b> {p.days_late === 1 ? "day" : "days"} late
        </span>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {row("Interest", p.interest)}
        {row("Late fee", p.late_fee)}
      </div>
      <p className="text-xs text-ink-3">
        Interest: 18% a year on the tax paid in cash, for each day after the due date (Section 50). Late fee: ₹25 CGST +
        ₹25 SGST a day, ₹10 + ₹10 for a nil return, capped by turnover (Section 47). Interest paid: what this return and
        the GSTR-3Bs filed after it paid against it (6.1, or 5.1); late fee paid: what this return shows.
      </p>
    </section>
  );
}

/** An open period: the figures to file, from the books and the claim register. */
function OpenPeriod({ period: p, shell, onDialog }: { period: Gstr3bPeriod; shell: GstShell; onDialog: (d: Dialogs) => void }) {
  const loaded = useGstLoad(() => getGstr3bPrepare(p.gstin, p.period), `${p.gstin}|${p.period}|${shell.version}`);
  const [copied, setCopied] = useState(false);
  const sections = useMemo(() => (loaded.data ? prepareSections(loaded.data) : []), [loaded.data]);
  const copy = async () => {
    const text = sections.flatMap((s) => [s.title, ["", ...s.columns].join("\t"),
      ...s.rows.map((r) => [r.label, ...r.values.map((v) => (v == null ? "" : String(v)))].join("\t")), ""]).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="space-y-3 p-4" onClick={(e) => e.stopPropagation()}>
      <Warnings list={loaded.data?.warnings ?? p.warnings ?? []} shell={shell} />
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="font-semibold tracking-tight">Figures to file · GSTR-3B {periodLabel(p.period)}</h3>
          <p className="text-xs text-ink-3">
            Worked out from the books (India Compliance's GSTR-3B report) and the claim register (Table 4: bills claimed in
            the period). Check them, then file on the portal: nothing is sent from here.{p.due_date ? ` Due ${date(p.due_date)}.` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {shell.boot?.can_explain && <button className="btn" onClick={() => onDialog({ kind: "due", period: p })}><Icon name="calendar" /> Due date…</button>}
          <button className="btn" disabled={!sections.length} onClick={copy}>{copied ? "Copied" : "Copy as text"}</button>
        </div>
      </div>
      {loaded.error && <p className="text-sm text-rose-700 dark:text-rose-400">{humanize(loaded.error)}</p>}
      {!loaded.data && !loaded.error && <p className="text-sm text-ink-3">Working out the figures…</p>}
      {loaded.data && isEmpty(loaded.data) && (
        <p className="rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-2">
          Every figure for {periodLabel(p.period)} is zero so far: no sale is posted in the period and no bill is claimed in it
          yet. They fill in as sales are posted and bills claimed.
        </p>
      )}
      {loaded.data && (
        <div className="grid gap-3 xl:grid-cols-2">
          {sections.map((s) => (
            <section key={s.title} className="card overflow-hidden">
              <h4 className="border-b border-line px-3 py-2 text-sm font-semibold">{s.title}</h4>
              <SectionTable section={s} drill={loaded.data?.drill} />
            </section>
          ))}
        </div>
      )}
      {loaded.data?.gstn && <GstnCard gstn={loaded.data.gstn} />}
      {!!loaded.data?.notes?.length && (
        <ul className="list-disc space-y-0.5 pl-5 text-xs text-ink-2">
          {loaded.data.notes.map((n, i) => <li key={i}>{humanize(n)}</li>)}
        </ul>
      )}
    </div>
  );
}

const GSTN_LABEL: Record<string, string> = { "4A5": "4(A)(5) All other ITC" };

/** GSTN's auto-populated GSTR-3B against the figures to file: a liability gap is corrected through GSTR-1A before
 *  filing (L15), an ITC gap is GSTR-2B against the books (L16). */
function GstnCard({ gstn }: { gstn: GstnComparison }) {
  const rows = Object.entries(gstn.tables);
  const tax = (h: Partial<TaxableHeads> | null) => (h ? taxOf(h as Partial<Heads>) : null);
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
        <h4 className="text-sm font-semibold">Against GSTN's auto-populated GSTR-3B</h4>
        <div className="flex gap-1">
          <TableChip label={`Liability: ${TABLE_STATE_LABEL[gstn.liability] ?? gstn.liability}`} state={gstn.liability} />
          <TableChip label={`ITC: ${TABLE_STATE_LABEL[gstn.itc] ?? gstn.itc}`} state={gstn.itc} />
        </div>
      </div>
      <p className="px-3 pt-2 text-xs text-ink-3">
        {humanize(gstn.note)}{gstn.received ? ` Fetched ${date(gstn.received)}.` : ""} A liability difference is corrected
        through GSTR-1A before filing; an ITC difference is GSTR-2B against the books.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-3 py-2 text-left font-semibold">Table</th>
              {["Books", "GSTN", "GSTN − books"].map((c) => <th key={c} className="px-3 py-2 text-right font-semibold">{c}</th>)}
              <th className="px-3 py-2 text-left font-semibold">State</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map(([k, t]) => {
              const d = tax(t.difference);
              return (
                <tr key={k}>
                  <td className="px-3 py-1.5 text-xs text-ink-2">{TABLE_LABEL[k] ?? GSTN_LABEL[k] ?? k}</td>
                  <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums">{t.books ? amount(tax(t.books)) : <span className="text-ink-3">not known</span>}</td>
                  <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums">{t.gstn ? amount(tax(t.gstn)) : <span className="text-ink-3">not known</span>}</td>
                  <td className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${d != null && Math.abs(d) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>{d == null ? "—" : amount(d)}</td>
                  <td className="px-3 py-1.5"><TableChip label={TABLE_STATE_LABEL[t.state] ?? t.state} state={t.state} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** Every figure of the prepared return is zero: nothing posted for the period yet. */
function isEmpty(d: Gstr3bPrepare) {
  const figures = (value: unknown): boolean =>
    typeof value === "number" ? value !== 0 : Array.isArray(value) ? value.some(figures)
      : value != null && typeof value === "object" ? Object.values(value).some(figures) : false;
  return !figures([d["3.1"], d["3.1.1"], d["3.2"], d["4"], d["5"], d["6.1"]]);
}

/** What to do before filing the period: reversals to book, bills to claim, missed bills to claim late in it. */
function Warnings({ list, shell }: { list: Warning[]; shell: GstShell }) {
  if (!list.length) return null;
  return (
    <section className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100"
      aria-label="Before filing">
      <h4 className="flex items-center gap-1.5 font-semibold"><Icon name="alert" className="h-4 w-4" /> Before filing</h4>
      <ul className="mt-1 space-y-1">
        {list.map((w, i) => (
          <li key={`${w.text}|${i}`} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
            <span className="min-w-0 flex-1 basis-56"><CodedText text={w.text} /></span>
            {w.link && (
              <Link className="btn h-7 shrink-0 px-2 text-xs" to={shell.to(w.link)}>
                Open {PAGE_LABEL[w.link.page] ?? w.link.page} <Icon name="arrowRight" className="h-3 w-3" />
              </Link>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

interface Section {
  title: string;
  columns: string[];
  /** path: the line's key in the prepared return's `drill`; shown: the line as the server's breakup totals it. */
  rows: { label: string; values: (number | null | undefined)[]; strong?: boolean; path?: string; shown?: Shown | null }[];
}

function SectionTable({ section: s, drill }: { section: Section; drill?: Drill }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[480px] text-xs">
        <thead className="bg-sunken/60">
          <tr className="caps">
            <th className="px-3 py-1.5 text-left font-semibold" />
            {s.columns.map((c) => <th key={c} className="px-2 py-1.5 text-right font-semibold">{c}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {s.rows.map((r, i) => (
            <tr key={`${r.label}|${i}`} className={r.strong ? "font-semibold" : ""}>
              <td className="px-3 py-1.5 text-ink-2">{r.label}</td>
              {r.values.map((v, j) => {
                const d = v && r.path ? drillOf(drill, r.path) : undefined;
                return (
                  <td key={j} className={`whitespace-nowrap px-2 py-1.5 text-right tabular-nums ${v ? "" : "text-ink-3"}`}>
                    {d ? <Figure drill={d} shown={r.shown} label={`${s.title}: ${r.label}`}>{amount(v)}</Figure> : amount(v)}
                  </td>
                );
              })}
            </tr>
          ))}
          {!s.rows.length && <tr><td colSpan={s.columns.length + 1} className="px-3 py-4 text-center text-ink-3">Nothing to report.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

const HEAD_COLS = HEADS.map((h) => HEAD_LABEL[h]);
const hv = (h: Partial<Heads> | null | undefined) => HEADS.map((k) => h?.[k]);
const tv = (h: Partial<TaxableHeads> | null | undefined) => [h?.taxable, ...hv(h)];
const LABEL_4D: Record<string, string> = {
  RUL: "4(D)(1) ITC reclaimed (reversed earlier)",
  OTH: "4(D)(2) Ineligible ITC: place-of-supply restriction (section 17(5) / PoS)",
};

/** The figures to file, table by table, in the return's own order and words. */
function prepareSections(d: Gstr3bPrepare): Section[] {
  const s31 = d["3.1"];
  const s311 = d["3.1.1"];
  const s32 = d["3.2"];
  const t4 = d["4"];
  const s5 = d["5"];
  const s61 = d["6.1"];
  const pos = (label: string, list: PosRow[] | undefined, category: string) =>
    (list ?? []).map((r) => ({
      label: `${label} · ${placeOfSupply(r.pos)}`, values: [r.taxable, r.igst], path: `3.2.${category}.${r.pos}`, shown: { taxable: r.taxable, igst: r.igst },
    }));
  const sections: Section[] = [];
  if (s31) {
    sections.push({ title: "3.1 Outward and reverse-charge supplies", columns: ["Taxable", ...HEAD_COLS], rows: [
      { label: "(a) Outward taxable supplies (not zero-rated, nil-rated or exempt)", values: tv(s31.a), path: "3.1.a", shown: s31.a },
      { label: "(b) Zero-rated supplies", values: tv(s31.b), path: "3.1.b", shown: s31.b },
      { label: "(c) Nil-rated and exempt supplies", values: [s31.c?.taxable, null, null, null, null], path: "3.1.c", shown: { taxable: s31.c?.taxable } },
      { label: "(d) Inward supplies liable to reverse charge", values: tv(s31.d), path: "3.1.d", shown: s31.d },
      { label: "(e) Non-GST outward supplies", values: [s31.e?.taxable, null, null, null, null], path: "3.1.e", shown: { taxable: s31.e?.taxable } },
    ] });
  }
  if (s311) {
    sections.push({ title: "3.1.1 Supplies through e-commerce operators (section 9(5))", columns: ["Taxable", ...HEAD_COLS], rows: [
      { label: "(i) Supplies on which the operator pays the tax", values: tv(s311.i), path: "3.1.1.i", shown: s311.i },
      { label: "(ii) Supplies made through an operator who pays the tax", values: tv(s311.ii), path: "3.1.1.ii", shown: s311.ii },
    ] });
  }
  if (s32) {
    sections.push({ title: "3.2 Inter-state supplies to unregistered, composition and UIN holders", columns: ["Taxable", "IGST"], rows: [
      ...pos("Unregistered persons", s32.unreg, "unreg"), ...pos("Composition taxpayers", s32.comp, "comp"), ...pos("UIN holders", s32.uin, "uin"),
    ] });
  }
  if (t4) {
    sections.push({ title: "4 ITC (from the claim register)", columns: HEAD_COLS, rows: [
      ...ROWS_4A.map((r) => ({ label: LABEL_4A[r], values: hv(t4.A?.[r]), path: `4.A.${r}`, shown: t4.A?.[r] })),
      ...ROWS_4B.map((r) => ({ label: LABEL_4B[r], values: hv(t4.B?.[r]), path: `4.B.${r}`, shown: t4.B?.[r] })),
      { label: "4(C) Net ITC available (A − B)", values: hv(t4.C), strong: true, path: "4.C", shown: t4.C },
      ...ROWS_4B.map((r) => ({ label: LABEL_4D[r], values: hv(t4.D?.[r]), path: `4.D.${r}`, shown: t4.D?.[r] })),
    ] });
  }
  if (s5) {
    sections.push({ title: "5 Exempt, nil-rated and non-GST inward supplies", columns: ["Inter-state", "Intra-state"], rows: [
      { label: "From composition suppliers, exempt and nil-rated", values: [s5.gst?.inter, s5.gst?.intra], path: "5.gst", shown: { taxable: (s5.gst?.inter ?? 0) + (s5.gst?.intra ?? 0) } },
      { label: "Non-GST supplies", values: [s5.nongst?.inter, s5.nongst?.intra], path: "5.nongst", shown: { taxable: (s5.nongst?.inter ?? 0) + (s5.nongst?.intra ?? 0) } },
    ] });
  }
  if (s61) {
    sections.push({ title: "6.1 Payment of tax", columns: HEAD_COLS, rows: [
      { label: "Tax payable, other than reverse charge", values: hv(s61.liability?.other), path: "6.1.liability.other", shown: s61.liability?.other },
      { label: "Tax payable under reverse charge", values: hv(s61.liability?.rcm), path: "6.1.liability.rcm", shown: s61.liability?.rcm },
      { label: "Credit available", values: hv(s61.itc_available), path: "6.1.itc_available", shown: s61.itc_available },
      ...HEADS.map((h) => ({ label: `${HEAD_LABEL[h]} credit to use against`, values: hv(s61.itc_use?.[h]), path: `6.1.itc_use.${h}`, shown: s61.itc_use?.[h] })),
      { label: "To pay in cash, other than reverse charge", values: hv(s61.cash?.other), strong: true, path: "6.1.cash.other", shown: s61.cash?.other },
      { label: "To pay in cash, reverse charge (cash only)", values: hv(s61.cash?.rcm), strong: true, path: "6.1.cash.rcm", shown: s61.cash?.rcm },
    ] });
  }
  return sections;
}

/** A notified extension of the due date: days late, interest and late fee are worked out from it. */
function DueDateDialog({ shell, period: p, onClose }: { shell: GstShell; period: Gstr3bPeriod; onClose: () => void }) {
  const [value, setValue] = useState(p.due_date ?? "");
  const clear = !value;
  return (
    <ConfirmDialog title={`Due date of GSTR-3B ${periodLabel(p.period)}`} confirm={clear ? "Clear the override" : "Use this due date"}
      disabled={!clear && !/^\d{4}-\d{2}-\d{2}$/.test(value)} onClose={onClose}
      run={async () => {
        const row = await setDueDate(p.gstin, "GSTR-3B", p.period, value);
        const now = row?.due_date ?? (clear ? null : value);
        shell.notify({ tone: "good", text: clear
          ? `The due date override of GSTR-3B ${periodLabel(p.period)} (${p.gstin}) is cleared${now ? `: due ${date(now)} again` : ""}.`
          : `GSTR-3B ${periodLabel(p.period)} of ${p.gstin} is now due ${date(now)}: days late, interest and late fee follow it.` });
        shell.refresh();
      }}>
      <p className="text-ink-2">
        Use this only for a due date the government extended by notification. Days late, interest and the late fee of the
        period are worked out from it. Now: <b>{p.due_date ? date(p.due_date) : "—"}</b>.
      </p>
      <label className="mt-3 block space-y-1">
        <span className="caps">Due date</span>
        <input type="date" className="field w-full" value={value} onChange={(e) => setValue(e.target.value)} />
        <span className="block text-xs text-ink-3">Leave it empty to clear an override and go back to the date in law.</span>
      </label>
    </ConfirmDialog>
  );
}

type HandRow = { path: [string, string?]; label: string };
const HAND_ROWS: Record<"5.1" | "6.1", HandRow[]> = {
  "5.1": [{ path: ["interest"], label: "Interest" }, { path: ["late_fee"], label: "Late fee" }],
  "6.1": [
    { path: ["liability", "other"], label: "Tax payable, other than reverse charge" },
    { path: ["liability", "rcm"], label: "Tax payable under reverse charge" },
    { path: ["itc", "igst"], label: "IGST credit used against" },
    { path: ["itc", "cgst"], label: "CGST credit used against" },
    { path: ["itc", "sgst"], label: "SGST credit used against" },
    { path: ["itc", "cess"], label: "Cess credit used against" },
    { path: ["cash", "tax"], label: "Tax paid in cash" },
    { path: ["cash", "interest"], label: "Interest paid in cash" },
    { path: ["cash", "late_fee"], label: "Late fee paid in cash" },
  ],
};

/** Table 5.1 or 6.1 typed from the filed return, when the portal's summary could not be read. */
function HandDialog({ shell, period: p, table, onClose }: { shell: GstShell; period: Gstr3bPeriod; table: "5.1" | "6.1"; onClose: () => void }) {
  const rows = HAND_ROWS[table];
  const [grid, setGrid] = useState<Record<string, Record<string, string>>>(() =>
    Object.fromEntries(rows.map((r) => [r.path.join("."), Object.fromEntries(HEADS.map((h) => [h, ""]))])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valueOf = (text: string) => (text.trim() === "" ? 0 : Number(text.replace(/,/g, "")));
  const invalid = rows.some((r) => HEADS.some((h) => Number.isNaN(valueOf(grid[r.path.join(".")][h]))));
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body: Record<string, unknown> = {};
      for (const r of rows) {
        const heads = Object.fromEntries(HEADS.map((h) => [h, valueOf(grid[r.path.join(".")][h])])) as Heads;
        const [a, b] = r.path;
        if (b) body[a] = { ...((body[a] as Record<string, Heads>) ?? {}), [b]: heads };
        else body[a] = heads;
      }
      const row = await setFiledTables(p.gstin, p.period, { [table]: body } as HandTables);
      shell.notify({ tone: "good", text: `Table ${table} of GSTR-3B ${periodLabel(p.period)} saved${row?.status ? `: the period is now ${row.status}` : ""}.` });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog wide title={`Table ${table} by hand · ${periodLabel(p.period)} · ${p.gstin}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={busy || invalid}>{busy ? "Saving…" : "Save"}</button>
      </>
    }>
      <p className="mb-3 text-ink-2">
        Type the figures exactly as filed in Table {table} of GSTR-3B, in rupees. Empty means zero.
        {table === "6.1" && " A credit row is the credit used: each column is the tax it paid."}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] text-sm">
          <thead>
            <tr className="caps">
              <th className="py-1.5 pr-2 text-left font-semibold" />
              {HEADS.map((h) => <th key={h} className="px-1 py-1.5 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const key = r.path.join(".");
              return (
                <tr key={key}>
                  <td className="py-1 pr-2 text-xs text-ink-2">{r.label}</td>
                  {HEADS.map((h) => {
                    const bad = Number.isNaN(valueOf(grid[key][h]));
                    return (
                      <td key={h} className="px-1 py-1">
                        <input className={`field h-8 w-full text-right tabular-nums ${bad ? "border-rose-400" : ""}`} inputMode="decimal"
                          aria-label={`${r.label} ${HEAD_LABEL[h]}`} value={grid[key][h]}
                          onChange={(e) => setGrid((g) => ({ ...g, [key]: { ...g[key], [h]: e.target.value } }))} />
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <ErrorText>{invalid ? "Every figure must be a number." : error}</ErrorText>
    </Dialog>
  );
}
