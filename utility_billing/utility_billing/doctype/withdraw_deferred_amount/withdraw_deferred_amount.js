// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Withdraw Deferred Amount (v1.7.4): all or part of an amount on hold becomes payable on a revised bill.

frappe.ui.form.on("Withdraw Deferred Amount", {
	setup(frm) {
		frm.set_query("held_amount", () => ({ filters: { status: "Held" } }));
	},

	held_amount(frm) {
		if (!frm.doc.held_amount) return;
		frappe.db.get_value("Held Amount", frm.doc.held_amount, ["amount", "connection", "consumer_name", "hold_type", "court_order"]).then((r) => {
			const v = r.message || {};
			frm.set_value({ held_now: v.amount, connection: v.connection, consumer_name: v.consumer_name, hold_type: v.hold_type, court_order: v.court_order });
			if (!frm.doc.amount) frm.set_value("amount", v.amount);
		});
	},

	refresh(frm) {
		utility_billing.setup_approval_form(frm);
		if (frm.is_new() && frm.doc.held_amount && !frm.doc.held_now) frm.trigger("held_amount");
		if (frm.doc.docstatus === 0 && !frm.is_new() && frm.doc.amount) {
			const rest = frm.doc.remaining_held ? __("{0} stays on hold.", [format_currency(frm.doc.remaining_held)]) : __("Nothing stays on hold.");
			frm.dashboard.set_headline_alert(
				(frm.doc.bill
					? __("On approval {0} is due again and bill {1} is reissued with it; due date {2} (unchanged).", [
						format_currency(frm.doc.amount), frm.doc.bill, frappe.datetime.str_to_user(frm.doc.due_date),
					])
					: __("On approval {0} is due again. The account has no posted bill, so no revised bill is issued.", [format_currency(frm.doc.amount)])) + " " + rest,
				"orange"
			);
		}
		if (frm.doc.source && frm.doc.source !== "Office" && frm.doc.docstatus === 1) {
			frm.dashboard.set_headline_alert(__("Asked by the resident from the {0} and applied at once.", [__(frm.doc.source).toLowerCase()]), "blue");
		}
		if (frm.doc.held_amount) {
			frm.add_custom_button(__("Held Amount"), () => frappe.set_route("Form", "Held Amount", frm.doc.held_amount));
		}
		if (frm.doc.revised_bill) {
			frm.add_custom_button(__("Revised Bill"), () => frappe.set_route("Form", "Utility Bill", frm.doc.revised_bill));
		}
	},

	before_workflow_action(frm) {
		return utility_billing.before_workflow_action(frm);
	},
});
