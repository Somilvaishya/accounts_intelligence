// The group grid (group server): every company's GSTINs over the last 12 months, each cell the worst status of
// that GSTIN and month with its red count, for every area or the one picked. Hovering a cell shows each area's
// counts; a GSTIN's cell also carries its GSTR-1 and GSTR-3B status. A company opens its own site in a new tab.
import { Fragment } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { ago, short } from "../../format";
import { Message } from "../../Layout";
import { getGrid, type CellStatus, type GridCell, type GridCompany } from "../../gst/api";
import { useGstLoad } from "../../gst/fresh";
import { AREAS, AREA_LABEL, BADGE, DROPPED_AREAS, GSTR1_TONE, GSTR3B_TONE, count, periodLabel, rupees, taxOf } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { PageHead } from "../../gst/ui";

const RANK: Record<CellStatus, number> = { none: 0, ok: 1, amber: 2, missing: 3, red: 4 };

const STYLE: Record<CellStatus, string> = {
  ok: "bg-emerald-500 text-white dark:bg-emerald-600",
  amber: "bg-amber-400 text-amber-950 dark:bg-amber-500",
  red: "bg-rose-600 text-white",
  missing: "bg-[#e3d2d4] text-rose-800 ring-1 ring-inset ring-slate-300 dark:bg-[#4a3437] dark:text-rose-200 dark:ring-slate-600",
  none: "",
};
const LABEL: Record<CellStatus, string> = { ok: "Fine", amber: "Amber", red: "Red", missing: "Data missing", none: "Nothing" };

/** A company's cell for a month: the worst of its GSTINs', with their counts added up. */
function companyCell(company: GridCompany, index: number): GridCell | null {
  const cells = company.gstins.map((g) => g.cells[index]).filter(Boolean);
  if (!cells.length) return null;
  const worst = cells.reduce((w, c) => (RANK[c.status] > RANK[w.status] ? c : w), cells[0]);
  const add = (key: "claimed" | "unclaimed") => cells.reduce(
    (t, c) => ({ count: t.count + c[key].count, igst: t.igst + c[key].igst, cgst: t.cgst + c[key].cgst, sgst: t.sgst + c[key].sgst, cess: t.cess + c[key].cess }),
    { count: 0, igst: 0, cgst: 0, sgst: 0, cess: 0 },
  );
  const areas: Record<string, { red: number; amber: number; explained: number }> = {};
  for (const c of cells) {
    for (const [area, n] of Object.entries(c.areas ?? {})) {
      const t = (areas[area] ??= { red: 0, amber: 0, explained: 0 });
      t.red += n.red;
      t.amber += n.amber;
      t.explained += n.explained;
    }
  }
  return {
    period: worst.period, status: worst.status, red: cells.reduce((t, c) => t + c.red, 0), amber: cells.reduce((t, c) => t + c.amber, 0),
    missing: cells.reduce((t, c) => t + c.missing, 0), claimed: add("claimed"), unclaimed: add("unclaimed"),
    areas: cells.some((c) => c.areas) ? areas : undefined,
  };
}

const siteGst = (company: GridCompany, query = "") =>
  company.site_url ? `${company.site_url.replace(/\/$/, "")}/intelligence/gst${query}` : undefined;

const AREA_KEYS = AREAS.map(([a]) => a);

