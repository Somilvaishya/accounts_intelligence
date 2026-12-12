// GST Home, one calm column: is GST in order (one line); where the period stands (GSTR-2B, IMS not pushed, GSTR-3B,
// due date); alerts; where the ITC stands in six buckets, each opening Compare filtered; the few things that need a
// person (one button each); what autopilot did today; and the books (ERP) against the GST portal and IMS. Every
// figure opens its documents. Without the server's home endpoint it falls back to the verdict, the next actions and
// the bill tiles.
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  getHome, getNextActions, getOverview, runHomeAction, type HomeAction, type HomeAlert, type HomeBucket, type HomeCompareRow, type HomeHeader,
  type NeedsYou, type PageLink,
  type ReadyBoot, type Tile,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { AutopilotLine, AutopilotLoader } from "../../gst/Autopilot";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGstLoad } from "../../gst/fresh";
import { DROPPED_PAGES, PAGE_LABEL, count, humanize, keptLink, periodLabel, rupees, taxOf, type Tone } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodedText } from "../../gst/hints";
import OtpDialog from "../../gst/OtpDialog";
import { Badge, GstinPicker, PageHead } from "../../gst/ui";
import Verdict, { VerdictView } from "../../gst/Verdict";
import { unclaimedParts } from "./Overview";

const STATE: Record<string, [Tone, string]> = {
  ok: ["good", "Ties"],
  gap: ["bad", "Gap"],
  unknown: ["warn", "Not known"],
  na: ["muted", "n.a."],
};

/** Items and rows that lead to a page no longer in the section (TDS / TCS) are left out. */
const kept = <T extends { key: string; link: PageLink | null }>(list: T[]) =>
  list.filter((x) => !DROPPED_PAGES.has(x.key) && !(x.link && DROPPED_PAGES.has(x.link.page)));

