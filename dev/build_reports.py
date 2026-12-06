"""Developer tool (not part of the installed app). Creates the Script Reports from the registry in
utility_billing/utility_billing/mis.py, writes their .py/.js files, and rebuilds the module sidebar.
Run it after adding or changing a report, from ~/frappe-bench/sites on the dev site (developer mode):
    ../env/bin/python ../apps/utility_billing/dev/build_reports.py
It also creates the KPI Definition DocType if the site doesn't have it yet."""
import json
import re
from pathlib import Path

import frappe

MODULE = "Utility Billing"
APP = Path.home() / "frappe-bench/apps/utility_billing/utility_billing/utility_billing"
ROLES = ["Society Admin", "Billing Manager", "General Manager", "Billing Officer", "Meter Reader",
         "Cashier", "Recovery Officer", "Accounts Officer", "Management", "Billing Auditor"]
NONE = dict(read=0, write=0, create=0, delete=0, submit=0, cancel=0, amend=0, report=0, export=0,
            print=0, email=0, share=0, **{"import": 0})
EDIT = dict(NONE, read=1, write=1, create=1, report=1, export=1, print=1)
READ = dict(NONE, read=1, report=1, export=1, print=1)
SM = dict(NONE, read=1, write=1, create=1, delete=1, report=1, export=1, print=1, email=1, share=1)


def perms(editors):
	return [dict(SM, role="System Manager")] + [dict(EDIT if r in editors else READ, role=r) for r in ROLES]


def f(fieldname, fieldtype, label=None, **kw):
	d = {"fieldname": fieldname, "fieldtype": fieldtype}
	if label is not None:
		d["label"] = label
	d.update(kw)
	return d


KPI = {"name": "KPI Definition", "autoname": "field:kpi_code", "track_changes": 1, "title_field": "kpi_name",
       "show_title_field_in_link": 1, "search_fields": "kpi_name,area", "permissions": perms({"Society Admin", "Billing Manager"}),
       "fields": [
	       f("kpi_code", "Data", "Code", reqd=1, unique=1, in_list_view=1),
	       f("kpi_name", "Data", "KPI", reqd=1, in_list_view=1),
	       f("cb1", "Column Break"),
	       f("area", "Select", "Area", options="Billing\nCollections\nReceivables\nReadings\nControl", reqd=1, in_list_view=1,
	         in_standard_filter=1),
	       f("refresh", "Select", "Refresh", options="Live\nDaily", default="Live", in_list_view=1),
	       f("definition_section", "Section Break", "Definition"),
	       f("definition", "Small Text", "What It Means", reqd=1),
	       f("formula", "Small Text", "Formula", reqd=1),
	       f("cb2", "Column Break"),
	       f("data_source", "Small Text", "Data Source", reqd=1),
	       f("dimensions", "Data", "Can Be Split By"),
	       f("drill_section", "Section Break", "Drill-down"),
	       f("drill_down", "Small Text", "Drill-down Path"),
	       f("report", "Link", "Report", options="Report"),
       ]}


def build_kpi():
	if frappe.db.exists("DocType", "KPI Definition"):
		print("exists: KPI Definition")
		return
	doc = frappe.get_doc({"doctype": "DocType", "module": MODULE, "custom": 0, **KPI})
	doc.allow_import = 1
	doc.insert()
	print("created: KPI Definition")


def js_of(spec):
	filters = json.dumps(spec["filters"], indent=1)
	tokens = {"@today": "frappe.datetime.get_today()", "@month_start": "frappe.datetime.month_start()",
	          "@year_start": "frappe.datetime.year_start()"}
	for k, v in tokens.items():
		filters = filters.replace(json.dumps(k), v)
	return ("// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.\n"
	        "// Generated from utility_billing/utility_billing/mis.py by build_mis.py; edit the filters there.\n\n"
	        f'frappe.query_reports["{spec["name"]}"] = {{\n\tfilters: {filters},\n}};\n')


def py_of(spec):
	return ("# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.\n"
	        f'"""{spec["name"]}: see mis.py."""\n\n'
	        "from utility_billing.utility_billing import mis\n\n\n"
	        "def execute(filters=None):\n"
	        f'\treturn mis.run("{spec["key"]}", filters)\n')


def build_reports():
	from utility_billing.utility_billing import mis

	for spec in mis.REPORTS.values():
		roles = [{"role": r} for r in spec["roles"]]
		if frappe.db.exists("Report", spec["name"]):
			rep = frappe.get_doc("Report", spec["name"])
			rep.set("roles", roles)
			rep.ref_doctype = spec["ref_doctype"]
			# never a "background report" (increment 64): Frappe turns one on by itself after a slow run, and the page then shows only a queue
			rep.prepared_report, rep.disable_prepared_report_automation = 0, 1
			rep.save()
			print("updated:", spec["name"])
		else:
			frappe.get_doc({"doctype": "Report", "report_name": spec["name"], "ref_doctype": spec["ref_doctype"],
			                "report_type": "Script Report", "is_standard": "Yes", "module": MODULE, "roles": roles,
			                "prepared_report": 0, "disable_prepared_report_automation": 1}).insert()
			print("created:", spec["name"])
		folder = APP / "report" / frappe.scrub(spec["name"])
		folder.mkdir(parents=True, exist_ok=True)
		(folder / "__init__.py").touch()
		(folder / f"{frappe.scrub(spec['name'])}.py").write_text(py_of(spec), encoding="utf-8")
		(folder / f"{frappe.scrub(spec['name'])}.js").write_text(js_of(spec), encoding="utf-8")


