// GST overview: whether GST is in order and why not; what to do next, by period, overdue first; then where the bills
// stand (ready, missed in a filed return, stuck: together the unclaimed bills), the issue counts, and the same per
// GSTIN. Every number links to its rows.
import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../../components/Icon";
import { ago } from "../../format";
import { Message } from "../../Layout";
import {
  getOverview, type DrillRef, type GstinOverview, type ReadyBoot, type RedCounts, type SetupWarning, type Tile, type Tiles,
} from "../../gst/api";
import { Figure, drillOf } from "../../gst/Breakup";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { useGstLoad } from "../../gst/fresh";
import { count, deskUrl, periodLabel, rupees, taxOf } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { PullsOff } from "../../gst/hints";
import NextActions from "../../gst/NextActions";
import { CountCard, GstinPicker, PageHead, PeriodPicker, TileCard, rangeLabel } from "../../gst/ui";
import Verdict from "../../gst/Verdict";

const NONE: Tile = { count: 0, igst: 0, cgst: 0, sgst: 0, cess: 0 };

/** The three parts of the unclaimed bills: their counts add up to the Claims page's Ready, Missed and Stuck tabs. */
export function unclaimedParts(tiles: Tiles) {
  const ready = tiles.ready ?? NONE;
  const missed = tiles.missed ?? NONE;
  const stuck = tiles.unclaimed ?? NONE;
  const total: Tile = {
    count: ready.count + missed.count + stuck.count,
    igst: ready.igst + missed.igst + stuck.igst,
    cgst: ready.cgst + missed.cgst + stuck.cgst,
    sgst: ready.sgst + missed.sgst + stuck.sgst,
    cess: ready.cess + missed.cess + stuck.cess,
  };
  return { ready, missed, stuck, total };
}

