// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// The office's calendar of bookings (v1.6, FAC-06).
frappe.views.calendar["Facility Booking"] = {
	field_map: { start: "starts_on", end: "ends_on", id: "name", title: "house_no", status: "status" },
	filters: [{ fieldtype: "Link", fieldname: "facility", options: "Facility", label: __("Facility") }],
	get_css_class(data) {
		return { Requested: "warning", Approved: "success", Done: "info" }[data.status] || "default";
	},
};
