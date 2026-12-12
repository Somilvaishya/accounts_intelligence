// The dialogs behind every action that writes: confirm, defer, explain. Each shows the server's message when the
// call fails, and reloads the section's data when it goes through.
import { useState, type ReactNode } from "react";
import { Message } from "../Layout";
import {
  DEFER_REASONS, EXPLAIN_REASONS, claimBills, deferBill, explainItem, unclaimBills, type Outcome, type ReadyBoot,
  type RedItem,
} from "./api";
import { codeTitle, periodLabel } from "./format";
import type { GstShell } from "./GstLayout";
import { Dialog, ErrorText } from "./ui";

/** Ask before doing something; `run` throwing keeps the dialog open with the server's message. `disabled` holds
 * the confirm button back, such as while the dialog's own figures load. */
export function ConfirmDialog({ title, children, confirm, danger, disabled, run, onClose }: {
  title: string; children: ReactNode; confirm: string; danger?: boolean; disabled?: boolean; run: () => Promise<void>;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const go = async () => {
    setBusy(true);
    setError("");
    try {
      await run();
      onClose();
    } catch (e) {
      setError((e as Error).message || "The server refused it.");
      setBusy(false);
    }
  };
  return (
    <Dialog title={title} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className={danger ? "btn border-rose-300 text-rose-700 dark:border-rose-500/40 dark:text-rose-300" : "btn-primary disabled:opacity-50"}
          onClick={go} disabled={busy || disabled}>
          {busy ? "Working…" : confirm}
        </button>
      </>
    }>
      {children}
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}

/** Tell the person what went through and what was refused, then load the data again. `nothing` is said when the
 * server found nothing to do. */
export function report(shell: GstShell, outcome: Outcome, done: string, nothing = "Nothing was changed.") {
  const refused = Object.entries(outcome.refused ?? {});
  const through = (outcome.claimed ?? outcome.unclaimed ?? []).length;
  if (!through && !refused.length) shell.notify({ tone: "good", text: nothing });
  else if (!refused.length) shell.notify({ tone: "good", text: done });
  else {
    shell.notify({
      tone: "bad",
      text: `${through ? `${through} went through; ` : ""}${refused.length} refused. Do what each says first, then try again.`,
      details: refused,
    });
  }
  shell.refresh();
}

export interface BillLike {
  doctype: string;
  name: string;
  defer_reason?: string | null;
  defer_note?: string | null;
}

export function ClaimDialog({ shell, bill, period, onClose }: { shell: GstShell; bill: BillLike; period: string; onClose: () => void }) {
  return (
    <ConfirmDialog title={`Claim ${bill.name}`} confirm={`Claim in ${periodLabel(period)}`} onClose={onClose}
      run={async () => report(shell, await claimBills(bill.doctype, [bill.name], period), `${bill.name} is claimed in GSTR-3B ${periodLabel(period)}.`)}>
      <p>
        Claim the ITC of {bill.doctype} <b>{bill.name}</b> in GSTR-3B <b>{periodLabel(period)}</b>? The bill is checked
        again first; its ITC Claim Period (India Compliance's field on the bill) is set to the same period.
      </p>
    </ConfirmDialog>
  );
}

export function UnclaimDialog({ shell, bill, period, onClose }: { shell: GstShell; bill: BillLike; period?: string | null; onClose: () => void }) {
  return (
    <ConfirmDialog title={`Unclaim ${bill.name}`} confirm="Unclaim" danger onClose={onClose}
      run={async () => report(shell, await unclaimBills(bill.doctype, [bill.name]), `${bill.name} is unclaimed.`)}>
      <p>
        Take {bill.doctype} <b>{bill.name}</b> out of GSTR-3B {period ? <b>{periodLabel(period)}</b> : "its period"}? It goes
        back to Unclaimed and its ITC Claim Period to Deferred. A locked period refuses this.
      </p>
    </ConfirmDialog>
  );
}

/** Set, change or clear why an unclaimed bill waits. "Other" needs a note. */
export function DeferDialog({ shell, bill, onClose }: { shell: GstShell; bill: BillLike; onClose: () => void }) {
  const [reason, setReason] = useState(bill.defer_reason ?? "");
  const [note, setNote] = useState(bill.defer_note ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const needsNote = reason === "Other" && !note.trim();
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      // No reason, no note: clearing the reason clears both.
      await deferBill(bill.doctype, bill.name, reason, reason ? note.trim() : "");
      shell.notify({ tone: "good", text: reason ? `${bill.name} deferred: ${reason}.` : `${bill.name}'s defer reason is cleared.` });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title={`Defer ${bill.name}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={busy || needsNote || (!reason && !bill.defer_reason)}>
          {busy ? "Saving…" : reason ? "Defer" : "Clear reason"}
        </button>
      </>
    }>
      <div className="space-y-3">
        <p className="text-ink-2">Why is this bill not claimed yet? The reason shows on the bill and in the Claims list.</p>
        <label className="block space-y-1">
          <span className="caps">Reason</span>
          <select className="field w-full" value={reason} onChange={(e) => { setReason(e.target.value); if (!e.target.value) setNote(""); }}>
            <option value="">{bill.defer_reason ? "No reason (clear it and its note)" : "Choose a reason…"}</option>
            {DEFER_REASONS.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <label className="block space-y-1">
          <span className="caps">Note{reason === "Other" ? " (required)" : ""}</span>
          <textarea className="field h-20 w-full py-1.5 disabled:opacity-50" maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)}
            disabled={!reason} placeholder={reason ? "What is awaited, and from whom" : "Choose a reason first"} />
        </label>
      </div>
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}

/** Explain a red item: it stays listed, marked Explained, and never turns green. */
export function ExplainDialog({ shell, item, onClose }: { shell: GstShell; item: RedItem; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await explainItem(item, reason, note.trim());
      shell.notify({ tone: "good", text: `${item.code} on ${item.reference_name ?? item.period ?? item.gstin} is explained. It stays listed under Explained.` });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title={`Explain ${item.code} · ${item.reference_name ?? item.period ?? item.gstin}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={busy || !reason || !note.trim()}>{busy ? "Saving…" : "Explain"}</button>
      </>
    }>
      <div className="space-y-3">
        <p className="text-ink-2">{item.code}: {codeTitle(item.code) || "issue"}. The item stays on the red list, marked explained, with your note.</p>
        <label className="block space-y-1">
          <span className="caps">Reason</span>
          <select className="field w-full" value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">Choose a reason…</option>
            {EXPLAIN_REASONS.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <label className="block space-y-1">
          <span className="caps">Note (required)</span>
          <textarea className="field h-24 w-full py-1.5" maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="What was found, and why it is acceptable or what happens next" />
        </label>
      </div>
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}

/** Loading, failed, or GST control off: what a page shows before the boot data is in. */
export function bootGate(shell: GstShell): ReactNode | null {
  if (shell.bootError) return <Message tone="error">{shell.bootError}</Message>;
  if (!shell.boot) return <Message>Loading…</Message>;
  if (!readyBoot(shell)) {
    return <Message>GST control is off on this site. Turn it on in Accounts Intelligence Settings.</Message>;
  }
  if (shell.boot.pan_missing) {
    return (
      <Message tone="error">
        The company {shell.boot.company} has no PAN on its Company record. Only GSTINs that carry the company's PAN are
        shown here, so none is until it is set: enter the PAN on the Company (India Compliance's PAN field).
      </Message>
    );
  }
  return null;
}

/** The boot data once GST control is on, else undefined (bootGate says why). */
export function readyBoot(shell: GstShell): ReadyBoot | undefined {
  const boot = shell.boot;
  return boot?.enabled && boot.start_period ? (boot as ReadyBoot) : undefined;
}

/** Load only once the boot data is in and GST control is on; until then the page shows the gate's message. */
export function whenBoot<T>(shell: GstShell, load: () => Promise<T>): Promise<T> {
  return readyBoot(shell) ? load() : new Promise<T>(() => {});
}
