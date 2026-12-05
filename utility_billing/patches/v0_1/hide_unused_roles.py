"""v1.4.1: the platform's unused sample roles (and, on the control site, the society roles) are disabled on existing sites (user,
2026-12-05: "There is long list of roles, irrelevant default roles needs to be removed")."""

from utility_billing.install import hide_unused_roles


def execute():
	hide_unused_roles()
