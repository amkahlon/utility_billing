// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Complaint (increment 87): the desk finds the house and registers; each later step is a button that asks only for what it needs.
const UB_CMP = "utility_billing.utility_billing.complaints.";
const UB_CMP_OPEN = ["Registered", "Assigned", "In Progress", "On Hold", "Reopened"];

function ub_cmp_duration(minutes) {
	const m = Math.abs(minutes);
	if (m < 60) return __("{0} min", [m]);
	if (m < 2880) return __("{0} h {1} min", [Math.floor(m / 60), m % 60]);
	return __("{0} days", [Math.round(m / 144) / 10]);
}

function ub_cmp_advice(frm) {
	// the type's safety advice and a known fault at the house, shown to the desk while registering (CMP-10, OUT-04)
	const parts = [];
	if (frm.ub_advice) parts.push(`<b>${__("Tell the caller first:")}</b> ${frappe.utils.escape_html(frm.ub_advice)}`);
	if (frm.ub_outage) parts.push(frappe.utils.escape_html(frm.ub_outage));
	frm.set_intro("");
	frm.set_intro(parts.length ? parts.join("<br>") : __("Find the house by reference number, mobile, house number or name, choose the department and the problem, and save. For a street, park or building, leave the house empty and say where it is."),
		frm.ub_advice ? "red" : frm.ub_outage ? "orange" : "blue");
}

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
		frm.ub_outage = h.outage ? h.outage.text : null;
		ub_cmp_advice(frm);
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
	complaint_type(frm) {
		if (!frm.is_new()) return;
		frm.ub_advice = null;
		if (!frm.doc.complaint_type) return ub_cmp_advice(frm);
		frappe.db.get_value("Complaint Type", frm.doc.complaint_type, "safety_advice").then((r) => {
			frm.ub_advice = (r.message || {}).safety_advice || null;
			ub_cmp_advice(frm);
		});
	},
	refresh(frm) {
		const s = frm.doc.status;
		const note_field = (label) => ({ fieldname: "note", fieldtype: "Small Text", label });
		const can = (right) => (frappe.boot.ub_rights || []).includes(right) || frappe.user.has_role("System Manager");
		if (frm.is_new()) {
			frm.add_custom_button(__("Find the House"), () => ub_cmp_find(frm)).addClass("btn-primary");
			ub_cmp_advice(frm);
			return;
		}
		frm.set_intro("");
		const colour = { Emergency: "red", High: "orange", Medium: "yellow", Low: "blue", Normal: "gray" }[frm.doc.priority] || "gray";
		frm.dashboard.clear_headline();
		const clock = (frm.doc.__onload || {}).clock;
		if (UB_CMP_OPEN.includes(s) && clock) {
			const left = clock.left === null || clock.left === undefined ? "" : clock.on_hold
				? __("{0} left when it resumes", [ub_cmp_duration(clock.left)])
				: clock.left < 0 ? __("overdue by {0}", [ub_cmp_duration(clock.left)]) : __("{0} left", [ub_cmp_duration(clock.left)]);
			frm.dashboard.set_headline(`<span class="indicator-pill ${colour}">${__(frm.doc.priority)}</span>
				${clock.overdue ? `<span class="indicator-pill red">${__("Overdue")}</span>` : ""}
				${clock.on_hold ? `<span class="indicator-pill gray">${__("On hold: the clock is stopped")}</span>` : ""}
				${frm.doc.escalation_level ? `<span class="indicator-pill red">${__("Escalated, level {0}", [frm.doc.escalation_level])}</span>` : ""}
				${__("Time used {0}", [ub_cmp_duration(clock.used)])}${left ? " · " + left : ""}
				${frm.doc.due_by && !clock.on_hold ? " · " + __("expected by {0}", [frappe.datetime.str_to_user(frm.doc.due_by)]) : ""}`);
		}
		if (frm.doc.safety_advice && UB_CMP_OPEN.includes(s) && frm.doc.priority === "Emergency") {
			frm.set_intro(`<b>${__("Safety advice given:")}</b> ${frappe.utils.escape_html(frm.doc.safety_advice)}`, "red");
		}
		if (frm.doc.outage) frm.add_custom_button(__("The Outage"), () => frappe.set_route("Form", "Outage", frm.doc.outage), __("Open"));
		if (["Registered", "Assigned", "In Progress", "Reopened"].includes(s) && can("complaints.supervise")) {
			frm.add_custom_button(__("Put on Hold"), () => ub_cmp_step(frm, "hold", [
				{ fieldname: "reason", fieldtype: "Small Text", label: __("What it waits for (the resident is told)"), reqd: 1 },
				{ fieldname: "review_on", fieldtype: "Datetime", label: __("Look at it again on"), reqd: 1 },
			], __("Put the complaint on hold"), __("Put on Hold")), __("More"));
		}
		if (s === "On Hold" && can("complaints.supervise")) {
			frm.add_custom_button(__("Resume"), () => ub_cmp_step(frm, "resume", [note_field(__("Note"))], __("Take the complaint off hold"), __("Resume"))).addClass("btn-primary");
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

// v1.5 (FS-AST-08): a corrective job on an asset, raised from this complaint.
frappe.ui.form.on("Complaint", {
	refresh(frm) {
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		if (frm.is_new() || !can || ["Closed", "Rejected", "Duplicate"].includes(frm.doc.status)) return;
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

// v1.5 (FS-AI-01): the AI's suggestion of the problem and priority. While registering the desk asks for it; a complaint from the
// app shows the one made in the background, to accept or not.
const UB_TRIAGE = "utility_billing.utility_billing.ai_office.";
frappe.ui.form.on("Complaint", {
	refresh(frm) {
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		if (!can) return;
		const e = frappe.utils.escape_html;
		if (frm.is_new()) {
			frm.add_custom_button(__("Suggest the Problem (AI)"), () => {
				if (!frm.doc.society) return frappe.msgprint(__("Find the house first."));
				frappe.call({ method: UB_TRIAGE + "suggest", freeze: true, freeze_message: __("Reading the complaint…"),
					args: { society: frm.doc.society, description: frm.doc.description, property: frm.doc.property, connection: frm.doc.connection,
						photo: frm.doc.photo, department: frm.doc.department } }).then((r) => {
					const m = r.message || {};
					const s = m.suggestion;
					const flags = (m.flags && m.flags.text) ? `<p class="text-warning">${e(m.flags.text).replace(/\n/g, "<br>")}</p>` : "";
					if (!s) return frappe.msgprint({ title: __("AI suggestion"), message: flags + e(m.error || __("Complaint triage isn't switched on for this society (AI Settings).")) });
					frappe.confirm(`${flags}<p><b>${e(s.department_name)}: ${e(s.type_name)}</b>, ${__("priority")} <b>${e(__(s.priority))}</b></p><p>${e(s.reason)}</p><p>${__("Use this problem and priority?")}</p>`,
						() => {
							frm.ub_filling = true;
							frm.set_value({ department: s.department, complaint_type: s.complaint_type, triage_type: s.complaint_type, triage_priority: s.priority,
								triage_reason: s.reason, triage_flags: (m.flags && m.flags.text) || null }).then(() => { frm.ub_filling = false; });
						},
						() => frm.set_value({ triage_type: s.complaint_type, triage_priority: s.priority, triage_reason: s.reason, triage_flags: (m.flags && m.flags.text) || null }));
				});
			});
			return;
		}
		if (frm.doc.triage_flags) frm.dashboard.add_comment(e(frm.doc.triage_flags).replace(/\n/g, "<br>"), "yellow", true);
		if (frm.doc.triage_type && !frm.doc.triage_outcome && UB_CMP_OPEN.includes(frm.doc.status)) {
			const decide = (accept) => frappe.call({ method: UB_TRIAGE + "decide", args: { name: frm.doc.name, accept }, freeze: true }).then(() => frm.reload_doc());
			frappe.db.get_value("Complaint Type", frm.doc.triage_type, "type_name").then((r) => {
				frm.dashboard.add_comment(`<b>${__("AI suggests:")}</b> ${e((r.message || {}).type_name || frm.doc.triage_type)}, ${__("priority")} ${e(__(frm.doc.triage_priority))}. ${e(frm.doc.triage_reason || "")}`, "blue", true);
			});
			frm.add_custom_button(__("Accept"), () => decide(1), __("AI Suggestion"));
			frm.add_custom_button(__("Keep as It Is"), () => decide(0), __("AI Suggestion"));
		}
	},
});
