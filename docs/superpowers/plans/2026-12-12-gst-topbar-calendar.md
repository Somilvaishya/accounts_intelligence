# GST round 6 — top bar, compliance calendar, help guide (built 2026-12-12)

Owner: "ultimate human friendly UX/UI … all needed tabs … instead of left sidebar, make it on top … integrate help guide
to flow through the dashboard, not just monthly — quarterly, semi-annually, annually … do it".

Sources: round 5's survey (Clear, Tally Prime, Zoho Books, Sovos, Masters India, Cygnet, Suvit, India Compliance) and
Computax CompuGST's public material (brochure groups: Data Input, Matching of Invoice, Tax Liability, Validations,
Reports, Auto Facilities, Annual Returns; "dashboard for pending returns, taxes"; "returns filed / pending status"). Its
screens are not public. Round 1–5 decisions stand (autopilot, one scope, drill-down, cache-first, chips, no TDS/TCS,
old pages by link).

- **Top bar** (`frontend/src/gst/nav.ts` data, `TopBar.tsx` draws it): Dashboard · Purchases ▾ (Compare, IMS, Claims,
  Suppliers) · Sales ▾ (Compare, GSTR-1, Invoices & HSN) · GSTR-3B ▾ (GSTR-3B, Month close, Credit ledger) · Reversals ·
  Returns · Annual · Portal data · More ▾ (Issues, Job work, ISD, Overview) · Group ▾ (server). A badge on a tab = open
  duties of the calendar that belong to it (red when one is overdue). Phone: tabs scroll sideways.
- **Compliance calendar** (`gst/calendar.py`, `api.compliance_calendar` GET cached; `Calendar.tsx` on the Dashboard):
  "Now" (open duty due soonest), the next dates, and every duty by cycle — monthly (the month close's steps of the
  return worked now, due with GSTR-1 11th / GSTR-3B 20th; earlier unfiled returns as one item; QRMP months 1–2: IFF
  13th, PMT-06 25th as dates to keep), quarterly (QRMP: the last quarter's close, 13th / 22nd–24th; monthly filer: the
  window to switch), half-yearly (ITC-04 above ₹5 cr, Rule 37 bills at / near day 180, reversed in the return worked
  now), yearly (GSTR-9 / 9C 31 Dec — a date to keep until the year ends; Section 16(4) 30 Nov — R15 bills of the
  earliest limit, lost / pre-start "not known" / to claim kept apart; Rules 42 / 43 before the September return; LUT
  before 1 April; ITC-04 yearly up to ₹5 cr). States done / due / overdue / na / info.
- **Help guide** (`gst/help.ts` text in one file; `HelpGuide.tsx`): "What to do here" on every page (open the first
  time, one line after), "How" on every duty, Help drawer (the GST year by cycle, each duty, glossary).
- **Excel**: every DataTable's CSV button reads "Excel"; Compare and Returns gained one.

Checked read-only on GGIL (GET-only server, browser aborting non-GET): no console error, nothing non-GET attempted;
real data showed Rule 37's date and 16(4)'s mixing of years — fixed and tested. Tests: `tests/test_gst_calendar.py`.
