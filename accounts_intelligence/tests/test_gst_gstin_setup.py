"""GSTIN diagnostics (round 6, owner points 5 and 6): every GSTIN on the company's addresses, or of its PAN anywhere
India Compliance keeps one, with its location and category, whether GST control counts it, and why not — so a missing
(Delhi ISD) GSTIN shows why. A GSTIN of another PAN is never shown (owner, 2026-12-12): its address is."""

import frappe

from accounts_intelligence import gst
from accounts_intelligence.gst import api, gstins, views
from accounts_intelligence.tests.gst_helpers import COMPANY, COMPANY_GSTIN, SUPPLIER_GSTIN, GSTTestCase
from accounts_intelligence.tests.test_gst_api import _user

# India Compliance's fixtures (_Test Indian Registered Company): an ISD distribution address of the company's PAN, and
# a second company of the same PAN (_Test ISD Branch Company)
ISD_GSTIN = "24AAQCA8719H2ZB"
BRANCH_COMPANY = "_Test ISD Branch Company"
BRANCH_GSTIN = "29AAQCA8719H2Z1"
DELHI_ISD = "07AAQCA8719H2Z9"  # the company's PAN, made up (not on any fixture)


def _address(gstin, title="AI test Delhi ISD", links=None, disabled=0, category="Input Service Distributor",
			 company_address=1, city="New Delhi", state="Delhi"):  # fmt: skip
	doc = frappe.get_doc(
		{"doctype": "Address", "address_title": title, "address_type": "Billing", "address_line1": "1 Test Road",
		 "city": city, "state": state, "pincode": "110001", "country": "India", "gstin": gstin,
		 "gst_category": category, "is_your_company_address": company_address, "disabled": disabled,
		 "links": [{"link_doctype": d, "link_name": n} for d, n in (links if links is not None else [("Company", COMPANY)])]}
	)  # fmt: skip
	doc.flags.ignore_validate = True
	doc.flags.ignore_mandatory = True
	doc.insert(ignore_permissions=True)
	return doc.name


def _row(rows, gstin):
	found = [r for r in rows if r["gstin"] == gstin]
	return found[0] if len(found) == 1 else found


