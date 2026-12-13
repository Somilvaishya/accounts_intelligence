// "Ask AI": the page's assistant runs in Frappe Flow (2026-12-14). One call starts a chat with the page's agent
// (flow_agents.open_session: GST Assistant or Inter-company Assistant, with the page's title and, from a page's own
// "Ask about this", a first question), then Flow's panel opens it (window.flow, which Frappe adds to every app page
// once Flow is set up; Cmd/Ctrl+I toggles it). Without Flow, or before it has a model, a short note says what to set up.
import { useEffect, useState } from "react";
import { call } from "../api";
import Icon from "./Icon";

export type AiKind = "gst" | "intercompany";

declare global {
  interface Window {
    flow?: { open: (options?: { session?: string }) => void; toggle: () => void };
  }
}

type Opened = { ok: true; session: string; agent: string } | { ok: false; reason: string; setup?: string };
type Note = { reason: string; setup?: string };

const NOTE = "ai-ask-note";

/** Start a chat with the page's assistant and open it; a note when it cannot (no Flow, no model, server down). */
export async function askAI(kind: AiKind, title?: string, question?: string) {
  let opened: Opened;
  try {
    opened = await call<Opened>("flow_agents.open_session", { kind, title, question }, true);
  } catch (e) {
    opened = { ok: false, reason: (e as Error).message };
  }
  if (opened.ok && window.flow) {
    window.flow.open({ session: opened.session });
    return;
  }
  const detail: Note = opened.ok
    ? { reason: "The chat is ready, but Frappe's AI panel is not on this page yet: reload the page, then press Ask AI again." }
    : { reason: opened.reason, setup: opened.setup };
  window.dispatchEvent(new CustomEvent<Note>(NOTE, { detail }));
}

/** The header button, and the note it may show. */
export function AskAIButton({ kind, title, className = "btn" }: { kind: AiKind; title?: string; className?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <>
      <button type="button" className={className} disabled={busy} title="Ask the AI assistant about this page (Ctrl/Cmd+I opens the panel)"
        onClick={async () => {
          setBusy(true);
          try {
            await askAI(kind, title);
          } finally {
            setBusy(false);
          }
        }}>
        <Icon name="sparkles" className="h-4 w-4 text-accent" />
        <span className="hidden sm:inline">{busy ? "Opening…" : "Ask AI"}</span>
      </button>
      <AskAINote />
    </>
  );
}

/** Why the assistant could not open, with the way to set Flow up when that is the reason. */
export function AskAINote() {
  const [note, setNote] = useState<Note | null>(null);
  useEffect(() => {
    const show = (e: Event) => setNote((e as CustomEvent<Note>).detail);
    window.addEventListener(NOTE, show);
    return () => window.removeEventListener(NOTE, show);
  }, []);
  if (!note) return null;
  return (
    <div className="fixed inset-0 z-[80] flex items-start justify-center bg-slate-900/30 px-4 pt-24" onClick={() => setNote(null)}>
      <div role="dialog" aria-label="AI assistant" className="card w-full max-w-sm space-y-3 p-4 text-sm" onClick={(e) => e.stopPropagation()}>
        <p className="flex items-center gap-2 font-semibold"><Icon name="sparkles" className="h-4 w-4 text-accent" /> AI assistant</p>
        <p className="text-ink-2">{note.reason}</p>
        <div className="flex justify-end gap-2">
          {note.setup && <a className="btn-primary" href={note.setup} target="_blank" rel="noreferrer">Set up Flow</a>}
          <button type="button" className="btn" onClick={() => setNote(null)}>Close</button>
        </div>
      </div>
    </div>
  );
}
