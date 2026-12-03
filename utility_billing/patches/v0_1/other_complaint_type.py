# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Every department of a society that already has a complaint list gets an "Other" type (user, 2026-12-04: "Report a problem should
have last option as 'Other' if there is no listed category relates to a problem"), routed like its other types."""

import frappe


def execute():
	from utility_billing.utility_billing import complaints

	from utility_billing.utility_billing import licensing

	name, priority, hours, common, billing = complaints.OTHER_TYPE
	for dep in frappe.get_all("Complaint Department", fields=["name", "society"]):
		if not licensing.module_on(licensing.COMPLAINTS, dep.society):
			continue  # the starting list adds it when the module is on again and the list is run
		if frappe.db.exists("Complaint Type", {"department": dep.name, "type_name": name}):
			continue
		doc = frappe.get_doc({"doctype": "Complaint Type", "society": dep.society, "department": dep.name, "type_name": name, "priority": priority,
		                      "time_limit_hours": hours, "common_area": common, "billing_matter": billing, "enabled": 1})
		doc.flags.ignore_permissions = True
		doc.flags.from_patch = True
		doc.insert()
