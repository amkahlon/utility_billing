# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment requests (v1.7). User, 2026-12-06: "partial payment must not be allowed, if a consumer needs to pay partial
payment, he should get installments and the bill be revised"; then "Resident asks, office approves" and "No, arrears only".

A consumer asks (app, portal or the office for them); the office makes an Installment Plan with its own terms and approval, or
declines with a reply. A plan covers arrears, surcharge and fees; the current bill is paid in full.

v1.7.4 (user, 2026-12-07): the consumer sees nothing of a plan until a manager has approved it. On approval the plan runs: the bill
is reissued (the current bill and the down payment, by the bill's own due date) and the request is "Plan approved". Nothing waits
for a payment and nothing expires. A plan ends early only by a Withdraw Installment Plan, which the office makes or the resident
asks for from the app or the portal (then applied at once)."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from utility_billing.utility_billing import plans

OPEN, OFFERED, APPROVED, DECLINED, WITHDRAWN = "Open", "Plan offered", "Plan approved", "Declined", "Withdrawn"
LIVE = (OPEN,)  # "Plan offered" (v1.7.2) is no longer given; the patch of v1.7.4 moved those to "Plan approved"
EVENT = "plan.updated"
OFFICE_ROLES = ("Billing Manager", "Billing Officer", "Recovery Officer")


def owed(connection) -> float:
	return round(plans.owed_arrears(connection), 2)


def open_plan(connection):
	"""A plan of the account that is being arranged or running."""
	return frappe.db.get_value("Installment Plan", {"connection": connection, "docstatus": ["<", 2], "plan_status": ["in", list(plans.OPEN_STATES)],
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
	status = plan.get("plan_status")
	n, each = cint(plan.installments), f"{flt(plan.installment_amount):,.0f}"
	if plan.docstatus == 1 and status == "Active" and req.status != APPROVED:
		from utility_billing.utility_billing import account  # noqa: PLC0415

		req.db_set({"status": APPROVED, "installment_plan": plan.name})
		_tell_resident(req, _("The office has approved your installment plan: {0} installments of Rs {1}, one on each coming bill. Your bill has been revised: Rs {2} is payable by its due date.").format(
			n, each, f"{account.payable_now(plan.connection):,.0f}"))
	elif plan.docstatus == 0 and state in ("Draft", "Pending Approval") and req.status == OPEN and req.installment_plan != plan.name:
		req.db_set("installment_plan", plan.name)  # the office is working on it; the consumer sees nothing until it is approved


def plan_withdrawn(plan, amount):
	"""A Withdraw Installment Plan was applied: the account's residents are told what is due now."""
	from utility_billing.utility_billing import account, resident_notices  # noqa: PLC0415

	text = _("Your installment plan has ended. Rs {0} that was to come in installments is due now. Your bill has been revised: Rs {1} is payable by its due date.").format(
		f"{flt(amount):,.0f}", f"{account.payable_now(plan.connection):,.0f}")
	for r in resident_notices.residents_of(plan.connection):
		resident_notices.notice(r, EVENT, None, text, reference=("Installment Plan", plan.name), society=plan.society, connection=plan.connection)


def held_withdrawn(ha, amount, left):
	"""A Withdraw Deferred Amount was applied: the account's residents are told what is due now."""
	from utility_billing.utility_billing import account, resident_notices  # noqa: PLC0415

	text = _("Rs {0} that was on hold is due now. Your bill has been revised: Rs {1} is payable by its due date.").format(
		f"{flt(amount):,.0f}", f"{account.payable_now(ha.connection):,.0f}")
	if flt(left) > 0:
		text += " " + _("Rs {0} is still on hold.").format(f"{flt(left):,.0f}")
	for r in resident_notices.residents_of(ha.connection):
		resident_notices.notice(r, EVENT, None, text, reference=("Held Amount", ha.name), society=ha.society, connection=ha.connection)


def plan_gone(plan):
	"""A draft plan deleted before it started: the request it answered is open again."""
	for name in frappe.get_all("Installment Request", filters={"installment_plan": plan.name, "status": ["in", list(LIVE)]}, pluck="name"):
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
	"""What the resident sees for one account: whether they may ask, their request, the running plan with its installments, what
	is still to come under it (`deferred`; `can_withdraw`: they may end the plan and pay it now), the amounts on hold (`held`) and
	what is payable today. A plan the office hasn't approved yet isn't shown. `pay_now` and `expires_on` are kept empty for the
	apps made before v1.7.4."""
	from utility_billing.utility_billing import account, held  # noqa: PLC0415

	reason = why_not(connection)
	req = frappe.db.get_value("Installment Request", {"connection": connection}, ["name", "status", "requested_on", "months_wanted", "reply", "installment_plan"],
	                          as_dict=True, order_by="creation desc")
	plan_name = open_plan(connection)
	plan = None
	p = frappe.get_doc("Installment Plan", plan_name) if plan_name else None
	if p and p.docstatus == 1:
		left = plans.deferred(p)
		down = flt(p.down_payment)
		# paid since the plan's approval, the day its revised bill was issued
		since = getdate((p.revised_bill and frappe.db.get_value("Utility Bill", p.revised_bill, "issue_date")) or p.get("approved_on") or p.modified)
		plan = {"id": p.name, "status": "Active", "amount": flt(p.amount_to_split), "down_payment": down,
		        "down_payment_paid": down <= 0 or plans.paid_since(connection, since) >= down - 0.005,
		        "installments": cint(p.installments), "installment_amount": flt(p.installment_amount),
		        "deferred": left, "can_withdraw": left > 0, "pay_now": 0, "expires_on": "",
		        "schedule": [{"number": r.number, "month": str(r.billing_month), "amount": flt(r.amount), "status": r.status} for r in p.schedule]}
	arrears = max(owed(connection), 0)
	# v1.7.5 (user, 2026-12-07: "Yes, both"): `owed_arrears` includes the installments still to come; `arrears_due` is what is
	# due now without them (an app showed "Arrears Rs 3,000" beside "nothing to pay today")
	return {"account": connection, "can_ask": reason is None, "reason": reason, "owed_arrears": arrears,
	        "arrears_due": max(round(arrears - (plan["deferred"] if plan else 0), 2), 0),
	        "request": {"id": req.name, "status": req.status, "asked_on": str(req.requested_on or ""), "months": cint(req.months_wanted),
	                    "reply": req.reply} if req else None,
	        "plan": plan, "held": held.resident_view(connection), "payable": flt(account.payable_now(connection))}
