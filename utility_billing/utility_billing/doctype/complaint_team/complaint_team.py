# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import complaints


class ComplaintTeam(Document):
	def validate(self):
		self.society = frappe.db.get_value("Complaint Department", self.department, "society")
		complaints.require_module(self.society)
		self.team_name = (self.team_name or "").strip()
		seen = set()
		for m in self.members:
			if m.user in seen:
				frappe.throw(_("{0} is listed twice.").format(m.user))
			seen.add(m.user)
		for b in self.blocks:
			b.block = (b.block or "").strip()

	def on_trash(self):
		if frappe.db.exists("Complaint", {"team": self.name}):
			frappe.throw(_("{0} has complaints. Switch it off instead of deleting it.").format(self.team_name))
