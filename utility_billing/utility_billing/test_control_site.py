# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.2 (user, 2026-12-04): the control site's own menu and overview; a new site sets itself up without the platform's screens; no
"Login with Email Link"."""

import frappe
from frappe.tests import UnitTestCase

from utility_billing import boot, install, menu
from utility_billing.utility_billing import licensing


class IntegrationTestControlSite(UnitTestCase):
	def setUp(self):
		self.mode = frappe.db.get_single_value("Licence Settings", "mode")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.db.rollback()
		frappe.db.set_single_value("Licence Settings", "mode", self.mode or licensing.SITE)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def control(self):
		frappe.db.set_single_value("Licence Settings", "mode", licensing.CONTROL)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def sidebar(self):
		from frappe.boot import get_bootinfo  # noqa: PLC0415

		info = get_bootinfo()
		menu.apply(info)
		return info["module_sidebars"][menu.SIDEBAR]["items"]

	def test_the_control_site_shows_only_its_own_menu_and_opens_on_its_overview(self):
		society_menu = [i.get("link_to") for i in self.sidebar()]
		self.assertIn("ub-dashboard", society_menu)
		self.assertNotIn("Society Directory Entry", society_menu)
		self.control()
		items = self.sidebar()
		self.assertEqual([i["label"] for i in items if i.get("type") == "Section Break"],
		                 ["Clients", "Invoices and Payments", "Usage", "Society Directory", "Settings", "Users and Access"])
		links = [(i["label"], i["link_to"]) for i in items if i.get("type") == "Link"]
		self.assertEqual(links[0], ("Overview", "ub-control"))
		self.assertIn(("Clients", "Licence Client"), links)
		self.assertIn(("Society Directory", "Society Directory Entry"), links)
		self.assertNotIn("ub-dashboard", [link for _label, link in links])  # nothing of a society's work
		self.assertEqual(boot.home_page(roles={"System Manager"}), "ub-control")

	def test_the_overview_counts_clients_modules_and_what_is_owed(self):
		self.assertRaises(frappe.ValidationError, licensing.control_overview)  # only on the control site
		self.control()
		before = licensing.control_overview()
		frappe.get_doc({"doctype": "Licence Client", "client_name": "TST Overview Client", "rate_per_account": 0, "currency": "PKR",
		                "start_date": "2026-01-01", "status": "Active",
		                "ai_modules": [{"module": licensing.RESIDENT_APP, "society": "TST-OV", "plan": "Trial", "from_date": "2026-01-01"},
		                               {"module": licensing.COMPLAINTS, "society": "TST-OV", "plan": "Subscribed", "from_date": "2026-01-01"}]}).insert()
		after = licensing.control_overview()
		self.assertEqual(after["clients"]["active"], before["clients"]["active"] + 1)
		self.assertEqual(after["societies"], before["societies"] + 1)
		res = {m["module"]: m for m in after["modules"]}
		self.assertEqual(res[licensing.RESIDENT_APP]["trial"], {m["module"]: m for m in before["modules"]}[licensing.RESIDENT_APP]["trial"] + 1)


class IntegrationTestNewSite(UnitTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_a_new_site_is_set_up_without_the_platforms_screens(self):
		done = lambda: [r[0] for r in frappe.db.sql("select is_setup_complete from `tabInstalled Application`")]  # noqa: E731
		frappe.db.sql("update `tabInstalled Application` set is_setup_complete = 0")
		frappe.db.set_single_value("System Settings", "time_zone", "")
		from unittest.mock import patch  # noqa: PLC0415

		with patch("frappe.is_setup_complete", return_value=False):  # as on a new site (the check reads the table with the user's rights)
			install.complete_platform_setup()
		self.assertTrue(done() and all(done()))
		self.assertEqual(frappe.db.get_single_value("System Settings", "time_zone"), "Asia/Karachi")
		frappe.db.set_single_value("System Settings", "time_zone", "Asia/Dubai")
		with patch("frappe.is_setup_complete", return_value=True):
			install.complete_platform_setup()  # a set-up site is left as it is
		self.assertEqual(frappe.db.get_single_value("System Settings", "time_zone"), "Asia/Dubai")

	def test_no_email_link_sign_in(self):
		frappe.db.set_single_value("System Settings", "login_with_email_link", 1)
		from utility_billing.patches.v0_1 import no_email_link_sign_in  # noqa: PLC0415

		no_email_link_sign_in.execute()
		self.assertEqual(frappe.db.get_single_value("System Settings", "login_with_email_link"), 0)
