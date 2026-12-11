from frappe.model.document import Document


class AccountsIntelligenceGSTAnnual(Document):
	"""One GSTIN's financial year: the GSTR-9 and GSTR-9C figures worked out from the filed returns, the claim
	register, GSTR-2B and the books (tables), the lines typed by hand (manual, kept when the year is worked out
	again), what the year is missing, and when it was last worked out (gst/annual/)."""

	pass
