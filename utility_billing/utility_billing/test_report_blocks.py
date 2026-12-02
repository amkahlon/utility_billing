# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 85 (FS-ACC-01; user, 2026-12-02): a user limited to some blocks sees only those blocks in the reports, and a report
that can't be limited to a block is closed to that user. On the billing test case: house N 2308, in block N, owes Rs 1,104."""

import frappe
from frappe.tests import UnitTestCase

from utility_billing.utility_billing import mis
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, RECOVERY_OFFICER

COLS = [{"fieldname": "connection"}, {"fieldname": "owed", "fieldtype": "Currency"}, {"fieldname": "share", "fieldtype": "Percent"}]


class UnitTestLimitRows(UnitTestCase):
	def out(self, data, **more):
		return {"columns": COLS, "data": data, **more}

	def test_rows_of_other_blocks_go_and_the_total_is_worked_out_again(self):
		data = [{"connection": "A1", "owed": 100.0, "share": 10.0}, {"connection": "B1", "owed": 250.5, "share": 25.0},
		        {"connection": "A2", "owed": 40.0, "share": 4.0}, {"item": "Total", "owed": 390.5, "share": 39.0, "note": None}]
		got = mis.limit_rows(self.out(data, summary=[{"value": 390.5}], chart={"x": 1}, message="As billed."), ["A"], {"A1", "A2"})
		self.assertEqual([r.get("connection") for r in got["data"]], ["A1", "A2", None])
		self.assertEqual(got["data"][-1], {"item": "Total", "owed": 140.0, "share": None})  # a percentage isn't added up
		self.assertEqual((got["summary"], got["chart"]), (None, None))  # they were for the whole society
		self.assertEqual(got["message"], "As billed. Limited to your blocks: A. The cards and the chart are for the whole society, so they are left out.")

	def test_rows_without_an_account_are_kept_by_their_block_and_sums_over_everything_go(self):
		data = [{"block": "A", "owed": 10}, {"block": "B", "owed": 20}, {"block": "(none)", "owed": 5}, {"category": "All blocks", "owed": 35}]
		got = mis.limit_rows(self.out(data), ["A"], set())
		self.assertEqual(got["data"], [{"block": "A", "owed": 10}])
		self.assertEqual(mis.limit_rows(self.out(data), ["A", "B"], set())["data"], data[:2])

	def test_nothing_left_means_no_total_and_cards_stay_when_the_report_ran_for_the_users_own_block(self):
		data = [{"connection": "B1", "owed": 250.5}, {"item": "Total", "owed": 250.5}]
		self.assertEqual(mis.limit_rows(self.out(data), ["A"], {"A1"})["data"], [])
		kept = mis.limit_rows(self.out(data, summary=[{"value": 250.5}]), ["B"], lambda: {"B1"}, keep_extras=True)
		self.assertEqual((len(kept["data"]), kept["summary"], kept["message"]), (2, [{"value": 250.5}], "Limited to your blocks: B."))

	def test_every_report_that_can_be_limited_is_registered(self):
		self.assertEqual(sorted(mis.BLOCK_LIMITED - set(mis.REPORTS)), [])
		for key in mis.BLOCK_LIMITED:  # and shows an account or a block
			self.assertTrue(key in mis.REPORTS)