GROUPS = [
	("Approvals", [("Page", "ub-approvals", "Approval Inbox"), ("DocType", "Approval Delegation")]),
	# Users and access in one place for the administrator (bug report 2026-11-16): who signs in, their roles and what each role may do
	("Users and Access", [("Page", "ub-users", "Society Users"), ("Page", "ub-rights", "Role Rights"),
	                      ("DocType", "User", "Users"), ("DocType", "Role", "Roles"), ("Page", "permission-manager", "Role Permissions"),
	                      ("DocType", "Custom Role", "Screen and Report Roles"),
	                      ("DocType", "User Permission", "User Permissions"), ("DocType", "User Access", "Society and Block Access"),
	                      ("Report", "Users, Roles and Rights"), ("Report", "Audit Log and User Activity"),
	                      ("Report", "Configuration Changes")]),
	("Consumers", [("Page", "ub-consumer-360", "Consumer 360"), ("DocType", "Consumer"), ("DocType", "Property"), ("DocType", "Connection"),
	               ("DocType", "Security Deposit")]),
	("Meter Readings", [("Page", "ub-readings", "Reading Dashboard"), ("Page", "ub-reading-entry", "Reading Entry"), ("Page", "ub-review", "Reading Review"), ("DocType", "Reading Cycle"), ("DocType", "Check Meter Reading"), ("DocType", "Meter Reading"), ("DocType", "Reading Route"),
	                    # the meter readers' phone app (increment 65): each phone session's evidence, the phones, the app's rules
	                    ("DocType", "Phone Reading Session", "Phone Reading Sessions"), ("DocType", "Reader Phone", "Reader Phones"),
	                    ("DocType", "Phone App Settings")]),
	# Bill Designer and templates (increment 27); the monthly solar rebate pool (increment 28)
	("Billing", [("DocType", "Bill Run"), ("DocType", "Utility Bill"), ("Page", "ub-bill-designer", "Bill Designer"), ("DocType", "Bill Template"),
	             ("DocType", "Solar Rebate Pool"), ("DocType", "Combined Bill"), ("DocType", "Tariff Adjustment"),
	             ("DocType", "Billing Account"), ("DocType", "Service Agreement")]),
	("Payments", [("Page", "ub-cash", "Cash Counter"), ("DocType", "Cashier Day"), ("DocType", "Payment Receipt"), ("DocType", "Fee Charge"),
	              ("DocType", "Account Adjustment"), ("DocType", "Refund"), ("DocType", "Settlement File"),
	              ("DocType", "Suspense Payment"), ("DocType", "Customer Ledger Entry"),
	              # online payment (v1.6): each try a resident made, and the society's own merchant accounts
	              ("DocType", "Online Payment", "Online Payments"), ("DocType", "Payment Gateway", "Payment Gateways")]),
	("Messages", [("DocType", "Message Log"), ("DocType", "Broadcast"), ("DocType", "Notification Template"), ("DocType", "Messaging Provider")]),
	("Service Requests", [("DocType", "Service Request"), ("DocType", "Service Request Type")]),
	# complaint management (increment 87): shown only where the licence has Complaints and Field Jobs
	("Complaints", [("Page", "ub-service-dashboard", "Customer Services Dashboard"), ("DocType", "Complaint", "Complaints"), ("DocType", "Field Job", "Field Jobs"), ("DocType", "Outage", "Outages"), ("DocType", "Complaint Department", "Departments"),
	                ("DocType", "Complaint Type", "Complaint Types"), ("DocType", "Complaint Team", "Teams"),
	                # asset maintenance (v1.5)
	                ("DocType", "Maintenance Plan", "Maintenance Plans"), ("DocType", "Network Asset", "Assets"), ("DocType", "Store Part", "Store Parts"),
	                ("DocType", "Store Part Movement", "Parts Received and Issued")]),
	# the resident app (increment 91): residents, their houses (the desk's approvals) and phones
	("Resident App", [("DocType", "Resident House", "House Links"), ("DocType", "Resident", "Residents"), ("DocType", "Resident Phone", "Residents' Phones"),
	                  ("DocType", "Resident Notice", "Notices to Residents"),
	                  # v1.6: facility booking and the gate, switched on per society
	                  ("DocType", "Facility Booking", "Facility Bookings"), ("DocType", "Facility", "Facilities"),
	                  ("DocType", "Gate Pass", "Gate Passes"), ("DocType", "Gate Entry", "Gate Log"), ("DocType", "Gate Request", "Questions from the Gate"),
	                  ("DocType", "Blocked Visitor", "Blocked Visitors")]),
	("Corrections", [("DocType", "Bill Revision"), ("DocType", "Due Date Extension"), ("DocType", "Bill Dispute"), ("DocType", "Court Hold"), ("DocType", "Bulk Adjustment"),
	               ("DocType", "Installment Plan"), ("DocType", "Installment Request"), ("DocType", "Write Off")]),
	("Recovery", [("Page", "ub-recovery", "Defaulters and Recovery"), ("DocType", "Recovery Case"), ("DocType", "Recovery Run"),
	              ("DocType", "Recovery Notice"), ("DocType", "Recovery Target"),
	              ("DocType", "Former Occupant Balance", "Former Occupant Balances")]),
	("Revenue Assurance", [("DocType", "RA Finding", "Findings")]),
	("Period Control", [("DocType", "Billing Period"), ("DocType", "Year End Close"), ("DocType", "Run Snapshot"),
	                    ("DocType", "Opening Balance Import", "Opening Balances")]),
	# the Migration Workbench (increment 29)
	("Migration", [("DocType", "Migration Batch"), ("DocType", "Migration Profile"), ("DocType", "Parallel Run Month"), ("DocType", "Legacy Bill", "History from the Previous System")]),
	("Accounting", [("DocType", "GL Journal"), ("DocType", "Receivables Reconciliation"), ("DocType", "Ledger Account"),
	                ("DocType", "Journal Export Layout"), ("DocType", "Revenue Target")]),
	("Meters and Network", [("DocType", "Meter"), ("DocType", "Meter Profile", "Meter Profiles"), ("DocType", "Meter Store Movement"), ("Report", "Meter Stock"), ("Report", "Meter Store Movements"), ("DocType", "Grid Station"), ("DocType", "Feeder"), ("DocType", "Line Section"),
	                        ("DocType", "Transformer"), ("DocType", "Common Area Facility"), ("DocType", "Network Asset"), ("DocType", "DISCO Bill")]),
	("Integrations", [("DocType", "API Client"), ("DocType", "Event Subscription"), ("DocType", "API Event Delivery"), ("DocType", "API Call Log")]),
	("Reports", []),  # filled from the registry (scheduled report e-mails, FS-RPT-44, are parked by the user)
	# AI analytics (increment 24): off until a society switches each feature on in AI Settings
	("AI Analytics", [("Page", "ub-ask", "Ask Your Data"), ("Report", "Unusual Consumption Scores"), ("DocType", "AI Settings"), ("DocType", "AI Log")]),
	# SoftVerx's own licence billing (increment 24): the control site invoices; a society's site sets its key and reports usage
	("Licensing", [("DocType", "Licence Settings"), ("DocType", "Licence Usage"), ("DocType", "Licence Client"), ("DocType", "Licence Invoice"),
	               ("DocType", "Licence Payment"), ("Report", "Licence Receivables"), ("Report", "Licence Revenue")]),
	("Setup", [("DocType", "Society"), ("DocType", "Society Onboarding", "Onboarding Checklist"), ("DocType", "Tariff"), ("DocType", "Charge Type"), ("DocType", "Tax"), ("DocType", "Consumer Category"),
	           ("DocType", "Fee Type"), ("DocType", "Cash Counter"), ("DocType", "Reason Code"),
	           ("DocType", "Reading Exception Code"), ("DocType", "Connection Flag Type"), ("DocType", "Utility Type"), ("DocType", "KPI Definition")]),
]


