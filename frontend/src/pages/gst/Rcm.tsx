// Reverse charge: the tax the company pays in place of its supplier, return by return. In the books (the bills ticked
// reverse charge), in GSTR-2B (what registered suppliers reported under reverse charge) and in 3.1(d) as filed, with
// what needs a person: tax short in a filed return, documents with no bill, bills ticked reverse charge with no tax.
// Every figure of the table narrows the two lists under it to its rows.
import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { date } from "../../format";
import { Message } from "../../Layout";
import Icon from "../../components/Icon";
import {
  RCM_KINDS, getReverseCharge, type RcmBill, type RcmCheck, type RcmCheckKey, type RcmDocument, type RcmKind, type RcmMonth,
  type ReverseCharge,
} from "../../gst/api";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { useGstLoad } from "../../gst/fresh";
import { count, deskUrl, humanize, periodLabel, rupees, type Tone } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, CountChips, GstinChooser, PageHead, Tabs, oneGstin, type CountChip } from "../../gst/ui";

const KIND_LABEL: Record<RcmKind, string> = { registered: "Registered", unregistered: "Unregistered", import: "Import of services" };
const KIND_TONE: Record<RcmKind, Tone> = { registered: "good", unregistered: "muted", import: "muted" };
/** What a list is narrowed to: a kind of supplier, or a check. */
type BillShow = RcmKind | "late" | "nil" | "short";
type DocShow = "no_bill" | "not_reverse_charge";
const BILL_SHOWS: readonly string[] = [...RCM_KINDS, "late", "nil", "short"];
const DOC_SHOWS: readonly string[] = ["no_bill", "not_reverse_charge"];
const SHOW_LABEL: Record<string, string> = {
  registered: "Registered suppliers", unregistered: "Unregistered suppliers", import: "Imports of services", late: "Booked after filing",
  nil: "No tax", short: "Returns filed short", no_bill: "No bill", not_reverse_charge: "Bill not under reverse charge",
};
type ListKey = "bills" | "documents";

