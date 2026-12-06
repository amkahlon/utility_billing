// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Board Pack", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.pdf) {
			frm.add_custom_button(__("Open the PDF"), () => window.open(frm.doc.pdf));
		}
		frm.add_custom_button(__("Make It Again"), () => {
			frappe.confirm(__("Make this month's board pack again from today's figures? The PDF is replaced."), () => {
				frappe.call({
					method: "utility_billing.utility_billing.boardpack.make_again",
					args: { society: frm.doc.society, month: frm.doc.billing_month },
					freeze: true,
					freeze_message: __("Making the board pack…"),
				}).then(() => frm.reload_doc());
			});
		});
	},
});
