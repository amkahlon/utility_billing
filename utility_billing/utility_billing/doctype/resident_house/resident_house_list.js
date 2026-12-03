// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.listview_settings["Resident House"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const c = { Pending: "orange", Linked: "green", Refused: "red", Ended: "gray" }[doc.status] || "gray";
		return [__(doc.status), c, "status,=," + doc.status];
	},
};
