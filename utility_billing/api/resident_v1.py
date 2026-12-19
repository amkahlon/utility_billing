# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The resident app's API, version 1 (increment 91; APP-01 to 15, SRV-01 to 04, NTF-03, SEC-01 to 08).

Sign-in without an SMS provider (user, 2026-12-03: "Yes, bill code + desk"): the bill's house code and a PIN, or a request the
complaint desk approves. After sign-in the phone sends its token in the X-Resident-Token header on every call. A resident sees
only the houses linked to them, checked on every call (SEC-01), and never changes a bill, reading, tariff or balance (SEC-06).
A request or complaint carries the phone's own ID, so one sent twice is recorded once (SEC-07).

Errors: PhoneRefused (403) refuses the whole phone (blocked, signed out, the society has no Resident App) with the reason;
Refused (417) a step (a wrong code or PIN, too many tries); anything missing is 417 with its message.
Changes stay backward compatible within v1; a breaking change gets resident_v2 beside it.
"""

import base64
import functools
import hashlib
import re
import time

import frappe
from frappe import _
from frappe.utils import add_months, cint, cstr, flt, get_datetime, getdate, now_datetime, nowdate

from utility_billing.api.field_v1 import PhoneRefused
from utility_billing.utility_billing import residents as R
from utility_billing.utility_billing import resident_notices as N
from utility_billing.utility_billing import urdu

VERSION = "1.11.0"
TOKEN_HEADER = "X-Resident-Token"
RATE_PER_MINUTE = 120
PHOTO_MAX = 5 * 1024 * 1024
BILL_MONTHS = 12


class UpdateRequired(frappe.ValidationError):
	"""M2 (v1.8.0): the phone's app is older than the oldest version this server allows (Phone App Settings, Resident App). The app
	sees HTTP 426 or exc_type "UpdateRequired", shows "Update the app" over everything, keeps the resident signed in and keeps its
	outbox waiting."""

	http_status_code = 426


def _refuse(message):
	frappe.throw(message, exc=PhoneRefused, title=_("Not allowed"))


def _version(text) -> tuple:
	""""1.16" -> (1, 16, 0): compared number by number, so 1.9 < 1.16 < 1.16.1."""
	parts = [int(x) for x in re.findall(r"\d+", cstr(text))[:3]]
	return tuple(parts + [0] * (3 - len(parts))) if parts else ()


def min_app_version() -> str:
	return cstr(frappe.get_cached_doc("Phone App Settings").get("resident_min_app_version")).strip()


def check_version(header=None):
	"""Refuse a call from an app older than the minimum. A call without X-App-Version (an older app that doesn't send it, the portal,
	a test) is never refused: the app also checks min_app_version from society_info itself."""
	if header is None:
		if getattr(frappe.local, "request", None) is None:
			return
		header = frappe.get_request_header("X-App-Version")
	have, need = _version(header), _version(min_app_version())
	if have and need and have < need:
		frappe.throw(_("This version of the app is too old. Update it from the Play Store to go on; you stay signed in."),
		             exc=UpdateRequired, title=_("Update the app"))


def _ok_module(society):
	refused = R.module_refusal(society)
	if refused:
		_refuse(refused)


def _rate_ok(key) -> bool:
	k = f"ums_resident_rate|{frappe.local.site}|{key}|{int(time.time() // 60)}"
	n = frappe.cache.incr(k)
	if n == 1:
		frappe.cache.expire(k, 70)
	return n <= RATE_PER_MINUTE


def _phone_of(token):
	if not cstr(token).strip():
		_refuse(_("Sign in first."))
	p = frappe.db.get_value("Resident Phone", {"token_hash": R.token_hash(token)}, ["name", "resident", "status", "society", "last_seen"], as_dict=True)
	if not p or p.status != R.ACTIVE:
		_refuse(_("This phone is signed out or blocked. Sign in again, or ask the society's office."))
	if frappe.db.get_value("Resident", p.resident, "status") != R.ACTIVE:
		_refuse(_("This app account is blocked or deleted. Ask the society's office."))
	return p


def endpoint(fn):
	"""A resident API method: POST only, the phone's token checked, refused when the account or phone is not active."""

	@functools.wraps(fn)
	def guarded(**kwargs):
		kwargs.pop("cmd", None)
		check_version()
		in_request = getattr(frappe.local, "request", None) is not None
		token = (frappe.get_request_header(TOKEN_HEADER) if in_request else None) or kwargs.get("resident_token")
		kwargs.pop("resident_token", None)
		phone = _phone_of(token)
		if not _rate_ok(phone.name):
			frappe.throw(_("Too many calls from this phone; it will try again shortly."))
		if not phone.last_seen or (now_datetime() - get_datetime(phone.last_seen)).total_seconds() > 300:
			frappe.db.set_value("Resident Phone", phone.name, "last_seen", now_datetime(), update_modified=False)
		return fn(phone, **kwargs)

	return frappe.whitelist(allow_guest=True, methods=["POST"])(guarded)


def guest(fn):
	"""A method used before sign-in: POST only, limited per phone ID."""

	@functools.wraps(fn)
	def limited(**kwargs):
		kwargs.pop("cmd", None)
		check_version()
		if not _rate_ok("guest:" + (cstr(kwargs.get("device_id")).strip() or cstr(getattr(frappe.local, "request_ip", "")))):
			frappe.throw(_("Too many tries from this phone; wait a minute."))
		return fn(**kwargs)

	return frappe.whitelist(allow_guest=True, methods=["POST"])(limited)


def as_system(fn, *args, **kwargs):
	"""Steps the resident's app takes on the office's records (a complaint registered, confirmed): run as the system, after the
	resident's own right to that record was checked."""
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		return fn(*args, **kwargs)
	finally:
		frappe.set_user(user)


# ---------------------------------------------------------------- the society (APP-01, 14)
def _society_card(society):
	s = frappe.db.get_value("Society", society, ["name", "society_name", "logo", "phone", "email", "address", "office_hours"], as_dict=True)
	# the logo as a path on this server: the app puts it after the address it reached the server on (found in the app's emulator run)
	return {"society": s.name, "name": s.society_name, "logo": s.logo or None, "phone": s.phone,
	        "email": s.email, "address": s.address, "office_hours": s.office_hours}


@guest
def society_info(society=None, device_id=None):
	"""The societies on this server that offer the resident app, or one of them: name, logo and the office's contacts."""
	names = [society] if society else frappe.get_all("Society", pluck="name")
	return {"api_version": VERSION, "min_app_version": min_app_version() or None,
	        "societies": [_society_card(s) for s in names if frappe.db.exists("Society", s) and not R.module_refusal(s)]}


@endpoint
def contacts(phone, society=None):
	"""APP-14: the office's address, hours and phone numbers, and each department's emergency number."""
	society = society or phone.society
	if society not in {h.society for h in R.houses_of(phone.resident)} | {phone.society}:
		raise frappe.PermissionError(_("Not your society."))
	deps = frappe.get_all("Complaint Department", filters={"society": society, "enabled": 1, "emergency_contact": ["is", "set"]},
	                      fields=["department_name", "emergency_contact"], order_by="department_name")
	return {**_society_card(society), "emergency": [{"department": d.department_name, "phone": d.emergency_contact} for d in deps]}


# ---------------------------------------------------------------- sign-in (APP-02, 03; SEC-03, 08)
def _houses_out(resident):
	rows = frappe.get_all("Resident House", filters={"resident": resident, "status": ["in", [R.LINKED, R.PENDING, R.REFUSED]]},
	                      fields=["name", "connection", "society", "property", "house_no", "block", "status", "role", "refuse_reason", "valid_until"],
	                      order_by="creation asc")
	today = getdate(nowdate())
	out = []
	for h in rows:
		if h.status == R.LINKED and h.valid_until and getdate(h.valid_until) < today:
			continue
		if h.property:
			h.house_no, h.block = frappe.db.get_value("Property", h.property, ["property_no", "block"]) or (h.house_no, h.block)
		out.append({"id": h.name, "house": h.property or h.connection, "house_no": h.house_no, "block": h.block, "society": h.society,
		            "society_name": frappe.db.get_value("Society", h.society, "society_name"), "status": h.status, "role": h.role,
		            "reason": h.refuse_reason if h.status == R.REFUSED else None})
	return out


def _signed_in(resident, conn, device_id, device_name, platform, app_version):
	phone, token = R.new_phone(resident, conn.society, device_id, device_name, platform, app_version)
	r = frappe.db.get_value("Resident", resident, ["name", "full_name", "mobile_no", "language"], as_dict=True)
	return {"token": token, "phone": phone, "resident": {"id": r.name, "name": r.full_name, "mobile": r.mobile_no, "language": r.language},
	        "houses": _houses_out(resident), "api_version": VERSION, "server_time": str(now_datetime())}