def build_sidebar():
	from utility_billing.utility_billing import mis

	doc = frappe.get_doc("Sidebar", "Utility Management System")  # named by its title: renaming it would change every desk address
	doc.items = []
	doc.append("items", {"type": "Link", "label": "Dashboard", "link_type": "Page", "link_to": "ub-dashboard", "child": 0})
	for section, links in GROUPS:
		if section == "Reports":
			links = [("DocType", "Board Pack", "Board Packs")] + [("Report", s["name"]) for s in mis.REPORTS.values()]  # the monthly pack first (v1.7)
		doc.append("items", {"type": "Section Break", "label": section, "collapsible": 1})
		for link_type, name, *label in links:
			doc.append("items", {"type": "Link", "label": label[0] if label else name, "link_type": link_type, "link_to": name, "child": 1})
	for n, i in enumerate(doc.items, start=1):
		i.idx = n
	doc.save()
	print("sidebar sections:", [s for s, _l in GROUPS], "items:", len(doc.items))


GONE = ["Detection Bills and Abnormal Consumption"]  # split into Detection Bills and Abnormal Consumption (increment 64)


def remove_gone():
	for name in GONE:
		if frappe.db.exists("Report", name):
			frappe.delete_doc("Report", name, force=True, ignore_permissions=True)
			print("removed:", name)


frappe.init(site="ub.localhost", sites_path=".")
frappe.connect()
build_kpi()
remove_gone()
frappe.db.commit()
build_reports()
build_sidebar()
frappe.db.commit()
frappe.destroy()
