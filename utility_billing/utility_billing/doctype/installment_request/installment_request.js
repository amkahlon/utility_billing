// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// v1.7: the office answers a consumer's request with a plan, or declines it with a reply the consumer sees.
frappe.ui.form.on("Installment Request", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status !== "Open") return;
		frm.add_custom_button(__("Make the plan"), () => {
			frappe.new_doc("Installment Plan", { connection: frm.doc.connection, installments: frm.doc.months_wanted || undefined });
		}).addClass("btn-primary");
		frm.add_custom_button(__("Decline"), () => {
			frappe.prompt([{ fieldname: "reply", fieldtype: "Small Text", label: __("Reply to the consumer"), reqd: 1 }], (v) => {
				frappe.call({ method: "utility_billing.utility_billing.planrequests.decline", args: { request: frm.doc.name, reply: v.reply } })
					.then(() => frm.reload_doc());
			}, __("Decline the request"), __("Decline"));
		});
	},
});
