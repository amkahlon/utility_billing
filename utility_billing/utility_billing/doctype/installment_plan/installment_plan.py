# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment Plan: arrears, surcharge and fees split into a down payment and monthly installments (FS-WF-05, FS-BIL-14, FS-CFG-18).

A Billing Officer, Billing Manager or Recovery Officer makes it; the approver the Society's levels name for its amount (default a
Billing Manager) approves it, and only once the down payment has been received. On approval the latest bill is reissued as a revised
bill with the arrears under the plan not yet due (increment 36). From the first month, each bill adds one installment; a missed
installment cancels the plan (see plans.py)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, getdate, nowdate

from utility_billing.utility_billing import approval, plans
from utility_billing.utility_billing.readings import month_start

DEFAULT_APPROVER = "Billing Manager"


class InstallmentPlan(Document):
	def validate(self):
		conn = frappe.db.get_value("Connection", self.connection, ["consumer_name", "society"], as_dict=True)
		self.consumer_name, self.society = conn.consumer_name, conn.society
		if self.docstatus == 0:
			self.check_terms()
		self.plan_title = f"{self.consumer_name or self.connection} · {cint(self.installments)} installments of Rs {flt(self.installment_amount):,.0f}"
		approval.validate_transition(self)

	def check_terms(self):
		soc = frappe.get_cached_doc("Society", self.society)
		self.created_on = self.created_on or nowdate()
		self.owed_now = round(plans.owed_arrears(self.connection), 2)
		self.amount_to_split = flt(self.amount_to_split, 2)
		self.down_payment = flt(self.down_payment, 2)
		n = cint(self.installments)
		if self.amount_to_split <= 0:
			frappe.throw(_("Enter the amount under the plan."))
		# The down payment, once received, is part of the plan but no longer owed (v1.7.2, found on staging: an offer saved, the
		# resident paid the down payment from the app, and the office could no longer submit the plan for approval).
		received = flt(self.down_payment) if not self.is_new() and flt(self.down_payment) > 0 and plans.down_payment_received(self) else 0
		if self.amount_to_split > self.owed_now + received + 0.005:
			frappe.throw(_("The account owes Rs {0} in arrears, surcharge and fees; the plan can't be for more than that.").format(f"{self.owed_now + received:,.2f}"))
		if not 2 <= n <= cint(soc.max_installments):
			frappe.throw(_("A plan has from 2 to {0} installments.").format(soc.max_installments))
		least = round(self.amount_to_split * flt(soc.min_down_payment_percent) / 100, 2)
		if not 0 <= self.down_payment < self.amount_to_split:
			frappe.throw(_("The down payment must be less than the amount under the plan."))
		if self.down_payment + 0.005 < least:
			frappe.throw(_("The society asks for a down payment of at least {0}% (Rs {1}).").format(f"{flt(soc.min_down_payment_percent):g}", f"{least:,.0f}"))
		other = frappe.db.get_value("Installment Plan", {"connection": self.connection, "name": ["!=", self.name], "docstatus": ["<", 2],
		                                                 "workflow_state": ["in", ["Draft", "Pending Approval", "Approved"]],
		                                                 "plan_status": ["in", list(plans.OPEN_STATES)]})
		if other:
			frappe.throw(_("{0} is already an open plan for this account.").format(other))
		self.first_month = month_start(self.first_month)
		if getdate(self.first_month) < getdate(self.created_on).replace(day=1):
			frappe.throw(_("The first installment can't be on a bill of a month before the plan was requested."))
		rows = plans.schedule(self.amount_to_split, self.down_payment, n, self.first_month)
		self.installment_amount = float(rows[0][2]) if rows else 0
		self.set("schedule", [{"number": no, "billing_month": month, "amount": float(amount), "status": "Scheduled"} for no, month, amount in rows])

	def before_submit(self):
		if approval.workflow_active(self.doctype) and self.workflow_state != approval.APPROVED:
			frappe.throw(_("An installment plan is approved through its workflow, not submitted directly."))
		# v1.7.2 (user, 2026-12-07): the plan is approved first and the consumer pays afterwards, against the revised bill
		received = flt(self.down_payment) if plans.down_payment_received(self) else 0
		if flt(self.amount_to_split) > plans.owed_arrears(self.connection) + received + 0.005:
			frappe.throw(_("The account no longer owes enough in arrears for this plan."))

	def on_update(self):
		approval.notify(self, DEFAULT_APPROVER)
		self.follow_request()

	def on_trash(self):
		from utility_billing.utility_billing import planrequests  # noqa: PLC0415

		planrequests.plan_gone(self)  # a draft deleted: the consumer's request waits again

	def follow_request(self):
		"""v1.7: a consumer's request for installments moves with the plan made for it."""
		from utility_billing.utility_billing import planrequests  # noqa: PLC0415

		planrequests.follow_plan(self)

	def on_submit(self):
		"""Approved (v1.7.2; user, 2026-12-07: "a revised bill will be available for consumer, all payment channels will accept
		payment due as per approval"). The latest bill is reissued at once with the arrears under the plan not yet due, so it
		asks for the down payment and the current bill, and every channel takes that amount. The plan starts when the down
		payment is received; not received within the society's days, the offer expires (plans.offers_daily)."""
		from utility_billing.utility_billing import corrections  # noqa: PLC0415

		waiting = flt(self.down_payment) > 0 and not plans.down_payment_received(self)
		self.db_set({"plan_status": plans.AWAITING if waiting else "Active",
		             "offer_expires_on": add_days(nowdate(), plans.offer_days(self.society)) if waiting else None})
		corrections.reissue_for_plan(self, nowdate())
		approval.notify(self, DEFAULT_APPROVER)
		self.follow_request()

	def before_cancel(self):
		# the bills that carried its installments, and the bill reissued for it, stay as they were issued (increment 37)
		self.ignore_linked_doctypes = ("Utility Bill",)

	def on_cancel(self):
		for row in self.schedule:  # in memory too: db_update_all below writes these rows back
			if row.status == "Scheduled":
				row.status = "Cancelled"
		self.plan_status = "Cancelled"
		approval.log(self, approval.APPROVED, approval.CANCELLED)
		self.db_update_all()
		self.follow_request()
