# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Withdraw Deferred Amount (v1.7.4). User, 2026-12-07: "For canceling of deferred amount transaction, (by court orders or society
itself) should also have a transaction 'withdraw Deferred Amount'. partial withdrawal should also be allowed (for recovery
purpose)"; "with a court order or society held can be partially withdrwan for payment purpose. revised bill will be issued";
"Maker and checker".

One person makes it with a reason; a Billing Manager or General Manager other than the maker approves it. On approval
(held.withdraw) the amount, all or part of a Held Amount, comes back into the arrears and the latest bill is reissued at once
asking for it, keeping its due date; the rest stays held. Asked by the resident from the app or the portal, it is applied at once
with no checker; see withdrawals.py."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from utility_billing.utility_billing import approval, withdrawals

APPROVER_ROLE = "Billing Manager"


class WithdrawDeferredAmount(Document):
	def validate(self):
		if not self.held_amount:
			frappe.throw(_("Choose the held amount."))
		if len((self.reason or "").strip()) < 5:
			frappe.throw(_("Say why the amount is withdrawn (at least 5 characters)."))
		other = frappe.db.get_value("Withdraw Deferred Amount", {"held_amount": self.held_amount, "name": ["!=", self.name or ""], "docstatus": 0,
		                                                         "workflow_state": ["in", [approval.DRAFT, approval.PENDING, approval.REJECTED]]})
		if other:
			frappe.throw(_("{0} is already open for held amount {1}: finish it first.").format(other, self.held_amount))
		if self.docstatus == 0:
			withdrawals.fill_held_preview(self)
		self.withdrawal_title = f"{self.connection} · Rs {flt(self.amount):,.0f} · {self.held_amount}"
		approval.validate_transition(self)

	def before_submit(self):
		if approval.workflow_active(self.doctype) and self.workflow_state != approval.APPROVED:
			frappe.throw(_("A withdrawal of a held amount is approved through its workflow, not submitted directly."))

	def on_update(self):
		approval.notify(self, APPROVER_ROLE)

	def on_submit(self):
		self.apply()
		approval.notify(self, APPROVER_ROLE)

	def apply(self):
		withdrawals.apply_held(self)

	def before_cancel(self):
		frappe.throw(_("A withdrawal of a held amount isn't undone. Place a new hold if the amount must be set aside again."))
