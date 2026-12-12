// Job work (ITC-04): goods sent to job workers on a challan and what has come back. Inputs must return within a
// year and capital goods within three; past that, it is a deemed supply on the day they were sent. Below, the ITC-04
// returns of the GSTIN and whether each is filed.
import { useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { getJobwork, markItc04Filed, type Challan, type Itc04Period, type Jobwork as JobworkData } from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { type Column } from "../../gst/DataTable";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGstLoad } from "../../gst/fresh";
import { count, deskUrl, humanize, type Tone } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead, Tabs, oneGstin, usePeriodFilter, type PeriodFilter, periodChip } from "../../gst/ui";

type Tab = "overdue" | "open" | "closed";
const STATE_TONE: Record<string, Tone> = { overdue: "bad", open: "warn", closed: "good" };
const CAPTION: Record<Tab, string> = {
  overdue: "Past the limit: a deemed supply on the day the goods were sent. Pay the tax with interest, or bring the goods back and explain.",
  open: "Still at the job worker, within the limit. Bring them back, or receive the goods made from them, before the limit date.",
  closed: "Everything sent has come back.",
};

/** An open challan this close to its limit is counted in the current period (itc04.AMBER_DAYS). */
const AMBER_DAYS = 30;
const pad = (n: number) => String(n).padStart(2, "0");
const isoOf = (t: Date) => `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`;
/** "YYYY-MM-DD" moved by days, on the calendar (no time zone). */
function addDays(iso: string, days: number) {
  const [y, m, d] = iso.split("-").map(Number);
  return isoOf(new Date(y, m - 1, d + days));
}
/** "2026-11-03" → "112026". */
const monthOf = (iso: string | null | undefined) => (iso ? `${iso.slice(5, 7)}${iso.slice(0, 4)}` : null);

/** The month a challan falls due in, as the month close counts it: its limit date's; an open one within 30 days
 * of its limit falls due now. */
function dueMonth(c: Challan, today: string) {
  if (c.state === "open" && c.limit_date && today >= addDays(c.limit_date, -AMBER_DAYS)) return monthOf(today);
  return monthOf(c.limit_date);
}

/** The shared period range narrows only what is past: a closed challan by the month it was sent. An open or overdue
 * challan shows whatever the range (it still has to be dealt with); a month close's period still narrows every one
 * to what falls due in it. */
const challanShown = (c: Challan, only: PeriodFilter, today: string) =>
  only.inPeriod(dueMonth(c, today)) && (c.state !== "closed" || only.inRange(monthOf(c.sent_on)));

/** The months an ITC-04 return covers: "H1 2026-27" April–September 2026, "H2 2026-27" October 2026–March 2027,
 * "2026-27" the year. */
function itc04Months(period: string): [string, string] | null {
  const m = /^(?:(H[12])\s+)?(\d{4})-\d{2}$/.exec(period.trim());
  if (!m) return null;
  const y = Number(m[2]);
  if (m[1] === "H1") return [`04${y}`, `09${y}`];
  if (m[1] === "H2") return [`10${y}`, `03${y + 1}`];
  return [`04${y}`, `03${y + 1}`];
}

/** Not filed, with movements, and past its due date or within 30 days of it. */
const itc04Due = (p: Itc04Period, today: string) =>
  !p.filed && p.movements > 0 && !!p.due_date && today >= addDays(p.due_date, -AMBER_DAYS);

/** The range narrows ITC-04 returns by the months they cover, never one due or overdue; a month close's period to
 * those due in it. */
function itc04Shown(p: Itc04Period, only: PeriodFilter, today: string) {
  if (!only.inPeriod(monthOf(p.due_date))) return false;
  if (!only.ranged || itc04Due(p, today)) return true;
  const months = itc04Months(p.period);
  return months ? only.overlapsRange(...months) : only.inRange(monthOf(p.due_date));
}

