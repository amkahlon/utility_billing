# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


def check_ai_modules(doc):
	"""An AI module's end date can't be before its start (Licence Settings and Licence Client)."""
	for r in doc.get("ai_modules") or []:
		if r.to_date and getdate(r.to_date) < getdate(r.from_date):
			frappe.throw(_("Row {0}: {1} ends before it starts.").format(r.idx, _(r.module)))


class LicenceSettings(Document):
	def validate(self):
		check_ai_modules(self)
