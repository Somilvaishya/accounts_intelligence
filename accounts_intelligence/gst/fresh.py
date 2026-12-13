"""Cache-first GST pages (round 4, contract "Freshness"): stale-while-revalidate for every GET the GST pages call.

A cached endpoint (@fresh.cached) answers at once from the answer it stored last and says, beside it
(frappe.response["gst_meta"]), when that answer was worked out (as_of), how many records that change GST pages were
modified since (new_since) and whether a fresher one is being worked out (refreshing, refreshing_since). It is worked
out again only:

- now, when asked (refresh=1: the Refresh button, a page after a write), at most once per REFRESH_INTERVAL seconds per
  key; asked sooner, or while a job holds the key, the stored answer is served and a job is queued. A key held longer
  than STUCK_AFTER seconds (a job lost, no worker, a backed-up queue) does not stop refresh=1: it works the answer out
  in the request;
- in the background, when records changed since as_of (or the day moved on): at most one job per key per
  MIN_INTERVAL seconds (queue "short", deduplicated, never two at once). A change seen sooner is due when the
  MIN_INTERVAL is up: the sweep (every minute) queues its job then; a job done is checked again MIN_INTERVAL after it
  started, and records changed while it worked bring one more job (one, not a chain: a page open asks again). A job
  tells the GST viewers when it is done (realtime EVENT, after its commit) and their pages load the new answer.

live=1, only on an endpoint whose figures a confirmation shows right before a write (@cached(live=True)): the answer
is worked out in the request from live rows (no short-cache value kept before it) and neither stored nor announced.

An answer lives until it is replaced (at most LIFETIME); nothing else expires it, so a page reload never works it out
again by itself. With no answer stored (the first visit, a new key) it is worked out in the request.

The endpoint's check (roles, own GSTIN) runs before the cache is read. A key is a digest (nothing in clear reaches the
browser) of the site, the endpoint, its arguments (blank is the default), a digest of the company's own GSTINs, the
settings epoch (moved by a settings save, India Compliance's GST Settings too, and by every migrate: an answer of code
before a deploy is never served after it) and, for an answer that depends on the user's own permissions (per_user),
the user.

new_since: one bounded query (at most CAP rows per source, on indexed modified) over the records that change GST
pages (SOURCES), kept SINCE_TTL seconds: a key of a GSTIN counts that GSTIN's records and the company's that name no
GSTIN (journal entries, payments, our records with a blank GSTIN) and the GST Log rows that name it; a company key
counts every GSTIN's. A key of a period whose GSTR-3B is filed and locked counts only its GSTIN's records of that
period. A write through the app's doc events bumps the short cache's generation (gst/cache.py), which starts a new
count at once.

Writes never read this cache (no POST endpoint is cached), nor the short one (cache.enabled is off in a POST). A job
keeps none of the writes of what it works out (a savepoint is rolled back), as a GET request keeps none. Off in tests
unless frappe.flags.ai_gst_cache_in_test (the short cache's rule): every call then works its answer out, and the meta
still says when.
"""

import datetime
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
from frappe.utils import add_to_date, background_jobs, get_datetime, get_system_timezone, getdate, now_datetime

from accounts_intelligence.gst import cache

PREFIX = "ai_gst"
VERSION = "2"  # raise when what is stored changes shape
REFRESH_INTERVAL = 15  # s: refresh=1 works a key out again at most this often
MIN_INTERVAL = 120  # s: at most one background work-out per key this often (the debounce)
STUCK_AFTER = 60  # s: a key held this long (a job lost or stuck) no longer stops refresh=1
LIFETIME = 24 * 3600  # s: the longest an answer is kept
SINCE_TTL = 10  # s: how long a new_since count is kept
JOB_TIMEOUT = 300
BUSY_TTL = JOB_TIMEOUT + 30  # s: a key's job (or a refresh) holds the key at most this long
BACKOFF = 300  # s: after a failed job no background job for the key
DUE_TTL = 600  # s: a due key whose job cannot be queued is given up this long after it was due
VIEWERS_TTL = 60
CAP = 1000  # rows counted per source: new_since is at least the count when a source reaches it
JOB = "accounts_intelligence.gst.fresh.recompute"
EVENT = "ai_gst_fresh"
SAVEPOINT = "ai_gst_fresh"
PERIOD = "Accounts Intelligence GST Period"