export default function Jobwork() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  // Opened from a month close step: what falls due in that GSTR-3B period only.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getJobwork(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => {
    const today = isoOf(new Date());
    return (loaded.data?.challans ?? []).filter((c) => challanShown(c, only, today));
  }, [loaded.data, only.inPeriod, only.inRange]);
  // The tab asked for; else the first with something in it.
  const tab: Tab = (["overdue", "open", "closed"] as string[]).includes(params.get("tab") ?? "") ? (params.get("tab") as Tab)
    : (["overdue", "open", "closed"] as Tab[]).find((t) => all.some((c) => c.state === t)) ?? "overdue";
  const rows = useMemo(() => all.filter((c) => c.state === tab), [all, tab]);
  const columns = useMemo(() => challanColumns(), []);
  const search = useCallback((c: Challan) => `${c.name} ${c.job_worker ?? ""} ${c.item_code ?? ""}`, []);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  const empty = !!data && !data.challans.length && !data.itc04.length;

  return (
    <div className="space-y-5">
      <PageHead title="Job work (ITC-04)" caption="Goods sent to job workers and what has come back, against the one-year (inputs) and three-year (capital goods) limits; and the ITC-04 returns."
        range filters={[periodChip(only)]} shown={data && only.active ? [all.length, data.challans.length] : null}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !data && <Message>Loading…</Message>}
      {empty && <Message>Not applicable: no goods were sent to a job worker on a challan since the start period, so there is no ITC-04 to file.</Message>}
      {data && !empty && (
        <>
          <Tabs label="Challans" value={tab} onChange={(t) => setParams((p) => { const n = new URLSearchParams(p); n.set("tab", t); return n; }, { replace: true })}
            tabs={(["overdue", "open", "closed"] as Tab[]).map((t) => ({ key: t, label: t[0].toUpperCase() + t.slice(1), count: all.filter((c) => c.state === t).length, tone: t === "closed" ? undefined : STATE_TONE[t] }))} />
          <p className="-mt-2 text-sm text-ink-2">
            {CAPTION[tab]}
            {only.period && <> Showing what falls due in {only.label}: challans whose limit date is in it (an open one within {AMBER_DAYS} days of its limit counts now), and ITC-04 returns due in it.</>}
            {only.ranged && <> The period range narrows closed challans (by the month sent) and ITC-04 returns (by the months they cover); open and overdue challans, and ITC-04 returns due or overdue, show whatever the range.</>}
          </p>
          <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel">
            <DataTable searchParam="q" rows={rows} columns={columns} rowKey={(c) => `${c.doctype}|${c.name}|${c.item_code ?? ""}`} search={search}
              searchPlaceholder="Challan, job worker, item" csvName={`gst-jobwork-${tab}${gstin ? `-${gstin}` : ""}${only.period ? `-${only.period}` : ""}.csv`}
              resetKey={`${tab}|${only.label}`} minWidth="1050px"
              empty={only.period
                ? { overdue: `Nothing went past its limit in ${only.label}.`, open: `Nothing out falls due in ${only.label}.`, closed: `Nothing that came back had its limit in ${only.label}.` }[tab]
                : { overdue: "Nothing is past its limit.", open: "Nothing is out within its limit.",
                  closed: only.ranged ? "Nothing sent in the period range has come back." : "Nothing has come back yet." }[tab]} />
          </section>
          <Itc04 shell={shell} data={data} gstin={oneGstin(boot, gstin)} only={only} />
        </>
      )}
    </div>
  );
}

function challanColumns(): Column<Challan>[] {
  return [
    {
      key: "doc", label: "Challan", value: (c) => c.name, className: "whitespace-nowrap",
      render: (c) => (
        <>
          <a className="inline-flex items-center gap-1 font-medium text-accent hover:underline" href={deskUrl(c.doctype, c.name)} target="_blank" rel="noreferrer">
            {c.name}<Icon name="external" className="h-3 w-3" />
          </a>
          <div className="text-xs text-ink-3">{c.doctype}</div>
        </>
      ),
    },
    { key: "job_worker", label: "Job worker", value: (c) => c.job_worker ?? "", render: (c) => <div className="max-w-[12rem] truncate" title={c.job_worker ?? ""}>{c.job_worker ?? "—"}</div> },
    { key: "gstin", label: "Our GSTIN", value: (c) => c.gstin, hidden: true },
    { key: "sent_on", label: "Sent on", value: (c) => c.sent_on ?? "", render: (c) => <span className="whitespace-nowrap">{date(c.sent_on)}</span> },
    { key: "item", label: "Item", value: (c) => c.item_code ?? "", render: (c) => <div className="max-w-[12rem] truncate" title={c.item_code ?? ""}>{c.item_code ?? "—"}</div> },
    { key: "qty_sent", label: "Sent", amount: true, value: (c) => c.qty_sent, render: (c) => <Qty value={c.qty_sent} />, total: (rows) => qtyTotal(rows, (c) => c.qty_sent) },
    { key: "qty_back", label: "Back", amount: true, value: (c) => c.qty_back, render: (c) => <Qty value={c.qty_back} />, total: (rows) => qtyTotal(rows, (c) => c.qty_back) },
    { key: "qty_open", label: "Still out", amount: true, value: (c) => c.qty_open, render: (c) => <b><Qty value={c.qty_open} /></b>, total: (rows) => qtyTotal(rows, (c) => c.qty_open) },
    { key: "capital", label: "Capital goods", value: (c) => (c.capital_goods ? "Yes" : "No"), render: (c) => (c.capital_goods ? "Yes (3 years)" : <span className="text-ink-3">No (1 year)</span>) },
    { key: "limit", label: "Limit", value: (c) => c.limit_date ?? "", render: (c) => <span className="whitespace-nowrap">{date(c.limit_date)}</span> },
    { key: "state", label: "State", value: (c) => c.state, render: (c) => <Badge tone={STATE_TONE[c.state] ?? "muted"}>{c.state}</Badge> },
  ];
}

