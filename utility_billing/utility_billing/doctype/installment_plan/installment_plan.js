// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

frappe.ui.form.on("Installment Plan", {
	setup(frm) {
		if (frm.is_new() && !frm.doc.first_month) {
			frm.set_value("first_month", frappe.datetime.add_months(frappe.datetime.month_start(), 1));
		}
	},

	onload(frm) {
		if (frm.is_new() && frm.doc.connection) frm.events.fill_terms(frm);
	},

	connection(frm) {
		frm.events.fill_terms(frm, true);
	},

	// v1.8.3: the amount under the plan is what the account owes in arrears, surcharge and fees, and the down payment starts at the
	// society's least; both can be changed (phone test, 2026-12-17)
	fill_terms(frm, changed) {
		if (!frm.is_new() || !frm.doc.connection) return;
		frappe.call({ method: "utility_billing.utility_billing.plans.plan_start", args: { connection: frm.doc.connection } }).then((r) => {
			const t = r.message || {};
			if (changed || !flt(frm.doc.amount_to_split)) frm.set_value("amount_to_split", t.owed);
			if (changed || !flt(frm.doc.down_payment)) frm.set_value("down_payment", t.min_down_payment);
		});
	},

	refresh(frm) {
		frm.events.withdraw_button(frm);
		utility_billing.setup_approval_form(frm);
		if (frm.doc.revised_bill) {
			frm.add_custom_button(__("Revised Bill"), () => frappe.set_route("Form", "Utility Bill", frm.doc.revised_bill));
		}
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frm.dashboard.set_headline_alert(
				__("The account owes {0} in arrears, surcharge and fees. Down payment {1}, then {2} installments of {3}. Save to refresh after changing the terms.", [
					format_currency(frm.doc.owed_now), format_currency(frm.doc.down_payment), frm.doc.installments, format_currency(frm.doc.installment_amount),
				]),
				"blue"
			);
		}
		if (frm.doc.docstatus === 1) {
			const s = frm.doc.plan_status;
			frm.dashboard.set_headline_alert(
				s === "Active" ? __("Active: each coming bill adds one installment. An amount not paid becomes arrears with the surcharge on the next bill; the plan carries on. To end it early, use Withdraw Installment Plan.")
					: s === "Withdrawn" ? __("Withdrawn: the remaining installments were cancelled and the amount is due on the revised bill.")
					: __("Plan status: {0}", [__(s)]),
				s === "Active" ? "green" : s === "Defaulted" ? "red" : "gray"
			);
		}
	},

	// v1.7.4: a running plan ends early only by its own transaction
	withdraw_button(frm) {
		if (frm.doc.docstatus === 1 && frm.doc.plan_status === "Active" && frappe.model.can_create("Withdraw Installment Plan")) {
			frm.add_custom_button(__("Withdraw Plan"), () => frappe.new_doc("Withdraw Installment Plan", { installment_plan: frm.doc.name }));
		}
	},

	before_workflow_action(frm) {
		return utility_billing.before_workflow_action(frm);
	},
});