def _account_for(mobile, pin, conn=None):
	"""The existing account with this mobile number, when the PIN fits. A forgotten PIN is replaced when the bill's code was given
	for a house already linked to the account (the person holds that bill)."""
	mobile = R.clean_mobile(mobile)
	if not mobile:
		return None
	r = frappe.db.get_value("Resident", {"mobile_no": mobile, "status": ["!=", R.DELETED]}, ["name", "pin_hash", "status"], as_dict=True)
	if not r:
		return None
	if r.status == R.BLOCKED:
		_refuse(_("This app account is blocked. Ask the society's office."))
	R.refuse_if_locked(("pin", mobile))
	if R.pin_fits(r.pin_hash, pin):
		R.clear_tries("pin", mobile)
		return r.name
	if conn and frappe.db.exists("Resident House", {"resident": r.name, "connection": conn.name, "status": R.LINKED}):
		frappe.db.set_value("Resident", r.name, "pin_hash", R.hash_pin(R.check_pin_form(pin)))
		return r.name
	R.note_wrong("pin", mobile)
	frappe.throw(_("Wrong PIN for this mobile number. Try again, or link with the bill's code, or ask the office."), R.Refused)


def _account_of(reference_no):
	conn = R.connection_by_reference(reference_no)
	if not conn:
		frappe.throw(_("No account has this reference number. Check it on the bill."), R.Refused)
	_ok_module(conn.society)
	return conn


def _checked(reference_no, house_code, device_id):
	"""The account whose bill carries this code; wrong codes count towards the lock (SEC-03)."""
	R.refuse_if_locked(("device", device_id), ("account", cstr(reference_no)))
	conn = _account_of(reference_no)
	if not R.code_fits(conn.name, house_code):
		R.note_wrong("device", device_id)
		R.note_wrong("account", cstr(reference_no))
		frappe.throw(_("This code doesn't match the latest bill of this account. Check the code on the bill."), R.Refused)
	R.clear_tries("device", device_id)
	R.clear_tries("account", cstr(reference_no))
	return conn


def _holder_of(conn) -> str | None:
	return frappe.db.get_value("Consumer", conn.consumer, "consumer_name") if conn.consumer else None


@guest
def check_code(reference_no=None, house_code=None, device_id=None):
	"""The simpler sign-in (v1.4.6; user, 2026-12-05: "Yes, A, B and C"): before anything is typed, the app shows whose bill this
	is, so a wrong code is caught at once. Only what the bill itself prints: the house, the society, the account holder's name and
	the house's utilities."""
	conn = _checked(reference_no, house_code, device_id)
	house_no, block = (frappe.db.get_value("Property", conn.property, ["property_no", "block"]) if conn.property else None) or (None, None)
	conns = frappe.get_all("Connection", filters={"property": conn.property, "status": ["in", ["Active", "Disconnected"]]},
	                       pluck="utility", order_by="utility") if conn.property else [conn.utility]
	return {"house": ", ".join(x for x in (house_no, block) if x) or None, "house_no": house_no, "block": block, "society": conn.society,
	        "society_name": frappe.db.get_value("Society", conn.society, "society_name"), "account_holder": _holder_of(conn),
	        "accounts": sorted(set(conns) | {conn.utility}), "api_version": VERSION}


@guest
def link_with_code(reference_no=None, house_code=None, device_id=None, full_name=None, mobile_no=None, pin=None, device_name=None,
                   platform=None, app_version=None, agreed=None, resident_token=None):
	"""Link a house with the code on its bill (APP-02). Signed in already (resident_token): the house is added to the account.
	Otherwise the mobile number and PIN find an existing account, or a new account is made with the PIN given; its name is the one
	given, or else the account holder's (v1.4.6), which the resident may change in the app."""
	conn = _checked(reference_no, house_code, device_id)
	if resident_token:
		phone = _phone_of(resident_token)
		R.link(phone.resident, conn, R.BILL_CODE)
		return {"houses": _houses_out(phone.resident), "api_version": VERSION}
	resident = _account_for(mobile_no, pin, conn)
	if not resident:
		if not cint(agreed):
			frappe.throw(_("Agree to what the app collects first."))
		resident = R.new_resident(cstr(full_name).strip() or _holder_of(conn), mobile_no, pin, society=conn.society).name
	R.link(resident, conn, R.BILL_CODE)
	return _signed_in(resident, conn, device_id, device_name, platform, app_version)


def _resident_by_login(mobile, digits, pin):
	"""The account a login names: the registered mobile number, or the reference number of a house linked to the account. A reference
	number can be on several accounts (everyone linked to the house); the PIN says which."""
	candidates = []
	if mobile:
		candidates += frappe.get_all("Resident", filters={"mobile_no": mobile, "status": ["!=", R.DELETED]}, pluck="name")
	conn = R.connection_by_reference(digits)
	if conn:
		candidates += frappe.get_all("Resident House", filters={"connection": conn.name, "status": R.LINKED}, pluck="resident")
	for name in dict.fromkeys(candidates):
		r = frappe.db.get_value("Resident", name, ["name", "pin_hash", "status"], as_dict=True)
		if r and r.status != R.DELETED and R.pin_fits(r.pin_hash, pin):
			if r.status == R.BLOCKED:
				_refuse(_("This app account is blocked. Ask the society's office."))
			return r.name
	return None


@guest
def sign_in(login=None, pin=None, device_id=None, device_name=None, platform=None, app_version=None):
	"""Sign in without the bill, on this phone again or on any other (user, 2026-12-17: "user should be able to sign in with his
	registered username or ref no and PIN/password from any phone if he has already registered, dont make it too strict"): the
	registered mobile number, or the reference number of a house on the account, with the account's PIN. Five wrong tries lock that
	login and that phone for an hour; a phone new to the account tells the account's other phones (6.3)."""
	digits = "".join(ch for ch in cstr(login) if ch.isdigit())
	if not digits:
		frappe.throw(_("Enter your mobile number or the reference number on your bill."))
	if not cstr(pin).strip():
		frappe.throw(_("Enter your PIN."))
	key = R.clean_mobile(digits)
	device = cstr(device_id).strip() or None
	R.refuse_if_locked(("device", device), ("pin", key))
	resident = _resident_by_login(key, digits, cstr(pin).strip())
	if not resident:
		R.note_wrong("pin", key)
		if device:
			R.note_wrong("device", device)
		frappe.throw(_("This mobile number or reference number and PIN don't match an app account. Check them, or sign in with your bill."),
		             R.Refused)
	R.clear_tries("pin", key)
	if device:
		R.clear_tries("device", device)
	houses = R.houses_of(resident)
	society = houses[0].society if houses else frappe.db.get_value("Resident", resident, "society")
	_ok_module(society)
	return _signed_in(resident, frappe._dict(society=society), device_id, device_name, platform, app_version)


@guest
def ask_desk(reference_no=None, full_name=None, mobile_no=None, cnic_last4=None, pin=None, device_id=None, note=None, device_name=None,
             platform=None, app_version=None, agreed=None, resident_token=None):
	"""Without the bill (APP-03): the complaint desk checks the name and the CNIC's last four digits and approves or refuses
	(OFF-04). The phone is signed in to its account at once; the house shows as waiting until the desk decides."""
	conn = _account_of(reference_no)
	last4 = "".join(ch for ch in cstr(cnic_last4) if ch.isdigit())
	if len(last4) != 4:
		frappe.throw(_("Give the last four digits of the account holder's CNIC."))
	if resident_token:
		resident = _phone_of(resident_token).resident
	else:
		if not R.clean_mobile(mobile_no):
			frappe.throw(_("Give your mobile number, so the office can call you."))
		resident = _account_for(mobile_no, pin)
		if not resident:
			if not cint(agreed):
				frappe.throw(_("Agree to what the app collects first."))
			resident = R.new_resident(full_name, mobile_no, pin, society=conn.society).name
	house = R.link(resident, conn, R.DESK, status=R.PENDING, cnic_last4=last4, note=cstr(note).strip()[:500] or None)
	if frappe.db.get_value("Resident House", house, "status") == R.PENDING:
		R.desk_told_of_request(house)
	if resident_token:
		return {"houses": _houses_out(resident), "api_version": VERSION}
	return _signed_in(resident, conn, device_id, device_name, platform, app_version)


@endpoint
def houses(phone):
	"""The resident's houses: linked, waiting for the desk, or refused with the reason (request status)."""
	return {"houses": _houses_out(phone.resident), "api_version": VERSION}


@endpoint
def sign_out(phone):
	frappe.db.set_value("Resident Phone", phone.name, {"status": R.SIGNED_OUT, "token_hash": None, "push_token": None})
	return {"signed_out": True}


@endpoint
def delete_account(phone, pin=None):
	"""APP-15: the account is deleted from inside the app; the house's billing is untouched."""
	if not R.pin_fits(frappe.db.get_value("Resident", phone.resident, "pin_hash"), pin):
		frappe.throw(_("Enter your PIN to delete the account."), R.Refused)
	R.forget(phone.resident)
	return {"deleted": True}


