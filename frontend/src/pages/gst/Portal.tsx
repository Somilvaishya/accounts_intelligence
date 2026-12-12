// Portal data: for each GSTIN, which months' GSTR-2B, GSTR-3B status and filed figures have arrived, the portal
// session, the last pull, and the buttons that reach the portal (only on a person's click): Pull now, Regenerate
// GSTR-2B, and the OTP login.
import { useState } from "react";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { ago } from "../../format";
import { Message } from "../../Layout";
import {
  authenticateOtp, getPortal, pullNow, regenerate2b, requestOtp, type MissingItem, type PortalMonth, type PortalStatus,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { BADGE, MISSING, PERIOD_TONE, codeOrder, humanize, periodLabel, quarter, type Tone } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, Dialog, ErrorText, GstinPicker, PageHead, PeriodChip, usePeriodFilter, type PeriodFilter } from "../../gst/ui";

type Dialogs = { kind: "pull" | "regenerate" | "otp"; gstin: PortalStatus };

const TWO_B: Record<PortalMonth["gstr2b"], [Tone | "none", string]> = {
  downloaded: ["good", "Downloaded"],
  "no data": ["muted", "No data"],
  missing: ["bad", "Missing"],
  "not due": ["none", "Not due"],
};
const THREE_B: Record<PortalMonth["gstr3b"], [Tone | "none", string]> = {
  filed: ["good", "Filed"],
  "not verified": ["warn", "No ARN"],
  unknown: ["bad", "Unknown"],
  "not due": ["none", "Not due"],
};

export default function Portal() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [dialog, setDialog] = useState<Dialogs | null>(null);
  // Opened from a month close step: the missing data of that GSTR-3B period (and of the GSTIN as a whole).
  const only = usePeriodFilter();
  const loaded = useLoad(() => whenBoot(shell, () => getPortal(gstin)), `${gstin}|${shell.version}|${!!boot}`);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;

  return (
    <div className="space-y-5">
      <PageHead title="Portal data" caption={<>What has arrived from the GST portal, month by month · scheduled pulls are {boot.pull_enabled ? "on" : "off"}</>}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
        <PeriodChip filter={only} />
      </PageHead>

      {boot.can_act && !boot.pull_enabled && (
        <p className="rounded-lg border border-line bg-surface px-3 py-2 text-xs text-ink-2">
          <b>Pull from GST Portal</b> is off in Accounts Intelligence Settings, so nothing is sent to the portal: Pull now,
          Regenerate 2B and the OTP login stay off until it is turned on.
        </p>
      )}
      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data?.length === 0 && <Message>The company has no GSTIN on its addresses.</Message>}
      {loaded.data && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {loaded.data.map((g) => <GstinCard key={g.gstin} data={g} shell={shell} only={only} onDialog={setDialog} />)}
        </div>
      )}

      {dialog?.kind === "pull" && (
        <ConfirmDialog title={`Pull now · ${dialog.gstin.gstin}`} confirm="Pull now" onClose={() => setDialog(null)}
          run={async () => {
            await pullNow(dialog.gstin.gstin);
            shell.notify({ tone: "good", text: `A pull for ${dialog.gstin.gstin} is queued. Its result shows here when it finishes.` });
            shell.refresh();
          }}>
          <p>
            Fetch IMS, GSTR-2B and filed GSTR-3B figures for <b>{dialog.gstin.state}</b> <span className="tabular-nums">{dialog.gstin.gstin}</span> from
            the GST portal now, in the background? This calls the portal with the saved session.
          </p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "regenerate" && <RegenerateDialog shell={shell} data={dialog.gstin} onClose={() => setDialog(null)} />}
      {dialog?.kind === "otp" && <OtpDialog shell={shell} data={dialog.gstin} onClose={() => setDialog(null)} />}
    </div>
  );
}

