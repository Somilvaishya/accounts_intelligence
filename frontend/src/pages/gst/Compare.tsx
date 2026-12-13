// Compare: one return period's documents side by side, the books (ERP) against the portal (GSTR-2B, or GSTR-2A, for
// purchases; GSTR-1 for sales) and IMS, in one vocabulary (format.STATUS_VOCAB). Matched rows are hidden until asked
// for. The GSTIN and the period are the top bar's (its last month); one filter bar (2B or 2A, supplier, tax head,
// minimum gap, group by document, supplier or type: goods, services, capital goods, branch transfers…); status counts that
// filter in one click (six at most, the rest in a list); presets (Claimable, Needs fix, Follow up, Reversal due); a
// Reversals tab, temporary and permanent apart. The server filters; a row opens the bill drawer (or the supplier
// document in IMS); everything else is in its More menu; one bulk action applies the suggested IMS action. A Branch
// transfers tab: invoices between the company's own GSTINs against the bills booked at the other end.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, downloadExcel, getCompare, getCompareBySupplier, getCompareByType, imsAction, supplierFollowup, type CompareFilters, type CompareKind,
  type CompareResult, type CompareRow, type CompareSupplierRow, type CompareTypeRow, type Head, type ImsDecision, type ReadyBoot,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { Figure, drillOf } from "../../gst/Breakup";
import { FilterChips, FilterHead, FilterMenu, TotalsLine, sumOf, useColumnFilters, type FilterField } from "../../gst/ColumnFilters";
import { ExportMenu, usePrinting } from "../../gst/Export";
import { clock, useGstLoad } from "../../gst/fresh";
import {
  HEAD_LABEL, count, deskUrl, humanize, imsTone, isBill, isPeriod, periodLabel, rupees, shiftPeriod, statusLabel, statusTone,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodedText } from "../../gst/hints";
import { Badge, CountChips, MoreMenu, PageHead, Tabs, type ActiveFilter, type CountChip } from "../../gst/ui";
import { BranchTransfersView, ByType } from "./CompareExtra";

type By = "document" | "supplier" | "type";
type CompareTab = CompareKind | "transfers";
type Loaded = { key: string } & (
  | { mode: "docs"; data: CompareResult }
  | { mode: "suppliers"; data: Omit<CompareResult, "rows"> & { rows: CompareSupplierRow[] } }
  | { mode: "types"; data: Omit<CompareResult, "rows"> & { rows: CompareTypeRow[] } });

const PAGE = 100;
/** Status chips shown at once; the rest are in the "More statuses" list. */
const CHIPS_SHOWN = 6;
const STATUSES: Record<CompareKind, string[]> = {
  purchases: ["matched", "probable", "mismatch", "missing_in_2b", "2b_not_out", "missing_in_books", "period_mismatch", "amended", "ims_rejected"],
  purchases_2a: ["2a_only", "matched", "probable", "mismatch", "missing_in_2b", "missing_in_books", "period_mismatch", "amended", "ims_rejected"],
  sales: ["matched", "mismatch", "missing_in_gstr1", "missing_in_books", "missing_irn", "in_summary", "not_filed", "filed_no_data"],
  reversals: ["warning", "due", "draft", "booked", "reclaim_due", "reclaimed"],
};
const IMS_FILTERS: [string, string][] = [["ims_accepted", "IMS: Accepted"], ["ims_pending", "IMS: Pending or not decided"], ["ims_not_decided", "IMS: Not decided"]];
const PRESETS: [string, string, string, CompareKind][] = [
  ["claimable", "Claimable", "Matched, and accepted in IMS or not in IMS: ready to claim", "purchases"],
  ["needs_fix", "Needs fix", "Mismatch, Probable, Period mismatch, Amended or IMS rejected: fix the bill or the match first", "purchases"],
  ["follow_up", "Follow up", "Missing in 2B: the supplier has not reported the bill yet", "purchases"],
  ["ims_decide", "IMS to decide", "Pending or not decided in IMS, and not what autopilot accepts next: accept, keep pending or reject each", "purchases"],
  ["reversal_due", "Reversal due", "Rule 37 bills near or past day 180, reversals due or in draft", "reversals"],
];
const DECISION_VERB: Record<ImsDecision, string> = { Accepted: "Accept", Rejected: "Reject", Pending: "Keep pending", "No Action": "No action" };
const asDecision = (v: string | null | undefined): ImsDecision | null =>
  v === "Accepted" || v === "Rejected" || v === "Pending" ? v : null;