class Source(NamedTuple):
	"""A table whose records change GST pages."""

	doctype: str
	gstin: str | None = None  # its GSTIN column (None: its rows name no GSTIN)
	blank: bool = False  # a row with a blank GSTIN is every GSTIN's (of the site's company, where company is named)
	time: str = "modified"
	condition: str | None = None
	company: str | None = None  # the company column a row with a blank GSTIN must match
	dates: str | None = None  # the date column that puts a row in a period
	periods: tuple = ()  # the MMYYYY columns that put a row in a period
	prefixed: bool = False  # the GST Log: a row is a GSTIN's when its message starts "<GSTIN>:"


_BOOKS = "docstatus > 0"
SOURCES = (
	Source("Purchase Invoice", "company_gstin", condition=_BOOKS, dates="posting_date", periods=("ai_itc_claimed_in",)),
	Source("Sales Invoice", "company_gstin", condition=_BOOKS, dates="posting_date"),
	# journal entries and payments with no company GSTIN (TDS receivable, payroll, Rule 37's day 180, advances):
	# every GSTIN's of the company (over-counted, never missed)
	Source("Journal Entry", "company_gstin", True, condition=_BOOKS, company="company", dates="posting_date"),
	Source("Payment Entry", "company_gstin", True, condition=_BOOKS, company="company", dates="posting_date"),
	Source("Bill of Entry", "company_gstin", condition=_BOOKS, dates="posting_date", periods=("ai_itc_claimed_in",)),
	Source("ISD Recipient Invoice", "company_gstin", condition=_BOOKS, dates="posting_date",
		   periods=("ai_itc_claimed_in",)),  # fmt: skip
	Source("GST Inward Supply", "company_gstin", periods=("return_period_2b", "sup_return_period")),
	Source("GST Return Log", "gstin", periods=("return_period",)),
	Source("GSTR Import Log", "gstin", periods=("return_period",)),
	Source("Accounts Intelligence GST Reversal", "gstin", True, periods=("period", "due_period", "reclaim_period")),
	Source(PERIOD, "gstin", True, periods=("period",)),
	Source("Accounts Intelligence GST Return", "gstin", True, periods=("period",)),
	Source("Accounts Intelligence GST Annual", "gstin", True),
	Source("Accounts Intelligence GST Review", "gstin", True, periods=("period",)),
	Source("Accounts Intelligence GSTIN Status", "gstin", True),
	Source("Accounts Intelligence GST Case", "gstin", True),
	# The action log names no GSTIN and is never modified after it is written (creation). A refusal changes nothing;
	# what a claim, an IMS action, an explanation or a tie-out changes is counted in its own records, so a key of a
	# GSTIN counts only the rows that name it (a pull's, an upload's: "<GSTIN>: ...").
	Source("Accounts Intelligence GST Log", time="creation", condition="action != 'Blocked' and result != 'Refused'",
		   prefixed=True),  # fmt: skip
)
# The group server's pages read what the company sites sent.
GROUP_SOURCES = (
	Source("Accounts Intelligence GST Summary"),
	Source("Accounts Intelligence GST Chain"),
	Source("Accounts Intelligence Entity"),
)
# Tables whose modified Frappe v16 does not index (it indexes creation): indexed on install and every migrate (setup).
INDEXED = (
	"Purchase Invoice",
	"Sales Invoice",
	"Journal Entry",
	"Payment Entry",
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
	live: bool = False  # live=1 honoured: its figures are shown right before a write


_ENDPOINTS: dict[str, Spec] = {}


def cached(check: Callable, *, scope: str = "gstin", per_user: bool = False, roles=None, live: bool = False):
	"""Serve the GET endpoint from the cache (the module docstring). check(**arguments) raises unless the user may read
	it; it runs before the cache is read. per_user: the answer depends on the user's own permissions. live: a
	confirmation shows its figures right before a write, so live=1 works it out in the request. Put it under
	@frappe.whitelist(methods=["GET"]); the endpoint gains the refresh and live arguments."""

	def decorate(fn):
		path = f"{fn.__module__}.{fn.__qualname__}"
		signature = inspect.signature(fn)
		_ENDPOINTS[path] = Spec(
			path.removeprefix("accounts_intelligence."), path, fn, check, scope, per_user, tuple(roles or ()) or None,
			bool(live),
		)  # fmt: skip

		@functools.wraps(fn)
		def wrapper(*args, refresh=None, live=None, **kwargs):
			spec = _ENDPOINTS[path]
			call = _arguments(signature, args, kwargs)
			spec.check(**call)
			if _yes(live):
				if not spec.live:
					frappe.throw(_("{0} is not worked out live: ask for it with refresh=1.").format(spec.name))
				return _live(spec, call)
			return _serve(spec, call, _yes(refresh))

		extra = [
			inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=str | int | None)
			for name in ("refresh", "live")
		]
		wrapper.__signature__ = signature.replace(parameters=[*signature.parameters.values(), *extra])
		annotations = {**inspect.get_annotations(fn), "refresh": str | int | None, "live": str | int | None}
		if "__annotate__" in functools.WRAPPER_ASSIGNMENTS:  # Python 3.14: frappe.whitelist's own wraps copies it
			wrapper.__annotate__ = _annotate(annotations)
		else:
			wrapper.__annotations__ = annotations
		wrapper.fresh_path = path
		wrapper.fresh_live = bool(live)
		return wrapper

	return decorate


