// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Complaint (increment 87): the desk finds the house and registers; each later step is a button that asks only for what it needs.
const UB_CMP = "utility_billing.utility_billing.complaints.";
const UB_CMP_OPEN = ["Registered", "Assigned", "In Progress", "On Hold", "Reopened"];

function ub_cmp_step(frm, method, fields, title, primary) {
	const run = (values) => frappe.call({ method: UB_CMP + method, args: { name: frm.doc.name, ...(values || {}) }, freeze: true })
		.then(() => frm.reload_doc());
	if (!fields.length) return run();
	frappe.prompt(fields, run, title, primary);
}

function ub_cmp_fill(frm, args) {
	return frappe.call({ method: UB_CMP + "house", args }).then((r) => {
		const h = r.message;
		if (!h || Array.isArray(h)) return;
		const set = { society: h.society, property: h.property, connection: h.connection };
		if (h.consumer_name && !frm.doc.reporter_name) set.reporter_name = h.consumer_name;
		if (h.mobile && !frm.doc.reporter_mobile) set.reporter_mobile = h.mobile;
		frm.ub_filling = true;
		return frm.set_value(set).then(() => { frm.ub_filling = false; });
	});
}

function ub_cmp_find(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Find the house"),
		fields: [
			{ fieldname: "text", fieldtype: "Data", label: __("Reference number, mobile, house number or name") },
			{ fieldname: "results", fieldtype: "HTML" },
		],
	});
	const search = frappe.utils.debounce(() => {
		const text = (d.get_value("text") || "").trim();
		if (text.length < 3) return d.fields_dict.results.$wrapper.html(`<p class="text-muted">${__("Type at least three characters.")}</p>`);
		frappe.call({ method: UB_CMP + "house", args: { text, society: frm.doc.society || null } }).then((r) => {
			const rows = r.message || [];
			if (!rows.length) return d.fields_dict.results.$wrapper.html(`<p class="text-muted">${__("Nothing found.")}</p>`);
			const esc = frappe.utils.escape_html;
			d.fields_dict.results.$wrapper.html(`<div class="list-group">${rows.map((x, i) => `
				<a class="list-group-item list-group-item-action ub-cmp-pick" data-i="${i}" href="#">
					<b>${esc(x.house || "")}</b> ${x.block ? esc(__("Block {0}", [x.block])) : ""} · ${esc(x.consumer_name || "")}
					<span class="text-muted"> · ${esc(x.utility || "")} ${esc(x.connection)} ${x.mobile ? "· " + esc(x.mobile) : ""}</span>
				</a>`).join("")}</div>`);
			d.fields_dict.results.$wrapper.find(".ub-cmp-pick").on("click", function (e) {
				e.preventDefault();
				d.hide();
				ub_cmp_fill(frm, { connection: rows[$(this).data("i")].connection });
			});
		});
	}, 300);
	d.fields_dict.text.$input.on("input", search);
	d.show();
}

