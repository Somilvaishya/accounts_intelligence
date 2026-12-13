// Credit ledger: the electronic credit ledger rebuilt from the filed returns, per GSTIN and period. ITC in is the
// filed Table 4C, used is what 6.1 paid with credit, closing carries forward from the opening. Against it, the input
// tax balance of the books at each period end: judged only when the books record the GST set-off. Under it, the GST
// role accounts mapped to the GSTIN (credit ledger, unclaimed ITC, tax payable, negative liability, suspense) after
// each filed return, against what the return or the claim register says they should be (L8–L11).
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, downloadExcel, getCreditLedger, getRoleStatement, setEcrsOpening, setLedgerOpening, type CreditLedger, type Heads, type LedgerRow,
  type RoleLine, type RoleStatement,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { RoleName, RolesDialog } from "../../gst/AccountRoles";
import { Figure, drillOf } from "../../gst/Breakup";
import { FilterChips, FilterHead, FilterMenu, useColumnFilters, type FilterField } from "../../gst/ColumnFilters";
import { ExportMenu } from "../../gst/Export";
import {
  HEAD_LABEL, TABLE_STATE_LABEL, TABLE_TONE, amount, humanize, periodLabel, byPeriod, codeTitle, count, rupees, taxOf, type Tone,
} from "../../gst/format";
import { useGstLoad } from "../../gst/fresh";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { CodedText } from "../../gst/hints";
import { Badge, ErrorText, GstinChooser, PageHead, oneGstin, periodChip, usePeriodFilter, type PeriodFilter } from "../../gst/ui";

type Show = "total" | (typeof HEADS)[number];

export default function Ledger() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const [show, setShow] = useState<Show>("total");
  // Which opening the dialog edits: the credit ledger's, or the ECRS statement's (reversed in 4(B)(2), not reclaimed).
  const [editing, setEditing] = useState<false | Opening>(false);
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
      <PageHead title="Credit ledger" caption="The electronic credit ledger rebuilt from the filed GSTR-3B returns, against the input tax balance in the books; and your GST accounts after each return."
        range shown={data && only.active ? [rows.length, data.rows.length] : null}
        filters={[periodChip(only), show !== "total" && { key: "head", label: <>Head: {HEAD_LABEL[show]}</>, onClear: () => setShow("total"), title: "Every head" }]}>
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
              {boot.can_explain && <button className="btn" onClick={() => setEditing("ledger")}>Edit opening…</button>}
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
                ? <button className="btn-primary" onClick={() => setEditing("ledger")}>Enter the opening…</button>
                : <span className="text-xs text-ink-3">Someone allowed to explain GST items enters it.</span>}
            </section>
          )}

          <EcrsOpening opening={data.ecrs_opening} canEdit={!!boot.can_explain} onEdit={() => setEditing("ecrs")} />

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
          <RoleAccounts shell={shell} gstin={gstin} show={show} only={only} />
        </div>
      )}

      {editing && data && <OpeningDialog kind={editing} shell={shell} gstin={gstin} onClose={() => setEditing(false)} />}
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

type Opening = "ledger" | "ecrs";

const OPENING = {
  ledger: {
    title: "Opening credit", save: "Save the opening",
    text: "The electronic credit ledger's balance on the portal at the start of the first period under control. Every closing balance after it changes with it.",
    done: (gstin: string, total: string) => `The credit ledger's opening of ${gstin} is ${total}: every closing balance follows it.`,
  },
  ecrs: {
    title: "ECRS opening", save: "Save the ECRS opening",
    text: "ITC reversed in GSTR-3B 4(B)(2) before the first period under control and not reclaimed yet, as the portal's Electronic Credit Reversal and Re-claimed Statement (ECRS) shows it. A 4(D)(1) reclaim is judged against it.",
    done: (gstin: string, total: string) => `The ECRS opening of ${gstin} is ${total}: 4(D)(1) reclaims are judged against it.`,
  },
} as const;

