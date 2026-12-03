// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
frappe.ui.form.on("Service Request Type", {
	setup(frm) {
		frm.set_query("default_team", () => ({ filters: { society: frm.doc.society, enabled: 1 } }));
		frm.set_query("default_person", () => ({ query: "utility_billing.utility_billing.complaints.team_people", filters: { team: frm.doc.default_team || "", society: frm.doc.society || "" } }));
	},
});
