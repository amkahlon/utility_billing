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

PRODUCT = "Smart UMS"  # user, 2026-12-04: "Yes, Smart UMS"
WHAT = "AI-enabled Utility Management System"
LOGO = "/assets/utility_billing/images/smart-ums-logo.png"  # the full logo: name and tagline
EMBLEM = "/assets/utility_billing/images/smart-ums-emblem.png"


def get_context(context):
	out = base.get_context(context)
	return ums_context(out or context)


def ums_context(context):
	"""What the branded page adds to the platform's sign-in context."""
	control = licensing.is_control()
	context["ums_welcome"] = (_("SoftVerx Control Site: client licences, modules and the society directory.") if control
	                          else _("Welcome to {0}, the {1}.").format(PRODUCT, _(WHAT)))
	# the browser tab: the name and what it is; the card itself shows the full logo, which carries the name
	context["title"] = _("SoftVerx Control Site") if control else f"{PRODUCT} · {_(WHAT)}"
	context["ums_card_title"] = "" if control else _("Sign in")
	context["ums_version"] = version.label()
	context["logo"] = EMBLEM if control else LOGO
	context["ums_full_logo"] = not control
	return context