/** The ECRS opening, one quiet line: until it is entered a 4(D)(1) reclaim is not judged (L14). */
function EcrsOpening({ opening, canEdit, onEdit }: { opening: Heads | null | undefined; canEdit: boolean; onEdit: () => void }) {
  if (opening === undefined) return null; // an older server: no ECRS opening
  return (
    <section className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm">
      <div className="min-w-0">
        <span className="font-semibold">ECRS opening</span>{" "}
        {opening
          ? <span className="tabular-nums text-ink-2">{HEADS.map((h) => `${HEAD_LABEL[h]} ${amount(opening[h] ?? 0)}`).join(" · ")}</span>
          : <span className="text-ink-3">not entered: a 4(D)(1) reclaim is not judged until it is (the portal's ECRS statement gives it).</span>}
      </div>
      {canEdit && <button className="btn" onClick={onEdit}>{opening ? "Edit…" : "Enter…"}</button>}
    </section>
  );
}

/** The opening as saved now (live=1, not the page's cached answer): the form starts from it. */
function OpeningDialog({ kind, shell, gstin, onClose }: { kind: Opening; shell: GstShell; gstin: string; onClose: () => void }) {
  const live = useGstLoad(() => getCreditLedger(gstin, true), `${gstin}|live`, { track: false });
  const [values, setValues] = useState<Record<string, string> | null>(null);
  const text = OPENING[kind];
  const opening: Heads | null | undefined = kind === "ecrs" ? live.data?.ecrs_opening : live.data?.opening;
  useEffect(() => {
    if (live.data && !values) setValues(Object.fromEntries(HEADS.map((h) => [h, opening?.[h] ? String(opening[h]) : ""])));
  }, [live.data]);
  const valueOf = (text: string | undefined) => (!text || text.trim() === "" ? 0 : Number(text.replace(/,/g, "")));
  const invalid = !values || HEADS.some((h) => Number.isNaN(valueOf(values[h])));
  const heads = Object.fromEntries(HEADS.map((h) => [h, valueOf(values?.[h])])) as Heads;
  if (!values) {
    return (
      <ConfirmDialog title={`${text.title} · ${gstin}`} confirm={text.save} disabled onClose={onClose} run={async () => {}}>
        <p className={live.error ? "text-rose-700 dark:text-rose-400" : "text-ink-3"}>{live.error ? humanize(live.error) : "Reading the opening saved now…"}</p>
      </ConfirmDialog>
    );
  }
  return (
    <ConfirmDialog title={`${text.title} · ${gstin}`} confirm={text.save} disabled={invalid} onClose={onClose}
      run={async () => {
        await (kind === "ecrs" ? setEcrsOpening : setLedgerOpening)(gstin, heads);
        shell.notify({ tone: "good", text: text.done(gstin, rupees(taxOf(heads))) });
        shell.refresh();
      }}>
      <p className="text-ink-2">{text.text}</p>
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

// GST role accounts ----------------------------------------------------------------------------------------------------
type RoleRow = { period: string; filed_on: string | null; line: RoleLine };
type Side = "books" | "expected" | "difference";

/** What each line's accounts are held against, in a few words (the server's label says it in full, in the tooltip). */
const AGAINST: Record<string, string> = {
  credit_ledger: "against the credit ledger from the filed returns",
  unclaimed: "against the register's ITC not claimed yet",
  tax_payable: "set-off credits against 6.1 tax paid in cash",
  negative_liability: "shown only: the filed return does not give it",
  suspense: "should be nil",
};
const ROLE_STATE: Record<string, [Tone, string]> = {
  ties: ["good", "ties"], differs: ["bad", "differs"], not_known: ["warn", "not known"], na: ["muted", "not compared"],
  shown: ["muted", "shown only"],
};
/** The issue a differing line raises (liability/roles.py). */
const ROLE_CODE: Record<string, string> = { credit_ledger: "L8", unclaimed: "L9", tax_payable: "L10", suspense: "L11" };
const SIDE_LABEL: Record<Side, string> = { books: "Books", expected: "Should be", difference: "Should be − books" };
const TOTAL = { books: "books_total", expected: "expected_total", difference: "difference_total" } as const;

/** The negative liability is never compared (the filed return does not give what is carried): "shown only", not a
 * "not known" to chase every period. */
const shownOnly = (l: RoleLine) => l.key === "negative_liability" && l.expected_total == null;
const stateOf = (l: RoleLine) => (shownOnly(l) ? "shown" : l.state);

/** A line's figure on one side for the head shown: the total, the head's amount, or undefined when the line is kept on
 * the total only (an account of every head) and one head is shown. Null: not known. */
function sideValue(line: RoleLine, side: Side, show: Show): number | null | undefined {
  if (show === "total") return line[TOTAL[side]];
  if (!line.by_head) return line[TOTAL[side]] == null ? null : undefined;
  return line[side] ? line[side]![show] ?? 0 : null;
}

/** The GSTIN's role accounts after each filed return, newest period first, with the page's head and period: a table,
 * cards on a phone. Lines whose role has no account mapped are named once, not repeated per period. */
function RoleAccounts({ shell, gstin, show, only }: { shell: GstShell; gstin: string; show: Show; only: PeriodFilter }) {
  const loaded = useGstLoad(() => whenBoot(shell, () => getRoleStatement(gstin)), `roles|${gstin}|${shell.version}|${!!shell.boot}`);
  const [review, setReview] = useState(false);
  const data: RoleStatement | undefined = loaded.data?.gstin && loaded.data.gstin !== gstin ? undefined : loaded.data;
  const mappedKeys = useMemo(() => new Set(Object.entries(data?.mapped ?? {}).filter(([, a]) => a && a.length).map(([k]) => k)), [data]);
  const all = useMemo((): RoleRow[] => (data?.rows ?? [])
    .flatMap((r) => r.lines.filter((l) => mappedKeys.has(l.key)).map((line) => ({ period: r.period, filed_on: r.filed_on, line })))
    .filter((r) => only.has(r.period))
    .sort((a, b) => byPeriod(b.period, a.period)), [data, mappedKeys, only.has]);
  const fields = useMemo((): FilterField<RoleRow>[] => [
    { key: "period", label: "Period", kind: "pick", value: (r) => r.period, text: (r) => periodLabel(r.period) },
    { key: "role", label: "Account role", kind: "pick", value: (r) => r.line.role },
    { key: "books", label: SIDE_LABEL.books, kind: "amount", value: (r) => sideValue(r.line, "books", show) },
    { key: "expected", label: SIDE_LABEL.expected, kind: "amount", value: (r) => sideValue(r.line, "expected", show) },
    { key: "difference", label: SIDE_LABEL.difference, kind: "amount", value: (r) => sideValue(r.line, "difference", show) },
    { key: "state", label: "State", kind: "pick", value: (r) => stateOf(r.line), text: (r) => ROLE_STATE[stateOf(r.line)]?.[1] ?? r.line.state },
  ], [show]);
  const table = useColumnFilters(all, fields, gstin);
  const rows = table.shown;
  const unmapped = data ? (data.rows[0]?.lines ?? []).filter((l) => !mappedKeys.has(l.key)).map((l) => l.role) : [];
  const nothing = !!data && mappedKeys.size === 0;
  const headWord = show === "total" ? "All heads" : HEAD_LABEL[show];
  const excel = () => downloadExcel(`gst-role-accounts-${gstin}`, [
    ["Period", "Account role", "Accounts", "Compared", `Books (${headWord})`, `Should be (${headWord})`, `Should be − books (${headWord})`, "State", "Why"],
    ...rows.map((r) => [periodLabel(r.period), r.line.role, r.line.accounts.join(", "), r.line.by_head ? "per head" : "total",
      sideValue(r.line, "books", show) ?? null, sideValue(r.line, "expected", show) ?? null, sideValue(r.line, "difference", show) ?? null,
      ROLE_STATE[stateOf(r.line)]?.[1] ?? r.line.state, humanize(r.line.why)]),
  ]);
  // The first row of each period shown carries the period's name; the rest of its lines sit under it.
  const firstOf = new Set<RoleRow>();
  rows.forEach((r, i) => { if (i === 0 || rows[i - 1].period !== r.period) firstOf.add(r); });
  const differs = all.filter((r) => r.line.state === "differs").length;
  const empty = all.length ? "No line matches the column filters." : data?.rows.length ? "No filed period in the period chosen." : "No filed GSTR-3B yet: nothing to compare with.";

  return (
    <section className={`card overflow-hidden transition-opacity ${loaded.loading && data ? "opacity-60" : ""}`} aria-labelledby="roles-title">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1 basis-64">
          <h2 id="roles-title" className="font-semibold tracking-tight">
            GST role accounts {differs > 0 && <span className="ml-1 align-middle"><Badge tone="bad">{count(differs)} differ</Badge></span>}
          </h2>
          <p className="text-xs text-ink-3">
            Your GST accounts after each filed return, against what the return or the claim register says they should be. A
            balance carries: fix the latest period that differs. An underlined figure opens its entries.
          </p>
        </div>
        {!nothing && (
          <div className="flex flex-wrap items-center gap-2">
            {!!all.length && <FilterMenu table={table} className="h-8 sm:hidden" />}
            <ExportMenu name={`gst-role-accounts-${gstin}`} disabled={!all.length} excel={excel}
              json={() => (table.active ? rows : data?.rows.filter((r) => only.has(r.period)))} filters={table.chips.map((c) => c.label)} />
          </div>
        )}
      </div>

      {loaded.error && <p className="px-4 py-3 text-sm text-rose-700 dark:text-rose-400">{humanize(loaded.error)}</p>}
      {!loaded.error && !data && <p className="px-4 py-3 text-sm text-ink-3">Loading…</p>}
      {nothing && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <p className="min-w-0 flex-1 basis-64 text-sm text-ink-2">
            No GST account is mapped to this GSTIN yet. Map which account is its credit ledger, unclaimed ITC, tax payable and
            suspense: then each is checked here against the filed returns.
          </p>
          <button className="btn-primary shrink-0" onClick={() => setReview(true)}>Review the suggested roles</button>
        </div>
      )}
      {data && !nothing && !!unmapped.length && (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line bg-sunken/40 px-4 py-2 text-xs text-ink-2">
          <span>Not mapped for this GSTIN, so not checked: {unmapped.map((role, i) => <span key={role}>{i ? ", " : ""}<RoleName role={role} /></span>)}.</span>
          <button className="font-medium text-accent hover:underline" onClick={() => setReview(true)}>Review the roles</button>
        </p>
      )}
      {data && !nothing && (
        <>
          <FilterChips table={table} shown={rows.length} total={all.length} className="px-4 pt-2" />
          <div className="hidden overflow-x-auto sm:block">
            <table className="w-full min-w-[760px] text-sm">
              <thead className="bg-sunken/60">
                <tr className="caps">
                  <th className="px-4 py-2 text-left font-semibold"><FilterHead table={table} field="period">Period</FilterHead></th>
                  <th className="px-3 py-2 text-left font-semibold"><FilterHead table={table} field="role">Account role</FilterHead></th>
                  {(["books", "expected", "difference"] as Side[]).map((k) => (
                    <th key={k} className="px-3 py-2 text-right font-semibold"><FilterHead table={table} field={k}>{SIDE_LABEL[k]}</FilterHead></th>
                  ))}
                  <th className="px-4 py-2 text-left font-semibold"><FilterHead table={table} field="state">State</FilterHead></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => <RoleLineRow key={`${r.period}|${r.line.key}`} row={r} first={firstOf.has(r)} show={show} shell={shell} gstin={gstin} />)}
                {!rows.length && <tr><td colSpan={6} className="px-4 py-6 text-center text-sm text-ink-3">{empty}</td></tr>}
              </tbody>
            </table>
          </div>
          {/* A phone: one card per line, the period over each period's first. */}
          <ul className="sm:hidden">
            {rows.map((r) => <RoleLineCard key={`${r.period}|${r.line.key}`} row={r} first={firstOf.has(r)} show={show} shell={shell} gstin={gstin} />)}
            {!rows.length && <li className="px-4 py-6 text-center text-sm text-ink-3">{empty}</li>}
          </ul>
        </>
      )}
      {review && <RolesDialog shell={shell} onClose={() => setReview(false)} />}
    </section>
  );
}

/** One side of a line as shown: the amount (opening its entries), "total only", "not compared" or "—". */
function RoleFigure({ line: l, side, show, period }: { line: RoleLine; side: Side; show: Show; period: string }) {
  const v = sideValue(l, side, show);
  const heads = l[side];
  if (v === undefined) return <span className="text-ink-3" title="One account holds every head: compared on the total (All heads)">total only</span>;
  if (v == null) {
    return shownOnly(l) && side !== "books"
      ? <span className="text-ink-3" title={humanize(l.why) || AGAINST.negative_liability}>not compared</span>
      : <span className="text-ink-3" title={humanize(l.why) || "Not known"}>—</span>;
  }
  const drill = side !== "difference" ? drillOf(l.drill, side) : undefined;
  if (!drill || !v) return <>{amount(v)}</>;
  return (
    <Figure drill={drill} shown={l.by_head && heads ? heads : (l[TOTAL[side]] ?? v)} label={`${l.role} ${SIDE_LABEL[side].toLowerCase()}, ${periodLabel(period)}`}>
      {amount(v)}
    </Figure>
  );
}

/** The line's state chip, with the issue code it raises when it differs, and why it is not known or not compared. */
function RoleState({ line: l }: { line: RoleLine }) {
  const state = stateOf(l);
  const [tone, word] = ROLE_STATE[state] ?? ["muted", humanize(l.state)];
  const code = l.state === "differs" ? ROLE_CODE[l.key] : undefined;
  return (
    <>
      <span className="inline-flex flex-wrap items-center gap-1">
        <Badge tone={tone} title={code ? `${code}: ${codeTitle(code)}` : state === "shown" ? humanize(l.why) : undefined}>{word}</Badge>
        {code && <span className="text-[11px] font-semibold text-ink-3">{code}</span>}
      </span>
      {l.why && state !== "shown" && <div className="mt-0.5 max-w-xs text-[11px] leading-snug text-ink-3"><CodedText text={l.why} /></div>}
    </>
  );
}

const headsText = (h: Heads | null) => (h ? HEADS.map((x) => `${HEAD_LABEL[x]} ${amount(h[x])}`).join(" · ") : undefined);
const offClass = (l: RoleLine, side: Side, show: Show) => {
  const v = sideValue(l, side, show);
  return side === "difference" ? (l.state === "differs" && v != null && Math.abs(v) >= 1 ? "font-semibold text-rose-700 dark:text-rose-400" : "text-ink-3") : "";
};
/** The GSTR-3B tab a line's period opens: the payment for tax payable, Table 4 for the rest. */
const periodLink = (shell: GstShell, gstin: string, r: RoleRow) =>
  shell.link("/gst/gstr3b", { gstin, period: r.period, tab: r.line.key === "tax_payable" ? "6.1" : "4" });

function RoleLineRow({ row: r, first, show, shell, gstin }: { row: RoleRow; first: boolean; show: Show; shell: GstShell; gstin: string }) {
  const l = r.line;
  return (
    <tr className={`align-top hover:bg-sunken/40 ${first ? "border-t-2 border-line" : "border-t border-line/60"}`}>
      <td className="whitespace-nowrap px-4 py-1.5 font-medium">
        {first && (
          <Link className="hover:text-accent" to={periodLink(shell, gstin, r)} title={r.filed_on ? `GSTR-3B filed on ${date(r.filed_on)}` : undefined}>
            {periodLabel(r.period)}
          </Link>
        )}
      </td>
      <td className="px-3 py-1.5" title={`${humanize(l.label)}. Accounts: ${l.accounts.join(", ")}${l.by_head ? "" : " (compared on the total)"}`}>
        <RoleName role={l.role} className="font-medium" />
        <div className="text-[11px] text-ink-3">{AGAINST[l.key] ?? humanize(l.label)}</div>
      </td>
      {(["books", "expected", "difference"] as Side[]).map((side) => (
        <td key={side} className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${offClass(l, side, show)}`} title={l.by_head ? headsText(l[side]) : undefined}>
          <RoleFigure line={l} side={side} show={show} period={r.period} />
        </td>
      ))}
      <td className="px-4 py-1.5"><RoleState line={l} /></td>
    </tr>
  );
}

function RoleLineCard({ row: r, first, show, shell, gstin }: { row: RoleRow; first: boolean; show: Show; shell: GstShell; gstin: string }) {
  const l = r.line;
  return (
    <li className={first ? "border-t-2 border-line" : "border-t border-line/60"}>
      {first && (
        <Link className="block bg-sunken/40 px-4 py-1.5 text-xs font-semibold hover:text-accent" to={periodLink(shell, gstin, r)}>
          {periodLabel(r.period)}{r.filed_on ? <span className="font-normal text-ink-3"> · filed {date(r.filed_on)}</span> : null}
        </Link>
      )}
      <div className="px-4 py-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <RoleName role={l.role} className="text-sm font-medium" />
            <div className="text-[11px] text-ink-3">{AGAINST[l.key] ?? humanize(l.label)}</div>
          </div>
          <div className="shrink-0 text-right"><RoleState line={{ ...l, why: null }} /></div>
        </div>
        <dl className="mt-1.5 grid grid-cols-3 gap-2 text-xs">
          {(["books", "expected", "difference"] as Side[]).map((side) => (
            <div key={side} className="min-w-0">
              <dt className="text-[10px] uppercase tracking-wide text-ink-3">{side === "difference" ? "Difference" : SIDE_LABEL[side]}</dt>
              <dd className={`tabular-nums ${offClass(l, side, show)}`}><RoleFigure line={l} side={side} show={show} period={r.period} /></dd>
            </div>
          ))}
        </dl>
        {l.why && stateOf(l) !== "shown" && <p className="mt-1 text-[11px] leading-snug text-ink-3"><CodedText text={l.why} /></p>}
      </div>
    </li>
  );
}
