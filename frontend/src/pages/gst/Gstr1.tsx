// GSTR-1: sales as filed against the books, period by period, per GSTIN. Each period has a status, the books and
// filed totals per head, the difference and how many documents differ. Opening a period shows India Compliance's
// summary for the books and for the filed return side by side, then the documents that differ.
import { Fragment, useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { ago, date } from "../../format";
import { Message } from "../../Layout";
import {
  GSTR1_STATUSES, HEADS, STATUS_UNKNOWN, getGstr1Detail, getGstr1Periods, recomputeGstr1, type Drill, type DrillRef, type Gstr1Period, type Gstr1Row,
  type Gstr1SummaryRow, type Gstr1TableRow, type Heads, type TaxableHeads,
} from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGstLoad } from "../../gst/fresh";
import { GSTR1_TONE, HEAD_LABEL, HELP, amount, byPeriod, count, deskUrl, gstinPlace, humanize, periodLabel, rupees, settingsRoute, taxOf } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { StatusUnknownHint } from "../../gst/hints";
import { Badge, PageHead, inRange } from "../../gst/ui";

const NO_DATA = "Filed – no data";

export default function Gstr1() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params] = useSearchParams();
  // A link's period opens; with one GSTIN and one month chosen at the top, that month opens.
  const wanted = params.get("period") ?? (shell.range.from && shell.range.from === shell.range.to ? shell.range.to : null);
  const [openRow, setOpenRow] = useState<string | null>(null);
  const loaded = useGstLoad(() => whenBoot(shell, () => getGstr1Periods(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const every = loaded.data ?? [];
  // The shared period range narrows the periods listed.
  const list = every.filter((p) => inRange(shell.range, p.period));
  const byGstin = new Map<string, Gstr1Period[]>();
  for (const p of list) byGstin.set(p.gstin, [...(byGstin.get(p.gstin) ?? []), p]);
  const expanded = openRow ?? (wanted && gstin ? `${gstin}|${wanted}` : null);
  const noData = list.some((p) => p.status === NO_DATA);

  return (
    <div className="space-y-5">
      <PageHead title="GSTR-1" caption="Sales as filed against the books, period by period. Open a period to see India Compliance's summary of both and the documents that differ."
        range shown={loaded.data && (shell.range.from || shell.range.to) ? [list.length, every.length] : null}>
      </PageHead>

      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {GSTR1_STATUSES.map((s) => <Badge key={s} tone={GSTR1_TONE[s]} title={HELP[s]}>{s}</Badge>)}
      </div>
      {noData && (
        <section className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          <p className="font-semibold">“Filed – no data”: the GSTR-1 is filed, but what was filed is not here yet</p>
          <p className="mt-1">
            So the books cannot be compared with it, and the period cannot show as fine. To bring the filed data in, a
            System Manager turns on “Download GSTR-1 filed data” in{" "}
            <a className="font-medium underline hover:no-underline" href={settingsRoute(boot)} target="_blank" rel="noreferrer">Accounts Intelligence Settings</a>{" "}
            (India Compliance's GSTR-1 API must be on in its GST Settings too); then pull on Portal data and recompute the period.
          </p>
        </section>
      )}

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && list.length === 0 && (
        <Message>{every.length ? "No GSTR-1 period in the period chosen." : `No GSTR-1 period from ${periodLabel(boot.start_period)} yet.`}</Message>
      )}
      {loaded.data && list.length > 0 && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {[...byGstin.entries()].map(([g, periods]) => (
            <section key={g} className="card overflow-hidden">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
                <h2 className="font-semibold tracking-tight">
                  {gstinPlace(boot.gstins.find((x) => x.gstin === g)) || periods[0]?.state || g}{" "}
                  <span className="text-sm font-normal tabular-nums text-ink-3">{g}</span>
                </h2>
                <span className="text-xs text-ink-3">
                  {count(periods.filter((p) => p.status === "Ties").length)} tie · {count(periods.filter((p) => p.status === "Differs").length)} differ ·{" "}
                  {count(periods.filter((p) => p.status === NO_DATA).length)} filed with no data · {count(periods.filter((p) => p.status === "Overdue").length)} overdue
                  {periods.some((p) => p.status === STATUS_UNKNOWN) && <> · {count(periods.filter((p) => p.status === STATUS_UNKNOWN).length)} status not known</>}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1100px] text-sm">
                  <thead className="bg-sunken/60 text-left">
                    <tr className="caps">
                      <th className="px-4 py-2.5 font-semibold">Period</th>
                      <th className="px-4 py-2.5 font-semibold">Status</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Books tax</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Filed tax</th>
                      {HEADS.map((h) => <th key={h} className="px-3 py-2.5 text-right font-semibold">{HEAD_LABEL[h]} books − filed</th>)}
                      <th className="px-3 py-2.5 font-semibold">Documents differing</th>
                      <th className="px-4 py-2.5 font-semibold">Checked</th>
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
                              <td colSpan={11} className="bg-sunken/30 p-0">
                                <Detail period={p} shell={shell} />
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
    </div>
  );
}

function PeriodRow({ period: p, open, onToggle, portal }: { period: Gstr1Period; open: boolean; onToggle: () => void; portal: string }) {
  const diff = p.difference;
  const c = { mismatch: p.counts?.mismatch ?? 0, missing_in_gstr1: p.counts?.missing_in_gstr1 ?? 0, missing_in_books: p.counts?.missing_in_books ?? 0 };
  const differing = c.mismatch + c.missing_in_gstr1 + c.missing_in_books;
  return (
    <tr className="cursor-pointer align-top hover:bg-sunken/40" onClick={onToggle}>
      <td className="whitespace-nowrap px-4 py-3 font-medium">
        <button type="button" aria-expanded={open} className="inline-flex items-center gap-1.5 hover:text-accent"
          onClick={(e) => { e.stopPropagation(); onToggle(); }}>
          {periodLabel(p.period)}
          <span className="sr-only">{open ? "Hide" : "Show"} its documents</span>
        </button>
      </td>
      <td className="px-4 py-3">
        <Badge tone={GSTR1_TONE[p.status] ?? "muted"} title={HELP[p.status]}>{p.status}</Badge>
        <div className="mt-0.5 whitespace-nowrap text-[11px] text-ink-3">
          {p.filing_date ? `filed ${date(p.filing_date)}` : p.due_date ? `due ${date(p.due_date)}` : ""}
        </div>
        {p.status === STATUS_UNKNOWN && <StatusUnknownHint to={portal} />}
      </td>
      <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums" title={p.books ? `Taxable ${rupees(p.books.taxable)}` : "Not worked out yet"}>
        {p.books ? (
          <>
            {drillOf(p.drill, "books") ? <Figure drill={drillOf(p.drill, "books")} shown={p.books} label={`GSTR-1 ${periodLabel(p.period)} books`}>{amount(taxOf(p.books))}</Figure> : amount(taxOf(p.books))}
            <div className="text-[11px] text-ink-3">taxable {amount(p.books.taxable)}</div>
          </>
        ) : <span className="text-ink-3">—</span>}
      </td>
      <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums" title={p.filed ? `Taxable ${rupees(p.filed.taxable)}` : undefined}>
        {p.filed ? (
          <>
            {drillOf(p.drill, "filed") ? <Figure drill={drillOf(p.drill, "filed")} shown={p.filed} label={`GSTR-1 ${periodLabel(p.period)} filed`}>{amount(taxOf(p.filed))}</Figure> : amount(taxOf(p.filed))}
            <div className="text-[11px] text-ink-3">taxable {amount(p.filed.taxable)}</div>
            {p.filed.amendments && (
              <div className="text-[11px] text-ink-3" title="Net liability from amendments of earlier periods: not in the filed total">
                + amendments {amount(taxOf(p.filed.amendments))}
              </div>
            )}
          </>
        ) : <span className="text-ink-3">—</span>}
      </td>
      {HEADS.map((h) => (
        <td key={h} className={`whitespace-nowrap px-3 py-3 text-right tabular-nums ${diff && Math.abs(diff[h] ?? 0) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>
          {diff ? amount(diff[h]) : "—"}
        </td>
      ))}
      <td className="px-3 py-3 text-xs">
        {differing ? (
          <div className="space-y-0.5">
            {c.mismatch > 0 && <div>{count(c.mismatch)} differ</div>}
            {c.missing_in_gstr1 > 0 && <div>{count(c.missing_in_gstr1)} not in GSTR-1</div>}
            {c.missing_in_books > 0 && <div>{count(c.missing_in_books)} not in the books</div>}
          </div>
        ) : <span className="text-ink-3">{p.filed ? "none" : "—"}</span>}
      </td>
      <td className="whitespace-nowrap px-4 py-3 text-xs text-ink-3">{p.checked_on ? ago(p.checked_on) : "never"}</td>
      <td className="px-4 py-3 text-right">
        <span aria-hidden="true"><Icon name="chevronDown" className={`ml-auto block h-4 w-4 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} /></span>
      </td>
    </tr>
  );
}

/** One period: Recompute, the two summaries side by side, then the documents that differ. */
function Detail({ period: p, shell }: { period: Gstr1Period; shell: GstShell }) {
  const loaded = useGstLoad(() => getGstr1Detail(p.gstin, p.period), `${p.gstin}|${p.period}|${shell.version}`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const d = loaded.data;
  const recompute = async () => {
    setBusy(true);
    setError("");
    try {
      const row = await recomputeGstr1(p.gstin, p.period);
      shell.notify({ tone: row?.status === "Differs" || row?.status === "Overdue" ? "bad" : "good",
        text: `GSTR-1 ${periodLabel(p.period)} of ${p.gstin} is worked out again: ${row?.status ?? "done"}.` });
      shell.refresh();
    } catch (e) {
      setError((e as Error).message || "The server refused it.");
    }
    setBusy(false);
  };
  return (
    <div className="space-y-4 p-4" onClick={(e) => e.stopPropagation()}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="min-w-0 text-sm text-ink-2">{explain(p)}</p>
        {shell.boot?.can_act && (
          <button className="btn" disabled={busy} onClick={recompute} title="Work the books out against the filed GSTR-1 again">
            <Icon name="refresh" /> {busy ? "Working…" : "Recompute"}
          </button>
        )}
      </div>
      {error && <p className="text-sm text-rose-700 dark:text-rose-400" role="alert">{humanize(error)}</p>}
      {loaded.error && <p className="text-sm text-rose-700 dark:text-rose-400">{humanize(loaded.error)}</p>}
      {!d && !loaded.error && <p className="text-sm text-ink-3">Loading…</p>}
      {d?.note && (
        <p className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
          {humanize(d.note)}
        </p>
      )}
      {d && (
        <>
          {!!d.tables?.length && <Tables rows={d.tables} period={p} />}
          {d.tables === null && (
            <p className="text-xs text-ink-3">
              Table by table (4A, 4B, 5, 6A…): worked out on the next recompute of this period{shell.boot?.can_act ? " (Recompute above)" : ""}.
            </p>
          )}
          <div className="grid gap-4 xl:grid-cols-2">
            <Summary title="Books" rows={d.summary_books}
              empty={p.books ? "Nothing in this period." : "Not worked out yet: recompute the period to see the books' figures."} />
            {d.summary_filed
              ? <Summary title="Filed GSTR-1" rows={d.summary_filed} empty="Nothing filed in this period." />
              : (
                <section className="card flex items-center p-4 text-sm text-ink-3">
                  {p.status === NO_DATA
                    ? "The GSTR-1 is filed, but its filed data is not here: download it, then recompute."
                    : p.filing_date
                      ? "The GSTR-1 is filed, but its filed summary is not worked out here yet: recompute the period."
                      : p.status === STATUS_UNKNOWN ? "Filing status not known: no filed figures are here, only the books'."
                        : "Not filed yet: only the books' figures are here."}
                </section>
              )}
          </div>
          {p.filed?.amendments && (
            <p className="text-xs text-ink-2">
              The filed return also carries a net liability from amendments of earlier periods: {rupees(taxOf(p.filed.amendments))} tax
              on {rupees(p.filed.amendments.taxable)} taxable. It is kept out of the filed total compared here.
            </p>
          )}
          <Differing rows={d.rows} cut={sumCounts(p) > d.rows.length} total={sumCounts(p)} period={p} />
        </>
      )}
    </div>
  );
}

const sumCounts = (p: Gstr1Period) => (p.counts?.mismatch ?? 0) + (p.counts?.missing_in_gstr1 ?? 0) + (p.counts?.missing_in_books ?? 0);

function explain(p: Gstr1Period) {
  switch (p.status) {
    case "Ties": return "Books and the filed GSTR-1 agree on every head.";
    case "Differs": return "Books and the filed GSTR-1 differ: the documents below are why. Correct the books, or amend in the next GSTR-1.";
    case NO_DATA: return "Filed, but the filed data is not here, so it cannot be compared yet.";
    case STATUS_UNKNOWN: return `Not shown filed, and its filing status was not checked since its due date${p.due_date ? ` (${date(p.due_date)})` : ""}: it is not known whether it is late. Fetch the filing status on Portal data.`;
    case "Overdue": return `Not filed, and its due date${p.due_date ? ` (${date(p.due_date)})` : ""} has passed: a late fee runs until it is filed.`;
    case "Due": return `Not filed yet${p.due_date ? `: due ${date(p.due_date)}` : ""}. These are the figures to file.`;
    case "Not due": return "Not due yet. These are the books' figures so far.";
    case "Not computed": return "Filed, and the filed data is here, but the books are not compared with it yet: recompute it.";
    default: return "Not worked out yet: recompute it.";
  }
}

/** The documents behind one side of a table: a Drill per side, or one reference (the books'). */
function tableDrill(d: Gstr1TableRow["drill"], side: "books" | "filed" | "difference"): DrillRef | undefined {
  if (!d) return undefined;
  if (typeof (d as DrillRef).figure === "string") return side === "books" && (d as DrillRef).figure ? (d as DrillRef) : undefined;
  return drillOf(d as Drill, side);
}

/** A Table 14 line (14(a), 14(b)) whose filed figure is not known: the filed return's Table 14 is not downloaded. */
const unknown14 = (r: Gstr1TableRow) => r.filed_basis === null && !!r.note;

/** GSTR-1 table by table: the books against the filed return, each with its taxable value, tax and documents. */
function Tables({ rows, period: p }: { rows: Gstr1TableRow[]; period: Gstr1Period }) {
  const cell = (r: Gstr1TableRow, side: "books" | "filed", what: "taxable" | "tax") => {
    const h = r[side];
    // Table 14 of a filed return that is not downloaded: not known, never nil.
    if (!h && side === "filed" && unknown14(r)) return <span className="text-amber-700 dark:text-amber-400" title={humanize(r.note)}>not known</span>;
    if (!h) return <span className="text-ink-3">—</span>;
    const value = what === "taxable" ? h.taxable ?? 0 : taxOf(h as Partial<Heads>);
    const d = tableDrill(r.drill, side);
    return d && value ? <Figure drill={d} shown={what === "taxable" ? value : (h as Partial<Heads>)} label={`GSTR-1 ${r.table} ${side} ${what}`}>{amount(value)}</Figure> : amount(value);
  };
  // Books less filed, as the page's other columns: the server's difference is filed less books.
  const round2 = (v: number) => Math.round(v * 100) / 100;
  const diffOf = (r: Gstr1TableRow) => (r.difference ? round2(-taxOf(r.difference as Partial<Heads>))
    : r.books && r.filed ? round2(taxOf(r.books as Partial<Heads>) - taxOf(r.filed as Partial<Heads>)) : null);
  const diffTaxable = (r: Gstr1TableRow) => (r.difference ? round2(-(r.difference.taxable ?? 0))
    : r.books && r.filed ? round2((r.books.taxable ?? 0) - (r.filed.taxable ?? 0)) : null);
  return (
    <section className="card overflow-hidden" aria-label="GSTR-1 table by table">
      <div className="border-b border-line px-4 py-2.5">
        <h3 className="font-semibold tracking-tight">Table by table</h3>
        <p className="text-xs text-ink-3">Each GSTR-1 table, the books against what was filed{p.filed ? "" : " (not filed yet: the books only)"}. Open a figure for its documents.</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] text-xs">
          <thead className="bg-sunken/60">
            <tr className="caps text-right">
              <th className="px-3 py-2 text-left font-semibold">Table</th>
              <th className="px-2 py-2 font-semibold">Books taxable</th>
              <th className="px-2 py-2 font-semibold">Books tax</th>
              <th className="px-2 py-2 font-semibold">Docs</th>
              <th className="px-2 py-2 font-semibold">Filed taxable</th>
              <th className="px-2 py-2 font-semibold">Filed tax</th>
              <th className="px-2 py-2 font-semibold">Docs</th>
              <th className="px-3 py-2 font-semibold">Books − filed</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r, i) => {
              const diff = diffOf(r);
              const dt = diffTaxable(r);
              const off = r.state ? r.state === "differs" : (diff != null && Math.abs(diff) >= 1) || (dt != null && Math.abs(dt) >= 1);
              const dd = tableDrill(r.drill, "difference");
              return (
                <tr key={r.key ?? `${r.table}|${i}`} className={off ? "bg-rose-50/40 dark:bg-rose-500/5" : ""}>
                  <td className="px-3 py-1.5">
                    <span className="font-semibold">{r.table}</span>
                    {r.label && <span className="ml-1.5 text-ink-2">{r.label}</span>}
                    {r.filed_basis === "total" && <span className="ml-1.5"><Badge tone="muted" title={humanize(r.note)}>total only</Badge></span>}
                    {r.note && (
                      <div className={`mt-0.5 max-w-[34rem] text-[11px] ${unknown14(r) ? "text-amber-700 dark:text-amber-400" : "text-ink-3"}`}>{humanize(r.note)}</div>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{cell(r, "books", "taxable")}</td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{cell(r, "books", "tax")}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums text-ink-3">{count(r.books?.count ?? null)}</td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{cell(r, "filed", "taxable")}</td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{cell(r, "filed", "tax")}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums text-ink-3">{count(r.filed?.count ?? null)}</td>
                  <td className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${off ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}
                    title={dt != null ? `Taxable ${amount(dt)}` : undefined}>
                    {diff == null ? "—" : dd && off ? <Figure drill={dd} shown={diff} label={`GSTR-1 ${r.table} books less filed`}>{amount(diff)}</Figure> : amount(diff)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const SUMMARY_HEADS: [keyof Gstr1SummaryRow, string][] = [
  ["total_taxable_value", "Taxable"], ["total_igst_amount", "IGST"], ["total_cgst_amount", "CGST"], ["total_sgst_amount", "SGST"],
  ["total_cess_amount", "Cess"],
];

/** A summary row's figures as heads: what its documents add up to. */
const summaryHeads = (r: Gstr1SummaryRow) => ({
  taxable: Number(r.total_taxable_value ?? 0), igst: Number(r.total_igst_amount ?? 0), cgst: Number(r.total_cgst_amount ?? 0),
  sgst: Number(r.total_sgst_amount ?? 0), cess: Number(r.total_cess_amount ?? 0),
});

/** India Compliance's summary: each section, and its parts indented under it. */
function Summary({ title, rows, empty }: { title: string; rows: Gstr1SummaryRow[]; empty: string }) {
  return (
    <section className="card overflow-hidden">
      <h3 className="border-b border-line px-4 py-2.5 font-semibold tracking-tight">{title}</h3>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[500px] text-xs">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-3 py-2 text-left font-semibold">Section</th>
              {SUMMARY_HEADS.map(([, label]) => <th key={label} className="px-2 py-2 text-right font-semibold">{label}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r, i) => {
              const part = (r.indent ?? 0) > 0;
              return (
                <tr key={`${r.description}|${i}`} className={part ? "text-ink-2" : "font-medium"}>
                  <td className={`min-w-[8.5rem] py-1.5 pr-2 ${part ? "pl-7" : "pl-3"}`}>
                    {r.description}
                    {r.no_of_records ? <span className="ml-1.5 font-normal tabular-nums text-ink-3">· {r.no_of_records}</span> : null}
                  </td>
                  {SUMMARY_HEADS.map(([key, label]) => {
                    const value = Number(r[key] ?? 0);
                    const d = value ? drillOf(r.drill, "amounts") : undefined;
                    return (
                      <td key={label} className={`whitespace-nowrap px-2 py-1.5 text-right tabular-nums ${value ? "" : "text-ink-3"}`}>
                        {d ? <Figure drill={d} shown={summaryHeads(r)} label={`${title}: ${r.description} ${label}`}>{amount(value)}</Figure> : amount(value)}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
            {!rows.length && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-3">{empty}</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const STATUS_TONE: Record<string, "warn" | "bad"> = { Mismatch: "warn", "Missing in GSTR-1": "bad", "Missing in Books": "bad" };
const tax = (h: Partial<TaxableHeads> | null | undefined) => taxOf(h as Partial<Heads>);

type Keyed = Gstr1Row & { index: number };

function Differing({ rows, cut, total, period: p }: { rows: Gstr1Row[]; cut: boolean; total: number; period: Gstr1Period }) {
  const columns = useMemo(() => differingColumns(), []);
  // HSN and B2CS rows have no document number: their key in the section names them; the same key can repeat.
  const keyed = useMemo(() => rows.map((r, index): Keyed => ({ ...r, index })), [rows]);
  const search = useCallback((r: Gstr1Row) => [r.document_number, r.key, r.name, r.customer_name, r.customer_gstin, r.subcategory, r.match_status, r.differences].join(" "), []);
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-2.5">
        <h3 className="font-semibold tracking-tight">
          Documents that differ <span className="font-normal tabular-nums text-ink-3">{cut ? `${count(rows.length)} of ${count(total)}` : count(rows.length)}</span>
        </h3>
        <p className="text-xs text-ink-3">
          Not in GSTR-1: in the books, missing from the filed return. Not in the books: filed, with no document in the
          books. Differs: in both, with other figures.
        </p>
        {cut && (
          <p className="mt-1 text-xs font-medium text-amber-700 dark:text-amber-400">
            The list is cut: {count(total)} rows differ, the first {count(rows.length)} are kept here. Totals and CSV cover only these.
          </p>
        )}
      </div>
      <DataTable rows={keyed} columns={columns} rowKey={(r) => `${r.subcategory}|${r.key}|${r.index}`} search={search}
        searchPlaceholder="Document, customer, section" csvName={`gstr1-${p.gstin}-${p.period}.csv`} resetKey={`${p.gstin}|${p.period}`}
        empty={p.filed ? "No document differs." : p.status === "Not computed" ? "Not compared yet: recompute the period."
          : p.filing_date || p.status === STATUS_UNKNOWN ? "Nothing to compare until the filed data is here." : "Nothing to compare until the GSTR-1 is filed."} minWidth="1100px" />
    </section>
  );
}

function differingColumns(): Column<Keyed>[] {
  return [
    {
      key: "doc", label: "Document", value: (r) => `${r.document_number ?? r.key} ${r.name ?? ""}`, csv: (r) => r.document_number ?? r.key, className: "whitespace-nowrap",
      render: (r) => (
        <>
          {r.name && r.doctype
            ? <a className="inline-flex items-center gap-1 font-medium text-accent hover:underline" href={deskUrl(r.doctype, r.name)} target="_blank" rel="noreferrer">
                {r.document_number ?? r.name}<Icon name="external" className="h-3 w-3" />
              </a>
            : <span className="font-medium">{r.document_number || r.key || "—"}</span>}
          <div className="text-xs text-ink-3">{r.subcategory}</div>
        </>
      ),
    },
    { key: "subcategory", label: "Section", value: (r) => r.subcategory, hidden: true },
    { key: "date", label: "Date", value: (r) => r.document_date, render: (r) => <span className="whitespace-nowrap">{date(r.document_date)}</span> },
    {
      key: "customer", label: "Customer", value: (r) => `${r.customer_name ?? ""} ${r.customer_gstin ?? ""}`, csv: (r) => r.customer_name,
      render: (r) => <><div className="max-w-[12rem] truncate" title={r.customer_name ?? ""}>{r.customer_name ?? "—"}</div><div className="text-xs tabular-nums text-ink-3">{r.customer_gstin}</div></>,
    },
    { key: "customer_gstin", label: "Customer GSTIN", value: (r) => r.customer_gstin, hidden: true },
    {
      key: "status", label: "Status", value: (r) => r.match_status,
      render: (r) => <Badge tone={STATUS_TONE[r.match_status] ?? "warn"}>{r.match_status === "Mismatch" ? "Differs" : r.match_status}</Badge>,
    },
    {
      key: "differences", label: "What differs", value: (r) => r.differences, className: "min-w-[12rem]",
      render: (r) => <span className="text-xs text-ink-2">{r.differences || (r.match_status === "Mismatch" ? "—" : "the whole document")}</span>,
    },
    { key: "books", label: "Books tax", amount: true, value: (r) => tax(r.books) },
    { key: "filed", label: "Filed tax", amount: true, value: (r) => tax(r.filed) },
    {
      key: "diff", label: "Books − filed", amount: true, value: (r) => Math.round((tax(r.books) - tax(r.filed)) * 100) / 100,
      render: (r) => {
        const v = Math.round((tax(r.books) - tax(r.filed)) * 100) / 100;
        return <span className={Math.abs(v) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : ""}><Amount value={v} /></span>;
      },
    },
    { key: "books_taxable", label: "Books taxable", amount: true, value: (r) => r.books?.taxable ?? 0, hidden: true },
    { key: "filed_taxable", label: "Filed taxable", amount: true, value: (r) => r.filed?.taxable ?? 0, hidden: true },
  ];
}
