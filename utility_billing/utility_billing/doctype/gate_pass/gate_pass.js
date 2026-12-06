// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Gate Pass (v1.6): the desk makes a pass for a house, and cancels one.
frappe.ui.form.on("Gate Pass", {
	onload(frm) {
		if (frm.is_new() && !frm.doc.valid_from) {
			frm.set_value("valid_from", frappe.datetime.now_datetime());
			frm.set_value("valid_to", frappe.datetime.add_days(frappe.datetime.now_datetime(), 1));
		}
	},
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.status === "Active") {
			frm.set_intro(__("Pass code {0}: the visitor tells it to the guard.", [`<b>${frappe.utils.escape_html(frm.doc.code)}</b>`]), "blue");
			frm.add_custom_button(__("Cancel Pass"), () => frappe.confirm(__("Cancel this pass? It will no longer open the gate."), () =>
				frappe.call({ method: "utility_billing.utility_billing.gate.cancel", args: { name: frm.doc.name }, freeze: true }).then(() => frm.reload_doc())));
		}
	},
});
