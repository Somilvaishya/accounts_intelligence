// Invoices & HSN: the sales documents a check finds wrong, one tab per check (e-invoice, e-way bill, HSN), with
// what is wrong and what to do. Red is wrong now; amber is still within its time (such as the 30 days for an IRN).
import { useCallback, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import { SALES_CODES, getSalesChecks, reopenReview, type SalesCode, type SalesIssue } from "../../gst/api";
import { ConfirmDialog, ExplainDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { useGstLoad } from "../../gst/fresh";
import { RULES, amount, deskUrl, humanize, ownPage, periodLabel, taxOf } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, FilterChip, GstinPicker, PageHead, Tabs, usePeriodFilter, periodChip } from "../../gst/ui";

const TAB_LABEL: Record<SalesCode, string> = {
  E1: "E-invoice missing",
  E2: "E-invoice failed / cancellation pending",
  E3: "Cancelled with live IRN",
  E4: "E-way bill missing",
  E5: "Cancelled with live e-way bill",
  H1: "HSN missing / short",
  H2: "HSN not in master",
  H3: "HSN summary differs",
};

const CAPTION: Record<SalesCode, string> = {
  E1: "Invoices that need an e-invoice and have no IRN. Amber within 30 days of the invoice date; red after, when the portal no longer takes it. Generate the IRN from the invoice.",
  E2: "E-invoices the portal failed, or whose cancellation is still pending. Retry from the invoice, or finish the cancellation.",
  E3: "Invoices cancelled in the books whose e-invoice is still live on the portal. Cancel the IRN on the portal (possible within 24 hours of generating it); after that, issue a credit note instead.",
  E4: "Invoices that need an e-way bill and have none. Generate it from the invoice before the goods move.",
  E5: "Invoices cancelled in the books whose e-way bill is still live. Cancel the e-way bill on the portal.",
  H1: "Invoice lines with no HSN or SAC code, or one shorter than your turnover requires. Fix the item's HSN code.",
  H2: "HSN or SAC codes used on invoices that are not in the HSN master: likely mistyped. Correct the item.",
  H3: "The HSN summary in the filed GSTR-1 differs from the books. Amend it in the next GSTR-1.",
};

export default function Sales() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const asked = (params.get("tab") ?? params.get("code") ?? params.get("rule") ?? "").toUpperCase();
  // Opened from a month close step: the documents of that GSTR-3B period only, tab counts too.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getSalesChecks(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  // Explained documents are hidden unless asked for: what is left is what Month close counts.
  const withExplained = params.get("explained") === "1";
  const inPeriod = useMemo(() => (loaded.data?.rows ?? []).filter((r) => only.has(r.period)), [loaded.data, only.has]);
  const explained = inPeriod.filter((r) => r.explained).length;
  const all = useMemo(() => (withExplained ? inPeriod : inPeriod.filter((r) => !r.explained)), [inPeriod, withExplained]);
  const counts = useMemo(() => {
    if (!loaded.data) return undefined;
    const found: Partial<Record<SalesCode, number>> = {};
    for (const r of all) found[r.code as SalesCode] = (found[r.code as SalesCode] ?? 0) + 1;
    return found;
  }, [loaded.data, all]);
  // The tab asked for; else the first with something in it.
  const tab: SalesCode = (SALES_CODES as readonly string[]).includes(asked) ? (asked as SalesCode)
    : SALES_CODES.find((c) => (counts?.[c] ?? 0) > 0) ?? "E1";
  const rows = useMemo(() => all.filter((r) => r.code === tab), [all, tab]);
  const columns = useMemo(() => salesColumns(shell), [shell]);
  const search = useCallback((r: SalesIssue) => [r.reference_name, r.customer_name, r.customer, humanize(r.message), r.gstin].join(" "), []);
  const [dialog, setDialog] = useState<{ kind: "explain" | "reopen"; item: SalesIssue } | null>(null);

  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const set = (values: Record<string, string>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [key, value] of Object.entries(values)) {
      if (value) n.set(key, value);
      else n.delete(key);
    }
    return n;
  }, { replace: true });
  const red = (c: SalesCode) => all.some((r) => r.code === c && r.severity === "red" && !r.explained);

  return (
    <div className="space-y-5">
      <PageHead title="Invoices & HSN" caption="Sales documents that a check finds wrong: e-invoice, e-way bill and HSN, with what to do about each."
        range filters={[periodChip(only)]} shown={loaded.data && only.active ? [inPeriod.length, loaded.data.rows.length] : null}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
        {explained > 0 && (
          <FilterChip onClear={() => set({ explained: withExplained ? "" : "1" })} action={withExplained ? "hide" : "show"}
            title={withExplained ? "Hide the explained documents" : "Show the explained documents too"}>
            Explained: {explained}
          </FilterChip>
        )}
      </PageHead>

      <Tabs label="Checks" wrap value={tab} onChange={(t) => set({ tab: t, rule: "", code: "" })}
        tabs={SALES_CODES.map((c) => ({ key: c, label: TAB_LABEL[c], count: counts ? counts[c] ?? 0 : undefined, tone: red(c) ? "bad" : "warn", title: RULES[c] }))} />
      <p className="-mt-2 text-sm text-ink-2">{CAPTION[tab]}</p>

      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !loaded.data && <Message>Loading…</Message>}
      {loaded.data && (
        <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel" aria-label={TAB_LABEL[tab]}>
          <DataTable searchParam="q" rows={rows} columns={columns} rowKey={(r) => `${r.code}|${r.reference_doctype}|${r.reference_name}|${r.period}`} search={search}
            searchPlaceholder="Invoice, customer, message" csvName={`gst-sales-${tab}${gstin ? `-${gstin}` : ""}${only.period ? `-${only.period}` : ""}.csv`} resetKey={`${tab}|${only.label}|${withExplained}`}
            toolbar={<IssuesLink shell={shell} gstin={gstin} />} empty={`Nothing here: no ${TAB_LABEL[tab].toLowerCase()}${only.period ? ` in ${only.label}` : ""}.`} minWidth="1050px"
            actions={boot.can_explain ? (r) => (r.explained && r.review
              ? <button className="btn h-7 px-2 text-xs" onClick={() => setDialog({ kind: "reopen", item: r })}>Reopen</button>
              : !r.explained && <button className="btn h-7 px-2 text-xs" onClick={() => setDialog({ kind: "explain", item: r })}>Explain</button>) : undefined} />
        </section>
      )}

      {dialog?.kind === "explain" && <ExplainDialog shell={shell} item={dialog.item} onClose={() => setDialog(null)} />}
      {dialog?.kind === "reopen" && (
        <ConfirmDialog title={`Reopen ${dialog.item.code} · ${dialog.item.reference_name ?? dialog.item.period ?? dialog.item.gstin}`} confirm="Reopen" danger onClose={() => setDialog(null)}
          run={async () => {
            await reopenReview(dialog.item.review!);
            shell.notify({ tone: "good", text: `${dialog.item.code} on ${dialog.item.reference_name ?? dialog.item.period ?? dialog.item.gstin} is reopened: it counts again.` });
            shell.refresh();
          }}>
          <p>Take the explanation back? The issue counts again.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

function IssuesLink({ shell, gstin }: { shell: GstShell; gstin: string }) {
  return (
    <Link className="text-xs text-ink-3 hover:text-accent" to={shell.link("/gst/issues", { area: "sales", gstin: gstin || undefined })}>
      All sales issues →
    </Link>
  );
}

function salesColumns(shell: GstShell): Column<SalesIssue>[] {
  return [
    {
      key: "severity", label: "", value: (r) => (r.explained ? "explained" : r.severity), csv: (r) => (r.explained ? "explained" : r.severity),
      render: (r) => r.explained ? <Badge tone="explained">Explained</Badge>
        : <Badge tone={r.severity === "red" ? "bad" : "warn"}>{r.severity === "red" ? "Red" : "Amber"}</Badge>,
    },
    {
      key: "doc", label: "Document", value: (r) => r.reference_name, className: "whitespace-nowrap",
      render: (r) => (
        <>
          {(() => {
            const own = ownPage(r.reference_doctype, r.reference_name);
            return own ? (
              <Link className="font-medium text-accent hover:underline" to={shell.link(own.path, own.params)}>{own.label} →</Link>
            ) : (
              <>
                <a className="inline-flex items-center gap-1 font-medium text-accent hover:underline" href={deskUrl(r.reference_doctype, r.reference_name)} target="_blank" rel="noreferrer">
                  {r.reference_name}<Icon name="external" className="h-3 w-3" />
                </a>
                {r.reference_doctype !== "Sales Invoice" && <div className="text-xs text-ink-3">{r.reference_doctype}</div>}
              </>
            );
          })()}
        </>
      ),
    },
    { key: "date", label: "Date", value: (r) => r.posting_date ?? "", render: (r) => <span className="whitespace-nowrap">{r.posting_date ? date(r.posting_date) : periodLabel(r.period)}</span> },
    {
      key: "customer", label: "Customer", value: (r) => r.customer_name ?? r.customer ?? "",
      render: (r) => <div className="max-w-[12rem] truncate" title={r.customer_name ?? r.customer ?? ""}>{r.customer_name ?? r.customer ?? "—"}</div>,
    },
    {
      key: "tax", label: "Tax", amount: true, value: (r) => taxOf(r.amounts),
      render: (r) => (
        <>
          <Amount value={taxOf(r.amounts)} />
          {r.grand_total != null && <div className="text-[11px] text-ink-3">invoice {amount(r.grand_total)}</div>}
        </>
      ),
    },
    { key: "grand_total", label: "Invoice total", value: (r) => r.grand_total ?? "", hidden: true },
    {
      key: "message", label: "What is wrong · what to do", value: (r) => `${humanize(r.message)} ${humanize(r.action)}`, className: "min-w-[18rem]",
      csv: (r) => humanize(r.message),
      render: (r) => (
        <div className="max-w-xl">
          <p>{humanize(r.message)}</p>
          <p className="mt-0.5 text-xs text-ink-2"><span className="font-medium">Do:</span> {humanize(r.action)}</p>
        </div>
      ),
    },
    { key: "action", label: "Action", value: (r) => humanize(r.action), hidden: true },
    { key: "gstin", label: "GSTIN", value: (r) => r.gstin, hidden: true },
    { key: "period", label: "Period", value: (r) => r.period, csv: (r) => (r.period ? periodLabel(r.period) : ""), hidden: true },
  ];
}
