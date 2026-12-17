// Claims: the bills in six tabs. Ready (claim them in an open GSTR-3B), Missed in a filed return (claim them late
// in an open one), Stuck (a step is not passed yet), Claimed, Not claimable and Portal only. The tab counts are
// the overview's tiles, so the two pages always agree. Each tab has its totals by class, its bulk actions, and a
// table of the bills with a filter under every column.
import { useCallback, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, ROWS_4A, claimLate, claimReady, getClaims, getOverview, getTable4, type Boot, type Outcome, type Row, type Tab,
  type Tiles,
} from "../../gst/api";
import {
  ClaimDialog, ConfirmDialog, DeferDialog, UnclaimDialog, bootGate, readyBoot, report, whenBoot,
} from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import {
  HEAD_LABEL, STEP_LABEL, addHeads, amount, bills, byPeriod, count, deskUrl, humanize, imsTone, periodKey, periodLabel,
  rupees, taxOf, zeroHeads,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type BillRef, type GstShell } from "../../gst/GstLayout";
import { Help } from "../../gst/hints";
import Table4Panel from "../../gst/Table4";
import { Badge, PageHead, Tabs, rangeLabel, type TabItem } from "../../gst/ui";
import { unclaimedParts } from "./Overview";
import { Figure, drillOf } from "../../gst/Breakup";

type ClaimTab = "ready" | "missed" | "stuck" | "claimed" | "not_claimable" | "portal_only";

const SERVER_TAB: Record<ClaimTab, Tab> = {
  ready: "Unclaimed", missed: "Unclaimed", stuck: "Unclaimed", claimed: "Claimed", not_claimable: "Not claimable",
  portal_only: "Portal only",
};

const TAB_LABEL: Record<ClaimTab, string> = {
  ready: "Ready", missed: "Missed in a filed return", stuck: "Stuck", claimed: "Claimed", not_claimable: "Not claimable",
  portal_only: "Portal only",
};

/** The tab in the address. Old links ("Unclaimed" with group ready / stuck) and the server's own spellings land
 * on the tab they meant. */
function tabOf(params: URLSearchParams): ClaimTab {
  const raw = (params.get("tab") ?? "").trim().toLowerCase().replace(/[\s-]+/g, "_");
  if (raw in SERVER_TAB) return raw as ClaimTab;
  if (raw.startsWith("missed")) return "missed";
  if (raw.startsWith("portal")) return "portal_only";
  if (raw.startsWith("not_claim")) return "not_claimable";
  if (raw === "unclaimed") return params.get("group") === "stuck" || params.get("group")?.startsWith("step:") ? "stuck" : "ready";
  return "ready";
}

/** Deferred by a person: any defer reason but "Awaiting portal" (the autopilot never claims these). */
const AWAITING_PORTAL = "Awaiting portal";
const isDeferred = (row: Row) => !!row.defer_reason && row.defer_reason !== AWAITING_PORTAL;
const UNCLAIMED_TABS: ClaimTab[] = ["ready", "missed", "stuck"];

/** Which rows of the server's Unclaimed tab a tab shows. */
function inTab(row: Row, tab: ClaimTab) {
  if (tab === "ready") return !!row.ready_for && row.ready_kind !== "filed";
  if (tab === "missed") return !!row.ready_for && row.ready_kind === "filed";
  if (tab === "stuck") return !row.ready_for;
  return true;
}

type Dialog =
  | { kind: "claim"; row: Row; period: string }
  | { kind: "unclaim"; row: Row }
  | { kind: "defer"; row: Row }
  | { kind: "ready"; gstin: string; period: string }
  | { kind: "late"; rows: Row[]; period: string };

const OTHER_STEP = 0;

/** Which rows a group chip of the Stuck tab stands for: a step, or a defer reason. */
function inGroup(row: Row, group: string) {
  if (!group) return true;
  if (group.startsWith("step:")) return (row.step ?? OTHER_STEP) === Number(group.slice(5));
  if (group.startsWith("defer:")) return (row.defer_reason ?? "") === group.slice(6);
  return true;
}

function groupLabel(group: string) {
  if (group.startsWith("step:")) {
    const step = Number(group.slice(5));
    return step ? `Stuck at step ${step} · ${STEP_LABEL[step]}` : "Stuck: other reason";
  }
  if (group.startsWith("defer:")) return group.slice(6) ? `Deferred: ${group.slice(6)}` : "No defer reason";
  return group;
}

/** The `period` in the address narrows Ready to the bills ready for it, and Missed to the bills whose late claim
 * goes into it: the counts Month close shows for the period. */
function inPeriod(row: Row, tab: ClaimTab, period: string) {
  if (!period) return true;
  if (tab === "ready") return row.ready_for === period;
  if (tab === "missed") return row.late_period === period && !!row.late_ok;
  return true;
}

/** A bill's key in the table and in "Claim all late". */
const claimKey = (r: Row) => `${r.doctype}|${r.name}`;

