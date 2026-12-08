# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Each role's sidebar shows the screens it works in (user, 2026-11-21: "trim each role's sidebar to its own screens"; increment 44).

Frappe already leaves out of the sidebar the pages and reports a role may not open (their own role lists) and the DocTypes it may
not read. But many roles may read records they don't work on (a cashier reads bills and runs to find an account), so their
sidebars listed every list in the app. Here each section's DocType lists are shown only to the roles that work in that section.
Nothing else changes: what a role may open and do stays with its permissions, so a link from another screen still works.
System Managers see everything.
"""

import frappe

SIDEBAR = "Utility Management System"

BM, GM, MG, AU = "Billing Manager", "General Manager", "Management", "Billing Auditor"
BO, AO, RO, SA, CA, MR = "Billing Officer", "Accounts Officer", "Recovery Officer", "Society Admin", "Cashier", "Meter Reader"
MANAGERS = (BM, GM)

# section (as in dev/build_reports.py GROUPS) -> the roles whose sidebar lists its DocTypes
SECTION_ROLES: dict[str, tuple[str, ...]] = {
	"Approvals": (*MANAGERS, MG, AU, SA),
	"Users and Access": (GM, SA),
	"Consumers": (*MANAGERS, BO, AU, RO, SA, AO),
	"Meter Readings": (*MANAGERS, BO, AU, MR),
	"Billing": (*MANAGERS, BO, AU),
	"Payments": (*MANAGERS, AO, AU),
	"Messages": (*MANAGERS, BO, SA),
	"Service Requests": (*MANAGERS, BO, SA),
	"Complaints": (*MANAGERS, SA, MG, AU, "Complaint Officer", "Complaint Supervisor", "Field Staff"),
	"Resident App": (GM, SA, "Complaint Officer", "Complaint Supervisor"),
	"Corrections": (*MANAGERS, BO, AU, AO),
	"Recovery": (*MANAGERS, RO, AO, AU, MG),
	"Revenue Assurance": (*MANAGERS, AU, MG),
	"Period Control": (*MANAGERS, AO, AU),
	"Migration": (*MANAGERS, SA),
	"Accounting": (*MANAGERS, AO, AU),
	"Meters and Network": (*MANAGERS, BO, SA),
	"Integrations": (GM, SA),
	"AI Analytics": (*MANAGERS, MG, SA),
	"Licensing": (GM, SA, "Licence Manager"),  # v1.7.8: the licence manager's own records
	"Setup": (*MANAGERS, SA),
}
# a DocType some other roles also work in, beyond its section's
EXTRA_ROLES: dict[str, tuple[str, ...]] = {
	"Cashier Day": (CA,), "Payment Receipt": (CA,), "Fee Charge": (CA,),  # the cash counter's own records
	"Connection": (CA, MR),  # finding an account
	"Installment Plan": (RO,), "Installment Request": (RO,), "Bill Dispute": (RO,), "Court Hold": (RO,),
	"Withdraw Installment Plan": (RO,), "Withdraw Deferred Amount": (RO,),  # recovery arranges and holds
	"Security Deposit": (CA,),  # taken at the counter
	# v1.7.8 (UI test of 2026-12-08): these roles had no menu of their own
	"Gate Pass": ("Gate Guard",), "Gate Entry": ("Gate Guard",), "Gate Request": ("Gate Guard",), "Blocked Visitor": ("Gate Guard",),
	"User Access": ("Access Manager",),
}
# pages whose own role list lets in roles that only pass through them
PAGE_ONLY: dict[str, str] = {"ub-dashboard": "dashboard.view"}  # cashiers and meter readers are sent on to their own screen


# What belongs to a module of the licence (increment 87): a module that is off for every society of the site isn't in anyone's menu.
MODULE_SECTIONS: dict[str, str] = {"Complaints": "Complaints and Field Jobs", "Resident App": "Resident App"}
MODULE_LINKS: dict[str, str] = {"Phone Reading Session": "Meter Reading App", "Reader Phone": "Meter Reading App",
                                "Phone App Settings": "Meter Reading App"}


def without_modules(items: list[dict], off: set[str]) -> list[dict]:
	"""The sidebar's items without the sections and links of modules that are off."""
	if not off:
		return items
	out, section = [], None
	for item in items:
		if item.get("type") == "Section Break":
			section = item.get("label")
			if MODULE_SECTIONS.get(section) in off:
				continue
		elif item.get("child") and MODULE_SECTIONS.get(section) in off:
			continue
		elif MODULE_LINKS.get(item.get("link_to")) in off:
			continue
		out.append(item)
	return out


