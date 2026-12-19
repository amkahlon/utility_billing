# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Complaint management for a housing society (increment 87; specification "Customer Services and Complaint Management", CMP and OFF).

One place for every problem a resident reports, about a utility or any other service of the society (user, 2026-12-02: "CS/CCMS will
work as a single point of services/complaint handling"). A society sets up its **departments** (each utility, and security,
sanitation, parks and so on), and for each its **complaint types** (priority and time limit) and **teams** (members and the blocks
they cover). A **Complaint** is registered by the complaint desk for a caller or visitor (the residents' app comes with increment
91), gets the next number of the society's one series, and moves only through the steps here:

    Registered -> Assigned -> In Progress -> Resolved -> Closed
    with On Hold, Reopened ("Not fixed"), Rejected and Duplicate beside them.

Every step is kept as a Complaint Event with who did it and when; an event marked internal never reaches the resident
(`public_timeline`). Nothing is deleted: a complaint that isn't valid is Rejected or marked Duplicate, with the reason.

The clock (increment 88): a complaint is expected by its type's time limit. A supervisor can put it **on hold** with a reason and a
review date; the time on hold doesn't count (the expected time moves on by it). Past its time limit a complaint is **escalated**: to
the department's supervisor at the limit, to its manager and then to the General Manager at the society's percentages of it. An
**emergency** alerts the department's duty officer and supervisor at once, also by SMS, and the resident is given the type's safety
advice first. Staff are told in the app of what concerns them (`alert`). Jobs on field staff's phones are increment 89.
The module is part of the licence (licensing.COMPLAINTS): without it the screens and these functions refuse."""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, cstr, get_datetime, now_datetime

from utility_billing.utility_billing import licensing, rights
from utility_billing.utility_billing import plain

REGISTERED, ASSIGNED, IN_PROGRESS, ON_HOLD, RESOLVED = "Registered", "Assigned", "In Progress", "On Hold", "Resolved"
CLOSED, REOPENED, REJECTED, DUPLICATE = "Closed", "Reopened", "Rejected", "Duplicate"
STATUSES = (REGISTERED, ASSIGNED, IN_PROGRESS, ON_HOLD, RESOLVED, CLOSED, REOPENED, REJECTED, DUPLICATE)
# a second complaint of the same type from the same house shows one of these instead of being registered (CMP-04); a Resolved one
# too, so the resident answers it ("Not fixed" reopens it) instead of starting again
STILL_OPEN = (REGISTERED, ASSIGNED, IN_PROGRESS, ON_HOLD, RESOLVED, REOPENED)
WORKABLE = (REGISTERED, ASSIGNED, IN_PROGRESS, ON_HOLD, REOPENED)  # not yet fixed
PRIORITIES = ("Emergency", "High", "Medium", "Low", "Normal")
SOURCES = ("Office", "Phone", "Walk-in", "App")
AUTO_CLOSE_DAYS = 3  # a society's own setting replaces it (Society > Complaints)
HOLDABLE = (REGISTERED, ASSIGNED, IN_PROGRESS, REOPENED)
MANAGER_PERCENT, GM_PERCENT = 150, 200  # of the time limit; the society's own settings replace them
# the queue's order: overdue first, then by priority; what is finished goes last (CMP-06)
RANK = {"Emergency": 1, "High": 2, "Medium": 3, "Normal": 4, "Low": 5}
OVERDUE_RANK, DONE_RANK = 0, 9
# Starting values a society reviews and changes (Complaint Type > Safety Advice): what the resident is told before anything else.
SAFETY = {
	"Sparking, live wire or fire": "Stay well away and keep others away. Do not touch wires, poles, meters or anything wet near them. "
	                               "If there is a fire, leave the house and call Rescue 1122.",
	"Smell of gas": "Leave the house and move to open air now. Do not use switches, flames or a phone indoors. "
	                "Call the gas company's emergency number 1199 from outside.",
	"Suspicious person or activity": "Do not confront anyone. If someone is in danger, call the police on 15.",
	"Theft": "Do not confront anyone. If someone is in danger, call the police on 15.",
	"Fallen or dangerous tree": "Keep away from the tree and from any wires it has touched.",
}
# what field staff choose from when they finish a job (Complaint Department > Common Fixes); a society changes them
COMMON_FIXES = {
	"Electricity": "Fuse replaced\nConnection tightened\nCable or wire repaired\nBreaker reset\nMeter replaced\nNo fault found",
	"Water": "Leak repaired\nValve opened\nPipe replaced\nSupply restored\nNo fault found",
	"Sewerage": "Line cleared\nManhole cleaned\nPipe repaired",
	"Gas": "Leak sealed\nRegulator replaced\nSupply restored\nNo fault found",
	"Sanitation": "Garbage collected\nArea cleaned",
	"Streets and Lighting": "Bulb replaced\nLight repaired\nRoad repaired",
	"Parks and Horticulture": "Tree removed or trimmed\nPark cleaned",
	"Security": "Guard sent\nPatrol increased\nGate repaired",
	"Maintenance": "Repaired",
}
METER_TYPES = ("Meter burnt, stopped or display off",)
# user, 2026-12-04: "Report a problem should have last option as 'Other' if there is no listed category relates to a problem"
OTHER = "Other"
CONFIRMED_BY_RESIDENT = "Confirmed by the resident"  # a complaint's closed_reason when the resident confirmed the fix
OTHER_TYPE = (OTHER, "Normal", 72, 1, 0)
# supply faults: linked to a recorded outage and resolved with it
OUTAGE_TYPES = ("No supply at the house", "No supply in the street or block", "No water, or dirty water", "Low pressure or no gas")

# The starting list a society gets with "Create the Starting List" (specification 4.1); every row can be changed or switched off.
# department: (the utility it belongs to or None, [(complaint, priority, hours, about a common area, a billing matter)])
STARTING_LIST = {
	"Electricity": ("Electricity", [("Sparking, live wire or fire", "Emergency", 1, 0, 0), ("No supply at the house", "High", 4, 0, 0),
	                                ("No supply in the street or block", "High", 4, 0, 0), ("Low or high voltage", "Medium", 24, 0, 0),
	                                ("Meter burnt, stopped or display off", "Medium", 48, 0, 0)]),
	"Water": ("Water", [("No water, or dirty water", "High", 12, 0, 0), ("Leakage or low pressure", "Medium", 24, 0, 0)]),
	"Sewerage": (None, [("Blockage or overflow", "High", 12, 0, 0)]),
	"Gas": ("Gas", [("Smell of gas", "Emergency", 1, 0, 0), ("Low pressure or no gas", "Medium", 24, 0, 0)]),
	"Billing": (None, [("Wrong bill or reading", "Normal", 72, 0, 1), ("Payment not shown", "Normal", 72, 0, 1)]),
	"Security": (None, [("Suspicious person or activity", "High", 1, 1, 0), ("Theft", "High", 1, 0, 0), ("Gate or guard problem", "High", 1, 1, 0)]),
	"Sanitation": (None, [("Garbage not collected", "Medium", 24, 0, 0), ("Dirty street or open plot", "Medium", 24, 1, 0)]),
	"Streets and Lighting": (None, [("Street light out", "Low", 72, 1, 0), ("Pothole, broken road or footpath", "Low", 72, 1, 0)]),
	"Parks and Horticulture": (None, [("Park upkeep", "Low", 72, 1, 0), ("Fallen or dangerous tree", "High", 4, 1, 0),
	                                  ("Overgrown plot", "Low", 72, 1, 0)]),
	"Maintenance": (None, [("Common building, boundary wall, drain or water tank repair", "Medium", 72, 1, 0)]),
	"Community Facilities": (None, [("Mosque, community centre, club or gym", "Low", 72, 1, 0)]),
	"Administration": (None, [("Noise", "Normal", 72, 0, 0), ("Encroachment or illegal construction", "Normal", 72, 1, 0),
	                          ("Stray animals", "Normal", 72, 1, 0), ("Other", "Normal", 72, 0, 0)]),
}


class DuplicateComplaint(frappe.ValidationError):
	"""The same complaint is already open for this house (CMP-04). `existing` names it."""


def require_module(society=None):
	licensing.require_module(licensing.COMPLAINTS, society)


# ---------------------------------------------------------------- who sees what
def sees_all(user=None) -> bool:
	"""The complaint desk and the managers see every department's complaints; others only their own departments' and teams'."""
	return rights.can("complaints.all", user)