export default function Claims() {
  const shell = useGst();
  const { gstin, range } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const asked = tabOf(params);
  // deferred=1 (Home's "deferred by a person"): only those bills, on Ready, Missed and Stuck alike; a link to
  // "unclaimed" lands on the first of the three that has any.
  const deferred = params.get("deferred") === "1" && UNCLAIMED_TABS.includes(asked);
  const serverTab = SERVER_TAB[asked];
  const [dialog, setDialog] = useState<Dialog | null>(null);
  // The rows the table shows (its search and column filters): "Claim all late" acts on those only.
  const [shownKeys, setShownKeys] = useState<Set<string> | null>(null);
  const loaded = useGstLoad(
    () => whenBoot(shell, () => getClaims(serverTab, gstin, range.from, range.to).then((data) => ({ serverTab, data }))),
    `${serverTab}|${gstin}|${range.from}|${range.to}|${shell.version}|${!!boot}`,
  );
  // The tab counts: the overview's tiles, the one count every page shows.
  const tiles = useGstLoad(
    () => whenBoot(shell, () => getOverview(gstin, range.from, range.to)),
    `${gstin}|${range.from}|${range.to}|${shell.version}|${!!boot}`,
  );
  // Another tab's rows are never shown under this one while its own load.
  const data = loaded.data?.serverTab === serverTab ? loaded.data.data : undefined;
  const anyTab = (params.get("tab") ?? "").trim().toLowerCase() === "unclaimed";
  const tab: ClaimTab = deferred && anyTab && data
    ? UNCLAIMED_TABS.find((t) => data.rows.some((r) => isDeferred(r) && inTab(r, t))) ?? asked : asked;
  // Stuck bills of one step: "group=step:1", or a server link's "step=1".
  const step = params.get("step");
  const group = tab === "stuck" ? params.get("group") ?? (step && /^\d+$/.test(step) ? `step:${step}` : "") : "";
  const period = tab === "ready" || tab === "missed" ? params.get("period") ?? "" : "";
  // Month close's "bills with no supplier document": the bills whose chain needs one and has none linked.
  const nodoc = params.get("nodoc") === "1";
  // Month close's "GSTR-2B documents not in IMS": Portal only documents that came with GSTR-2B alone.
  const notims = tab === "portal_only" && params.get("notims") === "1";
  const { openBill } = shell;
  const columns = useMemo(() => (boot ? columnsFor(tab, boot, openBill) : []), [tab, boot, openBill]);
  const search = useCallback(
    (r: Row) => [r.name, r.bill_no, r.supplier, r.supplier_name, r.supplier_gstin, r.gstin, r.cls, r.document, r.defer_reason, r.why, r.late_why].join(" "),
    [],
  );

  const set = (values: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next, { replace: true });
  };

  const all = useMemo(() => data?.rows ?? [], [data]);
  const pool = useMemo(() => (deferred ? all.filter(isDeferred) : all), [all, deferred]);
  const rows = useMemo(() => pool.filter((r) => inTab(r, tab) && inPeriod(r, tab, period) && (!nodoc || r.no_document === true)
    && (!notims || r.in_ims === false)), [pool, tab, period, nodoc, notims]);
  const shown = useMemo(() => rows.filter((r) => inGroup(r, group)), [rows, group]);
  const inTabAll = useMemo(() => all.filter((r) => inTab(r, tab)), [all, tab]);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const fresh = !!data && !loaded.loading;
  const canAct = !!boot.can_act && fresh;
  const scope = tiles.data ? (gstin ? tiles.data.gstins.find((g) => g.gstin === gstin)?.tiles : tiles.data.overall.tiles) : undefined;

  return (
    <div className="space-y-5">
      <PageHead title="Claims" caption={<>{tabCaption(tab)} · {rangeLabel(boot, range)}</>} range
        shown={data && (period || notims || nodoc || group || deferred) ? [shown.length, inTabAll.length] : null}
        filters={[
          !!period && { key: "period", label: <>{tab === "ready" ? "Ready for" : "To claim late in"} GSTR-3B {periodLabel(period)}</>,
            params: ["period", "quarter"], title: `Every ${TAB_LABEL[tab].toLowerCase()} bill` },
          notims && { key: "notims", label: "Not in IMS", params: ["notims"], title: "Every Portal only document" },
          nodoc && { key: "nodoc", label: "No supplier document", params: ["nodoc"], title: "Every bill of the tab" },
          deferred && { key: "deferred", label: "Deferred by a person", params: ["deferred"], title: "Every bill of the tab" },
          !!group && { key: "group", label: groupLabel(group), params: ["group", "step"], title: "Every stuck bill" },
        ]} />

      <Tabs label="Bills by claim state" value={tab}
        onChange={(t) => set({ tab: t, group: "", step: "", period: "", nodoc: "", notims: "", deferred: deferred && UNCLAIMED_TABS.includes(t) ? "1" : "" })}
        tabs={tabItems(deferred ? undefined : scope, serverTab === "Unclaimed" ? pool : null, deferred ? scope : undefined)} />
      {scope && !deferred && <TabTotal tiles={scope} tab={tab} />}

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !data && <Message>Loading…</Message>}
      {data && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel" aria-label={TAB_LABEL[tab]}>
          {tab === "ready" && (
            <ReadyPanel boot={boot} rows={rows} canClaim={canAct} onClaim={(g, p) => setDialog({ kind: "ready", gstin: g, period: p })}
              onShow={(p) => set({ period: p })} />
          )}
          {tab === "missed" && (
            <MissedPanel shell={shell} rows={shownKeys ? rows.filter((r) => shownKeys.has(claimKey(r))) : rows} hidden={shownKeys ? rows.filter((r) => !shownKeys.has(claimKey(r))).length : 0}
              canClaim={canAct} onLate={(list, p) => setDialog({ kind: "late", rows: list, period: p })} />
          )}
          {tab === "stuck" && <Groups rows={rows} group={group} onGroup={(g) => set({ group: g === group ? "" : g, step: "" })} />}
          <ByClass rows={rows} portal={tab === "portal_only"} tab={tab} gstin={gstin} range={range} />
          {/* Table 4 follows the period the page shows: the Ready link's period, else the end of the chosen range. */}
          {(tab === "claimed" || tab === "ready") && <Table4Panel shell={shell} boot={boot} initial={period || range.to || undefined} />}

          <section className="card overflow-hidden">
            <DataTable
              rows={shown}
              columns={columns}
              rowKey={claimKey}
              onShown={setShownKeys}
              search={search}
              searchPlaceholder="Bill, supplier, GSTIN, reason"
              csvName={`gst-${tab.replace(/_/g, "-")}${gstin ? `-${gstin}` : ""}.csv`}
              onRowClick={(r) => openBill({ doctype: r.doctype, name: r.name, row: r })}
              actions={(r) => <RowActions row={r} tab={tab} shell={shell} canAct={canAct} onDialog={setDialog} />}
              resetKey={`${tab}|${nodoc}|${notims}`}
              searchParam="q"
              empty={nodoc ? "No bill here lacks its supplier document." : notims ? "No document here came with GSTR-2B alone." : emptyText(tab)}
              minWidth={tab === "portal_only" ? "1150px" : "1350px"}
            />
          </section>
        </div>
      )}

      {dialog && <Dialogs dialog={dialog} shell={shell} onClose={() => setDialog(null)} />}
    </div>
  );
}