function GstinCard({ data, shell, only, onDialog }: { data: PortalStatus; shell: GstShell; only: PeriodFilter; onDialog: (d: Dialogs) => void }) {
  // An item of no period is of the GSTIN as a whole: it belongs to every period.
  const items = data.items.filter((i) => !i.period || only.has(i.period));
  const canAct = !!shell.boot?.can_act;
  const pullsOn = !!shell.boot?.pull_enabled;
  const off = "Pull from GST Portal is off in Accounts Intelligence Settings.";
  const noSession = "Log in with an OTP first: the portal session has expired.";
  const live = pullsOn && data.session_valid;
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="font-semibold tracking-tight">{data.state} <span className="text-sm font-normal tabular-nums text-ink-3">{data.gstin}</span></h2>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
            {data.session_valid
              ? <Badge tone="good">Session valid until {formatTime(data.session_expiry)}</Badge>
              : <Badge tone="bad">{data.session_expiry ? `Session expired ${ago(data.session_expiry)}` : "No portal session"}</Badge>}
          </div>
        </div>
        {canAct && (
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={!live} title={!pullsOn ? off : data.session_valid ? "Fetch from the portal now" : noSession}
              onClick={() => onDialog({ kind: "pull", gstin: data })}>
              <Icon name="refresh" /> Pull now
            </button>
            <button className="btn" disabled={!live} title={!pullsOn ? off : data.session_valid ? "Regenerate a month's GSTR-2B" : noSession}
              onClick={() => onDialog({ kind: "regenerate", gstin: data })}>
              Regenerate 2B
            </button>
            <button className={data.session_valid || !pullsOn ? "btn" : "btn-primary disabled:opacity-50"} disabled={!pullsOn}
              title={pullsOn ? "Log the GSTIN in to the GST portal" : off} onClick={() => onDialog({ kind: "otp", gstin: data })}>
              <Icon name="key" /> {data.session_valid ? "Log in again" : "Log in with OTP"}
            </button>
          </div>
        )}
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 border-b border-line px-4 py-3 text-sm md:grid-cols-4">
        <Stamp label="Last pull" value={ago(data.last_pull)} title={data.last_pull} caption={data.last_pull_result} />
        <Stamp label="IMS received" value={ago(data.last_ims_received)} title={data.last_ims_received} />
        <Stamp label="IMS uploaded" value={ago(data.last_ims_upload)} title={data.last_ims_upload} />
        <Stamp label={only.period ? `Missing · ${only.label}` : "Missing"} value={String(items.length)} tone={items.length ? "bad" : "good"} />
      </dl>

      <Matrix months={data.months} />
      {items.length > 0 && <Items items={items} />}
    </section>
  );
}

function Stamp({ label, value, title, caption, tone }: { label: string; value: string; title?: string | null; caption?: string | null; tone?: "good" | "bad" }) {
  const color = tone === "bad" ? "text-rose-700 dark:text-rose-400" : tone === "good" ? "text-emerald-700 dark:text-emerald-400" : "";
  return (
    <div className="min-w-0">
      <dt className="caps">{label}</dt>
      <dd className={`font-medium ${color}`} title={title ?? undefined}>{value}</dd>
      {caption && <dd className="truncate text-xs text-ink-3" title={caption}>{caption}</dd>}
    </div>
  );
}

function Cell({ tone, label, title }: { tone: Tone | "none"; label: string; title?: string }) {
  if (tone === "none") return <span className="block text-center text-[11px] text-ink-3/60" title={title ?? label}>·</span>;
  return (
    <span title={title ?? label} className={`block whitespace-nowrap rounded px-1.5 py-1 text-center text-[11px] font-medium ring-1 ring-inset ${BADGE[tone]}`}>
      {label}
    </span>
  );
}

