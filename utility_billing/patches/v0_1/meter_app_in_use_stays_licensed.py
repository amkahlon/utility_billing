# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 87: the meter readers' app became a module of the site's licence. A site that already has readers' phones or phone
readings keeps it: the module is listed as subscribed from today for every society, with a note, so no reader is locked out on the day
of the upgrade. SoftVerx then sets the real terms (the control site's own rows replace this one)."""

import frappe
from frappe.utils import nowdate

MODULE = "Meter Reading App"


def execute():
	if not frappe.db.exists("DocType", "Reader Phone"):
		return
	frappe.reload_doc("utility_billing", "doctype", "licence_ai_module")
	frappe.reload_doc("utility_billing", "doctype", "licence_settings")
	if not (frappe.db.count("Reader Phone") or frappe.db.count("Phone Reading Session")):
		return
	s = frappe.get_doc("Licence Settings")
	if any(r.module == MODULE for r in s.get("ai_modules") or []):
		return
	s.append("ai_modules", {"module": MODULE, "plan": "Subscribed", "billing": "Monthly", "from_date": nowdate(),
	                        "note": "In use before module licensing (increment 87)"})
	s.flags.ignore_permissions = True
	s.save()
