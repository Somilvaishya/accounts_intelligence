// Inter-company GST (group server): each bill one group company booked from another, from the seller's invoice to
// the buyer's claim: matched, IMS action, in GSTR-2B, claimed. Rows with a failing step are red and come first.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { acronym, date, knowCompanies, short } from "../../format";
import { Message } from "../../Layout";
import { HEADS, getChain, type ChainRow } from "../../gst/api";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, STEP_LABEL, count, imsTone, periodKey, periodLabel, taxOf } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, PageHead } from "../../gst/ui";

export default function GroupChain() {
  const shell = useGst();
  const [params, setParams] = useSearchParams();
  const a = params.get("a") || undefined;
  const b = params.get("b") || undefined;
  const loaded = useGstLoad(() => getChain(a && b ? a : undefined, a && b ? b : undefined), `${a && b ? `${a}|${b}` : ""}|${shell.version}`);
  const [companies, setCompanies] = useState<Map<string, string>>(new Map());

  // Remember every company seen, so the pair filter keeps its choices when the list narrows.
  useEffect(() => {
    const rows = loaded.data?.rows ?? [];
    if (!rows.length) return;
    knowCompanies(rows.flatMap((r) => [nameOf(r.buyer), nameOf(r.seller)]));
    setCompanies((known) => {
      const next = new Map(known);
      for (const r of rows) {
        next.set(r.buyer.pan, nameOf(r.buyer));
        next.set(r.seller.pan, nameOf(r.seller));
      }
      return next;
    });
  }, [loaded.data]);

  // The server narrows to a pair only when both companies are chosen; one company alone is filtered here.
  const rows = useMemo(
    () => (loaded.data?.rows ?? []).filter((r) => (a && b) || [a, b].every((pan) => !pan || r.buyer.pan === pan || r.seller.pan === pan)).sort((x, y) =>
      (x.state === "red" ? 0 : 1) - (y.state === "red" ? 0 : 1) || (y.bill_date ?? "").localeCompare(x.bill_date ?? "")),
    [loaded.data, a, b],
  );
  const red = rows.filter((r) => r.state === "red").length;
  const search = useCallback(
    (r: ChainRow) => [nameOf(r.buyer), nameOf(r.seller), r.bill, r.bill_no, r.matched_sale, r.supplier_gstin, r.buyer_gstin].join(" "),
    [],
  );
  const choose = (key: "a" | "b", value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const options = [...companies.entries()].sort((x, y) => x[1].localeCompare(y[1]));

  return (
    <div className="space-y-5">
      <PageHead title="Inter-company GST" caption="A group company's sales invoice to another's purchase bill: matched, IMS action, in GSTR-2B, claimed"
        shown={loaded.data && (a || b) && !(a && b) ? [rows.length, loaded.data.rows.length] : null}
        filters={[
          !!a && { key: "a", label: <>Company: {short(companies.get(a) ?? a)}</>, params: ["a"], title: "Every company" },
          !!b && { key: "b", label: <>With: {short(companies.get(b) ?? b)}</>, params: ["b"], title: "Every other company" },
        ]}>
        <select className="field max-w-[45vw]" value={a ?? ""} onChange={(e) => choose("a", e.target.value)} aria-label="Company">
          <option value="">Every company</option>
          {options.map(([pan, name]) => <option key={pan} value={pan}>{short(name)}</option>)}
        </select>
        <span className="text-ink-3">↔</span>
        <select className="field max-w-[45vw]" value={b ?? ""} onChange={(e) => choose("b", e.target.value)} aria-label="Other company">
          <option value="">Every other</option>
          {options.filter(([pan]) => pan !== a).map(([pan, name]) => <option key={pan} value={pan}>{short(name)}</option>)}
        </select>
      </PageHead>

      {loaded.error && (
        <Message tone="error">
          The inter-company GST data could not be loaded. Company sites send it once their GST sync is set up.
          <span className="mt-1 block text-xs opacity-80">{loaded.error}</span>
        </Message>
      )}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <div className="card p-4">
              <span className="caps">Bills</span>
              <div className="mt-1.5 text-2xl font-semibold tabular-nums">{count(rows.length)}</div>
            </div>
            <div className="card p-4">
              <span className="caps">Red</span>
              <div className={`mt-1.5 text-2xl font-semibold tabular-nums ${red ? "text-rose-700 dark:text-rose-400" : "text-emerald-700 dark:text-emerald-400"}`}>{count(red)}</div>
              <div className="mt-0.5 text-xs text-ink-3">a step fails</div>
            </div>
            <div className="card col-span-2 p-4 sm:col-span-1">
              <span className="caps">Fine</span>
              <div className="mt-1.5 text-2xl font-semibold tabular-nums">{count(rows.length - red)}</div>
              <div className="mt-0.5 text-xs text-ink-3">matched through to claimed</div>
            </div>
          </div>
          {loaded.data.truncated && (
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
              The list is cut short: the server lists at most 5,000 bills. Choose a pair of companies to see all of theirs.
            </p>
          )}
          <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
            <DataTable searchParam="q"
              rows={rows}
              columns={COLUMNS}
              rowKey={(r) => `${r.buyer.pan}|${r.bill}`}
              search={search}
              searchPlaceholder="Company, bill, invoice, GSTIN"
              csvName={`inter-company-gst${a ? `-${a}` : ""}${b ? `-${b}` : ""}.csv`}
              rowClass={(r) => (r.state === "red" ? "bg-rose-50/50 dark:bg-rose-500/5" : "")}
              resetKey={`${a}|${b}`}
              empty="No bill between group companies."
              minWidth="1400px"
            />
          </section>
        </>
      )}
    </div>
  );
}