@endpoint
def register_push(phone, push_token=None, platform=None):
	"""The phone's push address (it changes from time to time). One address belongs to one phone record (v1.4.5): a phone that
	signs in as another resident takes its address along, so it never gets the earlier resident's notices or two copies."""
	token = cstr(push_token).strip()[:400] or None
	if token:
		for other in frappe.get_all("Resident Phone", filters={"push_token": token, "name": ["!=", phone.name]}, pluck="name"):
			frappe.db.set_value("Resident Phone", other, "push_token", None, update_modified=False)
	frappe.db.set_value("Resident Phone", phone.name, {"push_token": token, "platform": cstr(platform)[:40] or None})
	return {"ok": True}


# ---------------------------------------------------------------- home, bills, payments (APP-05 to 07, 11)
def _house_conns(phone, house):
	mine = R.my_property_connections(phone.resident)
	if house not in mine:
		raise frappe.PermissionError(_("This house isn't linked to your app account."))
	for c in mine[house]:
		_ok_module(frappe.db.get_value("Connection", c, "society"))
	return mine[house]


def _combined_of(conns):
	"""The billing account the house's accounts are billed together under, when the society (or the account) makes one combined bill
	(increment 22): the active one holding most of the house's accounts. None when they are billed separately."""
	from utility_billing.utility_billing import billaccounts  # noqa: PLC0415

	found = {}
	for c in conns:
		ba = billaccounts.account_of_connection(c)
		if ba and billaccounts.is_combined(ba):
			found[ba] = found.get(ba, 0) + 1
	return max(found, key=found.get) if found else None


def _combined_card(ba):
	"""APP-05 for a house billed together (user, 2026-12-04: "Most of the societies issue a single bill for all utilities ... it
	should be aligned with the society bill"): one monthly bill with a line per service, the total, and the last payment."""
	from utility_billing.utility_billing import account, bill_print, billaccounts  # noqa: PLC0415

	members = billaccounts.members(ba)
	owed = sum(flt(account.balance(c)) for c in members)
	due = account.payable_now(ba)  # v1.7: what is payable now, the desk's and the channels' figure
	cb = frappe.db.get_value("Combined Bill", {"billing_account": ba}, ["name", "billing_month", "due_date", "payable_within_due", "payable_after_due"],
	                         as_dict=True, order_by="billing_month desc")
	lines = []
	if cb:
		for it in frappe.get_all("Combined Bill Item", filters={"parent": cb.name, "parenttype": "Combined Bill"}, fields=["utility", "payable_within_due"],
		                         order_by="idx"):
			lines.append({"item": _(it.utility or "") or _("Charges"), "item_ur": urdu.ur(it.utility or "Charges"), "amount": flt(it.payable_within_due)})
	paid = frappe.db.get_value("Payment Receipt", {"connection": ["in", members or ["-"]], "docstatus": 1}, ["name", "payment_date", "amount"],
	                           as_dict=True, order_by="payment_date desc, creation desc")
	b = frappe.db.get_value("Billing Account", ba, ["account_no", "status"], as_dict=True)
	return {"account": ba, "utility": _("Monthly bill"), "utility_ur": urdu.ur("Monthly bill"), "reference_no": b.account_no, "status": b.status, "owed_now": max(owed, 0),
	        "bill": {"id": cb.name, "month": str(cb.billing_month), "due_date": str(cb.due_date or ""), "payable_by_due_date": flt(cb.payable_within_due),
	                 "payable_after_due_date": flt(cb.payable_after_due), "payable_today": due,
	                 "paid": due <= 0} if cb else None,
	        "due_now": _due_now(due, bill_print.payable_on(cb) if cb else 0, False, 0),
	        "lines": lines,
	        "last_payment": {"receipt": paid.name, "date": str(paid.payment_date), "amount": flt(paid.amount)} if paid else None}


def _due_now(due, printed, on_plan, down_payment) -> dict:
	"""1.7.0: what is payable now and why it differs from the bill's printed amount, for the home screen. `why`: "nothing" (nothing
	to pay), "bill" (the bill's amount for today), "plan" (an installment plan: the bill's payable, the rest isn't due yet),
	"changed" (charges or payments since the bill was made). `down_payment`: a plan's down payment waiting to be paid, or 0."""
	why = "nothing" if due <= 0 else "bill" if abs(due - flt(printed)) < 0.005 else "plan" if on_plan else "changed"
	return {"amount": due, "why": why, "down_payment": flt(down_payment)}


def _latest_bill(connection):
	return frappe.db.get_value("Utility Bill", {"connection": connection, "docstatus": 1, "status": ["!=", "Superseded"]},
	                           ["name", "billing_month", "issue_date", "due_date", "payable_within_due", "payable_after_due", "outstanding_amount", "utility"],
	                           as_dict=True, order_by="billing_month desc, issue_date desc")


@endpoint
def home(phone, house=None):
	"""APP-05: for each account of the house, the current bill, due date, what is payable now and after the due date, paid or not,
	and the last payment. Since 1.7.0 `payable_today` and `paid` follow what is payable now on the account (`due_now`), not the
	bill's printed amount."""
	from utility_billing.utility_billing import account, bill_print, plans  # noqa: PLC0415

	out = []
	for c in _house_conns(phone, house):
		conn = frappe.db.get_value("Connection", c, ["name", "utility", "reference_no", "status"], as_dict=True)
		bill = _latest_bill(c)
		owed = flt(account.balance(c))
		due = account.payable_now(c)
		paid = frappe.db.get_value("Payment Receipt", {"connection": c, "docstatus": 1}, ["name", "payment_date", "amount"], as_dict=True,
		                           order_by="payment_date desc, creation desc")
		out.append({"account": c, "utility": conn.utility, "utility_ur": urdu.ur(conn.utility), "reference_no": conn.reference_no, "status": conn.status, "owed_now": max(owed, 0),
		            "bill": {"id": bill.name, "month": str(bill.billing_month), "due_date": str(bill.due_date or ""),
		                     "payable_by_due_date": flt(bill.payable_within_due), "payable_after_due_date": flt(bill.payable_after_due),
		                     "payable_today": due, "paid": due <= 0} if bill else None,
		            "due_now": _due_now(due, bill_print.payable_on(bill) if bill else 0, bool(plans.active_plan(c)), account.pending_down_payment(c)),
		            "last_payment": {"receipt": paid.name, "date": str(paid.payment_date), "amount": flt(paid.amount)} if paid else None})
	conns = [a["account"] for a in out]
	ba = _combined_of(conns)
	combined = _combined_card(ba) if ba else None
	outage = None
	prop = frappe.db.get_value("Connection", out[0]["account"], "property") if out else None
	if prop:
		from utility_billing.utility_billing import outages  # noqa: PLC0415

		outage = outages.known(prop)
	return {"house": house, "accounts": out, "combined": combined, "outage": outage, "server_time": str(now_datetime())}


def _my_billing_account(phone, ba):
	"""A billing account whose services include a house of the resident's (SEC-01)."""
	from utility_billing.utility_billing import billaccounts  # noqa: PLC0415

	if not ba or not frappe.db.exists("Billing Account", ba) or not set(billaccounts.members(ba)) & R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This bill isn't one of your houses'."))
	_ok_module(frappe.db.get_value("Billing Account", ba, "society"))
	return ba


def _my_combined(phone, bill):
	cb = frappe.db.get_value("Combined Bill", bill, ["name", "billing_account", "society"], as_dict=True)
	if not cb:
		raise frappe.PermissionError(_("This bill isn't one of your houses'."))
	_my_billing_account(phone, cb.billing_account)
	return cb


def _my_bill(phone, bill):
	b = frappe.db.get_value("Utility Bill", bill, ["name", "connection", "docstatus", "status", "society"], as_dict=True)
	if not b or b.docstatus != 1 or b.connection not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This bill isn't one of your houses'."))
	_ok_module(b.society)
	return b


