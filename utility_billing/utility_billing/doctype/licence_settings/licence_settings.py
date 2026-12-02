# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


def check_ai_modules(doc):
	"""A module row can't end before it starts, and a society has one row of a module in force at a time (Licence Settings and
	Licence Client). The rows are the AI Add-on and, since increment 87, the product's other modules."""
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	for r in doc.get("ai_modules") or []:
		r.module = r.module if r.module in licensing.MODULES else licensing.ADD_ON
		if r.to_date and getdate(r.to_date) < getdate(r.from_date):
			frappe.throw(_("Row {0}: the {1} ends before it starts.").format(r.idx, r.module))
	rows = doc.get("ai_modules") or []
	for a in rows:
		for b in rows:
			if (a.idx < b.idx and a.module == b.module and (a.society or "") == (b.society or "")
			        and a.plan != "Suspended" and b.plan != "Suspended"):
				a_end, b_end = getdate(a.to_date or "2999-12-31"), getdate(b.to_date or "2999-12-31")
				if getdate(a.from_date) <= b_end and getdate(b.from_date) <= a_end:
					frappe.throw(_("Rows {0} and {1}: {2} has two {3} rows for the same days.").format(
						a.idx, b.idx, a.society or _("every society"), a.module))


class LicenceSettings(Document):
	def validate(self):
		from utility_billing.utility_billing import licensing  # noqa: PLC0415

		check_ai_modules(self)
		self.ai_annual_fee = licensing.annual_fee(self.ai_monthly_fee, self.ai_annual_discount)

	def on_update(self):
		frappe.cache.delete_value("bootinfo")  # a module switched on or off changes every user menu at once (increment 87)
