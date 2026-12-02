"""Block limits became a society's choice (increment 86; user, 2026-12-02): off unless the society switches "Limit Users to Their
Blocks" on. Until now a user with blocks in User Access was limited without any switch (the recovery lists; the reports and Ask since
increments 84 and 85), so a society where a user already has blocks keeps its limits: the switch is turned on for it."""
import frappe


def execute():
	for society in set(frappe.get_all("Access Block", filters={"parenttype": "User Access"}, pluck="society")):
		if society and frappe.db.exists("Society", society):
			frappe.db.set_value("Society", society, "use_block_limits", 1, update_modified=False)