def _yes(value) -> bool:
	return str(value).strip().lower() in ("1", "true", "yes")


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
		_meta(key, now_datetime(), 0, None)
		return value
	entry = _read(key)
	if entry is None:
		entry = _work_out(spec, call, key)
		# worked out from short-cache values kept before it started: what changed since then is not in it
		older = entry["as_of"] < entry["at"]
		_meta(key, entry["as_of"], _new_since(spec, call, own, entry["as_of"]) if older else 0, None)
		return entry["value"]
	if refresh and _age(entry) >= REFRESH_INTERVAL:
		mark = _hold(key) or _take_stuck(key)
		if mark:
			try:
				entry = _work_out(spec, call, key, not_before=now_datetime())
			finally:
				_release(key, mark[1])
			_publish(spec, [key], entry)
			_meta(key, entry["as_of"], 0, None)
			return entry["value"]
	new_since = _new_since(spec, call, own, entry["as_of"])
	mark = _mark(key)
	if mark is None and refresh:
		mark = _queue(spec, call, key)
	elif mark is None and (new_since or _day_moved(entry)):
		if _age(entry) >= MIN_INTERVAL:
			mark = _queue(spec, call, key)
		else:
			_due(spec, call, key, add_to_date(entry["at"], seconds=MIN_INTERVAL))
	_meta(key, entry["as_of"], new_since, mark[0] if mark else None)
	return entry["value"]


def _live(spec: Spec, call: dict):
	"""Work the answer out now from live rows (no short-cache value kept before it) and keep it nowhere."""
	key = _key(spec, call, _own(spec))
	start = now_datetime()
	local = frappe.local
	before = getattr(local, "ai_gst_not_before", None)
	local.ai_gst_not_before = start
	try:
		value = spec.fn(**call)
	finally:
		local.ai_gst_not_before, local.ai_gst_oldest = before, None
	_meta(key, start, 0, None)
	return value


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


