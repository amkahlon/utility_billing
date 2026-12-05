// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// v1.4.1: picking the client and month fills in the active accounts the client's site reported for that month (still editable).
// v1.4.3 (user: "1, 2 now"): a new invoice starts on last month, and a note under Active Accounts says where the number came from,
// or why nothing was filled in (the month isn't over, it's already invoiced, or no report has arrived).
function fill_accounts(frm) {
	if (frm.doc.docstatus !== 0 || !frm.doc.client || !frm.doc.month) return;
	frappe.xcall("utility_billing.utility_billing.licensing.usage_for", { client: frm.doc.client, month: frm.doc.month }).then((r) => {
		r = r || {};
		const month = moment(frm.doc.month).format("MMMM YYYY");
		if (r.usage) {
			frm.set_value("usage", r.usage);
			frm.set_value("accounts", r.accounts);
			frm._filled_accounts = r.accounts;
			note(frm, __("From the client's usage report for {0}; you may change it.", [month]));
			return;
		}
		// another month picked after a fill: the number filled for that month no longer applies
		if (frm.doc.usage) frm.set_value("usage", null);
		if (frm._filled_accounts !== undefined && frm.doc.accounts === frm._filled_accounts) frm.set_value("accounts", null);
		frm._filled_accounts = undefined;
		note(frm, r.note || "");
	});
}

function note(frm, text) {
	frm.set_df_property("accounts", "description", text);
}

frappe.ui.form.on("Licence Invoice", {
	onload(frm) {
		if (frm.is_new() && !frm.doc.month) {
			frm.set_value("month", frappe.datetime.add_months(frappe.datetime.month_start(), -1));  // the month normally invoiced
		}
	},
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
