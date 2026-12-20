// GST Home (the Dashboard), one calm column, for the GSTIN and the last month of the period chosen in the top bar, what
// needs doing first: Now (the duty due soonest, gst/Calendar.tsx); is GST in order (one line); where the period stands
// (GSTR-2B, IMS not pushed, GSTR-3B, due date) with its alerts and a notice or application due; the few things that need
// a person (one button each) and what autopilot did today; where the ITC stands in six buckets, each opening Compare
// filtered. Then the compliance calendar as of today (only what needs action), what is left to set up, and the books
// (ERP) against the GST portal and IMS, the purchases line with the walk from posting month to claim month. Every figure
// opens its documents. When Home cannot load (an error, a timeout) it says so with Retry, and below, labelled as such,
// the older summary: the verdict, the next actions and the bill tiles.
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  getHome, getNextActions, getOverview, runHomeAction, type HomeAction, type HomeAlert, type HomeBucket, type HomeCompareRow, type HomeHeader,
  type NeedsYou,
  type ReadyBoot, type Tile,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { AutopilotLine, AutopilotLoader, RunAutopilotText, runOutcome } from "../../gst/Autopilot";
import Calendar, { CalendarNow } from "../../gst/Calendar";
import { Figure, drillOf } from "../../gst/Breakup";
import FlowBoard from "../../gst/FlowBoard";
import { UploadFollowStrip, useGstLoad } from "../../gst/fresh";
import { useViewMode } from "../../gst/view";
import { PAGE_LABEL, count, humanize, periodLabel, rupees, taxOf, type Tone } from "../../gst/format";
import { useGst, type GstShell, type Notice } from "../../gst/GstLayout";
import { CodedText } from "../../gst/hints";
import OtpDialog from "../../gst/OtpDialog";
import { CasesLine, ItcBridgeDialog, SetupCard } from "../../gst/HomeCards";
import { Badge, PageHead } from "../../gst/ui";
import Verdict, { VerdictView } from "../../gst/Verdict";
import { unclaimedParts } from "./Overview";

const STATE: Record<string, [Tone, string]> = {
  ok: ["good", "Ties"],
  gap: ["bad", "Gap"],
  unknown: ["warn", "Not known"],
  na: ["muted", "n.a."],
};

