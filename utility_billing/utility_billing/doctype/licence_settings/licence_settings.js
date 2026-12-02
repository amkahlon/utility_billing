// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Licence Settings", {
	refresh(frm) {
		if (frm.doc.mode !== "A society's site" || !frm.doc.control_url) return;
		frm.add_custom_button(__("Send Last Month's Usage Now"), () =>
			frappe.xcall("utility_billing.utility_billing.licensing.send_now").then((r) => {
				frappe.show_alert({ message: r.accepted ? __("Accepted by the control site.") : __("Not accepted: see Last Error."), indicator: r.accepted ? "green" : "red" });
				frm.reload_doc();
			}));
		// the AI add-on (increment 78): the modules are read every day; this reads them now
		frm.add_custom_button(__("Read AI Modules Now"), () =>
			frappe.xcall("utility_billing.utility_billing.licensing.fetch_ai_now").then((r) => {
				frappe.show_alert({ message: r.received ? __("AI modules received.") : __("The control site didn't answer; the modules stay as they are."), indicator: r.received ? "green" : "orange" });
				frm.reload_doc();
			}));
	},
});
