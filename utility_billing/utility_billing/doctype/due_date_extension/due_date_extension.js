// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

frappe.ui.form.on("Due Date Extension", {
	setup(frm) {
		frm.set_query("reason_code", () => ({ filters: { applies_to: "Due Date Extension", enabled: 1 } }));
	},

	refresh(frm) {
		if (frm.is_new()) {
			frm.events.show_current(frm);
		}
		if (frm.doc.revised_bill) {
			frm.add_custom_button(__("Revised Bill"), () => frappe.set_route("Form", "Utility Bill", frm.doc.revised_bill));
		}
	},

	connection(frm) {
		frm.events.show_current(frm);
	},

	// one banner at a time: the one before is taken away (the visual check of v1.7.4 found two stacked)
	banner(frm, text) {
		frm.dashboard.clear_headline();
		frm.dashboard.set_headline(text);
	},

	// v1.7.4 (user, 2026-12-07): the current due date is on the form as soon as the account is chosen, with how far it can go
	show_current(frm) {
		const plain = __("The latest bill is reissued as a revised bill with the new due date; the surcharge follows the new date.");
		if (!frm.is_new()) return;
		if (!frm.doc.connection) {
			frm.set_value({ bill: null, old_due_date: null });
			frm.events.banner(frm, plain);
			return;
		}
		const account = frm.doc.connection;
		frappe.call({ method: "utility_billing.utility_billing.corrections.current_due_date", args: { connection: account } }).then((r) => {
			if (frm.doc.connection !== account) return;
			const v = r.message || {};
			frm.set_value({ bill: v.bill || null, old_due_date: v.due_date || null });
			if (!v.bill) {
				frm.events.banner(frm, __("This account has no posted bill, so there is no due date to extend."));
				return;
			}
			const d = frappe.datetime.str_to_user;
			frm.events.banner(frm, 
				v.latest > v.due_date
					? __("Current due date: {0} (bill {1}). You can extend it up to {2}.", [d(v.due_date), v.bill, d(v.latest)]) + " " + plain
					: __("Current due date: {0} (bill {1}). It is the last day you can give: a due date isn't extended past the end of its month.", [d(v.due_date), v.bill])
			);
			frm.set_df_property("new_due_date", "options", null);
			frm.fields_dict.new_due_date.datepicker && frm.fields_dict.new_due_date.datepicker.update({
				minDate: frappe.datetime.str_to_obj(frappe.datetime.add_days(v.due_date, 1)), maxDate: frappe.datetime.str_to_obj(v.latest),
			});
		});
	},
});
