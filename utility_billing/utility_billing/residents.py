# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Residents of the resident app (increment 91): accounts, phones, houses, the house code and the desk's approvals.

Sign-in without an SMS provider (user, 2026-12-03: "Yes, bill code + desk"):
- Every bill carries a **house code**: eight characters worked out from the bill's number and the site's own secret, so
  nothing readable is kept. The latest bill's code links the house; the one before still works for PREVIOUS_CODE_DAYS days.
- The resident sets a **PIN** (kept as a salted hash). On a new phone the mobile number and PIN find the account again.
- Without the bill the resident asks the **complaint desk**, which approves or refuses (OFF-04).
- Wrong codes and wrong PINs are counted: MAX_TRIES within an hour lock that account, house or phone for LOCK_MINUTES.
- A link made with the bill belongs to whoever held the account then; when the account's holder changes it ends (APP-04).
"""

import hashlib
import hmac
import secrets

import frappe
from frappe import _
from frappe.utils import add_days, cint, cstr, getdate, now_datetime, nowdate
from frappe.utils.password import get_encryption_key

from utility_billing.utility_billing import licensing, rights
from utility_billing.utility_billing import plain

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0, O, 1 or I: easy to read off paper
CODE_LENGTH = 8
PREVIOUS_CODE_DAYS = 7
MAX_TRIES, LOCK_MINUTES = 5, 60
PIN_ROUNDS = 120_000
ACTIVE, BLOCKED, DELETED, SIGNED_OUT = "Active", "Blocked", "Deleted", "Signed out"
PENDING, LINKED, REFUSED, ENDED = "Pending", "Linked", "Refused", "Ended"
BILL_CODE, DESK = "Bill code", "Desk"
RESIDENT, OWNER = "Resident", "Owner"
FORMER = "Former app user"


class Refused(frappe.ValidationError):
	"""The resident's request is refused with a reason the app shows (wrong code, locked, not linked)."""


# ---------------------------------------------------------------- the module
def module_refusal(society) -> str | None:
	return licensing.module_refusal(licensing.RESIDENT_APP, society)


def require_module(society):
	refused = module_refusal(society)
	if refused:
		frappe.throw(refused, frappe.PermissionError)


# ---------------------------------------------------------------- the house code
def _key() -> bytes:
	return hashlib.sha256(("ums-resident:" + cstr(get_encryption_key())).encode()).digest()


def house_code(bill: str) -> str:
	"""The bill's house code, as printed: XXXX-XXXX."""
	digest = hmac.new(_key(), f"house-code:{bill}".encode(), hashlib.sha256).digest()
	n = int.from_bytes(digest[:12], "big")
	chars = []
	for _i in range(CODE_LENGTH):
		n, r = divmod(n, len(CODE_ALPHABET))
		chars.append(CODE_ALPHABET[r])
	code = "".join(chars)
	return f"{code[:4]}-{code[4:]}"


def clean_code(text) -> str:
	return "".join(ch for ch in cstr(text).upper() if ch.isalnum())


def bills_for_code(connection) -> list[str]:
	"""The bills whose code links this account now: the latest issued, and the one before it while the latest is new."""
	rows = frappe.get_all("Utility Bill", filters={"connection": connection, "docstatus": 1}, fields=["name", "issue_date", "status"],
	                      order_by="billing_month desc, issue_date desc, creation desc", limit=3)
	rows = [r for r in rows if r.status != "Superseded"]
	if not rows:
		return []
	out = [rows[0].name]
	if len(rows) > 1 and rows[0].issue_date and getdate(nowdate()) <= add_days(getdate(rows[0].issue_date), PREVIOUS_CODE_DAYS):
		out.append(rows[1].name)
	return out


def code_fits(connection, code) -> bool:
	given = clean_code(code)
	return bool(given) and any(hmac.compare_digest(clean_code(house_code(b)), given) for b in bills_for_code(connection))


def connection_by_reference(reference):
	ref = "".join(ch for ch in cstr(reference) if ch.isdigit())
	if not ref:
		return None
	return frappe.db.get_value("Connection", {"reference_no": ref}, ["name", "society", "property", "consumer", "status", "utility"], as_dict=True)


