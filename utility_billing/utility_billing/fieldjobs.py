# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Field jobs (increment 89; specification JOB-01 to 10, SRV-05).

A **Field Job** is one visit by field staff: a lineman to a complaint, a meter man to a service request's field step (meter change,
disconnection, reconnection, installation, inspection). It is kept in step with what it comes from, which stays the record of the
work:

- **A complaint** gets a job when it is given to a team or a person (on registering, assigning, reopening, moving). Reassigning
  the complaint moves its job; resolving, rejecting or closing it at the office ends the job. The job's Done resolves the complaint.
- **A service request** gets a job when it reaches a step of kind Field (Complaints and Field Jobs module on). The job's Done
  completes that step with its reading, photo and location, as the office would; the request then moves on as before.

Field staff work the job from the readers' app (Jobs tab; the app is built in its own session), through the field API: Accept, On
the way, Arrived, Done, or Can't complete with a reason. Each step comes with the phone's own event ID and is applied once
however often it is sent (`apply_step`). **The office's change stands**: a step sent for a job that was meanwhile reassigned or
cancelled is kept on the job for review but not applied, and the phone is told the job has left its list (JOB-10).

Done needs an "after" photo, a note or a fix chosen from the department's list, and the meter reading where the job involves a
meter (JOB-04, 06). A request's last visit that puts a meter on the account (meter change, net meter, new or temporary connection,
split) also takes the new meter's number and first reading, and for a change the old meter's final reading (`meter_change_of`, v1.8.4;
v1.8.5: a net meter's change asks for the export readings too, and the old meter's last reading comes with the job). Can't complete returns the job with a reason; the complaint goes back to its team's queue with the supervisor
told, the request's step waits for a new job (JOB-05)."""

import base64

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, flt, get_datetime, now_datetime

from utility_billing.utility_billing import complaints, licensing, rights

OPEN, ACCEPTED, ON_THE_WAY, ARRIVED = "Open", "Accepted", "On the Way", "Arrived"
DONE, RETURNED, CANCELLED = "Done", "Returned", "Cancelled"
STATUSES = (OPEN, ACCEPTED, ON_THE_WAY, ARRIVED, DONE, RETURNED, CANCELLED)
ACTIVE = (OPEN, ACCEPTED, ON_THE_WAY, ARRIVED)
# the phone's steps, in order; a later step may come without the ones before it (a phone offline sends them all at once anyway)
STEPS = {"accept": ACCEPTED, "on_the_way": ON_THE_WAY, "arrived": ARRIVED, "done": DONE, "cant_complete": RETURNED}
ORDER = {OPEN: 0, ACCEPTED: 1, ON_THE_WAY: 2, ARRIVED: 3, DONE: 4}
RETURN_REASONS = ("House locked", "Resident not at home", "Part or material needed", "Needs another team", "Unsafe to work",
                  "Wrong address", "Other")
PHOTO_KINDS = ("Before", "After")
ASSET = "Network Asset"  # v1.5: a maintenance or corrective job has its asset as its source (maintenance.py)
COMPLAINT_CLOSED = (complaints.RESOLVED, complaints.CLOSED, complaints.REJECTED, complaints.DUPLICATE)


class Gone(frappe.ValidationError):
	"""The job is no longer this person's: reassigned, cancelled or finished at the office. The office's change stands (JOB-10)."""

	http_status_code = 409


class OnHold(frappe.ValidationError):
	"""The job's complaint is on hold: the work waits for something, so the phone's step isn't taken. The job stays on the list (v1.9.1)."""

	http_status_code = 423


def module_on(society) -> bool:
	return licensing.module_on(licensing.COMPLAINTS, society)


def open_job(doctype, name, step=None) -> str | None:
	filters = {"source_doctype": doctype, "source_name": name, "status": ["in", ACTIVE]}
	if step is not None:
		filters["source_step"] = cint(step)
	return frappe.db.get_value("Field Job", filters, "name")


def log(job, action, note=None, by=None, applied=1, refusal=None, event_id=None, at=None, latitude=None, longitude=None, device=None):
	job.append("events", {"event_id": event_id, "action": action, "at": get_datetime(at) if at else now_datetime(), "received_at": now_datetime(),
	                      "by": by or frappe.session.user, "device": device, "latitude": flt(latitude) or None, "longitude": flt(longitude) or None,
	                      "note": cstr(note).strip()[:1000] or None, "applied": cint(applied), "refusal": refusal, "status_after": job.status})


def save(job):
	job.flags.via_action = True
	job.save(ignore_permissions=True)
	return job


def place_of(property=None, latitude=None, longitude=None):
	"""Where to go: a map pin (the complaint's own, else the house's) and the house's number and block."""
	p = frappe.db.get_value("Property", property, ["property_no", "block", "latitude", "longitude"], as_dict=True) if property else None
	lat, lng = flt(latitude) or (p and flt(p.latitude)), flt(longitude) or (p and flt(p.longitude))
	return {"house_no": p and p.property_no, "block": p and p.block, "latitude": lat or None, "longitude": lng or None}


def meter_of(connection) -> str | None:
	meter = frappe.db.get_value("Connection", connection, "current_meter") if connection else None
	return meter or None  # a meter is named by its serial number


