# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Asset maintenance (v1.5; FS-AST-01 to 08). Part of the Complaints and Field Jobs module.

- **Maintenance Plan** (AST-02): the work an asset kind, or one asset, gets every so many days, months or running hours, with a
  checklist. `make_due_jobs` (daily) makes a **Field Job** of kind Maintenance for each asset whose work falls due within the
  plan's days ahead, with the checklist copied onto the job (AST-03). One job at a time per asset and plan; a returned job waits
  for the office to send it out again.
- **Corrective job** (AST-08): the office raises one against an asset, by itself or from a complaint or an outage.
- **Result** (AST-04, 05): Done from the phone, or Record Result at the office, takes the checklist's answers, the parts used, the
  minutes spent and the hour meter's reading. Parts are issued from the store (a Store Part Movement each): stock falls and the
  asset's maintenance cost rises. The asset's maintenance history gets a row, with the next due date of a plan by date.
- **History** (AST-06): `history` gathers an asset's jobs, complaints, outages, parts, cost and downtime.
- **Dashboard** (AST-07): `dashboard` gives the field work tab maintenance overdue, due in 7 days and assets with repeated faults.

A job on an asset has the asset as its source (Field Job.source_doctype "Network Asset")."""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, cstr, flt, get_datetime, getdate, now_datetime

from utility_billing.utility_billing import complaints, fieldjobs, licensing, rights

ASSET = "Network Asset"
MAINTENANCE, CORRECTIVE = "Maintenance", "Corrective"
KINDS = (MAINTENANCE, CORRECTIVE)
ANSWER_KINDS = ("Done", "Yes or No", "Number", "Text")
IN_USE = ("In service", "Under repair")
REPEAT_FAULTS, REPEAT_DAYS, SOON_DAYS = 3, 90, 7
ORIGINS = ("Complaint", "Outage")
YES, NO = ("yes", "y", "true", "1", "done"), ("no", "n", "false", "0")


# ---------------------------------------------------------------- the records' own rules
def check_plan(p):
	if cint(p.every) <= 0:
		frappe.throw(_("Every: give the number of days, months or running hours."))
	if cint(p.days_ahead) < 0:
		frappe.throw(_("Days ahead can't be negative."))
	if p.applies_to == "One asset":
		p.asset_type = None
		if not p.asset:
			frappe.throw(_("Choose the asset."))
		if frappe.db.get_value(ASSET, p.asset, "society") != p.society:
			frappe.throw(_("{0} isn't an asset of this society.").format(p.asset))
	else:
		p.asset = None
		if not p.asset_type:
			frappe.throw(_("Choose the asset kind."))
	if p.team:
		team = frappe.db.get_value("Complaint Team", p.team, ["society", "department"], as_dict=True)
		if team.society != p.society:
			frappe.throw(_("{0} isn't a team of this society.").format(p.team))
		p.department = p.department or team.department
	if p.department and frappe.db.get_value("Complaint Department", p.department, "society") != p.society:
		frappe.throw(_("{0} isn't a department of this society.").format(p.department))
	for c in p.checklist:
		c.task = cstr(c.task).strip()
		if c.answer_kind != "Number":
			c.unit, c.min_value, c.max_value = None, 0, 0
		elif flt(c.max_value) and flt(c.min_value) > flt(c.max_value):
			frappe.throw(_("Checklist row {0}: the lowest normal value is above the highest.").format(c.idx))


def check_parent(a):
	"""An asset is part of another asset of its own society, and never of itself or of one of its own parts."""
	if not a.parent_asset:
		return
	seen, at = {a.name}, a.parent_asset
	while at:
		if at in seen:
			frappe.throw(_("An asset can't be part of itself or of one of its own parts."))
		seen.add(at)
		row = frappe.db.get_value(ASSET, at, ["parent_asset", "society"], as_dict=True)
		if not row or (at == a.parent_asset and row.society != a.society):
			frappe.throw(_("{0} isn't an asset of this society.").format(a.parent_asset))
		at = row.parent_asset


# ---------------------------------------------------------------- what is due (AST-03)
def assets_of(plan) -> list:
	f = {"society": plan.society, "status": ["in", IN_USE]}
	f.update({"name": plan.asset} if plan.applies_to == "One asset" else {"asset_type": plan.asset_type})
	return frappe.get_all(ASSET, filters=f, fields=["name", "asset_name", "running_hours", "next_maintenance"], order_by="name")


def last_done(asset, plan):
	rows = frappe.get_all("Field Job", filters={"asset": asset, "maintenance_plan": plan, "status": fieldjobs.DONE},
	                      fields=["name", "done_on", "running_hours"], order_by="done_on desc", limit=1)
	return rows[0] if rows else None


def due_of(plan, asset, today=None) -> frappe._dict:
	"""When the plan's work falls due on an asset: `date` (plans by days or months) or `hours` (by running hours), and whether
	its job should exist now."""
	today = getdate(today)
	last = last_done(asset.name, plan.name)
	if plan.interval_kind == "Running hours":
		at = flt(last.running_hours if last else 0) + cint(plan.every)
		return frappe._dict(date=None, hours=at, due=flt(asset.running_hours) >= at, last=last)
	if last:
		step = add_months if plan.interval_kind == "Months" else add_days
		date = getdate(step(getdate(last.done_on), cint(plan.every)))
	else:
		date = getdate(plan.first_due or plan.creation)
	return frappe._dict(date=date, hours=None, due=date <= getdate(add_days(today, cint(plan.days_ahead))), last=last)


def waiting(asset, plan, last=None) -> bool:
	"""A job for this asset and plan is in the field, or came back and waits for the office to send it out again."""
	if frappe.db.exists("Field Job", {"asset": asset, "maintenance_plan": plan, "status": ["in", fieldjobs.ACTIVE]}):
		return True
	f = {"asset": asset, "maintenance_plan": plan, "status": fieldjobs.RETURNED}
	if last:
		f["creation"] = [">", last.done_on]
	return bool(frappe.db.exists("Field Job", f))


def make_due_jobs(society=None, today=None, plan=None) -> list[str]:
	made = []
	f = {"enabled": 1, **({"society": society} if society else {}), **({"name": plan} if plan else {})}
	for name in frappe.get_all("Maintenance Plan", filters=f, pluck="name", order_by="name"):
		plan = frappe.get_doc("Maintenance Plan", name)
		if not fieldjobs.module_on(plan.society):
			continue
		for a in assets_of(plan):
			d = due_of(plan, a, today)
			if d.date and not a.next_maintenance:
				frappe.db.set_value(ASSET, a.name, "next_maintenance", d.date, update_modified=False)
			if not d.due or waiting(a.name, plan.name, d.last):
				continue
			made.append(plan_job(plan, a.name, d))
	return made


@frappe.whitelist(methods=["POST"])
def make_jobs_now(plan: str):
	"""The office makes a plan's due jobs now instead of waiting for the night's run (for example after setting the plan up)."""
	p = frappe.get_doc("Maintenance Plan", plan)
	licensing.require_module(licensing.COMPLAINTS, p.society)
	rights.require("complaints.desk")
	p.check_permission("read")
	if not cint(p.enabled):
		frappe.throw(_("This plan is switched off."))
	return {"made": make_due_jobs(p.society, plan=p.name)}


def daily():
	"""Scheduler (daily): jobs for maintenance that falls due."""
	for society in frappe.get_all("Maintenance Plan", filters={"enabled": 1}, pluck="society", distinct=True):
		try:
			make_due_jobs(society)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Maintenance jobs: {society}")


# ---------------------------------------------------------------- the jobs
def plan_job(plan, asset, d, team=None, user=None) -> str:
	a = frappe.get_doc(ASSET, asset)
	when = (_("due {0}").format(frappe.format(d.date, "Date")) if d.date
	        else _("due at {0} running hours").format(f"{flt(d.hours):g}"))
	return new_job(a, MAINTENANCE, f"{plan.plan_name}: {a.asset_name}", plan=plan, team=team or plan.team, user=user,
	               department=plan.department, priority=plan.priority or "Normal", instructions=plan.instructions,
	               safety=plan.safety_advice, due_by=get_datetime(f"{d.date} 23:59:59") if d.date else None,
	               note=_("Plan {0}, {1}.").format(plan.plan_name, when))


def new_job(a, kind, title, plan=None, origin=None, team=None, user=None, department=None, priority="Normal", instructions=None,
            safety=None, due_by=None, note=None) -> str:
	if not team and department:
		team, person = complaints.route(department, a.block)
		user = user or person
	job = frappe.get_doc({
		"doctype": "Field Job", "society": a.society, "source_doctype": ASSET, "source_name": a.name, "asset": a.name, "job_kind": kind,
		"status": fieldjobs.OPEN, "maintenance_plan": plan.name if plan else None, "origin_doctype": origin[0] if origin else None,
		"origin_name": origin[1] if origin else None, "department": department, "team": team, "assigned_to": user,
		"priority": priority or "Normal", "due_by": due_by, "title": cstr(title)[:140], "instructions": instructions,
		"safety_advice": safety, "block": a.block, "location_note": a.location_note or a.asset_name,
		"latitude": flt(a.latitude) or None, "longitude": flt(a.longitude) or None})
	for c in (plan.checklist if plan else []):
		job.append("checks", {f: c.get(f) for f in ("task", "answer_kind", "unit", "required", "min_value", "max_value")})
	job.flags.via_action = True
	fieldjobs.log(job, "Created", note or _("For asset {0}.").format(a.asset_name), by="Administrator" if plan else None)
	job.insert(ignore_permissions=True)
	if job.team or job.assigned_to:
		fieldjobs.tell_staff(job, _("New job {0}: {1}, {2}").format(job.name, job.title, fieldjobs.where_text(job)))
	return job.name


def send_again(job, team=None, user=None) -> str:
	"""A returned asset job goes out again as a new job, with the same work."""
	if job.status != fieldjobs.RETURNED:
		frappe.throw(_("A {0} job can't be sent out again.").format(_(job.status).lower()))
	if frappe.db.exists("Field Job", {"asset": job.asset, "maintenance_plan": job.maintenance_plan or ["is", "not set"], "job_kind": job.job_kind,
	                                  "status": ["in", fieldjobs.ACTIVE]}):
		frappe.throw(_("This work already has a job in the field."))
	a = frappe.get_doc(ASSET, job.asset)
	plan = frappe.get_doc("Maintenance Plan", job.maintenance_plan) if job.maintenance_plan else None
	origin = (job.origin_doctype, job.origin_name) if job.origin_name else None
	return new_job(a, job.job_kind, job.title, plan=plan, origin=origin, team=team or job.team, user=user, department=job.department,
	               priority=job.priority, instructions=job.instructions, safety=job.safety_advice, due_by=job.due_by,
	               note=_("Sent out again after {0} was returned.").format(job.name))


@frappe.whitelist(methods=["POST"])
def corrective_job(asset: str, what: str | None = None, source_doctype: str | None = None, source_name: str | None = None,
                   team: str | None = None, user: str | None = None, priority: str | None = None):
	"""A corrective job on an asset, by itself or from a complaint or an outage (AST-08)."""
	a = frappe.get_doc(ASSET, asset)
	licensing.require_module(licensing.COMPLAINTS, a.society)
	rights.require("complaints.desk")
	a.check_permission("read")
	if a.status == "Retired":
		frappe.throw(_("{0} is retired.").format(a.asset_name))
	src, department, due_by = None, None, None
	if source_name:
		if source_doctype not in ORIGINS or not frappe.db.exists(source_doctype, source_name):
			frappe.throw(_("A corrective job comes from a complaint or an outage."))
		src = frappe.get_doc(source_doctype, source_name)
		src.check_permission("read")
		if src.society != a.society:
			frappe.throw(_("{0} isn't an asset of this society.").format(a.asset_name))
		department = src.department
		if source_doctype == "Complaint":
			what = cstr(what).strip() or "\n".join(x for x in (src.complaint_title, src.description) if x)
			priority, due_by = priority or src.priority, src.due_by
		else:
			what = cstr(what).strip() or " ".join(x for x in (src.outage_title, src.cause) if x)
	what = cstr(what).strip()
	if not what:
		frappe.throw(_("Say what is wrong."))
	if priority and priority not in complaints.PRIORITIES:
		frappe.throw(_("Unknown priority {0}.").format(priority))
	if team:
		t = frappe.db.get_value("Complaint Team", team, ["society", "department"], as_dict=True)
		if not t or t.society != a.society:
			frappe.throw(_("{0} isn't a team of this society.").format(team))
		department = department or t.department
	origin_text = _(", from {0} {1}").format(_(source_doctype).lower(), source_name) if src else ""
	name = new_job(a, CORRECTIVE, _("Repair: {0}").format(a.asset_name), origin=(source_doctype, source_name) if src else None, team=team,
	               user=user, department=department, priority=priority or "High", instructions=what, due_by=due_by,
	               note=_("Corrective job on {0}{1}.").format(a.asset_name, origin_text))
	if src and source_doctype == "Complaint":
		src.log("Corrective job", _("Job {0} on asset {1}.").format(name, a.asset_name), internal=1)
		src.flags.via_action = True
		src.save(ignore_permissions=True)
	return {"name": name}


# ---------------------------------------------------------------- the result (AST-04, 05)
def set_answer(c, r):
	answer, value = cstr(r.get("answer")).strip(), r.get("value")
	missing = _("Task {0} ({1}): ").format(c.idx, c.task)
	c.note = cstr(r.get("note")).strip()[:140] or None
	if c.answer_kind == "Number":
		value = answer if value in (None, "") else value
		if value in (None, ""):
			if cint(c.required):
				frappe.throw(missing + _("enter the reading."))
			return
		try:
			v = float(value)
		except (TypeError, ValueError):
			frappe.throw(missing + _("the reading must be a number."))
		c.value, c.answer = v, " ".join(x for x in (f"{v:g}", c.unit) if x)
		c.out_of_range = int(bool((flt(c.min_value) and v < flt(c.min_value)) or (flt(c.max_value) and v > flt(c.max_value))))
	elif c.answer_kind == "Yes or No":
		if answer.lower() in YES + NO:
			c.answer = "Yes" if answer.lower() in YES else "No"
		elif cint(c.required):
			frappe.throw(missing + _("answer Yes or No."))
	elif c.answer_kind == "Text":
		if not answer and cint(c.required):
			frappe.throw(missing + _("write the answer."))
		c.answer = answer[:140] or None
	else:
		if answer.lower() in YES:
			c.answer = "Done"
		elif cint(c.required):
			frappe.throw(missing + _("it isn't marked done."))


def finish(job, user, extra, what):
	"""The result of a job on an asset, as part of its Done: answers, parts, minutes, the hour meter, and the asset's history row."""
	extra = extra or {}
	answers = {cint(r.get("idx")): r for r in (extra.get("checks") or []) if isinstance(r, dict)}
	for c in job.checks:
		set_answer(c, answers.get(c.idx) or {})
	cost = 0.0
	for r in (extra.get("parts") or []):
		if not isinstance(r, dict) or not r.get("part"):
			continue
		fields = ["name", "part_name", "unit"]
		p = (frappe.db.get_value("Store Part", {"name": r.get("part"), "society": job.society}, fields, as_dict=True)
		     or frappe.db.get_value("Store Part", {"part_code": cstr(r.get("part")).strip().upper(), "society": job.society}, fields, as_dict=True))
		if not p:
			frappe.throw(_("No part {0} in this society's store.").format(r.get("part")))
		if flt(r.get("qty")) <= 0:
			frappe.throw(_("{0}: the quantity must be more than 0.").format(p.part_name))
		mv = frappe.get_doc({"doctype": "Store Part Movement", "part": p.name, "movement_type": "Issued", "qty": flt(r.get("qty")),
		                     "asset": job.asset, "field_job": job.name, "note": cstr(job.title)[:140]})
		mv.flags.from_job = True
		mv.insert(ignore_permissions=True)
		job.append("parts", {"part": p.name, "part_name": p.part_name, "qty": mv.qty, "unit": p.unit, "unit_cost": mv.unit_cost,
		                     "amount": mv.amount, "movement": mv.name})
		cost += flt(mv.amount)
	job.parts_cost = flt(cost, 2)
	minutes = extra.get("minutes")
	if minutes not in (None, ""):
		if not 0 <= cint(minutes) <= 10080:
			frappe.throw(_("Minutes spent must be between 0 and 10,080 (a week)."))
		job.minutes_spent = cint(minutes)
	a = frappe.get_doc(ASSET, job.asset)
	hours = extra.get("running_hours")
	if hours not in (None, ""):
		if flt(hours) < 0:
			frappe.throw(_("Running hours can't be negative."))
		job.running_hours = a.running_hours = flt(hours)
	else:
		job.running_hours = flt(a.running_hours) or None  # what a plan by running hours counts from
	done = getdate(now_datetime())
	next_due = None
	if job.maintenance_plan:
		plan = frappe.db.get_value("Maintenance Plan", job.maintenance_plan, ["interval_kind", "every", "enabled"], as_dict=True)
		if plan and cint(plan.enabled) and plan.interval_kind != "Running hours":
			next_due = getdate((add_months if plan.interval_kind == "Months" else add_days)(done, cint(plan.every)))
	a.append("maintenance", {"maintenance_date": done, "kind": "Preventive" if job.job_kind == MAINTENANCE else "Repair",
	                         "done_by": cstr(frappe.db.get_value("User", user, "full_name") or user)[:140], "cost": job.parts_cost,
	                         "notes": " ".join(cstr(f"{job.name}: {what}").split())[:140], "next_due": next_due})
	a.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def record_result(name: str, checks=None, parts=None, minutes=None, running_hours=None, note: str | None = None):
	"""The office records the result of a job on an asset (work done without the phone): the job is Done."""
	job = fieldjobs._office_job(name)
	if job.source_doctype != ASSET:
		frappe.throw(_("A complaint's or a request's job is finished through its complaint or request."))
	if job.status not in fieldjobs.ACTIVE:
		frappe.throw(_("A {0} job has no result to record.").format(_(job.status).lower()))
	extra = {"checks": frappe.parse_json(checks) if checks else [], "parts": frappe.parse_json(parts) if parts else [],
	         "minutes": minutes, "running_hours": running_hours}
	user = frappe.session.user
	fieldjobs.finish(job, user, note, None, None, None, None, None, {"by": user}, extra=extra, office=True)
	return {"name": job.name, "status": job.status}


