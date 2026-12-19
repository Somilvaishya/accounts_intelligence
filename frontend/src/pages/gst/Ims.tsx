// IMS & matching: the supplier documents of one GSTIN downloaded from IMS. Decide them (accept, reject, keep
// pending), upload the decisions to the portal, download IMS again, and match each document to its bill. All of
// it happens here, through the same checks as the rest of GST control: not in India Compliance's IMS tool.
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../../components/Icon";
import { date } from "../../format";
import { Message } from "../../Layout";
import {
  HEADS, IMS_VIEWS, getImsRows, getMatchCandidates, imsAction, imsDownload, imsUpload, matchLink, matchUnlink,
  type ImsDecision, type ImsRow, type ImsRows, type ImsView, type MatchCandidate, type ReadyBoot,
} from "../../gst/api";
import { ConfirmDialog, bootGate, readyBoot, whenBoot } from "../../gst/actions";
import DataTable, { Amount, type Column } from "../../gst/DataTable";
import { UploadFollowStrip, useGstLoad } from "../../gst/fresh";
import { HEAD_LABEL, count, humanize, imsTone, isBill, periodLabel, rupees, taxOf } from "../../gst/format";
import { useGst, type GstShell } from "../../gst/GstLayout";
import { Badge, Dialog, ErrorText, GstinChooser, PageHead, Tabs, oneGstin, rangeLabel } from "../../gst/ui";

const VIEW_LABEL: Record<ImsView, string> = { decide: "To decide", upload: "To upload", unmatched: "Unmatched", all: "All" };

const VIEW_CAPTION: Record<ImsView, string> = {
  decide: "Documents still at No Action or Pending whose bill is in the books. Accept the ones whose bill is right, reject the wrong ones: uploading No Action settles nothing.",
  upload: "Decided here, not on the portal yet. Upload them; then regenerate GSTR-2B on Portal data if it was generated before the upload.",
  unmatched: "Documents with no bill linked. Open one to link its bill, or book the bill first.",
  all: "Every IMS document of the GSTIN.",
};

const DECISIONS: [ImsDecision, string][] = [["Accepted", "Accept"], ["Rejected", "Reject"], ["Pending", "Keep pending"]];

type Dialogs = { kind: "action"; action: ImsDecision; rows: ImsRow[] } | { kind: "upload" } | { kind: "download" };