export default function Home() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const { gstin, range } = shell;
  // Home is of one period: a single month of the shared range, else the server's open period.
  const period = range.from && range.from === range.to ? range.from : undefined;
  const loaded = useGstLoad(() => whenBoot(shell, () => getHome(gstin || undefined, period)), `${gstin}|${period}|${shell.version}|${!!boot}`);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  const fallback = !!loaded.error;

  return (
    <div className="space-y-4">
      <PageHead title="GST" range={!!period}
        caption={<>{boot.company}{data?.period ? <> · {periodLabel(data.period)}</> : null} · ERP against the GST portal and IMS</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      {data && <VerdictView verdict={data.verdict} shell={shell} loading={loaded.loading} compact />}
      {fallback && <Verdict shell={shell} gstin={gstin} compact />}
      {!data && !fallback && <div className="card px-4 py-3 text-sm text-ink-3">Checking whether GST is in order…</div>}

      {data && (
        <div className={`space-y-4 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {data.note && <p className="text-sm text-amber-700 dark:text-amber-400">{humanize(data.note)}</p>}
          <Strip header={data.header} period={data.period} />
          {kept((data.alerts ?? []).map((a) => ({ ...a, link: a.link ?? null }))).map((a) => <AlertBanner key={a.key} alert={a} shell={shell} />)}
          {!!data.buckets?.length && <Buckets shell={shell} buckets={data.buckets} />}
          <NeedsYouCard shell={shell} items={kept(data.needs_you ?? [])} showGstin={!gstin && boot.gstins.length > 1} />
          {data.autopilot && <AutopilotLine shell={shell} boot={boot} status={data.autopilot} gstin={gstin} />}
          {!!data.compare?.length && <CompareCard shell={shell} rows={kept(data.compare)} period={data.period} />}
        </div>
      )}
      {fallback && (
        <>
          <NextActionsCard shell={shell} gstin={gstin} />
          <AutopilotLoader shell={shell} boot={boot} gstin={gstin} />
          <TilesCard shell={shell} boot={boot} gstin={gstin} note={loaded.error!} />
        </>
      )}
      {!data && !fallback && <div className="card px-4 py-6 text-sm text-ink-3">Working out where the period stands…</div>}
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
  const link = keptLink(a.link);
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

function Buckets({ shell, buckets }: { shell: GstShell; buckets: HomeBucket[] }) {
  const navigate = useNavigate();
  const rank = (k: string) => (BUCKET_ORDER.indexOf(k) < 0 ? 99 : BUCKET_ORDER.indexOf(k));
  const list = [...buckets].sort((a, b) => rank(a.key) - rank(b.key));
  const target = (b: HomeBucket) => {
    const filter = b.filter ?? { bucket: b.key };
    return shell.link("/gst/compare", Object.fromEntries(Object.entries(filter).map(([k, v]) => [k, v ?? undefined])));
  };
  return (
    <section aria-label="Where the ITC stands" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
      {list.map((b) => {
        const tone: Tone = BUCKET_TONE[b.key] ?? "muted";
        const itcDrill = drillOf(b.drill, "itc");
        const itc = b.itc == null ? null : typeof b.itc === "number" ? b.itc : taxOf(b.itc);
        return (
          <div key={b.key} role="link" tabIndex={0} onClick={() => navigate(target(b))} onKeyDown={(e) => e.key === "Enter" && navigate(target(b))}
            className="card cursor-pointer p-3 transition-shadow hover:shadow-pop hover:ring-1 hover:ring-accent/30" title={`${b.label}: open these documents in Compare`}>
            <div className="caps truncate">{b.label}</div>
            <div className={`mt-1 text-xl font-semibold tracking-tight tabular-nums ${b.count ? TONE_TEXT[tone] : "text-ink-3"}`}>{count(b.count)}</div>
            <div className="text-xs tabular-nums text-ink-2">
              ITC {itc == null ? "—" : itcDrill ? <Figure drill={itcDrill} shown={b.itc ?? itc} label={`${b.label}: ITC`}>{rupees(itc)}</Figure> : rupees(itc)}
            </div>
            <div className="text-[11px] tabular-nums text-ink-3">on {rupees(b.taxable)}</div>
          </div>
        );
      })}
    </section>
  );
}

// ERP vs GST portal vs IMS -----------------------------------------------------------------------------------------
function CompareCard({ shell, rows, period }: { shell: GstShell; rows: HomeCompareRow[]; period: string }) {
  const navigate = useNavigate();
  const target = (r: HomeCompareRow) => (r.link ? shell.to(r.link) : shell.link("/gst/compare", { tab: r.key === "sales" ? "sales" : undefined }));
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
    return <Badge tone={tone} title={humanize(r.note) || undefined}>{label}</Badge>;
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
              {rows.map((r) => (
                <tr key={r.key} className="cursor-pointer hover:bg-sunken/40" onClick={() => navigate(target(r))}>
                  <td className="px-4 py-2.5">
                    <Link to={target(r)} className="font-medium hover:text-accent" onClick={(e) => e.stopPropagation()}>{humanize(r.label)}</Link>
                    {r.note && <div className="line-clamp-2 text-xs text-ink-3" title={humanize(r.note)}><CodedText text={r.note} /></div>}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "erp", "ERP")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "portal", "GST portal")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "ims", "IMS")}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{figure(r, "gap", "gap")}</td>
                  <td className="px-4 py-2.5">{state(r)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="divide-y divide-line md:hidden">
            {rows.map((r) => (
              <li key={r.key} className="px-4 py-3" onClick={() => navigate(target(r))}>
                <div className="flex items-center justify-between gap-2">
                  <Link to={target(r)} className="min-w-0 truncate font-medium" onClick={(e) => e.stopPropagation()}>{humanize(r.label)}</Link>
                  {state(r)}
                </div>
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

function NeedsYouCard({ shell, items: all, showGstin }: { shell: GstShell; items: NeedsYou[]; showGstin: boolean }) {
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
      {!items.length && (
        <p className="flex items-center gap-2 px-4 py-4 text-sm text-emerald-700 dark:text-emerald-400">
          <Icon name="check" /> Nothing needs you: autopilot has the rest.
        </p>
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

function NeedsItem({ item, shell, primary, canAct, onAct }: {
  item: NeedsYou; shell: GstShell; primary: boolean; canAct: boolean; showGstin: boolean; onAct: () => void;
}) {
  const link = keptLink(item.link);
  const to = link ? shell.to(link) : null;
  const amountDrill = drillOf(item.drill, "amount");
  const dot = item.tone === "red" ? "bg-rose-600 dark:bg-rose-500" : "bg-amber-500";
  const title = <CodedText text={item.title} />;
  return (
    <li className="flex items-center gap-3 px-4 py-2.5 text-sm">
      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
      <span className="sr-only">{item.tone === "red" ? "Red:" : "Amber:"}</span>
      <div className="min-w-0 flex-1">
        {to ? <Link to={to} className="block truncate font-medium hover:text-accent" title={humanize(item.title)}>{title}</Link>
          : <span className="block truncate font-medium" title={humanize(item.title)}>{title}</span>}
        {item.detail && <span className="block truncate text-xs text-ink-3" title={humanize(item.detail)}><CodedText text={item.detail} /></span>}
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

/** What went through and what was refused, from whatever shape the action answers with. */
function outcome(result: unknown, label: string): { tone: "good" | "bad"; text: string; details?: [string, string][] } {
  if (typeof result === "string" && result) return { tone: "good", text: result };
  if (!result || typeof result !== "object") return { tone: "good", text: `${label}: done.` };
  const r = result as { message?: string; refused?: Record<string, string>; claimed?: string[]; unclaimed?: string[]; done?: string[]; journal_entry?: string };
  const refused = Object.entries(r.refused ?? {});
  const through = (r.claimed ?? r.unclaimed ?? r.done ?? []).length;
  if (refused.length) {
    return { tone: "bad", text: `${through ? `${count(through)} went through; ` : ""}${count(refused.length)} refused. Do what each says first.`, details: refused };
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
        shell.notify(outcome(result, action.label));
        shell.refresh();
      }}>
      <p className="font-medium"><CodedText text={item.title} /></p>
      {item.detail && <p className="mt-1 text-ink-2"><CodedText text={item.detail} /></p>}
      <p className="mt-2 tabular-nums text-ink-2">
        {item.count ? `${count(item.count)} ${item.count === 1 ? "document" : "documents"}` : ""}
        {item.count && item.amount != null ? " · " : ""}
        {item.amount != null ? rupees(item.amount) : ""}
      </p>
      {/(pull_now|ims_upload|ims_download|regenerate_2b)$/.test(action.method)
        ? <p className="mt-2 text-ink-3">This reaches the GST portal now, with the GSTIN's saved session.</p>
        : <p className="mt-2 text-ink-3">Each document is checked first, as when done by hand; anything refused is listed afterwards with why.</p>}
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
    }))
    .sort((x, y) => Number(y.tone === "red") - Number(x.tone === "red"));
  if (loaded.error) return <Message tone="error">{loaded.error}</Message>;
  if (!loaded.data) return <div className="card px-4 py-6 text-sm text-ink-3">Working out what needs you…</div>;
  return <NeedsYouCard shell={shell} items={kept(items).slice(0, 10)} showGstin={false} />;
}

function TilesCard({ shell, boot, gstin, note }: { shell: GstShell; boot: ReadyBoot; gstin: string; note: string }) {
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
        <p className="text-xs text-ink-3" title={note}>The comparison with the portal and IMS is not available from this server; the claim register since {periodLabel(boot.start_period)}.</p>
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
