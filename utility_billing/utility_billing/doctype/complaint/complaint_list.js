// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Complaint list: the queue. Status and priority in colour; the open ones first by how soon they are expected (increment 87).
frappe.listview_settings["Complaint"] = {
	add_fields: ["status", "priority", "due_by"],
	get_indicator(doc) {
		const open = ["Registered", "Assigned", "In Progress", "On Hold", "Reopened"].includes(doc.status);
		if (open && doc.due_by && moment().isAfter(moment(doc.due_by))) return [__("{0}, overdue", [__(doc.status)]), "red", "status,=," + doc.status];
		const colour = { Registered: "orange", Assigned: "blue", "In Progress": "blue", "On Hold": "gray", Resolved: "green", Closed: "green",
		                 Reopened: "orange", Rejected: "gray", Duplicate: "gray" }[doc.status] || "gray";
		return [__(doc.status), colour, "status,=," + doc.status];
	},
	formatters: {
		priority(value) {
			const colour = { Emergency: "red", High: "orange", Medium: "yellow", Low: "blue", Normal: "gray" }[value] || "gray";
			return value ? `<span class="indicator-pill ${colour}">${__(value)}</span>` : "";
		},
	},
	onload(listview) {
		if (!frappe.route_options && !listview.filter_area.get().length) {
			listview.filter_area.add([["Complaint", "status", "in", ["Registered", "Assigned", "In Progress", "On Hold", "Reopened", "Resolved"]]]);
		}
	},
};
