// Issues: what is wrong, by area (ITC claims, sales, missing data; more areas come later) and by rule, each area in
// two blocks: current (open) periods and earlier (filed) periods. Explained items stay listed, marked, and never
// turn green. Gap totals are gross: a plus month and a minus month are both shown, never netted to nothing.
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, downloadExcel, getRedList, reopenReview, type Heads, type MissingItem, type RedItem, type RedSummary, type SalesIssue,
} from "../../gst/api";
import { ConfirmDialog, ExplainDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { FilterMenu, useColumnFilters, type FilterField } from "../../gst/ColumnFilters";
import { ExportMenu, usePrinting } from "../../gst/Export";
import {
  AREAS, AREA_LABEL, HEAD_LABEL, HELP, addHeads, amount, byPeriod, codeOrder, codeTitle, count, deskUrl, humanize, isBill, isPeriod, ownPage,
  periodKey, periodLabel, rupees, taxOf, zeroHeads,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodeTag, CodedText, PullsOff } from "../../gst/hints";
import { Badge, PageHead } from "../../gst/ui";

type Show = "" | "current" | "earlier" | "amber" | "explained";
/** The chips count every item they hold, amber and explained included; the Overview's red tiles count unexplained red
 * only. The labels and tooltips say so. */
const SHOWS: [Show, string, string][] = [
  ["", "All, no missing data", "Every issue of the area: red, amber and explained; missing data is not counted here"],
  ["current", "Open periods · all items", "Every item of open periods, amber and explained included (the Overview's “Red · open periods” counts unexplained red only)"],
  ["earlier", "Filed periods · all items", "Every item of filed periods, amber and explained included (the Overview's “Red · filed periods” counts unexplained red only)"],
  ["amber", "Amber", "Amber items not explained"],
  ["explained", "Explained", "Items explained: still listed, never cleared"],
];
/** Where an IMS rule's item is worked on: the IMS & matching page's view. */
const IMS_VIEW: Record<string, string> = { R1: "decide", R2: "decide", R5: "all", R6: "unmatched", R7: "upload", R8: "decide", R11: "all", B2: "decide" };
const PERIOD_RULES = new Set(["R13", "R14"]);
/** A tie-out gap is explained (and reopened) on its period, which locks it: not here. */
const EXPLAINED_ON_PERIOD = "R13";
const PER_GROUP = 10;
/** Rules whose amounts are not tax: interest and late fee short paid, by head. */
const NOT_TAX = new Set(["L3", "L4"]);
/** An issue carries tax when its rule's amounts are tax and it names some (GSTR-9C's turnover gap carries none). */
const carriesTax = (i: RedItem) =>
  i.amount_known !== false && !NOT_TAX.has(i.code) && HEADS.some((h) => Math.abs(i.amounts[h] ?? 0) >= 0.005);

/** The tax of the issues shown, each document's tax per head counted once: a bill named by two rules (claimed and in no
 * GSTR-2B, and the claim differs from GSTR-2B) is one bill's tax, not two. Per document and head the largest amount of
 * its issues is taken (the tax at stake), plus and minus both counted (gross), as the groups do; net beside it. */
function taxShown(items: RedItem[]) {
  const best = new Map<string, number>();
  let without = 0;
  for (const i of items) {
    if (!carriesTax(i)) {
      without += 1;
      continue;
    }
    // The document: the bill when there is one (as the item shows it), else what the issue names (a record and its
    // table or line), else the rule's own period of the GSTIN.
    const bill = i.bill ?? (isBill(i.reference_doctype) ? i.reference_name : null);
    const doc = bill ? `bill|${bill}`
      : i.reference_name || i.document ? `ref|${i.reference_doctype ?? ""}|${i.reference_name ?? ""}|${i.document ?? ""}`
        : `own|${i.code}|${i.gstin}|${i.period ?? ""}`;
    for (const h of HEADS) {
      const v = i.amounts[h] ?? 0;
      if (Math.abs(v) < 0.005) continue;
      const key = `${doc}|${h}`;
      const had = best.get(key);
      if (had === undefined || Math.abs(v) > Math.abs(had)) best.set(key, v);
    }
  }
  let gross = 0;
  let net = 0;
  for (const v of best.values()) {
    gross += Math.abs(v);
    net += v;
  }
  return { gross: Math.round(gross * 100) / 100, net: Math.round(net * 100) / 100, withTax: items.length - without, without };
}

type Dialog = { kind: "explain"; item: RedItem } | { kind: "reopen"; item: RedItem };

const areaOf = (item: { code: string; area?: string }) => item.area ?? (item.code.startsWith("D") ? "data" : "itc");

export default function Issues() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const show = (SHOWS.map((s) => s[0]) as string[]).includes(params.get("show") ?? "") ? (params.get("show") as Show) : "";
  const area = AREAS.some(([a]) => a === params.get("area")) ? params.get("area")! : "";
  // The server's links (such as the verdict's) name the rule `code`; Needs you's law checks name several, `codes`.
  const rule = params.get("rule") ?? params.get("code") ?? "";
  const codesParam = params.get("codes") ?? "";
  const codes = useMemo(() => codesParam.split(",").map((c) => c.trim()).filter(Boolean), [codesParam]);
  // `upto`: the periods up to a month (Needs you's scope, open up to the period); an item with no period stays.
  const upto = isPeriod(params.get("upto")) ? params.get("upto")! : "";
  // The search stays in the address with the other filters.
  const search = params.get("q") ?? "";
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const loaded = useGstLoad(() => whenBoot(shell, () => getRedList(gstin)), `${gstin}|${shell.version}|${!!boot}`);

  const set = (key: string, value: string) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (value) n.set(key, value);
      else n.delete(key);
      return n;
    }, { replace: true });

  // One list from the server: missing data (area "data") is shown in its own block, everything else by area.
  const items = useMemo(() => (loaded.data?.items ?? []).filter((i) => areaOf(i) !== "data"), [loaded.data]);
  const dataItems = useMemo(() => (loaded.data?.items ?? []).filter((i) => areaOf(i) === "data"), [loaded.data]);
  const text = search.trim().toLowerCase();
  const scoped = (i: { code: string; period?: string | null }) =>
    (!codes.length || codes.includes(i.code)) && (!upto || !isPeriod(i.period) || periodKey(i.period) <= periodKey(upto));
  const listed = useMemo(() => items.filter((i) => {
    if (rule && i.code !== rule) return false;
    if (!scoped(i)) return false;
    if (show === "current" && i.section !== "current") return false;
    if (show === "earlier" && i.section !== "earlier") return false;
    if (show === "amber" && (i.severity !== "amber" || i.explained)) return false;
    if (show === "explained" && !i.explained) return false;
    if (!text) return true;
    return [i.code, codeTitle(i.code), i.reference_name, i.bill, i.document, i.gstin, humanize(i.message), periodLabel(i.period)]
      .some((v) => v?.toLowerCase().includes(text));
  }), [items, show, rule, text, codes, upto]);
  // The list's columns, filtered like a table's: rule, state, period, GSTIN, document and tax.
  const places = shell.boot?.gstins;
  const fields = useMemo((): FilterField<RedItem>[] => [
    { key: "rule", label: "Rule", kind: "pick", value: (i) => i.code, text: (i) => `${i.code} · ${codeTitle(i.code) || "rule"}` },
    { key: "state", label: "State", kind: "pick", value: (i) => (i.explained ? "Explained" : i.severity === "red" ? "Red" : "Amber") },
    { key: "period", label: "Period", kind: "pick", value: (i) => i.period, text: (i) => (i.period ? periodLabel(i.period) : "") },
    { key: "gstin", label: "GSTIN", kind: "pick", value: (i) => i.gstin, text: (i) => places?.find((g) => g.gstin === i.gstin)?.state ?? i.gstin },
    { key: "document", label: "Document", kind: "text", value: (i) => i.reference_name, text: (i) => [i.bill, i.document, humanize(i.message)].filter(Boolean).join(" ") },
    // Interest, late fee and an issue with no amount are no tax: they never match a tax filter.
    { key: "tax", label: "Tax", kind: "amount", value: (i) => (carriesTax(i) ? taxOf(i.amounts) : null) },
  ], [places]);
  const table = useColumnFilters(listed, fields);
  const shown = table.shown;
  const shownData = useMemo(() => dataItems.filter((i) => {
    if (rule && i.code !== rule) return false;
    if (!scoped(i)) return false;
    if (!text) return true;
    return [i.code, codeTitle(i.code), i.gstin, humanize(i.message), periodLabel(i.period)].some((v) => v?.toLowerCase().includes(text));
  }), [dataItems, rule, text, codes, upto]);

  const inArea = area && area !== "data" ? shown.filter((i) => areaOf(i) === area) : shown;
  const shownTax = taxShown(inArea);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const open = (section: "current" | "earlier") => items.filter((i) => i.section === section && !i.explained && i.severity === "red").length;
  // The chips under the areas count the chosen area's issues: the ones the list below can show.
  const areaItems = area && area !== "data" ? items.filter((i) => areaOf(i) === area) : items;
  const tally: Record<Show, number> = {
    "": areaItems.length,
    current: areaItems.filter((i) => i.section === "current").length,
    earlier: areaItems.filter((i) => i.section === "earlier").length,
    amber: areaItems.filter((i) => i.severity === "amber" && !i.explained).length,
    explained: areaItems.filter((i) => i.explained).length,
  };
  const areaCount: Record<string, number | undefined> = {
    "": loaded.data ? items.length + dataItems.length : undefined,
    data: loaded.data ? dataItems.length : undefined,
  };
  for (const [a] of AREAS) if (a !== "data") areaCount[a] = loaded.data ? items.filter((i) => areaOf(i) === a).length : undefined;
  // Areas other than missing data come from the issue list; an area the server adds later shows under its code.
  const listAreas = [...new Set([...AREAS.map(([a]) => a).filter((a) => a !== "data"), ...items.map(areaOf)])];
  const showItc = area !== "data";
  const showData = area === "" || area === "data";
  // The server's per-rule totals hold for the whole list; once filtered, the rows on screen are summed instead.
  const summary = !text && !show && !rule && !codes.length && !upto && !table.active ? loaded.data?.summary : undefined;
  const chip = (active: boolean) =>
    `rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${active ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`;

  return (
    <div className="space-y-5">
      <PageHead title="Issues" every caption={<>Every period from {periodLabel(boot.start_period)} · {count(open("current"))} red in open periods, {count(open("earlier"))} in filed periods, {count(dataItems.length)} missing data</>}
        shown={loaded.data && (area || show || rule || text || codes.length || upto || table.active) ? [(showItc ? inArea.length : 0) + (showData ? shownData.length : 0), items.length + dataItems.length] : null}
        filters={[
          !!area && { key: "area", label: <>Area: {AREA_LABEL[area] ?? area}</>, params: ["area"], title: "Every area" },
          !!show && { key: "show", label: SHOWS.find(([v]) => v === show)?.[1] ?? show, params: ["show"], title: "Every issue of the area" },
          !!rule && { key: "rule", label: <>{rule} · {codeTitle(rule) || "rule"}</>, params: ["rule", "code"], title: "Every rule" },
          codes.length > 0 && { key: "codes", label: <>Rules: {codes.join(", ")}</>, params: ["codes"], title: "Every rule" },
          !!upto && { key: "upto", label: <>Periods up to {periodLabel(upto)}</>, params: ["upto"], title: "Every period" },
          !!text && { key: "q", label: <>Search: {search.trim()}</>, params: ["q"], title: "No search" },
          ...table.chips.map((c) => ({ key: `col-${c.key}`, label: c.label, title: c.title, onClear: c.onClear })),
        ]}>
      </PageHead>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Area">
          <span className="caps mr-1">Area</span>
          {[["", "All areas + missing data"] as [string, string], ...AREAS].map(([value, label]) => (
            <button key={value} aria-pressed={area === value} onClick={() => set("area", value)} className={chip(area === value)}
              title={value ? undefined : "Every issue of every area, and the missing-data items"}>
              {label} <span className="tabular-nums opacity-70">{areaCount[value] === undefined ? "" : count(areaCount[value]!)}</span>
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {showItc && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="ITC claims">
              {SHOWS.map(([value, label, title]) => (
                <button key={value} aria-pressed={show === value} onClick={() => set("show", value)} className={chip(show === value)} title={title}>
                  {label} <span className="tabular-nums opacity-70">{loaded.data ? count(tally[value]) : ""}</span>
                </button>
              ))}
            </div>
          )}
          <div className="relative min-w-0 flex-1 basis-full sm:max-w-xs sm:basis-auto">
            <Icon name="search" className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-3" />
            <input className="field w-full pl-8" placeholder="Rule, bill, document, period" value={search} onChange={(e) => set("q", e.target.value)} aria-label="Search" />
          </div>
          {showItc && <FilterMenu table={table} />}
          <span className="ml-auto">
            <ExportMenu name="gst-issues" disabled={!(showItc && inArea.length) && !(showData && shownData.length)}
              excel={() => download(showItc ? inArea : [], showData ? shownData : [])}
              json={() => ({ issues: showItc ? inArea : [], missing_data: showData ? shownData : [] })}
              filters={[area && `Area: ${AREA_LABEL[area] ?? area}`, show, rule && `Rule ${rule}`, codes.length ? `Rules: ${codes.join(", ")}` : "",
                upto && `Periods up to ${periodLabel(upto)}`, text && `Search: ${search.trim()}`, ...table.chips.map((c) => c.label)].filter((f): f is string => !!f)} />
          </span>
        </div>
        {showItc && loaded.data && inArea.length > 0 && (
          <p className="text-xs tabular-nums text-ink-3" aria-live="polite">
            {shownTax.withTax > 0 ? (
              <>
                Tax of the {count(shownTax.withTax)} {shownTax.withTax === 1 ? "issue" : "issues"} shown that carry tax:{" "}
                <span className="font-semibold text-ink" title="Plus and minus both counted">{rupees(shownTax.gross)}</span>
                {Math.abs(shownTax.net - shownTax.gross) >= 0.01 && <> gross, {rupees(shownTax.net)} net</>}
                {" "}(a document named by two rules counted once per head)
              </>
            ) : <>None of the {count(inArea.length)} {inArea.length === 1 ? "issue" : "issues"} shown carries tax</>}
            {shownTax.without > 0 && shownTax.withTax > 0 && (
              <span className="text-amber-700 dark:text-amber-400">
                {" "}· {count(shownTax.without)} {shownTax.without === 1 ? "issue" : "issues"} without tax (interest, late fee, no amount) left out
              </span>
            )}
          </p>
        )}
      </div>

      {showItc && (
        <>
          {loaded.error && <Message tone="error">{loaded.error}</Message>}
          {!loaded.error && !loaded.data && <Message>Loading…</Message>}
          {loaded.data && area && inArea.length === 0 && (
            <Message>{areaCount[area] ? `No ${(AREA_LABEL[area] ?? area).toLowerCase()} issue matches.` : `No ${(AREA_LABEL[area] ?? area).toLowerCase()} issue.`}</Message>
          )}
          {loaded.data && !area && items.length > 0 && inArea.length === 0 && <Message>No issue matches.</Message>}
          {loaded.data && inArea.length > 0 && (
            <div className={`space-y-6 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
              {listAreas.filter((a) => !area || a === area).flatMap((a) => (["current", "earlier"] as const).map((section) => {
                const list = inArea.filter((i) => areaOf(i) === a && i.section === section);
                if (!list.length) return null;
                return <Block key={`${a}|${section}`} area={a} section={section} items={list} summary={summary} shell={shell} onDialog={setDialog} />;
              }))}
            </div>
          )}
        </>
      )}

      {showData && (
        <>
          {area === "data" && loaded.error && <Message tone="error">{loaded.error}</Message>}
          {area === "data" && !loaded.error && !loaded.data && <Message>Loading…</Message>}
          {loaded.data && shownData.length > 0 && <MissingBlock items={shownData} shell={shell} />}
          {loaded.data && shownData.length === 0 && area === "data" && <Message>No portal data is missing.</Message>}
        </>
      )}

      {dialog?.kind === "explain" && <ExplainDialog shell={shell} item={dialog.item} onClose={() => setDialog(null)} />}
      {dialog?.kind === "reopen" && (
        <ConfirmDialog title={`Reopen ${dialog.item.code} · ${dialog.item.reference_name ?? dialog.item.period ?? dialog.item.gstin}`} confirm="Reopen" danger onClose={() => setDialog(null)}
          run={async () => {
            await reopenReview(dialog.item.review!);
            shell.notify({ tone: "good", text: `${dialog.item.code} on ${dialog.item.reference_name ?? dialog.item.period ?? dialog.item.gstin} is reopened: it counts as red again.` });
            shell.refresh();
          }}>
          <p>Take the explanation back? The item counts as red again.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

const BLOCK_CAPTION: Record<string, [string, string]> = {
  itc: ["Open GSTR-3B periods: fix these before filing",
    "Periods whose GSTR-3B is filed: fixing these needs a register correction, a late claim, a reversal, or an explanation"],
  sales: ["Open periods: fix these before filing GSTR-1, or before the portal's time limit runs out",
    "Periods whose return is filed: correct them in a later GSTR-1 (an amendment), or explain"],
  suppliers: ["Open periods: check these bills before claiming them", "Filed periods: reverse the credit, or explain"],
  jobwork: ["Goods still at a job worker: bring them back before the limit", "Past the limit: a deemed supply on the day sent; or mark ITC-04 filed"],
  isd: ["Open periods: distribute or book the ISD credit", "Filed periods: correct in the next return, or explain"],
  tdstcs: ["Open periods: book the TDS / TCS credit, or match Table 14(a) with the operator's GSTR-8 before filing GSTR-1",
    "Filed periods: correct the books, amend Table 14(a) in the next GSTR-1 (Table 14A), ask the operator to amend GSTR-8, or explain"],
  annual: ["The year's annual return: settle these before filing GSTR-9 / 9C", "Filed years: explain, or report the difference"],
  reversal: ["Open periods: book the reversal before filing GSTR-3B",
    "Periods whose GSTR-3B is filed: book the reversal now (with interest), or explain"],
  liability: ["Open periods: fix these before filing GSTR-3B",
    "Periods whose GSTR-3B is filed: pay what is short in the next return (DRC-03 for interest), correct the books, or explain"],
};

/** The page an issue of the other areas is worked on. */
const OTHER_PAGE: Record<string, [string, string]> = {
  suppliers: ["/gst/suppliers", "Suppliers"], jobwork: ["/gst/jobwork", "Job work"], isd: ["/gst/isd", "ISD"],
  tdstcs: ["/gst/tdstcs", "TDS / TCS credits"],
  annual: ["/gst/annual", "Annual"],
};

/** Pages that narrow to the `period` of the link: an issue of these areas opens its own period there (Suppliers
 * only for A1, the bills its periods are of). */
const PERIOD_AREAS = new Set(["jobwork", "isd", "tdstcs"]);
const PERIOD_CODES = new Set(["A1"]);

/** The Reversals page's rule filter for a reversal issue. */
const REVERSAL_RULE: Record<string, string> = { V1: "37", V2: "37", V3: "37A", V4: "42" };

/** Where a liability issue is worked on: the GSTR-3B page's tab (Table 4 row by row, 2B and GSTN's auto-populated
 * figures, Rule 86B in the payment, the DRC-01B / 01C notice risk), or the credit ledger (LEDGER_CODES). */
const LIABILITY_TAB: Record<string, string> = {
  L1: "3.1", L2: "3.1", L3: "5.1", L4: "5.1", S3: "3.1", L7: "6.1", L12: "4rows", L13: "4rows", L14: "4rows", L15: "3.1", L16: "4", N1: "3.1", N2: "4",
};
/** The credit ledger against the books (L5, L6) and the GST role accounts against the returns (L8–L11): the Credit
 * ledger page. */
const LEDGER_CODES = /^L([5689]|1[01])$/;
/** Issues whose page is not their area's: [path, label, extra parameters, with the issue's period]. */
const CODE_PAGE: Record<string, [string, string, Record<string, string>, boolean]> = {
  R17: ["/gst/portal", "Portal data", {}, true],
  B3: ["/gst/compare", "Branch transfers", { tab: "transfers" }, true],
  V5: ["/gst/gstr3b", "GSTR-3B", { tab: "4" }, true],
};

function Block({ area, section, items, summary, shell, onDialog }: {
  area: string; section: "current" | "earlier"; items: RedItem[]; summary?: RedSummary; shell: GstShell; onDialog: (d: Dialog) => void;
}) {
  const codes = [...new Set(items.map((i) => i.code))].sort(codeOrder);
  const earlier = section === "earlier";
  return (
    <section className={earlier ? "space-y-3 rounded-2xl border border-rose-200 bg-rose-50/40 p-3 dark:border-rose-500/30 dark:bg-rose-500/5 sm:p-4" : "space-y-3"}>
      <div>
        <h2 className={`text-lg font-semibold tracking-tight ${earlier ? "text-rose-800 dark:text-rose-300" : ""}`}>
          {AREA_LABEL[area] ?? area} · {earlier ? "filed periods" : "open periods"} <span className="text-sm font-normal tabular-nums text-ink-3">{count(items.length)}</span>
        </h2>
        <p className="text-xs text-ink-3">
          {(BLOCK_CAPTION[area] ?? ["Open periods: fix these before filing", "Filed periods: correct them in a later return, or explain"])[earlier ? 1 : 0]}
        </p>
      </div>
      {codes.map((code) => (
        <Group key={code} code={code} items={items.filter((i) => i.code === code)} gross={summary?.[code]?.[section]?.gross} shell={shell} onDialog={onDialog} />
      ))}
    </section>
  );
}

function Group({ code, items, gross, shell, onDialog }: { code: string; items: RedItem[]; gross?: Heads; shell: GstShell; onDialog: (d: Dialog) => void }) {
  const [opened, setAll] = useState(false);
  const printing = usePrinting();
  const all = opened || printing;
  const net = items.reduce((t, i) => addHeads(t, i.amounts), zeroHeads());
  const grossHeads = gross ?? items.reduce((t, i) => {
    for (const h of HEADS) t[h] = Math.round((t[h] + Math.abs(i.amounts[h] ?? 0)) * 100) / 100;
    return t;
  }, zeroHeads());
  const red = items.filter((i) => i.severity === "red" && !i.explained).length;
  const amber = items.filter((i) => i.severity === "amber" && !i.explained).length;
  const explained = items.filter((i) => i.explained).length;
  const list = all ? items : items.slice(0, PER_GROUP);
  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h3 className="flex flex-wrap items-center gap-2 font-semibold tracking-tight">
            <CodeTag code={code} />
            {codeTitle(code) || code}
          </h3>
          <div className="mt-1 flex flex-wrap gap-1.5 text-xs">
            {red > 0 && <Badge tone="bad">{count(red)} red</Badge>}
            {amber > 0 && <Badge tone="warn">{count(amber)} amber</Badge>}
            {explained > 0 && <Badge tone="explained">{count(explained)} explained</Badge>}
          </div>
        </div>
        <HeadSummary net={net} gross={grossHeads} />
      </div>
      <ul className="divide-y divide-line">
        {list.map((item) => <Item key={`${item.code}|${item.reference_doctype}|${item.reference_name ?? item.period ?? item.gstin}|${item.period}`} item={item} shell={shell} onDialog={onDialog} />)}
      </ul>
      {items.length > PER_GROUP && (
        <button className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken print:hidden" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${count(items.length)}`}
        </button>
      )}
    </div>
  );
}

/** Per head: gross (every amount counted, plus and minus alike) and, when it differs, net (plus and minus set
 * against each other). A gap of +100 in one month and −100 in another is ₹200 gross, not ₹0. */
function HeadSummary({ net, gross }: { net: Heads; gross: Heads }) {
  const nets = HEADS.some((h) => Math.abs(Math.abs(net[h]) - gross[h]) >= 0.01);
  const rows: [string, Heads, string][] = nets
    ? [["Gross", gross, "plus and minus both counted"], ["Net", net, "plus and minus set against each other"]]
    : [["Total", net, ""]];
  return (
    <div className="text-xs">
      <table className="hidden text-right sm:table">
        <thead>
          <tr className="caps">
            {nets && <th />}
            {HEADS.map((h) => <th key={h} className="pl-3 font-semibold">{HEAD_LABEL[h]}</th>)}
            <th className="pl-3 font-semibold">Total</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, heads, title], i) => (
            <tr key={label} className={i ? "text-ink-3" : ""} title={title}>
              {nets && <th className="text-left font-medium">{label}</th>}
              {HEADS.map((h) => <td key={h} className={`pl-3 tabular-nums ${heads[h] ? "" : "text-ink-3"}`}>{amount(heads[h])}</td>)}
              <td className={`pl-3 tabular-nums ${i ? "" : "font-semibold"}`}>{amount(taxOf(heads))}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="tabular-nums sm:hidden">
        {rows.map(([label, heads], i) => (
          <span key={label} className={i ? "text-ink-3" : "font-semibold"}>{i ? " · " : ""}{label} {rupees(taxOf(heads))}</span>
        ))}
      </p>
    </div>
  );
}

function Item({ item, shell, onDialog }: { item: RedItem; shell: GstShell; onDialog: (d: Dialog) => void }) {
  const boot = readyBoot(shell)!;
  const total = taxOf(item.amounts);
  const state = boot.gstins.find((g) => g.gstin === item.gstin)?.state ?? item.gstin;
  const periodRule = PERIOD_RULES.has(item.code);
  const linkClass = "inline-flex items-center gap-0.5 text-xs text-ink-3 hover:text-accent";
  const bill = item.bill ?? (isBill(item.reference_doctype) ? item.reference_name : null);
  // The server names the bill's doctype; without it the bill is shown but not opened as a guess.
  const billDoctype = item.bill_doctype ?? (isBill(item.reference_doctype) ? item.reference_doctype : null);
  const imsView = IMS_VIEW[item.code];
  const imsSearch = item.document ?? (item.reference_doctype === "GST Inward Supply" ? item.reference_name : bill) ?? undefined;
  return (
    <li className={`flex flex-wrap items-start gap-3 px-4 py-3 text-sm ${item.explained ? "border-l-4 border-accent/60 bg-accent-soft/30" : ""}`}>
      <div className="min-w-0 flex-1 basis-72">
        <div className="flex flex-wrap items-center gap-1.5">
          {item.explained ? <Badge tone="explained">Explained</Badge> : <Badge tone={item.severity === "red" ? "bad" : "warn"}>{item.severity === "red" ? "Red" : "Amber"}</Badge>}
          {item.period && <Badge tone="muted">{periodLabel(item.period)}</Badge>}
          {item.before_start && (
            <Badge tone="warn" title="Posted before the GST start period: not on the Claims page, so whether it was claimed is not known">
              before start
            </Badge>
          )}
          <span className="text-xs text-ink-3">{state}</span>
        </div>
        <SalesFacts item={item} />
        <p className="mt-1 break-words"><CodedText text={item.message} /></p>
        {!!item.documents?.length && <Documents list={item.documents} />}
        <p className="mt-0.5 text-xs text-ink-2"><span className="font-medium">Do:</span> <CodedText text={item.action} /></p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
          {imsView && (
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link("/gst/ims", { gstin: item.gstin, view: imsView, q: imsSearch })}>
              {imsView === "upload" ? "Upload in IMS & matching →" : imsView === "unmatched" ? "Match in IMS & matching →" : "Decide in IMS & matching →"}
            </Link>
          )}
          {OTHER_PAGE[areaOf(item)] && (
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link(OTHER_PAGE[areaOf(item)][0], { gstin: item.gstin, period: PERIOD_CODES.has(item.code) || PERIOD_AREAS.has(areaOf(item)) ? item.period ?? undefined : undefined })}>
              Open in {OTHER_PAGE[areaOf(item)][1]} →
            </Link>
          )}
          {CODE_PAGE[item.code] && (
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link(CODE_PAGE[item.code][0], { gstin: item.gstin, ...CODE_PAGE[item.code][2], period: CODE_PAGE[item.code][3] ? item.period ?? undefined : undefined })}>
              Open in {CODE_PAGE[item.code][1]} →
            </Link>
          )}
          {areaOf(item) === "reversal" && !CODE_PAGE[item.code] && (
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link("/gst/reversals", {
                gstin: item.gstin, rule: REVERSAL_RULE[item.code], tab: item.code === "V2" ? "reclaimed" : "due",
                period: item.code === "V2" ? undefined : item.period ?? undefined,
              })}>
              Open in Reversals →
            </Link>
          )}
          {(areaOf(item) === "liability" || /^N\d/.test(item.code)) && (LEDGER_CODES.test(item.code) ? (
            // The role accounts (L8–L11) open at the period the issue names: the one to fix.
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link("/gst/ledger", { gstin: item.gstin, period: /^L[56]$/.test(item.code) ? undefined : item.period ?? undefined })}>
              {/^L[56]$/.test(item.code) ? "Open the credit ledger →" : "Open the GST role accounts →"}
            </Link>
          ) : (
            <Link className="text-xs font-medium text-accent hover:underline"
              to={shell.link("/gst/gstr3b", { gstin: item.gstin, period: item.period ?? undefined, tab: LIABILITY_TAB[item.code] })}>
              Open in GSTR-3B →
            </Link>
          ))}
          {item.code.startsWith("S") && areaOf(item) !== "liability" && (
            <Link className="text-xs font-medium text-accent hover:underline" to={shell.link("/gst/gstr1", { gstin: item.gstin, period: item.period ?? undefined })}>
              Open in GSTR-1 →
            </Link>
          )}
          {/^[EH]\d/.test(item.code) && (
            <Link className="text-xs font-medium text-accent hover:underline" to={shell.link("/gst/sales", { gstin: item.gstin, tab: item.code })}>
              Open in Invoices & HSN →
            </Link>
          )}
          {item.code === EXPLAINED_ON_PERIOD && (
            <Link className="text-xs font-medium text-accent hover:underline" to={shell.link("/gst/gstr3b", { gstin: item.gstin, period: item.period ?? undefined, tab: "4" })}>
              Fix register in GSTR-3B →
            </Link>
          )}
          {bill && billDoctype && (
            <>
              <button className="text-xs font-medium text-accent hover:underline" onClick={() => shell.openBill({ doctype: billDoctype, name: bill })}>
                {bill}
              </button>
              <a className={linkClass} href={deskUrl(billDoctype, bill)} target="_blank" rel="noreferrer" title={HELP.Desk}>Desk<Icon name="external" className="h-3 w-3" /></a>
            </>
          )}
          {bill && !billDoctype && <span className="text-xs text-ink-2">{bill}</span>}
          {item.document && areaOf(item) === "itc" && (
            <a className={linkClass} href={deskUrl("GST Inward Supply", item.document)} target="_blank" rel="noreferrer">
              Supplier document<Icon name="external" className="h-3 w-3" />
            </a>
          )}
          {periodRule && item.code !== EXPLAINED_ON_PERIOD && (
            <Link className={linkClass} to={shell.link("/gst/gstr3b", { gstin: item.gstin, period: item.period ?? undefined, tab: "4" })}>GSTR-3B →</Link>
          )}
          {!bill && !periodRule && item.reference_doctype && item.reference_name && !isBill(item.reference_doctype) && item.reference_doctype !== "GST Inward Supply" && (() => {
            const own = ownPage(item.reference_doctype, item.reference_name);
            return own ? (
              <Link className={linkClass} to={shell.link(own.path, own.params)}>{own.label} →</Link>
            ) : (
              <a className={linkClass} href={deskUrl(item.reference_doctype, item.reference_name)} target="_blank" rel="noreferrer">
                {item.reference_name}<Icon name="external" className="h-3 w-3" />
              </a>
            );
          })()}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1.5">
        {item.amount_known === false
          ? <span className="text-xs text-ink-3" title="The other GSTINs' share of this credit is not known from the books">share not known</span>
          : <span className="font-semibold tabular-nums" title={HEADS.map((h) => `${HEAD_LABEL[h]} ${amount(item.amounts[h])}`).join(" · ")}>{rupees(total)}</span>}
        {boot.can_explain && item.code !== EXPLAINED_ON_PERIOD && (
          item.explained && item.review
            ? <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "reopen", item })}>Reopen</button>
            // An explanation is kept against a document: an issue that names none (a period's) cannot take one here.
            : !item.explained && (item.reference_name
              ? <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "explain", item })}>Explain</button>
              : <span className="max-w-[9rem] text-right text-[11px] text-ink-3">no document to explain against</span>)
        )}
        {boot.can_explain && item.code === EXPLAINED_ON_PERIOD && (
          <span className="text-[11px] text-ink-3">explained on its period</span>
        )}
      </div>
    </li>
  );
}

