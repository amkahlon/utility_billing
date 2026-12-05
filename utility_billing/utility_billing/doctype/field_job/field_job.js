// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Field Job (increment 89): worked from the phone; the office reassigns or cancels it here.
frappe.ui.form.on("Field Job", {
	refresh(frm) {
		frm.disable_save();
		const on_asset = frm.doc.source_doctype === "Network Asset";
		if (frm.doc.source_name) frm.add_custom_button(on_asset ? __("Open the Asset") : __("Open the {0}", [__(frm.doc.job_kind)]), () => frappe.set_route("Form", frm.doc.source_doctype, frm.doc.source_name));
		if (frm.doc.origin_name) frm.add_custom_button(__("Open the {0}", [__(frm.doc.origin_doctype)]), () => frappe.set_route("Form", frm.doc.origin_doctype, frm.doc.origin_name), __("More"));
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		const active = ["Open", "Accepted", "On the Way", "Arrived"].includes(frm.doc.status);
		const call = (method, args) => frappe.call({ method: "utility_billing.utility_billing.fieldjobs." + method, args: { name: frm.doc.name, ...args }, freeze: true })
			.then((r) => (r.message && r.message.name && r.message.name !== frm.doc.name ? frappe.set_route("Form", "Field Job", r.message.name) : frm.reload_doc()));
		if (can && active && on_asset) frm.add_custom_button(__("Record Result"), () => ub_record_result(frm));
		if (can && (active || ((frm.doc.job_kind === "Service request" || on_asset) && frm.doc.status === "Returned"))) {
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

// v1.5 (FS-AST-04): the office records the result of a job on an asset, for work done without the phone.
function ub_record_result(frm) {
	const kinds = { "Yes or No": { fieldtype: "Select", options: ["", "Yes", "No"] }, Number: { fieldtype: "Float" }, Text: { fieldtype: "Data" } };
	const fields = (frm.doc.checks || []).map((c) => ({
		fieldname: "c_" + c.idx, label: c.task + (c.unit ? " (" + c.unit + ")" : ""), reqd: c.required ? 1 : 0,
		...(kinds[c.answer_kind] || { fieldtype: "Check", reqd: 0 }) }));
	if (fields.length) fields.unshift({ fieldtype: "Section Break", label: __("Checklist") });
	fields.push(
		{ fieldtype: "Section Break", label: __("The work") },
		{ fieldname: "note", fieldtype: "Small Text", label: __("What was done") },
		{ fieldname: "minutes", fieldtype: "Int", label: __("Minutes spent") },
		{ fieldname: "running_hours", fieldtype: "Float", label: __("Running hours read (hour meter)") },
		{ fieldtype: "Section Break", label: __("Parts used") },
		{ fieldname: "parts", fieldtype: "Table", label: __("Parts"), cannot_add_rows: false, in_place_edit: true, data: [], get_data: () => [], fields: [
			{ fieldname: "part", fieldtype: "Link", options: "Store Part", label: __("Part"), in_list_view: 1,
			  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1 } }) },
			{ fieldname: "qty", fieldtype: "Float", label: __("Quantity"), in_list_view: 1 },
		] });
	const d = new frappe.ui.Dialog({ title: __("Record the result"), fields, size: "large", primary_action_label: __("Job Done"),
		primary_action(v) {
			const checks = (frm.doc.checks || []).map((c) => {
				const x = v["c_" + c.idx];
				if (c.answer_kind === "Number") return { idx: c.idx, value: x === undefined || x === null ? "" : x };
				if (c.answer_kind === "Done") return { idx: c.idx, answer: x ? "Done" : "" };
				return { idx: c.idx, answer: x || "" };
			});
			const parts = (v.parts || []).filter((p) => p.part).map((p) => ({ part: p.part, qty: p.qty }));
			frappe.call({ method: "utility_billing.utility_billing.maintenance.record_result", freeze: true,
				args: { name: frm.doc.name, checks, parts, minutes: v.minutes, running_hours: v.running_hours, note: v.note } })
				.then(() => { d.hide(); frm.reload_doc(); });
		} });
	d.show();
}