# ---------------------------------------------------------------- complaints
def for_complaint(c, create=False):
	"""Keep the complaint's job in step with it. `create`: the complaint was just given to a team or person (registering, assigning,
	reopening, moving), so it gets a job if it has none. Otherwise only an existing job is updated or ended."""
	if frappe.flags.field_step:  # a phone's step changes the complaint and its job together
		return c.field_job
	if not module_on(c.society):
		return None
	name = open_job("Complaint", c.name)
	if c.status in COMPLAINT_CLOSED or c.status == complaints.REGISTERED and not (c.team or c.assigned_to):
		if name:
			reason = {complaints.RESOLVED: _("Resolved at the office"), complaints.CLOSED: _("Closed"), complaints.REJECTED: _("Complaint rejected"),
			          complaints.DUPLICATE: _("Complaint marked a duplicate")}.get(c.status, _("Taken back to the desk"))
			end(frappe.get_doc("Field Job", name), CANCELLED, reason)
		return None
	if not (c.team or c.assigned_to):
		return name
	if not name:
		if not create:
			return None
		job = frappe.get_doc({"doctype": "Field Job", "society": c.society, "source_doctype": "Complaint", "source_name": c.name,
		                      "job_kind": "Complaint", "status": OPEN})
		fill_from_complaint(job, c)
		job.flags.via_action = True
		log(job, "Created", _("For complaint {0}.").format(c.name), by="Administrator")
		job.insert(ignore_permissions=True)
		return job.name
	job = frappe.get_doc("Field Job", name)
	before = (job.team, job.assigned_to)
	fill_from_complaint(job, c)
	if (job.team, job.assigned_to) != before:
		who = frappe.db.get_value("User", job.assigned_to, "full_name") if job.assigned_to else frappe.db.get_value("Complaint Team", job.team, "team_name")
		if job.status != OPEN and before[1] and before[1] != job.assigned_to:
			job.status = OPEN  # with someone else now: it starts again for them
		log(job, "Reassigned", _("To {0}.").format(who), by="Administrator")
	save(job)
	return job.name


def fill_from_complaint(job, c):
	t = frappe.get_cached_doc("Complaint Type", c.complaint_type)
	job.update({"department": c.department, "team": c.team, "assigned_to": c.assigned_to, "priority": c.priority, "due_by": c.due_by,
	            "property": c.property, "connection": c.connection or complaints.connection_of(c.property), "location_note": c.location_note,
	            "resident_name": c.reporter_name, "resident_mobile": c.reporter_mobile, "resident_photo": c.photo,
	            "title": c.complaint_title, "instructions": "\n".join(x for x in (c.type_name, c.description) if x),
	            "safety_advice": c.safety_advice if c.priority == "Emergency" else None, "needs_meter": cint(t.asks_meter_reading)})
	job.update(place_of(c.property, c.latitude, c.longitude))
	job.meter_no_expected = meter_of(job.connection)


# ---------------------------------------------------------------- service requests (SRV-05)
def for_request(sr):
	"""A request at a Field step gets a job for that step; a job for a step the request has left (done at the office, cancelled,
	rejected) ends."""
	if frappe.flags.field_step or not module_on(sr.society):  # a phone's step changes the request and its job together
		return None
	step = next((s for s in sr.steps if s.idx == cint(sr.current_step)), None)
	at_field = sr.status in ("Open", "In Progress") and step is not None and step.step_kind == "Field" and step.status == "Pending"
	for name in frappe.get_all("Field Job", filters={"source_doctype": "Service Request", "source_name": sr.name, "status": ["in", ACTIVE]}, pluck="name"):
		job = frappe.get_doc("Field Job", name)
		if not at_field or cint(job.source_step) != step.idx:
			end(job, CANCELLED, _("The request moved on at the office") if sr.status in ("Open", "In Progress", "Completed") else _("Request {0}").format(_(sr.status).lower()))
	if not at_field or open_job("Service Request", sr.name, step.idx) or frappe.db.exists(
			"Field Job", {"source_doctype": "Service Request", "source_name": sr.name, "source_step": step.idx, "status": RETURNED}):
		return None  # a returned job waits for the office to send it again
	return new_request_job(sr, step)


def new_request_job(sr, step, team=None, user=None):
	conn = frappe.db.get_value("Connection", sr.connection, ["utility", "property"], as_dict=True) if sr.connection else None
	utility, prop = sr.utility or (conn and conn.utility), sr.property or (conn and conn.property)  # a new connection's request has no connection yet
	department = frappe.db.get_value("Complaint Department", {"society": sr.society, "utility": utility, "enabled": 1}, "name") if utility else None
	block = frappe.db.get_value("Property", prop, "block") if prop else None
	if not team:  # the request type's choice (increment 90): a chosen team brings its own department
		rt = frappe.db.get_value("Service Request Type", sr.request_type, ["send_to", "default_team", "default_person"], as_dict=True) or frappe._dict()
		if rt.send_to == complaints.CHOSEN_TEAM and rt.default_team and cint(frappe.db.get_value("Complaint Team", rt.default_team, "enabled")):
			department = frappe.db.get_value("Complaint Team", rt.default_team, "department")
		team, person = complaints.route(department, block, rt.send_to, rt.default_team, rt.default_person)
		user = user or person
	t = frappe.get_cached_value("Service Request Type", sr.request_type, "type_name") or sr.kind
	job = frappe.get_doc({"doctype": "Field Job", "society": sr.society, "source_doctype": "Service Request", "source_name": sr.name,
	                      "source_step": step.idx, "job_kind": "Service request", "status": OPEN, "department": department, "team": team,
	                      "assigned_to": user, "priority": "Normal", "due_by": get_datetime(step.due_date) if step.due_date else None,
	                      "property": prop, "connection": sr.connection, "resident_name": sr.consumer_name,
	                      "resident_mobile": frappe.db.get_value("Consumer", sr.consumer, "mobile_no") if sr.consumer else None,
	                      "title": f"{t}: {step.step_name}"[:140], "needs_meter": int(bool(sr.connection and meter_of(sr.connection))),
	                      "instructions": "\n".join(x for x in (f"{t}: {step.step_name}", sr.description) if x)})
	job.update(place_of(prop))
	job.meter_no_expected = meter_of(sr.connection)
	job.flags.via_action = True
	log(job, "Created", _("For request {0}, step {1}: {2}.").format(sr.name, step.idx, step.step_name), by="Administrator")
	job.insert(ignore_permissions=True)
	tell_staff(job, _("New job {0}: {1}, {2}").format(job.name, job.title, where_text(job)))
	return job.name


