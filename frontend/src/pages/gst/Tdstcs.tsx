// TDS / TCS credits: tax deducted by a government buyer (TDS, GSTR-7) or collected by an e-commerce operator (TCS,
// GSTR-8) that the portal credits to the company, against what the books record as receivable, per GSTIN and period.
import { Fragment } from "react";
import { Message } from "../../Layout";
import { HEADS, getTdsTcs, type DrillRef, type Heads, type TdsTcsRow } from "../../gst/api";
import { Figure, drillOf } from "../../gst/Breakup";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, amount, byPeriod, humanize, periodLabel, taxOf } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead, usePeriodFilter, periodChip } from "../../gst/ui";

export default function Tdstcs() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  // Opened from a month close step: that GSTR-3B period's months only.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getTdsTcs(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const every = loaded.data ?? [];
  const rows = every.filter((r) => only.has(r.period));
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? g;
  const noAccounts = every.some((r) => !r.accounts_set);

  return (
    <div className="space-y-5">
      <PageHead title="TDS / TCS credits" caption="Tax deducted (TDS) or collected by an e-commerce operator (TCS) that the portal credits to the company, against the books."
        range filters={[periodChip(only)]} shown={loaded.data && only.active ? [rows.length, every.length] : null}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>
      {noAccounts && (
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          <p className="min-w-0">
            <b>Set the receivable accounts.</b> The books' side cannot be worked out until the TDS and TCS receivable accounts are
            set in Accounts Intelligence Settings (GST TDS / TCS accounts).
          </p>
          <a className="btn" href="/app/accounts-intelligence-settings">Settings</a>
        </section>
      )}
      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && !every.length && <Message>Not applicable: no TDS or TCS credit on the portal and none in the books since the start period.</Message>}
      {!!every.length && !rows.length && <Message>No TDS or TCS credit on the portal or in the books in {only.period ? only.label : "the period chosen"}.</Message>}
      {!!rows.length && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[820px] text-sm">
              <thead className="bg-sunken/60">
                <tr className="caps">
                  <th className="px-4 py-2 text-left font-semibold">GSTIN</th>
                  <th className="px-3 py-2 text-left font-semibold">Period</th>
                  <th className="px-3 py-2 text-left font-semibold">Kind</th>
                  {["On the portal", "In the books", "Portal − books"].map((h) => <th key={h} className="px-3 py-2 text-right font-semibold">{h}</th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {[...rows].sort((a, b) => byPeriod(b.period, a.period) || a.gstin.localeCompare(b.gstin)).map((r) => <Row key={`${r.gstin}|${r.period}|${r.kind}`} row={r} state={state(r.gstin)} />)}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function Row({ row: r, state }: { row: TdsTcsRow; state: string }) {
  return (
    <Fragment>
      <tr className="align-top">
        <td className="px-4 py-2"><div>{state}</div><div className="text-xs tabular-nums text-ink-3">{r.gstin}</div></td>
        <td className="whitespace-nowrap px-3 py-2">{periodLabel(r.period)}</td>
        <td className="px-3 py-2"><Badge tone="muted">{r.kind}</Badge></td>
        {r.compared === "total" ? (
          <>
            <TotalCell value={r.total?.portal} missing={PORTAL_UNKNOWN} drill={drillOf(r.drill, "portal")} label={`${r.kind} on the portal ${periodLabel(r.period)}`} />
            <TotalCell value={r.total?.books} note="one account for every head: totals only" drill={drillOf(r.drill, "books")} label={`${r.kind} in the books ${periodLabel(r.period)}`} />
            <TotalCell value={r.total?.difference} strong />
          </>
        ) : (
          <>
            <HeadsCell h={r.portal} missing={PORTAL_UNKNOWN} drill={drillOf(r.drill, "portal")} label={`${r.kind} on the portal ${periodLabel(r.period)}`} />
            <HeadsCell h={r.books} missing={r.accounts_set ? "—" : "accounts not set"} drill={drillOf(r.drill, "books")} label={`${r.kind} in the books ${periodLabel(r.period)}`} />
            <HeadsCell h={r.difference} strong />
          </>
        )}
      </tr>
      {!!r.operators?.length && (
        <tr className="!border-t-0">
          <td />
          <td colSpan={5} className="px-3 pb-3">
            <table className="w-full max-w-xl text-xs">
              <thead><tr className="caps"><th className="py-1 text-left font-semibold">Operator (ETIN)</th><th className="py-1 text-right font-semibold">Sales through it</th><th className="py-1 text-right font-semibold">TCS credit</th></tr></thead>
              <tbody className="divide-y divide-line">
                {r.operators.map((o) => (
                  <tr key={o.etin}>
                    <td className="py-1 tabular-nums">{o.etin}</td>
                    <td className="py-1 text-right tabular-nums">
                      {o.sales_value && drillOf(o.drill, "sales_value")
                        ? <Figure drill={drillOf(o.drill, "sales_value")} shown={o.sales_value} label={`Sales through ${o.etin}`}>{amount(o.sales_value)}</Figure> : amount(o.sales_value)}
                    </td>
                    <td className={`py-1 text-right tabular-nums ${o.credit ? "" : "font-semibold text-amber-700 dark:text-amber-400"}`}>
                      {o.credit == null ? "not known" : o.credit
                        ? (drillOf(o.drill, "credit") ? <Figure drill={drillOf(o.drill, "credit")} shown={o.credit} label={`TCS credit from ${o.etin}`}>{amount(o.credit)}</Figure> : amount(o.credit))
                        : "none yet"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

const PORTAL_UNKNOWN = "not known (GSTR-2A off or not downloaded)";

function TotalCell({ value, strong, note, missing, drill, label = "" }: {
  value: number | null | undefined; strong?: boolean; note?: string; missing?: string; drill?: DrillRef; label?: string;
}) {
  if (value == null && missing) return <td className="px-3 py-2 text-right text-xs text-amber-700 dark:text-amber-400">{missing}</td>;
  const off = strong && value != null && Math.abs(value) >= 1;
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${off ? "font-semibold text-rose-700 dark:text-rose-400" : strong ? "text-ink-3" : ""}`} title={note}>
      {drill && value ? <Figure drill={drill} shown={value} label={label}>{amount(value)}</Figure> : amount(value)}
      {note && <div className="text-[10px] text-ink-3">totals only</div>}
    </td>
  );
}

function HeadsCell({ h, strong, missing, drill, label = "" }: { h: Heads | null | undefined; strong?: boolean; missing?: string; drill?: DrillRef; label?: string }) {
  if (!h) return <td className={`px-3 py-2 text-right text-xs ${missing === PORTAL_UNKNOWN ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}`}>{missing ?? "—"}</td>;
  const off = strong && HEADS.some((k) => Math.abs(h[k]) >= 1);
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${off ? "font-semibold text-rose-700 dark:text-rose-400" : strong ? "text-ink-3" : ""}`}
      title={HEADS.map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(" · ")}>
      {drill && taxOf(h) ? <Figure drill={drill} shown={h} label={label}>{amount(taxOf(h))}</Figure> : amount(taxOf(h))}
    </td>
  );
}
