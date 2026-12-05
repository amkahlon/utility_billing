# Copyright (c) 2026, SoftVerx and contributors
# For license information, please see license.txt
"""A utility the site supplies. Since v1.4.3 (user, 2026-12-05: "from where do we activate/de-activate a utility for a society? i want
to remove Gas from the drop down list"; then "Yes"): an untick of Enabled takes the utility out of every utility list (queries.py),
and is refused while the utility is still in use, so nothing in use disappears from its forms."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import nowdate


class UtilityType(Document):
	def validate(self):
		if self.is_new() or self.enabled or not self.has_value_changed("enabled"):
			return
		in_use = in_use_by(self.name)
		if in_use:
			frappe.throw(_("{0} is still in use ({1}), so it can't be turned off. Close those first.").format(self.name, ", ".join(in_use)))


def in_use_by(utility) -> list[str]:
	"""What still uses a utility: open connections, tariffs in force, meters installed or issued."""
	found = []
	for label, doctype, filters in (
		(_("connections"), "Connection", {"utility": utility, "status": ["in", ["Applied", "Active", "Disconnected"]]}),
		(_("tariffs"), "Tariff", {"utility": utility, "docstatus": 1, "effective_to": ["is", "not set"]}),
		(_("tariffs"), "Tariff", {"utility": utility, "docstatus": 1, "effective_to": [">=", nowdate()]}),
		(_("meters"), "Meter", {"utility": utility, "status": ["in", ["Installed", "Issued"]]}),
	):
		n = frappe.db.count(doctype, filters)
		if n:
			found.append(f"{n} {label}")
	return found