def _queue(spec: Spec, call: dict, key: str, follow_up: bool = False):
	"""Queue the key's job unless one (or a refresh) holds the key: the mark (since, token) of the one on its way, or
	None. Never claims a job it did not queue: one already queued under the key's job id (lost, or waiting in a
	backed-up queue) leaves the key free, so refresh=1 can work it out."""
	if _backed_off(key):
		return None
	mark = _hold(key)
	if mark is None:
		return _mark(key)
	job_id = f"ai-gst-fresh-{key}"
	after = _after_commit()
	try:
		if background_jobs.is_job_enqueued(job_id):
			_release(key, mark[1])
			return None
		job = frappe.enqueue(
			JOB, queue="short", timeout=JOB_TIMEOUT, job_id=job_id, deduplicate=True, enqueue_after_commit=after,
			path=spec.path, call=call, key=key, asked=str(now_datetime()), follow_up=follow_up,
		)  # fmt: skip
	except Exception:
		_release(key, mark[1])
		frappe.log_error(title="Accounts Intelligence: could not queue a GST page's refresh")
		return None
	if job is None and not after:  # deduplicated: the job id is queued or running already
		_release(key, mark[1])
		return None
	return mark


def _spec(path: str) -> Spec:
	spec = _ENDPOINTS.get(path)
	if spec is None and path.startswith("accounts_intelligence."):
		frappe.get_attr(path)  # imports its module: its endpoints register
		spec = _ENDPOINTS.get(path)
	if spec is None:
		frappe.throw(_("{0} is not a cached GST endpoint.").format(path), frappe.PermissionError)
	return spec


def recompute(path: str, call: dict, key: str, asked: str | None = None, follow_up: bool = False):
	"""Background (one per key): work the key's answer out again, as the user who asked, and tell the viewers. Nothing
	is worked out when nothing changed and the answer is younger than REFRESH_INTERVAL (a refresh asked too soon).
	Unless it is itself the one more (follow_up), the key is due again MIN_INTERVAL after it started: what changed
	while it worked is worked out then (the sweep)."""
	spec = _spec(path)
	keys, mark = [key], None
	try:
		spec.check(**call)
		mark = _take(key)  # held from now: refreshing_since says when the work started
		own = _own(spec)
		now_key = _key(spec, call, own)  # the epoch or the GSTINs may have moved since it was queued
		keys = list(dict.fromkeys([key, now_key]))
		entry = _read(now_key)
		if (
			entry is not None
			and _age(entry) < REFRESH_INTERVAL
			and not _day_moved(entry)
			and not _count(spec, call, own, entry["as_of"])
		):
			_publish(spec, keys, entry)
			return
		not_before = get_datetime(asked) if asked else now_datetime()
		entry = _work_out(spec, call, now_key, not_before=not_before, discard=True)
		_publish(spec, keys, entry)
		if not follow_up:
			# counted then, in the sweep's own transaction: this one cannot see what others commit while it runs
			_due(spec, call, now_key, add_to_date(entry["at"], seconds=MIN_INTERVAL))
	except Exception:
		_back_off(key)
		frappe.log_error(title=f"Accounts Intelligence: a GST page's answer could not be worked out ({spec.name})")
		_publish(spec, keys, None, error=True)
	finally:
		_release(key, mark[1] if mark else None)


# ── due keys and the sweep ──────────────────────────────────────────────────


def _ts(moment) -> float:
	return get_datetime(moment).timestamp()


def _due(spec: Spec, call: dict, key: str, at):
	"""The key's job is to be queued at at (unless it is due earlier already), if its records changed by then."""
	task = {"path": spec.path, "call": call, "key": key, "user": frappe.session.user}
	try:
		pipe = frappe.cache.pipeline()
		pipe.set(_redis(f"due|{key}"), json.dumps(task, default=str), ex=MIN_INTERVAL + DUE_TTL + 120)
		pipe.zadd(_redis("due"), {key: _ts(at)}, nx=True)
		# given up long ago (no scheduler on the site): never more than the keys of the last DUE_TTL
		pipe.zremrangebyscore(_redis("due"), "-inf", _ts(now_datetime()) - DUE_TTL)
		pipe.expire(_redis("due"), LIFETIME)
		pipe.execute()
	except Exception:
		pass  # no cache server: nothing is stored either


