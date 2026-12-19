// Compact or detailed GST pages (owner 2026-12-19: "don't make dashboard heavy runtime, as data is huge on all pages…
// make an overall compact dashboard option and detailed dashboard options"). Compact, the default: the Dashboard shows
// where each period stands, what needs a person and the IMS uploads, without the calendar, the ITC buckets and the
// books-against-portal comparison; a table puts 25 rows on screen at first. Detailed: everything, 100 rows at first.
// Remembered in this browser.
import { useSyncExternalStore } from "react";

export type ViewMode = "compact" | "detailed";

const KEY = "ai-gst-view";
const listeners = new Set<() => void>();

function stored(): ViewMode {
  try {
    return localStorage.getItem(KEY) === "detailed" ? "detailed" : "compact";
  } catch {
    return "compact";
  }
}

let mode: ViewMode = stored();

export function setViewMode(next: ViewMode) {
  mode = next;
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // The choice simply is not remembered.
  }
  for (const listener of listeners) listener();
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export function useViewMode(): ViewMode {
  return useSyncExternalStore(subscribe, () => mode, () => mode);
}

/** Rows a table puts on screen at first. */
export const firstRows = (view: ViewMode) => (view === "compact" ? 25 : 100);
