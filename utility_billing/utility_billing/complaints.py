# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Complaint management for a housing society (increment 87; specification "Customer Services and Complaint Management", CMP and OFF).

One place for every problem a resident reports, about a utility or any other service of the society (user, 2026-12-02: "CS/CCMS will
work as a single point of services/complaint handling"). A society sets up its **departments** (each utility, and security,
sanitation, parks and so on), and for each its **complaint types** (priority and time limit) and **teams** (members and the blocks
they cover). A **Complaint** is registered by the complaint desk for a caller or visitor (the residents' app comes with increment
91), gets the next number of the society's one series, and moves only through the steps here:

    Registered -> Assigned -> In Progress -> Resolved -> Closed
    with On Hold (increment 88), Reopened ("Not fixed"), Rejected and Duplicate beside them.

Every step is kept as a Complaint Event with who did it and when; an event marked internal never reaches the resident
(`public_timeline`). Nothing is deleted: a complaint that isn't valid is Rejected or marked Duplicate, with the reason.

Time limits beyond the due time (holds, escalation, emergency alerts) are increment 88; jobs on field staff's phones are 89.
The module is part of the licence (licensing.COMPLAINTS): without it the screens and these functions refuse."""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, cstr, get_datetime, now_datetime

from utility_billing.utility_billing import licensing, rights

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
	if not connection or c.flags.get("no_message"):
		return []
	try:
		names = notify.notify("complaint.updated", connection, {"message": text, "complaint": c.name}, reference=("Complaint", c.name))
		notify.queue_send(names)
		return names
	except Exception:  # noqa: BLE001  a message that can't be queued must not stop the complaint
		frappe.log_error(title="Complaint message", message=frappe.get_traceback())
		return []


def expected_text(c) -> str:
	return _("Expected by {0}.").format(frappe.utils.format_datetime(c.due_by, "dd-MM-yyyy HH:mm")) if c.due_by else ""


# ---------------------------------------------------------------- the steps (each checks the right, changes the complaint, keeps an event)
def _get(name):
	c = frappe.get_doc("Complaint", name)
	require_module(c.society)
	c.check_permission("write")
	return c


def _save(c, action, note=None, internal=0, old=None):
	c.log(action, note, internal=internal, old=old)
	c.flags.via_action = True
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
	was = c.assigned_to or c.team
	c.team, c.assigned_to = team or c.team, user or (None if team and team != c.team else c.assigned_to)
	if user and not team:
		c.team = next((t for t in my_teams(user) if frappe.db.get_value("Complaint Team", t, "department") == c.department), c.team)
	c.assigned_on = now_datetime()
	if c.status in (REGISTERED, REOPENED):
		c.status = ASSIGNED
	who = frappe.db.get_value("User", c.assigned_to, "full_name") if c.assigned_to else frappe.db.get_value("Complaint Team", c.team, "team_name")
	out = _save(c, "Reassigned" if was else "Assigned", " ".join(x for x in (_("To {0}.").format(who), note) if x), old=old)
	if old != c.status:
		tell_resident(c, _("Complaint {0} is assigned. {1}").format(c.name, expected_text(c)).strip())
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
	old = c.status
	c.status, c.resolved_on, c.resolution_note = RESOLVED, now_datetime(), cstr(note).strip()
	c.resolved_by = frappe.session.user
	if photo:
		c.resolution_photo = photo
	c.close_after = add_days(now_datetime(), auto_close_days(c.society))
	out = _save(c, "Resolved", c.resolution_note, old=old)
	tell_resident(c, _("Complaint {0} is resolved: {1} If it isn't fixed, tell the office within {2} days.").format(
		c.name, c.resolution_note, auto_close_days(c.society)))
	return out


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
	c.status, c.closed_on, c.closed_reason = CLOSED, now_datetime(), "Confirmed by the resident"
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
	out = _save(c, "Reopened", cstr(reason).strip(), old=old)
	tell_resident(c, _("Complaint {0} is open again.").format(c.name))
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
	c.set_from_type(keep_registered=True)
	c.auto_assign()
	return _save(c, "Moved", " ".join(x for x in (_("From {0} to {1}.").format(was, c.department_name), note) if x), old=old)


@frappe.whitelist(methods=["POST"])
def add_note(name: str, note: str | None = None, internal: int | str = 1):
	"""A note on the complaint. Internal (the default) stays with the staff; otherwise the resident sees it (CMP-14)."""
	c = _get(name)
	if not (rights.can("complaints.desk") or rights.can("complaints.work")):
		raise frappe.PermissionError(_("You don't have the right to add notes to complaints."))
	if not cstr(note).strip():
		frappe.throw(_("Write the note."))
	return _save(c, "Note", cstr(note).strip(), internal=cint(internal))


def public_timeline(name) -> list[dict]:
	"""What the resident may see of a complaint's history: every step, without the internal notes and without staff's names (CMP-14).
	The residents' app (increment 91) reads only this."""
	return [{"at": str(e.at), "action": e.action, "status": e.to_status, "note": e.note}
	        for e in frappe.get_doc("Complaint", name).events if not cint(e.internal)]


# ---------------------------------------------------------------- the nightly job
def daily(now=None):
	"""A resolved complaint the resident didn't answer closes by itself after the society's days (CMP-12)."""
	now = get_datetime(now) if now else now_datetime()
	if not licensing.module_on(licensing.COMPLAINTS):
		return 0
	closed = 0
	for name in frappe.get_all("Complaint", filters={"status": RESOLVED, "close_after": ["<=", now]}, pluck="name"):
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
		utility = utility if utility and frappe.db.exists("Utility Type", utility) else None
		name = frappe.db.get_value("Complaint Department", {"society": society, "department_name": dep}, "name")
		if not name:
			enabled = 1 if dep != "Gas" else int(bool(utility and frappe.db.exists("Connection", {"society": society, "utility": utility})))
			name = frappe.get_doc({"doctype": "Complaint Department", "society": society, "department_name": dep, "utility": utility,
			                       "enabled": enabled}).insert().name
			made["departments"] += 1
		for type_name, priority, hours, common, billing in types:
			if not frappe.db.exists("Complaint Type", {"department": name, "type_name": type_name}):
				frappe.get_doc({"doctype": "Complaint Type", "society": society, "department": name, "type_name": type_name, "priority": priority,
				                "time_limit_hours": hours, "common_area": common, "billing_matter": billing, "enabled": 1}).insert()
				made["types"] += 1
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
		return {"connection": c and c.name, "property": p and p.name, "society": (p and p.society) or (c and c.society),
		        "house": p and p.property_no, "block": p and p.block, "consumer_name": c and c.consumer_name, "mobile": mobile}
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


def add_to(start, hours):
	return add_to_date(start, hours=cint(hours)) if cint(hours) else None