export default function Ims() {
  const shell = useGst();
  const boot = readyBoot(shell);
  const [params, setParams] = useSearchParams();
  const gstin = boot ? oneGstin(boot, shell.gstin) : "";
  const view: ImsView = (IMS_VIEWS as readonly string[]).includes(params.get("view") ?? "") ? (params.get("view") as ImsView) : "decide";
  // The period chosen at the top (a month, a quarter, a year, a range) narrows the list: each document is of one month,
  // its GSTR-2B period once a GSTR-2B carries it, else its supplier's return period. A link's own `period` becomes the
  // top bar's on arrival (GstLayout). With none chosen: every document.
  const { range } = shell;
  const ranged = !!(range.from || range.to);
  const period = `${range.from ?? ""}-${range.to ?? ""}`;
  const q = (params.get("q") ?? "").trim();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // The rows the table shows (its search and column filters): a bulk action acts on the ticked ones among them only.
  const [shownKeys, setShownKeys] = useState<Set<string> | null>(null);
  const [refused, setRefused] = useState<Record<string, string>>({});
  const [dialog, setDialog] = useState<Dialogs | null>(null);
  const [match, setMatch] = useState<ImsRow | null>(null);

  const loaded = useGstLoad(
    () => (gstin ? whenBoot(shell, () => getImsRows(gstin, view, undefined, false, range).then((data) => ({ key: `${gstin}|${view}|${period}`, data })))
      : new Promise<{ key: string; data: ImsRows }>(() => {})),
    `${gstin}|${view}|${period}|${shell.version}|${!!boot}`,
  );
  useEffect(() => setSelected(new Set()), [gstin, view, period, shell.version]);
  useEffect(() => setRefused({}), [gstin]);

  const fresh = loaded.data?.key === `${gstin}|${view}|${period}` ? loaded.data.data : undefined;
  const same = loaded.data?.key.startsWith(`${gstin}|`) ? loaded.data.data : undefined;
  const counts = same?.counts;
  const rows = useMemo(() => {
    const list = fresh?.rows ?? [];
    if (!q) return list;
    const needle = q.toLowerCase();
    return list.filter((r) => [r.name, r.bill_no, r.link_name, r.supplier_gstin].some((v) => v?.toLowerCase().includes(needle)));
  }, [fresh, q]);
  const byName = useMemo(() => new Map(rows.map((r) => [r.name, r])), [rows]);
  const { openBill } = shell;
  const columns = useMemo(() => columnsFor(openBill, setMatch), [openBill]);
  const search = useCallback((r: ImsRow) => [r.name, r.bill_no, r.supplier_name, r.supplier_gstin, r.link_name, r.ims_action, r.classification, r.why].join(" "), []);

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
  const canAct = !!boot.can_act && !!fresh && !loaded.loading;
  // Ticked and shown: what a decision acts on. A row ticked, then hidden by the search or a filter, keeps its tick
  // (it comes back with the filter cleared) but is left out, and the bar says so.
  const picked = [...selected].filter((n) => !shownKeys || shownKeys.has(n)).map((n) => byName.get(n)).filter(Boolean) as ImsRow[];
  const hiddenTicked = selected.size - picked.length;

  return (
    <div className="space-y-5">
      <PageHead title="IMS & matching" caption="Decide each supplier document, upload the decisions to the portal, and match documents to bills."
        range shown={fresh && q ? [rows.length, fresh.rows.length] : null}
        filters={[
          !!q && { key: "q", label: <>Document: <span className="break-all">{q}</span></>, params: ["q"], title: "Every document" },
        ]} />
      {gstin && <UploadFollowStrip gstin={gstin} />}

      {!gstin && <GstinChooser boot={boot} noIsd title="Pick a GSTIN: IMS is decided and uploaded per GSTIN" onPick={shell.setGstin} />}
      {gstin && (
        <>
          <PortalBar shell={shell} boot={boot} gstin={gstin} session={same?.session_valid} toUpload={counts?.upload}
            loading={!same && !loaded.error} onUpload={() => setDialog({ kind: "upload" })} onDownload={() => setDialog({ kind: "download" })} />

          {ranged && <Outside shell={shell} boot={boot} outside={same?.outside} />}

          <Tabs label="IMS documents" value={view} onChange={(v) => set({ view: v })}
            tabs={IMS_VIEWS.map((v) => ({ key: v, label: VIEW_LABEL[v], count: counts?.[v], tone: v === "all" ? undefined : "warn" }))} />
          <p className="-mt-2 text-sm text-ink-2">
            {VIEW_CAPTION[view]}
            {view === "unmatched" && (
              <> Bills with no supplier document are on{" "}
                <Link className="text-accent hover:underline" to={shell.link("/gst/claims", { gstin, tab: "stuck", group: "step:1" })}>Claims → Stuck at step 1</Link>.
              </>
            )}
          </p>

          {canAct && selected.size > 0 && (
            <div className="sticky top-16 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-accent/30 bg-surface px-3 py-2 shadow-pop" role="status">
              <span className="text-sm font-medium">
                {picked.length
                  ? <>{count(picked.length)} ticked{hiddenTicked ? " and shown" : ""} · mark {picked.length === 1 ? "it" : `these ${count(picked.length)}`}</>
                  : "No ticked row is shown"}
              </span>
              {DECISIONS.map(([action, label]) => (
                <button key={action} disabled={!picked.length}
                  className={`${action === "Rejected" ? "btn border-rose-300 text-rose-700 dark:border-rose-500/40 dark:text-rose-300" : "btn"} disabled:opacity-50`}
                  onClick={() => setDialog({ kind: "action", action, rows: picked })}>
                  {label}
                </button>
              ))}
              <button className="ml-auto text-xs text-ink-3 hover:text-ink" onClick={() => setSelected(new Set())}>Clear</button>
              {hiddenTicked > 0 && (
                <span className="basis-full text-xs text-amber-700 dark:text-amber-400">
                  {count(hiddenTicked)} {picked.length ? "more " : ""}ticked {hiddenTicked === 1 ? "row is" : "rows are"} hidden by the search or a filter: left out. Clear
                  the filter to act on {hiddenTicked === 1 ? "it" : "them"} too.
                </span>
              )}
            </div>
          )}

          {loaded.error && <Message tone="error">{loaded.error}</Message>}
          {!loaded.error && !fresh && <Message>Loading…</Message>}
          {fresh && (
            <section className={`card overflow-hidden transition-opacity ${loaded.loading ? "opacity-60" : ""}`} role="tabpanel" aria-label={VIEW_LABEL[view]}>
              <DataTable
                rows={rows}
                columns={columns}
                rowKey={(r) => r.name}
                search={search}
                searchPlaceholder="Document, supplier, bill"
                csvName={`gst-ims-${view}-${gstin}.csv`}
                onRowClick={(r) => setMatch(r)}
                actions={(r) => (
                  <button className="btn h-7 px-2 text-xs" onClick={() => setMatch(r)}>
                    <Icon name="link" className="h-3.5 w-3.5" /> {r.link_name ? "Matched" : "Match"}
                  </button>
                )}
                selection={canAct ? { selected, onChange: setSelected } : undefined}
                onShown={setShownKeys}
                rowNote={(r) => <RowNote row={r} refused={refused[r.name]} />}
                resetKey={`${gstin}|${view}`}
                empty={{ decide: "Nothing to decide.", upload: "Nothing waits to be uploaded.", unmatched: "Every document has a bill.", all: "No IMS document for this GSTIN." }[view]}
                minWidth="1420px"
              />
            </section>
          )}
        </>
      )}

      {dialog?.kind === "action" && (
        <ActionDialog shell={shell} gstin={gstin} action={dialog.action} rows={dialog.rows} onClose={() => setDialog(null)}
          onDone={(r) => { setRefused(r); setSelected(new Set()); }} />
      )}
      {dialog?.kind === "upload" && <UploadDialog shell={shell} gstin={gstin} onClose={() => setDialog(null)} />}
      {dialog?.kind === "download" && (
        <ConfirmDialog title={`Download IMS · ${gstin}`} confirm="Download from the portal" onClose={() => setDialog(null)}
          run={async () => {
            const result = await imsDownload(gstin);
            shell.notify({ tone: "good", text: result?.message || `IMS of ${gstin} is downloaded and matched to the bills.` });
            shell.refresh();
          }}>
          <p>
            Fetch the IMS documents of <span className="tabular-nums">{gstin}</span> from the GST portal now, and match them
            to the bills? This calls the portal with the saved session.
          </p>
        </ConfirmDialog>
      )}
      {match && <MatchDialog shell={shell} row={match} canAct={!!boot.can_act} onClose={() => setMatch(null)} />}
    </div>
  );
}

