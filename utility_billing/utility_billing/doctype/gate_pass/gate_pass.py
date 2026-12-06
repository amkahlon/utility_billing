# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Gate Pass (v1.6, GATE-01, 02): a house's pass for a visitor, a delivery or a service worker, one-time or for regular days."""

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import gate


class GatePass(Document):
	def validate(self):
		gate.prepare_pass(self)

	def on_trash(self):
		if frappe.db.exists("Gate Entry", {"gate_pass": self.name}):
			frappe.throw(_("This pass was used at the gate. Cancel it instead."))
