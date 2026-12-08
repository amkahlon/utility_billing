# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.7.8 (UI test of 2026-12-08): every role opens the app on a screen it may open. Six roles were sent to the dashboard, which they
may not open: they got "Not permitted" and the platform's own menu."""
import frappe
from frappe.tests import IntegrationTestCase

from utility_billing import boot
from utility_billing.utility_billing import licensing, rights


def page_roles(page: str) -> set[str]:
	return set(frappe.get_all("Has Role", filters={"parenttype": "Page", "parent": page}, pluck="role"))


class TestHomePages(IntegrationTestCase):
	def test_every_role_lands_on_a_screen_it_may_open(self):
		if licensing.is_control():
			self.skipTest("the control site opens on its own overview")
		wrong = []
		for role in rights.app_roles():
			home = boot.home_page([role])
			desk = boot.desk_home(home)  # the Page the desk opens at /desk
			if role not in page_roles(desk):
				wrong.append(f"{role}: opens {desk}, which it may not open")
			if "/" in home:  # a list: the dashboard's loader sends the role on to it
				doctype = home.split("/")[1]
				perms = frappe.get_all("DocPerm", filters={"parent": doctype, "role": role, "read": 1}, pluck="name")
				perms += frappe.get_all("Custom DocPerm", filters={"parent": doctype, "role": role, "read": 1}, pluck="name")
				if not perms:
					wrong.append(f"{role}: sent on to {home}, which it may not read")
		self.assertEqual(wrong, [], "\n".join(wrong))

	def test_homes_of_the_service_and_access_roles(self):
		self.assertEqual(boot.home_page(["Complaint Officer"]), "ub-service-dashboard")
		self.assertEqual(boot.home_page(["Access Manager"]), "ub-users")
		self.assertEqual(boot.home_page(["Gate Guard"]), "List/Gate Entry")

	def test_desk_opens_on_this_apps_menu(self):
		from utility_billing import menu

		boot_info = frappe._dict(module_sidebars={menu.SIDEBAR: {"items": [{"type": "Link", "link_type": "Page", "link_to": "ub-service-dashboard",
		                                                                    "label": "Customer Services Dashboard", "child": 0}]}, "Build": {"items": []}},
		                         home_shell="Build")
		menu.apply(boot_info, roles={"Complaint Officer"})
		if not boot_info.module_sidebars[menu.SIDEBAR].get("control"):
			self.assertEqual(boot_info.home_shell, menu.SIDEBAR)

	def test_gate_guard_and_access_manager_have_their_screens_in_the_menu(self):
		from utility_billing import menu

		self.assertTrue(menu.shown("DocType", "Gate Entry", "Resident App", {"Gate Guard"}))
		self.assertTrue(menu.shown("DocType", "User Access", "Users and Access", {"Access Manager"}))
		self.assertFalse(menu.shown("DocType", "Resident Notice", "Resident App", {"Gate Guard"}))