@endpoint
def bills(phone, account=None):
	"""APP-06: the account's bills of the last 12 months; for a billing account (a house billed together), its monthly bills."""
	if frappe.db.exists("Billing Account", account) and not frappe.db.exists("Connection", account):
		_my_billing_account(phone, account)
		since = add_months(getdate(nowdate()), -BILL_MONTHS)
		rows = frappe.get_all("Combined Bill", filters={"billing_account": account, "billing_month": [">=", since]},
		                      fields=["name", "billing_month", "issue_date", "due_date", "payable_within_due", "payable_after_due"], order_by="billing_month desc")
		return {"bills": [{"id": r.name, "month": str(r.billing_month), "issued": str(r.issue_date or ""), "due_date": str(r.due_date or ""),
		                   "payable_by_due_date": flt(r.payable_within_due), "payable_after_due_date": flt(r.payable_after_due)} for r in rows]}
	if account not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This house isn't linked to your app account."))
	since = add_months(getdate(nowdate()), -BILL_MONTHS)
	rows = frappe.get_all("Utility Bill", filters={"connection": account, "docstatus": 1, "billing_month": [">=", since], "status": ["!=", "Superseded"]},
	                      fields=["name", "billing_month", "issue_date", "due_date", "payable_within_due", "payable_after_due"], order_by="billing_month desc")
	return {"bills": [{"id": r.name, "month": str(r.billing_month), "issued": str(r.issue_date or ""), "due_date": str(r.due_date or ""),
	                   "payable_by_due_date": flt(r.payable_within_due), "payable_after_due_date": flt(r.payable_after_due)} for r in rows]}


@endpoint
def bill_pdf(phone, bill=None):
	"""APP-06: the bill as issued (the same PDF the office prints), as base64; its opening is recorded."""
	from utility_billing.utility_billing import bill_print  # noqa: PLC0415

	if frappe.db.exists("Combined Bill", bill):  # one monthly bill for the house, as the society prints it (increment 22)
		from utility_billing import pdf as ubpdf  # noqa: PLC0415
		from utility_billing.utility_billing import billaccounts  # noqa: PLC0415

		cb = _my_combined(phone, bill)
		for item in frappe.get_all("Combined Bill Item", filters={"parent": cb.name, "parenttype": "Combined Bill"}, pluck="utility_bill"):
			N.bill_opened(phone.resident, item)
		def make():
			html = '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>' + billaccounts.combined_html(cb.name) + "</body></html>"
			return ubpdf.render(html, options=dict(bill_print.PDF_OPTIONS))

		parts = [("Combined Bill", cb.name), ("Society", frappe.db.get_value("Combined Bill", cb.name, "society"))]
		for item in frappe.get_all("Combined Bill Item", filters={"parent": cb.name, "parenttype": "Combined Bill"}, pluck="utility_bill"):
			parts += bill_print.bill_parts(item)
		posted = frappe.db.get_value("Combined Bill", cb.name, "docstatus") == 1
		content = bill_print.kept_pdf(cb.name, parts, make) if posted else make()
		return {"bill": cb.name, "file_name": f"{cb.name}.pdf", "content_b64": base64.b64encode(content).decode()}
	b = _my_bill(phone, bill)
	N.bill_opened(phone.resident, b.name)
	make = lambda: bill_print.pdf_of([b.name])  # noqa: E731
	posted = frappe.db.get_value("Utility Bill", b.name, "docstatus") == 1
	content = bill_print.kept_pdf(b.name, bill_print.bill_parts(b.name), make) if posted else make()
	return {"bill": b.name, "file_name": f"{b.name}.pdf", "content_b64": base64.b64encode(content).decode()}


@endpoint
def receipts(phone, account=None):
	"""The receipts of the last 12 months: of an account, or of a billing account's services (a house billed together), newest first."""
	if frappe.db.exists("Billing Account", account) and not frappe.db.exists("Connection", account):
		from utility_billing.utility_billing import billaccounts  # noqa: PLC0415

		conns = billaccounts.members(_my_billing_account(phone, account))  # found missing in the app's retest, 2026-12-04
	elif account in R.visible_connections(phone.resident):
		conns = [account]
	else:
		raise frappe.PermissionError(_("This house isn't linked to your app account."))
	since = add_months(getdate(nowdate()), -BILL_MONTHS)
	rows = frappe.get_all("Payment Receipt", filters={"connection": ["in", conns or ["-"]], "docstatus": 1, "payment_date": [">=", since]},
	                      fields=["name", "payment_date", "amount", "mode"], order_by="payment_date desc")
	return {"receipts": [{"id": r.name, "date": str(r.payment_date), "amount": flt(r.amount), "channel": _(r.mode or "")} for r in rows]}


@endpoint
def receipt_pdf(phone, receipt=None):
	from utility_billing import pdf as ubpdf  # noqa: PLC0415
	from utility_billing.utility_billing import account_print  # noqa: PLC0415

	r = frappe.db.get_value("Payment Receipt", receipt, ["name", "connection", "docstatus"], as_dict=True)
	if not r or r.docstatus != 1 or r.connection not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This receipt isn't one of your houses'."))
	html = account_print.wrap(account_print.receipt_html(r.name), r.name)
	return {"receipt": r.name, "file_name": f"{r.name}.pdf", "content_b64": base64.b64encode(ubpdf.render(html, options=dict(account_print.RECEIPT_PDF))).decode()}


@endpoint
def pay_info(phone, bill=None):
	"""APP-07: the payment QR with the amount payable today (QR-03), the reference number to copy, and the society's channels.
	Since 1.7.0 `amount_today` is what is payable now on the account (the desk's and the channels' figure), not the bill's printed
	amount: a fee since the bill, a payment or an installment plan changes it. `down_payment` as in `pay_options`."""
	from utility_billing.utility_billing import account, bill_print, emvqr  # noqa: PLC0415

	if frappe.db.exists("Combined Bill", bill):  # paid against the billing account's number and shared over its services (increment 22)
		cb = _my_combined(phone, bill)
		doc = frappe.get_doc("Combined Bill", cb.name)
		ref = frappe.db.get_value("Billing Account", doc.billing_account, "account_no")
	else:
		b = _my_bill(phone, bill)
		doc = frappe.get_doc("Utility Bill", b.name)
		ref = frappe.db.get_value("Connection", doc.connection, "reference_no")
	soc = frappe.get_cached_doc("Society", doc.society)
	today = account.payable_now(doc.billing_account if doc.doctype == "Combined Bill" else doc.connection)
	down = account.pending_down_payment(doc.connection) if doc.doctype == "Utility Bill" else 0
	qr = ref
	if today <= 0:
		pass  # nothing to pay: the QR is the reference number alone, never an amount
	elif soc.get("qr_content") == "Bank or wallet merchant QR" and (soc.get("merchant_qr") or "").strip():
		qr = emvqr.for_bill(soc.merchant_qr, today, ref)
	elif soc.get("qr_content") == "Payment link":
		qr = bill_print.qr_text(soc, frappe._dict(doc.as_dict(), payable_within_due=today), ref)
	channels = [{"bank": a.bank_name, "title": a.account_title, "account": a.account_number or a.iban, "channel": a.biller_channel,
	             "biller_code": a.biller_code} for a in (soc.get("bank_accounts") or []) if a.print_on_bill]
	return {"bill": doc.name, "reference_no": ref, "amount_today": today, "down_payment": down, "due_date": str(doc.due_date or ""), "qr": qr, "qr_kind": soc.get("qr_content") or "Reference number",
	        "channels": channels, "instructions": soc.get("payment_instructions")}


@endpoint
def outages(phone, house=None):
	"""APP-11: current and planned outages on the house."""
	conns = _house_conns(phone, house)
	prop = frappe.db.get_value("Connection", conns[0], "property") if conns else None
	if not prop:
		return {"outages": []}
	rows = frappe.db.sql("""select distinct o.name, o.status, o.planned, o.cause, o.starts_on, o.expected_restoration, o.utility from `tabOutage` o
	                        join `tabOutage House` h on h.parent = o.name where h.property = %s and o.status in ('Active', 'Planned')
	                        order by o.starts_on""", prop, as_dict=True)
	return {"outages": [{"id": r.name, "status": r.status, "planned": cint(r.planned), "cause": r.cause, "utility": r.utility, "utility_ur": urdu.ur(r.utility),
	                     "since": str(r.starts_on or ""),
	                     "expected": str(r.expected_restoration or "")} for r in rows]}


# ---------------------------------------------------------------- complaints (APP-09, 10)
@endpoint
def complaint_types(phone, house=None):
	"""The departments and complaint types of the house's society that are switched on (any utility or society service), in the
	order they were set up, "Other" last."""
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	conns = _house_conns(phone, house)
	society = frappe.db.get_value("Connection", conns[0], "society")
	deps = frappe.get_all("Complaint Department", filters={"society": society, "enabled": 1}, fields=["name", "department_name", "department_name_ur"],
	                      order_by="department_name")
	out = []
	for d in deps:
		types = frappe.get_all("Complaint Type", filters={"department": d.name, "enabled": 1},
		                       fields=["name", "type_name", "type_name_ur", "common_area", "safety_advice", "priority", "outage_related"], order_by="creation asc")
		types.sort(key=lambda t: t.type_name == complaints.OTHER)  # "Other" last in every department (user, 2026-12-04)
		if types:
			out.append({"id": d.name, "name": d.department_name, "name_ur": d.department_name_ur,
			            "types": [{"id": t.name, "name": t.type_name, "name_ur": t.type_name_ur, "common_area": cint(t.common_area),
			                       "needs_note": t.type_name == complaints.OTHER, "outage_related": cint(t.outage_related),
			                       "safety_advice": t.safety_advice if t.priority == "Emergency" else None} for t in types]})
	from utility_billing.utility_billing import outages  # noqa: PLC0415

	# 1.11.0: the fault already known for this house, so the app can say so before a "no supply" complaint is sent
	return {"departments": out, "outage": outages.known(frappe.db.get_value("Connection", conns[0], "property"))}


