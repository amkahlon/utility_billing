// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Network Asset (v1.5, FS-AST-06, 08): its history (jobs, complaints, outages, parts, cost, downtime) and a corrective job.
const UB_MNT = "utility_billing.utility_billing.maintenance.";

frappe.ui.form.on("Network Asset", {
	setup(frm) {
		frm.set_query("parent_asset", () => ({ filters: { society: frm.doc.society, name: ["!=", frm.doc.name || ""] } }));
	},
	refresh(frm) {
		const box = frm.get_field("history_html").$wrapper.empty();
		if (frm.is_new()) return;
		const can = (frappe.boot.ub_rights || []).includes("complaints.desk") || frappe.user.has_role("System Manager");
		if (can && frm.doc.status !== "Retired") {
			frm.add_custom_button(__("Corrective Job"), () => frappe.prompt([
				{ fieldname: "what", fieldtype: "Small Text", label: __("What is wrong"), reqd: 1 },
				{ fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Complaint Team",
				  get_query: () => ({ filters: { society: frm.doc.society, enabled: 1 } }) },
				{ fieldname: "user", fieldtype: "Link", label: __("Person (optional)"), options: "User" },
				{ fieldname: "priority", fieldtype: "Select", label: __("Priority"), options: ["High", "Emergency", "Medium", "Low", "Normal"], default: "High" },
			], (v) => frappe.call({ method: UB_MNT + "corrective_job", args: { asset: frm.doc.name, ...v }, freeze: true })
				.then((r) => r.message && frappe.set_route("Form", "Field Job", r.message.name)), __("Corrective job on this asset"), __("Make the Job")));
		}
		frm.add_custom_button(__("Its Jobs"), () => frappe.set_route("List", "Field Job", { asset: frm.doc.name }), __("More"));
		frappe.call({ method: UB_MNT + "history", args: { asset: frm.doc.name } }).then((r) => r.message && box.html(ub_asset_history(r.message)));
	},
});

function ub_asset_history(h) {
	const e = frappe.utils.escape_html;
	const day = (v) => (v ? frappe.datetime.str_to_user(String(v).slice(0, 10)) : "");
	const link = (doctype, name, text) => `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}">${e(text || name)}</a>`;
	const table = (title, heads, rows) => (rows.length ? `<h6 class="mt-4">${e(title)}</h6><table class="table table-bordered table-sm"><thead><tr>${
		heads.map((x) => `<th>${e(x)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>` : "");
	const money = (v) => format_currency(v || 0);
	let html = `<p class="text-muted">${e(__("{0} jobs, {1} of them corrective. Maintenance cost {2}. Downtime {3} hours.",
		[h.jobs.length, h.faults, money(h.maintenance_cost), h.downtime_hours]))}</p>`;
	html += table(__("Maintenance plans"), [__("Plan"), __("Every"), __("Last done"), __("Next due")], h.plans.map((p) => [
		link("Maintenance Plan", p.name, p.plan), e(p.every), day(p.last), p.due ? day(p.due) : e(__("at {0} running hours", [p.due_hours]))]));
	html += table(__("Jobs"), [__("Job"), __("Kind"), __("Status"), __("Raised"), __("Done"), __("Parts cost"), __("Minutes")], h.jobs.map((j) => [
		link("Field Job", j.name, j.name + ": " + (j.title || "")), e(__(j.job_kind)), e(__(j.status)), day(j.creation), day(j.done_on),
		j.parts_cost ? money(j.parts_cost) : "", j.minutes_spent || ""]));
	html += table(__("Parts used"), [__("Part"), __("Quantity"), __("Cost"), __("Date"), __("Job")], h.parts.map((p) => [
		link("Store Part", p.part, p.part_name), p.qty, money(p.amount), day(p.posting_date), p.field_job ? link("Field Job", p.field_job) : ""]));
	html += table(__("Complaints"), [__("Complaint"), __("Status"), __("Registered")], h.complaints.map((c) => [
		link("Complaint", c.name, c.name + ": " + (c.complaint_title || "")), e(__(c.status)), day(c.creation)]));
	html += table(__("Outages"), [__("Outage"), __("Status"), __("From"), __("Restored")], h.outages.map((o) => [
		link("Outage", o.name, o.outage_title || o.name), e(__(o.status)), day(o.starts_on), day(o.restored_on)]));
	html += table(__("Its parts (assets)"), [__("Asset"), __("Kind"), __("Status")], h.parts_of.map((a) => [
		link("Network Asset", a.name, a.asset_name), e(__(a.asset_type)), e(__(a.status))]));
	return html;
}
