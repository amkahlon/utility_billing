// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// The invoice's own status (Unpaid, Part Paid, Overdue, Paid) in the list and on the form's header, instead of the platform's
// "Submitted" (v1.4.1, user: "why is the status of the invoice is 'submitted'?").
frappe.listview_settings["Licence Invoice"] = {
	add_fields: ["status", "outstanding", "due_date"],
	get_indicator(doc) {
		if (doc.docstatus !== 1) return;
		const colour = { Paid: "green", "Part Paid": "orange", Unpaid: "blue", Overdue: "red" }[doc.status];
		return colour ? [__(doc.status), colour, `status,=,${doc.status}`] : undefined;
	},
};
