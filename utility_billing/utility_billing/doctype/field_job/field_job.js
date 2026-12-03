// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Field Job (increment 89): worked from the phone; the office reassigns or cancels it here.
frappe.ui.form.on("Field Job", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.source_name) frm.add_custom_button(__("Open the {0}", [__(frm.doc.job_kind)]), () => frappe.set_route("Form", frm.doc.source_doctype, frm.doc.source_name));
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		const active = ["Open", "Accepted", "On the Way", "Arrived"].includes(frm.doc.status);
		const call = (method, args) => frappe.call({ method: "utility_billing.utility_billing.fieldjobs." + method, args: { name: frm.doc.name, ...args }, freeze: true })
			.then((r) => (r.message && r.message.name && r.message.name !== frm.doc.name ? frappe.set_route("Form", "Field Job", r.message.name) : frm.reload_doc()));
		if (can && (active || (frm.doc.job_kind === "Service request" && frm.doc.status === "Returned"))) {
			frm.add_custom_button(active ? __("Reassign") : __("Send Out Again"), () => frappe.prompt([
				{ fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Complaint Team", default: frm.doc.team,
				  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1 } }) },
				{ fieldname: "user", fieldtype: "Link", label: __("Person (optional)"), options: "User" },
				{ fieldname: "note", fieldtype: "Small Text", label: __("Note") },
			], (v) => call("assign", v), __("Give the job to"), __("Assign"))).addClass("btn-primary");
		}
		if (can && active) {
			frm.add_custom_button(__("Cancel the Job"), () => frappe.prompt([
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why (the field staff member is told)"), reqd: 1 },
			], (v) => call("cancel", v), __("Cancel the job"), __("Cancel It")), __("More"));
		}
		if (frm.doc.safety_advice && active) frm.set_intro(`<b>${__("Safety advice:")}</b> ${frappe.utils.escape_html(frm.doc.safety_advice)}`, "red");
		if (frm.doc.meter_mismatch) frm.set_intro(__("The meter number seen in the field differs from the account's meter."), "orange");
	},
});