# ---------------------------------------------------------------- telling staff
def where_text(job) -> str:
	return (_("house {0}").format(job.house_no) if job.house_no else cstr(job.location_note)) or ""


def tell_staff(job, subject, sms=False):
	return complaints.alert(job, [job.assigned_to] if job.assigned_to else complaints.team_members(job.team), subject, sms=sms)


def end(job, status, reason, by=None):
	"""Cancel or return a job (never delete it). Whoever had it is told it has left their list."""
	had = job.assigned_to
	job.status, job.ended_reason = status, cstr(reason)[:140]
	job.set("cancelled_on" if status == CANCELLED else "returned_on", now_datetime())
	log(job, "Cancelled" if status == CANCELLED else "Returned", reason, by=by or "Administrator")
	save(job)
	if status == CANCELLED and had and had != frappe.session.user:
		complaints.alert(job, [had], _("Job {0} was taken off your list: {1}").format(job.name, reason))


# ---------------------------------------------------------------- the office (JOB-10)
def _office_job(name):
	job = frappe.get_doc("Field Job", name)
	licensing.require_module(licensing.COMPLAINTS, job.society)
	rights.require("complaints.desk")
	job.check_permission("write")
	return job


@frappe.whitelist(methods=["POST"])
def assign(name: str, team: str | None = None, user: str | None = None, note: str | None = None):
	"""Give a job to a team or a person. A complaint's job is assigned through its complaint (one record of who has it); a request's
	job directly. A returned or cancelled request job is sent out again as a new job."""
	job = _office_job(name)
	if not team and not user:
		frappe.throw(_("Choose a team or a person."))
	if job.source_doctype == "Complaint":
		complaints.assign(job.source_name, team=team, user=user, note=note)
		return {"name": open_job("Complaint", job.source_name)}
	if team and frappe.db.get_value("Complaint Team", team, "society") != job.society:
		frappe.throw(_("{0} isn't a team of this society.").format(team))
	if job.status not in ACTIVE and job.source_doctype == ASSET:
		from utility_billing.utility_billing import maintenance  # noqa: PLC0415

		return {"name": maintenance.send_again(job, team=team, user=user)}
	if job.status not in ACTIVE:
		sr = frappe.get_doc("Service Request", job.source_name)
		if sr.status not in ("Open", "In Progress") or cint(sr.current_step) != cint(job.source_step):
			frappe.throw(_("Request {0} has moved on; this step needs no visit now.").format(sr.name))
		if open_job("Service Request", sr.name, job.source_step):
			frappe.throw(_("This step already has a job in the field."))
		step = next(s for s in sr.steps if s.idx == cint(job.source_step))
		return {"name": new_request_job(sr, step, team=team or job.team, user=user)}
	had = job.assigned_to
	job.team, job.assigned_to = team or job.team, user or (None if team and team != job.team else job.assigned_to)
	if had and had != job.assigned_to:
		job.status = OPEN
	who = frappe.db.get_value("User", job.assigned_to, "full_name") if job.assigned_to else frappe.db.get_value("Complaint Team", job.team, "team_name")
	log(job, "Reassigned" if had else "Assigned", " ".join(x for x in (_("To {0}.").format(who), note) if x))
	save(job)
	tell_staff(job, _("Job {0} is yours: {1}, {2}").format(job.name, job.title, where_text(job)))
	if had and had != job.assigned_to:
		complaints.alert(job, [had], _("Job {0} was given to someone else.").format(job.name))
	return {"name": job.name}


@frappe.whitelist(methods=["POST"])
def cancel(name: str, reason: str | None = None):
	"""Take a job out of the field. A complaint stays with its team's queue, waiting to be given out again."""
	job = _office_job(name)
	if job.status not in ACTIVE:
		frappe.throw(_("A {0} job can't be cancelled.").format(_(job.status).lower()))
	if not cstr(reason).strip():
		frappe.throw(_("Give the reason."))
	end(job, CANCELLED, cstr(reason).strip(), by=frappe.session.user)
	if job.source_doctype == "Complaint":
		c = frappe.get_doc("Complaint", job.source_name)
		if c.status in complaints.WORKABLE:
			c.assigned_to = None
			c.log("Field job cancelled", cstr(reason).strip(), internal=1)
			c.flags.via_action = True
			c.save(ignore_permissions=True)
	return {"name": job.name, "status": job.status}


# ---------------------------------------------------------------- the phone's steps (JOB-03 to 08)
def mine(job, user) -> bool:
	"""Whether a job is on this person's list: given to them, or to their team and not yet taken by anyone."""
	if job.status not in ACTIVE:
		return False
	return job.assigned_to == user or (not job.assigned_to and job.team and job.team in complaints.my_teams(user))


def gone_reason(job, user) -> str:
	if job.status == DONE:
		return _("Done")
	if job.status == CANCELLED:
		if job.ended_reason in (_("Resolved at the office"), _("Closed")):
			return _("Closed by the office: {0}").format(job.ended_reason)  # not the field staff's doing (staging test, 2026-12-04)
		return _("Cancelled: {0}").format(job.ended_reason or "")
	if job.status == RETURNED:
		return _("Returned: {0}").format(job.ended_reason or "")
	return _("Given to someone else")


