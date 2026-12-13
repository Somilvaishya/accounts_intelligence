---
name: intercompany-reconciliation
description: "Reconcile what the group companies of an Indian group recorded about each other in Accounts Intelligence (the non-GST side): pair dashboard, the lines of one pair, open items and their reviews, manual matches, transfers between a company's own branches, related-party transactions and sync health. Use it when a user asks whether two group companies' books agree, what is open between them, who owes whom, or why a balance differs. Reads freely; a match, an unmatch or a review is saved only on the user's explicit yes."
license: MIT
metadata:
  app: accounts_intelligence
  writes: "only with the user's explicit yes"
---

# Inter-company reconciliation

Call each method with the MCP tool `call_method`, method = the full dotted path, args = a JSON object.
It runs on the group server: the site in Server mode, where the company sites send their documents. On a
company site the answers are empty. Who may call: Accounts Intelligence User or Manager, System Manager.

Arguments: `a`, `b` are group companies' PANs (10 characters, e.g. `"AAACA1234A"`), taken from the
dashboard's `pairs[].a.pan` / `pairs[].b.pan`. Dates are `"YYYY-MM-DD"`; `from_date` and `to_date` are
optional and default to the whole synced history (only then is `summary.unexplained` worked out).

## Read (GET, writes nothing)

1. `accounts_intelligence.reconcile.dashboard` `{from_date?, to_date?}`: every pair with its `summary`,
   `loans`, the group's `months` and `ageing`, `sync` health and `internal` (branch transfers).
2. `accounts_intelligence.reconcile.pair` `{a, b, from_date?, to_date?}`: every line of one pair, its
   `balance` `{a, b, difference, as_of}`, `broken_matches` and `loans` `{a, b}`.
3. `accounts_intelligence.open_items.items` `{from_date?, to_date?}`: every open line of every pair,
   largest difference first, with `pair`, `age` (days), `review`; plus `users` who can be assigned.
4. `accounts_intelligence.internal_transfers.transfers` `{}`: goods sent between one company's own branches
   (through BNS) that need a look: Not received, Amount differs, Check party, Not dispatched.
5. `accounts_intelligence.rpt.report` `{from_date?, to_date?, company?}`: related-party transactions per
   company and party (sales, purchases, received, paid, journals, accounts, closing `balance`). Default
   period: this financial year (from 1 April) to today. `company` is a PAN.
6. `accounts_intelligence.health.sites` `{}`: each company site's sync `state` (Healthy, Late, Never synced,
   Disabled, Pending, Revoked), last sync and `warnings`. Check it first when figures look stale or missing.

## How to read a line

Each line: `kind` (`Invoice` or `Money`), `status`, `date`, `a` / `b` (the first document on each side:
`{doctype, name, date, party, amount, bill_no, ...}` or null), `difference`, `key`, `review`.

- `matched`: both sides agree. Invoices: the buyer's bill number names the seller's invoice, or the one sale
  of the same date and amount; within 1 rupee. Money: a payment and a receipt cancel within 1 rupee and 3 days.
- `amount_differs`: the invoices pair, but differ by more than 1 rupee.
- `date_differs`: same amount, different posting dates.
- `only_a` / `only_b`: only company a (or b) booked it.
- A line with `match` was reconciled by hand (`a_docs`, `b_docs` list all its documents).
- `summary.unexplained`: the balance difference no synced document explains (documents before the sync
  start date, or a party not matched by PAN).
- `loans.to_move`: money paid or received beyond the invoices (FIFO knock-off): it belongs in a loan
  account, in that company's books, as of today.
- An `Explained` review still counts as open: the books still differ.

## Writes (POST): only after the user says yes to that exact call

Show what will be saved and ask first. Never call these on your own initiative.

- `accounts_intelligence.open_items.review` `{a, b, key, status, assigned_to?, reason?, note?}`: saves
  who looks into one open line and why it differs. `status`: `Open`, `In progress`, `Explained`.
  `reason`: `Timing difference`, `Booked under another party`, `Will be booked`, `Disputed`,
  `Not an inter-company transaction`, `Other`. `assigned_to`: a name from `items().users`.
- `accounts_intelligence.reconcile.match` `{a, b, documents, note}`: reconciles open documents by hand.
  `documents` is a list (or its JSON string) of `{entity, doctype, name}`, at most 50, from both companies,
  all invoices (one company's sales with the other's purchases) or all payments and journals, totals
  agreeing within 1 rupee. `note` is required (why they belong together). Returns `{name}`.
- `accounts_intelligence.reconcile.unmatch` `{name}`: undoes a manual match (`line.match.name`); its
  documents are matched automatically again, or open.

None of these change either company's books: the fix for a real difference is an entry on the company
site. In Frappe Flow, the agent "Inter-company Assistant" reads the same figures through its tools
(`accounts_intelligence/intercompany_*`); outside Flow, read the methods above.

Not for agents: `accounts_intelligence.api.*` (signed site-to-site calls) and `accounts_intelligence.auth.admin.*`
(connecting, approving and revoking sites, keys): leave those to a person on the settings form.
