# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

from frappe import _
from frappe.model.document import Document


class ServiceRequestType(Document):
	def validate(self):
		from utility_billing.utility_billing.doctype.complaint_type.complaint_type import check_routing  # noqa: PLC0415

		check_routing(self, "society", self.society, _("Choose a team of this society."))
