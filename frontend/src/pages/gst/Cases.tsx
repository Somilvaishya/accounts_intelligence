// Notices & applications: every GST notice, order and application of the company (Accounts Intelligence GST Case),
// most urgent first: where it stands, the due date and the days left, the demand and what was paid per head, the
// outcome and whether the tax paid is claimable as ITC or an expense. Chips narrow by status and kind; a row opens the
// case in Desk, where it is kept; New opens a new one there for the GSTIN shown.
import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { CASE_DOCTYPE, CASE_STATUSES, getCases, type CaseHeads, type GstCase } from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { type Column } from "../../gst/DataTable";
import { useGstLoad } from "../../gst/fresh";
import { count, deskUrl, gstinPlace, humanize, periodLabel, rupees, type Tone } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { FORM_HELP } from "../../gst/help";
import { Badge, CountChips, PageHead, type CountChip } from "../../gst/ui";

const NEW_ROUTE = "/app/accounts-intelligence-gst-case/new";
const KINDS = ["Notice", "Order", "Application"] as const;
const STATUS_TONE: Record<string, Tone> = {
  Pending: "warn", Replied: "explained", Hearing: "warn", "Order received": "warn", Closed: "muted", Appeal: "bad",
};
const OUTCOME_TONE: Record<string, Tone> = { "In favour": "good", Against: "bad", Partly: "warn" };
const HEAD_WORD: [keyof CaseHeads, string][] = [["tax", "Tax"], ["interest", "Interest"], ["penalty", "Penalty"], ["late_fee", "Late fee"]];

/** "Tax ₹1,000 · Interest ₹180": the heads that are not nil. */
const perHead = (h: CaseHeads | null | undefined) => HEAD_WORD.filter(([k]) => h?.[k]).map(([k, w]) => `${w} ${rupees(h![k])}`).join(" · ");
const totalOf = (h: CaseHeads | null | undefined) => h?.total ?? HEAD_WORD.reduce((t, [k]) => t + (h?.[k] ?? 0), 0);

/** The date the case is due by: the server's (a Replied, Hearing or Appeal case by its next date, never by a due date
 * already replied to), else the due date. */
const dueBy = (c: GstCase) => (c.due_by !== undefined ? c.due_by : c.due_date);

/** Days to the date it is due by: the server's, else worked out from today. */
function daysLeft(c: GstCase): number | null {
  if (c.days_left != null) return c.days_left;
  const when = dueBy(c);
  if (!when) return null;
  const today = new Date(new Date().toISOString().slice(0, 10)).getTime();
  return Math.round((new Date(when).getTime() - today) / 86_400_000);
}

const isOpen = (c: GstCase) => c.open ?? c.status !== "Closed";

function periodsOf(c: GstCase) {
  if (!c.period_from) return "";
  return c.period_to && c.period_to !== c.period_from ? `${periodLabel(c.period_from)} – ${periodLabel(c.period_to)}` : periodLabel(c.period_from);
}