def apply_step(job_name, user, action, event_id, at=None, latitude=None, longitude=None, note=None, fix=None, reason=None,
               meter_no=None, meter_reading=None, device=None, extra=None) -> dict:
	"""One step from a phone. The same event ID answers the same however often it comes (JOB-08). A step for a job no longer the
	sender's is kept for review and refused with Gone (JOB-10)."""
	busy = frappe.flags.field_step
	frappe.flags.field_step = True  # the step changes the job and its complaint together: the complaint's hook leaves the job alone
	try:
		return _apply_step(job_name, user, action, event_id, at, latitude, longitude, note, fix, reason, meter_no, meter_reading, device, extra)
	finally:
		frappe.flags.field_step = busy


def _apply_step(job_name, user, action, event_id, at, latitude, longitude, note, fix, reason, meter_no, meter_reading, device, extra=None) -> dict:
	event_id = cstr(event_id).strip()[:64]
	if len(event_id) < 8:
		frappe.throw(_("Send the step's own event ID."))
	if action not in STEPS:
		frappe.throw(_("Unknown step {0}.").format(action))
	held = frappe.db.get_value("Field Job Event", {"event_id": event_id, "parenttype": "Field Job"}, ["parent", "applied", "refusal"], as_dict=True)
	if held:
		if held.parent != job_name:
			frappe.throw(_("This event ID was already used for another job."))
		if not cint(held.applied):
			frappe.throw(held.refusal, Gone)
		return {**payload(frappe.get_doc("Field Job", job_name)), "duplicate": True}
	if not frappe.db.exists("Field Job", job_name):
		frappe.throw(_("No job {0}.").format(job_name), frappe.DoesNotExistError)
	job = frappe.get_doc("Field Job", job_name)
	if not module_on(job.society):
		frappe.throw(licensing.module_refusal(licensing.COMPLAINTS, job.society), frappe.PermissionError)
	ctx = {"event_id": event_id, "at": at, "latitude": latitude, "longitude": longitude, "device": device, "by": user}
	if not mine(job, user):
		refusal = _("This job is no longer on your list ({0}). What you sent is kept for the office.").format(gone_reason(job, user))
		log(job, f"Not applied: {action}", note, applied=0, refusal=refusal, **ctx)
		save(job)
		if not frappe.flags.in_test:  # a test keeps its own transaction, rolled back at its end
			frappe.db.commit()  # the refusal is answered with an error, which would otherwise roll back the record of it
		frappe.throw(refusal, Gone)
	target = STEPS[action]
	if action != "cant_complete" and job.source_doctype == "Complaint":
		why = frappe.db.get_value("Complaint", job.source_name, ["status", "hold_reason"], as_dict=True)
		if why and why.status == complaints.ON_HOLD:  # v1.9.1: the office stopped the work; giving the job back stays possible
			frappe.throw(_("This job is on hold: {0} The office will take it off hold.").format(cstr(why.hold_reason).rstrip(".") + "."), OnHold)
	if action != "cant_complete" and ORDER[target] < ORDER.get(job.status, 0):
		return {**payload(job), "duplicate": True}  # an earlier step arriving late: already past it
	if not job.assigned_to:  # taken from the team's list by whoever accepts it first
		job.assigned_to = user
		if job.source_doctype == "Complaint":
			c = frappe.get_doc("Complaint", job.source_name)
			c.assigned_to = user
			c.log("Taken", _("By {0}, from the team's list.").format(frappe.db.get_value("User", user, "full_name") or user))
			c.flags.via_action = True
			c.save(ignore_permissions=True)
	if action == "done":
		finish(job, user, note, fix, meter_no, meter_reading, latitude, longitude, ctx, extra=extra)
	elif action == "cant_complete":
		give_back(job, user, reason, note, ctx)
	else:
		now = get_datetime(at) if at else now_datetime()
		for step in ("accept", "on_the_way", "arrived"):
			field = f"{step}_on" if step != "accept" else "accepted_on"
			if ORDER[STEPS[step]] <= ORDER[target] and not job.get(field):
				job.set(field, now)
		job.status = target
		log(job, {"accept": "Accepted", "on_the_way": "On the way", "arrived": "Arrived"}[action], note, **ctx)
		save(job)
		if job.source_doctype == "Complaint":
			c = frappe.get_doc("Complaint", job.source_name)
			if c.status in (complaints.ASSIGNED, complaints.REGISTERED, complaints.REOPENED):
				frappe.set_user(user)
				try:
					complaints.start(c.name, _("From the phone: {0}.").format(job.events[-1].action.lower()))
				finally:
					frappe.set_user("Administrator")
	return payload(frappe.get_doc("Field Job", job.name))


