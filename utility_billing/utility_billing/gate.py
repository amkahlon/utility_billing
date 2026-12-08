# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Gate passes and the gate log (v1.6, GATE-01 to 06).

A resident makes a pass for a visitor, a delivery or a service worker: for a time window, or for regular days until a last day.
The pass has a short code, which is also its QR. The guard's phone (Smart Field, role Gate Guard) downloads the passes of today
and tomorrow and the blocked list, so it checks a pass without internet, and uploads each entry and exit once. For a visitor
without a pass the guard asks the house; a resident answers in the app. The house's residents are told when a visitor arrives.
Each society keeps the log for its own number of months.

Part of the Resident App module, with the society's switch "Gate Passes".
"""

import re
import secrets
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, cstr, get_datetime, getdate, now_datetime, nowdate
from utility_billing.utility_billing import plain

KINDS = ("Visitor", "Delivery", "Service worker")
ACTIVE, USED, CANCELLED, EXPIRED = "Active", "Used", "Cancelled", "Expired"
WAITING, ALLOWED, REFUSED, NO_ANSWER = "Waiting", "Allowed", "Refused", "No answer"
BY_PASS, BY_ANSWER, WALK_IN = "Pass", "Resident's answer", "Walk-in"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
GUARD_ROLE = "Gate Guard"
ANSWER_MINUTES = 10  # a question nobody answered is closed after this
LONGEST_DAYS = {0: 7, 1: 366}  # a one-time pass covers at most a week; a regular one at most a year
EVENT_ARRIVED, EVENT_ASK = "gate.arrival", "gate.ask"
EVENT_ID = re.compile(r"[0-9A-Za-z-]{8,64}")


# ---------------------------------------------------------------- the switch
def is_on(society) -> bool:
	return bool(society) and bool(cint(frappe.get_cached_value("Society", society, "enable_gate_passes")))


def require_on(society):
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	residents.require_module(society)
	if not is_on(society):
		frappe.throw(_("Gate passes aren't switched on for this society."))


def any_on() -> bool:
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	return licensing.module_on(licensing.RESIDENT_APP) and bool(frappe.db.exists("Society", {"enable_gate_passes": 1}))


# ---------------------------------------------------------------- words
def clean_phone(text) -> str:
	digits = re.sub(r"\D", "", cstr(text))
	return digits[-11:] if len(digits) >= 10 else ""


def clean_vehicle(text) -> str:
	return re.sub(r"[^A-Z0-9]", "", cstr(text).upper())[:12]


def _name_key(text) -> str:
	return re.sub(r"\s+", " ", cstr(text)).strip().lower()


def house_of(connection) -> frappe._dict:
	c = frappe.db.get_value("Connection", connection, ["name", "society", "property"], as_dict=True)
	if not c:
		frappe.throw(_("Choose the house's account."))
	prop = c.property and frappe.db.get_value("Property", c.property, ["property_no", "block"], as_dict=True)
	c.house_no = (f"{prop.block}-{prop.property_no}" if prop.block else prop.property_no) if prop else None
	return c


# ---------------------------------------------------------------- passes
def _new_code(society) -> str:
	for _try in range(40):
		code = f"{secrets.randbelow(1000000):06d}"
		if not frappe.db.exists("Gate Pass", {"society": society, "code": code, "status": ACTIVE}):
			return code
	frappe.throw(_("No pass code is free right now. Try again."))


def _days(text) -> list[str]:
	found = [d for d in WEEKDAYS if d.lower() in {p.strip()[:3].lower() for p in cstr(text).split(",") if p.strip()}]
	return [] if len(found) == 7 else found


def prepare_pass(p):
	if not p.is_new():
		if p.has_value_changed("status") and not p.flags.step:
			frappe.throw(_("Use the pass's Cancel button."))
	h = house_of(p.connection)
	require_on(h.society)
	p.society, p.property, p.house_no = h.society, h.property, h.house_no
	if p.kind not in KINDS:
		frappe.throw(_("A pass is for a visitor, a delivery or a service worker."))
	p.visitor_name = re.sub(r"\s+", " ", cstr(p.visitor_name)).strip()[:80]
	if len(p.visitor_name) < 2:
		frappe.throw(_("Enter the visitor's name."))
	p.visitor_phone, p.vehicle_no = clean_phone(p.visitor_phone) or None, clean_vehicle(p.vehicle_no) or None
	start, end = get_datetime(p.valid_from), get_datetime(p.valid_to)
	if end <= start:
		frappe.throw(_("The pass ends after it starts."))
	p.recurring = 1 if cint(p.recurring) else 0
	if (end - start) > timedelta(days=LONGEST_DAYS[p.recurring]):
		frappe.throw(_("A regular pass covers at most a year.") if p.recurring else _("A pass covers at most 7 days. For someone who comes regularly, make a regular pass."))
	if p.is_new() and end <= now_datetime():
		frappe.throw(_("The pass's time has already passed."))
	p.weekdays = ", ".join(_days(p.weekdays)) or None if p.recurring else None
	blocked = blocked_match(p.society, p.visitor_name, p.visitor_phone, p.vehicle_no)
	if blocked and p.is_new():
		frappe.throw(_("The society doesn't let this visitor in. Ask the office."))
	if not p.code:
		p.code = _new_code(p.society)
	if p.is_new():
		p.status = ACTIVE


def valid_at(p, at=None) -> str | None:
	"""Why a pass doesn't open the gate at a moment, or None when it does."""
	at = get_datetime(at) if at else now_datetime()
	if p.status == CANCELLED:
		return _("The pass was cancelled.")
	if p.status == USED:
		return _("The pass was already used.")
	if at < get_datetime(p.valid_from):
		return _("The pass starts on {0}.").format(plain.when(p.valid_from))
	if p.status == EXPIRED or at > get_datetime(p.valid_to):
		return _("The pass has ended.")
	if cint(p.recurring) and p.weekdays and WEEKDAYS[at.weekday()] not in _days(p.weekdays):
		return _("The pass isn't for today.")
	return None