export default function Overview() {
  const shell = useGst();
  const { gstin, range } = shell;
  const boot = readyBoot(shell);
  const loaded = useGstLoad(
    () => whenBoot(shell, () => getOverview(gstin, range.from, range.to)),
    `${gstin}|${range.from}|${range.to}|${shell.version}|${!!boot}`,
  );
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  const one = gstin ? data?.gstins.find((g) => g.gstin === gstin) : undefined;
  const scope = gstin ? one : data?.overall;

  return (
    <div className="space-y-6">
      <PageHead title="GST overview" caption={<>{boot.company} · whether GST is in order, what to do next, then where the bills stand</>} range>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      {!!data?.setup?.length && <Setup items={data.setup} boot={boot} />}
      <Verdict shell={shell} gstin={gstin} />
      {!!scope?.missing && <PullsOff boot={boot} what={`Missing portal data (${count(scope.missing)} items)`} />}
      <NextActions shell={shell} boot={boot} gstin={gstin} />

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold tracking-tight">Bills</h2>
            <p className="text-xs text-ink-3">Posted or claimed {rangeLabel(boot, range)}</p>
          </div>
          <PeriodPicker boot={boot} value={range} onChange={shell.setRange} />
        </div>
        {loaded.error && <Message tone="error">{loaded.error}</Message>}
        {!loaded.error && !data && <Message>Loading…</Message>}
        {scope && (
          <div className={`space-y-3 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
            <BillTiles shell={shell} gstin={gstin} tiles={scope.tiles} />
          </div>
        )}
      </section>

      {scope && (
        <section className={`space-y-3 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <div>
            <h2 className="text-lg font-semibold tracking-tight">Issues</h2>
            <p className="text-xs text-ink-3">Every period from {periodLabel(boot.start_period)}, whatever the bills range above</p>
          </div>
          <IssueTiles shell={shell} gstin={gstin} red={scope.red} missing={scope.missing} />
        </section>
      )}

      {data && !gstin && data.gstins.length > 1 && <ByGstin shell={shell} rows={data.gstins} />}
      {one && (
        <p className="text-xs text-ink-3">
          Portal session {one.session_valid ? "valid" : "expired or missing"} · last pull {ago(one.last_pull)}
          {one.last_pull_result ? ` (${one.last_pull_result})` : ""}
          {one.last_download !== undefined && <> · last download {ago(one.last_download)}</>} · IMS last received {ago(one.last_ims_received)}
        </p>
      )}
    </div>
  );
}

/** GSTINs of another PAN on the company's addresses: they are left out everywhere, and the setup needs fixing. */
function Setup({ items }: { items: SetupWarning[]; boot: ReadyBoot }) {
  const addresses = items.flatMap((s) => s.addresses);
  return (
    <section className="rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100" aria-label="Setup warning">
      <h2 className="flex items-start gap-2 font-semibold tracking-tight">
        <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
        Setup: {addresses.length === 1 ? "a company address carries" : `${addresses.length} company addresses carry`} a GSTIN of another PAN
      </h2>
      <p className="mt-1">
        Only GSTINs that carry the company's PAN (from its Company record) are shown or counted here; the other PAN's
        GSTIN is left out everywhere. Remove it from the address, or unlink the address from the company.
      </p>
      <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1">
        {addresses.map((a) => (
          <li key={a}>
            <a href={deskUrl("Address", a)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-xs underline hover:no-underline">
              {a}<Icon name="external" className="h-3 w-3" />
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

function BillTiles({ shell, gstin, tiles }: { shell: GstShell; gstin: string; tiles: Tiles }) {
  const claims = (tab: string) => shell.link("/gst/claims", { tab, gstin: gstin || undefined });
  const { ready, missed, stuck, total } = unclaimedParts(tiles);
  return (
    <>
      <div className="card p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h3 className="font-semibold tracking-tight">
            Unclaimed <span className="tabular-nums">{count(total.count)}</span>
            <span className="ml-1.5 text-sm font-normal tabular-nums text-ink-3">{rupees(taxOf(total))} tax</span>
          </h3>
          <span className="text-xs tabular-nums text-ink-3">
            {count(ready.count)} ready + {count(missed.count)} missed + {count(stuck.count)} stuck = {count(total.count)}, the same three tabs on Claims
          </span>
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <TileCard label="Ready to claim" tile={ready} to={claims("ready")} tone={ready.count ? "good" : undefined}
            caption="every step passed, for an open GSTR-3B" drill={drillOf(tiles.drill, "ready")} />
          <TileCard label="Missed in a filed return" tile={missed} to={claims("missed")} tone={missed.count ? "warn" : undefined}
            caption="its GSTR-3B is filed: claim it late" drill={drillOf(tiles.drill, "missed")} />
          <TileCard label="Stuck" tile={stuck} to={claims("stuck")} tone={stuck.count ? "warn" : undefined}
            caption="a step is not passed yet" drill={drillOf(tiles.drill, "unclaimed")} />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <TileCard label="Claimed" tile={tiles.claimed} to={claims("claimed")} tone="good" caption="in a GSTR-3B of the range"
          drill={drillOf(tiles.drill, "claimed")} />
        <TileCard label="Not claimable" tile={tiles.not_claimable} to={claims("not_claimable")} caption="URD, composition, PoS"
          drill={drillOf(tiles.drill, "not_claimable")} />
        <TileCard label="Portal only" tile={tiles.portal_only} to={claims("portal_only")} tone={tiles.portal_only.count ? "warn" : undefined}
          caption="no bill in the books" drill={drillOf(tiles.drill, "portal_only")} />
      </div>
    </>
  );
}

function IssueTiles({ shell, gstin, red, missing }: { shell: GstShell; gstin: string; red: RedCounts; missing: number }) {
  const issues = (extra: Record<string, string>) => shell.link("/gst/issues", { ...extra, gstin: gstin || undefined });
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      <CountCard label="Red · open periods" value={red.current} to={issues({ show: "current" })} tone="bad" caption="unexplained red only: fix before filing" />
      <CountCard label="Red · filed periods" value={red.earlier} to={issues({ show: "earlier" })} tone="bad" caption="unexplained red only: needs a correction" />
      <CountCard label="Amber" value={red.amber} to={issues({ show: "amber" })} tone="warn" caption="look at soon" />
      <CountCard label="Explained" value={red.explained} to={issues({ show: "explained" })} tone="explained" caption="still listed, not cleared" />
      <CountCard label="Missing data" value={missing} to={issues({ area: "data" })} tone="bad" caption="portal data not in yet" />
    </div>
  );
}

/** The same counts per GSTIN: secondary, so it starts folded away. */
function ByGstin({ shell, rows }: { shell: GstShell; rows: GstinOverview[] }) {
  const [open, setOpen] = useState(false);
  const cell = (tile: Tile | undefined, to: string, drill?: DrillRef) => (
    <div className="rounded-md px-1 py-0.5 hover:bg-accent-soft">
      <Link to={to} className="block font-semibold tabular-nums" title={rupees(taxOf(tile ?? NONE))}>{count((tile ?? NONE).count)}</Link>
      <span className="block text-[11px] tabular-nums text-ink-3">
        {drill && taxOf(tile ?? NONE) ? <Figure drill={drill} shown={tile ?? NONE} label="Tax">{rupees(taxOf(tile ?? NONE))}</Figure> : rupees(taxOf(tile ?? NONE))}
      </span>
    </div>
  );
  const num = (value: number, to: string, tone: string) => (
    <Link to={to} className={`block rounded-md px-1 py-0.5 font-semibold tabular-nums hover:bg-accent-soft ${value ? tone : "text-ink-3"}`}>{count(value)}</Link>
  );
  const bad = "text-rose-700 dark:text-rose-400";
  return (
    <section className="card overflow-hidden">
      <button type="button" className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left hover:bg-sunken/40" aria-expanded={open}
        onClick={() => setOpen(!open)}>
        <span className="min-w-0">
          <span className="block font-semibold tracking-tight">By GSTIN · {count(rows.length)}</span>
          <span className="block text-xs text-ink-3">The same counts for each GSTIN; open a number for its rows</span>
        </span>
        <Icon name="chevronDown" className={`h-4 w-4 shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="overflow-x-auto border-t border-line">
          <table className="w-full min-w-[1180px] text-sm">
            <thead className="bg-sunken/60 text-left">
              <tr className="caps">
                <th className="px-4 py-2.5 font-semibold">GSTIN</th>
                {["Ready", "Missed", "Stuck", "Claimed", "Not claimable", "Portal only", "Red open", "Red filed", "Amber", "Explained", "Missing"].map((h) => (
                  <th key={h} className="px-2 py-2.5 text-right font-semibold">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((g) => {
                const claims = (tab: string) => shell.link("/gst/claims", { tab, gstin: g.gstin });
                const issues = (extra: Record<string, string>) => shell.link("/gst/issues", { ...extra, gstin: g.gstin });
                return (
                  <tr key={g.gstin} className="align-top hover:bg-sunken/40">
                    <td className="px-4 py-2.5">
                      <button className="text-left font-medium hover:text-accent" onClick={() => shell.setGstin(g.gstin)}>{g.state}</button>
                      <div className="text-xs tabular-nums text-ink-3">{g.gstin}</div>
                      {!g.session_valid && <div className="text-[11px] text-amber-700 dark:text-amber-400">portal session expired</div>}
                    </td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.ready, claims("ready"), drillOf(g.tiles.drill, "ready"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.missed, claims("missed"), drillOf(g.tiles.drill, "missed"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.unclaimed, claims("stuck"), drillOf(g.tiles.drill, "unclaimed"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.claimed, claims("claimed"), drillOf(g.tiles.drill, "claimed"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.not_claimable, claims("not_claimable"), drillOf(g.tiles.drill, "not_claimable"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.portal_only, claims("portal_only"), drillOf(g.tiles.drill, "portal_only"))}</td>
                    <td className="px-2 py-2 text-right">{num(g.red.current, issues({ show: "current" }), bad)}</td>
                    <td className="px-2 py-2 text-right">{num(g.red.earlier, issues({ show: "earlier" }), bad)}</td>
                    <td className="px-2 py-2 text-right">{num(g.red.amber, issues({ show: "amber" }), "text-amber-700 dark:text-amber-400")}</td>
                    <td className="px-2 py-2 text-right">{num(g.red.explained, issues({ show: "explained" }), "text-accent")}</td>
                    <td className="px-2 py-2 text-right">{num(g.missing, issues({ area: "data" }), bad)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
