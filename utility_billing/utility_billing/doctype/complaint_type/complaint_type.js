// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Complaint Type", {
	setup(frm) {
		frm.set_query("default_team", () => ({ filters: { department: frm.doc.department, enabled: 1 } }));
		frm.set_query("default_person", () => ({ query: "utility_billing.utility_billing.complaints.team_people", filters: { team: frm.doc.default_team || "", department: frm.doc.department || "" } }));
	},
});
