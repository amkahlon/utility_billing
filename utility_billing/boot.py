# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Adds the browser files' version (see ui_version.py) and the user's landing page to the page's boot information."""

import frappe

import utility_billing
from utility_billing import version
from utility_billing.ui_version import ui_version
from utility_billing.utility_billing import rights


def home_page(roles=None) -> str:
	"""Where the app opens for this user: the dashboard for those who may see it, else the screen their role works in. Meter readers
	and cashiers used to land on the dashboard and get "No permission for Page" (bug report 2026-11-16)."""
	roles = set(roles if roles is not None else frappe.get_roles())
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	if licensing.is_control():
		return "ub-control"  # the SoftVerx control site opens on its own overview (v1.2)
	if rights.can("dashboard.view", roles=roles):
		return "ub-dashboard"
	if "Cashier" in roles:
		return "ub-cash"
	if "Meter Reader" in roles:
		return "ub-readings"
	if "Billing Auditor" in roles:
		return "ub-consumer-360"
	# v1.7.8 (UI test of 2026-12-08): these roles were sent to the dashboard, which they may not open, so they got "Not permitted"
	# and the platform's own menu instead of theirs
	if roles & {"Complaint Officer", "Complaint Supervisor"}:
		return "ub-service-dashboard"
	if "Access Manager" in roles:
		return "ub-users"
	if "Licence Manager" in roles:
		return "List/Licence Client"
	if "Field Staff" in roles:
		return "List/Field Job"
	if "Gate Guard" in roles:
		return "List/Gate Entry"
	return "List/Connection"


PARENT_FIELDS = ("society", "utility", "feeder")


def link_parents() -> dict[str, list[str]]:
	"""{DocType: the parent fields it carries (society, utility, feeder)} for the app's DocTypes: a picker for one of them on any list,
	report or form offers only the records that match the parent already chosen on the screen (user's request 2026-11-16: "when block
	A is selected, only its route should be offered ... application wide for all filters")."""
	key = "ub-link-parents"
	cached = frappe.cache.get_value(key)
	if cached is not None:
		return cached
	rows = frappe.db.sql("""select f.parent, f.fieldname, f.options from `tabDocField` f join `tabDocType` d on d.name = f.parent
	                        where d.module = 'Utility Billing' and d.istable = 0 and f.fieldtype = 'Link' and f.fieldname in %(f)s""",
	                     {"f": PARENT_FIELDS}, as_dict=True)
	targets = {"society": "Society", "utility": "Utility Type", "feeder": "Feeder"}
	out = {}
	for r in rows:
		if r.options == targets[r.fieldname]:
			out.setdefault(r.parent, []).append(r.fieldname)
	frappe.cache.set_value(key, out, expires_in_sec=3600)
	return out


def desk_home(home) -> str:
	"""The Page the desk opens at /desk: the user's own screen when it is a page, else the dashboard, which sends them on. Never the
	apps screen with the platform's and other apps' icons (user, 2026-11-21; increment 42)."""
	return home if "/" not in home else "ub-dashboard"


def boot_session(bootinfo):
	bootinfo.ub_ui_version = ui_version()
	bootinfo.ub_home = home_page()
	if bootinfo.get("home_page") != "setup-wizard":
		bootinfo.home_page = desk_home(bootinfo.ub_home)
	from utility_billing import menu  # noqa: PLC0415

	menu.apply(bootinfo)  # each role's sidebar lists the screens it works in (increment 44)
	label_sidebar(bootinfo)
	if "System Manager" not in frappe.get_roles():
		# the sidebar's app switcher lists only this app: not the platform ("Framework") or another app installed beside it
		for app in bootinfo.get("app_data") or []:
			if app.get("app_name") != "utility_billing":
				app["on_apps_screen"] = False
	from utility_billing.install import PRODUCT_NAME  # noqa: PLC0415

	bootinfo.ub_product = {"name": PRODUCT_NAME, "publisher": "SoftVerx",
	                       "version": utility_billing.__version__, "label": version.label()}
	bootinfo.ub_rights = rights.mine()
	bootinfo.ub_link_parents = link_parents()


def label_sidebar(bootinfo):
	"""The sidebar's header says "Smart UMS" (user, 2026-12-04: "Yes, Smart UMS"), or "SoftVerx Control" on the control site. The
	sidebar record keeps its name, "Utility Management System", because the name is part of every desk address; only the label
	the desk shows changes."""
	from utility_billing import menu  # noqa: PLC0415
	from utility_billing.install import PRODUCT_NAME  # noqa: PLC0415
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	label = "SoftVerx Control" if licensing.is_control() else PRODUCT_NAME
	for entry in (bootinfo.get("module_sidebars") or {}).values():
		if isinstance(entry, dict) and entry.get("name") == menu.SIDEBAR:
			entry["label"] = label
