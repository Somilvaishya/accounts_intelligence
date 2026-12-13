// Annual: GSTR-9 and GSTR-9C for one GSTIN and financial year. Every line says what it was built from (the filed
// returns, the claim register, GSTR-2B, the books, or typed by hand); a figure that cannot be built reads "not known", never
// zero. Above, whether the year is complete and the checks that compare its returns with each other and the books.
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { ago } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, annualCsvUrl, getAnnual, recomputeAnnual, reopenReview, setAnnualManual, type Annual as AnnualData, type AnnualLine,
  type ReadyBoot, type RedItem,
} from "../../gst/api";
import { ConfirmDialog, ExplainDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  HEAD_LABEL, amount, codeTitle, financialYear, humanize, periodsBetween, rupees, taxOf, type Tone,
} from "../../gst/format";
import { Figure, drillOf } from "../../gst/Breakup";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodeTag, CodedText } from "../../gst/hints";
import { Badge, ErrorText, GstinChooser, PageHead, oneGstin } from "../../gst/ui";

const GSTR9: [string, string][] = [
  ["4", "4 Outward supplies on which tax is payable"],
  ["5", "5 Outward supplies on which tax is not payable"],
  ["6", "6 ITC availed during the year"],
  ["7", "7 ITC reversed and ineligible"],
  ["8", "8 Other ITC information"],
  ["9", "9 Tax paid as declared in returns"],
  ["10", "10 Supplies and tax added through amendments in the next year"],
  ["11", "11 Supplies and tax reduced through amendments in the next year"],
  ["12", "12 Reversal of ITC of this year in the next year"],
  ["13", "13 ITC of this year availed in the next year"],
  ["14", "14 Differential tax paid on 10 and 11"],
  ["17", "17 HSN summary of outward supplies"],
  ["18", "18 HSN summary of inward supplies"],
];
const GSTR9C: [string, string][] = [
  ["5", "5 Turnover: books against GSTR-9"],
  ["7", "7 Taxable turnover"],
  ["9", "9 Tax paid against payable"],
  ["12", "12 ITC: books against GSTR-9"],
];
/** GSTR-9C adjustment lines typed with their sign. */
const SIGNED = new Set(["5M", "5N", "5O"]);
/** GSTR-9C lines that hold what is left unreconciled: turnover (5R), taxable turnover (7G), tax (9R), ITC (12F). */
const UNRECONCILED = new Set(["5R", "7G", "9R", "12F"]);

const SOURCE_TONE: Record<string, Tone> = { Manual: "explained", Books: "muted", Register: "muted", "GSTR-2B": "muted", "GSTR-1 filed": "muted", "GSTR-3B filed": "muted" };
const COLS = ["taxable", ...HEADS] as const;
type Col = (typeof COLS)[number];
const COL_LABEL: Record<Col, string> = { taxable: "Taxable", ...HEAD_LABEL };

const NOT_KNOWN = "Not known: what this figure is built from (a return or its downloaded figures) is not here yet. Never zero.";

/** "2026-2027" for the financial year a period falls in. */
const fyOf = (period: string) => {
  const y = financialYear(period);
  return { key: `${y.from.slice(2)}-${y.to.slice(2)}`, label: y.label, from: y.from, to: y.to };
};

type Dialog = { kind: "edit"; line: AnnualLine; cols: readonly Col[] } | { kind: "explain"; item: RedItem } | { kind: "reopen"; item: RedItem };

