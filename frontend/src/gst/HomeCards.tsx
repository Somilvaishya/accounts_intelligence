// Three small things on the Dashboard: what is left to set up (only what is not done, one action or link each), a
// line when a notice or application is due or overdue, and the ITC bridge: the ITC of the bills posted in the month
// against the ITC claimed in its return, walked line by line.
import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import { RolesDialog } from "./AccountRoles";
import { getCases, getItcBridge, getSetupChecklist, runHomeAction, type SetupItem } from "./api";
import { ConfirmDialog, whenBoot } from "./actions";
import { useGstLoad } from "./fresh";
import { PAGE_LABEL, count, gstinPlace, humanize, periodLabel, rupees, taxOf } from "./format";
import type { GstShell } from "./GstLayout";
import { CodedText } from "./hints";
import OtpDialog from "./OtpDialog";
import { Dialog } from "./ui";
import { WalkTable, isNil, lineSign, pickDrill, shownHeads, walkSum, type WalkRow } from "./Walk";

/** Setup items shown before "+N more". */
const SETUP_SHOWN = 3;
/** The checklist item of the GST account roles: its button opens the review of the suggestion (gst/AccountRoles). */
const ROLES_ITEM = "account_roles";

// Setup checklist --------------------------------------------------------------------------------------------------
/** "Finish setting up": the items not done (of the GSTIN shown, and the company's own), each with its one action or
 * link. Nothing shows when all is done, or on a server that has no checklist. */
export function SetupCard({ shell }: { shell: GstShell }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getSetupChecklist()), `${shell.version}|${!!shell.boot}`, { track: false });
  const [ask, setAsk] = useState<SetupItem | null>(null);
  const [otp, setOtp] = useState<string | null>(null);
  const [roles, setRoles] = useState(false);
  const [all, setAll] = useState(false);
  const items = (Array.isArray(loaded.data) ? loaded.data : [])
    .filter((i) => !i.done && (!shell.gstin || !i.gstin || i.gstin === shell.gstin));
  if (!items.length) return null;
  const shown = all ? items : items.slice(0, SETUP_SHOWN);
  const canAct = !!shell.boot?.can_act;
  const place = (g: string | null) => (g ? gstinPlace(shell.boot?.gstins.find((x) => x.gstin === g)) || g : "");
  const act = (item: SetupItem) => {
    const g = item.action?.args?.gstin;
    if (item.action && /request_otp$/.test(item.action.method) && typeof g === "string") setOtp(g);
    else setAsk(item);
  };
  return (
    <section className="card overflow-hidden" aria-labelledby="setup-title">
      <div className="flex items-baseline justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id="setup-title" className="font-semibold tracking-tight">Finish setting up</h2>
        <span className="text-xs tabular-nums text-ink-3">{count(items.length)} left</span>
      </div>
      <ul className="divide-y divide-line">
        {shown.map((item) => {
          const to = item.link ? shell.to(item.link) : null;
          return (
            <li key={`${item.key}|${item.gstin ?? ""}`} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              <span className="h-2.5 w-2.5 shrink-0 rounded-full border-2 border-amber-500" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <span className="block font-medium"><CodedText text={item.title} /></span>
                {(item.detail || item.gstin) && (
                  <span className="block text-xs text-ink-3">
                    {item.gstin && !shell.gstin && <span>{place(item.gstin)}{item.detail ? " · " : ""}</span>}
                    {item.detail && <CodedText text={item.detail} />}
                  </span>
                )}
              </div>
              {item.key === ROLES_ITEM ? (
                // Mapping the roles is reviewed first: the dialog lists the suggestion and maps it (one action).
                <button type="button" className="btn h-7 shrink-0 px-2.5 text-xs" onClick={() => setRoles(true)}>
                  {item.action && (shell.boot?.can_edit_settings ?? canAct) ? "Review & map" : "Review"}
                </button>
              ) : item.action && canAct ? (
                <button type="button" className="btn h-7 shrink-0 px-2.5 text-xs" onClick={() => act(item)}>{item.action.label}</button>
              ) : to && item.link ? (
                <Link to={to} className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-accent hover:underline">
                  {PAGE_LABEL[item.link.page] ?? "Open"} <Icon name="arrowRight" className="h-3 w-3" />
                </Link>
              ) : item.route && /^\/app\//.test(item.route) ? (
                <a href={item.route} target="_blank" rel="noreferrer" className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-accent hover:underline">
                  {/settings/.test(item.route) ? "Settings" : "Open in Desk"} <Icon name="external" className="h-3 w-3" />
                </a>
              ) : null}
            </li>
          );
        })}
      </ul>
      {items.length > SETUP_SHOWN && (
        <button type="button" className="w-full border-t border-line px-4 py-2 text-xs font-medium text-accent hover:bg-sunken" aria-expanded={all}
          onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `+${count(items.length - SETUP_SHOWN)} more`}
        </button>
      )}
      {ask?.action && (
        <ConfirmDialog title={ask.action.label} confirm={ask.action.label} onClose={() => setAsk(null)}
          run={async () => {
            await runHomeAction(ask.action!);
            shell.notify({ tone: "good", text: `${ask.action!.label}: done.` });
            shell.refresh();
          }}>
          <p className="font-medium"><CodedText text={ask.title} /></p>
          {ask.detail && <p className="mt-1 text-ink-2"><CodedText text={ask.detail} /></p>}
          {/(pull_now|ims_upload|ims_download|regenerate_2b)$/.test(ask.action.method) && (
            <p className="mt-2 text-ink-3">This reaches the GST portal now, with the GSTIN's saved session.</p>
          )}
        </ConfirmDialog>
      )}
      {roles && <RolesDialog shell={shell} onClose={() => setRoles(false)} />}
      {otp && <OtpDialog shell={shell} data={{ gstin: otp, state: shell.boot?.gstins.find((g) => g.gstin === otp)?.state ?? "" }} onClose={() => setOtp(null)} />}
    </section>
  );
}

