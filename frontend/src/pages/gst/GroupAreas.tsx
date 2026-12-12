// Areas by company (group server): for each company, each area's issues over the last twelve months: unexplained
// red and amber, explained, and how many periods have red. A cell opens that company's Issues page on the area.
import Icon from "../../components/Icon";
import { short } from "../../format";
import { Message } from "../../Layout";
import { getGroupAreas, type AreaCount } from "../../gst/api";
import { useGstLoad } from "../../gst/fresh";
import { AREA_LABEL, DROPPED_AREAS, count } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { PageHead } from "../../gst/ui";

const issuesUrl = (siteUrl: string | null, area: string) =>
  siteUrl ? `${siteUrl.replace(/\/$/, "")}/intelligence/gst/issues?area=${encodeURIComponent(area)}` : undefined;

export default function GroupAreas() {
  const shell = useGst();
  const loaded = useGstLoad(getGroupAreas, `areas|${shell.version}`);
  // TDS / TCS is no longer part of the GST section.
  const d = loaded.data && { ...loaded.data, areas: loaded.data.areas.filter((a) => !DROPPED_AREAS.has(a)) };
  return (
    <div className="space-y-5">
      <PageHead title="Areas by company" caption="Each company's GST issues by area over the last twelve months. Open a cell to work on that area on the company's site." />
      {loaded.error && (
        <Message tone="error">
          The group's GST areas could not be loaded. Company sites send them with their GST sync.
          <span className="mt-1 block text-xs opacity-80">{loaded.error}</span>
        </Message>
      )}
      {!loaded.error && !d && <Message>Loading…</Message>}
      {d && !d.companies.length && <Message>No company site has sent GST data yet.</Message>}
      {d && d.companies.length > 0 && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full text-sm" style={{ minWidth: `${220 + d.areas.length * 112}px` }}>
              <thead className="bg-sunken/60">
                <tr className="caps">
                  <th className="sticky left-0 z-10 bg-sunken px-4 py-2.5 text-left font-semibold">Company</th>
                  {d.areas.map((a) => <th key={a} className="px-2 py-2.5 text-center font-semibold">{AREA_LABEL[a] ?? a}</th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {d.companies.map((c) => (
                  <tr key={c.pan}>
                    <td className="sticky left-0 z-10 bg-surface px-4 py-2.5">
                      <div className="font-semibold">{short(c.name || c.pan)}</div>
                      <div className="text-xs tabular-nums text-ink-3">{c.pan}</div>
                    </td>
                    {d.areas.map((a) => <td key={a} className="px-1.5 py-1.5"><Cell n={c.cells[a]} href={issuesUrl(c.site_url, a)} label={`${short(c.name || c.pan)} · ${AREA_LABEL[a] ?? a}`} /></td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <p className="text-xs text-ink-3">Red and amber count unexplained issues; explained ones stay counted apart and never turn green.</p>
    </div>
  );
}

function Cell({ n, href, label }: { n?: AreaCount & { periods_red: number }; href?: string; label: string }) {
  if (!n || (!n.red && !n.amber && !n.explained)) {
    return <span className="flex h-12 items-center justify-center rounded border border-dashed border-line/70 text-xs text-ink-3" title={`${label}: nothing`}>—</span>;
  }
  const tone = n.red ? "bg-rose-50 ring-rose-200 dark:bg-rose-500/10 dark:ring-rose-500/30" : n.amber ? "bg-amber-50 ring-amber-200 dark:bg-amber-500/10 dark:ring-amber-500/30" : "bg-accent-soft ring-accent/30";
  const body = (
    <>
      <span className="flex items-baseline gap-1.5 tabular-nums">
        {n.red > 0 && <b className="text-rose-700 dark:text-rose-400">{count(n.red)}</b>}
        {n.amber > 0 && <span className="text-amber-700 dark:text-amber-400">{count(n.amber)}</span>}
        {n.explained > 0 && <span className="text-accent">{count(n.explained)}</span>}
      </span>
      {n.periods_red > 0 && <span className="text-[10px] text-ink-3">{count(n.periods_red)} {n.periods_red === 1 ? "period" : "periods"} red</span>}
    </>
  );
  const title = `${label}: red ${n.red} · amber ${n.amber} · explained ${n.explained} · periods with red ${n.periods_red}`;
  const className = `flex h-12 flex-col items-center justify-center rounded text-xs ring-1 ring-inset ${tone}`;
  return href ? (
    <a href={href} target="_blank" rel="noreferrer" title={title} className={`${className} hover:opacity-80`}>{body}<Icon name="external" className="sr-only" /></a>
  ) : <span title={title} className={className}>{body}</span>;
}
