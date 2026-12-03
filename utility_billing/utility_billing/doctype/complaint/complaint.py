# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A resident's complaint (increment 87). The rules are in utility_billing/utility_billing/complaints.py; here the record keeps itself
in order: it is numbered from the society's one series, takes its priority and time limit from its type, refuses a repeat of an open
complaint, finds its team, and lets its status and results change only through the steps of complaints.py."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import cint, cstr, get_datetime, getdate, now_datetime

from utility_billing.utility_billing import complaints, rights

# set by the steps in complaints.py, never typed on the form
PROTECTED = ("society", "status", "team", "assigned_to", "priority", "time_limit_hours", "due_by", "registered_on", "registered_by",
             "assigned_on", "started_on", "resolved_on", "resolved_by", "closed_on", "closed_reason", "close_after", "resolution_note",
             "resolution_photo", "rating", "rating_note", "reopen_count", "reopened_on", "reject_reason", "duplicate_of", "department",
             "complaint_type", "property", "connection")


class Complaint(Document):
	def autoname(self):
		# one series per society, whatever the complaint came through (PKG-02)
		self.name = make_autoname(f"CMP-{self.society}-{getdate(self.registered_on).strftime('%y')}-.#####")

	def before_insert(self):
		self.fill_house()
		complaints.require_module(self.society)
		if not self.flags.from_app:
			rights.require("complaints.desk")
		self.status, self.registered_on, self.registered_by = complaints.REGISTERED, now_datetime(), frappe.session.user
		self.source = self.source or "Office"
		for f in ("team", "assigned_to", "assigned_on", "started_on", "resolved_on", "closed_on", "resolution_note", "rating", "duplicate_of"):
			self.set(f, None)
		self.events = []
		self.set_from_type()
		existing = complaints.find_open(self.society, self.complaint_type, self.property)
		if existing and not self.flags.allow_duplicate:
			e = frappe.db.get_value("Complaint", existing, ["status", "registered_on"], as_dict=True)
			frappe.throw(_("This complaint is already registered for this house: {0}, {1} since {2}. Open it instead of registering it again.").format(
				frappe.utils.get_link_to_form("Complaint", existing), _(e.status).lower(), frappe.utils.format_datetime(e.registered_on, "dd-MM-yyyy HH:mm")),
				exc=complaints.DuplicateComplaint, title=_("Already registered"))
		self.log("Registered", _("By {0}.").format(_(self.source).lower() if self.source != "App" else _("the resident's app")))
		self.auto_assign()

	def validate(self):
		complaints.require_module(self.society)
		self.reporter_mobile = cstr(self.reporter_mobile).strip() or None
		before = None if self.is_new() else self.get_doc_before_save()
		if before and not self.flags.via_action:
			for f in PROTECTED:  # the form can't move a complaint on, or rewrite what was done: only the steps do
				if cstr(self.get(f)) != cstr(before.get(f)):
					self.set(f, before.get(f))
			if len(self.events) != len(before.events) or any(
				(a.action, cstr(a.note), cint(a.internal), cstr(a.to_status)) != (b.action, cstr(b.note), cint(b.internal), cstr(b.to_status))
				for a, b in zip(self.events, before.events, strict=True)):
				frappe.throw(_("A complaint's history can't be changed."))
		t = frappe.get_cached_doc("Complaint Type", self.complaint_type)
		if t.society != self.society or t.department != self.department:
			frappe.throw(_("{0} isn't a complaint type of this department.").format(t.type_name))
		if not self.property and not cint(t.common_area):
			frappe.throw(_("Choose the house (or its account). Only a complaint about a street, park or building goes without one."))
		if not self.property and not (cstr(self.location_note).strip() or (self.latitude and self.longitude)):
			frappe.throw(_("Say where it is: a few words, or a pin on the map."))
		for doctype, value in (("Property", self.property), ("Connection", self.connection)):
			if value and frappe.db.get_value(doctype, value, "society") != self.society:
				frappe.throw(_("{0} {1} isn't in society {2}.").format(_(doctype), value, self.society))
		if self.bill_dispute and frappe.db.get_value("Bill Dispute", self.bill_dispute, "connection") != self.connection:
			frappe.throw(_("Bill dispute {0} is about another account.").format(self.bill_dispute))
		where = self.house_no or frappe.db.get_value("Property", self.property, "property_no") if self.property else cstr(self.location_note)[:40]
		self.complaint_title = ", ".join(x for x in (t.type_name, where) if x)[:140]

	def after_insert(self):
		complaints.tell_resident(self, " ".join(x for x in (
			_("Your complaint is registered: {0}, number {1}.").format(self.type_name or "", self.name), complaints.expected_text(self)) if x))

	def on_trash(self):
		if not self.flags.allow_delete:
			frappe.throw(_("A complaint is never deleted. Reject it or mark it a duplicate, with the reason."))

	# ---- helpers the steps use
	def fill_house(self):
		"""The house from the account or the account from the house, and the resident's name and mobile where the desk left them empty."""
		if self.connection and not self.property:
			self.property = complaints.property_of(self.connection)
		if self.property:
			p = frappe.db.get_value("Property", self.property, ["society", "property_no", "block"], as_dict=True)
			self.society, self.house_no, self.block = self.society or p.society, p.property_no, p.block
		if self.connection:
			c = frappe.db.get_value("Connection", self.connection, ["consumer", "consumer_name"], as_dict=True)
			self.reporter_name = self.reporter_name or (c and c.consumer_name)
			self.reporter_mobile = self.reporter_mobile or (c and frappe.db.get_value("Consumer", c.consumer, "mobile_no"))
		if self.complaint_type and not self.department:
			self.department = frappe.db.get_value("Complaint Type", self.complaint_type, "department")
		if not self.society and self.department:
			self.society = frappe.db.get_value("Complaint Department", self.department, "society")

	def set_from_type(self, keep_registered=False):
		t = frappe.get_cached_doc("Complaint Type", self.complaint_type)
		if not cint(t.enabled) or not cint(frappe.db.get_value("Complaint Department", t.department, "enabled")):
			frappe.throw(_("{0} is switched off; choose another complaint type.").format(t.type_name))
		self.department, self.priority, self.time_limit_hours = t.department, t.priority, cint(t.time_limit_hours)
		self.type_name, self.department_name = t.type_name, frappe.db.get_value("Complaint Department", t.department, "department_name")
		self.due_by = complaints.add_to(get_datetime(self.registered_on), self.time_limit_hours)

	def auto_assign(self):
		block = frappe.db.get_value("Property", self.property, "block") if self.property else None
		team = complaints.team_for(self.department, block)
		if team:
			self.team, self.assigned_on, old = team, now_datetime(), self.status
			self.status = complaints.ASSIGNED
			self.log("Assigned", _("To {0}.").format(frappe.db.get_value("Complaint Team", team, "team_name")), old=old, by="Administrator")

	def log(self, action, note=None, internal=0, old=None, by=None):
		self.append("events", {"at": now_datetime(), "by": by or frappe.session.user, "action": action, "from_status": old,
		                       "to_status": self.status, "note": cstr(note).strip() or None, "internal": cint(internal)})
