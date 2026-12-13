// Reversals: every reversal of input tax credit the law requires, with its state. Rule 37 (unpaid 180 days after
// the invoice), Rule 37A (the supplier's GSTR-3B not filed), Rules 42/43 (common credit against exempt turnover)
// and Section 17(5) (booked by India Compliance itself, shown for information). Due rows are booked as a DRAFT
// "Reversal Of ITC" journal entry that someone checks and submits in Desk; reclaims likewise.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, bookReclaim, bookReversal, getGstr3bPeriods, getReversals, getRule42, type Heads, type ReadyBoot, type ReversalRow,
  type DrillRef, type Reclaimable as ReclaimableData, type ReversalTotal, type Reversals as ReversalsData, type Rule42,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import {
  BADGE, HEAD_LABEL, amount, count, deskUrl, financialYear, humanize, isBill, periodKey, periodLabel, periodsBetween, rupees, taxOf,
  type Tone,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, PageHead, Tabs, oneGstin, usePeriodFilter, periodChip } from "../../gst/ui";

type Tab = "due" | "booked" | "reclaim due" | "reclaimed" | "all";
const TABS: [Tab, string, Tone | undefined][] = [
  ["due", "Due", "bad"], ["booked", "Booked", undefined], ["reclaim due", "Reclaim due", "warn"], ["reclaimed", "Reclaimed", undefined],
  ["all", "All", undefined],
];
const TAB_CAPTION: Record<Tab, string> = {
  due: "Reversals the law requires and the books do not have yet. Tick rows of one rule, GSTIN and period, then book them.",
  booked: "Reversals booked: a journal entry “Reversal Of ITC” carries them (a draft one counts once submitted).",
  "reclaim due": "Reversed credit that can come back: the bill is paid now, or the supplier has filed. Tick them, then book the reclaim.",
  reclaimed: "Reversed credit taken back with a journal entry “Reclaim of ITC Reversal”.",
  all: "Every reversal, whatever its state.",
};

type RuleKey = "" | "37" | "37A" | "42" | "17(5)";
const RULES: [RuleKey, string][] = [["", "Every rule"], ["37", "Rule 37"], ["37A", "Rule 37A"], ["42", "Rules 42/43"], ["17(5)", "17(5)"]];
const RULE_HELP: Record<string, string> = {
  "37": "Rule 37: credit on a bill not paid within 180 days of its date is reversed in proportion to what is unpaid, and reclaimed once paid.",
  "37A": "Rule 37A: credit on a bill whose supplier has not filed GSTR-3B for its period by 30 September of the next year is reversed by 30 November.",
  "42": "Rules 42/43: credit used for both taxable and exempt supplies is reversed in the share of exempt turnover, month by month, trued up after the year.",
  "17(5)": "Section 17(5): blocked credit (such as motor vehicles, food, personal use). India Compliance books it on the bill itself: shown here for information.",
};

/** A row's rule as a filter key: "Rule 37A" → "37A", "Rule 43" → "42", "17(5)" → "17(5)". */
function ruleKey(rule: string): RuleKey {
  const r = rule.replace(/^Rules?\s*/i, "").trim();
  if (r === "43" || r.startsWith("42")) return "42";
  if (r === "37A" || r === "37" || r === "17(5)") return r;
  return "" as RuleKey;
}

const STATE_TONE: Record<string, Tone> = { due: "bad", booked: "good", "reclaim due": "warn", reclaimed: "muted" };
const rowKey = (r: ReversalRow) => `${r.rule}|${r.gstin}|${r.reference_name ?? ""}|${r.period_due ?? ""}|${r.state}`;

/** A reversal to book: bills (Rules 37 / 37A) or common-credit months (Rules 42/43), posted in an open period. */
type Dialog = { kind: "reverse"; rule: string; gstin: string; rows: ReversalRow[]; tax: Heads; months?: string[] }
  | { kind: "reclaim"; rows: ReversalRow[] };

