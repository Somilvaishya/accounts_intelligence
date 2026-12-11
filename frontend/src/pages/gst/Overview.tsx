// GST overview: per GSTIN and overall, how many bills are claimed, ready, unclaimed, not claimable or only on the
// portal, the red list's counts and the missing portal data. Every number links to the rows behind it.
import { useState } from "react";
import { Link } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { ago } from "../../format";
import { Message } from "../../Layout";
import { getOverview, type GstinOverview, type MissingItem, type RedCounts, type Tile, type Tiles } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { MISSING, byPeriod, codeOrder, count, humanize, periodLabel, rupees, taxOf } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CountCard, GstinPicker, PageHead, PeriodPicker, TileCard, rangeLabel } from "../../gst/ui";

export default function Overview() {
  const shell = useGst();
  const { gstin, range } = shell;
  const boot = readyBoot(shell);
  const loaded = useLoad(
    () => whenBoot(shell, () => getOverview(gstin, range.from, range.to)),
    `${gstin}|${range.from}|${range.to}|${shell.version}|${!!boot}`,
  );
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  const one = gstin ? data?.gstins.find((g) => g.gstin === gstin) : undefined;
  const scope = gstin ? one : data?.overall;

  return (
    <div className="space-y-5">
      <PageHead title="GST overview" caption={<>{boot.company} · bills posted or claimed {rangeLabel(boot, range)}</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
        <PeriodPicker boot={boot} value={range} onChange={shell.setRange} />
      </PageHead>

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !data && <Message>Loading…</Message>}
      {data && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {data.missing.length > 0 && <MissingBlock items={data.missing} shell={shell} />}
          {scope && <ScopeTiles shell={shell} gstin={gstin} tiles={scope.tiles} red={scope.red} missing={scope.missing} />}
          {!gstin && data.gstins.length > 1 && <ByGstin shell={shell} rows={data.gstins} />}
          {one && (
            <p className="text-xs text-ink-3">
              Portal session {one.session_valid ? "valid" : "expired or missing"} · last pull {ago(one.last_pull)}
              {one.last_pull_result ? ` (${one.last_pull_result})` : ""} · IMS last received {ago(one.last_ims_received)}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function ScopeTiles({ shell, gstin, tiles, red, missing }: { shell: GstShell; gstin: string; tiles: Tiles; red: RedCounts; missing: number }) {
  const claims = (tab: string, group?: string) => shell.link("/gst/claims", { tab, group, gstin: gstin || undefined });
  const reds = (show: string) => shell.link("/gst/red", { show, gstin: gstin || undefined });
  return (
    <>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <TileCard label="Claimed" tile={tiles.claimed} to={claims("Claimed")} tone="good" />
        <TileCard label="Ready for 3B" tile={tiles.ready} to={claims("Unclaimed", "ready")} tone={tiles.ready.count ? "good" : undefined} caption="every step passed" />
        <TileCard label="Unclaimed" tile={tiles.unclaimed} to={claims("Unclaimed", "stuck")} tone={tiles.unclaimed.count ? "warn" : undefined} caption="stuck at a step" />
        <TileCard label="Not claimable" tile={tiles.not_claimable} to={claims("Not claimable")} caption="URD, composition, PoS" />
        <TileCard label="Portal only" tile={tiles.portal_only} to={claims("Portal only")} tone={tiles.portal_only.count ? "warn" : undefined} caption="no bill in the books" />
      </div>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <CountCard label="Red · current" value={red.current} to={reds("current")} tone="bad" caption="open periods" />
        <CountCard label="Red · earlier" value={red.earlier} to={reds("earlier")} tone="bad" caption="filed periods" />
        <CountCard label="Amber" value={red.amber} to={reds("amber")} tone="warn" caption="look at soon" />
        <CountCard label="Explained" value={red.explained} to={reds("explained")} tone="explained" caption="still listed, not cleared" />
        <CountCard label="Data missing" value={missing} to={shell.link("/gst/portal", { gstin: gstin || undefined })} tone="bad" caption="portal data not in yet" />
      </div>
      <p className="text-xs text-ink-3">Red, amber and missing data count every period from the GST start period, whatever the period chosen.</p>
    </>
  );
}

function ByGstin({ shell, rows }: { shell: GstShell; rows: GstinOverview[] }) {
  const cell = (tile: Tile, to: string) => (
    <Link to={to} className="block rounded-md px-1 py-0.5 hover:bg-accent-soft" title={rupees(taxOf(tile))}>
      <span className="font-semibold tabular-nums">{count(tile.count)}</span>
      <span className="block text-[11px] tabular-nums text-ink-3">{rupees(taxOf(tile))}</span>
    </Link>
  );
  const num = (value: number, to: string, tone: string) => (
    <Link to={to} className={`block rounded-md px-1 py-0.5 font-semibold tabular-nums hover:bg-accent-soft ${value ? tone : "text-ink-3"}`}>{count(value)}</Link>
  );
  const bad = "text-rose-700 dark:text-rose-400";
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">By GSTIN</h2>
        <p className="text-xs text-ink-3">Counts and total tax; open a number for its rows</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[1080px] text-sm">
          <thead className="bg-sunken/60 text-left">
            <tr className="caps">
              <th className="px-4 py-2.5 font-semibold">GSTIN</th>
              {["Claimed", "Ready for 3B", "Unclaimed", "Not claimable", "Portal only", "Red current", "Red earlier", "Amber", "Explained", "Missing"].map((h) => (
                <th key={h} className="px-2 py-2.5 text-right font-semibold">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((g) => {
              const claims = (tab: string, group?: string) => shell.link("/gst/claims", { tab, group, gstin: g.gstin });
              const reds = (show: string) => shell.link("/gst/red", { show, gstin: g.gstin });
              return (
                <tr key={g.gstin} className="align-top hover:bg-sunken/40">
                  <td className="px-4 py-2.5">
                    <button className="text-left font-medium hover:text-accent" onClick={() => shell.setGstin(g.gstin)}>{g.state}</button>
                    <div className="text-xs tabular-nums text-ink-3">{g.gstin}</div>
                    {!g.session_valid && <div className="text-[11px] text-amber-700 dark:text-amber-400">portal session expired</div>}
                  </td>
                  <td className="px-2 py-2 text-right">{cell(g.tiles.claimed, claims("Claimed"))}</td>
                  <td className="px-2 py-2 text-right">{cell(g.tiles.ready, claims("Unclaimed", "ready"))}</td>
                  <td className="px-2 py-2 text-right">{cell(g.tiles.unclaimed, claims("Unclaimed", "stuck"))}</td>
                  <td className="px-2 py-2 text-right">{cell(g.tiles.not_claimable, claims("Not claimable"))}</td>
                  <td className="px-2 py-2 text-right">{cell(g.tiles.portal_only, claims("Portal only"))}</td>
                  <td className="px-2 py-2 text-right">{num(g.red.current, reds("current"), bad)}</td>
                  <td className="px-2 py-2 text-right">{num(g.red.earlier, reds("earlier"), bad)}</td>
                  <td className="px-2 py-2 text-right">{num(g.red.amber, reds("amber"), "text-amber-700 dark:text-amber-400")}</td>
                  <td className="px-2 py-2 text-right">{num(g.red.explained, reds("explained"), "text-accent")}</td>
                  <td className="px-2 py-2 text-right">{num(g.missing, shell.link("/gst/portal", { gstin: g.gstin }), bad)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const SHOWN = 6;

/** "Missing portal data": what has not arrived from the portal, grouped by what is missing. */
export function MissingBlock({ items, shell }: { items: MissingItem[]; shell: GstShell }) {
  const [all, setAll] = useState(false);
  const groups = new Map<string, MissingItem[]>();
  for (const item of items) groups.set(item.code, [...(groups.get(item.code) ?? []), item]);
  const codes = [...groups.keys()].sort(codeOrder);
  const state = (g: string) => shell.boot?.gstins.find((x) => x.gstin === g)?.state ?? g;
  return (
    <section className="rounded-xl border border-rose-200 bg-rose-50/60 p-4 dark:border-rose-500/30 dark:bg-rose-500/10">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 font-semibold tracking-tight text-rose-800 dark:text-rose-300">
            <Icon name="alert" className="h-4 w-4" /> Missing portal data · {count(items.length)}
          </h2>
          <p className="text-xs text-rose-800/80 dark:text-rose-300/80">A period with missing data cannot show as fine until it arrives</p>
        </div>
        <Link to={shell.link("/gst/portal")} className="btn">Portal data</Link>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        {codes.slice(0, all ? codes.length : SHOWN).map((code) => {
          const list = groups.get(code)!;
          const first = list[0];
          const periods = [...new Set(list.map((i) => i.period).filter(Boolean) as string[])].sort(byPeriod);
          return (
            <div key={code} className="rounded-lg border border-rose-200 bg-surface p-3 text-sm dark:border-rose-500/30">
              <div className="flex items-baseline justify-between gap-2">
                <span className="font-medium"><span className="text-rose-700 dark:text-rose-400">{code}</span> {MISSING[code] ?? ""}</span>
                <span className="shrink-0 text-xs tabular-nums text-ink-3">{list.length}</span>
              </div>
              <p className="mt-1 text-xs text-ink-2">
                {[...new Set(list.map((i) => state(i.gstin)))].join(", ")}
                {periods.length > 0 && ` · ${periods.slice(0, 6).map(periodLabel).join(", ")}${periods.length > 6 ? ` and ${periods.length - 6} more` : ""}`}
              </p>
              <p className="mt-1 text-xs text-ink-3">{humanize(first.action)}</p>
            </div>
          );
        })}
      </div>
      {codes.length > SHOWN && (
        <button className="mt-2 text-xs font-medium text-rose-800 hover:underline dark:text-rose-300" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${codes.length}`}
        </button>
      )}
    </section>
  );
}
