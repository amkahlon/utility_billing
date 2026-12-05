# Copyright (c) 2026, SoftVerx and Contributors
# See license.txt
"""v1.4.3: utility lists show only enabled utilities (meter screens only metered ones); an untick is refused while in use."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from utility_billing.utility_billing.doctype.utility_type.utility_type import in_use_by
from utility_billing.utility_billing.queries import utility_query

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = ["Utility Type"]


def make(name, metered=1, enabled=1):
	if not frappe.db.exists("Utility Type", name):
		frappe.get_doc({"doctype": "Utility Type", "utility_name": name, "unit_of_measure": "unit",
		                "is_metered": metered, "enabled": enabled}).insert(ignore_permissions=True)
	else:
		frappe.db.set_value("Utility Type", name, {"is_metered": metered, "enabled": enabled})
	return name


class IntegrationTestUtilityType(IntegrationTestCase):
	def setUp(self):
		self.on = make("QAU Metered")
		self.flat = make("QAU Flat", metered=0)
		self.off = make("QAU Off", enabled=0)

	def search(self, reference_doctype, filters=None):
		rows = utility_query("Utility Type", "QAU", "name", 0, 20, filters or {}, reference_doctype=reference_doctype)
		return {r[0] for r in rows}

	def test_lists_show_only_enabled(self):
		self.assertEqual(self.search("Connection"), {self.on, self.flat})

	def test_meter_screens_show_only_metered(self):
		for dt in ("Reading Route", "Meter", "Reading Cycle"):
			self.assertEqual(self.search(dt), {self.on}, dt)

	def test_passed_filters_still_apply(self):
		self.assertEqual(self.search("Connection", {"is_metered": 0}), {self.flat})

	def test_untick_allowed_when_not_in_use(self):
		self.assertEqual(in_use_by(self.on), [])
		doc = frappe.get_doc("Utility Type", self.on)
		doc.enabled = 0
		doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Utility Type", self.on, "enabled"), 0)

	def test_untick_refused_while_in_use(self):
		doc = frappe.get_doc("Utility Type", self.on)
		doc.enabled = 0
		real = frappe.db.count
		with patch.object(frappe.db, "count", side_effect=lambda dt, f=None, *a, **k: 3 if dt == "Meter" else real(dt, f, *a, **k)):
			with self.assertRaisesRegex(frappe.ValidationError, "3 meters"):
				doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Utility Type", self.on, "enabled"), 1)

	def test_new_site_creates_gas_off(self):
		from utility_billing.install import UTILITIES, create_default_utilities

		saved = {n: frappe.db.get_value("Utility Type", n, "enabled") for n, *_ in UTILITIES}
		frappe.db.savepoint("qau_gas")
		try:
			for n, *_ in UTILITIES:
				if frappe.db.exists("Utility Type", n):
					frappe.db.delete("Utility Type", n)  # only the row; rolled back after the test
			create_default_utilities()
			got = {n: frappe.db.get_value("Utility Type", n, "enabled") for n, *_ in UTILITIES}
			self.assertEqual(got, {"Electricity": 1, "Water": 1, "Gas": 0, "Maintenance": 1})
		finally:
			frappe.db.rollback(save_point="qau_gas")
			self.assertEqual({n: frappe.db.get_value("Utility Type", n, "enabled") for n, *_ in UTILITIES}, saved)
