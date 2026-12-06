// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.listview_settings["Gate Pass"] = {
	get_indicator(doc) {
		const colour = { Active: "green", Used: "blue", Cancelled: "gray", Expired: "gray" }[doc.status];
		return [__(doc.status), colour, `status,=,${doc.status}`];
	},
};
