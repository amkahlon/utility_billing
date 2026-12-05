// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// v1.4.1: picking the client and month fills in the active accounts the client's site reported for that month (still editable)
function fill_accounts(frm) {
	if (frm.doc.docstatus !== 0 || !frm.doc.client || !frm.doc.month) return;
	frappe.xcall("utility_billing.utility_billing.licensing.usage_for", { client: frm.doc.client, month: frm.doc.month }).then((r) => {
		if (!r || !r.usage) return;
		frm.set_value("usage", r.usage);
		frm.set_value("accounts", r.accounts);
	});
}

frappe.ui.form.on("Licence Invoice", {
	client: fill_accounts,
	month: fill_accounts,
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(__("Download PDF"), () =>
			window.open(`/api/method/utility_billing.utility_billing.licensing.download_invoice?name=${encodeURIComponent(frm.doc.name)}`));
		if (frm.doc.outstanding > 0) {
			frm.add_custom_button(__("Record Payment"), () => frappe.new_doc("Licence Payment", { client: frm.doc.client, amount: frm.doc.outstanding }));
		}
	},
});
