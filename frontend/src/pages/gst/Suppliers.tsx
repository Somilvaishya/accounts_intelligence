// Suppliers: each supplier GSTIN the company buys from, with what could make its credit unsafe: a GSTIN cancelled on
// or before the invoice date, bills missing from the supplier's GSTR-1, and periods whose GSTR-3B it has not filed.
// The last two come from GSTR-2A: without it they are not known, and the page says so.
import { useCallback, useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import { date } from "../../format";
import { Message } from "../../Layout";
import { getSuppliers, type SupplierRow } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { count, deskUrl, humanize, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead } from "../../gst/ui";

const troubled = (r: SupplierRow) => !!r.cancelled_on || (r.not_in_gstr1 ?? 0) > 0 || (r.gstr3b_not_filed ?? 0) > 0 || !/^(ok|fine)$/i.test(r.state);
const STATE_TONE: Record<string, Tone> = { ok: "good", fine: "good", cancelled: "bad", red: "bad", amber: "warn", unknown: "warn" };

export default function Suppliers() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const problems = params.get("show") === "problems";
  const loaded = useLoad(() => whenBoot(shell, () => getSuppliers(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => loaded.data ?? [], [loaded.data]);
  const rows = useMemo(() => (problems ? all.filter(troubled) : all), [all, problems]);
  const columns = useMemo(() => supplierColumns(), []);
  const search = useCallback((r: SupplierRow) => `${r.supplier_gstin} ${r.supplier ?? ""} ${r.state}`, []);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  // Without GSTR-2A neither count is known: the server sends null for both.
  const noTwoA = all.length > 0 && all.every((r) => r.not_in_gstr1 == null && r.gstr3b_not_filed == null);
  const chip = (on: boolean) => `rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${on ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`;

  return (
    <div className="space-y-5">
      <PageHead title="Suppliers" caption="Each supplier GSTIN, with what could make its credit unsafe: a cancelled GSTIN, bills missing from its GSTR-1, an unfiled GSTR-3B.">
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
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

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Show">
        <button aria-pressed={!problems} className={chip(!problems)} onClick={() => setParams((p) => { const n = new URLSearchParams(p); n.delete("show"); return n; }, { replace: true })}>
          Every supplier <span className="tabular-nums opacity-70">{loaded.data ? count(all.length) : ""}</span>
        </button>
        <button aria-pressed={problems} className={chip(problems)} onClick={() => setParams((p) => { const n = new URLSearchParams(p); n.set("show", "problems"); return n; }, { replace: true })}>
          With problems <span className="tabular-nums opacity-70">{loaded.data ? count(all.filter(troubled).length) : ""}</span>
        </button>
        <Link className="ml-auto text-xs text-ink-3 hover:text-accent" to={shell.link("/gst/issues", { area: "suppliers" })}>Supplier issues →</Link>
      </div>

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <DataTable rows={rows} columns={columns} rowKey={(r) => r.supplier_gstin} search={search} searchPlaceholder="GSTIN or supplier"
            csvName={`gst-suppliers${gstin ? `-${gstin}` : ""}.csv`} resetKey={problems ? "p" : "a"}
            empty={problems ? "No supplier with a problem." : "No supplier yet."} minWidth="900px" />
        </section>
      )}
    </div>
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
      render: (r) => (r.cancelled_on ? <span className="font-semibold text-rose-700 dark:text-rose-400">{date(r.cancelled_on)}</span> : <span className="text-ink-3">—</span>),
    },
    { key: "not_in_gstr1", label: "Not in its GSTR-1", amount: true, value: (r) => r.not_in_gstr1 ?? -1, csv: (r) => r.not_in_gstr1 ?? "not known", render: (r) => known(r.not_in_gstr1) },
    { key: "gstr3b_not_filed", label: "GSTR-3B not filed", amount: true, value: (r) => r.gstr3b_not_filed ?? -1, csv: (r) => r.gstr3b_not_filed ?? "not known", render: (r) => known(r.gstr3b_not_filed) },
    { key: "state", label: "State", value: (r) => r.state, render: (r) => <Badge tone={STATE_TONE[r.state.toLowerCase()] ?? (troubled(r) ? "warn" : "muted")}>{r.state}</Badge> },
  ];
}