frappe.ui.form.on("Complaint", {
	setup(frm) {
		frm.set_query("department", () => ({ filters: { society: frm.doc.society || undefined, enabled: 1 } }));
		frm.set_query("complaint_type", () => ({ filters: { society: frm.doc.society || undefined, department: frm.doc.department || undefined, enabled: 1 } }));
		frm.set_query("connection", () => ({ filters: frm.doc.society ? { society: frm.doc.society } : {} }));
		frm.set_query("property", () => ({ filters: frm.doc.society ? { society: frm.doc.society } : {} }));
	},
	connection(frm) {
		if (frm.is_new() && frm.doc.connection && !frm.ub_filling) ub_cmp_fill(frm, { connection: frm.doc.connection });
	},
	property(frm) {
		if (frm.is_new() && frm.doc.property && !frm.doc.connection && !frm.ub_filling) ub_cmp_fill(frm, { property: frm.doc.property });
	},
	department(frm) {
		if (frm.is_new() && !frm.ub_filling) frm.set_value("complaint_type", null);
	},
	refresh(frm) {
		const s = frm.doc.status;
		const can = (right) => (frappe.boot.ub_rights || []).includes(right) || frappe.user.has_role("System Manager");
		if (frm.is_new()) {
			frm.add_custom_button(__("Find the House"), () => ub_cmp_find(frm)).addClass("btn-primary");
			frm.set_intro(__("Find the house by reference number, mobile, house number or name, choose the department and the problem, and save. For a street, park or building, leave the house empty and say where it is."), "blue");
			return;
		}
		frm.set_intro("");
		const colour = { Emergency: "red", High: "orange", Medium: "yellow", Low: "blue", Normal: "gray" }[frm.doc.priority] || "gray";
		frm.dashboard.clear_headline();
		if (UB_CMP_OPEN.includes(s) && frm.doc.due_by) {
			const late = moment(frappe.datetime.now_datetime()).isAfter(moment(frm.doc.due_by));
			frm.dashboard.set_headline(`<span class="indicator-pill ${colour}">${__(frm.doc.priority)}</span>
				${late ? `<span class="indicator-pill red">${__("Overdue")}</span>` : ""}
				${__("Expected by {0}", [frappe.datetime.str_to_user(frm.doc.due_by)])}`);
		}
		if (frm.doc.connection) frm.add_custom_button(__("Open Account"), () => frappe.set_route("Form", "Connection", frm.doc.connection), __("Open"));
		if (frm.doc.duplicate_of) frm.add_custom_button(__("The First Complaint"), () => frappe.set_route("Form", "Complaint", frm.doc.duplicate_of), __("Open"));
		const note = (label, reqd) => ({ fieldname: "note", fieldtype: "Small Text", label, reqd: reqd ? 1 : 0 });
		if (UB_CMP_OPEN.includes(s) && can("complaints.desk")) {
			frm.add_custom_button(s === "Registered" || s === "Reopened" ? __("Assign") : __("Reassign"), () => ub_cmp_step(frm, "assign", [
				{ fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Complaint Team", default: frm.doc.team,
				  get_query: () => ({ filters: { department: frm.doc.department, enabled: 1 } }) },
				{ fieldname: "user", fieldtype: "Link", label: __("Person (optional)"), options: "User" },
				note(__("Note")),
			], __("Assign the complaint"), __("Assign")));
		}
		if (["Registered", "Assigned", "Reopened"].includes(s) && can("complaints.work")) {
			frm.add_custom_button(__("Start Work"), () => ub_cmp_step(frm, "start", [], null, null)).addClass("btn-primary");
		}
		if (UB_CMP_OPEN.includes(s) && can("complaints.work")) {
			frm.add_custom_button(__("Resolve"), () => ub_cmp_step(frm, "resolve", [
				note(__("What was done"), true),
				{ fieldname: "photo", fieldtype: "Attach Image", label: __("Photo after the fix") },
			], __("Resolve the complaint"), __("Resolve")));
		}
		if (s === "Resolved" && can("complaints.desk")) {
			frm.add_custom_button(__("Resident Confirmed"), () => ub_cmp_step(frm, "confirm", [
				{ fieldname: "rating", fieldtype: "Select", label: __("Rating (1 poor, 5 excellent)"), options: "\n1\n2\n3\n4\n5" },
				note(__("What the resident said")),
			], __("Close the complaint"), __("Close"))).addClass("btn-primary");
		}
		if (["Resolved", "Closed"].includes(s) && can("complaints.desk")) {
			frm.add_custom_button(__("Not Fixed"), () => ub_cmp_step(frm, "reopen", [
				{ fieldname: "reason", fieldtype: "Small Text", label: __("What is still wrong"), reqd: 1 },
			], __("Reopen the complaint"), __("Reopen")));
		}
		if (UB_CMP_OPEN.includes(s) && can("complaints.desk")) {
			frm.add_custom_button(__("Reject"), () => ub_cmp_step(frm, "reject", [
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why it isn't accepted (the resident is told)"), reqd: 1 },
			], __("Reject the complaint"), __("Reject")), __("More"));
			frm.add_custom_button(__("Mark as Duplicate"), () => ub_cmp_step(frm, "mark_duplicate", [
				{ fieldname: "duplicate_of", fieldtype: "Link", label: __("The complaint this one repeats"), options: "Complaint", reqd: 1,
				  get_query: () => ({ filters: { society: frm.doc.society, name: ["!=", frm.doc.name] } }) },
			], __("Mark as a duplicate"), __("Mark")), __("More"));
		}
		if (UB_CMP_OPEN.includes(s) && can("complaints.supervise")) {
			frm.add_custom_button(__("Move to Another Department"), () => ub_cmp_step(frm, "transfer", [
				{ fieldname: "department", fieldtype: "Link", label: __("Department"), options: "Complaint Department", reqd: 1,
				  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1, name: ["!=", frm.doc.department] } }) },
				{ fieldname: "complaint_type", fieldtype: "Link", label: __("Complaint type there"), options: "Complaint Type", reqd: 1,
				  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1, department: ["!=", frm.doc.department] } }) },
				note(__("Why")),
			], __("Move the complaint"), __("Move")), __("More"));
		}
		if (can("complaints.desk") || can("complaints.work")) {
			frm.add_custom_button(__("Add a Note"), () => ub_cmp_step(frm, "add_note", [
				note(__("Note"), true),
				{ fieldname: "internal", fieldtype: "Check", label: __("For staff only (the resident doesn't see it)"), default: 1 },
			], __("Add a note"), __("Add")), __("More"));
		}
		if (frm.doc.connection && !frm.doc.bill_dispute && frm.doc.billing_matter) {
			frm.add_custom_button(__("Open a Bill Dispute"), () => frappe.new_doc("Bill Dispute", { connection: frm.doc.connection, reason: frm.doc.description || frm.doc.type_name }), __("More"));
		}
	},
});
