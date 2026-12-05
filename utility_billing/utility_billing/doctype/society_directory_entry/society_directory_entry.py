# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""On the SoftVerx control site: a society that offers the resident app, as its site last sent it (increment 91, APP-01). Since
v1.4.1 the SoftVerx admin may change the server address (user: "Softverx admin should have the edit option on directory entry page
so that a change in server may be edited"); a changed address is kept when the society's site sends its directory again."""

import frappe
from frappe.model.document import Document


class SocietyDirectoryEntry(Document):
	def validate(self):
		if self.is_new() or not self.has_value_changed("site_url"):
			return
		self.site_url = (self.site_url or "").strip().rstrip("/")
		# an address typed here stays; a cleared one goes back to the client's site address until its site sends its own again
		self.address_set_here = 1 if self.site_url else 0
		if not self.site_url:
			self.site_url = frappe.db.get_value("Licence Client", self.client, "site_url") or ""
