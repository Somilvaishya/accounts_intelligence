# Accounts Intelligence

Group-level accounting intelligence for a group of companies that runs **one ERPNext site per company**.

Each company site (a **client**) sends its accounting facts to one group site (the **server**). The server matches them across companies and shows the finance head where the books disagree. For example, company A booked a sale to company B, but B never booked the matching purchase.

Works on **Frappe / ERPNext v15 and v16**, and runs on Frappe Cloud with no infrastructure changes.

## Status

| Part | Status |
|---|---|
| Site-to-site authentication and settings | **Built and tested** |
| Sending accounting data from clients to the server | **Built and tested** |
| Inter-company reconciliation: invoices, payments and balances | **Built and tested** |
| Reconciliation frontend at `/intelligence` on the server | **Built** |
| Related-party transactions (RPT) report and register | **Built and tested** |
| Open items work queue: assign, explain, ask AI | **Built and tested** |
| Sync health: site states, warnings and activity | **Built and tested** |
| Assistant: questions about the reconciliation, using the AI Interface app | **Built and tested** |

The rest of this README describes what is built today: the trust layer every later part relies on, the data sync that runs over it, and the reconciliation that reads the synced data.

## How authentication works

There are **no integration users, no API keys and no shared secrets**. The only thing an administrator configures on the server is a whitelist of client site URLs.

- **Every site has its own Ed25519 key pair.** It is created on the site's first save of the settings. The private key is stored encrypted in a Password field and never leaves the site. Only the public key and its fingerprint are shared.
- **The server stores only public keys.** Even a full copy of the server's database cannot be used to send data as a client.
- **Connecting a client proves who owns the URL.**
  1. The client reads the server's public key and pins it. If the key ever changes, the client stops.
  2. The client sends a connect request signed with its own key.
  3. The server checks the URL is on its whitelist, then fetches the key published at that URL itself and requires an exact match.
  4. An administrator compares the fingerprints shown on both sites and approves the site.
- **Every request after that is signed.** The signature covers the method, path, target server, sending site, a timestamp, a single-use nonce and the SHA-256 of the body. The server refuses a request if any of these is wrong:
  - the site isn't whitelisted, enabled and Active;
  - the signature doesn't match the site's stored key;
  - the timestamp is more than 5 minutes off;
  - the nonce has been used before (checked atomically in Redis).