def pass_out(p) -> dict:
	return {"id": p.name, "code": p.code, "qr": qr_text(p), "kind": p.kind, "name": p.visitor_name, "phone": p.visitor_phone, "vehicle": p.vehicle_no,
	        "from": str(p.valid_from), "to": str(p.valid_to), "recurring": bool(cint(p.recurring)), "days": _days(p.weekdays), "status": p.status,
	        "house": p.property or p.connection, "house_no": p.house_no, "note": p.note, "uses": cint(p.uses)}


def qr_text(p) -> str:
	"""What the pass's QR holds: the society and the code. The guard's phone has the pass itself, so nothing else is needed."""
	return f"UMSGP:{p.society}:{p.code}"


def create_pass(connection, kind, visitor_name, visitor_phone=None, vehicle_no=None, valid_from=None, valid_to=None, recurring=0, weekdays=None,
                resident=None, source="Desk", app_id=None, note=None):
	start = get_datetime(valid_from) if valid_from else now_datetime()
	p = frappe.get_doc({"doctype": "Gate Pass", "connection": connection, "kind": kind or KINDS[0], "visitor_name": visitor_name, "visitor_phone": visitor_phone,
	                    "vehicle_no": vehicle_no, "valid_from": start, "valid_to": valid_to or (start + timedelta(hours=12)), "recurring": cint(recurring),
	                    "weekdays": ", ".join(weekdays) if isinstance(weekdays, (list, tuple)) else weekdays, "resident": resident,
	                    "source": source if source in ("App", "Portal") else "Desk", "app_id": app_id, "note": cstr(note).strip()[:200] or None})
	p.insert(ignore_permissions=True)
	return p


def cancel_pass(p):
	if p.status != ACTIVE:
		frappe.throw(_("This pass is already {0}.").format(_(p.status).lower()))
	p.flags.step = True
	p.status = CANCELLED
	p.save(ignore_permissions=True)
	return p


@frappe.whitelist(methods=["POST"])
def cancel(name: str):
	"""The desk cancels a pass."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	p = frappe.get_doc("Gate Pass", name)
	access.check_society(p.society)
	p.check_permission("write")
	return cancel_pass(p).status


# ---------------------------------------------------------------- the blocked list
def blocked_match(society, name=None, phone=None, vehicle=None) -> str | None:
	"""The reason this visitor is blocked, or None. A phone or a vehicle number decides alone; a name must match in full."""
	phone, vehicle, name = clean_phone(phone), clean_vehicle(vehicle), _name_key(name)
	for b in frappe.get_all("Blocked Visitor", filters={"society": society, "enabled": 1}, fields=["visitor_name", "visitor_phone", "vehicle_no", "reason"]):
		if (phone and b.visitor_phone and phone[-10:] == b.visitor_phone[-10:]) or (vehicle and b.vehicle_no and vehicle == b.vehicle_no) or (
				name and b.visitor_name and not b.visitor_phone and not b.vehicle_no and name == _name_key(b.visitor_name)):
			return b.reason or _("Blocked by the society.")
	return None


# ---------------------------------------------------------------- the guard's phone
def society_of_guard(user, society=None) -> str:
	"""The society a guard works at: the one named (if it is theirs), or their only one."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	mine = access.societies_of(user)
	on = frappe.get_all("Society", filters={"enable_gate_passes": 1}, pluck="name")
	mine = [s for s in on if mine is None or s in mine]
	if society:
		if society not in mine:
			raise frappe.PermissionError(_("You don't work at this society's gate."))
		return society
	if len(mine) != 1:
		frappe.throw(_("Ask the office to set your society in User Access.") if mine else _("Gate passes aren't switched on for your society."))
	require_on(mine[0])
	return mine[0]


