"""Portal data a period needs that has not arrived: the missing-data panel (spec section 8).

	D1  GSTR-2B not downloaded (a "no data" download counts), due after the 14th of the following month
	D2  a GSTR-3B or GSTR-1 not shown filed after its due date (a due date extended by notification counts) whose
	    filing status was not checked since that date (gst/filing.py): not known, never "not filed"; amber "not
	    verified" when a GSTR-3B was marked Filed by hand, without an acknowledgement number. Each D2 names its
	    return_type ("GSTR-3B" / "GSTR-1")
	D4  no IMS row received for the GSTIN in the last 24 hours
	D5  an open period's GSTR-2B is older than the last IMS upload (regenerate and download it again)
	D6  no valid portal session for the GSTIN: pulls stop
	D7  a queued download still waiting after 24 hours
	D8  a GSTIN of another PAN on a company address: not counted as the company's (company-wide list only)
	D9  a filed GSTR-1 whose figures India Compliance has not downloaded (or whose file is gone or unreadable):
	    the books cannot be compared with it
	D10 with "Download GSTR-2A" on, a complete period whose GSTR-2A is not downloaded; with it off, one amber item
	    per GSTIN (on its open period): the checks that need GSTR-2A are not known (gst/other/gstr2a.py)
	D11 a GSTR-3B filed late whose late fee cap depends on the aggregate turnover band, with no band set (settings,
	    or India Compliance's Turnover Records)
	D12 the electronic credit ledger's opening of a GSTIN not entered (setup, listed on the open period): no closing
	    balance can be rebuilt, and the ledger is not compared with the books, until it is
	D13 TDS / TCS credits on the portal (GSTR-2A) of a kind with no receivable account set in the settings (setup,
	    listed on the open period): the books cannot be compared with them (gst/other/tdstcs.py; retired 2026-12-12,
	    back 2026-12-13)
D3 (filed GSTR-3B figures not downloaded, or a table of them that cannot be read, after its due date) comes with
the filed-period record. Any D item on a period means
that period cannot show as fine.
"""

import datetime

import frappe
from frappe.utils import add_days, add_months, get_datetime, getdate, now_datetime

from accounts_intelligence import gst
from accounts_intelligence.gst import due, filing, periods

STATUS = "Accounts Intelligence GSTIN Status"
PERIOD = "Accounts Intelligence GST Period"
# What each code is about, in a line (next actions sum items of several periods up with it).
LABELS = {
	"D1": "GSTR-2B not downloaded",
	"D2": "Filing status not known",
	"D3": "Filed GSTR-3B figures not downloaded",
	"D4": "No IMS row received in the last 24 hours",
	"D5": "GSTR-2B downloaded before the last IMS upload",
	"D6": "No valid GST portal session",
	"D7": "GSTR-2B download queued for over 24 hours",
	"D8": "GSTIN of another PAN on a company address",
	"D9": "Filed GSTR-1 figures not downloaded",
	"D10": "GSTR-2A not downloaded",
	"D11": "Aggregate turnover band not set",
	"D12": "Credit ledger opening not entered",
	"D13": "TDS / TCS receivable account not set",
}


