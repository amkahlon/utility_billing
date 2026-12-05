// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

frappe.ui.form.on("Tax", {
	refresh(frm) {
		utility_billing.add_impact_button(frm, "tax_impact");
		if (!frm.is_new() && frm.doc.approval_status !== "Draft") {
			frm.add_custom_button(__("New Version"), () =>
				frappe.prompt({ fieldname: "effective_from", fieldtype: "Date", label: __("The new version starts on"), reqd: 1 },
					(v) => frappe.call({ method: "utility_billing.utility_billing.doctype.tax.tax.new_version", args: { name: frm.doc.name, effective_from: v.effective_from } })
						.then((r) => r.message && frappe.set_route("Form", "Tax", r.message)),
					__("New Version of This Tax"), __("Create")));
		}
		if (frm.is_new()) {
			frm.dashboard.set_headline(__("A society with no tax has none on its bills. Use Impact Preview, after saving, to see what this tax would add before switching it on."));
		}
	},
});
