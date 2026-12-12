// Whether GST is in order, first on the overview: one sentence, then each reason it is not (returns overdue, statuses
// not known, red issues, ITC lost, reversals to book, data missing), each with the screen that deals with it.
import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import { getVerdict, type Verdict as VerdictData, type VerdictLine } from "./api";
import { whenBoot } from "./actions";
import { useGstLoad } from "./fresh";
import { PAGE_LABEL, count, keptLink, rupees } from "./format";
import type { GstShell } from "./GstLayout";
import { CodedText } from "./hints";
import { Figure, drillOf } from "./Breakup";

export default function Verdict({ shell, gstin, compact = false }: { shell: GstShell; gstin: string; compact?: boolean }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getVerdict(gstin || undefined)), `${gstin}|${shell.version}`);
  if (loaded.error) {
    return (
      <section className="card px-4 py-3 text-sm text-ink-2" aria-label="Is GST in order">
        Whether GST is in order could not be worked out: <span className="text-rose-700 dark:text-rose-400">{loaded.error}</span>
      </section>
    );
  }
  if (!loaded.data) {
    return <section className="card px-4 py-3 text-sm text-ink-3" aria-label="Is GST in order">Checking whether GST is in order…</section>;
  }
  return <VerdictView verdict={loaded.data} shell={shell} loading={loaded.loading} compact={compact} />;
}

/** The verdict as the server gave it. `compact`: one line, its reasons folded under "Why". */
export function VerdictView({ verdict: v, shell, loading = false, compact = false }: {
  verdict: VerdictData; shell: GstShell; loading?: boolean; compact?: boolean;
}) {
  const [open, setOpen] = useState(!compact);
  const lines = v.lines ?? [];
  const tone = v.in_order
    ? "border-emerald-200 bg-emerald-50/70 text-emerald-950 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-100"
    : "border-rose-200 bg-rose-50/60 text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100";
  return (
    <section className={`overflow-hidden rounded-xl border ${tone} transition-opacity ${loading ? "opacity-60" : ""}`} aria-labelledby="verdict-title">
      <div className={`flex items-start gap-3 px-4 ${compact ? "py-2.5" : "py-3"}`}>
        <Icon name={v.in_order ? "check" : "alert"} className={`mt-0.5 shrink-0 ${compact ? "h-4 w-4" : "h-5 w-5"}`} />
        <div className="min-w-0 flex-1">
          <h2 id="verdict-title" className={`${compact ? "inline text-sm" : "text-lg"} font-semibold tracking-tight`}>
            {v.in_order ? "GST is in order" : "GST is not in order"}
          </h2>
          {compact ? <span className="text-sm"> · <CodedText text={v.summary.replace(/^Not in order:\s*/i, "")} /></span>
            : <p className="text-sm"><CodedText text={v.summary} /></p>}
        </div>
        {compact && lines.length > 0 && (
          <button type="button" className="shrink-0 text-xs font-medium underline decoration-dotted underline-offset-2 hover:no-underline"
            aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? "Hide why" : "Why"}
          </button>
        )}
      </div>
      {open && lines.length > 0 && (
        <ul className="divide-y divide-line border-t border-line bg-surface text-ink">
          {lines.map((l, i) => <Line key={`${l.text}|${i}`} line={l} shell={shell} />)}
        </ul>
      )}
    </section>
  );
}

function Line({ line: l, shell }: { line: VerdictLine; shell: GstShell }) {
  const dot = l.tone === "red" ? "bg-rose-600 dark:bg-rose-500" : "bg-amber-500";
  const amountDrill = drillOf(l.drill, "amount");
  const link = keptLink(l.link);
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2.5 text-sm">
      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
      <span className="sr-only">{l.tone === "red" ? "Red:" : "Amber:"}</span>
      <span className="min-w-0 flex-1 basis-56"><CodedText text={l.text} /></span>
      {(l.count != null || l.amount != null) && (
        <span className="shrink-0 font-semibold tabular-nums">
          {l.count != null && count(l.count)}
          {l.count != null && l.amount != null && " · "}
          {l.amount != null && (amountDrill ? <Figure drill={amountDrill} shown={l.amount} label={l.text}>{rupees(l.amount)}</Figure> : rupees(l.amount))}
        </span>
      )}
      {link && (
        <Link className="btn h-7 shrink-0 px-2 text-xs" to={shell.to(link)}>
          Open {PAGE_LABEL[link.page] ?? link.page} <Icon name="arrowRight" className="h-3 w-3" />
        </Link>
      )}
    </li>
  );
}
