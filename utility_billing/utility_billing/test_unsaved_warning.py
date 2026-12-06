# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.6: the unsaved-changes warning is a desk script (public/js/ub_leave.js). Its behaviour is checked in a browser (QA report);
here: it is loaded on every desk page and still hooks the two places every move away from a form goes through."""

import frappe
from frappe.tests import UnitTestCase

from utility_billing import hooks


class UnitTestUnsavedWarning(UnitTestCase):
	def test_the_script_is_loaded_on_the_desk_and_hooks_the_router(self):
		self.assertTrue(any("/js/ub_leave.js" in x for x in hooks.app_include_js))
		js = open(frappe.get_app_path("utility_billing", "public", "js", "ub_leave.js"), encoding="utf-8").read()
		for hook in ("frappe.router.push_state = function", "frappe.router.route = function", "frappe.model.remove_from_locals("):
			self.assertIn(hook, js)
		for words in ("Unsaved changes", "Stay on this page", "Leave without saving"):
			self.assertIn(f'__("{words}")', js)