export default function Annual() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const years = boot ? [...new Map(periodsBetween(boot.start_period, boot.latest_period).map((p) => [fyOf(p).key, fyOf(p)])).values()].reverse() : [];
  // A link's year, else the year of the period chosen at the top (its last month), else the latest.
  const asked = params.get("fy") || (shell.month ? fyOf(shell.month).key : "");
  const fy = years.some((y) => y.key === asked) ? asked : years[0]?.key ?? "";
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [busy, setBusy] = useState(false);
  const [recomputeError, setRecomputeError] = useState("");
  const loaded = useGstLoad(
    () => (gstin && fy ? whenBoot(shell, () => getAnnual(gstin, fy)) : new Promise<AnnualData>(() => {})),
    `${gstin}|${fy}|${shell.version}|${!!boot}`,
  );
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const d = loaded.data?.gstin === gstin && loaded.data?.fy === fy ? loaded.data : undefined;
  const recompute = async () => {
    setBusy(true);
    setRecomputeError("");
    try {
      await recomputeAnnual(gstin, fy);
      shell.notify({ tone: "good", text: `GSTR-9 and 9C of ${gstin} for FY ${fy} are worked out again.` });
      shell.refresh();
    } catch (e) {
      setRecomputeError((e as Error).message || "The server refused it.");
    }
    setBusy(false);
  };

  return (
    <div className="space-y-5">
      <PageHead title="Annual (GSTR-9 / 9C)" caption="The year's annual return built from what was filed and claimed, and the books reconciled with it. Each line says where it comes from.">
        <select className="field" value={fy} aria-label="Financial year"
          onChange={(e) => setParams((p) => {
            // Another year here is the period of every page: April to March of it at the top.
            const n = new URLSearchParams(p);
            const y = years.find((x) => x.key === e.target.value);
            n.delete("fy");
            if (y) {
              n.set("from", y.from);
              n.set("to", y.to);
            }
            return n;
          }, { replace: true })}>
          {years.map((y) => <option key={y.key} value={y.key}>{y.label}</option>)}
        </select>
      </PageHead>

      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: the annual return is filed per GSTIN" onPick={shell.setGstin} />}
      {gstin && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-ink-3">{d?.computed_on ? `Worked out ${ago(d.computed_on)}` : d ? "Not worked out yet" : ""}</span>
            <div className="ml-auto flex flex-wrap gap-2">
              {boot.can_act && (
                <button className="btn" disabled={busy || !!recomputeError} onClick={recompute} title={recomputeError ? humanize(recomputeError) : "Build the year again from the returns and the books"}>
                  <Icon name="refresh" /> {busy ? "Working…" : "Recompute"}
                </button>
              )}
              <a className="btn" href={annualCsvUrl(gstin, fy)} target="_blank" rel="noreferrer" download>
                <Icon name="download" /> CSV
              </a>
            </div>
          </div>
          {recomputeError && <p className="-mt-3 text-right text-xs text-rose-700 dark:text-rose-400" role="alert">{humanize(recomputeError)}</p>}

          {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
          {!loaded.error && !d && <Message>Loading…</Message>}
          {d && (
            <div className={`space-y-4 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
              {!d.complete && (
                <section className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
                  <p className="font-semibold">
                    {d.computed_on ? "The year is not complete: the figures below are not final" : "The year is not worked out yet"}
                  </p>

                  {d.missing.length > 0 && (
                    <ul className="mt-1 list-disc space-y-0.5 pl-5">
                      {d.missing.map((m, i) => <li key={i}>{humanize(m)}</li>)}
                    </ul>
                  )}
                </section>
              )}
              {/* Nothing to check or show until the year is built: no green "agree" on an empty year. */}
              {d.computed_on && !!d.check_states?.length && <CheckStates states={d.check_states} />}
              {d.computed_on && (
                <Checks items={d.checks} complete={d.complete && !d.check_states?.some((c) => c.state === "not known")} boot={boot} onDialog={setDialog} />
              )}
              {d.computed_on && <>
              <h2 className="pt-1 text-lg font-semibold tracking-tight">GSTR-9</h2>
              {GSTR9.map(([key, title], i) => (
                <Table key={`9-${key}`} title={title} lines={d.tables[key]} openFirst={i === 0} tolerance={d.tolerance ?? 1} canEdit={!!boot.can_explain} onEdit={(line, cols) => setDialog({ kind: "edit", line, cols })} />
              ))}
              <h2 className="pt-2 text-lg font-semibold tracking-tight">GSTR-9C</h2>
              {GSTR9C.map(([key, title]) => (
                <Table key={`9c-${key}`} title={title} form="GSTR-9C" lines={d.gstr9c[key]} openFirst tolerance={d.tolerance ?? 1} canEdit={!!boot.can_explain} onEdit={(line, cols) => setDialog({ kind: "edit", line, cols })} />
              ))}
              </>}
            </div>
          )}
        </>
      )}

      {dialog?.kind === "edit" && <EditDialog shell={shell} gstin={gstin} fy={fy} line={dialog.line} cols={dialog.cols} onClose={() => setDialog(null)} />}
      {dialog?.kind === "explain" && <ExplainDialog shell={shell} item={dialog.item} onClose={() => setDialog(null)} />}
      {dialog?.kind === "reopen" && (
        <ConfirmDialog title={`Reopen ${dialog.item.code}`} confirm="Reopen" danger onClose={() => setDialog(null)}
          run={async () => {
            await reopenReview(dialog.item.review!);
            shell.notify({ tone: "good", text: `${dialog.item.code} is reopened: it counts again.` });
            shell.refresh();
          }}>
          <p>Take the explanation back? The check counts again.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

const CHECK_STATE: Record<string, [Tone, string]> = { ok: ["good", "agrees"], differs: ["bad", "differs"], "not known": ["warn", "not known"] };

/** Every check of the year with its state: one that could not be made reads "not known" with why, never fine. */
function CheckStates({ states }: { states: NonNullable<AnnualData["check_states"]> }) {
  const n = (state: string) => states.filter((c) => c.state === state).length;
  return (
    <section className="card overflow-hidden" aria-label="Every check of the year">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-2.5">
        <h2 className="font-semibold tracking-tight">Every check of the year</h2>
        <span className="text-xs tabular-nums text-ink-3">
          {n("ok")} agree · {n("differs")} differ · <span className={n("not known") ? "text-amber-700 dark:text-amber-400" : ""}>{n("not known")} not known</span>
        </span>
      </div>
      <ul className="divide-y divide-line text-sm">
        {states.map((c) => {
          const [tone, label] = CHECK_STATE[c.state] ?? ["muted", c.state];
          return (
            <li key={`${c.code}|${c.check}`} className="flex flex-wrap items-start gap-x-2 gap-y-1 px-4 py-2">
              <CodeTag code={c.code} tone={c.state === "differs" ? "red" : c.state === "not known" ? "amber" : "muted"} />
              <span className="font-medium tabular-nums">Line {c.check}</span>
              <Badge tone={tone}>{label}</Badge>
              {c.why && <span className="min-w-0 basis-full text-xs text-ink-2 sm:basis-auto sm:flex-1">{humanize(c.why)}</span>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Y1 / Y2: where the year's returns disagree with each other, or the books with GSTR-9. */
function Checks({ items, complete, boot, onDialog }: { items: RedItem[]; complete: boolean; boot: ReadyBoot; onDialog: (d: Dialog) => void }) {
  // Green only for a complete year: with returns not filed or not downloaded, "no disagreement" proves little.
  if (!items.length && !complete) {
    return (
      <p className="flex items-start gap-2 text-sm text-amber-800 dark:text-amber-300">
        <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
        <span>
          Checks not known yet: the figures that are here do not disagree, but the year is not complete or a check could not be
          made (see above), so this does not show the year is in order.
        </span>
      </p>
    );
  }
  if (!items.length) {
    return (
      <p className="flex items-center gap-2 text-sm text-emerald-700 dark:text-emerald-400">
        <Icon name="check" /> The year's returns agree with each other and with the books.
      </p>
    );
  }
  return (
    <section className="card overflow-hidden">
      <h2 className="border-b border-line px-4 py-3 font-semibold tracking-tight">Checks <span className="font-normal tabular-nums text-ink-3">{items.length}</span></h2>
      <ul className="divide-y divide-line">
        {items.map((item, i) => (
          <li key={`${item.code}|${i}`} className={`flex flex-wrap items-start gap-3 px-4 py-3 text-sm ${item.explained ? "border-l-4 border-accent/60 bg-accent-soft/30" : ""}`}>
            <div className="min-w-0 flex-1 basis-72">
              <div className="flex flex-wrap items-center gap-1.5">
                <CodeTag code={item.code} />
                {item.explained ? <Badge tone="explained">Explained</Badge> : <Badge tone={item.severity === "red" ? "bad" : "warn"}>{item.severity === "red" ? "Red" : "Amber"}</Badge>}
                <span className="text-xs text-ink-3">{codeTitle(item.code)}</span>
              </div>
              <p className="mt-1 break-words"><CodedText text={item.message} /></p>
              <p className="mt-0.5 text-xs text-ink-2"><span className="font-medium">Do:</span> <CodedText text={item.action} /></p>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1.5">
              <span className="font-semibold tabular-nums">{rupees(taxOf(item.amounts))}</span>
              {boot.can_explain && (item.explained && item.review
                ? <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "reopen", item })}>Reopen</button>
                : !item.explained && <button className="btn h-7 px-2 text-xs" onClick={() => onDialog({ kind: "explain", item })}>Explain</button>)}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Table({ title, form = "GSTR-9", lines, openFirst, canEdit, onEdit, tolerance }: {
  title: string; lines: AnnualLine[] | undefined; openFirst?: boolean; canEdit: boolean; onEdit: (line: AnnualLine, cols: readonly Col[]) => void;
  /** The return the lines are of, named in a figure's drill-down: GSTR-9 or GSTR-9C. */
  form?: "GSTR-9" | "GSTR-9C";
  /** The server's tolerance: an unreconciled line within it is not flagged. */
  tolerance: number;
}) {
  const list = lines ?? [];
  const flagged = list.some((l) => UNRECONCILED.has(l.key) && COLS.some((c) => Math.abs(l[c] ?? 0) > tolerance));
  const [open, setOpen] = useState((!!openFirst && list.length > 0) || flagged);
  // A column no line of the table has is left out.
  const cols = COLS.filter((c) => list.some((l) => l[c] != null));
  const shown = cols.length ? cols : COLS;
  const manual = list.filter((l) => l.source === "Manual").length;
  // Lines with no figure at all: what they are built from is not here.
  const unknown = list.filter((l) => COLS.every((c) => l[c] == null)).length;
  return (
    <section className="card overflow-hidden">
      <button type="button" className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left hover:bg-sunken/40" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="min-w-0">
          <span className="font-semibold tracking-tight">{title}</span>
          <span className="ml-2 text-xs text-ink-3">{list.length} {list.length === 1 ? "line" : "lines"}{manual ? ` · ${manual} by hand` : ""}</span>
          {unknown > 0 && <span className="ml-1 text-xs text-amber-700 dark:text-amber-400">· {unknown} not known</span>}
          {flagged && <span className="ml-2"><Badge tone="bad">unreconciled</Badge></span>}
        </span>
        <span className="flex items-center gap-2 text-xs tabular-nums text-ink-3">
          <Icon name="chevronDown" className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`} />
        </span>
      </button>
      {open && (
        <div className="overflow-x-auto border-t border-line">
          <table className="w-full text-sm" style={{ minWidth: `${420 + shown.length * 110}px` }}>
            <thead className="bg-sunken/60">
              <tr className="caps">
                <th className="px-4 py-2 text-left font-semibold">Line</th>
                {shown.map((c) => <th key={c} className="px-3 py-2 text-right font-semibold">{COL_LABEL[c]}</th>)}
                <th className="px-3 py-2 text-left font-semibold">From</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {list.map((l) => {
                const off = UNRECONCILED.has(l.key) && COLS.some((c) => Math.abs(l[c] ?? 0) > tolerance);
                const editable = canEdit && l.source === "Manual";
                return (
                  <tr key={l.key} className={`align-top ${off ? "bg-rose-50/70 dark:bg-rose-500/10" : ""}`}>
                    <td className="px-4 py-2">
                      <span className={`mr-1.5 font-semibold tabular-nums ${off ? "text-rose-700 dark:text-rose-400" : ""}`}>{l.key}</span>
                      <span className="text-ink-2">{l.label}</span>
                    </td>
                    {shown.map((c) => (
                      <td key={c} className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${l[c] == null ? "text-ink-3" : off && Math.abs(l[c] ?? 0) > tolerance ? "font-semibold text-rose-700 dark:text-rose-400" : l[c] ? "" : "text-ink-3"}`}>
                        {l[c] == null ? <span className="text-[11px] text-amber-700 dark:text-amber-400" title={NOT_KNOWN}>not known</span>
                          : l[c] && drillOf(l.drill, "amounts") ? <Figure drill={drillOf(l.drill, "amounts")} shown={l} label={`${form} ${l.key} ${COL_LABEL[c]}`}>{amount(l[c])}</Figure>
                            : amount(l[c])}
                      </td>
                    ))}
                    <td className="px-3 py-2">{l.source ? <Badge tone={SOURCE_TONE[l.source] ?? "muted"}>{l.source}</Badge> : <span className="text-ink-3">—</span>}</td>
                    <td className="px-3 py-2 text-right">
                      {editable && <button className="btn h-7 px-2 text-xs" onClick={() => onEdit(l, shown)}>Edit</button>}
                    </td>
                  </tr>
                );
              })}
              {!list.length && <tr><td colSpan={shown.length + 3} className="px-4 py-6 text-center text-ink-3">Nothing in this table for the year.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** A line the returns cannot give, typed by hand: kept when the year is worked out again. */
function EditDialog({ shell, gstin, fy, line, onClose, cols }: {
  shell: GstShell; gstin: string; fy: string; line: AnnualLine; onClose: () => void; cols: readonly Col[];
}) {
  const [values, setValues] = useState<Record<Col, string>>(() =>
    Object.fromEntries(COLS.map((c) => [c, line[c] == null ? "" : String(line[c])])) as Record<Col, string>);
  const [clear, setClear] = useState(false);
  const valueOf = (text: string) => (text.trim() === "" ? 0 : Number(text.replace(/,/g, "")));
  // 9C 5M, 5N, 5O ("+/−: type with the sign") take a sign; every other line is typed positive.
  const signed = SIGNED.has(line.key) || /\(\s*\+\s*\/\s*(−|-)/.test(line.label);
  const invalid = !clear && cols.some((c) => Number.isNaN(valueOf(values[c])) || (!signed && valueOf(values[c]) < 0));
  // A line marked "(−" is subtracted by the return: its figures are typed positive.
  const subtracted = !signed && /\(\s*(−|-)/.test(line.label);
  return (
    <ConfirmDialog title={`${line.key} ${line.label}`} confirm={clear ? "Clear the line" : "Save the line"} danger={clear} disabled={invalid} onClose={onClose}
      run={async () => {
        await setAnnualManual(gstin, fy, line.key, clear ? {} : Object.fromEntries(cols.map((c) => [c, valueOf(values[c])])));
        shell.notify({ tone: "good", text: clear
          ? `Line ${line.key} of FY ${fy} (${gstin}) is cleared.`
          : `Line ${line.key} of FY ${fy} (${gstin}) saved by hand: it stays when the year is worked out again.` });
        shell.refresh();
      }}>
      <p className="text-ink-2">Type the figures for this line, in rupees. Empty means zero. They are kept when the year is worked out again.</p>
      {subtracted && <p className="mt-2 text-amber-700 dark:text-amber-400">This line is subtracted in the return: type it as a positive figure.</p>}
      {signed && <p className="mt-2 text-ink-2">This line adds or takes away: type it with its sign (a minus for an amount taken away).</p>}
      <div className={`mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 ${clear ? "opacity-40" : ""}`}>
        {cols.map((c) => (
          <label key={c} className="block space-y-1">
            <span className="caps">{COL_LABEL[c]}</span>
            <input className={`field w-full text-right tabular-nums ${Number.isNaN(valueOf(values[c])) ? "border-rose-400" : ""}`} inputMode="decimal"
              value={values[c]} disabled={clear} onChange={(e) => setValues((v) => ({ ...v, [c]: e.target.value }))} />
          </label>
        ))}
      </div>
      <label className="mt-3 flex items-center gap-2 text-sm">
        <input type="checkbox" className="h-4 w-4 accent-[rgb(var(--accent))]" checked={clear} onChange={(e) => setClear(e.target.checked)} />
        Clear this line (no figure typed)
      </label>
      <ErrorText>{invalid ? (signed ? "Every figure must be a number." : "Every figure must be a number, typed positive.") : ""}</ErrorText>
    </ConfirmDialog>
  );
}
