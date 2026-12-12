// What to do next, on the overview: the server's open steps grouped by period, periods with something overdue first,
// then those with a return past its due date whose filing status is not known, then the oldest. Each action is headed by its own return or step, with its due date and an "Overdue" badge, and
// the button to the screen that does it.
import { useState } from "react";
import { Link } from "react-router-dom";
import { date } from "../format";
import Icon from "../components/Icon";
import { STATUS_UNKNOWN, getNextActions, type NextAction, type ReadyBoot } from "./api";
import { whenBoot } from "./actions";
import { useGstLoad } from "./fresh";
import { DROPPED_PAGES, HELP, PAGE_LABEL, count, humanize, periodKey, periodLabel, statusUnknownStep, stepBadge } from "./format";
import type { GstShell } from "./GstLayout";
import { CodedText } from "./hints";
import { Badge } from "./ui";

const SHOWN = 8;

interface Group {
  key: string;
  /** The period, or the first of several. */
  period: string | null;
  /** Steps left in several periods (the server collapses one step over its periods): grouped from their first. */
  several: boolean;
  overdue: boolean;
  /** A return of the period is past its due date and its filing status is not known: it may be overdue. */
  unknown: boolean;
  actions: NextAction[];
}

/** Overdue first (2), then a return whose filing status is not known (1), then the rest. */
const urgency = (a: NextAction) => (a.overdue ? 2 : statusUnknownStep(a) ? 1 : 0);
const groupUrgency = (g: Group) => (g.overdue ? 2 : g.unknown ? 1 : 0);

const isSeveral = (a: NextAction) => (a.periods?.length ?? 0) > 1;

/** Periods with something overdue first, then a status not known, then the oldest; in a period the same, then the
 * server's order. A
 * step left in several periods goes under "From <its first period>", never under one period it only starts in. */
function grouped(list: NextAction[]): Group[] {
  const byKey = new Map<string, Group>();
  for (const a of list) {
    const several = isSeveral(a);
    const key = `${several ? "from" : "in"}|${a.period ?? ""}`;
    const group = byKey.get(key) ?? { key, period: a.period, several, overdue: false, unknown: false, actions: [] };
    group.actions.push(a);
    group.overdue ||= !!a.overdue;
    group.unknown ||= statusUnknownStep(a);
    byKey.set(key, group);
  }
  const groups = [...byKey.values()];
  for (const g of groups) g.actions.sort((x, y) => urgency(y) - urgency(x));
  // A period of the GSTIN as a whole (no period) comes last; a period's own steps before those that start in it.
  const at = (g: Group) => (g.period ? periodKey(g.period) : "999999");
  return groups.sort((x, y) => groupUrgency(y) - groupUrgency(x) || at(x).localeCompare(at(y)) || Number(x.several) - Number(y.several));
}

const groupLabel = (g: Group) => (!g.period ? "Not of one period" : g.several ? `From ${periodLabel(g.period)}, several periods` : periodLabel(g.period));

export default function NextActions({ shell, boot, gstin }: { shell: GstShell; boot: ReadyBoot; gstin: string }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getNextActions(gstin || undefined)), `${gstin}|${shell.version}`);
  const [all, setAll] = useState(false);
  // TDS / TCS is no longer part of the GST section.
  const list = (loaded.data ?? []).filter((a) => !DROPPED_PAGES.has(a.key) && !(a.link && DROPPED_PAGES.has(a.link.page)));
  const groups = grouped(list);
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? g;
  const overdue = list.filter((a) => a.overdue).length;
  const limit = all ? list.length : SHOWN;
  // Where each group starts in the whole list: actions are numbered across groups.
  const starts = groups.map((_, i) => groups.slice(0, i).reduce((t, g) => t + g.actions.length, 0));
  return (
    <section className="card overflow-hidden" aria-labelledby="next-title">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 id="next-title" className="text-lg font-semibold tracking-tight">What to do next</h2>
          <p className="text-xs text-ink-3">
            By period: anything overdue first, then returns whose filing status is not known, then the oldest period. Each
            button opens the screen that does it.
          </p>
        </div>
        {loaded.data && list.length > 0 && (
          <span className="text-sm tabular-nums text-ink-3">
            {count(list.length)} to do{overdue > 0 && <span className="font-medium text-rose-700 dark:text-rose-400"> · {count(overdue)} overdue</span>}
          </span>
        )}
      </div>
      {loaded.error && <p className="px-4 py-4 text-sm text-rose-700 dark:text-rose-400">The next steps could not be loaded: {loaded.error}</p>}
      {!loaded.error && !loaded.data && <p className="px-4 py-4 text-sm text-ink-3">Working out what is next…</p>}
      {loaded.data && list.length === 0 && (
        <p className="flex items-center gap-2 px-4 py-4 text-sm text-emerald-700 dark:text-emerald-400">
          <Icon name="check" /> Nothing to do: every step of every period is done.
        </p>
      )}
      {list.length > 0 && (
        <div className={`divide-y divide-line transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {groups.map((g, n) => {
            const start = starts[n];
            const shown = g.actions.slice(0, Math.max(0, limit - start));
            if (!shown.length) return null;
            return (
              <section key={g.key} aria-label={groupLabel(g)}>
                <div className="flex flex-wrap items-center gap-2 bg-sunken/50 px-4 py-1.5">
                  <h3 className="text-sm font-semibold tracking-tight">{groupLabel(g)}</h3>
                  {g.overdue && <Badge tone="bad">Overdue</Badge>}
                  {!g.overdue && g.unknown && <Badge tone="warn" title={HELP[STATUS_UNKNOWN]}>Filing status not known</Badge>}
                  <span className="text-xs tabular-nums text-ink-3">{count(g.actions.length)} to do</span>
                </div>
                <ol className="divide-y divide-line">
                  {shown.map((a, i) => (
                    <ActionItem key={`${a.gstin}|${a.period}|${a.key}`} action={a} index={start + i} shell={shell}
                      state={state(a.gstin)} showGstin={!gstin && boot.gstins.length > 1} />
                  ))}
                </ol>
              </section>
            );
          })}
        </div>
      )}
      {list.length > SHOWN && (
        <button className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken" onClick={() => setAll(!all)}>
          {all ? "Show the first few" : `Show all ${count(list.length)}`}
        </button>
      )}
    </section>
  );
}

function ActionItem({ action: a, index, shell, state, showGstin }: {
  action: NextAction; index: number; shell: GstShell; state: string; showGstin: boolean;
}) {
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
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <h4 className="font-medium">
            {humanize(a.title)}
            {a.count > 0 && <span className="ml-1.5 font-normal tabular-nums text-ink-3">· {count(a.count)}</span>}
          </h4>
          <Badge tone={stepBadge(a)[1]} title={statusUnknownStep(a) ? HELP[STATUS_UNKNOWN] : undefined}>{stepBadge(a)[0]}</Badge>
          {a.overdue && <Badge tone="bad">Overdue</Badge>}
          {a.due_date && (
            <span className={`text-xs ${a.overdue ? "font-medium text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>
              {many ? `${periodLabel(many[0])} due` : "due"} {date(a.due_date)}
            </span>
          )}
        </div>
        <p className="mt-0.5 text-xs text-ink-3">
          {showGstin && <>{state} · <span className="tabular-nums">{a.gstin}</span></>}
          {many && <>{showGstin ? " · " : ""}{periodLabel(many[0])} – {periodLabel(many[many.length - 1])} ({count(many.length)} periods)</>}
        </p>
        {a.detail && <p className="mt-0.5 text-sm text-ink-2"><CodedText text={a.detail} /></p>}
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
