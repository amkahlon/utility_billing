# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 78, second part (user, 2026-12-02: one bundle, "AI Add-on"): rows made per feature (Insights, Ask, Explanations) become one
AI Add-on row per society: the plan in force, the earliest start, no end if any had none."""

import frappe

RANK = {"Subscribed": 3, "Trial": 2, "Suspended": 1}


def merge(doc):
	rows = doc.get("ai_modules") or []
	if not rows or all(r.module == "AI Add-on" for r in rows):
		return False
	by = {}
	for r in rows:
		k = r.society or ""
		b = by.get(k)
		if not b:
			by[k] = {"module": "AI Add-on", "society": r.society, "plan": r.plan, "billing": r.get("billing") or "Monthly", "from_date": r.from_date,
			         "to_date": r.to_date, "fee": r.get("fee") or r.get("monthly_fee") or 0, "note": r.note}
			continue
		if RANK.get(r.plan, 0) > RANK.get(b["plan"], 0):
			b["plan"] = r.plan
		b["from_date"] = min(b["from_date"], r.from_date)
		b["to_date"] = None if not (b["to_date"] and r.to_date) else max(b["to_date"], r.to_date)
		b["fee"] = max(b["fee"] or 0, r.get("fee") or r.get("monthly_fee") or 0)
	doc.set("ai_modules", list(by.values()))
	doc.flags.ignore_permissions = True
	doc.flags.ignore_validate = True
	doc.save()
	return True


def execute():
	frappe.reload_doc("utility_billing", "doctype", "licence_ai_module")
	frappe.reload_doc("utility_billing", "doctype", "licence_settings")
	frappe.reload_doc("utility_billing", "doctype", "licence_client")
	if frappe.db.has_column("Licence AI Module", "monthly_fee"):
		frappe.db.sql("update `tabLicence AI Module` set fee = monthly_fee where ifnull(fee, 0) = 0 and ifnull(monthly_fee, 0) > 0")
	merge(frappe.get_doc("Licence Settings"))
	for name in frappe.get_all("Licence Client", pluck="name"):
		merge(frappe.get_doc("Licence Client", name))
