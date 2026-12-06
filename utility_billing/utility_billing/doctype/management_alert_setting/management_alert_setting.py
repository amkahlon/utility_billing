# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""What one manager wants to be told on their phone (v1.7, FS-MGT-05). Set from the staff app's management mode."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt


class ManagementAlertSetting(Document):
	def validate(self):
		self.approvals_after_days = min(max(cint(self.approvals_after_days), 0), 60)
		for field in ("losses_above", "collection_below"):
			value = flt(self.get(field))
			if value < 0 or value > 200:
				frappe.throw(_("{0} is a percentage from 0 to 200 (0: don't tell me).").format(_(self.meta.get_label(field))))
			self.set(field, value)
