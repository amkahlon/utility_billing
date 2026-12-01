"""Increment 72: the profile for every meter asks for MDI on every meter, and a net-metered meter's import and export each by
peak and off-peak. Rows are added or set by register ID; anything else an administrator changed stays. Saving raises the
profile's version, so the phones fetch it."""

import frappe

from utility_billing.install import UNIVERSAL, UNIVERSAL_EXTRA, UNIVERSAL_TOU_ROWS


def execute():
	if not frappe.db.exists("Meter Profile", UNIVERSAL):
		return  # created in its new shape by after_migrate
	p = frappe.get_doc("Meter Profile", UNIVERSAL)
	before = p.as_dict()
	rows = {r.register_id: r for r in p.registers}
	for want in UNIVERSAL_TOU_ROWS:
		row = rows.get(want["register_id"])
		if row:
			row.required_for = want["required_for"]
			if row.label in ("Peak kWh", "Off-peak kWh"):
				row.label, row.label_ur = want["label"], want["label_ur"]
		else:
			p.append("registers", want)
	if "MDI_KW" in rows:
		rows["MDI_KW"].required_for = "All"
	extra = frappe.parse_json(p.extra or "{}")
	if not any(rel.get("total") == "KWH_EXPORT" for rel in extra.get("relations") or []):
		extra["relations"] = (extra.get("relations") or []) + frappe.parse_json(UNIVERSAL_EXTRA)["relations"][1:]
		p.extra = frappe.as_json(extra, indent=None)
	# the export rows go beside the export total, as on a new site
	order = ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "KWH_EXPORT", "KWH_EXPORT_PEAK", "KWH_EXPORT_OFFPEAK"]
	p.registers.sort(key=lambda r: order.index(r.register_id) if r.register_id in order else len(order) + r.idx)
	for i, r in enumerate(p.registers, 1):
		r.idx = i
	if p.as_dict() != before:
		p.flags.ignore_permissions = True
		p.save()