class IntegrationTestReportBlocks(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Property", self.prop, "block", "N")
		frappe.db.set_value("Society", SOC, "use_block_limits", 1)  # the society chose to limit users to their blocks (increment 86)
		self.september_posted_with_arrears()

	def limit(self, user, *blocks):
		for name in frappe.get_all("User Access", filters={"user": user}, pluck="name"):
			frappe.delete_doc("User Access", name, force=True)
		frappe.get_doc({"doctype": "User Access", "user": user, "societies": [{"society": SOC}],
		                "blocks": [{"society": SOC, "block": b} for b in blocks]}).insert()

	def run_as(self, user, key, **filters):
		frappe.set_user(user)
		try:
			columns, data, message, chart, summary = mis.run(key, {"society": SOC, "as_of": "2026-12-31", "from_date": "2026-01-01",
			                                                    "to_date": "2026-12-31", **filters})
			return frappe._dict(data=data, message=message, chart=chart, summary=summary)
		finally:
			frappe.set_user("Administrator")

	def test_a_user_with_no_blocks_sees_what_they_always_did(self):
		got = self.run_as(RECOVERY_OFFICER, "defaulters")
		self.assertEqual(([r["connection"] for r in got.data if r.get("connection") not in (None, "Total")], "Limited" in (got.message or "")),
		                 ([self.conn], False))
		self.assertTrue(self.run_as(BILLING_MANAGER, "collections").data is not None)

	def test_only_the_users_blocks_in_a_report_of_accounts(self):
		self.limit(RECOVERY_OFFICER, "Q")
		got = self.run_as(RECOVERY_OFFICER, "defaulters")
		self.assertEqual((got.data, got.message.endswith("Limited to your blocks: Q.")), ([], True))  # the debtor lives in block N
		self.assertEqual(self.run_as(RECOVERY_OFFICER, "defaulters", block="N").data, [])  # asking for N doesn't open it
		self.limit(RECOVERY_OFFICER, "N")
		got = self.run_as(RECOVERY_OFFICER, "defaulters")
		self.assertEqual([r.get("connection") for r in got.data], [self.conn, "Total"])
		self.limit(RECOVERY_OFFICER, "N", "Q")  # several blocks: the rows of both, and the total worked out again
		both = self.run_as(RECOVERY_OFFICER, "defaulters").data
		self.assertEqual([r.get("connection") for r in both], [self.conn, "Total"])
		self.assertEqual(both[-1]["owed"], both[0]["owed"])

	def test_a_report_by_block_and_one_of_bills(self):
		self.limit(BILLING_OFFICER, "Q")
		self.assertEqual(self.run_as(BILLING_OFFICER, "bill_register", month="2026-09-01").data, [])
		self.limit(BILLING_OFFICER, "N")
		rows = self.run_as(BILLING_OFFICER, "bill_register", month="2026-09-01").data
		self.assertEqual([r.get("block") for r in rows if r.get("block")], ["N"])
		self.limit(BILLING_MANAGER, "Q")
		self.assertEqual(self.run_as(BILLING_MANAGER, "arrears_ageing").data, [])
		self.limit(BILLING_MANAGER, "N")
		aged = self.run_as(BILLING_MANAGER, "arrears_ageing")
		self.assertEqual([r["block"] for r in aged.data], ["N", "Total"])
		self.assertNotIn("left out", aged.message)  # run for the user's one block itself, so its cards and chart stay

	def test_a_report_that_cant_be_limited_is_closed_to_the_user(self):
		self.limit(BILLING_MANAGER, "N")
		for key in ("collections", "dashboard", "billing_summary", "line_losses", "cashier_closing", "tax_register", "check_accuracy"):
			with self.subTest(report=key):
				self.assertRaises(frappe.PermissionError, self.run_as, BILLING_MANAGER, key)
		frappe.set_user(BILLING_MANAGER)
		try:
			with self.assertRaises(frappe.PermissionError) as e:
				mis.run("collections", {"society": SOC})
		finally:
			frappe.set_user("Administrator")
		self.assertIn("can't be limited to your blocks (N)", str(e.exception))

	def test_every_report_that_can_be_limited_shows_nothing_of_another_block(self):
		"""Each limited report, run for a user of block Q on data that is all in block N, returns no row at all, whatever its view."""
		self.month_reading("2026-10-01", 3905)
		self.fpa("2026-10-01", 1.30)
		self.post(self.make_run("2026-10-01", "2026-11-01"))
		from utility_billing.utility_billing import revenue_assurance

		revenue_assurance.run_checks(SOC, "2026-10-01")
		self.limit(BILLING_MANAGER, "Q")
		frappe.set_user(BILLING_MANAGER)
		try:
			for key in sorted(mis.BLOCK_LIMITED):
				spec = mis.REPORTS[key]
				views = [x["options"].split("\n") for x in spec["filters"] if x["fieldname"] in ("view", "show")] or [[None]]
				for view in views[0]:
					filters = {"society": SOC, "as_of": "2026-12-31", "from_date": "2026-01-01", "to_date": "2026-12-31", "month": "2026-10-01",
					           "min_score": 0}
					if view:
						filters[next(x["fieldname"] for x in spec["filters"] if x["fieldname"] in ("view", "show"))] = view
					with self.subTest(report=key, view=view):
						_c, data, message, chart, summary = mis.run(key, filters)
						self.assertEqual(data, [])
						if not any(x["fieldname"] == "block" for x in spec["filters"]):  # a report run for block Q itself keeps its (empty) cards
							self.assertEqual((chart, summary), (None, None))
						self.assertIn("Limited to your blocks: Q.", message)
		finally:
			frappe.set_user("Administrator")
