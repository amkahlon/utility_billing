# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from utility_billing.utility_billing import complaints


class ComplaintType(Document):
	def validate(self):
		self.society = frappe.db.get_value("Complaint Department", self.department, "society")
		complaints.require_module(self.society)
		self.type_name = (self.type_name or "").strip()
		if cint(self.time_limit_hours) < 0:
			frappe.throw(_("The time limit can't be less than zero."))
		if frappe.db.exists("Complaint Type", {"department": self.department, "type_name": self.type_name, "name": ["!=", self.name]}):
			frappe.throw(_("This department already has the complaint type {0}.").format(self.type_name))

	def on_trash(self):
		if frappe.db.exists("Complaint", {"complaint_type": self.name}):
			frappe.throw(_("{0} has complaints. Switch it off instead of deleting it.").format(self.type_name))
