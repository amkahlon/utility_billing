# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A society's monthly board pack (v1.7, FS-RPT-48, FS-MGT-06): one PDF of the month's figures, made by boardpack.py."""

import frappe
from frappe import _
from frappe.model.document import Document


class BoardPack(Document):
	def before_insert(self):
		if not self.flags.from_boardpack:
			frappe.throw(_("A board pack is made by the system: use Make Board Pack."))

	def on_trash(self):
		if "System Manager" not in frappe.get_roles():
			frappe.throw(_("A board pack is kept. Make it again to replace its PDF."))
