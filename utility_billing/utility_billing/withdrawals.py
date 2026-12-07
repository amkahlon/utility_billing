# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The two withdrawals of v1.7.4: Withdraw Installment Plan and Withdraw Deferred Amount. What each shows before approval, what it
does on approval, and the resident's own request.

Made in the office, a withdrawal has a maker and a checker. Asked by the resident from the app or the portal, it is applied at once
(user, 2026-12-07: "if a resident requests withdrawal from the app, System should auto withdraw remaining installment amount or
deferred by court or society amount and the revised due amount should be available for payment on resident app and to all other
payment channels"): the consumer is asking to pay sooner, so nothing is given away and no second person is needed. The document is
still kept, marked with where it came from, for the reports and the audit."""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime

from utility_billing.utility_billing import approval, corrections, held, planrequests, plans

SOURCES = ("App", "Portal")


def _bill(doc):
	name = corrections.latest_posted_bill(doc.connection)
	doc.bill = name
	doc.due_date = corrections.due_date_of(frappe.get_doc("Utility Bill", name)) if name else None


# ---------------------------------------------------------------- an installment plan
def fill_plan_preview(doc):
	p = frappe.get_doc("Installment Plan", doc.installment_plan)
	doc.connection, doc.consumer_name, doc.society = p.connection, p.consumer_name, p.society
	if p.docstatus != 1 or p.plan_status != "Active":
		frappe.throw(_("Only a running installment plan can be withdrawn. {0} is {1}.").format(p.name, _(p.plan_status or "Not started").lower()))
	doc.deferred_amount = plans.deferred(p)
	doc.installments_left = len([r for r in p.schedule if r.status == "Scheduled"])
	if doc.deferred_amount <= 0:
		frappe.throw(_("Plan {0} has no installments still to come, so there is nothing to withdraw.").format(p.name))
	_bill(doc)


def apply_plan(doc):
	amount, new = plans.withdraw(frappe.get_doc("Installment Plan", doc.installment_plan), doc.name, doc.reason)
	doc.db_set({"deferred_amount": amount, "revised_bill": new.name if new else None})


# ---------------------------------------------------------------- a held amount
def fill_held_preview(doc):
	ha = frappe.db.get_value("Held Amount", doc.held_amount, ["connection", "consumer_name", "society", "status", "amount", "hold_type", "court_order"], as_dict=True)
	doc.connection, doc.consumer_name, doc.society = ha.connection, ha.consumer_name, ha.society
	doc.hold_type, doc.court_order = ha.hold_type or held.COURT, ha.court_order
	if ha.status != "Held":
		frappe.throw(_("This amount was already {0}.").format(_(ha.status).lower()))
	doc.held_now = flt(ha.amount)
	if not flt(doc.amount):
		doc.amount = doc.held_now  # all of it
	if flt(doc.amount) < 0 or flt(doc.amount) > doc.held_now + 0.005:
		frappe.throw(_("Rs {0} is held; enter that or a part of it.").format(f"{doc.held_now:,.2f}"))
	doc.remaining_held = round(doc.held_now - flt(doc.amount), 2)
	_bill(doc)


def apply_held(doc):
	ha = frappe.get_doc("Held Amount", doc.held_amount)
	r = held.withdraw(ha, doc.amount, doc.name, doc.reason)
	doc.db_set({"ledger_entry": r.entry, "released_part": r.part, "revised_bill": r.revised, "remaining_held": r.left})
	planrequests.held_withdrawn(ha, doc.amount, r.left)


# ---------------------------------------------------------------- asked by the resident: applied at once
def _apply_now(doc):
	"""Save the resident's withdrawal and apply it without a checker. It is recorded as approved by the rule, not by a person."""
	doc.insert(ignore_permissions=True)
	now = now_datetime()
	doc.db_set({"workflow_state": approval.APPROVED, "docstatus": 1, "requested_on": now, "approved_on": now}, update_modified=False)
	doc.apply()
	doc.add_comment("Info", _("Asked by the resident from the {0} and applied at once, with no checker (the society's rule for a resident who asks to pay sooner).").format(
		_(doc.source).lower()))
	return doc


def _again(doctype, app_id, resident):
	"""The same request sent twice (a retry from the phone) answers with the first one."""
	row = app_id and frappe.db.get_value(doctype, {"app_id": app_id}, ["name", "resident"], as_dict=True)
	return frappe.get_doc(doctype, row.name) if row and (row.resident or None) == (resident or None) else None


def resident_withdraw_plan(connection, resident, source="App", app_id=None):
	done = _again("Withdraw Installment Plan", app_id, resident)
	if done:
		return done
	plan = plans.active_plan(connection)
	if not plan:
		frappe.throw(_("This account has no running installment plan."))
	source = source if source in SOURCES else "App"
	return _apply_now(frappe.get_doc({"doctype": "Withdraw Installment Plan", "installment_plan": plan, "source": source, "resident": resident, "app_id": app_id,
	                                  "reason": _("The resident asked to pay the remaining installments now ({0}).").format(_(source).lower())}))


def resident_withdraw_held(connection, resident, held_amount, amount=None, source="App", app_id=None):
	done = _again("Withdraw Deferred Amount", app_id, resident)
	if done:
		return done
	ha = frappe.db.get_value("Held Amount", held_amount, ["connection", "status"], as_dict=True)
	if not ha or ha.connection != connection or ha.status != "Held":
		frappe.throw(_("This amount isn't on hold on your account."))
	source = source if source in SOURCES else "App"
	return _apply_now(frappe.get_doc({"doctype": "Withdraw Deferred Amount", "held_amount": held_amount, "amount": flt(amount) or None, "source": source,
	                                  "resident": resident, "app_id": app_id,
	                                  "reason": _("The resident asked to pay the amount on hold now ({0}).").format(_(source).lower())}))