def finish(job, user, note, fix, meter_no, meter_reading, latitude, longitude, ctx, extra=None, office=False):
	"""Done. `extra`: an asset job's checklist answers, parts, minutes and running hours (v1.5). `office`: recorded at the office,
	where no photo is asked for."""
	what = " ".join(x for x in (cstr(fix).strip() + "." if cstr(fix).strip() else "", cstr(note).strip()) if x).strip()
	if not what and job.source_doctype == ASSET and job.checks:
		what = _("Checklist completed.")
	if not what:
		frappe.throw(_("Say what was done: choose a fix or write a short note."))
	if not job.after_photo and not office:
		frappe.throw(_("Take the photo after the work first."))
	change = meter_change_of(job)
	if change:  # the meter goes on the account with this visit: its readings come with Done (v1.8.4)
		x = extra or {}
		if meter_reading in (None, ""):
			meter_reading = x.get("new_first_reading") if change["kind"] == "install" else (None if cint(x.get("old_unreadable")) else x.get("final_reading"))
		if meter_no in (None, "") and change["old_meter"]:
			meter_no = change["old_meter"]
	elif cint(job.needs_meter) and meter_reading in (None, ""):
		frappe.throw(_("Enter the meter reading."))
	job.update({"result_note": cstr(note).strip() or None, "fix": cstr(fix).strip()[:140] or None, "meter_no": cstr(meter_no).strip()[:60] or None,
	            "meter_reading": flt(meter_reading) if meter_reading not in (None, "") else None})
	if job.meter_no and job.meter_no_expected and job.meter_no.replace(" ", "").lower() != job.meter_no_expected.replace(" ", "").lower():
		job.meter_mismatch = 1
	frappe.db.savepoint("field_job_done")  # the job and what it finishes stand or fall together
	try:
		if job.source_doctype == "Complaint":
			c = frappe.get_doc("Complaint", job.source_name)
			if c.status in complaints.WORKABLE:
				complaints.mark_resolved(c, what, photo=job.after_photo, by=user)
		elif job.source_doctype == ASSET:
			from utility_billing.utility_billing import maintenance  # noqa: PLC0415

			maintenance.finish(job, user, extra, what)
		else:
			from utility_billing.utility_billing import servicereq  # noqa: PLC0415

			sr = frappe.get_doc("Service Request", job.source_name)
			if change:
				put_meter(sr, change, extra or {})
			servicereq.do_step(sr, job.source_step, user, remarks=what, reading=job.meter_reading, photo=job.after_photo,
			                   latitude=latitude, longitude=longitude, check_role=False)
		job.status, job.done_on = DONE, get_datetime(ctx["at"]) if ctx.get("at") else now_datetime()
		for field in ("accepted_on", "on_the_way_on", "arrived_on"):
			job.set(field, job.get(field) or job.done_on)
		log(job, "Done", what, **ctx)
		save(job)
		if job.source_doctype == ASSET:
			maintenance.refresh_asset(job.asset)
	except Exception:
		frappe.db.rollback(save_point="field_job_done")
		raise


def meter_change_of(job) -> dict | None:
	"""A request job whose Done puts a meter on the account: the last visit of a meter change or net-metering request ("replace"), or
	of a new connection, temporary connection or split ("install"), while the office hasn't chosen the meter on the request. The
	phone then asks for the new meter's number and first reading, and for a change the old meter's final reading (v1.8.4; before,
	Done was refused with "Choose the new meter")."""
	if job.source_doctype != "Service Request" or job.status in (DONE, CANCELLED, RETURNED):
		return None
	from utility_billing.utility_billing import servicereq  # noqa: PLC0415

	sr = frappe.db.get_value("Service Request", job.source_name, ["kind", "new_meter", "connection"], as_dict=True)
	replace = (servicereq.METER, servicereq.NETMETER)
	if not sr or sr.new_meter or sr.kind not in (*replace, *servicereq.INSTALLS_METER):
		return None
	if cint(job.source_step) != frappe.db.count("Service Request Step", {"parent": job.source_name, "parenttype": "Service Request"}):
		return None  # an earlier visit (a site survey): the meter goes in at the last step
	kind = "replace" if sr.kind in replace else "install"
	old = meter_of(sr.connection) if kind == "replace" and sr.connection else None
	old_type = frappe.db.get_value("Meter", old, "meter_type") if old else None
	out = {"kind": kind, "old_meter": old, "net_metering": sr.kind == servicereq.NETMETER or old_type == "Net Metering",
	       "old_previous": None, "old_previous_export": None}
	if old:  # the old meter's last reading, so the phone can warn of a final reading below it (v1.8.5)
		from utility_billing.utility_billing import readings  # noqa: PLC0415

		try:
			ctx = readings.reading_context(sr.connection, frappe.utils.nowdate())
			out["old_previous"] = flt(ctx.previous_reading)
			if out["net_metering"]:
				out["old_previous_export"] = flt(ctx.get("previous_export_reading"))
		except frappe.ValidationError:
			frappe.clear_last_message()
	return out


def put_meter(sr, change, x):
	"""Put the phone's new meter and readings on the request, before its last step makes the change."""
	if x.get("new_first_reading") in (None, "") or flt(x.get("new_first_reading")) < 0:
		frappe.throw(_("Give the new meter's first reading."))
	net = change["net_metering"]
	if net and x.get("new_first_export") in (None, ""):
		frappe.throw(_("Give the new meter's first export reading."))
	old = frappe.get_doc("Meter", change["old_meter"]) if change["old_meter"] else None
	if change["kind"] == "replace":
		unreadable = cint(x.get("old_unreadable"))
		if not unreadable and x.get("final_reading") in (None, ""):
			frappe.throw(_("Give the old meter's final reading, or say it couldn't be read."))
		sr.update({"old_meter_reading": 0 if unreadable else flt(x.get("final_reading")), "old_meter_unreadable": unreadable,
		           "old_meter_export_reading": flt(x.get("final_export")) or None})
	sr.update({"new_meter": meter_for(sr, x.get("new_meter_serial"), old, net), "new_meter_reading": flt(x.get("new_first_reading")),
	           "new_meter_export_reading": flt(x.get("new_first_export")) or None})
	sr.flags.from_steps = True
	sr.save(ignore_permissions=True)


