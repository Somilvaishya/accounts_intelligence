// Suppliers: each supplier GSTIN the company buys from, with what could make its credit unsafe: a GSTIN cancelled on
// or before the invoice date, bills missing from the supplier's GSTR-1, and periods whose GSTR-3B it has not filed.
// The last two come from GSTR-2A: without it they are not known, and the page says so.
import { useCallback, useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import { date } from "../../format";
import { Message } from "../../Layout";
import { getRedList, getSuppliers, type RedItem, type SupplierRow } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { count, deskUrl, humanize, type Tone } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead, PeriodChip, usePeriodFilter } from "../../gst/ui";

/** A problem: a bill on a cancelled GSTIN (or one that cannot be told), or a count GSTR-2A found. "Not known" is not
 * a problem found. */
const troubled = (r: SupplierRow) => r.state === "cancelled" || r.state === "amber" || r.a1 > 0 || !!r.a1_unknown;
const STATE_TONE: Record<string, Tone> = { ok: "good", cancelled: "bad", amber: "warn", unknown: "muted" };
const STATE_LABEL: Record<string, string> = { ok: "fine", cancelled: "GSTIN cancelled", amber: "check", unknown: "not known" };
const GSTIN = /\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b/g;
const BILLS_SHOWN = 8;

export default function Suppliers() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const problems = params.get("show") === "problems";
  // Opened from a month close step: the suppliers of that GSTR-3B period's bills from a cancelled GSTIN. A supplier
  // row has no period, so the period's bills come from the issues (unexplained A1, as the step counts them).
  const only = usePeriodFilter();
  const loaded = useLoad(() => whenBoot(shell, () => getSuppliers(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const issues = useLoad(() => (only.period ? whenBoot(shell, () => getRedList(gstin)) : Promise.resolve(null)),
    `${gstin}|${only.label}|${shell.version}|${!!boot}`);
  const bills = useMemo(() => (issues.data?.items ?? []).filter((i) => i.code === "A1" && !i.explained && only.has(i.period)), [issues.data, only.has]);
  const every = useMemo(() => loaded.data?.rows ?? [], [loaded.data]);
  const all = useMemo(() => {
    if (!only.period) return every;
    // The issue's message names the supplier's GSTIN: kept only when it is a supplier listed here.
    const known = new Set(every.map((r) => r.supplier_gstin));
    const named = new Set(bills.flatMap((i) => i.message.match(GSTIN) ?? []).filter((g) => known.has(g)));
    return every.filter((r) => named.has(r.supplier_gstin));
  }, [every, bills, only.period]);
  const rows = useMemo(() => (problems ? all.filter(troubled) : all), [all, problems]);
  const columns = useMemo(() => supplierColumns(), []);
  const search = useCallback((r: SupplierRow) => `${r.supplier_gstin} ${r.supplier ?? ""} ${r.state}`, []);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const noTwoA = !!loaded.data && !loaded.data.gstr2a_on;
  const chip = (on: boolean) => `rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${on ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`;

  return (
    <div className="space-y-5">
      <PageHead title="Suppliers" caption="Each supplier GSTIN, with what could make its credit unsafe: a cancelled GSTIN, bills missing from its GSTR-1, an unfiled GSTR-3B.">
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
        <PeriodChip filter={only} />
      </PageHead>

      {noTwoA && (
        <section className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          <p className="font-semibold">GSTR-2A checks are off</p>
          <p className="mt-1">
            Whether a supplier put a bill in its GSTR-1, and whether it filed its GSTR-3B (Rule 37A), come only with GSTR-2A.
            They show as “not known” here, not as fine. Turn on “Download GSTR-2A” in Accounts Intelligence Settings to judge
            them. Cancelled GSTINs are judged from what is already here.
          </p>
        </section>
      )}
      {loaded.data?.source && <p className="text-xs text-ink-3">From: {humanize(loaded.data.source)}.</p>}
      {only.period && issues.data && <PeriodBills bills={bills} label={only.label} shell={shell} />}

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Show">
        <button aria-pressed={!problems} className={chip(!problems)} onClick={() => setParams((p) => { const n = new URLSearchParams(p); n.delete("show"); return n; }, { replace: true })}>
          Every supplier <span className="tabular-nums opacity-70">{loaded.data ? count(all.length) : ""}</span>
        </button>
        <button aria-pressed={problems} className={chip(problems)} onClick={() => setParams((p) => { const n = new URLSearchParams(p); n.set("show", "problems"); return n; }, { replace: true })}>
          With problems <span className="tabular-nums opacity-70">{loaded.data ? count(all.filter(troubled).length) : ""}</span>
        </button>
        <Link className="ml-auto text-xs text-ink-3 hover:text-accent" to={shell.link("/gst/issues", { area: "suppliers" })}>Supplier issues →</Link>
      </div>

      {(loaded.error || issues.error) && <Message tone="error">{humanize(loaded.error || issues.error)}</Message>}
      {!loaded.error && !issues.error && (!loaded.data || (only.period && !issues.data)) && <Message>Loading…</Message>}
      {loaded.data && (!only.period || issues.data) && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <DataTable rows={rows} columns={columns} rowKey={(r) => r.supplier_gstin} search={search} searchPlaceholder="GSTIN or supplier"
            csvName={`gst-suppliers${gstin ? `-${gstin}` : ""}${only.period ? `-${only.period}` : ""}.csv`} resetKey={`${problems ? "p" : "a"}|${only.label}`}
            empty={only.period ? `No bill of ${only.label} is from a cancelled supplier GSTIN.` : problems ? "No supplier with a problem." : "No supplier yet."}
            minWidth="900px" />
        </section>
      )}
    </div>
  );
}

/** The period's bills from a cancelled supplier GSTIN (what the month close step counts), each opening the bill. */
function PeriodBills({ bills, label, shell }: { bills: RedItem[]; label: string; shell: GstShell }) {
  if (!bills.length) return null;
  const name = (i: RedItem) => i.bill ?? i.reference_name ?? "";
  return (
    <section className="rounded-xl border border-rose-200 bg-rose-50/60 px-4 py-3 text-sm dark:border-rose-500/30 dark:bg-rose-500/10">
      <p className="font-semibold text-rose-800 dark:text-rose-300">
        {count(bills.length)} {bills.length === 1 ? "bill" : "bills"} of {label} from a cancelled supplier GSTIN
      </p>
      <p className="mt-0.5 text-xs text-ink-2">The table lists their suppliers; its counts are of every period.</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {bills.slice(0, BILLS_SHOWN).map((i) => (
          <button key={`${name(i)}|${i.period}`} type="button" className="rounded bg-surface px-1.5 py-0.5 text-xs text-accent ring-1 ring-inset ring-line hover:underline"
            onClick={() => shell.openBill({ doctype: i.bill_doctype ?? i.reference_doctype ?? "Purchase Invoice", name: name(i) })}>
            {name(i)}
          </button>
        ))}
        {bills.length > BILLS_SHOWN && (
          <Link className="text-xs text-ink-3 hover:text-accent" to={shell.link("/gst/issues", { area: "suppliers", rule: "A1" })}>
            and {count(bills.length - BILLS_SHOWN)} more in Issues →
          </Link>
        )}
      </div>
    </section>
  );
}

const known = (n: number | null) => (n == null ? <span className="text-xs text-amber-700 dark:text-amber-400">not known</span>
  : <span className={n ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}>{count(n)}</span>);

function supplierColumns(): Column<SupplierRow>[] {
  return [
    {
      key: "supplier", label: "Supplier", value: (r) => `${r.supplier ?? ""} ${r.supplier_gstin}`, csv: (r) => r.supplier,
      render: (r) => (
        <>
          {r.supplier
            ? <a className="font-medium text-accent hover:underline" href={deskUrl("Supplier", r.supplier)} target="_blank" rel="noreferrer">{r.supplier}</a>
            : <span className="font-medium">—</span>}
          <div className="text-xs tabular-nums text-ink-3">{r.supplier_gstin}</div>
        </>
      ),
    },
    { key: "supplier_gstin", label: "Supplier GSTIN", value: (r) => r.supplier_gstin, hidden: true },
    { key: "bills", label: "Bills", amount: true, value: (r) => r.bills, render: (r) => <span className="tabular-nums">{count(r.bills)}</span> },
    { key: "claimed_tax", label: "Claimed tax", amount: true, value: (r) => r.claimed_tax, render: (r) => <Amount value={r.claimed_tax} /> },
    {
      key: "cancelled_on", label: "GSTIN cancelled on", value: (r) => r.cancelled_on ?? "",
      // Red only when a bill is dated on or after it; a GSTIN cancelled after every invoice is shown plainly.
      render: (r) => (r.cancelled_on ? (
        <>
          <span className={r.a1 > 0 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-2"}>{date(r.cancelled_on)}</span>
          {r.a1 > 0 && <div className="text-xs text-rose-700 dark:text-rose-400">{count(r.a1)} {r.a1 === 1 ? "bill" : "bills"} on or after it</div>}
          {!!r.a1_unknown && <div className="text-xs text-amber-700 dark:text-amber-400">{count(r.a1_unknown)} {r.a1_unknown === 1 ? "bill" : "bills"}: cannot be told</div>}
          {!r.a1 && !r.a1_unknown && <div className="text-xs text-ink-3">after every bill</div>}
        </>
      ) : <span className="text-ink-3">—</span>),
    },
    { key: "a1", label: "Bills after cancellation", amount: true, value: (r) => r.a1, hidden: true },
    { key: "not_in_gstr1", label: "Not in its GSTR-1", amount: true, value: (r) => r.not_in_gstr1 ?? -1, csv: (r) => r.not_in_gstr1 ?? "not known", render: (r) => known(r.not_in_gstr1) },
    { key: "gstr3b_not_filed", label: "GSTR-3B not filed", amount: true, value: (r) => r.gstr3b_not_filed ?? -1, csv: (r) => r.gstr3b_not_filed ?? "not known", render: (r) => known(r.gstr3b_not_filed) },
    { key: "not_known", label: "Not settled yet", amount: true, value: (r) => r.not_known ?? -1, csv: (r) => r.not_known ?? "not known", render: (r) => (r.not_known == null ? known(null) : <span className={r.not_known ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}>{count(r.not_known)}</span>) },
    { key: "state", label: "State", value: (r) => STATE_LABEL[r.state] ?? r.state, render: (r) => <Badge tone={STATE_TONE[r.state] ?? "muted"}>{STATE_LABEL[r.state] ?? r.state}</Badge> },
  ];
}
