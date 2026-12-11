// Filed periods: each filed GSTR-3B's tie-out (filed Table 4 against the register's books), its status and lock,
// drift after the lock, and the actions on it: fix the register (the suggested claims and unclaims that close a
// gap), explain a gap, reopen, or enter the filed Table 4 by hand.
import { Fragment, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useLoad } from "../../api";
import Icon from "../../components/Icon";
import { ago, date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, ROWS_4A, ROWS_4B, applyFix, explainPeriod, getFiledPeriods, getFixSuggestion, getTable4, lockPeriod, reopenPeriod,
  setFiledFigures, type FiledPeriod, type FiledTable, type FixRow, type Heads, type Row4A, type Row4B, type Table4,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import {
  HEAD_LABEL, PERIOD_TONE, addHeads, amount, bills, byPeriod, count, humanize, parseJson, periodLabel, rupees, taxOf, zeroHeads,
} from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { HeadsTable, LABEL_4A, LABEL_4B, type Line } from "../../gst/Table4";
import { Badge, Dialog, ErrorText, GstinPicker, PageHead } from "../../gst/ui";

type Dialogs =
  | { kind: "explain"; period: FiledPeriod }
  | { kind: "reopen"; period: FiledPeriod }
  | { kind: "lock"; period: FiledPeriod }
  | { kind: "enter"; period: FiledPeriod; filed: FiledTable | null }
  | { kind: "fix"; period: FiledPeriod; unclaim: FixRow[]; claim: FixRow[] };

export default function Periods() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params] = useSearchParams();
  const wanted = params.get("period");
  const [openRow, setOpenRow] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialogs | null>(null);
  const loaded = useLoad(() => whenBoot(shell, () => getFiledPeriods(gstin)), `${gstin}|${shell.version}|${!!boot}`);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const list = loaded.data ?? [];
  const byGstin = new Map<string, FiledPeriod[]>();
  for (const p of list) byGstin.set(p.gstin, [...(byGstin.get(p.gstin) ?? []), p]);
  const expanded = openRow ?? (wanted && gstin ? `${gstin}-${wanted}` : null);

  return (
    <div className="space-y-5">
      <PageHead title="Filed periods" caption="Each filed GSTR-3B's net ITC (Table 4C) against the claim register. A period with a gap: open it, fix the register or explain the gap. A period that ties, or whose gap is explained, locks.">
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>

      {loaded.error && <Message tone="error">{loaded.error}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && list.length === 0 && (
        <Message>No filed period yet. A period appears here once India Compliance shows its GSTR-3B as filed.</Message>
      )}
      {loaded.data && list.length > 0 && (
        <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          <Legend />
          {[...byGstin.entries()].map(([g, periods]) => (
            <section key={g} className="card overflow-hidden">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
                <h2 className="font-semibold tracking-tight">
                  {boot.gstins.find((x) => x.gstin === g)?.state ?? g} <span className="text-sm font-normal tabular-nums text-ink-3">{g}</span>
                </h2>
                <span className="text-xs text-ink-3">
                  {count(periods.filter((p) => p.status === "Tied").length)} tied · {count(periods.filter((p) => p.status === "Gap").length)} with a gap ·{" "}
                  {count(periods.filter((p) => p.status === "Awaiting filed data").length)} awaiting filed data
                  {grossGap(periods) > 0 && (
                    <span className="font-medium text-rose-700 dark:text-rose-400" title="Every period's difference counted, plus and minus alike: not netted">
                      {" "}· gross gap {rupees(grossGap(periods))}
                    </span>
                  )}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1000px] text-sm">
                  <thead className="bg-sunken/60 text-left">
                    <tr className="caps">
                      <th className="px-4 py-2.5 font-semibold">Period</th>
                      <th className="px-4 py-2.5 font-semibold">Status</th>
                      {HEADS.map((h) => <th key={h} className="px-3 py-2.5 text-right font-semibold">{HEAD_LABEL[h]} filed − books</th>)}
                      <th className="px-4 py-2.5 font-semibold">Drift</th>
                      <th className="px-4 py-2.5 font-semibold">Checked</th>
                      <th className="px-4 py-2.5" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {[...periods].sort((a, b) => byPeriod(b.period, a.period)).map((p) => {
                      const isOpen = expanded === p.name;
                      return (
                        <Fragment key={p.name}>
                          <PeriodRow period={p} open={isOpen} onToggle={() => setOpenRow(isOpen ? "" : p.name)} />
                          {isOpen && (
                            <tr>
                              <td colSpan={9} className="bg-sunken/30 p-0">
                                <PeriodDetail period={p} shell={shell} onDialog={setDialog} />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
        </div>
      )}

      {dialog?.kind === "explain" && <ExplainPeriodDialog shell={shell} period={dialog.period} onClose={() => setDialog(null)} />}
      {dialog?.kind === "reopen" && (
        <ConfirmDialog title={`Reopen GSTR-3B ${periodLabel(dialog.period.period)}`} confirm="Reopen" danger onClose={() => setDialog(null)}
          run={async () => {
            await reopenPeriod(dialog.period.gstin, dialog.period.period);
            shell.notify({ tone: "good", text: `GSTR-3B ${periodLabel(dialog.period.period)} of ${dialog.period.gstin} is reopened and unlocked.` });
            shell.refresh();
          }}>
          <p>
            Unlock GSTR-3B <b>{periodLabel(dialog.period.period)}</b> of <span className="tabular-nums">{dialog.period.gstin}</span>?
            Its claims can be corrected again, and it stays unlocked until new filed figures tie.
          </p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "lock" && (
        <ConfirmDialog title={`Lock GSTR-3B ${periodLabel(dialog.period.period)} again`} confirm="Lock again" onClose={() => setDialog(null)}
          run={async () => {
            const status = await lockPeriod(dialog.period.gstin, dialog.period.period);
            shell.notify({
              tone: status === "Tied" ? "good" : "bad",
              text: status === "Tied"
                ? `GSTR-3B ${periodLabel(dialog.period.period)} of ${dialog.period.gstin} ties and is locked again.`
                : `GSTR-3B ${periodLabel(dialog.period.period)} of ${dialog.period.gstin} is now ${status}: it did not lock.`,
            });
            shell.refresh();
          }}>
          <p>
            Tie GSTR-3B <b>{periodLabel(dialog.period.period)}</b> of <span className="tabular-nums">{dialog.period.gstin}</span> out
            again with its stored filed figures? It locks if filed and books agree on every head; otherwise it stays open
            with its gap.
          </p>
        </ConfirmDialog>
      )}
      {dialog?.kind === "enter" && <EnterFiledDialog shell={shell} period={dialog.period} filed={dialog.filed} onClose={() => setDialog(null)} />}
      {dialog?.kind === "fix" && <ApplyFixDialog shell={shell} period={dialog.period} unclaim={dialog.unclaim} claim={dialog.claim} onClose={() => setDialog(null)} />}
    </div>
  );
}

/** The gaps of the GSTIN's periods with a gap, every head and period counted as it is: a plus month and a minus
 * month add up, they do not cancel. */
function grossGap(periods: FiledPeriod[]) {
  let total = 0;
  for (const p of periods) {
    if (p.status !== "Gap") continue;
    const diff = parseJson<Heads>(p.difference);
    for (const h of HEADS) total += Math.abs(diff?.[h] ?? 0);
  }
  return Math.round(total * 100) / 100;
}

function Legend() {
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
      {Object.entries(PERIOD_TONE).map(([status, tone]) => <Badge key={status} tone={tone}>{status}</Badge>)}
      <span className="flex items-center gap-1"><Icon name="lock" className="h-3.5 w-3.5" /> locked: no claim moves into or out of it</span>
    </div>
  );
}

function PeriodRow({ period: p, open, onToggle }: { period: FiledPeriod; open: boolean; onToggle: () => void }) {
  const diff = parseJson<Heads>(p.difference);
  const drift = parseJson<Heads>(p.drift);
  return (
    <tr className="cursor-pointer align-top hover:bg-sunken/40" onClick={onToggle}>
      <td className="whitespace-nowrap px-4 py-3 font-medium">
        <button type="button" aria-expanded={open} className="inline-flex items-center gap-1.5 hover:text-accent"
          onClick={(e) => { e.stopPropagation(); onToggle(); }}>
          {periodLabel(p.period)}
          <span className="sr-only">{open ? "Hide" : "Show"} its tie-out</span>
        </button>
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={PERIOD_TONE[p.status] ?? "muted"}>{p.status}</Badge>
          {!!p.locked && <span title="Locked"><Icon name="lock" className="h-3.5 w-3.5 text-ink-3" /></span>}
        </div>
        {p.source && <div className="mt-0.5 text-[11px] text-ink-3">filed figures: {p.source === "Manual" ? "entered by hand" : p.source}</div>}
        {p.explanation && <div className="mt-0.5 max-w-xs truncate text-[11px] text-ink-2" title={p.explanation}>“{p.explanation}”</div>}
      </td>
      {HEADS.map((h) => (
        <td key={h} className={`whitespace-nowrap px-3 py-3 text-right tabular-nums ${diff && Math.abs(diff[h] ?? 0) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3"}`}>
          {diff ? amount(diff[h]) : "—"}
        </td>
      ))}
      <td className="px-4 py-3">
        {drift ? <span title={HEADS.map((h) => `${HEAD_LABEL[h]} ${amount(drift[h])}`).join(" · ")}><Badge tone="bad">{rupees(taxOf(drift))}</Badge></span> : <span className="text-ink-3">—</span>}
      </td>
      <td className="whitespace-nowrap px-4 py-3 text-xs text-ink-3">{ago(p.last_checked)}</td>
      <td className="px-4 py-3 text-right">
        <span aria-hidden="true"><Icon name="chevronDown" className={`ml-auto block h-4 w-4 text-ink-3 transition-transform ${open ? "rotate-180" : ""}`} /></span>
      </td>
    </tr>
  );
}

type View = "filed" | "books" | "difference";

function filedLines(filed: FiledTable): Line[] {
  return [
    ...ROWS_4A.map((r) => ({ key: `4A-${r}`, label: LABEL_4A[r], heads: filed["4A"]?.[r] ?? zeroHeads() })),
    ...ROWS_4B.map((r) => ({ key: `4B-${r}`, label: LABEL_4B[r], heads: filed["4B"]?.[r] ?? zeroHeads() })),
    { key: "4C", label: "4C Net ITC available", heads: filed["4C"] ?? zeroHeads(), strong: true },
  ];
}

function booksLines(t: Table4): Line[] {
  return [
    ...ROWS_4A.map((r) => ({ key: `4A-${r}`, label: LABEL_4A[r], heads: t.books["4A"][r] })),
    ...ROWS_4B.map((r) => ({ key: `4B-${r}`, label: LABEL_4B[r], heads: t.books["4B"][r] })),
    { key: "reclaim", label: "Reclaimed reversals", heads: t.books.reclaim },
    { key: "4C", label: "4C Net ITC available", heads: t.books["4C"], strong: true },
  ];
}

function differenceLines(filed: FiledTable, t: Table4): Line[] {
  const books = new Map(booksLines(t).map((l) => [l.key, l.heads]));
  return filedLines(filed).map((l) => ({ ...l, heads: addHeads(addHeads(zeroHeads(), l.heads), books.get(l.key), -1) }));
}

function PeriodDetail({ period: p, shell, onDialog }: { period: FiledPeriod; shell: GstShell; onDialog: (d: Dialogs) => void }) {
  const boot = readyBoot(shell)!;
  const loaded = useLoad(() => getTable4(p.gstin, p.period), `${p.name}|${shell.version}`);
  const [view, setView] = useState<View>("filed");
  const t = loaded.data;
  const filed = parseJson<FiledTable>(t?.record?.filed);
  const shownView: View = filed ? view : "books";
  const lines = !t ? [] : shownView === "books" ? booksLines(t) : shownView === "filed" && filed ? filedLines(filed) : filed ? differenceLines(filed, t) : [];

  return (
    <div className="space-y-3 p-4" onClick={(e) => e.stopPropagation()}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex rounded-lg bg-sunken p-0.5 text-xs">
          {([["filed", "Filed"], ["books", "Books"], ["difference", "Filed − books"]] as const).map(([value, label]) => (
            <button key={value} onClick={() => setView(value)} disabled={!filed && value !== "books"} aria-pressed={shownView === value}
              className={`rounded-md px-2.5 py-1 transition-colors disabled:opacity-40 ${shownView === value ? "bg-surface font-medium shadow-card" : "text-ink-2 hover:text-ink"}`}>
              {label}
            </button>
          ))}
        </div>
        {boot.can_explain && (
          <div className="flex flex-wrap gap-2">
            {!p.locked && (
              // Held back until the period's figures are in, so the form never opens blank over filed figures.
              <button className="btn" disabled={!t || loaded.loading} onClick={() => onDialog({ kind: "enter", period: p, filed })}>
                Enter filed Table 4
              </button>
            )}
            {p.status === "Gap" && <button className="btn" onClick={() => onDialog({ kind: "explain", period: p })}>Explain gap</button>}
            {!!p.locked && <button className="btn" onClick={() => onDialog({ kind: "reopen", period: p })}>Reopen</button>}
            {p.status === "Reopened" && <button className="btn" onClick={() => onDialog({ kind: "lock", period: p })}><Icon name="lock" /> Lock again</button>}
          </div>
        )}
      </div>
      {(p.status === "Gap" || p.status === "Reopened") && !p.locked && <FixPanel period={p} shell={shell} onDialog={onDialog} />}
      {loaded.error && <p className="text-sm text-rose-700 dark:text-rose-400">{loaded.error}</p>}
      {!t && !loaded.error && <p className="text-sm text-ink-3">Loading…</p>}
      {t && (
        <div className="card overflow-hidden">
          <HeadsTable lines={lines} />
        </div>
      )}
      <p className="text-xs text-ink-3">
        {!filed
          ? "No filed figures yet: pull them from the portal, or enter the filed Table 4 by hand. Books are the register's figures for the period."
          : "The tie-out compares 4C only: the same claim can be filed in 4A(5) at the register's figure, or at the full GSTR-2B with the difference reversed in 4B(2). Row differences are detail."}
        {t?.record?.arn && ` ARN ${t.record.arn}.`}
      </p>
    </div>
  );
}

const fixKey = (r: FixRow) => `${r.doctype}|${r.name}`;

/** Fix register: the claims and unclaims that bring the register to what the filed return carried, each with
 * why, ticked by default; the gap left after the ticked ones; and Apply. Nothing goes to the portal. */
function FixPanel({ period: p, shell, onDialog }: { period: FiledPeriod; shell: GstShell; onDialog: (d: Dialogs) => void }) {
  const loaded = useLoad(() => getFixSuggestion(p.gstin, p.period), `${p.name}|${shell.version}`);
  const [off, setOff] = useState<Set<string>>(new Set());
  const s = loaded.data;
  const label = periodLabel(p.period);
  const toggle = (r: FixRow) => setOff((old) => {
    const next = new Set(old);
    if (next.has(fixKey(r))) next.delete(fixKey(r));
    else next.add(fixKey(r));
    return next;
  });
  const unclaim = s?.unclaim.filter((r) => !off.has(fixKey(r))) ?? [];
  const claim = s?.claim.filter((r) => !off.has(fixKey(r))) ?? [];
  // Filed − register: unclaiming a bill takes its tax out of the register (the gap grows by it); claiming adds it.
  const residual = s ? zeroHeads() : null;
  if (s && residual) {
    addHeads(residual, s.gap);
    for (const r of unclaim) addHeads(residual, r);
    for (const r of claim) addHeads(residual, r, -1);
  }
  const canApply = !!shell.boot?.can_explain && (unclaim.length > 0 || claim.length > 0);

  return (
    <section className="card space-y-3 p-4" aria-label="Fix register">
      <div>
        <h3 className="font-semibold tracking-tight">Fix register</h3>
        <p className="text-sm text-ink-2">
          The register differs from what GSTR-3B {label} carried. These suggested moves bring the register to the filed
          figures: take out bills claimed in {label} that should not be there, and claim in {label} bills that should
          be. Untick any you do not want. Each bill is checked again; nothing is sent to the portal.
        </p>
      </div>
      {loaded.error && <p className="text-sm text-rose-700 dark:text-rose-400">{loaded.error}</p>}
      {!s && !loaded.error && <p className="text-sm text-ink-3">Working out the moves…</p>}
      {s?.locked && <p className="text-sm text-ink-2">The period is locked ({s.status}): reopen it first to correct the register.</p>}
      {s && !s.locked && residual && (
        <>
          <div className="card overflow-hidden">
            <HeadsTable lines={[
              { key: "gap", label: "Gap now (filed − register)", heads: s.gap },
              { key: "left", label: "Gap left after the ticked moves", heads: residual, strong: true },
            ]} />
          </div>
          {!s.unclaim.length && !s.claim.length && (
            <p className="text-sm text-ink-2">No claim or unclaim narrows this gap. Explain the gap instead, or check the filed figures.</p>
          )}
          <FixList title={`Take out of ${label}`} caption="Claimed in this period in the register; each line says why it should not be" rows={s.unclaim} off={off} onToggle={toggle} shell={shell} />
          <FixList title={`Claim in ${label}`} caption="Not claimed yet, and allowed in this period; each line says why" rows={s.claim} off={off} onToggle={toggle} shell={shell} />
          {(s.unclaim.length > 0 || s.claim.length > 0) && shell.boot?.can_explain && (
            <div className="flex flex-wrap items-center gap-3">
              <button className="btn-primary disabled:opacity-50" disabled={!canApply} onClick={() => onDialog({ kind: "fix", period: p, unclaim, claim })}>
                Apply {count(unclaim.length + claim.length)} {unclaim.length + claim.length === 1 ? "move" : "moves"}
              </button>
              <span className="text-xs text-ink-3">
                {HEADS.every((h) => Math.abs(residual[h]) < 1) ? "The gap closes: the period should tie and lock." : `${rupees(HEADS.reduce((t, h) => t + Math.abs(residual[h]), 0))} would be left (gross): explain it after.`}
              </span>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function FixList({ title, caption, rows, off, onToggle, shell }: {
  title: string; caption: string; rows: FixRow[]; off: Set<string>; onToggle: (r: FixRow) => void; shell: GstShell;
}) {
  if (!rows.length) return null;
  return (
    <div>
      <h4 className="text-sm font-semibold">{title} <span className="font-normal tabular-nums text-ink-3">{count(rows.length)}</span></h4>
      <p className="mb-2 text-xs text-ink-3">{caption}</p>
      <ul className="divide-y divide-line rounded-lg border border-line">
        {rows.map((r) => (
          <li key={fixKey(r)} className="flex flex-wrap items-start gap-3 px-3 py-2 text-sm">
            <input type="checkbox" className="mt-1 h-4 w-4 accent-[rgb(var(--accent))]" checked={!off.has(fixKey(r))} onChange={() => onToggle(r)}
              aria-label={`Include ${r.name}`} />
            <div className="min-w-0 flex-1 basis-52">
              <button className="font-medium text-accent hover:underline" onClick={() => shell.openBill({ doctype: r.doctype, name: r.name })}>{r.name}</button>
              <span className="ml-2 text-xs text-ink-3">{r.bill_no ?? ""}{r.bill_date ? ` · ${date(r.bill_date)}` : ""}{r.supplier ? ` · ${r.supplier}` : ""}</span>
              <p className="text-xs text-ink-2">{humanize(r.reason)}</p>
            </div>
            <span className="shrink-0 font-semibold tabular-nums" title={HEADS.map((h) => `${HEAD_LABEL[h]} ${amount(r[h])}`).join(" · ")}>{rupees(taxOf(r))}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ApplyFixDialog({ shell, period, unclaim, claim, onClose }: {
  shell: GstShell; period: FiledPeriod; unclaim: FixRow[]; claim: FixRow[]; onClose: () => void;
}) {
  const label = periodLabel(period.period);
  return (
    <ConfirmDialog title={`Fix the register of ${label}`} confirm="Apply" onClose={onClose}
      run={async () => {
        const result = await applyFix(period.gstin, period.period, unclaim.map(({ doctype, name }) => ({ doctype, name })),
          claim.map(({ doctype, name }) => ({ doctype, name })));
        const refused = Object.entries(result.refused ?? {});
        const done = `${bills(result.unclaimed?.length ?? 0)} taken out, ${bills(result.claimed?.length ?? 0)} claimed`;
        shell.notify({
          tone: refused.length || result.status === "Gap" ? "bad" : "good",
          text: `Register of GSTR-3B ${label} (${period.gstin}): ${done}; the period is now ${result.status}.`
            + (refused.length ? ` ${refused.length} refused: do what each says first.` : result.status === "Gap" ? " A gap is left: explain it, or look again." : ""),
          details: refused,
        });
        shell.refresh();
      }}>
      <p>
        In GSTR-3B <b>{label}</b> of <span className="tabular-nums">{period.gstin}</span>:
        {unclaim.length > 0 && <> take <b>{bills(unclaim.length)}</b> out ({rupees(unclaim.reduce((t, r) => t + taxOf(r), 0))})</>}
        {unclaim.length > 0 && claim.length > 0 && " and"}
        {claim.length > 0 && <> claim <b>{bills(claim.length)}</b> ({rupees(claim.reduce((t, r) => t + taxOf(r), 0))})</>}?
      </p>
      <p className="mt-2 text-ink-2">The register changes; the filed return does not. The period is tied out again afterwards, and locks if it ties.</p>
      <p className="mt-2 text-ink-3">Each bill is checked again; any refused are listed afterwards with why.</p>
    </ConfirmDialog>
  );
}

function ExplainPeriodDialog({ shell, period, onClose }: { shell: GstShell; period: FiledPeriod; onClose: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await explainPeriod(period.gstin, period.period, note.trim());
      shell.notify({ tone: "good", text: `The gap in GSTR-3B ${periodLabel(period.period)} is explained; the period is locked.` });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title={`Explain the gap in ${periodLabel(period.period)}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={busy || !note.trim()}>{busy ? "Saving…" : "Explain and lock"}</button>
      </>
    }>
      <p className="text-ink-2">The period locks, and the gap stays listed as explained (R13). Reopen it later to correct claims.</p>
      <label className="mt-3 block space-y-1">
        <span className="caps">Note (required)</span>
        <textarea className="field h-24 w-full py-1.5" maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="Why filed and books differ, and how it is settled" />
      </label>
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}

type Grid = { "4A": Record<Row4A, Record<string, string>>; "4B": Record<Row4B, Record<string, string>> };

/** Table 4 typed from the filed GSTR-3B, when it cannot be pulled from the portal. */
function EnterFiledDialog({ shell, period, filed, onClose }: { shell: GstShell; period: FiledPeriod; filed: FiledTable | null; onClose: () => void }) {
  const start = (heads?: Heads) => Object.fromEntries(HEADS.map((h) => [h, heads?.[h] ? String(heads[h]) : ""]));
  const [grid, setGrid] = useState<Grid>(() => ({
    "4A": Object.fromEntries(ROWS_4A.map((r) => [r, start(filed?.["4A"]?.[r])])) as Grid["4A"],
    "4B": Object.fromEntries(ROWS_4B.map((r) => [r, start(filed?.["4B"]?.[r])])) as Grid["4B"],
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const valueOf = (text: string) => (text.trim() === "" ? 0 : Number(text.replace(/,/g, "")));
  const cells = [...ROWS_4A.map((r) => grid["4A"][r]), ...ROWS_4B.map((r) => grid["4B"][r])];
  const invalid = cells.some((row) => HEADS.some((h) => Number.isNaN(valueOf(row[h]))));
  const headsOf = (row: Record<string, string>) => Object.fromEntries(HEADS.map((h) => [h, valueOf(row[h])])) as Heads;
  const net = zeroHeads();
  if (!invalid) {
    for (const r of ROWS_4A) addHeads(net, headsOf(grid["4A"][r]));
    for (const r of ROWS_4B) addHeads(net, headsOf(grid["4B"][r]), -1);
  }

  const set = (part: "4A" | "4B", row: string, head: string, value: string) =>
    setGrid((g) => ({ ...g, [part]: { ...g[part], [row]: { ...(g[part] as Record<string, Record<string, string>>)[row], [head]: value } } }));

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const figures = {
        "4A": Object.fromEntries(ROWS_4A.map((r) => [r, headsOf(grid["4A"][r])])) as Record<Row4A, Heads>,
        "4B": Object.fromEntries(ROWS_4B.map((r) => [r, headsOf(grid["4B"][r])])) as Record<Row4B, Heads>,
      };
      const status = await setFiledFigures(period.gstin, period.period, figures);
      shell.notify({ tone: status === "Gap" ? "bad" : "good", text: `Filed Table 4 of ${periodLabel(period.period)} saved: the period is now ${status}.` });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const rows: ["4A" | "4B", string, string][] = [
    ...ROWS_4A.map((r) => ["4A", r, LABEL_4A[r]] as ["4A", string, string]),
    ...ROWS_4B.map((r) => ["4B", r, LABEL_4B[r]] as ["4B", string, string]),
  ];
  return (
    <Dialog wide title={`Filed Table 4 · ${periodLabel(period.period)} · ${period.gstin}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={busy || invalid}>{busy ? "Saving…" : "Save and tie out"}</button>
      </>
    }>
      <p className="mb-3 text-ink-2">Type the figures exactly as filed in GSTR-3B Table 4, in rupees. Empty means zero.</p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] text-sm">
          <thead>
            <tr className="caps">
              <th className="py-1.5 pr-2 text-left font-semibold">Row</th>
              {HEADS.map((h) => <th key={h} className="px-1 py-1.5 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map(([part, row, label]) => (
              <tr key={`${part}-${row}`}>
                <td className="py-1 pr-2 text-xs text-ink-2">{label}</td>
                {HEADS.map((h) => {
                  const value = (grid[part] as Record<string, Record<string, string>>)[row][h];
                  const bad = Number.isNaN(valueOf(value));
                  return (
                    <td key={h} className="px-1 py-1">
                      <input className={`field h-8 w-full text-right tabular-nums ${bad ? "border-rose-400" : ""}`} inputMode="decimal"
                        aria-label={`${label} ${HEAD_LABEL[h]}`} value={value} onChange={(e) => set(part, row, h, e.target.value)} />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="font-semibold">
              <td className="py-2 pr-2 text-xs">4C Net ITC (4A − 4B)</td>
              {HEADS.map((h) => <td key={h} className="px-2 py-2 text-right tabular-nums">{invalid ? "—" : amount(net[h])}</td>)}
            </tr>
          </tfoot>
        </table>
      </div>
      <ErrorText>{invalid ? "Every figure must be a number." : error}</ErrorText>
    </Dialog>
  );
}
