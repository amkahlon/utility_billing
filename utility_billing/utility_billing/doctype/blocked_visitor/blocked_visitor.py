# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Blocked Visitor (v1.6, GATE-05): a person or vehicle the society doesn't let in. The guard is warned at the gate."""

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import gate


class BlockedVisitor(Document):
	def validate(self):
		self.visitor_phone = gate.clean_phone(self.visitor_phone) or None
		self.vehicle_no = gate.clean_vehicle(self.vehicle_no) or None
		self.visitor_name = (self.visitor_name or "").strip() or None
		if not (self.visitor_name or self.visitor_phone or self.vehicle_no):
			frappe.throw(_("Enter a name, a phone or a vehicle number."))
