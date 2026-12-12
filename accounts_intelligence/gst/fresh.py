"""Cache-first GST pages (round 4, contract "Freshness"): stale-while-revalidate for every GET the GST pages call.

A cached endpoint (@fresh.cached) answers at once from the answer it stored last and says, beside it
(frappe.response["gst_meta"]), when that answer was worked out (as_of), how many records that change GST pages were
modified since (new_since) and whether a fresher one is being worked out (refreshing). It is worked out again only:

- now, when asked (refresh=1: the Refresh button, a page after a write), at most once per MIN_INTERVAL seconds per key;
  asked sooner, the stored answer is served and a job is queued;
- in the background, when records changed since as_of (or the day moved on) and the answer is older than AUTO_AFTER
  seconds: one job per key (queue "short", deduplicated, never two at once); a job tells the GST viewers when it is
  done (realtime EVENT, after its commit) and their pages load the new answer.

An answer lives until it is replaced (at most LIFETIME); nothing else expires it, so a page reload never works it out
again by itself. With no answer stored (the first visit, a new key) it is worked out in the request.

The endpoint's check (roles, own GSTIN) runs before the cache is read. A key names the site, the endpoint, its
arguments (blank is the default), a digest of the company's own GSTINs, the settings epoch (moved by a settings save
and by every migrate: an answer of code before a deploy is never served after it) and, for an answer that depends on
the user's own permissions (per_user), the user.

new_since: one bounded query (at most CAP rows per source, on indexed modified) over the records of the key's GSTIN
(else of every GSTIN of the company) that change GST pages (SOURCES), kept SINCE_TTL seconds. A write through the
app's doc events bumps the short cache's generation (gst/cache.py), which starts a new count at once.

Writes never read this cache (no POST endpoint is cached), nor the short one (cache.enabled is off in a POST). A job
keeps none of the writes of what it works out (a savepoint is rolled back), as a GET request keeps none. Off in tests
unless frappe.flags.ai_gst_cache_in_test (the short cache's rule): every call then works its answer out, and the meta
still says when.
"""

import functools
import hashlib
import inspect
import json
import pickle
import zlib
from collections.abc import Callable
from typing import NamedTuple
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import get_datetime, get_system_timezone, getdate, now_datetime

from accounts_intelligence.gst import cache

PREFIX = "ai_gst"
VERSION = "1"  # raise when what is stored changes shape
MIN_INTERVAL = 15  # s: refresh=1 works a key out again at most this often
AUTO_AFTER = 30  # s: an answer this old with records changed since is worked out again in the background
LIFETIME = 24 * 3600  # s: the longest an answer is kept
SINCE_TTL = 10  # s: how long a new_since count is kept
JOB_TIMEOUT = 300
BUSY_TTL = JOB_TIMEOUT + 30  # s: a key's job (or a refresh) holds the key at most this long
BACKOFF = 300  # s: after a failed job no background job for the key
VIEWERS_TTL = 300
CAP = 1000  # rows counted per source: new_since is at least the count when a source reaches it
JOB = "accounts_intelligence.gst.fresh.recompute"
EVENT = "ai_gst_fresh"
SAVEPOINT = "ai_gst_fresh"

# (doctype, GSTIN column, a blank GSTIN is every GSTIN's, time column, condition): the records that change GST pages.
# The action log has no GSTIN and is never modified after it is written (creation).
SOURCES = (
	("Purchase Invoice", "company_gstin", False, "modified", "docstatus > 0"),
	("Sales Invoice", "company_gstin", False, "modified", "docstatus > 0"),
	("Journal Entry", "company_gstin", False, "modified", "docstatus > 0"),
	("Bill of Entry", "company_gstin", False, "modified", "docstatus > 0"),
	("ISD Recipient Invoice", "company_gstin", False, "modified", "docstatus > 0"),
	("GST Inward Supply", "company_gstin", False, "modified", None),
	("GST Return Log", "gstin", False, "modified", None),
	("Accounts Intelligence GST Reversal", "gstin", True, "modified", None),
	("Accounts Intelligence GST Period", "gstin", True, "modified", None),
	("Accounts Intelligence GST Return", "gstin", True, "modified", None),
	("Accounts Intelligence GST Annual", "gstin", True, "modified", None),
	("Accounts Intelligence GST Review", "gstin", True, "modified", None),
	("Accounts Intelligence GSTIN Status", "gstin", True, "modified", None),
	("Accounts Intelligence GST Log", None, True, "creation", None),
)
# The group server's pages read what the company sites sent.
GROUP_SOURCES = (
	("Accounts Intelligence GST Summary", None, True, "modified", None),
	("Accounts Intelligence GST Chain", None, True, "modified", None),
	("Accounts Intelligence Entity", None, True, "modified", None),
)
# Tables whose modified Frappe v16 does not index (it indexes creation): indexed on install and every migrate (setup).
INDEXED = (
	"Purchase Invoice",
	"Sales Invoice",
	"Journal Entry",
	"Bill of Entry",
	"ISD Recipient Invoice",
	"GST Inward Supply",
	"Accounts Intelligence Entity",
)


