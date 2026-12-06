"""The sign-in page, branded (user, 2026-12-04): the product's logo, a welcome that says what the site is, the tab title, and
"Powered by SoftVerx" with the version at the foot of the card (v1.4: inside it, under Continue, so the page fits a laptop screen). It is the platform's own sign-in page (same form, same buttons, same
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


def get_context(context):
	out = base.get_context(context)
	return ums_context(out or context)


def ums_context(context):
	"""What the branded page adds to the platform's sign-in context."""
	control = licensing.is_control()
	context["ums_welcome"] = (_("SoftVerx Control Site: client licences, modules and the society directory.") if control
	                          else _("Welcome to {0}, the {1}.").format(PRODUCT, _(WHAT)))
	# the browser tab: the name and what it is; the card itself shows the full logo, which carries the name
	# (control site, user 2026-12-05: "it should be 'Smart UMS - Softverx Control Site'")
	context["title"] = f"{PRODUCT} - {_('SoftVerx Control Site')}" if control else f"{PRODUCT} · {_(WHAT)}"
	context["ums_card_title"] = _("Sign in")
	context["ums_version"] = version.label()
	# the same full logo on every site (user, 2026-12-05: the control site "should use the same main logo as we have used on staging's
	# login page")
	context["logo"] = LOGO
	context["ums_full_logo"] = True
	# v1.6.1 (user, 2026-12-06: "how to access the resident portal? do we need an other URL now?"): residents find their portal from
	# the sign-in page. Shown where a society on this site offers the resident services; never on the control site.
	context["ums_portal"] = (not control) and portal_offered()
	return context


def portal_offered() -> bool:
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	try:
		return any(not residents.module_refusal(s) for s in frappe.get_all("Society", pluck="name", limit=50))
	except Exception:  # the sign-in page must open whatever the licence check does
		return False
