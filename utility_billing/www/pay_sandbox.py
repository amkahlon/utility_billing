# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The stand-in payment provider's page (v1.6): shown for an Online Payment of a Sandbox gateway that is still open, to whoever
holds the page's token. It shows the reference number and the amount only."""

import frappe
from frappe.utils import cstr

no_cache = 1


def get_context(context):
	from utility_billing.utility_billing import onlinepay  # noqa: PLC0415

	context.pay = None
	name, token = cstr(frappe.form_dict.get("p")), cstr(frappe.form_dict.get("t"))
	pay = frappe.db.get_value("Online Payment", name, ["name", "gateway", "status", "reference_no", "method", "amount", "fee", "total", "society", "app_return"],
	                          as_dict=True)
	if not pay or pay.status != onlinepay.STARTED:
		return context
	gw = frappe.get_doc("Payment Gateway", pay.gateway)
	if gw.provider != "Sandbox" or token != onlinepay.PROVIDERS["Sandbox"].token(gw, pay.name):
		return context
	context.pay, context.token = pay, token
	context.back = onlinepay.back_link(pay)  # v1.7.9, D16
	context.society_name = frappe.db.get_value("Society", pay.society, "society_name")
	return context
