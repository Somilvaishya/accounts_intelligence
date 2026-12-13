// The Dashboard's compliance calendar (api.compliance_calendar, loaded once by the layout and shared with the top bar's
// counts): "Now" — the open duty due soonest, with its button;
// the next dates in a strip; and every duty by cycle (monthly, quarterly, half-yearly, yearly), each a step with its
// state, due date, open count, what to do, a link to the page that does it and its help.
import { useState } from "react";
import { Link } from "react-router-dom";
import Icon, { type IconName } from "../components/Icon";
import type { ComplianceCalendar, Duty, DutyCycle, DutyState } from "./api";
import { count, humanize } from "./format";
import type { GstShell } from "./GstLayout";

const CYCLES: [DutyCycle, string][] = [
  ["monthly", "Monthly"],
  ["quarterly", "Quarterly"],
  ["half_yearly", "Half-yearly"],
  ["yearly", "Yearly"],
  // Notices, orders and applications with a due date: shown only when there is one.
  ["notices", "Notices"],
];

const STATE_LOOK: Record<DutyState, { icon: IconName; label: string; cls: string }> = {
  overdue: { icon: "alert", label: "Overdue", cls: "text-rose-600 dark:text-rose-400" },
  due: { icon: "pulse", label: "Due", cls: "text-amber-600 dark:text-amber-400" },
  unknown: { icon: "alert", label: "Not known", cls: "text-amber-700 dark:text-amber-400" },
  done: { icon: "check", label: "Done", cls: "text-emerald-600 dark:text-emerald-400" },
  not_yet: { icon: "calendar", label: "Not yet", cls: "text-ink-3" },
  info: { icon: "calendar", label: "Date to keep", cls: "text-sky-600 dark:text-sky-400" },
  na: { icon: "more", label: "Not applicable", cls: "text-ink-3" },
};

const OPEN: DutyState[] = ["overdue", "due"];

/** Days from today to the due date: "in 4 days", "today", "8 days late". */
function when(due: string | null, today: string): string {
  if (!due) return "";
  const days = Math.round((Date.parse(due) - Date.parse(today)) / 86400000);
  if (days === 0) return "today";
  if (days > 0) return `in ${days} ${days === 1 ? "day" : "days"}`;
  return `${-days} ${days === -1 ? "day" : "days"} late`;
}

