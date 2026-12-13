// Returns: every month of every GSTIN with its GSTR-1 and GSTR-3B status and the books against what was filed, each
// opening its detail page; the year's GSTR-9 above its months. Counts that filter in one click: overdue, differs,
// status not known, to file. Built on the GSTR-1, GSTR-3B and annual endpoints.
import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  STATUS_UNKNOWN, downloadExcel, getAnnual, getGstr1Periods, getGstr3bPeriods, type Annual, type Gstr1Period, type Gstr3bPeriod, type GstinRef,
} from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { Figure, drillOf } from "../../gst/Breakup";
import { ExportMenu } from "../../gst/Export";
import { useGstLoad } from "../../gst/fresh";
import {
  GSTR1_TONE, GSTR3B_TONE, HELP, byPeriod, count, financialYear, gstinPlace, periodLabel, periodsBetween, rupees, taxOf, type Tone,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, CountChips, MoreMenu, PageHead, inRange, type CountChip } from "../../gst/ui";

interface Line {
  gstin: GstinRef;
  period: string;
  g1?: Gstr1Period;
  g3?: Gstr3bPeriod;
}

const today = () => new Date().toISOString().slice(0, 10);
const fyKey = (period: string) => {
  const y = financialYear(period);
  return { key: `${y.from.slice(2)}-${y.to.slice(2)}`, label: y.label };
};

const overdue3 = (g3?: Gstr3bPeriod) => !!g3 && !g3.filed && g3.status !== STATUS_UNKNOWN && !!g3.due_date && g3.due_date < today();
const SHOWS: [string, string, Tone, (l: Line) => boolean][] = [
  ["overdue", "Overdue", "bad", (l) => l.g1?.status === "Overdue" || overdue3(l.g3)],
  ["differs", "Differs", "bad", (l) => l.g1?.status === "Differs" || l.g3?.status === "Differs" || l.g3?.status === "Partly unreadable"],
  ["unknown", STATUS_UNKNOWN, "warn", (l) => l.g1?.status === STATUS_UNKNOWN || l.g3?.status === STATUS_UNKNOWN],
  ["to_file", "To file", "warn", (l) => l.g1?.status === "Due" || (!!l.g3 && !l.g3.filed && !overdue3(l.g3) && l.g3.status !== STATUS_UNKNOWN && !!l.g3.due_date)],
];

/** GSTR-9's state for a year, from what is stored: not worked out, differs, incomplete, or ties. */
function annualState(a: Annual | null | undefined): [string, Tone, string] {
  if (a === undefined) return ["…", "muted", "Loading"];
  if (!a || !a.computed_on) return ["Not worked out", "muted", "Open the year to work GSTR-9 out"];
  const differs = (a.check_states ?? []).filter((c) => c.state === "differs").length || a.checks.filter((c) => !c.explained && c.severity === "red").length;
  if (differs) return ["Differs", "bad", `${differs} ${differs === 1 ? "check differs" : "checks differ"}`];
  if (!a.complete) return ["Incomplete", "warn", a.missing.join(" · ") || "Months or returns not here yet"];
  return ["Ties", "good", "Every check of the year ties"];
}

