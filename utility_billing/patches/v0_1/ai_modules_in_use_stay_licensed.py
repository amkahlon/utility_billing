# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 78: the AI features became the AI Add-on on the site's licence. A site where a society had already switched a feature on
keeps it: the add-on is listed as subscribed from today for every society, with a note, so nothing stops working on the day of the
upgrade. SoftVerx then sets the real terms (a trial end, or the control site's own rows, which replace this one)."""

import frappe
from frappe.utils import nowdate


def execute():
	if not frappe.db.exists("DocType", "AI Settings") or not frappe.db.has_column("AI Settings", "enable_ask"):
		return
	frappe.reload_doc("utility_billing", "doctype", "licence_ai_module")
	frappe.reload_doc("utility_billing", "doctype", "licence_settings")
	s = frappe.get_doc("Licence Settings")
	if s.get("ai_modules"):
		return
	if not any(frappe.db.exists("AI Settings", {f: 1}) for f in ("enable_insights", "enable_ask", "enable_anomaly")):
		return
	s.append("ai_modules", {"module": "AI Add-on", "plan": "Subscribed", "billing": "Monthly", "from_date": nowdate(),
	                        "note": "In use before AI licensing (increment 78)"})
	s.ai_source = "Carried over at the upgrade"
	s.flags.ignore_permissions = True
	s.save()
