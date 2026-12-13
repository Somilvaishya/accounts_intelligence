// Reconciliations: for one GSTIN and one month (the last of the period chosen in the top bar), the statements an auditor
// asks for, each a walk: the start figure, what is added and taken off, the end figure, and the difference nothing
// explains. Green when nil (within a rupee); red with a difference; amber when a figure is not known, saying why. A
// statement that is nil stays folded; every line's figure opens its documents.
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { Message } from "../../Layout";
import { getReconciliations, type ReconStatement } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { useGstLoad } from "../../gst/fresh";
import { count, humanize, isPeriod, periodLabel, rupees, shiftPeriod, taxOf, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { Badge, GstinChooser, PageHead, oneGstin } from "../../gst/ui";
import { WalkTable, isNil, lineSign, pickDrill, shownHeads, type WalkRow } from "../../gst/Walk";

const STATE: Record<ReconStatement["state"], [Tone, string]> = {
  nil: ["good", "Nil"],
  difference: ["bad", "Difference"],
  not_known: ["warn", "Not known"],
};

export default function Reconciliations() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  // A link's period (Month close's step), else the last month of the period chosen at the top, else last month's return
  // (the one being prepared).
  const [params] = useSearchParams();
  const ownPeriod = isPeriod(params.get("period")) ? params.get("period")! : "";
  const period = ownPeriod || shell.month || (boot ? shiftPeriod(boot.latest_period, -1) : undefined);
  const loaded = useGstLoad(() => (gstin ? whenBoot(shell, () => getReconciliations(gstin, period)) : new Promise<never>(() => {})),
    `${gstin}|${period}|${shell.version}|${!!boot}`);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const answer = loaded.data;
  const list: ReconStatement[] = !answer ? [] : Array.isArray(answer) ? answer : answer.statements ?? [];
  const shown = (answer && !Array.isArray(answer) ? answer.period : null) || period || null;
  const n = (s: ReconStatement["state"]) => list.filter((x) => x.state === s).length;

  return (
    <div className="space-y-4">
      <PageHead title="Reconciliations" month={ownPeriod ? null : shown} monthWhy="last month's return"
        filters={[ownPeriod && { key: "period", label: <>Period: {periodLabel(ownPeriod)}</>, params: ["period", "quarter"], title: "The period chosen at the top" }]}
        caption={<>Each statement walks from one figure to another and ends at the difference nothing explains{shown ? <> · {periodLabel(shown)}</> : null}</>} />
      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: each statement is of one GSTIN" onPick={shell.setGstin} />}
      {gstin && loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {gstin && !loaded.error && !answer && <Message>Working out the statements…</Message>}
      {answer && !list.length && <Message>No statement for this month yet.</Message>}
      {list.length > 0 && (
        <>
          <p className="text-sm text-ink-2" role="status">
            {count(list.length)} statements
            {n("nil") > 0 && <> · <span className="font-medium text-emerald-700 dark:text-emerald-400">{count(n("nil"))} nil</span></>}
            {n("difference") > 0 && <> · <span className="font-medium text-rose-700 dark:text-rose-400">{count(n("difference"))} with a difference</span></>}
            {n("not_known") > 0 && <> · <span className="font-medium text-amber-700 dark:text-amber-400">{count(n("not_known"))} not known</span></>}
          </p>
          <div className={`space-y-3 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
            {list.map((s) => <Statement key={s.key} s={s} />)}
          </div>
        </>
      )}
    </div>
  );
}

function Statement({ s }: { s: ReconStatement }) {
  const [tone, word] = STATE[s.state] ?? ["muted", s.state];
  // Only a difference opens by itself: a nil statement and one not known (its why shows) stay folded.
  const [open, setOpen] = useState(s.state === "difference");
  const unexplained = s.unexplained ?? {};
  const nil = s.state === "nil" || (s.state !== "not_known" && isNil(unexplained));
  const docs = (n: number | null | undefined) => (n ? `${count(n)} ${n === 1 ? "document" : "documents"}` : "");
  const rows: WalkRow[] = [
    { key: "start", label: humanize(s.start?.label) || "Start", heads: s.start?.heads ?? null, drill: pickDrill(s.start?.drill), tone: "start" },
    ...(s.lines ?? []).map((l, i): WalkRow => ({
      key: l.key ?? `l${i}`, sign: lineSign(l), label: humanize(l.label), note: [l.note ? humanize(l.note) : "", docs(l.count)].filter(Boolean).join(" · ") || undefined,
      heads: shownHeads(l), drill: pickDrill(l.drill), tone: lineSign(l) === "Add" ? "add" : "less",
    })),
    { key: "end", label: humanize(s.end?.label) || "End", heads: s.end?.heads ?? null, drill: pickDrill(s.end?.drill), tone: "end" },
    {
      key: "unexplained", label: "Unexplained difference", heads: s.state === "not_known" ? null : unexplained,
      tone: s.state === "not_known" ? "unknown" : nil ? "nil" : "bad",
    },
  ];
  return (
    <section className="card overflow-hidden" aria-labelledby={`recon-${s.key}`}>
      <button type="button" className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left hover:bg-sunken/40" onClick={() => setOpen(!open)}
        aria-expanded={open}>
        <h2 id={`recon-${s.key}`} className="min-w-0 flex-1 font-semibold tracking-tight">{humanize(s.title)}</h2>
        <Badge tone={tone}>{word}</Badge>
        <span className={`text-sm font-semibold tabular-nums ${s.state === "not_known" ? "text-amber-700 dark:text-amber-400" : nil ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400"}`}>
          {s.state === "not_known" ? "—" : rupees(taxOf(unexplained))}
        </span>
        <Icon name="chevronDown" className={`h-4 w-4 shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {s.why && (
        <p className={`border-t border-line px-4 py-2 text-sm ${s.state === "nil" ? "text-ink-2" : s.state === "difference" ? "text-rose-800 dark:text-rose-300" : "text-amber-800 dark:text-amber-300"}`}>
          {humanize(s.why)}
        </p>
      )}
      {open && (
        <div className="border-t border-line">
          <WalkTable rows={rows} label={humanize(s.title)} />
        </div>
      )}
    </section>
  );
}
