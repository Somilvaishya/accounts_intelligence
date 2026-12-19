// Cache-first data on the GST pages. The server answers a GET from its cache and says, beside the answer
// (gst_meta), when it worked the answer out and how many records that change GST pages were modified since. Each
// page's loads register here; the page head shows "Worked out 10:42 · 3 records changed since · Refresh". A load
// asks the server to work its answer out again (refresh=1) only when the person clicks Refresh or after a write
// (claim, IMS action, explanation…), never on a plain visit. A page reloads by itself, silently, when the server
// says a fresher answer is ready (the ai_gst_fresh realtime event, where a realtime connection can be made), and
// checks its cached answers every two minutes while the tab is in view, connected or not: an event can be missed,
// and without a background worker none comes. A background tab never asks; coming back to it catches up.
import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { withScope, type GstMeta } from "../api";
import { getPulse, type UploadFollow } from "./api";
import Icon from "../components/Icon";
import { count } from "./format";

/** "load": a visit or new arguments; "refresh": work it out again now; "silent": a background check that changes
 * nothing on screen unless the answer did; "event": a silent check because the server said a fresher answer is
 * ready, which asks once more 30 s later if that answer still has records changed since. */
export type LoadMode = "load" | "refresh" | "silent" | "event";

/** How often the page checks its cached answers while the tab is in view. */
export const POLL_MS = 120_000;
/** How often the page asks whether anything it shows changed (api.pulse: one cache read on the server). Only when
 * the answer says so does it check its answers (a cached read each); a fresher answer then loads silently. */
export const PULSE_MS = 10_000;
/** After an ai_gst_fresh event whose answer still has records changed since: one more check this much later. */
const FOLLOW_UP_MS = 30_000;

const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

/** Run `run` now if the tab is in view, else once when it comes back into view; the answer cancels the wait. */
function whenVisible(run: () => void) {
  if (visible()) {
    run();
    return () => {};
  }
  const onChange = () => {
    if (!visible()) return;
    document.removeEventListener("visibilitychange", onChange);
    run();
  };
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}

interface Entry {
  metas: GstMeta[];
  /** Data for what the load asks now: a load whose arguments changed counts again once its answer is in (some
   * never answer, such as a page's "no GSTIN chosen yet"). */
  hasData: boolean;
  /** A load the person sees (not a silent check) is on its way. */
  loading: boolean;
  loadedAt: number | null;
  reload: (mode: LoadMode) => void;
}

export interface FreshSummary {
  /** The oldest time any answer on the page was worked out (server time), null without gst_meta. */
  asOf: string | null;
  /** Records changed since: the most any answer on the page reports. */
  newSince: number;
  /** The server is working a fresher answer out. */
  refreshing: boolean;
  /** Since when (ISO, the oldest of the page's answers being worked out); null when not known. */
  refreshingSince: string | null;
  /** A load the person sees is on its way. */
  loading: boolean;
  /** When the page's data arrived (browser clock): shown when the server sends no gst_meta. */
  loadedAt: number | null;
  /** Some answer on the page came from the server's cache (it carries gst_meta). */
  cached: boolean;
  /** Loads that have data. */
  loaded: number;
}

const EMPTY: FreshSummary = {
  asOf: null, newSince: 0, refreshing: false, refreshingSince: null, loading: false, loadedAt: null, cached: false, loaded: 0,
};

const stamp = (iso: string) => new Date(iso.replace(" ", "T")).getTime();
const oldestOf = (values: string[]) => values.reduce<string | null>((a, v) => (!a || stamp(v) < stamp(a) ? v : a), null);

/** Every load of the page in view, and what the page head says about them. */
export class FreshRegistry {
  private entries = new Map<number, Entry>();
  private listeners = new Set<() => void>();
  private next = 1;
  private snapshot: FreshSummary = EMPTY;
  /** The shell's version, bumped after every write: a load that sees it move asks for refresh=1. */
  version = 0;
  /** A realtime connection is up: the server tells the page when a fresher answer is ready. */
  live = false;
  /** Keys the server said are fresh while the tab was in the background: asked for on coming back. */
  private pending = new Set<string>();
  /** Where following each GSTIN's last IMS upload stands (the 10-second check). */
  private follows: Record<string, UploadFollow> = {};
  private followListeners = new Set<() => void>();