/** With a period chosen at the top: the work in other months, said in words with one click to see it. A document is
 * listed under one month, so a decision due in another month is never just missing from the list. */
function Outside({ shell, boot, outside }: { shell: GstShell; boot: ReadyBoot; outside?: ImsRows["outside"] }) {
  const parts = !outside ? [] : ([["decide", "to decide"], ["upload", "to upload"], ["unmatched", "unmatched"]] as const)
    .filter(([key]) => outside[key] > 0).map(([key, label]) => `${count(outside[key])} ${label}`);
  if (!parts.length) return null;
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200" role="status">
      <Icon name="alert" className="h-4 w-4 shrink-0" />
      <span>Outside {rangeLabel(boot, shell.range)}: {parts.join(", ")}. Each document is listed under one month: its GSTR-2B month, else its supplier's.</span>
      <button type="button" className="font-medium underline hover:no-underline" onClick={() => shell.setRange({})}>Show every period</button>
    </p>
  );
}

/** The portal session and the two buttons that reach the portal. */
function PortalBar({ shell, boot, gstin, session, toUpload, loading, onUpload, onDownload }: {
  shell: GstShell; boot: ReadyBoot; gstin: string; session?: boolean; toUpload?: number; loading: boolean;
  onUpload: () => void; onDownload: () => void;
}) {
  const live = !!session;
  const hint = loading ? "Checking the portal session…" : "No valid portal session: log in with the OTP on Portal data first.";
  return (
    <section className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <div className="min-w-0 space-y-1 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          {loading ? <Badge tone="muted">Portal session…</Badge>
            : live ? <Badge tone="good">Portal session valid</Badge> : <Badge tone="bad">No valid portal session</Badge>}
          {!boot.pull_enabled && <span className="text-xs text-ink-3">Pull from GST Portal is off in Accounts Intelligence Settings</span>}
        </div>
        {!loading && !live && (
          <p className="text-xs text-ink-2">
            Upload and Download need a valid session: log in with the OTP on{" "}
            <Link className="font-medium text-accent hover:underline" to={shell.link("/gst/portal", { gstin })}>Portal data</Link> first.
          </p>
        )}
      </div>
      {boot.can_act && (
        <div className="flex flex-wrap gap-2">
          <button className="btn" disabled={!live} title={live ? "Fetch IMS from the portal and match it" : hint} onClick={onDownload}>
            <Icon name="download" /> Download IMS
          </button>
          <button className={live && toUpload ? "btn-primary disabled:opacity-50" : "btn"} disabled={!live}
            title={live ? "Send the decisions made here to the portal" : hint} onClick={onUpload}>
            <Icon name="upload" /> Upload decisions{toUpload ? ` · ${count(toUpload)}` : ""}
          </button>
        </div>
      )}
    </section>
  );
}