def sync(user, society=None) -> dict:
	"""What the guard's phone keeps for working without internet (GATE-03): the passes of today and tomorrow, the blocked list,
	the houses, and who is still inside."""
	s = society_of_guard(user, society)
	now = now_datetime()
	until = get_datetime(f"{add_days(getdate(nowdate()), 2)} 00:00:00")
	rows = frappe.get_all("Gate Pass", filters={"society": s, "status": ACTIVE, "valid_from": ["<", until], "valid_to": [">=", now - timedelta(hours=1)]},
	                      fields=["*"], order_by="valid_from", limit=5000)
	houses = frappe.db.sql("""select p.name house, p.property_no, p.block, min(c.name) connection from `tabProperty` p
	                          join `tabConnection` c on c.property = p.name where p.society = %s group by p.name order by p.block, p.property_no""", s, as_dict=True)
	inside = frappe.get_all("Gate Entry", filters={"society": s, "time_out": ["is", "not set"], "time_in": [">=", now - timedelta(days=2)]},
	                        fields=["name", "event_id", "visitor_name", "vehicle_no", "house_no", "time_in", "kind"], order_by="time_in desc", limit=500)
	return {"society": s, "society_name": frappe.db.get_value("Society", s, "society_name"), "server_time": str(now), "answer_minutes": ANSWER_MINUTES,
	        "passes": [pass_out(p) for p in rows],
	        "blocked": [{"name": b.visitor_name, "phone": b.visitor_phone, "vehicle": b.vehicle_no, "reason": b.reason} for b in frappe.get_all(
		        "Blocked Visitor", filters={"society": s, "enabled": 1}, fields=["visitor_name", "visitor_phone", "vehicle_no", "reason"])],
	        "houses": [{"house": h.house, "house_no": f"{h.block}-{h.property_no}" if h.block else h.property_no, "account": h.connection} for h in houses],
	        "inside": [{"entry": e.name, "event_id": e.event_id, "name": e.visitor_name, "vehicle": e.vehicle_no, "house_no": e.house_no, "kind": e.kind,
	                    "in": str(e.time_in)} for e in inside],
	        "kinds": list(KINDS)}


def _house(society, house):
	"""(property, a connection of it, house number) of a house of the society, as the guard's phone names it."""
	p = frappe.db.get_value("Property", house, ["name", "society", "property_no", "block"], as_dict=True)
	if not p or p.society != society:
		frappe.throw(_("Choose a house of this society."))
	conn = frappe.db.get_value("Connection", {"property": p.name}, "name", order_by="creation")
	return p.name, conn, (f"{p.block}-{p.property_no}" if p.block else p.property_no)


def _when(at):
	"""The phone's own time of the event, unless it is in the future or older than a week (a wrong clock)."""
	now = now_datetime()
	try:
		t = get_datetime(at) if at else now
	except Exception:
		t = now
	return t if now - timedelta(days=7) <= t <= now + timedelta(minutes=5) else now


def record(user, society, ev) -> dict:
	"""One entry or exit from the guard's phone (GATE-03). The same event_id again answers with what was recorded. An event that
	can't be recorded answers with why, and the others of the upload still go in."""
	try:
		return _record(user, society, ev)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		return {"event_id": cstr((ev or {}).get("event_id")), "status": "error", "message": cstr(e)}


