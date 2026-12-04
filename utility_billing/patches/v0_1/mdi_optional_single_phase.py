"""v1.1: MDI optional on single-phase meters (user, 2026-12-04: "Yes, optional"). The universal profile's MDI row is required only on
the meter types that show MDI. A row an administrator set to something other than "All" is left as it is. Saving raises the
profile's version, so the phones fetch it."""

import frappe

from utility_billing.install import MDI_REQUIRED_FOR, UNIVERSAL


def execute():
	if not frappe.db.exists("Meter Profile", UNIVERSAL):
		return
	p = frappe.get_doc("Meter Profile", UNIVERSAL)
	row = next((r for r in p.registers if r.register_id == "MDI_KW"), None)
	if row and (row.required_for or "").strip() == "All":
		row.required_for = MDI_REQUIRED_FOR
		p.flags.ignore_permissions = True
		p.save()