- **Replies are signed too.** Each reply is bound to the request's nonce, so the client can verify that it came from the pinned server key and belongs to that request.
- **Every rejection looks the same.** The caller always gets HTTP 401 `not_authorised`. The real reason is written only to the **Accounts Intelligence Auth Log** on the server, which keeps refusals and other events for 180 days. Routine successes are kept short: an accepted ping is not logged (the site row's Last Seen records it), and accepted sync calls are cleared after 7 days by a daily job.
- **HTTPS only in production.** Plain `http://` is accepted only when the "Allow Plain HTTP (Testing Only)" switch is on **and** the bench is in developer mode.
- **Public addresses only.** Before calling another site, a site resolves its address and refuses it if it points to a private, loopback or other internal IP, so a client that controls its own DNS cannot point the server at its internal network. Local testing on 127.0.0.1 or localhost is allowed under the same conditions as plain HTTP.

A captured request cannot be altered, replayed, or sent to another server or endpoint.

### Replacing keys

- **Rotate Key (client, while connected).** The client creates a new key pair and sends `rotate_key`, signed with its current key. The request carries the new public key and a statement signed by the new key. That statement binds the new key to the old key, the site and this request's nonce. The server switches to the new key only when all three hold:
  - the request is signed with the current key;
  - the new key signed the statement;
  - the client's own URL publishes the new key as its `next_public_key`.

  Someone who stole only the old private key cannot pass the last check. The site stays approved. If the reply is lost, clicking Rotate Key again checks whether the server already switched, finishes the rotation if it did, and otherwise starts a new one. It never discards a new key the server may already hold.
- **Regenerate Key (either side).** Replaces the key pair outright, for when the private key may be known to someone else.
  - On a client, the server must reset that site's row and approve it again.
  - On the server, each client resets its connection and connects again after checking the new fingerprint. Client approvals stay valid.

### Protocol AI1: request headers

| Header | Content |
|---|---|
| `X-AI-Site` | Sender's canonical URL; must match a whitelisted row exactly |
| `X-AI-Key` | SHA-256 of the sender's public key |
| `X-AI-Timestamp` | Unix seconds, accepted within ±300 s |
| `X-AI-Nonce` | 32 hex characters, single use |
| `X-AI-Signature` | Base64 Ed25519 signature over the canonical string |

The signed canonical string:

```
AI1
POST
/api/method/accounts_intelligence.api.<method>
<server URL>
<sending site URL>
<timestamp>
<nonce>
<sha256 of the raw body>
```

### Endpoints

| Endpoint | Method | Authentication | Rate limit per IP |
|---|---|---|---|
| `accounts_intelligence.api.identity` | GET | None (public data only) | 30 / min |
| `accounts_intelligence.api.connect` | POST | Signature and URL ownership check | 10 / min |
| `accounts_intelligence.api.ping` | POST | Signature from an Active site | 60 / min |
| `accounts_intelligence.api.rotate_key` | POST | Signature with the current key, proof from the new key, and the new key published at the site URL | 10 / min |
| `accounts_intelligence.api.sync_config` | POST | Signature from an Active site | 30 / min |
| `accounts_intelligence.api.sync` | POST | Signature from an Active site | 300 / min |

Besides the per-IP limit, every endpoint except identity has a budget per minute (connect 60, ping 600, rotate_key 60, sync_config 120, sync 1,200). Each verified site has its own budget, and refused requests share one; past it they get HTTP 429 and are not logged. A flood of bad requests therefore cannot block the sites that sign correctly.

The buttons on the settings form call `accounts_intelligence.auth.admin.*` and need the System Manager or Accounts Intelligence Manager role.

## How data sync works

Each client sends the **headers** of its documents with **other group companies** to the server. Nothing else leaves the site: no line items, no attachments, no documents with outside customers or suppliers, and nothing is written to file storage on either side.

**What is sent**

| Data | Fields |
|---|---|
| Sales Invoice, Purchase Invoice, Payment Entry (submitted or cancelled) | company, document, posting date, party, PAN of the counterparty, grand total, net total, tax, currency, total in company currency, return and cancelled flags, supplier invoice no, payment type, reference no |
| Journal Entry | one row per entry and watched party, with the net amount in company currency |
| Account Entry | one row per voucher (any type) and ledger account marked **Is Related Party**, with the net debit in company currency and the voucher type as its reference |
| Balance with each group company and related party | sent only on the days it changes; includes the balance of its related-party accounts |

**How group companies are found.** Each company is identified by its PAN, which every one of its GSTINs contains. A site represents one company: the **Default Company** in Global Defaults, or the only company on the site. On every run the client registers that company with the server, and the server answers with the **watch list**: the PAN of every group company, and of every party in the related-party register that is related to this company. The client then sends only documents whose customer or supplier has one of those PANs, read from the party's `pan`, `gstin` (India Compliance) or `tax_id` field, or from the GSTIN on one of its addresses.
- A party with the site's own PAN is the company itself under another GSTIN, so its documents are not sent.
- A party is never matched by name. One named like a group company but without its PAN or GSTIN is listed in **Last Sync Result**, so it can be fixed.

**Related parties at account level.** Some dealings never name a customer or supplier: a director's loan account, rent or remuneration booked to an account, an inter-company loan. The app adds two fields to ERPNext's **Account** on every site: **Is Related Party** and, once it is ticked, **Related Party PAN** (a GSTIN is accepted and turned into the PAN; a group account is refused).
- If the PAN is a group company or in the related-party register, the site sends every voucher on that account as an **Account Entry**, read from the GL Entry table, so it covers journal entries, invoices, payments and payroll alike. Otherwise **Last Sync Result** says the account is not sent.
- A ledger line on that account that also names a watched customer or supplier is left out: it is sent with that party's document already, so nothing is counted twice.
- Account entries take part in the daily check, count as money in the reconciliation (an inter-company loan booked on accounts on both sides matches like a payment), and have their own **Accounts** column in the related-party report.

**How it stays correct**
- Each document type has a watermark (last `modified` and name). It moves only after the server's signed reply accepts the batch. A failed run sends the same rows again, and the server's upsert makes that harmless.
- Rows are keyed on company, document type, document and party, so a resent row lands on the same record. An older copy of a document never overwrites a newer one.
- A client can only write rows for the companies registered to its own site. The site comes from the request signature, not from the body.
- A site registers one company (PAN): once registered, a different PAN from the same site is refused until the server admin deletes its Accounts Intelligence Entity. A company name already used by another group company is refused, and every rename is written to the Auth Log.
- Text from a site (names, bill and reference numbers, its Last Sync Result) is stored without angle brackets, line breaks or control characters, so it can neither carry HTML into Desk nor pass for instructions in the assistant's prompts. Daily check keys must name a document type, one of the site's companies and a month.
- **Daily check:** once a day the client sends its count and total per document type and month. The server compares them with what it stored and records the result in the site row's **Last Daily Check**. If the server is missing documents, the client sends that month again. If the server holds more (documents deleted on the client), the difference is only reported.

**Rules set on the server** (Settings → Data Sync Rules):

| Setting | Effect |
|---|---|
| Sync Documents From | Documents posted earlier are not sent. Empty means full history. Moving it earlier makes clients send the older documents; moving it later keeps what is stored. Balances are always full balances. |
| Sync Every | 5 minutes to 1 day. Clients check every 5 minutes and send only when this interval has passed. |
| Sync Documents From on a site row | Overrides the group date for that site, for example a company that joined the group later. |

**Where it is stored on the server:** **Accounts Intelligence Entity** (one row per group company, named by PAN), **Accounts Intelligence Transaction** (one row per document, or per party for a journal entry) and **Accounts Intelligence Balance**. On the client, only the Data Sync section of the settings changes: Last Sync On, Last Sync Result and a hidden state field.

## How reconciliation works

For each pair of group companies, the server compares what each one recorded about the other. It is worked out on request from the synced rows, so nothing extra is stored and nothing goes stale. Cancelled documents are left out.

| Check | How lines are paired |
|---|---|
| Invoices | The seller's sales invoice with the buyer's purchase invoice: first by the buyer's **bill number**, which names the seller's invoice in full (`SI090126-0317`) or by its trailing number (`0262`); then, for a purchase invoice without a usable bill number, the one sales invoice of the same date and amount. When more than one fits, nothing is guessed. |
| Payments and journals | Each document counts as the amount it debits the other company's account. A payment one company makes is a receipt for the other, so a matching pair adds up to zero, within 3 days of each other. A payment can match a journal entry on the other side. A journal entry that nets to zero only moves an amount between the company's own customer and supplier accounts, so it is left out. |
| Balances | Each company's latest balance with the other. They should add up to zero. |

Each line is **Matched**, **Amount differs**, **Date differs**, or **Only at** one of the two companies. Differences under ₹1 count as matched, because the two books round taxes differently.

Over the whole history, the open lines should explain the balance difference. What they do not explain is shown as **Unexplained**: documents older than the sync start date, or entries booked against a party that has no PAN.

**Who can use it.** The app creates two roles on install and migrate:
- **Accounts Intelligence Manager:** everything in the app (settings, keys, connecting and approving sites, the related-party register, the auth log, and the reconciliation) without the rest of a System Manager's reach.
- **Accounts Intelligence User:** the reconciliation on the group server (dashboard, pairs, related parties, open items, sync health and the assistant), reviewing open items, and read, report and export on the synced data. No settings or keys.

A System Manager can do everything, as before. All three see the Accounts Intelligence tile on the apps screen, which opens the dashboard: on a company site it sends them to the group server's dashboard, where they sign in (a manager goes to the settings while the site is not connected yet).

**The frontend.** On the server, open `/intelligence`, or the Accounts Intelligence tile on the apps screen.
- **Dashboard:** the total balance gap, open items and unexplained amount; charts of the gap per company pair, lines per month, open items by age and the group as a network; then every pair with its matched and open counts. The sidebar lists the pairs and shows how the company sites are syncing.
- **Pair page:** both companies' balances, what makes up the difference, open items by age, then every line side by side, filtered by status, type, period or text, with a CSV download. Each document links to the company site that holds it.
- Light and dark themes, and the assistant in a side panel.

It reads two endpoints, `accounts_intelligence.reconcile.dashboard` and `accounts_intelligence.reconcile.pair`, both GET, for the roles above.

**Reconciling by hand.** The automatic matching leaves some entries open on purpose: the same amount booked on days too far apart (invoices on different dates without a bill number, payments more than 3 days apart), several entries of the same amount where it cannot tell which goes with which, or one invoice booked as two on the other side. On the pair page these can be matched by hand:
- Tick open entries of both companies, or use **Find match** on a line: it picks the line's entries and shows only the entries that would close the gap, marked **Fits**, whatever their date.
- Any number on each side (400 + 400 against 800), all invoices or all payments and journals. Invoices go one way: the seller's sales invoices against the buyer's purchase invoices.
- The totals must agree within ₹1; a real difference is explained on Open Items instead. A note saying why the entries belong together is required, for the audit. **Reconcile** saves an **Accounts Intelligence Match** with who did it, when, the note and the documents. Entries in different financial years, or more than 90 days apart, get a warning to check the timing difference.
- The match becomes one matched line, marked "By hand" with an **Undo**. Its documents are taken out before the automatic matching, so the rest still matches as before. When a period is picked, a match shows whole if one of its documents is in the period.
- A match stops counting when one of its documents is cancelled or no longer synced, is in an older match too, or its amount changes so the sides no longer agree. Its documents are then matched automatically again, or open, and the pair page lists the match under **A match made by hand no longer holds** with the reason and an Undo. The pair page also counts the matched lines made by hand ("Matched 12 · 2 by hand"), and the assistant sees every document of a match and who made it.
- Reconciling by hand never changes the balances or the unexplained amount: the books are as they were, and the open lines are only explained differently.

Endpoints: `accounts_intelligence.reconcile.match` and `accounts_intelligence.reconcile.unmatch`, both POST, for the roles above. The server looks the documents up again and refuses one that is not open now, so the amounts come from the books and not from the request. Matches for one pair are made one at a time (a row lock on the two companies), so two people cannot match the same entries twice.

### Internal transfers

Transfers between the branches of one company, made with Business Needed Solutions (BNS), are checked on the company's own site and shown on the server. They never involve another group company, so they are not part of any pair.

**How BNS books them.** Between branches with different GSTINs, a sales invoice to the company's internal customer is answered by a purchase invoice from its internal supplier. Between branches with the same GSTIN, a delivery note is answered by a purchase receipt. The two are linked by `bns_inter_company_reference` on either document or both; a purchase receipt can also name the delivery note on its items. The sending branch debits the Internal Debtor account and the receiving branch credits the Internal Creditor account set in BNS Branch Accounting Settings, so the two add up to zero once every transfer is booked on both sides.

**The check.** Each submitted sending document is paired with every submitted receiving document linked to it, in either direction. Documents one receipt answers together (one purchase receipt for two delivery notes) are compared as one. A sales invoice can carry the stock itself (update stock, answered by a purchase invoice that updates stock), or bill a delivery note whose goods arrive on a purchase receipt. In both cases the invoices carry the amount: a purchase receipt that names a sales invoice, and a delivery note an internal sales invoice bills with its receipt, only move stock and are left out. A transfer is listed when it is:
- **Not received:** no submitted receiving document. One in draft is named in the note.
- **Amount differs:** received for a different amount, beyond BNS's own tolerance (its setting for invoices, ₹1 when unset; ₹5 for deliveries). This includes one received twice.
- **Check party:** the amounts agree, but a document is booked to a customer or supplier that is not the company's internal one.
- **Not dispatched:** a submitted receiving document whose sending document is missing or not submitted.

**Explaining the ledger.** Each transfer adds what was sent less what was received to Internal Debtor plus Internal Creditor. The gap less those differences is shown as unexplained. On real data the listed transfers explained the whole gap to the paisa.

**Sync and pages.** The client checks at most once an hour, and sends the totals and the listed transfers (header fields only, at most 500) when they change, and at least once a day. A site without BNS sends nothing. A failed check is noted in the sync result and the Error Log, and the rest of the sync goes on. The server keeps the latest list per company in **Accounts Intelligence Internal Transfer**. The dashboard shows one row per company. The **Internal transfers** page lists what needs a look, filtered by status, with the branches by state, links to the documents and a CSV. Endpoint: `accounts_intelligence.internal_transfers.transfers` (GET, for the roles above).

### Money to move to a loan account

Money between group companies goes either against invoices, through customer and supplier accounts, or as a loan, through a loan account. Money paid or received on a customer or supplier account that no invoice covers is a loan or an advance from its first day, and belongs in a loan account.

**The rule.** In each company's own books, for each other group company, the customer and supplier entries are knocked off oldest first (FIFO): sales and purchase invoices, returns and booking journals on one side, payments and refunds on the other. On one date, invoices come before money. An invoice that arrives later also settles money paid before it. What is left of a payment or a receipt after that is the amount to move: paid beyond the invoices is a loan given, received beyond them a loan taken. Remainders up to ₹1 are rounding and are dropped.

**Journals.** A journal entry is money when it posts to a bank or cash account, by the account's type, since a bank payment is often entered as a plain Journal Entry. Otherwise it only books an amount (rent, TDS, a credit note, a move to the loan account): it settles entries like an invoice but is never itself a loan. The client sends this as **Through Bank or Cash** on each journal row. Rows from a site on an older version of the app leave it empty; those journals count as money and are marked "bank not known". After updating the app on a site, **Resync Selected** in Settings sends its journals again with the field.

**Before the sync start.** The synced documents begin at the sync start date. The balance they do not explain (the latest customer and supplier balance less what the documents add up to) comes first, as an opening amount. It is settled like any other entry but never called a loan, since its documents are not here.

**Pages.** The pair page shows, for each company's books: the amount to move, split into given and taken, what is already on its loan and other related-party accounts for the other, and the payments and journals it sits in, with links. The dashboard's pairs table has a **To loan a/c** column and the CSV both amounts. Both are as of today, whatever period is picked. Nothing is stored: it is worked out from the synced rows and balances on each request.

### Sync health

**Sync health** in the frontend shows every company site on the server's list, on one page.

**Each site's state:**
- **Healthy**
- **Late:** no sync for twice the interval
- **Never synced**
- **Pending**
- **Disabled**
- **Revoked**

**For each site:**
- its companies and site address
- the last sync and the size of its last batch
- the daily check, with an amber flag when months differ
- a bar per hour for the last 24 hours of accepted sync calls, from the Auth Log
- refused calls
- how many of its documents are stored here

**Warnings** come from each site's own **Last Sync Result**. A client sends it with its next config call, and the server keeps it on the site's row. They include:
- a run that failed;
- a party named like a group company or related party but without a matching PAN;
- a daily check that differs.

Each warning clears on the site's next run once it is fixed there.

Endpoint: `accounts_intelligence.health.sites` (GET, for the roles above).

### Open items

**Open items** in the frontend is the work queue for the lines that do not match, across every company pair.

**Filters:** status, company pair, type, age, who it is assigned to, and text.

**Each line shows:**
- its age in days;
- both companies' documents, or which side has not recorded it;
- the amount at stake.

**Actions on a line:**
- **Assign** it to a System Manager or a holder of either app role.
- Mark it **In progress**.
- **Explain** it with a reason (timing difference, booked under another party, will be booked, disputed, not an inter-company transaction, other) and a note.
- **Ask AI** about it.

**How reviews are stored.** The lines are still worked out by the reconciliation. Only a review someone saves is stored, in **Accounts Intelligence Open Item**, keyed by the line's pair and documents, with its change history. An explained line still counts as open, because the two books still differ. The pair page shows its review, and the dashboard counts it as explained.

Endpoints: `accounts_intelligence.open_items.items` (GET) and `accounts_intelligence.open_items.review` (POST), for the roles above.

## Related-party transactions

The report for Ind AS 24 and section 188 of the Companies Act: for each group company, what it did with each of its related parties in a period. Open **Related parties** in the frontend, choose the company and period (the financial year to date by default), and download it as CSV.

**Who counts as a related party.**
- **Other group companies:** always, with no setup.
- **Everyone else:** an entry in **Accounts Intelligence Related Party** on the server, by PAN (or a GSTIN, from which the PAN is taken). This covers key managerial personnel, their relatives, the firms and companies they control, a holding company and so on.
  - **Related To:** empty when the party is related to every group company, or one company otherwise.
  - **Related From / Related Until:** limit the relationship to dates, such as a director's tenure.

The register drives the sync. Each client watches the PANs of its own related parties too, so its documents with a director's firm reach the server like those with a group company. Adding a party makes the clients send its older documents on their next run. A related party has no books here, so it is never part of the reconciliation, which stays between group companies.

**What the report shows** per company and party, in company currency:
- sales and purchases without tax and net of returns;
- money received and paid;
- the net of journal entries;
- the net of the vouchers on ledger accounts marked Is Related Party for the party (Accounts);
- the balance on the period's last day.

Cancelled documents are left out. Transactions outside a party's Related From / Until dates are left out. Remuneration paid through payroll is not synced, so it is not included.

Endpoint: `accounts_intelligence.rpt.report` (GET, for the roles above).

## The assistant

Questions in plain language about the reconciliation, such as "which payments are recorded on one side only?" or "why do GGIL and GGSPL differ?", answered with the lines behind the answer.

**The AI model comes from the [AI Interface](https://github.com/sagarrgarg/ai-interface) app.** Its provider, model, budget, rate limit and call log apply, and its AI Call Log shows every call under the app `accounts_intelligence`. AI Interface is needed for the assistant only: without it, or without a default provider in **AI Settings**, the panel says what is missing and the rest of the app works as before.

A question costs at most two calls:
1. **Plan.** The model picks one tool and its arguments:
   - a group summary, or one pair's summary;
   - open items, by company, type, status, recorded by, period, age or amount;
   - a document, by its number, bill or bank reference;
   - an email draft from one company's accounts team to another's;
   - related-party transactions for a company and period.
2. **Answer.** `assistant.py` runs that tool on the reconciled data, then the model words the answer from the result only. Lines carry their review, so an answer can say that a line is already explained.

**Email drafts.** "Draft an email to GGSPL" lists three things:
- the documents only in our books, which they have to book;
- the documents whose amount or date differs;
- the documents only in their books, which we will book.

Each list item gives the document number, date and amount, with both balances above the lists. Lines already explained are left out. The draft is shown with **Copy** and **Open in email**, and is never sent from the app: the person chooses the recipients and can change the text in their own email. Under any answer about one pair, **Draft email to …** asks for one in a click.

**What keeps it safe.**
- The model never writes a query, and sees nothing but the tool's result.
- Amounts and who owes whom reach the model already worked out, so it does no arithmetic.
- An unknown tool, company or argument is refused rather than guessed.
- Only the roles above can ask, and nothing is written.
- The conversation is kept in the browser tab, per user: it is gone when the tab closes, and someone else signing in on a shared computer does not see it. The last few turns go back with each question for follow-ups.

Endpoints: `accounts_intelligence.assistant.status` (GET) and `accounts_intelligence.assistant.ask` (POST).

## Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/Somilvaishya/accounts_intelligence.git --branch development
bench --site your-site install-app accounts_intelligence
```

It needs `frappe` and `erpnext`. No extra Python or system packages are required: Ed25519 comes from the `cryptography` library that Frappe already ships with.

On **Frappe Cloud**, add the app from GitHub to each bench group, v15 or v16, using the same branch. Supported versions are declared in `pyproject.toml` under `[tool.bench.frappe-dependencies]`.

## Setup

Open **Accounts Intelligence Settings** on each site.

### On the group site (server)

1. Set **Mode** to **Server** and **This Site's URL** to its real address, for example `https://group.example.com`, then save. This creates the site's key pair and shows its fingerprint.
2. In **Allowed Sites**, add each company site's exact URL, then save. Each row starts as **Pending**.

### On each company site (client)

1. Set **Mode** to **Client**, **This Site's URL** to its own address, and **Server URL** to the group site's address, then save.
2. Click **Connect to Server**. The status becomes **Waiting for approval**.

### Approve

1. On the server, reload the settings. The company's row now shows a key fingerprint.
2. Check it matches **This Site's Key Fingerprint** on the company site.
3. Select the row and click **Approve Selected**.
4. On the company site, click **Test Connection**. The status should read **Connected**.

### Start data sync

1. On the server, set **Sync Documents From** and **Sync Every** under **Data Sync Rules**, then save.
2. On each company site, make sure every company has a PAN or GSTIN, and that customers and suppliers which are group companies have one too.
3. Tick **Send Data to Server** and save. The scheduler sends the first batch within 5 minutes, or click **Sync Now**. **Last Sync Result** shows what was sent.

### Day-to-day

| Situation | What to do |
|---|---|
| Remove a company | Server: **Revoke Selected**. It takes effect immediately. |
| Replace a company's key (routine) | Client: **Key → Rotate Key**. No new approval is needed. If it is interrupted, click it again. |
| A company's key may be known to someone else | Client: **Key → Regenerate Key**. Server: **Reset Selected** on its row. Client: **Connect**. Server: compare fingerprints and approve. |
| The server's key may be known to someone else | Server: **Key → Regenerate Key**. Each client: **Reset Connection**, check the new server fingerprint, then **Connect**. Approvals stay valid. |
| Company site changes URL | Edit the row's URL (it resets to Pending), update the client's own URL, then connect and approve. |
| Client says "the server's key has changed" | Treat it as a security event. Reset only after the server's admin confirms they replaced the key on purpose. |
| Monitoring | Review **Rejected** entries in **Accounts Intelligence Auth Log** on the server. The server's settings page lists sites that have not synced for more than twice the interval. |
| Server data looks incomplete for a company | Check the row's **Last Daily Check**. To send everything again, select the row and click **Resync Selected**; nothing stored is deleted. |
| Backups | Keep a copy of each site's `encryption_key`. The private key cannot be decrypted after a restore without it. |

## Reading the numbers

For the finance and accounts team: what the frontend at `/intelligence` shows, what to do about it, and how to check it against the books.

### Three rules behind every figure

- **A balance is debit positive.** Each company's balance is the debit minus credit on the other company's accounts in its own books, customer and supplier added together. Above zero, the other company owes it. The frontend says it in words: "GGSPL owes GGIL ₹14,040". When both books agree, one is +X and the other −X, so **balance difference = A's balance + B's balance**, which should be 0.
- **Amounts are in company currency.** Invoices include tax; the related-party report shows sales and purchases without tax.
- **Up to ₹1 counts as matched,** because the two books round taxes differently.

### The dashboard

| Figure | How it is worked out | What it tells you |
|---|---|---|
| Balance gap | The balance differences of all pairs, added as amounts | How much the books disagree in total; start with the largest pair |
| Open items | Lines that do not match, with how many are already explained | How much work is left; open the Open items page |
| Unexplained | Balance difference less the differences of all lines, all time only | Close to 0: every rupee of the gap is in the lines. Large: something is not synced (see below) |
| Gap by pair | Green: under ₹1 and nothing open. Amber: under ₹1 lakh. Red: ₹1 lakh or more | Where the problem is |
| Lines by month | Matched, differs, missing per month | Months where entries were missed |
| Ageing | Open lines by days since the document date, with the amount | What to fix first: the oldest |

The period filter applies to lines, not to balances, which are always as of the last sync.

### What to do about each status

Fix every difference **in the company site's own books**. The frontend changes nothing; after the next sync the line updates by itself.

| Status | Meaning | What to do |
|---|---|---|
| Only at A (invoice) | A billed; B has no matching purchase invoice | B books it with A's invoice number as the bill number, or corrects the bill number of the one it booked. If A's invoice is wrong, A issues a credit note |
| Amount differs | Both booked, totals differ by more than ₹1 | Compare items, rates, GST, freight, discount. A difference equal to TDS may be TDS. Correct the wrong side with a debit or credit note |
| Date differs | Same invoice, different posting dates | Correct the date if it is a mistake (the GST period may change); otherwise explain it as a timing difference |
| Only at A (payment or journal) | One side paid, the other has no receipt within 3 days | The other side books it from its bank statement, or moves it to the right party |
| Large Unexplained | Part of the gap is in no synced document | Check the sync start date (opening balances), the PAN warnings on Sync Health, vouchers other than invoices, payments and journals on the party ledger, and accounts that should be marked Is Related Party |
| No balance received, or a site Late | The site is not syncing | Check its scheduler, its connection and its Last Sync Result |

In **Open items**, assign a line, mark it in progress, or explain it with a reason. An explained line still counts as open, because the books still differ.

### Checking the figures against ERPNext

1. **Is the data complete?** On **Sync health**, both companies are Healthy, the daily check says "all N months match", and there are no warnings.
2. **Balances.** On the company site, run **General Ledger** for the other company's customer and supplier (all of them with its PAN) up to today. Customer plus supplier closing balance, debit positive, equals the "In A's books" card. Do the same on the other site; the two added together equal the Difference card. A balance is as of the last sync: see "Balances as of".
3. **Counts.** Filter the pair page to a period. The Sales Invoice list on the company site (that customer, submitted, same dates) gives the same count and total as that company's sales invoices on the page, matched and unmatched. The same goes for purchase invoices and payment entries.
4. **Single lines.** A document number on the page opens that document on its company site.
5. **The gap.** "What makes up the difference" plus Unexplained adds up to the difference; the CSV of open lines gives the same totals.
6. **Related parties.** A party's Sales equals the net total in the **Sales Register** for that customer and period, cancelled invoices left out; its balance equals its General Ledger closing balance on the period's last day.

### Limits to keep in mind

- Sales Invoice, Purchase Invoice, Payment Entry and Journal Entry are synced as headers without items, plus any voucher on a ledger account marked Is Related Party.
- A party without a PAN or GSTIN is not recognised, and its documents are not sent.
- Each site sends its Default Company only.
- Matching rules are fixed: bill number, then date and amount; ₹1 tolerance; payments within 3 days. Anything outside them shows as open.
- Foreign-currency documents can differ by the exchange rate.
- Reconciliation needs both companies to sync; for related parties without a site the report shows one side.
- Salaries paid through payroll are not in the related-party report.

## Testing two sites on one local bench

`bench start` serves **only the default site**: with no `--site`, `bench serve` takes `default_site` and answers every host as that site. To run a server and a client side by side, start a second web server pinned to the other site:

```bash
# terminal 1: bench start serves the default site (for example the server) on port 8000
bench start

# terminal 2: the client site on its own port
bench --site client-site.local serve --port 8001
```

Then set up the two sites with these addresses:
- server: `http://127.0.0.1:8000`
- client: `http://localhost:8001`

Use two different host names so the browser keeps the two logins apart, and turn on **Allow Plain HTTP (Testing Only)** on both. Do not run `bench use` while testing, because it changes which site port 8000 serves.

## Project structure

```
accounts_intelligence/
  api.py                  public endpoints: identity, connect, ping, rotate_key, sync_config, sync
  reconcile.py            invoice, money and balance matching; the frontend's two endpoints
  assistant.py            the assistant: plan, run one tool, answer (model via AI Interface)
  account.py              Is Related Party and Related Party PAN on Account
  rpt.py                  related-party transactions report
  open_items.py           the open items work queue and its reviews
  internal_transfers.py   BNS transfers between a company's own branches: client check, server store, page
  loans.py                money to move to a loan account: FIFO of payments against invoices
  health.py               sync health: each site's state, warnings and activity
  overrides.py            blocks reading the private keys through frappe.client.get_password
  www/intelligence.py     serves the frontend page (login, role, server mode)
  roles.py                who can use the app: the Manager and User roles, the apps-screen tile and where it leads
  public/frontend/        the built frontend, committed so no site needs Node to install the app
  sync/
    client.py             collector, watermarks, daily check, scheduled job
    server.py             watch list, validation, bulk upsert, daily comparison
  auth/
    urls.py               canonical site URLs and the HTTPS rule
    keys.py               Ed25519 keys, signing, key id, fingerprint
    signing.py            canonical request string and signed replies
    server.py             request verification, nonce claim, handlers
    transport.py          outbound HTTPS calls with reply verification
    admin.py              settings form actions (System Manager or Accounts Intelligence Manager)
    audit.py              Auth Log writer
  accounts_intelligence/doctype/
    accounts_intelligence_settings/       Single: mode, keys, connection
    accounts_intelligence_allowed_site/   child table: the URL whitelist
    accounts_intelligence_auth_log/       security event log
    accounts_intelligence_entity/         server: one row per group company (PAN)
    accounts_intelligence_transaction/    server: synced document headers
    accounts_intelligence_balance/        server: balances with group companies
    accounts_intelligence_related_party/  server: the related-party register
    accounts_intelligence_open_item/      server: reviews of open reconciliation lines
    accounts_intelligence_match/          server: documents reconciled by hand on the pair page
    accounts_intelligence_match_document/ child table: the documents of a match
    accounts_intelligence_internal_transfer/ server: branch transfers that need a look, per company
  tests/test_auth.py          authentication
  tests/test_key_rotation.py  key rotation and regeneration
  tests/test_hardening.py     security audit fixes
  tests/test_sync.py          data sync
  tests/test_reconcile.py     reconciliation
  tests/test_assistant.py     the assistant, with the AI calls replaced
  tests/test_rpt.py           related-party register, sync and report
  tests/test_open_items.py    the open items queue and reviews
  tests/test_manual_match.py  reconciling by hand, undo, broken and duplicate matches, periods, the note
  tests/test_internal_transfers.py  branch transfers: pairing, statuses, the ledger gap, store and send
  tests/test_loans.py          FIFO against invoices, journals, the opening amount, both books
  tests/test_health.py        sync health
  tests/test_roles.py         the two roles, the tile and the page
frontend/                 React + Vite + Tailwind source of the /intelligence page
```

### Changing the frontend

```bash
cd apps/accounts_intelligence/frontend
nvm use      # Node 24 from .nvmrc; React Router 7 needs Node 20 or later
yarn install
yarn dev     # http://localhost:8081/intelligence, API calls go to the bench on port 8000
yarn build   # type-checks, writes accounts_intelligence/public/frontend and www/intelligence.html
```

For `yarn dev`, log in on the bench's own address first. Set `BENCH_URL` if the bench is not on `http://127.0.0.1:8000`. Commit the build output together with the source change.

## Tests

```bash
bench --site your-test-site run-tests --app accounts_intelligence
```

The 198 tests build real HTTP requests and run them through the verification code, and run full sync cycles against the server handlers. They cover:
- URL rules;
- tampered bodies and paths, and requests aimed at a different server;
- replayed nonces, stale timestamps and the wrong key;
- unknown, disabled, Pending and Revoked sites;
- the connect ownership check;
- the uniform 401 and its log entry;
- the settings guards;
- key rotation: a successful switch, the old key alone being refused without the site URL, the proof bound to the request, and resuming an interrupted rotation without losing the new key;
- Regenerate Key on a client and on the server;
- data sync: only group-company documents are sent, resent batches are stored once, older copies never overwrite newer ones, a failed send keeps the watermark, the start date and interval, the daily check and resync;
- reconciliation: invoices paired by full or trailing bill number and by date and amount, no guess when several fit, payments paired with payments or journals within 3 days, set-off journals left out, latest balances and the unexplained amount, matches made by hand (many to many, totals within ₹1, only open documents, undo, and a match that stops counting when a document is cancelled or changed), for System Managers and the two app roles;
- internal transfers: links from either side or the receipt items, one receipt for several deliveries, delivery notes billed by an invoice, not received with its draft, received twice or with an outside party, received in parts, BNS's tolerances, receipts without a sending document, the ledger gap explained, the hourly check, a failed check not stopping the sync, and a site storing only its own valid list;
- money to move to a loan account: oldest invoices first, a later invoice settling earlier money, given and taken, booking journals never a loan, journals through a bank or from an older site, a set-off, a move to the loan account, the opening amount, rounding, each company in its own books, and the new field kept only with known values.

They pass on v15 and v16.

## Known limitations

- The server's key cannot be rotated in place. Replacing it means Regenerate Key on the server and a reconnect from each client.
- The client trusts the server key it sees first. The fingerprint comparison at approval is the check for that.
- Redis must be available. If it is down, requests are refused rather than allowed.
- Site clocks must agree within 5 minutes.
- A party without a PAN or GSTIN is never recognised as a group company, so its documents are not sent.
- A document cancelled and deleted between two syncs is not removed on the server; the daily check reports it.

## Contributing

This app uses `pre-commit` for formatting and linting:

```bash
cd apps/accounts_intelligence
pre-commit install
```

It runs ruff, eslint, prettier and pyupgrade.

## License

MIT
