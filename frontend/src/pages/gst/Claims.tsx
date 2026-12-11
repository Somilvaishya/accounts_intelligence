// Claims: the bills of each register state, with their totals by class, the unclaimed ones grouped by the step
// they are stuck at and by defer reason, bulk "claim all ready", GSTR-3B Table 4 from the register, and a table
// of the bills with a filter under every column.
import { useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { HEADS, ROWS_4A, TABS, claimReady, getClaims, getTable4, type Boot, type Row, type Tab } from "../../gst/api";
import {
  ClaimDialog, ConfirmDialog, DeferDialog, UnclaimDialog, bootGate, readyBoot, report, whenBoot,
} from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import {
  HEAD_LABEL, IMS_URL, STEP_LABEL, addHeads, amount, byPeriod, count, deskUrl, humanize, imsTone, periodKey, periodLabel,
  bills, rupees, taxOf, zeroHeads,
} from "../../gst/format";
import { useGst, type BillRef, type GstShell } from "../../gst/GstLayout";
import Table4Panel from "../../gst/Table4";
import { Badge, GstinPicker, PageHead, PeriodPicker, rangeLabel } from "../../gst/ui";

type Dialog =
  | { kind: "claim"; row: Row; period: string }
  | { kind: "unclaim"; row: Row }
  | { kind: "defer"; row: Row }
  | { kind: "ready"; gstin: string; period: string };

const OTHER_STEP = 0;

/** Which rows a group chip stands for: ready (for a period), stuck (at a step), or a defer reason. */
function inGroup(row: Row, group: string) {
  if (!group) return true;
  if (group === "ready") return !!row.ready_for;
  if (group === "stuck") return !row.ready_for;
  if (group.startsWith("ready:")) return row.ready_for === group.slice(6);
  if (group.startsWith("step:")) return !row.ready_for && (row.step ?? OTHER_STEP) === Number(group.slice(5));
  if (group.startsWith("defer:")) return (row.defer_reason ?? "") === group.slice(6);
  return true;
}

function groupLabel(group: string) {
  if (group === "ready") return "Ready for 3B";
  if (group === "stuck") return "Stuck at a step";
  if (group.startsWith("ready:")) return `Ready for 3B ${periodLabel(group.slice(6))}`;
  if (group.startsWith("step:")) {
    const step = Number(group.slice(5));
    return step ? `Stuck at step ${step} · ${STEP_LABEL[step]}` : "Stuck: other reason";
  }
  if (group.startsWith("defer:")) return group.slice(6) ? `Deferred: ${group.slice(6)}` : "No defer reason";
  return group;
}

export default function Claims() {
  const shell = useGst();
  const { gstin, range } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS as readonly string[]).includes(params.get("tab") ?? "") ? (params.get("tab") as Tab) : "Unclaimed";
  const group = tab === "Unclaimed" ? params.get("group") ?? "" : "";
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const loaded = useLoad(
    () => whenBoot(shell, () => getClaims(tab, gstin, range.from, range.to).then((data) => ({ tab, data }))),
    `${tab}|${gstin}|${range.from}|${range.to}|${shell.version}|${!!boot}`,
  );
  // Another tab's rows are never shown under this one while its own load.
  const data = loaded.data?.tab === tab ? loaded.data.data : undefined;
  const { openBill } = shell;
  const columns = useMemo(() => (boot ? columnsFor(tab, boot, openBill) : []), [tab, boot, openBill]);
  const search = useCallback(
    (r: Row) => [r.name, r.bill_no, r.supplier, r.supplier_name, r.supplier_gstin, r.gstin, r.cls, r.document, r.defer_reason, r.why].join(" "),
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

  const rows = useMemo(() => data?.rows ?? [], [data]);
  const shown = useMemo(() => rows.filter((r) => inGroup(r, group)), [rows, group]);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const fresh = !!data && !loaded.loading;

  return (
    <div className="space-y-5">
      <PageHead title="Claims" caption={<>{tabCaption(tab)} · {rangeLabel(boot, range)}</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
        <PeriodPicker boot={boot} value={range} onChange={shell.setRange} />
      </PageHead>

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex rounded-lg bg-sunken p-0.5">
          {(["Claimed", "Unclaimed"] as const).map((t) => (
            <button key={t} onClick={() => set({ tab: t, group: "" })} aria-pressed={tab === t}
              className={`rounded-md px-4 py-1.5 text-sm transition-colors ${tab === t ? "bg-surface font-medium shadow-card" : "text-ink-2 hover:text-ink"}`}>
              {t}{tab === t && data ? <span className="ml-1.5 tabular-nums text-ink-3">{count(data.totals.count)}</span> : null}
            </button>
          ))}
        </div>
        {(["Not claimable", "Portal only"] as const).map((t) => (
          <button key={t} onClick={() => set({ tab: t, group: "" })} aria-pressed={tab === t}
            className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${tab === t ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`}>
            {t}{tab === t && data ? <span className="ml-1 tabular-nums opacity-70">{count(data.totals.count)}</span> : null}
          </button>
        ))}
      </div>

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !data && <Message>Loading…</Message>}
      {data && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {tab === "Unclaimed" && (
            <>
              <ReadyPanel boot={boot} rows={rows} canClaim={!!boot.can_act && fresh} onClaim={(g, period) => setDialog({ kind: "ready", gstin: g, period })} />
              <Groups rows={rows} group={group} onGroup={(g) => set({ group: g === group ? "" : g })} />
            </>
          )}
          <ByClass rows={rows} tab={tab} />
          {(tab === "Claimed" || tab === "Unclaimed") && <Table4Panel shell={shell} boot={boot} />}

          <section className="card overflow-hidden">
            {group && (
              <div className="flex flex-wrap items-center gap-2 border-b border-line bg-accent-soft/50 px-4 py-2 text-sm">
                <span>Showing <b>{groupLabel(group)}</b></span>
                <button className="text-xs text-accent hover:underline" onClick={() => set({ group: "" })}>Show every unclaimed bill</button>
              </div>
            )}
            <DataTable
              rows={shown}
              columns={columns}
              rowKey={(r) => `${r.doctype}|${r.name}`}
              search={search}
              searchPlaceholder="Bill, supplier, GSTIN, reason"
              csvName={`gst-${tab.toLowerCase().replace(/ /g, "-")}${gstin ? `-${gstin}` : ""}.csv`}
              onRowClick={(r) => openBill({ doctype: r.doctype, name: r.name, row: r })}
              actions={(r) => <RowActions row={r} canAct={!!boot.can_act && !!fresh} onDialog={setDialog} />}
              resetKey={tab}
              empty={emptyText(tab)}
              minWidth={tab === "Portal only" ? "1150px" : "1350px"}
            />
          </section>
        </div>
      )}

      {dialog && <Dialogs dialog={dialog} shell={shell} onClose={() => setDialog(null)} />}
    </div>
  );
}

function tabCaption(tab: Tab) {
  return {
    Claimed: "Bills whose ITC is claimed in a GSTR-3B period of the range",
    Unclaimed: "Bills that can carry ITC, posted in the range and not claimed yet",
    "Not claimable": "Bills that carry no ITC: unregistered, composition, PoS-restricted",
    "Portal only": "Supplier documents in GSTR-2B or IMS with no bill in the books",
  }[tab];
}

function emptyText(tab: Tab) {
  return {
    Claimed: "No bill is claimed in these periods.",
    Unclaimed: "Every bill that can carry ITC is claimed.",
    "Not claimable": "No bill without ITC in these periods.",
    "Portal only": "Every supplier document has a bill.",
  }[tab];
}

function Dialogs({ dialog, shell, onClose }: { dialog: Dialog; shell: GstShell; onClose: () => void }) {
  if (dialog.kind === "claim") return <ClaimDialog shell={shell} bill={dialog.row} period={dialog.period} onClose={onClose} />;
  if (dialog.kind === "unclaim") return <UnclaimDialog shell={shell} bill={dialog.row} period={dialog.row.claimed_in} onClose={onClose} />;
  if (dialog.kind === "defer") return <DeferDialog shell={shell} bill={dialog.row} onClose={onClose} />;
  return <ClaimReadyDialog shell={shell} gstin={dialog.gstin} period={dialog.period} onClose={onClose} />;
}

/** "Claim all ready": the server claims every bill of the GSTIN ready for the period, whatever range is shown, so
 * the totals come from the register's Table 4 for that GSTIN and period, not from the rows on screen. */
function ClaimReadyDialog({ shell, gstin, period, onClose }: { shell: GstShell; gstin: string; period: string; onClose: () => void }) {
  const table = useLoad(() => getTable4(gstin, period), `${gstin}|${period}`);
  const state = shell.boot?.gstins.find((g) => g.gstin === gstin)?.state;
  const total = table.data ? ROWS_4A.reduce((t, r) => t + taxOf(table.data!.ready[r]), 0) : null;
  const label = periodLabel(period);
  return (
    <ConfirmDialog title={`Claim all ready for 3B ${label}`} confirm={`Claim all ready for 3B ${label}`} onClose={onClose}
      disabled={!table.data}
      run={async () => {
        const outcome = await claimReady(gstin, period);
        report(shell, outcome, `${bills(outcome.claimed?.length ?? 0)} of ${gstin} claimed in GSTR-3B ${label}.`,
          `Nothing was ready for GSTR-3B ${label}: no bill was claimed.`);
      }}>
      <p>
        Claim every bill of {state} <span className="tabular-nums">{gstin}</span> that is ready for GSTR-3B <b>{label}</b>,
        whatever period range is shown here?
      </p>
      <p className="mt-2">
        {table.error ? <span className="text-rose-700 dark:text-rose-400">{table.error}</span>
          : total == null ? <span className="text-ink-3">Working out the tax they carry…</span>
          : <>Together they carry <b className="tabular-nums">{rupees(total)}</b> of ITC (Table 4A from the register).</>}
      </p>
      <p className="mt-2 text-ink-3">Each bill is checked again; any the server refuses are listed afterwards with why.</p>
    </ConfirmDialog>
  );
}

function RowActions({ row, canAct, onDialog }: { row: Row; canAct: boolean; onDialog: (d: Dialog) => void }) {
  const portal = row.doctype === "GST Inward Supply";
  const linkClass = "inline-flex items-center gap-0.5 rounded px-1 py-0.5 text-xs text-ink-3 hover:bg-sunken hover:text-accent";
  return (
    <div className="flex items-center justify-end gap-1">
      {canAct && row.status === "Unclaimed" && (
        <>
          {row.ready_for && (
            <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "claim", row, period: row.ready_for! })}>
              Claim
            </button>
          )}
          <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "defer", row })}>Defer</button>
        </>
      )}
      {canAct && row.status === "Claimed" && (
        <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "unclaim", row })}>Unclaim</button>
      )}
      {!portal && (
        <a className={linkClass} href={deskUrl(row.doctype, row.name)} target="_blank" rel="noreferrer" title={`Open ${row.doctype} ${row.name} in Desk`}>
          Bill<Icon name="external" className="h-3 w-3" />
        </a>
      )}
      {row.document && (
        <a className={linkClass} href={deskUrl("GST Inward Supply", row.document)} target="_blank" rel="noreferrer" title="Open the GST Inward Supply">
          2B/IMS<Icon name="external" className="h-3 w-3" />
        </a>
      )}
      <a className={linkClass} href={IMS_URL} target="_blank" rel="noreferrer" title="India Compliance's IMS tool">
        IMS<Icon name="external" className="h-3 w-3" />
      </a>
    </div>
  );
}

/** Every GSTIN × period with bills ready to claim, and the button that claims them all. */
function ReadyPanel({ boot, rows, canClaim, onClaim }: {
  boot: Boot; rows: Row[]; canClaim: boolean; onClaim: (gstin: string, period: string) => void;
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
      <h2 className="font-semibold tracking-tight">Ready to claim</h2>
      <p className="mb-3 text-xs text-ink-3">
        Bills of the range shown that pass every step for a GSTR-3B period. Claim them one by one in the table, or every
        bill of the GSTIN ready for that period at once here.
      </p>
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {list.map((e) => (
          <div key={`${e.gstin}|${e.period}`} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
            <div className="min-w-0 text-sm">
              <div className="font-medium">{state(e.gstin)} · 3B {periodLabel(e.period)}</div>
              <div className="text-xs tabular-nums text-ink-3">{bills(e.bills)} in this range · {rupees(e.tax)}</div>
            </div>
            {boot.can_act && (
              <button className="btn-primary h-7 px-2.5 text-xs disabled:opacity-50" disabled={!canClaim} onClick={() => onClaim(e.gstin, e.period)}>
                Claim all ready for 3B {periodLabel(e.period)}
              </button>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

/** Unclaimed bills by the first step they fail, and by defer reason. */
function Groups({ rows, group, onGroup }: { rows: Row[]; group: string; onGroup: (group: string) => void }) {
  const tally = (keys: string[]) => keys
    .map((key) => {
      const list = rows.filter((r) => inGroup(r, key));
      return { key, count: list.length, tax: list.reduce((t, r) => t + taxOf(r), 0) };
    })
    .filter((g) => g.count > 0);
  const readyPeriods = [...new Set(rows.map((r) => r.ready_for).filter(Boolean) as string[])].sort(byPeriod);
  const steps = [...new Set(rows.filter((r) => !r.ready_for).map((r) => r.step ?? OTHER_STEP))].sort((a, b) => (a || 9) - (b || 9));
  const reasons = [...new Set(rows.map((r) => r.defer_reason ?? ""))].sort((a, b) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b));
  const chip = (g: { key: string; count: number; tax: number }, label: string, tone: string) => (
    <button key={g.key} onClick={() => onGroup(g.key)}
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
          {tally(readyPeriods.map((p) => `ready:${p}`)).map((g) => chip(g, groupLabel(g.key), "text-emerald-700 dark:text-emerald-400"))}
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
function ByClass({ rows, tab }: { rows: Row[]; tab: Tab }) {
  const classes = new Map<string, { count: number; heads: ReturnType<typeof zeroHeads> }>();
  for (const r of rows) {
    const key = r.cls || "—";
    const entry = classes.get(key) ?? { count: 0, heads: zeroHeads() };
    entry.count += 1;
    addHeads(entry.heads, r);
    classes.set(key, entry);
  }
  if (!classes.size) return null;
  const total = { count: rows.length, heads: [...classes.values()].reduce((t, e) => addHeads(t, e.heads), zeroHeads()) };
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">Totals by {tab === "Portal only" ? "document type" : "class"}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-sm">
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-4 py-2 text-left font-semibold">{tab === "Portal only" ? "Type" : "Class"}</th>
              <th className="px-4 py-2 text-right font-semibold">Bills</th>
              {HEADS.map((h) => <th key={h} className="px-4 py-2 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
              <th className="px-4 py-2 text-right font-semibold">Total tax</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {[...classes.entries()].sort((a, b) => b[1].count - a[1].count).map(([cls, e]) => (
              <tr key={cls}>
                <td className="px-4 py-2">{cls}</td>
                <td className="px-4 py-2 text-right tabular-nums">{count(e.count)}</td>
                {HEADS.map((h) => <td key={h} className="px-4 py-2 text-right tabular-nums"><Amount value={e.heads[h]} /></td>)}
                <td className="px-4 py-2 text-right font-semibold tabular-nums">{amount(taxOf(e.heads))}</td>
              </tr>
            ))}
          </tbody>
          {classes.size > 1 && (
            <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
              <tr>
                <td className="px-4 py-2">Total</td>
                <td className="px-4 py-2 text-right tabular-nums">{count(total.count)}</td>
                {HEADS.map((h) => <td key={h} className="px-4 py-2 text-right tabular-nums">{amount(total.heads[h])}</td>)}
                <td className="px-4 py-2 text-right tabular-nums">{amount(taxOf(total.heads))}</td>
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

function columnsFor(tab: Tab, boot: Boot, open: (bill: BillRef) => void): Column<Row>[] {
  // The name opens the drawer from the keyboard too; the row's own click does the same with the mouse.
  const opener = (r: Row, text: string) => (
    <button type="button" className="text-left font-medium text-accent hover:underline"
      onClick={(e) => { e.stopPropagation(); open({ doctype: r.doctype, name: r.name, row: r }); }}>
      {text}
    </button>
  );
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? "";
  const amounts: Column<Row>[] = [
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

  if (tab === "Portal only") {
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
      { key: "cls", label: "Type", value: (r) => r.cls },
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
      render: (r) => <><div className="whitespace-nowrap">{r.cls}</div>{r.row_3b && <div className="text-xs text-ink-3">4A {r.row_3b}</div>}</>,
    },
    { key: "row_3b", label: "Table 4 row", value: (r) => r.row_3b, hidden: true },
  ];
  if (tab === "Claimed") {
    columns.push({
      key: "claimed_in", label: "Claimed in", value: (r) => periodValue(r.claimed_in), csv: (r) => csvPeriod(r.claimed_in), className: "whitespace-nowrap",
      render: (r) => <><div className="font-medium">{periodLabel(r.claimed_in)}</div>{r.source && <div className="text-xs text-ink-3">{r.source}</div>}</>,
    });
    columns.push({ key: "source", label: "Source", value: (r) => r.source, hidden: true });
  }
  if (tab === "Unclaimed") {
    columns.push({
      key: "where", label: "Ready / stuck at", className: "min-w-[16rem]",
      value: (r) => (r.ready_for ? `Ready for 3B ${periodLabel(r.ready_for)}` : `${r.step ? `Step ${r.step} ${STEP_LABEL[r.step]}` : ""} ${humanize(r.why)}`),
      render: (r) => r.ready_for ? <Badge tone="good">Ready for 3B {periodLabel(r.ready_for)}</Badge> : (
        <div>
          <Badge tone="warn">{r.step ? `Step ${r.step} · ${STEP_LABEL[r.step]}` : "Not ready"}</Badge>
          {r.why && <div className="mt-1 line-clamp-2 max-w-xs text-xs text-ink-3" title={humanize(r.why)}>{humanize(r.why).replace(/^Step \d: /, "")}</div>}
        </div>
      ),
    });
    columns.push({
      key: "defer", label: "Defer reason", value: (r) => `${r.defer_reason ?? ""} ${r.defer_note ?? ""}`, csv: (r) => r.defer_reason,
      render: (r) => r.defer_reason ? (
        <><div className="max-w-[12rem] text-xs">{r.defer_reason}</div>{r.defer_note && <div className="max-w-[12rem] truncate text-xs text-ink-3" title={r.defer_note}>{r.defer_note}</div>}</>
      ) : <span className="text-ink-3">—</span>,
    });
    columns.push({ key: "defer_note", label: "Defer note", value: (r) => r.defer_note, hidden: true });
  }
  if (tab === "Not claimable") {
    columns.push({ key: "status", label: "Register", value: (r) => r.status });
  }
  columns.push({
    key: "ic_period", label: "IC claim period", value: (r) => periodValue(r.ic_period), csv: (r) => csvPeriod(r.ic_period),
    render: (r) => <span className="whitespace-nowrap text-ink-2" title="India Compliance's ITC claim period, for information">{periodLabel(r.ic_period)}</span>,
  });
  columns.push(documentCol);
  return [...columns, ...amounts];
}
