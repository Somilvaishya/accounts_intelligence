"""Retired 2026-12-13: GST TDS / TCS is back in GST control (owner: "for the sake of GST matching"), so this patch does
nothing. It stays listed in patches.txt: a site that has not run it yet never loses the settings' "GST TDS / TCS
Receivable Accounts" table; a site that ran it (2026-12-12) gets the child doctype "Accounts Intelligence GST TDS TCS
Account" and the settings field back from model sync, with no rows: the accounts are to be set again (D13 says so while
TDS / TCS credits are on the portal and no account is set).
"""


def execute():
	pass
