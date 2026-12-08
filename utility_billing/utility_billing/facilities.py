# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Facility booking (v1.6, FAC-01 to 06).

A society lists its facilities with hours, slots and rules. A house books free slots from the app, the portal or the desk. Where
the facility asks for it the office approves; otherwise the booking is approved at once. On approval the fee and the refundable
deposit are charged to the house's account as Fee Charges, so they are on the next bill, or paid before at the counter or online.
A cancellation inside the facility's free time takes both off again; a later one keeps the fee. The deposit goes back when the
office marks the booking Done, unless it keeps it for damage. The house's residents get a notice at each step and the day before.

Part of the Resident App module, with the society's switch "Facility Booking".
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, flt, fmt_money, get_datetime, getdate, now_datetime, nowdate, to_timedelta
from utility_billing.utility_billing import plain

REQUESTED, APPROVED, REFUSED, CANCELLED, DONE = "Requested", "Approved", "Refused", "Cancelled", "Done"
STATUSES = (REQUESTED, APPROVED, REFUSED, CANCELLED, DONE)
HOLDING = (REQUESTED, APPROVED)  # these keep their slots
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
OWNERS_ONLY = "Owners only"
EVENT = "booking.updated"


# ---------------------------------------------------------------- the switch
def is_on(society) -> bool:
	return bool(society) and bool(cint(frappe.get_cached_value("Society", society, "enable_facility_booking")))


def require_on(society):
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	residents.require_module(society)
	if not is_on(society):
		frappe.throw(_("Facility booking isn't switched on for this society."))