export default function GroupGrid() {
  const shell = useGst();
  const [params, setParams] = useSearchParams();
  const area = AREA_KEYS.includes(params.get("area") ?? "") ? params.get("area")! : "";
  const loaded = useGstLoad(() => getGrid(area || undefined), `grid|${area}|${shell.version}`);
  const data = loaded.data;
  const months = data?.months ?? [];

  return (
    <div className="space-y-5">
      <PageHead title="Group GST" caption="Each company's GSTINs over the last 12 months: the worst status of the month, with its red count. Open a company to work on its site."
        filters={[!!area && { key: "area", label: <>Area: {AREAS.find(([k]) => k === area)?.[1] ?? area}</>, params: ["area"], title: "Every area" }]} />

      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Area">
        <span className="caps mr-1">Area</span>
        {[["", "All"] as [string, string], ...AREAS].map(([key, label]) => (
          <button key={key} aria-pressed={area === key}
            onClick={() => setParams((p) => { const n = new URLSearchParams(p); if (key) n.set("area", key); else n.delete("area"); return n; }, { replace: true })}
            className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${area === key ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </div>

      {loaded.error && (
        <Message tone="error">
          The group's GST data could not be loaded. Company sites send it once their GST sync is set up.
          <span className="mt-1 block text-xs opacity-80">{loaded.error}</span>
        </Message>
      )}
      {!loaded.error && !data && <Message>Loading…</Message>}
      {data && data.companies.length === 0 && <Message>No company site has sent GST data yet.</Message>}
      {data && data.companies.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-3 text-xs text-ink-2">
            {(["ok", "amber", "red", "missing"] as const).map((s) => (
              <span key={s} className="flex items-center gap-1.5"><span className={`inline-block h-3.5 w-5 rounded ${STYLE[s]}`} /> {LABEL[s] ?? s}</span>
            ))}
            <span className="flex items-center gap-1.5"><span className="inline-block h-3.5 w-5 rounded border border-dashed border-line" /> Nothing that month</span>
          </div>
          <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
            <div className="overflow-x-auto">
              <table className="w-full text-sm" style={{ minWidth: `${240 + months.length * 64}px` }}>
                <thead className="bg-sunken/60">
                  <tr className="caps">
                    <th className="sticky left-0 z-10 bg-sunken px-4 py-2.5 text-left font-semibold">Company · GSTIN</th>
                    {months.map((m) => <th key={m} className="px-1 py-2.5 text-center font-semibold">{periodLabel(m).replace(" 20", " ’")}</th>)}
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {data.companies.map((company) => (
                    <Fragment key={company.pan}>
                      <tr className="bg-surface">
                        <td className="sticky left-0 z-10 bg-surface px-4 py-2.5">
                          {siteGst(company) ? (
                            <a href={siteGst(company)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-semibold hover:text-accent">
                              {short(company.name || company.pan)}<Icon name="external" className="h-3 w-3 text-ink-3" />
                            </a>
                          ) : <span className="font-semibold">{short(company.name || company.pan)}</span>}
                          <div className="text-xs text-ink-3">{company.gstins.length} {company.gstins.length === 1 ? "GSTIN" : "GSTINs"}</div>
                        </td>
                        {months.map((m, i) => (
                          <td key={m} className="px-1 py-1.5">
                            <CellChip cell={companyCell(company, i)} href={siteGst(company, area ? `/issues?area=${area}` : `?from=${m}&to=${m}`)} strong />
                          </td>
                        ))}
                      </tr>
                      {company.gstins.map((g) => (
                        <tr key={g.gstin}>
                          <td className="sticky left-0 z-10 bg-surface py-2 pl-8 pr-4">
                            <div className="text-xs">{g.state}</div>
                            <div className="text-[11px] tabular-nums text-ink-3">{g.gstin}{g.received_on ? ` · ${ago(g.received_on)}` : ""}</div>
                          </td>
                          {months.map((m, i) => (
                            <td key={m} className="px-1 py-1">
                              <CellChip cell={g.cells.find((c) => c.period === m) ?? g.cells[i] ?? null} returns
                                href={siteGst(company, area ? `/issues?gstin=${g.gstin}&area=${area}` : `?gstin=${g.gstin}&from=${m}&to=${m}`)} />
                            </td>
                          ))}
                        </tr>
                      ))}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <p className="text-xs text-ink-3">
            Amber: something to look at soon. Data missing: the portal data for the month has not arrived, so it cannot show as fine.
            {area ? ` Counts are ${AREA_LABEL[area] ?? area} only.` : ""} Hover a cell for each area's counts; the two bars under a GSTIN's
            cell are its GSTR-1 and GSTR-3B.
          </p>
        </>
      )}
    </div>
  );
}

function CellChip({ cell, href, strong, returns }: { cell: GridCell | null; href?: string; strong?: boolean; returns?: boolean }) {
  const bars = returns && cell && (cell.gstr1 || cell.gstr3b) ? (
    <span className="mt-0.5 flex gap-0.5" aria-hidden="true">
      <span title={`GSTR-1: ${cell.gstr1 ?? "—"}`} className={`h-1 flex-1 rounded-full ring-1 ring-inset ${cell.gstr1 ? BADGE[GSTR1_TONE[cell.gstr1] ?? "muted"] : "bg-sunken ring-line"}`} />
      <span title={`GSTR-3B: ${cell.gstr3b ?? "—"}`} className={`h-1 flex-1 rounded-full ring-1 ring-inset ${cell.gstr3b ? BADGE[GSTR3B_TONE[cell.gstr3b] ?? "muted"] : "bg-sunken ring-line"}`} />
    </span>
  ) : null;
  if (!cell || cell.status === "none") return <><span className="block h-7 rounded border border-dashed border-line/70" />{bars}</>;
  const areaLines = Object.entries(cell.areas ?? {})
    .filter(([a, n]) => !DROPPED_AREAS.has(a) && (n.red || n.amber || n.explained))
    .map(([a, n]) => `${AREA_LABEL[a] ?? a}: red ${n.red} · amber ${n.amber}${n.explained ? ` · explained ${n.explained}` : ""}`);
  const title = [
    `${periodLabel(cell.period)}: ${LABEL[cell.status] ?? cell.status}`,
    `red ${cell.red} · amber ${cell.amber} · data missing ${cell.missing}`,
    ...areaLines,
    ...(cell.gstr1 || cell.gstr3b ? [`GSTR-1 ${cell.gstr1 ?? "—"} · GSTR-3B ${cell.gstr3b ?? "—"}`] : []),
    `claimed ${count(cell.claimed.count)} bills, ${rupees(taxOf(cell.claimed))}`,
    `unclaimed ${count(cell.unclaimed.count)} bills, ${rupees(taxOf(cell.unclaimed))}`,
  ].join("\n");
  const text = cell.status === "red" ? cell.red : cell.status === "amber" ? cell.amber : cell.status === "missing" ? "?" : "";
  const className = `flex h-7 items-center justify-center rounded text-xs tabular-nums ${strong ? "font-bold" : "font-medium"} ${STYLE[cell.status] ?? STYLE.none}`;
  return (
    <>
      {href ? (
        <a href={href} target="_blank" rel="noreferrer" title={title} className={`${className} hover:opacity-80`}>{text || " "}</a>
      ) : (
        <span title={title} className={className}>{text || " "}</span>
      )}
      {bars}
    </>
  );
}
