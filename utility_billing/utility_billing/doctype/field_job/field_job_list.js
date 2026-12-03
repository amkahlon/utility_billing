// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.listview_settings["Field Job"] = {
	add_fields: ["status", "due_by"],
	get_indicator(doc) {
		const active = ["Open", "Accepted", "On the Way", "Arrived"].includes(doc.status);
		if (active && doc.due_by && moment().isAfter(moment(doc.due_by))) return [__("{0}, overdue", [__(doc.status)]), "red", "status,=," + doc.status];
		const colour = { Open: "orange", Accepted: "blue", "On the Way": "blue", Arrived: "purple", Done: "green", Returned: "yellow", Cancelled: "gray" }[doc.status] || "gray";
		return [__(doc.status), colour, "status,=," + doc.status];
	},
	onload(listview) {
		if (!frappe.route_options && !listview.filter_area.get().length) {
			listview.filter_area.add([["Field Job", "status", "in", ["Open", "Accepted", "On the Way", "Arrived"]]]);
		}
	},
};