export default function Rcm() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const { range } = shell;
  // A link from Home or the return to file: everything up to the period, as its count is (Compare's scope "open").
  const open = params.get("scope") === "open";
  const from = open ? undefined : range.from;
  const key = `${gstin}|${from ?? ""}|${range.to ?? ""}`;
  const loaded = useGstLoad(
    () => (gstin ? whenBoot(shell, () => getReverseCharge(gstin, from, range.to).then((data) => ({ key, data })))
      : new Promise<{ key: string; data: ReverseCharge }>(() => {})),
    `${key}|${shell.version}|${!!boot}`,
  );
  const data = loaded.data?.key === key ? loaded.data.data : undefined;
  const show = params.get("show") ?? "";
  const asked = params.get("of") ?? "";
  // One return of those listed; a return the period no longer covers narrows nothing.
  const of = data?.months.some((m) => m.period === asked) ? asked : "";
  const list: ListKey = DOC_SHOWS.includes(show) || (params.get("list") === "documents" && !BILL_SHOWS.includes(show)) ? "documents" : "bills";

  const short = useMemo(() => new Set((data?.months ?? []).filter((m) => (m.short ?? 0) >= 1).map((m) => m.period)), [data]);
  const inReturn = useCallback((period: string) => !of || period === of, [of]);
  const bills = useMemo(() => (data?.bills ?? []).filter((b) => inReturn(b.period) && (
    !BILL_SHOWS.includes(show) ? true
      : show === "late" ? b.late : show === "nil" ? b.nil : show === "short" ? short.has(b.period) : b.kind === show)), [data, show, inReturn, short]);
  const documents = useMemo(() => (data?.documents ?? []).filter((d) => inReturn(d.period) && (
    show === "no_bill" ? !d.bill : show === "not_reverse_charge" ? d.bill_reverse_charge === false : true)), [data, show, inReturn]);
  const { openBill } = shell;
  const billColumns = useMemo(() => billColumnsFor(openBill), [openBill]);
  const documentColumns = useMemo(() => documentColumnsFor(openBill), [openBill]);
  const searchBill = useCallback((b: RcmBill) => [b.name, b.bill_no, b.supplier_name, b.supplier_gstin, KIND_LABEL[b.kind], b.status].join(" "), []);
  const searchDocument = useCallback((d: RcmDocument) => [d.name, d.bill_no, d.supplier_name, d.supplier_gstin, d.bill].join(" "), []);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const set = (values: Record<string, string>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [name, value] of Object.entries(values)) {
      if (value) n.set(name, value);
      else n.delete(name);
    }
    return n;
  }, { replace: true });
  /** Narrow the lists to a return's rows of one kind: one click on, the same click off. */
  const pick = (period: string, what: string) => set(of === period && show === what ? { of: "", show: "" }
    : { of: period, show: what, list: DOC_SHOWS.includes(what) ? "documents" : "" });
  const all = data?.bills.filter((b) => inReturn(b.period)) ?? [];
  const allDocuments = data?.documents.filter((d) => inReturn(d.period)) ?? [];
  const billChips: CountChip<BillShow>[] = [
    ...RCM_KINDS.map((k) => ({ key: k as BillShow, label: KIND_LABEL[k], count: all.filter((b) => b.kind === k).length })),
    { key: "late", label: "Booked after filing", count: all.filter((b) => b.late).length, tone: "bad", title: "Booked after its return was filed: its tax is not in that return" },
    { key: "nil", label: "No tax", count: all.filter((b) => b.nil).length, tone: "warn", title: "Ticked reverse charge and carries no tax" },
  ];
  const documentChips: CountChip<DocShow>[] = [
    { key: "no_bill", label: "No bill", count: allDocuments.filter((d) => !d.bill).length, tone: "warn" },
    { key: "not_reverse_charge", label: "Bill not under reverse charge", count: allDocuments.filter((d) => d.bill_reverse_charge === false).length, tone: "warn" },
  ];

  return (
    <div className="space-y-5">
      <PageHead title="Reverse charge" caption="Tax you pay in place of the supplier: in the books, in GSTR-2B and in 3.1(d) as filed, return by return."
        range={!open}
        filters={[
          open && { key: "scope", label: <>Everything up to {periodLabel(data?.to_period ?? range.to)}</>, params: ["scope"], title: "Only the period chosen at the top" },
          !!of && { key: "of", label: <>Return: {periodLabel(of)}</>, params: ["of"], title: "Every return" },
          !!SHOW_LABEL[show] && { key: "show", label: SHOW_LABEL[show], params: ["show"], title: "Every row" },
        ]} />

      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: reverse charge is paid per GSTIN" onPick={shell.setGstin} />}
      {gstin && (
        <>
          <section className="card px-4 py-3 text-sm text-ink-2" aria-label="How reverse charge works">
            <p>
              <span className="font-semibold text-ink">You pay it in cash</span> in 3.1(d) of the GSTR-3B and take its credit in 4(A)(3) of the same return (4(A)(2) for an import of services).{" "}
              <span className="font-semibold text-ink">GSTR-2B shows registered suppliers only:</span> tax on bills of unregistered suppliers and on imports
              of services is in the books alone, so the 3.1(d) the portal fills in never has it. Add it by hand.
            </p>
          </section>

          {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
          {!loaded.error && !data && <Message>Loading…</Message>}
          {data && (
            <div className={`space-y-5 transition-opacity ${loaded.loading ? "opacity-60" : ""}`}>
              {data.checks.length > 0 && (
                <section className="space-y-2" aria-label="Needs you">
                  {data.checks.map((c) => <CheckLine key={c.key} check={c} active={show === c.key && !of} onShow={() => set(show === c.key && !of ? { show: "" } : { show: c.key, of: "", list: DOC_SHOWS.includes(c.key) ? "documents" : "" })} />)}
                </section>
              )}

              {data.total && <Totals total={data.total} />}

              <section className="card overflow-hidden" aria-labelledby="rcm-returns">
                <div className="border-b border-line px-4 py-3">
                  <h2 id="rcm-returns" className="font-semibold tracking-tight">Return by return</h2>
                  <p className="text-xs text-ink-3">Tax, every head added up. A figure narrows the lists below to its rows; — is not known, never nil.</p>
                </div>
                {!data.months.length && <p className="px-4 py-4 text-sm text-ink-3">No return in this period.</p>}
                {data.months.length > 0 && <Returns months={data.months} total={data.total} of={of} show={show} onPick={pick} />}
              </section>

              <section className="space-y-3" aria-label="Bills and documents">
                <Tabs<ListKey> label="Bills or GSTR-2B documents" value={list}
                  onChange={(k) => set({ list: k === "documents" ? "documents" : "", show: "" })}
                  tabs={[
                    { key: "bills", label: "Bills in the books", count: all.length },
                    { key: "documents", label: "GSTR-2B documents", count: allDocuments.length, tone: "warn", title: "What registered suppliers reported under reverse charge" },
                  ]} />
                {list === "bills" && (
                  <>
                    <CountChips<BillShow> label="Narrow the bills" chips={billChips} value={BILL_SHOWS.includes(show) && show !== "short" ? (show as BillShow) : ""}
                      onChange={(k) => set({ show: k })} />
                    <DataTable<RcmBill> rows={bills} columns={billColumns} rowKey={(b) => b.name} search={searchBill} searchPlaceholder="Bill, supplier, GSTIN"
                      csvName={`reverse-charge-bills-${gstin}`} onRowClick={(b) => openBill({ doctype: b.doctype, name: b.name })}
                      resetKey={`${key}|${show}|${of}`} empty="No reverse-charge bill here." minWidth="64rem" />
                  </>
                )}
                {list === "documents" && (
                  <>
                    <CountChips<DocShow> label="Narrow the documents" chips={documentChips} value={DOC_SHOWS.includes(show) ? (show as DocShow) : ""}
                      onChange={(k) => set({ show: k, list: "documents" })} />
                    <DataTable<RcmDocument> rows={documents} columns={documentColumns} rowKey={(d) => d.name} search={searchDocument}
                      searchPlaceholder="Supplier, GSTIN, bill number" csvName={`reverse-charge-gstr2b-${gstin}`} resetKey={`${key}|${show}|${of}`}
                      empty="No reverse-charge document in GSTR-2B here." minWidth="56rem" />
                  </>
                )}
              </section>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function CheckLine({ check, active, onShow }: { check: RcmCheck; active: boolean; onShow: () => void }) {
  const red = check.tone === "red";
  const box = red ? "border-rose-200 bg-rose-50/70 text-rose-950 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-100"
    : "border-amber-200 bg-amber-50/70 text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100";
  return (
    <div className={`flex flex-wrap items-start justify-between gap-x-4 gap-y-2 rounded-xl border px-4 py-3 text-sm ${box}`}>
      <div className="flex min-w-0 flex-1 items-start gap-2">
        <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0">
          <p className="font-semibold">{humanize(check.title)}{check.amount != null && <span className="tabular-nums">: {rupees(check.amount)}</span>}</p>
          <p className="mt-0.5">{humanize(check.detail)}</p>
        </div>
      </div>
      <button type="button" className="btn shrink-0" aria-pressed={active} onClick={onShow}>{active ? "Show all" : SHOW_BUTTON[check.key]}</button>
    </div>
  );
}

const SHOW_BUTTON: Record<RcmCheckKey, string> = { short: "Show the bills", no_bill: "Show the documents", not_reverse_charge: "Show the documents", nil: "Show the bills" };

function Totals({ total }: { total: NonNullable<ReverseCharge["total"]> }) {
  const outside = total.kinds.unregistered.tax + total.kinds.import.tax;
  return (
    <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" aria-label="Totals of the period">
      <Stat label="In the books (3.1(d))" value={rupees(total.books.tax)} note={`${count(total.books.count)} bills · ${rupees(outside)} not in GSTR-2B`} />
      <Stat label="In GSTR-2B" value={rupees(total.gstr2b?.tax)} note={total.gstr2b ? `${count(total.gstr2b.count)} documents${total.no_bill?.count ? ` · ${count(total.no_bill.count)} with no bill` : ""}` : "GSTR-2B not downloaded"}
        tone={total.no_bill?.count ? "text-amber-700 dark:text-amber-400" : ""} />
      <Stat label="Filed in 3.1(d)" value={rupees(total.filed)} note={total.filed == null ? "No return filed and read yet" : total.more ? `${rupees(total.more)} more than the books have` : "Of the returns filed and read"} />
      <Stat label="Short in filed returns" value={rupees(total.short)} note={total.short ? `In the books, not in the returns${total.late?.count ? ` · ${count(total.late.count)} bills booked after filing` : ""}` : total.short == null ? "No return filed and read yet" : "Every filed return has the books' tax"}
        tone={total.short ? "text-rose-700 dark:text-rose-400" : ""} />
    </section>
  );
}

function Stat({ label, value, note, tone = "" }: { label: string; value: string; note: string; tone?: string }) {
  return (
    <div className="card px-4 py-3">
      <p className="caps">{label}</p>
      <p className={`mt-1 text-xl font-semibold tabular-nums tracking-tight ${tone}`}>{value}</p>
      <p className="mt-0.5 text-xs text-ink-3">{note}</p>
    </div>
  );
}

function Returns({ months, total, of, show, onPick }: {
  months: RcmMonth[]; total: ReverseCharge["total"]; of: string; show: string; onPick: (period: string, what: string) => void;
}) {
  /** A figure that narrows the lists: pressed when it is the one narrowing them. */
  const cell = (m: RcmMonth, what: string, value: number | null | undefined, n: number | null | undefined, tone = "") => {
    if (value == null) return <span className="text-ink-3" title="Not known">—</span>;
    if (!n && !value) return <span className="text-ink-3">{rupees(0)}</span>;
    const on = of === m.period && show === what;
    return (
      <button type="button" aria-pressed={on} title={`${count(n ?? 0)} of ${periodLabel(m.period)}: show them`}
        className={`rounded px-1 tabular-nums hover:underline ${on ? "bg-accent text-white" : tone}`} onClick={() => onPick(m.period, what)}>
        {rupees(value)}
      </button>
    );
  };
  const plain = (value: number | null | undefined, tone = "") => (value == null ? <span className="text-ink-3" title="Not known">—</span>
    : <span className={`tabular-nums ${value ? tone : "text-ink-3"}`}>{rupees(value)}</span>);
  const bad = "font-semibold text-rose-700 dark:text-rose-400";
  const warn = "font-semibold text-amber-700 dark:text-amber-400";
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[68rem] text-sm">
        <thead className="bg-sunken/60">
          <tr className="caps text-right">
            <th rowSpan={2} className="px-4 py-2 text-left align-bottom font-semibold">Return</th>
            <th colSpan={4} className="border-b border-line px-3 py-1.5 text-center font-semibold">In the books</th>
            <th colSpan={2} className="border-b border-line px-3 py-1.5 text-center font-semibold">GSTR-2B</th>
            <th colSpan={3} className="border-b border-line px-3 py-1.5 text-center font-semibold">3.1(d) as filed</th>
            <th rowSpan={2} className="px-4 py-2 align-bottom font-semibold" title="Reverse-charge credit the claim register has in the return: 4(A)(2) + 4(A)(3)">Credit claimed</th>
          </tr>
          <tr className="caps text-right">
            <th className="px-3 py-1.5 font-semibold">Registered</th>
            <th className="px-3 py-1.5 font-semibold" title="Unregistered suppliers and imports of services: never in GSTR-2B">Unregistered</th>
            <th className="px-3 py-1.5 font-semibold">Total</th>
            <th className="px-3 py-1.5 font-semibold" title="Bills booked after the return was filed: their tax is not in it">Booked late</th>
            <th className="px-3 py-1.5 font-semibold">Documents</th>
            <th className="px-3 py-1.5 font-semibold">No bill</th>
            <th className="px-3 py-1.5 font-semibold">Filed</th>
            <th className="px-3 py-1.5 font-semibold" title="In the books, not in the return">Short</th>
            <th className="px-3 py-1.5 font-semibold" title="In the return, not in the books">More</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {months.map((m) => (
            <tr key={m.period} className={of === m.period ? "bg-accent/5" : ""}>
              <td className="whitespace-nowrap px-4 py-2">
                <button type="button" className="font-medium hover:text-accent hover:underline" onClick={() => onPick(m.period, "")}>{periodLabel(m.period)}</button>
                <span className="ml-2 text-xs text-ink-3">{m.filed_on ? `filed ${date(m.filed_on)}` : "not filed"}</span>
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{cell(m, "registered", m.kinds.registered.tax, m.kinds.registered.count)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{cell(m, m.kinds.import.count && !m.kinds.unregistered.count ? "import" : "unregistered", m.kinds.unregistered.tax + m.kinds.import.tax, m.kinds.unregistered.count + m.kinds.import.count)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right font-medium">{cell(m, "", m.books.tax, m.books.count)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{cell(m, "late", m.late.tax, m.late.count, bad)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{plain(m.gstr2b?.tax)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{cell(m, "no_bill", m.no_bill?.tax, m.no_bill?.count, warn)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{plain(m.filed?.tax)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{plain(m.short, bad)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">{plain(m.more, warn)}</td>
              <td className="whitespace-nowrap px-4 py-2 text-right">{plain(m.credit)}</td>
            </tr>
          ))}
        </tbody>
        {total && months.length > 1 && (
          <tfoot className="border-t-2 border-line bg-sunken/40 font-semibold">
            <tr>
              <td className="px-4 py-2">Total</td>
              <td className="px-3 py-2 text-right">{plain(total.kinds.registered.tax)}</td>
              <td className="px-3 py-2 text-right">{plain(total.kinds.unregistered.tax + total.kinds.import.tax)}</td>
              <td className="px-3 py-2 text-right">{plain(total.books.tax)}</td>
              <td className="px-3 py-2 text-right">{plain(total.late?.tax, bad)}</td>
              <td className="px-3 py-2 text-right">{plain(total.gstr2b?.tax)}</td>
              <td className="px-3 py-2 text-right">{plain(total.no_bill?.tax, warn)}</td>
              <td className="px-3 py-2 text-right">{plain(total.filed)}</td>
              <td className="px-3 py-2 text-right">{plain(total.short, bad)}</td>
              <td className="px-3 py-2 text-right">{plain(total.more, warn)}</td>
              <td className="px-4 py-2 text-right">{plain(total.credit)}</td>
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

function billColumnsFor(open: GstShell["openBill"]): Column<RcmBill>[] {
  return [
    { key: "name", label: "Bill", value: (b) => b.name, filter: "text",
      render: (b) => <button type="button" className="font-medium text-accent hover:underline" onClick={(e) => { e.stopPropagation(); open({ doctype: b.doctype, name: b.name }); }}>{b.name}</button> },
    { key: "bill_no", label: "Supplier's no.", value: (b) => b.bill_no ?? "", filter: "text" },
    { key: "posting_date", label: "Posted", value: (b) => b.posting_date, render: (b) => <span className="whitespace-nowrap">{date(b.posting_date)}</span>, filter: false },
    { key: "period", label: "Return", value: (b) => periodLabel(b.period) },
    { key: "supplier", label: "Supplier", value: (b) => b.supplier_name ?? "", filter: "text",
      render: (b) => <span><span className="block max-w-[16rem] truncate" title={b.supplier_name ?? ""}>{b.supplier_name ?? "—"}</span>{b.supplier_gstin && <span className="block text-xs text-ink-3">{b.supplier_gstin}</span>}</span> },
    { key: "kind", label: "Supplier is", value: (b) => KIND_LABEL[b.kind], render: (b) => <Badge tone={KIND_TONE[b.kind]}>{KIND_LABEL[b.kind]}</Badge> },
    { key: "taxable", label: "Taxable", value: (b) => b.taxable, amount: true, render: (b) => <Amount value={b.taxable} /> },
    { key: "igst", label: "IGST", value: (b) => b.igst, amount: true, render: (b) => <Amount value={b.igst} /> },
    { key: "cgst", label: "CGST", value: (b) => b.cgst, amount: true, render: (b) => <Amount value={b.cgst} /> },
    { key: "sgst", label: "SGST", value: (b) => b.sgst, amount: true, render: (b) => <Amount value={b.sgst} /> },
    { key: "tax", label: "Tax to pay", value: (b) => b.tax, amount: true, render: (b) => <span className="font-medium"><Amount value={b.tax} /></span> },
    { key: "status", label: "Credit", value: (b) => (b.claimed_in ? `Claimed ${periodLabel(b.claimed_in)}` : b.status ?? ""),
      render: (b) => (b.claimed_in ? <Badge tone="good">Claimed {periodLabel(b.claimed_in)}</Badge> : <Badge tone="muted">{b.status ?? "—"}</Badge>) },
    { key: "flags", label: "Check", value: (b) => [b.late && "Booked after filing", b.nil && "No tax", b.kind === "registered" && !b.document && "No supplier document"].filter(Boolean).join(", "),
      render: (b) => (
        <span className="flex flex-wrap gap-1">
          {b.late && <Badge tone="bad" title="Booked after its return was filed: its tax is not in that return">Booked after filing</Badge>}
          {b.nil && <Badge tone="warn" title="Ticked reverse charge and carries no tax">No tax</Badge>}
          {b.kind === "registered" && !b.document && <Badge tone="muted" title="No supplier document is linked: the supplier has not reported it, or it is not matched">No supplier document</Badge>}
        </span>
      ) },
  ];
}

function documentColumnsFor(open: GstShell["openBill"]): Column<RcmDocument>[] {
  return [
    { key: "supplier", label: "Supplier", value: (d) => d.supplier_name ?? "", filter: "text",
      render: (d) => <span><span className="block max-w-[18rem] truncate" title={d.supplier_name ?? ""}>{d.supplier_name ?? "—"}</span><span className="block text-xs text-ink-3">{d.supplier_gstin}</span></span> },
    { key: "bill_no", label: "Supplier's no.", value: (d) => d.bill_no ?? "", filter: "text",
      render: (d) => <a className="text-accent hover:underline" href={deskUrl("GST Inward Supply", d.name)} target="_blank" rel="noreferrer">{d.bill_no ?? d.name}</a> },
    { key: "bill_date", label: "Dated", value: (d) => d.bill_date ?? "", render: (d) => <span className="whitespace-nowrap">{date(d.bill_date)}</span>, filter: false },
    { key: "period", label: "GSTR-2B of", value: (d) => periodLabel(d.period) },
    { key: "taxable", label: "Taxable", value: (d) => d.taxable, amount: true, render: (d) => <Amount value={d.taxable} /> },
    { key: "igst", label: "IGST", value: (d) => d.igst, amount: true, render: (d) => <Amount value={d.igst} /> },
    { key: "cgst", label: "CGST", value: (d) => d.cgst, amount: true, render: (d) => <Amount value={d.cgst} /> },
    { key: "sgst", label: "SGST", value: (d) => d.sgst, amount: true, render: (d) => <Amount value={d.sgst} /> },
    { key: "tax", label: "Tax to pay", value: (d) => d.tax, amount: true, render: (d) => <span className="font-medium"><Amount value={d.tax} /></span> },
    { key: "bill", label: "Bill in the books", value: (d) => d.bill ?? "No bill",
      render: (d) => (d.bill
        ? <span className="flex flex-wrap items-center gap-1"><button type="button" className="font-medium text-accent hover:underline" onClick={() => open({ doctype: "Purchase Invoice", name: d.bill! })}>{d.bill}</button>
          {d.bill_reverse_charge === false && <Badge tone="warn" title="The bill is booked without reverse charge: the books charge no reverse-charge tax on it">Not under reverse charge</Badge>}</span>
        : <Badge tone="warn" title="No bill is linked: book it under reverse charge, or link the bill it belongs to">No bill</Badge>) },
  ];
}