class Spec(NamedTuple):
	name: str  # "gst.api.overview"
	path: str  # "accounts_intelligence.gst.api.overview"
	fn: Callable  # the endpoint as written (its own checks, then the work)
	check: Callable  # roles and own GSTIN, before the cache is read: check(**arguments)
	scope: str  # "gstin": the records of the gstin argument (else the company's); "group": the group server's
	per_user: bool
	roles: tuple | None  # who is told an answer is fresh (None: the GST view roles)


_ENDPOINTS: dict[str, Spec] = {}


def cached(check: Callable, *, scope: str = "gstin", per_user: bool = False, roles=None):
	"""Serve the GET endpoint from the cache (the module docstring). check(**arguments) raises unless the user may read
	it; it runs before the cache is read. per_user: the answer depends on the user's own permissions. Put it under
	@frappe.whitelist(methods=["GET"]); the endpoint gains a refresh argument."""

	def decorate(fn):
		path = f"{fn.__module__}.{fn.__qualname__}"
		signature = inspect.signature(fn)
		_ENDPOINTS[path] = Spec(
			path.removeprefix("accounts_intelligence."), path, fn, check, scope, per_user, tuple(roles or ()) or None
		)

		@functools.wraps(fn)
		def wrapper(*args, refresh=None, **kwargs):
			spec = _ENDPOINTS[path]
			call = _arguments(signature, args, kwargs)
			spec.check(**call)
			return _serve(spec, call, str(refresh).strip().lower() in ("1", "true", "yes"))

		refresh = inspect.Parameter(
			"refresh", inspect.Parameter.KEYWORD_ONLY, default=None, annotation=str | int | None
		)
		wrapper.__signature__ = signature.replace(parameters=[*signature.parameters.values(), refresh])
		annotations = {**inspect.get_annotations(fn), "refresh": str | int | None}
		if "__annotate__" in functools.WRAPPER_ASSIGNMENTS:  # Python 3.14: frappe.whitelist's own wraps copies it
			wrapper.__annotate__ = _annotate(annotations)
		else:
			wrapper.__annotations__ = annotations
		wrapper.fresh_path = path
		return wrapper

	return decorate


def _annotate(annotations: dict):
	def annotate(format):
		if format == 1:  # annotationlib.Format.VALUE
			return dict(annotations)
		raise NotImplementedError

	return annotate


def _arguments(signature, args, kwargs) -> dict:
	"""The call's arguments by name, every one there: a blank string is the default."""
	bound = signature.bind(*args, **kwargs)
	bound.apply_defaults()
	call = {}
	for name, value in bound.arguments.items():
		if isinstance(value, str):
			value = value.strip()
		if value is None or value == "":
			default = signature.parameters[name].default
			value = None if default is inspect.Parameter.empty else default
		call[name] = value
	return call


# ── serving ─────────────────────────────────────────────────────────────────