def _photo(content_b64, name, doctype, docname):
	if not content_b64:
		return None
	content = base64.b64decode(content_b64)
	if len(content) > PHOTO_MAX or not (content[:3] == b"\xff\xd8\xff" or content[:8] == b"\x89PNG\r\n\x1a\n"):
		frappe.throw(_("Send a JPEG or PNG photo of at most 5 MB."))
	f = frappe.get_doc({"doctype": "File", "file_name": f"{name}-{hashlib.sha256(content).hexdigest()[:8]}.{'png' if content[:2] == b'\x89P' else 'jpg'}",
	                    "attached_to_doctype": doctype, "attached_to_name": docname, "is_private": 1, "content": content})
	f.insert(ignore_permissions=True)
	return f.file_url


@endpoint
def new_complaint(phone, house=None, complaint_type=None, note=None, photo_b64=None, latitude=None, longitude=None, location_note=None,
                  app_id=None, common_area=0):
	"""Register a complaint from the app, for the house or a common area of its society (APP-09). The same app_id again answers
	with the first complaint (SEC-07)."""
	app_id = cstr(app_id).strip()[:64]
	if len(app_id) < 8:
		frappe.throw(_("Send the complaint's own ID from the phone."))
	done = frappe.db.get_value("Complaint", {"app_complaint_id": app_id, "resident": phone.resident}, "name")
	if done:
		return {**_complaint_out(done), "duplicate": True}
	conns = _house_conns(phone, house)
	t = frappe.db.get_value("Complaint Type", complaint_type, ["name", "society", "department", "common_area", "enabled"], as_dict=True)
	society = frappe.db.get_value("Connection", conns[0], "society")
	if not t or not cint(t.enabled) or t.society != society:
		frappe.throw(_("Choose a complaint type of your society."))
	common = cint(common_area) and cint(t.common_area)
	conn = None
	if not common:
		dep_utility = frappe.db.get_value("Complaint Department", t.department, "utility")
		conn = next((c for c in conns if frappe.db.get_value("Connection", c, "utility") == dep_utility), conns[0])
	values = {"doctype": "Complaint", "complaint_type": t.name, "society": society, "source": "App", "resident": phone.resident, "app_complaint_id": app_id,
	          "description": cstr(note).strip()[:2000] or None, "location_note": cstr(location_note).strip()[:140] or None,
	          "latitude": flt(latitude) or None, "longitude": flt(longitude) or None, "reporter_name": frappe.db.get_value("Resident", phone.resident, "full_name"),
	          "reporter_mobile": frappe.db.get_value("Resident", phone.resident, "mobile_no")}
	if conn:
		values["connection"] = conn
	if common and not values["location_note"] and not values["latitude"]:
		frappe.throw(_("Say where it is, or drop a pin on the map."))
	c = as_system(lambda: frappe.get_doc(values).insert())
	if photo_b64:
		url = _photo(photo_b64, c.name, "Complaint", c.name)
		frappe.db.set_value("Complaint", c.name, "photo", url, update_modified=False)
	return _complaint_out(c.name)


def _complaint_out(name):
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	c = frappe.db.get_value("Complaint", name, ["name", "status", "type_name", "department_name", "due_by", "registered_on", "rating", "house_no",
	                                             "location_note", "outage", "closed_reason", "property"], as_dict=True)
	outage_text = None
	if c.outage and c.status in complaints.WORKABLE:  # 1.11.0: in place of "a team will come by": the fault is known, and when supply is expected
		from utility_billing.utility_billing import outages  # noqa: PLC0415

		outage_text = (outages.known(c.property) or {}).get("text")
	return {"id": c.name, "status": c.status, "type": c.type_name, "department": c.department_name, "expected_by": str(c.due_by or ""),
	        "registered_on": str(c.registered_on or ""), "rating": cint(c.rating) or None, "where": c.house_no or c.location_note,
	        "outage": c.outage, "outage_text": outage_text, "history": complaints.public_timeline(c.name),
	        "can_confirm": c.status == complaints.RESOLVED, "can_reopen": _may_reopen(c)}


def _may_reopen(c) -> bool:
	"""From the app: while resolved, and after an automatic close, but not once the resident confirmed and rated the fix (user,
	2026-12-04: "No, not after rating"). The office can still reopen it."""
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	return c.status == complaints.RESOLVED or (c.status == complaints.CLOSED and c.closed_reason != complaints.CONFIRMED_BY_RESIDENT)


def _my_complaint(phone, name):
	c = frappe.db.get_value("Complaint", name, ["name", "resident", "connection", "society"], as_dict=True)
	if not c or not (c.resident == phone.resident or (c.connection and c.connection in R.visible_connections(phone.resident))):
		raise frappe.PermissionError(_("This complaint isn't yours."))
	_ok_module(c.society)
	return c


@endpoint
def complaints(phone):
	"""The resident's complaints and those of their houses, newest first."""
	conns = list(R.visible_connections(phone.resident)) or ["-"]
	names = set(frappe.get_all("Complaint", filters={"resident": phone.resident}, pluck="name"))
	names |= set(frappe.get_all("Complaint", filters={"connection": ["in", conns], "registered_on": [">=", add_months(getdate(nowdate()), -12)]}, pluck="name"))
	rows = sorted(names, key=lambda n: frappe.db.get_value("Complaint", n, "registered_on") or now_datetime(), reverse=True)
	return {"complaints": [_complaint_out(n) for n in rows[:200]]}


@endpoint
def complaint(phone, name=None):
	_my_complaint(phone, name)
	return _complaint_out(name)


@endpoint
def confirm(phone, name=None, rating=None, note=None):
	"""APP-10: the resident confirms the fix and rates it."""
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	_my_complaint(phone, name)
	as_system(complaints.confirm, name, rating=rating, note=note)
	return _complaint_out(name)


@endpoint
def not_fixed(phone, name=None, reason=None):
	"""APP-10: "Not fixed" reopens the complaint."""
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	_my_complaint(phone, name)
	if not _may_reopen(frappe.db.get_value("Complaint", name, ["status", "closed_reason"], as_dict=True)):
		frappe.throw(_("You confirmed this complaint was fixed. If there is a new problem, report it as a new complaint."), R.Refused)
	as_system(complaints.reopen, name, reason=cstr(reason).strip() or _("The resident says it isn't fixed."))
	return _complaint_out(name)


# ---------------------------------------------------------------- services (SRV-01 to 04, 06)
@endpoint
def services(phone, house=None):
	"""SRV-01, 02: the request types the society has switched on, with the documents each needs."""
	conns = _house_conns(phone, house)
	society = frappe.db.get_value("Connection", conns[0], "society")
	types = frappe.get_all("Service Request Type", filters={"society": society, "enabled": 1}, fields=["name", "type_name", "kind", "description", "days_allowed"],
	                       order_by="type_name")
	out = []
	for t in types:
		docs = frappe.get_all("Service Document Template", filters={"parent": t.name, "parenttype": "Service Request Type"},
		                      fields=["document_name", "mandatory"], order_by="idx")
		out.append({"id": t.name, "name": t.type_name, "kind": t.kind, "about": t.description, "days": cint(t.days_allowed),
		            "documents": [{"name": d.document_name, "required": cint(d.mandatory)} for d in docs]})
	return {"services": out}


def _request_out(name):
	sr = frappe.get_doc("Service Request", name)
	steps = [{"step": s.step_name, "status": s.status, "who": _(s.role) if s.role else None, "done_on": str(s.done_on or ""),
	          "remarks": s.remarks if s.status in ("Done", "Rejected") else None, "current": s.idx == cint(sr.current_step)} for s in sr.steps]
	todo = []
	if cint(sr.get("info_requested")):
		todo.append({"kind": "answer", "question": sr.get("info_question")})
	for d in sr.get("documents") or []:
		if cint(d.mandatory) and not d.file:
			todo.append({"kind": "document", "document": d.document_name})
	return {"id": sr.name, "type": frappe.get_cached_value("Service Request Type", sr.request_type, "type_name") or sr.kind, "status": sr.status,
	        "requested_on": str(sr.requested_on or ""), "steps": steps, "to_do": todo, "result": sr.result_note}


def _my_request(phone, name):
	sr = frappe.db.get_value("Service Request", name, ["name", "resident", "connection", "society"], as_dict=True)
	if not sr or not (sr.resident == phone.resident or (sr.connection and sr.connection in R.visible_connections(phone.resident))):
		raise frappe.PermissionError(_("This request isn't yours."))
	_ok_module(sr.society)
	return sr


