# GST round 3 — flow clarity (GGIL walkthrough) and review findings — Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development for every backend change (test fails first). Steps use checkbox (`- [ ]`) syntax.

**Goal:** an accountant opening `/intelligence/gst` on 12 Dec knows, without guessing, what is overdue, what to do next and whether GST is in order; no screen claims a state it does not know; the same fact reads the same on every screen; and the correctness findings of the round-3 review are fixed.

**Source:** read-only walkthrough of GGIL on 2026-12-12 and a fresh read-only code review the same day. Owner: "keep reviewing all code, and UI/UX is messy in sense that flow isn't clear … fix code level things". Round-1/2 specs and `docs/superpowers/notes/2026-12-12-gst-round2-rulings.md` stay binding.

## Global constraints

Same as round 2 (M6 plan): no live GSTN call on any site; GGIL is read-only (a copy of a real company, data as of ~6 Nov 2026); single test DB (backend agents run one at a time); commits with explicit paths and `git diff --cached --stat` checked, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; amounts in Indian format (12,34,567.89) with ₹ where shown as money.

## Pinned contract (backend produces, frontend consumes)

| Where | Change |
|---|---|
| Return status | New status `"Status not known"` in both GSTR-1 (`gstr1.UNKNOWN`, added to its status list) and GSTR-3B (`gstr3b.UNKNOWN`) sets, and in `gst_sync` validation. A return not shown Filed reads Not due / Due by the date; after its due date it is Overdue / Not filed **only when its status was checked on or after the due date** (India Compliance's log for that return modified on/after the due date, or the GSTIN's `last_returns_check` on/after it); otherwise `"Status not known"`. Never "N days late" for an unknown return. Close steps 3 and 7: state `"missing"`, detail "Filing status not checked since <date or 'never'>: fetch it on Portal data" with link page `portal`. |
| `boot` | adds `codes: {code: one-line title}` for every issue code (R*, D*, S*, E*, H*, L*, V*, J*, I*, T*, A*, Y*), `pulls_enabled: bool`, `settings_route: "/app/accounts-intelligence-settings"`. |
| `api.verdict` (new, GET, view roles, cached like overview) | `{"in_order": bool, "summary": str, "lines": [{"tone": "red" \| "amber", "text": str, "count": int \| null, "amount": float \| null, "link": PageLink \| null}]}`. Lines, in this order, each only when non-zero: returns overdue (with periods), returns whose status is not known, unexplained red issues, ITC lost or expiring under 16(4) (amount), reversals to book (amount), data missing (count of D items). `in_order` only when no red line and no status-unknown line. `summary` e.g. "Not in order: 2 returns overdue, 3 statuses not known, 325 red issues". |
| `next_actions` | Every open step (state todo / blocked / missing) of every period from the start to the open one — not only the first step of a period — so an overdue October shows its returns, IMS, claims and reversals. Each action adds `due_date: str \| null` (its return's due date) and `overdue: bool`. Sort: overdue first, then oldest period, then step number. Collapsing one step across several periods stays. Missing data items stay actions but never hide a period's other steps. |
| GSTR-3B open period (`gstr3b_prepare` / period row, whichever the "Figures to file" card reads) | adds `warnings: [{"text": str, "link": PageLink}]`: reversals due to book in this return (count, amount), bills ready for this period and not claimed (count, ITC), missed bills that can be claimed late in it (count). |
| Rows with suppliers | IMS rows and suppliers rows carry `supplier_name` (GST Inward Supply / Supplier). |

## Backend A — flow (one agent, TDD, sequential DB)

- [ ] B1 Return status known / not known (contract row 1) via one helper used by gstr1, gstr3b, close steps 3/7, annual, interest / late fee (no L3/L4 accruing on a return whose status is not known: D2 says it), overview, group sync.
- [ ] B2 `next_actions` (contract). B3 `api.verdict` (contract). B4 boot additions (contract).
- [ ] B5 R15 red (16(4) passed): text "its ITC is lost"; fix "Mark it not claimable (Section 16(4) passed), or record why it is not lost" — never a claim deadline in the past.
- [ ] B6 Counts that disagree on GGIL (find each definition; make them agree, or rename so the difference is stated on screen): Issues R15 311 vs Claims / Overview unclaimed 274; Overview red 325 (open) / 573 (filed) vs Issues chips 346 / 574; Issues "All 920" vs "All areas 979"; Month close Nov step "Portal: done, GSTR-2B in" vs Portal data showing Nov GSTR-2B "·"; Portal data "Last pull: never" next to downloaded months; A1 counted explained + amber on Suppliers (`other/suppliers.py:280`) but unexplained only in close step 4.
- [ ] B7 A reversal whose due period is a filed (or locked) return cannot be booked there: it counts in the open return's close step 6 and next actions (where book_reversal books it), not the filed period's (GGIL: filed April shows "13 reversals to book").
- [ ] B8 Step wording / links: step "Purchases matched" links to IMS & matching (`ims`, view unmatched), not Claims; step 6 detail leads with what is left ("3 reversals to book (V1); every ready bill is claimed"); step titles name the return they are about.
- [ ] B9 GSTR-3B warnings, supplier names (contract).
- [ ] B10 Texts: no "India Compliance's returns check", "Purchase Reconciliation", "IMS tool", "IC GST Settings" as the place to act — point to the app's page (Portal data, IMS & matching, Settings) and say who can turn pulls on (System Manager, Accounts Intelligence Settings). Amounts inside messages in Indian format (one helper).
- [ ] B11 Suppliers summary and Annual checks: a check that could not be made is "not known", never counted as fine.
- [ ] Full suite green, leak check, GGIL smoke (read-only, rolled back): verdict, next_actions, close_steps per GSTIN for Oct / Nov / Dec.

## Backend B — review findings (one agent after A, TDD, sequential DB)

Line numbers as of 8885d82; recheck.

- [ ] R1 Rules 42/43 booked twice: a standing Draft Rule 42/43 row for the GSTIN × period refuses a new booking ("submit or cancel it"), as Rules 37/37A do; Draft counts as booked in `rule42` (≈ :243, `book.py` ≈ :336-377).
- [ ] R2 L3 interest: interest the portal puts in a later GSTR-3B (Table 5.1 / 6.1 interest of the next returns) is set against an earlier period's interest due before L3 is raised (cumulative due vs cumulative paid up to the latest filed return); a period whose interest was paid later reads paid, not red (`liability/interest.py` ≈ :119-127).
- [ ] R3 Close step 8 (tie-out): an explained differing table / short interest is not blocking (spec: every table ties or is explained) (`close.py` ≈ :331-341).
- [ ] R4 L5: books input at a period end leaves out the ITC of bills posted by then but not claimed in a return up to that period (unclaimed, or claimed in a later period); test with a deferred bill (`ledger.py` ≈ :172).
- [ ] R5 `bills.is_controlled` true only for bills whose company GSTIN is one of `gst.company_gstins` (not blank, not another PAN's GSTIN): such bills keep India Compliance's own ITC Claim Period untouched, are not swept, and claim/unclaim endpoints refuse them (KGO has 9 foreign-PAN GSTINs).
- [ ] R6 Group sync keeps every missing-data code D1–D13 (`gst_sync.py` ≈ :289 keeps only two-character codes).
- [ ] R7 A GSTIN whose address `gst_category` is "Input Service Distributor" is not a normal taxpayer: no GSTR-1 / GSTR-3B / claims / 2B steps or S/L/R issues for it; its own ISD area (M10) stays.
- [ ] R8 A Reopened GST Period is not re-locked by the pull: re-fetch / store_filed / check never lock a period the accountant reopened until they relock it (`pull.py` ≈ :218, `tieout`).
- [ ] R9 Sales block for a quarterly filer: a month whose IFF (India Compliance's GSTR-1 log for that month, filed) is filed blocks like a filed GSTR-1 (check how IC logs IFF; `sales/block.py` ≈ :34).
- [ ] R10 QRMP interest: interest for a quarterly filer carries a note that monthly deposits (PMT-06) by the 25th are not known and the interest shown is the most it can be; L3 for a quarterly filer is amber, not red.
- [ ] R11 GSTR-9 Tables 10/11/14: an amendment filed in the next year's return of a next-year document is not this year's (only amendments of this year's documents) (`annual/gstr9.py` ≈ :306-310).
- [ ] R12 Rule 42 exempt value includes outward supplies on which the recipient pays tax under reverse charge (Explanation to s.17(3)); find how India Compliance marks them on Sales Invoice (is_reverse_charge) and add them.
- [ ] R13 Claim-all-ready (`views.py` ≈ :354) starts at the start period, as the Ready tab and close step 6 do.
- [ ] R14 `pull.pull`: each step in its own savepoint (a failed step rolls back its own writes, the others stay); D1 / D2 not raised for months before the GSTIN's registration date (India Compliance GSTIN doctype `registration_date`, if present).
- [ ] Full suite green, leak check, GGIL smoke.

## Frontend (one agent, `frontend/`, build committed; runs alongside Backend A)

- [ ] F1 Month close: picking a period (dropdown or ‹ ›) stays on it (the quarter-redirect effect in `pages/gst/Close.tsx` must run only when `data` was loaded for the `asked` key — today it runs on the previous period's data and snaps back); default period = the oldest period with an open step for that GSTIN (from next_actions), else the open one.
- [ ] F2 Overview: verdict on top (summary + lines with links); next actions grouped by period, oldest overdue first, each headed by its own return/step title (a GSTR-1 action is not headed "GSTR-3B …"), due date and an "overdue" badge.
- [ ] F3 Money everywhere with ₹ and Indian grouping (Month close Summary showed 70241.63 / 3550566.82).
- [ ] F4 Step count text matches the steps shown ("3 of 6 steps" over 8 visible); stable step numbers.
- [ ] F5 Every issue code shown with its title (tooltip / inline) from `boot.codes`; short help for RD - B2B, 4A OTH, Tie-out, Filed – no data, Desk.
- [ ] F6 "Status not known" rendered amber with "Fetch on Portal data"; never "late".
- [ ] F7 Data missing / Portal data with pulls off: say pulls are off, who can turn them on, link to `boot.settings_route`; never only disabled buttons.
- [ ] F8 GSTR-1 period not worked out: "Not worked out yet" (not "Nothing in this period"); GSTR-3B period with nothing posted: a note saying so instead of bare zeros.
- [ ] F9 Suppliers / Annual: null counts read "not known"; Claims column "IC claim period" → "ITC Claim Period"; no copy sending users to India Compliance's tools for what the app does (IMS & matching, Portal data).
- [ ] F10 GSTR-3B: show `warnings` above "Figures to file".
- [ ] typecheck, build, browser check on GGIL read-only (light / dark, 375 px), commit build.
