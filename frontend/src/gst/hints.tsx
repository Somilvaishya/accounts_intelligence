// What a reader needs to read a screen without guessing: issue codes with their titles, help on the section's own
// words, server messages with periods and amounts in plain form, and why portal data does not arrive.
import { Fragment, type ReactNode } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import type { Boot } from "./api";
import { HELP, codeTitle, humanize, moneyText, pullsOn, settingsRoute } from "./format";

// An issue code standing alone (R15, D2, V1), not a half year of ITC-04 ("H1 2026-27") or part of a longer word.
const CODE = /(?<![\w/-])([A-Z]\d{1,2})(?![\w/-]|\s+\d{4}-\d{2})/g;

/** A server message with its periods ("Nov 2026") and amounts ("₹70,241.63") readable, and every issue code in it
 * carrying its title as a tooltip. */
export function CodedText({ text }: { text: string | null | undefined }) {
  const plain = humanize(moneyText(text));
  const parts: ReactNode[] = [];
  let at = 0;
  for (const match of plain.matchAll(CODE)) {
    const title = codeTitle(match[1]);
    if (!title || match.index === undefined) continue;
    parts.push(plain.slice(at, match.index));
    parts.push(<abbr key={match.index} title={`${match[1]}: ${title}`} className="cursor-help underline decoration-dotted underline-offset-2">{match[1]}</abbr>);
    at = match.index + match[1].length;
  }
  parts.push(plain.slice(at));
  return <>{parts.map((p, i) => <Fragment key={i}>{p}</Fragment>)}</>;
}

/** An issue code as a small tag, its title in the tooltip. */
const TAG = { red: "bg-rose-600 text-white", amber: "bg-amber-500 text-white", muted: "bg-sunken text-ink-2 ring-1 ring-inset ring-line" };

export function CodeTag({ code, tone = "red", className = "" }: { code: string; tone?: keyof typeof TAG; className?: string }) {
  const title = codeTitle(code);
  return (
    <span title={title ? `${code}: ${title}` : code}
      className={`shrink-0 cursor-help rounded px-1.5 py-0.5 text-[11px] font-bold ${TAG[tone] ?? TAG.red} ${className}`}>
      {code}
    </span>
  );
}

/** One of the section's own words (a bill class, "Tie-out", "Desk"…) with a line of help as its tooltip. */
export function Help({ term, children }: { term: string; children?: ReactNode }) {
  const help = HELP[term];
  if (!help) return <>{children ?? term}</>;
  return <span title={help} className="cursor-help underline decoration-dotted decoration-ink-3/60 underline-offset-2">{children ?? term}</span>;
}

/** Pulls from the GST portal are off: missing portal data will not arrive by itself. Says who turns them on and
 * where, instead of leaving only disabled buttons. Nothing when pulls are on. */
export function PullsOff({ boot, what = "Missing portal data", note }: {
  boot: Boot | undefined; what?: string;
  /** One more sentence, such as which buttons stay off. */
  note?: string;
}) {
  if (!boot || pullsOn(boot)) return null;
  return (
    <div className="flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-sm text-amber-950 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100" role="note">
      <Icon name="cloud" className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-3 gap-y-1.5">
        <p className="min-w-0 flex-1 basis-60">
          <b>Pulls from the GST portal are off.</b> {what} will not arrive by itself.{note ? ` ${note}` : ""} A System Manager
          can turn on “Pull from GST Portal” in Accounts Intelligence Settings; then pull on Portal data.
        </p>
        <a className="btn h-7 shrink-0 px-2 text-xs" href={settingsRoute(boot)} target="_blank" rel="noreferrer">
          <Icon name="settings" className="h-3.5 w-3.5" /> Settings <Icon name="external" className="h-3 w-3" />
        </a>
      </div>
    </div>
  );
}

/** A return whose filing status is not known: never "late", and where to fetch it. */
export function StatusUnknownHint({ to }: { to: string }) {
  return (
    <Link to={to} onClick={(e) => e.stopPropagation()} className="whitespace-nowrap text-[11px] font-medium text-amber-700 hover:underline dark:text-amber-400"
      title={HELP["Status not known"]}>
      Fetch on Portal data →
    </Link>
  );
}