def refresh_asset(asset):
	cost = frappe.db.sql("select sum(amount) from `tabStore Part Movement` where asset = %s and movement_type = 'Issued'", asset)[0][0]
	down = frappe.db.sql("""select sum(timestampdiff(second, creation, done_on)) from `tabField Job`
	                        where asset = %s and job_kind = %s and status = %s""", (asset, CORRECTIVE, fieldjobs.DONE))[0][0]
	frappe.db.set_value(ASSET, asset, {"maintenance_cost": flt(cost, 2), "downtime_hours": flt(flt(down) / 3600, 1)}, update_modified=False)


# ---------------------------------------------------------------- what the phone gets
def payload(job) -> dict:
	a = frappe.db.get_value(ASSET, job.asset, ["name", "asset_name", "asset_type", "make", "model", "serial_no", "criticality",
	                                           "running_hours"], as_dict=True) or frappe._dict()
	return {"asset": {"id": a.name, "name": a.asset_name, "kind": a.asset_type, "make": a.make, "model": a.model, "serial_no": a.serial_no,
	                  "criticality": a.criticality or None, "running_hours": flt(a.running_hours) or None},
	        "checklist": [{"idx": c.idx, "task": c.task, "answer_kind": c.answer_kind, "unit": c.unit, "required": bool(cint(c.required)),
	                       "min_value": flt(c.min_value) or None, "max_value": flt(c.max_value) or None} for c in job.checks]}


