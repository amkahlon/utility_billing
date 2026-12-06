// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.listview_settings["Facility Booking"] = {
	get_indicator(doc) {
		const colour = { Requested: "orange", Approved: "green", Refused: "red", Cancelled: "gray", Done: "blue" }[doc.status];
		return [__(doc.status), colour, `status,=,${doc.status}`];
	},
};