def _record(user, society, ev) -> dict:
	ev = frappe._dict(ev or {})
	event_id = cstr(ev.event_id).strip()
	if not EVENT_ID.fullmatch(event_id):
		return {"event_id": event_id, "status": "error", "message": _("Send the event's own ID from the phone.")}
	action = cstr(ev.action or "in").lower()
	if action == "out":
		entry = frappe.db.get_value("Gate Entry", {"society": society, "event_id": cstr(ev.entry_event_id)}, ["name", "time_out", "out_event_id"], as_dict=True) or (
			frappe.db.get_value("Gate Entry", {"society": society, "name": cstr(ev.entry)}, ["name", "time_out", "out_event_id"], as_dict=True))
		if not entry:
			return {"event_id": event_id, "status": "error", "message": _("The entry this exit belongs to wasn't found.")}
		if entry.time_out:
			return {"event_id": event_id, "status": "duplicate", "entry": entry.name}
		frappe.db.set_value("Gate Entry", entry.name, {"time_out": _when(ev.at), "out_event_id": event_id})
		return {"event_id": event_id, "status": "recorded", "entry": entry.name}
	done = frappe.db.get_value("Gate Entry", {"event_id": event_id}, "name")
	if done:
		return {"event_id": event_id, "status": "duplicate", "entry": done}
	at = _when(ev.at)
	values = {"doctype": "Gate Entry", "society": society, "event_id": event_id, "time_in": at, "guard": user,
	          "guard_name": frappe.db.get_value("User", user, "full_name"), "note": cstr(ev.note).strip()[:300] or None}
	warnings = []
	p = None
	if ev.code or ev.get("pass"):
		name = frappe.db.get_value("Gate Pass", {"society": society, "name": cstr(ev.get("pass"))}, "name") if ev.get("pass") else frappe.db.get_value(
			"Gate Pass", {"society": society, "code": cstr(ev.code).strip()}, "name", order_by="creation desc")
		if not name:
			return {"event_id": event_id, "status": "error", "message": _("No pass with this code.")}
		p = frappe.get_doc("Gate Pass", name)
		problem = valid_at(p, at)
		if problem:
			warnings.append(problem)
		values.update({"entry_type": BY_PASS, "gate_pass": p.name, "kind": p.kind, "visitor_name": p.visitor_name, "visitor_phone": p.visitor_phone,
		               "vehicle_no": clean_vehicle(ev.vehicle_no) or p.vehicle_no, "property": p.property, "house_no": p.house_no, "connection": p.connection})
	else:
		prop, conn, house_no = _house(society, ev.house)
		name = re.sub(r"\s+", " ", cstr(ev.visitor_name)).strip()[:80]
		if len(name) < 2:
			return {"event_id": event_id, "status": "error", "message": _("Enter the visitor's name.")}
		asked = ev.request and frappe.db.get_value("Gate Request", {"society": society, "name": cstr(ev.request), "property": prop}, ["name", "status"], as_dict=True)
		if asked and asked.status == REFUSED:
			warnings.append(_("The house refused this visitor."))
		values.update({"entry_type": BY_ANSWER if (asked and asked.status == ALLOWED) else WALK_IN, "gate_request": asked.name if asked else None,
		               "kind": ev.kind if ev.kind in KINDS else KINDS[0], "visitor_name": name, "visitor_phone": clean_phone(ev.visitor_phone) or None,
		               "vehicle_no": clean_vehicle(ev.vehicle_no) or None, "property": prop, "house_no": house_no, "connection": conn})
	blocked = blocked_match(society, values["visitor_name"], values["visitor_phone"], values["vehicle_no"])
	if blocked:
		warnings.append(_("Blocked visitor: {0}").format(blocked))
	values["warning"] = " ".join(warnings)[:500] or None
	entry = frappe.get_doc(values)
	entry.insert(ignore_permissions=True)
	if p:
		frappe.db.set_value("Gate Pass", p.name, {"uses": cint(p.uses) + 1, **({} if cint(p.recurring) or p.status != ACTIVE else {"status": USED})})
	_tell_house(entry.connection, EVENT_ARRIVED, _("{0} came in at the gate at {1}.").format(entry.visitor_name, at.strftime("%H:%M")),
	            ("Gate Entry", entry.name), society)
	return {"event_id": event_id, "status": "recorded", "entry": entry.name, "warning": values["warning"]}


def _tell_house(connection, event, text, reference, society, critical=False):
	if not connection:
		return 0
	from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

	people = resident_notices.residents_of(connection)
	for r in people:
		resident_notices.notice(r, event, None, text, reference=reference, society=society, connection=connection, critical=critical)
	return len(people)