def catalogue(societies) -> list[dict]:
	"""The store's parts, for the phone's "parts used" list."""
	if not societies:
		return []
	return [{"id": p.name, "code": p.part_code, "name": p.part_name, "unit": p.unit, "society": p.society}
	        for p in frappe.get_all("Store Part", filters={"society": ["in", list(societies)], "enabled": 1},
	                                fields=["name", "part_code", "part_name", "unit", "society"], order_by="part_name", limit=1000)]


# ---------------------------------------------------------------- history (AST-06) and the dashboard (AST-07)
@frappe.whitelist()
def history(asset: str) -> dict:
	a = frappe.get_doc(ASSET, asset)
	a.check_permission("read")
	jobs = frappe.get_all("Field Job", filters={"asset": a.name}, order_by="creation desc", limit=200,
	                      fields=["name", "job_kind", "title", "status", "creation", "done_on", "due_by", "parts_cost", "minutes_spent",
	                              "origin_doctype", "origin_name", "maintenance_plan"])
	from_jobs = {k: sorted({j.origin_name for j in jobs if j.origin_doctype == k and j.origin_name}) for k in ORIGINS}
	complaints_ = frappe.get_all("Complaint", filters={"name": ["in", from_jobs["Complaint"] or ["-"]]}, order_by="creation desc",
	                             fields=["name", "complaint_title", "status", "creation"])
	out = {"name": ["in", from_jobs["Outage"] or ["-"]]}
	if a.reference_name and a.reference_doctype in ("Feeder", "Transformer"):
		out[a.reference_doctype.lower()] = a.reference_name
	outages = frappe.get_all("Outage", or_filters=out, filters={"society": a.society}, order_by="starts_on desc", limit=100,
	                         fields=["name", "outage_title", "status", "starts_on", "restored_on"])
	parts = frappe.get_all("Store Part Movement", filters={"asset": a.name, "movement_type": "Issued"}, order_by="creation desc", limit=200,
	                       fields=["name", "part", "qty", "amount", "posting_date", "field_job"])
	names = {p.name: p.part_name for p in frappe.get_all("Store Part", filters={"name": ["in", [x.part for x in parts] or ["-"]]},
	                                                     fields=["name", "part_name"])}
	plans = []
	for name in frappe.get_all("Maintenance Plan", filters={"society": a.society, "enabled": 1},
	                           or_filters={"asset": a.name, "asset_type": a.asset_type}, pluck="name"):
		plan = frappe.get_doc("Maintenance Plan", name)
		d = due_of(plan, a)
		plans.append({"name": plan.name, "plan": plan.plan_name, "every": f"{plan.every} {_(plan.interval_kind).lower()}",
		              "due": str(d.date) if d.date else None, "due_hours": d.hours, "last": str(getdate(d.last.done_on)) if d.last else None})
	return {
		"jobs": [{**j, "creation": str(j.creation), "done_on": str(j.done_on or "") or None, "due_by": str(j.due_by or "") or None} for j in jobs],
		"complaints": [{**c, "creation": str(c.creation)} for c in complaints_],
		"outages": [{**o, "starts_on": str(o.starts_on or "") or None, "restored_on": str(o.restored_on or "") or None} for o in outages],
		"parts": [{**p, "part_name": names.get(p.part), "posting_date": str(p.posting_date or "")} for p in parts],
		"plans": plans,
		"parts_of": frappe.get_all(ASSET, filters={"parent_asset": a.name}, fields=["name", "asset_name", "asset_type", "status"]),
		"faults": len([j for j in jobs if j.job_kind == CORRECTIVE]),
		"maintenance_cost": flt(a.maintenance_cost), "downtime_hours": flt(a.downtime_hours),
	}


