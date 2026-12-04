"""Tests for money that belongs in a loan account: FIFO of payments against invoices in each company's books."""

from accounts_intelligence import loans, reconcile
from accounts_intelligence.sync import server as sync_server
from accounts_intelligence.tests.test_auth import FrappeTestCase
from accounts_intelligence.tests.test_reconcile import A, B, _add, _balance, two_companies


def _event(kind, name, day, amount):
	return {"kind": kind, "doctype": "", "name": name, "date": f"2026-04-{day:02d}", "amount": amount}


def _row(doctype, name, day, amount, **values):
	return {
		"source_doctype": doctype,
		"source_name": name,
		"posting_date": f"2026-04-{day:02d}",
		"amount": amount,
		**values,
	}


def _position(rows, balance=None, accounts=0.0):
	"""A position from rows whose balance is what they add up to, unless given."""
	if balance is None:
		balance = sum(e["amount"] for e in loans.events(rows))
	return loans.position(rows, balance, accounts)


class TestKnockOff(FrappeTestCase):
	def test_oldest_first_and_what_is_left_stays_open(self):
		left = loans.knock_off(
			[
				_event("invoice", "PI-1", 1, -100),
				_event("invoice", "PI-2", 2, -50),
				_event("money", "PAY-1", 3, 120),
			]
		)
		self.assertEqual([(e["name"], e["open"]) for e in left], [("PI-2", -30)], "PI-1 paid in full first")

	def test_a_later_invoice_settles_money_paid_before_it(self):
		left = loans.knock_off([_event("money", "PAY-1", 1, 100), _event("invoice", "PI-1", 5, -60)])
		self.assertEqual([(e["name"], e["open"]) for e in left], [("PAY-1", 40)])


class TestPosition(FrappeTestCase):
	def test_paid_beyond_the_invoices_is_a_loan_given(self):
		p = _position(
			[
				_row("Purchase Invoice", "PI-1", 1, 300),
				_row("Payment Entry", "PAY-1", 2, 200, payment_type="Pay"),
				_row("Payment Entry", "PAY-2", 3, 500, payment_type="Pay"),
			]
		)
		self.assertEqual((p["given"], p["taken"], p["to_move"], p["count"]), (400, 0, 400, 1))
		self.assertEqual((p["documents"][0]["name"], p["documents"][0]["open"]), ("PAY-2", 400))

	def test_received_beyond_the_invoices_is_a_loan_taken(self):
		p = _position(
			[
				_row("Sales Invoice", "SI-1", 1, 100),
				_row("Payment Entry", "REC-1", 2, 250, payment_type="Receive"),
			]
		)
		self.assertEqual((p["given"], p["taken"], p["to_move"]), (0, -150, 150))

	def test_money_with_invoices_on_the_same_day_is_trade(self):
		p = _position(
			[
				_row("Payment Entry", "PAY-1", 4, 1000, payment_type="Pay"),
				_row("Purchase Invoice", "PI-1", 4, 1000),
				_row("Sales Invoice", "SI-1", 6, 50),
				_row("Sales Invoice", "SI-R", 7, -50, is_return=1),
			]
		)
		self.assertEqual((p["to_move"], p["documents"]), (0, []))

	def test_a_booking_journal_settles_but_is_never_a_loan(self):
		p = _position(
			[
				_row("Purchase Invoice", "PI-1", 1, 1000),
				# TDS on the bill, booked by a journal: it debits the supplier, no bank involved.
				_row("Journal Entry", "JV-TDS", 2, 20, bank_or_cash="No"),
				_row("Payment Entry", "PAY-1", 3, 980, payment_type="Pay"),
				# Rent booked by a journal with no invoice: open, but not money.
				_row("Journal Entry", "JV-RENT", 4, -75, bank_or_cash="No"),
			]
		)
		self.assertEqual(p["to_move"], 0)

	def test_a_journal_through_a_bank_is_money_and_one_from_an_older_site_is_marked(self):
		p = _position(
			[
				_row("Journal Entry", "JV-BANK", 1, 300, bank_or_cash="Yes"),
				_row("Journal Entry", "JV-OLD", 2, 200),
			]
		)
		self.assertEqual((p["to_move"], p["count"], p["unsure"]), (500, 2, 1))
		self.assertEqual([d["unsure"] for d in p["documents"]], [False, True])

	def test_a_set_off_between_customer_and_supplier_is_nothing(self):
		p = _position(
			[
				_row("Journal Entry", "JV-SET", 1, 400, bank_or_cash="No"),
				_row("Journal Entry", "JV-SET", 1, -400, bank_or_cash="No"),
			]
		)
		self.assertEqual((p["to_move"], loans.events([_row("Journal Entry", "JV-SET", 1, 0)])), (0, []))

	def test_a_move_to_the_loan_account_clears_it(self):
		p = _position(
			[
				_row("Payment Entry", "PAY-1", 1, 500, payment_type="Pay"),
				# Credit the supplier, debit the loan account: the loan account's side is not a trade row.
				_row("Journal Entry", "JV-MOVE", 9, -500, bank_or_cash="No"),
			],
			accounts=500,
		)
		self.assertEqual((p["to_move"], p["accounts"]), (0, 500))

	def test_the_balance_before_the_sync_start_comes_first(self):
		rows = [_row("Payment Entry", "PAY-1", 1, 700, payment_type="Pay")]
		p = _position(rows, balance=200)
		self.assertEqual((p["opening"], p["to_move"]), (-500, 200), "the payment first settles old bills")
		p = _position(rows, balance=1200)
		self.assertEqual((p["opening"], p["to_move"]), (500, 700), "an old receivable is never a loan")

	def test_paise_left_by_rounding_are_not_listed(self):
		p = _position(
			[
				_row("Purchase Invoice", "PI-1", 1, 1180.4),
				_row("Payment Entry", "PAY-1", 2, 1181, payment_type="Pay"),
			]
		)
		self.assertEqual((p["to_move"], p["documents"]), (0, []))


