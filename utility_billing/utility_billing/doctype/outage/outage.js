// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Outage (increment 88): record it, change the expected time, restore or cancel; the houses are told at each step.
const UB_OUT = "utility_billing.utility_billing.outages.";

frappe.ui.form.on("Outage", {
	setup(frm) {
		for (const field of ["feeder", "transformer", "department"]) {
			frm.set_query(field, () => ({ filters: frm.doc.society ? { society: frm.doc.society } : {} }));
		}
	},
	refresh(frm) {
		const can = (frappe.boot.ub_rights || []).includes("complaints.outages") || frappe.user.has_role("System Manager");
		if (frm.is_new()) {
			frm.set_intro(__("Choose where the supply is off and save. The houses behind it are worked out and their residents are told at once; for a later time it is announced as a planned shutdown."), "blue");
			if (can) {
				frm.add_custom_button(__("Count the Houses"), () => {
					const d = frm.doc;
					if (!d.society || !d.scope) return frappe.msgprint(__("Choose the society and where first."));
					frappe.call({ method: UB_OUT + "preview", args: { society: d.society, scope: d.scope, feeder: d.feeder, transformer: d.transformer, block: d.block, utility: d.utility } })
						.then((r) => frappe.msgprint(__("{0} houses would be told.", [r.message.houses])));
				});
			}
			return;
		}
		frm.set_intro("");
		const step = (method, fields, title, primary) => frappe.prompt(fields, (v) =>
			frappe.call({ method: UB_OUT + method, args: { name: frm.doc.name, ...v }, freeze: true }).then(() => frm.reload_doc()), title, primary);
		if (!can) return;
		if (["Planned", "Active"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Change the Expected Time"), () => step("update_expected", [
				{ fieldname: "expected_restoration", fieldtype: "Datetime", label: __("Expected back by"), default: frm.doc.expected_restoration },
				{ fieldname: "note", fieldtype: "Small Text", label: __("Note (for staff)") },
			], __("Change the expected time"), __("Save and Tell the Houses")));
			frm.add_custom_button(__("Cancel"), () => step("cancel", [
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why"), reqd: 1 },
			], __("Cancel the outage"), __("Cancel It")), __("More"));
		}
		if (frm.doc.status === "Active") {
			frm.add_custom_button(__("Supply Restored"), () => step("restore", [
				{ fieldname: "note", fieldtype: "Small Text", label: __("What was done (for staff)") },
			], __("Supply is back"), __("Restore and Tell the Houses"))).addClass("btn-primary");
		}
		if (frm.doc.complaints_linked) {
			frm.add_custom_button(__("Its Complaints"), () => frappe.set_route("List", "Complaint", { outage: frm.doc.name }), __("More"));
		}
	},
});

// v1.5 (FS-AST-08): a corrective job on an asset, raised from this outage.
frappe.ui.form.on("Outage", {
	refresh(frm) {
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		if (frm.is_new() || !can || frm.doc.status === "Cancelled") return;
		frm.add_custom_button(__("Corrective Job on an Asset"), () => frappe.prompt([
			{ fieldname: "asset", fieldtype: "Link", label: __("Asset"), options: "Network Asset", reqd: 1,
			  get_query: () => ({ filters: { society: frm.doc.society, status: ["!=", "Retired"] } }) },
			{ fieldname: "what", fieldtype: "Small Text", label: __("What is wrong (empty: as recorded here)") },
			{ fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Complaint Team",
			  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1 } }) },
			{ fieldname: "user", fieldtype: "Link", label: __("Person (optional)"), options: "User" },
		], (v) => frappe.call({ method: "utility_billing.utility_billing.maintenance.corrective_job", freeze: true,
			args: { ...v, source_doctype: frm.doc.doctype, source_name: frm.doc.name } })
			.then((r) => r.message && frappe.set_route("Form", "Field Job", r.message.name)), __("Corrective job on an asset"), __("Make the Job")), __("More"));
	},
});
