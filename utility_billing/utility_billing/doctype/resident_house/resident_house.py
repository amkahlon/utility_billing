# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""A resident linked to a house (increment 91; APP-03, 04, OFF-04). Changed only through the app and the desk's buttons."""

import frappe
from frappe import _
from frappe.model.document import Document


class ResidentHouse(Document):
	def validate(self):
		if not self.flags.via_action:
			if self.is_new():
				frappe.throw(_("A resident is linked from the app, with the bill's code or a request to the desk."))
			before = self.get_doc_before_save()
			for f in self.meta.fields:
				if f.fieldtype not in ("Section Break", "Column Break"):
					self.set(f.fieldname, before.get(f.fieldname))
		if self.connection and not self.holder_id_hint:
			holder = frappe.db.get_value("Connection", self.connection, "consumer")
			number = "".join(ch for ch in (frappe.db.get_value("Consumer", holder, "id_number") or "") if ch.isdigit())
			self.holder_id_hint = number[-4:] or None

	def on_trash(self):
		frappe.throw(_("A link is ended, not deleted."))
