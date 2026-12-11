# GST Claim Register — Milestone 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI's own ITC claim register on every bill, tightly coupled to IC's `itc_claim_period`, with the step chain, the claim / IMS blocks and the opening register — backend only, fully tested.

**Architecture:** New package `accounts_intelligence/gst/` (soft dependency on India Compliance: every entry point returns early when IC is not installed or GST control is off). One check module (`chain.py`) used by the claim function, the bill hooks and the IMS overrides. One write function (`register._write`) is the only place that changes register fields and `itc_claim_period`. IC's automatic moves are filtered by wrapping `itc_claim._bulk_update`.

**Tech Stack:** Frappe v16 / ERPNext v16, India Compliance 16.10.1, Python 3, `frappe.qb`, Frappe IntegrationTestCase on `test.localhost`.

**Spec:** `docs/superpowers/specs/2026-12-11-gst-itc-claim-control-design.md` (sections 5, 7, 11, 14). Later milestones get their own plans: M2 red list + missing-data panel; M3 GST Period record, tie-out and lock; M4 portal pulls; M5 SPA pages, section switch and group sync.

## Global Constraints

- Periods are strings `MMYYYY`; compare only through `periods.key()` (`YYYYMM`), never as raw strings.
- Unclaimed mirror value is exactly `"Deferred"` (IC's `ITC_CLAIM_PERIOD_DEFERRED`).
- Register field names: `ai_itc_status` (`Unclaimed` / `Claimed` / `Not claimable`), `ai_itc_claimed_in`, `ai_itc_claim_source` (`Claim` / `Opening (IC)`), `ai_itc_defer_reason`, `ai_itc_defer_note`. All `no_copy`, `allow_on_submit`; status, period and source `read_only`.
- Defer reasons, verbatim: `Awaiting portal`, `Goods/services not received – Sec 16(2)(b)`, `Payment pending over 180 days – Rule 37`, `Disputed / supplier to issue CN`, `Supplier to amend`, `Other`.
- Supported doctypes: `Purchase Invoice`, `Bill of Entry`, `ISD Recipient Invoice`.
- Amounts: per head (`igst`, `cgst`, `sgst`, `cess` where cess = `cess_amount + cess_non_advol_amount`), from items with `is_ineligible_for_itc = 0`; tolerance ₹1 per head; never float equality.
- Never call a GSTN API in tests or on `ggil.localhost` / `erp16.localhost`; mock IC upload functions.
- Every refusal message names the step, the document and what to do first.
- Code style: tabs, as the rest of the app; docstrings in plain English like existing modules.

## Review Focus

1. A bill amended after cancel (`amended_from`) must start Unclaimed, not inherit the claim — test in Task 6.
2. IC's own IMS Accept on a controlled bill must not claim it (period stays `Deferred`) while a non-controlled bill (other company / GST control off) still moves — test in Task 7.
3. Bulk claim of a mix of passing and failing bills claims the passing ones and lists every refusal; nothing half-written for a refused bill — test in Task 5.
4. Editing `itc_claim_period` to an invalid value (`"13-2026"`, a locked period, a period before posting month for RCM) fails the save with the reason and leaves both fields unchanged — test in Task 6.
5. The `_bulk_update` wrap applied twice (two requests in one worker) must not double-wrap — test in Task 7.

---

### Task 1: Package skeleton, settings, custom fields, install on test site

**Files:**
- Create: `accounts_intelligence/gst/__init__.py`, `accounts_intelligence/gst/fields.py`
- Modify: `accounts_intelligence/hooks.py` (after_install / after_migrate / before_uninstall lists), `accounts_intelligence/accounts_intelligence/doctype/accounts_intelligence_settings/accounts_intelligence_settings.json` (new "GST" section)
- Test: `accounts_intelligence/tests/test_gst_fields.py`

**Interfaces:**
- Produces: `gst.ic_installed() -> bool`; `gst.enabled() -> bool` (IC installed and setting `gst_enabled`); `gst.site_company() -> str | None` (first key of `sync.client.own_companies()[0]`, else None); `gst.company_gstins(company) -> list[str]` (IC `get_gstin_list`); `gst.start_period() -> str` (setting `gst_start_period`, default `"04" + FY start year`); `gst.tolerance() -> float` (default 1.0); constants `DOCTYPES`, `DEFERRED = "Deferred"`, `STATUS_UNCLAIMED/CLAIMED/NOT_CLAIMABLE`, `SOURCE_CLAIM/OPENING`, `DEFER_REASONS`; `fields.setup()`, `fields.remove()`.
- Settings fields: `gst_section` (Section Break "GST"), `gst_enabled` (Check), `gst_start_period` (Data, MMYYYY), `gst_tolerance` (Currency, default 1), `gst_16_4_amber_days` (Int, default 30).

- [ ] **Step 1:** Install AI on the test site: `bench --site test.localhost install-app accounts_intelligence` → `list-apps` shows it after india_compliance.
- [ ] **Step 2: Write failing tests** `test_fields_exist_on_all_three_doctypes` (each fieldname in each doctype meta, `no_copy == 1`, status/period/source `read_only == 1`), `test_defer_reason_options_verbatim`, `test_setup_is_idempotent` (call twice, one Custom Field per name), `test_ai_hooks_run_after_ic` (`frappe.get_hooks("doc_events")["Purchase Invoice"]["validate"]` lists IC's function before ours — added in Task 6, so this test lands there), `test_start_period_default` (setting empty → `"04" + str(FY start year of today)`).
- [ ] **Step 3:** Run `bench --site test.localhost run-tests --app accounts_intelligence --module accounts_intelligence.tests.test_gst_fields` → FAIL (module missing).
- [ ] **Step 4:** Implement; `fields.setup()` creates fields only when `ic_installed()`, removes them otherwise (Account-field pattern in `account.py`); section break `ai_itc_section` "ITC claim (Accounts Intelligence)" inserted after `itc_claim_period`.
- [ ] **Step 5:** `bench --site test.localhost migrate` then rerun tests → PASS.
- [ ] **Step 6:** Commit `feat(gst): register fields and GST settings`.

### Task 2: Periods

**Files:**
- Create: `accounts_intelligence/gst/periods.py`
- Test: `accounts_intelligence/tests/test_gst_periods.py`

**Interfaces:**
- Produces: `period_of(date) -> str`; `key(p) -> str`; `shift(p, months: int) -> str`; `is_quarterly(gstin, p) -> bool` (any `GST Return Log` of that GSTIN in p's FY with `filing_preference == "Quarterly"`); `return_period(gstin, p) -> str` (quarter-end month for quarterly, else p); `filed_periods(gstin) -> set[str]` (IC `GST Return Log` GSTR3B `Filed`); `is_filed(gstin, p) -> bool`; `deadline_16_4(posting_date) -> str` (IC `_get_section_16_4_deadline`); `latest_open_period(today=None) -> str` (month of today); `is_valid(p) -> bool`.

- [ ] **Step 1: Write failing tests** `test_key_orders_across_years` (`key("122025") < key("012026")`), `test_shift` (`shift("012026", -1) == "122025"`, `shift("112026", 2) == "012027"`), `test_return_period_monthly_and_quarterly` (insert a `GST Return Log` with `filing_preference="Quarterly"` for 2026-27 → `return_period(g, "052026") == "062026"`; without it → `"052026"`), `test_filed_periods_reads_ic_log`, `test_is_valid` (`"132026"`, `"Deferred"`, `""` false; `"012026"` true), `test_deadline_16_4` (`"2026-05-10"` → `"112027"`).
- [ ] **Step 2:** Run module → FAIL.
- [ ] **Step 3:** Implement (reuse IC `format_period`, `_get_section_16_4_deadline`).
- [ ] **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): period helpers`.

### Task 3: Bill classes and ITC amounts

**Files:**
- Create: `accounts_intelligence/gst/bills.py`
- Test: `accounts_intelligence/tests/test_gst_bills.py`

**Interfaces:**
- Produces: class constants `RD_B2B, RD_SEZ, IMPORTS, ISD, RCM_IMPORT_SERVICE, RCM_REGISTERED, RCM_UNREGISTERED, POS_RESTRICTED, NO_ITC`; `CLAIMABLE = {RD_B2B, RD_SEZ, IMPORTS, ISD, RCM_IMPORT_SERVICE, RCM_REGISTERED, RCM_UNREGISTERED}`; `load(doctype, names) -> dict[str, frappe._dict]` (one query per doctype: name, docstatus, company, company_gstin, posting_date, is_opening, itc_claim_period, register fields, and for PI gst_category, is_reverse_charge, is_return, return_against, ineligibility_reason, itc_classification, supplier_gstin; plus `itc` = `{"igst","cgst","sgst","cess"}` from eligible items, `cls`, `row_3b`); `classify(doctype, bill) -> str` (rule order of spec 5.1); `row_3b(doctype, bill) -> str` (`IMPG/IMPS/ISRC/ISD/OTH`, from PI `itc_classification`; BoE → IMPG; ISD → ISD); `is_controlled(doctype, bill) -> bool` (`gst.enabled()`, `bill.company == gst.site_company()`, `bill.is_opening != "Yes"`, `bill.cls in CLAIMABLE`).
- ISD Recipient Invoice amounts come from its `taxes` table (`ISD Tax Item`); the implementer reads that doctype's JSON for the head and amount fields.

- [ ] **Step 1: Write failing tests** with IC helpers (`india_compliance.gst_india.utils.tests.create_purchase_invoice`, company `_Test Indian Registered Company`, set as global default company in `setUpClass`): `test_registered_in_state_is_rd_b2b_with_cgst_sgst` (`is_in_state=1`, rate 9 on 100 → cgst 9, sgst 9, igst 0, row OTH), `test_composition_supplier_is_no_itc`, `test_unregistered_supplier_without_rcm_is_no_itc`, `test_rcm_registered_is_rcm_registered_row_isrc` (`is_reverse_charge=1, is_in_state_rcm=1`), `test_overseas_service_rcm_is_import_service_row_imps` (`_Test Foreign Supplier`), `test_pos_restricted_is_not_claimable`, `test_ineligible_item_excluded_from_itc` (one item `is_ineligible_for_itc=1`), `test_return_bill_amounts_negative`, `test_bill_of_entry_is_imports_row_impg` (IC `create_boe` helper from `test_purchase_reconciliation_tool`), `test_other_company_not_controlled`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): bill classes and ITC amounts`.

### Task 4: The chain (checks)

**Files:**
- Create: `accounts_intelligence/gst/chain.py`
- Test: `accounts_intelligence/tests/test_gst_chain.py`

**Interfaces:**
- Consumes: `bills.load`, `periods.*`.
- Produces: `inward_for(doctype, names) -> dict[str, frappe._dict]` (linked `GST Inward Supply` row per bill: name, ims_action, previous_ims_action, is_downloaded_from_2b, is_downloaded_from_ims, return_period_2b, itc_availability, classification, igst/cgst/sgst/cess); `steps(doctype, bill, inward, period) -> list[dict]` (`[{"step": 1..4, "ok": bool, "why": str}]`, spec 5.2); `claim_refusal(doctype, bill, inward, period) -> str | None` (spec B1, first failing rule, message with what to do first); `unclaim_refusal(bill) -> str | None` (locked period); `is_locked(gstin, period) -> bool` (M1: `key(period) < key(start_period())`; M3 adds tie-out lock here).
- B1 rule order: invalid period → locked / before start → later than `latest_open_period()` → bill cancelled / draft → already claimed → not claimable class → RD-B2B steps ①–④ (Rejected / Pending named explicitly) → 2B step for Imports / ISD / SEZ → RCM period before posting month → past `deadline_16_4`.
- Step ④ accepts `return_period_2b` earlier than P only when `ai_itc_defer_reason` is set and not `Awaiting portal`.

- [ ] **Step 1: Write failing tests** (IC `create_gst_inward_supply` helper, linked with `link_doctype/link_name`): `test_unmatched_b2b_refused_step_1`, `test_no_action_refused_step_2`, `test_accepted_not_uploaded_refused_step_3` (`ims_action="Accepted"`, `previous_ims_action="No Action"`, not in 2B), `test_rejected_refused_by_name`, `test_pending_refused_by_name`, `test_in_2b_of_later_period_refused_step_4`, `test_in_2b_earlier_needs_defer_reason` (refused without reason, allowed with `Supplier to amend`, refused with `Awaiting portal`), `test_itc_availability_no_refused`, `test_full_chain_allowed`, `test_never_in_ims_but_in_2b_allowed` (`is_downloaded_from_ims=0`, in 2B), `test_rcm_before_posting_month_refused_and_from_posting_month_allowed`, `test_past_16_4_refused`, `test_before_start_period_refused`, `test_future_period_refused`, `test_messages_name_step_and_document`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): claim chain checks`.

### Task 5: Register writes and GST Log

**Files:**
- Create: `accounts_intelligence/gst/register.py`; doctype `accounts_intelligence/accounts_intelligence/doctype/accounts_intelligence_gst_log/` (json, py, `__init__.py`)
- Test: `accounts_intelligence/tests/test_gst_register.py`

**Interfaces:**
- Consumes: `chain.claim_refusal`, `chain.unclaim_refusal`, `chain.inward_for`, `bills.load`.
- Produces: `claim(doctype: str, names: list[str], period: str, source: str = SOURCE_CLAIM) -> dict` (`{"claimed": [names], "refused": {name: reason}}`); `unclaim(doctype, names) -> dict` (same shape); `set_defer(doctype, name, reason, note=None)` (refuses on a Claimed bill and for a reason not in `DEFER_REASONS`; `Other` needs a note); `mirror(status, claimed_in) -> str | None` (`Claimed` → period, `Unclaimed` → `DEFERRED`, else None); `log(action, doctype, names, period, result, message)`; `_write(doctype, names, status, claimed_in, source, action)` — the only writer: sets the three register fields and `itc_claim_period` via `frappe.db.set_value(..., update_modified=True)` under `frappe.flags.ai_gst_writing = True`, adds one Info comment per bill (`"ITC claimed in {period} (Accounts Intelligence)"` / `"ITC unclaimed (Accounts Intelligence)"`), inserts one GST Log row.
- GST Log doctype fields: `action` (Select: Claim / Unclaim / Defer / Opening / Sweep / Blocked / IMS), `reference_doctype` (Link DocType), `documents` (Long Text JSON list), `period` (Data), `result` (Select: Done / Refused / Partly done), `message` (Small Text), `user` (Link User). Permissions: read for System Manager, Accounts Manager; rows created only from code.
- Permission: `claim`/`unclaim`/`set_defer` check `frappe.has_permission(doctype, "submit")` on each bill — whitelisted endpoints also check roles (M5).

- [ ] **Step 1: Write failing tests** `test_claim_sets_register_and_itc_claim_period`, `test_unclaim_sets_deferred`, `test_bulk_claim_partial` (3 bills, 1 refused → 2 claimed, 1 refusal reason, refused bill's fields unchanged), `test_claim_twice_refused`, `test_one_log_row_per_call_with_documents`, `test_comment_added_per_bill`, `test_defer_refused_on_claimed`, `test_defer_other_needs_note`, `test_mirror_values`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): register writes and GST log`.

### Task 6: Bill hooks (submit, form edit of itc_claim_period, cancel, amend)

**Files:**
- Create: `accounts_intelligence/gst/bill_hooks.py`
- Modify: `accounts_intelligence/hooks.py` (`doc_events` for the three doctypes: `validate`, `before_update_after_submit`, `on_cancel`)
- Test: `accounts_intelligence/tests/test_gst_bill_hooks.py`

**Interfaces:**
- Consumes: `bills.classify`, `bills.is_controlled`, `chain.claim_refusal`, `chain.unclaim_refusal`, `register.mirror`, `register.log`, `register._write`.
- Produces: `validate(doc, method=None)`; `before_update_after_submit(doc, method=None)`; `on_cancel(doc, method=None)`.
- `validate`: not controlled → set `ai_itc_status` (`Not claimable` for those classes, leave others) and return; controlled draft or submit → status `Unclaimed`, claimed_in / source empty, `itc_claim_period = "Deferred"`.
- `before_update_after_submit`: register fields changed without `frappe.flags.ai_gst_writing` → throw; `itc_claim_period` changed on a controlled bill → `"Deferred"` = unclaim (needs `unclaim_refusal` None), valid period = claim (needs `claim_refusal` None; quarterly mapped via `return_period`), anything else → throw; on success set register fields on `doc` and log.
- `on_cancel`: claimed in an unlocked period → `register._write(... Unclaimed ...)`; locked → leave (red R12 in M2).

- [ ] **Step 1: Write failing tests** `test_ai_hooks_run_after_ic`, `test_submit_controlled_bill_is_unclaimed_and_deferred`, `test_draft_save_sets_deferred`, `test_not_claimable_keeps_ic_period` (composition supplier: `itc_claim_period` = posting month, status `Not claimable`), `test_edit_itc_claim_period_claims_when_chain_passes`, `test_edit_itc_claim_period_refused_when_chain_fails` (save throws; both fields unchanged in DB), `test_edit_to_deferred_unclaims`, `test_edit_to_garbage_refused` (`"13-2026"`), `test_direct_register_edit_refused` (set `ai_itc_status="Claimed"` and save → throws), `test_cancel_unclaims_in_unlocked_period`, `test_amended_bill_starts_unclaimed` (claim, cancel, `frappe.copy_doc` amend, submit → Unclaimed / Deferred), `test_hooks_noop_when_disabled` (setting off → IC's posting-month period kept).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): bill hooks couple itc_claim_period to the register`.

### Task 7: Coupling — filter IC's automatic moves, sweep

**Files:**
- Create: `accounts_intelligence/gst/coupling.py`
- Modify: `accounts_intelligence/hooks.py` (`before_request`, `before_job`, `scheduler_events` cron `*/10 * * * *` → `coupling.scheduled_sweep`)
- Test: `accounts_intelligence/tests/test_gst_coupling.py`

**Interfaces:**
- Consumes: `bills.load`, `bills.is_controlled`, `register.mirror`, `register._write`, `chain.is_locked`.
- Produces: `install() -> bool` (idempotent: marks the wrapper with attribute `_ai_gst_wrapped = True`; returns False and logs an Error Log if `itc_claim._bulk_update` is missing or its parameters are not `(updates, doctype, source)`); `is_active() -> bool`; `_filtered_bulk_update(updates, doctype, source)` (drops controlled bills, calls the original with the rest; on an error of ours, calls the original unchanged and logs); `sweep(gstin: str | None = None) -> dict` (`{"fixed": [names], "locked_drift": [names]}`; fixes unlocked drift via `_write(action="Sweep")`); `scheduled_sweep()` (runs only when `gst.enabled()`).

- [ ] **Step 1: Write failing tests** `test_install_is_idempotent` (call twice → original reachable once, attribute set), `test_ic_match_leaves_controlled_bill_alone` (IC `set_itc_claim_period_on_match` for a controlled bill → still `Deferred`, no IC comment), `test_ic_ims_accept_leaves_controlled_bill_alone` (IC `set_itc_claim_period_on_ims_action(..., "Accepted", "052026")`), `test_ic_moves_non_controlled_bill` (GST control off → IC's period applied), `test_sweep_fixes_unlocked_drift` (raw `frappe.db.set_value` to a period on an unclaimed bill → sweep → `Deferred`, listed in `fixed`, log row), `test_sweep_reports_locked_drift_without_change` (bill claimed before start period, raw-edit → listed in `locked_drift`, value unchanged), `test_is_active_false_when_signature_differs`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): filter IC claim-period moves for controlled bills`.

### Task 8: IMS blocks (action save, upload, reupload, reset)

**Files:**
- Create: `accounts_intelligence/gst/ims_guard.py`
- Modify: `accounts_intelligence/hooks.py` (`override_doctype_class = {"GST Invoice Management System": "accounts_intelligence.gst.ims_guard.GuardedIMS"}`; `override_whitelisted_methods` adds IC's `india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system.save_invoices`, `.sync_with_gstn_and_reupload`, `.reset_invoices` → our wrappers; keep the existing `get_password` entry)
- Test: `accounts_intelligence/tests/test_gst_ims_guard.py`

**Interfaces:**
- Consumes: `bills.load`, register status fields, `periods.is_filed`.
- Produces: `ims_refusals(inward_names: list[str], action: str, ims_period: str | None) -> dict[str, str]`; `class GuardedIMS(GSTInvoiceManagementSystem)` with `update_action(self, invoice_names, action, declared_overrides=None)` that throws when `ims_refusals` is non-empty, else returns `super().update_action(...)`; `save_invoices(company_gstin)`, `sync_with_gstn_and_reupload(company_gstin)`, `reset_invoices(company_gstin)` — each recomputes refusals for the GSTIN's rows pending upload (`ims_action != previous_ims_action`) and throws the whole list, else calls IC's original unchanged. When `gst.enabled()` is False every wrapper falls through to IC.
- Refused: `Rejected`/`Pending` on classification `B2B`, `B2B-DN`/`CDNR` rows linked to a bill with `ai_itc_status == "Claimed"` ("Unclaim {bill} first, then reject"); any action with `ims_period` already filed. Amendment classifications pass.

- [ ] **Step 1: Write failing tests** `test_reject_of_claimed_bill_refused`, `test_pending_of_claimed_bill_refused`, `test_accept_allowed`, `test_reject_of_unclaimed_bill_allowed_and_ic_runs` (row `ims_action == "Rejected"` after), `test_amendment_row_not_blocked`, `test_filed_ims_period_refused`, `test_upload_refused_lists_rows` (patch IC `save_ims_invoices` with a mock; assert not called and message lists rows), `test_upload_allowed_calls_ic` (mock called once), `test_reupload_and_reset_guarded`, `test_override_registered` (`frappe.get_doc("GST Invoice Management System")` is a `GuardedIMS`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): block IMS actions and uploads that break the chain`.

### Task 9: Opening register on first enable

**Files:**
- Create: `accounts_intelligence/gst/opening.py`
- Modify: `accounts_intelligence/accounts_intelligence/doctype/accounts_intelligence_settings/accounts_intelligence_settings.py` (on `gst_enabled` turning on: `frappe.enqueue(opening.run, queue="long", now=frappe.flags.in_test)`; validate `gst_start_period` with `periods.is_valid`)
- Test: `accounts_intelligence/tests/test_gst_opening.py`

**Interfaces:**
- Consumes: `bills.load`, `periods.filed_periods`, `periods.return_period`, `register._write`.
- Produces: `run(company: str | None = None) -> dict` (`{"claimed": n, "unclaimed": n, "not_claimable": n}`), batched 500 bills per write, idempotent (bills already carrying `ai_itc_status` are skipped).
- Rule: controlled bill whose IC `itc_claim_period` is in `filed_periods(company_gstin)` (after `return_period` mapping) → Claimed in it, source `Opening (IC)`; other controlled bills → Unclaimed (mirror `Deferred`); not claimable → status only.

- [ ] **Step 1: Write failing tests** `test_filed_period_becomes_opening_claim`, `test_unfiled_period_becomes_unclaimed_deferred`, `test_not_claimable_status_only`, `test_rerun_changes_nothing`, `test_enable_setting_runs_opening`, `test_invalid_start_period_refused`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5:** Commit `feat(gst): opening register from IC's filed claim periods`.

### Task 10: Whole-suite run, GGIL dry run, review, push

- [ ] **Step 1:** `bench --site test.localhost run-tests --app accounts_intelligence` → all GST tests pass; existing AI tests pass unchanged.
- [ ] **Step 2:** IC's own claim tests with AI installed: `bench --site test.localhost run-tests --module india_compliance.gst_india.utils.test_itc_claim` → PASS (any failure that also fails without AI is recorded as pre-existing).
- [ ] **Step 3:** Install AI on `ggil.localhost` (pulls stay off; no GSTN call), set GST start period `042026`, enable → opening runs. Independent SQL (scratchpad) recomputes opening-claimed count and ITC per head per GSTIN × period, unclaimed and not-claimable counts; must equal the register to the paisa.
- [ ] **Step 4:** On GGIL, claim one ready bill and one blocked bill from `bench console`; confirm the refusal text and that `itc_claim_period` follows.
- [ ] **Step 5:** Fresh reviewer agent reviews the branch diff; fix or answer every finding.
- [ ] **Step 6:** Push `development` to `origin` (fork).
