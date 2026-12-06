# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Facility (v1.6, FAC-01, 02): a hall, court or other place of the society that houses book, with its hours, slots, rules, fee
and deposit."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from utility_billing.utility_billing import facilities


class Facility(Document):
	def validate(self):
		start, end = facilities.minutes(self.open_from), facilities.minutes(self.open_to)
		if end <= start:
			frappe.throw(_("The facility closes after it opens."))
		if cint(self.slot_minutes) < 15 or cint(self.slot_minutes) > end - start:
			frappe.throw(_("A slot is at least 15 minutes and fits inside the opening hours."))
		if not any(cint(self.get(d)) for d in facilities.DAYS):
			frappe.throw(_("Tick at least one day."))
		self.capacity = max(cint(self.capacity), 1)
		self.max_slots = max(cint(self.max_slots), 1)
		for f in ("fee_type", "deposit_fee_type"):
			if self.get(f) and frappe.db.get_value("Fee Type", self.get(f), "society") != self.society:
				frappe.throw(_("Fee type {0} belongs to another society.").format(self.get(f)))
		if (flt(self.fee) or flt(self.deposit)) and not self.fee_type:
			frappe.throw(_("Choose the fee type the fee and deposit are charged under."))
		for row in self.blocked_dates or []:
			if row.to_date and getdate(row.to_date) < getdate(row.from_date):
				frappe.throw(_("Row {0}: the blocked days end after they start.").format(row.idx))

	def on_trash(self):
		if frappe.db.exists("Facility Booking", {"facility": self.name}):
			frappe.throw(_("This facility has bookings. Close it for booking instead."))
