// ISD: input service distributor credit. As a distributor, the credit received each period must be distributed the
// same period. As a recipient, credit an ISD put in GSTR-2B needs its ISD invoice booked.
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Message } from "../../Layout";
import { HEADS, getIsd, type DrillRef, type Heads } from "../../gst/api";
import { Figure, drillOf } from "../../gst/Breakup";
import { bootGate, readyBoot, whenBoot } from "../../gst/actions";
import { useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, addHeads, amount, byPeriod, humanize, periodLabel, taxOf, zeroHeads } from "../../gst/format";
import { useGst } from "../../gst/GstLayout";
import { GstinPicker, PageHead, usePeriodFilter, periodChip } from "../../gst/ui";

export default function Isd() {
  const shell = useGst();
  const { gstin } = shell;
  const boot = readyBoot(shell);
  // Opened from a month close step: that GSTR-3B period's months only.
  const only = usePeriodFilter();
  const loaded = useGstLoad(() => whenBoot(shell, () => getIsd(gstin || undefined)), `${gstin}|${shell.version}|${!!boot}`);
  const gate = bootGate(shell);
  if (gate || !boot) return <>{gate}</>;
  const d = loaded.data;
  const state = (g: string) => boot.gstins.find((x) => x.gstin === g)?.state ?? g;
  const none = !!d && !d.distributor.length && !d.recipient.length;
  const distributor = (d?.distributor ?? []).filter((r) => only.has(r.period));
  const recipient = (d?.recipient ?? []).filter((r) => only.has(r.period));
  const inPeriod = only.period ? ` in ${only.label}` : only.active ? " in the period chosen" : "";

  return (
    <div className="space-y-5">
      <PageHead title="ISD" caption="Input service distributor credit: distributed in the period it is received, and booked where an ISD gives it."
        range filters={[periodChip(only)]}
        shown={d && only.active ? [distributor.length + recipient.length, d.distributor.length + d.recipient.length] : null}>
        <GstinPicker boot={boot} value={gstin} onChange={shell.setGstin} />
      </PageHead>
      {loaded.error && <Message tone="error">{humanize(loaded.error)}</Message>}
      {!loaded.error && !d && <Message>Loading…</Message>}
      {none && <Message>Not applicable: the company neither distributes ISD credit nor received any from an input service distributor.</Message>}
      {d && !none && (
        <>
          <Section title="As distributor" caption="Credit received on the ISD GSTIN against credit distributed to the units, each period. What is received must go out the same period.">
            {distributor.length ? (
              <Table head={["GSTIN", "Period", "Received", "Distributed", "Received − distributed"]}>
                {[...distributor].sort((a, b) => byPeriod(b.period, a.period)).map((r) => (
                  <tr key={`${r.gstin}|${r.period}`}>
                    <td className="px-4 py-2"><div>{state(r.gstin)}</div><div className="text-xs tabular-nums text-ink-3">{r.gstin}</div></td>
                    <td className="whitespace-nowrap px-3 py-2">{periodLabel(r.period)}</td>
                    <HeadsCell h={r.received} drill={drillOf(r.drill, "received")} label={`ISD received ${periodLabel(r.period)}`} />
                    <HeadsCell h={r.distributed} drill={drillOf(r.drill, "distributed")} label={`ISD distributed ${periodLabel(r.period)}`} />
                    <HeadsCell h={r.difference} strong />
                  </tr>
                ))}
              </Table>
            ) : <p className="px-4 py-4 text-sm text-ink-3">{d.distributor.length ? `No ISD credit received or distributed${inPeriod}.` : "No ISD GSTIN of the company distributes credit."}</p>}
          </Section>
          <Section title="As recipient" caption="Credit an ISD put in GSTR-2B against ISD Recipient Invoices booked. A document with no invoice is listed so it can be booked.">
            {recipient.length ? (
              <Table head={["GSTIN", "Period", "In GSTR-2B", "Booked", "In 2B − booked", "Documents with no invoice"]}>
                {[...recipient].sort((a, b) => byPeriod(b.period, a.period)).map((r) => (
                  <tr key={`${r.gstin}|${r.period}`} className="align-top">
                    <td className="px-4 py-2"><div>{state(r.gstin)}</div><div className="text-xs tabular-nums text-ink-3">{r.gstin}</div></td>
                    <td className="whitespace-nowrap px-3 py-2">{periodLabel(r.period)}</td>
                    <HeadsCell h={r.in_2b} drill={drillOf(r.drill, "in_2b")} label={`ISD credit in GSTR-2B ${periodLabel(r.period)}`} />
                    <HeadsCell h={r.booked} drill={drillOf(r.drill, "booked")} label={`ISD invoices booked ${periodLabel(r.period)}`} />
                    <HeadsCell h={addHeads(addHeads(zeroHeads(), r.in_2b), r.booked, -1)} strong />
                    <td className="px-3 py-2 text-xs">
                      {r.missing.length ? (
                        <div className="flex max-w-xs flex-wrap gap-1">
                          {r.missing.slice(0, 8).map((n) => (
                            <Link key={n} className="rounded bg-sunken px-1.5 py-0.5 text-accent hover:underline" to={shell.link("/gst/ims", { gstin: r.gstin, view: "all", q: n })}>{n}</Link>
                          ))}
                          {r.missing.length > 8 && <span className="text-ink-3">and {r.missing.length - 8} more</span>}
                        </div>
                      ) : <span className="text-ink-3">none</span>}
                    </td>
                  </tr>
                ))}
              </Table>
            ) : <p className="px-4 py-4 text-sm text-ink-3">No ISD credit received in GSTR-2B{d.recipient.length ? inPeriod : ""}.</p>}
          </Section>
        </>
      )}
    </div>
  );
}

function Section({ title, caption, children }: { title: string; caption: string; children: ReactNode }) {
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold tracking-tight">{title}</h2>
        <p className="text-xs text-ink-3">{caption}</p>
      </div>
      {children}
    </section>
  );
}

function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[760px] text-sm">
        <thead className="bg-sunken/60">
          <tr className="caps">{head.map((h, i) => <th key={h} className={`px-3 py-2 font-semibold ${i < 2 || i === 5 ? "text-left" : "text-right"} ${i === 0 ? "pl-4" : ""}`}>{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-line">{children}</tbody>
      </table>
    </div>
  );
}

function HeadsCell({ h, strong, drill, label = "" }: { h: Heads | null | undefined; strong?: boolean; drill?: DrillRef; label?: string }) {
  const total = h ? taxOf(h) : null;
  const off = strong && total != null && HEADS.some((k) => Math.abs(h![k]) >= 1);
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${off ? "font-semibold text-rose-700 dark:text-rose-400" : strong ? "text-ink-3" : ""}`}
      title={h ? HEADS.map((k) => `${HEAD_LABEL[k]} ${amount(h[k])}`).join(" · ") : undefined}>
      {drill && total ? <Figure drill={drill} shown={h} label={label}>{amount(total)}</Figure> : amount(total)}
    </td>
  );
}
