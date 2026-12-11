// The red list: what is wrong with claims, documents and filed periods, by rule, in two blocks: current (open)
// periods and earlier (filed) periods. Explained items stay listed, marked, and never turn green.
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { Message, downloadCsv } from "../../Layout";
import { HEADS, getRedList, reopenReview, type Heads, type RedItem } from "../../gst/api";
import { ConfirmDialog, ExplainDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  HEAD_LABEL, IMS_URL, RULES, addHeads, amount, codeOrder, count, deskUrl, humanize, isBill, periodLabel, rupees, taxOf,
  zeroHeads,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, GstinPicker, PageHead } from "../../gst/ui";

type Show = "" | "current" | "earlier" | "amber" | "explained";
const SHOWS: [Show, string][] = [["", "All"], ["current", "Current"], ["earlier", "Earlier"], ["amber", "Amber"], ["explained", "Explained"]];
const IMS_RULES = new Set(["R1", "R2", "R5", "R6", "R7", "R8", "R11"]);
const PERIOD_RULES = new Set(["R13", "R14"]);
/** A tie-out gap is explained (and reopened) on its period, which locks it: not here. */
const EXPLAINED_ON_PERIOD = "R13";
const PER_GROUP = 10;

type Dialog = { kind: "explain"; item: RedItem } | { kind: "reopen"; item: RedItem };

