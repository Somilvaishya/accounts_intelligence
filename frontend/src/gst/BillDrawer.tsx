// The bill drawer: a bill's register state, the steps of its chain with why each passes or fails, the supplier's
// document, the history of its register, and the actions allowed for it.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import { ago, date } from "../format";
import { HEADS, getBill, type BillDetail, type Heads, type Row } from "./api";
import { ClaimDialog, DeferDialog, UnclaimDialog } from "./actions";
import {
  HEAD_LABEL, STEP_LABEL, amount, deskUrl, humanize, imsTone, isBill, periodLabel, rupees, taxOf,
} from "./format";
import { useGstLoad } from "./fresh";
import type { BillRef, GstShell } from "./GstLayout";
import { Help } from "./hints";
import { Badge, useFocusTrap } from "./ui";

type Open = "claim" | "unclaim" | "defer" | null;

export default function BillDrawer({ bill, shell, onClose }: { bill: BillRef; shell: GstShell; onClose: () => void }) {
  const portalOnly = !isBill(bill.doctype);
  const loaded = useGstLoad(
    () => (portalOnly ? Promise.resolve(null) : getBill(bill.doctype, bill.name)),
    `${bill.doctype}|${bill.name}|${shell.version}`,
    { track: false },
  );
  const [open, setOpen] = useState<Open>(null);
  const panel = useRef<HTMLElement>(null);
  useFocusTrap(panel);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !open && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const data = loaded.data;
  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label={`${bill.doctype} ${bill.name}`}>
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-[2px]" onClick={onClose} />
      <aside ref={panel} tabIndex={-1} className="absolute inset-y-0 right-0 flex w-full max-w-xl flex-col border-l border-line bg-surface shadow-pop outline-none">
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            <div className="caps">{bill.doctype}</div>
            <a href={deskUrl(bill.doctype, bill.name)} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 truncate text-lg font-semibold tracking-tight hover:text-accent">
              {bill.name}<Icon name="external" className="h-3.5 w-3.5 text-ink-3" />
            </a>
          </div>
          <button className="rounded-md p-1 text-ink-3 hover:bg-sunken hover:text-ink" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4 text-sm">
          {portalOnly && bill.row && <PortalOnly row={bill.row} ims={imsLink(shell, bill.row.gstin, bill.row.name)} onLeave={onClose} />}
          {!portalOnly && loaded.error && <p className="text-rose-700 dark:text-rose-400">{loaded.error}</p>}
          {!portalOnly && !data && !loaded.error && <p className="text-ink-3">Loading…</p>}
          {data && <Detail data={data} row={bill.row} ims={imsLink(shell, data.gstin, data.document?.name ?? data.bill_no ?? data.name)} onLeave={onClose} />}
        </div>

        {data && shell.boot?.can_act && (
          <Actions data={data} row={bill.row} onOpen={setOpen} />
        )}
      </aside>

      {data && open === "claim" && claimPeriod(data, bill.row) && (
        <ClaimDialog shell={shell} bill={data} period={claimPeriod(data, bill.row)!} onClose={() => setOpen(null)} />
      )}
      {data && open === "unclaim" && <UnclaimDialog shell={shell} bill={data} period={data.claimed_in} onClose={() => setOpen(null)} />}
      {data && open === "defer" && <DeferDialog shell={shell} bill={data} onClose={() => setOpen(null)} />}
    </div>
  );
}

/** The supplier's document on the IMS & matching page: its GSTIN, every view, found by `search`. */
function imsLink(shell: GstShell, gstin: string, search: string) {
  return shell.link("/gst/ims", { gstin, view: "all", q: search, period: undefined });
}

function ImsLink({ to, onLeave }: { to: string; onLeave: () => void }) {
  return (
    <Link to={to} onClick={onLeave} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
      In IMS & matching <Icon name="arrowRight" className="h-3 w-3" />
    </Link>
  );
}

/** The period an unclaimed bill can be claimed in now: the one its table row is ready for, else its own target
 * period when nothing refuses it. */
function claimPeriod(data: BillDetail, row?: Row) {
  if (data.status !== "Unclaimed") return null;
  if (row?.ready_for) return row.ready_for;
  return data.refusal ? null : data.target_period;
}