const qty = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 });
/** Quantities as they are counted, not as rupees. Items of different units add up only as a rough total. */
const qtyTotal = (rows: Challan[], of: (c: Challan) => number) => qty.format(rows.reduce((t, c) => t + (of(c) ?? 0), 0));
const Qty = ({ value }: { value: number }) => <span className={value ? "tabular-nums" : "tabular-nums text-ink-3"}>{qty.format(value ?? 0)}</span>;

/** The ITC-04 returns: periods with movements, due dates and whether each is filed (marked here; filed on the portal). */
function Itc04({ shell, data, gstin, only }: { shell: GstShell; data: JobworkData; gstin: string; only: PeriodFilter }) {
  const [dialog, setDialog] = useState<Itc04Period | null>(null);
  const today = isoOf(new Date());
  const mine = data.itc04.filter((p) => !p.gstin || !gstin || p.gstin === gstin);
  const periods = mine.filter((p) => itc04Shown(p, only, today));
  const canMark = !!shell.boot?.can_explain;
  const owner = (p: Itc04Period) => p.gstin || gstin;
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">
          ITC-04 returns
          {only.active && mine.length > 0 && <span className="ml-2 text-xs font-normal tabular-nums text-ink-3">{count(periods.length)} of {count(mine.length)} shown</span>}
        </h2>
        <p className="text-xs text-ink-3">
          Half-yearly above ₹5 crore of turnover (due 25 October and 25 April), else yearly (due 25 April). Filed on the portal;
          mark each here once filed.
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-4 py-2 text-left font-semibold">Period</th>
              <th className="px-3 py-2 text-left font-semibold">GSTIN</th>
              <th className="px-3 py-2 text-right font-semibold">Movements</th>
              <th className="px-3 py-2 text-left font-semibold">Due</th>
              <th className="px-4 py-2 text-left font-semibold">Filed</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {periods.map((p) => {
              const late = !p.filed && p.due_date && p.due_date < today && p.movements > 0;
              return (
                <tr key={`${p.gstin ?? ""}|${p.period}`}>
                  <td className="px-4 py-2">
                    <div className="whitespace-nowrap font-medium">{p.period}</div>
                    {p.basis && <div className="text-[11px] text-ink-3">{humanize(p.basis)}</div>}
                  </td>
                  <td className="px-3 py-2 text-xs tabular-nums text-ink-2">{p.gstin ?? gstin ?? "—"}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {p.movements && drillOf(p.drill, "movements")
                      ? <Figure drill={drillOf(p.drill, "movements")} shown={p.movements} label={`ITC-04 ${p.period} movements`}>{count(p.movements)}</Figure> : count(p.movements)}
                  </td>
                  <td className={`whitespace-nowrap px-3 py-2 ${late ? "font-semibold text-rose-700 dark:text-rose-400" : ""}`}>{date(p.due_date)}{late ? " · overdue" : ""}</td>
                  <td className="px-4 py-2">
                    <label className="inline-flex cursor-pointer items-center gap-2">
                      <input type="checkbox" className="h-4 w-4 accent-[rgb(var(--accent))]" checked={p.filed} disabled={!canMark || !owner(p)}
                        onChange={() => setDialog(p)} aria-label={`ITC-04 ${p.period} filed`} />
                      <span className={p.filed ? "text-emerald-700 dark:text-emerald-400" : "text-ink-3"}>{p.filed ? "Filed" : "Not filed"}</span>
                    </label>
                  </td>
                </tr>
              );
            })}
            {!periods.length && (
              <tr><td colSpan={5} className="px-4 py-6 text-center text-ink-3">
                {only.period ? `No ITC-04 return falls due in ${only.label}.` : only.ranged && mine.length ? "No ITC-04 return in the period range, and none due." : "No ITC-04 period with movements."}
              </td></tr>
            )}
          </tbody>
        </table>
      </div>
      {dialog && (
        <ConfirmDialog title={`ITC-04 ${dialog.period} · ${owner(dialog)}`} confirm={dialog.filed ? "Mark not filed" : "Mark filed"} danger={dialog.filed}
          onClose={() => setDialog(null)}
          run={async () => {
            await markItc04Filed(owner(dialog), dialog.period, !dialog.filed);
            shell.notify({ tone: "good", text: `ITC-04 ${dialog.period} of ${owner(dialog)} is marked ${dialog.filed ? "not filed" : "filed"}.` });
            shell.refresh();
          }}>
          <p>
            {dialog.filed
              ? <>Mark ITC-04 <b>{dialog.period}</b> as <b>not filed</b>? It counts as due again.</>
              : <>Mark ITC-04 <b>{dialog.period}</b> as <b>filed</b> on the portal? Only do this once it is filed.</>}
          </p>
        </ConfirmDialog>
      )}
    </section>
  );
}