def _due_at(key: str):
	"""When the key is due (None: it is not)."""
	try:
		score = frappe.cache.zscore(_redis("due"), key)
	except Exception:
		return None
	return None if score is None else datetime.datetime.fromtimestamp(score)


def _forget_due(key: str):
	try:
		frappe.cache.zrem(_redis("due"), key)
		frappe.cache.delete(_redis(f"due|{key}"))
	except Exception:
		pass


def sweep():
	"""Every minute (scheduler): queue the job of each key whose time has come and whose records changed since its
	answer (or whose day moved on). A key that cannot be queued yet (a job holds it) stays due, at most DUE_TTL."""
	now = now_datetime()
	try:
		keys = frappe.cache.zrangebyscore(_redis("due"), "-inf", _ts(now))
	except Exception:
		return
	for key in keys:
		key = key.decode() if isinstance(key, bytes) else key
		if not _follow(key, now):
			_forget_due(key)


def _follow(key: str, now) -> bool:
	"""One due key: whether it stays due."""
	try:
		raw = frappe.cache.get(_redis(f"due|{key}"))
		score = frappe.cache.zscore(_redis("due"), key)
	except Exception:
		return False
	if raw is None or score is None or score < _ts(now) - DUE_TTL or _backed_off(key):
		return False
	task = json.loads(raw)
	user = frappe.session.user
	try:
		frappe.set_user(task["user"])
		spec = _spec(task["path"])
		call = task["call"]
		spec.check(**call)
		own = _own(spec)
		if _key(spec, call, own) != key:
			return False  # the epoch or the GSTINs moved: a new key, worked out when it is next asked
		entry = _read(key)
		if entry is None or not (_day_moved(entry) or _count(spec, call, own, entry["as_of"])):
			return False
		if _age(entry) < MIN_INTERVAL:  # worked out since (a refresh): due again when its interval is up
			frappe.cache.zadd(_redis("due"), {key: _ts(add_to_date(entry["at"], seconds=MIN_INTERVAL))}, xx=True)
			return True
		if _mark(key):
			return True
		return _queue(spec, call, key, follow_up=True) is None
	except Exception:
		return False  # the user may no longer read it, or its endpoint is gone: the next ask works it out
	finally:
		frappe.set_user(user)


# ── keys and the meta ───────────────────────────────────────────────────────


def _own(spec: Spec) -> tuple:
	"""The company's own GSTINs (none on the group server's pages)."""
	from accounts_intelligence import gst

	if spec.scope == "group" or not gst.enabled():
		return ()
	return tuple(gst.company_gstins(gst.site_company()))


def _key(spec: Spec, call: dict, own: tuple) -> str:
	"""The answer's key: a digest, so no GSTIN, argument or user reaches the browser in clear."""
	parts = [frappe.local.site, spec.name, f"v{VERSION}", f"e{_epoch()}"]
	if spec.scope != "group":
		parts.append(f"own={_digest(','.join(own))}")
	if spec.per_user:
		parts.append(f"user={frappe.session.user}")
	parts += [f"{name}={'' if value is None else value}" for name, value in sorted(call.items())]
	return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _digest(text: str) -> str:
	return hashlib.sha1(text.encode()).hexdigest()[:16]