def modules_off() -> set[str]:
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	return {m for m in {*MODULE_SECTIONS.values(), *MODULE_LINKS.values()} if not licensing.module_on(m)}


def shown(link_type: str, link_to: str, section: str | None, roles: set[str]) -> bool:
	"""Whether a sidebar link is listed for a user with these roles (Frappe's own permission filter has run already)."""
	if "System Manager" in roles:
		return True
	if link_type == "Page" and link_to in PAGE_ONLY:
		from utility_billing.utility_billing import rights  # noqa: PLC0415

		return rights.can(PAGE_ONLY[link_to], roles=roles)
	if link_type != "DocType":
		return True  # pages and reports follow their own role lists
	allowed = set(SECTION_ROLES.get(section or "", ())) | set(EXTRA_ROLES.get(link_to, ()))
	return bool(allowed & roles)


def trim(items: list[dict], roles: set[str]) -> list[dict]:
	"""The sidebar's items without the links not listed for these roles, and without sections left empty."""
	if "System Manager" in roles:
		return items
	out, section, pending = [], None, None
	for item in items:
		if item.get("type") == "Section Break":
			section, pending = item.get("label"), item
			continue
		if item.get("type") == "Link" and not shown(item.get("link_type"), item.get("link_to"), section if item.get("child") else None, roles):
			continue
		if pending is not None and item.get("child"):
			out.append(pending)
			pending = None
		out.append(item)
	return out


# The SoftVerx control site shows only its own work (user, 2026-12-04: "control site should have only its relevant menu options";
# "go with the proposed control site menu"): (section, [(label, link_type, link_to)]); None as section = no heading.
CONTROL_MENU = [
	(None, [("Overview", "Page", "ub-control")]),
	("Clients", [("Clients", "DocType", "Licence Client")]),
	("Invoices and Payments", [("Invoices", "DocType", "Licence Invoice"), ("Payments", "DocType", "Licence Payment"),
	                           ("Licence Receivables", "Report", "Licence Receivables"), ("Licence Revenue", "Report", "Licence Revenue")]),
	("Usage", [("Usage Received", "DocType", "Licence Usage")]),
	("Society Directory", [("Society Directory", "DocType", "Society Directory Entry")]),
	("Settings", [("Invoice Settings", "DocType", "Licence Settings")]),  # v1.4.1: on the control site it holds only the seller part
	("Users and Access", [("Users", "DocType", "User"), ("Roles", "DocType", "Role"),
	                      ("Audit Log and User Activity", "Report", "Audit Log and User Activity"),
	                      ("Configuration Changes", "Report", "Configuration Changes")]),
]


def control_items(items: list[dict]) -> list[dict]:
	"""The control site's sidebar, in the shape of the app's own items (copied from its first section and link)."""
	section = next((i for i in items if i.get("type") == "Section Break"), {"type": "Section Break"})
	link = next((i for i in items if i.get("type") == "Link"), {"type": "Link"})
	own = {(i.get("link_type"), i.get("link_to")): i for i in items if i.get("type") == "Link"}  # a report link carries more than a plain one
	out = []
	for heading, links in CONTROL_MENU:
		if heading:
			out.append({**section, "label": heading, "key": f"ctl-{heading}", "child": 0})
		for label, link_type, link_to in links:
			base = own.get((link_type, link_to)) or {**link, "filters": None, "route_options": None, "url": None}
			out.append({**base, "label": label, "link_type": link_type, "link_to": link_to, "key": f"ctl-{link_to}",
			            "child": 1 if heading else 0})
	return out


def apply(bootinfo, roles=None):
	"""Trim the app's sidebar in the boot information (boot.boot_session); on the control site, its own menu instead."""
	roles = set(roles if roles is not None else frappe.get_roles())
	entry = (bootinfo.get("module_sidebars") or {}).get(SIDEBAR)
	if entry and entry.get("items"):
		from utility_billing.utility_billing import licensing  # noqa: PLC0415

		if licensing.is_control():
			entry["items"] = control_items(entry["items"])
			return
		entry["items"] = trim(without_modules(entry["items"], modules_off()), roles)
		# /desk opens on this app's menu. The platform picks the menu holding most of what the user may read: for roles with few
		# screens here (complaints, gate, access) that was its own "Build" menu (v1.7.8, UI test of 2026-12-08).
		bootinfo["home_shell"] = SIDEBAR
