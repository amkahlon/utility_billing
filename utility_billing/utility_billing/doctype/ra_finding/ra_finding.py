# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""RA Finding: one revenue assurance finding as a case (FS-RA-09). The checks create it (revenue_assurance.py); people acknowledge
it, assign it, investigate, escalate it when it is beyond them, and close it with a result and the document that settled it (a
detection bill, a bill revision, a correction). Only a Billing Manager or General Manager reopens a closed finding; an escalated
one is decided by the person it was escalated to or by one of those managers (increment 83, AI-RA-06)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, now_datetime
from utility_billing.utility_billing import rights

MANAGERS = {"System Manager", "Billing Manager", "General Manager"}


class RAFinding(Document):
	def validate(self):
		self.finding_title = f"{(self.check_type or '')[6:]}: {self.subject or ''}".strip(": ")
		before = self.get_doc_before_save()
		was = before.status if before else None
		if self.assigned_to and self.status == "Open":
			self.status = "Assigned"
		if self.status == "Assigned" and not self.assigned_to:
			frappe.throw(_("Choose who the finding is assigned to."))
		user = frappe.session.user
		if self.status != "Open" and not self.acknowledged_on:  # the first time someone takes it up, whatever they do with it
			self.acknowledged_by, self.acknowledged_on = user, now_datetime()
		if was == "Escalated" and self.status != "Escalated" and not (rights.can("ra.manage") or user == before.escalated_to):
			raise frappe.PermissionError(_("An escalated finding is decided by the person it was escalated to, or by a Billing Manager or General Manager."))
		if self.status == "Escalated":
			if not self.escalated_to or not (self.escalation_reason or "").strip():
				frappe.throw(_("Choose who the finding is escalated to, and say why."))
			if was != "Escalated":
				self.escalated_by, self.escalated_on = user, now_datetime()
				self.flags.tell_escalated = True
		if self.status == "Closed":
			if not self.result:
				frappe.throw(_("Choose the result before closing the finding."))
			if self.result != "No issue" and not (self.result_document or (self.notes or "").strip()):
				frappe.throw(_("Name the document that settled it, or write what was done in the notes."))
			if flt(self.amount_recovered) < 0:
				frappe.throw(_("The amount recovered can't be negative."))
			if was != "Closed":
				self.closed_by, self.closed_on = frappe.session.user, now_datetime()
		elif was == "Closed":
			if not rights.can("ra.manage"):
				raise frappe.PermissionError(_("Only a Billing Manager or General Manager reopens a closed finding."))
			self.closed_by = self.closed_on = None

	def on_update(self):
		if self.flags.tell_escalated:
			from utility_billing.utility_billing import access  # noqa: PLC0415

			access._notify([self.escalated_to], self, _("Revenue assurance finding {0} was escalated to you: {1}").format(self.name, self.finding_title))
