"""After an IMS upload, the portal's answer is followed and the GSTIN's IMS is downloaded by itself (owner 2026-12-19:
"whenever user uploads, after completion of upload message from gst portal, gst dashboard auto downloads IMS of that
GSTIN and refreshes").

- soon(gstin): called once the portal took an upload (ims_guard._uploaded: our Upload, India Compliance's IMS page and
  the autopilot alike). Queues run() after the commit, one job per GSTIN at a time.
- run(gstin): reads the portal's answer (ims.check_uploads) every EVERY seconds, for at most FOR_SECONDS. Once it is
  processed (with or without errors) it downloads the GSTIN's IMS and matches it to bills (ims.download). Still
  processing after FOR_SECONDS: the job ends and sweep() reads the answer once a minute.
- sweep(): every minute, for each GSTIN with an upload not answered yet (sent in the last SWEEP_HOURS hours, with a
  portal session), one more read of the answer (run(once=True)), and the download once it is processed.

What it is doing is kept per GSTIN (state(): step, message, at) for STATE_TTL seconds; every change of it moves the
pages' cache generation, which the pages check every 10 seconds (api.pulse), so an open page shows it and loads
the downloaded documents.
"""

import time

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import cache, ims, pull

EVERY = 10  # seconds between two reads of the portal's answer
FOR_SECONDS = 180  # how long the job right after an upload reads it; then the sweep, once a minute
SWEEP_HOURS = 2  # an upload older than this is left to the autopilot and to Download IMS
STATE_TTL = 6 * 3600
QUEUE = "long"
WAITING, SLOW, DOWNLOADING, DONE, ERROR = "waiting", "slow", "downloading", "done", "error"


def _key(gstin: str) -> str:
	return f"ai_gst_ims_follow|{gstin}"


def state(gstin: str) -> dict | None:
	"""What following the GSTIN's last upload is at: {"step", "message", "at"}, or None."""
	return frappe.cache.get_value(_key(gstin))


def _set(gstin: str, step: str, message: str):
	frappe.cache.set_value(
		_key(gstin), {"step": step, "message": message, "at": str(now_datetime())}, expires_in_sec=STATE_TTL
	)
	cache.bump([gstin])  # the pages' 10-second check sees it


def soon(gstin: str, once: bool = False):
	"""Follow the GSTIN's upload in a job, after the commit (it reads the request India Compliance just recorded)."""
	if not once:
		_set(gstin, WAITING, _("Sent to the GST portal: waiting for its answer (checked every {0} seconds).").format(EVERY))
	if frappe.flags.in_test and not frappe.flags.ai_gst_follow_in_test:
		return
	frappe.enqueue(
		"accounts_intelligence.gst.follow.run", queue=QUEUE, job_id=f"ai_gst_ims_follow|{gstin}", deduplicate=True,
		enqueue_after_commit=True, timeout=FOR_SECONDS + 900, gstin=gstin, once=once,
	)  # fmt: skip


def run(gstin: str, once: bool = False, sleep=time.sleep, clock=time.monotonic):
	"""Read the portal's answer to the GSTIN's uploads until it is processed, then download the GSTIN's IMS."""
	end = clock() + FOR_SECONDS
	codes = set()
	while True:
		try:
			result = ims.check_uploads(gstin)
			frappe.db.commit()  # nosemgrep: what the portal answered is kept whatever follows
		except Exception as e:
			frappe.db.rollback()
			_set(gstin, ERROR, _("Could not read the portal's answer: {0}").format(_text(e)))
			return
		codes.update(c["status"] for c in result["checked"] if c.get("status"))
		if not result["processing"]:
			break
		if once or clock() >= end:
			_set(gstin, SLOW, _("The portal is still processing the upload: its answer is read again every minute."))
			return
		sleep(EVERY)
	if codes == {"ER"}:
		_set(gstin, ERROR, _("The portal could not process the upload: nothing changed there. Upload again."))
		return
	_set(gstin, DOWNLOADING, _("Processed by the GST portal: downloading IMS…"))
	try:
		ims.download(gstin)
		frappe.db.commit()  # nosemgrep: a job; the download is kept
	except Exception as e:
		frappe.db.rollback()
		_set(gstin, ERROR, _("Processed by the portal, but IMS could not be downloaded: {0}").format(_text(e)))
		return
	message = _("Processed by the GST portal and IMS downloaded.")
	if "PE" in codes:
		message += " " + _("The portal refused some documents: each says why on IMS.")
	_set(gstin, DONE, message)


def sweep():
	"""Every minute: one read of the answer for each GSTIN with an upload sent in the last SWEEP_HOURS hours and not
	answered yet (a job right after the upload stopped reading, an upload whose job was lost)."""
	if not gst.enabled():
		return
	since = add_to_date(now_datetime(), hours=-SWEEP_HOURS)
	parents = frappe.get_all(
		"GSTR Action",
		filters={"parenttype": "GST Return Log", "parent": ["like", "IMS-ALL-%"], "status": ["is", "not set"],
				 "token": ["is", "set"], "creation_time": [">=", since]},
		pluck="parent", distinct=True,
	)  # fmt: skip
	own = set(gst.company_gstins(gst.site_company()))
	for gstin in sorted({p[len("IMS-ALL-") :] for p in parents} & own):
		if pull.session_valid(gstin):
			soon(gstin, once=True)


def _text(e: Exception) -> str:
	return frappe.utils.strip_html(str(e))[:300] or type(e).__name__
