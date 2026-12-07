# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Tests for v1.7's payment rule (user, 2026-12-06: "partial payment must not be allowed, if a consumer needs to pay partial
payment, he should get installments and the bill be revised, app and payment channels would be updated with latest payable"):
one figure for what is payable now, full payment only at every door, and the consumer's request for installments.

House N 2308 as in test_arrangements: after the October bill it owes 22,260 for the month, 1,104 in arrears and 9,000 of
surcharge (32,364 in all). The other test modules post any amount to study the ledger; here the product's rule is on."""

import frappe

from utility_billing.api import resident_v1, v1
from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import account, onlinepay, planrequests
from utility_billing.utility_billing.test_arrangements import TODAY, today
from utility_billing.utility_billing.test_billing import BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, act

OWED = 32_364


class IntegrationTestFullPayment(BillingCase):
	def setUp(self):
		super().setUp()
		create_default_reason_codes()
		self.september_posted_with_arrears()
		self.month_reading("2026-10-01", 3905)
		self.fpa("2026-10-01", 1.30)
		self.october_bill = self.bill(self.post(self.make_run("2026-10-01", "2026-11-01")))
		account.post(self.conn, "Surcharge", {"surcharge": 9_000}, "Utility Bill", self.october_bill.name, "2026-11-16", "Surcharge for the plans to work on")
		frappe.flags.full_payment_rule = True  # from here on, the product's rule

	def tearDown(self):
		frappe.flags.full_payment_rule = False
		super().tearDown()

	def plan(self, **kw):
		return frappe.get_doc({"doctype": "Installment Plan", "connection": self.conn, "amount_to_split": 10_104, "down_payment": 2_000, "installments": 4,
		                       "first_month": "2026-11-01", "remarks": "Agreed with the consumer", **kw}).insert()

	def refused(self, fn, *args, **kw):
		with self.assertRaises(frappe.ValidationError) as cm:
			fn(*args, **kw)
		self.assertIn("Part payments aren't accepted", str(cm.exception))

	# ---- one figure
	def test_payable_now_is_the_whole_balance_and_follows_a_new_charge(self):
		self.assertEqual(account.payable_now(self.conn), OWED)
		self.assertEqual(account.full_amounts(self.conn), [OWED])
		account.post(self.conn, "Surcharge", {"surcharge": 500}, "Utility Bill", self.october_bill.name, "2026-11-17", "One more charge")
		self.assertEqual(account.payable_now(self.conn), OWED + 500)
		self.assertEqual(account.payable_now(frappe.db.get_value("Connection", self.conn, "reference_no")), OWED + 500)

	def test_the_home_screen_says_why_the_figure_differs_from_the_bill(self):
		self.assertEqual(resident_v1._due_now(0, 3_297, False, 0), {"amount": 0, "why": "nothing", "down_payment": 0})
		self.assertEqual(resident_v1._due_now(3_297, 3_297, False, 0)["why"], "bill")
		self.assertEqual(resident_v1._due_now(500, 3_297, False, 0)["why"], "changed")  # staging, 2026-12-06: a fee after a paid bill
		self.assertEqual(resident_v1._due_now(5_000, 12_000, True, 0)["why"], "plan")
		self.assertEqual(resident_v1._due_now(OWED, 0, False, 2_000)["down_payment"], 2_000)

	# ---- full payment only
	def test_a_part_payment_is_refused_and_the_full_amount_is_taken(self):
		self.refused(self.pay, 1_000, TODAY)
		self.refused(self.pay, OWED - 1, TODAY)
		self.pay(OWED, TODAY)
		self.assertEqual(account.balance(self.conn), 0)

	def test_the_old_switches_open_nothing(self):
		frappe.db.set_value("Society", self.society_name(), {"allow_part_payment": 1, "online_other_amount": 1, "online_minimum": 100})
		frappe.clear_document_cache("Society", self.society_name())
		self.refused(self.pay, 1_000, TODAY)
		self.assertEqual((onlinepay.options(self.society_name(), OWED)["other_amount"], onlinepay.options(self.society_name(), OWED)["minimum"]), (False, 0))
		self.assertFalse(v1._part_payments(frappe._dict(partial_payments=1)))

	def society_name(self):
		return frappe.db.get_value("Connection", self.conn, "society")

	def test_money_a_bank_already_took_posts_with_a_note_for_the_office(self):
		r = frappe.get_doc({"doctype": "Payment Receipt", "reference_no": self.conn, "payment_channel": "Bank / Channel", "payment_date": TODAY,
		                    "amount": 1_000, "mode": "Bank Transfer", "channel_txn_id": "SETTLE-1"})
		r.flags.money_taken = True
		r.insert()
		r.submit()
		self.assertEqual(account.balance(self.conn), OWED - 1_000)
		notes = frappe.get_all("Comment", filters={"reference_doctype": "Payment Receipt", "reference_name": r.name, "comment_type": "Info"}, pluck="content")
		self.assertTrue(any("Less than the amount due (Rs 32,364.00)" in n for n in notes), notes)

	def test_a_channel_takes_the_amount_due_or_the_printed_amount_when_it_is_no_less(self):
		e = v1.enquiry_for(self.conn)
		self.assertEqual(v1.accepted_amounts(e, TODAY), {float(OWED)})  # the bill's printed amount is less than what is owed now: a part payment
		self.pay(OWED, TODAY)
		e = v1.enquiry_for(self.conn)
		self.assertEqual(e["amount_due"], 0)  # the channel's enquiry shows nothing to pay
		# paying the printed amount again would be an overpayment: that is the overpayment rule's to decide, as before
		self.assertEqual(v1.accepted_amounts(e, TODAY), {23_364.0})

	# ---- the down payment starts a plan
	def test_the_down_payment_of_a_waiting_plan_is_the_one_smaller_amount(self):
		with today():
			plan = self.plan()
			act(plan, "Submit for Approval", BILLING_OFFICER)
			self.assertEqual(account.pending_down_payment(self.conn), 2_000)
			self.assertEqual(account.full_amounts(self.conn), [OWED, 2_000])
			self.assertIn(2_000.0, v1.accepted_amounts(v1.enquiry_for(self.conn), TODAY))
			self.refused(self.pay, 1_999, TODAY)
			self.pay(2_000, TODAY)
			self.assertEqual(account.pending_down_payment(self.conn), 0)  # received: no second one
			self.refused(self.pay, 2_000, TODAY)
			act(plan, "Approve", BILLING_MANAGER)
		# the bill was reissued for the plan: what is payable now is its figure, not the whole balance
		due = account.payable_now(self.conn)
		self.assertLess(due, account.balance(self.conn))
		self.assertGreater(due, 0)
		self.refused(self.pay, due - 1, TODAY)
		self.pay(due, TODAY)
		self.assertEqual(account.payable_now(self.conn), 0)
		self.assertGreater(account.balance(self.conn), 0)  # the rest of the plan isn't due yet

	def test_the_office_submits_after_the_resident_paid_the_down_payment(self):
		"""v1.7.2 (staging, 2026-12-07): the office saves the offer, the resident pays the down payment from the app, and only then
		is the plan submitted and approved. The amount under the plan still includes the down payment that is no longer owed."""
		with today():
			with self.assertRaises(frappe.ValidationError):  # before a down payment, never more than what is owed
				self.plan(amount_to_split=10_104 + 1)
			plan = self.plan()
			self.pay(2_000, TODAY)
			plan.reload()
			plan.remarks = "Edited after the down payment"
			plan.save()  # still a draft: may be edited
			act(plan, "Submit for Approval", BILLING_OFFICER)
			act(plan, "Approve", BILLING_MANAGER)
		plan.reload()
		self.assertEqual((plan.docstatus, plan.plan_status), (1, "Active"))

	# ---- the consumer asks
	def test_a_consumer_asks_and_the_request_follows_the_plan(self):
		self.assertIsNone(planrequests.why_not(self.conn))
		req = planrequests.ask(self.conn, months=4, note="Lost my job in October", source="App", app_id="APP-REQ-0001")
		self.assertEqual((req.status, req.owed_arrears, req.months_wanted, req.source), ("Open", 10_104, 4, "App"))
		self.assertIn("already asked", planrequests.why_not(self.conn))
		self.assertRaises(frappe.ValidationError, planrequests.ask, self.conn)
		v = planrequests.view(self.conn)
		self.assertEqual((v["can_ask"], v["request"]["status"], v["plan"], v["owed_arrears"]), (False, "Open", None, 10_104))
		with today():
			plan = self.plan()
			req.reload()
			self.assertEqual((req.status, req.installment_plan), ("Plan offered", plan.name))
			v = planrequests.view(self.conn)
			self.assertEqual((v["plan"]["status"], v["plan"]["down_payment"], v["plan"]["down_payment_paid"], v["plan"]["installments"], v["plan"]["installment_amount"]),
			                 ("Offered", 2_000, False, 4, 2_026))
			act(plan, "Submit for Approval", BILLING_OFFICER)
			self.pay(2_000, TODAY)
			self.assertTrue(planrequests.view(self.conn)["plan"]["down_payment_paid"])
			act(plan, "Approve", BILLING_MANAGER)
		req.reload()
		self.assertEqual(req.status, "Plan approved")
		v = planrequests.view(self.conn)
		self.assertEqual((v["plan"]["status"], len(v["plan"]["schedule"]), v["can_ask"]), ("Active", 4, False))
		self.assertIn("already has an installment plan", v["reason"])

	def test_the_office_declines_with_a_reply_and_the_consumer_may_ask_again(self):
		req = planrequests.ask(self.conn)
		self.assertRaises(frappe.ValidationError, planrequests.decline, req.name, " ")
		planrequests.decline(req.name, "Two plans were broken this year")
		req.reload()
		self.assertEqual((req.status, req.reply), ("Declined", "Two plans were broken this year"))
		self.assertRaises(frappe.ValidationError, planrequests.decline, req.name, "again")
		v = planrequests.view(self.conn)
		self.assertEqual((v["can_ask"], v["request"]["status"], v["request"]["reply"]), (True, "Declined", "Two plans were broken this year"))

	def test_installments_are_for_arrears_only(self):
		self.pay(OWED, TODAY)
		self.assertIn("Installments are for arrears", planrequests.why_not(self.conn))
		self.assertRaises(frappe.ValidationError, planrequests.ask, self.conn)

	def test_an_offer_taken_back_reopens_the_request(self):
		req = planrequests.ask(self.conn)
		with today():
			plan = self.plan()
		req.reload()
		self.assertEqual(req.status, "Plan offered")
		frappe.delete_doc("Installment Plan", plan.name, force=True)
		self.assertIsNone(planrequests.open_plan(self.conn))
		req.reload()
		self.assertEqual((req.status, req.installment_plan), ("Open", None))
