# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A resident's account in the resident app (increment 91). It changes through the app and the desk's buttons, never by hand."""

import frappe
from frappe import _
from frappe.model.document import Document


class Resident(Document):
	def validate(self):
		if not self.flags.ignore_permissions and not self.is_new():
			before = self.get_doc_before_save()
			for f in ("status", "pin_hash", "mobile_no", "full_name", "muted_events", "society"):
				self.set(f, before.get(f))  # the resident changes these in the app; the office blocks with its button

	def on_trash(self):
		frappe.throw(_("An app account is deleted from the app (its details are removed and its history kept), not here."))
