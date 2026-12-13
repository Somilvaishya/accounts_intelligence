// Suppliers: each supplier GSTIN the company buys from, with what could make its credit unsafe: a GSTIN cancelled on
// or before the invoice date, bills missing from the supplier's GSTR-1, and periods whose GSTR-3B it has not filed.
// The last two come from GSTR-2A: without it they are not known, and the page says so.
import { useCallback, useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date } from "../../format";
import { Message } from "../../Layout";
import { getSuppliers, type SupplierRow } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGstLoad } from "../../gst/fresh";
import { amount, count, deskUrl, humanize, settingsRoute, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, PageHead, usePeriodFilter, type PeriodFilter, periodChip } from "../../gst/ui";

/** A problem: a bill on a cancelled GSTIN (or one that cannot be told), or a count GSTR-2A found. "Not known" is not
 * a problem found. */
const troubled = (r: SupplierRow) => r.state === "cancelled" || r.state === "amber" || r.a1 > 0 || !!r.a1_unknown;
/** A check that could not be made: neither a problem found nor fine. */
const unknown = (r: SupplierRow) => !troubled(r) && (r.state === "unknown" || r.not_in_gstr1 == null || r.gstr3b_not_filed == null || !!r.gstr3b_not_known);
type Show = "all" | "problems" | "unknown";
const STATE_TONE: Record<string, Tone> = { ok: "good", cancelled: "bad", amber: "warn", unknown: "muted" };
const STATE_LABEL: Record<string, string> = { ok: "fine", cancelled: "GSTIN cancelled", amber: "check", unknown: "not known" };

export default function Suppliers() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const show: Show = params.get("show") === "problems" ? "problems" : params.get("show") === "unknown" ? "unknown" : "all";
  // Opened from a month close step: the suppliers with a bill from a cancelled GSTIN in that GSTR-3B period.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getSuppliers(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => (loaded.data?.rows ?? []).filter((r) => !only.period || (r.periods ?? []).some(only.has)), [loaded.data, only.period, only.has]);
  // With a period, Bills is the period's bills from a cancelled GSTIN: the number Month close counts.
  const columns = useMemo(() => supplierColumns(only.period ? only : null), [only.period, only.label, only.has]);
  const rows = useMemo(() => (show === "problems" ? all.filter(troubled) : show === "unknown" ? all.filter(unknown) : all), [all, show]);
  const search = useCallback((r: SupplierRow) => `${r.supplier_gstin} ${r.supplier ?? ""} ${r.supplier_name ?? ""} ${r.state}`, []);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const noTwoA = !!loaded.data && !loaded.data.gstr2a_on;
  const chip = (on: boolean) => `rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${on ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`;
  const setShow = (value: Show) => setParams((p) => {
    const n = new URLSearchParams(p);
    if (value === "all") n.delete("show");
    else n.set("show", value);
    return n;
  }, { replace: true });
  const found = all.filter(troubled).length;
  const notKnown = all.filter(unknown).length;

  return (
    <div className="space-y-5">
      <PageHead title="Suppliers" caption="Each supplier GSTIN, with what could make its credit unsafe: a cancelled GSTIN, bills missing from its GSTR-1, an unfiled GSTR-3B."
        range={!!only.period} shown={loaded.data && (only.period || show !== "all") ? [rows.length, loaded.data.rows.length] : null}
        filters={[periodChip(only), show !== "all" && { key: "show", label: show === "problems" ? "With a problem" : "Not known", params: ["show"], title: "Every supplier" }]}>
      </PageHead>

      {noTwoA && (
        <section className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          <p className="font-semibold">GSTR-2A checks are off</p>
          <p className="mt-1">
            Whether a supplier put a bill in its GSTR-1, and whether it filed its GSTR-3B (Rule 37A), come only with GSTR-2A.
            They show as “not known” here, not as fine. A System Manager can turn on “Download GSTR-2A” in{" "}
            <a className="font-medium underline hover:no-underline" href={settingsRoute(boot)} target="_blank" rel="noreferrer">Accounts Intelligence Settings</a>{" "}
            to judge them. Cancelled GSTINs are judged from what is already here.
          </p>
        </section>
      )}
      {loaded.data?.source && <p className="text-xs text-ink-3">From: {humanize(loaded.data.source)}.</p>}
      {only.period && (
        <p className="-mt-3 text-xs text-ink-3">
          Only suppliers with a bill of {only.label}{only.ranged ? " (within the period chosen at the top)" : ""} from a cancelled GSTIN. Bills
          counts those not explained (what Month close counts); the other counts are of every period.
        </p>
      )}
      {!only.period && only.ranged && (
        <p className="-mt-3 text-xs text-ink-3">
          The period chosen at the top does not narrow this page: each supplier's counts are of every period since the start.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Show">
        <button aria-pressed={show === "all"} className={chip(show === "all")} onClick={() => setShow("all")}>
          Every supplier <span className="tabular-nums opacity-70">{loaded.data ? count(all.length) : ""}</span>
        </button>
        <button aria-pressed={show === "problems"} className={chip(show === "problems")} onClick={() => setShow("problems")}>
          Problems found <span className="tabular-nums opacity-70">{loaded.data ? count(found) : ""}</span>
        </button>
        <button aria-pressed={show === "unknown"} className={chip(show === "unknown")} onClick={() => setShow("unknown")}
          title="Suppliers with a check that could not be made: neither a problem found nor fine">
          Not known <span className={`tabular-nums ${notKnown && show !== "unknown" ? "text-amber-700 dark:text-amber-400" : "opacity-70"}`}>{loaded.data ? count(notKnown) : ""}</span>
        </button>
        <Link className="ml-auto text-xs text-ink-3 hover:text-accent" to={shell.link("/gst/issues", { area: "suppliers" })}>Supplier issues →</Link>
      </div>
      {loaded.data && !found && notKnown > 0 && (
        <p className="-mt-3 text-xs text-amber-800 dark:text-amber-300">
          No problem found among the checks that could be made; {count(notKnown)} of {count(all.length)} suppliers are not known, so this does
          not show their credit is safe.
        </p>
      )}

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <DataTable searchParam="q" rows={rows} columns={columns} rowKey={(r) => r.supplier_gstin} search={search} searchPlaceholder="GSTIN or supplier"
            csvName={`gst-suppliers${gstin ? `-${gstin}` : ""}${only.period ? `-${only.period}` : ""}.csv`} resetKey={`${show}|${only.label}`}
            empty={only.period ? `No supplier has a bill of ${only.label} from a cancelled GSTIN.`
              : show === "problems" ? (notKnown ? "No problem found among the checks that could be made." : "No supplier with a problem.")
                : show === "unknown" ? "Every supplier's checks could be made." : "No supplier yet."}
            minWidth="900px" />
        </section>
      )}
    </div>
  );
}

