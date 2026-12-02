# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

from frappe.model.document import Document

from utility_billing.utility_billing.doctype.licence_settings.licence_settings import check_ai_modules


class LicenceClient(Document):
	def validate(self):
		check_ai_modules(self)
