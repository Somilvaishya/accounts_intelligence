from frappe.model.document import Document


class AccountsIntelligenceGSTTDSTCSAccount(Document):
	"""A receivable account GST TDS (section 51) or TCS (section 52) credit is booked to, and the tax head it holds
	(empty: every head in one account, compared on the total only). gst/other/tdstcs.py reads them."""

	pass
