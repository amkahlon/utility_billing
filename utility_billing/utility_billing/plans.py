# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment plans (increment 15; FS-WF-05, FS-BIL-14, FS-CFG-18).

A plan splits what an account owes in arrears, surcharge and fees into a down payment and N monthly installments. Each bill from
the first month on **adds one installment** to what is payable within the due date (the rest of the arrears is not yet due),
and the bill shows it as its own row (FS-BIL-15).

v1.7.4 (user, 2026-12-07): a plan runs from its approval; nothing waits for the down payment and nothing expires. The due date is
the bill's own. What isn't paid, the down payment or an installment, becomes arrears with the surcharge on the next bill, and the
plan carries on. A plan ends early only by a Withdraw Installment Plan (plans.withdraw). While a plan is active the account is
left out of recovery runs."""

from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import add_months, flt, getdate, nowdate

from utility_billing.utility_billing import account
from utility_billing.utility_billing.readings import month_start


WITHDRAWN = "Withdrawn"
OPEN_STATES = ("Not started", "Active")  # a plan being arranged or running


# ---------------------------------------------------------------- pure
def schedule(amount, down_payment, n, first_month) -> list[tuple[int, object, Decimal]]:
	"""[(number, billing month, amount)]: what is left after the down payment in n equal installments, the last one taking the
	rounding (whole rupees)."""
	left = Decimal(str(flt(amount) - flt(down_payment)))
	if n < 1 or left <= 0:
		return []
	each = (left / n).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
	rows = []
	for i in range(n):
		part = each if i < n - 1 else left - each * (n - 1)
		rows.append((i + 1, add_months(month_start(first_month), i), part))
	return rows


# ---------------------------------------------------------------- state
@frappe.whitelist()
def plan_start(connection: str) -> dict:
	"""v1.8.3: a new plan's form fills in the amount the account owes in arrears, surcharge and fees, and the society's least
	down payment (phone test, 2026-12-17: "amount under the plan should auto appear")."""
	frappe.has_permission("Installment Plan", "create", throw=True)
	frappe.get_doc("Connection", connection).check_permission("read")
	owed = round(owed_arrears(connection), 2)
	pct = flt(frappe.db.get_value("Society", frappe.db.get_value("Connection", connection, "society"), "min_down_payment_percent"))
	return {"owed": owed, "min_down_payment": round(owed * pct / 100, 2), "min_down_payment_percent": pct}


def owed_arrears(connection) -> float:
	"""What the account owes in arrears, surcharge and fees (not the current bill)."""
	b = account.balances(connection)
	return flt(b["arrears"]) + flt(b["surcharge"]) + flt(b["fees"])


def active_plan(connection):
	from utility_billing.utility_billing import runcache  # noqa: PLC0415

	if runcache.none_for("plans", connection):  # during a bill run: the accounts with plans are known (FS-RUN-07)
		return None
	return frappe.db.get_value("Installment Plan", {"connection": connection, "docstatus": 1, "plan_status": "Active"}, "name")


def installment_for(connection, month):
	"""(plan name, row) of the installment the bill of this month carries: the earliest scheduled one due by then, or None."""
	plan = active_plan(connection)
	if not plan:
		return None
	rows = frappe.get_all("Installment Row", filters={"parent": plan, "parenttype": "Installment Plan", "status": "Scheduled",
	                                                   "billing_month": ["<=", month_start(month)]},
	                      fields=["name", "number", "amount", "billing_month"], order_by="billing_month, number", limit=1)
	return (plan, rows[0]) if rows else None


def deferred_after(plan, number=None) -> float:
	"""The plan's installments still to come once the bill carrying installment `number` is made (all of them when the bill
	carries none: the plan's first month is later)."""
	rows = frappe.get_all("Installment Row", filters={"parent": plan, "parenttype": "Installment Plan", "status": "Scheduled"}, fields=["number", "amount"])
	return round(sum(flt(r.amount) for r in rows if r.number != number), 2)


def deferred_on(bill):
	"""For a bill made by a bill run while a plan ran: the arrears it left not yet due; None for any other bill. A bill made before
	v1.7.4 asked for its installment only, so it deferred the rest of its arrears."""
	if not bill.get("installment_plan") or not (flt(bill.get("installment_due")) or not bill.get("revises")):
		return None
	return max(round(flt(bill.arrears) - (flt(bill.payable_within_due) - flt(bill.current_amount)), 2), 0)