@endpoint
def new_request(phone, house=None, request_type=None, account=None, note=None, documents=None, app_id=None, **fields):
	"""Apply for a service (APP-08, SRV-02): the request type, the account, a note and photos of the documents ([{name, photo_b64}]).
	The request then goes through its steps at the office; nothing changes until the office approves (SRV-06)."""
	app_id = cstr(app_id).strip()[:64]
	if len(app_id) < 8:
		frappe.throw(_("Send the request's own ID from the phone."))
	done = frappe.db.get_value("Service Request", {"app_request_id": app_id, "resident": phone.resident}, "name")
	if done:
		return {**_request_out(done), "duplicate": True}
	conns = _house_conns(phone, house)
	account = account if account in conns else conns[0]
	society = frappe.db.get_value("Connection", account, "society")
	t = frappe.db.get_value("Service Request Type", request_type, ["name", "society", "enabled"], as_dict=True)
	if not t or t.society != society or not cint(t.enabled):
		frappe.throw(_("Choose a service your society offers."))
	# the few details the office needs as data (user, 2026-12-04: "only mandatory details"); the rest of the form goes in the note
	allowed = {"effective_date", "disconnection_reason", "new_mobile", "new_email", "new_address", "new_load_kw", "phase", "meter_reason",
	           "new_holder_name", "new_holder_cnic", "solar_kw", "split_portion", "new_use", "expires_on"}
	merge_ref = "".join(ch for ch in cstr(fields.pop("merge_reference", "")) if ch.isdigit())
	if merge_ref:  # the other account to merge, by its reference number from its bill
		other = frappe.db.get_value("Connection", {"reference_no": merge_ref, "society": frappe.db.get_value("Connection", account, "society")}, "name")
		if not other:
			frappe.throw(_("No account of your society has the reference number {0}.").format(merge_ref))
		fields["merge_into"] = other
		allowed.add("merge_into")
	values = {"doctype": "Service Request", "request_type": t.name, "connection": account, "society": society, "resident": phone.resident,
	          "app_request_id": app_id, "description": cstr(note).strip()[:2000] or None, **{k: v for k, v in fields.items() if k in allowed}}
	if not values.get("property"):
		values["property"] = frappe.db.get_value("Connection", account, "property")  # the house the request is for
	sr = as_system(lambda: frappe.get_doc(values).insert())
	_attach_documents(sr.name, documents)
	return _request_out(sr.name)


def _attach_documents(name, documents):
	docs = frappe.parse_json(documents) if isinstance(documents, str) else (documents or [])
	if not docs:
		return
	sr = frappe.get_doc("Service Request", name)
	for d in docs[:20]:
		url = _photo(d.get("photo_b64"), f"{name}-doc", "Service Request", name)
		row = next((r for r in sr.documents if r.document_name == d.get("name") and not r.file), None)
		if row:
			row.file = url
		else:
			sr.append("documents", {"document_name": cstr(d.get("name"))[:140] or _("Document"), "file": url})
	sr.flags.ignore_permissions = True
	as_system(sr.save)


@endpoint
def requests(phone):
	conns = list(R.visible_connections(phone.resident)) or ["-"]
	names = set(frappe.get_all("Service Request", filters={"resident": phone.resident}, pluck="name"))
	names |= set(frappe.get_all("Service Request", filters={"connection": ["in", conns], "requested_on": [">=", add_months(getdate(nowdate()), -12)]}, pluck="name"))
	return {"requests": [_request_out(n) for n in sorted(names, reverse=True)[:200]]}


@endpoint
def request(phone, name=None):
	_my_request(phone, name)
	return _request_out(name)


@endpoint
def answer_request(phone, name=None, answer=None, documents=None, app_id=None):
	"""SRV-04: the resident answers the office's question, with a note and photos; the office is told. With the phone's own app_id
	the same answer sent again counts once, so it can wait in the app's offline queue."""
	from utility_billing.utility_billing import servicereq  # noqa: PLC0415

	_my_request(phone, name)
	app_id = cstr(app_id).strip()[:64]
	if app_id and frappe.db.get_value("Service Request", name, "info_answer_id") == app_id:
		return {**_request_out(name), "duplicate": True}
	if not cstr(answer).strip() and not documents:
		frappe.throw(_("Write your answer or add a photo."))
	_attach_documents(name, documents)
	as_system(servicereq.answered, name, cstr(answer).strip())
	if app_id:
		frappe.db.set_value("Service Request", name, "info_answer_id", app_id, update_modified=False)
	return _request_out(name)


# ---------------------------------------------------------------- notices and profile (APP-12, 13; NTF-03, 05)
@endpoint
def notices(phone, before=None):
	"""Every notice, newest first, with unread ones marked (NTF-03)."""
	filters = {"resident": phone.resident}
	if before:
		filters["creation"] = ["<", before]
	rows = frappe.get_all("Resident Notice", filters=filters, fields=["name", "creation", "event", "title", "body", "reference_doctype", "reference_name", "read_on"],
	                      order_by="creation desc", limit=50)
	unread = frappe.db.count("Resident Notice", {"resident": phone.resident, "read_on": ["is", "not set"]})
	return {"unread": unread, "notices": [{"id": r.name, "at": str(r.creation), "kind": r.event, "title": r.title, "text": r.body,
	                                       "about": {"doctype": r.reference_doctype, "name": r.reference_name} if r.reference_doctype else None,
	                                       "read": bool(r.read_on)} for r in rows]}


@endpoint
def notice_read(phone, notice=None):
	N.mark_read(phone.resident, notice)
	return {"ok": True}


def _profile_of(phone):
	r = frappe.db.get_value("Resident", phone.resident, ["name", "full_name", "mobile_no", "language", "muted_events"], as_dict=True)
	return {"id": r.name, "name": r.full_name, "mobile": r.mobile_no, "language": r.language, "muted": frappe.parse_json(r.muted_events or "[]") or [],
	        "can_mute": list(N.MUTABLE), "houses": _houses_out(phone.resident)}


@endpoint
def profile(phone):
	return _profile_of(phone)


@endpoint
def update_profile(phone, full_name=None, language=None, muted=None, new_mobile=None, pin=None, new_pin=None):
	"""APP-13: name, language and the notices turned off. A new mobile number or PIN needs the current PIN (no SMS code)."""
	r = frappe.get_doc("Resident", phone.resident)
	values = {}
	if full_name is not None and len(cstr(full_name).strip()) >= 2:
		values["full_name"] = cstr(full_name).strip()[:140]
	if language in ("English", "Urdu"):
		values["language"] = language
	if muted is not None:
		chosen = frappe.parse_json(muted) if isinstance(muted, str) else muted
		values["muted_events"] = frappe.as_json(sorted({m for m in (chosen or []) if m in N.MUTABLE}))
	if new_mobile is not None or new_pin is not None:
		if not R.pin_fits(r.pin_hash, pin):
			frappe.throw(_("Enter your current PIN."), R.Refused)
		if new_mobile is not None:
			mobile = R.clean_mobile(new_mobile)
			if mobile and frappe.db.exists("Resident", {"mobile_no": mobile, "name": ["!=", r.name], "status": ["!=", R.DELETED]}):
				frappe.throw(_("Another app account has this mobile number."), R.Refused)
			values["mobile_no"] = mobile or None
		if new_pin is not None:
			values["pin_hash"] = R.hash_pin(R.check_pin_form(new_pin))
	if values:
		frappe.db.set_value("Resident", r.name, values)
	return _profile_of(phone)


# ---------------------------------------------------------------- online payment (v1.6, PAY-01 to 08)
def _pay_target(phone, bill):
	"""(society, reference number, the amount payable now, the bill's name, a plan's down payment waiting to be paid) of a bill of
	the resident's houses."""

	if frappe.db.exists("Combined Bill", bill):
		cb = _my_combined(phone, bill)
		doc = frappe.get_doc("Combined Bill", cb.name)
		ref = frappe.db.get_value("Billing Account", doc.billing_account, "account_no")
	else:
		b = _my_bill(phone, bill)
		doc = frappe.get_doc("Utility Bill", b.name)
		ref = frappe.db.get_value("Connection", doc.connection, "reference_no")
	from utility_billing.utility_billing import account  # noqa: PLC0415

	# v1.7: what is payable now, the same figure as the desk and the channels (full payment only)
	return doc.society, ref, account.payable_now(doc.billing_account if doc.doctype == "Combined Bill" else doc.connection), doc.name, \
		(account.pending_down_payment(doc.connection) if doc.doctype == "Utility Bill" else 0)