/** Under a row: why the last action on it was refused, or why accepting it would be. */
function RowNote({ row, refused }: { row: ImsRow; refused?: string }) {
  if (refused) {
    return <p className="text-xs text-rose-700 dark:text-rose-400"><span className="font-semibold">Refused:</span> {humanize(refused)}</p>;
  }
  if (!row.accept_ok && row.why && row.ims_action !== "Accepted") {
    return <p className="text-xs text-amber-700 dark:text-amber-400"><span className="font-semibold">Cannot be accepted yet:</span> {humanize(row.why)}</p>;
  }
  return null;
}

export function ActionDialog({ shell, gstin, action, rows, onClose, onDone }: {
  shell: GstShell; gstin: string; action: ImsDecision; rows: ImsRow[]; onClose: () => void; onDone: (refused: Record<string, string>) => void;
}) {
  // The portal takes Pending only for some documents: the others are refused here, without a call.
  const skipped = action === "Pending" ? rows.filter((r) => !r.is_pending_action_allowed) : [];
  const sent = rows.filter((r) => !skipped.includes(r));
  const label = DECISIONS.find(([a]) => a === action)?.[1] ?? action;
  return (
    <ConfirmDialog title={`${label}: ${count(rows.length)} ${rows.length === 1 ? "document" : "documents"}`} confirm={label}
      danger={action === "Rejected"} disabled={!sent.length} onClose={onClose}
      run={async () => {
        const result = await imsAction(gstin, sent.map((r) => r.name), action);
        const refused: Record<string, string> = { ...(result.refused ?? {}) };
        for (const r of skipped) refused[r.name] = "The portal does not allow Pending for this kind of document.";
        const done = result.done?.length ?? 0;
        const list = Object.entries(refused).map(([name, why]): [string, string] => [byLabel(rows, name), why]);
        onDone(refused);
        shell.notify(list.length
          ? { tone: "bad", text: `${done ? `${count(done)} marked ${action}; ` : ""}${count(list.length)} refused. Each row says why.`, details: list }
          : { tone: "good", text: `${count(done)} marked ${action}. Upload the decisions to send them to the portal.` });
        shell.refresh();
      }}>
      <p>
        Mark {rows.length === 1 ? <b>{rows[0].bill_no ?? rows[0].name}</b> : <b>{count(rows.length)} documents</b>} as <b>{action}</b>?
        It is saved here; the portal gets it with the next upload.
      </p>
      {action === "Rejected" && <p className="mt-2 text-ink-2">Rejecting a document takes its credit away. A document whose bill is claimed is refused.</p>}
      {action === "Pending" && <p className="mt-2 text-ink-2">Pending keeps the document out of this GSTR-2B and lets it come back in a later one.</p>}
      {skipped.length > 0 && (
        <p className="mt-2 text-amber-700 dark:text-amber-400">
          {count(skipped.length)} of them cannot be kept pending (the portal allows Pending only for some documents): they are left as they are.
        </p>
      )}
      <p className="mt-2 text-ink-3">Each document is checked first; any refused are listed afterwards with why.</p>
    </ConfirmDialog>
  );
}

const byLabel = (rows: ImsRow[], name: string) => {
  const row = rows.find((r) => r.name === name);
  return row?.bill_no ? `${row.bill_no} (${name})` : name;
};

