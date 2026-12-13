// Export: one menu per list (and so per page): Excel of the rows shown, JSON of the page's loaded data (the rows shown
// when filters are on), and PDF through the browser's print, whose stylesheet (index.css, `print:` classes) leaves out
// the top bar, the menus and the controls and prints the tables under a header line: company, GSTIN, period, as of.
import { useContext, useEffect, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { useOutletContext } from "react-router-dom";
import Icon from "../components/Icon";
import { clock, FreshContext, type FreshSummary } from "./fresh";
import { gstinPlace } from "./format";
import type { GstShell } from "./GstLayout";
import { periodShort } from "./Scope";
import { MoreMenu } from "./ui";

const noSubscribe = () => () => {};
const none = (): FreshSummary | null => null;

/** Company, GSTIN, period and as-of of the page in view: the head of the JSON file and of the printed page. The shell
 * is the page's (its outlet context), or given by the frame itself. */
function useHeaderLine(given?: GstShell) {
  const outlet = useOutletContext<GstShell | undefined>();
  const shell = given ?? outlet;
  const registry = useContext(FreshContext);
  const summary = useSyncExternalStore(registry?.subscribe ?? noSubscribe, registry?.summary ?? none);
  const boot = shell?.boot;
  const chosen = boot?.gstins.find((g) => g.gstin === shell?.gstin);
  const asOf = summary?.asOf ?? (summary?.loadedAt ? new Date(summary.loadedAt).toISOString() : null);
  return {
    company: boot?.company ?? null,
    gstin: chosen ? chosen.gstin : null,
    gstinLabel: chosen ? `${gstinPlace(chosen)} · ${chosen.gstin}` : "Every GSTIN",
    period: shell?.range ?? {},
    periodLabel: boot?.start_period ? periodShort(boot, shell?.range ?? {}) : "",
    asOf,
  };
}

/** True while the page is being printed: lists show every row, not the first hundred. */
export function usePrinting() {
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    // Synchronously, so the rows are on the page before the browser takes its copy to print.
    const before = () => flushSync(() => setPrinting(true));
    const after = () => setPrinting(false);
    window.addEventListener("beforeprint", before);
    window.addEventListener("afterprint", after);
    return () => {
      window.removeEventListener("beforeprint", before);
      window.removeEventListener("afterprint", after);
    };
  }, []);
  return printing;
}

function saveFile(name: string, text: string, type: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

const fileName = (name: string) => name.replace(/\.(csv|xlsx|json)$/i, "").replace(/[^\w.-]+/g, "-");

export interface ExportProps {
  /** The file's name, without its extension. */
  name: string;
  /** The Excel file of the rows shown. */
  excel?: () => Promise<unknown> | void;
  /** Instead, a file the server makes of every row (a link). */
  href?: string;
  hrefLabel?: string;
  hrefTitle?: string;
  /** The page's loaded data for the JSON file: the rows shown when filters are on. */
  json: () => unknown;
  /** The filters in force, written into the JSON file's head. */
  filters?: string[];
  /** Nothing to export yet. */
  disabled?: boolean;
  /** PDF (print) is offered: not in a drawer, where printing would print the page under it. */
  print?: boolean;
}

/** "Export": Excel, JSON, PDF. One per list; nothing else on the page exports. */
export function ExportMenu({ name, excel, href, hrefLabel, hrefTitle, json, filters = [], disabled = false, print = true }: ExportProps) {
  const head = useHeaderLine();
  const [error, setError] = useState("");
  const saveJson = () => {
    const body = {
      company: head.company, gstin: head.gstin, period: { ...head.period, label: head.periodLabel || null },
      as_of: head.asOf, exported_at: new Date().toISOString(), filters: filters.filter(Boolean), data: json(),
    };
    saveFile(`${fileName(name)}.json`, JSON.stringify(body, null, 2), "application/json");
  };
  return (
    <span className="inline-flex items-center gap-2 print:hidden">
      {error && <span className="max-w-[14rem] text-xs text-rose-700 dark:text-rose-400" role="alert">{error}</span>}
      <MoreMenu label="Export" icon="download" variant="button" disabled={disabled} items={[
        href ? { key: "file", label: <><Icon name="table" className="h-4 w-4 text-ink-3" /> {hrefLabel ?? "CSV · every row"}</>, href, title: hrefTitle }
          : excel && {
            key: "excel", label: <><Icon name="table" className="h-4 w-4 text-ink-3" /> Excel · the rows shown</>,
            onSelect: () => {
              setError("");
              Promise.resolve(excel()).catch((e: Error) => setError(e.message));
            },
          },
        { key: "json", label: <><Icon name="braces" className="h-4 w-4 text-ink-3" /> JSON · the data loaded</>, onSelect: saveJson,
          title: filters.some(Boolean) ? "The rows shown, with the filters in force" : "Every row loaded" },
        print && { key: "pdf", label: <><Icon name="printer" className="h-4 w-4 text-ink-3" /> PDF · print the page</>, onSelect: () => window.print(),
          title: "Print, or save as PDF: the page's tables under company, GSTIN, period and as-of" },
      ]} />
    </span>
  );
}

/** The printed page's head: company, GSTIN, period, as of. Not on screen. While printing, the page is in the light
 * theme whatever the screen's: dark colours would print light text on white paper. */
export function PrintHeader({ shell }: { shell: GstShell }) {
  const head = useHeaderLine(shell);
  useEffect(() => {
    const root = document.documentElement;
    let dark = false;
    const before = () => {
      dark = root.classList.contains("dark");
      root.classList.remove("dark");
    };
    const after = () => {
      if (dark) root.classList.add("dark");
    };
    window.addEventListener("beforeprint", before);
    window.addEventListener("afterprint", after);
    return () => {
      window.removeEventListener("beforeprint", before);
      window.removeEventListener("afterprint", after);
    };
  }, []);
  return (
    <div className="mb-3 hidden border-b border-line pb-2 text-xs text-ink-2 print:block">
      <p className="text-sm font-semibold text-ink">{head.company ?? "GST"}</p>
      <p>
        GSTIN: {head.gstinLabel}
        {head.periodLabel ? <> · Period: {head.periodLabel}</> : null}
        {head.asOf ? <> · As of {clock(head.asOf)}</> : null}
        {" "}· Printed {clock(Date.now())}
      </p>
    </div>
  );
}
