// A walk from one figure to another, as an accountant writes it: the start, each line added or taken off, the end, and
// what nothing explains. The reconciliation statements (GSTR-3B → Reconciliations) and the Dashboard's ITC bridge (posting
// month against claim month) are drawn with it. Every figure that has its documents opens them.
import type { ReactNode } from "react";
import { HEADS, type Drill, type DrillRef, type Heads, type WalkLine } from "./api";
import { Figure } from "./Breakup";
import { HEAD_LABEL, amount, taxOf } from "./format";

/** One reference for the documents behind a figure: a DrillRef itself, or the field's of a Drill (with no field asked,
 * its first). */
export function pickDrill(d: DrillRef | Drill | null | undefined, ...fields: string[]): DrillRef | undefined {
  if (!d) return undefined;
  if (typeof (d as DrillRef).figure === "string") return (d as DrillRef).figure ? (d as DrillRef) : undefined;
  const map = d as Drill;
  if (fields.length) return fields.map((f) => map[f]).find((x) => !!x?.figure) ?? undefined;
  return Object.values(map).find((x) => !!x?.figure) ?? undefined;
}

const full = (h: Partial<Heads> | null | undefined): Heads => ({ igst: h?.igst ?? 0, cgst: h?.cgst ?? 0, sgst: h?.sgst ?? 0, cess: h?.cess ?? 0 });

const turned = (h: Heads): Heads => ({ igst: -h.igst, cgst: -h.cgst, sgst: -h.sgst, cess: -h.cess });

/** A line's heads as they add to the start. Servers send a line that takes off either as its amount under sign "-"
 * (the reconciliation statements) or already negative (the ITC bridge, which also says "-"): a "-" line whose total is
 * positive is turned round, one already negative is taken as it is. */
export function signed(line: WalkLine): Heads {
  const h = full(line.heads);
  return line.sign === "-" && taxOf(h) > 0 ? turned(h) : h;
}

/** The start plus every line, per head. */
export function walkSum(start: Partial<Heads>, lines: WalkLine[]): Heads {
  const t = full(start);
  for (const l of lines) {
    const s = signed(l);
    for (const k of HEADS) t[k] += s[k];
  }
  for (const k of HEADS) t[k] = Math.round(t[k] * 100) / 100;
  return t;
}

/** Nil within rounding (a rupee). */
export const isNil = (h: Partial<Heads> | null | undefined) => HEADS.every((k) => Math.abs(h?.[k] ?? 0) < 1);

type Tone = "start" | "add" | "less" | "end" | "nil" | "bad" | "unknown";

const LINE_TONE: Record<Tone, string> = {
  start: "font-semibold", end: "font-semibold border-t-2 border-line", add: "", less: "",
  nil: "font-semibold text-emerald-700 dark:text-emerald-400", bad: "font-semibold text-rose-700 dark:text-rose-400", unknown: "font-semibold text-amber-700 dark:text-amber-400",
};

export interface WalkRow {
  key: string;
  /** Add, Less, or nothing for the start and end. */
  sign?: "Add" | "Less" | null;
  label: ReactNode;
  note?: ReactNode;
  heads: Partial<Heads> | null;
  drill?: DrillRef;
  tone: Tone;
}

/** The walk as a table, per head with a total; on a phone the total alone with the heads under it. */
export function WalkTable({ rows, label }: { rows: WalkRow[]; label: string }) {
  return (
    <>
      <div className="hidden overflow-x-auto sm:block">
        <table className="w-full min-w-[640px] text-sm" aria-label={label}>
          <thead className="bg-sunken/60">
            <tr className="caps">
              <th className="px-4 py-2 text-left font-semibold"> </th>
              {HEADS.map((h) => <th key={h} className="px-3 py-2 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
              <th className="px-4 py-2 text-right font-semibold">Total</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r) => (
              <tr key={r.key} className={LINE_TONE[r.tone]}>
                <td className="px-4 py-2">
                  <span className="flex items-baseline gap-2">
                    {r.sign && <span className={`w-9 shrink-0 text-[11px] font-semibold uppercase tracking-wide ${r.sign === "Add" ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400"}`}>{r.sign}</span>}
                    <span className="min-w-0">{r.label}{r.note && <span className="block text-xs font-normal text-ink-3">{r.note}</span>}</span>
                  </span>
                </td>
                {HEADS.map((h) => (
                  <td key={h} className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${r.heads && r.heads[h] ? "" : "text-ink-3"}`}>
                    {r.heads == null ? "—" : r.drill && r.heads[h] ? <Figure drill={r.drill} shown={full(r.heads)} label={`${label}: ${textOf(r.label)} ${HEAD_LABEL[h]}`}>{amount(r.heads[h])}</Figure> : amount(r.heads[h] ?? 0)}
                  </td>
                ))}
                <td className="whitespace-nowrap px-4 py-2 text-right font-semibold tabular-nums">
                  {r.heads == null ? "not known" : r.drill && taxOf(r.heads) ? <Figure drill={r.drill} shown={full(r.heads)} label={`${label}: ${textOf(r.label)}`}>{amount(taxOf(r.heads))}</Figure> : amount(taxOf(r.heads))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="divide-y divide-line sm:hidden" aria-label={label}>
        {rows.map((r) => (
          <li key={r.key} className={`flex items-start justify-between gap-3 px-4 py-2 text-sm ${LINE_TONE[r.tone]}`}>
            <span className="min-w-0">
              {r.sign && <span className={`mr-1.5 text-[11px] font-semibold uppercase ${r.sign === "Add" ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400"}`}>{r.sign}</span>}
              {r.label}
              {r.heads && <span className="block text-[11px] font-normal tabular-nums text-ink-3">{HEADS.filter((h) => r.heads![h]).map((h) => `${HEAD_LABEL[h]} ${amount(r.heads![h])}`).join(" · ")}</span>}
            </span>
            <span className="shrink-0 tabular-nums">
              {r.heads == null ? "not known" : r.drill && taxOf(r.heads) ? <Figure drill={r.drill} shown={full(r.heads)} label={`${label}: ${textOf(r.label)}`}>{amount(taxOf(r.heads))}</Figure> : amount(taxOf(r.heads))}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

const textOf = (node: ReactNode): string => (typeof node === "string" || typeof node === "number" ? String(node) : "line");

/** Add or Less for a line: its sign, else whether its total adds or takes off. */
export const lineSign = (l: WalkLine): "Add" | "Less" => {
  const t = taxOf(signed(l));
  return t < 0 ? "Less" : t > 0 ? "Add" : l.sign === "-" ? "Less" : "Add";
};

/** A line's heads as shown under Add or Less (the word carries the sign): a negative line is shown turned round. */
export const shownHeads = (l: WalkLine): Heads => {
  const h = full(l.heads);
  return taxOf(h) < 0 ? turned(h) : h;
};
