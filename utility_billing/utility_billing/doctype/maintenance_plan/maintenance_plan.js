// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Maintenance Plan (v1.5, FS-AST-02).
frappe.ui.form.on("Maintenance Plan", {
	setup(frm) {
		const mine = () => ({ filters: { society: frm.doc.society } });
		frm.set_query("asset", mine);
		frm.set_query("department", mine);
		frm.set_query("team", () => ({ filters: { society: frm.doc.society, enabled: 1, ...(frm.doc.department ? { department: frm.doc.department } : {}) } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Its Jobs"), () => frappe.set_route("List", "Field Job", { maintenance_plan: frm.doc.name }));
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		if (can && frm.doc.enabled) {
			frm.add_custom_button(__("Make Due Jobs Now"), () => frappe.call({ method: "utility_billing.utility_billing.maintenance.make_jobs_now",
				args: { plan: frm.doc.name }, freeze: true }).then((r) => {
				const n = ((r.message || {}).made || []).length;
				frappe.show_alert({ message: n ? __("{0} jobs made.", [n]) : __("Nothing is due yet, or its job is already in the field."), indicator: n ? "green" : "blue" });
			}));
		}
	},
});
