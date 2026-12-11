// Reversals: every reversal of input tax credit the law requires, with its state. Rule 37 (unpaid 180 days after
// the invoice), Rule 37A (the supplier's GSTR-3B not filed), Rules 42/43 (common credit against exempt turnover)
// and Section 17(5) (booked by India Compliance itself, shown for information). Due rows are booked as a DRAFT
// "Reversal Of ITC" journal entry that someone checks and submits in Desk; reclaims likewise.
import { useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, bookReclaim, bookReversal, getReversals, getRule42, type Heads, type ReadyBoot, type ReversalRow, type Rule42,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import {
  HEAD_LABEL, amount, count, deskUrl, financialYear, humanize, isBill, periodLabel, periodsBetween, rupees, taxOf,
  type Tone,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead, Tabs, oneGstin } from "../../gst/ui";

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

type Dialog = { kind: "reverse"; rule: string; gstin: string; period: string; rows: ReversalRow[]; tax: Heads }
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
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [made, setMade] = useState<{ je: string; what: string } | null>(null);
  const loaded = useLoad(() => whenBoot(shell, () => getReversals(gstin || undefined, undefined, "all")), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => loaded.data?.rows ?? [], [loaded.data]);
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
  const ticked = rows.filter((r) => selected.has(rowKey(r)));
  const selectable = !!boot.can_act && (tab === "due" || tab === "reclaim due");

  return (
    <div className="space-y-5">
      <PageHead title="Reversals" caption="Every reversal of input tax credit the law requires, booked or not, and the credit that can come back.">
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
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

      {selectable && ticked.length > 0 && (
        <ActionBar tab={tab} rows={ticked} onClear={() => setSelected(new Set())} onDialog={setDialog} />
      )}

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel">
          <DataTable rows={rows} columns={columns} rowKey={rowKey} search={search} searchPlaceholder="Bill, supplier, journal entry"
            csvName={`gst-reversals-${tab.replace(/ /g, "-")}${gstin ? `-${gstin}` : ""}.csv`} resetKey={`${tab}|${rule}`}
            onRowClick={(r) => r.reference_doctype && r.reference_name && isBill(r.reference_doctype) && shell.openBill({ doctype: r.reference_doctype, name: r.reference_name })}
            selection={selectable ? { selected, onChange: (next) => setSelected(new Set([...next].filter((k) => rows.some((r) => rowKey(r) === k && ruleKey(r.rule) !== "17(5)")))) } : undefined}
            empty={{ due: "No reversal is due.", booked: "No reversal is booked.", "reclaim due": "Nothing to reclaim.", reclaimed: "Nothing reclaimed.", all: "No reversal." }[tab]}
            minWidth="1300px" />
        </section>
      )}

      {dialog?.kind === "reverse" && (
        <ConfirmDialog title={`Book a reversal · ${dialog.rule} · ${periodLabel(dialog.period)}`} confirm="Make the draft journal entry" onClose={() => setDialog(null)}
          run={async () => {
            const result = await bookReversal(dialog.rule, dialog.gstin, dialog.rows.filter((r) => r.reference_doctype && r.reference_name)
              .map((r) => ({ doctype: r.reference_doctype!, name: r.reference_name! })), dialog.period);
            setMade({ je: result.journal_entry, what: `${dialog.rule}, ${periodLabel(dialog.period)}` });
            setSelected(new Set());
            shell.notify({ tone: "good", text: `Draft journal entry ${result.journal_entry} made: check and submit it in Desk.` });
            shell.refresh();
          }}>
          <p>
            Make a <b>draft</b> journal entry “Reversal Of ITC” for <span className="tabular-nums">{dialog.gstin}</span>, dated the
            last day of <b>{periodLabel(dialog.period)}</b>, reversing <b>{rupees(taxOf(dialog.tax))}</b> of credit
            {dialog.rows.length ? <> on {count(dialog.rows.length)} {dialog.rows.length === 1 ? "bill" : "bills"}</> : null} ({headsText(dialog.tax)})?
          </p>
          <p className="mt-2 text-ink-2">
            Nothing is submitted here: someone must open the draft in Desk, check it and submit it. The reversal counts as
            booked once it is submitted.
          </p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "reclaim" && (
        <ConfirmDialog title={`Book a reclaim · ${count(dialog.rows.length)} ${dialog.rows.length === 1 ? "reversal" : "reversals"}`} confirm="Make the draft journal entry"
          disabled={dialog.rows.some((r) => !r.name)} onClose={() => setDialog(null)}
          run={async () => {
            const result = await bookReclaim(dialog.rows.map((r) => r.name!));
            setMade({ je: result.journal_entry, what: "reclaim" });
            setSelected(new Set());
            shell.notify({ tone: "good", text: `Draft journal entry ${result.journal_entry} made: check and submit it in Desk.` });
            shell.refresh();
          }}>
          <p>
            Make a <b>draft</b> journal entry “Reclaim of ITC Reversal” taking back <b>{rupees(dialog.rows.reduce((t, r) => t + taxOf(r), 0))}</b> of
            reversed credit?
          </p>
          <p className="mt-2 text-ink-2">Nothing is submitted here: someone must open the draft in Desk, check it and submit it.</p>
          {dialog.rows.some((r) => !r.name) && <p className="mt-2 text-rose-700 dark:text-rose-400">A ticked row names no reversal to reclaim: it cannot be booked from here.</p>}
        </ConfirmDialog>
      )}
    </div>
  );
}

