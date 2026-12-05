// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Licence Settings", {
	refresh(frm) {
		// v1.4.1: on the control site this page holds only how SoftVerx's own invoices are issued; the clients' modules are on the
		// Clients page. On a society's site connected to the control site, its modules come from there and can't be changed here.
		if (frm.doc.mode === "The SoftVerx control site") frm.page.set_title(__("SoftVerx Invoice Settings"));
		frm.set_df_property("ai_modules", "read_only", frm.doc.mode === "A society's site" && frm.doc.control_url ? 1 : 0);
		if (frm.doc.mode !== "A society's site" || !frm.doc.control_url) return;
		frm.add_custom_button(__("Send Last Month's Usage Now"), () =>
			frappe.xcall("utility_billing.utility_billing.licensing.send_now").then((r) => {
				frappe.show_alert({ message: r.accepted ? __("Accepted by the control site.") : __("Not accepted: see Last Error."), indicator: r.accepted ? "green" : "red" });
				frm.reload_doc();
			}));
		// the AI add-on (increment 78): the modules are read every day; this reads them now
		frm.add_custom_button(__("Read AI Add-on Now"), () =>
			frappe.xcall("utility_billing.utility_billing.licensing.fetch_ai_now").then((r) => {
				frappe.show_alert({ message: r.received ? __("AI Add-on received.") : __("The control site didn't answer; the AI Add-on stays as it is."), indicator: r.received ? "green" : "orange" });
				frm.reload_doc();
			}));
	},
});
