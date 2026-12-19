// Claim flow: one GSTIN and one GSTR-3B return on one screen, start to finish. Every supply the return's claim depends
// on (a bill, its supplier document, or both) stands at exactly one step: match, decide in IMS, upload, GSTR-2B, claim,
// GSTR-3B. A step's card says how much is left there; its list has the one action that moves each row on. The actions
// are the ones of the IMS, Portal data and Claims pages (their own dialogs): nothing is done another way here.
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date } from "../../format";
import { Message } from "../../Layout";
import Icon from "../../components/Icon";
import {
  FLOW_STAGES, getClaimFlow, imsDownload, pullNow, regenerate2bCheck, type ClaimFlow, type FlowItem, type FlowStage, type ImsDecision,
  type ImsRow, type Regenerate2bCheck, type Row,
} from "../../gst/api";
import { ClaimDialog, ConfirmDialog, DeferDialog, UnclaimDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { UploadFollowStrip, useGstLoad } from "../../gst/fresh";
import { count, humanize, imsTone, periodLabel, pullsOn, quarter, rupees } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { PullsOff } from "../../gst/hints";
import OtpDialog from "../../gst/OtpDialog";
import { Badge, CountChips, GstinChooser, PageHead, oneGstin } from "../../gst/ui";
import { ClaimReadyDialog, LateDialog } from "./Claims";
import { PeriodSelect } from "./Close";
import { ActionDialog, MatchDialog, UploadDialog } from "./Ims";
import { RegenerateDialog } from "./Portal";

type Stage = FlowStage | "held";
type Part = "docs" | "bills";
const STAGE: Record<Stage, { label: string; left: string; none: string; what: string }> = {
  match: { label: "Match", left: "to match", none: "All matched",
    what: "Pair each bill with its supplier's document. A bill with no document is not on the portal yet: its supplier has not reported it. A document with no bill needs its bill booked, or linked." },
  decide: { label: "Decide in IMS", left: "to decide", none: "All decided",
    what: "IMS is the portal's list of what suppliers reported. Accept what is right, reject what is not yours, keep pending what you will check later." },
  upload: { label: "Upload", left: "to upload", none: "All uploaded",
    what: "A decision made here reaches the portal only when it is uploaded. One upload sends them all." },
  gstr2b: { label: "GSTR-2B", left: "waiting for GSTR-2B", none: "Nothing waiting",
    what: "GSTR-2B is what the portal lets you claim. It comes on the 14th of the next month and carries what you accepted. Nothing to do here but wait, or pull it once it is out." },
  claim: { label: "Claim", left: "ready to claim", none: "Nothing left to claim",
    what: "These passed every step. Claiming puts their ITC in this return's Table 4." },
  gstr3b: { label: "GSTR-3B", left: "claimed", none: "Nothing claimed yet",
    what: "GSTR-3B is what you claim and pay. These bills are in this return's Table 4. Unclaim one to take it out." },
  held: { label: "Held", left: "held", none: "Nothing held",
    what: "Unclaimed for a reason no step names, such as a bill you deferred. They stay out of the return until you change that." },
};

type Dialogs =
  | { kind: "match"; doc: ImsRow } | { kind: "decide"; action: ImsDecision; rows: ImsRow[] }
  | { kind: "upload" } | { kind: "download" } | { kind: "pull" } | { kind: "otp" } | { kind: "regenerate"; check: Regenerate2bCheck }
  | { kind: "claimAll" } | { kind: "claim"; bill: Row } | { kind: "late"; rows: Row[] } | { kind: "unclaim"; bill: Row } | { kind: "defer"; bill: Row };

export default function Flow() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  // The last month of the period chosen at the top; with none, the server's: the first return not filed.
  const asked = shell.month ?? "";
  const key = `${gstin}|${asked}`;
  const loaded = useGstLoad(
    () => (gstin ? whenBoot(shell, () => getClaimFlow(gstin, asked || undefined).then((data) => ({ key, data })))
      : new Promise<{ key: string; data: ClaimFlow }>(() => {})),
    `${key}|${shell.version}|${!!boot}`,
  );
  const data = loaded.data?.data.gstin === gstin ? loaded.data.data : undefined;
  // Loaded for what is asked now: until then `data` is the return shown before.
  const fresh = loaded.data?.key === key && !loaded.loading;
  const [dialog, setDialog] = useState<Dialogs | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [shownKeys, setShownKeys] = useState<Set<string> | null>(null);
  const [refused, setRefused] = useState<Record<string, string>>({});
  const [checking, setChecking] = useState(false);

  // The step asked for; else the first one with work left (GSTR-3B when every step before it is clear).
  const wanted = params.get("stage") ?? "";
  const first = data?.stages.find((s) => s.key !== "gstr3b" && s.count > 0)?.key ?? "gstr3b";
  const stage: Stage = wanted === "held" || (FLOW_STAGES as readonly string[]).includes(wanted) ? (wanted as Stage) : first;
  const staged = useMemo(() => (data?.items ?? []).filter((i) => i.stage === stage), [data, stage]);
  // Match has two kinds of row: a supplier document with no bill (match it here) and a bill the supplier has not
  // reported (nothing to match yet). The documents come first; a chip shows one kind alone.
  const asked_part = params.get("part") ?? "";
  const part: Part | "" = stage === "match" && (asked_part === "docs" || asked_part === "bills") ? asked_part : "";
  const items = useMemo(() => (stage !== "match" ? staged
    : staged.filter((i) => (part === "docs" ? !i.bill : part === "bills" ? !!i.bill : true)).sort((a, b) => Number(!!a.bill) - Number(!!b.bill))),
  [staged, stage, part]);
  const period = data?.period ?? "";
  useEffect(() => setSelected(new Set()), [gstin, period, stage, shell.version]);
  useEffect(() => setRefused({}), [gstin, period]);
  const { openBill } = shell;
  const columns = useMemo(() => columnsFor(openBill), [openBill]);
  const search = useCallback((i: FlowItem) => [i.bill?.name, i.bill?.bill_no, i.bill?.supplier_name, i.bill?.supplier, i.bill?.supplier_gstin,
    i.doc?.bill_no, i.doc?.supplier_name, i.doc?.supplier_gstin, i.why].join(" "), []);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const set = (values: Record<string, string>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [name, value] of Object.entries(values)) {
      if (value) n.set(name, value);
      else n.delete(name);
    }
    return n;
  }, { replace: true });
  // Another return here is the period of every page: the top bar's month.
  const setPeriod = (p: string) => shell.setRange({ from: p, to: p });
  const canAct = !!boot.can_act && !!data && fresh;
  const portal = canAct && pullsOn(boot);
  const ref = boot.gstins.find((g) => g.gstin === gstin);
  const label = data ? (data.quarterly ? `${quarter(data.period).label} (quarter)` : periodLabel(data.period)) : "";
  const picked = items.filter((i) => selected.has(i.key) && (!shownKeys || shownKeys.has(i.key)) && i.doc).map((i) => i.doc!) as ImsRow[];
  const lateRows = items.filter((i) => i.late && i.bill).map((i) => i.bill!) as Row[];
  const regenerate = async () => {
    setChecking(true);
    try {
      const check = await regenerate2bCheck(gstin, data?.months[data.months.length - 1]);
      if (check.ok || check.months?.length) setDialog({ kind: "regenerate", check });
      else shell.notify({ tone: "info", text: check.why ?? "GSTR-2B cannot be regenerated now." });
    } catch (e) {
      shell.notify({ tone: "bad", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setChecking(false);
    }
  };

  /** The one thing that moves a row of the step on. */
  const actions = (i: FlowItem) => {
    const small = "btn h-7 px-2 text-xs";
    if (stage === "match") {
      return i.doc ? <button className={small} onClick={() => setDialog({ kind: "match", doc: i.doc! })}>{i.doc.link_name ? "Change match" : "Match"}</button>
        : i.bill ? <button className={small} onClick={() => openBill({ doctype: i.bill!.doctype, name: i.bill!.name, row: i.bill! })}>Open bill</button> : null;
    }
    if (stage === "decide" && i.doc) {
      return (
        <span className="flex flex-wrap justify-end gap-1">
          <button className={`${small} btn-primary`} disabled={!canAct || !i.doc.accept_ok} title={i.doc.accept_ok ? undefined : humanize(i.doc.why ?? "")}
            onClick={() => setDialog({ kind: "decide", action: "Accepted", rows: [i.doc!] })}>Accept</button>
          <button className={small} disabled={!canAct} onClick={() => setDialog({ kind: "decide", action: "Rejected", rows: [i.doc!] })}>Reject</button>
          <button className={small} disabled={!canAct} onClick={() => setDialog({ kind: "match", doc: i.doc! })}>Unmatch</button>
        </span>
      );
    }
    if (stage === "claim" && i.bill) {
      return (
        <span className="flex flex-wrap justify-end gap-1">
          <button className={`${small} btn-primary`} disabled={!canAct}
            onClick={() => setDialog(i.late ? { kind: "late", rows: [i.bill!] } : { kind: "claim", bill: i.bill! })}>{i.late ? "Claim late" : "Claim"}</button>
          <button className={small} disabled={!canAct} onClick={() => setDialog({ kind: "defer", bill: i.bill! })}>Hold</button>
        </span>
      );
    }
    if (stage === "gstr3b" && i.bill) return <button className={small} disabled={!canAct} onClick={() => setDialog({ kind: "unclaim", bill: i.bill! })}>Unclaim</button>;
    if (stage === "held" && i.bill) return <button className={small} disabled={!canAct} onClick={() => setDialog({ kind: "defer", bill: i.bill! })}>Change</button>;
    return null;
  };

  /** What the whole step can do at once. */
  const stepActions = () => {
    if (!data) return null;
    if (stage === "decide") {
      return (
        <>
          <button className="btn btn-primary" disabled={!canAct || !picked.length} onClick={() => setDialog({ kind: "decide", action: "Accepted", rows: picked })}>Accept {picked.length ? count(picked.length) : "ticked"}</button>
          <button className="btn" disabled={!canAct || !picked.length} onClick={() => setDialog({ kind: "decide", action: "Rejected", rows: picked })}>Reject</button>
          <button className="btn" disabled={!canAct || !picked.length} onClick={() => setDialog({ kind: "decide", action: "Pending", rows: picked })}>Keep pending</button>
        </>
      );
    }
    if (stage === "match") return <button className="btn" disabled={!portal || !data.session_valid} onClick={() => setDialog({ kind: "download" })}><Icon name="download" /> Download IMS</button>;
    if (stage === "upload") return <button className="btn btn-primary" disabled={!portal || !data.session_valid || !items.length} onClick={() => setDialog({ kind: "upload" })}><Icon name="upload" /> Upload to the portal</button>;
    if (stage === "gstr2b") {
      return (
        <>
          <button className="btn btn-primary" disabled={!portal || !data.session_valid} onClick={() => setDialog({ kind: "pull" })}><Icon name="cloud" /> Pull now</button>
          <button className="btn" disabled={!portal || !data.session_valid || checking} onClick={regenerate}><Icon name="refresh" /> Regenerate GSTR-2B</button>
        </>
      );
    }
    if (stage === "claim") {
      return (
        <>
          <button className="btn btn-primary" disabled={!canAct || items.every((i) => i.late)} onClick={() => setDialog({ kind: "claimAll" })}><Icon name="check" /> Claim all ready</button>
          {lateRows.length > 0 && <button className="btn" disabled={!canAct} onClick={() => setDialog({ kind: "late", rows: lateRows })}>Claim {count(lateRows.length)} late</button>}
        </>
      );
    }
    if (stage === "gstr3b") return <Link className="btn" to={shell.link("/gst/gstr3b", { period: data.period })}>Figures to file <Icon name="arrowRight" /></Link>;
    return null;
  };

  return (
    <div className="space-y-5">
      <PageHead title="Claim flow" caption="One return, start to finish: match → decide in IMS → upload → GSTR-2B → claim → GSTR-3B.">
        {gstin && data && <PeriodSelect value={data.period} periods={data.periods} quarterly={data.quarterly} onChange={setPeriod} />}
      </PageHead>
      {gstin && <UploadFollowStrip gstin={gstin} />}

      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: a return is claimed per GSTIN" onPick={shell.setGstin} />}
      {gstin && (
        <>
          <PullsOff boot={boot} note="Download, Upload, Pull now and Regenerate stay off until then." />
          {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
          {!loaded.error && !data && <Message>Loading…</Message>}
          {data && (
            <div className={`space-y-4 transition-opacity ${fresh ? "" : "opacity-60"}`} aria-busy={!fresh}>
              {data.asked && (
                <p className="flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-400" role="status">
                  <Icon name="alert" className="h-3.5 w-3.5 shrink-0" />
                  <span>{periodLabel(data.asked)} has no return here: showing {label}, the nearest one.</span>
                </p>
              )}
              {!data.session_valid && pullsOn(boot) && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
                  <p><span className="font-semibold">No portal session.</span> Download, upload and pull need an OTP login for {gstin}.</p>
                  <button className="btn" disabled={!boot.can_act || !ref} onClick={() => setDialog({ kind: "otp" })}><Icon name="key" /> OTP login</button>
                </div>
              )}

              <ol className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6" aria-label="Steps of the return">
                {data.stages.map((s, n) => (
                  <li key={s.key}>
                    <StepCard n={n + 1} stage={s.key} left={s.count} tax={s.tax} active={stage === s.key} state={stateOf(s.key, data)} onPick={() => set({ stage: s.key, part: "" })} />
                  </li>
                ))}
              </ol>

              <section className="card overflow-hidden" aria-labelledby="flow-step">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
                  <div className="min-w-0 max-w-3xl">
                    <h2 id="flow-step" className="font-semibold tracking-tight">{STAGE[stage].label} · {label}</h2>
                    <p className="mt-0.5 text-sm text-ink-3">{STAGE[stage].what}</p>
                    {stage === "gstr2b" && <TwoB data={data} />}
                    {stage === "gstr3b" && <ThreeB data={data} />}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">{stepActions()}</div>
                </div>
                <div className="space-y-2 p-3">
                  {stage === "match" && staged.length > 0 && (
                    <CountChips<Part> label="Narrow the rows" value={part} onChange={(k) => set({ part: k })}
                      chips={[
                        { key: "docs", label: "Supplier documents with no bill", count: staged.filter((i) => !i.bill).length, tone: "warn", title: "Match each to its bill, or book the bill" },
                        { key: "bills", label: "Bills not on the portal", count: staged.filter((i) => !!i.bill).length, title: "The supplier has not reported them yet: follow up with the supplier" },
                      ]} />
                  )}
                  <DataTable<FlowItem> rows={items} columns={columns} rowKey={(i) => i.key} search={search} searchPlaceholder="Bill, supplier, GSTIN, document"
                    csvName={`claim-flow-${stage}-${gstin}-${data.period}`} actions={actions} resetKey={`${gstin}|${data.period}|${stage}|${part}`}
                    empty={`${STAGE[stage].none}.`} minWidth="60rem"
                    selection={stage === "decide" ? { selected, onChange: setSelected } : undefined} onShown={setShownKeys}
                    rowNote={(i) => (i.doc && refused[i.doc.name] ? <span className="text-rose-700 dark:text-rose-400">Refused: {humanize(refused[i.doc.name])}</span> : null)}
                    onRowClick={(i) => (i.bill ? openBill({ doctype: i.bill.doctype, name: i.bill.name, row: i.bill }) : i.doc ? setDialog({ kind: "match", doc: i.doc }) : undefined)} />
                </div>
              </section>

              {(data.held > 0 || data.elsewhere.length > 0) && (
                <section className="card divide-y divide-line text-sm" aria-label="Not part of this return">
                  <p className="caps px-4 py-2">Not part of this return</p>
                  {data.held > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
                      <span>{count(data.held)} {data.held === 1 ? "bill is" : "bills are"} held: unclaimed for a reason no step names.</span>
                      <button className="btn h-7 px-2 text-xs" aria-pressed={stage === "held"} onClick={() => set({ stage: stage === "held" ? "" : "held" })}>{stage === "held" ? "Back to the steps" : "Show them"}</button>
                    </div>
                  )}
                  {data.elsewhere.map((e) => (
                    <div key={`${e.period}-${e.kind}`} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
                      <span>{count(e.count)} {e.count === 1 ? "bill" : "bills"} {e.kind === "ready" ? `ready for ${periodLabel(e.period)}`
                        : e.kind === "late" ? `missed in a filed return: the late claim goes into ${periodLabel(e.period)}`
                          : `missed in ${periodLabel(e.period)}, which is filed`}.</span>
                      {data.periods.includes(e.period) && <button className="btn h-7 px-2 text-xs" onClick={() => setPeriod(e.period)}>Open {periodLabel(e.period)}</button>}
                    </div>
                  ))}
                </section>
              )}
            </div>
          )}
        </>
      )}

      {dialog?.kind === "match" && <MatchDialog shell={shell} row={dialog.doc} canAct={!!boot.can_act} onClose={() => setDialog(null)} />}
      {dialog?.kind === "decide" && (
        <ActionDialog shell={shell} gstin={gstin} action={dialog.action} rows={dialog.rows} onClose={() => setDialog(null)}
          onDone={(r) => { setRefused(r); setSelected(new Set()); }} />
      )}
      {dialog?.kind === "upload" && <UploadDialog shell={shell} gstin={gstin} onClose={() => setDialog(null)} />}
      {dialog?.kind === "download" && (
        <ConfirmDialog title={`Download IMS · ${gstin}`} confirm="Download from the portal" onClose={() => setDialog(null)}
          run={async () => {
            const result = await imsDownload(gstin);
            shell.notify({ tone: "good", text: result?.message || `IMS of ${gstin} is downloaded and matched to the bills.` });
            shell.refresh();
          }}>
          <p>Fetch the IMS documents of <span className="tabular-nums">{gstin}</span> from the GST portal now, and match them to the bills? This calls the portal with the saved session.</p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "pull" && (
        <ConfirmDialog title={`Pull now · ${gstin}`} confirm="Pull now" onClose={() => setDialog(null)}
          run={async () => {
            await pullNow(gstin);
            shell.notify({ tone: "good", text: `A pull for ${gstin} is queued. Its result shows here when it finishes.` });
            shell.refresh();
          }}>
          <p>Fetch IMS, GSTR-2B and filed GSTR-3B figures for <span className="tabular-nums">{gstin}</span> from the GST portal now, in the background? This calls the portal with the saved session.</p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "regenerate" && <RegenerateDialog shell={shell} data={{ gstin }} check={dialog.check} onClose={() => setDialog(null)} />}
      {dialog?.kind === "otp" && ref && <OtpDialog shell={shell} data={ref} onClose={() => setDialog(null)} />}
      {dialog?.kind === "claimAll" && data && <ClaimReadyDialog shell={shell} gstin={gstin} period={data.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "claim" && data && <ClaimDialog shell={shell} bill={dialog.bill} period={data.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "late" && data && <LateDialog shell={shell} rows={dialog.rows} period={data.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "unclaim" && data && <UnclaimDialog shell={shell} bill={dialog.bill} period={data.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "defer" && <DeferDialog shell={shell} bill={dialog.bill} onClose={() => setDialog(null)} />}
    </div>
  );
}

/** What a step's card says under its count: the state of GSTR-2B or of the return itself. */
function stateOf(stage: FlowStage, data: ClaimFlow): { text: string; tone: "good" | "warn" | "bad" | "muted" } | null {
  if (stage === "gstr2b") {
    const missing = data.gstr2b.filter((m) => m.state === "missing");
    if (missing.length) return { text: `${missing.map((m) => periodLabel(m.month)).join(", ")} not downloaded`, tone: "bad" };
    const waiting = data.gstr2b.filter((m) => m.state === "not due");
    if (waiting.length) return { text: `Comes ${date(waiting[waiting.length - 1].comes)}`, tone: "muted" };
    return { text: "Downloaded", tone: "good" };
  }
  if (stage === "gstr3b") {
    if (data.gstr3b.filed) return { text: data.gstr3b.locked ? "Filed and locked" : "Filed", tone: "good" };
    return data.gstr3b.overdue ? { text: `Overdue since ${date(data.gstr3b.due)}`, tone: "bad" } : { text: `Due ${date(data.gstr3b.due)}`, tone: "muted" };
  }
  return null;
}

const STATE_TEXT = { good: "text-emerald-700 dark:text-emerald-400", warn: "text-amber-700 dark:text-amber-400", bad: "text-rose-700 dark:text-rose-400", muted: "text-ink-3" };

function StepCard({ n, stage, left, tax, active, state, onPick }: {
  n: number; stage: FlowStage; left: number; tax: number; active: boolean; state: ReturnType<typeof stateOf>; onPick: () => void;
}) {
  // Done: nothing left at the step. GSTR-2B is not done while a month that is out is not downloaded, and the last
  // step (what is claimed, not what is left) is done when the return is filed.
  const done = stage === "gstr3b" ? state?.tone === "good" : left === 0 && state?.tone !== "bad";
  return (
    <button type="button" aria-pressed={active} onClick={onPick}
      className={`flex h-full w-full flex-col rounded-xl border px-3 py-2.5 text-left transition-colors ${active ? "border-accent bg-accent/5 ring-1 ring-accent" : "border-line bg-surface hover:bg-sunken/60"}`}>
      <span className="flex items-center gap-1.5 text-xs font-medium text-ink-3">
        <span className={`flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-semibold ${done ? "bg-emerald-600 text-white" : "bg-sunken text-ink-2"}`}>
          {done ? <Icon name="check" className="h-3 w-3" /> : n}
        </span>
        {STAGE[stage].label}
      </span>
      <span className="mt-1.5 text-xl font-semibold tabular-nums tracking-tight">{count(left)}</span>
      <span className="text-xs text-ink-3">{left ? STAGE[stage].left : STAGE[stage].none}{left > 0 && <> · <span className="tabular-nums">{rupees(tax)}</span></>}</span>
      {state && <span className={`mt-1 text-xs font-medium ${STATE_TEXT[state.tone]}`}>{state.text}</span>}
    </button>
  );
}

function TwoB({ data }: { data: ClaimFlow }) {
  return (
    <p className="mt-1.5 flex flex-wrap gap-1.5 text-xs">
      {data.gstr2b.map((m) => (
        <Badge key={m.month} tone={m.state === "downloaded" || m.state === "no data" ? "good" : m.state === "missing" ? "bad" : "muted"}>
          GSTR-2B {periodLabel(m.month)}: {m.state === "downloaded" ? `downloaded${m.downloaded_on ? ` ${date(m.downloaded_on.slice(0, 10))}` : ""}`
            : m.state === "no data" ? "downloaded, no document" : m.state === "missing" ? "out, not downloaded" : `comes ${date(m.comes)}`}
        </Badge>
      ))}
    </p>
  );
}

function ThreeB({ data }: { data: ClaimFlow }) {
  const r = data.gstr3b;
  return (
    <p className="mt-1.5 flex flex-wrap gap-1.5 text-xs">
      <Badge tone={r.filed ? "good" : r.overdue ? "bad" : "muted"}>{r.filed ? "GSTR-3B filed" : r.overdue ? `GSTR-3B overdue since ${date(r.due)}` : `GSTR-3B due ${date(r.due)}`}</Badge>
      {r.locked && <Badge tone="muted" title="A locked return's claims cannot be changed: reopen it on the GSTR-3B page first">Locked</Badge>}
    </p>
  );
}

function columnsFor(open: GstShell["openBill"]): Column<FlowItem>[] {
  const supplier = (i: FlowItem) => i.bill?.supplier_name ?? i.bill?.supplier ?? i.doc?.supplier_name ?? "";
  const gstin = (i: FlowItem) => i.bill?.supplier_gstin ?? i.doc?.supplier_gstin ?? "";
  return [
    { key: "supplier", label: "Supplier", value: supplier, filter: "text",
      render: (i) => <span><span className="block max-w-[16rem] truncate" title={supplier(i)}>{supplier(i) || "—"}</span>{gstin(i) && <span className="block text-xs text-ink-3">{gstin(i)}</span>}</span> },
    { key: "bill", label: "Bill in the books", value: (i) => i.bill?.name ?? "No bill", filter: "text",
      render: (i) => (i.bill
        ? <span><button type="button" className="font-medium text-accent hover:underline" onClick={(e) => { e.stopPropagation(); open({ doctype: i.bill!.doctype, name: i.bill!.name, row: i.bill! }); }}>{i.bill.name}</button>
          <span className="block text-xs text-ink-3">{[i.bill.bill_no, i.bill.bill_date && date(i.bill.bill_date)].filter(Boolean).join(" · ")}</span></span>
        : <Badge tone="warn" title="No bill is linked to the supplier's document">No bill</Badge>) },
    { key: "doc", label: "Supplier's document", value: (i) => i.doc?.bill_no ?? (i.bill?.document ? "Linked" : "Not on the portal"), filter: "text",
      render: (i) => (i.doc
        ? <span><span className="font-medium">{i.doc.bill_no ?? i.doc.name}</span>
          <span className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-ink-3">
            {i.doc.in_ims !== false && <Badge tone={imsTone(i.doc.ims_action)}>{i.doc.ims_action === "No Action" || !i.doc.ims_action ? "Not decided" : i.doc.ims_action}</Badge>}
            {i.doc.month && <span>{periodLabel(i.doc.month)}</span>}
          </span></span>
        : i.bill?.document ? <span className="text-xs text-ink-3">{i.bill.ims_action ? <Badge tone={imsTone(i.bill.ims_action)}>{i.bill.ims_action}</Badge> : "Linked"}{i.bill.period_2b ? ` · GSTR-2B ${periodLabel(i.bill.period_2b)}` : ""}</span>
          : <Badge tone="muted" title="The supplier has not reported it yet, or it is not matched">Not on the portal</Badge>) },
    { key: "tax", label: "ITC", value: (i) => i.tax, amount: true, render: (i) => <Amount value={i.tax} /> },
    { key: "why", label: "Left to do", value: (i) => humanize(i.why ?? ""), filter: "text",
      render: (i) => <span className="block max-w-[26rem] text-xs text-ink-2">{i.late && <Badge tone="warn">Late claim</Badge>} {humanize(i.why ?? "")}</span> },
  ];
}