const headsText = (h: Heads) => HEADS.filter((k) => h[k]).map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(", ") || "no tax";

/** What the ticked rows can become: one reversal per rule, GSTIN and period; reclaims together. */
function ActionBar({ tab, rows, onClear, onDialog }: { tab: Tab; rows: ReversalRow[]; onClear: () => void; onDialog: (d: Dialog) => void }) {
  const groups = new Set(rows.map((r) => `${r.rule}|${r.gstin}|${r.period_due}`));
  const one = groups.size === 1 ? rows[0] : null;
  const tax = rows.reduce((t, r) => ({ igst: t.igst + r.igst, cgst: t.cgst + r.cgst, sgst: t.sgst + r.sgst, cess: t.cess + r.cess }), { igst: 0, cgst: 0, sgst: 0, cess: 0 });
  return (
    <div className="sticky top-16 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-accent/30 bg-surface px-3 py-2 shadow-pop">
      <span className="text-sm font-medium">{count(rows.length)} ticked · {rupees(taxOf(tax))}</span>
      {tab === "due" && (
        one && one.period_due
          ? <button className="btn-primary" onClick={() => onDialog({ kind: "reverse", rule: one.rule, gstin: one.gstin, period: one.period_due!, rows, tax })}>Book reversal for {periodLabel(one.period_due)}</button>
          : <span className="text-xs text-amber-700 dark:text-amber-400">Tick rows of one rule, one GSTIN and one period: one journal entry each.</span>
      )}
      {tab === "reclaim due" && <button className="btn-primary" onClick={() => onDialog({ kind: "reclaim", rows })}>Book reclaim</button>}
      <button className="ml-auto text-xs text-ink-3 hover:text-ink" onClick={onClear}>Clear</button>
    </div>
  );
}

