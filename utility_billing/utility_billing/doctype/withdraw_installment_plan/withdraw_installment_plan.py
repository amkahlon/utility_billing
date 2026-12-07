# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Withdraw Installment Plan (v1.7.4). User, 2026-12-07: "An approved installment plan will not be auto cancelled on non-payment, it
can be canceled with 'withdraw installment plan' transaction"; "partial withdrawl of installment is not allowed"; "Revised bill
now"; "Maker and checker".

One person makes it with a reason; a Billing Manager or General Manager other than the maker approves it. On approval
(plans.withdraw) the installments still to come are cancelled, the plan is Withdrawn and the latest bill is reissued at once asking
for that amount, keeping its due date. Asked by the resident from the app or the portal, it is applied at once with no checker
(user, 2026-12-07: "System should auto withdraw remaining installment amount"); see withdrawals.py."""

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import approval, withdrawals

APPROVER_ROLE = "Billing Manager"


class WithdrawInstallmentPlan(Document):
	def validate(self):
		if not self.installment_plan:
			frappe.throw(_("Choose the installment plan."))
		if len((self.reason or "").strip()) < 5:
			frappe.throw(_("Say why the plan is withdrawn (at least 5 characters)."))
		other = frappe.db.get_value("Withdraw Installment Plan", {"installment_plan": self.installment_plan, "name": ["!=", self.name or ""], "docstatus": 0,
		                                                          "workflow_state": ["in", [approval.DRAFT, approval.PENDING, approval.REJECTED]]})
		if other:
			frappe.throw(_("{0} is already open for plan {1}: finish it first.").format(other, self.installment_plan))
		if self.docstatus == 0:
			withdrawals.fill_plan_preview(self)
		self.withdrawal_title = f"{self.connection} · {self.installment_plan} · Rs {frappe.utils.flt(self.deferred_amount):,.0f}"
		approval.validate_transition(self)

	def before_submit(self):
		if approval.workflow_active(self.doctype) and self.workflow_state != approval.APPROVED:
			frappe.throw(_("A plan withdrawal is approved through its workflow, not submitted directly."))

	def on_update(self):
		approval.notify(self, APPROVER_ROLE)

	def on_submit(self):
		self.apply()
		approval.notify(self, APPROVER_ROLE)

	def apply(self):
		withdrawals.apply_plan(self)

	def before_cancel(self):
		frappe.throw(_("A plan withdrawal isn't undone. Make a new installment plan if the consumer needs one."))