def meter_for(sr, serial, old, net) -> str:
	"""The new meter by its number: one in the society's store, or, if the store doesn't know it, made like the old one (a new
	connection's like the request's utility)."""
	serial = cstr(serial).strip().upper()[:140]
	if not serial:
		frappe.throw(_("Give the new meter's number."))
	if old and serial == old.name.upper():
		frappe.throw(_("The new meter's number is the old meter's."))
	m = frappe.db.get_value("Meter", serial, ["name", "society", "status", "current_connection"], as_dict=True)
	if m:
		if m.society != sr.society:
			frappe.throw(_("Meter {0} belongs to another society.").format(serial))
		if m.current_connection or m.status not in ("In Store", "Issued"):
			frappe.throw(_("Meter {0} is {1}; it can't be put on this account.").format(serial, _(m.status)))
		return m.name
	utility = (old and old.utility) or sr.utility or (sr.connection and frappe.db.get_value("Connection", sr.connection, "utility"))
	values = {"doctype": "Meter", "serial_no": serial, "society": sr.society, "utility": utility, "status": "In Store",
	          "meter_type": "Net Metering" if net else (old.meter_type if old else "Single Phase")}
	if old:
		values.update({"make": old.make, "digits": old.digits, "multiplier": old.multiplier or 1, "meter_profile": old.meter_profile,
		               **({} if net else {"registers": old.registers})})
	new = frappe.get_doc(values)
	new.insert(ignore_permissions=True)
	return new.name


def give_back(job, user, reason, note, ctx):
	if reason not in RETURN_REASONS:
		frappe.throw(_("Choose why it can't be completed."))
	text = " ".join(x for x in (reason + ".", cstr(note).strip()) if x)
	job.status, job.returned_on, job.ended_reason = RETURNED, now_datetime(), reason
	log(job, "Can't complete", text, **ctx)
	save(job)
	if job.source_doctype == "Complaint":
		c = frappe.get_doc("Complaint", job.source_name)
		if c.status in complaints.WORKABLE:
			c.assigned_to, c.field_job = None, None  # back in the team's queue, with no job until the desk sends it out again
			if c.status == complaints.IN_PROGRESS:
				c.status = complaints.ASSIGNED
			c.log("Returned from the field", text, old=complaints.IN_PROGRESS)
			c.flags.via_action = True
			c.save(ignore_permissions=True)
		complaints.alert(c, [complaints.department_heads(c).supervisor], _("Job for complaint {0} returned: {1}").format(c.name, text))
	else:
		heads = frappe.db.get_value("Complaint Department", job.department, ["supervisor"], as_dict=True) if job.department else None
		subject = _("Job {0} on asset {1} returned: {2}") if job.source_doctype == ASSET else _("Job {0} for request {1} returned: {2}")
		complaints.alert(job, [heads and heads.supervisor], subject.format(job.name, job.source_name, text))


def attach_photo(job_name, user, kind, content, digest) -> dict:
	"""A before or after photo (JOB-04). The same photo twice is kept once."""
	job = frappe.get_doc("Field Job", job_name)
	if not mine(job, user):
		frappe.throw(_("This job is no longer on your list ({0}).").format(gone_reason(job, user)), Gone)
	kind = kind if kind in PHOTO_KINDS else "After"
	field = "before_photo" if kind == "Before" else "after_photo"
	if job.get(f"{field}_sha256") == digest:
		return {"job": job.name, "kind": kind, "file_url": job.get(field), "duplicate": True}
	png = content[:8] == b"\x89PNG\r\n\x1a\n"
	file = frappe.get_doc({"doctype": "File", "file_name": f"{job.name}-{kind.lower()}-{digest[:8]}.{'png' if png else 'jpg'}",
	                       "attached_to_doctype": "Field Job", "attached_to_name": job.name, "attached_to_field": field, "is_private": 1,
	                       "content": content})
	file.insert(ignore_permissions=True)
	job.set(field, file.file_url)
	job.set(f"{field}_sha256", digest)
	log(job, f"{kind} photo", by=user)
	save(job)
	return {"job": job.name, "kind": kind, "file_url": file.file_url, "duplicate": False}


# ---------------------------------------------------------------- what the phone gets (JOB-01, 02)
def fixes_of(department) -> list[str]:
	text = frappe.db.get_value("Complaint Department", department, "common_fixes") if department else None
	return [x.strip() for x in cstr(text).splitlines() if x.strip()]


def payload(job) -> dict:
	source_status = frappe.db.get_value(job.source_doctype, job.source_name, "status")
	return {"id": job.name, "kind": job.job_kind, "source": job.source_name, "source_status": source_status, "title": job.title,
	        "status": job.status, "priority": job.priority, "rank": complaints.RANK.get(job.priority, 4), "due_by": str(job.due_by or "") or None,
	        "department": frappe.db.get_value("Complaint Department", job.department, "department_name") if job.department else None,
	        "house_no": job.house_no, "block": job.block, "location_note": job.location_note, "latitude": job.latitude, "longitude": job.longitude,
	        "resident_name": job.resident_name, "resident_mobile": job.resident_mobile, "has_resident_photo": bool(job.resident_photo),
	        "instructions": job.instructions, "safety_advice": job.safety_advice, "needs_meter": bool(cint(job.needs_meter)),
	        "meter_no": job.meter_no_expected, "fixes": fixes_of(job.department), "return_reasons": list(RETURN_REASONS),
	        "has_before_photo": bool(job.before_photo), "has_after_photo": bool(job.after_photo),
	        "accepted_on": str(job.accepted_on or "") or None, "arrived_on": str(job.arrived_on or "") or None,
	        "meter_change": meter_change_of(job), **complaint_part(job), **asset_part(job)}


