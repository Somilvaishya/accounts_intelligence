"""A short cache of what the GST pages work out (round 2 review, item 1): the all-areas issues and the Claims tabs that
overview, next actions, close steps, the issues list and the group snapshot all read, kept in frappe.cache for TTL
seconds per GSTIN.

Round 4: the pages are served by gst/fresh.py (an answer is kept until replaced and says how old it is); this cache is
what lets the answers fresh.py works out at about the same time (overview, verdict, next actions after a write) share
one computation of the issues and tabs, and it never hands one of them a value older than the changes it is worked
out for:
- a value is kept with the time it was worked out; a read inside fresh's work-out marks the oldest one it used
  (frappe.local.ai_gst_oldest: the answer's as_of) and skips one kept before frappe.local.ai_gst_not_before (a job or
  a refresh: what changed must be seen);
- writes never read it: off in a POST request.

A key names the site, what was worked out, the GSTIN ("*" for the company as a whole), its arguments, today and the
generation it was worked out at. Every write that changes what the pages show bumps a generation: one GSTIN's
(a bill, a document or a period of that GSTIN) or all of them (a claim, an IMS action, an explanation, a pull: every
row of the GST Log, settings). A key of a GSTIN reads the generation of all and of the GSTIN; the company's key reads
"*", which every bump moves (and which also starts a new new_since count in gst/fresh.py). A bump is made at once
(this request reads its own writes) and again after the commit (a request that read the old rows in between cannot
keep them). A value worked out while this transaction has writes of its own is dropped by a bump if the transaction
is rolled back.

Values go through pickle each time: a caller may change what it gets without changing the cache. Off in tests unless
frappe.flags.ai_gst_cache_in_test is set (a test changes rows between reads the way no request does).
"""

import pickle

import frappe
from frappe.utils import now_datetime, today

TTL = 60
PREFIX = "ai_gst"
# raise when what is cached changes shape, or was worked out wrongly: a value of an older version is never read (4: the
# issues read GSTR-3B 6.1's credit used the GSTN way, B1 watches suppliers; a value an old worker kept is not read)
VERSION = "4"
ALL, COMPANY = "all", "*"


def enabled() -> bool:
	if (frappe.flags.in_test or getattr(frappe, "in_test", False)) and not frappe.flags.ai_gst_cache_in_test:
		return False
	request = getattr(frappe.local, "request", None)
	if request is not None and getattr(request, "method", "GET") not in ("GET", "HEAD"):
		return False  # a write works on live rows
	return bool(getattr(frappe.local, "site", None))


def _redis_key(name: str) -> str:
	return frappe.cache.make_key(f"{PREFIX}|{frappe.local.site}|{name}")


def _generations(gstin) -> tuple | None:
	"""The generations a key of the GSTIN (None: the company) is worked out at; None when the cache cannot be read."""
	names = [COMPANY] if not gstin else [ALL, gstin]
	try:
		values = frappe.cache.mget([_redis_key(f"gen|{n}") for n in names])
	except Exception:
		return None
	return tuple(int(v or 0) for v in values)


def stamp() -> str:
	"""The company's generation: it moves with every write that changes what the GST pages show (any GSTIN). The pages
	check it every 10 seconds (api.pulse) and load again only when it moved. "" when the cache cannot be read."""
	found = _generations(None)
	return str(found[0]) if found else ""


def key(kind: str, gstin, args: tuple, generations=None) -> str:
	generations = generations if generations is not None else _generations(gstin)
	parts = [frappe.local.site, VERSION, kind, gstin or COMPANY, *(str(g) for g in generations or ()), today(),
			 *map(str, args)]  # fmt: skip
	return "|".join(parts)


def bump(gstins=None):
	"""What was worked out for the GSTINs (every GSTIN when None) is stale: now, and again after the commit."""
	names = [ALL] if not gstins else [g for g in dict.fromkeys(gstins) if g]
	if not names:
		return
	_incr(names)
	pending = getattr(frappe.local, "ai_gst_cache_pending", None)
	if pending is None:
		pending = frappe.local.ai_gst_cache_pending = set()
		db = getattr(frappe.local, "db", None)
		if db:
			db.after_commit.add(_after_commit)
			db.after_rollback.add(_forget)
	pending.update(names)


def bump_all():
	bump()


def _incr(names):
	try:
		pipe = frappe.cache.pipeline()
		for name in [*names, COMPANY]:
			pipe.incr(_redis_key(f"gen|{name}"))
		pipe.execute()
	except Exception:
		pass  # no cache server: nothing is cached either


def _after_commit():
	pending = getattr(frappe.local, "ai_gst_cache_pending", None) or set()
	frappe.local.ai_gst_cache_pending = None
	if pending:
		_incr(pending)


def _forget():
	frappe.local.ai_gst_cache_pending = None


def on_change(doc, method=None):
	"""doc_events: a bill, sales document, journal entry or supplier document of a GSTIN changed."""
	from accounts_intelligence import gst

	gstin = doc.get("company_gstin")
	try:
		own = gst.enabled() and gstin in gst.company_gstins(gst.site_company())
	except Exception:
		own = False
	bump([gstin] if own else None)


def on_settings_change(doc=None, method=None):
	from accounts_intelligence.gst import fresh

	bump()
	fresh.new_epoch()


def on_record_change(doc, method=None):
	"""doc_events of Accounts Intelligence's own GST records (period, return, annual, reversal, review, GSTIN status)."""
	gstin = doc.name if doc.doctype == "Accounts Intelligence GSTIN Status" else doc.get("gstin")
	bump([gstin] if gstin else None)


