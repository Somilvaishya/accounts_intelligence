from frappe.model.document import Document


class AccountsIntelligenceGSTReturn(Document):
	"""One GSTIN's return for a period (GSTR-1 now; GSTR-3B liability later): the books and filed figures as
	India Compliance computes them, the difference per head, the differing documents, and when it was last
	worked out (gst/sales/gstr1.py)."""

	pass
