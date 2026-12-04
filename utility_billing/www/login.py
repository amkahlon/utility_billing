"""The sign-in page, branded (user, 2026-12-04): the product's logo, a welcome that says what the site is, the tab title, and
"Powered by SoftVerx" with the version under the card. It is the platform's own sign-in page (same form, same buttons, same
server calls) with these added, so it follows the platform's updates."""

import frappe
from frappe import _
from frappe.www import login as base

from utility_billing import version
from utility_billing.utility_billing import licensing

no_cache = True
sitemap = 0

PRODUCT = "AI-enabled Utility Management System"


def get_context(context):
	out = base.get_context(context)
	return ums_context(out or context)


def ums_context(context):
	"""What the branded page adds to the platform's sign-in context."""
	control = licensing.is_control()
	context["ums_welcome"] = (_("SoftVerx Control Site: client licences, modules and the society directory.") if control
	                          else _("Welcome to the {0}.").format(_(PRODUCT)))
	context["title"] = _("SoftVerx Control Site") if control else _(PRODUCT)
	context["ums_version"] = version.label()
	context["logo"] = "/assets/utility_billing/images/utility-billing-logo.svg"
	return context
