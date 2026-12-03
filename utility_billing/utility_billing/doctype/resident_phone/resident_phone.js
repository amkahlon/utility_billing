// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Resident Phone", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.status === "Active" && utility_billing.can("complaints.desk")) {
			frm.add_custom_button(__("Block This Phone"), () => frappe.confirm(__("Block this phone? It is signed out at once and can't sign in again."),
				() => frappe.call({ method: "utility_billing.utility_billing.residents.block_phone", args: { name: frm.doc.name } }).then(() => frm.reload_doc())));
		}
	},
});
