from frappe.model.document import Document


class AccountsIntelligenceGSTCase(Document):
	"""A GST notice, order or application of one of the company's GSTINs (gst/cases.py): its dates, status, outcome,
	demand and what was paid against it."""

	def validate(self):
		from accounts_intelligence.gst import cases

		cases.validate(self)
