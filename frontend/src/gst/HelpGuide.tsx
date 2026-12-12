// The help guide on screen: a "What to do here" strip on every page (its text from help.ts, by the page's path),
// collapsed to one line once read, and the Help drawer with the year's calendar by cycle and the glossary.
import { useEffect, useRef, useState } from "react";
import Icon from "../components/Icon";
import { CALENDAR_HELP, DUTY_HELP, GLOSSARY, type HelpEntry } from "./help";
import { useFocusTrap } from "./ui";

const SEEN_KEY = "ai-gst-help-seen";

function seen(): Set<string> {
  try {
    return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]") as string[]);
  } catch {
    return new Set();
  }
}

function markSeen(key: string) {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify([...seen(), key]));
  } catch {
    // Not remembered: the strip opens again next time.
  }
}

/** The guide's text: what it is for, the steps, the rule behind it, what the system does by itself. */
export function HelpBody({ entry }: { entry: HelpEntry }) {
  return (
    <div className="space-y-2 text-sm">
      <p className="text-ink-2">{entry.what}</p>
      {entry.steps.length > 0 && (
        <ol className="list-decimal space-y-1 pl-5 text-ink-2">
          {entry.steps.map((s) => <li key={s}>{s}</li>)}
        </ol>
      )}
      {entry.rule && <p className="text-xs text-ink-3"><span className="font-semibold">Rule:</span> {entry.rule}</p>}
      {entry.auto && (
        <p className="flex items-start gap-1.5 text-xs text-accent">
          <Icon name="sparkles" className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {entry.auto}
        </p>
      )}
    </div>
  );
}

/** "What to do here" for the page: open the first time a page is seen, one line after that. */
export function PageHelp({ pageKey, entry }: { pageKey: string; entry: HelpEntry }) {
  const [open, setOpen] = useState(() => !seen().has(pageKey));
  useEffect(() => setOpen(!seen().has(pageKey)), [pageKey]);
  const toggle = () => {
    if (open) markSeen(pageKey);
    setOpen(!open);
  };
  return (
    <section className="rounded-xl border border-accent/20 bg-accent-soft/40 px-4 py-2.5" aria-label={`What to do on ${entry.title}`}>
      <button type="button" className="flex w-full items-center gap-2 text-left text-sm" onClick={toggle} aria-expanded={open}>
        <Icon name="book" className="h-4 w-4 shrink-0 text-accent" />
        <span className="font-medium">What to do here</span>
        {!open && <span className="min-w-0 flex-1 truncate text-ink-3">· {entry.what}</span>}
        <Icon name="chevronDown" className={`ml-auto h-4 w-4 shrink-0 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && <div className="mt-2"><HelpBody entry={entry} /></div>}
    </section>
  );
}

/** The Help drawer: the year by cycle, every duty of the calendar explained, and the glossary. */
export function HelpDrawer({ onClose, focus }: { onClose: () => void; focus?: string | null }) {
  const frame = useRef<HTMLDivElement>(null);
  useFocusTrap(frame);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  useEffect(() => {
    if (focus) document.getElementById(`help-${focus}`)?.scrollIntoView({ block: "start" });
  }, [focus]);
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40" onClick={onClose}>
      <div ref={frame} role="dialog" aria-modal="true" aria-label="GST help guide" onClick={(e) => e.stopPropagation()}
        className="flex h-full w-full max-w-xl flex-col bg-surface shadow-xl">
        <div className="flex items-center justify-between border-b border-line px-5 py-3">
          <h2 className="flex items-center gap-2 font-semibold"><Icon name="book" className="h-4 w-4 text-accent" /> GST help guide</h2>
          <button className="rounded-md p-1.5 text-ink-2 hover:bg-sunken" onClick={onClose} aria-label="Close help"><Icon name="close" /></button>
        </div>
        <div className="flex-1 space-y-6 overflow-y-auto px-5 py-4">
          <section>
            <h3 className="caps mb-2">The GST year</h3>
            <div className="grid gap-3 sm:grid-cols-2">
              {CALENDAR_HELP.map((c) => (
                <div key={c.cycle} className="rounded-lg border border-line p-3">
                  <p className="text-sm font-semibold">{c.cycle}</p>
                  <ul className="mt-1 space-y-1 text-xs text-ink-2">{c.lines.map((l) => <li key={l}>{l}</li>)}</ul>
                </div>
              ))}
            </div>
          </section>
          <section>
            <h3 className="caps mb-2">Each duty</h3>
            <div className="space-y-3">
              {Object.entries(DUTY_HELP).map(([key, entry]) => (
                <div key={key} id={`help-${key}`} className={`rounded-lg border p-3 ${focus === key ? "border-accent" : "border-line"}`}>
                  <p className="mb-1 text-sm font-semibold">{entry.title}</p>
                  <HelpBody entry={entry} />
                </div>
              ))}
            </div>
          </section>
          <section>
            <h3 className="caps mb-2">Glossary</h3>
            <dl className="space-y-2 text-sm">
              {GLOSSARY.map(([term, meaning]) => (
                <div key={term}><dt className="font-semibold">{term}</dt><dd className="text-ink-2">{meaning}</dd></div>
              ))}
            </dl>
          </section>
        </div>
      </div>
    </div>
  );
}