# ---------------------------------------------------------------- tries (SEC-03)
def _tries_key(kind, what):
	return f"ub_resident_tries:{kind}:{hashlib.sha256(cstr(what).encode()).hexdigest()[:24]}"


def locked(kind, what) -> bool:
	return cint(frappe.cache.get_value(_tries_key(kind, what))) >= MAX_TRIES


def note_wrong(kind, what):
	k = _tries_key(kind, what)
	n = cint(frappe.cache.get_value(k)) + 1
	frappe.cache.set_value(k, n, expires_in_sec=LOCK_MINUTES * 60)
	return n


def clear_tries(kind, what):
	frappe.cache.delete_value(_tries_key(kind, what))


def refuse_if_locked(*pairs):
	for kind, what in pairs:
		if what and locked(kind, what):
			frappe.throw(_("Too many wrong tries. Try again in an hour, or ask the society's office."), Refused)


# ---------------------------------------------------------------- PINs and tokens
def check_pin_form(pin):
	pin = cstr(pin)
	if not (pin.isdigit() and 4 <= len(pin) <= 6):
		frappe.throw(_("The PIN is 4 to 6 digits."))
	if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
		frappe.throw(_("Choose a PIN that is harder to guess than {0}.").format(pin))
	return pin


def hash_pin(pin) -> str:
	salt = secrets.token_hex(16)
	digest = hashlib.pbkdf2_hmac("sha256", cstr(pin).encode(), bytes.fromhex(salt), PIN_ROUNDS).hex()
	return f"pbkdf2${PIN_ROUNDS}${salt}${digest}"


def pin_fits(stored, pin) -> bool:
	try:
		_algo, rounds, salt, digest = cstr(stored).split("$")
	except ValueError:
		return False
	mine = hashlib.pbkdf2_hmac("sha256", cstr(pin).encode(), bytes.fromhex(salt), int(rounds)).hex()
	return hmac.compare_digest(mine, digest)


def token_hash(token) -> str:
	return hashlib.sha256(cstr(token).encode()).hexdigest()


def clean_mobile(mobile) -> str:
	digits = "".join(ch for ch in cstr(mobile) if ch.isdigit())
	if digits.startswith("92") and len(digits) == 12:
		digits = "0" + digits[2:]
	return digits


# ---------------------------------------------------------------- accounts, phones, houses
def new_resident(full_name, mobile, pin, language=None, society=None):
	name = cstr(full_name).strip()
	if len(name) < 2:
		frappe.throw(_("Enter your name."))
	mobile = clean_mobile(mobile)
	if mobile and frappe.db.exists("Resident", {"mobile_no": mobile, "status": ["!=", DELETED]}):
		frappe.throw(_("An app account with this mobile number exists. Sign in with its PIN, or ask the office."), Refused)
	doc = frappe.get_doc({"doctype": "Resident", "full_name": name[:140], "mobile_no": mobile or None, "pin_hash": hash_pin(check_pin_form(pin)),
	                      "language": language if language in ("English", "Urdu") else "English", "status": ACTIVE, "society": society,
	                      "consent_on": now_datetime()})
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc


def new_phone(resident, society, device_id, device_name=None, platform=None, app_version=None):
	"""A phone signed in to an account: its token, shown once. Signing in again on the same phone replaces its token."""
	device_id = cstr(device_id).strip()[:140]
	if len(device_id) < 6:
		frappe.throw(_("The app sent no phone ID."))
	token = "res_" + secrets.token_urlsafe(32)
	name = frappe.db.get_value("Resident Phone", {"resident": resident, "device_id": device_id})
	values = {"token_hash": token_hash(token), "status": ACTIVE, "device_name": cstr(device_name)[:140] or None, "platform": cstr(platform)[:40] or None,
	          "app_version": cstr(app_version)[:40] or None, "signed_in_on": now_datetime(), "last_seen": now_datetime(), "society": society}
	if name:
		if frappe.db.get_value("Resident Phone", name, "status") == BLOCKED:
			frappe.throw(_("This phone is blocked by the society's office."), Refused)
		frappe.db.set_value("Resident Phone", name, values)
		phone = name
	else:
		doc = frappe.get_doc({"doctype": "Resident Phone", "resident": resident, "device_id": device_id, **values})
		doc.flags.ignore_permissions = True
		doc.insert()
		phone = doc.name
		tell_other_phones(resident, phone)
	return phone, token