export default function Compare() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const rawTab = (params.get("tab") ?? params.get("kind") ?? "").toLowerCase();
  const view0: CompareTab = rawTab === "sales" ? "sales" : rawTab === "reversals" ? "reversals" : rawTab === "transfers" ? "transfers"
    : rawTab === "purchases_2a" ? "purchases_2a" : "purchases";
  // Purchases against GSTR-2B (the default) or GSTR-2A: the 2A list is its own kind on the server.
  const source2a = view0 === "purchases_2a" || ((view0 === "purchases") && params.get("source") === "2a");
  const pageTab: CompareTab = view0 === "purchases_2a" ? "purchases" : view0;
  // What is drawn: purchases, sales, reversals (kinds of the comparison) or branch transfers.
  const tab: CompareKind = pageTab === "transfers" ? "purchases" : pageTab;
  const kind: CompareKind = tab === "purchases" && source2a ? "purchases_2a" : tab;
  const byParam = params.get("by") ?? params.get("group_by");
  const by: By = tab === "reversals" ? "document" : byParam === "supplier" ? "supplier" : byParam === "type" && !source2a ? "type" : "document";
  const view = params.get("view") === "all" ? "all" : "gaps";
  const ownPeriod = isPeriod(params.get("period")) ? params.get("period")! : "";
  const q = (params.get("q") ?? params.get("supplier") ?? "").trim();
  const status = params.get("status") ?? "";
  const presetParam = params.get("preset") ?? "";
  const preset = PRESETS.some(([k, , , kind]) => k === presetParam && kind === tab) && !source2a ? presetParam : "";
  const headParam = params.get("head") ?? "";
  const head = (HEADS as readonly string[]).includes(headParam) ? (headParam as Head) : "";
  const minGap = Math.max(0, Number(params.get("gap") ?? params.get("min_gap")) || 0);
  const rule = params.get("rule") ?? "";
  // Home's buckets and Needs you open the documents still open up to the period (scope "open").
  const scope = tab === "purchases" && !source2a && params.get("scope") === "open" ? "open" : "";
  const { gstin } = shell;
  // One return period: the one a link asked for here, else the last month of the top bar's period, else the open one.
  const period = ownPeriod || shell.month || "";
  const [limit, setLimit] = useState(PAGE);

  const set = (values: Record<string, string | undefined>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [key, value] of Object.entries(values)) {
      if (value) n.set(key, value);
      else n.delete(key);
    }
    // Other names of the same filters (a link from Home may use them).
    for (const alias of ["kind", "group_by", "supplier", "min_gap"]) n.delete(alias);
    return n;
  }, { replace: true });

  const filters: CompareFilters = {
    supplier: q || undefined, status: status || undefined, head: head || undefined, min_gap: minGap ? String(minGap) : undefined,
    preset: preset || undefined, scope: scope || undefined,
  };
  const base = `${kind}|${by}|${gstin}|${period}|${view}|${q}|${head}|${minGap}|${preset}|${scope}`;
  const key = `${base}|${status}`;
  const transfers = pageTab === "transfers";
  const loaded = useGstLoad<Loaded>(() => whenBoot(shell, () => (transfers ? new Promise<Loaded>(() => {})
    : by === "supplier"
      ? getCompareBySupplier(kind, gstin || undefined, period || undefined, view, filters).then((data) => ({ key, mode: "suppliers" as const, data }))
      : by === "type"
        ? getCompareByType(kind, gstin || undefined, period || undefined, view, filters).then((data) => ({ key, mode: "types" as const, data }))
        : getCompare(kind, gstin || undefined, period || undefined, view, filters).then((data) => ({ key, mode: "docs" as const, data })))),
  `${transfers ? "transfers" : key}|${shell.version}|${!!boot}`);
  const fresh = loaded.data?.key === key && !transfers ? loaded.data : undefined;
  // The status counts of the answer with no status asked: kept while a status narrows the rows.
  const counted = useRef(new Map<string, Record<string, number>>());
  if (fresh && !status && fresh.data.counts?.by_status) counted.current.set(base, fresh.data.counts.by_status);
  // With a status asked and no earlier answer, the answer's own counts: at least the chosen status's.
  const byStatus = counted.current.get(base) ?? fresh?.data.counts?.by_status;
  useEffect(() => setLimit(PAGE), [key]);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  // Branch transfers are of one month too: with no period chosen, last month (the return being prepared).
  const shownPeriod = transfers ? period || shiftPeriod(boot.latest_period, -1) : fresh?.data.period ?? period;
  const portalWord = tab === "sales" ? "GSTR-1" : source2a ? "GSTR-2A" : "GSTR-2B and IMS";

  const chipFilters: ActiveFilter[] = transfers ? [] : [
    ownPeriod ? { key: "period", label: <>Period: {periodLabel(ownPeriod)}</>, params: ["period"], title: "The period chosen at the top" } : null,
    scope ? { key: "scope", label: <>{humanize(fresh?.data.scope_label || `Open up to ${periodLabel(shownPeriodOf(fresh, period)) || "the period"}`)}</>, params: ["scope"], title: "The return period alone" } : null,
    q ? { key: "q", label: <>{tab === "sales" ? "Customer" : "Supplier"}: <span className="break-all">{q}</span></>, params: ["q", "supplier"], title: "Every party" } : null,
    preset ? { key: "preset", label: <>{PRESETS.find(([k]) => k === preset)?.[1]}</>, params: ["preset"], title: "Every document" } : null,
    status ? { key: "status", label: <>{IMS_FILTERS.find(([k]) => k === status)?.[1] ?? status.split(",").map(statusLabel).join(", ")}</>, params: ["status"], title: "Every status" } : null,
    head ? { key: "head", label: <>{HEAD_LABEL[head]} only</>, params: ["head"], title: "Every head" } : null,
    minGap ? { key: "gap", label: <>{tab === "reversals" ? "Tax" : "Gap"} ≥ {rupees(minGap)}</>, params: ["gap", "min_gap"], title: "Any amount" } : null,
    rule && tab === "reversals" ? { key: "rule", label: <>{rule === "17(5)" ? "17(5)" : `Rule ${rule}`}</>, params: ["rule"], title: "Every rule" } : null,
  ].filter(Boolean) as ActiveFilter[];

  // Status chips: the vocabulary's order, those with documents (and the one chosen), six at most; the rest in a list.
  const order = [...STATUSES[kind], ...Object.keys(byStatus ?? {}).filter((s) => !STATUSES[kind].includes(s))];
  const listed = by === "type" ? [] : order.filter((s) => (byStatus?.[s] ?? 0) > 0 || s === status);
  const chips: CountChip<string>[] = listed.slice(0, CHIPS_SHOWN)
    .map((s) => ({ key: s, label: statusLabel(s), count: byStatus ? byStatus[s] ?? 0 : undefined, tone: statusTone(s) }));
  const rest: [string, string][] = [...listed.slice(CHIPS_SHOWN).map((s): [string, string] => [s, `${statusLabel(s)} · ${count(byStatus?.[s] ?? 0)}`]),
    ...(tab === "purchases" && by === "document" && !source2a ? IMS_FILTERS : [])];
  const presets: CountChip<string>[] = by === "type" || source2a ? [] : PRESETS.filter(([, , , kind]) => tab === "purchases" || kind === tab)
    .map(([k, label, title]) => ({ key: k, label, title, count: null }));
  const choosePreset = (k: string) => {
    const kind = PRESETS.find(([x]) => x === k)?.[3];
    if (kind && kind !== tab) set({ tab: kind, preset: k, status: undefined, by: undefined, head: undefined });
    else set({ preset: k || undefined, status: undefined, view: k === "claimable" ? "all" : undefined });
  };
  // A status whose rows are matched (green) needs every row, not only the gaps.
  const chooseStatus = (s: string) => set({ status: s || undefined, view: s && statusTone(s) === "good" ? "all" : view === "all" ? "all" : undefined });

  const tabCount = (t: CompareTab) => (t === pageTab && fresh && fresh.mode !== "types"
    ? (t === "reversals" ? (byStatus?.due ?? 0) + (byStatus?.warning ?? 0) : fresh.data.counts?.gaps ?? null) : null);

  return (
    <div className="space-y-4">
      <PageHead title="Compare" filters={chipFilters} month={ownPeriod ? null : shownPeriod || null} monthWhy={transfers ? "last month" : undefined}
        caption={transfers ? <>Invoices between the company's own GSTINs against the bills booked at the other end</>
          : tab === "reversals" ? <>Reversals due up to {periodLabel(shownPeriod) || "the open period"}, against what the books have</>
            : <>{scope ? humanize(fresh?.data.scope_label || `Open up to ${periodLabel(shownPeriod) || "the open period"}`) : periodLabel(shownPeriod) || "The open period"} · the books against {portalWord}, {by === "type" ? "by type" : "document by document"}</>} />

      <Tabs label="What to compare" value={pageTab}
        onChange={(t) => set({ tab: t === "purchases" ? undefined : t, status: undefined, preset: undefined, rule: undefined,
          by: t === "reversals" || t === "transfers" ? undefined : by === "document" ? undefined : by, source: undefined })}
        tabs={[
          { key: "purchases", label: "Purchases", count: tabCount("purchases"), tone: "warn" },
          { key: "sales", label: "Sales", count: tabCount("sales"), tone: "warn" },
          { key: "reversals", label: "Reversals", count: tabCount("reversals"), tone: "bad", title: "Rules 37, 37A, 42 / 43 and 17(5)" },
          { key: "transfers", label: "Branch transfers", count: null, title: "Invoices between the company's own GSTINs against the bills booked at the other end" },
        ]} />

      {transfers && <BranchTransfersView shell={shell} boot={boot} period={shownPeriod} />}
      {!transfers && (
        <>
          <FilterBar tab={tab} by={by} source2a={source2a} q={q} head={head} minGap={minGap} rule={rule} set={set} />

          {(presets.length > 0 || chips.length > 0 || rest.length > 0) && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 print:hidden">
              {presets.length > 0 && <CountChips label="Presets" chips={presets} value={preset} onChange={choosePreset} />}
              {presets.length > 0 && chips.length > 0 && <span className="hidden h-5 w-px bg-line sm:block" aria-hidden="true" />}
              {chips.length > 0 && <CountChips label="Status" chips={chips} value={chips.some((c) => c.key === status) ? status : ""} onChange={chooseStatus} />}
              {rest.length > 0 && (
                <select className="field h-7 text-xs" value={rest.some(([k]) => k === status) ? status : ""} aria-label="More statuses"
                  onChange={(e) => chooseStatus(e.target.value)}>
                  <option value="">More statuses…</option>
                  {rest.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                </select>
              )}
            </div>
          )}

          {fresh?.data.note && <p className="text-sm text-amber-700 dark:text-amber-400">{humanize(plainNote(fresh.data.note))}</p>}
          {loaded.error && <Message tone="error">{loaded.error}</Message>}
          {!loaded.error && !fresh && <Message>Loading…</Message>}
          <div className={`space-y-3 transition-opacity ${loaded.loading && fresh ? "opacity-60" : ""}`}>
            {fresh?.mode === "docs" && tab !== "reversals" && (
              <Documents shell={shell} boot={boot} tab={tab} source2a={source2a} result={fresh.data} view={view} head={head} limit={limit} setLimit={setLimit} set={set}
                onOpen={(r) => openRow(r, tab, shell, navigate)} />
            )}
            {fresh?.mode === "docs" && tab === "reversals" && (
              <ReversalRows shell={shell} result={fresh.data} rule={rule} view={view} set={set} />
            )}
            {fresh?.mode === "suppliers" && (
              <Suppliers shell={shell} boot={boot} tab={tab} data={fresh.data} view={view} set={set} />
            )}
            {fresh?.mode === "types" && (
              <ByType shell={shell} tab={tab} data={fresh.data} />
            )}
          </div>
        </>
      )}
    </div>
  );
}

const shownPeriodOf = (fresh: Loaded | undefined, period: string) => fresh?.data.period ?? period;

/** The server's note in plain words: the by-type note names a field of its answer. */
const plainNote = (note: string) => note.replace(/their part of it is in totals\.portal_not_typed\.?/, "that part is shown under the total.");

/** Row click: the bill drawer, else the supplier document in IMS & matching; a sales row opens its GSTR-1 period. */
function openRow(r: CompareRow, tab: CompareKind, shell: GstShell, navigate: (to: string) => void) {
  const own = r.gstin ?? shell.gstin;
  if (tab === "purchases") {
    if (r.erp && isBill(r.erp.doctype)) shell.openBill({ doctype: r.erp.doctype, name: r.erp.name });
    else if (r.portal) navigate(shell.link("/gst/ims", { gstin: own || undefined, view: "all", q: r.portal.name, period: undefined }));
    return;
  }
  navigate(shell.link("/gst/gstr1", { gstin: own || undefined, period: r.portal?.period ?? undefined }));
}

