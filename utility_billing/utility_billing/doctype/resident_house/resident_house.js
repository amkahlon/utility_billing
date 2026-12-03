// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// The complaint desk approves or refuses a resident who asked to be linked without the bill, and ends links (OFF-04).
frappe.ui.form.on("Resident House", {
	refresh(frm) {
		frm.disable_save();
		const call = (method, args) => frappe.call({ method: `utility_billing.utility_billing.residents.${method}`, args: { name: frm.doc.name, ...args } })
			.then(() => { frm.reload_doc(); frappe.show_alert({ message: __("Done"), indicator: "green" }); });
		if (frm.doc.status === "Pending") {
			frm.set_intro(__("This resident asks to be linked without the bill. Check the name and the CNIC's last four digits against the account holder's (shown beside it), and call them if in doubt."), "orange");
		}
		if (!utility_billing.can("complaints.desk")) return;
		if (["Pending", "Refused", "Ended"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Approve"), () => frappe.prompt([
				{ fieldname: "role", fieldtype: "Select", label: __("As"), options: "Resident\nOwner", default: frm.doc.role || "Resident",
				  description: __("Owner stays linked when a tenant moves in or out.") },
				{ fieldname: "valid_until", fieldtype: "Date", label: __("Until (a tenant's last day, if known)") },
			], (v) => call("approve", v), __("Link this resident to the house"), __("Approve"))).addClass("btn-primary");
		}
		if (frm.doc.status === "Pending") {
			frm.add_custom_button(__("Refuse"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Why (the resident sees it)"), reqd: 1 }],
				(v) => call("refuse", v), __("Refuse the request"), __("Refuse")));
		}
		if (frm.doc.status === "Linked") {
			frm.add_custom_button(__("End the Link"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Data", label: __("Why"), reqd: 1 }],
				(v) => call("end", v), __("The resident no longer sees this house"), __("End It")), __("More"));
		}
	},
});