// Notices and applications --------------------------------------------------------------------------------------------
/** One line when a notice or application is overdue or due in the next seven days: nothing otherwise. */
export function CasesLine({ shell }: { shell: GstShell }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getCases(shell.gstin || undefined)), `${shell.gstin}|${shell.version}|${!!shell.boot}`, { track: false });
  const t = loaded.data?.totals;
  if (!t || (!t.overdue && !t.due_7d)) return null;
  const red = t.overdue > 0;
  const parts = [
    t.overdue ? `${count(t.overdue)} ${t.overdue === 1 ? "notice or application is" : "notices or applications are"} overdue` : "",
    t.due_7d ? `${count(t.due_7d)} due in the next 7 days` : "",
  ].filter(Boolean);
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border px-4 py-2.5 text-sm ${red
      ? "border-rose-200 bg-rose-50/70 text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100"
      : "border-amber-200 bg-amber-50/70 text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100"}`} role={red ? "alert" : "status"}>
      <Icon name="gavel" className="h-4 w-4 shrink-0" />
      <p className="min-w-0 flex-1 basis-56 font-medium">
        {parts.join(" · ")}
        {t.demand ? <span className="font-normal opacity-80"> · demand {rupees(t.demand)}, paid {rupees(t.paid)}</span> : null}
      </p>
      <Link to={shell.link("/gst/cases", { status: "open" })} className="inline-flex shrink-0 items-center gap-1 text-xs font-medium underline-offset-2 hover:underline">
        Open notices <Icon name="arrowRight" className="h-3 w-3" />
      </Link>
    </div>
  );
}

// ITC bridge -------------------------------------------------------------------------------------------------------
/** "Why posting month ≠ claim month": the books' ITC of the bills posted in the month, walked to the ITC claimed in
 * the month's return. One GSTIN at a time: the one at the top, else a choice here (the first by default). */
export function ItcBridgeDialog({ shell, period, onClose }: { shell: GstShell; period: string; onClose: () => void }) {
  const regular = (shell.boot?.gstins ?? []).filter((g) => !g.isd);
  const [gstin, setGstin] = useState(shell.gstin || regular[0]?.gstin || "");
  const loaded = useGstLoad(() => (gstin ? getItcBridge(gstin, period || undefined) : new Promise<never>(() => {})),
    `${gstin}|${period}|${shell.version}`, { track: false });
  const b = loaded.data?.gstin && loaded.data.gstin !== gstin ? undefined : loaded.data;
  const month = periodLabel(b?.period ?? period);
  let rows: WalkRow[] = [];
  let left = null as ReturnType<typeof walkSum> | null;
  if (b) {
    const reached = walkSum(b.by_posting ?? {}, b.lines ?? []);
    const end = { igst: b.by_claim?.igst ?? 0, cgst: b.by_claim?.cgst ?? 0, sgst: b.by_claim?.sgst ?? 0, cess: b.by_claim?.cess ?? 0 };
    left = b.difference
      ? { igst: b.difference.igst ?? 0, cgst: b.difference.cgst ?? 0, sgst: b.difference.sgst ?? 0, cess: b.difference.cess ?? 0 }
      : { igst: end.igst - reached.igst, cgst: end.cgst - reached.cgst, sgst: end.sgst - reached.sgst, cess: end.cess - reached.cess };
    rows = [
      { key: "start", label: `ITC of bills posted in ${month} (books)`, heads: b.by_posting ?? {}, drill: pickDrill(b.drill, "by_posting"), tone: "start" },
      // Only the lines that move the figure: a nil line says nothing.
      ...(b.lines ?? []).filter((l) => !isNil(l.heads)).map((l, i): WalkRow => ({
        key: l.key ?? `l${i}`, sign: lineSign(l), label: humanize(l.label), note: l.note ? humanize(l.note) : undefined, heads: shownHeads(l),
        drill: pickDrill(l.drill), tone: lineSign(l) === "Add" ? "add" : "less",
      })),
      { key: "end", label: `ITC claimed in ${month}'s GSTR-3B (4C)`, heads: end, drill: pickDrill(b.drill, "by_claim"), tone: "end" },
      { key: "diff", label: isNil(left) ? "Difference: nil" : "Difference nothing explains", heads: left, tone: isNil(left) ? "nil" : "bad" },
    ];
  }
  return (
    <Dialog title={`Why posting month ≠ claim month · ${month}`} onClose={onClose} wide>
      <p className="text-ink-2">
        A bill's ITC is in the books in the month it is posted, but in the return of the month it is claimed: its supplier
        document may come later, it may be deferred, or not claimable. The lines say why the two differ.
      </p>
      {!shell.gstin && regular.length > 1 && (
        <label className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-ink-3">GSTIN</span>
          <select className="field w-full min-w-0 max-w-full sm:w-auto" value={gstin} onChange={(e) => setGstin(e.target.value)}>
            {regular.map((g) => <option key={g.gstin} value={g.gstin}>{gstinPlace(g)} · {g.gstin}</option>)}
          </select>
        </label>
      )}
      {b?.note && <p className="mt-2 text-sm text-amber-700 dark:text-amber-400">{humanize(b.note)}</p>}
      {loaded.error && <p className="mt-3 text-sm text-rose-700 dark:text-rose-400">{humanize(loaded.error)}</p>}
      {!b && !loaded.error && <p className="mt-3 text-sm text-ink-3">Working it out…</p>}
      {b && (
        <div className="-mx-4 mt-3 border-y border-line">
          <WalkTable rows={rows} label="ITC bridge" />
        </div>
      )}
      {b && left && !isNil(left) && (
        <p className="mt-2 text-xs text-rose-700 dark:text-rose-400">
          {rupees(taxOf(left))} is not explained by the lines: open the figures above for their bills.
        </p>
      )}
    </Dialog>
  );
}