def dashboard(society, now=None) -> frappe._dict:
	now = get_datetime(now or now_datetime())
	active = frappe.get_all("Field Job", filters={"society": society, "job_kind": MAINTENANCE, "status": ["in", fieldjobs.ACTIVE]},
	                        fields=["name", "due_by"])
	overdue = [j.name for j in active if j.due_by and get_datetime(j.due_by) < now]
	soon = [j.name for j in active if j.due_by and now <= get_datetime(j.due_by) <= get_datetime(add_days(now, SOON_DAYS))]
	counts = frappe.db.sql("""select asset, count(*) from `tabField Job` where society = %s and job_kind = %s and asset is not null
	                          and status != %s and creation >= %s group by asset having count(*) >= %s order by count(*) desc""",
	                       (society, CORRECTIVE, fieldjobs.CANCELLED, add_days(now, -REPEAT_DAYS), REPEAT_FAULTS))
	repeats = []
	for asset, n in counts:
		a = frappe.db.get_value(ASSET, asset, ["asset_name", "asset_type", "criticality", "maintenance_cost"], as_dict=True)
		repeats.append(frappe._dict(name=asset, asset_name=a.asset_name, asset_type=a.asset_type, criticality=a.criticality, faults=cint(n),
		                            maintenance_cost=flt(a.maintenance_cost)))
	return frappe._dict(overdue=overdue, soon=soon, repeats=repeats)
