// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Complaint Department list: the society's starting list of departments and complaint types in one step (increment 87).
frappe.listview_settings["Complaint Department"] = {
	onload(listview) {
		if (!((frappe.boot.ub_rights || []).includes("complaints.setup") || frappe.user.has_role("System Manager"))) return;
		listview.page.add_inner_button(__("Create the Starting List"), () => {
			frappe.prompt([{ fieldname: "society", fieldtype: "Link", label: __("Society"), options: "Society", reqd: 1,
			                 default: frappe.defaults.get_user_default("Society") }], (v) => {
				frappe.call({ method: "utility_billing.utility_billing.complaints.create_starting_list", args: v, freeze: true }).then((r) => {
					const m = r.message || {};
					frappe.msgprint(__("{0} departments and {1} complaint types were added. Change or switch off any of them, then give each department its supervisor and teams.", [m.departments || 0, m.types || 0]));
					listview.refresh();
				});
			}, __("Create the starting list"), __("Create"));
		});
	},
};
