# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 78: the AI features became modules of the site's licence. A site where a society had already switched a feature on keeps
it: the module is listed as subscribed from today, with a note, so nothing stops working on the day of the upgrade. SoftVerx then sets
the real terms (a trial end, or the control site's own list, which replaces these rows)."""

import frappe
from frappe.utils import nowdate

FEATURES = {"enable_insights": "Insights", "enable_ask": "Ask", "enable_anomaly": "Explanations"}


def execute():
	if not frappe.db.exists("DocType", "AI Settings") or not frappe.db.has_column("AI Settings", "enable_ask"):
		return
	frappe.reload_doc("utility_billing", "doctype", "licence_ai_module")
	frappe.reload_doc("utility_billing", "doctype", "licence_settings")
	s = frappe.get_doc("Licence Settings")
	have = {r.module for r in s.get("ai_modules") or []}
	added = False
	for field, module in FEATURES.items():
		if module not in have and frappe.db.exists("AI Settings", {field: 1}):
			s.append("ai_modules", {"module": module, "plan": "Subscribed", "from_date": nowdate(), "note": "In use before AI licensing (increment 78)"})
			added = True
	if added:
		s.ai_source = "Carried over at the upgrade"
		s.flags.ignore_permissions = True
		s.save()