/** The documents an issue stands for (B1 by the supplier's name: one issue per supplier and period), each opening in
 *  Desk; the first few, then how many more. */
function Documents({ list }: { list: NonNullable<RedItem["documents"]> }) {
  const [all, setAll] = useState(false);
  const shown = all ? list : list.slice(0, 5);
  return (
    <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-3">
      <span className="font-medium text-ink-2">{list.length} document{list.length === 1 ? "" : "s"}:</span>
      {shown.map((d) => (
        <a key={`${d.doctype}:${d.name}`} className="hover:text-accent" href={deskUrl(d.doctype, d.name)} target="_blank" rel="noreferrer"
          title={`${d.doctype}${d.date ? ` · ${d.date}` : ""}${d.amounts ? ` · ITC ${rupees(taxOf(d.amounts))}` : ""}`}>
          {d.document || d.name}
        </a>
      ))}
      {!all && list.length > 5 && <button className="font-medium text-accent hover:underline" onClick={() => setAll(true)}>{list.length - 5} more</button>}
    </p>
  );
}

/** What a sales issue adds: the document's date, its customer and its total. */
function SalesFacts({ item }: { item: SalesIssue }) {
  const when = item.posting_date ?? item.document_date;
  const parts = [when ? date(when) : null, item.customer_name ?? item.customer ?? null, item.grand_total != null ? `invoice ${rupees(item.grand_total)}` : null]
    .filter(Boolean);
  if (!parts.length) return null;
  return <p className="mt-1 text-xs text-ink-3">{item.reference_name} · {parts.join(" · ")}</p>;
}

