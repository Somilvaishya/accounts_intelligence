from frappe.model.document import Document


class AccountsIntelligenceGSTReversal(Document):
	"""One ITC reversal the law requires (Rules 37, 37A, 42, 43), booked through Accounts Intelligence as a "Reversal Of
	ITC" journal entry, and its reclaim. Written only by gst/reversal/book.py; the journal entries' submit and cancel
	move its status (Draft, Reversed, Reclaim due, Reclaimed, Cancelled)."""

	pass
