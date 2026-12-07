# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.1 (user, 2026-12-04): the version shown as v1.1, and the sign-in page's welcome, title, logo and "Powered by SoftVerx"."""

import frappe
from frappe.tests import UnitTestCase

import utility_billing
from utility_billing import version
from utility_billing.utility_billing import licensing


class UnitTestVersion(UnitTestCase):
	def test_the_label_is_major_and_minor(self):
		self.assertEqual(version.label(), "v" + ".".join(utility_billing.__version__.split(".")[:2]))
		self.assertEqual(version.label(), "v1.7")


class IntegrationTestSignInPage(UnitTestCase):
	def context(self):
		from utility_billing.www import login  # noqa: PLC0415

		return login.ums_context(frappe._dict())  # the platform's own part needs a web request; ours is what is tested here

	def test_a_society_site_welcomes_to_the_product_and_shows_the_version(self):
		c = self.context()
		self.assertEqual((c.title, c.ums_welcome, c.ums_version, c.logo),
		                 ("Smart UMS · AI-enabled Utility Management System", "Welcome to Smart UMS, the AI-enabled Utility Management System.",
		                  "v1.7", "/assets/utility_billing/images/smart-ums-logo.png"))
		self.assertEqual((c.ums_card_title, c.ums_full_logo), ("Sign in", True))  # the full logo carries the name
		self.assertIn("smart-ums-emblem", frappe.get_hooks("app_logo_url")[-1])  # a new site's logo too

	def test_the_control_site_says_what_it_is(self):
		mode = frappe.db.get_single_value("Licence Settings", "mode")
		frappe.db.set_single_value("Licence Settings", "mode", licensing.CONTROL)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		try:
			c = self.context()
			self.assertEqual(c.title, "Smart UMS - SoftVerx Control Site")
			self.assertIn("Control Site", c.ums_welcome)
			# the same full logo as a society site (user, 2026-12-05)
			self.assertEqual((c.logo, c.ums_full_logo, c.ums_card_title), ("/assets/utility_billing/images/smart-ums-logo.png", True, "Sign in"))
		finally:
			frappe.db.set_single_value("Licence Settings", "mode", mode or licensing.SITE)
			frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def test_residents_find_their_portal_from_the_sign_in_page(self):
		# v1.6.1 (user, 2026-12-06: "how to access the resident portal? do we need an other URL now?")
		from unittest.mock import patch  # noqa: PLC0415

		from utility_billing.www import login  # noqa: PLC0415

		with patch.object(login, "portal_offered", return_value=True):
			self.assertTrue(self.context().ums_portal)
			with patch.object(licensing, "is_control", return_value=True):
				self.assertFalse(self.context().ums_portal)  # never on the control site
		with patch.object(login, "portal_offered", return_value=False):
			self.assertFalse(self.context().ums_portal)  # no society here offers the resident services
		self.assertIsInstance(login.portal_offered(), bool)
		html = open(frappe.get_app_path("utility_billing", "www", "login.html"), encoding="utf-8").read()
		self.assertIn('{% if ums_portal -%}', html)
		self.assertIn('<a href="/portal">', html)


class IntegrationTestSidebarFile(UnitTestCase):
	def test_the_sites_menu_is_the_menu_file(self):
		"""v1.7.1: v1.7 added Installment Request and Board Packs to the menu file without moving its "modified", so a migrate kept
		every site's old menu (found on staging). A change to the file must move its date; this compares the site with the file."""
		import json  # noqa: PLC0415

		from utility_billing import menu  # noqa: PLC0415

		path = frappe.get_app_path("utility_billing", "utility_billing", "sidebar", "utility_management_system", "utility_management_system.json")
		data = json.load(open(path, encoding="utf-8"))
		on_file = [(i.get("label"), i.get("link_to")) for i in sorted(data["items"], key=lambda i: i.get("idx") or 0)]
		on_site = [(i.label, i.link_to) for i in frappe.get_doc("Sidebar", menu.SIDEBAR).items]
		self.assertEqual(on_site, on_file)
		self.assertIn(("Installment Request", "Installment Request"), on_site)
		self.assertIn(("Board Packs", "Board Pack"), on_site)


class IntegrationTestSidebarLabel(UnitTestCase):
	def test_the_sidebar_header_says_smart_ums(self):
		from utility_billing import boot, menu  # noqa: PLC0415

		info = frappe._dict(module_sidebars={menu.SIDEBAR: {"name": menu.SIDEBAR, "label": menu.SIDEBAR},
		                                     "Other": {"name": "Other", "label": "Other"}})
		boot.label_sidebar(info)
		self.assertEqual((info.module_sidebars[menu.SIDEBAR]["label"], info.module_sidebars["Other"]["label"]), ("Smart UMS", "Other"))
