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
		self.assertEqual(version.label(), "v1.5")


class IntegrationTestSignInPage(UnitTestCase):
	def context(self):
		from utility_billing.www import login  # noqa: PLC0415

		return login.ums_context(frappe._dict())  # the platform's own part needs a web request; ours is what is tested here

	def test_a_society_site_welcomes_to_the_product_and_shows_the_version(self):
		c = self.context()
		self.assertEqual((c.title, c.ums_welcome, c.ums_version, c.logo),
		                 ("Smart UMS · AI-enabled Utility Management System", "Welcome to Smart UMS, the AI-enabled Utility Management System.",
		                  "v1.5", "/assets/utility_billing/images/smart-ums-logo.png"))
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


class IntegrationTestSidebarLabel(UnitTestCase):
	def test_the_sidebar_header_says_smart_ums(self):
		from utility_billing import boot, menu  # noqa: PLC0415

		info = frappe._dict(module_sidebars={menu.SIDEBAR: {"name": menu.SIDEBAR, "label": menu.SIDEBAR},
		                                     "Other": {"name": "Other", "label": "Other"}})
		boot.label_sidebar(info)
		self.assertEqual((info.module_sidebars[menu.SIDEBAR]["label"], info.module_sidebars["Other"]["label"]), ("Smart UMS", "Other"))
