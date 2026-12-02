# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

from frappe.model.document import Document
from frappe.utils import flt

from utility_billing.utility_billing.doctype.licence_settings.licence_settings import check_ai_modules


class LicenceClient(Document):
	def validate(self):
		from utility_billing.utility_billing import licensing  # noqa: PLC0415

		check_ai_modules(self)
		for r in self.get("ai_modules") or []:  # a row without its own fee takes the price list's
			r.billing = r.billing or licensing.MONTHLY
			if not flt(r.fee):
				r.fee = licensing.default_fee(r.billing)
