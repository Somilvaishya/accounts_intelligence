// GST account roles: which of the company's ledger accounts holds which part of each GSTIN's GST (the credit ledger,
// unclaimed ITC, tax payable…), as the account names suggest them (gst/account_roles.py). One dialog, opened from the
// Dashboard's "Finish setting up" and from the Credit ledger page: the suggested rows by GSTIN, what the names cannot
// place, what looks redundant or legacy (move the balance, then disable), and accounts under the wrong root type. One
// primary action: map the new rows, after a confirm. Nothing is written until then.
import { useState, type ReactNode } from "react";
import Icon from "../components/Icon";
import { applyRoleSuggestion, getRoleSuggestion, type RoleSuggestion, type SuggestedRole } from "./api";
import { count, gstinPlace, humanize, rupees, settingsRoute } from "./format";
import { useGstLoad } from "./fresh";
import type { GstShell } from "./GstLayout";
import { ROLE_HELP } from "./help";
import { Badge, Dialog, ErrorText } from "./ui";

/** A row not in the settings' table yet, and its account not mapped as anything else: what "Map these" writes. */
export const toMap = (r: SuggestedRole) => !r.mapped && !r.mapped_as;

/** A role's name with its one line of help as the tooltip. */
export function RoleName({ role, className = "" }: { role: string; className?: string }) {
  const help = ROLE_HELP[role];
  return help
    ? <span title={`${role}: ${help}`} className={`cursor-help underline decoration-ink-3/50 decoration-dotted underline-offset-2 ${className}`}>{role}</span>
    : <span className={className}>{role}</span>;
}

/** The review of the suggested roles, and "Map these". */
export function RolesDialog({ shell, onClose }: { shell: GstShell; onClose: () => void }) {
  const loaded = useGstLoad(() => getRoleSuggestion(), `roles|${shell.version}`, { track: false });
  const [step, setStep] = useState<"review" | "confirm">("review");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const s = loaded.data;
  const rows = s?.rows.filter(toMap) ?? [];
  const accounts = new Set(rows.map((r) => r.account)).size;
  // Mapping writes Accounts Intelligence Settings: whoever may write them (older servers: the act roles).
  const canAct = !!(shell.boot?.can_edit_settings ?? shell.boot?.can_act);
  const settings = settingsRoute(shell.boot);
  const map = async () => {
    setBusy(true);
    setError("");
    try {
      const done = await applyRoleSuggestion(rows);
      shell.notify({
        tone: "good",
        text: done?.added
          ? `${count(done.added)} GST account role ${done.added === 1 ? "row is" : "rows are"} in Accounts Intelligence Settings now.`
          : "Every suggested row was there already: nothing was changed.",
      });
      shell.refresh();
      onClose();
    } catch (e) {
      setError(humanize((e as Error).message) || "The server refused it.");
      setBusy(false);
    }
  };
  const settingsLink = (
    <a className="btn mr-auto" href={settings} target="_blank" rel="noreferrer" title="The GST account roles table in Accounts Intelligence Settings, in Desk">
      <Icon name="settings" className="h-3.5 w-3.5" /> Settings <Icon name="external" className="h-3 w-3" />
    </a>
  );
  const footer = step === "confirm" ? (
    <>
      <button className="btn" onClick={() => setStep("review")} disabled={busy}>Back</button>
      <button className="btn-primary" onClick={map} disabled={busy}>{busy ? "Working…" : `Yes, map ${count(rows.length)} ${rows.length === 1 ? "row" : "rows"}`}</button>
    </>
  ) : (
    <>
      {settingsLink}
      <button className="btn" onClick={onClose}>Close</button>
      <button className="btn-primary disabled:opacity-50" disabled={!s || !rows.length || !canAct} onClick={() => setStep("confirm")}
        title={!canAct ? "A System Manager or Accounts Intelligence Manager maps them" : !rows.length ? "Nothing new to map" : undefined}>
        Map these{rows.length ? ` (${count(rows.length)})` : ""}
      </button>
    </>
  );
  return (
    <Dialog title="GST account roles" onClose={onClose} busy={busy} wide footer={footer}>
      {step === "confirm" ? (
        <div className="space-y-2">
          <p>
            Write <b>{count(rows.length)} {rows.length === 1 ? "row" : "rows"}</b> ({count(accounts)} {accounts === 1 ? "account" : "accounts"}) into the GST
            account roles table of Accounts Intelligence Settings?
          </p>
          <p className="text-ink-2">
            Nothing else in the settings changes, and no entry is posted. Rows already in the table are skipped. If one row breaks
            the table's rules (one role and one head per account), nothing is written and the reason shows here.
          </p>
          <p className="text-ink-3">Check them afterwards in Settings; what the names could not place is mapped there by hand.</p>
          <ErrorText>{error}</ErrorText>
        </div>
      ) : (
        <Review shell={shell} s={s} error={loaded.error} />
      )}
    </Dialog>
  );
}

