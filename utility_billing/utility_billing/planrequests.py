# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment requests (v1.7). User, 2026-12-06: "partial payment must not be allowed, if a consumer needs to pay partial
payment, he should get installments and the bill be revised"; then "Resident asks, office approves" and "No, arrears only".

A consumer asks (app, portal or the office for them); the office makes an Installment Plan with its own terms and approval, or
declines with a reply. The request follows the plan: offered when the plan is drafted (the consumer sees the down payment to pay),
approved when the plan is (the bill is reissued and every channel shows the new payable). A plan covers arrears, surcharge and
fees; the current bill is paid in full."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from utility_billing.utility_billing import plans

OPEN, OFFERED, APPROVED, DECLINED, WITHDRAWN = "Open", "Plan offered", "Plan approved", "Declined", "Withdrawn"
LIVE = (OPEN, OFFERED)
EVENT = "plan.updated"
OFFICE_ROLES = ("Billing Manager", "Billing Officer", "Recovery Officer")


def owed(connection) -> float:
	return round(plans.owed_arrears(connection), 2)


def open_plan(connection):
	"""A plan of the account that is being arranged or running."""
	return frappe.db.get_value("Installment Plan", {"connection": connection, "docstatus": ["<", 2], "plan_status": ["in", ["Not started", "Active"]],
	                                                "workflow_state": ["in", ["Draft", "Pending Approval", "Approved"]]}, "name")


def live_request(connection):
	return frappe.db.get_value("Installment Request", {"connection": connection, "status": ["in", LIVE]}, "name")


def why_not(connection) -> str | None:
	"""Why this account can't ask now, or None."""
	if live_request(connection):
		return _("You have already asked. The office will answer.")
	if open_plan(connection):
		return _("This account already has an installment plan.")
	if owed(connection) <= 0:
		return _("Installments are for arrears. This account has none: the current bill is paid in full by its due date.")
	return None


def check_can_ask(connection):
	reason = why_not(connection)
	if reason:
		frappe.throw(reason)


def ask(connection, resident=None, months=None, note=None, source="Office", app_id=None):
	doc = frappe.get_doc({"doctype": "Installment Request", "connection": connection, "resident": resident, "months_wanted": cint(months) or None,
	                      "note": (note or "").strip()[:500] or None, "source": source if source in ("App", "Portal") else "Office", "app_id": app_id})
	doc.insert(ignore_permissions=True)
	return doc


def tell_office(req):
	"""An alert on the desk for the people who arrange plans in this society."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification  # noqa: PLC0415

	from utility_billing.utility_billing import approval  # noqa: PLC0415

	enabled = set(frappe.get_all("User", filters={"enabled": 1}, pluck="name"))
	allowed = set(frappe.get_all("User Permission", filters={"allow": "Society", "for_value": req.society}, pluck="user"))
	limited = set(frappe.get_all("User Permission", filters={"allow": "Society"}, pluck="user"))
	users = [u for u in dict.fromkeys(u for role in OFFICE_ROLES for u in approval.users_with_role(role))
	         if u in enabled and (u in allowed or u not in limited)]
	if users:
		enqueue_create_notification(users, {"type": "Alert", "document_type": req.doctype, "document_name": req.name, "from_user": frappe.session.user,
		                                    "subject": _("{0} asks to pay Rs {1} of arrears in installments").format(
		                                        frappe.bold(req.consumer_name or req.connection), f"{flt(req.owed_arrears):,.0f}")})


def _tell_resident(req, text):
	from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

	for r in resident_notices.residents_of(req.connection):
		resident_notices.notice(r, EVENT, None, text, reference=("Installment Request", req.name), society=req.society, connection=req.connection)


def follow_plan(plan):
	"""Installment Plan on_update / on_submit / on_cancel: the account's live request moves with its plan."""
	name = frappe.db.get_value("Installment Request", {"connection": plan.connection, "status": ["in", LIVE]}, "name") \
		or frappe.db.get_value("Installment Request", {"installment_plan": plan.name, "status": APPROVED}, "name")
	if not name:
		return
	req = frappe.get_doc("Installment Request", name)
	state = plan.get("workflow_state") or "Draft"
	if plan.docstatus == 1 and req.status != APPROVED:
		req.db_set({"status": APPROVED, "installment_plan": plan.name})
		_tell_resident(req, _("Your installment plan is approved: {0} installments of Rs {1}, one on each bill. The bill has been revised. Pay each bill in full by its due date to keep the plan.").format(
			cint(plan.installments), f"{flt(plan.installment_amount):,.0f}"))
	elif plan.docstatus == 0 and state in ("Draft", "Pending Approval") and req.status == OPEN:
		req.db_set({"status": OFFERED, "installment_plan": plan.name})
		down = flt(plan.down_payment)
		_tell_resident(req, (_("The office offers {0} installments of Rs {1}. Pay the down payment of Rs {2} to start the plan.") if down > 0
		                     else _("The office offers {0} installments of Rs {1}. It will be approved shortly.")).format(
			cint(plan.installments), f"{flt(plan.installment_amount):,.0f}", f"{down:,.0f}"))
	elif (plan.docstatus == 2 or state in ("Rejected", "Cancelled")) and req.status == OFFERED and req.installment_plan == plan.name:
		req.db_set({"status": OPEN, "installment_plan": None})  # the offer was taken back before it started: the request waits again


def plan_gone(plan):
	"""A draft plan deleted before it started: the request it answered is open again."""
	for name in frappe.get_all("Installment Request", filters={"installment_plan": plan.name, "status": OFFERED}, pluck="name"):
		frappe.db.set_value("Installment Request", name, {"status": OPEN, "installment_plan": None})


@frappe.whitelist(methods=["POST"])
def decline(request: str, reply: str):
	req = frappe.get_doc("Installment Request", request)
	req.check_permission("write")
	if req.status != OPEN:
		frappe.throw(_("Only an open request can be declined."))
	reply = (reply or "").strip()
	if not reply:
		frappe.throw(_("Write the reply the consumer will read."))
	req.db_set({"status": DECLINED, "reply": reply[:500]})
	_tell_resident(req, _("The office can't offer installments now: {0}").format(reply[:300]))
	return {"status": DECLINED}


# ---------------------------------------------------------------- for the app and the portal
def view(connection) -> dict:
	"""What the resident sees for one account: whether they may ask, their request, the offer waiting for its down payment, and
	the running plan's installments."""
	reason = why_not(connection)
	req = frappe.db.get_value("Installment Request", {"connection": connection}, ["name", "status", "requested_on", "months_wanted", "reply", "installment_plan"],
	                          as_dict=True, order_by="creation desc")
	plan_name = open_plan(connection)
	plan = None
	if plan_name:
		p = frappe.get_doc("Installment Plan", plan_name)
		plan = {"status": "Active" if p.docstatus == 1 else "Offered", "amount": flt(p.amount_to_split), "down_payment": flt(p.down_payment),
		        "down_payment_paid": plans.down_payment_received(p), "installments": cint(p.installments), "installment_amount": flt(p.installment_amount),
		        "schedule": [{"number": r.number, "month": str(r.billing_month), "amount": flt(r.amount), "status": r.status} for r in p.schedule]}
	return {"account": connection, "can_ask": reason is None, "reason": reason, "owed_arrears": max(owed(connection), 0),
	        "request": {"id": req.name, "status": req.status, "asked_on": str(req.requested_on or ""), "months": cint(req.months_wanted),
	                    "reply": req.reply} if req else None,
	        "plan": plan}
