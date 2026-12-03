# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A visit by field staff (increment 89). The rules are in utility_billing/utility_billing/fieldjobs.py: the job changes only through
its steps (the phone's, and the office's assign and cancel), and is never deleted."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import cint, cstr, getdate, now_datetime


class FieldJob(Document):
	def autoname(self):
		self.name = make_autoname(f"JOB-{self.society}-{getdate(now_datetime()).strftime('%y')}-.#####")

	def validate(self):
		if not self.flags.via_action:
			before = None if self.is_new() else self.get_doc_before_save()
			if not before:
				frappe.throw(_("A field job is made by its complaint or service request, not by hand."))
			for f in self.meta.fields:  # only the steps change a job: the form can't
				if f.fieldtype not in ("Section Break", "Column Break", "Table") and cstr(self.get(f.fieldname)) != cstr(before.get(f.fieldname)):
					self.set(f.fieldname, before.get(f.fieldname))
			if len(self.events) != len(before.events):
				frappe.throw(_("A field job's history can't be changed."))
		self.job_title = cstr(self.title)[:140]

	def on_trash(self):
		if not self.flags.allow_delete:
			frappe.throw(_("A field job is never deleted. Cancel it, with the reason."))

	def onload(self):
		self.set_onload("source_status", frappe.db.get_value(self.source_doctype, self.source_name, "status") if self.source_name else None)

