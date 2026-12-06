# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Facility Booking (v1.6, FAC-03 to 06): a house's booking of a facility. The rules are the facility's (facilities.check); the
steps (approve, refuse, cancel, done) are facilities' own functions, which charge and reverse the fee and deposit."""

import frappe
from frappe import _
from frappe.model.document import Document

from utility_billing.utility_billing import facilities


class FacilityBooking(Document):
	def validate(self):
		if self.is_new():
			facilities.prepare(self)
		elif self.has_value_changed("status") and not self.flags.step:
			frappe.throw(_("Use the booking's buttons to change its status."))

	def after_insert(self):
		facilities.after_booked(self)

	def on_trash(self):
		if self.fee_charge or self.deposit_charge:
			frappe.throw(_("This booking was charged. Cancel it instead."))
