# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Outages (increment 88; specification OUT-01 to 04).

The office records a fault or a planned shutdown on a feeder, a transformer, a block or the whole society. The houses behind it are
worked out from the network the billing side already keeps (each account's feeder and transformer, each house's block) and kept on
the outage as they were at that moment. Their residents are told when it starts, when the expected time changes and when supply is
back, through the society's message queue (event `outage.notice`, which goes out at night too).

One fault is handled once: open supply complaints from the affected houses are linked to the outage, a new one from such a house is
registered already linked (the resident can still report it, and can report any other problem), and when supply is restored the
linked complaints are resolved together, each resident being asked whether it is fixed as for any complaint.

Part of the Complaints and Field Jobs module."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_datetime, now_datetime

from utility_billing.utility_billing import complaints, licensing, rights

PLANNED, ACTIVE, RESTORED, CANCELLED = "Planned", "Active", "Restored", "Cancelled"
SCOPES = ("Feeder", "Transformer", "Block", "Whole Society")


def when(value) -> str:
	return frappe.utils.format_datetime(value, "dd-MM-yyyy HH:mm") if value else ""


def affected(o) -> list[dict]:
	"""[{property, house_no, block, connection}] behind the outage now: one row per house, with one of its active accounts (to reach
	the resident). A utility on the outage keeps it to that utility's accounts."""
	filters = {"society": o.society, "status": "Active"}
	if o.utility:
		filters["utility"] = o.utility
	if o.scope == "Feeder":
		filters["feeder"] = o.feeder
	elif o.scope == "Transformer":
		filters["transformer"] = o.transformer
	conns = frappe.get_all("Connection", filters=filters, fields=["name", "property"], order_by="name")
	props = {p.name: p for p in frappe.get_all("Property", filters={"society": o.society}, fields=["name", "property_no", "block"])}
	want = cstr(o.block).strip().lower()
	out, seen = [], set()
	for c in conns:
		p = props.get(c.property)
		if not p or c.property in seen or (o.scope == "Block" and cstr(p.block).strip().lower() != want):
			continue
		seen.add(c.property)
		out.append({"property": p.name, "house_no": p.property_no, "block": p.block, "connection": c.name})
	return out


def where(o) -> str:
	if o.scope == "Feeder":
		return _("feeder {0}").format(frappe.db.get_value("Feeder", o.feeder, "feeder_name") or o.feeder)
	if o.scope == "Transformer":
		return _("transformer {0}").format(frappe.db.get_value("Transformer", o.transformer, "transformer_code") or o.transformer)
	if o.scope == "Block":
		return _("block {0}").format(o.block)
	return _("the whole society")


def house_text(h) -> str:
	return _("House {0}, block {1}").format(h.house_no, h.block) if h.block else _("House {0}").format(h.house_no)


def notice_text(o, kind) -> str:
	what = (frappe.db.get_value("Utility Type", o.utility, "utility_name") if o.utility else None) or o.utility or _("Supply")
	cause = f" ({o.cause})" if o.cause else ""
	expected = " " + _("Expected back by {0}.").format(when(o.expected_restoration)) if o.expected_restoration else ""
	if kind == "planned":
		return _("{0} will be off on {1} for planned work{2}.{3}").format(what, when(o.starts_on), cause, expected)
	if kind == "started":
		return _("{0} is off in your area{1}. We are working on it.{2}").format(what, cause, expected)
	if kind == "updated":
		return _("{0} is still off in your area.{1}").format(what, expected or " " + _("We will tell you when it is back."))
	if kind == "cancelled":
		return _("The planned shutdown of {0} on {1} is cancelled.").format(what.lower(), when(o.starts_on))
	return _("{0} is back in your area. If it is still off at your house, please tell the office.").format(what)


def send_notices(outage: str, kind: str) -> int:
	"""Tell every affected house (a background job for a real outage: a feeder can carry thousands of houses)."""
	from utility_billing.utility_billing import notify  # noqa: PLC0415

	o = frappe.get_doc("Outage", outage)
	said, queued = notice_text(o, kind), []
	for h in o.houses:
		if not h.connection:
			continue
		text = f"{house_text(h)}: {said}" if h.house_no else said  # v1.9.1: a resident with two houses here sees which notice is whose
		try:
			queued += [n for n in notify.notify("outage.notice", h.connection, {"message": text}, text=text, reference=("Outage", o.name))
			           if frappe.db.get_value("Message Log", n, "status") != "Skipped"]
		except Exception:  # noqa: BLE001  one house's message must not stop the others'
			frappe.log_error(title="Outage notice", message=frappe.get_traceback())
	notify.queue_send(queued)
	frappe.db.set_value("Outage", o.name, "notices_sent", cint(o.notices_sent) + len(queued), update_modified=False)
	return len(queued)


