// Autopilot on Home: one line saying what the system did by itself today and when it last ran, the one thing it
// needs from a person (an OTP for a GSTIN whose portal session expired), "Run now" in More, and the Activity drawer:
// today's actions, each with Undo while it can still be undone.
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Icon from "../components/Icon";
import {
  autopilotRun, autopilotUndo, getAutopilotActivity, getAutopilotStatus, type AutopilotAction, type AutopilotDid, type AutopilotStatus,
  type ReadyBoot,
} from "./api";
import { ConfirmDialog } from "./actions";
import { clock, useGstLoad } from "./fresh";
import { count, deskUrl, humanize, isBill, periodLabel, settingsRoute } from "./format";
import type { GstShell } from "./GstLayout";
import OtpDialog from "./OtpDialog";
import { Badge, MoreMenu, useFocusTrap } from "./ui";

const DID_LABEL: [keyof AutopilotDid, string, string][] = [
  ["linked", "linked", "Portal documents linked to their one exact bill"],
  ["accepted", "accepted in IMS", "Exact matches accepted in IMS"],
  ["uploaded", "uploaded", "IMS uploads to the portal"],
  ["claimed", "claimed", "Bills ready for the open return, claimed"],
  ["drafts", "reversal drafts", "Rule 37 / 42 / 43 reversals booked as draft journal entries"],
];

export const didTotal = (did: Partial<AutopilotDid> | null | undefined) =>
  DID_LABEL.reduce((t, [k]) => t + (Number(did?.[k]) || 0), 0);