def _meta(key: str, as_of, new_since: int, refreshing_since):
	frappe.response["gst_meta"] = {
		"key": key,
		"as_of": _iso(as_of),
		"new_since": int(new_since or 0),
		"refreshing": refreshing_since is not None,
		"refreshing_since": _iso(refreshing_since) if refreshing_since is not None else None,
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


class Scope(NamedTuple):
	group: bool
	gstins: tuple  # the GSTINs whose records count
	company_wide: bool  # no gstin argument: every GSTIN's, and every GST Log row
	company: str | None
	months: tuple = ()  # a filed and locked GSTR-3B period: only its GSTIN's records of these months count
	first: object = None
	last: object = None


def _scope(spec: Spec, call: dict, own: tuple) -> Scope:
	"""What new_since counts for the key."""
	if spec.scope == "group":
		return Scope(True, (), True, None)
	from accounts_intelligence import gst

	gstin = call.get("gstin") if spec.scope == "gstin" else None
	company = gst.site_company() if own else None
	if not gstin:
		return Scope(False, own, True, company)
	months = _locked_months(gstin, call.get("period"))
	if not months:
		return Scope(False, (gstin,), False, company)
	from accounts_intelligence.gst import periods

	last = add_to_date(periods.to_date(periods.shift(months[-1], 1)), days=-1)
	return Scope(False, (gstin,), False, company, months, periods.to_date(months[0]), last)


def _locked_months(gstin: str, period) -> tuple:
	"""The months of the GSTR-3B return period is in, when that return is filed and locked (tieout.py); else ()."""
	from accounts_intelligence.gst import periods

	if not isinstance(period, str) or not periods.is_valid(period):
		return ()
	try:
		with periods.cached():  # the filing preference read once
			quarterly = periods.is_quarterly(gstin, period)
			end = periods.return_period(gstin, period)
		if not frappe.db.get_value(PERIOD, {"gstin": gstin, "period": end, "locked": 1}, "name"):
			return ()
	except Exception:
		return ()
	return (periods.shift(end, -2), periods.shift(end, -1), end) if quarterly else (end,)


def _scope_name(spec: Spec, call: dict, own: tuple) -> str:
	if spec.scope == "group":
		return "group"
	gstin = call.get("gstin") if spec.scope == "gstin" else None
	return f"{gstin or ','.join(own)}|{'' if not gstin else call.get('period') or ''}"


def _sources(group: bool) -> tuple:
	"""The sources of this site (India Compliance's tables only where it is installed), with the columns it has."""
	found = []
	for s in GROUP_SOURCES if group else SOURCES:
		if not frappe.db.table_exists(s.doctype):
			continue
		if not all(frappe.db.has_column(s.doctype, c) for c in (s.gstin, s.time) if c):
			continue
		has = functools.partial(frappe.db.has_column, s.doctype)
		found.append(
			s._replace(
				company=s.company if s.company and has(s.company) else None,
				dates=s.dates if s.dates and has(s.dates) else None,
				periods=tuple(c for c in s.periods if has(c)),
			)
		)
	return tuple(found)


def _count_sql(sources, scope: Scope) -> tuple[str | None, dict]:
	params = {"gstins": tuple(scope.gstins), "company": scope.company, "months": tuple(scope.months),
			  "first": scope.first, "last": scope.last}  # fmt: skip
	parts = []
	for s in sources:
		where = [f"`{s.time}` > %(since)s"]
		if s.condition:
			where.append(f"({s.condition})")
		if scope.months:
			inside = ([f"`{s.dates}` between %(first)s and %(last)s"] if s.dates else []) + [
				f"`{c}` in %(months)s" for c in s.periods
			]
			if not s.gstin or not inside:
				continue
			where += [f"`{s.gstin}` in %(gstins)s", f"({' or '.join(inside)})"]
		elif s.gstin:
			either = [f"`{s.gstin}` in %(gstins)s"] if scope.gstins else []
			if s.blank and (scope.company or not s.company):
				blank = f"ifnull(`{s.gstin}`, '') = ''"
				either.append(f"({blank} and `{s.company}` = %(company)s)" if s.company else blank)
			if not either:
				continue
			where.append(f"({' or '.join(either)})")
		elif s.prefixed and not scope.company_wide:
			if not scope.gstins:
				continue
			likes = []
			for i, gstin in enumerate(scope.gstins):
				params[f"named{i}"] = f"{gstin}:%"
				likes.append(f"`message` like %(named{i})s")
			where.append(f"({' or '.join(likes)})")
		parts.append(f"(select 1 from `tab{s.doctype}` where {' and '.join(where)} limit {CAP})")
	if not parts:
		return None, params
	return f"select count(*) from ({' union all '.join(parts)}) changed", params


def _count(spec: Spec, call: dict, own: tuple, since) -> int:
	"""Records that change the key's answer (the group server's: what the sites sent) modified after since."""
	scope = _scope(spec, call, own)
	sql, params = _count_sql(_sources(scope.group), scope)
	if not sql:
		return 0
	try:
		return int(frappe.db.sql(sql, {**params, "since": get_datetime(since)})[0][0])
	except Exception:
		frappe.log_error(title="Accounts Intelligence: records changed since a GST answer could not be counted")
		return 0


def _new_since(spec: Spec, call: dict, own: tuple, as_of) -> int:
	"""_count, kept SINCE_TTL seconds per scope and as_of; a bump of the short cache's generation starts a new one."""
	generation = cache._generations(None)
	name = _redis(f"since|{_digest(_scope_name(spec, call, own))}|{get_datetime(as_of).isoformat()}|{generation}")
	try:
		found = frappe.cache.get(name)
	except Exception:
		found = None
	if found is not None:
		return int(found)
	count = _count(spec, call, own, as_of)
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
		raw = frappe.cache.get(_redis(f"v|{key}"))
		return pickle.loads(zlib.decompress(raw)) if raw is not None else None
	except Exception:
		return None


def _write(key: str, entry: dict):
	try:
		raw = zlib.compress(pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL), 1)
		frappe.cache.set(_redis(f"v|{key}"), raw, ex=LIFETIME)
	except Exception:
		pass  # no cache server: the next read works it out