def my_departments(user=None) -> list[str]:
	user = user or frappe.session.user
	return frappe.get_all("Complaint Department", filters={"supervisor": user}, pluck="name") + frappe.get_all(
		"Complaint Department", filters={"manager": user}, pluck="name")


def my_teams(user=None) -> list[str]:
	return frappe.get_all("Complaint Team Member", filters={"user": user or frappe.session.user, "parenttype": "Complaint Team"},
	                      pluck="parent")


def query(user=None) -> str:
	"""List condition (hooks): a supervisor sees their departments, a field staff member their teams' and their own complaints."""
	user = user or frappe.session.user
	if user == "Administrator" or sees_all(user):
		return ""
	parts = ["`tabComplaint`.assigned_to = {0}".format(frappe.db.escape(user))]
	deps, teams = my_departments(user), my_teams(user)
	if deps:
		parts.append("`tabComplaint`.department in ({0})".format(", ".join(frappe.db.escape(d) for d in deps)))
	if teams:
		parts.append("`tabComplaint`.team in ({0})".format(", ".join(frappe.db.escape(t) for t in teams)))
	return "(" + " or ".join(parts) + ")"


def permitted(doc, ptype=None, user=None) -> bool:
	"""Record check (hooks; it can only refuse): the same rule as the list, also when a complaint's number is typed."""
	user = user or frappe.session.user
	if user == "Administrator" or sees_all(user) or doc.is_new():
		return True
	return bool(doc.assigned_to == user or doc.department in my_departments(user) or (doc.team and doc.team in my_teams(user)))


# ---------------------------------------------------------------- registering
def auto_close_days(society) -> int:
	return cint(frappe.get_cached_value("Society", society, "complaint_auto_close_days")) or AUTO_CLOSE_DAYS


def find_open(society, complaint_type, property=None, exclude=None) -> str | None:
	"""The complaint of this type that is still open for the house, or None (CMP-04). Without a house (a common area) nothing is a
	duplicate: two people may well report two street lights."""
	if not property:
		return None
	filters = {"society": society, "complaint_type": complaint_type, "property": property, "status": ["in", STILL_OPEN]}
	if exclude:
		filters["name"] = ["!=", exclude]
	return frappe.db.get_value("Complaint", filters, "name", order_by="creation desc")


BLOCK_TEAM, WHOLE_TEAM, CHOSEN_TEAM = SEND_TO = ("Team for the house's block", "Society-wide team", "A chosen team")


