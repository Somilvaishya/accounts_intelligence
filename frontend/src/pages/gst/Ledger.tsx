// Credit ledger: the electronic credit ledger rebuilt from the filed returns, per GSTIN and period. ITC in is the
// filed Table 4C, used is what 6.1 paid with credit, closing carries forward from the opening. Against it, the input
// tax balance of the books at each period end: judged only when the books record the GST set-off.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Message } from "../../Layout";
import { HEADS, getCreditLedger, setLedgerOpening, type CreditLedger, type Heads, type LedgerRow } from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { Figure, drillOf } from "../../gst/Breakup";
import { HEAD_LABEL, TABLE_STATE_LABEL, TABLE_TONE, amount, humanize, periodLabel, byPeriod, rupees, taxOf } from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, ErrorText, GstinChooser, OneGstinPicker, PageHead, PeriodPicker, oneGstin, periodChip, usePeriodFilter } from "../../gst/ui";

type Show = "total" | (typeof HEADS)[number];

export default function Ledger() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const [show, setShow] = useState<Show>("total");
  const [editing, setEditing] = useState(false);
  const only = usePeriodFilter();
  const loaded = useGstLoad(
    () => (gstin ? whenBoot(shell, () => getCreditLedger(gstin)) : new Promise<CreditLedger>(() => {})),
    `${gstin}|${shell.version}|${!!boot}`,
  );
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const data = loaded.data;
  // Without an opening balance (older servers say nothing: then it counts as entered when one is there).
  const opened = !!data && (data.opening_set ?? !!data.opening);
  // A figure that cannot be read is null: shown as "—", never as zero.
  const pick = (h: Heads | null | undefined) => (!h ? null : show === "total" ? taxOf(h) : h[show] ?? 0);
  // The period and range narrow the rows shown; each closing still carries forward from every period before it.
  const rows = data ? data.rows.filter((r) => only.has(r.period)) : [];

  return (
    <div className="space-y-5">
      <PageHead title="Credit ledger" caption="The electronic credit ledger rebuilt from the filed GSTR-3B returns, against the input tax balance in the books."
        range filters={[periodChip(only)]} shown={data && only.active ? [rows.length, data.rows.length] : null}>
        <OneGstinPicker boot={boot} value={gstin} onChange={shell.setGstin} noIsd />
        <PeriodPicker boot={boot} value={shell.range} onChange={shell.setRange} />
      </PageHead>

      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: the credit ledger is kept per GSTIN" onPick={shell.setGstin} />}
      {gstin && loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {gstin && !loaded.error && !data && <Message>Loading…</Message>}
      {gstin && data && (
        <div className={`space-y-4 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
          {!data.setoff_in_books && (
            <section className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
              <p className="font-semibold">The books do not record the GST set-off</p>
              <p className="mt-1">
                No journal entry moves output tax against input tax, so the input tax accounts keep growing and cannot match
                the portal's ledger. The comparison is shown, but not judged. Book the monthly set-off (output tax against
                input tax, the rest to cash) to have it checked.
              </p>
            </section>
          )}

          {opened ? (
            <section className="card flex flex-wrap items-center justify-between gap-3 p-4">
              <div className="min-w-0">
                <h2 className="font-semibold tracking-tight">Opening balance</h2>
                <p className="text-xs text-ink-3">The credit ledger's balance before the first period under control, entered once.</p>
                <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
                  {HEADS.map((h) => (
                    <div key={h}><dt className="caps inline">{HEAD_LABEL[h]}</dt> <dd className="inline font-semibold tabular-nums">{amount(data.opening?.[h] ?? 0)}</dd></div>
                  ))}
                </dl>
              </div>
              {boot.can_explain && <button className="btn" onClick={() => setEditing(true)}>Edit opening…</button>}
            </section>
          ) : (
            <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-accent/30 bg-accent-soft/50 p-4">
              <div className="min-w-0">
                <h2 className="font-semibold tracking-tight">Enter the opening balance first</h2>
                <p className="mt-0.5 text-sm text-ink-2">
                  Enter the electronic credit ledger's balance on the portal at the start period ({periodLabel(boot.start_period)}) to judge this
                  ledger. Until then no closing balance is worked out.
                </p>
              </div>
              {boot.can_explain
                ? <button className="btn-primary" onClick={() => setEditing(true)}>Enter the opening…</button>
                : <span className="text-xs text-ink-3">Someone allowed to explain GST items enters it.</span>}
            </section>
          )}

          <section className="card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
              <p className="min-w-0 text-xs text-ink-3">
                In: filed Table 4C. Used: credit used in filed 6.1. Closing: the period before, plus in, less used. Books: the
                input tax accounts' balance at the period's end. An underlined figure opens the documents behind it.
              </p>
              <div className="flex rounded-lg bg-sunken p-0.5 text-xs" role="group" aria-label="Head">
                {(["total", ...HEADS] as Show[]).map((h) => (
                  <button key={h} aria-pressed={show === h} onClick={() => setShow(h)}
                    className={`rounded-md px-2.5 py-1 transition-colors ${show === h ? "bg-surface font-medium shadow-card" : "text-ink-2 hover:text-ink"}`}>
                    {h === "total" ? "All heads" : HEAD_LABEL[h]}
                  </button>
                ))}
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] text-sm">
                <thead className="bg-sunken/60">
                  <tr className="caps">
                    <th className="px-4 py-2.5 text-left font-semibold">Period</th>
                    {["ITC in", "Used", "Closing", "Books input", "Closing − books"].map((c) => <th key={c} className="px-3 py-2.5 text-right font-semibold">{c}</th>)}
                    <th className="px-4 py-2.5 text-left font-semibold">State</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {[...rows].sort((a, b) => byPeriod(b.period, a.period)).map((r) => (
                    <Row key={r.period} row={opened ? r : { ...r, closing: null, difference: null }} pick={pick} judged={data.setoff_in_books && opened} shell={shell} gstin={gstin} />
                  ))}
                  {!rows.length && (
                    <tr><td colSpan={7} className="px-4 py-8 text-center text-ink-3">{data.rows.length ? "No filed period in the period chosen." : "No filed period yet."}</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {editing && data && <OpeningDialog shell={shell} gstin={gstin} onClose={() => setEditing(false)} />}
    </div>
  );
}

function Row({ row: r, pick, judged, shell, gstin }: { row: LedgerRow; pick: (h: Heads | null | undefined) => number | null; judged: boolean; shell: GstShell; gstin: string }) {
  const diff = pick(r.difference);
  const off = diff != null && Math.abs(diff) >= 1;
  const heads = (h: Heads | null | undefined) => (h ? HEADS.map((x) => `${HEAD_LABEL[x]} ${amount(h[x])}`).join(" · ") : "");
  // A figure the server can break up opens its documents; one that cannot be read is never a button.
  const cell = (h: Heads | null | undefined, extra = "", field?: string, label?: string) => (
    <td className={`whitespace-nowrap px-3 py-2.5 text-right tabular-nums ${h ? extra : "text-ink-3"}`} title={h ? heads(h) : "Cannot be read from the filed return"}>
      {h && field ? <Figure drill={drillOf(r.drill, field)} shown={h} label={`${label} ${periodLabel(r.period)}`}>{amount(pick(h))}</Figure> : amount(pick(h))}
    </td>
  );
  return (
    <tr className="align-top hover:bg-sunken/40">
      <td className="whitespace-nowrap px-4 py-2.5 font-medium">
        <Link className="hover:text-accent" to={shell.link("/gst/gstr3b", { gstin, period: r.period, tab: "6.1" })}>{periodLabel(r.period)}</Link>
      </td>
      {cell(r.itc_in, "", "itc_in", "ITC in")}
      {cell(r.itc_used, "", "itc_used", "Credit used")}
      {cell(r.closing, "font-semibold", "closing", "Closing")}
      {cell(r.books_input, "", "books_input", "Books input")}
      {cell(r.difference, off ? (judged ? "font-semibold text-rose-700 dark:text-rose-400" : "text-amber-700 dark:text-amber-400") : "text-ink-3")}
      <td className="px-4 py-2.5">
        {r.state === "unreadable" ? <Badge tone="warn" title="The filed return's figures are not here, or could not be read: pull them on Portal data">filed figures missing</Badge>
          : r.state === "na" ? <Badge tone="muted">not compared</Badge>
          : judged ? <Badge tone={TABLE_TONE[r.state] ?? "muted"}>{TABLE_STATE_LABEL[r.state] ?? humanize(r.state)}</Badge>
          : <Badge tone="muted">not judged</Badge>}
        {r.why && <div className="mt-0.5 max-w-xs text-[11px] text-ink-3">{humanize(r.why)}</div>}
      </td>
    </tr>
  );
}

/** The opening as saved now (live=1, not the page's cached answer): the form starts from it. */
function OpeningDialog({ shell, gstin, onClose }: { shell: GstShell; gstin: string; onClose: () => void }) {
  const live = useGstLoad(() => getCreditLedger(gstin, true), `${gstin}|live`, { track: false });
  const [values, setValues] = useState<Record<string, string> | null>(null);
  const opening: Heads | null | undefined = live.data?.opening;
  useEffect(() => {
    if (live.data && !values) setValues(Object.fromEntries(HEADS.map((h) => [h, opening?.[h] ? String(opening[h]) : ""])));
  }, [live.data]);
  const valueOf = (text: string | undefined) => (!text || text.trim() === "" ? 0 : Number(text.replace(/,/g, "")));
  const invalid = !values || HEADS.some((h) => Number.isNaN(valueOf(values[h])));
  const heads = Object.fromEntries(HEADS.map((h) => [h, valueOf(values?.[h])])) as Heads;
  if (!values) {
    return (
      <ConfirmDialog title={`Opening credit · ${gstin}`} confirm="Save the opening" disabled onClose={onClose} run={async () => {}}>
        <p className={live.error ? "text-rose-700 dark:text-rose-400" : "text-ink-3"}>{live.error ? humanize(live.error) : "Reading the opening saved now…"}</p>
      </ConfirmDialog>
    );
  }
  return (
    <ConfirmDialog title={`Opening credit · ${gstin}`} confirm="Save the opening" disabled={invalid} onClose={onClose}
      run={async () => {
        await setLedgerOpening(gstin, heads);
        shell.notify({ tone: "good", text: `The credit ledger's opening of ${gstin} is ${rupees(taxOf(heads))}: every closing balance follows it.` });
        shell.refresh();
      }}>
      <p className="text-ink-2">
        The electronic credit ledger's balance on the portal at the start of the first period under control. Every
        closing balance after it changes with it.
      </p>
      <div className="mt-3 grid grid-cols-2 gap-3">
        {HEADS.map((h) => (
          <label key={h} className="block space-y-1">
            <span className="caps">{HEAD_LABEL[h]}</span>
            <input className={`field w-full text-right tabular-nums ${Number.isNaN(valueOf(values[h])) ? "border-rose-400" : ""}`} inputMode="decimal"
              value={values[h]} onChange={(e) => setValues((v) => ({ ...v, [h]: e.target.value }))} />
          </label>
        ))}
      </div>
      <ErrorText>{invalid ? "Every figure must be a number." : ""}</ErrorText>
    </ConfirmDialog>
  );
}
