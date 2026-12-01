# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 68: the phone-app screens take the names the menu gives them (user, 2026-12-01: "Rename screens"). Runs before
the DocTypes are synced, so the records and tables carry over under their new names; a site without them has nothing to do."""

import frappe

RENAMES = [  # children first: their parents' Table fields name them
	("Field Reading Value", "Phone Reading Value"),
	("Field Reading Photo", "Phone Reading Photo"),
	("Field Reading", "Phone Reading Session"),
	("Field Device", "Reader Phone"),
	("Field App Settings", "Phone App Settings"),
]


def execute():
	for old, new in RENAMES:
		if frappe.db.exists("DocType", old) and not frappe.db.exists("DocType", new):
			frappe.rename_doc("DocType", old, new, force=True)
	# a session's photographs were attached to it under the old name; the link field is renamed, File's dynamic one may not be
	frappe.db.sql("update `tabFile` set attached_to_doctype = 'Phone Reading Session' where attached_to_doctype = 'Field Reading'")