def complaint_part(job) -> dict:
	"""What the phone shows of the job's complaint beyond its status (v1.9.1, staging test): `on_hold`, with why and the day it is
	looked at again; and `revisit`, when the resident said the fix didn't hold and this job is the visit after it, with their words and
	what the earlier visit recorded."""
	out = {"on_hold": None, "revisit": None}
	if job.source_doctype != "Complaint":
		return out
	c = frappe.db.get_value("Complaint", job.source_name, ["status", "hold_reason", "hold_review_on", "held_on", "reopen_count", "reopened_on"], as_dict=True)
	if not c:
		return out
	if c.status == complaints.ON_HOLD:
		out["on_hold"] = {"reason": c.hold_reason, "review_on": str(c.hold_review_on or "") or None, "since": str(c.held_on or "") or None}
	if cint(c.reopen_count) and c.reopened_on and job.creation and get_datetime(job.creation) >= get_datetime(c.reopened_on):
		said = frappe.get_all("Complaint Event", filters={"parent": job.source_name, "parenttype": "Complaint", "action": "Reopened"},
		                      fields=["note"], order_by="idx desc", limit=1)
		earlier = frappe.get_all("Field Job", filters={"source_doctype": "Complaint", "source_name": job.source_name, "status": DONE,
		                                               "done_on": ["<=", c.reopened_on]},
		                         fields=["name", "done_on", "fix", "result_note"], order_by="done_on desc", limit=1)
		e = earlier[0] if earlier else frappe._dict()
		out["revisit"] = {"times": cint(c.reopen_count), "reopened_on": str(c.reopened_on), "reason": said[0].note if said else None,
		                  "earlier_job": e.get("name"), "earlier_done_on": str(e.get("done_on") or "") or None,
		                  "earlier_fix": e.get("fix"), "earlier_note": e.get("result_note")}
	return out


def asset_part(job) -> dict:
	"""For a job on an asset: the asset and the checklist to answer with Done (v1.5, FS-AST-03)."""
	if job.source_doctype != ASSET:
		return {"asset": None, "checklist": []}
	from utility_billing.utility_billing import maintenance  # noqa: PLC0415

	return maintenance.payload(job)


def list_for(user, held=None) -> dict:
	"""The person's jobs, most urgent first, and for each job the phone still holds that left the list, why (JOB-01, 10)."""
	teams = complaints.my_teams(user)
	rows = frappe.get_all("Field Job", filters={"status": ["in", ACTIVE]}, or_filters={"assigned_to": user, "team": ["in", teams or ["-"]]},
	                      fields=["name", "assigned_to", "team", "society"], order_by="modified desc", limit=500)
	jobs, stores = [], set()
	for r in rows:
		if r.assigned_to and r.assigned_to != user:
			continue
		if not module_on(r.society):
			continue
		jobs.append(payload(frappe.get_doc("Field Job", r.name)))
		if jobs[-1]["asset"]:
			stores.add(r.society)
	jobs.sort(key=lambda j: (j["rank"], j["due_by"] or "9999"))
	listed = {j["id"] for j in jobs}
	gone = []
	for name in [cstr(x) for x in (held or []) if cstr(x) and cstr(x) not in listed][:500]:
		job = frappe.get_doc("Field Job", name) if frappe.db.exists("Field Job", name) else None
		gone.append({"id": name, "reason": gone_reason(job, user) if job else _("No longer exists")})
	parts = []
	if stores:
		from utility_billing.utility_billing import maintenance  # noqa: PLC0415

		parts = maintenance.catalogue(stores)  # for "parts used" on an asset job
	return {"server_time": str(now_datetime()), "jobs": jobs, "gone": gone, "parts": parts}


# ---------------------------------------------------------------- what the person has done (v1.9.0)
HISTORY_DAYS = 62  # the phone shows two months of ended jobs (user, 2026-12-19: "for at least last 2 months")
CONTACT_DAYS = 7  # the resident's name and mobile leave an ended job after a week: the work is over
ENDED = (DONE, RETURNED, CANCELLED)
ENDED_ON = "coalesce(done_on, returned_on, cancelled_on)"


def ended_on(job):
	return job.done_on or job.returned_on or job.cancelled_on


def history(user, before=None, limit=None) -> dict:
	"""The jobs this person ended in the last HISTORY_DAYS, newest first: done, returned by them, or taken off them by the office.
	A page of `limit` (30; at most 100); `before` (the `next_before` of the page before) gives the next page."""
	limit = min(max(cint(limit) or 30, 1), 100)
	values = {"user": user, "statuses": ENDED, "since": add_days(now_datetime(), -HISTORY_DAYS), "limit": limit + 1}
	older = ""
	if cstr(before).strip():
		try:
			values["before"] = get_datetime(cstr(before).strip())
		except Exception:
			frappe.throw(_("Send `before` as a date and time."))
		older = f" and {ENDED_ON} < %(before)s"
	rows = frappe.db.sql(
		f"""select name, society, {ENDED_ON} as ended_on from `tabField Job`
		where assigned_to = %(user)s and status in %(statuses)s and {ENDED_ON} >= %(since)s{older}
		order by {ENDED_ON} desc, name desc limit %(limit)s""", values, as_dict=True)
	more, rows = len(rows) > limit, rows[:limit]
	jobs = [done_payload(frappe.get_doc("Field Job", r.name)) for r in rows if module_on(r.society)]
	return {"server_time": str(now_datetime()), "jobs": jobs, "more": more, "next_before": str(rows[-1].ended_on) if more else None,
			"history_days": HISTORY_DAYS}