  subscribeFollow = (listener: () => void) => {
    this.followListeners.add(listener);
    return () => {
      this.followListeners.delete(listener);
    };
  };

  getFollows = () => this.follows;

  /** The 10-second check's answer on the uploads. An upload whose IMS was just downloaded loads every answer on the
   * page afresh, once (refresh=1), so the documents the portal took show at once. */
  setFollows(next: Record<string, UploadFollow>) {
    const before = this.follows;
    const same = Object.keys(next).length === Object.keys(before).length
      && Object.entries(next).every(([g, f]) => before[g]?.step === f.step && before[g]?.at === f.at);
    if (same) return;
    this.follows = next;
    const downloaded = Object.entries(next).some(([g, f]) => f.step === "done" && before[g] && before[g].at !== f.at);
    for (const listener of this.followListeners) listener();
    if (downloaded) this.refreshAll();
  }

  add(entry: Entry) {
    const id = this.next++;
    this.entries.set(id, entry);
    this.changed();
    return id;
  }

  update(id: number, entry: Entry) {
    if (!this.entries.has(id)) return;
    this.entries.set(id, entry);
    this.changed();
  }

  remove(id: number) {
    this.entries.delete(id);
    this.changed();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  summary = () => this.snapshot;

  /** Refresh: every load of the page works its answer out again. */
  refreshAll() {
    for (const entry of this.entries.values()) if (entry.hasData) entry.reload("refresh");
  }

  /** The server says the answer under `key` is fresh: the loads that showed it fetch it again, silently; in a
   * background tab, once the tab is back in view. */
  fresh(key: string) {
    if (!visible()) {
      this.pending.add(key);
      return;
    }
    for (const entry of this.entries.values()) if (entry.metas.some((m) => m.key === key)) entry.reload("event");
  }

  /** Something to ask on coming back into view before the next poll is due: a key said fresh, or an answer the server
   * was working out. */
  owed() {
    return this.pending.size > 0 || this.snapshot.refreshing;
  }

  /** The check every two minutes while in view: only answers from the cache are asked again (a cached answer costs
   * the server one read), never one that is worked out on every call. It covers the keys said fresh meanwhile. */
  poll() {
    this.pending.clear();
    for (const entry of this.entries.values()) if (entry.hasData && entry.metas.length && !entry.loading) entry.reload("silent");
  }

  private changed() {
    const withData = [...this.entries.values()].filter((e) => e.hasData);
    const metas = withData.flatMap((e) => e.metas);
    const oldest = metas.reduce<GstMeta | null>((a, m) => (!a || stamp(m.as_of) < stamp(a.as_of) ? m : a), null);
    const refreshing = metas.filter((m) => m.refreshing);
    const loadedAt = withData.reduce<number | null>((a, e) => (e.loadedAt == null ? a : a == null ? e.loadedAt : Math.min(a, e.loadedAt)), null);
    const next: FreshSummary = {
      asOf: oldest?.as_of ?? null,
      newSince: metas.reduce((a, m) => Math.max(a, Number(m.new_since) || 0), 0),
      refreshing: refreshing.length > 0,
      refreshingSince: oldestOf(refreshing.flatMap((m) => (m.refreshing_since ? [m.refreshing_since] : []))),
      loading: withData.some((e) => e.loading),
      loadedAt,
      cached: metas.length > 0,
      loaded: withData.length,
    };
    const same = (Object.keys(next) as (keyof FreshSummary)[]).every((k) => next[k] === this.snapshot[k]);
    if (same) return;
    this.snapshot = next;
    for (const listener of this.listeners) listener();
  }
}

export const FreshContext = createContext<FreshRegistry | null>(null);

interface LoadState<T> {
  data?: T;
  error?: string;
  loading: boolean;
  /** What the data (or error) was loaded for: until the effect runs, a render after `key` changed still has the old
   * answer with `loading` false. */
  key?: string;
  metas: GstMeta[];
  loadedAt: number | null;
}

/** Two answers are the same when every key was worked out at the same time: a silent check that finds that keeps
 * what is on screen and only takes the new counts. */
const sameAnswer = (a: GstMeta[], b: GstMeta[]) =>
  a.length > 0 && a.length === b.length && b.every((m) => a.some((o) => o.key === m.key && o.as_of === m.as_of));

/** useLoad for the GST pages: loads whenever `key` changes, drops a superseded answer, and keeps the gst_meta of
 * the calls `load` starts (before its first await). It asks for refresh=1 only after a write (the shell's version
 * moved since the last load) or when the person clicks Refresh; never on a visit. `track: false` keeps the load
 * out of the page head's freshness line (a drawer shows its own). */
export function useGstLoad<T>(load: () => Promise<T>, key: string, options: { track?: boolean } = {}) {
  const registry = useContext(FreshContext);
  const track = options.track !== false && !!registry;
  const [state, setState] = useState<LoadState<T>>({ loading: true, metas: [], loadedAt: null });
  const latest = useRef(0);
  const loadRef = useRef(load);
  loadRef.current = load;
  const keyRef = useRef(key);
  keyRef.current = key;
  const seen = useRef(registry?.version ?? 0);
  const backoff = useRef(0);
  // The one check 30 s after an ai_gst_fresh event whose answer still had records changed since.
  const followUp = useRef<() => void>(() => {});

  const start = useCallback((mode: LoadMode) => {
    const id = ++latest.current;
    const forKey = keyRef.current;
    const metas: GstMeta[] = [];
    followUp.current();
    followUp.current = () => {};
    const quiet = mode === "silent" || mode === "event";
    if (!quiet) setState((s) => ({ ...s, loading: true }));
    let promise: Promise<T>;
    try {
      promise = withScope({ refresh: mode === "refresh", meta: (m) => metas.push(m) }, () => loadRef.current());
    } catch (e) {
      promise = Promise.reject(e);
    }
    promise.then(
      (data) => {
        if (id !== latest.current) return;
        setState((s) => (quiet && s.data !== undefined && s.key === forKey && sameAnswer(s.metas, metas)
          ? { ...s, metas }
          : { data, loading: false, key: forKey, metas, loadedAt: Date.now() }));
        // The server said it was fresh, yet records changed since (saved while it was worked out): ask once more.
        if (mode === "event" && metas.some((m) => Number(m.new_since) > 0)) {
          let cancel = () => {};
          const timer = window.setTimeout(() => {
            cancel = whenVisible(() => {
              if (id === latest.current) start("silent");
            });
          }, FOLLOW_UP_MS);
          followUp.current = () => {
            window.clearTimeout(timer);
            cancel();
          };
        }
      },
      (e: Error) => {
        if (id !== latest.current) return;
        // A background check that fails leaves the page as it is.
        if (quiet) return;
        setState((s) => ({ error: e.message, loading: false, key: forKey, metas: [], loadedAt: s.loadedAt }));
      },
    );
  }, []);
  useEffect(() => () => followUp.current(), []);

  useEffect(() => {
    const wrote = !!registry && registry.version !== seen.current;
    seen.current = registry?.version ?? 0;
    backoff.current = 0;
    start(wrote ? "refresh" : "load");
    // `key` stands for everything `load` depends on.
  }, [key]);

  // While the server works a fresher answer out (refreshing), look again: 3 s, 6 s, 12 s… up to a minute; with a
  // realtime connection, which should say when it is ready, 15 s, 30 s… up to two minutes, in case it never does (no
  // worker, a lost event). Only while the tab is in view: a background tab asks once it is back.
  const refreshing = state.metas.some((m) => m.refreshing);
  useEffect(() => {
    if (!refreshing) {
      backoff.current = 0;
      return;
    }
    const wait = registry?.live ? Math.min(POLL_MS, 15_000 * 2 ** backoff.current) : Math.min(60_000, 3_000 * 2 ** backoff.current);
    backoff.current += 1;
    let cancel = () => {};
    const timer = window.setTimeout(() => {
      cancel = whenVisible(() => start("silent"));
    }, wait);
    return () => {
      window.clearTimeout(timer);
      cancel();
    };
  }, [refreshing, state.metas, registry, start]);

  const entryId = useRef<number | null>(null);
  useEffect(() => {
    if (!track || !registry) return;
    const id = registry.add({ metas: [], hasData: false, loading: true, loadedAt: null, reload: start });
    entryId.current = id;
    return () => {
      entryId.current = null;
      registry.remove(id);
    };
  }, [registry, track, start]);
  useEffect(() => {
    if (entryId.current == null || !registry) return;
    registry.update(entryId.current, {
      metas: state.metas, hasData: state.data !== undefined && state.key === key, loading: state.loading, loadedAt: state.loadedAt, reload: start,
    });
  }, [registry, state, start, key]);

  return { data: state.data, error: state.error, loading: state.loading, key: state.key, metas: state.metas, reload: start };
}

/** "10:42", or "9 Dec, 10:42" on another day: a server datetime as written, in the server's time zone. */
export function clock(value: string | number) {
  const when = typeof value === "number" ? new Date(value) : new Date(value.replace(" ", "T"));
  if (Number.isNaN(when.getTime())) return String(value);
  const time = when.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const today = new Date();
  if (when.toDateString() === today.toDateString()) return time;
  return `${when.toLocaleDateString("en-IN", { day: "numeric", month: "short" })}, ${time}`;
}

/** "Worked out 10:42 · 3 records changed since · Refresh": how fresh the page's data is, under its head. */
export function Freshness() {
  const registry = useContext(FreshContext);
  const summary = useSyncExternalStore(registry?.subscribe ?? noSubscribe, registry?.summary ?? emptySummary);
  if (!registry || (!summary.loaded && !summary.loading)) return null;
  const how = registry.live
    ? "The page updates by itself when the server has newer figures, and checks every two minutes while it is in view."
    : "The page checks for newer figures every two minutes while it is in view.";
  // A load on its way replaces the line; a fresher answer worked out in the background keeps it, said at its end.
  if (summary.loading) {
    return (
      <p className="mt-1 flex items-center gap-1 text-xs text-ink-2" aria-live="polite">
        <Icon name="refresh" className="h-3.5 w-3.5 animate-spin" /> Updating…
      </p>
    );
  }
  return (
    <p className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-ink-3" aria-live="polite">
      {summary.asOf ? (
        <span title={`Worked out by the server at ${summary.asOf}. ${how}`}>Worked out {clock(summary.asOf)}</span>
      ) : summary.loadedAt ? (
        <span title="When this page's figures were loaded">Loaded {clock(summary.loadedAt)}</span>
      ) : null}
      {summary.cached && (
        summary.newSince > 0 ? (
          <span className="font-medium text-amber-700 dark:text-amber-400"
            title="Bills, invoices, journals, portal documents or periods saved after these figures were worked out">
            · {count(summary.newSince)} {summary.newSince === 1 ? "record" : "records"} changed since
          </span>
        ) : <span>· nothing changed since</span>
      )}
      {summary.refreshing && (
        <span className="inline-flex items-center gap-1 text-ink-2" title={`The server is working newer figures out. ${how}`}>
          <span aria-hidden="true">·</span>
          <Icon name="refresh" className="h-3.5 w-3.5 animate-spin" />
          {summary.refreshingSince ? `updating since ${clock(summary.refreshingSince)}` : "updating in the background"}
        </span>
      )}
      <span aria-hidden="true" className="print:hidden">·</span>
      <button type="button" className="inline-flex items-center gap-1 font-medium text-accent hover:underline print:hidden"
        onClick={() => registry.refreshAll()}
        title={summary.refreshing ? "Work this page's figures out now, without waiting for the background update" : "Work this page's figures out again now"}>
        <Icon name="refresh" className="h-3.5 w-3.5" /> Refresh
      </button>
    </p>
  );
}

const noSubscribe = () => () => {};
const emptySummary = () => EMPTY;

// Realtime ------------------------------------------------------------------------------------------------------
declare global {
  interface Window {
    io?: (url: string, options: Record<string, unknown>) => {
      on: (event: string, listener: (...args: unknown[]) => void) => void;
      close: () => void;
    };
  }
}

/** Connect to Frappe's realtime server for ai_gst_fresh. Behind the production web server (standard port) the
 * socket.io server is reached on the same origin, which also serves its client script; a bench's own web server
 * (another port) has no route to it, so there the pages poll instead (no failed request is made). */
export function useRealtime(registry: FreshRegistry) {
  useEffect(() => {
    let closed = false;
    let socket: ReturnType<NonNullable<Window["io"]>> | null = null;
    if (window.location.port) return;
    const origin = window.location.origin;
    loadScript(`${origin}/socket.io/socket.io.min.js`).then(
      () => {
        if (closed || !window.io) return;
        socket = window.io(`${origin}/${window.location.hostname}`, { withCredentials: true, reconnectionAttempts: 3 });
        socket.on("connect", () => {
          registry.live = true;
        });
        socket.on("disconnect", () => {
          registry.live = false;
        });
        socket.on("ai_gst_fresh", (data) => {
          const key = (data as { key?: string } | null)?.key;
          if (key) registry.fresh(key);
        });
      },
      () => {
        registry.live = false;
      },
    );
    return () => {
      closed = true;
      registry.live = false;
      socket?.close();
    };
  }, [registry]);

  // Every 10 seconds while the tab is in view: has anything the page shows changed (one stamp), and where do the IMS
  // uploads stand. A moved stamp checks the page's answers (cached reads; a fresher answer loads silently); the same
  // stamp keeps the page as it is.
  useEffect(() => {
    let last: string | null = null;
    let busy = false;
    const pulse = () => {
      if (!visible() || busy) return;
      busy = true;
      getPulse().then(
        (answer) => {
          busy = false;
          registry.setFollows(answer.follow ?? {});
          if (last !== null && answer.v !== last) registry.poll();
          last = answer.v;
        },
        () => {
          busy = false;
        },
      );
    };
    pulse();
    const timer = window.setInterval(pulse, PULSE_MS);
    document.addEventListener("visibilitychange", pulse);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", pulse);
    };
  }, [registry]);