def ask(user, society, event_id, house, visitor_name, visitor_phone=None, vehicle_no=None, kind=None) -> dict:
	"""GATE-04: the guard asks the house about a visitor without a pass."""
	event_id = cstr(event_id).strip()
	if not EVENT_ID.fullmatch(event_id):
		frappe.throw(_("Send the question's own ID from the phone."))
	done = frappe.db.get_value("Gate Request", {"event_id": event_id}, "name")
	if done:
		return request_out(done)
	prop, conn, house_no = _house(society, house)
	name = re.sub(r"\s+", " ", cstr(visitor_name)).strip()[:80]
	if len(name) < 2:
		frappe.throw(_("Enter the visitor's name."))
	phone, vehicle = clean_phone(visitor_phone) or None, clean_vehicle(vehicle_no) or None
	r = frappe.get_doc({"doctype": "Gate Request", "society": society, "status": WAITING, "kind": kind if kind in KINDS else KINDS[0], "visitor_name": name,
	                    "visitor_phone": phone, "vehicle_no": vehicle, "property": prop, "house_no": house_no, "connection": conn, "asked_by": user,
	                    "asked_on": now_datetime(), "event_id": event_id, "warning": blocked_match(society, name, phone, vehicle)})
	r.insert(ignore_permissions=True)
	told = _tell_house(conn, EVENT_ASK, _("{0} is at the gate for your house. Open the app to let them in or refuse.").format(name), ("Gate Request", r.name),
	                   society, critical=True)
	if not told:
		frappe.db.set_value("Gate Request", r.name, "status", NO_ANSWER)
	return {**request_out(r.name), "residents_told": told}


def _close_stale(filters):
	old = now_datetime() - timedelta(minutes=ANSWER_MINUTES)
	for name in frappe.get_all("Gate Request", filters={**filters, "status": WAITING, "asked_on": ["<", old]}, pluck="name"):
		frappe.db.set_value("Gate Request", name, "status", NO_ANSWER)


def request_out(name) -> dict:
	r = frappe.db.get_value("Gate Request", name, ["name", "status", "kind", "visitor_name", "visitor_phone", "vehicle_no", "property", "house_no", "asked_on",
	                                                "answered_on", "warning", "event_id"], as_dict=True)
	if r.status == WAITING and get_datetime(r.asked_on) < now_datetime() - timedelta(minutes=ANSWER_MINUTES):
		frappe.db.set_value("Gate Request", r.name, "status", NO_ANSWER)
		r.status = NO_ANSWER
	return {"id": r.name, "event_id": r.event_id, "status": r.status, "kind": r.kind, "name": r.visitor_name, "phone": r.visitor_phone, "vehicle": r.vehicle_no,
	        "house": r.property, "house_no": r.house_no, "asked_on": str(r.asked_on), "answered_on": str(r.answered_on or ""), "warning": r.warning}


def answers(society, names) -> list[dict]:
	found = frappe.get_all("Gate Request", filters={"society": society, "name": ["in", [cstr(n) for n in names][:50] or ["-"]]}, pluck="name")
	return [request_out(n) for n in found]


def answer(request, resident, connections, allow) -> dict:
	"""A resident of the house answers the guard's question, once."""
	r = frappe.db.get_value("Gate Request", request, ["name", "connection", "property", "status"], as_dict=True)
	if not r or r.connection not in connections:
		raise frappe.PermissionError(_("This question isn't for your house."))
	out = request_out(r.name)
	if out["status"] != WAITING:
		return out
	frappe.db.set_value("Gate Request", r.name, {"status": ALLOWED if cint(allow) else REFUSED, "answered_by": resident, "answered_on": now_datetime()})
	return request_out(r.name)


# ---------------------------------------------------------------- nightly
def daily():
	"""Passes past their time end; questions nobody answered close; the log older than the society's months is deleted (GATE-06)."""
	now = now_datetime()
	for name in frappe.get_all("Gate Pass", filters={"status": ACTIVE, "valid_to": ["<", now]}, pluck="name"):
		frappe.db.set_value("Gate Pass", name, "status", EXPIRED)
	_close_stale({})
	for s in frappe.get_all("Society", fields=["name", "gate_log_months"]):
		before = add_months(getdate(nowdate()), -(cint(s.gate_log_months) or 12))
		frappe.db.delete("Gate Entry", {"society": s.name, "time_in": ["<", before]})
		frappe.db.delete("Gate Request", {"society": s.name, "asked_on": ["<", before]})
		frappe.db.delete("Gate Pass", {"society": s.name, "status": ["!=", ACTIVE], "valid_to": ["<", before]})