def done_payload(job) -> dict:
	"""An ended job as the phone's history shows it: what `jobs` sent, without what only an open job needs, and with the result."""
	at = ended_on(job)
	recent = bool(at) and get_datetime(at) >= add_days(now_datetime(), -CONTACT_DAYS)
	return {"id": job.name, "kind": job.job_kind, "source": job.source_name, "title": job.title,
			"source_status": frappe.db.get_value(job.source_doctype, job.source_name, "status"),
			"final_status": job.status, "ended_on": str(at or "") or None, "ended_reason": job.ended_reason or None,
			"priority": job.priority, "due_by": str(job.due_by or "") or None,
			"department": frappe.db.get_value("Complaint Department", job.department, "department_name") if job.department else None,
			"house_no": job.house_no, "block": job.block, "location_note": job.location_note, "latitude": job.latitude, "longitude": job.longitude,
			"resident_name": job.resident_name if recent else None, "resident_mobile": job.resident_mobile if recent else None,
			"instructions": job.instructions, "asset": job.asset,
			"accepted_on": str(job.accepted_on or "") or None, "arrived_on": str(job.arrived_on or "") or None,
			"done_on": str(job.done_on or "") or None, "fix": job.fix, "result_note": job.result_note,
			"meter_no": job.meter_no or job.meter_no_expected, "meter_reading": job.meter_reading if job.status == DONE and job.meter_no else None,
			"meter_mismatch": bool(cint(job.meter_mismatch)), "minutes": cint(job.minutes_spent) or None,
			"parts_used": [{"name": p.part_name or p.part, "qty": flt(p.qty), "unit": p.unit} for p in job.parts],
			"has_before_photo": bool(job.before_photo), "has_after_photo": bool(job.after_photo), "meter_change": meter_changed(job)}


def meter_changed(job) -> dict | None:
	"""For a done job that put a meter on the account: the new meter and the readings taken at the change."""
	if job.source_doctype != "Service Request" or job.status != DONE:
		return None
	from utility_billing.utility_billing import servicereq  # noqa: PLC0415

	sr = frappe.db.get_value("Service Request", job.source_name, ["kind", "new_meter", "new_meter_reading", "new_meter_export_reading",
							 "old_meter_reading", "old_meter_export_reading", "old_meter_unreadable"], as_dict=True)
	replace = (servicereq.METER, servicereq.NETMETER)
	if not sr or not sr.new_meter or sr.kind not in (*replace, *servicereq.INSTALLS_METER):
		return None
	if cint(job.source_step) != frappe.db.count("Service Request Step", {"parent": job.source_name, "parenttype": "Service Request"}):
		return None
	net = sr.kind == servicereq.NETMETER or frappe.db.get_value("Meter", sr.new_meter, "meter_type") == "Net Metering"
	out = {"kind": "replace" if sr.kind in replace else "install", "net_metering": net, "new_meter": sr.new_meter,
		   "new_first_reading": flt(sr.new_meter_reading), "new_first_export": flt(sr.new_meter_export_reading) if net else None,
		   "old_meter": None, "old_meter_unreadable": False, "old_final_reading": None, "old_final_export": None}
	if sr.kind in replace:
		unreadable = bool(cint(sr.old_meter_unreadable))
		out.update({"old_meter": job.meter_no, "old_meter_unreadable": unreadable,
					"old_final_reading": None if unreadable else flt(sr.old_meter_reading),
					"old_final_export": flt(sr.old_meter_export_reading) if net and not unreadable else None})
	return out


def ended_photo(job_name, user, kind) -> dict:
	"""The before or after photo of one of the person's ended jobs, while the job is in their history."""
	job = frappe.get_doc("Field Job", job_name) if job_name and frappe.db.exists("Field Job", job_name) else None
	at = job and ended_on(job)
	if not job or job.assigned_to != user or job.status not in ENDED or not at or get_datetime(at) < add_days(now_datetime(), -HISTORY_DAYS):
		frappe.throw(_("This job isn't in your history."), Gone)
	kind = kind if kind in PHOTO_KINDS else "After"
	url = job.before_photo if kind == "Before" else job.after_photo
	if not url:
		return {"job": job.name, "kind": kind, "file_name": None, "content_b64": None}
	f = frappe.get_doc("File", {"file_url": url, "attached_to_doctype": "Field Job", "attached_to_name": job.name})
	return {"job": job.name, "kind": kind, "file_name": f.file_name, "content_b64": base64.b64encode(f.get_content()).decode()}


# ---------------------------------------------------------------- who sees what (hooks)
def query(user=None) -> str:
	user = user or frappe.session.user
	if user == "Administrator" or complaints.sees_all(user):
		return ""
	parts = ["`tabField Job`.assigned_to = {0}".format(frappe.db.escape(user))]
	deps, teams = complaints.my_departments(user), complaints.my_teams(user)
	if deps:
		parts.append("`tabField Job`.department in ({0})".format(", ".join(frappe.db.escape(d) for d in deps)))
	if teams:
		parts.append("`tabField Job`.team in ({0})".format(", ".join(frappe.db.escape(t) for t in teams)))
	return "(" + " or ".join(parts) + ")"


def permitted(doc, ptype=None, user=None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator" or complaints.sees_all(user) or doc.is_new():
		return True
	return bool(doc.assigned_to == user or (doc.department and doc.department in complaints.my_departments(user))
	            or (doc.team and doc.team in complaints.my_teams(user)))


# ---------------------------------------------------------------- hooks from the sources
def request_changed(doc, method=None):
	for_request(doc)
