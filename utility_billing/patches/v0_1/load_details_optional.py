# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A load change no longer requires the "Load details" document (user, 2026-12-04, through the resident app's session: "Keep all
asking details for such service requests simple and to the point ... only mandatory details")."""

import frappe


def execute():
	frappe.db.sql("""update `tabService Document Template` set mandatory = 0
	                 where document_name = 'Load details' and parenttype = 'Service Request Type'""")