const SHOWN_CODES = 6;

/** Missing portal data, grouped by what is missing. A period with missing data cannot show as fine. */
function MissingBlock({ items, shell }: { items: MissingItem[]; shell: GstShell }) {
  const [opened, setAll] = useState(false);
  const printing = usePrinting();
  const all = opened || printing;
  const groups = new Map<string, MissingItem[]>();
  for (const item of items) groups.set(item.code, [...(groups.get(item.code) ?? []), item]);
  const codes = [...groups.keys()].sort(codeOrder);
  const state = (g: string) => shell.boot?.gstins.find((x) => x.gstin === g)?.state ?? g;
  return (
    <section className="rounded-2xl border border-rose-200 bg-rose-50/40 p-3 dark:border-rose-500/30 dark:bg-rose-500/5 sm:p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold tracking-tight text-rose-800 dark:text-rose-300">
            Missing data <span className="text-sm font-normal tabular-nums text-ink-3">{count(items.length)}</span>
          </h2>
          <p className="text-xs text-ink-3">Portal data not in yet: a period with missing data cannot show as fine until it arrives</p>
        </div>
        <Link to={shell.link("/gst/portal")} className="btn">Portal data <Icon name="arrowRight" className="h-3.5 w-3.5" /></Link>
      </div>
      <div className="mt-3"><PullsOff boot={shell.boot} /></div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        {codes.slice(0, all ? codes.length : SHOWN_CODES).map((code) => {
          const list = groups.get(code)!;
          const first = list[0];
          const periods = [...new Set(list.map((i) => i.period).filter(Boolean) as string[])].sort(byPeriod);
          return (
            <div key={code} className="rounded-lg border border-rose-200 bg-surface p-3 text-sm dark:border-rose-500/30">
              <div className="flex items-baseline justify-between gap-2">
                <span className="font-medium"><span className="text-rose-700 dark:text-rose-400">{code}</span> {codeTitle(code)}</span>
                <span className="shrink-0 text-xs tabular-nums text-ink-3">{list.length}</span>
              </div>
              <p className="mt-1 text-xs text-ink-2">
                {[...new Set(list.map((i) => state(i.gstin)))].join(", ")}
                {periods.length > 0 && ` · ${periods.slice(0, 6).map(periodLabel).join(", ")}${periods.length > 6 ? ` and ${periods.length - 6} more` : ""}`}
              </p>
              {list.length === 1 && <p className="mt-1 text-xs text-ink-2"><CodedText text={first.message} /></p>}
              <p className="mt-1 text-xs text-ink-3"><span className="font-medium">Do:</span> <CodedText text={first.action} /></p>
            </div>
          );
        })}
      </div>
      {codes.length > SHOWN_CODES && (
        <button className="mt-2 text-xs font-medium text-rose-800 hover:underline dark:text-rose-300" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${codes.length}`}
        </button>
      )}
    </section>
  );
}

function download(items: RedItem[], data: MissingItem[]) {
  return downloadExcel("gst-issues", [
    ["Area", "Section", "Rule", "Severity", "Explained", "GSTIN", "Period", "Reference type", "Reference", "Bill", "Supplier document",
      "IGST", "CGST", "SGST", "Cess", "Message", "Action"],
    ...items.map((i) => [
      AREA_LABEL[areaOf(i)] ?? areaOf(i), i.section, i.code, i.severity, i.explained ? "Yes" : "No", i.gstin, i.period ? periodLabel(i.period) : "", i.reference_doctype,
      i.reference_name, i.bill, i.document, i.amounts.igst, i.amounts.cgst, i.amounts.sgst, i.amounts.cess, humanize(i.message), humanize(i.action),
    ]),
    ...data.map((i) => [
      "Missing data", "", i.code, i.severity, "No", i.gstin, i.period ? periodLabel(i.period) : "", "", "", "", "", "", "", "", "",
      humanize(i.message), humanize(i.action),
    ]),
  ]);
}
