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
		check_routing(self, "department", self.department, _("Choose a team of this department."))


def check_routing(doc, scope_field, scope, wrong_team):
	"""Send To, Default Team and Default Person agree (increment 90): a chosen team needs a team of the right department or society; a
	default person must be a member of a team there."""
	doc.send_to = doc.send_to or complaints.BLOCK_TEAM
	if doc.send_to not in complaints.SEND_TO:
		frappe.throw(_("Choose where it is sent."))
	if doc.send_to != complaints.CHOSEN_TEAM:
		doc.default_team = None
	elif not doc.default_team:
		frappe.throw(_("Choose the default team."))
	elif frappe.db.get_value("Complaint Team", doc.default_team, scope_field) != scope:
		frappe.throw(wrong_team)
	if doc.default_person:
		teams = [doc.default_team] if doc.default_team else frappe.get_all("Complaint Team", filters={scope_field: scope}, pluck="name")
		if not frappe.db.exists("Complaint Team Member", {"parent": ["in", teams or ["-"]], "parenttype": "Complaint Team", "user": doc.default_person}):
			frappe.throw(_("{0} isn't a member of {1}.").format(
				frappe.db.get_value("User", doc.default_person, "full_name") or doc.default_person,
				frappe.db.get_value("Complaint Team", doc.default_team, "team_name") if doc.default_team else _("any of its teams")))

	def on_trash(self):
		if frappe.db.exists("Complaint", {"complaint_type": self.name}):
			frappe.throw(_("{0} has complaints. Switch it off instead of deleting it.").format(self.type_name))