  // Connected or not: a check every two minutes while the tab is in view (never in a background tab), and one on coming
  // back to it when a check is due, a key was said fresh meanwhile or an answer was being worked out.
  useEffect(() => {
    let last = Date.now();
    const check = () => {
      if (!visible()) return;
      last = Date.now();
      registry.poll();
    };
    const timer = window.setInterval(check, POLL_MS);
    const onVisible = () => {
      if (!visible()) return;
      if (Date.now() - last >= POLL_MS || registry.owed()) check();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [registry]);
}

function loadScript(src: string) {
  return new Promise<void>((resolve, reject) => {
    if (window.io) return resolve();
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => reject(new Error(`Could not load ${src}`));
    document.head.appendChild(script);
  });
}

/** Where following the GSTIN's last IMS upload stands, from the 10-second check. */
export function useUploadFollow(gstin: string): UploadFollow | undefined {
  const registry = useContext(FreshContext);
  const follows = useSyncExternalStore(
    registry?.subscribeFollow ?? (() => () => {}),
    registry?.getFollows ?? (() => EMPTY_FOLLOWS),
    registry?.getFollows ?? (() => EMPTY_FOLLOWS),
  );
  return gstin ? follows[gstin] : undefined;
}

const EMPTY_FOLLOWS: Record<string, UploadFollow> = {};

const FOLLOW_TONE: Record<UploadFollow["step"], string> = {
  waiting: "border-sky-200 bg-sky-50/70 text-sky-950 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-100",
  slow: "border-amber-200 bg-amber-50/70 text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100",
  downloading: "border-sky-200 bg-sky-50/70 text-sky-950 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-100",
  done: "border-emerald-200 bg-emerald-50/70 text-emerald-950 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-100",
  error: "border-rose-200 bg-rose-50/70 text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100",
};

const FOLLOW_TITLE: Record<UploadFollow["step"], string> = {
  waiting: "IMS upload sent · waiting for the GST portal",
  slow: "IMS upload · the portal is still processing",
  downloading: "IMS upload processed · downloading IMS",
  done: "IMS upload processed · IMS downloaded",
  error: "IMS upload",
};

/** One line on the GSTIN's last IMS upload: sent, processed, downloaded (or why not). */
export function UploadFollowStrip({ gstin }: { gstin: string }) {
  const follow = useUploadFollow(gstin);
  if (!follow) return null;
  const busy = follow.step === "waiting" || follow.step === "downloading" || follow.step === "slow";
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border px-4 py-2 text-sm ${FOLLOW_TONE[follow.step]}`}
      role="status" aria-live="polite">
      <Icon name={follow.step === "error" ? "alert" : follow.step === "done" ? "check" : "refresh"}
        className={`h-4 w-4 shrink-0 ${busy ? "animate-spin" : ""}`} />
      <span className="font-medium">{FOLLOW_TITLE[follow.step]}</span>
      <span className="text-xs opacity-90">{follow.message}</span>
      <span className="ml-auto text-xs tabular-nums opacity-70">{gstin} · {clock(follow.at)}</span>
    </div>
  );
}
