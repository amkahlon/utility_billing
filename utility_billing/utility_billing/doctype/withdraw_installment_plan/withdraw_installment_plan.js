// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Withdraw Installment Plan (v1.7.4): ends a running plan; the installments still to come are due on a revised bill.

frappe.ui.form.on("Withdraw Installment Plan", {
	setup(frm) {
		frm.set_query("installment_plan", () => ({ filters: { docstatus: 1, plan_status: "Active" } }));
	},

	refresh(frm) {
		utility_billing.setup_approval_form(frm);
		if (frm.doc.docstatus === 0 && !frm.is_new() && frm.doc.deferred_amount) {
			frm.dashboard.set_headline_alert(
				frm.doc.bill
					? __("On approval the plan ends: {0} installment(s) are cancelled and {1} is due again. Bill {2} is reissued with it; due date {3} (unchanged).", [
						frm.doc.installments_left, format_currency(frm.doc.deferred_amount), frm.doc.bill, frappe.datetime.str_to_user(frm.doc.due_date),
					])
					: __("On approval the plan ends and {0} is due again. The account has no posted bill, so no revised bill is issued.", [format_currency(frm.doc.deferred_amount)]),
				"orange"
			);
		}
		if (frm.doc.source && frm.doc.source !== "Office" && frm.doc.docstatus === 1) {
			frm.dashboard.set_headline_alert(__("Asked by the resident from the {0} and applied at once.", [__(frm.doc.source).toLowerCase()]), "blue");
		}
		if (frm.doc.installment_plan) {
			frm.add_custom_button(__("Installment Plan"), () => frappe.set_route("Form", "Installment Plan", frm.doc.installment_plan));
		}
		if (frm.doc.revised_bill) {
			frm.add_custom_button(__("Revised Bill"), () => frappe.set_route("Form", "Utility Bill", frm.doc.revised_bill));
		}
	},

	before_workflow_action(frm) {
		return utility_billing.before_workflow_action(frm);
	},
});
