import { Link, useLocation } from "react-router-dom";

const root = document.getElementById("root")?.dataset ?? {};

/** The group server (data-mode "Server"), as opposed to a company site. */
export const IS_SERVER = root.mode === "Server";
/** GST control is on for this site (data-gst "1"). */
export const GST_ON = root.gst === "1";
/** A company site with GST control on: the app is the GST section only, with no inter-company pages. */
export const GST_ONLY = !IS_SERVER && GST_ON;
/** Both sections are available: the header offers the switch between them. */
export const BOTH_SECTIONS = IS_SERVER && GST_ON;

/** "Inter-company | GST" in the header, on the group server when both sections are available. */
export default function SectionSwitch() {
  const gst = /^\/gst(\/|$)/.test(useLocation().pathname);
  const item = (active: boolean) =>
    `whitespace-nowrap rounded-md px-2 py-1 text-xs transition-colors sm:px-3 sm:text-sm ${active ? "bg-surface font-medium text-ink shadow-card" : "text-ink-2 hover:text-ink"}`;
  return (
    <nav className="flex rounded-lg bg-sunken p-0.5" aria-label="Section">
      <Link to="/" className={item(!gst)} aria-current={gst ? undefined : "page"}>Inter-company</Link>
      <Link to="/gst" className={item(gst)} aria-current={gst ? "page" : undefined}>GST</Link>
    </nav>
  );
}
