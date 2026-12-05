// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Store Part (v1.5, FS-AST-05): stock moves through receipts, issues and adjustments.
frappe.ui.form.on("Store Part", {
	refresh(frm) {
		if (frm.is_new()) return;
		const move = (kind) => frappe.new_doc("Store Part Movement", { part: frm.doc.name, movement_type: kind });
		frm.add_custom_button(__("Receive"), () => move("Received")).addClass("btn-primary");
		frm.add_custom_button(__("Issue"), () => move("Issued"));
		frm.add_custom_button(__("Adjust"), () => move("Adjusted"), __("More"));
		frm.add_custom_button(__("Movements"), () => frappe.set_route("List", "Store Part Movement", { part: frm.doc.name }), __("More"));
		if (frm.doc.reorder_level && frm.doc.stock_qty <= frm.doc.reorder_level) frm.set_intro(__("At or below the reorder level."), "orange");
	},
});