export default function RedList() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const show = (SHOWS.map((s) => s[0]) as string[]).includes(params.get("show") ?? "") ? (params.get("show") as Show) : "";
  const [search, setSearch] = useState("");
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const loaded = useLoad(() => whenBoot(shell, () => getRedList(gstin)), `${gstin}|${shell.version}|${!!boot}`);

  const items = loaded.data?.items ?? [];
  const shown = useMemo(() => {
    const text = search.trim().toLowerCase();
    return items.filter((i) => {
      if (show === "current" && i.section !== "current") return false;
      if (show === "earlier" && i.section !== "earlier") return false;
      if (show === "amber" && (i.severity !== "amber" || i.explained)) return false;
      if (show === "explained" && !i.explained) return false;
      if (!text) return true;
      return [i.code, RULES[i.code], i.reference_name, i.bill, i.document, i.gstin, humanize(i.message), periodLabel(i.period)]
        .some((v) => v?.toLowerCase().includes(text));
    });
  }, [items, show, search]);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const open = (section: "current" | "earlier") => items.filter((i) => i.section === section && !i.explained && i.severity === "red").length;
  const tally: Record<Show, number> = {
    "": items.length,
    current: items.filter((i) => i.section === "current").length,
    earlier: items.filter((i) => i.section === "earlier").length,
    amber: items.filter((i) => i.severity === "amber" && !i.explained).length,
    explained: items.filter((i) => i.explained).length,
  };

  return (
    <div className="space-y-5">
      <PageHead title="Red list" caption={<>Every period from {periodLabel(boot.start_period)} · {count(open("current"))} red in open periods, {count(open("earlier"))} in filed periods</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-1.5">
          {SHOWS.map(([value, label]) => (
            <button key={value} aria-pressed={show === value} onClick={() => setParams((p) => { const n = new URLSearchParams(p); if (value) n.set("show", value); else n.delete("show"); return n; }, { replace: true })}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${show === value ? "bg-accent text-white" : "bg-sunken text-ink-2 hover:text-ink"}`}>
              {label} <span className="tabular-nums opacity-70">{loaded.data ? count(tally[value]) : ""}</span>
            </button>
          ))}
        </div>
        <div className="relative min-w-0 flex-1 sm:max-w-xs">
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-3" />
          <input className="field w-full pl-8" placeholder="Rule, bill, document, period" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search" />
        </div>
        <button className="btn ml-auto" disabled={!shown.length} onClick={() => download(shown)}>
          <Icon name="download" /> CSV
        </button>
      </div>

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && items.length === 0 && <Message>Nothing on the red list.</Message>}
      {loaded.data && items.length > 0 && shown.length === 0 && <Message>Nothing matches.</Message>}
      {loaded.data && shown.length > 0 && (
        <div className={`space-y-6 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {(["current", "earlier"] as const).map((section) => {
            const list = shown.filter((i) => i.section === section);
            if (!list.length) return null;
            return <Block key={section} section={section} items={list} shell={shell} onDialog={setDialog} />;
          })}
        </div>
      )}

      {dialog?.kind === "explain" && <ExplainDialog shell={shell} item={dialog.item} onClose={() => setDialog(null)} />}
      {dialog?.kind === "reopen" && (
        <ConfirmDialog title={`Reopen ${dialog.item.code} · ${dialog.item.reference_name}`} confirm="Reopen" danger onClose={() => setDialog(null)}
          run={async () => {
            await reopenReview(dialog.item.review!);
            shell.notify({ tone: "good", text: `${dialog.item.code} on ${dialog.item.reference_name} is reopened: it counts as red again.` });
            shell.refresh();
          }}>
          <p>Take the explanation back? The item counts as red again.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

function Block({ section, items, shell, onDialog }: { section: "current" | "earlier"; items: RedItem[]; shell: GstShell; onDialog: (d: Dialog) => void }) {
  const codes = [...new Set(items.map((i) => i.code))].sort(codeOrder);
  const earlier = section === "earlier";
  return (
    <section className={earlier ? "space-y-3 rounded-2xl border border-rose-200 bg-rose-50/40 p-3 dark:border-rose-500/30 dark:bg-rose-500/5 sm:p-4" : "space-y-3"}>
      <div>
        <h2 className={`text-lg font-semibold tracking-tight ${earlier ? "text-rose-800 dark:text-rose-300" : ""}`}>
          {earlier ? "Earlier periods" : "Current periods"} <span className="text-sm font-normal tabular-nums text-ink-3">{count(items.length)}</span>
        </h2>
        <p className="text-xs text-ink-3">
          {earlier ? "Periods whose GSTR-3B is filed: fixing these needs an amendment, a reversal, or an explanation" : "Open GSTR-3B periods: fix these before filing"}
        </p>
      </div>
      {codes.map((code) => <Group key={code} code={code} items={items.filter((i) => i.code === code)} shell={shell} onDialog={onDialog} />)}
    </section>
  );
}

function Group({ code, items, shell, onDialog }: { code: string; items: RedItem[]; shell: GstShell; onDialog: (d: Dialog) => void }) {
  const [all, setAll] = useState(false);
  const heads = items.reduce((t, i) => addHeads(t, i.amounts), zeroHeads());
  const red = items.filter((i) => i.severity === "red" && !i.explained).length;
  const amber = items.filter((i) => i.severity === "amber" && !i.explained).length;
  const explained = items.filter((i) => i.explained).length;
  const list = all ? items : items.slice(0, PER_GROUP);
  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h3 className="flex flex-wrap items-center gap-2 font-semibold tracking-tight">
            <span className="rounded bg-rose-600 px-1.5 py-0.5 text-xs font-bold text-white">{code}</span>
            {RULES[code] ?? code}
          </h3>
          <div className="mt-1 flex flex-wrap gap-1.5 text-xs">
            {red > 0 && <Badge tone="bad">{count(red)} red</Badge>}
            {amber > 0 && <Badge tone="warn">{count(amber)} amber</Badge>}
            {explained > 0 && <Badge tone="explained">{count(explained)} explained</Badge>}
          </div>
        </div>
        <HeadSummary heads={heads} />
      </div>
      <ul className="divide-y divide-line">
        {list.map((item) => <Item key={`${item.code}|${item.reference_doctype}|${item.reference_name}|${item.period}`} item={item} shell={shell} onDialog={onDialog} />)}
      </ul>
      {items.length > PER_GROUP && (
        <button className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${count(items.length)}`}
        </button>
      )}
    </div>
  );
}

function HeadSummary({ heads }: { heads: Heads }) {
  return (
    <dl className="grid grid-cols-3 gap-x-3 gap-y-1 text-right text-xs sm:grid-cols-5">
      {HEADS.map((h) => (
        <div key={h}>
          <dt className="caps">{HEAD_LABEL[h]}</dt>
          <dd className={`tabular-nums ${heads[h] ? "" : "text-ink-3"}`}>{amount(heads[h])}</dd>
        </div>
      ))}
      <div>
        <dt className="caps">Total</dt>
        <dd className="font-semibold tabular-nums">{amount(taxOf(heads))}</dd>
      </div>
    </dl>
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
  return (
    <li className={`flex flex-wrap items-start gap-3 px-4 py-3 text-sm ${item.explained ? "border-l-4 border-accent/60 bg-accent-soft/30" : ""}`}>
      <div className="min-w-0 flex-1 basis-72">
        <div className="flex flex-wrap items-center gap-1.5">
          {item.explained ? <Badge tone="explained">Explained</Badge> : <Badge tone={item.severity === "red" ? "bad" : "warn"}>{item.severity === "red" ? "Red" : "Amber"}</Badge>}
          {item.period && <Badge tone="muted">{periodLabel(item.period)}</Badge>}
          <span className="text-xs text-ink-3">{state}</span>
        </div>
        <p className="mt-1">{humanize(item.message)}</p>
        <p className="mt-0.5 text-xs text-ink-2"><span className="font-medium">Do:</span> {humanize(item.action)}</p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
          {bill && billDoctype && (
            <>
              <button className="text-xs font-medium text-accent hover:underline" onClick={() => shell.openBill({ doctype: billDoctype, name: bill })}>
                {bill}
              </button>
              <a className={linkClass} href={deskUrl(billDoctype, bill)} target="_blank" rel="noreferrer">Desk<Icon name="external" className="h-3 w-3" /></a>
            </>
          )}
          {bill && !billDoctype && <span className="text-xs text-ink-2">{bill}</span>}
          {item.document && (
            <a className={linkClass} href={deskUrl("GST Inward Supply", item.document)} target="_blank" rel="noreferrer">
              Supplier document<Icon name="external" className="h-3 w-3" />
            </a>
          )}
          {IMS_RULES.has(item.code) && (
            <a className={linkClass} href={IMS_URL} target="_blank" rel="noreferrer">IMS tool<Icon name="external" className="h-3 w-3" /></a>
          )}
          {periodRule && (
            <Link className={linkClass} to={shell.link("/gst/periods", { gstin: item.gstin, period: item.period ?? undefined })}>
              {item.code === EXPLAINED_ON_PERIOD && boot.can_explain ? "Explain or reopen in Filed periods →" : "Filed periods →"}
            </Link>
          )}
          {!bill && !periodRule && !isBill(item.reference_doctype) && item.reference_doctype !== "GST Inward Supply" && (
            <a className={linkClass} href={deskUrl(item.reference_doctype, item.reference_name)} target="_blank" rel="noreferrer">
              {item.reference_name}<Icon name="external" className="h-3 w-3" />
            </a>
          )}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1.5">
        <span className="font-semibold tabular-nums" title={HEADS.map((h) => `${HEAD_LABEL[h]} ${amount(item.amounts[h])}`).join(" · ")}>{rupees(total)}</span>
        {boot.can_explain && item.code !== EXPLAINED_ON_PERIOD && (
          item.explained && item.review
            ? <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "reopen", item })}>Reopen</button>
            : !item.explained && <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "explain", item })}>Explain</button>
        )}
      </div>
    </li>
  );
}

function download(items: RedItem[]) {
  downloadCsv("gst-red-list.csv", [
    ["Section", "Rule", "Severity", "Explained", "GSTIN", "Period", "Reference type", "Reference", "Bill", "Supplier document",
      "IGST", "CGST", "SGST", "Cess", "Message", "Action"],
    ...items.map((i) => [
      i.section, i.code, i.severity, i.explained ? "Yes" : "No", i.gstin, i.period ? periodLabel(i.period) : "", i.reference_doctype, i.reference_name, i.bill,
      i.document, i.amounts.igst, i.amounts.cgst, i.amounts.sgst, i.amounts.cess, humanize(i.message), humanize(i.action),
    ]),
  ]);
}