# ---------------------------------------------------------------- slots
def minutes(value) -> int:
	return int(to_timedelta(value or "00:00:00").total_seconds() // 60)


def hhmm(m: int) -> str:
	return f"{m // 60:02d}:{m % 60:02d}"


def closed_reason(fac, day) -> str | None:
	"""Why the facility can't be booked on a day, or None."""
	day = getdate(day)
	if not cint(fac.enabled):
		return _("{0} is closed for booking.").format(fac.facility_name)
	if not cint(fac.get(DAYS[day.weekday()])):
		return _("{0} is closed on that day of the week.").format(fac.facility_name)
	for row in fac.get("blocked_dates") or []:
		if getdate(row.from_date) <= day <= getdate(row.to_date or row.from_date):
			return row.reason or _("{0} can't be booked on that day.").format(fac.facility_name)
	return None


def grid(fac) -> list[tuple[int, int]]:
	start, end, step = minutes(fac.open_from), minutes(fac.open_to), cint(fac.slot_minutes)
	return [(m, m + step) for m in range(start, end - step + 1, step)]


def held(facility, day, exclude=None) -> list[tuple[int, int]]:
	rows = frappe.get_all("Facility Booking", filters={"facility": facility, "booking_date": day, "status": ["in", HOLDING], "name": ["!=", exclude or ""]},
	                      fields=["from_time", "to_time"])
	return [(minutes(r.from_time), minutes(r.to_time)) for r in rows]


def free_slots(facility, day) -> dict:
	"""The day's slots with how many bookings each still takes (FAC-03)."""
	fac = frappe.get_cached_doc("Facility", facility)
	day = getdate(day)
	reason = closed_reason(fac, day)
	if not reason and day < getdate(nowdate()):
		reason = _("That day has passed.")
	if not reason and cint(fac.days_ahead) and day > add_days(getdate(nowdate()), cint(fac.days_ahead)):
		reason = _("Bookings open {0} days ahead.").format(cint(fac.days_ahead))
	if reason:
		return {"date": str(day), "open": False, "reason": reason, "slots": []}
	taken = held(facility, day)
	now = now_datetime()
	slots = []
	for a, b in grid(fac):
		used = sum(1 for x, y in taken if x < b and y > a)
		past = day == now.date() and a <= now.hour * 60 + now.minute
		slots.append({"from": hhmm(a), "to": hhmm(b), "free": 0 if past else max(cint(fac.capacity) - used, 0)})
	return {"date": str(day), "open": True, "reason": None, "slots": slots}


def fee_of(fac, slots) -> float:
	return flt(flt(fac.fee) * (cint(slots) if fac.fee_per == "Slot" else 1), 2)


def card(fac) -> dict:
	"""A facility as the app shows it."""
	return {"id": fac.name, "name": fac.facility_name, "type": fac.facility_type, "description": fac.description, "opens": hhmm(minutes(fac.open_from)),
	        "closes": hhmm(minutes(fac.open_to)), "slot_minutes": cint(fac.slot_minutes), "max_slots": cint(fac.max_slots),
	        "days": [d for d in DAYS if cint(fac.get(d))], "max_guests": cint(fac.max_guests) or None, "needs_approval": bool(cint(fac.needs_approval)),
	        "owners_only": fac.who_may_book == OWNERS_ONLY, "days_ahead": cint(fac.days_ahead), "per_month": cint(fac.per_month) or None,
	        "fee": flt(fac.fee), "fee_per": fac.fee_per, "deposit": flt(fac.deposit), "free_cancel_hours": cint(fac.free_cancel_hours)}


def offered(society) -> list[dict]:
	if not is_on(society):
		return []
	names = frappe.get_all("Facility", filters={"society": society, "enabled": 1}, order_by="facility_name", pluck="name")
	return [card(frappe.get_cached_doc("Facility", n)) for n in names]


# ---------------------------------------------------------------- a new booking
def prepare(b):
	"""Fill and check a new booking against its facility's rules (FAC-02, 03). Called from the record's validate."""
	fac = frappe.get_cached_doc("Facility", b.facility)
	conn = frappe.db.get_value("Connection", b.connection, ["society", "property", "consumer_name"], as_dict=True)
	if not conn or conn.society != fac.society:
		frappe.throw(_("Choose an account of the facility's society."))
	require_on(fac.society)
	prop = conn.property and frappe.db.get_value("Property", conn.property, ["property_no", "block"], as_dict=True)
	b.society, b.property, b.consumer_name = fac.society, conn.property, conn.consumer_name
	b.house_no = (f"{prop.block}-{prop.property_no}" if prop.block else prop.property_no) if prop else None
	day = getdate(b.booking_date)
	found = free_slots(fac.name, day)
	if not found["open"]:
		frappe.throw(found["reason"])
	start, n = minutes(b.from_time), max(cint(b.slots), 1)
	if n > cint(fac.max_slots):
		frappe.throw(_("The longest booking of {0} is {1} slots.").format(fac.facility_name, cint(fac.max_slots)))
	wanted = [s for s in found["slots"] if start <= minutes(s["from"]) < start + n * cint(fac.slot_minutes)]
	if len(wanted) != n or minutes(wanted[0]["from"]) != start:
		frappe.throw(_("Choose slots inside the opening hours, {0} to {1}.").format(plain.clock(hhmm(minutes(fac.open_from))), plain.clock(hhmm(minutes(fac.open_to)))))
	if any(not s["free"] for s in wanted):
		frappe.throw(_("That time is already booked or has passed. Choose a free slot."))
	if cint(fac.max_guests) and cint(b.guests) > cint(fac.max_guests):
		frappe.throw(_("{0} takes at most {1} guests.").format(fac.facility_name, cint(fac.max_guests)))
	if cint(fac.per_month):
		first = day.replace(day=1)
		house = {"property": conn.property} if conn.property else {"connection": b.connection}
		made = frappe.db.count("Facility Booking", {**house, "facility": fac.name, "status": ["in", (*HOLDING, DONE)],
		                                              "booking_date": ["between", [first, add_days(add_days(first, 31).replace(day=1), -1)]]})
		if made >= cint(fac.per_month):
			frappe.throw(_("A house books {0} at most {1} times a month.").format(fac.facility_name, cint(fac.per_month)))
	b.slots, b.from_time, b.to_time = n, hhmm(start) + ":00", hhmm(start + n * cint(fac.slot_minutes)) + ":00"
	b.starts_on = get_datetime(f"{day} {b.from_time}")
	b.ends_on = get_datetime(f"{day} {b.to_time}")
	b.fee, b.deposit = fee_of(fac, n), flt(fac.deposit)
	b.status = REQUESTED if cint(fac.needs_approval) else APPROVED
	b.source = b.source if b.source in ("App", "Portal") else "Desk"
	if not b.booked_by_name:
		b.booked_by_name = frappe.db.get_value("Resident", b.resident, "full_name") if b.resident else frappe.utils.get_fullname(frappe.session.user)


def after_booked(b):
	if b.status == APPROVED:
		_charge(b)
		_tell(b, _("Your booking of {0} on {1}, {2} to {3}, is confirmed.").format(*_words(b)) + _money_words(b))
	elif b.source == "Desk":
		_tell(b, _("The office asked to book {0} for you on {1}, {2} to {3}. It is waiting for approval.").format(*_words(b)))


def book(facility, connection, booking_date, from_time, slots=1, guests=0, purpose=None, resident=None, source="Desk", app_id=None):
	"""A booking from the app or portal (the caller has checked the house is the resident's). The same app_id answers with the
	first booking."""
	fac = frappe.get_cached_doc("Facility", facility)
	if resident and fac.who_may_book == OWNERS_ONLY:
		prop = frappe.db.get_value("Connection", connection, "property")
		conns = frappe.get_all("Connection", filters={"property": prop}, pluck="name") if prop else [connection]
		if not frappe.db.exists("Resident House", {"resident": resident, "connection": ["in", conns], "status": "Linked", "role": "Owner"}):
			frappe.throw(_("Only the owner of the house books {0}.").format(fac.facility_name))
	b = frappe.get_doc({"doctype": "Facility Booking", "facility": facility, "connection": connection, "booking_date": booking_date, "from_time": from_time,
	                    "slots": slots, "guests": cint(guests), "purpose": cstr(purpose).strip()[:140] or None, "resident": resident, "source": source,
	                    "app_id": app_id})
	b.insert(ignore_permissions=True)
	return b


# ---------------------------------------------------------------- money
def _fee_charge(b, fee_type, amount, what):
	fee = frappe.get_doc({"doctype": "Fee Charge", "connection": b.connection, "fee_type": fee_type, "amount": amount, "posting_date": nowdate(),
	                      "source_type": "Facility Booking", "source_name": b.name, "remarks": what})
	fee.flags.ignore_permissions = True
	fee.insert()
	fee.submit()
	return fee.name


def _charge(b):
	fac = frappe.get_cached_doc("Facility", b.facility)
	words = _("{0} on {1}").format(fac.facility_name, plain.day(b.booking_date))
	values = {}
	if flt(b.fee) and not b.fee_charge:
		values["fee_charge"] = _fee_charge(b, fac.fee_type, flt(b.fee), _("Booking fee: {0}").format(words))
	if flt(b.deposit) and not b.deposit_charge:
		values["deposit_charge"] = _fee_charge(b, fac.deposit_fee_type or fac.fee_type, flt(b.deposit), _("Refundable deposit: {0}").format(words))
	if values:
		b.db_set(values)


def _take_off(b, field, why):
	name = b.get(field)
	if not name:
		return
	fee = frappe.get_doc("Fee Charge", name)
	if fee.docstatus == 1:
		fee.flags.reversal = {"reason_code": None, "remarks": why}
		fee.flags.ignore_permissions = True
		fee.cancel()


# ---------------------------------------------------------------- telling the house
def _words(b):
	return (frappe.db.get_value("Facility", b.facility, "facility_name"), plain.day(b.booking_date), plain.clock(b.from_time), plain.clock(b.to_time))


def _money_words(b) -> str:
	parts = []
	if flt(b.fee):
		parts.append(_("fee {0}").format(fmt_money(b.fee, currency="PKR")))
	if flt(b.deposit):
		parts.append(_("refundable deposit {0}").format(fmt_money(b.deposit, currency="PKR")))
	return (" " + _("Charged to your account: {0}.").format(", ".join(parts))) if parts else ""


def _tell(b, text):
	from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

	for r in resident_notices.residents_of(b.connection):
		resident_notices.notice(r, EVENT, None, text, reference=("Facility Booking", b.name), society=b.society, connection=b.connection)


# ---------------------------------------------------------------- the office's steps
def _desk(name):
	from utility_billing.utility_billing import access  # noqa: PLC0415

	b = frappe.get_doc("Facility Booking", name)
	access.check_society(b.society)
	b.check_permission("write")
	return b


def _set(b, status, reason=None, **more):
	b.flags.step = True
	b.update({"status": status, "decided_by": frappe.session.user if frappe.session.user != "Guest" else None, "decided_on": now_datetime(), **more})
	if reason is not None:
		b.reason = cstr(reason).strip()[:500] or None
	b.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def approve(name: str):
	b = _desk(name)
	if b.status != REQUESTED:
		frappe.throw(_("Only a requested booking is approved."))
	if any(not s["free"] for s in _others_free(b)):
		frappe.throw(_("That time has been taken since. Refuse this booking, or cancel the other one first."))
	_set(b, APPROVED)
	_charge(b)
	_tell(b, _("Your booking of {0} on {1}, {2} to {3}, is approved.").format(*_words(b)) + _money_words(b))
	return b.status


def _others_free(b) -> list[dict]:
	"""The booking's own slots, counted without the booking itself."""
	fac = frappe.get_cached_doc("Facility", b.facility)
	taken = held(b.facility, b.booking_date, exclude=b.name)
	a0, b0 = minutes(b.from_time), minutes(b.to_time)
	return [{"free": cint(fac.capacity) - sum(1 for x, y in taken if x < e and y > s)} for s, e in grid(fac) if a0 <= s < b0]


@frappe.whitelist(methods=["POST"])
def refuse(name: str, reason: str | None = None):
	b = _desk(name)
	if b.status != REQUESTED:
		frappe.throw(_("Only a requested booking is refused."))
	if not cstr(reason).strip():
		frappe.throw(_("Say why, for the resident."))
	_set(b, REFUSED, reason)
	_tell(b, _("Your booking of {0} on {1}, {2} to {3}, was not approved: {4}").format(*_words(b), b.reason))
	return b.status


def cancel_booking(b, reason=None, by_resident=False, refund_fee=None):
	"""FAC-05: a booking not yet used is cancelled. Inside the facility's free time the fee comes off; later it stays, unless the
	office decides otherwise. The deposit always comes off."""
	if b.status not in HOLDING:
		frappe.throw(_("This booking is already {0}.").format(_(b.status).lower()))
	if by_resident and get_datetime(b.starts_on) <= now_datetime():
		frappe.throw(_("The booking's time has started. Ask the office."))
	fac = frappe.get_cached_doc("Facility", b.facility)
	in_time = now_datetime() <= get_datetime(b.starts_on) - timedelta(hours=cint(fac.free_cancel_hours))
	back = in_time if refund_fee is None else bool(cint(refund_fee))
	why = _("Booking {0} cancelled").format(b.name)
	charged = bool(b.fee_charge)
	_take_off(b, "deposit_charge", why)
	if back:
		_take_off(b, "fee_charge", why)
	_set(b, CANCELLED, reason, fee_kept=1 if (charged and not back) else 0)
	text = _("Your booking of {0} on {1}, {2} to {3}, is cancelled.").format(*_words(b))
	if charged:
		text += " " + (_("The fee and deposit were taken off your account.") if back else _(
			"It was cancelled later than {0} hours before, so the fee stays. The deposit was taken off your account.").format(cint(fac.free_cancel_hours)))
	_tell(b, text)
	return b.status


@frappe.whitelist(methods=["POST"])
def cancel(name: str, reason: str | None = None, refund_fee: int | str | None = None):
	b = _desk(name)
	if not cstr(reason).strip():
		frappe.throw(_("Say why the booking is cancelled."))
	return cancel_booking(b, reason, refund_fee=None if refund_fee in (None, "") else refund_fee)


@frappe.whitelist(methods=["POST"])
def done(name: str, keep_deposit: int | str = 0, note: str | None = None):
	"""The booking was used: the deposit goes back, unless the office keeps it (for damage), with a note."""
	b = _desk(name)
	if b.status != APPROVED:
		frappe.throw(_("Only an approved booking is marked done."))
	if get_datetime(b.starts_on) > now_datetime():
		frappe.throw(_("The booking's time hasn't come yet."))
	keep = bool(cint(keep_deposit)) and bool(b.deposit_charge)
	if keep and not cstr(note).strip():
		frappe.throw(_("Say why the deposit is kept."))
	if not keep:
		_take_off(b, "deposit_charge", _("Booking {0} done: deposit returned").format(b.name))
	_set(b, DONE, note, deposit_kept=1 if keep else 0)
	if b.deposit_charge:
		_tell(b, (_("The deposit for {0} on {1} was kept: {2}").format(_words(b)[0], _words(b)[1], b.reason) if keep else
		          _("The deposit for {0} on {1} was taken off your account.").format(_words(b)[0], _words(b)[1])))
	return b.status


@frappe.whitelist()
def day(facility: str, date: str | None = None):
	"""The desk's view of a day: the free slots, for booking on a resident's behalf."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	fac = frappe.get_cached_doc("Facility", facility)
	access.check_society(fac.society)
	frappe.has_permission("Facility Booking", "read", throw=True)
	return {**free_slots(facility, date or nowdate()), "facility": card(fac)}


# ---------------------------------------------------------------- the app's view
def out(name) -> dict:
	b = frappe.db.get_value("Facility Booking", name, ["name", "facility", "booking_date", "from_time", "to_time", "slots", "guests", "purpose", "status",
	                                                    "fee", "deposit", "fee_kept", "deposit_kept", "reason", "house_no", "starts_on", "property", "connection"],
	                        as_dict=True)
	return {"id": b.name, "facility": b.facility, "facility_name": frappe.db.get_value("Facility", b.facility, "facility_name"), "date": str(b.booking_date),
	        "from": cstr(b.from_time)[:5].rjust(5, "0"), "to": cstr(b.to_time)[:5].rjust(5, "0"), "slots": cint(b.slots), "guests": cint(b.guests),
	        "purpose": b.purpose, "status": b.status, "fee": flt(b.fee), "deposit": flt(b.deposit), "fee_kept": bool(b.fee_kept),
	        "deposit_kept": bool(b.deposit_kept), "reason": b.reason, "house": b.property or b.connection, "house_no": b.house_no,
	        "can_cancel": b.status in HOLDING and get_datetime(b.starts_on) > now_datetime()}


# ---------------------------------------------------------------- nightly
def daily():
	"""A reminder the day before; a request nobody decided before its day is closed."""
	today = getdate(nowdate())
	for name in frappe.get_all("Facility Booking", filters={"status": APPROVED, "booking_date": add_days(today, 1), "reminded": 0}, pluck="name"):
		b = frappe.get_doc("Facility Booking", name)
		_tell(b, _("Reminder: you have {0} tomorrow, {2} to {3}.").format(*_words(b)))
		b.db_set("reminded", 1, update_modified=False)
	for name in frappe.get_all("Facility Booking", filters={"status": REQUESTED, "booking_date": ["<", today]}, pluck="name"):
		b = frappe.get_doc("Facility Booking", name)
		_set(b, REFUSED, _("Not decided before the day."))
		_tell(b, _("Your booking of {0} on {1} wasn't approved in time.").format(_words(b)[0], _words(b)[1]))