const sum = (rows: SupplierRow[], of: (r: SupplierRow) => number | null | undefined) => rows.reduce((t, r) => t + (of(r) ?? 0), 0);
/** A count's total over the rows that know it, saying how many do not; "not known" when none does. */
const knownTotal = (rows: SupplierRow[], of: (r: SupplierRow) => number | null) => {
  const notKnown = rows.filter((r) => of(r) == null).length;
  if (notKnown === rows.length) return <span className="text-xs font-normal text-amber-700 dark:text-amber-400">not known</span>;
  return (
    <>
      {count(sum(rows, of))}
      {notKnown > 0 && <div className="text-[11px] font-normal text-amber-700 dark:text-amber-400">{count(notKnown)} not known, left out</div>}
    </>
  );
};

const known = (n: number | null) => (n == null ? <span className="text-xs text-amber-700 dark:text-amber-400">not known</span>
  : <span className={n ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}>{count(n)}</span>);

/** A supplier's bills from a cancelled GSTIN in the period. */
/** A supplier's bills from a cancelled GSTIN in the period not explained (older servers: every one of them). */
const periodBills = (r: SupplierRow, only: PeriodFilter) =>
  Object.entries(r.open_by_period ?? r.bills_by_period ?? {}).reduce((t, [p, n]) => t + (only.has(p) ? n : 0), 0);

