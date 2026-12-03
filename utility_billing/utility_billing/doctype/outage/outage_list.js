// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.listview_settings["Outage"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colour = { Planned: "blue", Active: "red", Restored: "green", Cancelled: "gray" }[doc.status] || "gray";
		return [__(doc.status), colour, "status,=," + doc.status];
	},
};
