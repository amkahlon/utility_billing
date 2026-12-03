// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Resident", {
	refresh(frm) {
		frm.disable_save();
		frm.set_intro(__("An account in the resident app. The resident changes their name, mobile number, PIN and notices in the app; their houses and phones are listed below."), "blue");
		if (frm.doc.status === "Active" && utility_billing.can("complaints.desk")) {
			frm.add_custom_button(__("Block the Account"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Data", label: __("Why"), reqd: 1 }],
				(v) => frappe.call({ method: "utility_billing.utility_billing.residents.block_resident", args: { name: frm.doc.name, reason: v.reason } }).then(() => frm.reload_doc()),
				__("Block this app account and all its phones"), __("Block")), __("More"));
		}
	},
});