function Actions({ data, row, onOpen }: { data: BillDetail; row?: Row; onOpen: (open: Open) => void }) {
  const period = claimPeriod(data, row);
  if (data.status !== "Unclaimed" && data.status !== "Claimed") return null;
  return (
    <div className="border-t border-line px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        {data.status === "Unclaimed" && (
          <>
            <button className="btn-primary disabled:cursor-not-allowed disabled:opacity-50" disabled={!period} onClick={() => onOpen("claim")}>
              <Icon name="check" /> {period ? `Claim in ${periodLabel(period)}` : "Claim"}
            </button>
            <button className="btn" onClick={() => onOpen("defer")}>{data.defer_reason ? "Change defer reason" : "Defer"}</button>
          </>
        )}
        {data.status === "Claimed" && <button className="btn" onClick={() => onOpen("unclaim")}>Unclaim</button>}
      </div>
      {data.status === "Unclaimed" && !period && (
        <p className="mt-1.5 text-xs text-ink-3">Not ready to claim: do what the failing step says first.</p>
      )}
    </div>
  );
}

function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="caps">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Fields({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-x-3 gap-y-1.5">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-ink-3">{label}</dt>
          <dd className="min-w-0 break-words">{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

function HeadTable({ rows }: { rows: [string, Heads, string?][] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-line">
      <table className="w-full min-w-[420px] text-xs">
        <thead className="bg-sunken/60">
          <tr className="caps">
            <th className="px-3 py-2 text-left font-semibold" />
            {HEADS.map((h) => <th key={h} className="px-3 py-2 text-right font-semibold">{HEAD_LABEL[h]}</th>)}
            <th className="px-3 py-2 text-right font-semibold">Total</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map(([label, heads, tone]) => (
            <tr key={label} className={tone}>
              <td className="px-3 py-1.5 text-ink-2">{label}</td>
              {HEADS.map((h) => <td key={h} className="px-3 py-1.5 text-right tabular-nums">{amount(heads[h])}</td>)}
              <td className="px-3 py-1.5 text-right font-semibold tabular-nums">{amount(taxOf(heads))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function statusTone(status: string) {
  return status === "Claimed" ? "good" : status === "Unclaimed" ? "warn" : "muted";
}

function Detail({ data, row, ims, onLeave }: { data: BillDetail; row?: Row; ims: string; onLeave: () => void }) {
  const doc = data.document;
  // As R9 compares: GSTR-2B (credit notes negative) against the bill's whole tax, ₹1 or more on any head.
  const portal = data.document_amounts;
  const differs = !!portal && HEADS.some((h) => Math.abs((portal[h] ?? 0) - (data.tax?.[h] ?? 0)) >= 1);
  const ready = row?.ready_for;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={statusTone(data.status)}>{data.status || "No register status"}</Badge>
        {data.claimed_in && <Badge tone="good">in GSTR-3B {periodLabel(data.claimed_in)}</Badge>}
        {ready && <Badge tone="good">Ready for 3B {periodLabel(ready)}</Badge>}
        {data.is_return ? <Badge tone="muted">Debit note</Badge> : null}
        {!data.controlled && <Badge tone="muted" title="GST control does not cover this bill">Not controlled</Badge>}
      </div>

      <Section title="Bill">
        <Fields rows={[
          ["Supplier", <>{data.supplier_name ?? data.supplier ?? "—"}{data.supplier_gstin && <span className="block text-xs tabular-nums text-ink-3">{data.supplier_gstin}</span>}</>],
          ["Bill no / date", <>{data.bill_no ?? "—"} · {date(data.bill_date)}</>],
          ["Posting date", date(data.posting_date)],
          ["Our GSTIN", <span className="tabular-nums">{data.gstin}</span>],
          ["Class", <>{data.cls ? <Help term={data.cls} /> : "—"}{data.row_3b && <span className="text-ink-3"> · <Help term={`4A ${data.row_3b}`}>Table 4 row {data.row_3b}</Help></span>}</>],
        ]} />
      </Section>

      <Section title="ITC">
        <HeadTable rows={[
          ["Bill's tax", data.tax ?? data],
          ...(portal ? [["In GSTR-2B", portal, differs ? "text-amber-700 dark:text-amber-400" : undefined] as [string, Heads, string?]] : []),
          ["Eligible ITC", data],
        ]} />
        {differs && (
          <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
            GSTR-2B differs from the bill's tax by ₹1 or more on a head{data.status === "Claimed" ? " (red R9)" : ""}.
          </p>
        )}
        <p className="mt-1 text-xs text-ink-3">Eligible ITC leaves out ineligible items (17(5) and others); GSTR-2B shows the supplier's whole tax.</p>
      </Section>

      <Section title="Register">
        <Fields rows={[
          ["Status", data.status || "—"],
          ["Claimed in", data.claimed_in ? <>{periodLabel(data.claimed_in)}{data.source && <span className="text-ink-3"> · {data.source}</span>}</> : "—"],
          ["Defer reason", data.defer_reason ? <>{data.defer_reason}{data.defer_note && <span className="block text-xs text-ink-3">{data.defer_note}</span>}</> : "—"],
          ["ITC Claim Period", <span title="The ITC Claim Period field on the bill (India Compliance's), kept the same as the register">{periodLabel(data.ic_period)}</span>],
          ["Target period", periodLabel(data.target_period)],
        ]} />
      </Section>

      <Section title={`Steps for GSTR-3B ${periodLabel(data.target_period)}`}>
        {data.steps.length ? (
          <ol className="space-y-2">
            {data.steps.map((s) => (
              <li key={s.step} className="flex gap-2.5">
                <Icon name={s.ok ? "check" : "fail"} className={`mt-0.5 h-4 w-4 shrink-0 ${s.ok ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`} />
                <div className="min-w-0">
                  <div className="font-medium">{s.step}. {STEP_LABEL[s.step] ?? `Step ${s.step}`}</div>
                  <div className="text-xs text-ink-2">{humanize(s.why)}</div>
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-xs text-ink-3">The IMS steps apply to RD – B2B bills only. {data.cls ? `This bill is ${data.cls}.` : ""}</p>
        )}
        {data.refusal && (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300">
            <span className="font-semibold">Cannot be claimed in {periodLabel(data.target_period)}: </span>{humanize(data.refusal)}
          </div>
        )}
      </Section>

      <Section title="Supplier's document" aside={<ImsLink to={ims} onLeave={onLeave} />}>
        {doc ? (
          <Fields rows={[
            ["Document", <a href={deskUrl("GST Inward Supply", doc.name)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-accent">
              {doc.bill_no ?? doc.name}<Icon name="external" className="h-3 w-3 text-ink-3" />
            </a>],
            ["Type / date", <>{doc.classification ?? "—"} · {date(doc.bill_date)}</>],
            ["IMS action here", <Badge tone={imsTone(doc.ims_action)}>{doc.ims_action || (doc.is_downloaded_from_ims ? "No Action" : "Not in IMS")}</Badge>],
            ["On the portal", <Badge tone={imsTone(doc.previous_ims_action)}>{doc.previous_ims_action || "No Action"}</Badge>],
            ["In GSTR-2B", doc.is_downloaded_from_2b && doc.return_period_2b ? periodLabel(doc.return_period_2b) : "Not in a downloaded GSTR-2B"],
            ["ITC available", doc.itc_availability || "—"],
          ]} />
        ) : (
          <p className="text-xs text-ink-3">No supplier document is linked to this bill.</p>
        )}
      </Section>

      <Section title="History">
        {data.log.length ? (
          <ul className="space-y-2">
            {data.log.map((l, i) => (
              <li key={i} className="rounded-lg bg-sunken/60 px-3 py-2 text-xs">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-medium">
                    {l.action}{l.period ? ` · ${periodLabel(l.period)}` : ""} · <span className={l.result === "Done" ? "" : "text-rose-700 dark:text-rose-400"}>{l.result}</span>
                  </span>
                  <span className="text-ink-3" title={l.creation}>{l.user} · {ago(l.creation)}</span>
                </div>
                {l.message && <p className="mt-0.5 line-clamp-3 break-words text-ink-2" title={l.message}>{humanize(l.message)}</p>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-ink-3">No register changes logged.</p>
        )}
      </Section>
    </>
  );
}

function PortalOnly({ row, ims, onLeave }: { row: Row; ims: string; onLeave: () => void }) {
  return (
    <>
      <div className="flex flex-wrap gap-2">
        <Badge tone="warn">Portal only: no bill in the books</Badge>
      </div>
      <Section title="Supplier's document" aside={<ImsLink to={ims} onLeave={onLeave} />}>
        <Fields rows={[
          ["Bill no / date", <>{row.bill_no ?? "—"} · {date(row.bill_date)}</>],
          ["Supplier GSTIN", <span className="tabular-nums">{row.supplier_gstin ?? "—"}</span>],
          ["Our GSTIN", <span className="tabular-nums">{row.gstin}</span>],
          ["Type", row.cls ?? "—"],
          ["IMS action here", <Badge tone={imsTone(row.ims_action)}>{row.ims_action || "Not in IMS"}</Badge>],
          ["On the portal", <Badge tone={imsTone(row.portal_action)}>{row.portal_action || "No Action"}</Badge>],
          ["In GSTR-2B", row.period_2b ? periodLabel(row.period_2b) : "Not in a downloaded GSTR-2B"],
          ["ITC available", row.itc_availability || "—"],
          ["Total tax", rupees(taxOf(row))],
        ]} />
      </Section>
      <Section title="ITC">
        <HeadTable rows={[["Supplier's document", row]]} />
      </Section>
      <p className="text-xs text-ink-3">Book the bill, then link it to this document in IMS & matching; or decide the document there.</p>
    </>
  );
}
