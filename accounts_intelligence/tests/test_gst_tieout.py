"""Tests for the filed-period tie-out: filed GSTR-3B Table 4 against the register, lock, R13, R14, D3."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, chain, missing, red, register, tieout
from accounts_intelligence.tests.gst_helpers import COMPANY_GSTIN, GSTTestCase, this_period

PERIOD_DOC = "Accounts Intelligence GST Period"
ZERO = (0, 0, 0, 0)


def _heads(values):
	return dict(zip(("iamt", "camt", "samt", "csamt"), values, strict=True))


def retsum(oth=ZERO, isrc=ZERO, rul=ZERO, oth_rev=ZERO, net=True, full=False):
	"""A GSTR-3B summary in GSTN's JSON shape (what RETSUM returns and India Compliance's report writes): Table 4,
	and with full every other table too, each zero (a return whose other tables can all be read)."""
	avl = [{"ty": ty, **_heads(ZERO)} for ty in ("IMPG", "IMPS", "ISD")]
	avl += [{"ty": "ISRC", **_heads(isrc)}, {"ty": "OTH", **_heads(oth)}]
	rev = [{"ty": "RUL", **_heads(rul)}, {"ty": "OTH", **_heads(oth_rev)}]
	itc = {
		"itc_avl": avl,
		"itc_rev": rev,
		"itc_inelg": [{"ty": "RUL", **_heads(ZERO)}, {"ty": "OTH", **_heads(ZERO)}],
	}
	if net:
		itc["itc_net"] = _heads([oth[i] + isrc[i] - rul[i] - oth_rev[i] for i in range(4)])
	data = {"gstin": COMPANY_GSTIN, "ret_period": this_period(), "itc_elg": itc}
	if full:
		zero = {"txval": 0, **_heads(ZERO)}
		data.update(
			sup_details=dict.fromkeys(("osup_det", "osup_zero", "osup_nil_exmp", "isup_rev", "osup_nongst"), zero),
			eco_dtls={"eco_sup": zero, "eco_reg_sup": {"txval": 0}},
			inter_sup={"unreg_details": [], "comp_details": [], "uin_details": []},
			inward_sup={"isup_details": [{"ty": "GST", "inter": 0, "intra": 0}, {"ty": "NONGST", "inter": 0, "intra": 0}]},
			intr_ltfee={"intr_details": _heads(ZERO), "ltfee_details": _heads(ZERO)},
			tx_pmt={"tx_py": [{"trans_typ": 30002, **_heads(ZERO)}, {"trans_typ": 30003, **_heads(ZERO)}],
					"pdcash": [{"trans_typ": 30002, "ipd": 0, "cpd": 0, "spd": 0, "cspd": 0}], "pditc": {"i_pdi": 0}},
		)  # fmt: skip
	return data


class TestTieout(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		# every test starts with nothing claimed, no ITC journal entries and no filed records
		frappe.db.sql(
			"""update `tabPurchase Invoice` set ai_itc_status='Unclaimed', ai_itc_claimed_in=null,
			itc_claim_period='Deferred' where ai_itc_status='Claimed'"""
		)
		frappe.db.sql(
			"""update `tabJournal Entry` set docstatus=2
			where voucher_type in ('Reversal Of ITC', 'Reclaim of ITC Reversal') and docstatus=1"""
		)
		frappe.db.delete(PERIOD_DOC)
		frappe.db.delete("GST Return Log", {"gstin": COMPANY_GSTIN, "return_type": "GSTR3B"})

	def claim(self, **pi):
		bill = self.make_pi(**pi)
		if not pi.get("is_reverse_charge"):
			self.make_inward(
				bill, return_period_2b=this_period(), ims_action="Accepted", previous_ims_action="Accepted",
				is_downloaded_from_2b=1, is_downloaded_from_ims=1,
			)  # fmt: skip
		self.assertEqual(
			register.claim("Purchase Invoice", [bill.name], this_period())["claimed"], [bill.name]
		)
		return bill

	def file(self):
		frappe.get_doc(
			{"doctype": "GST Return Log", "gstin": COMPANY_GSTIN, "return_type": "GSTR3B",
			 "return_period": this_period(), "filing_status": "Filed", "acknowledgement_number": "AA1"}
		).insert(ignore_permissions=True)  # fmt: skip

	def reversal(self, amount, reason="As per rules 42 & 43 of CGST Rules"):
		from india_compliance.gst_india.utils.tests import create_itc_reversal_journal_entry

		return create_itc_reversal_journal_entry(
			posting_date=frappe.utils.getdate(),
			ineligibility_reason=reason,
			tax_amount=amount,
			company_gstin=COMPANY_GSTIN,
		)

	def reclaim(self, amount):
		from india_compliance.gst_india.utils.tests import create_itc_reclaim_journal_entry

		return create_itc_reclaim_journal_entry(
			posting_date=frappe.utils.getdate(), tax_amount=amount, company_gstin=COMPANY_GSTIN
		)

	def record(self):
		return frappe.get_doc(PERIOD_DOC, f"{COMPANY_GSTIN}-{this_period()}")

	# parser --------------------------------------------------------------------------------------
	def test_parse_bare_and_wrapped(self):
		bare = tieout.parse_filed(retsum(oth=(0, 9, 9, 0)))
		self.assertEqual(bare["4A"]["OTH"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(bare["4C"], {"igst": 0, "cgst": 9, "sgst": 9, "cess": 0})
		self.assertEqual(tieout.parse_filed({"data": retsum(oth=(0, 9, 9, 0))}), bare)
		self.assertEqual(tieout.parse_filed({"result": {"data": retsum(oth=(0, 9, 9, 0))}}), bare)

	def test_parse_unreadable(self):
		self.assertIsNone(tieout.parse_filed({"error": "not found"}))
		self.assertIsNone(tieout.parse_filed("garbage"))
		self.assertIsNone(tieout.parse_filed({"itc_elg": {"itc_avl": "x"}}))

	def test_4c_worked_out_when_itc_net_missing(self):
		parsed = tieout.parse_filed(retsum(oth=(0, 9, 9, 0), rul=(0, 2, 2, 0), net=False))
		self.assertEqual(parsed["4C"], {"igst": 0, "cgst": 7, "sgst": 7, "cess": 0})

	# books ---------------------------------------------------------------------------------------
	def test_books_rows_and_journal_entries(self):
		self.claim()
		self.claim(supplier="_Test Unregistered Supplier", is_reverse_charge=1, is_in_state_rcm=1)
		self.reversal(2)
		self.reversal(1, reason="Others")
		self.reclaim(1)
		books = tieout.books(COMPANY_GSTIN, this_period())
		self.assertEqual(books["4A"]["OTH"]["cgst"], 9)
		self.assertEqual(books["4A"]["ISRC"]["cgst"], 9)
		self.assertEqual(books["4B"]["RUL"]["cgst"], 2)
		self.assertEqual(books["4B"]["OTH"]["sgst"], 1)
		self.assertEqual(books["reclaim"]["cgst"], 1)
		self.assertEqual(books["4C"], {"igst": 0, "cgst": 16, "sgst": 16, "cess": 0})

	# tie-out -------------------------------------------------------------------------------------
	def test_tie_locks_period_and_refuses_changes(self):
		bill = self.claim()
		other = self.make_pi()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), {"data": retsum(oth=(0, 9, 9, 0))})
		record = self.record()
		self.assertEqual((record.status, record.locked, record.source), ("Tied", 1, "Portal"))
		self.assertTrue(chain.is_locked(COMPANY_GSTIN, this_period()))
		self.assertIn("locked", register.unclaim("Purchase Invoice", [bill.name])["refused"][bill.name])
		self.assertIn(
			"locked", register.claim("Purchase Invoice", [other.name], this_period())["refused"][other.name]
		)

	def test_gap_is_r13(self):
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 7, 0)))
		self.assertEqual((self.record().status, self.record().locked), ("Gap", 0))
		item = next(i for i in red.items() if i["code"] == "R13")
		self.assertEqual(item["section"], "earlier")
		self.assertEqual(item["amounts"]["sgst"], -2)
		self.assertFalse(chain.is_locked(COMPANY_GSTIN, this_period()))

	def test_both_lawful_filing_practices_tie(self):
		self.claim()
		self.file()
		# practice 1: 4A(5) edited to the books figure
		self.assertEqual(
			tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0))).status, "Tied"
		)
		self.assertEqual(
			tieout.reopen(COMPANY_GSTIN, this_period()).status, "Reopened"
		)  # unlocked, not re-tied
		self.assertFalse(chain.is_locked(COMPANY_GSTIN, this_period()))
		# practice 2: 4A(5) left at the full GSTR-2B, the deferred part reversed in 4B(2); round 3, R8: a reopened
		# period locks again only when the accountant locks it
		record = tieout.store_filed(
			COMPANY_GSTIN, this_period(), retsum(oth=(0, 19, 19, 0), oth_rev=(0, 10, 10, 0))
		)
		self.assertEqual(record.status, "Reopened")
		self.assertEqual(api.lock_period(COMPANY_GSTIN, this_period()), "Tied")

	def test_r14_drift_after_lock(self):
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		with self.assertRaisesRegex(frappe.ValidationError, "is locked"):
			self.reversal(2)  # a GST journal entry dated in a locked period is refused (M8 block) ...
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 0)
		self.reversal(2)  # ... so drift comes from entries booked while control was off
		frappe.db.set_single_value(gst.SETTINGS, "gst_enabled", 1)
		tieout.check(COMPANY_GSTIN, this_period())
		item = next(i for i in red.items() if i["code"] == "R14")
		self.assertEqual(item["amounts"]["cgst"], -2)
		self.assertEqual(self.record().status, "Tied")

	def test_explain_locks_and_reopen_unlocks(self):
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 7, 0)))
		api.explain_period(
			COMPANY_GSTIN, this_period(), "SGST short-claimed by 2 in the return; carried to next month"
		)
		record = self.record()
		self.assertEqual((record.status, record.locked), ("Explained", 1))
		self.assertTrue(next(i for i in red.items() if i["code"] == "R13")["explained"])
		api.reopen_period(COMPANY_GSTIN, this_period())
		self.assertEqual((self.record().status, self.record().locked), ("Reopened", 0))  # round 3, R8
		self.assertTrue([i for i in red.items() if i["code"] == "R13"])  # its gap is still listed

	def test_d3_awaiting_and_unreadable(self):
		self.file()
		d3 = [i for i in missing.items(gstin=COMPANY_GSTIN, today="2027-01-25") if i["code"] == "D3"]
		self.assertEqual([i["period"] for i in d3], [this_period()])
		tieout.store_filed(COMPANY_GSTIN, this_period(), {"error": "something else"})
		self.assertEqual(self.record().status, "Unreadable")
		d3 = [i for i in missing.items(gstin=COMPANY_GSTIN, today="2027-01-25") if i["code"] == "D3"]
		self.assertIn("could not be read", d3[0]["message"])

	def test_manual_figures(self):
		self.claim()
		self.file()
		api.set_filed_figures(COMPANY_GSTIN, this_period(), {"4A": {"OTH": {"cgst": 9, "sgst": 9}}, "4B": {}})
		record = self.record()
		self.assertEqual((record.status, record.source), ("Tied", "Manual"))

	def test_claim_into_filed_period_rechecks(self):
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		self.assertEqual(self.record().status, "Gap")  # nothing claimed yet
		self.claim()
		self.assertEqual(self.record().status, "Tied")

	def test_unfiled_period_has_no_record(self):
		self.assertIsNone(tieout.check(COMPANY_GSTIN, this_period()))
		self.assertFalse(frappe.db.exists(PERIOD_DOC, f"{COMPANY_GSTIN}-{this_period()}"))

	def test_reopened_period_can_be_locked_again(self):
		"""Review M2-M5 #7."""
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		tieout.reopen(COMPANY_GSTIN, this_period())
		api.lock_period(COMPANY_GSTIN, this_period())
		self.assertEqual((self.record().status, self.record().locked), ("Tied", 1))

	def test_a_reopened_period_stays_open_until_the_accountant_locks_it(self):
		"""Round 3, R8: new filed figures (the pull fetches a reopened period again), a register change and the daily
		check never lock a period the accountant reopened; Lock again does. A gap meanwhile is R13."""
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		tieout.reopen(COMPANY_GSTIN, this_period())
		state = lambda: (self.record().status, self.record().locked)  # noqa: E731
		self.assertEqual(state(), ("Reopened", 0))
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		self.assertEqual(state(), ("Reopened", 0))
		tieout.check(COMPANY_GSTIN, this_period())  # a register change or the daily check
		self.assertEqual(state(), ("Reopened", 0))
		self.assertFalse(chain.is_locked(COMPANY_GSTIN, this_period()))
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 7, 0)))
		self.assertEqual(state(), ("Reopened", 0))
		[item] = [i for i in red.items() if i["code"] == "R13"]
		self.assertEqual(item["amounts"]["sgst"], -2)
		tieout.store_filed(COMPANY_GSTIN, this_period(), {"error": "something else"})
		self.assertEqual(state(), ("Reopened", 0))  # unreadable figures keep it reopened too
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		self.assertEqual(api.lock_period(COMPANY_GSTIN, this_period()), "Tied")
		self.assertEqual(state(), ("Tied", 1))

	def test_manual_figures_do_not_replace_portal_figures(self):
		self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 7, 0)))  # from the portal: a gap
		with self.assertRaisesRegex(frappe.ValidationError, "portal"):
			api.set_filed_figures(COMPANY_GSTIN, this_period(), {"4A": {"OTH": {"cgst": 9, "sgst": 9}}})

	def test_cancelled_claimed_bill_shows_as_drift(self):
		bill = self.claim()
		self.file()
		tieout.store_filed(COMPANY_GSTIN, this_period(), retsum(oth=(0, 9, 9, 0)))
		self.reload(bill).cancel()  # locked: the claim stays, the books lose it
		tieout.check(COMPANY_GSTIN, this_period())
		self.assertEqual(next(i for i in red.items() if i["code"] == "R14")["amounts"]["cgst"], -9)


class TestCheckAllSchedule(GSTTestCase):
	"""Round 2 review, item 11: the daily tie-out of every filed period runs in the long queue (it can take long on a
	company with many GSTINs and periods) and reads each GSTIN's filing data once."""

	def test_runs_in_daily_long(self):
		from accounts_intelligence import hooks

		job = "accounts_intelligence.gst.tieout.check_all"
		self.assertIn(job, hooks.scheduler_events["daily_long"])
		self.assertNotIn(job, hooks.scheduler_events.get("daily", []))

	def test_reads_filing_data_once(self):
		from unittest.mock import patch

		from accounts_intelligence import gst
		from accounts_intelligence.gst import periods, tieout

		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		seen = []
		with patch.object(periods, "filed_periods", return_value={"052026", "062026"}), patch.object(
			tieout, "check", side_effect=lambda g, p: seen.append(periods._cache() is not None)
		), patch("frappe.db.commit"):
			tieout.check_all()
		self.assertTrue(seen)
		self.assertTrue(all(seen))