def announce(o, kind):
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	said = {"started": _("Outage {0} started: {1}"), "updated": _("Outage {0}: new expected time, {1}"),
	        "restored": _("Outage {0} is over: {1}"), "cancelled": _("Outage {0} was cancelled: {1}")}.get(kind)
	if said:  # the desk answers the calls (increment 90)
		desk = [u for u in complaints.desk_users(o.society) if u != frappe.session.user]
		complaints.alert(o, desk, said.format(o.name, o.get("outage_title") or o.get("cause") or ""))
		from utility_billing.utility_billing import mgmt_alerts  # noqa: PLC0415

		mgmt_alerts.outage(o, said.format(o.name, o.get("outage_title") or o.get("cause") or ""), desk)  # v1.7 (FS-MGT-05)
	frappe.enqueue("utility_billing.utility_billing.outages.send_notices", queue="long", outage=o.name, kind=kind,
	               now=bool(frappe.flags.in_test), enqueue_after_commit=not frappe.flags.in_test)


# ---------------------------------------------------------------- complaints and the outage
def active_for(property, department=None) -> str | None:
	"""The active outage a house is behind, or None. With a department, only that department's (or one with no department)."""
	if not property:
		return None
	rows = frappe.db.sql("""select o.name, o.department from `tabOutage` o join `tabOutage House` h on h.parent = o.name
	                        where o.status = %s and h.property = %s order by o.starts_on desc""", (ACTIVE, property), as_dict=True)
	for r in rows:
		if not department or not r.department or r.department == department:
			return r.name
	return None


def known(property) -> dict | None:
	"""What the desk (and later the residents' app) is told about a house: the fault is known, and when supply is expected (OUT-04)."""
	name = active_for(property)
	if not name:
		return None
	o = frappe.db.get_value("Outage", name, ["name", "cause", "starts_on", "expected_restoration", "scope", "utility"], as_dict=True)
	return {"outage": o.name, "utility": o.utility, "cause": o.cause, "since": str(o.starts_on),
	        "expected": str(o.expected_restoration) if o.expected_restoration else None,
	        "text": _("A fault in this area is already known ({0}).").format(o.name) + (
		        " " + _("Supply is expected back by {0}.").format(when(o.expected_restoration)) if o.expected_restoration else "")}


def link_open_complaints(o) -> int:
	"""Open supply complaints from the affected houses become part of the outage (OUT-03)."""
	houses = [h.property for h in o.houses]
	if not houses:
		return 0
	filters = {"society": o.society, "property": ["in", houses], "status": ["in", complaints.WORKABLE], "outage": ["is", "not set"]}
	if o.department:
		filters["department"] = o.department
	linked = 0
	for name in frappe.get_all("Complaint", filters=filters, pluck="name"):
		c = frappe.get_doc("Complaint", name)
		if not cint(frappe.db.get_value("Complaint Type", c.complaint_type, "outage_related")):
			continue
		c.outage = o.name
		c.log("Linked to outage", _("Part of the known fault {0}.").format(o.name), by="Administrator")
		c.flags.via_action = True
		c.save(ignore_permissions=True)
		linked += 1
	return linked


def resolve_linked(o) -> int:
	"""Supply is back: the outage's complaints are resolved together, and each resident is asked whether it is fixed at their house."""
	done = 0
	for name in frappe.get_all("Complaint", filters={"outage": o.name, "status": ["in", complaints.WORKABLE]}, pluck="name"):
		c = frappe.get_doc("Complaint", name)
		complaints.mark_resolved(c, _("Supply restored (outage {0}).").format(o.name), by="Administrator")
		done += 1
	return done


# ---------------------------------------------------------------- the steps
def _get(name):
	o = frappe.get_doc("Outage", name)
	licensing.require_module(licensing.COMPLAINTS, o.society)
	rights.require("complaints.outages")
	o.check_permission("write")
	return o


def start(o):
	"""The outage is on: link the complaints and tell the houses."""
	o.status = ACTIVE
	o.flags.via_action = True
	o.save(ignore_permissions=True)
	linked = link_open_complaints(o)
	frappe.db.set_value("Outage", o.name, "complaints_linked", cint(o.complaints_linked) + linked, update_modified=False)
	announce(o, "started")
	return linked


