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
		if (!frm.is_new()) frm.add_custom_button(__("Its Jobs"), () => frappe.set_route("List", "Field Job", { maintenance_plan: frm.doc.name }));
	},
});
