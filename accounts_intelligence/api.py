"""Endpoints other sites call. They need no login: requests are authenticated by signature (auth/server.py)."""

import frappe
from frappe.rate_limiter import rate_limit

from accounts_intelligence.auth import SETTINGS, keys, server, signing
from accounts_intelligence.sync import server as sync_server


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=30, seconds=60)
def identity() -> dict:
	"""Return this site's public identity (address, mode, public key); writes nothing, needs no login.

	Site-to-site endpoint: other Accounts Intelligence sites read it before they connect or rotate a key.
	Only public information: the address, mode and public key. During a key rotation a client also publishes
	the key it is about to switch to, which is how the server confirms that the new key is this site's.

	Returns {"protocol", "site_url", "mode", "public_key", "fingerprint"} and, on a client during a key
	rotation, "next_public_key"; {"ok": false} with HTTP 404 while the site is not set up.
	"""
	# No cap shared by all callers here: one cheap read of public data, and such a cap would let a flood
	# stop the identity checks that connecting and key rotation rely on. The per-IP limit above stays.
	settings = frappe.db.get_value(
		SETTINGS, SETTINGS, ["mode", "site_url", "public_key", "pending_public_key"], as_dict=True
	)
	if not settings or not settings.mode or not settings.site_url or not settings.public_key:
		frappe.local.response["http_status_code"] = 404
		return {"ok": False}
	result = {
		"protocol": signing.PROTOCOL,
		"site_url": settings.site_url,
		"mode": settings.mode,
		"public_key": settings.public_key,
		"fingerprint": keys.fingerprint(settings.public_key),
	}
	if settings.mode == "Client" and settings.pending_public_key:
		result["next_public_key"] = settings.pending_public_key
	return result


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=10, seconds=60)
def connect() -> dict:
	"""Register a company site that asks to connect to this group server; site-to-site only, not for agents.

	Only a request signed by the calling site's key is accepted (auth/server.py); an unsigned call is refused
	(HTTP 401). A new site waits as Pending until a manager approves it (auth.admin.server_approve).

	Returns a signed envelope {"protocol", "payload", "timestamp", "signature"}; its payload is {"ok",
	"status": "Pending" | "Active", "for_site"}.
	"""
	return server.handle("Connect", server.connect_handler, connect=True, limit_per_minute=60)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=60)
def ping() -> dict:
	"""Answer a signed check from an approved company site that this server is there; site-to-site only.

	Only a request signed by an approved site is accepted; an unsigned call is refused (HTTP 401).

	Returns a signed envelope whose payload is {"ok": true, "status": "Active", "server_time", "for_site"}.
	"""
	# A ping that works only says the site is there, which its Last Seen already records.
	return server.handle("Ping", server.ping_handler, limit_per_minute=600, log_accepted=False)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=10, seconds=60)
def rotate_key() -> dict:
	"""Switch an approved company site to the new key it publishes; site-to-site only, not for agents.

	Only a request signed by the site's current key is accepted; the server confirms the new key against the
	site's published identity (next_public_key) first. An unsigned call is refused (HTTP 401).

	Returns a signed envelope whose payload is {"ok": true, "status": "Active", "fingerprint", "for_site"}.
	"""
	return server.handle("Rotate key", server.rotate_handler, limit_per_minute=60)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=60)
def sync_config() -> dict:
	"""Register an approved company site's companies and send back its watch list; site-to-site only.

	Only a request signed by an approved site is accepted; an unsigned call is refused (HTTP 401). The watch
	list is the PAN of every group company and of every related party of the site's company.

	Returns a signed envelope; its payload is {"ok", "entities" (accepted), "refused", "watch" (PANs),
	"names", "version", "sync_from", "sync_every", "resync"}.
	"""
	return server.handle("Sync config", sync_server.config_handler, limit_per_minute=120)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=300, seconds=60)
def sync() -> dict:
	"""Store a batch of document headers and party balances an approved company site sends; site-to-site only.

	Only a request signed by an approved site is accepted; an unsigned call is refused (HTTP 401). A site can
	only write rows for companies it registered; a resent batch is harmless. With the daily check it also
	compares the site's monthly totals with the stored ones.

	Returns a signed envelope; its payload is {"ok", "transactions", "balances", "skipped", "skipped_count"},
	with "internal", "gst" and "differences" when the batch carried them.
	"""
	return server.handle("Sync", sync_server.sync_handler, limit_per_minute=1200)