class TestGstinSetup(GSTTestCase):
	def setUp(self):
		frappe.db.set_single_value(gst.SETTINGS, {"gst_enabled": 1, "gst_start_period": "042026"})
		for name in frappe.get_all("Address", filters={"address_title": ["like", "AI test %"]}, pluck="name"):
			frappe.delete_doc("Address", name, force=True, ignore_permissions=True)
		# the class's rows roll back only at its end: each test starts from India Compliance's fixtures
		frappe.db.set_value("Company", COMPANY, {"pan": COMPANY_GSTIN[2:12], "gstin": COMPANY_GSTIN})
		frappe.db.delete("GST Credential", {"parenttype": "GST Settings", "gstin": DELHI_ISD})
		frappe.db.delete("GST Inward Supply", {"supplier_gstin": DELHI_ISD})

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_own_gstins_counted_with_location_category_and_state(self):
		rows = gstins.setup()
		main = _row(rows, COMPANY_GSTIN)
		self.assertTrue(main["counted"])
		self.assertIsNone(main["why"])
		self.assertEqual(main["category"], "Regular")
		self.assertEqual(main["state"], "Gujarat")
		# both addresses are titled with the company's name: the city names the place
		self.assertEqual(main["location"], "Test City")
		self.assertEqual(main["address"], "_Test Indian Registered Company-Billing")
		self.assertEqual(
			set(main),
			{"gstin", "address", "addresses", "state", "location", "category", "isd", "counted", "why", "note"},
		)
		isd = _row(rows, ISD_GSTIN)
		self.assertEqual((isd["counted"], isd["category"], isd["isd"], isd["location"]),
						 (True, "ISD", True, "_Test ISD Distribution"))  # fmt: skip
		self.assertEqual(
			{r["gstin"] for r in rows if r["counted"]}, set(gst.company_gstins(COMPANY))
		)

	def test_an_isd_gstin_of_the_pan_is_listed_and_marked(self):
		_address(DELHI_ISD)
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertEqual((row["counted"], row["isd"], row["category"], row["why"]), (True, True, "ISD", None))
		self.assertEqual((row["location"], row["state"]), ("AI test Delhi ISD", "Delhi"))
		boot = {g["gstin"]: g for g in views.boot()["gstins"]}
		self.assertTrue(boot[DELHI_ISD]["isd"])
		self.assertIsNone(boot[DELHI_ISD]["location"])  # alone in its state: the state names it

	def test_disabled_address_says_so(self):
		name = _address(DELHI_ISD, disabled=1)
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIn(name, row["why"])
		self.assertIn("disabled", row["why"])
		self.assertNotIn(DELHI_ISD, [g["gstin"] for g in views.boot()["gstins"]])

	def test_a_gstin_typed_with_spaces_or_small_letters_says_so_not_disabled(self):
		"""The case the reviewer's ISD (U5) could be: an enabled address linked to the company whose GSTIN is stored with a
		space or in small letters (written past India Compliance's check) is not counted — the why says so, not
		"disabled"."""
		name = _address(DELHI_ISD)
		frappe.db.set_value("Address", name, "gstin", f" {DELHI_ISD.lower()}")
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertNotIn("disabled", row["why"])
		self.assertIn(name, row["why"])
		self.assertIn("capitals", row["why"])

	def test_company_address_not_linked_to_the_company(self):
		name = _address(DELHI_ISD, links=[])
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIn(name, row["why"])
		self.assertIn("not linked to", row["why"])
		self.assertIn(COMPANY, row["why"])

	def test_linked_to_another_company_of_the_pan(self):
		row = _row(gstins.setup(), BRANCH_GSTIN)
		self.assertFalse(row["counted"])
		self.assertIn(BRANCH_COMPANY, row["why"])
		self.assertIn(COMPANY, row["why"])

	def test_only_on_a_supplier_address(self):
		"""An ISD set up as the units' supplier (for its ISD invoices), never as a company address."""
		supplier = frappe.get_all("Supplier", limit=1, pluck="name")[0]
		name = _address(DELHI_ISD, links=[("Supplier", supplier)], company_address=0)
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIn(name, row["why"])
		self.assertIn(f"Supplier {supplier}", row["why"])

	def test_other_pan_shows_the_address_never_the_gstin(self):
		name = _address(SUPPLIER_GSTIN, title="AI test other PAN", category="Registered Regular")
		rows = gstins.setup()
		masked = [r for r in rows if r["address"] == name]
		self.assertEqual(len(masked), 1)
		self.assertIsNone(masked[0]["gstin"])
		self.assertFalse(masked[0]["counted"])
		self.assertIn("another PAN", masked[0]["why"])
		self.assertNotIn(SUPPLIER_GSTIN, frappe.as_json(rows))

	def test_no_pan_on_the_company(self):
		frappe.db.set_value("Company", COMPANY, "pan", None)
		rows = gstins.setup()
		main = _row(rows, COMPANY_GSTIN)
		self.assertFalse(main["counted"])
		self.assertIn("PAN", main["why"])
		self.assertFalse(any(r["counted"] for r in rows))

	def test_gstin_only_on_the_company_record_or_credentials(self):
		frappe.db.set_value("Company", COMPANY, "gstin", DELHI_ISD)
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIsNone(row["address"])
		self.assertIn("Company record", row["why"])
		frappe.db.set_value("Company", COMPANY, "gstin", COMPANY_GSTIN)
		frappe.get_doc(
			{"doctype": "GST Credential", "parent": "GST Settings", "parenttype": "GST Settings",
			 "parentfield": "credentials", "company": COMPANY, "service": "Returns", "gstin": DELHI_ISD, "username": "x"}
		).db_insert()  # fmt: skip
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIn("GST Settings", row["why"])

	def test_isd_distributing_to_the_company_but_not_set_up(self):
		"""GSTR-2B shows ISD credit from a GSTIN of the company's PAN that is no company address."""
		self.make_inward(self.make_pi(), supplier_gstin=DELHI_ISD, classification="ISD", doc_type="ISD Invoice",
						 link_doctype=None, link_name=None, is_downloaded_from_2b=1, return_period_2b="102026")  # fmt: skip
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertFalse(row["counted"])
		self.assertIn("ISD", row["why"])
		self.assertIn(COMPANY_GSTIN, row["why"])

	def test_isd_registered_as_regular_has_a_note(self):
		_address(DELHI_ISD, category="Registered Regular")
		self.make_inward(self.make_pi(), supplier_gstin=DELHI_ISD, classification="ISD", doc_type="ISD Invoice",
						 link_doctype=None, link_name=None, is_downloaded_from_2b=1, return_period_2b="102026")  # fmt: skip
		row = _row(gstins.setup(), DELHI_ISD)
		self.assertTrue(row["counted"])
		self.assertFalse(row["isd"])
		self.assertIn("Input Service Distributor", row["note"])

	def test_boot_names_a_gstin_by_its_state_not_an_address(self):
		"""Owner 2026-12-20: the GSTIN filter showed an address title picked from up to 20 addresses of one state; it
		shows the state. location is only what tells two GSTINs of one state apart."""
		alone = "29AAQCA8719H1Z2"  # the test company's only Karnataka GSTIN
		_address(alone, title="Some godown - X", city="Some City", state="Karnataka", category="Registered Regular")
		boot = {g["gstin"]: g for g in views.boot()["gstins"]}
		self.assertEqual((boot[alone]["state"], boot[alone]["location"]), ("Karnataka", None))
		self.assertEqual(set(boot[alone]), {"gstin", "state", "isd", "location"})

	def test_two_gstins_of_one_state_are_told_apart_by_registration_or_isd(self):
		fixture_isd, isd = "24AAQCA8719H2ZB", "24AAQCA8719H5ZX"  # the fixture's Gujarat ISD; a second one, made up
		boot = {g["gstin"]: g for g in views.boot()["gstins"]}
		self.assertEqual((boot[COMPANY_GSTIN]["location"], boot[fixture_isd]["location"]), ("Registration 1", "ISD"))
		_address(isd, title="Third", city="Surat", state="Gujarat")
		boot = {g["gstin"]: g for g in views.boot()["gstins"]}
		self.assertEqual(
			(boot[fixture_isd]["location"], boot[isd]["location"]), ("ISD · Registration 2", "ISD · Registration 5")
		)

	def test_endpoint_roles(self):
		clerk, nobody = _user("ai-gst-clerk@example.com", ["Accounts User"]), _user("ai-gst-nobody@example.com", ["Blogger"])
		frappe.set_user(clerk)
		self.assertTrue(api.gstin_setup())
		frappe.set_user(nobody)
		self.assertRaises(frappe.PermissionError, api.gstin_setup)