export default function Reversals() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS.map((t) => t[0]) as string[]).includes(params.get("tab") ?? params.get("state") ?? "")
    ? ((params.get("tab") ?? params.get("state")) as Tab) : "due";
  const rule: RuleKey = (RULES.map((r) => r[0]) as string[]).includes(ruleKey(params.get("rule") ?? "") || (params.get("rule") ?? ""))
    ? (ruleKey(params.get("rule") ?? "") || (params.get("rule") as RuleKey)) : "";
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // The rows the table shows (its search and column filters): Book acts on the ticked ones among them only.
  const [shownKeys, setShownKeys] = useState<Set<string> | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [made, setMade] = useState<{ je: string; what: string } | null>(null);
  // Opened from a month close step: the reversals of that GSTR-3B period only (the period each is due in).
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getReversals(gstin || undefined, undefined, "all")), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => (loaded.data?.rows ?? []).filter((r) => only.has(r.period_due)), [loaded.data, only.has]);
  const inRule = useMemo(() => all.filter((r) => !rule || ruleKey(r.rule) === rule), [all, rule]);
  const rows = useMemo(() => inRule.filter((r) => tab === "all" || r.state === tab), [inRule, tab]);
  const columns = useMemo(() => reversalColumns(), []);
  const search = useCallback((r: ReversalRow) => [r.rule, r.reference_name, r.supplier, r.gstin, r.journal_entry, r.why].join(" "), []);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const set = (values: Record<string, string>) => {
    setSelected(new Set());
    setParams((p) => {
      const n = new URLSearchParams(p);
      for (const [key, value] of Object.entries(values)) {
        if (value) n.set(key, value);
        else n.delete(key);
      }
      n.delete("state");
      return n;
    }, { replace: true });
  };
  // Ticked and shown: what Book acts on. A row ticked, then hidden by the search or a filter, keeps its tick but is
  // left out, and the bar says so.
  const tickedAll = rows.filter((r) => selected.has(rowKey(r)));
  const ticked = tickedAll.filter((r) => !shownKeys || shownKeys.has(rowKey(r)));
  // Not bookable: 17(5) (India Compliance books it) and a due row that already has a draft journal entry.
  const bookable = new Set(rows.filter((r) => ruleKey(r.rule) !== "17(5)" && !(r.state === "due" && r.journal_entry)).map(rowKey));
  const selectable = !!boot.can_act && (tab === "due" || tab === "reclaim due");
  // The notes of the rule shown: none, no box.
  const notes = (loaded.data?.notes ?? []).filter((n) => !rule || ruleKey(n.rule) === rule);

  return (
    <div className="space-y-5">
      <PageHead title="Reversals" caption="Every reversal of input tax credit the law requires, booked or not, and the credit that can come back."
        range shown={loaded.data && (only.active || rule) ? [inRule.length, loaded.data.rows.length] : null}
        filters={[periodChip(only), !!rule && { key: "rule", label: <>Rule: {RULES.find(([k]) => k === rule)?.[1] ?? rule}</>, params: ["rule"], title: "Every rule" }]}>
      </PageHead>

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Rule">
        <span className="caps mr-1">Rule</span>
        {RULES.map(([key, label]) => (
          <button key={key} aria-pressed={rule === key} onClick={() => set({ rule: key })}
            className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${rule === key ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`}>
            {label} <span className="tabular-nums opacity-70">{loaded.data ? count(all.filter((r) => !key || ruleKey(r.rule) === key).length) : ""}</span>
          </button>
        ))}
      </div>
      {rule && <p className="-mt-2 text-sm text-ink-2">{RULE_HELP[rule]}</p>}

      {rule === "42" && <Rule42Panel shell={shell} boot={boot} onBook={(d) => setDialog(d)} />}

      {loaded.data?.reclaimable && loaded.data.reclaimable.amount > 0 && (
        <Reclaimable data={loaded.data.reclaimable} active={tab === "reclaim due"} onOpen={() => set({ tab: "reclaim due" })} />
      )}

      <Tabs label="Reversals by state" value={tab} onChange={(t) => set({ tab: t })}
        tabs={TABS.map(([key, label, tone]) => ({ key, label, tone, count: loaded.data ? (key === "all" ? inRule.length : inRule.filter((r) => r.state === key).length) : undefined }))} />
      <p className="-mt-2 text-sm text-ink-2">{TAB_CAPTION[tab]}</p>

      {made && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200" role="status">
          <Icon name="check" />
          <span className="min-w-0 flex-1">
            Draft journal entry <b>{made.je}</b> ({made.what}) is made. It counts once someone checks and submits it in Desk.
          </span>
          <a className="btn" href={deskUrl("Journal Entry", made.je)} target="_blank" rel="noreferrer">Open it in Desk <Icon name="external" className="h-3.5 w-3.5" /></a>
          <button className="rounded-md p-0.5 opacity-70 hover:opacity-100" onClick={() => setMade(null)} aria-label="Dismiss"><Icon name="close" /></button>
        </div>
      )}

      {notes.length > 0 && (
        <section className="space-y-1 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          {notes.map((n, i) => (
            <p key={i}>
              {humanize(n.message)}
              {n.bills.length > 0 && <span className="block text-xs opacity-80">{n.bills.slice(0, 8).join(", ")}{n.count > 8 ? ` and ${count(n.count - 8)} more` : ""}</span>}
            </p>
          ))}
        </section>
      )}

      {loaded.data && (only.active
        ? <Totals totals={totalsOf(all)} tab={tab} rule={rule} scope={`Totals of the rows shown (${only.period ? only.label : "the period chosen"})`} />
        : <Totals totals={loaded.data.totals ?? []} tab={tab} rule={rule} scope="Totals for every period" />)}

      {selectable && tickedAll.length > 0 && (
        <ActionBar tab={tab} rows={ticked} hidden={tickedAll.length - ticked.length} onClear={() => setSelected(new Set())} onDialog={setDialog} />
      )}

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel">
          <DataTable searchParam="q" rows={rows} columns={columns} rowKey={rowKey} search={search} searchPlaceholder="Bill, supplier, journal entry"
            csvName={`gst-reversals-${tab.replace(/ /g, "-")}${gstin ? `-${gstin}` : ""}${only.period ? `-${only.period}` : ""}.csv`}
            resetKey={`${tab}|${rule}|${only.label}`}
            onRowClick={(r) => r.reference_doctype && r.reference_name && isBill(r.reference_doctype) && shell.openBill({ doctype: r.reference_doctype, name: r.reference_name })}
            selection={selectable ? { selected, onChange: (next) => setSelected(new Set([...next].filter((k) => bookable.has(k)))) } : undefined}
            onShown={setShownKeys}
            empty={`${{ due: "No reversal is due", booked: "No reversal is booked", "reclaim due": "Nothing to reclaim", reclaimed: "Nothing reclaimed", all: "No reversal" }[tab]}${only.period ? ` in ${only.label}` : ""}.`}
            minWidth="1300px" />
        </section>
      )}

      {dialog?.kind === "reverse" && (
        <ReverseDialog shell={shell} dialog={dialog} onClose={() => setDialog(null)}
          onMade={(je, what) => { setMade({ je, what }); setSelected(new Set()); }} />
      )}
      {dialog?.kind === "reclaim" && (
        <ReclaimDialog shell={shell} rows={dialog.rows} onClose={() => setDialog(null)}
          onMade={(je) => { setMade({ je, what: "reclaim" }); setSelected(new Set()); }} />
      )}
    </div>
  );
}

/** "2025-2026" or "2025-26" → "FY 2025-26". */
const fyLabel = (fy: string) => {
  const m = /^(\d{4})-(\d{2}|\d{4})$/.exec(fy.trim());
  return m ? `FY ${m[1]}-${m[2].slice(-2)}` : fy;
};

/** Reversed credit that can come back now, every period (last year's too), by financial year: one click lists it. */
function Reclaimable({ data, active, onOpen }: { data: ReclaimableData; active: boolean; onOpen: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <button type="button" onClick={onOpen} aria-pressed={active}
        title="Reversed credit that can be taken back now (bill paid, supplier filed): every period, last year's too"
        className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium ring-1 ring-inset transition-colors ${
          active ? "bg-accent text-white ring-accent" : BADGE.warn}`}>
        <Icon name="undo" className="h-3.5 w-3.5" /> Reclaimable <span className="tabular-nums">{rupees(data.amount)}</span>
        <span className="tabular-nums opacity-80">· {count(data.count)}</span>
      </button>
      {data.by_fy.length > 0 && (
        <span className="text-xs tabular-nums text-ink-2">
          {data.by_fy.map((y, i) => (
            <span key={y.fy}>{i > 0 && " · "}{fyLabel(y.fy)} <b className="font-semibold">{rupees(y.amount)}</b> <span className="text-ink-3">({count(y.count)})</span></span>
          ))}
        </span>
      )}
    </div>
  );
}

const billOf = (r: ReversalRow) => `${ruleKey(r.rule)}|${r.reference_doctype ?? ""}|${r.reference_name ?? ""}`;
const sumHeads = (list: Heads[]) => {
  const t: Heads = { igst: 0, cgst: 0, sgst: 0, cess: 0 };
  for (const h of list) for (const k of HEADS) t[k] += h[k] ?? 0;
  return t;
};
const never = <T,>() => new Promise<T>(() => {});

/** Book a reversal: posted in an open GSTR-3B period (never into a filed one), the latest open one by default. The
 * periods and the amount are worked out live (live=1), not taken from the page's cached answer: Rules 37 / 37A the
 * ticked bills still due, Rules 42 / 43 the month's difference now. */
function ReverseDialog({ shell, dialog: d, onClose, onMade }: {
  shell: GstShell; dialog: Extract<Dialog, { kind: "reverse" }>; onClose: () => void; onMade: (je: string, what: string) => void;
}) {
  const periods = useGstLoad(() => getGstr3bPeriods(d.gstin, true), `${d.gstin}|live`, { track: false });
  const open = useMemo(() => (periods.data ?? []).filter((p) => p.gstin === d.gstin && !p.filed).map((p) => p.period)
    .sort((a, b) => periodKey(b).localeCompare(periodKey(a))), [periods.data, d.gstin]);
  const [chosen, setChosen] = useState("");
  const post = chosen || open[0] || "";
  const common = ruleKey(d.rule) === "42";
  // Rules 42/43: the months whose common credit is reversed; Rules 37 / 37A: the bills.
  const asked = d.months ?? [...new Set(d.rows.map((r) => r.period_due).filter(Boolean) as string[])];
  const fy = common && asked[0] ? financialYear(asked[0]).from.slice(2) : "";
  const rule42 = useGstLoad(() => (common && fy ? getRule42(d.gstin, `${fy}-${Number(fy) + 1}`, true) : never<Rule42>()),
    `${d.gstin}|${fy}|live`, { track: false });
  const due = useGstLoad(() => (common ? never<ReversalsData>() : getReversals(d.gstin, undefined, "due", true)),
    `${d.gstin}|${d.rule}|live`, { track: false });
  const live = common ? rule42 : due;
  // Still due now: the ticked bills found due in the live answer, or the months with more to reverse.
  const stillRows = useMemo(() => {
    if (common || !due.data) return [];
    const now = new Map(due.data.rows.filter((r) => r.state === "due").map((r) => [billOf(r), r]));
    return d.rows.map((r) => now.get(billOf(r))).filter((r): r is ReversalRow => !!r);
  }, [common, due.data, d.rows]);
  const stillMonths = useMemo(() => (rule42.data?.months ?? [])
    .filter((m) => asked.includes(m.period) && m.state === "due" && m.difference && taxOf(m.difference) > 0), [rule42.data, asked]);
  const months = stillMonths.map((m) => m.period);
  const tax = common ? sumHeads(stillMonths.map((m) => m.difference!)) : sumHeads(stillRows);
  const gone = common ? asked.length - months.length : d.rows.length - stillRows.length;
  const ready = !!live.data && (common ? months.length > 0 : stillRows.length > 0);
  return (
    <ConfirmDialog title={`Book a reversal · ${d.rule} · ${d.gstin}`} confirm="Make the draft journal entry" disabled={!post || !ready} onClose={onClose}
      run={async () => {
        const items = common
          ? months.map((p) => ({ period: p }))
          : stillRows.filter((r) => r.reference_doctype && r.reference_name).map((r) => ({ doctype: r.reference_doctype!, name: r.reference_name! }));
        const result = await bookReversal(d.rule, d.gstin, items, post);
        onMade(result.journal_entry, `${d.rule}, in GSTR-3B ${periodLabel(post)}`);
        shell.notify({ tone: "good", text: `Draft journal entry ${result.journal_entry} made: check and submit it in Desk.` });
        shell.refresh();
      }}>
      <p>
        Make a <b>draft</b> journal entry “Reversal Of ITC” for <span className="tabular-nums">{d.gstin}</span> reversing{" "}
        {live.data ? <><b>{rupees(taxOf(tax))}</b> of credit ({headsText(tax)}), worked out now</> : <span className="text-ink-3">the credit still due (working it out now…)</span>}?
      </p>
      {live.error && <p className="mt-2 text-rose-700 dark:text-rose-400">{humanize(live.error)}</p>}
      {live.data && gone > 0 && (
        <p className="mt-2 text-amber-700 dark:text-amber-400">
          {common ? `${count(gone)} of the months ${gone === 1 ? "has" : "have"} nothing more to reverse now`
            : `${count(gone)} of the ticked bills ${gone === 1 ? "is" : "are"} no longer due`}: left out.
        </p>
      )}
      <label className="mt-3 block space-y-1">
        <span className="caps">Post in GSTR-3B period</span>
        <select className="field w-full" value={post} onChange={(e) => setChosen(e.target.value)} disabled={!open.length}>
          {open.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
        </select>
        <span className="block text-xs text-ink-3">
          {periods.error ? humanize(periods.error) : !periods.data ? "Finding the open periods…"
            : open.length ? "Only open returns: a filed GSTR-3B cannot take it. Dated the last day of the period." : "No open GSTR-3B period of this GSTIN."}
        </span>
      </label>
      <div className="mt-3">
        <div className="caps mb-1">{common ? "Months of common credit" : `${count(stillRows.length)} ${stillRows.length === 1 ? "bill" : "bills"}`}</div>
        <ul className="max-h-40 space-y-0.5 overflow-y-auto text-xs">
          {common
            ? stillMonths.map((m) => <li key={m.period} className="flex justify-between gap-3"><span>Due in GSTR-3B {periodLabel(m.period)}</span><span className="tabular-nums text-ink-3">{rupees(taxOf(m.difference!))}</span></li>)
            : stillRows.slice(0, 50).map((r) => (
              <li key={rowKey(r)} className="flex justify-between gap-3">
                <span className="min-w-0 truncate">{r.reference_name}{r.supplier_name ? ` · ${r.supplier_name}` : ""}</span>
                <span className="shrink-0 tabular-nums text-ink-3">due {periodLabel(r.period_due)} · {rupees(taxOf(r))}</span>
              </li>
            ))}
          {!common && stillRows.length > 50 && <li className="text-ink-3">and {count(stillRows.length - 50)} more</li>}
        </ul>
      </div>
      <p className="mt-3 text-ink-2">
        Nothing is submitted here: someone must open the draft in Desk, check it and submit it. The reversal counts as booked
        once it is submitted.
      </p>
    </ConfirmDialog>
  );
}

const headsText = (h: Heads) => HEADS.filter((k) => h[k]).map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(", ") || "no tax";

/** Book a reclaim of the ticked reversals: the amount taken back is worked out live (live=1) from the reversals still
 * reclaim due, not from the page's cached answer. */
function ReclaimDialog({ shell, rows, onClose, onMade }: { shell: GstShell; rows: ReversalRow[]; onClose: () => void; onMade: (je: string) => void }) {
  const gstins = [...new Set(rows.map((r) => r.gstin))];
  const live = useGstLoad(() => getReversals(gstins.length === 1 ? gstins[0] : shell.gstin || undefined, undefined, "reclaim", true),
    `${gstins.join(",")}|reclaim|live`, { track: false });
  const still = useMemo(() => {
    if (!live.data) return [];
    const now = new Map(live.data.rows.filter((r) => r.state === "reclaim due" && r.register).map((r) => [r.register!, r]));
    return rows.map((r) => (r.register ? now.get(r.register) : undefined)).filter((r): r is ReversalRow => !!r);
  }, [live.data, rows]);
  const unnamed = rows.some((r) => !r.register);
  const gone = rows.length - still.length;
  return (
    <ConfirmDialog title={`Book a reclaim · ${count(rows.length)} ${rows.length === 1 ? "reversal" : "reversals"}`} confirm="Make the draft journal entry"
      disabled={unnamed || !still.length} onClose={onClose}
      run={async () => {
        const result = await bookReclaim(still.map((r) => r.register!));
        onMade(result.journal_entry);
        shell.notify({ tone: "good", text: `Draft journal entry ${result.journal_entry} made: check and submit it in Desk.` });
        shell.refresh();
      }}>
      <p>
        Make a <b>draft</b> journal entry “Reclaim of ITC Reversal” taking back{" "}
        {live.data ? <><b>{rupees(still.reduce((t, r) => t + taxOf(r), 0))}</b> of reversed credit, worked out now</> : <span className="text-ink-3">the reversed credit (working it out now…)</span>}?
      </p>
      {live.error && <p className="mt-2 text-rose-700 dark:text-rose-400">{humanize(live.error)}</p>}
      {live.data && gone > 0 && !unnamed && (
        <p className="mt-2 text-amber-700 dark:text-amber-400">{count(gone)} of the ticked reversals {gone === 1 ? "is" : "are"} no longer reclaim due: left out.</p>
      )}
      <p className="mt-2 text-ink-2">Nothing is submitted here: someone must open the draft in Desk, check it and submit it.</p>
      {unnamed && <p className="mt-2 text-rose-700 dark:text-rose-400">A ticked row names no reversal to reclaim: it cannot be booked from here.</p>}
    </ConfirmDialog>
  );
}

/** What the ticked rows can become: one reversal per rule and GSTIN, posted in an open period; reclaims together. */
/** `rows`: ticked and shown, what Book acts on; `hidden`: ticked rows the search or a filter hides, left out. */
function ActionBar({ tab, rows, hidden, onClear, onDialog }: {
  tab: Tab; rows: ReversalRow[]; hidden: number; onClear: () => void; onDialog: (d: Dialog) => void;
}) {
  const groups = new Set(rows.map((r) => `${r.rule}|${r.gstin}`));
  const one = groups.size === 1 ? rows[0] : null;
  const tax = rows.reduce((t, r) => ({ igst: t.igst + r.igst, cgst: t.cgst + r.cgst, sgst: t.sgst + r.sgst, cess: t.cess + r.cess }), { igst: 0, cgst: 0, sgst: 0, cess: 0 });
  return (
    <div className="sticky top-16 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-accent/30 bg-surface px-3 py-2 shadow-pop" role="status">
      <span className="text-sm font-medium">
        {rows.length ? <>{count(rows.length)} ticked{hidden ? " and shown" : ""} · {rupees(taxOf(tax))}</> : "No ticked row is shown"}
      </span>
      {tab === "due" && rows.length > 0 && (
        one
          ? <button className="btn-primary" onClick={() => onDialog({ kind: "reverse", rule: one.rule, gstin: one.gstin, rows, tax })}>Book reversal…</button>
          : <span className="text-xs text-amber-700 dark:text-amber-400">Tick rows of one rule and one GSTIN: one journal entry each.</span>
      )}
      {tab === "reclaim due" && rows.length > 0 && <button className="btn-primary" onClick={() => onDialog({ kind: "reclaim", rows })}>Book reclaim</button>}
      <button className="ml-auto text-xs text-ink-3 hover:text-ink" onClick={onClear}>Clear</button>
      {hidden > 0 && (
        <span className="basis-full text-xs text-amber-700 dark:text-amber-400">
          {count(hidden)} {rows.length ? "more " : ""}ticked {hidden === 1 ? "row is" : "rows are"} hidden by the search or a filter: left out. Clear the filter to
          book {hidden === 1 ? "it" : "them"} too.
        </span>
      )}
    </div>
  );
}

function reversalColumns(): Column<ReversalRow>[] {
  return [
    { key: "rule", label: "Rule", value: (r) => r.rule, render: (r) => <Badge tone="muted">{r.rule}</Badge> },
    {
      key: "bill", label: "Bill", value: (r) => r.reference_name ?? "", className: "whitespace-nowrap",
      render: (r) => r.reference_name && r.reference_doctype ? (
        <>
          <a className="inline-flex items-center gap-1 font-medium text-accent hover:underline" href={deskUrl(r.reference_doctype, r.reference_name)}
            target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
            {r.reference_name}<Icon name="external" className="h-3 w-3" />
          </a>
          {r.bill_no && <div className="text-xs text-ink-3">{r.bill_no}</div>}
        </>
      ) : <span className="text-xs text-ink-3">{ruleKey(r.rule) === "17(5)" ? "blocked credit of the period" : "common credit of the period"}</span>,
    },
    {
      key: "supplier", label: "Supplier", value: (r) => r.supplier_name ?? r.supplier ?? "",
      render: (r) => <div className="max-w-[12rem] truncate" title={r.supplier_name ?? r.supplier ?? ""}>{r.supplier_name ?? r.supplier ?? "—"}</div>,
    },
    { key: "gstin", label: "Our GSTIN", value: (r) => r.gstin, hidden: true },
    { key: "invoice_date", label: "Invoice date", value: (r) => r.invoice_date ?? "", render: (r) => <span className="whitespace-nowrap">{date(r.invoice_date)}</span> },
    { key: "day_180", label: "Day 180", value: (r) => r.day_180 ?? "", render: (r) => <span className="whitespace-nowrap">{r.day_180 ? date(r.day_180) : "—"}</span> },
    {
      key: "unpaid", label: "Unpaid at day 180", amount: true, value: (r) => r.unpaid ?? 0,
      render: (r) => (r.unpaid == null ? <span className="text-ink-3">—</span> : (
        <>
          <Amount value={r.unpaid} />
          {r.unpaid_today != null && r.unpaid_today !== r.unpaid && <div className="text-[11px] text-ink-3">today {amount(r.unpaid_today)}</div>}
        </>
      )),
    },
    { key: "unpaid_today", label: "Unpaid today", amount: true, value: (r) => r.unpaid_today ?? 0, hidden: true },
    ...HEADS.map((h): Column<ReversalRow> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
    {
      key: "total", label: "Reversal", amount: true, value: (r) => taxOf(r),
      render: (r) => {
        const d = taxOf(r) ? drillOf(r.drill, "amounts") : undefined;
        return <b>{d ? <Figure drill={d} shown={r} label={`${r.rule} reversal ${r.reference_name ?? periodLabel(r.period_due)}`}>{amount(taxOf(r))}</Figure> : <Amount value={taxOf(r)} />}</b>;
      },
    },
    { key: "period", label: "In GSTR-3B", value: (r) => r.period_due ?? "", csv: (r) => (r.period_due ? periodLabel(r.period_due) : ""), render: (r) => <span className="whitespace-nowrap">{periodLabel(r.period_due)}</span> },
    {
      key: "state", label: "State", value: (r) => (r.state === "due" && r.journal_entry ? "due (draft)" : r.state),
      render: (r) => (
        <>
          <Badge tone={STATE_TONE[r.state] ?? "muted"}>{r.state}</Badge>
          {r.state === "due" && r.severity && <div className="mt-0.5 text-[11px] text-ink-3">{r.severity === "red" ? "red: past its return" : "amber: before its return"}</div>}
        </>
      ),
    },
    {
      key: "je", label: "Journal entry", value: (r) => `${r.journal_entry ?? ""} ${r.reclaim_journal_entry ?? ""}`, className: "whitespace-nowrap",
      render: (r) => (
        <div className="space-y-0.5 text-xs">
          {r.state === "due" && r.journal_entry && (
            <div className="text-amber-700 dark:text-amber-400">draft {r.journal_entry}: submit it in Desk</div>
          )}
          {r.journal_entry && <JeLink name={r.journal_entry} label={r.state === "due" ? "draft" : "reversal"} />}
          {r.reclaim_journal_entry && <JeLink name={r.reclaim_journal_entry} label="reclaim" />}
          {!r.journal_entry && !r.reclaim_journal_entry && <span className="text-ink-3">—</span>}
        </div>
      ),
    },
    {
      key: "why", label: "Why", value: (r) => humanize(r.why), className: "min-w-[16rem]",
      render: (r) => (
        <div className="text-xs text-ink-2">
          {humanize(r.why) || (ruleKey(r.rule) === "17(5)" ? "Booked by India Compliance on the bill." : "—")}
          {r.supplier_filed != null && <div className="text-ink-3">Supplier's GSTR-3B: {r.supplier_filed ? "filed" : "not filed"}</div>}
          {ruleKey(r.rule) === "17(5)" && (
            <div className="text-ink-3">Filed 4B(1): {r.filed_4b1 ? rupees(taxOf(r.filed_4b1)) : "— (not filed yet)"}</div>
          )}
        </div>
      ),
    },
  ];
}

/** The tab's reversals per rule: how many, and their tax, which opens the documents behind it. Shown for every
 * period only (the totals are the server's, of every row). */
/** The rows' totals per rule and state, as the server's `totals` are, for rows the page narrowed itself (a period, a
 * range): the server's cover every period, and their documents with them, so these open none. */
function totalsOf(rows: ReversalRow[]): ReversalTotal[] {
  const by = new Map<string, ReversalTotal>();
  for (const r of rows) {
    const key = `${r.rule}|${r.state}`;
    const t = by.get(key) ?? { rule: r.rule, state: r.state, count: 0, igst: 0, cgst: 0, sgst: 0, cess: 0 };
    t.count += 1;
    for (const h of HEADS) t[h] += r[h] ?? 0;
    by.set(key, t);
  }
  return [...by.values()];
}

function Totals({ totals, tab, rule, scope }: { totals: ReversalTotal[]; tab: Tab; rule: RuleKey; scope: string }) {
  const list = totals.filter((t) => (tab === "all" || t.state === tab) && (!rule || ruleKey(t.rule) === rule) && t.count > 0);
  if (!list.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label={scope}>
      <span className="caps mr-0.5">{scope}</span>
      {list.map((t) => {
        const d = taxOf(t) ? drillOf(t.drill, "amounts") : undefined;
        return (
          <div key={`${t.rule}|${t.state}`} className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs">
            <span className="font-medium">{t.rule}</span> <span className="text-ink-3">· {t.state} · {count(t.count)}</span>{" "}
            <b className="tabular-nums">{d ? <Figure drill={d} shown={t} label={`${t.rule} ${t.state}: tax`}>{rupees(taxOf(t))}</Figure> : rupees(taxOf(t))}</b>
          </div>
        );
      })}
    </div>
  );
}

function JeLink({ name, label }: { name: string; label: string }) {
  return (
    <a className="flex items-center gap-1 text-accent hover:underline" href={deskUrl("Journal Entry", name)} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
      {name}<Icon name="external" className="h-3 w-3" /><span className="text-ink-3">{label}</span>
    </a>
  );
}

/** Rules 42/43 for one GSTIN and financial year: month by month, the common credit, the exempt share of turnover,
 * what must be reversed, what is booked, and the difference; the year's true-up below. */
function Rule42Panel({ shell, boot, onBook }: { shell: GstShell; boot: ReadyBoot; onBook: (d: Dialog) => void }) {
  const gstin = oneGstin(boot, shell.gstin);
  const years = [...new Map(periodsBetween(boot.start_period, boot.latest_period).map((p) => [financialYear(p).from, financialYear(p)])).values()].reverse();
  // A sub-choice: the year of the period chosen at the top (its last month), else the latest; it follows the top bar.
  const topYear = shell.month ? financialYear(shell.month).from : "";
  const start = years.some((y) => y.from === topYear) ? topYear : years[0]?.from ?? "";
  const [fy, setFy] = useState(start);
  useEffect(() => setFy(start), [start]);
  const fyArg = fy ? `${fy.slice(2)}-${Number(fy.slice(2)) + 1}` : "";
  const loaded = useGstLoad(
    () => (gstin && fyArg ? getRule42(gstin, fyArg) : new Promise<Rule42>(() => {})),
    `${gstin}|${fyArg}|${shell.version}`,
  );
  const d = loaded.data;
  const total = (h: Heads | null | undefined) => (h ? taxOf(h) : null);
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="font-semibold tracking-tight">Rules 42/43: common credit</h2>
          <p className="text-xs text-ink-3">Required = common credit × exempt turnover ÷ total turnover, each month; trued up over the year.</p>
        </div>
        <select className="field" value={fy} onChange={(e) => setFy(e.target.value)} aria-label="Financial year">
          {years.map((y) => <option key={y.from} value={y.from}>{y.label}</option>)}
        </select>
      </div>
      {!gstin && <p className="px-4 py-4 text-sm text-ink-3">Pick a GSTIN at the top: common credit is worked out per GSTIN.</p>}
      {gstin && loaded.error && <p className="px-4 py-4 text-sm text-rose-700 dark:text-rose-400">{humanize(loaded.error)}</p>}
      {gstin && !d && !loaded.error && <p className="px-4 py-4 text-sm text-ink-3">Loading…</p>}
      {d && !d.applicable && (
        <p className="px-4 py-4 text-sm text-ink-2">Not applicable{d.why ? `: ${humanize(d.why)}` : "."}</p>
      )}
      {d && d.applicable && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-sm">
            <thead className="bg-sunken/60">
              <tr className="caps">
                <th className="px-4 py-2 text-left font-semibold">Period</th>
                {["Common credit", "Exempt turnover", "Total turnover", "Exempt share", "Required", "Booked", "Required − booked", "State"].map((c) => (
                  <th key={c} className="px-3 py-2 text-right font-semibold">{c}</th>
                ))}
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {d.months.map((m) => {
                const diff = total(m.difference) ?? 0;
                const off = Math.abs(diff) >= 1;
                const split = m.required_42 && m.required_43 && taxOf(m.required_43) ? `Rule 42 ${rupees(taxOf(m.required_42))} · Rule 43 ${rupees(taxOf(m.required_43))}` : undefined;
                return (
                  <tr key={m.period}>
                    <td className="whitespace-nowrap px-4 py-2 font-medium">{periodLabel(m.period)}</td>
                    <HeadsCell h={m.common} drill={drillOf(m.drill, "common")} label={`Common credit ${periodLabel(m.period)}`} />
                    <TurnoverCell value={m.exempt_turnover} drill={drillOf(m.drill, "exempt_turnover")} label={`Exempt turnover ${periodLabel(m.period)}`} />
                    <TurnoverCell value={m.total_turnover} drill={drillOf(m.drill, "total_turnover")} label={`Total turnover ${periodLabel(m.period)}`} />
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">
                      {pct(m.ratio)}
                      {m.ratio_from && m.ratio_from !== m.period && <div className="text-[11px] text-ink-3">from {periodLabel(m.ratio_from)}</div>}
                    </td>
                    <HeadsCell h={m.required} title={split} drill={drillOf(m.drill, "required")} label={`Required ${periodLabel(m.period)}`} />
                    <HeadsCell h={m.booked} drill={drillOf(m.drill, "booked")} label={`Booked ${periodLabel(m.period)}`} />
                    <HeadsCell h={m.difference} tone={off ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}
                      drill={drillOf(m.drill, "difference")} label={`Required − booked ${periodLabel(m.period)}`} />
                    <td className="px-3 py-2"><Badge tone={R42_TONE[m.state] ?? "muted"}>{m.state}</Badge></td>
                    <td className="whitespace-nowrap px-4 py-2 text-right">
                      {off && boot.can_act && diff > 0 && m.state === "due" && (
                        <button className="btn h-7 px-2 text-xs" onClick={() => onBook({ kind: "reverse", rule: "Rule 42", gstin, rows: [], tax: m.difference!, months: [m.period] })}>
                          Book reversal for {periodLabel(m.period)}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {!d.months.length && <tr><td colSpan={10} className="px-4 py-6 text-center text-ink-3">No month of this year yet.</td></tr>}
            </tbody>
            {d.annual && (
              <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                <tr>
                  <td className="px-4 py-2" title={d.annual.why ? humanize(d.annual.why) : undefined}>
                    <span className="whitespace-nowrap">Year true-up · Rule 42(2)</span>
                    {d.annual.due_by && <span className="block text-[11px] font-normal text-ink-3">by {d.annual.due_by}</span>}
                  </td>
                  <HeadsCell h={d.annual.common} drill={drillOf(d.annual.drill, "common")} label="Common credit of the year" />
                  <td className="px-3 py-2 text-right tabular-nums">{amount(d.annual.exempt_turnover)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{amount(d.annual.total_turnover)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{pct(d.annual.ratio)}</td>
                  <HeadsCell h={d.annual.required} drill={drillOf(d.annual.drill, "required")} label="Required over the year" />
                  <HeadsCell h={d.annual.booked} />
                  <HeadsCell h={d.annual.difference} />
                  <td />
                  <td />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </section>
  );
}

/** A ratio 0–1 as a percentage; a value already above 1 is taken as a percentage. */
const pct = (ratio: number | null | undefined) => (ratio == null ? "—" : `${(ratio > 1 ? ratio : ratio * 100).toFixed(2)}%`);

const R42_TONE: Record<string, Tone> = { due: "bad", over: "warn", unreadable: "warn", booked: "good", ties: "good", na: "muted", "no common credit": "muted" };

function HeadsCell({ h, tone = "", title, drill, label = "" }: { h: Heads | null | undefined; tone?: string; title?: string; drill?: DrillRef; label?: string }) {
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${tone}`}
      title={title ?? (h ? HEADS.map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(" · ") : undefined)}>
      {h ? (drill && taxOf(h) ? <Figure drill={drill} shown={h} label={label}>{amount(taxOf(h))}</Figure> : amount(taxOf(h))) : "—"}
    </td>
  );
}

/** A turnover of a Rule 42 month, opening its invoices when the server can break it up. */
function TurnoverCell({ value, drill, label }: { value: number | null | undefined; drill?: DrillRef; label: string }) {
  return (
    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">
      {value != null && value !== 0 && drill ? <Figure drill={drill} shown={value} label={label}>{amount(value)}</Figure> : amount(value)}
    </td>
  );
}