function Review({ shell, s, error }: { shell: GstShell; s: RoleSuggestion | undefined; error?: string | null }) {
  if (error) return <p className="text-rose-700 dark:text-rose-400">{humanize(error)}</p>;
  if (!s) return <p className="text-ink-3">Reading the chart of accounts…</p>;
  const place = (g: string) => {
    const known = shell.boot?.gstins.find((x) => x.gstin === g);
    return known ? gstinPlace(known) : s.gstins.find((x) => x.gstin === g)?.state ?? "";
  };
  const gstins = [...new Set([...s.gstins.map((g) => g.gstin), ...s.rows.map((r) => r.gstin)])].filter((g) => s.rows.some((r) => r.gstin === g));
  const ic = Object.values(s.india_compliance ?? {}).reduce((n, list) => n + list.length, 0);
  const fresh = s.rows.filter(toMap).length;
  return (
    <div className="space-y-4">
      <p className="text-ink-2">
        Which of your ledger accounts holds which part of each GSTIN's GST, read from the account names. With them mapped, the
        Credit ledger page checks each account against the filed returns. Nothing is written until you map them.
      </p>

      {!s.rows.length && <p className="rounded-lg bg-sunken px-3 py-2 text-ink-2">No account name reads like a GST role account (credit ledger, unclaimed ITC, tax payable…).</p>}
      {gstins.map((g) => {
        const list = s.rows.filter((r) => r.gstin === g);
        const n = list.filter(toMap).length;
        return (
          <section key={g} aria-label={`Suggested roles of ${g}`}>
            <h3 className="flex flex-wrap items-baseline gap-x-2 border-b border-line pb-1">
              <span className="font-semibold">{place(g) || g}</span>
              <span className="text-xs tabular-nums text-ink-3">{g}</span>
              <span className="ml-auto text-xs text-ink-3">{n ? `${count(n)} to map` : "all mapped"}{list.length > n ? ` · ${count(list.length - n)} mapped` : ""}</span>
            </h3>
            <ul className="divide-y divide-line">
              {list.map((r) => (
                <li key={`${r.role}|${r.tax_head}|${r.account}`} className={`flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-1.5 ${toMap(r) ? "" : "text-ink-3"}`} title={humanize(r.why)}>
                  <RoleName role={r.role} className="font-medium" />
                  <span className="text-xs text-ink-3">·</span>
                  <span className="text-xs font-semibold">{r.tax_head === "All" ? "every head" : r.tax_head}</span>
                  <span className="text-xs text-ink-3">·</span>
                  <span className="min-w-0 break-words">{r.account}</span>
                  <span className="ml-auto flex items-baseline gap-2">
                    {r.gl_entries ? <span className="text-[11px] tabular-nums text-ink-3">{count(r.gl_entries)} entries · {rupees(r.balance)}</span>
                      : <span className="text-[11px] text-ink-3">no entries yet</span>}
                    {r.mapped ? <Badge tone="good">mapped</Badge>
                      : r.mapped_as ? <Badge tone="warn" title={`Already mapped as ${r.mapped_as}: change it in Settings if this is right`}>mapped otherwise</Badge>
                      : <Badge tone="explained">new</Badge>}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        );
      })}

      {!!s.unplaced.length && (
        <Group title="Map by hand" caption="The name does not say which GSTIN or head: map these in Settings.">
          {s.unplaced.map((u) => (
            <li key={u.account} className="py-1.5">
              <span className="font-medium break-words">{u.account}</span>
              {u.role && <> <span className="text-xs text-ink-3">· reads like</span> <RoleName role={u.role} className="text-xs" /></>}
              <p className="text-xs text-ink-2">{humanize(u.why)}</p>
            </li>
          ))}
        </Group>
      )}

      {!!s.redundant.length && (
        <Group title="Redundant or legacy" caption="Move the balance by a journal entry with the GSTIN, then disable the account. Never delete: its history stays.">
          {s.redundant.map((r) => (
            <li key={r.account} className="py-1.5">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="min-w-0 font-medium break-words">{r.account}</span>
                <span className="ml-auto text-[11px] tabular-nums text-ink-3">{r.gl_entries ? `${count(r.gl_entries)} entries · balance ${rupees(r.balance)}` : "no entries"}</span>
              </div>
              <p className="text-xs text-ink-2">{humanize(r.why)}</p>
              <p className="text-xs"><span className="font-medium">Do:</span> {humanize(r.advice)}</p>
            </li>
          ))}
        </Group>
      )}

      {!!s.classification.length && (
        <Group title="Under the wrong root type" caption="Move each under a group of the right type in the chart of accounts, so the balance sheet shows it on the right side.">
          {s.classification.map((c) => (
            <li key={c.account} className="flex flex-wrap items-baseline gap-x-2 py-1.5">
              <span className="min-w-0 font-medium break-words">{c.account}</span>
              <span className="text-xs">is under <b>{c.root_type}</b>, belongs under <b>{c.expected}</b></span>
              <span className="basis-full text-xs text-ink-3">{humanize(c.why)}</span>
            </li>
          ))}
        </Group>
      )}

      {ic > 0 && (
        <p className="text-xs text-ink-3">
          India Compliance's own GST accounts (Input, Output, reverse charge: {count(ic)}) stay in its GST Settings and take no role here.
        </p>
      )}
      {fresh === 0 && !!s.rows.length && <p className="text-xs text-ink-3">Every suggested row is mapped already.</p>}

      <details className="rounded-lg border border-line px-3 py-2">
        <summary className="cursor-pointer text-xs font-medium text-ink-2">What each role holds</summary>
        <dl className="mt-2 space-y-1.5 text-xs">
          {Object.entries(ROLE_HELP).map(([role, help]) => (
            <div key={role}><dt className="inline font-semibold">{role}:</dt> <dd className="inline text-ink-2">{help}</dd></div>
          ))}
        </dl>
      </details>
    </div>
  );
}

function Group({ title, caption, children }: { title: string; caption: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <h3 className="border-b border-line pb-1 font-semibold">{title}</h3>
      <p className="mt-1 text-xs text-ink-3">{caption}</p>
      <ul className="divide-y divide-line">{children}</ul>
    </section>
  );
}