def items(gstin: str | None = None, today=None) -> list[dict]:
	"""Every missing-data item for the site's company (or one of its GSTINs)."""
	if not gst.enabled():
		return []
	company = gst.site_company()
	gstins = gst.return_gstins(gstin)  # R7: an ISD registration has no GSTR-2B, IMS, GSTR-1 or GSTR-3B to fetch
	setup = [] if gstin else _foreign_items(company)
	if not gstins:
		return setup
	today = getdate(today) if today else getdate()
	now = now_datetime()
	start = gst.start_period()
	months = []
	period = start
	while periods.key(period) < periods.key(periods.period_of(today)):
		months.append(period)
		period = periods.shift(period, 1)

	logs = frappe.get_all(
		"GSTR Import Log",
		filters={"gstin": ["in", gstins], "return_type": "GSTR2b"},
		fields=["gstin", "return_period", "last_updated_on", "modified", "request_id", "request_time"],
	)
	downloaded = {(log.gstin, log.return_period) for log in logs}
	returns = {
		(r.gstin, r.return_period): r
		for r in frappe.get_all(
			"GST Return Log",
			filters={"gstin": ["in", gstins], "return_type": "GSTR3B"},
			fields=["gstin", "return_period", "filing_status", "acknowledgement_number", "filing_date"],
		)
	}
	status = {
		s.name: s
		for s in frappe.get_all(
			STATUS,
			filters={"name": ["in", gstins]},
			fields=["name", "last_ims_received", "last_ims_upload", "ledger_opening"],
		)
	}
	credentials = {}
	for c in frappe.get_all(
		"GST Credential",
		filters={"gstin": ["in", gstins], "service": "Returns", "parenttype": "GST Settings"},
		fields=["gstin", "auth_token", "session_expiry"],
	):
		credentials.setdefault(c.gstin, c)

	every_gstr1 = frappe.get_all(
		"GST Return Log",
		filters={"gstin": ["in", gstins], "return_type": "GSTR1"},
		fields=["name", "gstin", "return_period", "filing_status", "filing_preference", "filed", "modified"],
		order_by="return_period",
	)
	gstr1_logs = [log for log in every_gstr1 if log.filing_status == "Filed"]
	gstr1_status = {(log.gstin, log.return_period): log for log in every_gstr1}
	if gstr1_logs:
		from accounts_intelligence.gst.sales import gstr1

		gstr1.has_filed_data(gstr1_logs, gstins)

	# the filed-period records in one query; their filed figures only for the periods a table is read from
	records = {
		(r.gstin, r.period): r
		for r in frappe.get_all(PERIOD, filters={"gstin": ["in", gstins]}, fields=["gstin", "period", "status", "source"])
	}
	out, read = setup, []
	with periods.cached():
		for g in gstins:
			first = periods.key(gst.first_period(g))  # R14: nothing is owed before the GSTIN's registration
			for p in months:
				if periods.key(p) < first:
					continue
				_due_items(out, g, p, today, downloaded, returns, records, read)
				_gstr1_status(out, g, p, today, gstr1_status.get((g, p)))
			_gstin_items(out, g, now, today, status.get(g), credentials.get(g))
		_read_tables(out, read)
		for log in logs:
			_log_items(out, log, now, start, status.get(log.gstin))
		for log in sorted(gstr1_logs, key=lambda log: (log.gstin, periods.key(log.return_period))):
			_gstr1_items(out, log, start)
		from accounts_intelligence.gst.other import gstr2a, tdstcs

		out += gstr2a.items(gstins, today)
		out += tdstcs.setup_items(gstins, today)
	return out


def _gstr1_items(out, log, start):
	"""D9: GSTR-1 filed (a return period: a quarter end for a quarterly filer) without its figures downloaded, or
	with a file that is gone or unreadable (gstr1.has_filed_data)."""
	period = log.return_period
	if not periods.is_valid(period) or periods.key(period) < periods.key(start) or log.has_data:
		return
	if periods.return_period(log.gstin, period) != period:
		return
	out.append(
		_item(
			"D9", log.gstin, period,
			f"Filed GSTR-1 {period} figures of {log.gstin} are not downloaded: the books cannot be compared with it.",
			'Turn on "Download GSTR-1 filed data" in Accounts Intelligence Settings (a System Manager or Accounts '
			"Intelligence Manager; India Compliance's GSTR-1 API must be on), then Pull now on Portal data.",
		)
	)  # fmt: skip


def _item(code, gstin, period, message, action, severity="red"):
	return {
		"code": code,
		"area": "data",
		"severity": severity,
		"gstin": gstin,
		"period": period,
		"message": message,
		"action": action,
	}


def _foreign_items(company) -> list[dict]:
	"""D8: GSTINs on the company's addresses that belong to another PAN (gst.foreign_gstins)."""
	pan = gst.company_pan(company)
	return [
		_item(
			"D8", None, None,
			f"Address(es) {', '.join(row['addresses'])} of the company carry a GSTIN of another PAN, not the "
			f"company's PAN {pan}: it is left out of GST control and shown nowhere.",
			"Remove the GSTIN from the address, or unlink the address from the company.",
		)
		for row in gst.foreign_gstins(company)
	]  # fmt: skip


def _following(period, day) -> datetime.date:
	"""The given day of the month after period."""
	first = add_months(periods.to_date(period), 1)
	return getdate(first.replace(day=day))


