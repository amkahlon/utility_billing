# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 86 (FS-ACC-01; user, 2026-12-02): block limits are a society's choice, off unless it switches them on; where on, a user
with blocks in User Access sees only those blocks in the lists, records, Consumer 360, the reading screens, the cash desk and the
dashboard. On the billing test case: house N 2308, in block N, owes Rs 1,104."""

import frappe
from frappe.tests import UnitTestCase

from utility_billing import hooks
from utility_billing.utility_billing import access, cashdesk, consumer360, dashboard, mis, reading_dashboard, reading_review
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, CASHIER, RECOVERY_OFFICER


class UnitTestBlockDoctypes(UnitTestCase):
	def test_the_hooks_cover_every_record_of_an_account(self):
		self.assertEqual(sorted(hooks._BLOCK_DOCTYPES), sorted(access.BLOCK_FIELDS))
		others = {"Complaint", "Field Job"}  # complaints and field jobs are limited by department and team, not by block (increments 87, 89)
		self.assertEqual(set(hooks.permission_query_conditions) - others, set(access.BLOCK_FIELDS))
		self.assertEqual(set(hooks.has_permission) - others, set(access.BLOCK_FIELDS))
		for doctype, field in access.BLOCK_FIELDS.items():
			meta = frappe.get_meta(doctype)
			self.assertTrue(meta.has_field(field or "block"), f"{doctype}.{field}")
			if field and doctype != "Connection":
				self.assertEqual(meta.get_field(field).options, "Connection", doctype)


class IntegrationTestBlockAccess(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Property", self.prop, "block", "N")
		self.september_posted_with_arrears()
		self.bill_name = frappe.db.get_value("Utility Bill", {"connection": self.conn, "docstatus": 1})

	def limit(self, user, *blocks, on=1):
		frappe.db.set_value("Society", SOC, "use_block_limits", on)
		for name in frappe.get_all("User Access", filters={"user": user}, pluck="name"):
			frappe.delete_doc("User Access", name, force=True)
		frappe.get_doc({"doctype": "User Access", "user": user, "societies": [{"society": SOC}],
		                "blocks": [{"society": SOC, "block": b} for b in blocks]}).insert()

	def as_user(self, user, fn, *args, **kw):
		frappe.set_user(user)
		try:
			return fn(*args, **kw)
		finally:
			frappe.set_user("Administrator")

	def listed(self, user, doctype, **filters):
		return self.as_user(user, frappe.get_list, doctype, filters={"society": SOC, **filters}, pluck="name", limit=50)

	# ---- the society's choice
	def test_blocks_entered_limit_nobody_until_the_society_switches_them_on(self):
		self.limit(BILLING_OFFICER, "Q", on=0)
		self.assertEqual((access.block_limits(BILLING_OFFICER), access.blocks_of(BILLING_OFFICER, SOC)), ({}, None))
		self.assertEqual(self.listed(BILLING_OFFICER, "Connection"), [self.conn])
		self.assertIn(self.bill_name, self.listed(BILLING_OFFICER, "Utility Bill"))
		rows = self.as_user(RECOVERY_OFFICER, mis.run, "defaulters", {"society": SOC, "as_of": "2026-12-31"})[1]
		self.assertIn(self.conn, [r.get("connection") for r in rows])
		self.assertEqual(self.as_user(BILLING_OFFICER, access.block_query, BILLING_OFFICER, doctype="Connection"), "")
		frappe.db.set_value("Society", SOC, "use_block_limits", 1)
		self.assertEqual(access.block_limits(BILLING_OFFICER), {SOC: ["Q"]})
		self.assertEqual(access.block_limits(BILLING_MANAGER), {})  # a user with no blocks entered is never limited
		self.assertEqual(access.block_limits("Administrator"), {})

	def test_the_patch_keeps_limits_where_users_already_had_blocks(self):
		from utility_billing.patches.v0_1 import block_limits_stay_where_used

		self.limit(BILLING_OFFICER, "Q", on=0)
		block_limits_stay_where_used.execute()
		self.assertEqual(frappe.db.get_value("Society", SOC, "use_block_limits"), 1)

	# ---- lists and records
	def test_lists_show_only_the_users_blocks(self):
		self.limit(BILLING_OFFICER, "Q")
		for doctype in ("Property", "Connection", "Utility Bill", "Meter Reading", "Customer Ledger Entry", "Meter"):
			with self.subTest(doctype=doctype):
				self.assertEqual(self.listed(BILLING_OFFICER, doctype), [])
		self.limit(BILLING_OFFICER, "N")
		self.assertEqual(self.listed(BILLING_OFFICER, "Property"), [self.prop])
		self.assertEqual(self.listed(BILLING_OFFICER, "Connection"), [self.conn])
		self.assertIn(self.bill_name, self.listed(BILLING_OFFICER, "Utility Bill"))
		self.assertEqual(len(self.listed(BILLING_OFFICER, "Meter Reading")), 2)
		self.limit(BILLING_OFFICER, "N", "Q")
		self.assertEqual(self.listed(BILLING_OFFICER, "Connection"), [self.conn])

	def test_a_record_of_another_block_cant_be_opened_or_saved(self):
		self.limit(BILLING_OFFICER, "Q")
		for doctype, name in (("Connection", self.conn), ("Property", self.prop), ("Utility Bill", self.bill_name)):
			with self.subTest(doctype=doctype):
				doc = frappe.get_doc(doctype, name)
				self.assertFalse(self.as_user(BILLING_OFFICER, frappe.has_permission, doctype, "read", doc))
				self.assertRaises(frappe.PermissionError, self.as_user, BILLING_OFFICER, doc.check_permission, "read")
		conn = frappe.get_doc("Connection", self.conn)
		self.assertFalse(self.as_user(BILLING_OFFICER, frappe.has_permission, "Connection", "write", conn))
		# a new record with its account not yet chosen opens; with an account of another block it is refused
		fresh = frappe.new_doc("Service Request")
		self.assertTrue(access.block_permission(fresh, "create", BILLING_OFFICER))
		fresh.connection = self.conn
		self.assertFalse(access.block_permission(fresh, "create", BILLING_OFFICER))
		self.limit(BILLING_OFFICER, "N")
		self.assertTrue(self.as_user(BILLING_OFFICER, frappe.has_permission, "Connection", "read", conn))
		self.assertTrue(access.block_permission(fresh, "create", BILLING_OFFICER))

	def test_a_record_with_no_account_and_another_societys_records(self):
		spare = frappe.get_doc({"doctype": "Meter", "serial_no": "TST-BIL-SPARE", "society": SOC, "utility": "Electricity"}).insert()
		self.limit(BILLING_OFFICER, "N")
		self.assertNotIn(spare.name, self.listed(BILLING_OFFICER, "Meter"))  # a meter in the store isn't in the user's blocks
		self.assertFalse(access.block_permission(spare, "read", BILLING_OFFICER))
		cond = access.block_query(BILLING_OFFICER, doctype="Meter")
		self.assertIn(f"p.society not in ('{SOC}')", cond)  # a society where the user isn't limited stays open
		self.assertEqual(access.block_query(BILLING_OFFICER, doctype="Tariff"), "")

	# ---- screens
	def test_consumer_360_finds_and_opens_only_the_users_blocks(self):
		consumer = frappe.db.get_value("Connection", self.conn, "consumer")
		self.limit(BILLING_OFFICER, "Q")
		self.assertEqual(self.as_user(BILLING_OFFICER, consumer360.search, "N 2308"), [])
		self.assertRaises(frappe.PermissionError, self.as_user, BILLING_OFFICER, consumer360.view, consumer)
		self.assertRaises(frappe.PermissionError, self.as_user, BILLING_OFFICER, consumer360.consumer_of, self.conn)
		self.limit(BILLING_OFFICER, "N")
		self.assertEqual([r["account"] for r in self.as_user(BILLING_OFFICER, consumer360.search, "N 2308")], [self.conn])
		self.assertEqual(self.as_user(BILLING_OFFICER, consumer360.consumer_of, self.conn)["consumer"], consumer)
		self.assertTrue(self.as_user(BILLING_OFFICER, consumer360.view, consumer))

	def test_the_dashboard_and_the_reading_screens(self):
		self.limit(BILLING_MANAGER, "Q")
		got = self.as_user(BILLING_MANAGER, dashboard.get_dashboard, SOC)
		self.assertEqual((got["empty"], "you work on blocks Q" in got["message"]), (True, True))
		cycle = frappe.db.get_value("Reading Cycle", {"society": SOC}, "name", order_by="billing_month desc")
		board = self.as_user(BILLING_MANAGER, reading_dashboard.get_reading_dashboard, SOC, cycle)
		self.assertEqual((board["by_route"], board["check_meters"], board["review_total"]), ([], [], 0))
		frappe.db.set_value("Meter Reading", {"reading_cycle": cycle}, "status", "Flagged")
		self.assertEqual(self.as_user(BILLING_MANAGER, reading_review.queue, cycle, SOC)["rows"], [])
		self.limit(BILLING_MANAGER, "N")
		self.assertEqual(len(self.as_user(BILLING_MANAGER, reading_review.queue, cycle, SOC)["rows"]), 1)
		self.assertEqual(len(self.as_user(BILLING_MANAGER, reading_dashboard.get_reading_dashboard, SOC, cycle)["by_route"]), 1)
		frappe.db.set_value("Society", SOC, "use_block_limits", 0)
		self.assertNotIn("empty", self.as_user(BILLING_MANAGER, dashboard.get_dashboard, SOC))

	def test_the_cash_desk_doesnt_find_an_account_of_another_block(self):
		self.limit(CASHIER, "Q")
		self.assertRaises(frappe.PermissionError, self.as_user, CASHIER, cashdesk.lookup, self.conn)
		self.assertRaises(frappe.PermissionError, self.as_user, CASHIER, cashdesk.post, self.conn, 100)
		self.limit(CASHIER, "N")
		self.assertEqual(self.as_user(CASHIER, cashdesk.lookup, self.conn)["connection"], self.conn)