def _serve(spec: Spec, call: dict, refresh: bool):
	own = _own(spec)
	key = _key(spec, call, own)
	if not cache.enabled():
		value = spec.fn(**call)
		_meta(key, now_datetime(), 0, False)
		return value
	entry = _read(key)
	if entry is None:
		entry = _work_out(spec, call, key)
		# worked out from short-cache values kept before it started: what changed since then is not in it
		older = entry["as_of"] < entry["at"]
		_meta(key, entry["as_of"], _new_since(spec, call, own, entry["as_of"]) if older else 0, False)
		return entry["value"]
	if refresh:
		if _age(entry) >= MIN_INTERVAL and _hold(key):
			try:
				entry = _work_out(spec, call, key, not_before=now_datetime())
			finally:
				_release(key)
			_publish(spec, [key], entry)
			_meta(key, entry["as_of"], 0, False)
			return entry["value"]
		refreshing = _queue(spec, call, key)
		_meta(key, entry["as_of"], _new_since(spec, call, own, entry["as_of"]), refreshing)
		return entry["value"]
	new_since = _new_since(spec, call, own, entry["as_of"])
	refreshing = _busy(key)
	if not refreshing and _age(entry) >= AUTO_AFTER and (new_since or _day_moved(entry)):
		refreshing = _queue(spec, call, key)
	_meta(key, entry["as_of"], new_since, refreshing)
	return entry["value"]


def _work_out(spec: Spec, call: dict, key: str, not_before=None, discard: bool = False) -> dict:
	"""Work the answer out and store it. as_of: when it started, or the oldest short-cache value it read (gst/cache.py
	marks it). not_before: short-cache values kept before then are not read (a job, a refresh: changes are there to
	see). discard: none of its writes are kept (a job; a GET request is rolled back by Frappe)."""
	start = now_datetime()
	local = frappe.local
	local.ai_gst_oldest, local.ai_gst_not_before = None, not_before
	if discard:
		frappe.db.savepoint(SAVEPOINT)
	try:
		value = spec.fn(**call)
	finally:
		oldest = local.ai_gst_oldest
		local.ai_gst_oldest = local.ai_gst_not_before = None
		if discard:
			try:
				frappe.db.rollback(save_point=SAVEPOINT)
			except Exception:
				pass  # it committed on its own: nothing left to undo
	entry = {"value": value, "as_of": min(start, oldest) if oldest else start, "at": start}
	_write(key, entry)
	return entry


def _queue(spec: Spec, call: dict, key: str) -> bool:
	"""Queue the key's job unless one (or a refresh) is on its way; whether one is."""
	if _backed_off(key):
		return False
	if not _hold(key):
		return True
	try:
		frappe.enqueue(
			JOB, queue="short", timeout=JOB_TIMEOUT, job_id=f"ai-gst-fresh-{_digest(key)}", deduplicate=True,
			enqueue_after_commit=_after_commit(), path=spec.path, call=call, key=key, asked=str(now_datetime()),
		)  # fmt: skip
	except Exception:
		_release(key)
		frappe.log_error(title="Accounts Intelligence: could not queue a GST page's refresh")
		return False
	return True


def recompute(path: str, call: dict, key: str, asked: str | None = None):
	"""Background (one per key): work the key's answer out again, as the user who asked, and tell the viewers. Nothing
	is worked out when nothing changed and the answer is younger than MIN_INTERVAL (a refresh asked too soon)."""
	spec = _ENDPOINTS.get(path)
	if spec is None and path.startswith("accounts_intelligence."):
		frappe.get_attr(path)  # imports its module: its endpoints register
		spec = _ENDPOINTS.get(path)
	if spec is None:
		frappe.throw(_("{0} is not a cached GST endpoint.").format(path), frappe.PermissionError)
	keys = [key]
	try:
		spec.check(**call)
		own = _own(spec)
		now_key = _key(spec, call, own)  # the epoch or the GSTINs may have moved since it was queued
		keys = list(dict.fromkeys([key, now_key]))
		entry = _read(now_key)
		if (
			entry is not None
			and _age(entry) < MIN_INTERVAL
			and not _day_moved(entry)
			and not _count(spec.scope == "group", _scope(spec, call, own), entry["as_of"])
		):
			_publish(spec, keys, entry)
			return
		not_before = get_datetime(asked) if asked else now_datetime()
		entry = _work_out(spec, call, now_key, not_before=not_before, discard=True)
		_publish(spec, keys, entry)
	except Exception:
		_back_off(key)
		frappe.log_error(title=f"Accounts Intelligence: a GST page's answer could not be worked out ({spec.name})")
		_publish(spec, keys, None, error=True)
	finally:
		_release(key)


# ── keys and the meta ───────────────────────────────────────────────────────


def _own(spec: Spec) -> tuple:
	"""The company's own GSTINs (none on the group server's pages)."""
	from accounts_intelligence import gst

	if spec.scope == "group" or not gst.enabled():
		return ()
	return tuple(gst.company_gstins(gst.site_company()))