def _due_items(out, gstin, period, today, downloaded, returns, records, read):
	if today > _following(period, 14) and (gstin, period) not in downloaded:
		out.append(
			_item("D1", gstin, period, f"GSTR-2B {period} of {gstin} is not downloaded.",
				  "Pull now on Portal data: it downloads GSTR-2B.")  # fmt: skip
		)
	quarterly = periods.is_quarterly(gstin, period)
	if quarterly and periods.return_period(gstin, period) != period:
		return
	if today <= due.gstr3b(gstin, period):
		return
	log = returns.get((gstin, period))
	if log and log.filing_status == "Filed":
		record = records.get((gstin, period))
		if not record or record.status == "Awaiting filed data":
			out.append(
				_item(
					"D3", gstin, period, f"Filed GSTR-3B {period} figures of {gstin} are not downloaded: the period "
					"cannot be tied out.", "Pull the filed return, or enter its Table 4 by hand.",
				)
			)  # fmt: skip
		elif record.status == "Unreadable":
			out.append(
				_item(
					"D3", gstin, period, f"Filed GSTR-3B {period} of {gstin} could not be read (its format is not the "
					"expected GSTR-3B JSON).", "Check the stored filed return, or enter its Table 4 by hand.",
				)
			)  # fmt: skip
		else:
			read.append((gstin, period, log))  # its tables are read once every record's filed figures are in
	if not log or log.filing_status != "Filed":
		due_on = due.gstr3b(gstin, period)
		if not filing.checked_since(gstin, "GSTR-3B", period, due_on):
			out.append(_not_known("GSTR-3B", gstin, period, due_on))
	elif not log.acknowledgement_number:
		out.append(
			{
				**_item(
					"D2", gstin, period,
					f"GSTR-3B {period} of {gstin} is marked Filed by hand: not verified (no acknowledgement number).",
					f"Fetch the filing status on Portal data. {PULLS_OFF}", severity="amber",
				),
				"return_type": "GSTR-3B",
			}
		)  # fmt: skip


PULLS_OFF = (
	"With Pull from GST Portal off, a System Manager or Accounts Intelligence Manager turns it on in Accounts "
	"Intelligence Settings."
)


def _not_known(return_type, gstin, period, due_on) -> dict:
	"""D2: the return is not shown filed after its due date and its filing status was not checked since."""
	why = filing.status_text(gstin, return_type, period, due_on)
	return {
		**_item(
			"D2", gstin, period,
			f"{return_type} {period} of {gstin} is past its due date and its filing status is not known: "
			f"{why[0].lower()}{why[1:]}.",
			f"Fetch the filing status on Portal data (Pull now). {PULLS_OFF}",
		),
		"return_type": return_type,
	}  # fmt: skip


def _gstr1_status(out, gstin, period, today, log):
	"""D2 of a GSTR-1 return period (a quarterly filer's quarter end) past its due date, not shown filed and not checked
	since."""
	from accounts_intelligence.gst.sales import gstr1

	if periods.return_period(gstin, period) != period or (log and log.filing_status == "Filed"):
		return
	due_on = gstr1.due_date(gstin, period, log.filing_preference if log else None)
	if today > due_on and not filing.checked_since(gstin, "GSTR-1", period, due_on):
		out.append(_not_known("GSTR-1", gstin, period, due_on))


def _read_tables(out, read):
	"""_filed_tables of the filed periods whose Table 4 was read, their filed figures and hand-typed tables in one
	query each."""
	if not read:
		return
	from accounts_intelligence.gst.liability import gstr3b

	keys = {(g, p) for g, p, _log in read}
	raws = {
		(r.gstin, r.period): r.filed_json
		for r in frappe.get_all(
			PERIOD, filters={"name": ["in", [f"{g}-{p}" for g, p in keys]]}, fields=["gstin", "period", "filed_json"]
		)
	}
	hands = {
		(r.gstin, r.period): r.hand_tables
		for r in frappe.get_all(
			gstr3b.DOCTYPE,
			filters={"name": ["in", [gstr3b.name_of(g, p) for g, p in keys]]},
			fields=["gstin", "period", "hand_tables"],
		)
	}
	for gstin, period, log in read:
		_filed_tables(out, gstin, period, log, raws.get((gstin, period)), gstr3b._json(hands.get((gstin, period))))