def tell_other_phones(resident, phone):
	"""The resident's other phones are told of a sign-in on a new one (6.3, Account)."""
	if frappe.db.count("Resident Phone", {"resident": resident, "status": ACTIVE, "name": ["!=", phone]}):
		from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

		resident_notices.notice(resident, "account", _("Signed in on a new phone"), _("Your app account was signed in on another phone. If it wasn't you, "
		                        "ask the society's office to block it."), ("Resident Phone", phone), critical=True)


def link(resident, conn, via, status=LINKED, role=RESIDENT, cnic_last4=None, note=None):
	"""Link a resident to the house of an account (one row per account). A link that exists is kept, or opened again."""
	existing = frappe.db.get_value("Resident House", {"resident": resident, "connection": conn.name}, ["name", "status"], as_dict=True)
	place = frappe.db.get_value("Property", conn.property, ["property_no", "block"], as_dict=True) if conn.property else None
	values = {"status": status, "via": via, "role": role, "holder_consumer": conn.consumer, "society": conn.society, "property": conn.property,
	          "house_no": place and place.property_no, "block": place and place.block, "ended_on": None, "ended_reason": None}
	if cnic_last4:
		values["cnic_last4"] = cnic_last4
	if note:
		values["request_note"] = note
	if status == LINKED:
		values.update({"decided_on": now_datetime(), "decided_by": frappe.session.user if via == DESK else None})
	was_linked = bool(existing) and existing.status == LINKED
	if existing:
		if was_linked and status == PENDING:
			return existing.name
		doc = frappe.get_doc("Resident House", existing.name)
		doc.update(values)
	else:
		doc = frappe.get_doc({"doctype": "Resident House", "resident": resident, "connection": conn.name, **values})
	doc.flags.ignore_permissions = True
	doc.flags.via_action = True
	doc.save()
	if status == LINKED and not was_linked:  # linked again (the bill's code typed for a house already there): no second notice
		from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

		resident_notices.notice(resident, "account", _("House linked"), _("House {0} is now in your app.").format(plain.house(doc.house_no, doc.block, conn.name)),
		                        ("Resident House", doc.name), critical=True)
	return doc.name


def houses_of(resident, society=None) -> list[frappe._dict]:
	filters = {"resident": resident, "status": LINKED}
	if society:
		filters["society"] = society
	rows = frappe.get_all("Resident House", filters=filters, fields=["name", "connection", "society", "property", "house_no", "block", "role", "valid_until"])
	today = getdate(nowdate())
	return [r for r in rows if not r.valid_until or getdate(r.valid_until) >= today]


def my_connection(resident, connection):
	"""SEC-01: an account the resident may see, or refused."""
	if not connection or not any(h.connection == connection for h in houses_of(resident)):
		raise frappe.PermissionError(_("This house isn't linked to your app account."))
	return connection


def my_property_connections(resident) -> dict:
	"""{property or connection: [connections]} for the resident's houses: a house shows all its accounts (APP-05)."""
	out = {}
	for h in houses_of(resident):
		conns = frappe.get_all("Connection", filters={"property": h.property}, pluck="name") if h.property else [h.connection]
		out.setdefault(h.property or h.connection, set()).update(conns)
	return {k: sorted(v) for k, v in out.items()}


def visible_connections(resident) -> set[str]:
	return {c for conns in my_property_connections(resident).values() for c in conns}


def holder_changed(conn_doc, method=None):
	"""Connection on_update: the account's holder changed (a tenant left, a new owner). Links made under the previous holder end,
	except those the desk marked Owner (APP-04)."""
	before = conn_doc.get_doc_before_save()
	if not before or before.consumer == conn_doc.consumer:
		return
	for name in frappe.get_all("Resident House", filters={"connection": conn_doc.name, "status": ["in", [LINKED, PENDING]], "role": ["!=", OWNER],
	                                                     "holder_consumer": ["!=", conn_doc.consumer]}, pluck="name"):
		end(name, _("The account's holder changed"), check=False)


