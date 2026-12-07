# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment plans (increment 15; FS-WF-05, FS-BIL-14, FS-CFG-18).

A plan splits what an account owes in arrears, surcharge and fees into a down payment and N monthly installments. Each bill from
the first month on **adds one installment** to what is payable within the due date (the rest of the arrears is not yet due),
and the bill shows it as its own row (FS-BIL-15). An installment not paid by the due date (and grace) **cancels the plan**: the
remaining installments are cancelled, the full arrears fall due again and the bills ask for them. While a plan is active the
account is left out of recovery runs."""

from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, getdate, nowdate

from utility_billing.utility_billing import account
from utility_billing.utility_billing.readings import month_start


AWAITING, EXPIRED = "Awaiting down payment", "Expired"
OPEN_STATES = ("Not started", AWAITING, "Active")  # a plan being arranged, waiting for its down payment, or running
OFFER_DAYS = 7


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


def paid_after(connection, moment) -> float:
	"""Payments posted on the account after a moment (not reversed)."""
	row = frappe.db.sql("""select -sum(amount) v from `tabCustomer Ledger Entry` where connection = %s and entry_type = 'Payment'
	                       and ifnull(reversed_by, '') = '' and posted_on > %s""", (connection, moment))
	return flt(row[0][0]) if row and row[0][0] else 0.0


def down_payment_received(plan) -> bool:
	"""Whether the plan's down payment has been paid: payments posted after the plan was made (v1.7.2; the QA helper found that
	counting by date took a payment made earlier the same day, before the plan existed, as its down payment)."""
	if flt(plan.down_payment) <= 0:
		return True
	if not plan.get("creation"):
		return False
	return paid_after(plan.connection, plan.creation) >= flt(plan.down_payment) - 0.005


def plan_in_place(connection):
	"""A plan running, or approved and waiting for its first payment (v1.7.2): the account's arrears are under a plan."""
	return active_plan(connection) or (waiting_plans(connection=connection) or [None])[0]


# ---------------------------------------------------------------- approved, waiting for the down payment (v1.7.2)
def offer_days(society) -> int:
	"""The days a consumer has to pay an approved plan's first amount: the society's own figure."""
	return cint(frappe.db.get_value("Society", society, "plan_offer_days")) or OFFER_DAYS


def waiting_plans(connection=None, society=None) -> list[str]:
	filters = {"docstatus": 1, "plan_status": AWAITING}
	if connection:
		filters["connection"] = connection
	if society:
		filters["society"] = society
	return frappe.get_all("Installment Plan", filters=filters, pluck="name")


def start(plan):
	"""The down payment of an approved plan has been received: the plan runs. The bill reissued at approval already leaves the
	plan's arrears out; if a bill run has made a newer bill since, that one is reissued for the plan."""
	from utility_billing.utility_billing import corrections, planrequests  # noqa: PLC0415

	plan.db_set({"plan_status": "Active", "offer_expires_on": None})
	latest = corrections.latest_posted_bill(plan.connection)
	if latest and frappe.db.get_value("Utility Bill", latest, "installment_plan") != plan.name:
		corrections.reissue_for_plan(plan, nowdate())
	plan.add_comment("Info", _("The down payment was received, so the plan has started."))
	planrequests.follow_plan(plan)


def expire(plan, today=None):
	"""The down payment wasn't paid in time: the installments are cancelled, the bill is reissued asking for everything again,
	and the consumer's request is closed (they may ask again)."""
	from utility_billing.utility_billing import corrections, planrequests  # noqa: PLC0415

	for row in frappe.get_all("Installment Row", filters={"parent": plan.name, "status": "Scheduled"}, pluck="name"):
		frappe.db.set_value("Installment Row", row, "status", "Cancelled", update_modified=False)
	plan.db_set("plan_status", EXPIRED)
	plan.add_comment("Info", _("The down payment was not paid by {0}, so the offer has expired and the full amount is due again.").format(plan.offer_expires_on))
	latest = corrections.latest_posted_bill(plan.connection)
	if latest and frappe.db.get_value("Utility Bill", latest, "installment_plan") == plan.name:
		corrections.reissue_latest(plan.connection, getdate(today or nowdate()), _("Installment offer {0} expired").format(plan.name))
	planrequests.follow_plan(plan)


def payment_posted(connection):
	"""A payment was posted on the account: an approved plan waiting for its down payment starts when it has been received."""
	for name in waiting_plans(connection=connection):
		plan = frappe.get_doc("Installment Plan", name)
		if down_payment_received(plan):
			start(plan)


def offers_daily(as_of=None, society=None) -> tuple[int, int]:
	"""Approved plans waiting for their down payment: started when it is in (a payment the receipt's own hook didn't see), expired
	after the society's days. Returns (started, expired)."""
	as_of = getdate(as_of or nowdate())
	started = expired = 0
	for name in waiting_plans(society=society):
		plan = frappe.get_doc("Installment Plan", name)
		if down_payment_received(plan):
			start(plan)
			started += 1
		elif plan.offer_expires_on and as_of > getdate(plan.offer_expires_on):
			expire(plan, as_of)
			expired += 1
	return started, expired


# ---------------------------------------------------------------- the daily check
def daily(as_of=None, society=None):
	"""An installment paid is marked Paid; one missed cancels the plan (FS-WF-05). Returns (marked paid, plans defaulted).
	Approved plans still waiting for their down payment are started or expired first (offers_daily)."""
	as_of = getdate(as_of or nowdate())
	offers_daily(as_of, society)
	paid = defaulted = 0
	filters = {"docstatus": 1, "plan_status": "Active"}
	if society:
		filters["society"] = society
	for name in frappe.get_all("Installment Plan", filters=filters, pluck="name"):
		plan = frappe.get_doc("Installment Plan", name)
		missed = False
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
				missed = True
		if missed:
			default_plan(plan)
			defaulted += 1
		elif all(r.status in ("Paid", "Cancelled") for r in frappe.get_all("Installment Row", filters={"parent": name}, fields=["status"])):
			plan.db_set("plan_status", "Completed")
	return paid, defaulted


def default_plan(plan):
	"""A missed installment: the remaining ones are cancelled and the full arrears fall due again."""
	for row in frappe.get_all("Installment Row", filters={"parent": plan.name, "status": "Scheduled"}, pluck="name"):
		frappe.db.set_value("Installment Row", row, "status", "Cancelled", update_modified=False)
	plan.db_set("plan_status", "Defaulted")
	plan.add_comment("Info", _("An installment was not paid in time, so the plan is cancelled and the full arrears are due again."))