/** One document: its bill now, Unlink, and the bills it could be, best first, with Link. */
export function MatchDialog({ shell, row, canAct, onClose }: { shell: GstShell; row: ImsRow; canAct: boolean; onClose: () => void }) {
  const candidates = useGstLoad(() => getMatchCandidates(row.name), row.name, { track: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [unlinking, setUnlinking] = useState(false);
  const linked = !!row.link_name;
  const run = async (call: () => Promise<{ message: string }>, done: string) => {
    setBusy(true);
    setError("");
    try {
      const result = await call();
      shell.notify({ tone: "good", text: result?.message || done });
      shell.refresh();
      onClose();
    } catch (e) {
      setError((e as Error).message || "The server refused it.");
      setBusy(false);
    }
  };
  const open = (doctype: string, name: string) => {
    onClose();
    shell.openBill({ doctype, name });
  };
  return (
    <Dialog wide title={`Match ${row.bill_no ?? row.name}`} onClose={onClose} busy={busy}
      footer={<button className="btn" onClick={onClose} disabled={busy}>Close</button>}>
      <div className="space-y-4">
        <div className="rounded-lg bg-sunken/60 p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div className="min-w-0">
              <div className="font-medium">{row.supplier_name ?? row.supplier_gstin ?? "—"}</div>
              <div className="text-xs tabular-nums text-ink-3">{row.supplier_gstin} · {row.bill_no ?? "—"} · {date(row.bill_date)} · {row.doc_type ?? row.classification ?? ""}</div>
            </div>
            <span className="font-semibold tabular-nums">{rupees(taxOf(row))}</span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
            <Badge tone={imsTone(row.ims_action)}>{row.ims_action || "No Action"}</Badge>
            {row.return_period_2b && <span className="text-ink-3">GSTR-2B {periodLabel(row.return_period_2b)}</span>}
            <span className="text-ink-3">· {row.name}</span>
          </div>
        </div>

        <section>
          <h3 className="caps mb-2">Bill now</h3>
          {linked ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
              <div className="min-w-0">
                {row.link_doctype && isBill(row.link_doctype)
                  ? <button className="font-medium text-accent hover:underline" onClick={() => open(row.link_doctype!, row.link_name!)}>{row.link_name}</button>
                  : <span className="font-medium">{row.link_name}</span>}
                <div className="text-xs text-ink-3">
                  {row.link_doctype}{row.match_status ? ` · ${row.match_status}` : ""}
                  {row.bill_status ? ` · ${row.bill_status}${row.claimed_in ? ` in ${periodLabel(row.claimed_in)}` : ""}` : ""}
                </div>
              </div>
              {canAct && !unlinking && <button className="btn" disabled={busy} onClick={() => setUnlinking(true)}>Unlink</button>}
              {canAct && unlinking && (
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-ink-2">Unlink this bill?</span>
                  <button className="btn border-rose-300 text-rose-700 dark:border-rose-500/40 dark:text-rose-300" disabled={busy}
                    onClick={() => run(() => matchUnlink(row.name), `${row.bill_no ?? row.name} is unlinked from ${row.link_name}.`)}>
                    {busy ? "Working…" : "Yes, unlink"}
                  </button>
                  <button className="btn" disabled={busy} onClick={() => setUnlinking(false)}>No</button>
                </span>
              )}
            </div>
          ) : (
            <p className="text-sm text-ink-3">No bill is linked to this document.</p>
          )}
        </section>

        <section>
          <h3 className="caps mb-1">Bills it could be</h3>
          <p className="mb-2 text-xs text-ink-3">
            Unlinked bills of the same supplier, best first. The score adds 2 for the same bill number, 1 for each tax head
            that agrees and 1 for a date within 7 days.{linked ? " Unlink the bill above first to link another." : ""}
          </p>
          {candidates.error && <p className="text-sm text-rose-700 dark:text-rose-400">{candidates.error}</p>}
          {!candidates.data && !candidates.error && <p className="text-sm text-ink-3">Looking for bills…</p>}
          {candidates.data?.length === 0 && <p className="text-sm text-ink-3">No unlinked bill of this supplier. Book the bill first, then link it here.</p>}
          {!!candidates.data?.length && (
            <ul className="space-y-2">
              {candidates.data.map((c) => <Candidate key={`${c.doctype}|${c.name}`} c={c} row={row} canLink={canAct && !linked && !busy}
                onOpen={() => open(c.doctype, c.name)}
                onLink={() => run(() => matchLink(row.name, c.doctype, c.name), `${row.bill_no ?? row.name} is linked to ${c.name}.`)} />)}
            </ul>
          )}
        </section>
        <ErrorText>{error}</ErrorText>
      </div>
    </Dialog>
  );
}

function Candidate({ c, row, canLink, onOpen, onLink }: { c: MatchCandidate; row: ImsRow; canLink: boolean; onOpen: () => void; onLink: () => void }) {
  const tone = c.score >= 5 ? "good" : c.score >= 3 ? "warn" : "muted";
  const differs = HEADS.filter((h) => Math.abs((c[h] ?? 0) - (row[h] ?? 0)) >= 1);
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-line px-3 py-2">
      <div className="min-w-0 flex-1 basis-60">
        <div className="flex flex-wrap items-center gap-2">
          <button className="font-medium text-accent hover:underline" onClick={onOpen}>{c.name}</button>
          <Badge tone={tone}>Score {c.score}</Badge>
        </div>
        <div className="text-xs tabular-nums text-ink-3">{c.bill_no ?? "—"} · {date(c.bill_date)} · {rupees(taxOf(c))}{c.doctype !== "Purchase Invoice" ? ` · ${c.doctype}` : ""}</div>
        {c.why && <p className="mt-0.5 text-xs text-ink-2">{humanize(c.why)}</p>}
        {differs.length > 0 && (
          <p className="mt-0.5 text-xs text-amber-700 dark:text-amber-400">
            Differs on {differs.map((h) => `${HEAD_LABEL[h]} (${rupees(c[h])} vs ${rupees(row[h])})`).join(", ")}
          </p>
        )}
      </div>
      <button className="btn-primary h-7 px-2.5 text-xs disabled:opacity-50" disabled={!canLink} onClick={onLink}>Link</button>
    </li>
  );
}