function reversalColumns(): Column<ReversalRow>[] {
  return [
    { key: "rule", label: "Rule", value: (r) => r.rule, render: (r) => <Badge tone="muted">{r.rule}</Badge> },
    {
      key: "bill", label: "Bill", value: (r) => r.reference_name ?? "", className: "whitespace-nowrap",
      render: (r) => r.reference_name && r.reference_doctype ? (
        <a className="inline-flex items-center gap-1 font-medium text-accent hover:underline" href={deskUrl(r.reference_doctype, r.reference_name)}
          target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
          {r.reference_name}<Icon name="external" className="h-3 w-3" />
        </a>
      ) : <span className="text-xs text-ink-3">common credit of the period</span>,
    },
    { key: "supplier", label: "Supplier", value: (r) => r.supplier ?? "", render: (r) => <div className="max-w-[12rem] truncate" title={r.supplier ?? ""}>{r.supplier ?? "—"}</div> },
    { key: "gstin", label: "Our GSTIN", value: (r) => r.gstin, hidden: true },
    { key: "invoice_date", label: "Invoice date", value: (r) => r.invoice_date ?? "", render: (r) => <span className="whitespace-nowrap">{date(r.invoice_date)}</span> },
    { key: "day_180", label: "Day 180", value: (r) => r.day_180 ?? "", render: (r) => <span className="whitespace-nowrap">{r.day_180 ? date(r.day_180) : "—"}</span> },
    { key: "unpaid", label: "Unpaid", amount: true, value: (r) => r.unpaid ?? 0, render: (r) => (r.unpaid == null ? <span className="text-ink-3">—</span> : <Amount value={r.unpaid} />) },
    ...HEADS.map((h): Column<ReversalRow> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
    { key: "total", label: "Reversal", amount: true, value: (r) => taxOf(r), render: (r) => <b><Amount value={taxOf(r)} /></b> },
    { key: "period", label: "In GSTR-3B", value: (r) => r.period_due ?? "", csv: (r) => (r.period_due ? periodLabel(r.period_due) : ""), render: (r) => <span className="whitespace-nowrap">{periodLabel(r.period_due)}</span> },
    { key: "state", label: "State", value: (r) => r.state, render: (r) => <Badge tone={STATE_TONE[r.state] ?? "muted"}>{r.state}</Badge> },
    {
      key: "je", label: "Journal entry", value: (r) => `${r.journal_entry ?? ""} ${r.reclaim_journal_entry ?? ""}`, className: "whitespace-nowrap",
      render: (r) => (
        <div className="space-y-0.5 text-xs">
          {r.journal_entry && <JeLink name={r.journal_entry} label="reversal" />}
          {r.reclaim_journal_entry && <JeLink name={r.reclaim_journal_entry} label="reclaim" />}
          {!r.journal_entry && !r.reclaim_journal_entry && <span className="text-ink-3">—</span>}
        </div>
      ),
    },
    {
      key: "why", label: "Why", value: (r) => humanize(r.why), className: "min-w-[16rem]",
      render: (r) => <span className="text-xs text-ink-2">{humanize(r.why) || (ruleKey(r.rule) === "17(5)" ? "Booked by India Compliance on the bill." : "—")}</span>,
    },
  ];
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
  const [fy, setFy] = useState(years[0]?.from ?? "");
  const fyArg = fy ? `${fy.slice(2)}-${Number(fy.slice(2)) + 1}` : "";
  const loaded = useLoad(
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
      {!gstin && <p className="px-4 py-4 text-sm text-ink-3">Pick a GSTIN above: common credit is worked out per GSTIN.</p>}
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
                {["Common credit", "Exempt turnover", "Total turnover", "Exempt share", "Required", "Booked", "Required − booked"].map((c) => (
                  <th key={c} className="px-3 py-2 text-right font-semibold">{c}</th>
                ))}
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {d.months.map((m) => {
                const diff = total(m.difference) ?? 0;
                const off = Math.abs(diff) >= 1;
                return (
                  <tr key={m.period}>
                    <td className="whitespace-nowrap px-4 py-2 font-medium">{periodLabel(m.period)}</td>
                    <HeadsCell h={m.common} />
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{amount(m.exempt_turnover)}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{amount(m.total_turnover)}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{pct(m.ratio)}</td>
                    <HeadsCell h={m.required} />
                    <HeadsCell h={m.booked} />
                    <HeadsCell h={m.difference} tone={off ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"} />
                    <td className="whitespace-nowrap px-4 py-2 text-right">
                      {off && boot.can_act && diff > 0 && (
                        <button className="btn h-7 px-2 text-xs" onClick={() => onBook({ kind: "reverse", rule: "Rule 42", gstin, period: m.period, rows: [], tax: m.difference })}>
                          Book reversal for {periodLabel(m.period)}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {!d.months.length && <tr><td colSpan={9} className="px-4 py-6 text-center text-ink-3">No month of this year yet.</td></tr>}
            </tbody>
            {d.annual && (
              <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                <tr>
                  <td className="whitespace-nowrap px-4 py-2">Year true-up</td>
                  <HeadsCell h={d.annual.common} />
                  <td className="px-3 py-2 text-right tabular-nums">{amount(d.annual.exempt_turnover)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{amount(d.annual.total_turnover)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{d.annual.ratio == null ? "—" : pct(d.annual.ratio)}</td>
                  <HeadsCell h={d.annual.required} />
                  <HeadsCell h={d.annual.booked} />
                  <HeadsCell h={d.annual.difference} />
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
const pct = (ratio: number) => `${(ratio > 1 ? ratio : ratio * 100).toFixed(2)}%`;

function HeadsCell({ h, tone = "" }: { h: Heads | null | undefined; tone?: string }) {
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${tone}`} title={h ? HEADS.map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(" · ") : undefined}>
      {h ? amount(taxOf(h)) : "—"}
    </td>
  );
}
