# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Payment Gateway (v1.6, PAY-02, 03, 08): a society's own merchant account with a card gateway or a wallet. The money goes
straight to the society; this record holds what UMS needs to send a resident to the provider's page and to check the provider's
confirmation."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from utility_billing.utility_billing import onlinepay


class PaymentGateway(Document):
	@property
	def notify_url(self):
		return None if self.is_new() else onlinepay.notify_url(self.name)

	def validate(self):
		provider = onlinepay.provider_of(self.provider)
		for method, field in onlinepay.METHOD_FIELDS.items():
			if cint(self.get(field)) and method not in provider.methods:
				frappe.throw(_("{0} doesn't take {1}.").format(_(self.provider), _(method)))
		if self.provider == "Sandbox" and self.environment == "Live":
			frappe.throw(_("The Sandbox provider never takes money; it can't be Live."))
		if cint(self.enabled):
			if not any(cint(self.get(f)) for f in onlinepay.METHOD_FIELDS.values()):
				frappe.throw(_("Tick at least one payment method."))
			if self.provider != "Sandbox" and not ((self.merchant_id or "").strip() and (self.page_url or "").strip()):
				frappe.throw(_("Enter the merchant ID and the provider's payment page before putting the gateway in use."))
			if not self.secret_key:  # a saved key reads back as stars
				frappe.throw(_("Enter the secret key before putting the gateway in use."))
		if flt(self.fee_percent) < 0 or flt(self.fee_percent) > 10:
			frappe.throw(_("The fee is between 0 and 10 percent."))
		for method, field in onlinepay.METHOD_FIELDS.items():
			if cint(self.enabled) and cint(self.get(field)):
				other = frappe.db.get_value("Payment Gateway", {"society": self.society, "enabled": 1, field: 1, "name": ["!=", self.name or ""]})
				if other:
					frappe.throw(_("{0} is already taken through gateway {1}.").format(_(method), other))

	def on_trash(self):
		if frappe.db.exists("Online Payment", {"gateway": self.name}):
			frappe.throw(_("Payments were made through this gateway. Take it out of use instead."))
