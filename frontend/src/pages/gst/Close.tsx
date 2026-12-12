// Month close: for one GSTIN and one GSTR-3B period, every step of closing it, in order, each with its state, how
// many things are left, what they are, and the button to the screen that does it. A quarterly filer's periods are
// quarter-end months only: the server says which period the steps are for. Without a period in the address it
// opens on the oldest period with an overdue step or a return whose filing status is not known (from the next
// actions), else the open one; a period with only data missing never picks it.
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { Message } from "../../Layout";
import {
  STATUS_UNKNOWN, getCloseSteps, getNextActions, type CloseStep, type CloseSteps, type NextAction, type PageLink, type ReadyBoot,
} from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  DROPPED_PAGES, HELP, PAGE_LABEL, count, humanize, isPeriod, periodKey, periodLabel, quarter, statusUnknownStep, stepBadge,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodedText, PullsOff } from "../../gst/hints";
import { Badge, GstinChooser, OneGstinPicker, PageHead, oneGstin } from "../../gst/ui";

/** The oldest period of the GSTIN with an overdue step or a return whose filing status is not known, or null. */
function oldestUrgent(actions: NextAction[], gstin: string) {
  const periods = actions.filter((a) => a.gstin === gstin && (a.overdue || statusUnknownStep(a))).map((a) => a.period).filter(isPeriod);
  return periods.sort((a, b) => periodKey(a).localeCompare(periodKey(b)))[0] ?? null;
}

