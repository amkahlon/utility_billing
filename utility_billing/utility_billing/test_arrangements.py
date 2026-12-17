# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Tests for installment plans, write-offs and approval levels by amount (increment 15; FS-WF-04, 05, 14, FS-BIL-14, FS-REC-09, FS-ACC-04,
FS-CFG-18). House N 2308 (spec test case 1): after the October bill it owes 22,260 for the month and 1,104 in arrears; 9,000 of
surcharge is added to give the plans and write-offs something to work on."""

from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import account, account_engine as acc, approval, gl, mis, plans, recovery
from utility_billing.utility_billing.doctype.installment_plan import installment_plan as plan_module
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import (
	ACCOUNTS_OFFICER, BILLING_MANAGER, BILLING_OFFICER, GENERAL_MANAGER, MANAGEMENT, RECOVERY_OFFICER, act,
)

TODAY = "2026-11-10"  # the day the plans are made and the down payments paid, before the November bill (issued 14-11)


@contextmanager
def today(date=TODAY):
	with patch.object(plan_module, "nowdate", return_value=date), patch.object(plans, "nowdate", return_value=date):
		yield


class UnitTestArrangementRules(UnitTestCase):
	def test_the_schedule_splits_what_is_left_after_the_down_payment(self):
		rows = plans.schedule(10_104, 2_000, 4, "2026-11-20")
		self.assertEqual([(n, str(m), int(a)) for n, m, a in rows], [(1, "2026-11-01", 2_026), (2, "2026-12-01", 2_026), (3, "2027-01-01", 2_026), (4, "2027-02-01", 2_026)])

	def test_the_last_installment_takes_the_rounding(self):
		rows = plans.schedule(1_000, 0, 3, "2026-11-01")
		self.assertEqual([int(a) for _n, _m, a in rows], [333, 333, 334])
		self.assertEqual(sum(a for _n, _m, a in rows), Decimal(1_000))

	def test_nothing_to_split(self):
		self.assertEqual(plans.schedule(1_000, 1_000, 3, "2026-11-01"), [])
		self.assertEqual(plans.schedule(1_000, 0, 0, "2026-11-01"), [])

	def test_a_write_off_takes_arrears_then_surcharge_then_fees(self):
		bal = {**acc.empty(), "current": acc.D(22_260), "arrears": acc.D(1_104), "surcharge": acc.D(9_000), "fees": acc.D(500)}
		d = acc.write_off(bal, 9_500)
		self.assertEqual((d["arrears"], d["surcharge"], d["fees"], d["current"]), (acc.D(-1_104), acc.D(-8_396), acc.D(0), acc.D(0)))
		d = acc.write_off(bal, 10_604)
		self.assertEqual((d["arrears"], d["surcharge"], d["fees"]), (acc.D(-1_104), acc.D(-9_000), acc.D(-500)))

	def test_a_write_off_never_touches_the_current_bill_or_exceeds_what_is_owed(self):
		bal = {**acc.empty(), "current": acc.D(22_260), "arrears": acc.D(100)}
		with self.assertRaises(ValueError):
			acc.write_off(bal, 101)
		with self.assertRaises(ValueError):
			acc.write_off(bal, 0)


class IntegrationTestArrangements(BillingCase):
	def setUp(self):
		super().setUp()
		create_default_reason_codes()
		self.consumer = frappe.db.get_value("Connection", self.conn, "consumer")
		self.run = self.post_october()
		self.october_bill = self.bill(self.run)
		# 9,000 of surcharge on top of the 1,104 of arrears
		account.post(self.conn, "Surcharge", {"surcharge": 9_000}, "Utility Bill", self.october_bill.name, "2026-11-16", "Surcharge for the plans to work on")

	def post_october(self):
		self.september_posted_with_arrears()
		self.month_reading("2026-10-01", 3905)
		self.fpa("2026-10-01", 1.30)
		return self.post(self.make_run("2026-10-01", "2026-11-01"))

	def november(self):
		self.month_reading("2026-11-01", 4100)
		self.fpa("2026-11-01", 1.30)
		return self.bill(self.post(self.make_run("2026-11-01", "2026-11-14")))  # issued on 14-11, due 28-11

	def balances(self):
		return account.balances(self.conn)

	# ---- installment plans (WF-05, BIL-14)
	def plan(self, **kw):
		values = {"doctype": "Installment Plan", "connection": self.conn, "amount_to_split": 10_104, "down_payment": 2_000, "installments": 4,
		          "first_month": "2026-11-01", "remarks": "Agreed with the consumer on a visit", **kw}
		return frappe.get_doc(values).insert()

	def approved_plan(self, **kw):
		with today():
			plan = self.plan(**kw)
			act(plan, "Submit for Approval", BILLING_OFFICER)
			self.pay(2_000, TODAY, txn=frappe.generate_hash(length=8))  # the down payment
			act(plan, "Approve", BILLING_MANAGER)
		plan.reload()
		return plan

	def test_a_plan_shows_its_schedule(self):
		with today():
			plan = self.plan()
		self.assertEqual((plan.owed_now, plan.installment_amount, plan.plan_status, plan.workflow_state), (10_104, 2_026, "Not started", "Draft"))
		self.assertEqual([(r.number, str(r.billing_month), r.amount, r.status) for r in plan.schedule],
		                 [(1, "2026-11-01", 2_026, "Scheduled"), (2, "2026-12-01", 2_026, "Scheduled"), (3, "2027-01-01", 2_026, "Scheduled"), (4, "2027-02-01", 2_026, "Scheduled")])

	def test_the_terms_follow_the_societys_rules(self):
		with today():
			for bad, word in (({"installments": 1}, "2 to 6"), ({"installments": 7}, "2 to 6"), ({"down_payment": 500}, "at least 10%"),
			                  ({"down_payment": 10_104}, "less than"), ({"amount_to_split": 10_105}, "can't be for more"), ({"amount_to_split": 0}, "Enter the amount"),
			                  ({"first_month": "2026-10-01"}, "before the plan")):
				with self.assertRaises(frappe.ValidationError, msg=str(bad)) as cm:
					self.plan(**bad)
				self.assertIn(word, str(cm.exception))
			self.plan()
			with self.assertRaises(frappe.ValidationError) as cm:
				self.plan()
			self.assertIn("already an open plan", str(cm.exception))

	def unpaid_plan(self, **kw):
		"""Approved with nothing paid (v1.7.4: a plan runs from its approval)."""
		plan = self.plan(**kw)
		act(plan, "Submit for Approval", BILLING_OFFICER)
		act(plan, "Approve", BILLING_MANAGER)
		plan.reload()
		return plan

	def test_an_approved_plan_runs_at_once_and_the_bill_keeps_its_due_date(self):
		"""v1.7.4 (user, 2026-12-07): "installment transaction has nothing to do with due date". Owed 32,364; 8,104 is under the
		plan, so the revised bill asks for 24,260 (the down payment of 2,000 and the month's 22,260) by the bill's own due date."""
		from utility_billing.utility_billing import held  # noqa: PLC0415

		with today():
			plan = self.unpaid_plan()
			self.assertEqual((plan.docstatus, plan.plan_status), (1, "Active"))
			new = frappe.get_doc("Utility Bill", plan.revised_bill)
			self.assertEqual((new.installment_plan, new.plan_deferred, new.payable_within_due, new.revises, str(new.due_date)),
			                 (plan.name, 8_104, 24_260, self.october_bill.name, "2026-11-15"))
			self.assertEqual(new.reissue_reason, f"Installment plan {plan.name}")
			self.assertEqual(account.enquiry(self.conn)["amount_due"], 24_260)
			self.assertEqual(plans.active_plan(self.conn), plan.name)
			with self.assertRaises(frappe.ValidationError) as cm:
				held.hold_plan(self.conn, 100)
			self.assertIn("installment plan", str(cm.exception))
		self.assertFalse(frappe.get_meta("Installment Plan").has_field("offer_expires_on"))
		self.assertFalse(frappe.get_meta("Society").has_field("plan_offer_days"))

	def test_nothing_paid_the_plan_carries_on_and_the_unpaid_amount_is_arrears_on_the_next_bill(self):
		"""User, 2026-12-07: "unpaid amount with surcharge becomes arrear in the next billing cycle. installment plan will remain
		implemented as per approval. so the 1st installment will be charged in the upcoming billing run"."""
		with today():
			plan = self.unpaid_plan()
		nov = self.november()
		plan.reload()
		self.assertEqual((plan.plan_status, [r.status for r in plan.schedule]), ("Active", ["Billed", "Scheduled", "Scheduled", "Scheduled"]))
		self.assertEqual((nov.installment_due, nov.installment_no, nov.installment_plan), (2_026, 1, plan.name))
		info = account.enquiry(self.conn)
		# everything owed is asked for except the three installments still to come (6,078)
		self.assertEqual((info["bill"], info["amount_due"]), (nov.name, info["balance"] - 6_078))
		self.assertGreater(info["amount_due"], nov.current_amount + 2_026 + 24_000)  # October's 22,260 and the down payment are arrears now

	def test_a_plan_with_no_down_payment_runs_on_approval(self):
		frappe.db.set_value("Society", SOC, "min_down_payment_percent", 0)
		frappe.clear_document_cache("Society", SOC)
		with today():
			plan = self.unpaid_plan(down_payment=0)
		self.assertEqual(plan.plan_status, "Active")

	def test_a_billing_officer_cannot_approve_and_the_maker_cannot_either(self):
		with today():
			plan = self.plan()
			act(plan, "Submit for Approval", BILLING_MANAGER)
			self.pay(2_000, TODAY, txn="DP3")
			with self.assertRaises(Exception):
				act(plan, "Approve", BILLING_MANAGER)  # maker-checker
			with self.assertRaises(Exception):
				act(plan, "Approve", BILLING_OFFICER)

	def test_a_general_manager_approves_a_plan_the_billing_manager_made(self):
		"""v1.8.3: with no levels set for plans, a higher level may approve too, so a society with one Billing Manager isn't stuck
		when that manager made the plan (phone test, 2026-12-17). The maker still can't."""
		with today():
			plan = self.plan()
			act(plan, "Submit for Approval", BILLING_MANAGER)
			self.pay(2_000, TODAY, txn="DP-GM")
			with self.assertRaises(Exception):
				act(plan, "Approve", BILLING_MANAGER)  # maker-checker
			act(plan, "Approve", GENERAL_MANAGER)
		plan.reload()
		self.assertEqual(plan.workflow_state, "Approved")

	def test_the_waiting_plan_is_told_to_the_next_level_when_the_maker_is_the_only_one(self):
		"""v1.8.3: the lowest level with someone other than the maker is told."""
		with today():
			plan = self.plan()
		real = approval.users_with_role
		with patch.object(approval, "users_with_role", side_effect=lambda r: [BILLING_MANAGER] if r == "Billing Manager" else real(r)):
			with patch("frappe.desk.doctype.notification_log.notification_log.enqueue_create_notification") as tell:
				act(plan, "Submit for Approval", BILLING_MANAGER)
		told = {u for c in tell.call_args_list for u in c.args[0]}
		self.assertIn(GENERAL_MANAGER, told)
		self.assertNotIn(BILLING_MANAGER, told)

	def test_a_new_plan_starts_from_what_the_account_owes(self):
		"""v1.8.3: the form fills in the amount under the plan and the society's least down payment."""
		frappe.set_user(BILLING_OFFICER)
		try:
			start = plans.plan_start(self.conn)
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(start["owed"], 10_104)
		pct = frappe.db.get_value("Society", SOC, "min_down_payment_percent")
		self.assertEqual((start["min_down_payment_percent"], start["min_down_payment"]), (pct, round(10_104 * pct / 100, 2)))
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				plans.plan_start(self.conn)
		finally:
			frappe.set_user("Administrator")

	def test_each_bill_adds_one_installment_and_only_that_much_of_the_arrears_is_due(self):
		plan = self.approved_plan()
		self.pay(22_260, TODAY, txn="OCT")  # October's bill paid in full: only the plan's arrears are left
		nov = self.november()
		self.assertEqual((nov.installment_due, nov.installment_no, nov.installment_plan, nov.arrears, nov.plan_deferred), (2_026, 1, plan.name, 8_104, 6_078))
		self.assertEqual((nov.payable_within_due, nov.payable_after_due - nov.payable_within_due), (nov.current_amount + 2_026, nov.surcharge_amount))
		self.assertGreater(nov.arrears, nov.installment_due)  # the rest of the arrears isn't due yet
		row = frappe.get_doc("Installment Plan", plan.name).schedule[0]
		self.assertEqual((row.status, row.bill), ("Billed", nov.name))
		from utility_billing.utility_billing import bill_print

		html = bill_print.bill_html(nov.name)
		for text in ("Installment due with this bill", "Arrears under the installment plan (not yet due)", "6,078"):
			self.assertIn(text, html)

	def test_an_unpaid_bill_is_arrears_on_the_next_bill_beside_the_installment(self):
		"""v1.7.4: October's 22,260 wasn't paid. November's bill asks for it as arrears, with the first installment; only the three
		installments still to come (6,078) aren't due."""
		plan = self.approved_plan()
		nov = self.november()
		self.assertEqual((nov.installment_due, nov.installment_plan, nov.arrears, nov.plan_deferred), (2_026, plan.name, 30_364, 6_078))
		self.assertEqual(nov.payable_within_due, nov.current_amount + 22_260 + 2_026)
		from utility_billing.utility_billing import bill_print  # noqa: PLC0415

		html = bill_print.bill_html(nov.name)
		for text in ("22,260", "Installment due with this bill", "6,078"):
			self.assertIn(text, html)
		self.assertEqual(account.enquiry(self.conn)["amount_due"], nov.payable_within_due)

	def test_an_approved_plan_reissues_the_latest_bill_with_the_plans_arrears_not_yet_due(self):
		"""Increment 37 (user, 2026-11-20): the October bill is reissued. Owed 22,260 + 1,104 + 9,000 - 2,000 (down payment) = 30,364;
		8,104 of it is under the plan, so 22,260 is payable now."""
		plan = self.approved_plan()
		old, new = frappe.get_doc("Utility Bill", self.october_bill.name), frappe.get_doc("Utility Bill", plan.revised_bill)
		self.assertEqual((old.status, old.superseded_by), ("Superseded", new.name))
		self.assertEqual((new.revises, new.installment_plan, new.installment_due, new.plan_deferred, new.payable_within_due, new.other_since_issue,
		                  str(new.issue_date), str(new.due_date)), (old.name, plan.name, 0, 8_104, 22_260, 7_000, TODAY, "2026-11-15"))  # due date kept
		self.assertIn("Installment plan", new.reissue_reason)
		info = account.enquiry(self.conn)
		self.assertEqual((info["bill"], info["amount_due"], info["balance"]), (new.name, 22_260, 30_364))  # the down payment isn't counted twice
		from utility_billing.utility_billing import bill_print  # noqa: PLC0415

		self.assertIn("Less: arrears under the installment plan (not yet due)", bill_print.bill_html(new.name))
		nov = self.november()  # the next bill adds the first installment, as before
		self.assertEqual((nov.installment_due, nov.installment_no), (2_026, 1))

	def test_a_surcharge_already_charged_carries_over_and_is_not_charged_twice(self):
		"""Increment 40: the reissued bill keeps the bill's due date, so a surcharge already charged on it stands and carries over."""
		account.apply_surcharges(as_of="2026-11-16", society=SOC)  # October's (and September's) surcharge
		entry = frappe.db.get_value("Utility Bill", self.october_bill.name, "surcharge_entry")
		self.assertTrue(entry)
		plan = self.approved_plan()
		new = frappe.get_doc("Utility Bill", plan.revised_bill)
		self.assertEqual((new.surcharge_status, new.surcharge_entry, new.surcharge_amount, str(new.due_date)), ("Posted", entry, 0, "2026-11-15"))
		self.assertEqual(account.apply_surcharges(as_of="2026-11-20", society=SOC), 0)  # not charged again

	def test_the_counter_asks_for_the_bill_not_the_whole_balance(self):
		self.approved_plan()
		nov = self.november()
		info = account.enquiry(self.conn)
		self.assertEqual(info["amount_due"], nov.payable_within_due)
		self.assertGreater(info["balance"], info["amount_due"])
		self.pay(1_000, "2026-11-14", txn="PART")
		self.assertEqual(account.enquiry(self.conn)["amount_due"], nov.payable_within_due - 1_000)

	def test_a_paid_installment_is_marked_paid(self):
		plan = self.approved_plan()
		nov = self.november()
		self.pay(nov.payable_within_due, str(nov.issue_date), txn="FULL")
		self.assertEqual(plans.daily("2026-12-20", SOC), (1, 0))
		rows = {r.number: r.status for r in frappe.get_doc("Installment Plan", plan.name).schedule}
		self.assertEqual((rows[1], rows[2]), ("Paid", "Scheduled"))
		self.assertEqual(plans.active_plan(self.conn), plan.name)

	def test_a_missed_installment_is_marked_missed_and_the_plan_carries_on(self):
		"""v1.7.4 (user, 2026-12-07): "An approved installment plan will not be auto cancelled on non-payment"."""
		plan = self.approved_plan()
		self.november()
		self.assertEqual(plans.daily("2026-11-20", SOC), (0, 0))  # before the due date (28-11): nothing yet
		self.assertEqual(plans.daily("2026-12-20", SOC), (0, 1))
		plan.reload()
		self.assertEqual((plan.plan_status, [r.status for r in plan.schedule]), ("Active", ["Missed", "Scheduled", "Scheduled", "Scheduled"]))
		self.assertEqual(plans.active_plan(self.conn), plan.name)
		self.assertEqual(plans.installment_for(self.conn, "2026-12-01")[1].number, 2)  # the next bill carries the second installment
		self.assertEqual(plans.daily("2026-12-21", SOC), (0, 0))  # marked once

	# ---- Withdraw Installment Plan (v1.7.4)
	def withdrawal(self, plan, maker=BILLING_OFFICER, **kw):
		frappe.set_user(maker)
		try:
			return frappe.get_doc({"doctype": "Withdraw Installment Plan", "installment_plan": plan.name,
			                       "reason": "The consumer wants to clear the arrears now", **kw}).insert()
		finally:
			frappe.set_user("Administrator")

	def test_withdrawing_a_plan_needs_a_checker_and_the_rest_is_due_on_a_revised_bill(self):
		"""Owed 30,364 after the down payment; 8,104 was to come in four installments. Withdrawn, all of it is due on the bill, by the
		bill's own due date."""
		plan = self.approved_plan()
		with today():
			w = self.withdrawal(plan)
			self.assertEqual((w.deferred_amount, w.installments_left, w.bill, str(w.due_date), w.workflow_state, w.source, w.connection),
			                 (8_104, 4, plan.revised_bill, "2026-11-15", "Draft", "Office", self.conn))
			with self.assertRaises(frappe.ValidationError) as cm:
				self.withdrawal(plan)
			self.assertIn("already open", str(cm.exception))
			with self.assertRaises(frappe.ValidationError):
				frappe.get_doc({"doctype": "Withdraw Installment Plan", "installment_plan": plan.name, "reason": "no"}).insert()
			act(w, "Submit for Approval", BILLING_OFFICER)
			self.assertEqual(plans.active_plan(self.conn), plan.name)  # nothing happens before approval
			with self.assertRaises(Exception):
				act(w, "Approve", BILLING_OFFICER)
			act(w, "Approve", BILLING_MANAGER)
		w.reload()
		plan.reload()
		self.assertEqual((w.docstatus, plan.docstatus, plan.plan_status, {r.status for r in plan.schedule}), (1, 1, "Withdrawn", {"Cancelled"}))
		new = frappe.get_doc("Utility Bill", w.revised_bill)
		self.assertEqual((new.revises, new.plan_deferred, new.installment_plan, new.payable_within_due, str(new.due_date), str(new.issue_date)),
		                 (plan.revised_bill, 0, None, 30_364, "2026-11-15", TODAY))
		self.assertIn("withdrawn", new.reissue_reason)
		info = account.enquiry(self.conn)
		self.assertEqual((info["bill"], info["amount_due"], info["balance"]), (new.name, 30_364, 30_364))  # the ledger is untouched
		self.assertIsNone(plans.active_plan(self.conn))
		with self.assertRaises(frappe.ValidationError) as cm:
			self.withdrawal(plan)
		self.assertIn("Only a running installment plan", str(cm.exception))
		with self.assertRaises(frappe.ValidationError):
			w.cancel()
		nov = self.november()  # the next bill carries no installment and asks for all the arrears
		self.assertEqual((nov.installment_due, nov.installment_plan), (0, None))
		with today("2026-11-14"):
			self.plan(amount_to_split=1_000, down_payment=200, installments=2, first_month="2026-12-01")  # a new plan may be made

	def test_only_the_installments_still_to_come_are_withdrawn(self):
		plan = self.approved_plan()
		nov = self.november()
		with today("2026-11-16"):
			w = self.withdrawal(plan, maker=BILLING_MANAGER)
			self.assertEqual((w.deferred_amount, w.installments_left, w.bill), (6_078, 3, nov.name))
			act(w, "Submit for Approval", BILLING_MANAGER)
			with self.assertRaises(Exception):
				act(w, "Approve", BILLING_MANAGER)  # maker-checker
			act(w, "Approve", GENERAL_MANAGER)
		plan.reload()
		self.assertEqual((plan.plan_status, [r.status for r in plan.schedule]), ("Withdrawn", ["Billed", "Cancelled", "Cancelled", "Cancelled"]))
		info = account.enquiry(self.conn)
		self.assertEqual(info["amount_due"], info["balance"])
		self.assertEqual(plans.daily("2026-12-20", SOC), (0, 1))  # the installment already billed is still settled
		plan.reload()
		self.assertEqual((plan.plan_status, plan.schedule[0].status), ("Withdrawn", "Missed"))

	def test_a_resident_ends_the_plan_from_the_app_and_it_is_applied_at_once(self):
		"""User, 2026-12-07: "if a resident requests withdrawal from the app, System should auto withdraw remaining installment
		amount ... and the revised due amount should be available for payment on resident app and to all other payment channels"."""
		from utility_billing.api import v1  # noqa: PLC0415
		from utility_billing.utility_billing import planrequests, withdrawals  # noqa: PLC0415

		plan = self.approved_plan()
		v = planrequests.view(self.conn)
		self.assertEqual((v["plan"]["id"], v["plan"]["status"], v["plan"]["deferred"], v["plan"]["can_withdraw"], v["plan"]["pay_now"], v["plan"]["expires_on"], v["payable"]),
		                 (plan.name, "Active", 8_104, True, 0, "", 22_260))
		with today():
			w = withdrawals.resident_withdraw_plan(self.conn, None, source="App", app_id="APP-WIP-0001")
			again = withdrawals.resident_withdraw_plan(self.conn, None, source="App", app_id="APP-WIP-0001")
			self.assertEqual(again.name, w.name)  # sent twice, applied once
			with self.assertRaises(frappe.ValidationError) as cm:
				withdrawals.resident_withdraw_plan(self.conn, None, source="App", app_id="APP-WIP-0002")
			self.assertIn("no running installment plan", str(cm.exception))
			self.assertEqual(v1.accepted_amounts(v1.enquiry_for(self.conn), TODAY), {30_364.0})  # the bank channels take the revised amount
		w.reload()
		self.assertEqual((w.docstatus, w.workflow_state, w.source, w.deferred_amount, bool(w.revised_bill)), (1, "Approved", "App", 8_104, True))
		self.assertEqual(frappe.db.get_value("Installment Plan", plan.name, "plan_status"), "Withdrawn")
		v = planrequests.view(self.conn)
		self.assertEqual((v["plan"], v["payable"], account.payable_now(self.conn)), (None, 30_364, 30_364))
		self.assertEqual(frappe.db.count("Withdraw Installment Plan", {"installment_plan": plan.name}), 1)

	def test_an_extended_due_date_gives_more_time_to_pay_the_installment(self):
		self.approved_plan()
		nov = self.november()
		frappe.db.set_value("Utility Bill", nov.name, "extended_due_date", "2026-12-30")
		self.assertEqual(plans.daily("2026-12-20", SOC), (0, 0))  # still within the extended due date

	def test_a_plan_can_be_cancelled_by_a_general_manager_and_the_rest_is_cancelled(self):
		plan = self.approved_plan()
		act(plan, "Cancel", GENERAL_MANAGER)
		plan.reload()
		self.assertEqual((plan.docstatus, plan.plan_status), (2, "Cancelled"))
		self.assertEqual({r.status for r in plan.schedule}, {"Cancelled"})
		self.assertIsNone(plans.installment_for(self.conn, "2026-12-01"))

	def test_an_account_on_a_plan_is_left_out_of_recovery(self):
		s = frappe.get_doc("Society", SOC)
		s.defaulter_min_amount, s.defaulter_min_days = 5_000, 30
		s.save()
		self.assertIsNone(recovery.accounts(SOC, "2026-12-20")[0]["hold"])
		self.approved_plan()
		row = recovery.accounts(SOC, "2026-12-20")[0]
		self.assertEqual((row["hold"], row["next_stage"]), ("Installment plan active", None))

	def test_an_account_with_no_plan_is_billed_as_before(self):
		nov = self.november()
		self.assertEqual((nov.installment_due, nov.installment_no, nov.installment_plan), (0, 0, None))
		self.assertEqual(nov.payable_within_due, nov.current_amount + nov.arrears)

	# ---- write-offs (REC-09, WF-14)
	def writeoff(self, amount=9_500, **kw):
		return frappe.get_doc({"doctype": "Write Off", "connection": self.conn, "amount": amount, "reason_code": "IRRECOV", "resolution_no": "BR-2026-14",
		                       "resolution_date": "2026-11-10", "remarks": "Three notices and two visits; the consumer has left", **kw}).insert()

	def test_a_write_off_is_approved_by_a_general_manager_and_posts_arrears_first(self):
		wo = self.writeoff()
		self.assertEqual(wo.owed_now, 10_104)
		act(wo, "Submit for Approval", ACCOUNTS_OFFICER)
		with self.assertRaises(Exception) as cm:
			act(wo, "Approve", BILLING_MANAGER)  # the default level is a General Manager
		self.assertIn("General Manager", str(cm.exception))
		before = self.balances()
		act(wo, "Approve", GENERAL_MANAGER)
		wo.reload()
		e = frappe.get_doc("Customer Ledger Entry", wo.ledger_entry)
		self.assertEqual((wo.docstatus, e.entry_type, e.voucher_type, e.amount, e.d_arrears, e.d_surcharge), (1, "Write-off", "Write Off", -9_500, -1_104, -8_396))
		after = self.balances()
		self.assertEqual((after["arrears"], after["surcharge"], after["current"]), (0, before["surcharge"] - 8_396, before["current"]))

	def test_a_write_off_can_not_exceed_what_is_owed_and_needs_the_board_record(self):
		with self.assertRaises(frappe.ValidationError):
			self.writeoff(10_105)
		with self.assertRaises(frappe.ValidationError):
			self.writeoff(0)
		with self.assertRaises(frappe.ValidationError):
			self.writeoff(100, resolution_no="")
		with self.assertRaises(frappe.ValidationError):
			self.writeoff(100, remarks="none")
		with self.assertRaises(frappe.ValidationError):
			self.writeoff(100, reason_code="NON-PAY")

	def test_a_write_off_is_journaled_to_the_bad_debt_account(self):
		for code, name, kind in (("T-1200", "Customer receivables", "Receivable"), ("T-5200", "Bad debts", "Expense")):
			if not frappe.db.exists("Ledger Account", code):
				frappe.get_doc({"doctype": "Ledger Account", "account_code": code, "account_name": name, "account_type": kind}).insert()
		soc = frappe.get_doc("Society", SOC)
		soc.update({"receivables_account": "T-1200", "write_off_account": "T-5200"})
		soc.save()
		wo = self.writeoff()
		act(wo, "Submit for Approval", ACCOUNTS_OFFICER)
		act(wo, "Approve", GENERAL_MANAGER)
		wo.reload()
		self.assertEqual(sorted(gl.lines_for(wo.ledger_entry)), [("T-1200", 0, 9_500), ("T-5200", 9_500, 0)])
		soc.write_off_account = None
		soc.save()
		with self.assertRaises(gl.MissingAccount):
			gl.lines_for(wo.ledger_entry)

	def test_cancelling_a_write_off_brings_the_debt_back(self):
		wo = self.writeoff()
		before = self.balances()
		act(wo, "Submit for Approval", ACCOUNTS_OFFICER)
		act(wo, "Approve", GENERAL_MANAGER)
		act(wo, "Cancel", GENERAL_MANAGER)
		self.assertEqual(self.balances(), before)

	# ---- approval levels by amount (ACC-04, WF-04)
	def set_levels(self):
		s = frappe.get_doc("Society", SOC)
		s.set("approval_levels", [{"transaction": "Account Adjustment", "up_to_amount": 5_000, "approver_role": "Billing Manager"},
		                          {"transaction": "Account Adjustment", "up_to_amount": 15_000, "approver_role": "General Manager"},
		                          {"transaction": "Account Adjustment", "up_to_amount": 0, "approver_role": "Management"}])
		s.save()

	def waiver(self, amount, bucket="Surcharge"):
		return frappe.get_doc({"doctype": "Account Adjustment", "note_type": "Credit Note", "connection": self.conn, "bucket": bucket, "amount": amount,
		                       "reason_code": "SUR-WAIVE", "remarks": "Waived by management"}).insert()

	def test_without_levels_a_general_manager_approves_adjustments_as_before(self):
		doc = self.waiver(1_000)
		self.assertEqual(approval.required_roles(doc), ["General Manager"])
		act(doc, "Submit for Approval", BILLING_OFFICER)
		with self.assertRaises(Exception):
			act(doc, "Approve", BILLING_MANAGER)
		act(doc, "Approve", GENERAL_MANAGER)

	def test_a_small_surcharge_waiver_is_approved_by_a_billing_manager(self):
		self.set_levels()
		doc = self.waiver(3_000)
		self.assertEqual(approval.required_roles(doc), ["Billing Manager", "General Manager", "Management"])
		act(doc, "Submit for Approval", BILLING_OFFICER)
		act(doc, "Approve", BILLING_MANAGER)
		doc.reload()
		self.assertEqual((doc.docstatus, doc.approved_by), (1, BILLING_MANAGER))

	def test_a_bigger_waiver_needs_a_general_manager_and_a_huge_one_management(self):
		self.set_levels()
		mid = self.waiver(8_000)
		act(mid, "Submit for Approval", BILLING_OFFICER)
		with self.assertRaises(Exception) as cm:
			act(mid, "Approve", BILLING_MANAGER)
		self.assertIn("General Manager or a higher level", str(cm.exception))
		act(mid, "Approve", GENERAL_MANAGER)
		big = self.waiver(20_000, bucket="Current bill")
		self.assertEqual(approval.required_roles(big), ["Management"])
		act(big, "Submit for Approval", BILLING_OFFICER)
		for user in (BILLING_MANAGER, GENERAL_MANAGER):
			with self.assertRaises(Exception):
				act(big, "Approve", user)
		act(big, "Approve", MANAGEMENT)
		big.reload()
		self.assertEqual(big.docstatus, 1)

	def test_a_higher_level_may_approve_a_smaller_amount(self):
		self.set_levels()
		doc = self.waiver(3_000)
		act(doc, "Submit for Approval", BILLING_OFFICER)
		act(doc, "Approve", GENERAL_MANAGER)
		doc.reload()
		self.assertEqual(doc.approved_by, GENERAL_MANAGER)

	def test_levels_apply_to_write_offs_and_plans_too(self):
		s = frappe.get_doc("Society", SOC)
		s.set("approval_levels", [{"transaction": "Write Off", "up_to_amount": 2_000, "approver_role": "Billing Manager"},
		                          {"transaction": "Write Off", "up_to_amount": 0, "approver_role": "General Manager"}])
		s.save()
		self.assertEqual(approval.required_roles(self.writeoff(1_500)), ["Billing Manager", "General Manager"])
		self.assertEqual(approval.required_roles(frappe._dict(doctype="Installment Plan", society=SOC, amount_to_split=50_000)),
		                 ["Billing Manager", "General Manager", "Management"])  # v1.8.3: no levels for plans: a higher level may approve too

	# ---- approvals in sequence (ACC-04, gap 10)
	def in_turn(self):
		self.set_levels()
		frappe.db.set_value("Society", SOC, "approval_order", approval.IN_TURN)
		frappe.clear_document_cache("Society", SOC)

	def approve_as(self, doc, user):
		frappe.set_user(user)
		try:
			doc.reload()
			return approval.approve(doc)
		finally:
			frappe.set_user("Administrator")

	def test_in_turn_each_level_approves_before_the_next(self):
		self.in_turn()
		doc = self.waiver(20_000, bucket="Current bill")
		self.assertEqual(approval.level_chain(doc), ["Billing Manager", "General Manager", "Management"])
		act(doc, "Submit for Approval", BILLING_OFFICER)
		with self.assertRaises(frappe.PermissionError) as cm:
			act(doc, "Approve", MANAGEMENT)  # the top level can't jump the queue
		self.assertIn("level 1 (Billing Manager) is next", str(cm.exception))
		self.assertRaises(frappe.PermissionError, self.approve_as, doc, GENERAL_MANAGER)  # nor can level 2
		self.assertEqual(self.approve_as(doc, BILLING_MANAGER), {"level": 1, "next_role": "General Manager"})
		doc.reload()
		self.assertEqual((doc.workflow_state, doc.docstatus), ("Pending Approval", 0))
		self.assertEqual(self.approve_as(doc, GENERAL_MANAGER), {"level": 2, "next_role": "Management"})
		self.approve_as(doc, MANAGEMENT)  # the covering level: the workflow's Approve
		doc.reload()
		self.assertEqual((doc.workflow_state, doc.docstatus, doc.approved_by), ("Approved", 1, MANAGEMENT))
		self.assertEqual([(r.action, r.remarks, r.user) for r in doc.approval_log if r.action == approval.LEVEL_ACTION],
		                 [(approval.LEVEL_ACTION, "Billing Manager", BILLING_MANAGER), (approval.LEVEL_ACTION, "General Manager", GENERAL_MANAGER)])

	def test_in_turn_one_person_approves_one_level_and_small_amounts_take_one_step(self):
		from utility_billing.utility_billing.testing import BM_AND_GM

		self.in_turn()
		doc = self.waiver(8_000)
		self.assertEqual(approval.level_chain(doc), ["Billing Manager", "General Manager"])
		act(doc, "Submit for Approval", BILLING_OFFICER)
		self.approve_as(doc, BM_AND_GM)
		with self.assertRaises(frappe.PermissionError) as cm:
			act(doc, "Approve", BM_AND_GM)
		self.assertIn("earlier level", str(cm.exception))
		self.approve_as(doc, GENERAL_MANAGER)
		small = self.waiver(3_000, bucket="Current bill")  # the first waiver used up most of the surcharge
		self.assertIsNone(approval.level_chain(small))  # within level 1: one approval, as before
		act(small, "Submit for Approval", BILLING_OFFICER)
		act(small, "Approve", BILLING_MANAGER)
		small.reload()
		self.assertEqual(small.docstatus, 1)

	def test_in_turn_a_resubmission_starts_the_round_again_and_the_inbox_follows_the_turn(self):
		from utility_billing.utility_billing import access

		self.in_turn()
		doc = self.waiver(8_000)
		act(doc, "Submit for Approval", BILLING_OFFICER)

		def inbox(user):
			frappe.set_user(user)
			try:
				return [x["name"] for x in access.inbox()]
			finally:
				frappe.set_user("Administrator")

		self.assertIn(doc.name, inbox(BILLING_MANAGER))
		self.assertNotIn(doc.name, inbox(GENERAL_MANAGER))  # not their turn yet
		self.approve_as(doc, BILLING_MANAGER)
		self.assertNotIn(doc.name, inbox(BILLING_MANAGER))
		self.assertIn(doc.name, inbox(GENERAL_MANAGER))
		frappe.set_user(GENERAL_MANAGER)
		approval.set_rejection_reason(doc.doctype, doc.name, "Attach the board's letter")
		frappe.set_user("Administrator")
		act(doc, "Reject", GENERAL_MANAGER)
		act(doc, "Submit for Approval", BILLING_OFFICER)
		doc.reload()
		self.assertEqual(approval.level_state(doc)["next_role"], "Billing Manager")  # level 1 again
		frappe.set_user(GENERAL_MANAGER)
		out = access.bulk(frappe.as_json([{"doctype": doc.doctype, "name": doc.name}]), "Approve")
		frappe.set_user("Administrator")
		self.assertEqual(len(out["failed"]), 1)  # the inbox's bulk approve keeps the order too

	def test_the_level_table_is_checked(self):
		s = frappe.get_doc("Society", SOC)
		s.set("approval_levels", [{"transaction": "Refund", "up_to_amount": 1_000, "approver_role": "Billing Manager"}])
		s.save()  # a table with no top level is fine: an amount above every limit goes to the highest level
		doc = frappe._dict(doctype="Refund", society=SOC, amount=50_000)
		self.assertEqual(approval.required_roles(doc), ["Billing Manager"])

	# ---- register and menu
	def test_the_corrections_register_lists_plans_and_write_offs(self):
		with today():
			self.plan()
		self.writeoff()
		cols, data, *_ = mis.run("corrections_register", {"society": SOC, "from_date": "2026-01-01", "to_date": "2030-12-31"})
		self.assertEqual({"Installment plan", "Write-off"} <= {r["kind"] for r in data}, True)
		plan = [r for r in data if r["kind"] == "Installment plan"][0]
		self.assertEqual((plan["amount"], plan["detail"]), (10_104, "4 installments after a down payment of 2,000"))
		self.assertEqual([r["amount"] for r in data if r["kind"] == "Write-off"], [-9_500])
		cols, data, *_ = mis.run("pending_approvals", {"society": SOC, "transaction": "Write Off"})
		self.assertEqual({r["doctype"] for r in data}, set())  # a draft isn't waiting for approval yet

	def test_the_menu_has_the_new_screens(self):
		links = {i.link_to for i in frappe.get_doc("Sidebar", "Utility Management System").items}
		self.assertTrue({"Installment Plan", "Write Off"} <= links)