def _read(name):
	try:
		raw = frappe.cache.get(_redis_key(name))
	except Exception:
		return None
	if raw is None:
		return None
	at, value = pickle.loads(raw)
	local = frappe.local
	not_before = getattr(local, "ai_gst_not_before", None)
	if not_before and at < not_before:
		return None
	oldest = getattr(local, "ai_gst_oldest", None)
	if oldest is None or at < oldest:
		local.ai_gst_oldest = at
	return value


def _write(name, value, gstin):
	try:
		raw = pickle.dumps((now_datetime(), value), protocol=pickle.HIGHEST_PROTOCOL)
		frappe.cache.set(_redis_key(name), raw, ex=TTL)
	except Exception:
		return
	db = getattr(frappe.local, "db", None)
	if db and db.transaction_writes and not getattr(frappe.local, "ai_gst_cache_rollback", False):
		# worked out with rows this transaction may not keep
		frappe.local.ai_gst_cache_rollback = True
		db.after_rollback.add(_after_rollback)
		db.after_commit.add(_clear_rollback_flag)


def _after_rollback():
	frappe.local.ai_gst_cache_rollback = False
	_incr([ALL])


def _clear_rollback_flag():
	frappe.local.ai_gst_cache_rollback = False


def get(kind: str, gstin, args: tuple, compute):
	"""compute() for the GSTIN (None: the company), from the cache when it is there at the current generation."""
	if not enabled():
		return compute()
	generations = _generations(gstin)
	if generations is None:
		return compute()
	name = key(kind, gstin, args, generations)
	found = _read(name)
	if found is not None:
		return found
	value = compute()
	if _generations(gstin) == generations:  # nothing changed while it was worked out
		_write(name, value, gstin)
	return value


# ── what is cached ──────────────────────────────────────────────────────────


def _every() -> list[str]:
	from accounts_intelligence import gst

	return gst.company_gstins(gst.site_company()) if gst.enabled() else []


def _whole(kind, args, work_out_all, part):
	"""The company's value (under "*"), every GSTIN's part of it kept too when worked out."""
	company = _generations(None)
	if company is None:
		return work_out_all()
	name = key(kind, None, args, company)
	found = _read(name)
	if found is not None:
		return found
	every = _every()
	before = {g: _generations(g) for g in every}
	whole = work_out_all()
	if _generations(None) == company:
		_write(name, whole, None)
	for g in every:
		if before[g] is not None and _generations(g) == before[g]:
			_write(key(kind, g, args, before[g]), part(whole, g), g)
	return whole


def _parts(kind, args, gstins, work_out_all, work_out_one, part) -> dict:
	"""{GSTIN: value} of the GSTINs, each from its own key, else from the company's value when that is kept; when
	more than one GSTIN is not kept, the company's value is worked out once and split (part(whole, gstin))."""
	gstins = list(dict.fromkeys(gstins))
	if not enabled():
		if len(gstins) > 1:
			whole = work_out_all()
			return {g: part(whole, g) for g in gstins}
		return {g: work_out_one(g) for g in gstins}
	result, missing = {}, []
	for g in gstins:
		generations = _generations(g)
		found = _read(key(kind, g, args, generations)) if generations is not None else None
		if found is None:
			missing.append(g)
		else:
			result[g] = found
	if len(missing) > 1 or (missing and set(missing) == set(_every())):
		whole = _whole(kind, args, work_out_all, part)
		result.update({g: part(whole, g) for g in missing})
	elif missing:
		g = missing[0]
		company = _generations(None)
		whole = _read(key(kind, None, args, company)) if company is not None else None
		result[g] = part(whole, g) if whole is not None else get(kind, g, args, lambda: work_out_one(g))
	return result


def _issues_part(whole, gstin):
	return [i for i in whole if i.get("gstin") == gstin]


def issues(gstin=None) -> list[dict]:
	"""issues.items(gstin): every area's issues (the company's in their own order)."""
	from accounts_intelligence.gst import issues as registry

	if not gstin:
		if not enabled():
			return registry.items()
		return _whole("issues", (), registry.items, _issues_part)
	return issues_of([gstin])[gstin]


def issues_of(gstins) -> dict:
	"""{GSTIN: its issues}, the company's worked out once when more than one GSTIN is not kept."""
	from accounts_intelligence.gst import issues as registry

	return _parts("issues", (), gstins, registry.items, registry.items, _issues_part)


def _claims_part(whole, gstin):
	from frappe.utils import flt

	from accounts_intelligence.gst.bills import HEADS

	rows = [r for r in whole["rows"] if r["gstin"] == gstin]
	return {"rows": rows, "totals": {"count": len(rows), **{h: flt(sum(r[h] for r in rows), 2) for h in HEADS}}}


def claims(tab: str, gstin=None, from_period=None, to_period=None) -> dict:
	"""views.claims(...): one Claims tab's rows and totals."""
	return claims_of(tab, [gstin] if gstin else None, from_period, to_period)[gstin or COMPANY]


def claims_of(tab: str, gstins, from_period=None, to_period=None) -> dict:
	"""{GSTIN: views.claims(tab, GSTIN, ...)} (gstins None: {COMPANY: the company's})."""
	from accounts_intelligence.gst import views

	args = (tab, from_period or "", to_period or "")
	work_out_all = lambda: views.claims(tab, None, from_period, to_period)  # noqa: E731
	if gstins is None:
		return {COMPANY: _whole("claims", args, work_out_all, _claims_part) if enabled() else work_out_all()}
	return _parts(
		"claims", args, gstins, work_out_all, lambda g: views.claims(tab, g, from_period, to_period), _claims_part
	)
