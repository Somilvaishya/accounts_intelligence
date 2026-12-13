import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import escape_html, now_datetime

from accounts_intelligence.auth import audit, keys
from accounts_intelligence.auth.urls import InvalidURL, canonical_url, http_allowed

# Written only by the key setup and the connection actions, never by a form save.
MANAGED_FIELDS = (
	"public_key",
	"key_fingerprint",
	"key_created_on",
	"private_key",
	"pending_public_key",
	"pending_private_key",
	"server_public_key",
	"server_fingerprint",
	"connection_status",
	"last_connected_on",
	"last_error",
	"last_sync_on",
	"last_sync_result",
	"sync_state",
)
MANAGED_ROW_FIELDS = (
	"status",
	"public_key",
	"fingerprint",
	"requested_on",
	"approved_on",
	"approved_by",
	"last_seen",
	"key_rotated_on",
	"last_sync_on",
	"last_sync_rows",
	"resync_requested_on",
	"last_check",
	"last_result",
)


class AccountsIntelligenceSettings(Document):
	def validate(self):
		before = self.get_doc_before_save()
		self._keep_managed_fields(before)
		self._check_mode_change(before)
		self._check_plain_http(before)
		self._clean_urls(before)
		self._check_site_url_change(before)
		self._clean_allowed_sites(before)
		if self.mode and not self.public_key:
			self._create_identity()
		self._check_gst()

	def _check_gst(self):
		"""GST claim control needs India Compliance, a start period written as MMYYYY, Section 16(4) warning days
		between 1 and 365 (30 when empty), and each TDS / TCS receivable account under one kind only."""
		from accounts_intelligence import gst
		from accounts_intelligence.gst import periods

		if self.gst_start_period:
			self.gst_start_period = self.gst_start_period.strip()
			if not periods.is_valid(self.gst_start_period):
				frappe.throw(_("GST Start Period must be a month written as MMYYYY, for example 042026."))
		if self.gst_enabled and not gst.ic_installed():
			frappe.throw(_("GST Claim Control needs India Compliance, which is not installed on this site."))
		if self.gst_enabled and not self.gst_start_period:
			# Fixed now, so periods do not lock themselves each April as the default moves.
			self.gst_start_period = gst.default_start_period()
		if self.gst_enabled:
			# Days before a bill's Section 16(4) limit that it shows amber (red.py, R15): empty or zero means 30.
			if (self.gst_16_4_amber_days or 0) < 1:
				self.gst_16_4_amber_days = 30
			elif self.gst_16_4_amber_days > 365:
				frappe.throw(_("Section 16(4) warning days must be 365 or fewer."))
		self._check_tds_tcs_accounts()
		self._check_account_roles()

	def _check_account_roles(self):
		"""The GST account roles per GSTIN keep their rules (gst/account_roles.py): a GSTIN of the company, the heads a
		role allows, a ledger of the company that is not India Compliance's, one role and one head per account."""
		from accounts_intelligence import gst
		from accounts_intelligence.gst import account_roles

		table = self.get(account_roles.FIELD) or []
		if table:
			tds_tcs = {row.account for row in self.get("gst_tds_tcs_accounts") or [] if row.account}
			account_roles.validate(table, gst.site_company(), tds_tcs)

	def _check_tds_tcs_accounts(self):
		"""A receivable account is either TDS's or TCS's: under both, every debit to it would count for one kind and
		the other would show the portal's credit as missing from the books (gst/other/tdstcs.py, T1). It is listed
		once (under two heads its entries would count twice), a ledger (a group has no entries of its own) of the
		site's company (another company's entries are never this company's books)."""
		from accounts_intelligence import gst

		rows = [row for row in self.get("gst_tds_tcs_accounts") or [] if row.account]
		kinds, seen = {}, {}
		for row in rows:
			if row.kind:
				kinds.setdefault(row.account, set()).add(row.kind)
			seen[row.account] = seen.get(row.account, 0) + 1
		shared = sorted(account for account, found in kinds.items() if len(found) > 1)
		if shared:
			frappe.throw(
				_("{0} is listed under both TDS and TCS: give each kind its own receivable account.").format(
					", ".join(shared)
				)
			)
		twice = sorted(account for account, n in seen.items() if n > 1)
		if twice:
			frappe.throw(
				_(
					"{0} is listed more than once in the GST TDS / TCS receivable accounts (under two heads its entries "
					"would count twice): list each account once, with its head, or with none when it holds every head."
				).format(", ".join(twice))
			)
		if not rows:
			return
		company = gst.site_company()
		details = {
			a.name: a
			for a in frappe.get_all("Account", filters={"name": ["in", list(seen)]}, fields=["name", "company", "is_group"])
		}
		for row in rows:
			found = details.get(row.account)
			if not found or (company and found.company != company):
				frappe.throw(
					_("GST TDS / TCS receivable accounts, row {0}: {1} is not an account of {2}.").format(
						row.idx, row.account, company or _("this company")
					)
				)
			if found.is_group:
				frappe.throw(
					_("GST TDS / TCS receivable accounts, row {0}: {1} is a group; give its ledger account.").format(
						row.idx, row.account
					)
				)

	def on_update(self):
		if self.gst_enabled and self.has_value_changed("gst_enabled"):
			# The opening register (gst/opening.py): bills that existed before GST control was turned on.
			frappe.enqueue(
				"accounts_intelligence.gst.opening.run",
				queue="long",
				timeout=3600,
				now=frappe.flags.in_test,
				enqueue_after_commit=not frappe.flags.in_test,
			)
		if self.flags.identity_created:
			audit.log("Key created", "Accepted", site_url=self.site_url, fingerprint=self.key_fingerprint)
		for row in self.flags.removed_sites or ():
			audit.log(
				"Site removed",
				"Accepted",
				site_url=row.site_url,
				fingerprint=row.fingerprint,
				reason=f"status was {row.status}",
			)

	def _keep_managed_fields(self, before):
		for field in MANAGED_FIELDS:
			self.set(field, before.get(field) if before else None)
		if not self.connection_status:
			self.connection_status = "Not connected"

	def _check_mode_change(self, before):
		if not before or not before.mode or before.mode == self.mode:
			return
		if _has_connections(before):
			frappe.throw(
				_(
					"This site still has connections as a {0}. Reset them before changing the mode: "
					"Reset connection on a client, or reset every allowed site on a server."
				).format(before.mode)
			)

	def _check_plain_http(self, before):
		# List every http:// address in one message, so turning plain HTTP off takes one round of edits
		# instead of one failed save per address.
		if http_allowed(self.allow_http_for_testing):
			return
		found = []
		if _is_http(self.site_url):
			found.append(_("This Site's URL: {0}").format(self.site_url))
		if _is_http(self.server_url):
			found.append(_("Server URL: {0}").format(self.server_url))
		for row in self.allowed_sites:
			if _is_http(row.site_url):
				found.append(_("Allowed site in row {0}: {1}").format(row.idx, row.site_url))
		if not found:
			return
		if self.allow_http_for_testing:
			intro = _(
				"Allow Plain HTTP is on, but this bench is not in developer mode, so http:// is refused."
			)
		else:
			intro = _("Allow Plain HTTP is off, but these addresses still use http://.")
		steps = [_("Change each address to its https:// form, then save.")]
		if before and _has_connections(before):
			steps.insert(
				0,
				_(
					"This site has connections, so its URL cannot change yet. Reset them first: Reset Selected "
					"on each allowed site, or Reset Connection on a client."
				),
			)
		steps.append(_("Remove allowed sites that have no https:// address, such as local test sites."))
		items = "".join(f"<li>{escape_html(line)}</li>" for line in found)
		frappe.throw(
			f"<p>{escape_html(intro)}</p><ul>{items}</ul><p>{'<br>'.join(escape_html(s) for s in steps)}</p>",
			title=_("Plain HTTP is not allowed"),
		)

	def _clean_urls(self, before):
		if self.site_url or self.mode:
			self.site_url = self._canonical(
				self.site_url or frappe.conf.get("host_name"), _("This site's URL")
			)
		if self.mode == "Client" or self.server_url:
			self.server_url = self._canonical(self.server_url, _("Server URL"))
			if self.server_url == self.site_url:
				frappe.throw(_("The server URL cannot be this site's own URL."))
		if before and before.server_url and before.server_url != self.server_url:
			# A different server is a new connection: forget the old server's key, and send everything again.
			self.server_public_key = None
			self.server_fingerprint = None
			self.connection_status = "Not connected"
			self.last_connected_on = None
			self.last_error = None
			self.sync_state = None

	def _check_site_url_change(self, before):
		# The site URL is signed into every request, so changing it while connected silently breaks the
		# connection: a server's clients would all be refused, and a client would be unknown to its server.
		if not before or not before.site_url or before.site_url == self.site_url:
			return
		if _has_connections(before):
			frappe.throw(
				_(
					"This site's URL cannot change while it has connections. Reset them first, change the "
					"URL, then connect again. On a server, also update the URL on every client."
				)
			)

	def _clean_allowed_sites(self, before):
		previous = {row.name: row for row in (before.allowed_sites if before else [])}
		seen = set()
		for row in self.allowed_sites:
			row.site_url = self._canonical(row.site_url, _("Allowed site in row {0}").format(row.idx))
			if row.site_url == self.site_url:
				frappe.throw(_("Row {0}: a site cannot allow itself.").format(row.idx))
			if row.site_url in seen:
				frappe.throw(_("Row {0}: {1} is already on the list.").format(row.idx, row.site_url))
			seen.add(row.site_url)

			old = previous.get(row.name)
			if old and old.site_url == row.site_url:
				for field in MANAGED_ROW_FIELDS:
					row.set(field, old.get(field))
			else:
				# A new row, or a changed address, starts over and must connect and be approved again.
				for field in MANAGED_ROW_FIELDS:
					row.set(field, None)
				row.status = "Pending"

		# A deleted row, or a row whose address changed, takes that site off the list.
		kept = {row.name: row.site_url for row in self.allowed_sites}
		self.flags.removed_sites = [old for name, old in previous.items() if kept.get(name) != old.site_url]

	def _create_identity(self):
		private_key, public_key = keys.generate_keypair()
		self.private_key = private_key
		self.public_key = public_key
		self.key_fingerprint = keys.fingerprint(public_key)
		self.key_created_on = now_datetime()
		self.flags.identity_created = True

	def _canonical(self, value, label):
		try:
			return canonical_url(value, allow_http=self.allow_http_for_testing)
		except InvalidURL as e:
			frappe.throw(_("{0}: {1}").format(label, e))


def _is_http(value) -> bool:
	return (value or "").strip().lower().startswith("http://")


def _has_connections(doc) -> bool:
	if doc.server_public_key or (doc.connection_status or "Not connected") != "Not connected":
		return True
	return any(row.public_key or row.status != "Pending" for row in doc.allowed_sites)
