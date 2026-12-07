# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.7.4 (user, 2026-12-07): an approved plan runs at once; nothing waits for the down payment and nothing expires. Plans approved
under v1.7.2 and still waiting become Active, their requests "Plan approved". An offer that had already expired was closed then:
it is shown as Cancelled."""

import frappe


def execute():
	for name in frappe.get_all("Installment Plan", filters={"docstatus": 1, "plan_status": "Awaiting down payment"}, pluck="name"):
		frappe.db.set_value("Installment Plan", name, "plan_status", "Active", update_modified=False)
		for req in frappe.get_all("Installment Request", filters={"installment_plan": name, "status": "Plan offered"}, pluck="name"):
			frappe.db.set_value("Installment Request", req, "status", "Plan approved", update_modified=False)
	frappe.db.sql("update `tabInstallment Plan` set plan_status = 'Cancelled' where plan_status = 'Expired'")
	frappe.db.sql("update `tabInstallment Request` set status = 'Declined' where status = 'Plan offered'")