export default function Cases() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const { gstin } = shell;
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const kind = params.get("kind") ?? "";
  const only = params.get("case") ?? "";
  const loaded = useGstLoad(() => whenBoot(shell, () => getCases(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const all = useMemo(() => loaded.data?.rows ?? [], [loaded.data]);
  const byKind = useMemo(() => all.filter((c) => !kind || c.kind === kind), [all, kind]);
  const rows = useMemo(() => byKind.filter((c) => (!status ? true : status === "open" ? isOpen(c) : c.status === status) && (!only || c.name === only)),
    [byKind, status, only]);
  const showGstin = !gstin && (boot?.gstins.length ?? 0) > 1;
  const columns = useMemo(() => caseColumns(showGstin, (g) => gstinPlace(boot?.gstins.find((x) => x.gstin === g)) || g), [showGstin, boot]);
  const search = useCallback((c: GstCase) => [c.name, c.form, c.kind, c.reference_no, c.subject, c.gstin, c.status, c.outcome, c.authority, c.notes].join(" "), []);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const set = (values: Record<string, string>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [k, v] of Object.entries(values)) {
      if (v) n.set(k, v);
      else n.delete(k);
    }
    return n;
  }, { replace: true });
  const t = loaded.data?.totals;
  const newHref = `${NEW_ROUTE}${gstin ? `?gstin=${encodeURIComponent(gstin)}` : ""}`;
  const statusChips: CountChip<string>[] = [
    { key: "open", label: "Open", count: loaded.data ? byKind.filter(isOpen).length : undefined, tone: "warn" },
    ...CASE_STATUSES.map((s) => ({ key: s, label: s, count: loaded.data ? byKind.filter((c) => c.status === s).length : undefined, tone: STATUS_TONE[s] }))
      .filter((c) => c.count !== 0 || c.key === status),
  ];
  const kindChips: CountChip<string>[] = KINDS.map((k) => ({ key: k, label: `${k}s`, count: loaded.data ? all.filter((c) => c.kind === k).length : undefined }));

  return (
    <div className="space-y-4">
      <PageHead title="Notices & applications" every
        caption="Every GST notice, order and application: where it stands, when it is due, what is demanded and paid."
        shown={loaded.data && (status || kind || only) ? [rows.length, all.length] : null}
        filters={[only && { key: "case", label: <>Case {only}</>, params: ["case"], title: "Every case" }]}>
        {boot.can_act && (
          <a className="btn-primary" href={newHref} target="_blank" rel="noreferrer" title="Record a notice, order or application in Desk">
            <Icon name="gavel" className="h-4 w-4" /> New
          </a>
        )}
      </PageHead>

      {t && all.length > 0 && (
        <section className="card flex flex-wrap items-center gap-x-6 gap-y-1.5 px-4 py-2.5 text-sm" aria-label="Where the cases stand">
          <Stat label="Open" value={count(t.pending)} />
          <Stat label="Overdue" value={count(t.overdue)} tone={t.overdue ? "text-rose-700 dark:text-rose-400" : "text-ink-3"} />
          <Stat label="Due in 7 days" value={count(t.due_7d)} tone={t.due_7d ? "text-amber-700 dark:text-amber-400" : "text-ink-3"} />
          <Stat label="Demand" value={rupees(t.demand)} />
          <Stat label="Paid" value={rupees(t.paid)} />
          {t.outstanding != null && <Stat label="Outstanding" value={rupees(t.outstanding)} tone={t.outstanding ? "text-rose-700 dark:text-rose-400" : ""} />}
        </section>
      )}

      {all.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <CountChips label="Status" chips={statusChips} value={status} onChange={(s) => set({ status: s })} />
          <span className="hidden h-5 w-px bg-line sm:block" aria-hidden="true" />
          <CountChips label="Kind" chips={kindChips} value={kind} onChange={(k) => set({ kind: k })} />
        </div>
      )}

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && !all.length && (
        <Message>
          No notice, order or application is recorded{gstin ? " for this GSTIN" : ""} yet. When one arrives, record it with New: its due date
          then shows here, on the Dashboard and in the calendar.
        </Message>
      )}
      {loaded.data && all.length > 0 && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <DataTable rows={rows} columns={columns} rowKey={(c) => c.name} search={search} searchParam="q"
            searchPlaceholder="Form, reference, subject, GSTIN" csvName={`gst-notices${gstin ? `-${gstin}` : ""}`}
            resetKey={`${status}|${kind}|${only}`} minWidth="1100px"
            onRowClick={(c) => window.open(c.link || deskUrl(CASE_DOCTYPE, c.name), "_blank", "noopener")}
            empty={status === "open" ? "No open case: every one is closed." : "No case matches these chips."} />
        </section>
      )}
    </div>
  );
}

function Stat({ label, value, tone = "" }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1.5">
      <span className="caps">{label}</span>
      <span className={`font-medium tabular-nums ${tone}`}>{value}</span>
    </div>
  );
}