@endpoint
def pay_options(phone, bill=None):
	"""PAY-01, 02, 08: the methods the society offers for this bill, the amount due and each method's fee, shown before confirming.
	Since 1.7.0 only the amount due is taken (`other_amount` is always false). `down_payment` is the down payment of an
	installment plan that waits for it, or 0: it is the one other amount `pay_start` takes."""
	from utility_billing.utility_billing import onlinepay  # noqa: PLC0415

	society, ref, due, name, down = _pay_target(phone, bill)
	return dict(onlinepay.options(society, due), bill=name, reference_no=ref, down_payment=down)


@endpoint
def pay_start(phone, bill=None, method=None, amount=None, source=None, app_return=None):
	"""PAY-03, 04: open a payment and get the provider's own page to open (`url`; with `http` POST, send `fields` as a form).
	The card is typed only there. Then ask `pay_status` until it is no longer in process.
	Since 1.6.1 `open_url` is one address that always works in a browser tab: the provider's page, or this site's relay page
	(/pay-go), which sends the form for a provider that takes one.
	Since 1.7.9 `app_return` "umsresident://payment" makes the page send the phone to "umsresident://payment/<payment>" once the
	payment has ended (anything else is ignored); the app then asks `pay_status` as before."""
	from utility_billing.utility_billing import onlinepay  # noqa: PLC0415

	society, ref, due, name, down = _pay_target(phone, bill)
	return onlinepay.start(phone.resident, society, ref, name, due, method, amount=amount, source=source or "App", down_payment=down,
	                       app_return=app_return)


def _my_payment(phone, payment):
	from utility_billing.utility_billing import onlinepay  # noqa: PLC0415

	name = frappe.db.get_value("Online Payment", {"name": payment, "resident": phone.resident})
	if not name:
		raise frappe.PermissionError(_("This payment isn't yours."))
	return onlinepay.view(frappe.get_doc("Online Payment", name))


@endpoint
def pay_status(phone, payment=None):
	"""PAY-05, 07: in process until the provider confirms; then paid with its receipt, or why it didn't go through."""
	return _my_payment(phone, payment)


@endpoint
def pay_history(phone):
	"""The resident's own online payments of the last 12 months, newest first."""
	names = frappe.get_all("Online Payment", filters={"resident": phone.resident, "creation": [">=", add_months(nowdate(), -BILL_MONTHS)]},
	                       order_by="creation desc", pluck="name", limit=50)
	return [_my_payment(phone, n) for n in names]


# ---------------------------------------------------------------- facility booking (1.6.0; FAC-01 to 06)
def _house_society(phone, house):
	"""(the house's accounts, its society) of a house of the resident."""
	conns = _house_conns(phone, house)
	return conns, frappe.db.get_value("Connection", conns[0], "society")


# ---------------------------------------------------------------- installments (1.7.0)
@endpoint
def installments(phone, house=None):
	"""For each account of the house: whether the resident may ask to pay the arrears in installments (`can_ask`, with the
	`reason` when not), their `request` and its status, and the `plan` once the office has approved it: "Active" with its
	schedule. A plan covers arrears; the current bill is paid in full. Part payments aren't taken (user, 2026-12-06).

	1.8.0 (user, 2026-12-07): a plan runs from its approval. There is no "Offered" state: `pay_now` is always 0 and `expires_on`
	empty (kept for the apps made before). The revised bill asks for the current bill and the down payment by the bill's own due
	date; `due_now.amount` is that figure on every channel, and `down_payment` in `due_now`, `pay_info` and `pay_options` is 0.
	New: `plan.id`, `plan.deferred` (the installments still to come) and `plan.can_withdraw` (see `plan_withdraw`); `held`, the
	amounts on hold of the account (`id`, `amount`, `placed_by` "Court order" or "Society decision", `reference`, `held_on`; see
	`held_withdraw`); and `payable`, what the account is to pay today.

	1.8.1: `arrears_due`, the arrears due now: `owed_arrears` less the installments still to come (`plan.deferred`). Show it as
	the account's arrears; `owed_arrears` stays as it was."""
	from utility_billing.utility_billing import planrequests  # noqa: PLC0415

	return {"house": house, "accounts": [planrequests.view(c) for c in _house_conns(phone, house)]}


@endpoint
def installment_request(phone, house=None, account=None, months=None, note=None, app_id=None, source=None):
	"""Ask the office to split an account's arrears into installments. `months` is what the resident hopes for; the office sets
	the terms. The same app_id again answers with the first request."""
	from utility_billing.utility_billing import planrequests  # noqa: PLC0415

	app_id = _app_id(app_id)
	done = frappe.db.get_value("Installment Request", {"app_id": app_id, "resident": phone.resident}, "connection")
	if done:
		return {**planrequests.view(done), "duplicate": True}
	if account not in _house_conns(phone, house):
		raise frappe.PermissionError(_("This account isn't one of your house's."))
	as_system(planrequests.ask, account, resident=phone.resident, months=cint(months), note=note, source=source or "App", app_id=app_id)
	return planrequests.view(account)


@endpoint
def plan_withdraw(phone, house=None, account=None, app_id=None, source=None):
	"""1.8.0: end the account's installment plan and pay the rest now (user, 2026-12-07: "if a resident requests withdrawal from
	the app, System should auto withdraw remaining installment amount ... and the revised due amount should be available for
	payment on resident app and to all other payment channels"). Applied at once, with no office step: the installments still to
	come are cancelled and the bill is reissued asking for them, keeping its due date. It can't be undone; the app asks the
	resident to confirm first. The whole plan only. Answers as `installments` does for the account, with `withdrawal` (its
	number), `withdrawn` (the amount now due again) and `revised_bill`. The same app_id again answers with the first one."""
	from utility_billing.utility_billing import planrequests, withdrawals  # noqa: PLC0415

	app_id = _app_id(app_id)
	if account not in _house_conns(phone, house):
		raise frappe.PermissionError(_("This account isn't one of your house's."))
	doc = as_system(withdrawals.resident_withdraw_plan, account, phone.resident, source=source or "App", app_id=app_id)
	return {**planrequests.view(account), "withdrawal": doc.name, "withdrawn": flt(doc.deferred_amount), "revised_bill": doc.revised_bill}


@endpoint
def held_withdraw(phone, house=None, account=None, held=None, amount=None, app_id=None, source=None):
	"""1.8.0: make an amount on hold (by court order or by the society) payable now, all of it or the part in `amount`. Applied
	at once, with no office step: the amount comes back into what the account owes and the bill is reissued asking for it,
	keeping its due date; the rest stays on hold. It can't be undone; the app asks the resident to confirm first. `held` is the
	`id` from `installments`. Answers as `installments` does for the account, with `withdrawal`, `withdrawn`, `still_held` and
	`revised_bill`. The same app_id again answers with the first one."""
	from utility_billing.utility_billing import planrequests, withdrawals  # noqa: PLC0415

	app_id = _app_id(app_id)
	if account not in _house_conns(phone, house):
		raise frappe.PermissionError(_("This account isn't one of your house's."))
	doc = as_system(withdrawals.resident_withdraw_held, account, phone.resident, held, amount=flt(amount) or None, source=source or "App", app_id=app_id)
	return {**planrequests.view(account), "withdrawal": doc.name, "withdrawn": flt(doc.amount), "still_held": flt(doc.remaining_held), "revised_bill": doc.revised_bill}


def _app_id(app_id) -> str:
	app_id = cstr(app_id).strip()[:64]
	if len(app_id) < 8:
		frappe.throw(_("Send the record's own ID from the phone."))
	return app_id


@endpoint
def facilities(phone, house=None):
	"""The facilities the house's society offers, with their hours, rules, fee and deposit. `on` false: the society hasn't switched
	facility booking on, and the app hides it."""
	from utility_billing.utility_billing import facilities as F  # noqa: PLC0415

	_conns, society = _house_society(phone, house)
	return {"on": F.is_on(society), "facilities": F.offered(society)}


@endpoint
def facility_slots(phone, house=None, facility=None, date=None):
	"""A day's slots of a facility with how many bookings each still takes (`free` 0: taken or past). `open` false with a `reason`
	when the day can't be booked at all."""
	from utility_billing.utility_billing import facilities as F  # noqa: PLC0415

	_conns, society = _house_society(phone, house)
	F.require_on(society)
	if frappe.db.get_value("Facility", facility, "society") != society:
		frappe.throw(_("Choose a facility of your society."))
	return F.free_slots(facility, date or nowdate())


@endpoint
def book_facility(phone, house=None, facility=None, date=None, from_time=None, slots=1, guests=0, purpose=None, app_id=None, source=None):
	"""Book `slots` slots in a row from `from_time` (HH:MM). Answers the booking: Requested where the office approves, else
	Approved with its fee and deposit charged to the house's account. The same app_id again answers with the first booking."""
	from utility_billing.utility_billing import facilities as F  # noqa: PLC0415

	app_id = _app_id(app_id)
	done = frappe.db.get_value("Facility Booking", {"app_id": app_id, "resident": phone.resident}, "name")
	if done:
		return {**F.out(done), "duplicate": True}
	conns, society = _house_society(phone, house)
	F.require_on(society)
	if frappe.db.get_value("Facility", facility, "society") != society:
		frappe.throw(_("Choose a facility of your society."))
	b = as_system(F.book, facility, conns[0], date, from_time, slots=cint(slots) or 1, guests=guests, purpose=purpose, resident=phone.resident,
	              source=source or "App", app_id=app_id)
	return F.out(b.name)


