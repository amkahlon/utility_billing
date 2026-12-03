# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""An outage or planned shutdown (increment 88). The rules are in utility_billing/utility_billing/outages.py."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import cstr, get_datetime, getdate, now_datetime

from utility_billing.utility_billing import licensing, outages, rights

PROTECTED = ("society", "status", "scope", "feeder", "transformer", "block", "utility", "restored_on", "restored_by", "houses_count",
             "complaints_linked", "notices_sent", "starts_on")


class Outage(Document):
	def autoname(self):
		self.name = make_autoname(f"OUT-{self.society}-{getdate(self.starts_on).strftime('%y')}-.#####")

	def before_insert(self):
		licensing.require_module(licensing.COMPLAINTS, self.society)
		rights.require("complaints.outages")
		self.starts_on = get_datetime(self.starts_on) if self.starts_on else now_datetime()
		self.check_scope()
		self.set("houses", outages.affected(self))
		self.houses_count = len(self.houses)
		if not self.houses_count:
			frappe.throw(_("No house with an active account is behind {0}.").format(outages.where(self)))
		self.status = outages.PLANNED if self.starts_on > now_datetime() else outages.ACTIVE
		self.planned = 1 if self.status == outages.PLANNED else self.planned
		self.restored_on = self.restored_by = None
		self.complaints_linked = self.notices_sent = 0
		self.recorded_by = frappe.session.user

	def validate(self):
		licensing.require_module(licensing.COMPLAINTS, self.society)
		before = None if self.is_new() else self.get_doc_before_save()
		if before and not self.flags.via_action:
			for f in PROTECTED:  # where it is and whether it is on change only through the steps
				if cstr(self.get(f)) != cstr(before.get(f)):
					self.set(f, before.get(f))
			if [h.property for h in self.houses] != [h.property for h in before.houses]:
				frappe.throw(_("The houses of an outage are kept as they were when it was recorded."))
		if self.expected_restoration and get_datetime(self.expected_restoration) <= get_datetime(self.starts_on):
			frappe.throw(_("Supply can't be expected back before the outage starts."))
		if self.department and frappe.db.get_value("Complaint Department", self.department, "society") != self.society:
			frappe.throw(_("{0} isn't a department of this society.").format(self.department))
		self.outage_title = ", ".join(x for x in (outages.where(self), self.cause) if x)[:140]

	def after_insert(self):
		if self.status == outages.ACTIVE:
			outages.start(self)
		else:
			outages.announce(self, "planned")

	def on_trash(self):
		if not self.flags.allow_delete:
			frappe.throw(_("An outage is never deleted. Cancel it, with the reason."))

	def check_scope(self):
		need = {"Feeder": "feeder", "Transformer": "transformer", "Block": "block"}.get(self.scope)
		for f in ("feeder", "transformer", "block"):
			if f != need:
				self.set(f, None)
		if need and not self.get(need):
			frappe.throw(_("Choose the {0}.").format(_(self.scope).lower()))
		if need in ("feeder", "transformer") and frappe.db.get_value(self.scope, self.get(need), "society") != self.society:
			frappe.throw(_("{0} {1} isn't in society {2}.").format(_(self.scope), self.get(need), self.society))
		if self.department and not self.utility:
			self.utility = frappe.db.get_value("Complaint Department", self.department, "utility")
