"""The product is called Smart UMS (user, 2026-12-04: "Yes, Smart UMS"), with the user's own logo. Existing sites take the new
name (desk title, sign-in page, two-factor issuer) and logo; the app's technical name and the desk's sidebar record stay, because
they are part of every desk address. Safe to run again."""
import frappe

from utility_billing.install import PRODUCT_NAME, apply_product_identity

OLD_NAMES = ("Utility Management System", "Utility Billing")
OLD_LOGO = "/assets/utility_billing/images/utility-billing-logo.svg"
NEW_LOGO = "/assets/utility_billing/images/smart-ums-emblem.png"


def execute():
	apply_product_identity()
	if frappe.db.get_single_value("System Settings", "otp_issuer_name") in OLD_NAMES:
		frappe.db.set_single_value("System Settings", "otp_issuer_name", PRODUCT_NAME)
	for doctype in ("Website Settings", "Navbar Settings"):
		if frappe.db.get_single_value(doctype, "app_logo") == OLD_LOGO:
			frappe.db.set_single_value(doctype, "app_logo", NEW_LOGO)
	frappe.clear_cache()