def _filed_tables(out, gstin, period, log, raw, hand):
	"""D3 for the tables of a filed GSTR-3B (Table 4 read) that cannot be had: the portal's data has them in a form
	that cannot be read (or a Table 4 typed by hand has nothing else), and they were not typed by hand. D11 when its
	late fee cannot be worked out only for want of the turnover band."""
	from accounts_intelligence.gst import due
	from accounts_intelligence.gst.liability import gstr3b, interest

	if log.filing_date:
		days = (getdate(log.filing_date) - due.gstr3b(gstin, period)).days
		if interest.needs_band(gstin, period, gstr3b.filed_tables(raw, hand), days):
			out.append(
				_item(
					"D11", gstin, period,
					f"GSTR-3B {period} of {gstin} was filed {days} days late: its late fee cap depends on the "
					"aggregate turnover band, which is not set.",
					"Set the aggregate turnover band in Accounts Intelligence Settings (or add the "
					"Turnover Records of the preceding year for every GSTIN's state).",
				)
			)  # fmt: skip
	tables = gstr3b.unreadable_tables(raw, hand)
	if not tables:
		return
	names = ", ".join(tables)
	out.append(
		_item(
			"D3", gstin, period,
			f"Filed GSTR-3B {period} of {gstin}: table{'s' if len(tables) > 1 else ''} {names} could not be read "
			"from the filed figures, so cannot be compared with the books.",
			"Pull the filed return again" + (", or type 5.1 / 6.1 by hand on the GSTR-3B page."
											 if set(tables) & {"5.1", "6.1"} else "."),
		)
	)  # fmt: skip


def _gstin_items(out, gstin, now, today, status, credential):
	from accounts_intelligence.gst.liability import ledger

	latest = periods.period_of(today)
	if ledger.parse_opening(status.ledger_opening if status else None) is None:
		out.append(
			_item(
				"D12", gstin, latest,
				f"The electronic credit ledger's opening of {gstin} is not entered: its balances cannot be rebuilt "
				"from the filed returns, nor compared with the books.",
				"Enter the ledger's balance before the GST start period on the Credit ledger page.",
			)
		)  # fmt: skip
	received = status and status.last_ims_received
	if not received or get_datetime(received) < add_days(now, -1):
		out.append(
			_item(
				"D4", gstin, latest,
				f"No IMS row received for {gstin} in the last 24 hours"
				+ (f" (last {received})." if received else "."),
				"Download IMS on IMS & matching, or Pull now on Portal data.",
			)
		)  # fmt: skip
	if not credential:
		out.append(
			_item(
				"D6", gstin, latest, f"No GST portal login is saved for {gstin}.",
				"Save the GSTIN's portal username (GST Settings, Credentials, service Returns), then log in with the OTP "
				"on Portal data."
			)
		)
	elif (
		not credential.auth_token
		or not credential.session_expiry
		or get_datetime(credential.session_expiry) <= now
	):
		out.append(
			_item(
				"D6", gstin, latest, f"The GST portal session of {gstin} has expired: pulls are stopped.",
				"Log in again with the OTP on Portal data.",
			)
		)  # fmt: skip


def _log_items(out, log, now, start, status):
	period = log.return_period
	if not periods.is_valid(period) or periods.key(period) < periods.key(start):
		return
	if log.request_id and log.request_time and get_datetime(log.request_time) < add_days(now, -1):
		out.append(
			_item(
				"D7", log.gstin, period, f"GSTR-2B {period} of {log.gstin} was queued on {log.request_time} and has not arrived.",
				"Download it again: Pull now on Portal data.",
			)
		)  # fmt: skip
	upload = status and status.last_ims_upload
	downloaded_on = log.last_updated_on or log.modified
	if (
		upload
		and downloaded_on
		and get_datetime(downloaded_on) < get_datetime(upload)
		and not periods.is_filed(log.gstin, periods.return_period(log.gstin, period))
	):
		out.append(
			_item(
				"D5", log.gstin, period,
				f"GSTR-2B {period} of {log.gstin} was downloaded before the last IMS upload ({upload}).",
				"Regenerate GSTR-2B on Portal data: it is downloaded when ready.",
			)
		)  # fmt: skip
