"""Increment 76: on the profile for every meter, the unit a display lights (kWh, kW, kVArh) is no longer an identifier of a
register. An export page lights kWh too, and was taken for the total; the phone now reads the unit separately, to tell an energy
page from a demand page. Only the rows as increment 71 made them are changed."""

import frappe

WAS = {"KWH_TOTAL": ("IMP, kWh", "IMP"), "KVARH_TOTAL": ("kVArh", None), "MDI_KW": ("MD, kW", "MD")}


def execute():
	if not frappe.db.exists("Meter Profile", "UNIVERSAL"):
		return
	p = frappe.get_doc("Meter Profile", "UNIVERSAL")
	changed = False
	for r in p.registers:
		was, now = WAS.get(r.register_id, (None, None))
		if was and (r.display_ids or "").replace(" ", "") == was.replace(" ", ""):
			r.display_ids = now
			changed = True
	if changed:
		p.flags.ignore_permissions = True
		p.save()  # its version goes up: phones fetch it
