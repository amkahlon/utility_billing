# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from utility_billing.utility_billing.doctype.licence_settings.licence_settings import check_ai_modules


class LicenceClient(Document):
	def validate(self):
		from utility_billing.utility_billing import licensing  # noqa: PLC0415

		check_ai_modules(self)
		for r in self.get("ai_modules") or []:  # a row without its own fee takes the price list's
			r.billing = r.billing or licensing.MONTHLY
			r.key_source = r.key_source or licensing.OWN_KEY
			r.pricing = r.pricing or licensing.FLAT_FEE
			if r.pricing == licensing.PER_ACCOUNT:  # v1.4.7: the rate replaces the fee
				if r.plan == licensing.SUBSCRIBED and flt(r.rate_per_account) <= 0:
					frappe.throw(_("Row {0}: {1} is priced per account; enter the rate per account.").format(r.idx, _(r.module)))
				r.fee = 0
			if r.module != licensing.ADD_ON:  # the other modules: the fee is typed on the row (none: free), and there is no AI key
				r.key_source, r.cost_cap_usd = licensing.OWN_KEY, 0
				continue
			if not flt(r.fee) and r.pricing == licensing.FLAT_FEE:
				r.fee = licensing.default_fee(r.billing)
			if r.key_source == licensing.SOFTVERX_KEY and r.plan != licensing.SUSPENDED:
				if flt(r.cost_cap_usd) <= 0:
					frappe.throw(_("Row {0}: on the SoftVerx key, set the monthly AI cost cap SoftVerx carries.").format(r.idx))
				if not self.ai_api_key:
					frappe.throw(_("Row {0} is on the SoftVerx key: enter the SoftVerx AI key for this client first.").format(r.idx))
