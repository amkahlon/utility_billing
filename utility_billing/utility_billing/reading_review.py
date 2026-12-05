# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Reading review page (ub-review), designed after the mock-up "Reading review" (2026-11-16): the cycle's flagged readings as one queue,
filtered by route and exception, and the chosen reading beside it with its photo, the reader, when it was taken, what the checks found and
what approving it will do. The decisions are the existing ones (readings.approve_reading, correct_reading, request_reread), so their rules
and the review log stay as they are (FS-RDG-06 to 09)."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from utility_billing.utility_billing import access, ai, ai_office, mis, readings
from utility_billing.utility_billing import rights

WAITING = ("Flagged", "Re-read Requested")


def require():
	if not rights.can("readings.view"):
		raise frappe.PermissionError(_("You can't review readings."))


def consequence(r, treatment) -> str:
	"""What approving the reading as it stands will do, in a sentence."""
	if treatment == "Defective meter":
		return _("If approved: the meter is marked defective, a meter change request is raised, and this month is billed by the society's "
		         "defective-meter method, marked on the bill.")
	if treatment == "Estimate" or not r.present_reading:
		return _("If approved: this month is estimated from the account's history, marked on the bill, and trued up at the next actual reading.")
	return _("If approved: {0} units are billed as read.").format(f"{flt(r.units):,.0f}")


@frappe.whitelist()
def queue(cycle: str | None = None, society: str | None = None, route: str | None = None, code: str | None = None):
	require()
	access.check_society(society)
	if cycle:
		access.check_record_society("Reading Cycle", cycle)
	if not cycle:
		mine = access.societies_of()
		filters = {"society": society} if society else ({"society": ["in", mine]} if mine is not None else {})
		cycle = frappe.db.get_value("Reading Cycle", {**filters, "status": ["!=", "Closed"]}, "name", order_by="billing_month desc") or \
			frappe.db.get_value("Reading Cycle", filters, "name", order_by="billing_month desc")
	if not cycle:
		return {"cycle": None, "cycles": []}
	c = frappe.get_doc("Reading Cycle", cycle)
	cond = {"reading_cycle": cycle, "status": ["in", WAITING]}
	if route:
		cond["route"] = route
	if code:
		cond["exception_code"] = code
	rows = frappe.get_all("Meter Reading", filters=cond, order_by="route, route_sequence, name", limit=300,
	                      fields=["name", "connection", "consumer_name", "property", "meter", "route", "status", "exception_code", "checks",
	                              "previous_reading", "present_reading", "units", "expected_low", "expected_high", "expected_average",
	                              "reading_date", "photo", "assigned_reader", "source", "multiplier", "review_note", "severity",
	                              "field_reading"])
	if access.blocks_of(society=c.society):  # only the readings of the user's blocks (increment 86)
		ok = access.allowed_connections([r.connection for r in rows])
		rows = [r for r in rows if r.connection in ok]
	order = {"High": 0, "Medium": 1, "Low": 2}
	rows.sort(key=lambda r: order.get(r.severity, 1))  # the most serious first; within one level, the route's order stays
	camera = phone_values([r.field_reading for r in rows if r.field_reading])
	corrected = earlier_corrections([r.connection for r in rows], c.billing_month)
	houses = {p.name: p.property_no for p in frappe.get_all("Property", filters={"name": ["in", [r.property for r in rows] or [""]]},
	                                                     fields=["name", "property_no"])}
	treatments = {x.name: x.billing_treatment for x in frappe.get_all("Reading Exception Code", fields=["name", "billing_treatment"])}
	readers = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", list({r.assigned_reader for r in rows if r.assigned_reader}) or [""]]},
	                                                     fields=["name", "full_name"])}
	for r in rows:
		r["house"] = houses.get(r.property) or r.property
		r["flag"] = r.exception_code or short_flag(r.checks) or _(r.status)
		r["reader"] = readers.get(r.assigned_reader) or r.assigned_reader
		r["consequence"] = consequence(r, treatments.get(r.exception_code))
		r["camera"] = camera.get(r.field_reading) or []
		r["earlier_corrections"] = corrected.get(r.connection, 0)
	counts = frappe.db.sql("""select count(*) total, sum(status in ('Valid', 'Approved', 'Estimated')) done,
	                          sum(status in ('Flagged', 'Re-read Requested')) waiting from `tabMeter Reading` where reading_cycle = %s""", cycle, as_dict=True)[0]
	return {
		"cycle": cycle, "society": c.society, "utility": c.utility, "status": c.status,
		"month_label": frappe.utils.getdate(c.billing_month).strftime("%B"),
		"cycles": frappe.get_all("Reading Cycle", filters={"society": c.society}, fields=["name", "billing_month", "utility", "status"],
		                         order_by="billing_month desc", limit=12),
		"counts": {"total": cint(counts.total), "done": cint(counts.done), "waiting": cint(counts.waiting)},
		"routes": sorted({r for r in frappe.get_all("Meter Reading", filters={"reading_cycle": cycle, "route": ["is", "set"]}, pluck="route", distinct=True)}),
		# only the exception types the chosen cycle (and route) has, as every filter narrows by the one before it
		"codes": sorted({x for x in frappe.get_all("Meter Reading", filters={"reading_cycle": cycle, "exception_code": ["is", "set"],
		                                                                       **({"route": route} if route else {})},
		                                             pluck="exception_code", distinct=True) if x}),
		"rows": rows, "route": route or "", "code": code or "",
		"can_decide": rights.can("readings.review"),
		"photo_check": ai.is_on(c.society, ai_office.PHOTO_CHECK),
		"outcomes": [x for x in readings.OUTCOMES if x != "Data error"],  # a correction is recorded as a data error
	}


