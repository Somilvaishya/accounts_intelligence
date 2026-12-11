import frappe
from frappe import _
from frappe.model.document import Document


class AccountsIntelligenceGSTReversal(Document):
	"""One ITC reversal the law requires (Rules 37, 37A, 42, 43), booked through Accounts Intelligence as a "Reversal Of
	ITC" journal entry, and its reclaim. Written only by gst/reversal/book.py; the journal entries' submit and cancel
	move its status (Draft, Reversed, Reclaim due, Reclaimed, Cancelled). A bill has one standing row per rule."""

	def validate(self):
		from accounts_intelligence.gst.reversal import LIVE

		if not self.reference_name or self.status not in LIVE:
			return
		other = frappe.db.get_value(
			self.doctype,
			{"rule": self.rule, "reference_doctype": self.reference_doctype, "reference_name": self.reference_name,
			 "status": ["in", LIVE], "name": ["!=", self.name or ""]},
			["name", "journal_entry"],
			as_dict=True,
		)  # fmt: skip
		if other:
			frappe.throw(
				_(
					"{0} already has a {1} reversal standing ({2}, journal entry {3}): cancel it before booking another."
				).format(self.reference_name, self.rule, other.name, other.journal_entry)
			)