// The filter bar: the GSTIN and the period are the top bar's ---------------------------------------------------------
function FilterBar({ tab, by, source2a, q, head, minGap, rule, set }: {
  tab: CompareKind; by: By; source2a: boolean; q: string; head: string; minGap: number; rule: string;
  set: (values: Record<string, string | undefined>) => void;
}) {
  const [text, setText] = useState(q);
  const [gap, setGap] = useState(minGap ? String(minGap) : "");
  useEffect(() => setText(q), [q]);
  useEffect(() => setGap(minGap ? String(minGap) : ""), [minGap]);
  // Typing settles for a moment before the address (and the server's answer) follows.
  useEffect(() => {
    if (text.trim() === q) return;
    const t = window.setTimeout(() => set({ q: text.trim() || undefined }), 400);
    return () => window.clearTimeout(t);
  }, [text]);
  useEffect(() => {
    const n = Number(gap.replace(/[₹,\s]/g, ""));
    const next = Number.isFinite(n) && n > 0 ? n : 0;
    if (next === minGap) return;
    const t = window.setTimeout(() => set({ gap: next ? String(next) : undefined }), 500);
    return () => window.clearTimeout(t);
  }, [gap]);
  const seg = (active: boolean) => `px-2.5 py-1 text-xs font-medium transition-colors ${active ? "bg-accent text-white" : "text-ink-2 hover:bg-sunken hover:text-ink"}`;
  const party = tab === "sales" ? "Customer" : "Supplier";
  return (
    <div className="flex flex-wrap items-center gap-2 print:hidden" role="search" aria-label="Filters">
      {tab === "purchases" && (
        <div className="flex overflow-hidden rounded-lg border border-line" role="group" aria-label="Compare the books with">
          <span className="hidden items-center px-2 text-xs text-ink-3 sm:flex">Against</span>
          <button type="button" className={seg(!source2a)} aria-pressed={!source2a} onClick={() => set({ source: undefined, tab: undefined })}
            title="GSTR-2B: the statement ITC is claimed from">2B</button>
          <button type="button" className={seg(source2a)} aria-pressed={source2a}
            onClick={() => set({ source: "2a", tab: undefined, by: by === "type" ? undefined : by === "supplier" ? "supplier" : undefined, preset: undefined, scope: undefined, status: undefined })}
            title="GSTR-2A: every supplier document as suppliers file, also those after the GSTR-2B cut-off">2A</button>
        </div>
      )}
      <label className="relative min-w-0 flex-1 basis-48 sm:max-w-xs">
        <span className="sr-only">{party}: name or GSTIN</span>
        <Icon name="search" className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-3" />
        <input className="field w-full pl-8" value={text} onChange={(e) => setText(e.target.value)} placeholder={`${party}: name or GSTIN`} />
      </label>
      {tab === "reversals" && (
        <select className="field" value={rule} onChange={(e) => set({ rule: e.target.value || undefined })} aria-label="Rule">
          <option value="">Every rule</option>
          {["37", "37A", "42", "43", "17(5)"].map((r) => <option key={r} value={r}>{r === "17(5)" ? "17(5)" : `Rule ${r}`}</option>)}
        </select>
      )}
      <select className="field" value={head} onChange={(e) => set({ head: e.target.value || undefined })} aria-label="Tax head">
        <option value="">Every head</option>
        {HEADS.map((h) => <option key={h} value={h}>{HEAD_LABEL[h]}</option>)}
      </select>
      <label className="flex items-center gap-1.5 text-xs text-ink-3">
        <span className="whitespace-nowrap">{tab === "reversals" ? "Tax ≥" : "Gap ≥"}</span>
        <input className="field w-24 tabular-nums" inputMode="decimal" value={gap} onChange={(e) => setGap(e.target.value)} placeholder="₹0"
          aria-label={tab === "reversals" ? "Minimum tax" : "Minimum gap"} />
      </label>
      {tab !== "reversals" && (
        <div className="flex overflow-hidden rounded-lg border border-line" role="group" aria-label="Group by">
          <span className="hidden items-center px-2 text-xs text-ink-3 sm:flex">Group by</span>
          <button type="button" className={seg(by === "document")} aria-pressed={by === "document"} onClick={() => set({ by: undefined })}>Document</button>
          <button type="button" className={seg(by === "supplier")} aria-pressed={by === "supplier"} onClick={() => set({ by: "supplier", status: undefined })}>{party}</button>
          {!source2a && (
            <button type="button" className={seg(by === "type")} aria-pressed={by === "type"} onClick={() => set({ by: "type", status: undefined, preset: undefined })}
              title={tab === "sales" ? "Goods, services, branch transfers, exempt, exports, SEZ" : "Goods, services, capital goods, branch transfers, reverse charge, imports"}>
              Type
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** "1,240 matched · show" or "Hide matched", and how many are listed. */
/** The documents listed, books against portal and IMS, for Excel. */
function excelOf(tab: CompareKind, rows: CompareRow[], source2a = false) {
  const portal = tab === "purchases" ? (source2a ? "GSTR-2A" : "GSTR-2B") : "GSTR-1";
  return downloadExcel(`compare-${source2a ? "purchases-2a" : tab}`, [
    ["Document", "Date", "Party", "Party GSTIN", "Books document", "Books taxable", "Books tax", `${portal} document`,
      `${portal} taxable`, `${portal} tax`, `${portal} period`, "Gap", "Status", "IMS (ours)", "IMS (portal)", "Why"],
    ...rows.map((r) => [r.document, r.date, r.party, r.party_gstin, r.erp?.name, r.erp?.taxable, r.erp?.tax, r.portal?.name,
      r.portal?.taxable, r.portal?.tax, r.portal?.period, r.gap, r.status, r.ims?.action, r.ims?.on_portal, r.why]),
  ]);
}

function Listed({ shown, matched, view, truncated, noun, set, children }: {
  shown: number; matched: number; view: "gaps" | "all"; truncated: boolean; noun: [string, string]; set: (v: Record<string, string | undefined>) => void;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <p className="text-ink-3">
        <span className="tabular-nums">{count(shown)}</span> {shown === 1 ? noun[0] : noun[1]} to look at
        {view === "gaps" && matched > 0 && (
          <> · <span className="tabular-nums">{count(matched)}</span> matched, hidden ·{" "}
            <button type="button" className="font-medium text-accent hover:underline" onClick={() => set({ view: "all" })}>show</button></>
        )}
        {view === "all" && (
          <> · <button type="button" className="font-medium text-accent hover:underline" onClick={() => set({ view: undefined })}>hide matched</button></>
        )}
        {truncated && <span className="text-amber-700 dark:text-amber-400"> · only the first rows are listed: narrow the filters</span>}
      </p>
      {children}
    </div>
  );
}

// Documents -------------------------------------------------------------------------------------------------------
type ImsAsk = { action: ImsDecision; rows: CompareRow[] };

const headOf = (side: { heads?: Partial<Record<Head, number>> | null; tax: number | null } | null, head: Head | "") =>
  !side ? null : head ? side.heads?.[head] ?? null : side.tax;

function Documents({ shell, boot, tab, source2a = false, result, view, head, limit, setLimit, set, onOpen }: {
  shell: GstShell; boot: ReadyBoot; tab: CompareKind; source2a?: boolean; result: CompareResult; view: "gaps" | "all"; head: Head | ""; limit: number;
  setLimit: (n: number) => void; set: (values: Record<string, string | undefined>) => void; onOpen: (r: CompareRow) => void;
}) {
  const [ask, setAsk] = useState<ImsAsk | null>(null);
  const [apply, setApply] = useState(false);
  const printing = usePrinting();
  const all = result.rows;
  const purchases = tab === "purchases";
  const portalWord = purchases ? (source2a ? "GSTR-2A" : "GSTR-2B") : "GSTR-1";
  const fields = useMemo((): FilterField<CompareRow>[] => [
    { key: "document", label: "Document", kind: "text", value: (r) => r.document || r.erp?.name || r.portal?.name,
      text: (r) => [r.party, r.party_gstin, r.erp?.name, r.portal?.name].filter(Boolean).join(" ") },
    { key: "books", label: "Books", kind: "amount", value: (r) => headOf(r.erp, head) },
    { key: "portal", label: portalWord, kind: "amount", value: (r) => headOf(r.portal, head) },
    { key: "delta", label: "Δ", kind: "amount", value: (r) => deltaOf(r, head) },
    { key: "status", label: "Status", kind: "pick", value: (r) => r.status, text: (r) => statusLabel(r.status) },
    ...(purchases ? [
      { key: "ims", label: "IMS", kind: "pick", value: imsWords },
      { key: "itc", label: "ITC", kind: "pick", value: itcWords },
    ] as FilterField<CompareRow>[] : []),
  ], [head, purchases, portalWord]);
  const table = useColumnFilters(all, fields, `${tab}|${source2a}`);
  const rows = table.shown;
  // The bulk action: the suggested IMS action on every row listed (and let through the column filters) that does not
  // have it yet; the ones the column filters hide are left out, and the dialog says how many.
  const wantsSuggested = (r: CompareRow) => !!asDecision(r.suggested_ims) && !!r.portal && !!r.ims && r.ims.action !== r.suggested_ims;
  const suggested = tab === "purchases" && !source2a ? rows.filter(wantsSuggested) : [];
  const suggestedHidden = tab === "purchases" && !source2a ? all.filter(wantsSuggested).length - suggested.length : 0;
  const canAct = !!boot.can_act;
  const showGstin = !shell.gstin && boot.gstins.length > 1;
  const onScreen = printing ? rows : rows.slice(0, limit);
  const totals = { books: sumOf(rows, (r) => headOf(r.erp, head)), portal: sumOf(rows, (r) => headOf(r.portal, head)), delta: sumOf(rows, (r) => deltaOf(r, head)) };
  // Δ is Books − portal on every row that has one; a row with no difference worked out (a summary row of a filed
  // GSTR-1, a return not read) is left out of Δ only, and the total says how many.
  const noDelta = rows.filter((r) => deltaOf(r, head) == null && (headOf(r.erp, head) != null || headOf(r.portal, head) != null)).length;
  const noDeltaNote = noDelta ? `${count(noDelta)} with no Δ worked out, left out of Δ` : null;

  return (
    <>
      <Listed shown={all.length} matched={result.counts.matched} view={view} truncated={result.truncated} noun={["document", "documents"]} set={set}>
        <FilterMenu table={table} className="md:hidden" />
        <ExportMenu name={`compare-${source2a ? "purchases-2a" : tab}`} disabled={!all.length} excel={() => excelOf(tab, rows, source2a)}
          json={() => rows} filters={table.chips.map((c) => c.label)} />
        {canAct && suggested.length > 0 && (
          <button type="button" className="btn-primary" onClick={() => setApply(true)}>
            <Icon name="check" className="h-4 w-4" /> Apply suggested IMS action · {count(suggested.length)}
          </button>
        )}
      </Listed>
      <FilterChips table={table} shown={rows.length} total={all.length} />
      {!all.length && <Message>{view === "gaps" ? "Nothing to look at: every document of these filters matches." : "No document matches these filters."}</Message>}
      {all.length > 0 && !rows.length && (
        <Message>No document matches the column filters. <button type="button" className="underline hover:text-ink" onClick={table.clearAll}>Clear them</button></Message>
      )}
      {rows.length > 0 && (
        <section className="card overflow-hidden">
          <div className="hidden overflow-x-auto md:block">
            <table className={`w-full text-sm ${purchases ? "min-w-[1120px]" : "min-w-[820px]"}`}>
              <thead className="bg-sunken/60 text-left">
                <tr className="caps">
                  <th className="px-4 py-2.5 font-semibold"><FilterHead table={table} field="document">Document</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="books">Books · ERP</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="portal">{portalWord} · portal</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="delta">Δ</FilterHead></th>
                  <th className="px-3 py-2.5 font-semibold"><FilterHead table={table} field="status">Status</FilterHead></th>
                  {purchases && <th className="px-3 py-2.5 font-semibold"><FilterHead table={table} field="ims">IMS · ours / portal</FilterHead></th>}
                  {purchases && <th className="px-3 py-2.5 font-semibold"><FilterHead table={table} field="itc">ITC</FilterHead></th>}
                  <th className="w-10 px-2 py-2.5 print:hidden"><span className="sr-only">More</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {onScreen.map((r) => (
                  <tr key={r.key} className="cursor-pointer align-top hover:bg-sunken/40" onClick={() => onOpen(r)}>
                    <td className="max-w-[18rem] px-4 py-2.5"><DocCell r={r} showGstin={showGstin} /></td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right"><Side value={headOf(r.erp, head)} taxable={r.erp?.taxable} /></td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right"><Side value={headOf(r.portal, head)} taxable={r.portal?.taxable} period={r.portal?.period} missing={!r.portal} /></td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right"><Delta r={r} head={head} /></td>
                    <td className="max-w-[16rem] px-3 py-2.5"><StatusCell r={r} /></td>
                    {purchases && <td className="px-3 py-2.5"><ImsCell r={r} /></td>}
                    {purchases && <td className="whitespace-nowrap px-3 py-2.5 text-xs"><ItcCell r={r} /></td>}
                    <td className="px-2 py-2 print:hidden" onClick={(e) => e.stopPropagation()}>
                      <RowMore r={r} tab={tab} shell={shell} canAct={canAct} onIms={setAsk} set={set} />
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                <tr className="tabular-nums">
                  <td className="px-4 py-2.5">Total of {count(rows.length)} shown</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(totals.books)}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(totals.portal)}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">
                    {rupees(totals.delta)}
                    {noDeltaNote && <div className="text-[11px] font-normal text-amber-700 dark:text-amber-400">{noDeltaNote}</div>}
                  </td>
                  <td colSpan={purchases ? 4 : 2} />
                </tr>
              </tfoot>
            </table>
          </div>
          <ul className="divide-y divide-line md:hidden">
            {onScreen.map((r) => (
              <li key={r.key} className="flex items-start gap-2 px-4 py-3" onClick={() => onOpen(r)}>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0"><DocCell r={r} showGstin={showGstin} /></div>
                    <Badge tone={statusTone(r.status, r.tone)}>{statusLabel(r.status)}</Badge>
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs tabular-nums">
                    <span><span className="text-ink-3">Books </span>{rupees(headOf(r.erp, head))}</span>
                    <span><span className="text-ink-3">{purchases ? (source2a ? "2A " : "2B ") : "GSTR-1 "}</span>{rupees(headOf(r.portal, head))}</span>
                    <span><span className="text-ink-3">Δ </span><Delta r={r} head={head} plain /></span>
                  </div>
                  {purchases && (r.ims || r.erp?.claimed_in) && (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
                      {r.ims && <ImsCell r={r} inline />}
                      <ItcCell r={r} />
                    </div>
                  )}
                </div>
                <div onClick={(e) => e.stopPropagation()}><RowMore r={r} tab={tab} shell={shell} canAct={canAct} onIms={setAsk} set={set} /></div>
              </li>
            ))}
          </ul>
          <TotalsLine n={rows.length} className="md:hidden" items={[["Books", totals.books], [portalWord, totals.portal], ["Δ", totals.delta]]} note={noDeltaNote} />
          {rows.length > limit && !printing && (
            <button type="button" className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken print:hidden" onClick={() => setLimit(limit + PAGE)}>
              Show {count(Math.min(PAGE, rows.length - limit))} more of {count(rows.length - limit)}
            </button>
          )}
        </section>
      )}

      {ask && <ImsDialog shell={shell} ask={ask} onClose={() => setAsk(null)} />}
      {apply && <ApplyDialog shell={shell} rows={suggested} hidden={suggestedHidden} onClose={() => setApply(false)} />}
    </>
  );
}

function DocCell({ r, showGstin }: { r: CompareRow; showGstin: boolean }) {
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-1.5">
        <span className="font-medium">{r.document || r.erp?.name || r.portal?.name}</span>
        {r.auto && <span className="rounded bg-accent-soft px-1 text-[10px] font-semibold uppercase tracking-wide text-accent" title="Autopilot handled it: undo it from Home → Activity">auto</span>}
        {r.date && <span className="text-xs tabular-nums text-ink-3">{date(r.date)}</span>}
      </div>
      <div className="truncate text-xs text-ink-2" title={r.party ?? undefined}>{r.party ?? "—"}</div>
      <div className="text-[11px] tabular-nums text-ink-3" title={showGstin && r.gstin ? `Our GSTIN ${r.gstin}` : undefined}>{r.party_gstin}</div>
    </div>
  );
}

function Side({ value, taxable, period, missing }: { value: number | null; taxable?: number | null; period?: string | null; missing?: boolean }) {
  if (value == null) return <span className="text-ink-3">{missing ? "not there" : "—"}</span>;
  return (
    <div className="tabular-nums">
      <div>{rupees(value)}</div>
      <div className="text-[11px] text-ink-3">{taxable != null ? `on ${rupees(taxable)}` : ""}{period ? ` · ${periodLabel(period)}` : ""}</div>
    </div>
  );
}

/** Books − portal: the row's gap, or with a head chosen, that head's part of it, worked out the way the gap is (and the
 * server's head filter): a side that is not there counts as nil. So the footer's Books − portal is its Δ, with or
 * without a head. A row whose gap is not worked out has none for a head either. */
function deltaOf(r: CompareRow, head: Head | "") {
  if (!head || r.gap == null) return r.gap;
  return Math.round(((headOf(r.erp, head) ?? 0) - (headOf(r.portal, head) ?? 0)) * 100) / 100;
}

function Delta({ r, head, plain = false }: { r: CompareRow; head: Head | ""; plain?: boolean }) {
  const d = deltaOf(r, head);
  const value = d == null ? <span className="text-ink-3">—</span>
    : <span className={`tabular-nums ${Math.abs(d) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>{d ? rupees(d) : "0"}</span>;
  if (plain || !r.mismatch_fields?.length) return value;
  return (
    <div>
      {value}
      <div className="mt-0.5 flex flex-wrap justify-end gap-0.5">
        {r.mismatch_fields.slice(0, 4).map((f) => (
          <span key={f} className="rounded bg-rose-50 px-1 text-[10px] text-rose-800 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/30">
            {humanize(f.replace(/_/g, " "))}
          </span>
        ))}
      </div>
    </div>
  );
}

const RULE_WORDS: Record<string, string> = {
  manual: "matched by hand", exact: "exact", normalised_number: "bill no. after cleaning", tolerance: "within the tolerance",
};

function StatusCell({ r }: { r: CompareRow }) {
  return (
    <div className="space-y-0.5">
      <Badge tone={statusTone(r.status, r.tone)}>{statusLabel(r.status)}</Badge>
      {r.match_rule && <div className="text-[11px] text-ink-3" title="How the bill and the supplier document were matched">{RULE_WORDS[r.match_rule] ?? humanize(r.match_rule)}</div>}
      {r.einvoice?.status && <div className="text-[11px] text-ink-3">e-invoice: {r.einvoice.status}</div>}
      {r.supplier_filing && (
        <div className="text-[11px] text-ink-3" title="The supplier's filing, as GSTR-2A has it">
          Supplier: GSTR-1 {r.supplier_filing.gstr1_filed ? `filed${r.supplier_filing.gstr1_filed_on ? ` ${date(r.supplier_filing.gstr1_filed_on)}` : ""}` : "not filed"} ·
          GSTR-3B {r.supplier_filing.gstr3b_filed ? "filed" : <span className="text-amber-700 dark:text-amber-400">not filed</span>}
          {r.supplier_filing.cancelled_on && <span className="text-rose-700 dark:text-rose-400"> · cancelled {date(r.supplier_filing.cancelled_on)}</span>}
        </div>
      )}
      {r.why && <div className="line-clamp-1 text-xs text-ink-2" title={humanize(r.why)}><CodedText text={r.why} /></div>}
    </div>
  );
}

/** Ours and the portal's IMS action side by side: an action saved here is never shown as if the portal had it. */
function ImsCell({ r, inline = false }: { r: CompareRow; inline?: boolean }) {
  if (!r.ims) return <span className="text-xs text-ink-3">{inline ? "" : "not in IMS"}</span>;
  const words = (v: string | null) => (!v || v === "No Action" ? "Not decided" : v);
  const ours = words(r.ims.action);
  const portal = words(r.ims.on_portal);
  const waiting = !!r.ims.pending_upload || ours !== portal;
  const suggestion = asDecision(r.suggested_ims);
  return (
    <div className={inline ? "flex flex-wrap items-center gap-1" : "space-y-0.5"}>
      <div className="flex flex-wrap items-center gap-1">
        <Badge tone={imsTone(r.ims.action)}>{ours}</Badge>
        <span className={`text-[11px] ${waiting ? "font-medium text-amber-700 dark:text-amber-400" : "text-ink-3"}`}
          title={waiting ? "Saved here; the portal does not have it yet: it gets there with the next IMS upload" : "The portal has the same"}>
          {waiting ? `portal: ${portal} · not uploaded` : "on the portal"}
        </span>
      </div>
      {r.autopilot_next ? (
        <div className="text-[11px] font-medium text-accent" title="An exact match: autopilot accepts it in IMS on its next run, so it is not listed to decide">autopilot accepts it next run</div>
      ) : suggestion && suggestion !== r.ims.action && (
        <div className="text-[11px] font-medium text-accent" title="The IMS action this document should have">suggested: {DECISION_VERB[suggestion]}</div>
      )}
    </div>
  );
}

/** The IMS state as the IMS column shows it, for its filter: ours, and whether the portal has it. */
function imsWords(r: CompareRow) {
  if (!r.ims) return "Not in IMS";
  const words = (v: string | null) => (!v || v === "No Action" ? "Not decided" : v);
  const ours = words(r.ims.action);
  return !!r.ims.pending_upload || ours !== words(r.ims.on_portal) ? `${ours} · not uploaded` : ours;
}

/** The ITC column's words, for its filter. */
function itcWords(r: CompareRow) {
  const e = r.erp;
  if (!e) return "—";
  if (e.claimed_in) return `Claimed ${periodLabel(e.claimed_in)}`;
  return e.itc_status ?? "—";
}

function ItcCell({ r }: { r: CompareRow }) {
  const e = r.erp;
  if (!e) return <span className="text-ink-3">—</span>;
  if (e.claimed_in) return <span className="text-emerald-700 dark:text-emerald-400">Claimed {periodLabel(e.claimed_in)}</span>;
  if (e.itc_status === "Deferred") return <span className="text-amber-700 dark:text-amber-400">Deferred</span>;
  return <span className="text-ink-2">{e.itc_status ?? "—"}</span>;
}

function RowMore({ r, tab, shell, canAct, onIms, set }: {
  r: CompareRow; tab: CompareKind; shell: GstShell; canAct: boolean; onIms: (ask: ImsAsk) => void; set: (values: Record<string, string | undefined>) => void;
}) {
  const own = r.gstin ?? shell.gstin;
  const ims = tab === "purchases" && !!r.ims && !!r.portal && canAct;
  return (
    <MoreMenu iconOnly label={`More for ${r.document}`} items={[
      r.erp && { key: "desk", label: <>{r.erp.doctype} {r.erp.name}</>, href: deskUrl(r.erp.doctype, r.erp.name) },
      tab === "purchases" && r.portal && { key: "ims", label: "Supplier document in IMS & matching", to: shell.link("/gst/ims", { gstin: own || undefined, view: "all", q: r.portal.name, period: undefined }) },
      tab === "sales" && r.portal?.period && { key: "gstr1", label: `GSTR-1 of ${periodLabel(r.portal.period)}`, to: shell.link("/gst/gstr1", { gstin: own || undefined, period: r.portal.period }) },
      ims && r.ims!.action !== "Accepted" && { key: "accept", label: "Accept in IMS", onSelect: () => onIms({ action: "Accepted", rows: [r] }) },
      ims && r.ims!.action !== "Pending" && r.ims!.pending_allowed !== false && { key: "pending", label: "Keep pending in IMS", onSelect: () => onIms({ action: "Pending", rows: [r] }) },
      ims && r.ims!.action !== "Rejected" && { key: "reject", label: "Reject in IMS…", danger: true, onSelect: () => onIms({ action: "Rejected", rows: [r] }) },
      r.party_gstin && { key: "party", label: `Only ${r.party ?? r.party_gstin}`, onSelect: () => set({ q: r.party_gstin! }) },
    ]} />
  );
}

/** Save IMS actions per GSTIN; say what was saved, that the portal has none of it until the next upload, and what was
 * refused with why. */
async function saveIms(shell: GstShell, list: { action: ImsDecision; rows: CompareRow[] }[]) {
  let done = 0;
  const refused: [string, string][] = [];
  for (const { action, rows } of list) {
    const groups = new Map<string, CompareRow[]>();
    for (const r of rows) {
      const g = r.gstin ?? shell.gstin;
      groups.set(g, [...(groups.get(g) ?? []), r]);
    }
    for (const [g, group] of groups) {
      if (!g) {
        for (const r of group) refused.push([r.document, "Pick a GSTIN first: IMS actions are saved per GSTIN."]);
        continue;
      }
      const result = await imsAction(g, group.map((r) => r.portal!.name), action);
      done += result.done?.length ?? 0;
      for (const [name, why] of Object.entries(result.refused ?? {})) refused.push([group.find((r) => r.portal?.name === name)?.document ?? name, why]);
    }
  }
  const saved = `${count(done)} saved here and not on the portal yet: they reach it with the next IMS upload.`;
  shell.notify(refused.length ? { tone: "bad", text: `${done ? `${saved} ` : ""}${count(refused.length)} refused. Each says why.`, details: refused }
    : { tone: "good", text: saved });
  shell.refresh();
}

function ImsDialog({ shell, ask, onClose }: { shell: GstShell; ask: ImsAsk; onClose: () => void }) {
  const r = ask.rows[0];
  return (
    <ConfirmDialog title={`${DECISION_VERB[ask.action]} in IMS`} confirm={DECISION_VERB[ask.action]} danger={ask.action === "Rejected"} onClose={onClose}
      run={() => saveIms(shell, [ask])}>
      <p>
        Mark <b>{r.document}</b>{r.party ? <> of {r.party}</> : null} as <b>{ask.action}</b> in IMS? It is saved here; the portal has it only after
        the next IMS upload, and the IMS column says which.
      </p>
      {ask.action === "Rejected" && <p className="mt-2 text-ink-2">Rejecting takes the credit away. A document whose bill is claimed is refused.</p>}
    </ConfirmDialog>
  );
}

/** `rows`: the documents listed and let through the column filters; `hidden`: those the column filters hide, left
 * out. */
function ApplyDialog({ shell, rows, hidden, onClose }: { shell: GstShell; rows: CompareRow[]; hidden: number; onClose: () => void }) {
  const groups = (["Accepted", "Pending", "Rejected"] as ImsDecision[])
    .map((action) => ({ action, rows: rows.filter((r) => r.suggested_ims === action) }))
    .filter((g) => g.rows.length);
  return (
    <ConfirmDialog title="Apply the suggested IMS action" confirm={`Apply to ${count(rows.length)}`} danger={groups.some((g) => g.action === "Rejected")}
      onClose={onClose} run={() => saveIms(shell, groups)}>
      <p>The {count(rows.length)} documents listed whose IMS action is not the suggested one:</p>
      <ul className="mt-2 space-y-1">
        {groups.map((g) => (
          <li key={g.action} className="flex items-center justify-between gap-3 rounded-md bg-sunken/60 px-3 py-1.5">
            <Badge tone={imsTone(g.action)}>{DECISION_VERB[g.action]}</Badge>
            <span className="tabular-nums">{count(g.rows.length)} · {rupees(g.rows.reduce((t, r) => t + (r.portal?.tax ?? 0), 0))}</span>
          </li>
        ))}
      </ul>
      {hidden > 0 && (
        <p className="mt-2 text-amber-700 dark:text-amber-400">
          {count(hidden)} more {hidden === 1 ? "document has" : "documents have"} a suggested action but {hidden === 1 ? "is" : "are"} hidden by the
          column filters: left out.
        </p>
      )}
      <p className="mt-2 text-ink-3">
        Each is checked first, as when done by hand. They are saved here; the portal has them only after the next IMS upload, and each row's
        IMS column shows ours against the portal's.
      </p>
    </ConfirmDialog>
  );
}

// Suppliers -------------------------------------------------------------------------------------------------------
const filedWord = (v: boolean | null | undefined) => (v === true ? "filed" : v === false ? "not filed" : "—");
const filed = (v: boolean | null | undefined) =>
  v === true ? <span className="text-emerald-700 dark:text-emerald-400">filed</span>
    : v === false ? <span className="text-rose-700 dark:text-rose-400">not filed</span> : <span className="text-ink-3">—</span>;

function Suppliers({ shell, boot, tab, data, view, set }: {
  shell: GstShell; boot: ReadyBoot; tab: CompareKind; data: Omit<CompareResult, "rows"> & { rows: CompareSupplierRow[] }; view: "gaps" | "all";
  set: (values: Record<string, string | undefined>) => void;
}) {
  const [follow, setFollow] = useState<CompareSupplierRow | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const printing = usePrinting();
  const all = data.rows;
  const purchases = tab === "purchases";
  const fields = useMemo((): FilterField<CompareSupplierRow>[] => [
    { key: "party", label: tab === "sales" ? "Customer" : "Supplier", kind: "text", value: (r) => r.party, text: (r) => r.party_gstin },
    { key: "erp", label: purchases ? "Books ITC" : "Books tax", kind: "amount", value: (r) => r.erp },
    { key: "portal", label: purchases ? "2B ITC" : "GSTR-1", kind: "amount", value: (r) => r.portal },
    { key: "gap", label: "Difference", kind: "amount", value: (r) => r.gap },
    { key: "missing_portal", label: purchases ? "Missing in 2B" : "Not in GSTR-1", kind: "count", value: (r) => r.missing_in_2b },
    { key: "missing_books", label: "Missing in books", kind: "count", value: (r) => r.missing_in_books },
    ...(purchases ? [
      { key: "ims", label: "Open IMS", kind: "count", value: (r) => r.ims_pending },
      { key: "filed", label: "GSTR-1 / 3B", kind: "pick", value: (r) => `${filedWord(r.gstr1_filed)} / ${filedWord(r.gstr3b_filed)}` },
    ] as FilterField<CompareSupplierRow>[] : []),
  ], [tab, purchases]);
  const table = useColumnFilters(all, fields, tab);
  const rows = table.shown;
  const onScreen = printing ? rows : rows.slice(0, limit);
  const totals = { erp: sumOf(rows, (r) => r.erp), portal: sumOf(rows, (r) => r.portal), gap: sumOf(rows, (r) => r.gap) };
  const excel = () => downloadExcel(`compare-${tab}-by-${word}`, [
    [purchases ? "Supplier" : "Customer", "GSTIN", "Documents", purchases ? "Books ITC" : "Books tax", purchases ? "2B ITC" : "GSTR-1", "Difference",
      purchases ? "Missing in 2B" : "Not in GSTR-1", "Missing in books", ...(purchases ? ["Open IMS", "GSTR-1", "GSTR-3B", "Last follow-up"] : [])],
    ...rows.map((r) => [r.party, r.party_gstin, r.documents, r.erp, r.portal, r.gap, r.missing_in_2b, r.missing_in_books,
      ...(purchases ? [r.ims_pending, filedWord(r.gstr1_filed), filedWord(r.gstr3b_filed), r.last_followup ?? null] : [])]),
  ]);
  // The follow-up is per own GSTIN: the one picked, or the only one.
  const own = shell.gstin || (boot.gstins.filter((g) => !g.isd).length === 1 ? boot.gstins.find((g) => !g.isd)!.gstin : "");
  const canFollow = !!boot.can_act && purchases;
  const notOut = data.counts.by_status?.["2b_not_out"] ?? 0;
  const word = tab === "sales" ? "customer" : "supplier";
  const open = (r: CompareSupplierRow) => set({ by: undefined, q: r.party_gstin || r.party || undefined });
  const fig = (r: CompareSupplierRow, field: "erp" | "portal", label: string) => {
    const d = drillOf(r.drill, field);
    return d ? <Figure drill={d} shown={r[field]} label={`${r.party ?? r.party_gstin}: ${label}`}>{rupees(r[field])}</Figure> : rupees(r[field]);
  };
  // A supplier with bills missing in GSTR-2B, or (while a GSTR-2B is not out) with books ITC the portal does not show:
  // the button stays, disabled with the server's reason.
  const followable = (r: CompareSupplierRow) => canFollow && !!r.party_gstin
    && (r.missing_in_2b > 0 || Number(r["2b_not_out"]) > 0 || (notOut > 0 && r.erp - r.portal >= 1));
  const whyNot = (r: CompareSupplierRow) =>
    !own ? { short: "Pick a GSTIN first", long: "The follow-up is per own GSTIN: pick one first." } : followRefusal(r, data.period);
  // One reason for every supplier (GSTR-2B not downloaded, no GSTIN picked): said once above, not on each row.
  const reasons = rows.filter(followable).map((r) => whyNot(r)?.long ?? "");
  const shared = reasons.length > 1 && reasons[0] && reasons.every((x) => x === reasons[0]) ? reasons[0] : null;
  const followButton = (r: CompareSupplierRow, extra = "") => {
    if (!followable(r)) return null;
    const why = whyNot(r);
    return (
      <div className={`flex flex-col items-start gap-0.5 ${extra}`}>
        <button type="button" className="btn h-7 whitespace-nowrap px-2 text-xs disabled:cursor-not-allowed disabled:opacity-50" disabled={!!why}
          title={why ? why.long : `Email ${r.party ?? r.party_gstin} its bills missing in GSTR-2B`}
          onClick={(e) => { e.stopPropagation(); setFollow(r); }}>
          Email missing list
        </button>
        {why && !shared && <span className="max-w-[12rem] text-[11px] leading-tight text-ink-3" title={why.long}>{why.short}</span>}
      </div>
    );
  };
  return (
    <>
      <Listed shown={all.length} matched={data.counts.matched} view={view} truncated={data.truncated} noun={[word, `${word}s`]} set={set}>
        <FilterMenu table={table} className="md:hidden" />
        <ExportMenu name={`compare-${tab}-by-${word}`} disabled={!all.length} excel={excel} json={() => rows} filters={table.chips.map((c) => c.label)} />
      </Listed>
      <FilterChips table={table} shown={rows.length} total={all.length} />
      {shared && (
        <p className="text-sm text-amber-700 dark:text-amber-400">Email missing list is off for every {word} here: {humanize(shared)}</p>
      )}
      {purchases && notOut > 0 && (
        <p className="text-sm text-ink-2">
          <span className="tabular-nums">{count(notOut)}</span> {notOut === 1 ? "bill waits" : "bills wait"} for a GSTR-2B that is not out yet: not
          missing, and no follow-up goes for {notOut === 1 ? "it" : "them"} until the GSTR-2B is out and downloaded.
        </p>
      )}
      {!all.length && <Message>{view === "gaps" ? `Every ${word}'s documents match.` : `No ${word} matches these filters.`}</Message>}
      {all.length > 0 && !rows.length && (
        <Message>No {word} matches the column filters. <button type="button" className="underline hover:text-ink" onClick={table.clearAll}>Clear them</button></Message>
      )}
      {rows.length > 0 && (
        <section className="card overflow-hidden">
          <div className="hidden overflow-x-auto md:block">
            <table className={`w-full text-sm ${purchases ? "min-w-[1120px]" : "min-w-[760px]"}`}>
              <thead className="bg-sunken/60 text-left">
                <tr className="caps">
                  <th className="px-4 py-2.5 font-semibold"><FilterHead table={table} field="party">{word}</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="erp">{purchases ? "Books ITC" : "Books tax"}</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="portal">{purchases ? "2B ITC" : "GSTR-1"}</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="gap">Difference</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="missing_portal">{purchases ? "Missing in 2B" : "Not in GSTR-1"}</FilterHead></th>
                  <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="missing_books">Missing in books</FilterHead></th>
                  {purchases && <th className="px-3 py-2.5 text-right font-semibold"><FilterHead table={table} field="ims">Open IMS</FilterHead></th>}
                  {purchases && <th className="px-3 py-2.5 font-semibold"><FilterHead table={table} field="filed">GSTR-1 / 3B</FilterHead></th>}
                  {purchases && <th className="px-3 py-2.5 font-semibold">Last follow-up</th>}
                  {canFollow && <th className="px-3 py-2.5 print:hidden"><span className="sr-only">Action</span></th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {onScreen.map((r) => (
                  <tr key={r.key} className="cursor-pointer hover:bg-sunken/40" onClick={() => open(r)} title={`Every document of ${r.party ?? r.party_gstin}`}>
                    <td className="max-w-[18rem] px-4 py-2.5">
                      <div className="truncate font-medium">{r.party ?? "—"}</div>
                      <div className="text-[11px] tabular-nums text-ink-3">{r.party_gstin} · {count(r.documents)} {r.documents === 1 ? "document" : "documents"}</div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(r, "erp", "books")}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{fig(r, "portal", purchases ? "GSTR-2B" : "GSTR-1")}</td>
                    <td className={`whitespace-nowrap px-3 py-2.5 text-right tabular-nums ${Math.abs(r.gap) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>{rupees(r.gap)}</td>
                    <td className={`px-3 py-2.5 text-right tabular-nums ${r.missing_in_2b ? "font-medium text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>{count(r.missing_in_2b)}</td>
                    <td className={`px-3 py-2.5 text-right tabular-nums ${r.missing_in_books ? "font-medium text-amber-700 dark:text-amber-400" : "text-ink-3"}`}>{count(r.missing_in_books)}</td>
                    {purchases && <td className={`px-3 py-2.5 text-right tabular-nums ${r.ims_pending ? "" : "text-ink-3"}`}>{count(r.ims_pending)}</td>}
                    {purchases && <td className="whitespace-nowrap px-3 py-2.5 text-xs">{filed(r.gstr1_filed)} / {filed(r.gstr3b_filed)}</td>}
                    {purchases && <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink-3">{r.last_followup ? clock(r.last_followup) : "never"}</td>}
                    {canFollow && <td className="px-3 py-2 print:hidden">{followButton(r)}</td>}
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                <tr className="tabular-nums">
                  <td className="px-4 py-2.5">Total of {count(rows.length)} shown</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(totals.erp)}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(totals.portal)}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(totals.gap)}</td>
                  <td className="px-3 py-2.5 text-right">{count(sumOf(rows, (r) => r.missing_in_2b))}</td>
                  <td className="px-3 py-2.5 text-right">{count(sumOf(rows, (r) => r.missing_in_books))}</td>
                  {purchases && <td className="px-3 py-2.5 text-right">{count(sumOf(rows, (r) => r.ims_pending))}</td>}
                  {purchases && <td colSpan={2} />}
                  {canFollow && <td className="print:hidden" />}
                </tr>
              </tfoot>
            </table>
          </div>
          <ul className="divide-y divide-line md:hidden">
            {onScreen.map((r) => (
              <li key={r.key} className="px-4 py-3" onClick={() => open(r)}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-medium">{r.party ?? "—"}</div>
                    <div className="text-[11px] tabular-nums text-ink-3">{r.party_gstin}</div>
                  </div>
                  <span className={`shrink-0 text-sm tabular-nums ${Math.abs(r.gap) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>{rupees(r.gap)}</span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 text-xs tabular-nums text-ink-2">
                  <span>Books {rupees(r.erp)}</span><span>{purchases ? "2B" : "GSTR-1"} {rupees(r.portal)}</span>
                  {r.missing_in_2b > 0 && <span className="text-rose-700 dark:text-rose-400">{count(r.missing_in_2b)} missing in 2B</span>}
                  {r.missing_in_books > 0 && <span className="text-amber-700 dark:text-amber-400">{count(r.missing_in_books)} missing in books</span>}
                </div>
                {followButton(r, "mt-2")}
              </li>
            ))}
          </ul>
          <TotalsLine n={rows.length} className="md:hidden" items={[["Books", totals.erp], [purchases ? "2B" : "GSTR-1", totals.portal], ["Difference", totals.gap]]} />
          {rows.length > limit && !printing && (
            <button type="button" className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken print:hidden" onClick={() => setLimit(limit + PAGE)}>
              Show {count(Math.min(PAGE, rows.length - limit))} more
            </button>
          )}
        </section>
      )}
      {follow && own && data.period && <FollowUpDialog shell={shell} own={own} period={data.period} row={follow} onClose={() => setFollow(null)} />}
    </>
  );
}

const DAY_MS = 86_400_000;
const when = (iso: string) => new Date(iso.replace(" ", "T")).getTime();

/** Why the supplier's follow-up cannot go now: the server's reason when it gives one; else GSTR-2B not out yet (only
 * not-out bills), or one sent in the last 24 hours. Null when it can go. */
function followRefusal(r: CompareSupplierRow, period: string | undefined): { short: string; long: string } | null {
  if ("followup_why" in r) {
    if (!r.followup_why) return null;
    const text = humanize(r.followup_why);
    return { short: text.length > 60 ? `${text.slice(0, 57).trimEnd()}…` : text, long: text };
  }
  if (r.missing_in_2b <= 0 && Number(r["2b_not_out"]) > 0) {
    return { short: "GSTR-2B not out yet", long: `GSTR-2B ${period ? periodLabel(period) : "of the period"} is not out yet: no bill is missing in it until it is.` };
  }
  const last = r.last_followup ? when(r.last_followup) : NaN;
  if (!Number.isNaN(last) && Date.now() - last < DAY_MS) {
    const next = clock(last + DAY_MS);
    return { short: `Sent ${clock(r.last_followup!)}; again after ${next}`, long: `A follow-up went to this supplier at ${clock(r.last_followup!)}: one a day per supplier and period. The next can go after ${next}.` };
  }
  return null;
}

/** The follow-up's confirm: who it goes to and the very bills it lists, before anything is sent. */
function FollowUpDialog({ shell, own, period, row, onClose }: { shell: GstShell; own: string; period: string; row: CompareSupplierRow; onClose: () => void }) {
  const loaded = useGstLoad(() => getCompare("purchases", own, period, "all", { supplier: row.party_gstin!, status: "missing_in_2b" }),
    `${own}|${period}|${row.party_gstin}|${shell.version}`, { track: false });
  const bills = (loaded.data?.rows ?? []).filter((r) => r.status === "missing_in_2b" && (!r.party_gstin || r.party_gstin === row.party_gstin));
  const known = "followup_to" in row;
  const to = row.followup_to ?? null;
  const party = row.party ?? row.party_gstin;
  const blocked = known && !to;
  return (
    <ConfirmDialog title={`Email ${party}`} confirm={bills.length ? `Send ${count(bills.length)} ${bills.length === 1 ? "bill" : "bills"}` : "Send the email"} onClose={onClose}
      disabled={!loaded.data || !bills.length || blocked}
      run={async () => {
        const result = await supplierFollowup(own, row.party_gstin!, period);
        shell.notify({ tone: "good", text: result?.message || `${count(result?.documents ?? bills.length)} ${(result?.documents ?? bills.length) === 1 ? "bill" : "bills"} sent to ${result?.sent_to ?? to ?? party}.` });
        shell.refresh();
      }}>
      <dl className="grid grid-cols-[auto,1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-ink-3">To</dt>
        <dd className="min-w-0 font-medium [overflow-wrap:anywhere]">
          {to ?? (blocked ? <span className="text-rose-700 dark:text-rose-400">no email on the supplier or its primary contact: add one first</span>
            : <span className="font-normal text-ink-2 [overflow-wrap:normal]">the email on the supplier's record, else its primary contact's (this server does not say which before sending)</span>)}
        </dd>
        <dt className="text-ink-3">Supplier</dt>
        <dd className="min-w-0">{party} <span className="tabular-nums text-ink-3">{row.party_gstin}</span></dd>
        <dt className="text-ink-3">About</dt>
        <dd>Bills to <span className="tabular-nums">{own}</span> not in GSTR-2B {periodLabel(period)}, asking it to report them in its GSTR-1</dd>
      </dl>
      <div className="mt-3">
        {loaded.error && <p className="text-rose-700 dark:text-rose-400">The bills could not be listed: {loaded.error}</p>}
        {!loaded.error && !loaded.data && <p className="text-ink-3">Finding the bills…</p>}
        {loaded.data && !bills.length && <p className="text-amber-700 dark:text-amber-400">No bill of this supplier is missing in GSTR-2B {periodLabel(period)} now.</p>}
        {bills.length > 0 && (
          <div className="max-h-60 overflow-auto rounded-lg border border-line">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-sunken text-left">
                <tr className="caps"><th className="px-2 py-1.5 font-semibold">Invoice</th><th className="px-2 py-1.5 font-semibold">Date</th>
                  <th className="px-2 py-1.5 text-right font-semibold">Taxable</th><th className="px-2 py-1.5 text-right font-semibold">Tax</th></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {bills.map((b) => (
                  <tr key={b.key}>
                    <td className="px-2 py-1.5 font-medium">{b.document || b.erp?.bill_no}</td>
                    <td className="whitespace-nowrap px-2 py-1.5 tabular-nums">{b.date ? date(b.date) : "—"}</td>
                    <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{rupees(b.erp?.taxable ?? null)}</td>
                    <td className="whitespace-nowrap px-2 py-1.5 text-right tabular-nums">{rupees(b.erp?.tax ?? null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <p className="mt-2 text-ink-3">One a day per supplier and period. The email is logged; the last follow-up shows on the supplier's row.</p>
      {row.last_followup && <p className="mt-1 text-ink-3">Last sent {clock(row.last_followup)}.</p>}
    </ConfirmDialog>
  );
}

// Reversals -------------------------------------------------------------------------------------------------------
/** "Rule 37A" → "37A"; "Rule 43" → "43"; "17(5)" → "17(5)". */
const ruleOf = (rule: string | null | undefined) => (rule ?? "").replace(/^Rules?\s*/i, "").trim();
const PERMANENT = new Set(["42", "43", "17(5)"]);
const typeOf = (r: CompareRow) => r.type ?? (PERMANENT.has(ruleOf(r.rule)) ? "permanent" : "temporary");
const daysSince = (d: string | null | undefined) => {
  if (!d) return null;
  const t = new Date(`${d.slice(0, 10)}T00:00:00`).getTime();
  return Number.isNaN(t) ? null : Math.floor((Date.now() - t) / 86_400_000);
};
const tax = (r: CompareRow) => r.erp?.tax ?? 0;
const dueNow = (r: CompareRow) => r.due_now ?? (r.status === "due" || r.status === "draft" ? tax(r) : 0);
const reversedSoFar = (r: CompareRow) => r.reversed ?? (["booked", "reclaim_due", "reclaimed"].includes(r.status) ? tax(r) : 0);
const reclaimable = (r: CompareRow) => r.reclaimable ?? (r.status === "reclaim_due" ? tax(r) : 0);

function ReversalRows({ shell, result, rule, view, set }: {
  shell: GstShell; result: CompareResult; rule: string; view: "gaps" | "all"; set: (values: Record<string, string | undefined>) => void;
}) {
  const navigate = useNavigate();
  const [limit, setLimit] = useState(PAGE);
  const printing = usePrinting();
  const all = useMemo(() => (rule ? result.rows.filter((r) => ruleOf(r.rule) === rule) : result.rows), [result.rows, rule]);
  const fields = useMemo((): FilterField<CompareRow>[] => [
    { key: "document", label: "Rule · document", kind: "text", value: (r) => r.document,
      text: (r) => [ruleOf(r.rule), r.party, r.journal_entry, r.period_due ? periodLabel(r.period_due) : null].filter(Boolean).join(" ") },
    { key: "due", label: "Due this GSTR-3B", kind: "amount", value: dueNow },
    { key: "reversed", label: "Reversed to date", kind: "amount", value: reversedSoFar },
    { key: "reclaimable", label: "Reclaimable", kind: "amount", value: reclaimable },
    { key: "state", label: "State", kind: "pick", value: (r) => r.status, text: (r) => statusLabel(r.status) },
  ], []);
  const table = useColumnFilters(all, fields);
  const rows = table.shown;
  const excel = () => downloadExcel("compare-reversals", [
    ["Rule", "Document", "Party", "GSTR-3B", "Table", "Journal entry", "Due this GSTR-3B", "Reversed to date", "Reclaimable", "State"],
    ...rows.map((r) => [ruleOf(r.rule), r.document, r.party, r.period_due ? periodLabel(r.period_due) : null, r.table ?? null, r.journal_entry ?? null,
      dueNow(r), reversedSoFar(r), reclaimable(r), statusLabel(r.status)]),
  ]);
  const groups: [string, string, CompareRow[]][] = [
    ["Temporary", "Rule 37 (unpaid after 180 days) and Rule 37A (supplier has not filed): reversed in 4(B)(2), reclaimed later", rows.filter((r) => typeOf(r) === "temporary")],
    ["Permanent", "Rules 42 / 43 (common credit) and 17(5) (blocked credit): reversed for good in 4(B)(1)", rows.filter((r) => typeOf(r) === "permanent")],
  ];
  const open = (r: CompareRow) => {
    if (r.erp && isBill(r.erp.doctype)) shell.openBill({ doctype: r.erp.doctype, name: r.erp.name });
    else navigate(shell.link("/gst/reversals", { gstin: r.gstin ?? undefined, rule: ruleOf(r.rule) === "43" ? "42" : ruleOf(r.rule), tab: "all" }));
  };
  return (
    <>
      <Listed shown={all.length} matched={result.counts.matched} view={view} truncated={result.truncated} noun={["reversal", "reversals"]} set={set}>
        <FilterMenu table={table} className="md:hidden" />
        <ExportMenu name="compare-reversals" disabled={!all.length} excel={excel} json={() => rows} filters={table.chips.map((c) => c.label)} />
      </Listed>
      <FilterChips table={table} shown={rows.length} total={all.length} />
      {!all.length && <Message>{view === "gaps" ? "No reversal is due or waiting." : "No reversal matches these filters."}</Message>}
      {all.length > 0 && !rows.length && (
        <Message>No reversal matches the column filters. <button type="button" className="underline hover:text-ink" onClick={table.clearAll}>Clear them</button></Message>
      )}
      {groups.filter(([, , group]) => group.length).map(([title, caption, group]) => {
        const list = printing ? group : group.slice(0, limit);
        return (
        <section key={title} className="card overflow-hidden" aria-label={title}>
          <div className="border-b border-line px-4 py-2.5">
            <h2 className="font-semibold tracking-tight">{title} <span className="text-sm font-normal tabular-nums text-ink-3">{count(group.length)}</span></h2>
            <p className="text-xs text-ink-3">{caption}</p>
          </div>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[880px] text-sm">
              <thead className="bg-sunken/60 text-left">
                <tr className="caps">
                  <th className="px-4 py-2 font-semibold"><FilterHead table={table} field="document">Rule · document</FilterHead></th>
                  <th className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field="due">Due this GSTR-3B</FilterHead></th>
                  <th className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field="reversed">Reversed to date</FilterHead></th>
                  <th className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field="reclaimable">Reclaimable</FilterHead></th>
                  <th className="px-3 py-2 font-semibold"><FilterHead table={table} field="state">State</FilterHead></th>
                  <th className="w-10 px-2 py-2 print:hidden"><span className="sr-only">More</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.map((r) => (
                  <tr key={r.key} className="cursor-pointer align-top hover:bg-sunken/40" onClick={() => open(r)}>
                    <td className="px-4 py-2.5"><RevDoc r={r} /></td>
                    <Amount value={dueNow(r)} warn={r.status === "warning" ? tax(r) : 0} />
                    <Amount value={reversedSoFar(r)} />
                    <Amount value={reclaimable(r)} />
                    <td className="px-3 py-2.5"><Badge tone={statusTone(r.status, r.tone)} title={r.why ? humanize(r.why) : undefined}>{statusLabel(r.status)}</Badge></td>
                    <td className="px-2 py-2 print:hidden" onClick={(e) => e.stopPropagation()}><RevMore r={r} shell={shell} /></td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
                <tr className="tabular-nums">
                  <td className="px-4 py-2.5">Total of {count(group.length)} shown</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(sumOf(group, dueNow))}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(sumOf(group, reversedSoFar))}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right">{rupees(sumOf(group, reclaimable))}</td>
                  <td colSpan={2} />
                </tr>
              </tfoot>
            </table>
          </div>
          <ul className="divide-y divide-line md:hidden">
            {list.map((r) => (
              <li key={r.key} className="flex items-start gap-2 px-4 py-3" onClick={() => open(r)}>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex items-start justify-between gap-2">
                    <RevDoc r={r} />
                    <Badge tone={statusTone(r.status, r.tone)}>{statusLabel(r.status)}</Badge>
                  </div>
                  <div className="flex flex-wrap gap-x-3 text-xs tabular-nums">
                    <span><span className="text-ink-3">Due </span>{rupees(dueNow(r) || (r.status === "warning" ? tax(r) : 0))}</span>
                    <span><span className="text-ink-3">Reversed </span>{rupees(reversedSoFar(r))}</span>
                    <span><span className="text-ink-3">Reclaimable </span>{rupees(reclaimable(r))}</span>
                  </div>
                </div>
                <div onClick={(e) => e.stopPropagation()}><RevMore r={r} shell={shell} /></div>
              </li>
            ))}
          </ul>
          <TotalsLine n={group.length} className="md:hidden"
            items={[["Due", sumOf(group, dueNow)], ["Reversed", sumOf(group, reversedSoFar)], ["Reclaimable", sumOf(group, reclaimable)]]} />
          {group.length > limit && !printing && (
            <button type="button" className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken print:hidden" onClick={() => setLimit(limit + PAGE)}>
              Show {count(Math.min(PAGE, group.length - limit))} more of {count(group.length - limit)}
            </button>
          )}
        </section>
        );
      })}
    </>
  );
}

function Amount({ value, warn = 0 }: { value: number; warn?: number }) {
  return (
    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">
      {value ? rupees(value) : warn ? <span className="text-amber-700 dark:text-amber-400" title="Not due yet: day 180 is near">{rupees(warn)} soon</span>
        : <span className="text-ink-3">—</span>}
    </td>
  );
}

function RevDoc({ r }: { r: CompareRow }) {
  const rule = ruleOf(r.rule);
  const age = rule === "37" ? daysSince(r.date) : null;
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="rounded bg-sunken px-1.5 py-0.5 text-[11px] font-semibold text-ink-2">{rule === "17(5)" ? "17(5)" : `Rule ${rule}`}</span>
        <span className="font-medium">{r.document}</span>
        {age != null && age >= 150 && (
          <span className={`text-[11px] font-medium tabular-nums ${age >= 180 ? "text-rose-700 dark:text-rose-400" : "text-amber-700 dark:text-amber-400"}`}
            title={age >= 180 ? "180 days or more since the invoice date, still unpaid: due" : `Unpaid, 150 to 179 days: warning; day 180 is ${r.day_180 ?? "near"}`}>
            {count(age)} days
          </span>
        )}
      </div>
      {r.party && <div className="truncate text-xs text-ink-2">{r.party}</div>}
      <div className="text-[11px] text-ink-3">
        {r.period_due ? `GSTR-3B ${periodLabel(r.period_due)}` : ""}{r.table ? ` · ${r.table}` : ""}{r.journal_entry ? ` · ${r.journal_entry}` : ""}
      </div>
    </div>
  );
}

function RevMore({ r, shell }: { r: CompareRow; shell: GstShell }) {
  const rule = ruleOf(r.rule);
  return (
    <MoreMenu iconOnly label="More" items={[
      r.erp?.name && { key: "doc", label: <>{r.erp.doctype} {r.erp.name}</>, href: deskUrl(r.erp.doctype, r.erp.name) },
      r.journal_entry && { key: "je", label: <>Journal entry {r.journal_entry}</>, href: deskUrl("Journal Entry", r.journal_entry) },
      { key: "page", label: "Book or reclaim in Reversals", to: shell.link("/gst/reversals", { gstin: r.gstin ?? undefined, rule: rule === "43" ? "42" : rule, tab: "all" }) },
    ]} />
  );
}