export default function Returns() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const { gstin, range } = shell;
  const show = SHOWS.some(([k]) => k === params.get("show")) ? params.get("show")! : "";
  const gstins = useMemo(() => (boot ? boot.gstins.filter((g) => !g.isd && (!gstin || g.gstin === gstin)) : []), [boot, gstin]);
  const years = useMemo(() => (boot ? [...new Map(periodsBetween(boot.start_period, boot.latest_period).map((p) => [fyKey(p).key, fyKey(p)])).values()].reverse() : []),
    [boot]);

  const loaded = useGstLoad(() => whenBoot(shell, () => Promise.all([getGstr1Periods(gstin || undefined), getGstr3bPeriods(gstin || undefined)])),
    `${gstin}|${shell.version}|${!!boot}`);
  const annual = useGstLoad(() => whenBoot(shell, () => Promise.all(gstins.flatMap((g) => years.map((y) =>
    getAnnual(g.gstin, y.key).then((a) => [`${g.gstin}|${y.key}`, a] as const, () => [`${g.gstin}|${y.key}`, null] as const))))),
  `${gstins.map((g) => g.gstin).join(",")}|${years.map((y) => y.key).join(",")}|${shell.version}|${!!boot}`);
  const annuals = useMemo(() => new Map<string, Annual | null>(annual.data ?? []), [annual.data]);

  const lines = useMemo(() => {
    const map = new Map<string, Line>();
    const [g1s, g3s] = loaded.data ?? [[], []];
    const of = (g: string, period: string) => {
      const ref = gstins.find((x) => x.gstin === g);
      if (!ref) return null;
      const k = `${g}|${period}`;
      const line = map.get(k) ?? { gstin: ref, period };
      map.set(k, line);
      return line;
    };
    for (const p of g1s) { const l = of(p.gstin, p.period); if (l) l.g1 = p; }
    for (const p of g3s) { const l = of(p.gstin, p.period); if (l) l.g3 = p; }
    return [...map.values()].filter((l) => inRange(range, l.period))
      .sort((a, b) => byPeriod(b.period, a.period) || gstins.indexOf(a.gstin) - gstins.indexOf(b.gstin));
  }, [loaded.data, gstins, range.from, range.to]);
  const test = SHOWS.find(([k]) => k === show)?.[3];
  const shown = test ? lines.filter(test) : lines;
  const chips: CountChip<string>[] = SHOWS.map(([k, label, tone]) => ({ key: k, label, tone, count: loaded.data ? lines.filter(SHOWS.find(([x]) => x === k)![3]).length : undefined,
    title: k === "unknown" ? HELP[STATUS_UNKNOWN] : undefined }));

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const many = gstins.length > 1;
  const byYear = years.map((y) => ({ ...y, lines: shown.filter((l) => fyKey(l.period).key === y.key) }))
    .filter((y) => y.lines.length || (!show && (!range.from || inRange(range, `03${y.key.slice(5)}`) || inRange(range, `04${y.key.slice(0, 4)}`))));

  return (
    <div className="space-y-4">
      <PageHead title="Returns" range caption="GSTR-1, GSTR-3B and GSTR-9 of each month: their status, and the books against what was filed"
        filters={[show && { key: "show", label: <>{SHOWS.find(([k]) => k === show)?.[1]}</>, params: ["show"], title: "Every month" }]}>
        <ExportMenu name="returns" disabled={!shown.length}
          excel={() => downloadExcel("returns", [
            ["GSTIN", "Period", "GSTR-1 status", "GSTR-1 due", "GSTR-1 filed on", "GSTR-3B status", "GSTR-3B due", "GSTR-3B filed on"],
            ...shown.map((l) => [l.gstin.gstin, l.period, l.g1?.status, l.g1?.due_date, l.g1?.filing_date, l.g3?.status, l.g3?.due_date, l.g3?.filing_date]),
          ])}
          json={() => shown.map((l) => ({ gstin: l.gstin.gstin, period: l.period, gstr1: l.g1 ?? null, gstr3b: l.g3 ?? null }))}
          filters={show ? [SHOWS.find(([k]) => k === show)?.[1] ?? show] : []} />
      </PageHead>

      <CountChips label="Show" chips={chips} value={show}
        onChange={(k) => setParams((p) => { const n = new URLSearchParams(p); if (k) n.set("show", k); else n.delete("show"); return n; }, { replace: true })} />

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && !gstins.length && <Message>No GSTIN files GSTR-1 or GSTR-3B here.</Message>}
      {loaded.data && gstins.length > 0 && !byYear.length && <Message>No month matches.</Message>}
      <div className={`space-y-4 transition-opacity ${loaded.loading && loaded.data ? "opacity-60" : ""}`}>
        {loaded.data && byYear.map((y) => (
          <section key={y.key} className="card overflow-hidden" aria-label={y.label}>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-sunken/40 px-4 py-2.5">
              <h2 className="font-semibold tracking-tight">{y.label}</h2>
              <div className="flex flex-wrap items-center gap-1.5">
                {gstins.map((g) => {
                  const [label, tone, title] = annualState(annual.data ? annuals.get(`${g.gstin}|${y.key}`) : undefined);
                  return (
                    <Link key={g.gstin} to={shell.link("/gst/annual", { gstin: g.gstin, fy: y.key })} title={`GSTR-9 / 9C: ${title}`}
                      className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs hover:bg-surface">
                      <span className="font-medium text-ink-2">GSTR-9{many ? ` · ${gstinPlace(g)}` : ""}</span>
                      <Badge tone={tone}>{label}</Badge>
                    </Link>
                  );
                })}
              </div>
            </div>
            {!y.lines.length && <p className="px-4 py-3 text-sm text-ink-3">No month of this year matches.</p>}
            {y.lines.length > 0 && (
              <>
                <table className="hidden w-full text-sm md:table">
                  <thead className="text-left">
                    <tr className="caps border-b border-line">
                      <th className="px-4 py-2 font-semibold">Month</th>
                      <th className="px-3 py-2 font-semibold">GSTR-1 · books / filed tax</th>
                      <th className="px-3 py-2 font-semibold">GSTR-3B · books / filed</th>
                      <th className="w-10 px-2 py-2"><span className="sr-only">More</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {y.lines.map((l) => (
                      <tr key={`${l.gstin.gstin}|${l.period}`} className="align-top hover:bg-sunken/40">
                        <td className="px-4 py-2.5">
                          <div className="font-medium">{periodLabel(l.period)}</div>
                          {many && <div className="text-[11px] text-ink-3">{gstinPlace(l.gstin)} · <span className="tabular-nums">{l.gstin.gstin}</span></div>}
                        </td>
                        <td className="px-3 py-2.5"><Gstr1Cell l={l} shell={shell} /></td>
                        <td className="px-3 py-2.5"><Gstr3bCell l={l} shell={shell} /></td>
                        <td className="px-2 py-2"><LineMore l={l} shell={shell} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <ul className="divide-y divide-line md:hidden">
                  {y.lines.map((l) => (
                    <li key={`${l.gstin.gstin}|${l.period}`} className="space-y-2 px-4 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="font-medium">{periodLabel(l.period)}</div>
                          {many && <div className="truncate text-[11px] text-ink-3">{gstinPlace(l.gstin)} · {l.gstin.gstin}</div>}
                        </div>
                        <LineMore l={l} shell={shell} />
                      </div>
                      <Gstr1Cell l={l} shell={shell} />
                      <Gstr3bCell l={l} shell={shell} />
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        ))}
      </div>
      <p className="text-xs text-ink-3">{count(shown.length)} of {count(lines.length)} months shown. A status opens the return; a figure opens its documents.</p>
    </div>
  );
}

function Pair({ books, filed, booksDrill, filedDrill, label }: {
  books: number | null; filed: number | null; booksDrill?: ReturnType<typeof drillOf>; filedDrill?: ReturnType<typeof drillOf>; label: string;
}) {
  const fig = (v: number | null, d: ReturnType<typeof drillOf>, side: string) =>
    v == null ? <span className="text-ink-3">—</span> : d ? <Figure drill={d} shown={v} label={`${label}: ${side}`}>{rupees(v)}</Figure> : rupees(v);
  if (books == null && filed == null) return null;
  const differs = books != null && filed != null && Math.abs(books - filed) >= 1;
  return (
    <span className={`text-xs tabular-nums ${differs ? "text-rose-700 dark:text-rose-400" : "text-ink-2"}`}>
      {fig(books, booksDrill, "books")} <span className="text-ink-3">/</span> {fig(filed, filedDrill, "filed")}
    </span>
  );
}

function Gstr1Cell({ l, shell }: { l: Line; shell: GstShell }) {
  const p = l.g1;
  if (!p) return <span className="text-xs text-ink-3">GSTR-1 —</span>;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <Link to={shell.link("/gst/gstr1", { gstin: l.gstin.gstin, period: l.period })} className="inline-flex items-center gap-1.5 hover:opacity-80"
        title={p.status === STATUS_UNKNOWN ? HELP[STATUS_UNKNOWN] : `Open GSTR-1 ${periodLabel(l.period)}`}>
        <span className="text-xs font-medium text-ink-3 md:hidden">GSTR-1</span>
        <Badge tone={GSTR1_TONE[p.status] ?? "muted"}>{p.status}</Badge>
      </Link>
      <Pair books={p.books ? taxOf(p.books) : null} filed={p.filed ? taxOf(p.filed) : null} label={`GSTR-1 ${periodLabel(l.period)}`}
        booksDrill={drillOf(p.drill, "books")} filedDrill={drillOf(p.drill, "filed")} />
    </div>
  );
}

function Gstr3bCell({ l, shell }: { l: Line; shell: GstShell }) {
  const p = l.g3;
  if (!p) return <span className="text-xs text-ink-3" title="A quarterly filer files GSTR-3B for the quarter's last month">GSTR-3B · with the quarter</span>;
  const tax = p.tables["3.1a"];
  const itc = p.tables["4C"];
  const status = !p.filed && p.status === "Not filed" && p.due_date && p.due_date >= today() ? "To file" : p.status;
  return (
    <div className="space-y-0.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Link to={shell.link("/gst/gstr3b", { gstin: l.gstin.gstin, period: l.period })} className="inline-flex items-center gap-1.5 hover:opacity-80"
          title={p.status === STATUS_UNKNOWN ? HELP[STATUS_UNKNOWN] : p.filed ? `Open GSTR-3B ${periodLabel(l.period)}` : `The figures to file for ${periodLabel(l.period)}`}>
          <span className="text-xs font-medium text-ink-3 md:hidden">GSTR-3B</span>
          <Badge tone={status === "To file" ? "warn" : GSTR3B_TONE[p.status] ?? "muted"}>{status}</Badge>
        </Link>
        {p.filed && p.days_late ? <span className="text-[11px] text-amber-700 dark:text-amber-400">{count(p.days_late)} days late</span>
          : !p.filed && p.due_date ? <span className={`text-[11px] ${overdue3(p) ? "font-medium text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>due {date(p.due_date)}</span> : null}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-0.5">
        {tax && (tax.books || tax.filed) && (
          <span className="text-[11px] text-ink-3">Tax <Pair books={tax.books ? taxOf(tax.books) : null} filed={tax.filed ? taxOf(tax.filed) : null}
            label={`GSTR-3B ${periodLabel(l.period)} tax`} booksDrill={drillOf(tax.drill, "books")} filedDrill={drillOf(tax.drill, "filed")} /></span>
        )}
        {itc && (itc.books || itc.filed) && (
          <span className="text-[11px] text-ink-3">ITC <Pair books={itc.books ? taxOf(itc.books) : null} filed={itc.filed ? taxOf(itc.filed) : null}
            label={`GSTR-3B ${periodLabel(l.period)} ITC`} booksDrill={drillOf(itc.drill, "books")} filedDrill={drillOf(itc.drill, "filed")} /></span>
        )}
      </div>
    </div>
  );
}

function LineMore({ l, shell }: { l: Line; shell: GstShell }) {
  const g = l.gstin.gstin;
  return (
    <MoreMenu iconOnly label={`More for ${periodLabel(l.period)}`} items={[
      { key: "close", label: `Month close · ${periodLabel(l.period)}`, to: shell.link("/gst/close", { gstin: g, period: l.period }) },
      { key: "ledger", label: "Credit ledger", to: shell.link("/gst/ledger", { gstin: g }) },
      { key: "compare", label: "Compare documents", to: shell.link("/gst/compare", { gstin: g, period: l.period }) },
      { key: "portal", label: "Portal data", to: shell.link("/gst/portal", { gstin: g, period: l.period }) },
    ]} />
  );
}
