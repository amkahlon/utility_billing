"""v1.2: no "Login with Email Link" on existing sites (user, 2026-12-04: "we should remove the option of login with email link")."""

from utility_billing.install import no_email_link_sign_in


def execute():
	no_email_link_sign_in()
