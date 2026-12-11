// GST overview: what to do next, first and in order; then where the bills stand (ready, missed in a filed return,
// stuck: together the unclaimed bills), the issue counts, and the same per GSTIN. Every number links to its rows.
import { useState } from "react";
import { Link } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { ago } from "../../format";
import { Message } from "../../Layout";
import {
  getNextActions, getOverview, type GstinOverview, type NextAction, type ReadyBoot, type RedCounts, type SetupWarning,
  type Tile, type Tiles,
} from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  PAGE_LABEL, STATE_LABEL, STATE_TONE, count, deskUrl, humanize, periodLabel, rupees, taxOf,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, CountCard, GstinPicker, PageHead, PeriodPicker, TileCard, rangeLabel } from "../../gst/ui";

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
    <div className="space-y-6">
      <PageHead title="GST overview" caption={<>{boot.company} · what to do next, then where the bills stand</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      {!!data?.setup?.length && <Setup items={data.setup} boot={boot} />}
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
          {one.last_pull_result ? ` (${one.last_pull_result})` : ""} · IMS last received {ago(one.last_ims_received)}
        </p>
      )}
    </div>
  );
}

/** GSTINs of another PAN on the company's addresses: they are left out everywhere, and the setup needs fixing. */
function Setup({ items, boot }: { items: SetupWarning[]; boot: ReadyBoot }) {
  const ours = boot.gstins[0]?.gstin.slice(2, 12);
  return (
    <section className="rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100" aria-label="Setup warning">
      <h2 className="flex items-start gap-2 font-semibold tracking-tight">
        <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
        Setup: {items.length === 1 ? "a GSTIN" : `${items.length} GSTINs`} on the company's addresses belong{items.length === 1 ? "s" : ""} to another PAN
      </h2>
      <p className="mt-1">
        {items.length === 1 ? "It is" : "They are"} <b>not counted</b> as the company's: no bill, claim, return or issue of{" "}
        {items.length === 1 ? "it" : "them"} shows on any GST page, and every count here leaves {items.length === 1 ? "it" : "them"} out.
        {ours && <> The company's PAN is <span className="tabular-nums">{ours}</span>.</>}
      </p>
      <ul className="mt-2 space-y-1">
        {items.map((s) => (
          <li key={s.gstin} className="flex flex-wrap items-baseline gap-x-2">
            <b className="tabular-nums">{s.gstin}</b>
            <span className="text-xs">PAN {s.pan} · on</span>
            {s.addresses.map((a, i) => (
              <a key={a} href={deskUrl("Address", a)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-xs underline hover:no-underline">
                {a}<Icon name="external" className="h-3 w-3" />{i < s.addresses.length - 1 ? "," : ""}
              </a>
            ))}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs">
        <b>Fix:</b> remove the GSTIN from the address, or unlink the address from the company. If the GSTIN really is
        this company's, the company's PAN is wrong: correct it on the Company.
      </p>
    </section>
  );
}

const SHOWN_ACTIONS = 6;

/** The server's list of next steps, most urgent first, each with the button to the screen that does it. */
function NextActions({ shell, boot, gstin }: { shell: GstShell; boot: ReadyBoot; gstin: string }) {
  const loaded = useLoad(() => whenBoot(shell, () => getNextActions(gstin || undefined)), `${gstin}|${shell.version}`);
  const [all, setAll] = useState(false);
  const list = loaded.data ?? [];
  const shown = all ? list : list.slice(0, SHOWN_ACTIONS);
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? g;
  return (
    <section className="card overflow-hidden" aria-labelledby="next-title">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 id="next-title" className="text-lg font-semibold tracking-tight">What to do next</h2>
          <p className="text-xs text-ink-3">
            In this order: missing portal data first, then what blocks a filed period, then this month's work. Each
            button opens the screen that does it.
          </p>
        </div>
        {loaded.data && list.length > 0 && <span className="text-sm tabular-nums text-ink-3">{count(list.length)} to do</span>}
      </div>
      {loaded.error && <p className="px-4 py-4 text-sm text-rose-700 dark:text-rose-400">The next steps could not be loaded: {loaded.error}</p>}
      {!loaded.error && !loaded.data && <p className="px-4 py-4 text-sm text-ink-3">Working out what is next…</p>}
      {loaded.data && list.length === 0 && (
        <p className="flex items-center gap-2 px-4 py-4 text-sm text-emerald-700 dark:text-emerald-400">
          <Icon name="check" /> Nothing to do: every step of every period is done.
        </p>
      )}
      {list.length > 0 && (
        <ol className={`divide-y divide-line transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {shown.map((a, i) => <ActionItem key={`${a.gstin}|${a.period}|${a.key}`} action={a} index={i} shell={shell} state={state(a.gstin)} />)}
        </ol>
      )}
      {list.length > SHOWN_ACTIONS && (
        <button className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken" onClick={() => setAll(!all)}>
          {all ? "Show the first few" : `Show all ${count(list.length)}`}
        </button>
      )}
    </section>
  );
}

function ActionItem({ action: a, index, shell, state }: { action: NextAction; index: number; shell: GstShell; state: string }) {
  const first = index === 0;
  // One step left in several periods: the periods it covers, oldest first.
  const many = a.periods && a.periods.length > 1 ? a.periods : null;
  return (
    <li className={`flex flex-wrap items-start gap-3 px-4 py-3 ${first ? "bg-accent-soft/40" : ""}`}>
      <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-sm font-semibold tabular-nums ${
        first ? "bg-accent text-white" : "bg-sunken text-ink-2"}`}>
        {index + 1}
      </span>
      <div className="min-w-0 flex-1 basis-56">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={STATE_TONE[a.state] ?? "muted"}>{STATE_LABEL[a.state] ?? a.state}</Badge>
          <span className="text-xs text-ink-3">
            {state} · <span className="tabular-nums">{a.gstin}</span>
            {many ? ` · GSTR-3B ${periodLabel(many[0])} – ${periodLabel(many[many.length - 1])} (${count(many.length)} periods)`
              : a.period ? ` · GSTR-3B ${periodLabel(a.period)}` : ""}
          </span>
        </div>
        <p className="mt-1 font-medium">
          {humanize(a.title)}
          {a.count > 0 && <span className="ml-1.5 font-normal tabular-nums text-ink-3">· {count(a.count)}</span>}
        </p>
        {a.detail && <p className="mt-0.5 text-sm text-ink-2">{humanize(a.detail)}</p>}
        {many && (
          <div className="mt-1.5 flex flex-wrap gap-1" aria-label="Periods">
            {many.slice(0, 12).map((p) => (
              <Link key={p} to={shell.to({ page: "close", params: { gstin: a.gstin, period: p } })}
                className="rounded bg-sunken px-1.5 py-0.5 text-[11px] tabular-nums text-ink-2 hover:bg-accent-soft hover:text-accent"
                title={`Every step of ${periodLabel(p)}`}>
                {periodLabel(p)}
              </Link>
            ))}
            {many.length > 12 && <span className="px-1 text-[11px] text-ink-3">and {count(many.length - 12)} more</span>}
          </div>
        )}
      </div>
      <div className="flex w-full shrink-0 flex-wrap items-center gap-x-3 gap-y-1 pl-10 sm:w-auto sm:pl-0">
        {a.link && (
          <Link className={first ? "btn-primary" : "btn"} to={shell.to(a.link)}>
            Open {PAGE_LABEL[a.link.page] ?? a.link.page} <Icon name="arrowRight" className="h-3.5 w-3.5" />
          </Link>
        )}
        {a.period && a.link?.page !== "close" && (
          <Link className="text-xs text-ink-3 hover:text-accent" to={shell.to({ page: "close", params: { gstin: a.gstin, period: a.period } })}>
            Every step of {periodLabel(a.period)}
          </Link>
        )}
      </div>
    </li>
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
            caption="every step passed, for an open GSTR-3B" />
          <TileCard label="Missed in a filed return" tile={missed} to={claims("missed")} tone={missed.count ? "warn" : undefined}
            caption="its GSTR-3B is filed: claim it late" />
          <TileCard label="Stuck" tile={stuck} to={claims("stuck")} tone={stuck.count ? "warn" : undefined}
            caption="a step is not passed yet" />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <TileCard label="Claimed" tile={tiles.claimed} to={claims("claimed")} tone="good" caption="in a GSTR-3B of the range" />
        <TileCard label="Not claimable" tile={tiles.not_claimable} to={claims("not_claimable")} caption="URD, composition, PoS" />
        <TileCard label="Portal only" tile={tiles.portal_only} to={claims("portal_only")} tone={tiles.portal_only.count ? "warn" : undefined}
          caption="no bill in the books" />
      </div>
    </>
  );
}

function IssueTiles({ shell, gstin, red, missing }: { shell: GstShell; gstin: string; red: RedCounts; missing: number }) {
  const issues = (extra: Record<string, string>) => shell.link("/gst/issues", { ...extra, gstin: gstin || undefined });
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      <CountCard label="Red · open periods" value={red.current} to={issues({ show: "current" })} tone="bad" caption="fix before filing" />
      <CountCard label="Red · filed periods" value={red.earlier} to={issues({ show: "earlier" })} tone="bad" caption="needs a correction" />
      <CountCard label="Amber" value={red.amber} to={issues({ show: "amber" })} tone="warn" caption="look at soon" />
      <CountCard label="Explained" value={red.explained} to={issues({ show: "explained" })} tone="explained" caption="still listed, not cleared" />
      <CountCard label="Missing data" value={missing} to={issues({ area: "data" })} tone="bad" caption="portal data not in yet" />
    </div>
  );
}

/** The same counts per GSTIN: secondary, so it starts folded away. */
function ByGstin({ shell, rows }: { shell: GstShell; rows: GstinOverview[] }) {
  const [open, setOpen] = useState(false);
  const cell = (tile: Tile | undefined, to: string) => (
    <Link to={to} className="block rounded-md px-1 py-0.5 hover:bg-accent-soft" title={rupees(taxOf(tile ?? NONE))}>
      <span className="font-semibold tabular-nums">{count((tile ?? NONE).count)}</span>
      <span className="block text-[11px] tabular-nums text-ink-3">{rupees(taxOf(tile ?? NONE))}</span>
    </Link>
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
                    <td className="px-2 py-2 text-right">{cell(g.tiles.ready, claims("ready"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.missed, claims("missed"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.unclaimed, claims("stuck"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.claimed, claims("claimed"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.not_claimable, claims("not_claimable"))}</td>
                    <td className="px-2 py-2 text-right">{cell(g.tiles.portal_only, claims("portal_only"))}</td>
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
