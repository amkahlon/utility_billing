# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Push notifications to field staff's phones (Smart Field; JOB-09, staff events of specification 6.3). User, 2026-12-05: "build
field app push on Opus 5.5 after this".

Every staff alert already goes through complaints.alert (the bell, and SMS for emergencies). Those who are signed in on Smart Field
with a push address also get a push: the alert's own text, which names the job or complaint and the house but never an amount or a
resident's name; tapping it opens the job. Pushes go out from a background job after the transaction commits, so a slow push service
never holds up the office. The phone still asks for its jobs every few minutes, so nothing is lost without a push.
"""

import frappe
from frappe.utils import cstr, now_datetime

from utility_billing.utility_billing import push

TITLES = {"Field Job": "Job update", "Complaint": "Complaint update"}


def phones_of(users) -> list:
	"""Active, unexpired Smart Field phones of these users that have a push address."""
	if not users:
		return []
	rows = frappe.get_all("Reader Phone", filters={"user": ["in", list(users)], "status": "Active", "push_token": ["is", "set"]},
	                      fields=["name", "user", "push_token", "expires_on"])
	now = now_datetime()
	return [r for r in rows if not r.expires_on or frappe.utils.get_datetime(r.expires_on) >= now]


def job_of(doc) -> str | None:
	"""The open field job a push should open: the job itself, or a complaint's newest job."""
	if doc.doctype == "Field Job":
		return doc.name
	if doc.doctype == "Complaint":
		jobs = frappe.get_all("Field Job", filters={"source_doctype": "Complaint", "source_name": doc.name}, pluck="name",
		                      order_by="creation desc", limit=1)
		return jobs[0] if jobs else None
	return None


def queue(users, doc, subject):
	"""Called by complaints.alert: push to those of `users` who have Smart Field, after the commit."""
	if not phones_of(users):
		return
	kwargs = {"users": list(users), "doctype": doc.doctype, "name": doc.name, "subject": cstr(subject)[:140]}
	if frappe.flags.in_test:
		return
	frappe.enqueue("utility_billing.utility_billing.staff_push.send", queue="short", enqueue_after_commit=True, **kwargs)


def queue_notice(users, title, body, data=None):
	"""v1.7 (FS-MGT-05): a management alert to the users' Smart Field phones, after the commit. Tapping it opens the manage tab."""
	if not phones_of(users) or frappe.flags.in_test:
		return
	frappe.enqueue("utility_billing.utility_billing.staff_push.notice", queue="short", enqueue_after_commit=True,
	               users=list(users), title=title, body=cstr(body)[:140], data=data or {})


def notice(users, title, body, data=None) -> dict:
	out = {}
	for p in phones_of(users):
		status, _detail = push.send(p.push_token, title, cstr(body)[:140], {"kind": "manage", **{k: cstr(v) for k, v in (data or {}).items()}})
		if status == push.GONE:
			frappe.db.set_value("Reader Phone", p.name, "push_token", None, update_modified=False)
		out[p.name] = status
	return out


def send(users, doctype, name, subject) -> dict:
	"""Push one alert to the users' phones. A phone the app was removed from loses its push address."""
	doc = frappe._dict(doctype=doctype, name=name)
	data = {"kind": "job" if doctype == "Field Job" else "complaint", "doctype": doctype, "name": name}
	job = job_of(doc)
	if job:
		data["job"] = job
	out = {}
	for p in phones_of(users):
		status, _detail = push.send(p.push_token, TITLES.get(doctype, "Update"), subject, data)
		if status == push.GONE:
			frappe.db.set_value("Reader Phone", p.name, "push_token", None, update_modified=False)
		out[p.name] = status
	return out