export default function Close() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const wanted = params.get("period");
  const chosen = isPeriod(wanted) ? wanted : null;
  // No period asked: the oldest one with a return overdue or not known. Only loaded when needed.
  const actions = useGstLoad(
    () => (gstin && !chosen ? whenBoot(shell, () => getNextActions(gstin)) : new Promise<NextAction[]>(() => {})),
    `${gstin}|${!chosen}|${!!boot}`,
  );
  const fallback = !gstin || chosen ? null
    : actions.error ? boot?.latest_period ?? null
      : actions.data && actions.key === `${gstin}|true|${!!boot}` ? oldestUrgent(actions.data, gstin) ?? boot?.latest_period ?? null : null;
  // The server answers a mid-quarter month for its quarter.
  const asked = chosen ?? fallback ?? "";
  const key = `${gstin}|${asked}|${shell.version}|${!!boot}`;
  const loaded = useGstLoad(
    () => (gstin && asked ? whenBoot(shell, () => getCloseSteps(gstin, asked)) : new Promise<CloseSteps>(() => {})),
    key,
  );
  const data = loaded.data?.gstin === gstin ? loaded.data : undefined;
  // Loaded for what is asked now: until then `data` is the previous period's.
  const fresh = loaded.key === key && !loaded.loading;

  // The server answered for the quarter of a mid-quarter month (or the period was chosen here by default): the
  // address shows that period too, so the picker and the steps agree. Only on an answer to what is asked now, never
  // on the previous period's, which would send the picker back.
  useEffect(() => {
    if (!fresh || !data || (data.period === asked && chosen)) return;
    setParams((p) => {
      const n = new URLSearchParams(p);
      n.set("period", data.period);
      return n;
    }, { replace: true });
  }, [fresh, data, asked, chosen, setParams]);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const setPeriod = (p: string) => setParams((old) => {
    const n = new URLSearchParams(old);
    n.set("period", p);
    return n;
  }, { replace: true });

  return (
    <div className="space-y-5">
      <PageHead title="Month close" caption="Every step of closing a GSTR-3B period, in order. Work from the top: a step's button opens the screen that does it.">
        <OneGstinPicker boot={boot} value={gstin} onChange={shell.setGstin} noIsd />
        {gstin && asked && (
          <PeriodSelect value={fresh && data ? data.period : asked} periods={data?.periods ?? []} quarterly={!!data?.quarterly} onChange={setPeriod} />
        )}
      </PageHead>

      {!gstin && <Chooser shell={shell} boot={boot} />}
      {gstin && (
        <>
          {!asked && !actions.error && <Message>Finding the oldest period with a return overdue or not known…</Message>}
          {loaded.error && <Message tone="error">{loaded.error}</Message>}
          {asked && !loaded.error && !data && <Message>Loading…</Message>}
          {data && !loaded.error && (
            <div className={`space-y-4 transition-opacity ${fresh ? "" : "opacity-60"}`} aria-busy={!fresh}>
              <Summary boot={boot} data={data} quarterly={!!data.quarterly} />
              <Stepper steps={data.steps} shell={shell} quarterly={!!data.quarterly} />
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** Month close works on one GSTIN: pick one, seeing which have something to do. */
function Chooser({ shell, boot }: { shell: GstShell; boot: ReadyBoot }) {
  const next = useGstLoad(() => whenBoot(shell, () => getNextActions()), `all|${shell.version}`);
  const left = (g: string) => next.data?.filter((a) => a.gstin === g).length;
  return (
    <GstinChooser boot={boot} noIsd title="Pick a GSTIN to close its period" onPick={shell.setGstin}
      note={(g) => {
        const n = left(g);
        if (n === undefined) return next.error ? null : <span className="text-ink-3">…</span>;
        return n ? <Badge tone="warn">{count(n)} to do</Badge> : <Badge tone="good">Nothing to do</Badge>;
      }} />
  );
}

/** The GSTIN's GSTR-3B periods as the server lists them (quarter-end months for a quarterly filer), newest
 * first; the arrows step to the period before or after. */
function PeriodSelect({ value, periods, quarterly, onChange }: { value: string; periods: string[]; quarterly: boolean; onChange: (p: string) => void }) {
  const options = [...periods];
  if (value && !options.includes(value)) options.push(value);
  options.sort((a, b) => periodKey(b).localeCompare(periodKey(a)));
  const at = options.indexOf(value);
  const label = (p: string) => (quarterly ? `${quarter(p).label} (quarter)` : periodLabel(p));
  return (
    <div className="flex items-center gap-1">
      <button className="btn h-8 w-8 justify-center px-0" disabled={at < 0 || at >= options.length - 1} onClick={() => onChange(options[at + 1])}
        aria-label="Period before" title="Period before">
        <Icon name="chevronLeft" />
      </button>
      <select className="field" value={value} onChange={(e) => onChange(e.target.value)} aria-label="GSTR-3B period">
        {options.map((p) => <option key={p} value={p}>{label(p)}</option>)}
      </select>
      <button className="btn h-8 w-8 justify-center px-0" disabled={at <= 0} onClick={() => onChange(options[at - 1])}
        aria-label="Period after" title="Period after">
        <Icon name="chevronRight" />
      </button>
    </div>
  );
}

function Summary({ boot, data, quarterly }: { boot: ReadyBoot; data: CloseSteps; quarterly: boolean }) {
  const state = boot.gstins.find((g) => g.gstin === data.gstin)?.state ?? data.gstin;
  const counted = data.steps.filter((s) => s.state !== "na");
  const na = data.steps.length - counted.length;
  const done = counted.filter((s) => s.state === "done").length;
  const share = counted.length ? Math.round((done / counted.length) * 100) : 100;
  const allDone = counted.length > 0 && done === counted.length;
  // Not shown filed, and its filing status not checked since the due date: not known to be open.
  const unknown = !data.filed && data.steps.some((s) => s.key === "filed" && statusUnknownStep(s));
  return (
    <section className="card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold tracking-tight">
            GSTR-3B {quarterly ? quarter(data.period).label : periodLabel(data.period)}
          </h2>
          <p className="text-sm text-ink-2">{state} · <span className="tabular-nums">{data.gstin}</span>{quarterly ? " · files quarterly" : ""}</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={data.filed ? "good" : "warn"} title={unknown ? HELP[STATUS_UNKNOWN] : undefined}>
            {data.filed ? "Filed" : unknown ? "Filing status not known" : "Open: not filed yet"}
          </Badge>
          {data.locked && <Badge tone="muted"><Icon name="lock" className="h-3 w-3" /> Locked</Badge>}
        </div>
      </div>
      <div className="mt-3">
        <div className="flex items-baseline justify-between text-xs text-ink-3">
          <span>
            {count(done)} of {count(counted.length)} steps done
            {na > 0 && <> · {count(na)} not applicable</>}
          </span>
          <span className="tabular-nums">{share}%</span>
        </div>
        <div className="mt-1 h-2 overflow-hidden rounded-full bg-sunken" role="progressbar" aria-valuenow={share} aria-valuemin={0} aria-valuemax={100}
          aria-label="Steps done">
          <div className={`h-full rounded-full ${allDone ? "bg-emerald-500" : "bg-accent"}`} style={{ width: `${share}%` }} />
        </div>
      </div>
      {allDone && (
        <p className="mt-3 flex items-center gap-2 text-sm text-emerald-700 dark:text-emerald-400">
          <Icon name="check" /> Every step is done{data.locked ? ": the period is closed and locked." : "."}
        </p>
      )}
    </section>
  );
}

const CIRCLE: Record<CloseStep["state"], string> = {
  done: "bg-emerald-600 text-white dark:bg-emerald-500",
  todo: "bg-surface text-amber-700 ring-2 ring-amber-400 dark:text-amber-300 dark:ring-amber-500/60",
  blocked: "bg-rose-600 text-white dark:bg-rose-500",
  missing: "bg-surface text-rose-700 ring-2 ring-rose-400 dark:text-rose-300 dark:ring-rose-500/60",
  na: "bg-sunken text-ink-3",
};

/** Two links to the same screen with the same query: a step's part that repeats its main link gets no button of its
 * own, its count goes on the main one. */
const paramsKey = (params: PageLink["params"]) =>
  JSON.stringify(Object.entries(params ?? {}).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, String(v)]).sort());
const sameLink = (a: PageLink, b: PageLink) => a.page === b.page && paramsKey(a.params) === paramsKey(b.params);
const mainCount = (s: CloseStep) => (s.link ? s.links?.find((l) => sameLink(l, s.link!))?.count : undefined);

/** "115 documents to decide" with its count 115 → "Documents to decide": the count shows beside it. */
function partLabel(l: { label: string; count?: number }) {
  const text = humanize(l.label);
  if (l.count == null || !text.startsWith(`${l.count} `)) return text;
  const rest = text.slice(String(l.count).length + 1);
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}

function Pill({ value, light = false }: { value: number; light?: boolean }) {
  return (
    <span className={`min-w-[1.25rem] rounded-full px-1.5 text-center text-[11px] font-semibold tabular-nums ${light ? "bg-white/25" : "bg-black/5 dark:bg-white/10"}`}>
      {count(value)}
    </span>
  );
}

/** Pages that narrow their rows to the `period` of the step that opened them; `quarter=1` tells them a quarterly
 * filer's period is the whole quarter. */
const PERIOD_PAGES = new Set<string>(["reversals", "jobwork", "isd", "tdstcs", "suppliers"]);

/** Steps whose title is a word of the section's own, with a line of help. */
const STEP_HELP: Record<string, string> = { tieout: HELP["Tie-out"] };

function Stepper({ steps: all, shell, quarterly }: { steps: CloseStep[]; shell: GstShell; quarterly: boolean }) {
  // TDS / TCS is no longer part of the GST section: no step leads to it.
  const steps = all.filter((s) => !DROPPED_PAGES.has(s.key) && !(s.link && DROPPED_PAGES.has(s.link.page)))
    .map((s) => ({ ...s, links: s.links?.filter((l) => !DROPPED_PAGES.has(l.page)) }));
  const next = steps.find((s) => s.state !== "done" && s.state !== "na");
  const to = (l: PageLink) => shell.to(quarterly && l.params.period && PERIOD_PAGES.has(l.page) ? { ...l, params: { ...l.params, quarter: "1" } } : l);
  if (!steps.length) return <Message>No step applies to this period yet.</Message>;
  return (
    <ol className="space-y-0" aria-label="Steps">
      {steps.map((s, i) => {
        const isNext = s === next;
        const last = i === steps.length - 1;
        return (
          <li key={s.key} className={`relative flex gap-3 sm:gap-4 ${last ? "" : "pb-4"}`} aria-current={isNext ? "step" : undefined}>
            {!last && <span className="absolute bottom-0 left-4 top-9 w-px bg-line" aria-hidden="true" />}
            <span className={`relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold tabular-nums ${
              isNext ? "bg-accent text-white ring-4 ring-accent/20" : statusUnknownStep(s) ? CIRCLE.todo : CIRCLE[s.state] ?? CIRCLE.na}`}>
              {s.state === "done" ? <Icon name="check" className="h-4 w-4" /> : s.number ?? i + 1}
            </span>
            <div className={`min-w-0 flex-1 rounded-xl border p-3 sm:p-4 ${
              isNext ? "border-accent/40 bg-accent-soft/30" : s.state === "na" ? "border-line bg-surface/60" : "border-line bg-surface"}`}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 basis-56">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className={`font-semibold tracking-tight ${s.state === "na" ? "text-ink-3" : ""} ${STEP_HELP[s.key] ? "cursor-help" : ""}`}
                      title={STEP_HELP[s.key]}>
                      {humanize(s.title)}
                    </h3>
                    <Badge tone={stepBadge(s)[1]} title={statusUnknownStep(s) ? HELP[STATUS_UNKNOWN] : undefined}>
                      {stepBadge(s)[0]}{s.count > 0 && s.state !== "done" && s.state !== "na" && !statusUnknownStep(s) ? ` · ${count(s.count)}` : ""}
                    </Badge>
                    {isNext && <span className="text-xs font-semibold uppercase tracking-wide text-accent">Next</span>}
                  </div>
                  {s.detail && <p className="mt-1 text-sm text-ink-2"><CodedText text={s.detail} /></p>}
                  {s.key === "portal" && s.state === "missing" && <div className="mt-2"><PullsOff boot={shell.boot} /></div>}
                </div>
                {s.state !== "na" && (s.link || !!s.links?.length) && (
                  <div className="flex flex-wrap items-center gap-2">
                    {s.link && (
                      <Link className={isNext ? "btn-primary" : "btn"} to={to(s.link)}>
                        {s.state === "done" ? "View in" : "Open"} {PAGE_LABEL[s.link.page] ?? s.link.page}
                        {/* The part the main link opens, when the step has several: its count on the button. */}
                        {mainCount(s) != null && <Pill value={mainCount(s)!} light={isNext} />}
                        <Icon name="arrowRight" className="h-3.5 w-3.5" />
                      </Link>
                    )}
                    {s.links?.filter((l) => !(s.link && sameLink(l, s.link))).map((l) => (
                      <Link key={`${l.page}|${l.label}`} className="btn" to={to(l)}>
                        {partLabel(l)} {l.count != null && <Pill value={l.count} />} <Icon name="arrowRight" className="h-3.5 w-3.5" />
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