def whole_team(department) -> str | None:
	"""The department's team that lists no block: it covers the whole society."""
	for t in frappe.get_all("Complaint Team", filters={"department": department, "enabled": 1}, pluck="name", order_by="creation"):
		if not frappe.db.exists("Complaint Team Block", {"parent": t, "parenttype": "Complaint Team"}):
			return t
	return None


def route(department, block=None, send_to=None, default_team=None, default_person=None) -> tuple[str | None, str | None]:
	"""Who gets a complaint or a visit (CMP-05; user, 2026-12-03): the type's choice of team (the block's, the society-wide one or a
	chosen one), else the block's team, else the society-wide team; and the type's default person when they are in that team. No
	team at all: (None, None), and the complaint desk is told."""
	team = None
	if send_to == CHOSEN_TEAM and default_team and cint(frappe.db.get_value("Complaint Team", default_team, "enabled")):
		team = default_team
	elif send_to == WHOLE_TEAM and department:
		team = whole_team(department)
	if not team and department:
		team = team_for(department, block)
	person = None
	if team and default_person and default_person in team_members(team) and cint(frappe.db.get_value("User", default_person, "enabled")):
		person = default_person
	return team, person


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def team_people(doctype, txt, searchfield, start, page_len, filters):
	"""The people a Default Person can be: members of the chosen team, else of the department's or society's teams."""
	f = filters or {}
	teams = [f["team"]] if f.get("team") else frappe.get_all(
		"Complaint Team", filters={"department": f["department"]} if f.get("department") else {"society": f.get("society") or "-"}, pluck="name")
	users = frappe.get_all("Complaint Team Member", filters={"parent": ["in", teams or ["-"]], "parenttype": "Complaint Team"}, pluck="user", distinct=True)
	txt = (txt or "").lower()
	rows = [(u, frappe.db.get_value("User", u, "full_name") or u) for u in users]
	rows = [r for r in rows if txt in r[0].lower() or txt in r[1].lower()]
	return rows[cint(start): cint(start) + cint(page_len or 20)]


def desk_users(society) -> list[str]:
	"""The complaint desk of a society: its Complaint Officers (a user limited to other societies isn't one of them)."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	return access.staff_with_role("Complaint Officer", society) or access.staff_with_role("Society Admin", society)  # v1.9.1: never nobody


def tell_desk_new(c):
	"""A complaint from the residents' app that went straight to a team: the desk is told it exists (v1.9.1, staging test)."""
	return alert(c, desk_users(c.society), _("New complaint {0} from the app: {1}, {2} ({3})").format(c.name, c.type_name, where_text(c), _(c.priority)))


def tell_desk_unassigned(c):
	return alert(c, desk_users(c.society), _("Complaint {0} has no team: {1}, {2}. Assign it.").format(c.name, c.type_name, where_text(c)))


def team_for(department, block=None) -> str | None:
	"""The department's team that covers a block: one that lists the block, else one that lists none (the whole society) (CMP-05)."""
	teams = frappe.get_all("Complaint Team", filters={"department": department, "enabled": 1}, pluck="name", order_by="creation")
	whole = None
	for t in teams:
		blocks = {cstr(b).strip().lower() for b in frappe.get_all("Complaint Team Block", filters={"parent": t}, pluck="block")}
		if block and cstr(block).strip().lower() in blocks:
			return t
		if not blocks and whole is None:
			whole = t
	return whole


def property_of(connection) -> str | None:
	return frappe.db.get_value("Connection", connection, "property") if connection else None


def connection_of(property) -> str | None:
	"""An account of the house, to reach its resident by the society's messages: an active one first."""
	if not property:
		return None
	return (frappe.db.get_value("Connection", {"property": property, "status": "Active"}, "name", order_by="creation")
	        or frappe.db.get_value("Connection", {"property": property}, "name", order_by="creation"))


def tell_resident(c, text):
	"""A line to the resident about their complaint, by the society's messages (SMS and the like), when the house has an account."""
	from utility_billing.utility_billing import notify  # noqa: PLC0415

	connection = c.connection or connection_of(c.property)
	if c.flags.get("no_message"):
		return []
	if c.get("resident") and not connection:  # from the app, about a common area (increment 91)
		from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

		return [resident_notices.notice(c.resident, "complaint.updated", None, text, ("Complaint", c.name), society=c.society)]
	if not connection:
		return []
	try:
		names = notify.notify("complaint.updated", connection, {"message": text, "complaint": c.name}, reference=("Complaint", c.name))
		notify.queue_send(names)
		return names
	except Exception:  # noqa: BLE001  a message that can't be queued must not stop the complaint
		frappe.log_error(title="Complaint message", message=frappe.get_traceback())
		return []


def expected_text(c) -> str:
	return _("Expected by {0}.").format(plain.when(c.due_by)) if c.due_by else ""


# ---------------------------------------------------------------- telling staff
def alert(c, users, subject, sms=False):
	"""Tell staff about a complaint in the app (the bell), once per person and wording; for an emergency also by SMS to the mobile
	number on their user record, through the society's message queue and at once (specification 6.3, staff notifications)."""
	from utility_billing.utility_billing import access, notify, staff_push  # noqa: PLC0415

	users = [u for u in dict.fromkeys(users) if u and u not in ("Administrator", "Guest") and cint(frappe.db.get_value("User", u, "enabled"))]
	if not users:
		return []
	access._notify(users, c, subject[:140])
	staff_push.queue(users, c, subject)  # Smart Field phones (JOB-09)
	if sms:
		queued = []
		for u in users:
			mobile, name = frappe.db.get_value("User", u, ["mobile_no", "full_name"])
			if mobile:
				queued.append(notify._new_log(c.society, "complaint.updated", "SMS", frappe._dict(consumer_name=name, mobile_no=mobile), None,
				                              None, subject, True, reference=("Complaint", c.name)).name)
		notify.queue_send(queued)
	return users