def _scope(spec: Spec, call: dict, own: tuple) -> tuple:
	"""The GSTINs whose records change the answer."""
	gstin = call.get("gstin") if spec.scope == "gstin" else None
	return (gstin,) if gstin else own


def _key(spec: Spec, call: dict, own: tuple) -> str:
	parts = [frappe.local.site, spec.name, f"v{VERSION}", f"e{_epoch()}"]
	if spec.scope != "group":
		parts.append(f"own={_digest(','.join(own))}")
	if spec.per_user:
		parts.append(f"user={frappe.session.user}")
	parts += [f"{name}={'' if value is None else value}" for name, value in sorted(call.items())]
	return "|".join(parts)


def _digest(text: str) -> str:
	return hashlib.sha1(text.encode()).hexdigest()[:16]


def _meta(key: str, as_of, new_since: int, refreshing: bool):
	frappe.response["gst_meta"] = {
		"key": key,
		"as_of": _iso(as_of),
		"new_since": int(new_since or 0),
		"refreshing": bool(refreshing),
	}


def _iso(moment) -> str:
	"""ISO with the system time zone's offset: a browser elsewhere reads the same moment."""
	return get_datetime(moment).replace(microsecond=0, tzinfo=ZoneInfo(get_system_timezone())).isoformat()


def _age(entry) -> float:
	return (now_datetime() - entry["at"]).total_seconds()


def _day_moved(entry) -> bool:
	"""Worked out on an earlier day: due dates, overdue days and the open period move with the date."""
	return getdate(entry["as_of"]) < getdate(now_datetime())


# ── new_since ───────────────────────────────────────────────────────────────


def _sources(group: bool) -> tuple:
	"""The sources of this site (India Compliance's tables only where it is installed, with the columns read)."""
	return tuple(
		s for s in (GROUP_SOURCES if group else SOURCES)
		if frappe.db.table_exists(s[0]) and all(frappe.db.has_column(s[0], c) for c in (s[1], s[3]) if c)
	)  # fmt: skip


def _count_sql(sources, gstins) -> str | None:
	parts = []
	for doctype, column, blank_is_every, time, condition in sources:
		where = [f"`{time}` > %(since)s"]
		if column:
			mine = f"`{column}` in %(gstins)s" if gstins else None
			blank = f"ifnull(`{column}`, '') = ''" if blank_is_every else None
			either = [c for c in (mine, blank) if c]
			if not either:
				continue
			where.append(f"({' or '.join(either)})")
		if condition:
			where.append(condition)
		parts.append(f"(select 1 from `tab{doctype}` where {' and '.join(where)} limit {CAP})")
	if not parts:
		return None
	return f"select count(*) from ({' union all '.join(parts)}) changed"


def _count(group: bool, gstins: tuple, since) -> int:
	"""Records that change GST pages of the GSTINs (the group server's: what the sites sent) modified after since."""
	sql = _count_sql(_sources(group), gstins)
	if not sql:
		return 0
	try:
		return int(frappe.db.sql(sql, {"since": get_datetime(since), "gstins": tuple(gstins)})[0][0])
	except Exception:
		frappe.log_error(title="Accounts Intelligence: records changed since a GST answer could not be counted")
		return 0


def _new_since(spec: Spec, call: dict, own: tuple, as_of) -> int:
	"""_count, kept SINCE_TTL seconds per scope and as_of; a bump of the short cache's generation starts a new one."""
	group = spec.scope == "group"
	gstins = () if group else _scope(spec, call, own)
	generation = cache._generations(None)
	name = _redis(f"since|{_digest('group' if group else ','.join(gstins))}|{get_datetime(as_of).isoformat()}|{generation}")
	try:
		found = frappe.cache.get(name)
	except Exception:
		found = None
	if found is not None:
		return int(found)
	count = _count(group, gstins, as_of)
	try:
		frappe.cache.set(name, count, ex=SINCE_TTL)
	except Exception:
		pass
	return count


# ── the store ───────────────────────────────────────────────────────────────


def _redis(name: str) -> str:
	return frappe.cache.make_key(f"{PREFIX}|{frappe.local.site}|fresh|{name}")


def _read(key: str):
	try:
		raw = frappe.cache.get(_redis(f"v|{_digest(key)}"))
		return pickle.loads(zlib.decompress(raw)) if raw is not None else None
	except Exception:
		return None