/** A company's name, or its PAN when the server does not know the name. */
const nameOf = (company: { pan: string; name: string | null }) => company.name || company.pan;

const COLUMNS: Column<ChainRow>[] = [
  {
    key: "state", label: "State", value: (r) => r.state,
    render: (r) => <Badge tone={r.state === "red" ? "bad" : "good"}>{r.state === "red" ? "Red" : "Fine"}</Badge>,
  },
  {
    key: "pair", label: "Seller → buyer", value: (r) => `${nameOf(r.seller)} ${nameOf(r.buyer)}`, csv: (r) => `${nameOf(r.seller)} → ${nameOf(r.buyer)}`,
    render: (r) => <span className="whitespace-nowrap font-medium" title={`${nameOf(r.seller)} → ${nameOf(r.buyer)}`}>{acronym(nameOf(r.seller))} → {acronym(nameOf(r.buyer))}</span>,
  },
  {
    key: "sale", label: "Seller's invoice", value: (r) => r.matched_sale ?? "",
    render: (r) => r.matched_sale ? <span className="font-medium">{r.matched_sale}</span> : <Badge tone="bad">Not matched</Badge>,
  },
  {
    key: "bill", label: "Buyer's bill", value: (r) => `${r.bill} ${r.bill_no ?? ""}`, csv: (r) => r.bill,
    render: (r) => <><div className="font-medium">{r.bill}</div><div className="text-xs text-ink-3">{r.bill_no} · {date(r.bill_date)}</div></>,
  },
  { key: "bill_no", label: "Bill no", value: (r) => r.bill_no, hidden: true },
  { key: "bill_date", label: "Bill date", value: (r) => r.bill_date, hidden: true },
  {
    key: "gstins", label: "GSTINs", value: (r) => `${r.supplier_gstin ?? ""} ${r.buyer_gstin ?? ""}`, csv: (r) => `${r.supplier_gstin ?? ""} → ${r.buyer_gstin ?? ""}`,
    render: (r) => <div className="text-xs tabular-nums text-ink-2"><div>{r.supplier_gstin ?? "—"}</div><div>→ {r.buyer_gstin ?? "—"}</div></div>,
  },
  {
    key: "ims", label: "IMS action", value: (r) => r.ims_action ?? "",
    render: (r) => <Badge tone={imsTone(r.ims_action)}>{r.ims_action || "Not in IMS"}</Badge>,
  },
  {
    key: "2b", label: "In 2B", value: (r) => (r.period_2b ? `${periodKey(r.period_2b)} ${periodLabel(r.period_2b)}` : ""),
    csv: (r) => (r.period_2b ? periodLabel(r.period_2b) : ""),
    render: (r) => r.period_2b ? <span className="whitespace-nowrap">{periodLabel(r.period_2b)}</span> : <span className="text-xs text-rose-700 dark:text-rose-400">Not in 2B</span>,
  },
  {
    key: "claimed", label: "Claimed", value: (r) => `${r.status ?? ""} ${periodLabel(r.claimed_in)}`,
    csv: (r) => [r.status, r.claimed_in && periodLabel(r.claimed_in)].filter(Boolean).join(" "),
    render: (r) => r.status === "Claimed"
      ? <Badge tone="good">{periodLabel(r.claimed_in)}</Badge>
      : <span className="text-xs text-ink-2">{r.status || "—"}</span>,
  },
  {
    key: "step", label: "Fails at", value: (r) => (r.step ? `Step ${r.step} ${STEP_LABEL[r.step] ?? ""}` : ""),
    render: (r) => r.step ? <span className="whitespace-nowrap text-xs text-rose-700 dark:text-rose-400">{r.step}. {STEP_LABEL[r.step] ?? ""}</span> : <span className="text-ink-3">—</span>,
  },
  ...HEADS.map((h): Column<ChainRow> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
  { key: "total", label: "Total", amount: true, value: (r) => taxOf(r), render: (r) => <b><Amount value={taxOf(r)} /></b> },
];
