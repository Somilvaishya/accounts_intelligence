import { Link, useLocation } from "react-router-dom";

const root = document.getElementById("root")?.dataset ?? {};

/** The group server (data-mode "Server"), as opposed to a company site. */
export const IS_SERVER = root.mode === "Server";
/** GST control is on for this site (data-gst "1"). */
export const GST_ON = root.gst === "1";
/** A company site with GST control on: the app is the GST section only, with no inter-company pages. */
export const GST_ONLY = !IS_SERVER && GST_ON;
/** The GST section exists: on a company site with GST control on, and always on the group server, whose group
 * grid and inter-company GST pages show what the company sites sent (it needs no India Compliance itself). */
export const GST_SECTION = IS_SERVER || GST_ON;
/** Both sections are available: the header offers the switch between them (the group server). */
export const BOTH_SECTIONS = IS_SERVER;

/** "Inter-company | GST" in the header, on the group server. */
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