function caseColumns(showGstin: boolean, place: (gstin: string) => string): Column<GstCase>[] {
  return [
    {
      key: "case", label: "Case", value: (c) => `${c.form ?? ""} ${c.reference_no ?? ""} ${c.subject ?? ""}`, csv: (c) => [c.form, c.reference_no].filter(Boolean).join(" "),
      className: "min-w-[14rem]",
      render: (c) => (
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            {c.form && FORM_HELP[c.form]
              ? <span className="cursor-help font-medium underline decoration-ink-3/50 decoration-dotted underline-offset-2" title={`${c.form}: ${FORM_HELP[c.form]}`}>{c.form}</span>
              : <span className="font-medium">{c.form || c.kind}</span>}
            <Badge tone={c.kind === "Application" ? "explained" : c.kind === "Order" ? "bad" : "muted"}>{c.kind}</Badge>
            {c.reference_no && <span className="text-xs tabular-nums text-ink-3">{c.reference_no}</span>}
          </div>
          {c.subject && <div className="max-w-[22rem] truncate text-xs text-ink-2" title={c.subject}>{c.subject}</div>}
        </div>
      ),
    },
    { key: "kind", label: "Kind", value: (c) => c.kind, hidden: true },
    { key: "form", label: "Form", value: (c) => c.form, hidden: true },
    { key: "section", label: "Section", value: (c) => c.section, hidden: true },
    { key: "reference", label: "Reference", value: (c) => c.reference_no, hidden: true },
    ...(showGstin ? [{
      key: "gstin", label: "GSTIN", value: (c: GstCase) => c.gstin, csv: (c: GstCase) => c.gstin,
      render: (c: GstCase) => c.gstin ? <><div className="whitespace-nowrap text-sm">{place(c.gstin)}</div><div className="text-[11px] tabular-nums text-ink-3">{c.gstin}</div></> : "—",
    }] : []),
    { key: "periods", label: "Periods", value: (c) => periodsOf(c), render: (c) => <span className="whitespace-nowrap">{periodsOf(c) || "—"}</span> },
    { key: "issued", label: "Issued / filed", value: (c) => c.issued_on, render: (c) => <span className="whitespace-nowrap">{c.issued_on ? date(c.issued_on) : "—"}</span> },
    {
      key: "due", label: "Due", value: (c) => dueBy(c) ?? c.due_date, csv: (c) => dueBy(c) ?? c.due_date,
      render: (c) => {
        const when = dueBy(c);
        if (!when) return c.due_date ? <span className="whitespace-nowrap text-ink-3">{date(c.due_date)}</span> : <span className="text-ink-3">—</span>;
        const d = daysLeft(c);
        const open = isOpen(c);
        const tone = !open ? "text-ink-3" : d != null && d < 0 ? "text-rose-700 dark:text-rose-400" : d != null && d <= 7 ? "text-amber-700 dark:text-amber-400" : "text-ink-3";
        return (
          <div className="whitespace-nowrap">
            <div>{date(when)}</div>
            {when !== c.due_date && c.next_date === when && <div className="text-[11px] text-ink-3">next date</div>}
            {open && d != null && (
              <div className={`text-xs font-medium ${tone}`}>{d < 0 ? `${count(-d)} ${d === -1 ? "day" : "days"} overdue` : d === 0 ? "due today" : `${count(d)} ${d === 1 ? "day" : "days"} left`}</div>
            )}
          </div>
        );
      },
    },
    { key: "days", label: "Days left", value: (c) => (isOpen(c) ? daysLeft(c) : null), hidden: true },
    { key: "status", label: "Status", value: (c) => c.status, render: (c) => <Badge tone={STATUS_TONE[c.status] ?? "muted"}>{c.status}</Badge> },
    {
      key: "demand", label: "Demand", amount: true, value: (c) => totalOf(c.demand),
      render: (c) => <span className="tabular-nums" title={perHead(c.demand) || undefined}>{totalOf(c.demand) ? rupees(totalOf(c.demand)) : <span className="text-ink-3">—</span>}</span>,
    },
    {
      key: "paid", label: "Paid", amount: true, value: (c) => totalOf(c.paid),
      render: (c) => (
        <div className="tabular-nums" title={perHead(c.paid) || undefined}>
          {totalOf(c.paid) ? rupees(totalOf(c.paid)) : <span className="text-ink-3">—</span>}
          {!!c.outstanding && <div className="text-[11px] text-rose-700 dark:text-rose-400">{rupees(c.outstanding)} to pay</div>}
        </div>
      ),
    },
    { key: "demand_heads", label: "Demand per head", value: (c) => perHead(c.demand), hidden: true },
    { key: "paid_heads", label: "Paid per head", value: (c) => perHead(c.paid), hidden: true },
    {
      key: "outcome", label: "Outcome", value: (c) => c.outcome,
      render: (c) => (c.outcome ? <Badge tone={OUTCOME_TONE[c.outcome] ?? "muted"}>{c.outcome}</Badge> : <span className="text-ink-3">—</span>),
    },
    {
      key: "treatment", label: "Tax paid is", value: (c) => c.tax_treatment,
      render: (c) => (c.tax_treatment ? <span className="whitespace-nowrap text-xs">{c.tax_treatment}</span> : <span className="text-ink-3">—</span>),
    },
  ];
}
