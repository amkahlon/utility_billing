# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Notices in the resident app and the push to its phones (increment 91; APP-06, 12, NTF-01, 03 to 05).

The notification engine's "App" channel (increment 12) is delivered here: a message on it becomes a Resident Notice for every
resident linked to the account, and a push to their phones. The society's rules, templates, quiet hours and critical events
apply as for SMS, because the engine decides when a message goes. A push says only what kind of notice it is ("New bill"),
never an amount or a name (NTF-04); the app fetches the notice itself. Pushes go out from a background job after the
transaction commits, so a slow push service never holds up a bill run.
"""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from utility_billing.utility_billing import push

TITLES = {
	"bill.issued": "New bill", "bill.revised": "Bill revised", "payment.received": "Payment received", "payment.reversed": "Payment reversed",
	"reminder.due": "Payment reminder", "bill.overdue": "Bill overdue", "disconnection.notice": "Important notice",
	"connection.disconnected": "Supply disconnected", "connection.reconnected": "Supply restored", "reading.taken": "Meter read",
	"request.updated": "Request update", "complaint.updated": "Complaint update", "outage.notice": "Outage notice",
	"recovery.notice": "Important notice", "payment.failed": "Online payment", "booking.updated": "Facility booking", "plan.updated": "Installment plan","gate.arrival": "Visitor at the gate",
	"gate.ask": "Visitor at the gate", "account": "Your app account", "announcement": "Society announcement",
}
MUTABLE = ("reminder.due", "reading.taken", "announcement")  # NTF-05: what a resident may turn off; never emergencies or outages
PUSH_BODY = "Open the app to see it."


def residents_of(connection) -> list[str]:
	"""Residents linked to the account's house, whose accounts are active."""
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	prop = frappe.db.get_value("Connection", connection, "property") if connection else None
	conns = frappe.get_all("Connection", filters={"property": prop}, pluck="name") if prop else [connection]
	rows = frappe.get_all("Resident House", filters={"connection": ["in", conns or ["-"]], "status": residents.LINKED},
	                      fields=["resident", "valid_until"])
	today = frappe.utils.getdate()
	names = {r.resident for r in rows if not r.valid_until or frappe.utils.getdate(r.valid_until) >= today}
	return sorted(n for n in names if frappe.db.get_value("Resident", n, "status") == residents.ACTIVE)


def app_installed(connection) -> bool:
	return bool(residents_of(connection))


def muted(resident, event) -> bool:
	if event not in MUTABLE:
		return False
	off = frappe.parse_json(frappe.db.get_value("Resident", resident, "muted_events") or "[]") or []
	return event in off


def notice(resident, event, title, body, reference=None, society=None, connection=None, critical=False, message_log=None) -> str:
	"""A notice in the resident's app, and a push to their phones unless they turned this kind off."""
	phones = frappe.get_all("Resident Phone", filters={"resident": resident, "status": "Active", "push_token": ["is", "set"]}, pluck="name")
	status = "Turned off" if (muted(resident, event) and not critical) else ("Queued" if phones else "No phone")
	doc = frappe.get_doc({"doctype": "Resident Notice", "resident": resident, "society": society or frappe.db.get_value("Resident", resident, "society"),
	                      "connection": connection, "event": event, "title": (title or _(TITLES.get(event, "Notice")))[:140], "body": body,
	                      "reference_doctype": reference[0] if reference else None, "reference_name": reference[1] if reference else None,
	                      "critical": 1 if critical else 0, "push_status": status, "message_log": message_log})
	doc.insert(ignore_permissions=True)
	if status == "Queued":
		queue_push()
	return doc.name


def deliver(provider, log):
	"""The notification engine's App channel: one notice per linked resident. No resident: it fails, and the next channel of the
	society's rule (SMS, e-mail) is tried."""
	people = residents_of(log.connection)
	if not people:
		raise Exception(_("No resident has this house in the app."))
	ref = (log.reference_doctype, log.reference_name) if log.reference_doctype else None
	title = _(TITLES.get(log.event, "Notice"))
	for r in people:
		notice(r, log.event, title, log.body, ref, society=log.society, connection=log.connection, critical=cint(log.critical), message_log=log.name)
	return f"APP-{len(people)}"


def queue_push():
	if frappe.flags.in_test:
		return
	frappe.enqueue("utility_billing.utility_billing.resident_notices.send_pushes", queue="short", enqueue_after_commit=True,
	               job_id="ub-resident-pushes", deduplicate=True)


def send_pushes(limit=500) -> int:
	"""Scheduler and after each commit: push the queued notices to their residents' phones."""
	sent = 0
	for n in frappe.get_all("Resident Notice", filters={"push_status": "Queued"}, fields=["name", "resident", "event", "title"],
	                        order_by="critical desc, creation asc", limit=limit):
		tokens = frappe.get_all("Resident Phone", filters={"resident": n.resident, "status": "Active", "push_token": ["is", "set"]},
		                        fields=["name", "push_token"])
		if not tokens:
			frappe.db.set_value("Resident Notice", n.name, "push_status", "No phone", update_modified=False)
			continue
		outcome, error = "Sent", None
		for t in tokens:
			status, detail = push.send(t.push_token, _(TITLES.get(n.event, "Notice")), _(PUSH_BODY), {"notice": n.name, "kind": n.event})
			if status == push.GONE:
				frappe.db.set_value("Resident Phone", t.name, "push_token", None, update_modified=False)  # the app was removed
			elif status != push.SENT:
				outcome, error = status, detail
		frappe.db.set_value("Resident Notice", n.name, {"push_status": outcome if outcome in ("Sent", "Not set up") else "Failed",
		                                                "push_error": (error or "")[:140] or None}, update_modified=False)
		sent += 1
	return sent


def mark_read(resident, name):
	doc = frappe.db.get_value("Resident Notice", name, ["resident", "read_on"], as_dict=True)
	if not doc or doc.resident != resident:
		raise frappe.PermissionError(_("This notice isn't yours."))
	if not doc.read_on:
		frappe.db.set_value("Resident Notice", name, "read_on", now_datetime(), update_modified=False)


def bill_opened(resident, bill):
	"""APP-06: when the resident opened a bill delivered to the app."""
	for name in frappe.get_all("Resident Notice", filters={"resident": resident, "reference_doctype": "Utility Bill", "reference_name": bill,
	                                                       "read_on": ["is", "not set"]}, pluck="name"):
		frappe.db.set_value("Resident Notice", name, "read_on", now_datetime(), update_modified=False)
