// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Online Payment (v1.6): read-only; a paid one can be refunded through its provider (PAY-10).
frappe.ui.form.on("Online Payment", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.message) frm.dashboard.add_comment(frappe.utils.escape_html(frm.doc.message), frm.doc.status === "Paid" ? "green" : "yellow", true);
		if (frm.doc.status !== "Paid") return;
		frm.add_custom_button(__("Refund"), () => frappe.prompt([
			{ fieldname: "reason_code", label: __("Reason"), fieldtype: "Link", options: "Reason Code", reqd: 1,
			  get_query: () => ({ filters: { category: "Payment Reversal", enabled: 1 } }) },
			{ fieldname: "remarks", label: __("Remarks"), fieldtype: "Small Text", reqd: 1 },
			{ fieldname: "done_in_portal", label: __("Refunded in the provider's portal"), fieldtype: "Check",
			  description: __("Tick when the provider has no refund service and you made the refund in its merchant portal.") },
		], (v) => frappe.call({ method: "utility_billing.utility_billing.onlinepay.refund", args: { payment: frm.doc.name, ...v }, freeze: true })
			.then(() => frm.reload_doc()), __("Refund This Payment"), __("Refund")));
	},
});