function Matrix({ months }: { months: PortalMonth[] }) {
  const shown = [...months].reverse();
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" style={{ minWidth: `${140 + shown.length * 96}px` }}>
        <thead className="bg-sunken/60">
          <tr className="caps">
            <th className="sticky left-0 bg-sunken px-4 py-2 text-left font-semibold">Source</th>
            {shown.map((m) => <th key={m.period} className="px-1.5 py-2 text-center font-semibold">{periodLabel(m.period)}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          <tr>
            <td className="sticky left-0 bg-surface px-4 py-2 text-ink-2">GSTR-2B</td>
            {shown.map((m) => <td key={m.period} className="px-1.5 py-1.5"><Cell tone={TWO_B[m.gstr2b][0]} label={TWO_B[m.gstr2b][1]} /></td>)}
          </tr>
          <tr>
            <td className="sticky left-0 bg-surface px-4 py-2 text-ink-2">GSTR-3B</td>
            {shown.map((m) => (
              <td key={m.period} className="px-1.5 py-1.5">
                <Cell tone={THREE_B[m.gstr3b][0]} label={THREE_B[m.gstr3b][1]}
                  title={[m.return_period && m.return_period !== m.period ? `Filed in the quarter's GSTR-3B, ${quarter(m.return_period).label}` : "",
                    m.gstr3b === "not verified" ? "Marked filed without an ARN" : ""].filter(Boolean).join(". ") || undefined} />
              </td>
            ))}
          </tr>
          <tr>
            <td className="sticky left-0 bg-surface px-4 py-2 text-ink-2">Filed figures</td>
            {shown.map((m) => {
              const missing = m.missing.includes("D3");
              const tone: Tone | "none" = missing ? "bad" : m.figures ? PERIOD_TONE[m.figures] ?? "muted" : "none";
              return (
                <td key={m.period} className="px-1.5 py-1.5">
                  <Cell tone={tone} label={missing ? "Missing" : m.figures === "Awaiting filed data" ? "Awaiting" : m.figures ?? "—"} title={m.figures ?? undefined} />
                </td>
              );
            })}
          </tr>
          <tr>
            <td className="sticky left-0 bg-surface px-4 py-2 text-ink-2">Missing</td>
            {shown.map((m) => (
              <td key={m.period} className="px-1.5 py-1.5 text-center text-[11px] font-semibold text-rose-700 dark:text-rose-400" title={m.missing.map((c) => `${c} ${MISSING[c] ?? ""}`).join("\n")}>
                {m.missing.join(" ")}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function Items({ items }: { items: MissingItem[] }) {
  const [all, setAll] = useState(false);
  const sorted = [...items].sort((a, b) => codeOrder(a.code, b.code));
  const list = all ? sorted : sorted.slice(0, 8);
  return (
    <div className="border-t border-line px-4 py-3">
      <h3 className="caps mb-2">Missing data</h3>
      <ul className="space-y-1.5 text-sm">
        {list.map((i, n) => (
          <li key={n} className="flex gap-2">
            <span className={`mt-0.5 shrink-0 rounded px-1.5 text-[11px] font-bold ${i.severity === "red" ? "bg-rose-600 text-white" : "bg-amber-500 text-white"}`}>{i.code}</span>
            <span className="min-w-0">
              {humanize(i.message)} <span className="text-xs text-ink-3">{humanize(i.action)}</span>
            </span>
          </li>
        ))}
      </ul>
      {items.length > 8 && (
        <button className="mt-2 text-xs font-medium text-accent hover:underline" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${items.length}`}</button>
      )}
    </div>
  );
}

function RegenerateDialog({ shell, data, onClose }: { shell: GstShell; data: PortalStatus; onClose: () => void }) {
  const choices = [...data.months].reverse().filter((m) => m.gstr2b !== "not due");
  const [period, setPeriod] = useState(choices[0]?.period ?? "");
  return (
    <ConfirmDialog title={`Regenerate GSTR-2B · ${data.gstin}`} confirm="Regenerate" onClose={onClose}
      run={async () => {
        if (!period) throw new Error("Choose a month.");
        await regenerate2b(data.gstin, period);
        shell.notify({ tone: "good", text: `GSTR-2B ${periodLabel(period)} of ${data.gstin} is being regenerated; it is downloaded again when ready.` });
        shell.refresh();
      }}>
      <p className="text-ink-2">
        Ask the portal to generate GSTR-2B again, then download it. Do this after IMS actions were uploaded later than the
        GSTR-2B was generated.
      </p>
      <label className="mt-3 block space-y-1">
        <span className="caps">Month</span>
        <select className="field w-full" value={period} onChange={(e) => setPeriod(e.target.value)}>
          {choices.map((m) => <option key={m.period} value={m.period}>{periodLabel(m.period)}</option>)}
        </select>
      </label>
    </ConfirmDialog>
  );
}

/** Request an OTP, then type it to log the GSTIN in to the portal (India Compliance's own calls). */
function OtpDialog({ shell, data, onClose }: { shell: GstShell; data: PortalStatus; onClose: () => void }) {
  const [sent, setSent] = useState(false);
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const errorType = (result: unknown) =>
    result && typeof result === "object" && "error_type" in result ? String((result as { error_type: unknown }).error_type) : null;

  const request = async () => {
    setBusy(true);
    setError("");
    try {
      const kind = errorType(await requestOtp(data.gstin));
      if (kind === "otp_requested") setSent(true);
      else setError(kind ? `The portal answered: ${kind}.` : "The portal did not send an OTP. Check the GSTIN's credentials in GST Settings.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const authenticate = async () => {
    setBusy(true);
    setError("");
    try {
      const kind = errorType(await authenticateOtp(data.gstin, otp.trim()));
      if (kind === "invalid_otp") setError("The OTP is wrong or has expired. Try again, or request a new one.");
      else if (kind) setError(`The portal answered: ${kind}.`);
      else {
        shell.notify({ tone: "good", text: `${data.gstin} is logged in to the GST portal.` });
        shell.refresh();
        onClose();
        return;
      }
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };

  return (
    <Dialog title={`Log in to the GST portal · ${data.gstin}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        {!sent
          ? <button className="btn-primary" onClick={request} disabled={busy}>{busy ? "Requesting…" : "Request OTP"}</button>
          : <button className="btn-primary" onClick={authenticate} disabled={busy || otp.trim().length < 4}>{busy ? "Checking…" : "Authenticate"}</button>}
      </>
    }>
      {!sent ? (
        <p className="text-ink-2">
          The portal sends a one-time password to the mobile number registered for <b>{data.state}</b> <span className="tabular-nums">{data.gstin}</span>.
        </p>
      ) : (
        <label className="block space-y-1">
          <span className="caps">OTP</span>
          <input className="field w-full text-center text-lg tracking-[0.4em] tabular-nums" inputMode="numeric" autoComplete="one-time-code"
            maxLength={8} value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))} autoFocus aria-label="OTP" />
          <span className="block text-xs text-ink-3">
            Sent. <button className="text-accent hover:underline" onClick={request} disabled={busy}>Send again</button>
          </span>
        </label>
      )}
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}

function formatTime(value: string | null) {
  if (!value) return "—";
  const d = new Date(value.replace(" ", "T"));
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
