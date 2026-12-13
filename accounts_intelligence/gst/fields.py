"""The claim register's fields on each bill doctype India Compliance claims ITC on.

They sit right after India Compliance's ITC Claim Period. Status, claimed period and source are written only
by the register (register.py); the defer reason and note are the accountant's. None of them is copied to a
new or amended bill. Added on install and every migrate while India Compliance is installed; removed when it
is not, and on uninstall.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from accounts_intelligence import gst

# Where the register fields start on each form (the field right after ITC Claim Period, or that field).
ANCHOR = {
	"Purchase Invoice": "isd_credit_distributed_percent",
	"Bill of Entry": "itc_claim_period",
	"ISD Recipient Invoice": "itc_claim_period",
}


def _fields(anchor: str) -> list[dict]:
	common = {"no_copy": 1, "allow_on_submit": 1, "print_hide": 1}
	return [
		{
			**common,
			"fieldname": "ai_itc_status",
			"label": "ITC Status",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(gst.STATUSES),
			"insert_after": anchor,
			"read_only": 1,
			"in_standard_filter": 1,
			"search_index": 1,
			"description": "Accounts Intelligence claim register. Change it by claiming or unclaiming, or by "
			"setting ITC Claim Period.",
		},
		{
			**common,
			"fieldname": "ai_itc_claimed_in",
			"label": "ITC Claimed In",
			"fieldtype": "Data",
			"insert_after": "ai_itc_status",
			"read_only": 1,
			"search_index": 1,
			"description": "GSTR-3B period (MMYYYY) the ITC is claimed in.",
		},
		{
			**common,
			"fieldname": "ai_itc_claim_source",
			"label": "ITC Claim Source",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(gst.SOURCES),
			"insert_after": "ai_itc_claimed_in",
			"read_only": 1,
		},
		{
			**common,
			"fieldname": "ai_itc_defer_reason",
			"label": "ITC Defer Reason",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(gst.DEFER_REASONS),
			"insert_after": "ai_itc_claim_source",
			"depends_on": "eval:doc.ai_itc_status=='Unclaimed'",
		},
		{
			**common,
			"fieldname": "ai_itc_defer_note",
			"label": "ITC Defer Note",
			"fieldtype": "Small Text",
			"insert_after": "ai_itc_defer_reason",
			"depends_on": "eval:doc.ai_itc_defer_reason",
		},
	]


FIELDS = {doctype: _fields(anchor) for doctype, anchor in ANCHOR.items()}
# Rules 42 / 43 (gst/reversal/rule42.py): the accountant marks a bill whose credit is used for both taxable and exempt
# supplies. It may change after submit and is copied to a new bill like any other field.
FIELDS["Purchase Invoice"].append(
	{
		"fieldname": "ai_itc_common",
		"label": "Common credit (Rules 42/43)",
		"fieldtype": "Check",
		"insert_after": "ai_itc_defer_note",
		"allow_on_submit": 1,
		"no_copy": 0,
		"print_hide": 1,
		"description": "ITC used for both taxable and exempt supplies: its exempt share is reversed under Rule 42 "
		"(capital goods: Rule 43, over 60 months).",
	}
)
# Round 6: with the setting "Common Credit (Rules 42/43)" at "Non-stock items" (the default) a claimed bill's non-stock
# items are common credit unless the accountant ticks this: credit used only for taxable supplies.
FIELDS["Purchase Invoice"].append(
	{
		"fieldname": "ai_itc_not_common",
		"label": "Not common credit (Rules 42/43)",
		"fieldtype": "Check",
		"insert_after": "ai_itc_common",
		"allow_on_submit": 1,
		"no_copy": 0,
		"print_hide": 1,
		"depends_on": "eval:!doc.ai_itc_common",
		"description": "Used only for taxable supplies: its non-stock items are left out of the common credit that Rule "
		"42 reverses in part (Accounts Intelligence Settings, Common Credit: Non-stock items).",
	}
)


def setup():
	"""Add the fields where India Compliance is installed, remove them where it is not. Safe to repeat."""
	if gst.ic_installed():
		create_custom_fields(FIELDS, update=True)
	else:
		remove()


def remove():
	for doctype, fields in FIELDS.items():
		for field in fields:
			frappe.db.delete("Custom Field", {"dt": doctype, "fieldname": field["fieldname"]})
		frappe.clear_cache(doctype=doctype)
