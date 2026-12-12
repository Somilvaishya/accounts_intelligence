// Cache-first data on the GST pages. The server answers a GET from its cache and says, beside the answer
// (gst_meta), when it worked the answer out and how many records that change GST pages were modified since. Each
// page's loads register here; the page head shows "Worked out 10:42 · 3 records changed since · Refresh". A load
// asks the server to work its answer out again (refresh=1) only when the person clicks Refresh or after a write
// (claim, IMS action, explanation…), never on a plain visit. A page reloads by itself, silently, when the server
// says a fresher answer is ready: the ai_gst_fresh realtime event, or, where no realtime connection can be made
// (a bench's own web server), a check every minute while the page is in view.
import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { withScope, type GstMeta } from "../api";
import Icon from "../components/Icon";
import { count } from "./format";

/** "load": a visit or new arguments; "refresh": work it out again now; "silent": a background check that changes
 * nothing on screen unless the answer did. */
export type LoadMode = "load" | "refresh" | "silent";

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
  /** A load the person sees is on its way. */
  loading: boolean;
  /** When the page's data arrived (browser clock): shown when the server sends no gst_meta. */
  loadedAt: number | null;
  /** Some answer on the page came from the server's cache (it carries gst_meta). */
  cached: boolean;
  /** Loads that have data. */
  loaded: number;
}

const EMPTY: FreshSummary = { asOf: null, newSince: 0, refreshing: false, loading: false, loadedAt: null, cached: false, loaded: 0 };

const stamp = (iso: string) => new Date(iso.replace(" ", "T")).getTime();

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

  /** The server says the answer under `key` is fresh: the loads that showed it fetch it again, silently. */
  fresh(key: string) {
    for (const entry of this.entries.values()) if (entry.metas.some((m) => m.key === key)) entry.reload("silent");
  }

  /** The check every minute without a realtime connection: only answers from the cache are asked again (a cached
   * answer costs the server one read), never one that is worked out on every call. */
  poll() {
    for (const entry of this.entries.values()) if (entry.hasData && entry.metas.length && !entry.loading) entry.reload("silent");
  }

  private changed() {
    const withData = [...this.entries.values()].filter((e) => e.hasData);
    const metas = withData.flatMap((e) => e.metas);
    const oldest = metas.reduce<GstMeta | null>((a, m) => (!a || stamp(m.as_of) < stamp(a.as_of) ? m : a), null);
    const loadedAt = withData.reduce<number | null>((a, e) => (e.loadedAt == null ? a : a == null ? e.loadedAt : Math.min(a, e.loadedAt)), null);
    const next: FreshSummary = {
      asOf: oldest?.as_of ?? null,
      newSince: metas.reduce((a, m) => Math.max(a, Number(m.new_since) || 0), 0),
      refreshing: metas.some((m) => m.refreshing),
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

  const start = useCallback((mode: LoadMode) => {
    const id = ++latest.current;
    const forKey = keyRef.current;
    const metas: GstMeta[] = [];
    if (mode !== "silent") setState((s) => ({ ...s, loading: true }));
    let promise: Promise<T>;
    try {
      promise = withScope({ refresh: mode === "refresh", meta: (m) => metas.push(m) }, () => loadRef.current());
    } catch (e) {
      promise = Promise.reject(e);
    }
    promise.then(
      (data) => {
        if (id !== latest.current) return;
        setState((s) => (mode === "silent" && s.data !== undefined && s.key === forKey && sameAnswer(s.metas, metas)
          ? { ...s, metas }
          : { data, loading: false, key: forKey, metas, loadedAt: Date.now() }));
      },
      (e: Error) => {
        if (id !== latest.current) return;
        // A background check that fails leaves the page as it is.
        if (mode === "silent") return;
        setState((s) => ({ error: e.message, loading: false, key: forKey, metas: [], loadedAt: s.loadedAt }));
      },
    );
  }, []);

  useEffect(() => {
    const wrote = !!registry && registry.version !== seen.current;
    seen.current = registry?.version ?? 0;
    backoff.current = 0;
    start(wrote ? "refresh" : "load");
    // `key` stands for everything `load` depends on.
  }, [key]);

  // While the server works a fresher answer out (refreshing), look again soon: 3 s, 6 s, 12 s… up to a minute. With a
  // realtime connection the server says when it is ready instead.
  const refreshing = state.metas.some((m) => m.refreshing);
  useEffect(() => {
    if (!refreshing || registry?.live) {
      if (!refreshing) backoff.current = 0;
      return;
    }
    const wait = Math.min(60_000, 3_000 * 2 ** backoff.current);
    backoff.current += 1;
    const timer = window.setTimeout(() => start("silent"), wait);
    return () => window.clearTimeout(timer);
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
  const how = registry.live ? "The page updates by itself when the server has newer figures."
    : "The page checks for newer figures every minute while it is open.";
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
      <span aria-hidden="true">·</span>
      {summary.refreshing ? (
        <span className="inline-flex items-center gap-1 text-ink-2" title={`The server is working newer figures out. ${how}`}>
          <Icon name="refresh" className="h-3.5 w-3.5 animate-spin" /> updating in the background
        </span>
      ) : (
        <button type="button" className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
          onClick={() => registry.refreshAll()} title="Work this page's figures out again now">
          <Icon name="refresh" className="h-3.5 w-3.5" /> Refresh
        </button>
      )}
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

  // Without a realtime connection: a check every minute while the page is in view, and one on coming back to it.
  useEffect(() => {
    let last = Date.now();
    const check = () => {
      if (registry.live || document.visibilityState !== "visible") return;
      last = Date.now();
      registry.poll();
    };
    const timer = window.setInterval(check, 60_000);
    const onVisible = () => {
      if (document.visibilityState === "visible" && Date.now() - last >= 60_000) check();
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