# ---------------------------------------------------------------- the desk (OFF-04, 06)
def _desk(doctype, name):
	doc = frappe.get_doc(doctype, name)
	if not rights.can("complaints.desk"):
		raise frappe.PermissionError(_("Only the complaint desk does this."))
	from utility_billing.utility_billing import access  # noqa: PLC0415

	access.check_society(doc.get("society"))
	return doc


@frappe.whitelist(methods=["POST"])
def approve(name: str, role: str | None = None, valid_until: str | None = None):
	doc = _desk("Resident House", name)
	if doc.status not in (PENDING, REFUSED, ENDED):
		frappe.throw(_("This house is already linked."))
	conn = frappe.db.get_value("Connection", doc.connection, ["name", "society", "property", "consumer"], as_dict=True)
	link(doc.resident, conn, DESK, role=role if role in (RESIDENT, OWNER) else doc.role or RESIDENT)
	if valid_until:
		frappe.db.set_value("Resident House", name, "valid_until", getdate(valid_until))
	return {"name": name, "status": LINKED}


@frappe.whitelist(methods=["POST"])
def refuse(name: str, reason: str | None = None):
	doc = _desk("Resident House", name)
	if not cstr(reason).strip():
		frappe.throw(_("Give the reason; the resident sees it."))
	doc.update({"status": REFUSED, "refuse_reason": cstr(reason).strip()[:500], "decided_on": now_datetime(), "decided_by": frappe.session.user})
	doc.flags.via_action = True
	doc.save(ignore_permissions=True)
	from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

	resident_notices.notice(doc.resident, "account", _("House not linked"), _("The office didn't link house {0}: {1}").format(plain.house(doc.house_no, doc.block, doc.connection),
	                        doc.refuse_reason), ("Resident House", doc.name), critical=True)
	return {"name": name, "status": REFUSED}


@frappe.whitelist(methods=["POST"])
def end(name: str, reason: str | None = None, check: bool = True):
	doc = _desk("Resident House", name) if check else frappe.get_doc("Resident House", name)
	doc.update({"status": ENDED, "ended_on": now_datetime(), "ended_reason": cstr(reason).strip()[:140] or _("Ended by the office")})
	doc.flags.via_action = True
	doc.save(ignore_permissions=True)
	return {"name": name, "status": ENDED}


@frappe.whitelist(methods=["POST"])
def block_phone(name: str):
	doc = _desk("Resident Phone", name)
	frappe.db.set_value("Resident Phone", name, {"status": BLOCKED, "token_hash": None, "push_token": None})
	return {"name": doc.name, "status": BLOCKED}


@frappe.whitelist(methods=["POST"])
def block_resident(name: str, reason: str | None = None):
	doc = _desk("Resident", name)
	frappe.db.set_value("Resident", name, {"status": BLOCKED, "blocked_reason": cstr(reason).strip()[:140] or None})
	for p in frappe.get_all("Resident Phone", filters={"resident": name}, pluck="name"):
		frappe.db.set_value("Resident Phone", p, {"status": BLOCKED, "token_hash": None, "push_token": None})
	return {"name": doc.name, "status": BLOCKED}


def forget(resident):
	"""APP-15: delete an app account. The person's details go; complaints and requests stay, as a former app user's."""
	doc = frappe.get_doc("Resident", resident)
	for p in frappe.get_all("Resident Phone", filters={"resident": resident}, pluck="name"):
		frappe.db.set_value("Resident Phone", p, {"status": SIGNED_OUT, "token_hash": None, "push_token": None, "device_name": None})
	for h in frappe.get_all("Resident House", filters={"resident": resident, "status": ["in", [LINKED, PENDING]]}, pluck="name"):
		end(h, _("The resident deleted their app account"), check=False)
	frappe.db.set_value("Resident", resident, {"status": DELETED, "full_name": FORMER, "mobile_no": None, "pin_hash": None,
	                                           "deleted_on": now_datetime(), "muted_events": None})
	return doc.name


def desk_told_of_request(house):
	"""A request to link a house reaches the complaint desk of that society (OFF-04)."""
	from utility_billing.utility_billing import complaints  # noqa: PLC0415

	doc = frappe.get_doc("Resident House", house)
	complaints.alert(doc, complaints.desk_users(doc.society),
	                 _("A resident asks to be linked to house {0}: check and approve or refuse").format(plain.house(doc.house_no, doc.block, doc.connection)))

