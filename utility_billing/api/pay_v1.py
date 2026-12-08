# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Where a payment provider tells UMS what happened to an online payment (v1.6, PAY-05).

`notify` is open to the internet, as a provider's server has no sign-in here; what it sends counts only when its signature fits
the gateway's secret key (onlinepay.confirm). It answers 200 for a confirmation it took or already had, so the provider stops
retrying, and 403 for a wrong signature. `sandbox` is the stand-in provider's own button press (the page /pay-sandbox): it works
only for a gateway whose provider is Sandbox."""

import frappe
from frappe import _
from frappe.utils import cstr

from utility_billing.utility_billing import onlinepay

RATE_PER_MINUTE = 300


def _rate_ok():
	import time  # noqa: PLC0415

	k = f"ums_pay_rate|{frappe.local.site}|{cstr(getattr(frappe.local, 'request_ip', ''))}|{int(time.time() // 60)}"
	n = frappe.cache.incr(k)
	if n == 1:
		frappe.cache.expire(k, 70)
	return n <= RATE_PER_MINUTE


def _keep():
	"""A provider may call with GET, which nothing commits by itself. Tests keep their own transaction."""
	if not frappe.flags.in_test:
		frappe.db.commit()


def _data(kwargs) -> dict:
	data = {k: v for k, v in kwargs.items() if k not in ("cmd", "gateway")}
	req = getattr(frappe.local, "request", None)
	if req is not None and req.mimetype == "application/json":  # some providers post JSON
		body = req.get_json(silent=True)
		if isinstance(body, dict):
			data.update({k: v for k, v in body.items() if k != "gateway"})
	return data


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def notify(**kwargs):
	if not _rate_ok():
		frappe.throw(_("Too many calls."))
	out = onlinepay.confirm(cstr(kwargs.get("gateway")), _data(kwargs))
	_keep()
	# v1.7.9, D16: the provider sends the resident's browser here at the end; a browser of the resident app goes back to the app.
	# A provider's own server call (no text/html) still gets the answer below.
	back = frappe.request and frappe.request.method == "GET" and "text/html" in cstr(frappe.get_request_header("Accept")) 		and onlinepay.back_link(frappe.db.get_value("Online Payment", out["payment"], ["name", "app_return"], as_dict=True))
	if back:
		frappe.local.response["type"] = "redirect"
		frappe.local.response["location"] = back
		return None
	return {"received": True, "status": out["status"]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def sandbox(payment=None, token=None, result=None):
	"""The stand-in payment page's Pay, Fail or Cancel."""
	if not _rate_ok():
		frappe.throw(_("Too many calls."))
	pay = frappe.db.get_value("Online Payment", payment, ["name", "gateway", "total", "status"], as_dict=True)
	gw = pay and frappe.get_doc("Payment Gateway", pay.gateway)
	box = onlinepay.PROVIDERS["Sandbox"]
	if not pay or gw.provider != "Sandbox" or cstr(token) != box.token(gw, pay.name):
		raise frappe.PermissionError(_("This payment page is no longer valid."))
	if result not in (onlinepay.RESULT_PAID, onlinepay.RESULT_FAILED, onlinepay.RESULT_CANCELLED):
		frappe.throw(_("Choose Pay, Fail or Cancel."))
	out = onlinepay.confirm(gw.name, box.confirmation(gw, frappe._dict(pay), result))
	_keep()
	return {"status": out["status"]}