def mark_billed(bill):
	"""After a bill carrying an installment is posted (or replaced by a revised bill): link the row to it."""
	if not (bill.get("installment_plan") and bill.get("installment_no")):
		return
	name = frappe.db.get_value("Installment Row", {"parent": bill.installment_plan, "number": bill.installment_no}, "name")
	if name:
		frappe.db.set_value("Installment Row", name, {"status": "Billed", "bill": bill.name}, update_modified=False)


def paid_since(connection, from_date, to_date=None) -> float:
	"""Payments received on the account from a date (not reversed)."""
	row = frappe.db.sql("""select -sum(amount) v from `tabCustomer Ledger Entry` where connection = %s and entry_type = 'Payment'
	                       and ifnull(reversed_by, '') = '' and posting_date >= %s and posting_date <= %s""",
	                    (connection, getdate(from_date), getdate(to_date or nowdate())))
	return flt(row[0][0]) if row and row[0][0] else 0.0


def plan_in_place(connection):
	"""The account's arrears are under a plan (v1.7.4: a plan runs from its approval)."""
	return active_plan(connection)


def deferred(plan) -> float:
	"""What is still not yet due under the plan: its installments still scheduled."""
	return round(sum(flt(r.amount) for r in plan.schedule if r.status == "Scheduled"), 2)


# ---------------------------------------------------------------- withdrawing a plan (v1.7.4)
def withdraw(plan, reference, reason, today=None):
	"""Withdraw Installment Plan (user, 2026-12-07: "An approved installment plan will not be auto cancelled on non-payment, it can
	be canceled with 'withdraw installment plan' transaction"; whole plans only; "Revised bill now"). The installments still
	scheduled are cancelled, and the latest bill is reissued at once asking for them too, keeping its printed due date.
	Returns (amount brought back, revised bill or None)."""
	from utility_billing.utility_billing import corrections, planrequests  # noqa: PLC0415

	if plan.docstatus != 1 or plan.plan_status != "Active":
		frappe.throw(_("Only a running installment plan can be withdrawn. {0} is {1}.").format(plan.name, _(plan.plan_status or "Not started").lower()))
	amount = deferred(plan)
	for row in plan.schedule:
		if row.status == "Scheduled":
			frappe.db.set_value("Installment Row", row.name, "status", "Cancelled", update_modified=False)
	plan.db_set("plan_status", WITHDRAWN)
	plan.add_comment("Info", _("Withdrawn by {0}: {1}. Rs {2} is due again.").format(reference, reason, f"{amount:,.0f}"))
	new = corrections.reissue_latest(plan.connection, getdate(today or nowdate()), _("Installment plan {0} withdrawn").format(plan.name))
	planrequests.plan_withdrawn(plan, amount)
	return amount, new


# ---------------------------------------------------------------- the daily check
def daily(as_of=None, society=None):
	"""An installment paid is marked Paid; one not paid by its bill's due date (and grace) is marked Missed. A missed installment
	doesn't cancel the plan (v1.7.4; user, 2026-12-07: "unpaid amount with surcharge becomes arrear in the next billing cycle.
	installment plan will remain implemented as per approval"): it is already part of what the account owes, and the remaining
	installments go on the coming bills. Returns (marked paid, marked missed)."""
	as_of = getdate(as_of or nowdate())
	paid = missed = 0
	filters = {"docstatus": 1, "plan_status": ["in", ["Active", WITHDRAWN]]}  # a withdrawn plan's installment already billed is settled too
	if society:
		filters["society"] = society
	for name in frappe.get_all("Installment Plan", filters=filters, pluck="name"):
		plan = frappe.get_doc("Installment Plan", name)
		for row in plan.schedule:
			if row.status != "Billed" or not row.bill:
				continue
			bill = frappe.db.get_value("Utility Bill", row.bill, ["issue_date", "due_date", "extended_due_date", "payable_within_due", "society"], as_dict=True)
			deadline = getdate(account.surcharge_deadline(bill))
			covered = paid_since(plan.connection, bill.issue_date, deadline) >= flt(bill.payable_within_due) - 0.005
			if covered:
				frappe.db.set_value("Installment Row", row.name, "status", "Paid", update_modified=False)
				paid += 1
			elif as_of > deadline:
				frappe.db.set_value("Installment Row", row.name, "status", "Missed", update_modified=False)
				missed += 1
		if plan.plan_status == "Active" and all(r.status in ("Paid", "Missed", "Cancelled") for r in frappe.get_all("Installment Row", filters={"parent": name}, fields=["status"])):
			plan.db_set("plan_status", "Completed")
	return paid, missed