def _my_booking(phone, name):
	b = frappe.db.get_value("Facility Booking", name, ["name", "connection"], as_dict=True)
	if not b or b.connection not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This booking isn't of your house."))
	return b.name


@endpoint
def bookings(phone):
	"""The bookings of the resident's houses of the last 12 months and ahead, newest first."""
	from utility_billing.utility_billing import facilities as F  # noqa: PLC0415

	names = frappe.get_all("Facility Booking", filters={"connection": ["in", sorted(R.visible_connections(phone.resident)) or ["-"]],
	                                                    "booking_date": [">=", add_months(nowdate(), -BILL_MONTHS)]},
	                       order_by="booking_date desc, from_time desc", pluck="name", limit=100)
	return {"bookings": [F.out(n) for n in names]}


@endpoint
def cancel_booking(phone, booking=None, reason=None):
	"""Cancel a booking before its time. Inside the facility's free time the fee comes off the account; later it stays."""
	from utility_billing.utility_billing import facilities as F  # noqa: PLC0415

	name = _my_booking(phone, booking)
	as_system(lambda: F.cancel_booking(frappe.get_doc("Facility Booking", name), cstr(reason).strip()[:300] or _("Cancelled by the resident."), by_resident=True))
	return F.out(name)


# ---------------------------------------------------------------- gate passes (1.6.0; GATE-01, 02, 04)
@endpoint
def gate_passes(phone, house=None):
	"""The house's passes that still work, then those of the last 30 days. `on` false: the society has no gate passes."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	conns, society = _house_society(phone, house)
	if not gate.is_on(society):
		return {"on": False, "passes": [], "kinds": list(gate.KINDS)}
	rows = frappe.get_all("Gate Pass", filters={"connection": ["in", conns], "valid_to": [">=", add_months(nowdate(), -1)]}, fields=["*"],
	                      order_by="valid_from desc", limit=100)
	rows.sort(key=lambda p: p.status != gate.ACTIVE)  # the ones that still work first
	return {"on": True, "passes": [gate.pass_out(p) for p in rows], "kinds": list(gate.KINDS)}


@endpoint
def new_gate_pass(phone, house=None, kind=None, name=None, mobile=None, vehicle=None, valid_from=None, valid_to=None, recurring=0, days=None,
                  note=None, app_id=None, source=None):
	"""A pass for a visitor, a delivery or a service worker (`kind`). One-time: from `valid_from` (now when empty) to `valid_to`
	(12 hours later when empty), at most 7 days. `recurring` 1: on `days` (a list of Mon..Sun; empty for every day) until `valid_to`,
	at most a year. Answers the pass with its `code` and `qr` text. The same app_id again answers with the first pass."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	app_id = _app_id(app_id)
	done = frappe.db.get_value("Gate Pass", {"app_id": app_id, "resident": phone.resident}, "name")
	if done:
		return {**gate.pass_out(frappe.get_doc("Gate Pass", done)), "duplicate": True}
	conns, society = _house_society(phone, house)
	gate.require_on(society)
	days = frappe.parse_json(days) if isinstance(days, str) and days.strip().startswith("[") else days
	p = as_system(gate.create_pass, conns[0], kind, name, visitor_phone=mobile, vehicle_no=vehicle, valid_from=valid_from, valid_to=valid_to,
	              recurring=recurring, weekdays=days, resident=phone.resident, source=source or "App", app_id=app_id, note=note)
	return gate.pass_out(p)


@endpoint
def cancel_gate_pass(phone, gate_pass=None):
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	p = frappe.db.get_value("Gate Pass", gate_pass, ["name", "connection"], as_dict=True)
	if not p or p.connection not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This pass isn't of your house."))
	return gate.pass_out(as_system(lambda: gate.cancel_pass(frappe.get_doc("Gate Pass", p.name))))


@endpoint
def gate_questions(phone):
	"""The guard's questions about visitors without a pass that still wait for this resident's houses, newest first."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	names = frappe.get_all("Gate Request", filters={"connection": ["in", sorted(R.visible_connections(phone.resident)) or ["-"]], "status": gate.WAITING},
	                       order_by="asked_on desc", pluck="name", limit=20)
	return {"questions": [q for q in (gate.request_out(n) for n in names) if q["status"] == gate.WAITING], "answer_minutes": gate.ANSWER_MINUTES}


@endpoint
def gate_answer(phone, question=None, allow=None):
	"""Let the visitor in (`allow` 1) or refuse (0). The first answer of the house counts; a later one gets what was answered."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	return gate.answer(question, phone.resident, R.visible_connections(phone.resident), allow)


@endpoint
def gate_log(phone, house=None):
	"""Who came to the house in the last 30 days, newest first (GATE-06)."""
	conns, _society = _house_society(phone, house)
	prop = frappe.db.get_value("Connection", conns[0], "property")
	rows = frappe.get_all("Gate Entry", filters={**({"property": prop} if prop else {"connection": ["in", conns]}), "time_in": [">=", add_months(nowdate(), -1)]},
	                      fields=["name", "kind", "visitor_name", "vehicle_no", "time_in", "time_out", "entry_type"], order_by="time_in desc", limit=100)
	return {"entries": [{"id": r.name, "kind": r.kind, "name": r.visitor_name, "vehicle": r.vehicle_no, "in": str(r.time_in), "out": str(r.time_out or ""),
	                     "let_in_by": r.entry_type} for r in rows]}


# ---------------------------------------------------------------- the bill assistant (1.6.0; FS-AI-02)
@endpoint
def bill_assistant(phone, house=None):
	"""Whether the house's society offers the bill assistant (`on`), and how many questions this resident has left today."""
	from utility_billing.utility_billing import ai_resident  # noqa: PLC0415

	_conns, society = _house_society(phone, house)
	on = ai_resident.is_on(society)
	return {"on": on, "left_today": ai_resident.left_today(society, phone.resident) if on else 0, "question_max": ai_resident.QUESTION_MAX}


@endpoint
def ask_bill(phone, house=None, question=None):
	"""Ask about the house's own bills, readings, payments and charges, in English, Urdu or Roman Urdu. Answers {answer, refused,
	left_today}: `refused` true means the assistant couldn't answer reliably and `answer` says to ask the office. Off, or today's
	questions used up: 417 with the reason."""
	from utility_billing.utility_billing import ai, ai_resident  # noqa: PLC0415

	conns, society = _house_society(phone, house)
	try:
		return ai_resident.ask(society, phone.resident, conns, question)
	except ai.AIError as e:
		frappe.throw(str(e))


# ---------------------------------------------------------------- QR pictures for the web portal (1.6.0; WEB-02, 04)
@endpoint
def pay_qr(phone, bill=None):
	"""The bill's payment QR as a picture (a data URI), for the portal, which can't draw one itself. The app draws `pay_info`'s `qr`."""
	from utility_billing.utility_billing import bill_print  # noqa: PLC0415

	text = _qr_text_of(phone, bill)
	return {"bill": bill, "image": bill_print.qr_data_uri(text) if text else None}


def _qr_text_of(phone, bill):
	from utility_billing.utility_billing import bill_print, emvqr  # noqa: PLC0415

	society, ref, today, name, _down = _pay_target(phone, bill)  # v1.7: the QR carries what is payable now
	doc = frappe.get_doc("Combined Bill" if frappe.db.exists("Combined Bill", name) else "Utility Bill", name)
	soc = frappe.get_cached_doc("Society", society)
	if today <= 0:
		return ref
	if soc.get("qr_content") == "Bank or wallet merchant QR" and (soc.get("merchant_qr") or "").strip():
		return emvqr.for_bill(soc.merchant_qr, today, ref)
	if soc.get("qr_content") == "Payment link":
		return bill_print.qr_text(soc, frappe._dict(doc.as_dict(), payable_within_due=today), ref)
	return ref


@endpoint
def gate_pass_qr(phone, gate_pass=None):
	"""A gate pass's QR as a picture (a data URI), for the portal."""
	from utility_billing.utility_billing import bill_print, gate  # noqa: PLC0415

	p = frappe.db.get_value("Gate Pass", gate_pass, ["name", "connection", "society", "code"], as_dict=True)
	if not p or p.connection not in R.visible_connections(phone.resident):
		raise frappe.PermissionError(_("This pass isn't of your house."))
	return {"gate_pass": p.name, "image": bill_print.qr_data_uri(gate.qr_text(p))}
