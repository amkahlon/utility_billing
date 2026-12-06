# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Shared helpers for tests (not a test module itself)."""

import frappe
from frappe.model.workflow import apply_workflow

BILLING_MANAGER = "tst.billing.manager@example.com"
BILLING_MANAGER_2 = "tst.billing.manager2@example.com"
GENERAL_MANAGER = "tst.general.manager@example.com"
BILLING_OFFICER = "tst.billing.officer@example.com"
BM_AND_GM = "tst.bm.gm@example.com"
CASHIER = "tst.cashier@example.com"
CASHIER_2 = "tst.cashier2@example.com"
ACCOUNTS_OFFICER = "tst.accounts.officer@example.com"
MANAGEMENT = "tst.management@example.com"
AUDITOR = "tst.auditor@example.com"
RECOVERY_OFFICER = "tst.recovery.officer@example.com"
COMPLAINT_OFFICER = "tst.complaint.officer@example.com"
COMPLAINT_SUPERVISOR = "tst.complaint.supervisor@example.com"
FIELD_STAFF = "tst.field.staff@example.com"
FIELD_STAFF_2 = "tst.field.staff2@example.com"
GATE_GUARD = "tst.gate.guard@example.com"
BOARD_MEMBER = "tst.board.member@example.com"

USERS = {
	BILLING_MANAGER: ["Billing Manager"],
	BILLING_MANAGER_2: ["Billing Manager"],
	GENERAL_MANAGER: ["General Manager"],
	BILLING_OFFICER: ["Billing Officer"],
	BM_AND_GM: ["Billing Manager", "General Manager"],
	CASHIER: ["Cashier"],
	CASHIER_2: ["Cashier"],
	ACCOUNTS_OFFICER: ["Accounts Officer"],
	MANAGEMENT: ["Management"],
	AUDITOR: ["Billing Auditor"],
	RECOVERY_OFFICER: ["Recovery Officer"],
	COMPLAINT_OFFICER: ["Complaint Officer"],
	COMPLAINT_SUPERVISOR: ["Complaint Supervisor"],
	FIELD_STAFF: ["Field Staff"],
	FIELD_STAFF_2: ["Field Staff"],
	GATE_GUARD: ["Gate Guard"],
	BOARD_MEMBER: ["Board Member"],
}


def licence_modules(*modules, society=None, plan="Subscribed"):
	"""Put modules on the site's licence for a test (increment 87); the rows of other modules stay. Clear the Licence Settings cache
	in the test's cleanup: the cache isn't rolled back."""
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	frappe.clear_document_cache("Licence Settings", "Licence Settings")
	keep = [r.as_dict() for r in frappe.get_doc("Licence Settings").get("ai_modules") or [] if r.module not in modules]
	licensing.store_ai_modules([*keep, *({"module": m, "society": society, "plan": plan, "from_date": "2026-01-01"} for m in modules)], source="test")


def make_users():
	for email, roles in USERS.items():
		if frappe.db.exists("User", email):
			continue
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"user_type": "System User",
			}
		)
		user.flags.no_welcome_mail = True
		user.insert(ignore_permissions=True)
		user.add_roles(*roles)


def act(doc, action: str, user: str):
	"""Apply a workflow action as `user`, then switch back to Administrator."""
	frappe.set_user(user)
	try:
		doc.reload()
		return apply_workflow(doc, action)
	finally:
		frappe.set_user("Administrator")


def approve(doc, maker=BILLING_MANAGER, approver=GENERAL_MANAGER):
	act(doc, "Submit for Approval", maker)
	act(doc, "Approve", approver)
	doc.reload()
	return doc