const TILE_OF: Record<ClaimTab, keyof Omit<Tiles, "drill">> = {
  ready: "ready", missed: "missed", stuck: "unclaimed", claimed: "claimed", not_claimable: "not_claimable", portal_only: "portal_only",
};

/** The tab's tile, as the overview shows it: its bills and their tax, which opens the documents behind it. */
function TabTotal({ tiles, tab }: { tiles: Tiles; tab: ClaimTab }) {
  const tile = tiles[TILE_OF[tab]];
  if (!tile) return null;
  const d = taxOf(tile) ? drillOf(tiles.drill, TILE_OF[tab]) : undefined;
  return (
    <p className="-mt-2 text-sm text-ink-2">
      {bills(tile.count)} · <b className="tabular-nums">{d ? <Figure drill={d} shown={tile} label={`${TAB_LABEL[tab]}: tax`}>{rupees(taxOf(tile))}</Figure> : rupees(taxOf(tile))}</b> tax
      <span className="text-ink-3"> in this tab (the overview's tile)</span>
    </p>
  );
}

/** Tab counts from the overview's tiles; until they arrive, Ready / Missed / Stuck from the rows when loaded. */
/** `rest`: the tiles of the other tabs when Ready, Missed and Stuck count rows (deferred only) instead. */
function tabItems(parted: Tiles | undefined, unclaimed: Row[] | null, rest?: Tiles): TabItem<ClaimTab>[] {
  const parts = parted ? unclaimedParts(parted) : undefined;
  const tiles = parted ?? rest;
  const fromRows = (t: ClaimTab) => (unclaimed ? unclaimed.filter((r) => inTab(r, t)).length : undefined);
  return [
    { key: "ready", label: TAB_LABEL.ready, count: parts?.ready.count ?? fromRows("ready"), tone: "good", title: "Every step passed, for an open GSTR-3B period" },
    { key: "missed", label: TAB_LABEL.missed, count: parts?.missed.count ?? fromRows("missed"), tone: "warn", title: "Ready only for a GSTR-3B that is already filed" },
    { key: "stuck", label: TAB_LABEL.stuck, count: parts?.stuck.count ?? fromRows("stuck"), tone: "warn", title: "A step is not passed yet" },
    { key: "claimed", label: TAB_LABEL.claimed, count: tiles?.claimed.count },
    { key: "not_claimable", label: TAB_LABEL.not_claimable, count: tiles?.not_claimable.count },
    { key: "portal_only", label: TAB_LABEL.portal_only, count: tiles?.portal_only.count, tone: "warn" },
  ];
}

function tabCaption(tab: ClaimTab) {
  return {
    ready: "Bills that pass every step for an open GSTR-3B period: claim them",
    missed: "Bills that were ready for a GSTR-3B already filed, and not claimed in it",
    stuck: "Bills that cannot be claimed yet: the first step each does not pass, and why",
    claimed: "Bills whose ITC is claimed in a GSTR-3B period of the range",
    not_claimable: "Bills that carry no ITC: unregistered, composition, PoS-restricted",
    portal_only: "Supplier documents in GSTR-2B or IMS with no bill in the books",
  }[tab];
}

function emptyText(tab: ClaimTab) {
  return {
    ready: "No bill is ready for an open GSTR-3B.",
    missed: "No bill was missed in a filed return.",
    stuck: "No bill is stuck.",
    claimed: "No bill is claimed in these periods.",
    not_claimable: "No bill without ITC in these periods.",
    portal_only: "Every supplier document has a bill.",
  }[tab];
}

function Dialogs({ dialog, shell, onClose }: { dialog: Dialog; shell: GstShell; onClose: () => void }) {
  if (dialog.kind === "claim") return <ClaimDialog shell={shell} bill={dialog.row} period={dialog.period} onClose={onClose} />;
  if (dialog.kind === "unclaim") return <UnclaimDialog shell={shell} bill={dialog.row} period={dialog.row.claimed_in} onClose={onClose} />;
  if (dialog.kind === "defer") return <DeferDialog shell={shell} bill={dialog.row} onClose={onClose} />;
  if (dialog.kind === "late") return <LateDialog shell={shell} rows={dialog.rows} period={dialog.period} onClose={onClose} />;
  return <ClaimReadyDialog shell={shell} gstin={dialog.gstin} period={dialog.period} onClose={onClose} />;
}

/** "Claim all ready": the server claims every bill of the GSTIN ready for the period, whatever range is shown, so
 * the totals come from the register's Table 4 for that GSTIN and period, not from the rows on screen; worked out
 * live (live=1), never the cached answer: it is the amount confirmed before the write. */
export function ClaimReadyDialog({ shell, gstin, period, onClose }: { shell: GstShell; gstin: string; period: string; onClose: () => void }) {
  const table = useGstLoad(() => getTable4(gstin, period, true), `${gstin}|${period}|live`, { track: false });
  const state = shell.boot?.gstins.find((g) => g.gstin === gstin)?.state;
  const total = table.data ? ROWS_4A.reduce((t, r) => t + taxOf(table.data!.ready[r]), 0) : null;
  const label = periodLabel(period);
  return (
    <ConfirmDialog title={`Claim all ready for GSTR-3B ${label}`} confirm={`Claim all ready for ${label}`} onClose={onClose}
      disabled={!table.data}
      run={async () => {
        const outcome = await claimReady(gstin, period);
        report(shell, outcome, `${bills(outcome.claimed?.length ?? 0)} of ${gstin} claimed in GSTR-3B ${label}.`,
          `Nothing was ready for GSTR-3B ${label}: no bill was claimed.`);
      }}>
      <p>
        Claim every bill of {state} <span className="tabular-nums">{gstin}</span> that is ready for GSTR-3B <b>{label}</b>,
        whatever period is chosen at the top and whatever the table's search or filters show?
      </p>
      <p className="mt-2">
        {table.error ? <span className="text-rose-700 dark:text-rose-400">{table.error}</span>
          : total == null ? <span className="text-ink-3">Working out the tax they carry…</span>
          : <>Together they carry <b className="tabular-nums">{rupees(total)}</b> of ITC (Table 4A from the register, worked out now).</>}
      </p>
      <p className="mt-2 text-ink-3">Each bill is checked again; any the server refuses are listed afterwards with why.</p>
    </ConfirmDialog>
  );
}

/** Claim bills missed in a filed return in the open return, as late claims. */
export function LateDialog({ shell, rows, period, onClose }: { shell: GstShell; rows: Row[]; period: string; onClose: () => void }) {
  const label = periodLabel(period);
  const one = rows.length === 1 ? rows[0] : null;
  const tax = rows.reduce((t, r) => t + taxOf(r), 0);
  return (
    <ConfirmDialog title={one ? `Claim ${one.name} late` : `Claim ${bills(rows.length)} late`} confirm={`Claim in ${label}`} onClose={onClose}
      run={async () => {
        const byDoctype = new Map<string, string[]>();
        for (const r of rows) byDoctype.set(r.doctype, [...(byDoctype.get(r.doctype) ?? []), r.name]);
        const outcome: Outcome = { claimed: [], refused: {} };
        const into = new Set<string>();
        for (const [doctype, names] of byDoctype) {
          const part = await claimLate(doctype, names);
          outcome.claimed!.push(...(part.claimed ?? []));
          Object.assign(outcome.refused, part.refused ?? {});
          for (const p of (part.period ?? "").split(",")) if (p.trim()) into.add(p.trim());
        }
        const where = [...into].map(periodLabel).join(", ") || label;
        report(shell, outcome, `${bills(outcome.claimed!.length)} claimed late in GSTR-3B ${where}.`);
      }}>
      <p>
        Claim {one ? <>{one.doctype} <b>{one.name}</b></> : <b>{bills(rows.length)}</b>} ({rupees(tax)} of ITC) in the open
        GSTR-3B <b>{label}</b>, as a late claim of {one ? "a bill" : "bills"} missed in a filed return?
      </p>
      <p className="mt-2 text-ink-2">
        The defer reason becomes “Missed in an earlier return”. Each bill is checked again; any the server refuses are
        listed afterwards with why.
      </p>
    </ConfirmDialog>
  );
}

function RowActions({ row, tab, shell, canAct, onDialog }: { row: Row; tab: ClaimTab; shell: GstShell; canAct: boolean; onDialog: (d: Dialog) => void }) {
  const portal = row.doctype === "GST Inward Supply";
  const linkClass = "inline-flex items-center gap-0.5 rounded px-1 py-0.5 text-xs text-ink-3 hover:bg-sunken hover:text-accent";
  const ims = shell.link("/gst/ims", { gstin: row.gstin, view: "all", q: row.document ?? row.bill_no ?? undefined, period: undefined });
  return (
    <div className="flex items-center justify-end gap-1">
      {canAct && tab === "ready" && row.ready_for && (
        <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "claim", row, period: row.ready_for! })}>Claim</button>
      )}
      {canAct && tab === "missed" && row.late_period && (
        <button className="btn h-7 px-2 text-xs disabled:cursor-not-allowed" disabled={!row.late_ok}
          title={row.late_ok ? `Claim it late in GSTR-3B ${periodLabel(row.late_period)}` : humanize(row.late_why) || "Refused"}
          onClick={() => onDialog({ kind: "late", rows: [row], period: row.late_period! })}>
          Claim in {periodLabel(row.late_period)} (late)
        </button>
      )}
      {canAct && row.status === "Unclaimed" && (
        <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "defer", row })}>Defer</button>
      )}
      {canAct && row.status === "Claimed" && tab === "claimed" && (
        <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "unclaim", row })}>Unclaim</button>
      )}
      {!portal && (
        <a className={linkClass} href={deskUrl(row.doctype, row.name)} target="_blank" rel="noreferrer" title={`Open ${row.doctype} ${row.name} in Desk`}>
          Bill<Icon name="external" className="h-3 w-3" />
        </a>
      )}
      {(row.document || portal) && (
        <Link className={linkClass} to={ims} title="This supplier document in IMS & matching">IMS</Link>
      )}
    </div>
  );
}

