# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The resident app's privacy policy as a public page (APP-19, M5; v1.8.0): no sign-in, English then Urdu, and at the foot the
societies on this server that offer the resident app with their office's contacts. The app links here and app stores ask for it."""

import frappe
from frappe.utils import getdate

no_cache = 1


def get_context(context):
	from utility_billing.utility_billing import resident_policy as P  # noqa: PLC0415
	from utility_billing.utility_billing import residents as R  # noqa: PLC0415

	context.no_cache = 1
	context.updated = getdate(P.UPDATED).strftime("%-d %b %Y")
	context.en, context.ur = P.EN, P.UR
	societies = []
	for name in frappe.get_all("Society", pluck="name", order_by="society_name"):
		if R.module_refusal(name):
			continue
		s = frappe.db.get_value("Society", name, ["society_name", "phone", "email", "address", "office_hours"], as_dict=True)
		societies.append(s)
	context.societies = societies
	return context