export default function Home() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const { gstin } = shell;
  // Home is of one month: the last of the period chosen in the top bar (a link's `period` sets it, GstLayout), else
  // the server's open period. The ITC bridge walks the same month.
  const period = shell.month;
  const loaded = useGstLoad(() => whenBoot(shell, () => getHome(gstin || undefined, period)), `${gstin}|${period}|${shell.version}|${!!boot}`);
  // Compact (gst/view.ts): where the period stands, what needs a person and the IMS uploads; Detailed adds the
  // calendar, the cases, the ITC buckets, setup and the books-against-portal comparison.
  const detailed = useViewMode() === "detailed";
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  const fallback = !!loaded.error;

  return (
    <div className="space-y-4">
      <PageHead title="Dashboard" month={data?.period ?? period ?? null}
        caption={<>{boot.company}{data?.period ? <> · {periodLabel(data.period)}</> : null} · ERP against the GST portal and IMS</>} />

      {/* Easiness: what needs doing first (Now, the verdict, the period and its alerts, Needs you, the ITC), then the
          calendar, setup and the comparison. */}
      <CalendarNow shell={shell} gstin={gstin} />
      <FlowBoard shell={shell} gstin={gstin} />
      {(gstin ? [gstin] : boot.gstins.map((g) => g.gstin)).map((g) => <UploadFollowStrip key={g} gstin={g} />)}

      {fallback && <HomeError error={loaded.error!} retrying={loaded.loading} onRetry={() => loaded.reload("load")} />}
      {data && <VerdictView verdict={data.verdict} shell={shell} loading={loaded.loading} compact />}
      {!data && !fallback && <div className="card px-4 py-3 text-sm text-ink-3">Checking whether GST is in order…</div>}

      {data && (
        <div className={`space-y-4 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {data.note && <p className="text-sm text-amber-700 dark:text-amber-400">{humanize(data.note)}</p>}
          <Strip header={data.header} period={data.period} />
          {(data.alerts ?? []).map((a) => <AlertBanner key={a.key} alert={a} shell={shell} />)}
          {detailed && <CasesLine shell={shell} />}
          <NeedsYouCard shell={shell} items={data.needs_you ?? []} showGstin={!gstin && boot.gstins.length > 1} autopilotOn={data.autopilot?.on ?? null} />
          {data.autopilot && <AutopilotLine shell={shell} boot={boot} status={data.autopilot} gstin={gstin} />}
          {detailed && !!data.buckets?.length && <Buckets shell={shell} buckets={data.buckets} scope={data.header?.scope_label || data.buckets[0]?.note || periodLabel(data.period)} />}
        </div>
      )}
      {!data && detailed && <CasesLine shell={shell} />}

      {detailed && <Calendar shell={shell} gstin={gstin} />}
      {detailed && <SetupCard shell={shell} />}
      {!detailed && data && (
        <p className="text-xs text-ink-3">Compact view: the calendar, the cases, the ITC buckets and ERP against the GST portal are under Detailed (top bar).</p>
      )}
      {detailed && data && !!data.compare?.length && (
        <div className={`transition-opacity ${loaded.loading ? "opacity-60" : ""}`}><CompareCard shell={shell} rows={data.compare} period={period ?? data.period} /></div>
      )}
      {fallback && (
        <section className="space-y-4" aria-labelledby="fallback-title">
          <div className="border-t border-dashed border-line pt-3">
            <h2 id="fallback-title" className="caps">Fallback while Home does not load</h2>
            <p className="text-xs text-ink-3">
              The older summary, from other endpoints: the verdict, the next steps and the claim register. It has no ERP · GST portal · IMS
              comparison and no buckets, and may miss what only Home lists.
            </p>
          </div>
          <Verdict shell={shell} gstin={gstin} compact />
          <NextActionsCard shell={shell} gstin={gstin} />
          <AutopilotLoader shell={shell} boot={boot} gstin={gstin} />
          <TilesCard shell={shell} boot={boot} gstin={gstin} />
        </section>
      )}
      {!data && !fallback && <div className="card px-4 py-6 text-sm text-ink-3">Working out where the period stands…</div>}
    </div>
  );
}

/** Home could not load: what the server said, and Retry. */
function HomeError({ error, retrying, onRetry }: { error: string; retrying: boolean; onRetry: () => void }) {
  return (
    <div className="flex flex-wrap items-start gap-x-3 gap-y-2 rounded-xl border border-rose-200 bg-rose-50/70 px-4 py-3 text-sm text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100"
      role="alert">
      <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1 basis-56">
        <p className="font-medium">Home could not load</p>
        <p className="mt-0.5 break-words text-xs opacity-90">{humanize(error)}</p>
        <p className="mt-0.5 text-xs opacity-90">Nothing on this page says GST is in order until it loads. The fallback below is incomplete.</p>
      </div>
      <button type="button" className="btn h-8 shrink-0 px-3 text-xs" onClick={onRetry} disabled={retrying}>
        <Icon name="refresh" className={`h-3.5 w-3.5 ${retrying ? "animate-spin" : ""}`} /> {retrying ? "Retrying…" : "Retry"}
      </button>
    </div>
  );
}

// Where the period stands: one line ------------------------------------------------------------------------------
function Strip({ header, period }: { header?: HomeHeader | null; period: string }) {
  const h = header ?? {};
  const p = h.period ?? period;
  const late = h.gstr3b_filed === false && !!h.due_date && h.due_date < new Date().toISOString().slice(0, 10);
  const part = (label: string, value: ReactNode, tone = "") => (
    <div className="flex min-w-0 items-baseline gap-1.5">
      <span className="caps">{label}</span>
      <span className={`truncate font-medium tabular-nums ${tone}`}>{value}</span>
    </div>
  );
  const amber = "text-amber-700 dark:text-amber-400";
  return (
    <section className="card flex flex-wrap items-center gap-x-6 gap-y-1.5 px-4 py-2.5 text-sm" aria-label="Where the period stands">
      {part("Period", periodLabel(p))}
      {h.gstr2b_generated_on !== undefined && part("GSTR-2B", h.gstr2b_generated_on ? `generated ${date(h.gstr2b_generated_on)}` : "not generated yet",
        h.gstr2b_generated_on ? "" : amber)}
      {h.ims_not_pushed != null && part("IMS not pushed", count(h.ims_not_pushed), h.ims_not_pushed ? amber : "text-ink-3")}
      {h.gstr3b_filed != null && part("GSTR-3B", h.gstr3b_filed === "unknown" ? "status not known" : h.gstr3b_filed ? "filed" : late ? "not filed, overdue" : "not filed",
        h.gstr3b_filed === "unknown" ? amber : h.gstr3b_filed ? "text-emerald-700 dark:text-emerald-400" : late ? "text-rose-700 dark:text-rose-400" : "")}
      {h.due_date && part("Due", date(h.due_date), late ? "text-rose-700 dark:text-rose-400" : "")}
    </section>
  );
}

function AlertBanner({ alert: a, shell }: { alert: HomeAlert; shell: GstShell }) {
  const tone = a.tone === "red"
    ? "border-rose-200 bg-rose-50/70 text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100"
    : "border-amber-200 bg-amber-50/70 text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100";
  const link = a.link ?? null;
  const excess = a.amounts?.excess;
  return (
    <div className={`flex flex-wrap items-start gap-x-3 gap-y-1 rounded-xl border px-4 py-2.5 text-sm ${tone}`} role={a.tone === "red" ? "alert" : "status"}>
      <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1 basis-56">
        <p className="font-medium"><CodedText text={a.text} /></p>
      </div>
      {excess != null && <span className="shrink-0 font-semibold tabular-nums" title="Claimed more than GSTR-2B shows">{rupees(excess)}</span>}
      {link && (
        <Link to={shell.to(link)} className="inline-flex shrink-0 items-center gap-1 text-xs font-medium underline-offset-2 hover:underline">
          Open {PAGE_LABEL[link.page] ?? link.page} <Icon name="arrowRight" className="h-3 w-3" />
        </Link>
      )}
    </div>
  );
}

/** Claimable now · Claimable after fix · IMS pending · Missing in 2B · Missing in books · Reversed / ineligible. */
const BUCKET_ORDER = ["claimable_now", "claimable_after_fix", "ims_pending", "missing_in_2b", "missing_in_books", "reversed_ineligible"];
const BUCKET_TONE: Record<string, Tone> = {
  claimable_now: "good", claimable_after_fix: "warn", ims_pending: "warn", missing_in_2b: "bad", missing_in_books: "warn", reversed_ineligible: "muted",
};
const TONE_TEXT: Record<Tone, string> = {
  good: "text-emerald-700 dark:text-emerald-400", warn: "text-amber-700 dark:text-amber-400", bad: "text-rose-700 dark:text-rose-400",
  explained: "text-accent", muted: "",
};

/** The buckets as the server counts them (never recounted here), and what they cover, said once. */
function Buckets({ shell, buckets, scope }: { shell: GstShell; buckets: HomeBucket[]; scope: string }) {
  const navigate = useNavigate();
  const rank = (k: string) => (BUCKET_ORDER.indexOf(k) < 0 ? 99 : BUCKET_ORDER.indexOf(k));
  const list = [...buckets].sort((a, b) => rank(a.key) - rank(b.key));
  const target = (b: HomeBucket) => {
    const filter = b.filter ?? { bucket: b.key };
    return shell.link("/gst/compare", Object.fromEntries(Object.entries(filter).map(([k, v]) => [k, v ?? undefined])));
  };
  return (
    <section aria-labelledby="buckets-title">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2">
        <h2 id="buckets-title" className="caps">Where the ITC stands</h2>
        {scope && <span className="text-xs font-medium text-ink-2">· {humanize(scope)}</span>}
      </div>
      <div role="group" aria-label="Where the ITC stands" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
      {list.map((b) => {
        const tone: Tone = BUCKET_TONE[b.key] ?? "muted";
        const itcDrill = drillOf(b.drill, "itc");
        const itc = b.itc == null ? null : typeof b.itc === "number" ? b.itc : taxOf(b.itc);
        return (
          <div key={b.key} role="link" tabIndex={0} onClick={() => navigate(target(b))} onKeyDown={(e) => e.key === "Enter" && navigate(target(b))}
            className="card flex cursor-pointer flex-col p-3 transition-shadow hover:shadow-pop hover:ring-1 hover:ring-accent/30"
            title={`${b.label}${scope ? ` (${scope})` : ""}: open these documents in Compare`}>
            <div className="caps min-h-[2lh] leading-snug">{b.label}</div>
            <div className={`mt-1 text-xl font-semibold tracking-tight tabular-nums ${b.count ? TONE_TEXT[tone] : "text-ink-3"}`}>{count(b.count)}</div>
            <div className="text-xs tabular-nums text-ink-2">
              ITC {itc == null ? "—" : itcDrill ? <Figure drill={itcDrill} shown={b.itc ?? itc} label={`${b.label}: ITC`}>{rupees(itc)}</Figure> : rupees(itc)}
            </div>
            <div className="text-[11px] tabular-nums text-ink-3">on {rupees(b.taxable)}</div>
          </div>
        );
      })}
      </div>
    </section>
  );
}

// ERP vs GST portal vs IMS -----------------------------------------------------------------------------------------
/** A row's one short line and its longer why (per GSTIN). An older server sends the whole paragraph as `note`: it
 * goes behind "Why" instead of being cut. */
function noteParts(r: HomeCompareRow): { short: string | null; detail: string | null } {
  const raw = r.note_detail as unknown;
  const detail = !raw ? null : typeof raw === "string" ? raw
    : typeof raw === "object" ? Object.entries(raw as Record<string, unknown>).map(([g, t]) => `${g}: ${String(t)}`).join("\n") : String(raw);
  const note = r.note?.trim() || null;
  if (detail != null || !note || note.length <= 80) return { short: note, detail: detail && detail !== note ? detail : null };
  return { short: null, detail: note };
}

function NoteLine({ r, open, onToggle, wrap = false }: { r: HomeCompareRow; open: boolean; onToggle: () => void; wrap?: boolean }) {
  const { short, detail } = noteParts(r);
  if (!short && !detail) return null;
  return (
    <div className="flex min-w-0 items-baseline gap-2 text-xs">
      {short && <span className={`min-w-0 text-ink-3 ${wrap ? "" : "truncate"}`} title={humanize(short)}><CodedText text={short} /></span>}
      {detail && (
        <button type="button" className="shrink-0 font-medium text-accent hover:underline" aria-expanded={open} title={open ? undefined : humanize(detail)}
          onClick={(e) => { e.stopPropagation(); onToggle(); }}>
          {open ? "Hide" : short ? "Detail" : "Why"}
        </button>
      )}
    </div>
  );
}

function NoteDetail({ r }: { r: HomeCompareRow }) {
  const { detail } = noteParts(r);
  if (!detail) return null;
  return (
    <ul className="space-y-0.5 rounded-md bg-sunken/60 px-3 py-2 text-xs text-ink-2">
      {detail.split(/\n+/).filter(Boolean).map((line, i) => <li key={i}><CodedText text={line} /></li>)}
    </ul>
  );
}

function CompareCard({ shell, rows, period }: { shell: GstShell; rows: HomeCompareRow[]; period: string }) {
  const navigate = useNavigate();
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [bridge, setBridge] = useState(false);
  // The purchases line: why the ITC of the month's bills is not the ITC claimed in its return.
  const bridgeLink = (r: HomeCompareRow) => r.key === "purchases" && (
    <button type="button" className="mt-0.5 block text-left text-xs font-medium text-accent hover:underline"
      onClick={(e) => { e.stopPropagation(); setBridge(true); }}>
      Why posting month ≠ claim month
    </button>
  );
  const toggle = (k: string) => setOpened((o) => {
    const n = new Set(o);
    if (n.has(k)) n.delete(k);
    else n.add(k);
    return n;
  });
  const target = (r: HomeCompareRow) => (r.link ? shell.to(r.link)
    : r.key === "tdstcs" ? shell.link("/gst/tdstcs") : shell.link("/gst/compare", { tab: r.key === "sales" ? "sales" : undefined }));
  const figure = (r: HomeCompareRow, field: "erp" | "portal" | "ims" | "gap", label: string) => {
    const value = r[field];
    if (value == null) return <span className="text-ink-3" title="Not known, or not applicable">—</span>;
    const drill = drillOf(r.drill, field);
    const gapTone = field === "gap" && Math.abs(value) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "";
    return drill ? <Figure drill={drill} shown={value} label={`${r.label}: ${label}`} className={gapTone}>{rupees(value)}</Figure>
      : <span className={gapTone}>{rupees(value)}</span>;
  };
  const state = (r: HomeCompareRow) => {
    const [tone, label] = STATE[r.state] ?? ["muted", r.state];
    return <Badge tone={tone} title={noteParts(r).short ? humanize(noteParts(r).short) : undefined}>{label}</Badge>;
  };
  return (
    <section className="card overflow-hidden" aria-labelledby="compare-title">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 id="compare-title" className="font-semibold tracking-tight">ERP · GST portal · IMS</h2>
          <p className="text-xs text-ink-3">{period ? `${periodLabel(period)} · ` : ""}tax as each side has it; open a figure for its documents, a row for its detail</p>
        </div>
        <Link to={shell.link("/gst/compare")} className="inline-flex items-center gap-1 text-sm font-medium text-accent hover:underline">
          Compare documents <Icon name="arrowRight" className="h-3.5 w-3.5" />
        </Link>
      </div>
      {!rows.length && <p className="px-4 py-4 text-sm text-ink-3">Nothing to compare for this period.</p>}
      {rows.length > 0 && (
        <>
          <table className="hidden w-full text-sm md:table">
            <thead className="bg-sunken/60">
              <tr className="caps text-right">
                <th className="px-4 py-2 text-left font-semibold"> </th>
                <th className="px-3 py-2 font-semibold">ERP</th>
                <th className="px-3 py-2 font-semibold">GST portal</th>
                <th className="px-3 py-2 font-semibold">IMS</th>
                <th className="px-3 py-2 font-semibold">Gap</th>
                <th className="px-4 py-2 text-left font-semibold"><span className="sr-only">State</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((r) => [
                <tr key={r.key} className="cursor-pointer hover:bg-sunken/40" onClick={() => navigate(target(r))}>
                  <td className="max-w-[22rem] px-4 py-2.5">
                    <Link to={target(r)} className="font-medium hover:text-accent" onClick={(e) => e.stopPropagation()}>{humanize(r.label)}</Link>
                    <NoteLine r={r} open={opened.has(r.key)} onToggle={() => toggle(r.key)} />
                    {bridgeLink(r)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "erp", "ERP")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "portal", "GST portal")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "ims", "IMS")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "gap", "gap")}</td>
                  <td className="px-4 py-2.5">{state(r)}</td>
                </tr>,
                opened.has(r.key) && (
                  <tr key={`${r.key}-detail`}>
                    <td colSpan={6} className="px-4 pb-3 pt-0"><NoteDetail r={r} /></td>
                  </tr>
                ),
              ])}
            </tbody>
          </table>
          <ul className="divide-y divide-line md:hidden">
            {rows.map((r) => (
              <li key={r.key} className="px-4 py-3" onClick={() => navigate(target(r))}>
                <div className="flex items-center justify-between gap-2">
                  <Link to={target(r)} className="min-w-0 truncate font-medium" onClick={(e) => e.stopPropagation()}>{humanize(r.label)}</Link>
                  {state(r)}
                </div>
                <NoteLine r={r} open={opened.has(r.key)} onToggle={() => toggle(r.key)} wrap />
                {bridgeLink(r)}
                {opened.has(r.key) && <div className="mt-1.5" onClick={(e) => e.stopPropagation()}><NoteDetail r={r} /></div>}
                <dl className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                  {([["erp", "ERP"], ["portal", "GST portal"], ["ims", "IMS"], ["gap", "Gap"]] as const).map(([f, label]) => (
                    <div key={f} className="flex min-w-0 justify-between gap-2">
                      <dt className="text-ink-3">{label}</dt>
                      <dd className="tabular-nums">{figure(r, f, label)}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ul>
        </>
      )}
      {bridge && <ItcBridgeDialog shell={shell} period={period} onClose={() => setBridge(false)} />}
    </section>
  );
}

// Needs you ------------------------------------------------------------------------------------------------------
/** Items shown before "+N more". */
const NEEDS_SHOWN = 6;
const OTHER = new Set(["issues", "data_missing"]);

/** Red issues and missing data as one line, "Other checks (N)", on the Issues page; red first, else the server's
 * order. */
function tidy(items: NeedsYou[], gstin: string): NeedsYou[] {
  const other = items.filter((i) => OTHER.has(i.key));
  let list = items;
  if (other.length) {
    const n = other.reduce((t, i) => t + i.count, 0);
    const merged: NeedsYou = {
      key: "other_checks", title: `Other checks (${count(n)})`, detail: other.map((i) => humanize(i.title)).join(" · "), count: n, amount: null,
      tone: other.some((i) => i.tone === "red") ? "red" : "amber", action: null, link: { page: "issues", params: { gstin: gstin || undefined } },
    };
    const at = items.findIndex((i) => OTHER.has(i.key));
    list = items.filter((i) => !OTHER.has(i.key));
    list.splice(Math.min(at, list.length), 0, merged);
  }
  return [...list.filter((i) => i.tone === "red"), ...list.filter((i) => i.tone !== "red")];
}

/** `autopilotOn`: null when not known (Home did not load): the list is then not said to be complete. */
function NeedsYouCard({ shell, items: all, showGstin, autopilotOn }: { shell: GstShell; items: NeedsYou[]; showGstin: boolean; autopilotOn: boolean | null }) {
  const [confirm, setConfirm] = useState<NeedsYou | null>(null);
  const [more, setMore] = useState(false);
  const items = tidy(all, shell.gstin);
  const shown = more ? items : items.slice(0, NEEDS_SHOWN);
  // "Send OTP" opens the OTP login itself: requesting one without a place to type it would strand the person.
  const [otp, setOtp] = useState<string | null>(null);
  const act = (item: NeedsYou) => {
    const g = item.action?.args?.gstin;
    if (item.action && /request_otp$/.test(item.action.method) && typeof g === "string") setOtp(g);
    else setConfirm(item);
  };
  const red = items.filter((i) => i.tone === "red").length;
  const canAct = !!shell.boot?.can_act;
  return (
    <section className="card overflow-hidden" aria-labelledby="needs-title">
      <div className="flex items-baseline justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id="needs-title" className="font-semibold tracking-tight">Needs you</h2>
        {items.length > 0 && (
          <span className="text-xs tabular-nums text-ink-3">
            {count(items.length)}{red > 0 && <span className="font-medium text-rose-700 dark:text-rose-400"> · {count(red)} red</span>}
          </span>
        )}
      </div>
      {autopilotOn === false && (
        <p className="border-b border-line bg-amber-50/60 px-4 py-2 text-sm font-medium text-amber-800 dark:bg-amber-500/10 dark:text-amber-300">
          Autopilot is off — these wait for you{items.length ? "" : ": the links, IMS accepts of exact matches, claims and reversal drafts it would do"}.
          {!items.length && <> <Link to={shell.link("/gst/compare")} className="text-accent hover:underline">Open Compare</Link></>}
        </p>
      )}
      {!items.length && autopilotOn === true && (
        <p className="flex items-center gap-2 px-4 py-4 text-sm text-emerald-700 dark:text-emerald-400">
          <Icon name="check" /> Nothing needs you: autopilot has the rest.
        </p>
      )}
      {!items.length && autopilotOn == null && (
        <p className="px-4 py-4 text-sm text-ink-3">No next step is listed here, but Home did not load: this list is not complete.</p>
      )}
      <ul className="divide-y divide-line">
        {shown.map((item, i) => (
          <NeedsItem key={`${item.key}|${item.gstin ?? ""}`} item={item} shell={shell} primary={i === 0} canAct={canAct} showGstin={showGstin} onAct={() => act(item)} />
        ))}
      </ul>
      {items.length > NEEDS_SHOWN && (
        <button type="button" className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken" aria-expanded={more}
          onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `+${count(items.length - NEEDS_SHOWN)} more`}
        </button>
      )}
      {confirm?.action && <ActionConfirm shell={shell} item={confirm} action={confirm.action} onClose={() => setConfirm(null)} />}
      {otp && <OtpDialog shell={shell} data={{ gstin: otp, state: shell.boot?.gstins.find((g) => g.gstin === otp)?.state ?? "" }} onClose={() => setOtp(null)} />}
    </section>
  );
}

function NeedsItem({ item, shell, primary, canAct, showGstin, onAct }: {
  item: NeedsYou; shell: GstShell; primary: boolean; canAct: boolean; showGstin: boolean; onAct: () => void;
}) {
  const link = item.link;
  const to = link ? shell.to(link) : null;
  const amountDrill = drillOf(item.drill, "amount");
  const dot = item.tone === "red" ? "bg-rose-600 dark:bg-rose-500" : "bg-amber-500";
  const title = <CodedText text={item.title} />;
  // The GSTIN, when several are shown and the title does not name it already.
  const own = showGstin && item.gstin && !item.title.includes(item.gstin) ? item.gstin : null;
  return (
    <li className="flex items-center gap-3 px-4 py-2.5 text-sm">
      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
      <span className="sr-only">{item.tone === "red" ? "Red:" : "Amber:"}</span>
      <div className="min-w-0 flex-1">
        {to ? <Link to={to} className="block truncate font-medium hover:text-accent" title={humanize(item.title)}>{title}</Link>
          : <span className="block truncate font-medium" title={humanize(item.title)}>{title}</span>}
        {(item.detail || own) && (
          <span className="block truncate text-xs text-ink-3" title={humanize(item.detail ?? "")}>
            {own && <span className="tabular-nums">{own}{item.detail ? " · " : ""}</span>}
            {item.detail && <CodedText text={item.detail} />}
          </span>
        )}
      </div>
      <span className="shrink-0 text-right text-xs font-semibold tabular-nums">
        {item.amount != null ? (amountDrill ? <Figure drill={amountDrill} shown={item.amount} label={humanize(item.title)}>{rupees(item.amount)}</Figure> : rupees(item.amount))
          : item.count ? count(item.count) : null}
      </span>
      {item.action && canAct ? (
        <button type="button" className={`${primary ? "btn-primary" : "btn"} h-7 shrink-0 px-2.5 text-xs`} onClick={onAct}>{item.action.label}</button>
      ) : to ? (
        <Link to={to} className="shrink-0 rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-accent" aria-label={`Open ${PAGE_LABEL[link!.page] ?? link!.page}`}
          title={`Open ${PAGE_LABEL[link!.page] ?? link!.page}`}>
          <Icon name="chevronRight" className="h-4 w-4" />
        </Link>
      ) : null}
    </li>
  );
}

const AUTOPILOT_RUN = /autopilot_run$/;

/** What went through and what was refused, from whatever shape the action answers with: a run of the autopilot by
 * its own reading; errors and a busy answer are never shown as a success. */
function outcome(result: unknown, label: string, method: string): Notice {
  if (AUTOPILOT_RUN.test(method) || (result && typeof result === "object" && ("gstins" in result || "skipped" in result))) return runOutcome(result);
  if (typeof result === "string" && result) return { tone: "good", text: result };
  if (!result || typeof result !== "object") return { tone: "good", text: `${label}: done.` };
  const r = result as {
    message?: string; refused?: Record<string, string>; claimed?: string[]; unclaimed?: string[]; done?: string[]; journal_entry?: string;
    errors?: Record<string, string> | string[] | null; error?: string | null; busy?: boolean | string | null;
  };
  const refused = Object.entries(r.refused ?? {});
  const errors: [string, string][] = Array.isArray(r.errors) ? r.errors.map((e, i): [string, string] => [String(i + 1), e])
    : Object.entries(r.errors ?? {});
  if (r.error) errors.unshift([label, r.error]);
  if (r.busy) errors.unshift([label, typeof r.busy === "string" ? r.busy : "Another run is working on this already: nothing was done now. Try again in a minute."]);
  const through = (r.claimed ?? r.unclaimed ?? r.done ?? []).length;
  if (refused.length || errors.length) {
    const failed = refused.length + errors.length;
    return { tone: "bad", text: `${through ? `${count(through)} went through; ` : ""}${count(failed)} ${refused.length && !errors.length ? "refused. Do what each says first." : "could not be done: each is below."}`,
      details: [...errors, ...refused] };
  }
  if (r.message) return { tone: "good", text: r.message };
  if (r.journal_entry) return { tone: "good", text: `Draft journal entry ${r.journal_entry} is booked: check and submit it in Desk.` };
  return { tone: "good", text: through ? `${label}: ${count(through)} done.` : `${label}: done.` };
}

function ActionConfirm({ shell, item, action, onClose }: { shell: GstShell; item: NeedsYou; action: HomeAction; onClose: () => void }) {
  return (
    <ConfirmDialog title={action.label} confirm={action.label} onClose={onClose}
      run={async () => {
        const result = await runHomeAction(action);
        shell.notify(outcome(result, action.label, action.method));
        shell.refresh();
      }}>
      <p className="font-medium"><CodedText text={item.title} /></p>
      {item.detail && <p className="mt-1 text-ink-2"><CodedText text={item.detail} /></p>}
      {AUTOPILOT_RUN.test(action.method) ? (
        <div className="mt-3 border-t border-line pt-3">
          <RunAutopilotText gstin={typeof action.args?.gstin === "string" ? action.args.gstin : null} />
        </div>
      ) : (
        <>
          <p className="mt-2 tabular-nums text-ink-2">
            {item.count ? `${count(item.count)} ${item.count === 1 ? "document" : "documents"}` : ""}
            {item.count && item.amount != null ? " · " : ""}
            {item.amount != null ? rupees(item.amount) : ""}
          </p>
          {/(pull_now|ims_upload|ims_download|regenerate_2b)$/.test(action.method)
            ? <p className="mt-2 text-ink-3">This reaches the GST portal now, with the GSTIN's saved session.</p>
            : <p className="mt-2 text-ink-3">Each document is checked first, as when done by hand; anything refused is listed afterwards with why.</p>}
        </>
      )}
    </ConfirmDialog>
  );
}

// Fallbacks: a server without the home endpoint ---------------------------------------------------------------------
function NextActionsCard({ shell, gstin }: { shell: GstShell; gstin: string }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getNextActions(gstin || undefined)), `${gstin}|${shell.version}`);
  const items: NeedsYou[] = (loaded.data ?? [])
    .filter((a) => a.state !== "done" && a.state !== "na")
    .map((a) => ({
      key: `${a.gstin}|${a.period}|${a.key}`,
      title: a.title + (a.period ? ` · ${periodLabel(a.period)}` : ""),
      detail: a.detail,
      count: a.count,
      amount: null,
      tone: a.overdue || a.state === "blocked" || a.state === "missing" ? "red" as const : "amber" as const,
      action: null,
      link: a.link,
      gstin: a.gstin,
    }))
    .sort((x, y) => Number(y.tone === "red") - Number(x.tone === "red"));
  if (loaded.error) return <Message tone="error">{loaded.error}</Message>;
  if (!loaded.data) return <div className="card px-4 py-6 text-sm text-ink-3">Working out what needs you…</div>;
  return <NeedsYouCard shell={shell} items={items.slice(0, 10)} showGstin={!gstin} autopilotOn={null} />;
}

function TilesCard({ shell, boot, gstin }: { shell: GstShell; boot: ReadyBoot; gstin: string }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getOverview(gstin)), `${gstin}|${shell.version}`);
  const scope = gstin ? loaded.data?.gstins.find((g) => g.gstin === gstin) : loaded.data?.overall;
  const claims = (tab: string) => shell.link("/gst/claims", { tab, gstin: gstin || undefined });
  const rows: [string, Tile | undefined, string, string | undefined][] = scope ? (() => {
    const { ready, missed, stuck } = unclaimedParts(scope.tiles);
    return [
      ["Ready to claim", ready, "ready", "ready"],
      ["Missed in a filed return", missed, "missed", "missed"],
      ["Stuck", stuck, "stuck", "unclaimed"],
      ["Portal only: no bill", scope.tiles.portal_only, "portal_only", "portal_only"],
      ["Claimed", scope.tiles.claimed, "claimed", "claimed"],
    ];
  })() : [];
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">Bills</h2>
        <p className="text-xs text-ink-3">The claim register since {periodLabel(boot.start_period)}; no comparison with the portal and IMS here.</p>
      </div>
      {loaded.error && <p className="px-4 py-4 text-sm text-rose-700 dark:text-rose-400">{loaded.error}</p>}
      {!loaded.error && !scope && <p className="px-4 py-4 text-sm text-ink-3">Loading…</p>}
      <ul className="divide-y divide-line">
        {rows.map(([label, tile, tab, drillKey]) => (
          <li key={tab} className="flex items-center gap-3 px-4 py-2.5 text-sm">
            <Link to={claims(tab)} className="min-w-0 flex-1 truncate font-medium hover:text-accent">{label}</Link>
            <span className="tabular-nums text-ink-2">{count(tile?.count ?? 0)}</span>
            <span className="w-32 text-right tabular-nums">
              {tile && drillKey && drillOf(scope?.tiles.drill, drillKey) && taxOf(tile)
                ? <Figure drill={drillOf(scope?.tiles.drill, drillKey)} shown={tile} label={`${label}: tax`}>{rupees(taxOf(tile))}</Figure>
                : rupees(taxOf(tile))}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