function columnsFor(open: GstShell["openBill"], onMatch: (row: ImsRow) => void): Column<ImsRow>[] {
  return [
    {
      key: "doc", label: "Document", value: (r) => `${r.bill_no ?? ""} ${r.name}`, csv: (r) => r.bill_no, className: "min-w-[9rem]",
      render: (r) => (
        <>
          <button type="button" className="text-left font-medium text-accent hover:underline" onClick={(e) => { e.stopPropagation(); onMatch(r); }}>
            {r.bill_no || r.name}
          </button>
          <div className="text-xs text-ink-3">{[r.doc_type, r.classification].filter(Boolean).join(" · ")}</div>
        </>
      ),
    },
    { key: "name", label: "GST Inward Supply", value: (r) => r.name, hidden: true },
    { key: "bill_date", label: "Date", value: (r) => r.bill_date, render: (r) => <span className="whitespace-nowrap">{date(r.bill_date)}</span> },
    {
      key: "supplier", label: "Supplier", value: (r) => `${r.supplier_name ?? ""} ${r.supplier_gstin ?? ""}`, csv: (r) => r.supplier_name,
      render: (r) => <><div className="max-w-[12rem] truncate" title={r.supplier_name ?? ""}>{r.supplier_name ?? "—"}</div><div className="text-xs tabular-nums text-ink-3">{r.supplier_gstin}</div></>,
    },
    { key: "supplier_gstin", label: "Supplier GSTIN", value: (r) => r.supplier_gstin, hidden: true },
    {
      key: "period", label: "Periods", value: (r) => `${periodLabel(r.return_period_2b)} ${periodLabel(r.sup_return_period)}`,
      csv: (r) => (r.return_period_2b ? periodLabel(r.return_period_2b) : ""),
      render: (r) => (
        <div className="whitespace-nowrap text-xs">
          <div>{r.return_period_2b ? `GSTR-2B ${periodLabel(r.return_period_2b)}` : <span className="text-ink-3">not in a GSTR-2B</span>}</div>
          {r.sup_return_period && <div className="text-ink-3">supplier filed {periodLabel(r.sup_return_period)}</div>}
        </div>
      ),
    },
    {
      // Ours, and for a decision not uploaded yet both sides in words: what the portal has is not what is decided here.
      key: "ims", label: "IMS action here", value: (r) => `${r.ims_action ?? ""} ${r.pending_upload ? "not uploaded yet" : ""}`, csv: (r) => r.ims_action,
      className: "min-w-[10rem]",
      render: (r) => (
        <div className="space-y-0.5">
          <Badge tone={imsTone(r.ims_action)}>{r.ims_action || "No Action"}</Badge>
          {r.pending_upload && (
            <div className="max-w-[14rem] text-[11px] font-medium text-amber-700 dark:text-amber-400">
              Here: {r.ims_action || "No Action"} · Portal: {r.previous_ims_action || "No Action"} · not uploaded yet
            </div>
          )}
          {r.pending_upload && r.portal_error && (
            <div className="max-w-[14rem] text-[11px] font-medium text-red-700 dark:text-red-400">
              The portal refused the last upload: {r.portal_error}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "portal", label: "On the portal", value: (r) => r.previous_ims_action || "No Action", className: "min-w-[7rem]",
      render: (r) => (
        <div className="space-y-0.5">
          <Badge tone={imsTone(r.previous_ims_action)}>{r.previous_ims_action || "No Action"}</Badge>
          {!r.pending_upload && r.previous_ims_action && r.previous_ims_action !== r.ims_action && (
            <div className="text-[11px] text-ink-3">differs from here</div>
          )}
        </div>
      ),
    },
    {
      key: "bill", label: "Bill", value: (r) => `${r.link_name ?? ""} ${r.bill_status ?? ""}`, csv: (r) => r.link_name,
      className: "min-w-[9.5rem] whitespace-nowrap",
      render: (r) => r.link_name ? (
        <div>
          {r.link_doctype && isBill(r.link_doctype)
            ? <button type="button" className="text-left text-accent hover:underline" onClick={(e) => { e.stopPropagation(); open({ doctype: r.link_doctype!, name: r.link_name! }); }}>{r.link_name}</button>
            : <span>{r.link_name}</span>}
          <div className="text-xs text-ink-3">
            {r.bill_status ? `${r.bill_status}${r.claimed_in ? ` in ${periodLabel(r.claimed_in)}` : ""}` : r.match_status ?? ""}
          </div>
        </div>
      ) : <Badge tone="warn">No bill</Badge>,
    },
    { key: "bill_status", label: "Bill status", value: (r) => r.bill_status, hidden: true },
    { key: "claimed_in", label: "Claimed in", value: (r) => r.claimed_in, csv: (r) => (r.claimed_in ? periodLabel(r.claimed_in) : ""), hidden: true },
    ...HEADS.map((h): Column<ImsRow> => ({ key: h, label: HEAD_LABEL[h], amount: true, value: (r) => r[h] })),
    { key: "total", label: "Total", amount: true, value: (r) => taxOf(r), render: (r) => <b><Amount value={taxOf(r)} /></b> },
  ];
}

/** Upload the IMS decisions: how many wait is counted live (live=1), not from the page's cached answer. */
export function UploadDialog({ shell, gstin, onClose }: { shell: GstShell; gstin: string; onClose: () => void }) {
  const live = useGstLoad(() => getImsRows(gstin, "upload", undefined, true), `${gstin}|upload|live`, { track: false });
  const waiting = live.data?.counts?.upload;
  return (
    <ConfirmDialog title={`Upload IMS decisions · ${gstin}`} confirm="Upload to the portal" onClose={onClose} disabled={!live.data}
      run={async () => {
        const result = await imsUpload(gstin);
        shell.notify({ tone: "good", text: result?.message || `The IMS decisions of ${gstin} are sent to the portal.` });
        shell.refresh();
      }}>
      <p>
        Send the decisions made here{waiting ? <> (<b>{count(waiting)}</b> waiting)</> : null} for{" "}
        <span className="tabular-nums">{gstin}</span> to the GST portal now? This calls the portal with the saved session.
      </p>
      <p className="mt-2 text-sm">
        {live.error ? <span className="text-rose-700 dark:text-rose-400">{humanize(live.error)}</span>
          : !live.data ? <span className="text-ink-3">Counting the decisions waiting…</span>
          : !waiting ? <span className="text-amber-700 dark:text-amber-400">No decision is waiting to be uploaded now.</span> : null}
      </p>
      <p className="mt-2 text-ink-3">A GSTR-2B generated before the upload does not show them: regenerate it afterwards on Portal data.</p>
    </ConfirmDialog>
  );
}