# The phone's findings in a few words for the queue's Flag column (increment 80); the whole sentence is beside the reading.
SHORT_FLAGS = (("above the sanctioned load", "MDI above sanctioned load"), ("the reader typed", "Camera reading changed"), ("don't add up", "Peak and off-peak don't add up"),
               ("differs from the assigned meter", "Meter number differs"), ("the camera was only", "Camera unsure"),
               ("from the property's registered location", "Read far from the property"),
               ("typed by the reader with no camera reading", "Typed, no camera reading"))


def short_flag(checks) -> str:
	"""The queue's flag: the most serious of the reading's checks, in a few words."""
	from utility_billing.utility_billing import reading_engine as engine  # noqa: PLC0415

	lines = [x.strip() for x in (checks or "").split("\n") if x.strip()]
	if not lines:
		return ""
	line = max(lines, key=lambda x: engine.SEVERITIES.index(engine.severity(x)))
	for mark, short in SHORT_FLAGS:
		if mark in line:
			return _(short)
	return line.split(";")[0][:60]


def phone_values(sessions) -> dict:
	"""{phone session: [how each register was read]} for the review panel (increment 80): by the camera and how sure it was, or typed,
	and what the camera had read."""
	out = {}
	if not sessions:
		return out
	for v in frappe.get_all("Phone Reading Value", filters={"parent": ["in", sessions], "parenttype": "Phone Reading Session"}, order_by="parent, idx",
	                        fields=["parent", "register_id", "raw_value", "value", "source", "ocr_confidence", "confidence", "ocr_value",
	                                "second_look_result", "second_look_value", "second_look_note"]):
		if v.value is None and not v.raw_value:
			continue
		known = v.ocr_confidence or (v.confidence if v.source == "OCR" else None) or None  # (an empty Float is kept as 0)
		conf = flt(known)
		conf = conf / 100 if conf > 1 else conf
		out.setdefault(v.parent, []).append({
			"register": v.register_id, "value": v.raw_value or v.value, "source": v.source,
			"sure": round(conf * 100) if known and (v.source == "OCR" or v.ocr_value) else None,
			"camera_read": v.ocr_value if v.source != "OCR" else None,
			# v1.5 (FS-AI-04): what the vision model read from the photo, where it was asked
			"wants_look": ai_office.wants_look(v), "second_look": v.second_look_result or None, "second_look_value": v.second_look_value,
			"second_look_note": v.second_look_note})
	return out


def earlier_corrections(connections, month, months=6) -> dict:
	"""{account: how many of its readings in the months before were corrected in the office} (AI-MTR-03: repeated corrections)."""
	if not connections:
		return {}
	rows = frappe.db.sql("""select connection, count(*) from `tabMeter Reading`
	                        where connection in %(c)s and billing_month < %(m)s and billing_month >= %(a)s and ifnull(correction_reason, '') != ''
	                        group by connection""", {"c": tuple(set(connections)), "m": month, "a": frappe.utils.add_months(month, -months)})
	return {c: cint(n) for c, n in rows}