def team_members(team) -> list[str]:
	return frappe.get_all("Complaint Team Member", filters={"parent": team, "parenttype": "Complaint Team"}, pluck="user") if team else []


def department_heads(c) -> frappe._dict:
	return frappe.db.get_value("Complaint Department", c.department, ["supervisor", "manager", "duty_officer"], as_dict=True) or frappe._dict()


def where_text(c) -> str:
	return (_("house {0}").format(c.house_no) if c.house_no else cstr(c.location_note)) or ""


def emergency_alert(c):
	"""An emergency goes to the duty officer and the supervisor the moment it is registered, also by SMS (CMP-09)."""
	heads = department_heads(c)
	subject = _("EMERGENCY {0}: {1}, {2}. Caller {3}").format(c.name, c.type_name, where_text(c), c.reporter_mobile or c.reporter_name or "-")
	return alert(c, [heads.duty_officer, heads.supervisor, *team_members(c.team)], subject, sms=True)


# ---------------------------------------------------------------- the clock (CMP-07)
def minutes_between(a, b) -> int:
	return max(int((get_datetime(b) - get_datetime(a)).total_seconds() // 60), 0)


def clock(c, now=None) -> dict:
	"""{used, left, on_hold, overdue} in minutes: time used since registering without the time on hold, and time left to the expected
	time (None without a limit). While on hold both stand still."""
	now = get_datetime(now) if now else now_datetime()
	end = get_datetime(c.resolved_on or c.closed_on or now) if c.status not in WORKABLE else now
	held = cint(c.held_minutes)
	if c.status == ON_HOLD and c.held_on:
		held += minutes_between(c.held_on, now)
	used = max(minutes_between(c.registered_on, end) - held, 0)
	left = None
	if c.due_by and c.status in WORKABLE:
		at = get_datetime(c.held_on) if c.status == ON_HOLD and c.held_on else now
		left = int((get_datetime(c.due_by) - at).total_seconds() // 60)
	return {"used": used, "left": left, "on_hold": c.status == ON_HOLD, "overdue": bool(left is not None and left < 0 and c.status != ON_HOLD)}


def end_hold(c, now=None):
	"""The hold is over: its time is taken out of the clock by moving the expected time on by it."""
	now = get_datetime(now) if now else now_datetime()
	waited = minutes_between(c.held_on, now) if c.held_on else 0
	c.held_minutes = cint(c.held_minutes) + waited
	if c.due_by and waited:
		c.due_by = add_to_date(get_datetime(c.due_by), minutes=waited)
	c.held_on = c.hold_review_on = c.status_before_hold = None
	c.hold_review_told = 0
	return waited


@frappe.whitelist(methods=["POST"])
def hold(name: str, reason: str | None = None, review_on: str | None = None):
	"""Put a complaint on hold: it waits for something outside the team's hands (a part, the resident, another body). A supervisor
	does it, with the reason and the day it will be looked at again; the resident is told both (CMP-07)."""
	c = _get(name)
	rights.require("complaints.supervise")
	if c.status not in HOLDABLE:
		frappe.throw(_("A {0} complaint can't be put on hold.").format(_(c.status).lower()))
	if not cstr(reason).strip():
		frappe.throw(_("Say what it waits for."))
	if not review_on or get_datetime(review_on) <= now_datetime():
		frappe.throw(_("Give a review date in the future: the day it will be looked at again."))
	old = c.status
	c.status_before_hold, c.status = c.status, ON_HOLD
	c.hold_reason, c.hold_review_on, c.held_on, c.hold_review_told = cstr(reason).strip(), get_datetime(review_on), now_datetime(), 0
	review = plain.when(c.hold_review_on)
	out = _save(c, "On hold", _("{0} Review on {1}.").format(c.hold_reason.rstrip(".") + ".", review), old=old)
	tell_resident(c, _("Complaint {0} is waiting: {1} We will look at it again by {2}.").format(c.name, c.hold_reason.rstrip(".") + ".", review))
	# v1.9.1: whoever has it (and their phone) is told; the job shows it is on hold
	alert(c, [c.assigned_to] if c.assigned_to else team_members(c.team),
	      _("Complaint {0} is on hold: {1} Review on {2}.").format(c.name, c.hold_reason.rstrip(".") + ".", review))
	return out


@frappe.whitelist(methods=["POST"])
def resume(name: str, note: str | None = None):
	"""Take a complaint off hold: its clock runs again from where it stopped."""
	c = _get(name)
	rights.require("complaints.supervise")
	if c.status != ON_HOLD:
		frappe.throw(_("Only a complaint on hold can be resumed."))
	back = c.status_before_hold or (ASSIGNED if c.team or c.assigned_to else REGISTERED)
	waited = end_hold(c)
	c.status = back
	out = _save(c, "Resumed", " ".join(x for x in (_("After {0} on hold.").format(duration(waited)), note) if x), old=ON_HOLD)
	tell_resident(c, _("Work on complaint {0} continues. {1}").format(c.name, expected_text(c)).strip())
	alert(c, [c.assigned_to, *team_members(c.team)], _("Complaint {0} is off hold: {1}, {2}").format(c.name, c.type_name, where_text(c)))
	return out


def duration(minutes) -> str:
	minutes = cint(minutes)
	if minutes < 60:
		return _("{0} min").format(minutes)
	if minutes < 48 * 60:
		return _("{0} h {1} min").format(minutes // 60, minutes % 60)
	return _("{0} days").format(round(minutes / 1440, 1))


# ---------------------------------------------------------------- escalation (CMP-08)
def escalation_percents(society) -> tuple[int, int]:
	m, g = frappe.get_cached_value("Society", society, ["complaint_escalate_manager_percent", "complaint_escalate_gm_percent"]) or (0, 0)
	m = cint(m) or MANAGER_PERCENT
	return max(m, 100), max(cint(g) or GM_PERCENT, m, 100)


def escalation_times(c) -> list:
	"""When the complaint reaches levels 1, 2 and 3: at its expected time, and at the society's percentages of the time limit after
	registering (the time on hold is already in the expected time)."""
	if not c.due_by or not cint(c.time_limit_hours):
		return []
	due, limit = get_datetime(c.due_by), cint(c.time_limit_hours) * 60
	manager, gm = escalation_percents(c.society)
	return [due, add_to_date(due, minutes=int(limit * (manager - 100) / 100)), add_to_date(due, minutes=int(limit * (gm - 100) / 100))]


def general_managers(society) -> list[str]:
	named = frappe.get_cached_value("Society", society, "complaint_final_escalation")
	if named:
		return [named]
	return frappe.get_all("Has Role", filters={"role": "General Manager", "parenttype": "User"}, pluck="parent")


def escalation_targets(c, level) -> list[str]:
	heads = department_heads(c)
	return [heads.supervisor] if level == 1 else [heads.manager] if level == 2 else general_managers(c.society)


LEVEL_NAMES = {1: "the supervisor", 2: "the manager", 3: "the General Manager"}


def check_time_limits(now=None, society=None) -> dict:
	"""Every few minutes: a complaint past its time limit goes up a level and that person is told; a hold whose review date has come
	is brought to the supervisor. Nothing moves the complaint itself: escalation tells people, it doesn't take the work away.
	The scheduler runs it for every society; `society` keeps it to one."""
	out = {"escalated": 0, "reviews": 0}
	if not licensing.module_on(licensing.COMPLAINTS):
		return out
	now = get_datetime(now) if now else now_datetime()
	only = {"society": society} if society else {}
	for name in frappe.get_all("Complaint", filters={"status": ["in", HOLDABLE], "due_by": ["<=", now], "escalation_level": ["<", 3], **only}, pluck="name"):
		c = frappe.get_doc("Complaint", name)
		if not licensing.module_on(licensing.COMPLAINTS, c.society):
			continue
		reached = sum(1 for t in escalation_times(c) if t <= now)
		if reached <= cint(c.escalation_level):
			continue
		late = duration(minutes_between(c.due_by, now))
		for level in range(cint(c.escalation_level) + 1, reached + 1):
			subject = _("Overdue by {0}: complaint {1}, {2}, {3} ({4})").format(late, c.name, c.type_name, where_text(c), _(c.priority))
			told = alert(c, escalation_targets(c, level), subject)
			from utility_billing.utility_billing import mgmt_alerts  # noqa: PLC0415

			mgmt_alerts.complaint_escalated(c, level, subject, told)  # v1.7: managers who asked to be told (FS-MGT-05)
			c.log("Escalated", _("To {0}: {1}.").format(_(LEVEL_NAMES[level]), ", ".join(told) if told else _("nobody is set for this department")),
			      internal=1, by="Administrator")
		c.escalation_level, c.escalated_on = reached, now
		c.flags.via_action = True
		c.save(ignore_permissions=True)
		alert(c, [c.assigned_to, *team_members(c.team)], _("Overdue by {0}: complaint {1}, {2}, {3}").format(late, c.name, c.type_name, where_text(c)))
		out["escalated"] += 1
	for name in frappe.get_all("Complaint", filters={"status": ON_HOLD, "hold_review_on": ["<=", now], "hold_review_told": 0, **only}, pluck="name"):
		c = frappe.get_doc("Complaint", name)
		heads = department_heads(c)
		alert(c, [heads.supervisor or heads.manager], _("Review the hold on complaint {0}: {1}").format(c.name, c.hold_reason or ""))
		frappe.db.set_value("Complaint", c.name, "hold_review_told", 1, update_modified=False)
		out["reviews"] += 1
	return out


# ---------------------------------------------------------------- the steps (each checks the right, changes the complaint, keeps an event)
def _get(name):
	c = frappe.get_doc("Complaint", name)
	require_module(c.society)
	c.check_permission("write")
	return c


def _save(c, action, note=None, internal=0, old=None, give_job=False):
	c.log(action, note, internal=internal, old=old)
	c.flags.via_action = True
	c.flags.give_job = give_job  # given to a team or person: it gets a field job (increment 89)
	c.save(ignore_permissions=True)
	return {"name": c.name, "status": c.status, "team": c.team, "assigned_to": c.assigned_to}


@frappe.whitelist(methods=["POST"])
def assign(name: str, team: str | None = None, user: str | None = None, note: str | None = None):
	"""Give the complaint to a team or a person (CMP-05). A supervisor may also take it from one and give it to another."""
	c = _get(name)
	rights.require("complaints.desk")
	if c.status not in WORKABLE:
		frappe.throw(_("A {0} complaint can't be assigned.").format(_(c.status).lower()))
	if not team and not user:
		frappe.throw(_("Choose a team or a person."))
	if team and frappe.db.get_value("Complaint Team", team, "department") != c.department:
		frappe.throw(_("{0} isn't a team of {1}.").format(team, c.department_name or c.department))
	if user and not cint(frappe.db.get_value("User", user, "enabled")):
		frappe.throw(_("{0} isn't an active user.").format(user))
	old = c.status
	was, before_user = c.assigned_to or c.team, c.assigned_to
	c.team, c.assigned_to = team or c.team, user or (None if team and team != c.team else c.assigned_to)
	if user and not team:
		c.team = next((t for t in my_teams(user) if frappe.db.get_value("Complaint Team", t, "department") == c.department), c.team)
	c.assigned_on = now_datetime()
	if c.status in (REGISTERED, REOPENED):
		c.status = ASSIGNED
	who = frappe.db.get_value("User", c.assigned_to, "full_name") if c.assigned_to else frappe.db.get_value("Complaint Team", c.team, "team_name")
	out = _save(c, "Reassigned" if was else "Assigned", " ".join(x for x in (_("To {0}.").format(who), note) if x), old=old, give_job=True)
	if old != c.status:
		tell_resident(c, _("Complaint {0} is assigned. {1}").format(c.name, expected_text(c)).strip())
	now_with = [c.assigned_to] if c.assigned_to else team_members(c.team)
	alert(c, now_with, _("Complaint {0} is yours: {1}, {2} ({3})").format(c.name, c.type_name, where_text(c), _(c.priority)),
	      sms=c.priority == "Emergency")
	if before_user and before_user not in now_with:
		alert(c, [before_user], _("Complaint {0} was given to someone else: {1}, {2}").format(c.name, c.type_name, where_text(c)))
	return out


@frappe.whitelist(methods=["POST"])
def start(name: str, note: str | None = None):
	"""Work has begun: the staff member has accepted and is on the way or at the house."""
	c = _get(name)
	rights.require("complaints.work")
	if c.status not in (REGISTERED, ASSIGNED, REOPENED):
		frappe.throw(_("A {0} complaint can't be started.").format(_(c.status).lower()))
	old = c.status
	c.status, c.started_on = IN_PROGRESS, now_datetime()
	c.assigned_to = c.assigned_to or frappe.session.user
	out = _save(c, "Started", note, old=old)
	tell_resident(c, _("Work on complaint {0} has started.").format(c.name))
	return out


@frappe.whitelist(methods=["POST"])
def resolve(name: str, note: str | None = None, photo: str | None = None):
	"""The fix is recorded: what was done, and a photo where there is one (CMP-11). The resident is then asked to confirm."""
	c = _get(name)
	rights.require("complaints.work")
	if c.status not in WORKABLE:
		frappe.throw(_("A {0} complaint can't be resolved.").format(_(c.status).lower()))
	if not cstr(note).strip():
		frappe.throw(_("Say what was done."))
	return mark_resolved(c, cstr(note).strip(), photo=photo)


def mark_resolved(c, note, photo=None, by=None):
	"""Record the fix on a complaint (the Resolve step, and an outage's restoration for its linked complaints)."""
	old = c.status
	if old == ON_HOLD:
		end_hold(c)
	c.status, c.resolved_on, c.resolution_note = RESOLVED, now_datetime(), note
	c.resolved_by = by or frappe.session.user
	if photo:
		c.resolution_photo = photo
	c.close_after = add_days(now_datetime(), auto_close_days(c.society))
	c.log("Resolved", note, old=old, by=by)
	c.flags.via_action = True
	c.save(ignore_permissions=True)
	tell_resident(c, _("Complaint {0} is resolved: {1} If it isn't fixed, tell the office within {2} days.").format(
		c.name, note.rstrip(".") + ".", auto_close_days(c.society)))
	return {"name": c.name, "status": c.status, "team": c.team, "assigned_to": c.assigned_to}


@frappe.whitelist(methods=["POST"])
def confirm(name: str, rating: int | str | None = None, note: str | None = None):
	"""The resident confirms the fix, with a rating of 1 to 5 where they give one; the complaint is closed (CMP-11)."""
	c = _get(name)
	rights.require("complaints.desk")
	if c.status != RESOLVED:
		frappe.throw(_("Only a resolved complaint can be confirmed."))
	rating = cint(rating)
	if rating and not 1 <= rating <= 5:
		frappe.throw(_("The rating is from 1 to 5."))
	c.status, c.closed_on, c.closed_reason = CLOSED, now_datetime(), CONFIRMED_BY_RESIDENT
	c.rating, c.rating_note = rating or None, cstr(note).strip() or None
	return _save(c, "Closed", _("Confirmed by the resident.") + (" " + _("Rating {0} of 5.").format(rating) if rating else ""), old=RESOLVED)


@frappe.whitelist(methods=["POST"])
def reopen(name: str, reason: str | None = None):
	"""The resident says it isn't fixed (CMP-11): the complaint is open again with its whole history, back with the same team."""
	c = _get(name)
	rights.require("complaints.desk")
	if c.status not in (RESOLVED, CLOSED):
		frappe.throw(_("Only a resolved or closed complaint can be reopened."))
	if not cstr(reason).strip():
		frappe.throw(_("Say what is still wrong."))
	old = c.status
	c.status, c.reopened_on, c.reopen_count = REOPENED, now_datetime(), cint(c.reopen_count) + 1
	c.resolved_on = c.closed_on = c.closed_reason = c.close_after = c.rating = c.rating_note = None
	resolver = c.resolved_by
	c.escalation_level, c.escalated_on = 0, None
	out = _save(c, "Reopened", cstr(reason).strip(), old=old, give_job=True)
	tell_resident(c, _("Complaint {0} is open again.").format(c.name))
	alert(c, [department_heads(c).supervisor, resolver, c.assigned_to], _("Not fixed: complaint {0} is open again, {1}, {2}. {3}").format(
		c.name, c.type_name, where_text(c), cstr(reason).strip()))
	return out


@frappe.whitelist(methods=["POST"])
def reject(name: str, reason: str | None = None):
	"""Not a valid complaint; the reason is kept and the resident told (CMP-15)."""
	c = _get(name)
	rights.require("complaints.desk")
	if c.status not in WORKABLE:
		frappe.throw(_("A {0} complaint can't be rejected.").format(_(c.status).lower()))
	if not cstr(reason).strip():
		frappe.throw(_("Give the reason."))
	old = c.status
	c.status, c.reject_reason, c.closed_on, c.closed_reason = REJECTED, cstr(reason).strip(), now_datetime(), "Rejected"
	out = _save(c, "Rejected", c.reject_reason, old=old)
	tell_resident(c, _("Complaint {0} was not accepted: {1}").format(c.name, c.reject_reason))
	return out


@frappe.whitelist(methods=["POST"])
def mark_duplicate(name: str, duplicate_of: str | None = None):
	"""The same problem is already registered under another number (CMP-15): this one is linked to it and closed."""
	c = _get(name)
	rights.require("complaints.desk")
	if c.status not in WORKABLE:
		frappe.throw(_("A {0} complaint can't be marked a duplicate.").format(_(c.status).lower()))
	if not duplicate_of or duplicate_of == c.name or frappe.db.get_value("Complaint", duplicate_of, "society") != c.society:
		frappe.throw(_("Choose the complaint this one repeats."))
	old = c.status
	c.status, c.duplicate_of, c.closed_on, c.closed_reason = DUPLICATE, duplicate_of, now_datetime(), "Duplicate"
	out = _save(c, "Marked duplicate", _("Of {0}.").format(duplicate_of), old=old)
	tell_resident(c, _("Complaint {0} is the same as {1}, which we are working on.").format(c.name, duplicate_of))
	return out


@frappe.whitelist(methods=["POST"])
def transfer(name: str, department: str | None = None, complaint_type: str | None = None, note: str | None = None):
	"""Filed under the wrong department: a supervisor moves it to the right one, with one of that department's types (CMP-05)."""
	c = _get(name)
	rights.require("complaints.supervise")
	if c.status not in WORKABLE:
		frappe.throw(_("A {0} complaint can't be moved.").format(_(c.status).lower()))
	t = frappe.db.get_value("Complaint Type", complaint_type, ["department", "society", "enabled"], as_dict=True) if complaint_type else None
	if not t or t.department != department or t.society != c.society:
		frappe.throw(_("Choose the department and one of its complaint types."))
	if department == c.department:
		frappe.throw(_("The complaint is already with {0}.").format(c.department_name or department))
	old, was = c.status, c.department_name or c.department
	c.department, c.complaint_type = department, complaint_type
	c.team = c.assigned_to = c.assigned_on = None
	c.status = REGISTERED
	c.outage = None
	c.set_from_type(keep_registered=True)
	c.auto_assign()
	out = _save(c, "Moved", " ".join(x for x in (_("From {0} to {1}.").format(was, c.department_name), note) if x), old=old, give_job=True)
	if not c.team and not c.assigned_to:
		tell_desk_unassigned(c)
	return out


@frappe.whitelist(methods=["POST"])
def add_note(name: str, note: str | None = None, internal: int | str = 1):
	"""A note on the complaint. Internal (the default) stays with the staff; otherwise the resident sees it (CMP-14)."""
	c = _get(name)
	if not (rights.can("complaints.desk") or rights.can("complaints.work")):
		raise frappe.PermissionError(_("You don't have the right to add notes to complaints."))
	if not cstr(note).strip():
		frappe.throw(_("Write the note."))
	return _save(c, "Note", cstr(note).strip(), internal=cint(internal))


# steps whose note is meant for the resident (a reason, what was done, a note written for them); the others' notes name staff or
# teams ("Assigned: To Line crew, Ali", "Taken: By Ali, from the team's list"), so the resident sees only the step (CMP-14)
PUBLIC_NOTES = {"Registered", "Resolved", "Note", "On hold", "Resumed", "Reopened", "Closed", "Rejected", "Marked duplicate"}


def public_timeline(name) -> list[dict]:
	"""What the resident may see of a complaint's history: every step, without the internal notes and without staff's names (CMP-14).
	The residents' app (increment 91) reads only this. Found in the app's emulator run (2026-12-03): steps like "Taken" showed the
	field staff member's name."""
	return [{"at": str(e.at), "action": e.action, "status": e.to_status, "note": e.note if e.action in PUBLIC_NOTES else None}
	        for e in frappe.get_doc("Complaint", name).events if not cint(e.internal)]


# ---------------------------------------------------------------- the nightly job
def daily(now=None, society=None):
	"""A resolved complaint the resident didn't answer closes by itself after the society's days (CMP-12). The scheduler runs it for
	every society; `society` keeps it to one."""
	now = get_datetime(now) if now else now_datetime()
	if not licensing.module_on(licensing.COMPLAINTS):
		return 0
	closed = 0
	for name in frappe.get_all("Complaint", filters={"status": RESOLVED, "close_after": ["<=", now], **({"society": society} if society else {})},
	                           pluck="name"):
		c = frappe.get_doc("Complaint", name)
		if not licensing.module_on(licensing.COMPLAINTS, c.society):
			continue
		c.status, c.closed_on, c.closed_reason = CLOSED, now, "No reply from the resident"
		c.log("Closed", _("Closed after {0} days without a reply.").format(auto_close_days(c.society)), old=RESOLVED, by="Administrator")
		c.flags.via_action = True
		c.save(ignore_permissions=True)
		closed += 1
	return closed


# ---------------------------------------------------------------- setting up
@frappe.whitelist(methods=["POST"])
def create_starting_list(society: str):
	"""The society's departments and complaint types to begin with (specification 4.1). Only what is missing is added, so it can be
	run again; Gas starts switched off unless the society has gas accounts."""
	rights.require("complaints.setup")
	require_module(society)
	frappe.has_permission("Society", "read", society, throw=True)
	made = {"departments": 0, "types": 0}
	for dep, (utility, types) in STARTING_LIST.items():
		if not any(t[0] == OTHER for t in types):  # "Other" in every department (user, 2026-12-04, through the resident app's session)
			types = [*types, OTHER_TYPE]
		utility = utility if utility and frappe.db.exists("Utility Type", utility) else None
		name = frappe.db.get_value("Complaint Department", {"society": society, "department_name": dep}, "name")
		if not name:
			enabled = 1 if dep != "Gas" else int(bool(utility and frappe.db.exists("Connection", {"society": society, "utility": utility})))
			name = frappe.get_doc({"doctype": "Complaint Department", "society": society, "department_name": dep, "utility": utility,
			                       "enabled": enabled, "common_fixes": COMMON_FIXES.get(dep)}).insert().name
			made["departments"] += 1
		elif COMMON_FIXES.get(dep) and not frappe.db.get_value("Complaint Department", name, "common_fixes"):
			frappe.db.set_value("Complaint Department", name, "common_fixes", COMMON_FIXES[dep])  # a list made before increment 89
		for type_name, priority, hours, common, billing in types:
			existing = frappe.db.get_value("Complaint Type", {"department": name, "type_name": type_name}, ["name", "safety_advice", "outage_related"],
			                               as_dict=True)
			if not existing:
				frappe.get_doc({"doctype": "Complaint Type", "society": society, "department": name, "type_name": type_name, "priority": priority,
				                "time_limit_hours": hours, "common_area": common, "billing_matter": billing, "enabled": 1,
				                "safety_advice": SAFETY.get(type_name), "outage_related": int(type_name in OUTAGE_TYPES),
				                "asks_meter_reading": int(type_name in METER_TYPES)}).insert()
				made["types"] += 1
			elif not existing.safety_advice and not cint(existing.outage_related) and (type_name in SAFETY or type_name in OUTAGE_TYPES):
				# a list made before increment 88: fill what that increment added, where the society hasn't set anything
				frappe.db.set_value("Complaint Type", existing.name, {"safety_advice": SAFETY.get(type_name), "outage_related": int(type_name in OUTAGE_TYPES)})
				frappe.clear_document_cache("Complaint Type", existing.name)
			if type_name in METER_TYPES and existing:
				frappe.db.set_value("Complaint Type", existing.name, "asks_meter_reading", 1)
	return made


@frappe.whitelist()
def house(connection: str | None = None, property: str | None = None, society: str | None = None, text: str | None = None):
	"""For the complaint desk (OFF-01): the house and resident of an account, or the houses matching what the caller says: a reference
	number, a mobile number, a house number or a name."""
	if not (rights.can("complaints.desk") or rights.can("complaints.work")):
		raise frappe.PermissionError(_("You don't have the right to register complaints."))
	if connection or property:
		connection = connection or connection_of(property)
		c = frappe.db.get_value("Connection", connection, ["name", "society", "property", "consumer", "consumer_name"], as_dict=True) if connection else None
		if c:
			frappe.has_permission("Connection", "read", c.name, throw=True)
		prop = property or (c and c.property)
		p = frappe.db.get_value("Property", prop, ["name", "society", "property_no", "block", "sector"], as_dict=True) if prop else None
		mobile = frappe.db.get_value("Consumer", c.consumer, "mobile_no") if c else None
		from utility_billing.utility_billing import outages  # noqa: PLC0415

		return {"connection": c and c.name, "property": p and p.name, "society": (p and p.society) or (c and c.society),
		        "house": p and p.property_no, "block": p and p.block, "consumer_name": c and c.consumer_name, "mobile": mobile,
		        "outage": outages.known(p.name) if p else None}
	text = cstr(text).strip()
	if len(text) < 3:
		return []
	like = f"%{text}%"
	conds, values = "", {"like": like}
	if society:
		conds, values["society"] = "and c.society = %(society)s", society
	rows = frappe.db.sql(f"""select c.name connection, c.society, c.property, p.property_no house, p.block, c.consumer_name, k.mobile_no mobile,
	                                c.utility
	                         from `tabConnection` c left join `tabProperty` p on p.name = c.property left join `tabConsumer` k on k.name = c.consumer
	                         where (c.name like %(like)s or p.property_no like %(like)s or k.mobile_no like %(like)s or c.consumer_name like %(like)s)
	                         {conds} order by p.property_no, c.name limit 20""", values, as_dict=True)
	return [r for r in rows if frappe.has_permission("Connection", "read", r.connection)]


def rank_of(c) -> int:
	"""Where the complaint stands in the queue: overdue first, then by priority; finished ones last."""
	if c.status not in WORKABLE:
		return DONE_RANK
	if cint(c.escalation_level) and c.status != ON_HOLD:
		return OVERDUE_RANK
	return RANK.get(c.priority, 4)


def add_to(start, hours):
	return add_to_date(start, hours=cint(hours)) if cint(hours) else None