function supplierColumns(only: PeriodFilter | null): Column<SupplierRow>[] {
  return [
    {
      key: "supplier", label: "Supplier", value: (r) => `${r.supplier_name ?? r.supplier ?? ""} ${r.supplier_gstin}`,
      csv: (r) => r.supplier_name ?? r.supplier,
      render: (r) => (
        <>
          {r.supplier
            ? <a className="block max-w-[16rem] truncate font-medium text-accent hover:underline" href={deskUrl("Supplier", r.supplier)} target="_blank"
              rel="noreferrer" title={r.supplier_name ?? r.supplier}>{r.supplier_name || r.supplier}</a>
            : <span className="font-medium">{r.supplier_name || "—"}</span>}
          <div className="text-xs tabular-nums text-ink-3">
            {r.supplier_gstin}{r.supplier && r.supplier_name && r.supplier_name !== r.supplier ? ` · ${r.supplier}` : ""}
          </div>
        </>
      ),
    },
    { key: "supplier_gstin", label: "Supplier GSTIN", value: (r) => r.supplier_gstin, hidden: true },
    { key: "supplier_id", label: "Supplier ID", value: (r) => r.supplier, hidden: true },
    only
      ? {
        key: "bills", label: `Bills · ${only.label}`, amount: true, filter: "count", value: (r) => periodBills(r, only),
        render: (r) => <span className="font-semibold tabular-nums text-rose-700 dark:text-rose-400">{count(periodBills(r, only))}</span>,
        total: (rows) => count(sum(rows, (r) => periodBills(r, only))),
      }
      : {
        key: "bills", label: "Bills", amount: true, filter: "count", value: (r) => r.bills, total: (rows) => count(sum(rows, (r) => r.bills)),
        render: (r) => (r.bills && drillOf(r.drill, "bills")
          ? <Figure drill={drillOf(r.drill, "bills")} shown={r.bills} label={`Bills of ${r.supplier_name || r.supplier_gstin}`}>{count(r.bills)}</Figure>
          : <span className="tabular-nums">{count(r.bills)}</span>),
      },
    {
      key: "claimed_tax", label: "Claimed tax", amount: true, value: (r) => r.claimed_tax,
      render: (r) => (r.claimed_tax && drillOf(r.drill, "claimed_tax")
        ? <Figure drill={drillOf(r.drill, "claimed_tax")} shown={r.claimed_tax} label={`Tax claimed on ${r.supplier_name || r.supplier_gstin}'s bills`}>{amount(r.claimed_tax)}</Figure>
        : <Amount value={r.claimed_tax} />),
    },
    {
      key: "cancelled_on", label: "GSTIN cancelled on", value: (r) => r.cancelled_on ?? "",
      // Red only when a bill is dated on or after it; a GSTIN cancelled after every invoice is shown plainly.
      render: (r) => (r.cancelled_on ? (
        <>
          <span className={r.a1 > 0 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-2"}>{date(r.cancelled_on)}</span>
          {r.a1 > 0 && (
            <div className="text-xs text-rose-700 dark:text-rose-400">
              {count(r.a1)} {r.a1 === 1 ? "bill" : "bills"} on or after it
              {!!r.a1_explained && <span className="text-accent"> · {count(r.a1_explained)} explained</span>}
            </div>
          )}
          {!!r.a1_unknown && <div className="text-xs text-amber-700 dark:text-amber-400">{count(r.a1_unknown)} {r.a1_unknown === 1 ? "bill" : "bills"}: cannot be told</div>}
          {!r.a1 && !r.a1_unknown && <div className="text-xs text-ink-3">after every bill</div>}
        </>
      ) : <span className="text-ink-3">—</span>),
    },
    { key: "a1", label: "Bills after cancellation", amount: true, filter: "count", value: (r) => r.a1, hidden: true },
    // Counts of bills and periods, not rupees. "Not known" is no number: it never matches a ≥ / ≤ filter, sorts last
    // whichever way, and the total counts only what is known, saying how many it leaves out.
    { key: "not_in_gstr1", label: "Not in its GSTR-1", amount: true, filter: "count", value: (r) => r.not_in_gstr1, csv: (r) => r.not_in_gstr1 ?? "not known", render: (r) => known(r.not_in_gstr1), total: (rows) => knownTotal(rows, (r) => r.not_in_gstr1) },
    { key: "gstr3b_not_filed", label: "GSTR-3B not filed", amount: true, filter: "count", value: (r) => r.gstr3b_not_filed, csv: (r) => r.gstr3b_not_filed ?? "not known", render: (r) => (
        <>
          {known(r.gstr3b_not_filed)}
          {r.gstr3b_not_filed != null && !!r.gstr3b_not_known && (
            <div className="text-[11px] text-amber-700 dark:text-amber-400" title="Periods GSTR-2A was not downloaded late enough to judge">
              + {count(r.gstr3b_not_known)} not known
            </div>
          )}
        </>
      ),
      total: (rows) => knownTotal(rows, (r) => r.gstr3b_not_filed) },
    { key: "not_known", label: "Not settled yet", amount: true, filter: "count", value: (r) => r.not_known, csv: (r) => r.not_known ?? "not known", render: (r) => (r.not_known == null ? known(null) : <span className={r.not_known ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}>{count(r.not_known)}</span>), total: (rows) => knownTotal(rows, (r) => r.not_known) },
    { key: "state", label: "State", value: (r) => STATE_LABEL[r.state] ?? r.state, render: (r) => <Badge tone={STATE_TONE[r.state] ?? "muted"}>{STATE_LABEL[r.state] ?? r.state}</Badge> },
  ];
}