class TestLoansOnTheServer(FrappeTestCase):
	def setUp(self):
		two_companies()

	def test_each_company_is_read_in_its_own_books(self):
		_add(A, "Purchase Invoice", "PI-A1", "2026-04-02", 1000)
		_add(A, "Payment Entry", "PAY-A1", "2026-04-05", 1500, payment_type="Pay", party_type="Supplier")
		_add(A, "Payment Entry", "PAY-A2", "2026-04-06", 99, payment_type="Pay", is_cancelled=1)
		_add(B, "Sales Invoice", "SI-B1", "2026-04-02", 1000)
		_add(B, "Payment Entry", "REC-B1", "2026-04-05", 1500, payment_type="Receive")
		_balance(A, "Supplier", "2026-04-30", 500)
		_balance(B, "Customer", "2026-04-30", -500)
		_balance(A, "Account", "2026-04-30", 0)

		result = reconcile.pair(A, B)
		self.assertEqual(result["loans"]["a"]["to_move"], 500, "paid 500 beyond the bill: a loan to B")
		self.assertEqual(result["loans"]["a"]["given"], 500)
		self.assertEqual(result["loans"]["b"]["taken"], -500, "B received it: a loan from A")
		self.assertEqual(result["loans"]["a"]["opening"], 0, "the balance is what the documents add up to")

		row = reconcile.dashboard()["pairs"][0]
		self.assertEqual((row["loans"]["a"]["to_move"], row["loans"]["b"]["to_move"]), (500, 500))
		self.assertNotIn("documents", row["loans"]["a"], "the dashboard carries totals only")

	def test_the_server_keeps_only_known_bank_or_cash_values(self):
		row = {
			"entity": A,
			"counterparty": B,
			"source_doctype": "Journal Entry",
			"source_name": "JV-1",
			"posting_date": "2026-04-01",
			"party_type": "Customer",
			"party": "Group Party",
			"source_modified": "2026-04-01 10:00:00",
		}
		self.assertEqual(sync_server._transaction(row)["bank_or_cash"], "", "an older client sends nothing")
		self.assertEqual(sync_server._transaction({**row, "bank_or_cash": "Yes"})["bank_or_cash"], "Yes")
		with self.assertRaises(ValueError):
			sync_server._transaction({**row, "bank_or_cash": "<b>Yes</b>"})
