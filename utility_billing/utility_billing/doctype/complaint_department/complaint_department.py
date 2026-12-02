# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import complaints


class ComplaintDepartment(Document):
	def validate(self):
		complaints.require_module(self.society)
		self.department_name = (self.department_name or "").strip()
		if frappe.db.exists("Complaint Department", {"society": self.society, "department_name": self.department_name, "name": ["!=", self.name]}):
			frappe.throw(_("{0} already has a department called {1}.").format(self.society, self.department_name))

	def on_trash(self):
		if frappe.db.exists("Complaint", {"department": self.name}):
			frappe.throw(_("{0} has complaints. Switch it off instead of deleting it.").format(self.department_name))