@frappe.whitelist(methods=["POST"])
def update_expected(name: str, expected_restoration: str | None = None, note: str | None = None):
	"""A new expected time (or none known yet): the houses are told."""
	o = _get(name)
	if o.status not in (PLANNED, ACTIVE):
		frappe.throw(_("A {0} outage can't be changed.").format(_(o.status).lower()))
	o.expected_restoration = get_datetime(expected_restoration) if expected_restoration else None
	if o.expected_restoration and o.expected_restoration <= get_datetime(o.starts_on):
		frappe.throw(_("Supply can't be expected back before the outage starts."))
	if note:
		o.notes = "\n".join(x for x in (o.notes, f"{when(now_datetime())}: {cstr(note).strip()}") if x)
	o.flags.via_action = True
	o.save(ignore_permissions=True)
	if o.status == ACTIVE:
		announce(o, "updated")
	return {"name": o.name, "status": o.status, "expected_restoration": str(o.expected_restoration or "")}


@frappe.whitelist(methods=["POST"])
def restore(name: str, note: str | None = None):
	"""Supply is back: the houses are told and the linked complaints resolved."""
	o = _get(name)
	if o.status != ACTIVE:
		frappe.throw(_("Only an active outage can be restored."))
	o.status, o.restored_on, o.restored_by = RESTORED, now_datetime(), frappe.session.user
	if note:
		o.notes = "\n".join(x for x in (o.notes, f"{when(now_datetime())}: {cstr(note).strip()}") if x)
	o.flags.via_action = True
	o.save(ignore_permissions=True)
	resolved = resolve_linked(o)
	announce(o, "restored")
	return {"name": o.name, "status": o.status, "complaints_resolved": resolved}


@frappe.whitelist(methods=["POST"])
def cancel(name: str, reason: str | None = None):
	"""A planned shutdown that won't happen, or an outage recorded by mistake."""
	o = _get(name)
	if o.status not in (PLANNED, ACTIVE):
		frappe.throw(_("A {0} outage can't be cancelled.").format(_(o.status).lower()))
	if not cstr(reason).strip():
		frappe.throw(_("Give the reason."))
	was = o.status
	o.status = CANCELLED
	o.notes = "\n".join(x for x in (o.notes, f"{when(now_datetime())}: " + _("Cancelled: {0}").format(cstr(reason).strip())) if x)
	o.flags.via_action = True
	o.save(ignore_permissions=True)
	for c in frappe.get_all("Complaint", filters={"outage": o.name, "status": ["in", complaints.WORKABLE]}, pluck="name"):
		doc = frappe.get_doc("Complaint", c)  # they are ordinary complaints again
		doc.outage = None
		doc.log("Unlinked from outage", _("Outage {0} was cancelled.").format(o.name), internal=1, by="Administrator")
		waited = doc.status == complaints.REGISTERED and not (doc.team or doc.assigned_to)  # v1.9.1: it had no team while the outage had it
		if waited:
			doc.auto_assign()
			doc.flags.give_job = True
		doc.flags.via_action = True
		doc.save(ignore_permissions=True)
		if waited and doc.team:
			complaints.alert(doc, [doc.assigned_to] if doc.assigned_to else complaints.team_members(doc.team),
			                 _("New complaint {0} for your team: {1}, {2} ({3})").format(doc.name, doc.type_name, complaints.where_text(doc), _(doc.priority)))
		elif waited:
			complaints.tell_desk_unassigned(doc)
	if was == PLANNED:
		announce(o, "cancelled")
	return {"name": o.name, "status": o.status}


@frappe.whitelist()
def preview(society: str, scope: str, feeder: str | None = None, transformer: str | None = None, block: str | None = None,
            utility: str | None = None):
	"""How many houses an outage would cover, before it is saved."""
	rights.require("complaints.outages")
	frappe.has_permission("Outage", "create", throw=True)
	o = frappe._dict(society=society, scope=scope, feeder=feeder, transformer=transformer, block=block, utility=utility)
	return {"houses": len(affected(o))}


def tick(now=None, society=None):
	"""Every few minutes: a planned shutdown whose time has come starts. The scheduler runs it for every society."""
	if not licensing.module_on(licensing.COMPLAINTS):
		return 0
	now = get_datetime(now) if now else now_datetime()
	started = 0
	for name in frappe.get_all("Outage", filters={"status": PLANNED, "starts_on": ["<=", now], **({"society": society} if society else {})}, pluck="name"):
		o = frappe.get_doc("Outage", name)
		if licensing.module_on(licensing.COMPLAINTS, o.society):
			start(o)
			started += 1
	return started
