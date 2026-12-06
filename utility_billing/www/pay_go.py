# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""/pay-go: the relay page for online payment (v1.6.1). A phone app's browser tab can open an address but can't send a form, and the
card gateway, Easypaisa and JazzCash take a form. This page shows the society's name and logo and sends the provider's form by itself.
It opens only for a payment that is still open and with that payment's own key (onlinepay.go_key), never the resident's sign-in."""

import frappe
from frappe.utils import cstr

no_cache = 1
sitemap = 0


def get_context(context):
	from utility_billing.utility_billing import onlinepay  # noqa: PLC0415

	context.go = onlinepay.relay(cstr(frappe.form_dict.get("p")), cstr(frappe.form_dict.get("k")))
	context.society_name = context.logo = None
	if context.go:
		context.society_name, context.logo = frappe.db.get_value("Society", context.go["society"], ["society_name", "logo"])
	return context