function dueLabel(due: string | null): string {
  if (!due) return "";
  return new Date(due).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

/** What a set of duties says in a few words, never "done" unless every one that applies is known done: dates to keep
 * (not tracked), not yet and not applicable are none of them. */
function summary(duties: Duty[]): { text: string; tone: string } {
  const n = (state: DutyState) => duties.filter((d) => d.state === state).length;
  const open = n("overdue") + n("due");
  const parts = [
    open && `${open} open`,
    n("unknown") && `${n("unknown")} not known`,
    n("info") && `${n("info")} ${n("info") === 1 ? "date" : "dates"} to keep`,
    n("not_yet") && `${n("not_yet")} not yet`,
  ].filter(Boolean) as string[];
  const applicable = duties.filter((d) => !["info", "na", "not_yet"].includes(d.state));
  if (!parts.length && applicable.length && applicable.every((d) => d.state === "done")) return { text: "all done", tone: "text-emerald-700 dark:text-emerald-400" };
  const tone = n("overdue") ? "text-rose-600 dark:text-rose-400" : open || n("unknown") ? "text-amber-700 dark:text-amber-400" : "text-ink-3";
  return { text: parts.join(" · ") || "nothing to do", tone };
}

export default function Calendar({ shell, gstin }: { shell: GstShell; gstin: string }) {
  const loaded = shell.calendar;
  const [cycle, setCycle] = useState<DutyCycle>("monthly");
  const data = loaded.data;
  if (loaded.error) return <div className="card px-4 py-3 text-sm text-rose-700 dark:text-rose-400">The compliance calendar could not load: {loaded.error}</div>;
  if (!data) return <div className="card px-4 py-3 text-sm text-ink-3">Working out what is due…</div>;
  const showGstin = !gstin && new Set(data.items.map((d) => d.gstin)).size > 1;
  return (
    <div className={`space-y-3 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
      <Now shell={shell} data={data} showGstin={showGstin} />
      <Upcoming shell={shell} data={data} showGstin={showGstin} />
      <Cycles shell={shell} data={data} cycle={cycle} setCycle={setCycle} showGstin={showGstin} />
    </div>
  );
}

function Now({ shell, data, showGstin }: { shell: GstShell; data: ComplianceCalendar; showGstin: boolean }) {
  const now = data.now;
  if (!now) {
    const all = summary(data.items);
    return (
      <section className="card flex items-center gap-3 px-4 py-3">
        <Icon name={all.text === "all done" ? "check" : "calendar"} className={`h-5 w-5 ${all.text === "all done" ? "text-emerald-600" : "text-ink-3"}`} />
        <p className="text-sm">
          <span className="font-semibold">Nothing open with a due date.</span>{" "}
          <span className={all.tone}>{all.text === "all done" ? "Every duty that applies is done." : `Below: ${all.text}.`}</span>
        </p>
      </section>
    );
  }
  const late = now.state === "overdue";
  return (
    <section className={`card border-l-4 px-4 py-3 ${late ? "border-l-rose-500" : "border-l-amber-500"}`} aria-label="Due now">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="caps">Now</p>
          <h2 className="mt-0.5 text-lg font-semibold tracking-tight">
            {now.title}{now.period ? <span className="font-normal text-ink-3"> · {now.period}</span> : null}
          </h2>
          <p className={`text-sm font-medium ${late ? "text-rose-700 dark:text-rose-400" : "text-amber-700 dark:text-amber-400"}`}>
            Due {dueLabel(now.due_date)} · {when(now.due_date, data.today)}{showGstin ? <span className="text-ink-3"> · {now.gstin}</span> : null}
          </p>
          {now.detail && <p className="mt-1 max-w-3xl text-sm text-ink-2">{humanize(now.detail)}</p>}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button type="button" className="btn" onClick={() => shell.openHelp(now.help)}><Icon name="book" className="h-4 w-4" /> How</button>
          {now.link && <Link className="btn-primary" to={shell.to(now.link)}>Open <Icon name="arrowRight" className="h-4 w-4" /></Link>}
        </div>
      </div>
    </section>
  );
}

function Upcoming({ shell, data, showGstin }: { shell: GstShell; data: ComplianceCalendar; showGstin: boolean }) {
  // The next dates, one card per duty and date: the same duty of several GSTINs is one card ("3 GSTINs").
  const groups = new Map<string, Duty[]>();
  for (const d of data.items) {
    if (!d.due_date || d.due_date < data.today || !(OPEN.includes(d.state) || d.state === "info")) continue;
    if (data.now && d.key === data.now.key && d.gstin === data.now.gstin) continue;
    const key = `${d.key}|${d.due_date}|${d.period ?? ""}`;
    groups.set(key, [...(groups.get(key) ?? []), d]);
  }
  const next = [...groups.values()].sort((a, b) => (a[0].due_date! < b[0].due_date! ? -1 : 1)).slice(0, 6);
  if (!next.length) return null;
  return (
    <section className="flex gap-2 overflow-x-auto pb-1" aria-label="Next due dates">
      {next.map((group) => {
        const d = group[0];
        const who = group.length > 1 ? `${group.length} GSTINs` : showGstin ? d.gstin : null;
        return (
          <button key={`${d.key}|${d.due_date}|${d.period}`} type="button" onClick={() => shell.openHelp(d.help)}
            className="card shrink-0 px-3 py-2 text-left hover:border-accent" title={d.detail ?? undefined}>
            <span className="block text-xs text-ink-3">{dueLabel(d.due_date)} · {when(d.due_date, data.today)}</span>
            <span className="block text-sm font-medium">{d.title}</span>
            <span className="block text-xs text-ink-3">{[d.period, who].filter(Boolean).join(" · ")}</span>
          </button>
        );
      })}
    </section>
  );
}

function Cycles({ shell, data, cycle, setCycle, showGstin }: {
  shell: GstShell; data: ComplianceCalendar; cycle: DutyCycle; setCycle: (c: DutyCycle) => void; showGstin: boolean;
}) {
  const duties = data.items.filter((d) => d.cycle === cycle);
  return (
    <section className="card overflow-hidden" aria-label="Compliance calendar">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
        <h2 className="font-semibold tracking-tight">Compliance calendar</h2>
        <div role="tablist" aria-label="Cycle" className="flex gap-1 overflow-x-auto">
          {CYCLES.filter(([key]) => key !== "notices" || cycle === key || data.items.some((d) => d.cycle === key)).map(([key, label]) => {
            const open = data.items.filter((d) => d.cycle === key && OPEN.includes(d.state));
            const late = open.some((d) => d.state === "overdue");
            return (
              <button key={key} role="tab" aria-selected={cycle === key} type="button" onClick={() => setCycle(key)}
                className={`flex items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-sm ${cycle === key ? "bg-accent text-white" : "text-ink-2 hover:bg-sunken"}`}>
                {label}
                {open.length > 0 && (
                  <span className={`rounded-full px-1.5 text-[10px] font-semibold ${late ? "bg-rose-600 text-white" : "bg-amber-500 text-white"}`}>{open.length}</span>
                )}
              </button>
            );
          })}
        </div>
      </div>
      {!duties.length && <p className="px-4 py-4 text-sm text-ink-3">Nothing in this cycle for the GSTINs shown.</p>}
      {/* One list per GSTIN when several are shown, each numbered in its own order. */}
      {[...new Set(duties.map((d) => d.gstin))].map((g) => {
        const own = duties.filter((d) => d.gstin === g);
        const said = summary(own);
        return (
          <div key={g}>
            {showGstin && (
              <h3 className="flex items-center gap-2 border-b border-line bg-sunken/50 px-4 py-1.5 text-xs font-semibold tabular-nums">
                {g}
                <span className={`font-normal ${said.tone}`}>{said.text}</span>
              </h3>
            )}
            <ol className="divide-y divide-line">
              {own.map((d, i) => <DutyRow key={`${d.gstin}|${d.key}`} shell={shell} duty={d} n={i + 1} today={data.today} showGstin={false} />)}
            </ol>
          </div>
        );
      })}
    </section>
  );
}

function DutyRow({ shell, duty, n, today, showGstin }: { shell: GstShell; duty: Duty; n: number; today: string; showGstin: boolean }) {
  const look = STATE_LOOK[duty.state];
  const open = OPEN.includes(duty.state);
  return (
    <li className="flex flex-wrap items-start gap-3 px-4 py-2.5 sm:flex-nowrap">
      <span className="mt-0.5 w-5 shrink-0 text-right text-xs tabular-nums text-ink-3">{n}</span>
      <Icon name={look.icon} className={`mt-0.5 h-4 w-4 shrink-0 ${look.cls}`} />
      <div className="min-w-0 flex-1">
        <p className="text-sm">
          <span className="font-medium">{duty.title}</span>
          {duty.period && <span className="text-ink-3"> · {duty.period}</span>}
          {showGstin && <span className="text-ink-3"> · {duty.gstin}</span>}
          {(open || duty.state === "unknown") && duty.count > 0 && (
            <span className={`ml-2 text-xs font-semibold ${look.cls}`}>{count(duty.count)} {open ? "open" : "not known"}</span>
          )}
        </p>
        {duty.detail && <p className="text-xs text-ink-3">{humanize(duty.detail)}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-2 pl-8 sm:pl-0">
        {duty.due_date && (
          <span className={`text-right text-xs tabular-nums ${open ? look.cls : "text-ink-3"}`} title={look.label}>
            {dueLabel(duty.due_date)}{open ? ` · ${when(duty.due_date, today)}` : ""}
          </span>
        )}
        <button type="button" className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink" onClick={() => shell.openHelp(duty.help)}
          aria-label={`How: ${duty.title}`} title="What to do"><Icon name="book" className="h-4 w-4" /></button>
        {duty.link && (
          <Link className={open ? "btn h-7 px-2.5 text-xs" : "rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink"} to={shell.to(duty.link)}
            aria-label={`Open: ${duty.title}`}>
            {open ? "Open" : <Icon name="arrowRight" className="h-4 w-4" />}
          </Link>
        )}
      </div>
    </li>
  );
}