def _write(key: str, entry: dict):
	try:
		raw = zlib.compress(pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL), 1)
		frappe.cache.set(_redis(f"v|{_digest(key)}"), raw, ex=LIFETIME)
	except Exception:
		pass  # no cache server: the next read works it out


def _hold(key: str) -> bool:
	"""Take the key for one job or refresh; False when it is taken."""
	try:
		return bool(frappe.cache.set(_redis(f"busy|{_digest(key)}"), 1, nx=True, ex=BUSY_TTL))
	except Exception:
		return False


def _busy(key: str) -> bool:
	try:
		return frappe.cache.get(_redis(f"busy|{_digest(key)}")) is not None  # (RedisWrapper.exists makes the key again)
	except Exception:
		return False


def _release(key: str):
	try:
		frappe.cache.delete(_redis(f"busy|{_digest(key)}"))
	except Exception:
		pass


def _back_off(key: str):
	try:
		frappe.cache.set(_redis(f"failed|{_digest(key)}"), 1, ex=BACKOFF)
	except Exception:
		pass


def _backed_off(key: str) -> bool:
	try:
		return frappe.cache.get(_redis(f"failed|{_digest(key)}")) is not None
	except Exception:
		return False


def _epoch() -> int:
	try:
		return int(frappe.cache.get(_redis("epoch")) or 0)
	except Exception:
		return 0


def new_epoch():
	"""Every stored answer is of the past (settings saved, a migrate): now, and again after the commit."""
	_incr_epoch()
	db = getattr(frappe.local, "db", None)
	if db:
		db.after_commit.add(_incr_epoch)


def _incr_epoch():
	try:
		frappe.cache.incr(_redis("epoch"))
	except Exception:
		pass


def clear():
	"""Forget every stored answer, count and mark of the site (tests)."""
	try:
		frappe.cache.delete_keys(f"{PREFIX}|{frappe.local.site}|fresh|")
	except Exception:
		pass


# ── telling the pages ───────────────────────────────────────────────────────


def _after_commit() -> bool:
	"""Whether this transaction is committed at its end: a job's (and a console's) is; a GET request's is rolled back
	(frappe.app.sync_database), so what waits for its commit would never happen."""
	request = getattr(frappe.local, "request", None)
	if request is None:
		return True
	return request.method not in ("GET", "HEAD") or bool(frappe.local.flags.commit)


def _publish(spec: Spec, keys, entry, error: bool = False):
	"""EVENT to the users who may see the answer: its user for a per-user answer, else every user with a view role."""
	if spec.per_user:
		users = [frappe.session.user]
	else:
		from accounts_intelligence.gst.api import VIEW_ROLES

		users = _viewers(spec.roles or VIEW_ROLES)
	after = _after_commit()
	for key in keys:
		message = {"key": key, "as_of": _iso(entry["as_of"]) if entry else None}
		if error:
			message["error"] = True
		for user in users:
			frappe.publish_realtime(EVENT, message, user=user, after_commit=after)


def _viewers(roles) -> list[str]:
	"""Enabled users with one of the roles, and Administrator (kept VIEWERS_TTL seconds)."""
	roles = tuple(sorted(roles))
	name = _redis(f"viewers|{_digest(','.join(roles))}")
	try:
		found = frappe.cache.get(name)
	except Exception:
		found = None
	if found is not None:
		return json.loads(found)
	users = frappe.db.sql_list(
		"""
		select distinct role.parent from `tabHas Role` role
		join `tabUser` user on user.name = role.parent
		where role.parenttype = 'User' and role.role in %(roles)s and user.enabled = 1
		""",
		{"roles": roles},
	)
	users = sorted({"Administrator", *users})
	try:
		frappe.cache.set(name, frappe.as_json(users), ex=VIEWERS_TTL)
	except Exception:
		pass
	return users


# ── install / migrate ───────────────────────────────────────────────────────


def setup():
	"""On install and every migrate: index modified where new_since reads it, and a new epoch (no answer worked out by
	the code before a deploy is served after it)."""
	for doctype in INDEXED:
		if not frappe.db.table_exists(doctype):
			continue
		try:
			frappe.db.add_index(doctype, ["modified"], index_name="modified")
		except Exception:
			frappe.log_error(title=f"Accounts Intelligence: could not index {doctype}.modified")
	new_epoch()