# The busy mark: "<when it was taken>|<token>". Whoever takes it releases only its own (the token).


def _take(key: str, at=None, only_if_free: bool = False):
	"""Take the key for one job or refresh (only_if_free: unless it is taken): (since, token), or None."""
	since = get_datetime(at) if at else now_datetime()
	token = frappe.generate_hash(length=12)
	try:
		done = frappe.cache.set(_redis(f"busy|{key}"), f"{since.isoformat()}|{token}", nx=only_if_free, ex=BUSY_TTL)
	except Exception:
		return None
	return (since, token) if done else None


def _hold(key: str):
	return _take(key, only_if_free=True)


def _take_stuck(key: str):
	"""Take the key over from a job that has held it STUCK_AFTER seconds or more (lost, no worker): (since, token)."""
	mark = _mark(key)
	if mark is None or (now_datetime() - mark[0]).total_seconds() < STUCK_AFTER:
		return None
	return _take(key)


def _mark(key: str):
	"""(since, token) of the job or refresh that holds the key, or None."""
	try:
		raw = frappe.cache.get(_redis(f"busy|{key}"))  # (RedisWrapper.exists makes the key again)
	except Exception:
		return None
	if raw is None:
		return None
	since, _sep, token = (raw.decode() if isinstance(raw, bytes) else str(raw)).partition("|")
	try:
		return get_datetime(since), token
	except Exception:
		return now_datetime(), token


def _release(key: str, token: str | None = None):
	"""Free the key: only its own mark when token is given."""
	try:
		if token is not None:
			mark = _mark(key)
			if mark is None or mark[1] != token:
				return
		frappe.cache.delete(_redis(f"busy|{key}"))
	except Exception:
		pass


def _back_off(key: str):
	try:
		frappe.cache.set(_redis(f"failed|{key}"), 1, ex=BACKOFF)
	except Exception:
		pass


def _backed_off(key: str) -> bool:
	try:
		return frappe.cache.get(_redis(f"failed|{key}")) is not None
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
	"""Forget every stored answer, count, mark and due key of the site (tests)."""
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
	"""EVENT to the users who may see the answer: its user for a per-user answer, else every user with a view role.
	{key, as_of (+ error)}: the key is a digest, so nothing in clear goes through the socket."""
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