/** "Autopilot did 1,286 things today · last run 10:42 · Activity" · "OTP needed for 09… [Enter OTP]" · More. */
export function AutopilotLine({ shell, boot, status, gstin }: { shell: GstShell; boot: ReadyBoot; status: AutopilotStatus; gstin: string }) {
  const [otp, setOtp] = useState<string | null>(null);
  const [activity, setActivity] = useState(false);
  const [run, setRun] = useState(false);
  const total = didTotal(status.did);
  const otpNeeded = (status.otp_needed ?? []).filter((g) => boot.gstins.some((x) => x.gstin === g));
  const errors = status.errors ?? [];
  const stateOf = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? "";
  const parts = DID_LABEL.filter(([k]) => Number(status.did?.[k]) > 0).map(([k, label]) => `${count(status.did[k])} ${label}`);
  const canAct = !!boot.can_act;

  return (
    <section className="card flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5 text-sm" aria-label="Autopilot">
      <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${status.on ? "bg-accent-soft text-accent" : "bg-sunken text-ink-3"}`}>
        <Icon name="sparkles" className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1 basis-60">
        {status.on ? (
          <p>
            <span className="font-medium">
              {total ? <>Autopilot did <span className="tabular-nums">{count(total)}</span> {total === 1 ? "thing" : "things"} today</> : "Autopilot found nothing to do today"}
            </span>
            <span className="text-ink-3"> · {status.last_run ? <>last run {clock(status.last_run)}</> : "not run yet"}</span>
            {" · "}
            <button type="button" className="font-medium text-accent hover:underline" onClick={() => setActivity(true)}>Activity</button>
            {errors.length > 0 && (
              <button type="button" className="ml-1.5 text-xs font-medium text-amber-700 hover:underline dark:text-amber-400" onClick={() => setActivity(true)}>
                · {count(errors.length)} {errors.length === 1 ? "problem" : "problems"}
              </button>
            )}
          </p>
        ) : (
          <p>
            <span className="font-medium">Autopilot is off</span>
            <span className="text-ink-3"> · links, IMS accepts of exact matches, claims and reversal drafts wait for a person. Turn it on in </span>
            <a className="text-accent hover:underline" href={settingsRoute(boot)}>Settings</a>
            {" · "}
            <button type="button" className="font-medium text-accent hover:underline" onClick={() => setActivity(true)}>Activity</button>
          </p>
        )}
        {parts.length > 0 && <p className="text-xs text-ink-3">{parts.join(" · ")}</p>}
        {(status.notes ?? []).map((n, i) => <p key={i} className="text-xs text-amber-700 dark:text-amber-400">{humanize(n)}</p>)}
      </div>
      {otpNeeded.length > 0 && (
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-amber-700 dark:text-amber-400" title="The portal session expired: nothing reaches the portal for this GSTIN until an OTP is entered">
            OTP needed for <span className="tabular-nums">{otpNeeded[0]}</span>{otpNeeded.length > 1 ? ` and ${otpNeeded.length - 1} more` : ""}
          </span>
          {canAct && <button type="button" className="btn-primary h-7 px-2.5 text-xs" onClick={() => setOtp(otpNeeded[0])}><Icon name="key" className="h-3.5 w-3.5" /> Enter OTP</button>}
        </div>
      )}
      <MoreMenu label="More" iconOnly items={[
        canAct && status.on && { key: "run", label: <><Icon name="refresh" className="h-4 w-4" /> Run autopilot now</>, onSelect: () => setRun(true) },
        ...otpNeeded.slice(1).map((g) => canAct && { key: `otp-${g}`, label: <><Icon name="key" className="h-4 w-4" /> Enter OTP for {g}</>, onSelect: () => setOtp(g) }),
        { key: "activity", label: <><Icon name="steps" className="h-4 w-4" /> Today's activity</>, onSelect: () => setActivity(true) },
        { key: "portal", label: <><Icon name="cloud" className="h-4 w-4" /> Portal data</>, to: shell.link("/gst/portal") },
        { key: "settings", label: <><Icon name="settings" className="h-4 w-4" /> Settings</>, href: settingsRoute(boot) },
      ]} />

      {otp && <OtpDialog shell={shell} data={{ gstin: otp, state: stateOf(otp) }} onClose={() => setOtp(null)} />}
      {run && (
        <ConfirmDialog title="Run autopilot now" confirm="Run now" onClose={() => setRun(false)}
          run={async () => {
            const result = await autopilotRun(gstin || undefined);
            if (result?.skipped) shell.notify({ tone: "info", text: result.skipped });
            else {
              const runs = Object.entries(result?.gstins ?? {});
              const done = runs.reduce((t, [, r]) => t + didTotal(r), 0);
              const failed: [string, string][] = runs.flatMap(([g, r]) => [
                ...(r.busy ? [[g, typeof r.busy === "string" ? r.busy : "Another autopilot run holds this GSTIN: nothing was done for it now."] as [string, string]] : []),
                ...Object.entries(r.errors ?? {}).map(([step, why]): [string, string] => [`${g} · ${step}`, why]),
                ...(r.upload ? [[`${g} · upload`, r.upload] as [string, string]] : []),
              ]);
              shell.notify(failed.length
                ? { tone: "bad", text: `Autopilot did ${count(done)} ${done === 1 ? "thing" : "things"}; ${count(failed.length)} ${failed.length === 1 ? "note" : "notes"} below.`, details: failed }
                : { tone: "good", text: done ? `Autopilot did ${count(done)} ${done === 1 ? "thing" : "things"}: each is under Activity, with Undo.` : "Autopilot ran and found nothing new to do." });
            }
            shell.refresh();
          }}>
          <p>
            Run autopilot for {gstin ? <b className="tabular-nums">{gstin}</b> : "every GSTIN"} now, on the data already here? It links exact
            matches, accepts them in IMS, uploads its own acceptances (with a valid portal session), claims the bills ready for the open return
            and books Rule 37 / 42 / 43 reversals as draft journal entries.
          </p>
          <p className="mt-2 text-ink-3">It does not pull from the portal: the pull runs on its own schedule, and from Portal data.</p>
          <p className="mt-2 text-ink-3">It never rejects or keeps anything pending in IMS, never submits a journal entry, and every action can be undone from Activity until it reaches the portal.</p>
        </ConfirmDialog>
      )}
      {activity && <ActivityDrawer shell={shell} boot={boot} gstin={gstin} status={status} onClose={() => setActivity(false)} />}
    </section>
  );
}

/** Home could not load: the autopilot line from its own endpoint, or nothing when the server has none. */
export function AutopilotLoader({ shell, boot, gstin }: { shell: GstShell; boot: ReadyBoot; gstin: string }) {
  const loaded = useGstLoad(() => getAutopilotStatus(gstin || undefined), `${gstin}|${shell.version}`, { track: false });
  if (!loaded.data) return null;
  return <AutopilotLine shell={shell} boot={boot} status={loaded.data} gstin={gstin} />;
}

/** What Undo does, by the kind of action. */
function undoText(a: AutopilotAction) {
  switch (a.kind) {
    case "claim": return "The bill is unclaimed: back to Unclaimed, its ITC Claim Period back to Deferred.";
    case "accept": return "The document's IMS action goes back to what it was before. Once the acceptance is on the portal it cannot be undone here: change it in Compare.";
    case "link": return "The supplier document is unlinked from the bill, and its acceptance by autopilot with it (before upload).";
    case "draft": return "The draft journal entry is deleted.";
    default: return "The action is taken back where it still can be.";
  }
}

/** Where each kind's documents open: a bill in the drawer, a supplier document in IMS, a journal entry in Desk. */
function docTarget(a: AutopilotAction, name: string): { bill?: { doctype: string; name: string }; ims?: string; desk?: string } {
  if (a.kind === "claim") return { bill: { doctype: name.startsWith("BOE") ? "Bill of Entry" : "Purchase Invoice", name } };
  if (a.kind === "draft") return { desk: deskUrl("Journal Entry", name) };
  return { ims: name };
}

/** "09ABC…: 3 bills claimed" → "3 bills claimed" when the row's GSTIN is shown apart. */
const own = (a: AutopilotAction) => {
  const text = a.message ?? "";
  return a.gstin && text.startsWith(`${a.gstin}: `) ? text.slice(a.gstin.length + 2) : text;
};

const sameDay = (iso: string) => {
  const when = new Date(iso.replace(" ", "T"));
  return !Number.isNaN(when.getTime()) && when.toDateString() === new Date().toDateString();
};

/** Today's autopilot actions, newest first, each with Undo while it can be undone. */
function ActivityDrawer({ shell, boot, gstin, status, onClose }: {
  shell: GstShell; boot: ReadyBoot; gstin: string; status: AutopilotStatus; onClose: () => void;
}) {
  const loaded = useGstLoad(() => getAutopilotActivity(gstin || undefined), `${gstin}|${shell.version}`, { track: false });
  const [undo, setUndo] = useState<AutopilotAction | null>(null);
  const [refused, setRefused] = useState<Record<string, string>>({});
  const panel = useRef<HTMLElement>(null);
  useFocusTrap(panel);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !undo && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, undo]);
  // Today's actions; failures are listed apart, above.
  const rows = (loaded.data ?? []).filter((a) => a.kind !== "error" && (!a.at || sameDay(a.at)));
  const total = didTotal(status.did);
  const canAct = !!boot.can_act;

  const navigate = useNavigate();
  const open = (a: AutopilotAction, name: string) => {
    const t = docTarget(a, name);
    if (t.bill && isBill(t.bill.doctype)) {
      onClose();
      shell.openBill(t.bill);
    } else if (t.ims) {
      onClose();
      navigate(shell.link("/gst/ims", { gstin: a.gstin ?? undefined, view: "all", q: t.ims, period: undefined }));
    } else if (t.desk) window.open(t.desk, "_blank", "noreferrer");
  };

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label="Autopilot activity today">
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-[2px]" onClick={undo ? undefined : onClose} />
      <aside ref={panel} tabIndex={-1} className="absolute inset-y-0 right-0 flex w-full max-w-xl flex-col border-l border-line bg-surface shadow-pop outline-none">
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            <div className="caps">Autopilot · today</div>
            <h2 className="text-lg font-semibold tracking-tight">
              {total ? `${count(total)} ${total === 1 ? "thing" : "things"} done` : "Nothing done yet today"}
            </h2>
            <p className="text-xs text-ink-3">
              {gstin ? <span className="tabular-nums">{gstin}</span> : "Every GSTIN"} · {status.last_run ? `last run ${clock(status.last_run)}` : "not run yet"}
            </p>
          </div>
          <button className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 text-sm">
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {DID_LABEL.map(([k, label, help]) => (
              <div key={k} className="rounded-lg bg-sunken/60 px-3 py-2" title={help}>
                <dt className="caps">{label}</dt>
                <dd className="text-lg font-semibold tabular-nums">{count(Number(status.did?.[k]) || 0)}</dd>
              </div>
            ))}
          </dl>

          {(status.errors ?? []).length > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
              <h3 className="font-medium">What autopilot could not do</h3>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs">
                {status.errors.map((e, i) => <li key={i}>{humanize(e)}</li>)}
              </ul>
            </div>
          )}

          <section>
            <h3 className="caps mb-2">Each action</h3>
            {loaded.error && (
              <p className="text-ink-3">
                The list of today's actions is not available from this server. Every action is in the GST Log, source Autopilot:{" "}
                <a className="text-accent hover:underline" href="/app/gst-log?source=Autopilot" target="_blank" rel="noreferrer">open the log</a>.
              </p>
            )}
            {!loaded.error && !loaded.data && <p className="text-ink-3">Loading…</p>}
            {loaded.data && !rows.length && <p className="text-ink-3">No action today.</p>}
            {rows.length > 0 && (
              <ol className={`divide-y divide-line rounded-lg border border-line transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
                {rows.map((a) => {
                  const refs = a.documents ?? [];
                  const undoable = canAct && !a.undone && a.undo_ok && !refused[a.name];
                  return (
                    <li key={a.name} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-3 py-2.5">
                      <span className="w-12 shrink-0 pt-0.5 text-xs tabular-nums text-ink-3">{a.at ? clock(a.at) : ""}</span>
                      <div className="min-w-0 flex-1 basis-48">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <span className="font-medium">{humanize(a.action)}</span>
                          {a.undone && <Badge tone="muted">undone</Badge>}
                          {a.period && <span className="text-xs text-ink-3">{periodLabel(a.period)}</span>}
                          {!gstin && a.gstin && <span className="text-xs tabular-nums text-ink-3">{a.gstin}</span>}
                        </div>
                        {refs.length > 0 && (
                          <p className="mt-0.5 flex flex-wrap gap-x-2 text-xs">
                            {refs.slice(0, 6).map((r) => (
                              <button key={r} type="button" className="text-accent hover:underline" onClick={() => open(a, r)}>{r}</button>
                            ))}
                            {refs.length > 6 && <span className="text-ink-3">and {count(refs.length - 6)} more</span>}
                          </p>
                        )}
                        {a.message && <p className="mt-0.5 text-xs text-ink-2">{humanize(own(a))}</p>}
                        {(refused[a.name] || (!a.undone && !a.undo_ok && a.why)) && (
                          <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">{humanize(refused[a.name] || a.why)}</p>
                        )}
                      </div>
                      {undoable && (
                        <button type="button" className="btn h-7 shrink-0 px-2 text-xs" onClick={() => setUndo(a)}>
                          <Icon name="undo" className="h-3.5 w-3.5" /> Undo
                        </button>
                      )}
                    </li>
                  );
                })}
              </ol>
            )}
          </section>
          <p className="text-xs text-ink-3">
            Autopilot never rejects a document or keeps it pending in IMS, and never submits a journal entry: those stay yours, in{" "}
            <Link className="text-accent hover:underline" to={shell.link("/gst/compare")} onClick={onClose}>Compare</Link>.
          </p>
        </div>
      </aside>

      {undo && (
        <ConfirmDialog title={`Undo: ${humanize(undo.action)}`} confirm="Undo" danger onClose={() => setUndo(null)}
          run={async () => {
            try {
              const result = await autopilotUndo(undo.name);
              const message = typeof result === "string" ? result : result?.message;
              shell.notify({ tone: "good", text: message || `${humanize(undo.action)} is undone.` });
              shell.refresh();
            } catch (e) {
              // Refused (such as already on the portal): said on the row, and the dialog closes.
              setRefused((r) => ({ ...r, [undo.name]: (e as Error).message }));
            }
          }}>
          <p>{undoText(undo)}</p>
          {undo.message && <p className="mt-2 text-ink-3">{humanize(own(undo))}</p>}
          <p className="mt-1 text-ink-3">Autopilot does not do it again: it is a person's decision from now on.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