/** Every GSTIN × open period with bills ready to claim, and the button that claims them all. */
function ReadyPanel({ boot, rows, canClaim, onClaim, onShow }: {
  boot: Boot; rows: Row[]; canClaim: boolean; onClaim: (gstin: string, period: string) => void; onShow: (period: string) => void;
}) {
  const ready = new Map<string, { gstin: string; period: string; bills: number; tax: number }>();
  for (const r of rows) {
    if (!r.ready_for) continue;
    const key = `${r.gstin}|${r.ready_for}`;
    const entry = ready.get(key) ?? { gstin: r.gstin, period: r.ready_for, bills: 0, tax: 0 };
    entry.bills += 1;
    entry.tax += taxOf(r);
    ready.set(key, entry);
  }
  const list = [...ready.values()].sort((a, b) => a.gstin.localeCompare(b.gstin) || byPeriod(a.period, b.period));
  if (!list.length) return null;
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? g;
  return (
    <section className="card p-4">
      <h2 className="font-semibold tracking-tight">Claim them</h2>
      <p className="mb-3 text-xs text-ink-3">
        Each GSTR-3B below is still open. Claim the bills one by one in the table, or every bill of the GSTIN ready for
        that period at once here.
      </p>
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {list.map((e) => (
          <div key={`${e.gstin}|${e.period}`} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
            <div className="min-w-0 text-sm">
              <div className="font-medium">{state(e.gstin)} · GSTR-3B {periodLabel(e.period)}</div>
              <button className="text-xs tabular-nums text-ink-3 hover:text-accent hover:underline" onClick={() => onShow(e.period)}>
                {bills(e.bills)} in this range · {rupees(e.tax)}
              </button>
            </div>
            {boot.can_act && (
              <button className="btn-primary h-7 px-2.5 text-xs disabled:opacity-50" disabled={!canClaim} onClick={() => onClaim(e.gstin, e.period)}>
                Claim all ready for {periodLabel(e.period)}
              </button>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

/** What a bill missed in a filed return can do: go late into the open return (here), or be recorded in the filed
 * period when the filed return did carry it (GSTR-3B → Table 4 → Fix register). `rows`: the bills the table shows;
 * `hidden`: those its search or column filters hide, left out of "Claim all late". */
function MissedPanel({ shell, rows, hidden, canClaim, onLate }: {
  shell: GstShell; rows: Row[]; hidden: number; canClaim: boolean; onLate: (rows: Row[], period: string) => void;
}) {
  const late = new Map<string, Row[]>();
  for (const r of rows) if (r.late_ok && r.late_period) late.set(r.late_period, [...(late.get(r.late_period) ?? []), r]);
  const refused = rows.filter((r) => !r.late_ok).length;
  return (
    <section className="card space-y-3 p-4">
      <div>
        <h2 className="font-semibold tracking-tight">Claim them late, in an open return</h2>
        <p className="mt-0.5 text-sm text-ink-2">
          Each bill was ready for a GSTR-3B that is already filed, but was not claimed in it. Claim it late in the first
          open GSTR-3B after that one: its defer reason becomes “Missed in an earlier return”.
        </p>
        <p className="mt-1 text-xs text-ink-3">
          Did the filed return carry the bill after all? Then record it in that period instead, from{" "}
          <Link className="text-accent hover:underline" to={shell.link("/gst/gstr3b")}>GSTR-3B → Table 4 → Fix register</Link>.
        </p>
      </div>
      {late.size > 0 && (
        <div className="grid gap-2 sm:grid-cols-2">
          {[...late.entries()].sort((a, b) => byPeriod(a[0], b[0])).map(([p, list]) => (
            <div key={p} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
              <div className="min-w-0 text-sm">
                <div className="font-medium">Into GSTR-3B {periodLabel(p)}</div>
                <div className="text-xs tabular-nums text-ink-3">{bills(list.length)} can go · {rupees(list.reduce((t, r) => t + taxOf(r), 0))}</div>
              </div>
              {shell.boot?.can_act && (
                <button className="btn-primary h-7 px-2.5 text-xs disabled:opacity-50" disabled={!canClaim} onClick={() => onLate(list, p)}>
                  Claim {list.length === 1 ? "it" : `all ${count(list.length)}`} late in {periodLabel(p)}
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {refused > 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {bills(refused)} cannot be claimed late yet: each row says why.
        </p>
      )}
      {hidden > 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {bills(hidden)} of this tab {hidden === 1 ? "is" : "are"} hidden by the table's search or column filters: left out here. Clear them to
          claim {hidden === 1 ? "it" : "them"} too.
        </p>
      )}
    </section>
  );
}

/** Stuck bills by the first step they fail, and by defer reason. */
function Groups({ rows, group, onGroup }: { rows: Row[]; group: string; onGroup: (group: string) => void }) {
  const tally = (keys: string[]) => keys
    .map((key) => {
      const list = rows.filter((r) => inGroup(r, key));
      return { key, count: list.length, tax: list.reduce((t, r) => t + taxOf(r), 0) };
    })
    .filter((g) => g.count > 0);
  const steps = [...new Set(rows.map((r) => r.step ?? OTHER_STEP))].sort((a, b) => (a || 9) - (b || 9));
  const reasons = [...new Set(rows.map((r) => r.defer_reason ?? ""))].sort((a, b) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b));
  if (!rows.length) return null;
  const chip = (g: { key: string; count: number; tax: number }, label: string, tone: string) => (
    <button key={g.key} onClick={() => onGroup(g.key)} aria-pressed={group === g.key}
      className={`flex w-full items-center justify-between gap-3 rounded-lg border px-3 py-2 text-left text-sm transition-colors ${
        group === g.key ? "border-accent bg-accent-soft" : "border-line hover:bg-sunken"}`}>
      <span className="min-w-0">
        <span className={`block truncate font-medium ${tone}`}>{label}</span>
        <span className="block text-xs tabular-nums text-ink-3">{rupees(g.tax)}</span>
      </span>
      <span className="shrink-0 text-lg font-semibold tabular-nums">{count(g.count)}</span>
    </button>
  );
  return (
    <section className="card grid gap-5 p-4 lg:grid-cols-2">
      <div>
        <h2 className="font-semibold tracking-tight">Where they are stuck</h2>
        <p className="mb-3 text-xs text-ink-3">The first step each bill does not pass; pick one to list its bills</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {tally(steps.map((s) => `step:${s}`)).map((g) => chip(g, groupLabel(g.key), "text-amber-700 dark:text-amber-400"))}
        </div>
      </div>
      <div>
        <h2 className="font-semibold tracking-tight">By defer reason</h2>
        <p className="mb-3 text-xs text-ink-3">Why someone said a bill waits</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {tally(reasons.map((r) => `defer:${r}`)).map((g) => chip(g, g.key === "defer:" ? "No defer reason" : g.key.slice(6), ""))}
        </div>
      </div>
    </section>
  );
}

/** Totals of the tab by class (or, in Portal only, by document type). */
function ByClass({ rows, portal, tab, gstin, range }: {
  rows: Row[]; portal: boolean; tab: ClaimTab; gstin: string; range: { from?: string | null; to?: string | null };
}) {
  const classes = new Map<string, { count: number; heads: ReturnType<typeof zeroHeads>; taxable: number }>();
  for (const r of rows) {
    const key = r.cls || "—";
    const entry = classes.get(key) ?? { count: 0, heads: zeroHeads(), taxable: 0 };
    entry.count += 1;
    entry.taxable += r.taxable ?? 0;
    addHeads(entry.heads, r);
    classes.set(key, entry);
  }
  if (!classes.size) return null;
  const total = {
    count: rows.length, taxable: [...classes.values()].reduce((t, e) => t + e.taxable, 0),
    heads: [...classes.values()].reduce((t, e) => addHeads(t, e.heads), zeroHeads()),
  };
  const tile = TILE_OF[tab];
  // Portal-only rows are documents, not bills of a class: no class drill there.
  const drillFor = (cls?: string) => (!tile || portal ? null : {
    figure: "claims.tile", gstin: gstin || "", period: "",
    extra: [`tile=${tile}`, range.from && `from=${range.from}`, range.to && `to=${range.to}`, cls && `cls=${cls}`].filter(Boolean).join(";"),
  });
  const fig = (cls: string | undefined, heads: ReturnType<typeof zeroHeads>, value: number, label: string, bold = false) => {
    const d = drillFor(cls);
    const text = amount(value);
    return d ? <Figure drill={d} shown={heads} label={label} className={bold ? "font-semibold" : ""}>{text}</Figure> : <span>{text}</span>;
  };
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">Totals by {portal ? "document type" : "class"}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-4 py-2 text-left font-semibold">{portal ? "Type" : "Class"}</th>
              <th className="px-4 py-2 text-right font-semibold">Bills</th>
              <th className="px-4 py-2 text-right font-semibold">Taxable value</th>
              {HEADS.map((h) => <th key={h} className="px-4 py-2 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
              <th className="px-4 py-2 text-right font-semibold">Total tax</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {[...classes.entries()].sort((a, b) => b[1].count - a[1].count).map(([cls, e]) => (
              <tr key={cls}>
                <td className="px-4 py-2">{cls}</td>
                <td className="px-4 py-2 text-right tabular-nums">{count(e.count)}</td>
                <td className="px-4 py-2 text-right tabular-nums">{amount(e.taxable)}</td>
                {HEADS.map((h) => <td key={h} className="px-4 py-2 text-right tabular-nums">{fig(cls, e.heads, e.heads[h], `${cls}: ${HEAD_LABEL[h]}`)}</td>)}
                <td className="px-4 py-2 text-right font-semibold tabular-nums">{fig(cls, e.heads, taxOf(e.heads), `${cls}: total tax`, true)}</td>
              </tr>
            ))}
          </tbody>
          {classes.size > 1 && (
            <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
              <tr>
                <td className="px-4 py-2">Total</td>
                <td className="px-4 py-2 text-right tabular-nums">{count(total.count)}</td>
                <td className="px-4 py-2 text-right tabular-nums">{amount(total.taxable)}</td>
                {HEADS.map((h) => <td key={h} className="px-4 py-2 text-right tabular-nums">{fig(undefined, total.heads, total.heads[h], `Total: ${HEAD_LABEL[h]}`)}</td>)}
                <td className="px-4 py-2 text-right tabular-nums">{fig(undefined, total.heads, taxOf(total.heads), "Total tax", true)}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </section>
  );
}

/** A period in the CSV: "May 2026", which a spreadsheet keeps as text or a date, never the number 52026. */
const csvPeriod = (p: string | null | undefined) => (p ? periodLabel(p) : "");

const periodValue = (p: string | null | undefined) => (p ? `${/^\d{6}$/.test(p) ? periodKey(p) : p} ${periodLabel(p)}` : "");

function columnsFor(tab: ClaimTab, boot: Boot, open: (bill: BillRef) => void): Column<Row>[] {
  // The name opens the drawer from the keyboard too; the row's own click does the same with the mouse.
  const opener = (r: Row, text: string) => (
    <button type="button" className="text-left font-medium text-accent hover:underline"
      onClick={(e) => { e.stopPropagation(); open({ doctype: r.doctype, name: r.name, row: r }); }}>
      {text}
    </button>
  );
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? "";
  const amounts: Column<Row>[] = [
    { key: "taxable", label: "Taxable value", amount: true, value: (r) => r.taxable ?? 0 },
    ...HEADS.map((h): Column<Row> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
    { key: "total", label: "Total", amount: true, value: (r) => taxOf(r), render: (r) => <b><Amount value={taxOf(r)} /></b> },
  ];
  const ours: Column<Row> = {
    key: "gstin", label: "Our GSTIN", value: (r) => `${r.gstin} ${state(r.gstin)}`, csv: (r) => r.gstin,
    render: (r) => <><div>{state(r.gstin)}</div><div className="text-xs tabular-nums text-ink-3">{r.gstin}</div></>,
  };
  const billDate: Column<Row> = {
    key: "bill_date", label: "Bill date", value: (r) => `${r.bill_date ?? ""} ${date(r.bill_date)}`, csv: (r) => r.bill_date,
    className: "whitespace-nowrap",
    render: (r) => (
      <>
        <div>{date(r.bill_date)}</div>
        {r.posting_date && r.posting_date !== r.bill_date && <div className="text-xs text-ink-3">posted {date(r.posting_date)}</div>}
      </>
    ),
  };
  const documentCol: Column<Row> = {
    key: "doc", label: "Supplier's document", value: (r) => [r.ims_action, r.portal_action, r.period_2b && `2B ${periodLabel(r.period_2b)}`, r.itc_availability].filter(Boolean).join(" "),
    csv: (r) => [r.document, r.ims_action && `IMS ${r.ims_action}`, r.portal_action && `portal ${r.portal_action}`, r.period_2b && `2B ${periodLabel(r.period_2b)}`].filter(Boolean).join("; "),
    render: (r) => r.document ? (
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-1">
          <Badge tone={imsTone(r.ims_action)}>{r.ims_action || "Not in IMS"}</Badge>
          {r.portal_action && r.portal_action !== r.ims_action && <span className="text-[11px] text-ink-3">portal: {r.portal_action}</span>}
        </div>
        <div className="text-xs text-ink-3">{r.period_2b ? `2B ${periodLabel(r.period_2b)}` : "not in 2B"}{r.itc_availability === "No" ? " · ITC not available" : ""}</div>
      </div>
    ) : <span className="text-xs text-ink-3">Not matched</span>,
  };

  if (tab === "portal_only") {
    return [
      {
        key: "doc_no", label: "Document", value: (r) => `${r.bill_no ?? ""} ${r.name}`, csv: (r) => r.bill_no,
        render: (r) => <><div>{opener(r, r.bill_no || r.name)}</div><div className="text-xs text-ink-3">{r.name}</div></>,
      },
      { key: "name", label: "GST Inward Supply", value: (r) => r.name, hidden: true },
      billDate,
      {
        key: "supplier", label: "Supplier", value: (r) => `${r.supplier_name ?? r.supplier ?? ""} ${r.supplier_gstin ?? ""}`,
        csv: (r) => r.supplier_name ?? r.supplier,
        render: (r) => (
          <><div className="max-w-[12rem] truncate" title={r.supplier_name ?? r.supplier ?? ""}>{r.supplier_name ?? r.supplier ?? "—"}</div>
            <div className="text-xs tabular-nums text-ink-3">{r.supplier_gstin}</div></>
        ),
      },
      { key: "supplier_gstin", label: "Supplier GSTIN", value: (r) => r.supplier_gstin, hidden: true },
      ours,
      { key: "cls", label: "Type", value: (r) => r.cls, render: (r) => (r.cls ? <Help term={r.cls} /> : <span className="text-ink-3">—</span>) },
      {
        key: "ims", label: "IMS here / portal", value: (r) => `${r.ims_action ?? ""} ${r.portal_action ?? ""}`,
        render: (r) => (
          <div className="flex flex-wrap items-center gap-1">
            <Badge tone={imsTone(r.ims_action)}>{r.ims_action || "Not in IMS"}</Badge>
            {r.portal_action && r.portal_action !== r.ims_action && <span className="text-[11px] text-ink-3">portal: {r.portal_action}</span>}
          </div>
        ),
      },
      { key: "period_2b", label: "In 2B", value: (r) => periodValue(r.period_2b), csv: (r) => csvPeriod(r.period_2b), render: (r) => periodLabel(r.period_2b) },
      { key: "itc", label: "ITC available", value: (r) => r.itc_availability },
      ...amounts,
    ];
  }

  const columns: Column<Row>[] = [
    {
      key: "bill", label: "Bill", value: (r) => `${r.name} ${r.bill_no ?? ""}`, csv: (r) => r.name, className: "min-w-[9rem]",
      render: (r) => (
        <>
          <div>{opener(r, r.name)}</div>
          <div className="text-xs text-ink-3">{r.bill_no}{r.doctype !== "Purchase Invoice" ? ` · ${r.doctype}` : ""}{r.is_return ? " · debit note" : ""}</div>
        </>
      ),
    },
    { key: "doctype", label: "Document type", value: (r) => r.doctype, hidden: true },
    { key: "bill_no", label: "Supplier bill no", value: (r) => r.bill_no, hidden: true },
    billDate,
    {
      key: "supplier", label: "Supplier", value: (r) => `${r.supplier_name ?? r.supplier ?? ""} ${r.supplier_gstin ?? ""}`, csv: (r) => r.supplier_name ?? r.supplier,
      render: (r) => <><div className="max-w-[12rem] truncate" title={r.supplier ?? ""}>{r.supplier_name ?? r.supplier ?? "—"}</div><div className="text-xs tabular-nums text-ink-3">{r.supplier_gstin}</div></>,
    },
    { key: "supplier_gstin", label: "Supplier GSTIN", value: (r) => r.supplier_gstin, hidden: true },
    ours,
    {
      key: "cls", label: "Class", value: (r) => `${r.cls ?? ""} ${r.row_3b ?? ""}`, csv: (r) => r.cls,
      render: (r) => (
        <>
          <div className="whitespace-nowrap">{r.cls ? <Help term={r.cls} /> : "—"}</div>
          {r.row_3b && <div className="text-xs text-ink-3"><Help term={`4A ${r.row_3b}`} /></div>}
        </>
      ),
    },
    { key: "row_3b", label: "Table 4 row", value: (r) => r.row_3b, hidden: true },
  ];
  if (tab === "claimed") {
    columns.push({
      key: "claimed_in", label: "Claimed in", value: (r) => periodValue(r.claimed_in), csv: (r) => csvPeriod(r.claimed_in), className: "whitespace-nowrap",
      render: (r) => <><div className="font-medium">{periodLabel(r.claimed_in)}</div>{r.source && <div className="text-xs text-ink-3">{r.source}</div>}</>,
    });
    columns.push({ key: "source", label: "Source", value: (r) => r.source, hidden: true });
  }
  if (tab === "ready") {
    columns.push({
      key: "where", label: "Ready for", className: "whitespace-nowrap",
      value: (r) => periodValue(r.ready_for), csv: (r) => csvPeriod(r.ready_for),
      render: (r) => <Badge tone="good">GSTR-3B {periodLabel(r.ready_for)}</Badge>,
    });
  }
  if (tab === "missed") {
    columns.push({
      key: "where", label: "Missed in", className: "whitespace-nowrap",
      value: (r) => periodValue(r.ready_for), csv: (r) => csvPeriod(r.ready_for),
      render: (r) => <><Badge tone="warn">GSTR-3B {periodLabel(r.ready_for)}</Badge><div className="mt-1 text-xs text-ink-3">filed without it</div></>,
    });
    columns.push({
      key: "late", label: "Late claim", className: "min-w-[14rem]",
      value: (r) => (r.late_ok ? `Can go in ${periodLabel(r.late_period)}` : humanize(r.late_why)),
      render: (r) => r.late_ok
        ? <span className="text-xs text-emerald-700 dark:text-emerald-400">Can go in GSTR-3B {periodLabel(r.late_period)}</span>
        : <span className="line-clamp-3 max-w-xs text-xs text-rose-700 dark:text-rose-400" title={humanize(r.late_why)}>{humanize(r.late_why) || "Cannot be claimed late"}</span>,
    });
  }
  if (tab === "stuck") {
    columns.push({
      key: "where", label: "Stuck at", className: "min-w-[16rem]",
      value: (r) => `${r.step ? `Step ${r.step} ${STEP_LABEL[r.step]}` : ""} ${humanize(r.why)}`,
      render: (r) => (
        <div>
          <Badge tone="warn">{r.step ? `Step ${r.step} · ${STEP_LABEL[r.step]}` : "Not ready"}</Badge>
          {r.why && <div className="mt-1 line-clamp-2 max-w-xs text-xs text-ink-3" title={humanize(r.why)}>{humanize(r.why).replace(/^Step \d: /, "")}</div>}
        </div>
      ),
    });
  }
  if (tab === "ready" || tab === "missed" || tab === "stuck") {
    columns.push({
      key: "defer", label: "Defer reason", value: (r) => `${r.defer_reason ?? ""} ${r.defer_note ?? ""}`, csv: (r) => r.defer_reason,
      render: (r) => r.defer_reason ? (
        <><div className="max-w-[12rem] text-xs">{r.defer_reason}</div>{r.defer_note && <div className="max-w-[12rem] truncate text-xs text-ink-3" title={r.defer_note}>{r.defer_note}</div>}</>
      ) : <span className="text-ink-3">—</span>,
    });
    columns.push({ key: "defer_note", label: "Defer note", value: (r) => r.defer_note, hidden: true });
  }
  if (tab === "not_claimable") {
    columns.push({ key: "status", label: "Register", value: (r) => r.status });
  }
  columns.push({
    key: "ic_period", label: "ITC Claim Period", value: (r) => periodValue(r.ic_period), csv: (r) => csvPeriod(r.ic_period),
    render: (r) => (
      <span className="whitespace-nowrap text-ink-2" title="The ITC Claim Period field on the bill (India Compliance's), kept the same as the register">
        {periodLabel(r.ic_period)}
      </span>
    ),
  });
  columns.push(documentCol);
  return [...columns, ...amounts];
}
