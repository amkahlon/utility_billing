# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Field API, version 1: what the meter readers' phone app talks to. Path: /api/method/utility_billing.api.field_v1.<method>.

A reader signs in once with `login` (user ID, password and the phone's ID) and gets a token for that phone; every other call
sends it in the X-Field-Token header. A phone is a Reader Phone record: set it to Revoked and it is cut off at once.

The app works offline, so the API is built for retries: `sync_down` gives everything a route needs in one call (assignments,
previous readings, meter profiles, not-read reasons, policy); `submit_reading` takes one reading session under the phone's own
transaction ID and answers the same way however often it is sent; `upload_photo` takes one photograph, known by its SHA-256.

A reading goes to the reader's Meter Reading of the open cycle through the same checks as any other reading (source Mobile),
and the whole session (every register as displayed, OCR confidence, corrections, location, photographs) is kept beside it as a
Phone Reading Session, which nobody can edit. Values arrive as displayed: the multiplier is applied here, once, by the reading rules.

Field jobs (increment 89): field staff (role Field Staff, module Complaints and Field Jobs) sign in the same way; `login` and every
answer say which tabs the user has (`tabs`: readings, jobs). `jobs` lists the person's jobs, `job_step` takes one step (Accept, On
the way, Arrived, Done, Can't complete) under the phone's own event ID, `job_photo` takes the before or after photo and
`job_attachment` gives the resident's photo. `register_push` (v1.4.5) gives the phone's push address, so
job and complaint alerts reach it at once (JOB-09). A job that was reassigned or cancelled answers 409 with exc_type "Gone"; the office's
change stands.

History and password (1.9.0): `done_jobs` lists the person's ended jobs of the last two months and `done_job_photo` gives a photo
of one; `change_password` changes the signed-in person's own password and answers with a new token for this phone.

Hold and revisit (1.9.1): a job of a complaint carries `on_hold` ({reason, review_on, since}, or null) and `revisit` ({times,
reopened_on, reason, earlier_job, earlier_done_on, earlier_fix, earlier_note}, or null: the resident said the first fix didn't hold).
While the complaint is on hold a step other than cant_complete answers 423 with exc_type "OnHold"; the job stays on the list.

Changes stay backward compatible within v1; a breaking change gets field_v2 beside it."""

import base64
import functools
import hashlib
import json
import re
import time
from datetime import timedelta

import frappe
from frappe import _
from frappe.auth import get_login_attempt_tracker
from frappe.utils import add_days, add_months, cint, cstr, flt, get_datetime, get_first_day, getdate, now_datetime
from frappe.utils.password import check_password

from utility_billing.utility_billing import readcache, readings, rights
from utility_billing.utility_billing import reading_engine as engine
from utility_billing.utility_billing import urdu

VERSION = "1.9.1"
ROLE = "Meter Reader"
FIELD_ROLE = "Field Staff"  # increment 89: linemen, plumbers and other field staff, who work jobs
GUARD_ROLE = "Gate Guard"  # v1.6: the gate's guards, who check passes and keep the gate log
BOARD_ROLE = "Board Member"  # v1.7: reads the figures, Insights and board packs on the phone; approves nothing, has no desk
# v1.7 (FS-MGT-01): who gets the manage tab. Part of the base product, no licence module (user, 2026-12-06: "Part of base")
MANAGE_ROLES = ("General Manager", "Billing Manager", "Management", "Accounts Officer", "Society Admin", BOARD_ROLE)
JOBS_REFRESH_MINUTES = 5  # how often the app asks for its jobs while it has a signal (also with pushes, as a fallback)
FEEDS = {"Present Reading": "present_reading", "Export Reading": "present_export_reading", "Maximum Demand (kW)": "mdi_kw"}
CATEGORIES = {"Single Phase": "SINGLE_PHASE", "Three Phase": "THREE_PHASE", "LT TOU": "LT_TOU", "Bidirectional": "BIDIRECTIONAL",
              "Multifunction": "MULTIFUNCTION"}
# Meter Profile.display_technology, as office staff read it -> the code the phone's recognition engine reads
DISPLAY_CODES = {"LCD seven-segment": "LCD_7SEG", "LED seven-segment": "LED_7SEG", "LCD dot matrix": "LCD_DOT_MATRIX", "Mechanical dial": "MECHANICAL"}
DEFAULT_PROFILE = {"Net Metering": "GENERIC-NET", "TOU": "GENERIC-3P-TOU"}  # by Meter.meter_type, for a meter with no profile of its own
FALLBACK_PROFILE = "GENERIC-1P"
UNIVERSAL = "UNIVERSAL"  # increment 71: for a meter without a profile of its own, on an app that fits it to the meter (0.3.0 on)
UNIVERSAL_FROM_APP = (0, 3, 0)
TRANSFORMERS_FROM_APP = (0, 4, 0)  # increment 76: transformer and feeder check meters are sent to apps that know them apart
PHOTO_KINDS = ("Display", "Meter", "Serial", "Abnormal", "Other")
# v1.8.0: meter replacement from the phone, filed as the society's Meter change request (Smart Field spec section 24)
REPLACE_REASONS = ("Damaged", "Burnt", "Stuck", "Upgrade", "Other")
REPLACE_PHOTO_KINDS = ("Old meter display", "New meter display", "New meter nameplate")
OPEN_REQUEST = ("Open", "In Progress")
PHOTO_MAX = 6 * 1024 * 1024
RATE_PER_MINUTE = 240
PASSWORD_TRIES, PASSWORD_WINDOW = 5, 600  # v1.9.0: wrong current passwords in change_password, and the seconds they count for
PASSWORD_MIN, PASSWORD_MAX = 8, 128
TXN = re.compile(r"[0-9A-Za-z-]{16,64}")


class Conflict(frappe.ValidationError):
	http_status_code = 409


class RateLimited(frappe.ValidationError):
	http_status_code = 429


class PhoneRefused(frappe.PermissionError):
	"""A refusal of the whole phone, not of one reading: the site's licence has no Meter Reading App, the user isn't (or is no longer)
	a meter reader, or the phone is blocked. The app sees `exc_type` "PhoneRefused", stops sending and keeps every reading queued,
	showing the message; any other 403 stays final for the one reading it was about (fix after increment 87)."""

	http_status_code = 403


def _refuse(message):
	"""Refuse the whole phone with the reason. Through frappe.throw, so the reason reaches the app in `_server_messages` also on a
	production server, where an error raised the plain way sends only its type."""
	frappe.throw(message, exc=PhoneRefused, title=_("Not allowed"))


# ---------------------------------------------------------------- policy
def settings() -> frappe._dict:
	"""Phone App Settings, with each value that was never saved taken as the field's default. A site upgraded to a version with
	new settings has no value for them until someone saves the form, and a Single then answers 0, which would switch a new rule
	off or set a size to nothing."""
	doc = frappe.get_cached_doc("Phone App Settings")
	saved = {r[0] for r in frappe.db.sql("select field from `tabSingles` where doctype = 'Phone App Settings'")}
	out = frappe._dict()
	for f in frappe.get_meta("Phone App Settings").fields:
		if f.fieldtype in ("Check", "Int"):
			out[f.fieldname] = cint(doc.get(f.fieldname) if f.fieldname in saved else f.default)
	return out


def policy() -> dict:
	s = settings()

	def within(field, low, high, default):
		return min(max(s[field], low), high) if s[field] else default

	return {"photo_for_manual": bool(s.photo_for_manual), "photo_for_abnormal": bool(s.photo_for_abnormal),
	        "gps_tolerance_m": s.gps_tolerance_m or 150, "offline_days": s.offline_days or 7,
	        # increment 70: what the phone does by itself. An app that doesn't know a key ignores it.
	        "serial_check_required": bool(s.serial_check_required),
	        "refresh_hours": min(max(s.refresh_hours, 0), 168),      # 0: only when the reader asks
	        "photo_keep_days": min(max(s.photo_keep_days, 0), 3650),  # 0: keep them
	        "photo_max_side": within("photo_max_side", 800, 4000, 1600), "photo_quality": within("photo_quality", 50, 95, 88),
	        "photos_wifi_only": bool(s.photos_wifi_only), "jobs_refresh_minutes": JOBS_REFRESH_MINUTES,
	        "push": _push_ready()}  # JOB-09: the server can push; the app then registers its push address


def _share(c):
	"""A confidence as a share of 1, whether the phone sent 0.96 or 96."""
	c = flt(c)
	return c / 100 if c > 1 else c


def _signal_notes(s, values, feeds, profile) -> list[str]:
	"""What the registers themselves say (increment 80; AI-MTR-03): the camera unsure of a reading that was accepted, a reading the
	camera was sure of that the reader changed, a reading typed with no camera reading, peak and off-peak that don't add up to the
	total. Only the unit registers that feed the bill (the total, and a net meter's export) are judged for the first three.

	What the phone sends (app 0.3.0+, from the phone app's session, 2026-12-02): a typed value is Manual with no confidence, the
	camera's own reading in ocr_value and its confidence in ocr_confidence; a camera value the reader confirmed on a guided capture
	arrives as OCR just under the profile's high level (0.89 by default), so a level above 88 here would flag those too."""
	notes = []
	least = (s.min_confidence_percent or 80) / 100
	labels = {r.register_id: r.label or r.register_id for r in profile.registers} if profile else {}
	for v in values or []:
		if v.register_id not in (feeds or {}) or v.get("value") in (None, ""):
			continue
		if feeds[v.register_id] == "mdi_kw":
			continue  # by design the phone never gives a demand (kW) page a high confidence: the reader ticks that they checked it
		name = labels.get(v.register_id) or v.register_id
		conf = _camera_confidence(v)
		if conf is None and v.source == "OCR" and v.get("confidence") is not None:
			conf = flt(v.confidence)  # a camera reading's own confidence is the camera's
		seen = cstr(v.get("ocr_value")).strip()
		if v.source == "OCR":
			if s.flag_low_confidence and conf is not None and _share(conf) < least:
				notes.append(_("Phone: the camera was only {0}% sure of {1}.").format(round(_share(conf) * 100), name))
		elif seen:
			try:
				differs = abs(flt(seen) - flt(v.value)) > 0.0001
			except Exception:  # noqa: BLE001
				differs = seen != cstr(v.get("raw_value")).strip()
			if s.flag_camera_overridden and differs and conf is not None and _share(conf) >= least:
				notes.append(_("Phone: the camera read {0} for {1} ({2}% sure); the reader typed {3}.").format(seen, name, round(_share(conf) * 100),
				                                                                                               cstr(v.get("raw_value") or v.value)))
		elif s.flag_typed_reading:
			notes.append(_("Phone: {0} was typed by the reader with no camera reading.").format(name))
	if s.flag_tou_mismatch and profile:
		by = {v.register_id: v for v in values or []}
		total = next((by[r.register_id] for r in profile.registers if r.maps_to == "Present Reading" and r.register_id in by), None)
		bands = [by[r.register_id] for r in profile.registers if cstr(r.tou_band).strip() and r.kind == "Cumulative" and r.direction != "Export"
		         and not r.maps_to and r.register_id in by]
		if total and len(bands) >= 2 and all(x.get("consumption") not in (None, "") for x in [total, *bands]):
			whole, parts = flt(total.consumption), sum(flt(x.consumption) for x in bands)
			if abs(whole - parts) > max(2, abs(whole) * 0.02):
				notes.append(_("Phone: peak and off-peak units ({0}) don't add up to the total's units ({1}).").format(f"{parts:,.0f}", f"{whole:,.0f}"))
	return notes


def _phone_notes(p, prop, values=None, feeds=None, profile=None) -> list[str]:
	"""What a session reports that a reviewer should see, by the rules in Phone App Settings. The reading is taken either way."""
	s = settings()
	notes = _signal_notes(s, values, feeds, profile) if not p.exception_code else []
	if s.flag_serial_mismatch and p.serial_check == "Mismatch confirmed by reader":
		notes.append(_("Phone: the number on the meter ({0}) differs from the assigned meter; the reader went on.").format(cstr(p.serial_seen)[:60] or "?"))
	if s.flag_far_from_property:
		d = _distance_m(flt(p.latitude), flt(p.longitude), flt(prop.latitude), flt(prop.longitude))
		limit = s.gps_tolerance_m or 150
		# the fix's own uncertainty is given the benefit of the doubt, as on the phone
		if d is not None and d - flt(p.gps_accuracy_m) > limit:
			notes.append(_("Phone: read {0} m from the property's registered location (limit {1} m).").format(d, limit))
	return notes


# ---------------------------------------------------------------- the phone's sign-in
def _hash(token: str) -> str:
	return hashlib.sha256(token.encode()).hexdigest()


def _device(token):
	"""The active Reader Phone of this token, or an AuthenticationError (the app then asks the reader to sign in again)."""
	d = token and frappe.db.get_value("Reader Phone", {"token_hash": _hash(cstr(token))},
	                                  ["name", "user", "status", "expires_on", "last_seen", "device_id", "app_version"], as_dict=True)
	if not d or d.status != "Active":
		frappe.throw(_("Sign in again."), frappe.AuthenticationError)
	if d.expires_on and get_datetime(d.expires_on) < now_datetime():
		frappe.throw(_("Your sign-in has expired. Sign in again."), frappe.AuthenticationError)
	if not cint(frappe.db.get_value("User", d.user, "enabled")):
		_refuse(_("This user is no longer a meter reader."))
	d.tabs = _require_access(d.user, _("This user is no longer a meter reader or field staff."))
	return d


def tabs_of(user) -> dict:
	"""What the phone offers this user (increment 89): readings for a meter reader where the licence has the Meter Reading App, jobs
	for field staff where it has Complaints and Field Jobs."""
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	roles = set(frappe.get_roles(user))
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	return {"readings": ROLE in roles and licensing.module_on(licensing.METER_APP),
	        "jobs": FIELD_ROLE in roles and licensing.module_on(licensing.COMPLAINTS),
	        "gate": GUARD_ROLE in roles and gate.any_on(),
	        "manage": bool(roles & set(MANAGE_ROLES)),  # v1.7: an app that doesn't know the key ignores it
	        "review": bool(roles & set(MANAGE_ROLES)) and rights.can("readings.view", user)}  # v1.8.0: the supervisor's review screen


def _require_access(user, not_staff) -> dict:
	"""The user's tabs, or the whole phone refused with the reason: not a reader or field staff at all, or the licence lacks the
	module their role needs (increment 87)."""
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	roles = set(frappe.get_roles(user))
	if not roles & {ROLE, FIELD_ROLE, GUARD_ROLE, *MANAGE_ROLES}:
		_refuse(not_staff)
	tabs = tabs_of(user)
	if not any(tabs.values()):
		module = licensing.METER_APP if ROLE in roles else licensing.COMPLAINTS if FIELD_ROLE in roles else licensing.RESIDENT_APP
		_refuse(licensing.module_refusal(module) or _("Gate passes aren't switched on for any society."))
	return tabs


def _require_module():
	"""The readers' app is a module of the licence (increment 87): without it the app is refused, with the reason."""
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	refused = licensing.module_refusal(licensing.METER_APP)
	if refused:
		_refuse(refused)


def _need(device, tab):
	"""A method of one tab, called by a user without it (the app hides the tab, so this is a stale or foreign call)."""
	if not (device.get("tabs") or {}).get(tab):
		frappe.throw({"readings": _("This user doesn't read meters."), "gate": _("This user doesn't work at the gate."),
		              "manage": _("This user has no management role.")}.get(
			tab, _("This user doesn't work field jobs.")), frappe.PermissionError)


def _rate_ok(device) -> bool:
	key = f"ums_field_rate|{frappe.local.site}|{device}|{int(time.time() // 60)}"
	count = frappe.cache.incr(key)
	if count == 1:
		frappe.cache.expire(key, 70)
	return count <= RATE_PER_MINUTE


def endpoint(fn):
	"""Make a function a field API method: POST only, the phone's token checked, the call run as the reader."""

	@functools.wraps(fn)
	def guarded(**kwargs):
		kwargs.pop("cmd", None)
		in_request = getattr(frappe.local, "request", None) is not None
		token = (frappe.get_request_header("X-Field-Token") if in_request else None) or kwargs.get("field_token")
		kwargs.pop("field_token", None)
		device = _device(token)
		if not _rate_ok(device.name):
			frappe.throw(_("Too many calls from this phone; it will try again shortly."), RateLimited)
		frappe.set_user(device.user)
		# the app says its version on every call (0.3.0 on): a phone updated without signing in again is served what it understands
		version = cstr(frappe.get_request_header("X-App-Version") if in_request else kwargs.pop("app_version_header", None)).strip()[:40]
		kwargs.pop("app_version_header", None)
		if version and version != device.app_version:
			frappe.db.set_value("Reader Phone", device.name, "app_version", version, update_modified=False)
			device.app_version = version
		if not device.last_seen or get_datetime(device.last_seen) < now_datetime() - timedelta(minutes=5):
			frappe.db.set_value("Reader Phone", device.name, "last_seen", now_datetime(), update_modified=False)
		return fn(device, **kwargs)

	return frappe.whitelist(allow_guest=True, methods=["POST"])(guarded)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def login(usr=None, pwd=None, device_id=None, device_name=None, app_version=None, otp=None):
	"""Sign a meter reader in on one phone. Wrong passwords count towards the site's lock-out, as on the sign-in page.

	v1.7 (FS-MGT-08): a user with the manage tab whose role has two-factor sign-in on at the desk also sends `otp`, the code from
	their authenticator app. Without it the answer is {"otp_needed": true} and no token; the app asks for the code and calls again."""
	usr, device_id = cstr(usr).strip(), cstr(device_id).strip()[:64]
	if not usr or not pwd or not device_id:
		frappe.throw(_("Send the user ID, the password and the phone's ID."))
	tracker = get_login_attempt_tracker(usr)  # refuses while the account is locked
	user = frappe.db.get_value("User", usr) or frappe.db.get_value("User", {"username": usr})
	try:
		if not user or user in ("Guest", "Administrator"):
			raise frappe.AuthenticationError
		check_password(user, pwd)
	except frappe.AuthenticationError:
		tracker.add_failure_attempt()
		frappe.throw(_("Wrong user ID or password."), frappe.AuthenticationError)
	if not cint(frappe.db.get_value("User", user, "enabled")):
		_refuse(_("This user isn't a meter reader."))
	tabs = _require_access(user, _("This user isn't a meter reader or field staff."))
	existing = frappe.db.get_value("Reader Phone", {"user": user, "device_id": device_id}, ["name", "status"], as_dict=True)
	if existing and existing.status == "Revoked":
		_refuse(_("This phone has been blocked. Ask your supervisor."))
	if tabs.get("manage") and second_factor_on(user):
		if not cstr(otp).strip():
			return {"otp_needed": True, "method": "OTP App", "api_version": VERSION}
		check_code(user, otp, tracker)
	tracker.add_success_attempt()  # after the code (v1.7): a right password alone doesn't clear the count of wrong codes
	token = frappe.generate_hash(length=48)
	days = settings().token_days or 30
	values = {"device_name": cstr(device_name)[:140] or None, "app_version": cstr(app_version)[:40] or None, "status": "Active",
	          "token_hash": _hash(token), "last_seen": now_datetime(), "expires_on": add_days(now_datetime(), days)}
	if existing:
		frappe.db.set_value("Reader Phone", existing.name, values)
	else:
		frappe.get_doc({"doctype": "Reader Phone", "user": user, "device_id": device_id, **values}).insert(ignore_permissions=True)
	return {"token": token, "user": user, "full_name": frappe.db.get_value("User", user, "full_name"), "expires_on": str(values["expires_on"]),
	        "server_time": str(now_datetime()), "api_version": VERSION, "policy": policy(), "tabs": tabs}


def second_factor_on(user) -> bool:
	"""Two-factor sign-in is on at the desk for one of the user's roles (FS-ACC-09), so the phone asks for the code too."""
	from frappe import twofactor  # noqa: PLC0415

	return bool(cint(frappe.db.get_single_value("System Settings", "enable_two_factor_auth")) and twofactor.two_factor_is_enabled_for_(user))


def check_code(user, otp, tracker=None):
	"""The authenticator app's code for the user, right now (one step either side for a slow clock). A wrong code counts towards
	the lock-out like a wrong password. A user who never set the authenticator up does that at the desk first."""
	import pyotp  # noqa: PLC0415
	from frappe import twofactor  # noqa: PLC0415

	if not twofactor.get_default(user + "_otplogin"):
		_refuse(_("Set up your authenticator app first: sign in to Smart UMS in a browser once, then sign in here."))
	if not pyotp.TOTP(twofactor.get_otpsecret_for_(user)).verify(re.sub(r"\D", "", cstr(otp)), valid_window=1):
		if tracker:
			tracker.add_failure_attempt()
		frappe.throw(_("Wrong code. Use the 6 digits your authenticator app shows now."), frappe.AuthenticationError)


@endpoint
def logout(device):
	frappe.db.set_value("Reader Phone", device.name, {"status": "Signed Out", "token_hash": None, "push_token": None})
	return {"signed_out": True}


def _push_ready() -> bool:
	from utility_billing.utility_billing import push  # noqa: PLC0415

	return bool(push.service_account())


@endpoint
def register_push(device, push_token=None, platform=None):
	"""The phone's push address for job and complaint alerts (JOB-09; it changes from time to time). Empty: no pushes."""
	token = cstr(push_token).strip()[:400] or None
	if token:  # one address, one phone record: a phone signed in as someone else takes it along
		for other in frappe.get_all("Reader Phone", filters={"push_token": token, "name": ["!=", device.name]}, pluck="name"):
			frappe.db.set_value("Reader Phone", other, "push_token", None, update_modified=False)
	frappe.db.set_value("Reader Phone", device.name, {"push_token": token, "platform": cstr(platform)[:40] or None}, update_modified=False)
	return {"ok": True, "push": _push_ready()}


# ---------------------------------------------------------------- what a route needs
def profile_view(p) -> dict:
	"""A Meter Profile in the shape the app's recognition engine reads."""
	extra = frappe.parse_json(p.extra) if p.extra else {}
	return {
		"id": p.name, "version": cint(p.version) or 1, "manufacturer": p.manufacturer, "model": p.model,
		"category": CATEGORIES.get(p.category, "SINGLE_PHASE"),
		"display": {"technology": DISPLAY_CODES.get(p.display_technology, p.display_technology or "LCD_7SEG"), "cycling": bool(cint(p.cycling))},
		"registers": [{
			"id": r.register_id, "label": r.label, "labelUr": r.label_ur or "", "obis": r.obis or None,
			"displayIds": [x.strip() for x in cstr(r.display_ids).split(",") if x.strip()], "unit": r.unit,
			"kind": (r.kind or "Cumulative").upper(), "direction": (r.direction or "NONE").upper(), "touBand": r.tou_band or None,
			"integerDigits": cint(r.integer_digits), "decimals": cint(r.decimals),
			"maxDecimals": cint(r.max_decimals) if cint(r.max_decimals) > cint(r.decimals) else None,
			"required": bool(cint(r.required) or r.required_for),
			"mapsTo": FEEDS.get(r.maps_to)} for r in p.registers],
		"relations": extra.get("relations") or [], "statusCodes": extra.get("statusCodes") or [],
		"thresholds": {"high": flt(p.high_confidence) or 0.9, "medium": flt(p.medium_confidence) or 0.7},
	}


def _app_version(text) -> tuple:
	try:
		return tuple(int(x) for x in re.findall(r"\d+", cstr(text))[:3])
	except ValueError:
		return ()


def _profile_of(meter, published: set, universal: bool = False):
	"""A meter's own profile if it has a published one; else, for an app that can fit it, the profile for every meter; else the
	generic profile of its type (what apps before 0.3.0 understand)."""
	own = meter.get("meter_profile")
	if own and own in published:
		return own
	if universal and UNIVERSAL in published:
		return UNIVERSAL
	default = DEFAULT_PROFILE.get(meter.get("meter_type"), FALLBACK_PROFILE)
	return default if default in published else None


def _types(meter, row) -> set:
	"""The meter types an account counts as, for "Required For Meter Types": its meter's type, and Net Metering when it is."""
	return {t for t in (meter.get("meter_type"), "Net Metering" if cint(row.net_metering) else None) if t}


def _required(profile, types: set) -> list:
	"""The registers this account's reading needs, by the profile's rows: "Required For Meter Types" when set, else the tick."""
	out = []
	for r in profile.registers:
		if r.required_for:
			wanted = {t.strip() for t in r.required_for.split(",")}
			if "All" in wanted or wanted & types:
				out.append(r.register_id)
		elif cint(r.required):
			out.append(r.register_id)
	return out


def _offered(profile, types: set, s) -> list:
	"""The registers the phone shows for this meter (increment 76; user, 2026-12-01: "lets just focus on capturing total import,
	export reading and MDI"): the totals and MDI; a net-metered meter's export; peak and off-peak, and kVArh, only where Phone App
	Settings says so. A register that feeds billing is always offered."""
	out = []
	for r in profile.registers:
		if r.maps_to in ("Present Reading", "Maximum Demand (kW)"):
			out.append(r.register_id)
		elif r.tou_band:
			if s.read_tou and (r.direction != "Export" or "Net Metering" in types):
				out.append(r.register_id)
		elif r.direction == "Export":
			if "Net Metering" in types:
				out.append(r.register_id)
		elif (r.unit or "").lower() == "kvarh":
			if s.read_kvarh:
				out.append(r.register_id)
		else:
			out.append(r.register_id)
	return out


def _learned(meter) -> dict:
	try:
		data = json.loads(meter.get("display_format") or "{}")
	except ValueError:
		return {}
	return {k: cint(v) for k, v in data.items() if isinstance(v, int | float | str) and 0 <= cint(v) <= 6}


LEARN_GPS_M = 30  # v1.8.0: a reading's GPS fix at least this good gives a place with no location its location


def _learn_location(doctype: str, name: str | None, p, session: str) -> None:
	"""A Property, Transformer or Feeder with no location takes it from an applied reading taken there with a good GPS fix (Smart Field's
	route map, v1.8.0). A location already set is never changed; the record's timeline says where the location came from."""
	lat, lng, acc = flt(p.latitude), flt(p.longitude), flt(p.gps_accuracy_m)
	if not name or not lat or not lng or not 0 < acc <= LEARN_GPS_M or not (-90 <= lat <= 90 and -180 <= lng <= 180):
		return
	have = frappe.db.get_value(doctype, name, ["latitude", "longitude"], as_dict=True)
	if not have or flt(have.latitude) or flt(have.longitude):
		return
	frappe.db.set_value(doctype, name, {"latitude": lat, "longitude": lng})
	frappe.get_doc(doctype, name).add_comment("Info", _("Location {0}, {1} taken from reading {2} (GPS within {3} m).").format(
		round(lat, 6), round(lng, 6), session, round(acc)))


def _learn_display(meter: str, values) -> None:
	"""What this meter's display showed, kept on the Meter: the decimals of each value read or typed with a point. A value without
	a point says nothing (a reader may leave the decimals off). The latest sighting wins."""
	if not meter:
		return
	seen = {}
	for v in values:
		raw = cstr(v.get("raw_value")).strip()
		if "." in raw and raw.replace(".", "", 1).isdigit():
			seen[cstr(v.register_id)[:140]] = len(raw.split(".", 1)[1])
	if not seen:
		return
	learned = _learned(frappe._dict(display_format=frappe.db.get_value("Meter", meter, "display_format")))
	if all(learned.get(k) == d for k, d in seen.items()):
		return
	learned.update(seen)
	frappe.db.set_value("Meter", meter, "display_format", json.dumps(learned, sort_keys=True), update_modified=False)


def _expected(row):
	"""The expected consumption of the main register, in the display's own units (the multiplier taken out again). Called inside
	readcache.for_cycle with the cycle's accounts primed, so the history comes from memory, not one query per meter."""
	try:
		legacy = not cint(row.net_metering)
		tolerance = (readcache.society_info(row.society) or frappe._dict()).get("reading_tolerance_percent")
		rng = engine.expected_range(readings.monthly_history(row.connection, row.billing_month, 3, legacy=legacy),
		                            readings.same_month_last_year(row.connection, row.billing_month, legacy=legacy),
		                            tolerance if tolerance is not None else 50)
	except Exception:
		return None
	if not rng:
		return None
	m = flt(row.multiplier) or 1
	return {"low": flt(rng[1]) / m, "high": flt(rng[2]) / m}


TYPICAL_HIGH = 3  # v1.7.9: with no history, a reading above 3 times the category's typical use is questioned on the phone


def _typical(cycle) -> dict:
	"""{consumer category: median monthly units} of the cycle's society and utility over the 3 months before it, and {None: the
	median of all}: the expected use of a meter with no history of its own (v1.7.9, Smart Field test: 99,999 against 500 passed
	unquestioned on a new meter). From this system's actual readings, else from the previous system's bills."""
	import statistics  # noqa: PLC0415

	since = add_months(get_first_day(cycle.billing_month), -3)
	args = {"soc": cycle.society, "utility": cycle.utility, "a": since, "z": get_first_day(cycle.billing_month)}
	rows = frappe.db.sql("""select c.consumer_category cat, r.units from `tabMeter Reading` r join `tabConnection` c on c.name = r.connection
	                        where r.society = %(soc)s and c.utility = %(utility)s and r.billing_month >= %(a)s and r.billing_month < %(z)s
	                          and r.status in ('Valid', 'Approved') and r.consumption_type = 'Actual' and r.units > 0""", args, as_dict=True) 		or frappe.db.sql("""select c.consumer_category cat, l.units from `tabLegacy Bill` l join `tabConnection` c on c.name = l.connection
	                        where l.society = %(soc)s and c.utility = %(utility)s and l.billing_month >= %(a)s and l.billing_month < %(z)s
	                          and l.units > 0""", args, as_dict=True)
	by = {}
	for r in rows:
		by.setdefault(r.cat, []).append(flt(r.units))
		by.setdefault(None, []).append(flt(r.units))
	return {cat: statistics.median(units) for cat, units in by.items() if len(units) >= 3}


def _by_category(row, typical, categories):
	t = typical.get(categories.get(row.connection)) or typical.get(None)
	if not t:
		return None
	return {"low": 0.0, "high": flt(t * TYPICAL_HIGH / (flt(row.multiplier) or 1), 2), "basis": "category"}


def _previous_registers(rows) -> dict:
	"""{reading: {register_id: value}}: every register of the meter's last phone session before this one, for the registers that
	don't feed billing (peak, off-peak, kVArh...). Two queries for the whole route."""
	if not rows:
		return {}
	sessions = frappe.db.sql(
		"""select name, connection, meter, meter_reading from `tabPhone Reading Session`
		   where result = 'Applied' and connection in %s order by captured_at desc""", ([r.connection for r in rows],), as_dict=True)
	by_meter = {}
	for s in sessions:  # newest first
		by_meter.setdefault((s.connection, s.meter), []).append(s)
	last = {}
	for r in rows:
		s = next((s for s in by_meter.get((r.connection, r.meter), []) if s.meter_reading != r.name), None)
		if s:
			last[r.name] = s.name
	if not last:
		return {}
	values = {}
	for v in frappe.db.sql("""select parent, register_id, value from `tabPhone Reading Value`
	                          where parenttype = 'Phone Reading Session' and parent in %s""", (list(set(last.values())),), as_dict=True):
		values.setdefault(v.parent, {})[v.register_id] = flt(v.value)
	return {reading: values.get(session, {}) for reading, session in last.items()}


def _transformer_assignments(user, profile, conf) -> list:
	"""The reader's transformer and feeder check meters of the open cycles (Check Meter Reading), in the same shape as a consumer's
	meter, marked kind "transformer". Read on the profile for every meter: the total, and MDI offered."""
	if not profile:
		return []
	rows = frappe.db.sql(
		"""select r.name, r.reading_cycle, r.society, r.billing_month, r.meter, r.measures, r.feeder, r.transformer, r.route, r.route_sequence,
		          r.status, r.previous_reading, r.present_reading, r.reading_date, r.multiplier, r.field_reading
		   from `tabCheck Meter Reading` r join `tabReading Cycle` c on c.name = r.reading_cycle
		   where c.status != 'Closed' and r.assigned_reader = %s order by r.reading_cycle, r.route, r.route_sequence, r.name""", user, as_dict=True)
	if not rows:
		return []
	meters = {m.name: m for m in frappe.get_all("Meter", filters={"name": ["in", [r.meter for r in rows]]},
	                                            fields=["name", "serial_no", "make", "meter_type", "digits", "display_format"])}
	places = {}
	for dt, names in (("Transformer", {r.transformer for r in rows if r.transformer}), ("Feeder", {r.feeder for r in rows if r.feeder})):
		fields = ["name", "latitude", "longitude", "location"] if dt == "Transformer" else ["name", "latitude", "longitude", "feeder_name as location"]
		for p in frappe.get_all(dt, filters={"name": ["in", list(names) or [""]]}, fields=fields):
			places[(dt, p.name)] = p
	offered = [r.register_id for r in profile.registers if r.maps_to in ("Present Reading", "Maximum Demand (kW)")]
	total = [r.register_id for r in profile.registers if r.maps_to == "Present Reading"]
	out = []
	for r in rows:
		meter = meters.get(r.meter) or frappe._dict()
		place = places.get(("Transformer", r.transformer)) or places.get(("Feeder", r.feeder)) or frappe._dict()
		out.append({
			"kind": "transformer", "reading": r.name, "cycle": r.reading_cycle, "billing_month": str(r.billing_month)[:7], "society": r.society,
			"reference_no": r.transformer or r.feeder or r.meter, "consumer_name": r.measures or r.meter, "address": place.get("location") or "",
			"latitude": flt(place.get("latitude")) or None, "longitude": flt(place.get("longitude")) or None,
			"meter_no": meter.get("serial_no") or r.meter, "make": meter.get("make"), "meter_type": meter.get("meter_type"), "meter_type_ur": urdu.ur(meter.get("meter_type")),
			"profile_id": profile.name, "digits": cint(meter.get("digits")) or engine.DEFAULT_DIGITS, "multiplier": flt(r.multiplier) or 1,
			"net_metering": False, "status": "Pending" if r.status == "Pending" else "Valid",
			"previous": {"present_reading": flt(r.previous_reading), "present_export_reading": 0.0}, "previous_registers": {},
			"previous_reading_date": None, "expected": None, "required_registers": total, "offered_registers": offered,
			"display_format": _learned(meter), "route": r.route or None, "sequence": cint(r.route_sequence), "note": None,
			"done": {"reading_date": str(r.reading_date), "present_reading": flt(r.present_reading), "exception_code": None, "source": "Mobile",
			         "txn_id": r.field_reading} if r.status == "Read" else None,
		})
	return out


def _submit_transformer(device, p, txn, request_hash):
	"""A transformer or feeder check meter's reading from the phone: to its Check Meter Reading, with the session kept beside it."""
	r = frappe.get_doc("Check Meter Reading", p.reading)
	if r.assigned_reader != device.user:
		frappe.throw(_("This meter has been given to another reader."), Conflict)
	if frappe.db.get_value("Reading Cycle", r.reading_cycle, "status") == "Closed":
		frappe.throw(_("The reading cycle is closed; this reading can't be taken any more."), Conflict)
	profile = frappe.get_doc("Meter Profile", p.profile_id) if p.profile_id and frappe.db.exists("Meter Profile", p.profile_id) else None
	feeds = {row.register_id: FEEDS[row.maps_to] for row in profile.registers if row.maps_to} if profile else {}
	values = [frappe._dict(v) for v in (p.get("values") or []) if isinstance(v, dict) and v.get("register_id")]
	taken, clock_note = _reading_time(p.captured_at, None)
	notes = [x for x in (cstr(p.remarks).strip(), cstr(p.confirmations).strip()) if x]
	if p.exception_code:
		if not frappe.db.get_value("Reading Exception Code", {"name": p.exception_code, "enabled": 1}):
			frappe.throw(_("{0} isn't a not-read reason in use.").format(p.exception_code))
		r.remarks = "; ".join([_("Not read: {0}").format(p.exception_code), *notes])[:1000]
	else:
		given = {feeds[v.register_id]: flt(v.value) for v in values if v.register_id in feeds and v.get("value") not in (None, "")}
		if "present_reading" not in given:
			frappe.throw(_("The reading has no value for the meter's main register."))
		r.present_reading = given["present_reading"]
		r.mdi_kw = given.get("mdi_kw") or r.mdi_kw
		r.reading_date = taken.date()
		# a reading below the previous one needs its reason: what the reader confirmed on the phone (roll-over, lower than before)
		r.remarks = ("; ".join([_("From the phone"), *notes]) if notes else r.remarks or (
			_("From the phone: lower than the previous reading") if flt(r.present_reading) < flt(r.previous_reading) else None))
	r.source = "Mobile"
	r.flags.ignore_permissions = True
	r.save()
	place = (frappe.db.get_value("Transformer", r.transformer, ["latitude", "longitude"], as_dict=True) if r.transformer else
	         frappe.db.get_value("Feeder", r.feeder, ["latitude", "longitude"], as_dict=True) if r.feeder else None) or frappe._dict()
	out = {"txn_id": txn, "reading": r.name, "status": r.status, "units": flt(r.units), "checks": None,
	       "reading_date": str(r.reading_date) if r.reading_date else None, "clock_note": clock_note}
	for old in frappe.get_all("Phone Reading Session", filters={"check_meter_reading": r.name, "result": "Applied"}, pluck="name"):
		frappe.db.set_value("Phone Reading Session", old, "result", "Superseded", update_modified=False)
	fr = frappe.get_doc({
		"doctype": "Phone Reading Session", "check_meter_reading": r.name, "society": r.society, "meter": r.meter, "reader": device.user,
		"device": device.name, "result": "Applied", "reading_status": r.status, "captured_at": p.captured_at and taken, "received_at": now_datetime(),
		"clock_note": clock_note, "app_version": cstr(p.app_version)[:40] or None, "meter_profile": cstr(p.profile_id)[:140] or None,
		"profile_version": cint(p.profile_version),
		"serial_check": p.serial_check if p.serial_check in ("Matched", "Mismatch confirmed by reader") else "Not checked",
		"serial_seen": cstr(p.serial_seen)[:140] or None, "exception_code": p.exception_code or None, "remarks": cstr(p.remarks)[:1000] or None,
		"latitude": flt(p.latitude) or None, "longitude": flt(p.longitude) or None, "gps_accuracy_m": flt(p.gps_accuracy_m) or None,
		"distance_m": _distance_m(flt(p.latitude), flt(p.longitude), flt(place.latitude), flt(place.longitude)),
		"confirmations": cstr(p.confirmations)[:2000] or None, "audit": frappe.as_json(p.audit) if p.audit else None,
		"request_hash": request_hash, "response": json.dumps(out, default=str), "values": _value_rows(values)})
	fr.name = txn
	fr.insert(ignore_permissions=True)
	frappe.db.set_value("Check Meter Reading", r.name, "field_reading", fr.name, update_modified=False)
	if r.transformer:
		_learn_location("Transformer", r.transformer, p, fr.name)
	else:
		_learn_location("Feeder", r.feeder, p, fr.name)
	if not p.exception_code:
		_learn_display(r.meter, values)
	return out


@endpoint
def sync_down(device):
	"""Everything the reader's phone needs to work a route offline: the readings assigned to this reader in open cycles, the
	published meter profiles, the not-read reasons and the policy."""
	_need(device, "readings")
	rows = frappe.db.sql(
		"""select r.name, r.reading_cycle, r.connection, r.consumer_name, r.property, r.society, r.billing_month, r.meter, r.status,
		          r.previous_reading, r.previous_reading_date, r.previous_export_reading, r.present_reading, r.reading_date,
		          r.exception_code, r.source, r.net_metering, r.smart_meter, r.multiplier, r.digits, r.route, r.route_sequence,
		          r.review_note, r.field_reading
		   from `tabMeter Reading` r join `tabReading Cycle` c on c.name = r.reading_cycle
		   where c.status != 'Closed' and r.assigned_reader = %s and (r.smart_meter = 0 or r.smart_meter_mute = 1)
		   order by r.reading_cycle, r.route, r.route_sequence, r.name""", device.user, as_dict=True)
	profiles = [frappe.get_doc("Meter Profile", n) for n in frappe.get_all("Meter Profile", filters={"status": "Published"}, pluck="name")]
	published = {p.name for p in profiles}
	by_name = {p.name: p for p in profiles}
	universal = _app_version(device.get("app_version")) >= UNIVERSAL_FROM_APP
	conf = settings()
	meters = {m.name: m for m in frappe.get_all("Meter", filters={"name": ["in", list({r.meter for r in rows if r.meter}) or [""]]},
	                                            fields=["name", "serial_no", "make", "meter_type", "meter_profile", "display_format"])}
	props = {p.name: p for p in frappe.get_all("Property", filters={"name": ["in", list({r.property for r in rows if r.property}) or [""]]},
	                                           fields=["name", "property_no", "sector", "block", "latitude", "longitude"])}
	previous_registers = _previous_registers(rows)
	expected = {}
	# the expected range needs each account's past readings: read for a whole cycle at a time (readcache), as the cycle's own bulk
	# work does, instead of several queries per meter (a 1,000-meter route took 3 to 4 s, 2026-11-30)
	for cycle_name in dict.fromkeys(r.reading_cycle for r in rows):
		cycle = frappe.db.get_value("Reading Cycle", cycle_name, ["name", "society", "utility", "billing_month", "status"], as_dict=True)
		in_cycle = [r for r in rows if r.reading_cycle == cycle_name]
		typical = None
		categories = dict(frappe.get_all("Connection", filters={"name": ["in", [r.connection for r in in_cycle] or ["-"]]},
		                                 fields=["name", "consumer_category"], as_list=True))
		with readcache.for_cycle(cycle):
			readcache.prime([r.connection for r in in_cycle], history=True)
			for r in in_cycle:
				expected[r.name] = _expected(r)
				if expected[r.name] is None and not cint(r.net_metering):
					typical = _typical(cycle) if typical is None else typical
					expected[r.name] = _by_category(r, typical, categories)
	assignments = []
	for r in rows:
		meter, prop = meters.get(r.meter) or frappe._dict(), props.get(r.property) or frappe._dict()
		registers = previous_registers.get(r.name, {})
		profile_id = _profile_of(meter, published, universal)
		offered = _offered(by_name[profile_id], _types(meter, r), conf) if profile_id else None
		assignments.append({
			"kind": "consumer",
			"reading": r.name, "cycle": r.reading_cycle, "billing_month": str(r.billing_month)[:7], "society": r.society,
			"reference_no": r.connection, "consumer_name": r.consumer_name,
			"address": " ".join(x for x in (prop.get("property_no"), prop.get("block"), prop.get("sector")) if x),
			"latitude": flt(prop.get("latitude")) or None, "longitude": flt(prop.get("longitude")) or None,
			"meter_no": meter.get("serial_no") or r.meter, "make": meter.get("make"), "meter_type": meter.get("meter_type"), "meter_type_ur": urdu.ur(meter.get("meter_type")),
			"profile_id": profile_id, "digits": cint(r.digits) or engine.DEFAULT_DIGITS, "multiplier": flt(r.multiplier) or 1,
			"net_metering": bool(cint(r.net_metering)), "status": r.status,
			"previous": {"present_reading": flt(r.previous_reading), "present_export_reading": flt(r.previous_export_reading)},
			"previous_registers": registers, "previous_reading_date": str(r.previous_reading_date) if r.previous_reading_date else None,
			"expected": expected.get(r.name),
			# increment 71: what this account's reading needs, and what this meter's display showed before
			"required_registers": [x for x in _required(by_name[profile_id], _types(meter, r)) if x in offered] if profile_id else None,
			"offered_registers": offered,
			"display_format": _learned(meter),
			"route": r.route or None, "sequence": cint(r.route_sequence),
			"note": r.review_note if r.status == "Re-read Requested" else None,
			"done": {"reading_date": str(r.reading_date), "present_reading": flt(r.present_reading), "exception_code": r.exception_code,
			         "source": r.source, "txn_id": r.field_reading} if (r.reading_date or r.exception_code) else None,
		})
	open_changes = _open_meter_changes([r.connection for r in rows])
	for a in assignments:
		a["open_meter_change"] = open_changes.get(a["reference_no"])
	if _app_version(device.get("app_version")) >= TRANSFORMERS_FROM_APP:
		assignments += _transformer_assignments(device.user, by_name.get(UNIVERSAL), conf)
	frappe.db.set_value("Reader Phone", device.name, {"last_list_at": now_datetime(), "last_list_count": len(assignments)}, update_modified=False)
	return {
		"server_time": str(now_datetime()), "api_version": VERSION, "policy": policy(), "tabs": device.tabs, "assignments": assignments,
		"can_replace_meter": True,  # v1.8.0: every reader may file a meter change from the phone; the Billing Manager approves it
		"profiles": [profile_view(p) for p in profiles],
		"exception_codes": [{**c, "code_ur": urdu.ur(c.code), "description_ur": urdu.ur(c.description)}  # v1.7.9: Urdu beside the English
		                    for c in frappe.get_all("Reading Exception Code", filters={"enabled": 1}, fields=["code", "description"], order_by="code")],
	}


# ---------------------------------------------------------------- a reading session
def _request_hash(payload) -> str:
	return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _reading_time(captured_at, previous_date):
	"""When the reading was taken. A phone clock that can't be right isn't believed: the server's time is used and the fact kept."""
	now = now_datetime()
	try:
		captured = get_datetime(captured_at) if captured_at else None
	except Exception:
		captured = None
	if not captured:
		return now, _("The phone sent no time; the server's time was used.")
	if captured > now + timedelta(minutes=15) or captured < now - timedelta(days=45) or (previous_date and captured.date() < getdate(previous_date)):
		return now, _("The phone's clock said {0}; the server's time was used.").format(captured.strftime("%Y-%m-%d %H:%M"))
	return captured, None


def _distance_m(lat1, lon1, lat2, lon2):
	from math import asin, cos, radians, sin, sqrt  # noqa: PLC0415

	if not (lat1 and lon1 and lat2 and lon2):
		return None
	dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
	a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
	return round(6371000 * 2 * asin(sqrt(a)))


def _camera_confidence(v):
	c = v.get("ocr_confidence") if v.get("ocr_confidence") is not None else (v.get("confidence") if v.get("ocr_value") else None)
	return flt(c) if c is not None else None


@endpoint
def submit_reading(device, reading=None):
	"""Take one reading session from the phone. `reading` is {txn_id, reading, captured_at, profile_id, profile_version,
	values: [{register_id, raw_value, value, source (OCR|Manual), confidence, ocr_value, ocr_text, previous_value, consumption,
	unavailable_reason, findings}], exception_code, remarks, serial_check, serial_seen, latitude, longitude, gps_accuracy_m,
	confirmations, audit, app_version}. The same txn_id sent again gets the first answer and changes nothing."""
	_need(device, "readings")
	p = frappe._dict(frappe.parse_json(reading) if isinstance(reading, str) else (reading or {}))
	txn = cstr(p.txn_id).strip()
	if not TXN.fullmatch(txn):
		frappe.throw(_("The reading has no valid transaction ID."))
	request_hash = _request_hash(p)
	earlier = frappe.db.get_value("Phone Reading Session", txn, ["request_hash", "response", "reader"], as_dict=True)
	if earlier:
		if earlier.reader != device.user or earlier.request_hash != request_hash:
			frappe.throw(_("Transaction {0} was already used for a different reading.").format(txn), Conflict)
		return json.loads(earlier.response)

	if p.reading and (p.kind == "transformer" or not frappe.db.exists("Meter Reading", p.reading)) and frappe.db.exists("Check Meter Reading", p.reading):
		return _submit_transformer(device, p, txn, request_hash)
	if not p.reading or not frappe.db.exists("Meter Reading", p.reading):
		frappe.throw(_("This reading is no longer on the list. Refresh your assignments."), frappe.DoesNotExistError)
	r = frappe.get_doc("Meter Reading", p.reading)
	if r.assigned_reader != device.user:
		frappe.throw(_("This meter has been given to another reader."), Conflict)
	if frappe.db.get_value("Reading Cycle", r.reading_cycle, "status") == "Closed":
		frappe.throw(_("The reading cycle is closed; this reading can't be taken any more."), Conflict)
	if r.status in ("Approved", "Estimated"):
		frappe.throw(_("This reading was already settled in the office ({0}). Ask your supervisor for a re-read.").format(r.status), Conflict)

	profile = frappe.get_doc("Meter Profile", p.profile_id) if p.profile_id and frappe.db.exists("Meter Profile", p.profile_id) else None
	feeds = {row.register_id: FEEDS[row.maps_to] for row in profile.registers if row.maps_to} if profile else {}
	values = [frappe._dict(v) for v in (p.get("values") or []) if isinstance(v, dict) and v.get("register_id")]
	taken, clock_note = _reading_time(p.captured_at, r.previous_reading_date)

	if p.exception_code:
		if not frappe.db.get_value("Reading Exception Code", {"name": p.exception_code, "enabled": 1}):
			frappe.throw(_("{0} isn't a not-read reason in use.").format(p.exception_code))
		r.exception_code = p.exception_code
	else:
		given = {feeds[v.register_id]: flt(v.value) for v in values if v.register_id in feeds and v.get("value") not in (None, "")}
		if "present_reading" not in given:
			frappe.throw(_("The reading has no value for the meter's main register."))
		r.exception_code = None
		r.present_reading = given["present_reading"]
		if "present_export_reading" in given and cint(r.net_metering):
			r.present_export_reading = given["present_export_reading"]
		if "mdi_kw" in given:
			r.mdi_kw = given["mdi_kw"]
	r.reading_date = taken.date()
	r.source = "Mobile"
	prop = frappe.db.get_value("Property", r.property, ["latitude", "longitude"], as_dict=True) or frappe._dict()
	r.phone_review_note = "\n".join(_phone_notes(p, prop, values, feeds, profile)) or None  # each session's own: a re-read without the problem clears it
	if r.status == "Re-read Requested":
		r.status = "Pending"  # the re-read is here: it is checked afresh even when it confirms the first reading
	r.flags.ignore_permissions = True
	r.save()  # the reading rules decide: Valid, Flagged for review, or refused with the reason (nothing is then kept)

	out = {"txn_id": txn, "reading": r.name, "status": r.status, "units": flt(r.units), "checks": r.checks or None,
	       "reading_date": str(r.reading_date), "clock_note": clock_note}
	for old in frappe.get_all("Phone Reading Session", filters={"meter_reading": r.name, "result": "Applied"}, pluck="name"):
		frappe.db.set_value("Phone Reading Session", old, "result", "Superseded", update_modified=False)  # kept as history, never deleted
	fr = frappe.get_doc({
		"doctype": "Phone Reading Session", "meter_reading": r.name, "connection": r.connection, "society": r.society, "meter": r.meter,
		"reader": device.user, "device": device.name, "result": "Applied", "reading_status": r.status, "captured_at": p.captured_at and taken,
		"received_at": now_datetime(), "clock_note": clock_note, "app_version": cstr(p.app_version)[:40] or None,
		"meter_profile": cstr(p.profile_id)[:140] or None, "profile_version": cint(p.profile_version),
		"serial_check": p.serial_check if p.serial_check in ("Matched", "Mismatch confirmed by reader") else "Not checked",
		"serial_seen": cstr(p.serial_seen)[:140] or None, "exception_code": p.exception_code or None, "remarks": cstr(p.remarks)[:1000] or None,
		"latitude": flt(p.latitude) or None, "longitude": flt(p.longitude) or None, "gps_accuracy_m": flt(p.gps_accuracy_m) or None,
		"distance_m": _distance_m(flt(p.latitude), flt(p.longitude), flt(prop.latitude), flt(prop.longitude)),
		"confirmations": cstr(p.confirmations)[:2000] or None, "audit": frappe.as_json(p.audit) if p.audit else None,
		"request_hash": request_hash, "response": json.dumps(out, default=str), "values": _value_rows(values),
	})
	fr.name = txn
	fr.insert(ignore_permissions=True)
	frappe.db.set_value("Meter Reading", r.name, "field_reading", fr.name, update_modified=False)
	_learn_location("Property", r.property, p, fr.name)
	if not p.exception_code:
		_learn_display(r.meter, values)
	frappe.get_doc("Reading Cycle", r.reading_cycle).refresh_counts()
	return out


def _value_rows(values) -> list:
	return [{
			"register_id": cstr(v.register_id)[:140], "obis": cstr(v.obis)[:140] or None, "raw_value": cstr(v.raw_value)[:140] or None,
			"value": flt(v.value) if v.get("value") not in (None, "") else None, "unit": cstr(v.unit)[:20] or None, "decimals": cint(v.decimals),
			"previous_value": flt(v.previous_value) if v.get("previous_value") not in (None, "") else None,
			"consumption": flt(v.consumption) if v.get("consumption") not in (None, "") else None,
			"source": "OCR" if v.source == "OCR" else "Manual",
			# a typed value has no confidence of its own; what the camera made of the display keeps its own (increment 70)
			"confidence": flt(v.confidence) if v.get("confidence") is not None and v.source == "OCR" else None,
			"ocr_confidence": _camera_confidence(v),
			"ocr_value": cstr(v.ocr_value)[:140] or None, "ocr_text": cstr(v.ocr_text)[:500] or None,
			"unavailable_reason": cstr(v.unavailable_reason)[:140] or None, "findings": cstr(v.findings)[:500] or None} for v in values]


# the meter's total registers whose snaps go on the bill (user, 2026-12-01): the total (import) reading always, the total export of
# a net meter; peak, off-peak and MDI snaps are kept on the Phone Reading Session for the record
BILL_PHOTO = {"Present Reading": "photo", "Export Reading": "export_photo"}
LEGACY_TOTALS = {"KWH_TOTAL": "photo", "KWH_IMPORT": "photo", "KWH_EXPORT": "export_photo"}


def _bill_photo_field(fr, register_id):
	"""Which of the reading's photos a display photo is: "photo" (total / import), "export_photo", or None (a register that isn't
	billed). A photo with no register (an app that doesn't say, a meter with one register) is the reading's photo."""
	register_id = cstr(register_id).strip()
	if not register_id:
		return "photo"
	feeds = {}
	if fr.meter_profile and frappe.db.exists("Meter Profile", fr.meter_profile):
		feeds = {r.register_id: r.maps_to for r in frappe.get_doc("Meter Profile", fr.meter_profile).registers}
	if register_id in feeds:
		return BILL_PHOTO.get(feeds[register_id])
	return LEGACY_TOTALS.get(register_id)


@endpoint
def upload_photo(device, txn_id=None, kind="Display", sha256=None, register_id=None, taken_at=None, content_b64=None):
	"""One photograph of a reading session already submitted: multipart field `file` (JPEG or PNG). A photo already held
	(same SHA-256) is acknowledged, not stored twice. The display photo of the total (import) register becomes the reading's photo,
	that of a net meter's total export its export photo; both are printed on the bill. A retaken photo replaces the earlier one."""
	_need(device, "readings")
	if kind in REPLACE_PHOTO_KINDS:
		return _replacement_photo(device, txn_id, kind, sha256, content_b64)
	if not txn_id or not frappe.db.exists("Phone Reading Session", txn_id):
		frappe.throw(_("Send the reading before its photographs."), frappe.DoesNotExistError)
	fr = frappe.get_doc("Phone Reading Session", txn_id)
	if fr.reader != device.user:
		frappe.throw(_("This reading belongs to another reader."), frappe.PermissionError)
	upload = frappe.request.files.get("file") if getattr(frappe.local, "request", None) is not None and frappe.request.files else None
	content = upload.stream.read() if upload else (base64.b64decode(content_b64) if content_b64 else b"")
	if not content or len(content) > PHOTO_MAX:
		frappe.throw(_("Send one photograph of at most {0} MB.").format(PHOTO_MAX // (1024 * 1024)))
	png = content[:8] == b"\x89PNG\r\n\x1a\n"
	if content[:3] != b"\xff\xd8\xff" and not png:
		frappe.throw(_("The photograph must be a JPEG or PNG image."))
	digest = hashlib.sha256(content).hexdigest()
	if sha256 and cstr(sha256).lower() != digest:
		frappe.throw(_("The photograph arrived damaged; it will be sent again."))
	kind = kind if kind in PHOTO_KINDS else "Other"
	held = next((row for row in fr.photos if row.sha256 == digest), None)
	if held:
		return {"txn_id": fr.name, "sha256": digest, "file_url": held.photo, "duplicate": True}
	file = frappe.get_doc({"doctype": "File", "file_name": f"{fr.name}-{kind.lower()}-{digest[:8]}.{'png' if png else 'jpg'}",
	                       "attached_to_doctype": "Phone Reading Session", "attached_to_name": fr.name, "is_private": 1, "content": content})
	try:
		file.insert(ignore_permissions=True)
	except frappe.ValidationError:
		raise
	except Exception:
		frappe.throw(_("The photograph couldn't be read as an image; it will be sent again."))
	try:
		taken = get_datetime(taken_at) if taken_at else None
	except Exception:
		taken = None
	fr.append("photos", {"kind": kind, "register_id": cstr(register_id)[:140] or None, "photo": file.file_url, "sha256": digest, "taken_at": taken})
	fr.flags.ignore_permissions = True
	fr.save()
	target = _bill_photo_field(fr, register_id) if kind == "Display" else None
	if fr.check_meter_reading:
		if target == "photo" and fr.result == "Applied":
			frappe.db.set_value("Check Meter Reading", fr.check_meter_reading, "photo", file.file_url, update_modified=False)
	elif target and fr.result == "Applied" and frappe.db.get_value("Reading Cycle", frappe.db.get_value(
			"Meter Reading", fr.meter_reading, "reading_cycle"), "status") != "Closed":
		frappe.db.set_value("Meter Reading", fr.meter_reading, target, file.file_url, update_modified=False)
	return {"txn_id": fr.name, "sha256": digest, "file_url": file.file_url, "duplicate": False}


# ---------------------------------------------------------------- meter replacement (v1.8.0)
def _open_meter_changes(connections) -> dict:
	"""Each account's open Meter change request, as {name, status}: the phone sends no second one."""
	if not connections:
		return {}
	out = {}
	for r in frappe.get_all("Service Request", filters={"connection": ["in", list(set(connections))], "kind": "Meter change",
	                                                    "status": ["in", OPEN_REQUEST]}, fields=["name", "connection", "current_step"]):
		step = frappe.db.get_value("Service Request Step", {"parent": r.name, "idx": r.current_step}, "step_kind") if r.current_step else None
		out[r.connection] = {"name": r.name, "status": "Waiting approval" if step == "Approval" else "In progress"}
	return out


def _new_meter(serial, old):
	"""The new meter by its serial number: one in the society's store, or, if the store doesn't know it, made like the old meter."""
	serial = cstr(serial).strip().upper()[:140]
	if not serial:
		frappe.throw(_("Give the new meter's number."))
	if serial == old.name:
		frappe.throw(_("The new meter's number is the old meter's."))
	m = frappe.db.get_value("Meter", serial, ["name", "society", "status", "current_connection"], as_dict=True)
	if m:
		if m.society != old.society:
			frappe.throw(_("Meter {0} belongs to another society.").format(serial), Conflict)
		if m.current_connection or m.status not in ("In Store", "Issued"):
			frappe.throw(_("Meter {0} is {1}; it can't be put on this account.").format(serial, _(m.status)), Conflict)
		return m.name
	new = frappe.get_doc({"doctype": "Meter", "serial_no": serial, "society": old.society, "utility": old.utility, "meter_type": old.meter_type,
	                      "make": old.make, "digits": old.digits, "multiplier": old.multiplier or 1, "registers": old.registers,
	                      "meter_profile": old.meter_profile, "status": "In Store"})
	new.insert(ignore_permissions=True)
	return new.name


@endpoint
def meter_replacement(device, reading=None, old_meter=None, final_reading=None, final_export=None, old_unreadable=0, new_meter_serial=None,
                      new_first_reading=None, new_first_export=None, reason=None, note=None, latitude=None, longitude=None, accuracy_m=None,
                      captured_at=None, client_id=None):
	"""A meter swapped on the round (v1.8.0): filed as the account's Meter change request with the field step already done, so the
	Billing Manager's approval makes the change (the old meter closed at its final reading and the new one started, on the day of the
	swap). `reading` is the assignment's Meter Reading; `old_meter` the number the phone shows, refused if the account's meter has
	changed since. `captured_at` is when the swap was done (the phone may send it later). The same client_id sent again gets the same
	request."""
	_need(device, "readings")
	client_id = cstr(client_id).strip()[:100]
	if not TXN.fullmatch(client_id):
		frappe.throw(_("The request has no valid client ID."))
	key = f"field:{client_id}"
	earlier = frappe.db.get_value("Service Request", {"app_request_id": key}, ["name", "owner"], as_dict=True)
	if earlier:
		if earlier.owner != device.user:
			frappe.throw(_("Client ID {0} was already used by another phone.").format(client_id), Conflict)
		return {"name": earlier.name, "status": _status_of(earlier.name)}
	if not reading or not frappe.db.exists("Meter Reading", reading):
		frappe.throw(_("This meter is no longer on the list. Refresh your assignments."), frappe.DoesNotExistError)
	r = frappe.db.get_value("Meter Reading", reading, ["name", "connection", "assigned_reader", "society"], as_dict=True)
	if r.assigned_reader != device.user:
		frappe.throw(_("This meter has been given to another reader."), Conflict)
	conn = frappe.get_doc("Connection", r.connection)
	installed = [m.meter for m in conn.meters if not m.removed_on]
	if not installed or cstr(old_meter).strip().upper() not in {x.upper() for x in installed}:
		frappe.throw(_("The meter on this account is now {0}, not {1}. Refresh your assignments.").format(", ".join(installed) or "-", old_meter),
		             Conflict)
	old = frappe.get_doc("Meter", next(x for x in installed if x.upper() == cstr(old_meter).strip().upper()))
	if reason not in REPLACE_REASONS:
		frappe.throw(_("Choose the reason: {0}.").format(", ".join(REPLACE_REASONS)))
	note = cstr(note).strip()[:500]
	if reason == "Other" and not note:
		frappe.throw(_("Say why the meter was replaced."))
	unreadable = cint(old_unreadable)
	if not unreadable and final_reading in (None, ""):
		frappe.throw(_("Give the old meter's final reading, or say it couldn't be read."))
	if new_first_reading in (None, "") or flt(new_first_reading) < 0:
		frappe.throw(_("Give the new meter's first reading."))
	if frappe.db.get_value("Service Request", {"connection": conn.name, "kind": "Meter change", "status": ["in", OPEN_REQUEST]}):
		frappe.throw(_("A meter change is already open for this account."), Conflict)
	taken, _clock_note = _reading_time(captured_at, None)
	from utility_billing.utility_billing import servicereq  # noqa: PLC0415

	servicereq.ensure_types(conn.society)
	rtype = frappe.db.get_value("Service Request Type", {"society": conn.society, "kind": servicereq.METER, "enabled": 1})
	if not rtype:
		frappe.throw(_("The society has no Meter change request in use; ask the office."))
	lat, lng, acc = flt(latitude), flt(longitude), flt(accuracy_m)
	where = _(" at {0}, {1} (GPS within {2} m)").format(round(lat, 6), round(lng, 6), round(acc)) if lat and lng else ""
	sr = frappe.get_doc({
		"doctype": "Service Request", "request_type": rtype, "connection": conn.name, "requested_on": taken.date(), "effective_date": taken.date(),
		"new_meter": _new_meter(new_meter_serial, old), "new_meter_reading": flt(new_first_reading),
		"new_meter_export_reading": flt(new_first_export) or None, "old_meter_reading": 0 if unreadable else flt(final_reading),
		"old_meter_export_reading": flt(final_export) or None, "old_meter_unreadable": unreadable,
		"meter_reason": (f"{_(reason)}: {note}" if note else _(reason))[:140], "app_request_id": key,
		"description": _("Meter {0} replaced on the round by {1} on {2}{3}.").format(old.name, device.user, taken.strftime("%d %b %Y %H:%M"), where),
	})
	sr.flags.ignore_permissions = True
	sr.insert()
	# the swap is done: the request's field step stands done, so the approval makes the change
	field = [x for x in sr.steps if x.step_kind == "Field"]
	if field and field[-1].idx == len(sr.steps):
		field[-1].update({"status": "Done", "done_by": device.user, "done_on": taken, "reading": None if unreadable else flt(final_reading),
		                  "latitude": lat or None, "longitude": lng or None, "remarks": _("Done on the round, from Smart Field")})
		sr.flags.from_steps = True
		sr.save(ignore_permissions=True)
	if not old.meter_change_request:
		frappe.db.set_value("Meter", old.name, "meter_change_request", sr.name)
	return {"name": sr.name, "status": _status_of(sr.name)}


def _status_of(name) -> str:
	sr = frappe.db.get_value("Service Request", name, ["status", "current_step"], as_dict=True)
	if sr.status in OPEN_REQUEST:
		step = frappe.db.get_value("Service Request Step", {"parent": name, "idx": sr.current_step}, "step_kind") if sr.current_step else None
		return "Waiting approval" if step == "Approval" else "In progress"
	return sr.status


def _replacement_photo(device, name, kind, sha256, content_b64):
	"""A photo of a meter replacement filed from this phone, attached to its request (and listed with its documents)."""
	sr = frappe.db.get_value("Service Request", name, ["name", "owner", "app_request_id"], as_dict=True) if name else None
	if not sr or not cstr(sr.app_request_id).startswith("field:"):
		frappe.throw(_("Send the meter replacement before its photographs."), frappe.DoesNotExistError)
	if sr.owner != device.user:
		frappe.throw(_("This request belongs to another reader."), frappe.PermissionError)
	upload = frappe.request.files.get("file") if getattr(frappe.local, "request", None) is not None and frappe.request.files else None
	content = upload.stream.read() if upload else (base64.b64decode(content_b64) if content_b64 else b"")
	if not content or len(content) > PHOTO_MAX:
		frappe.throw(_("Send one photograph of at most {0} MB.").format(PHOTO_MAX // (1024 * 1024)))
	png = content[:8] == b"\x89PNG\r\n\x1a\n"
	if content[:3] != b"\xff\xd8\xff" and not png:
		frappe.throw(_("The photograph must be a JPEG or PNG image."))
	digest = hashlib.sha256(content).hexdigest()
	if sha256 and cstr(sha256).lower() != digest:
		frappe.throw(_("The photograph arrived damaged; it will be sent again."))
	slug = kind.lower().replace(" ", "-")
	held = frappe.db.get_value("File", {"attached_to_doctype": "Service Request", "attached_to_name": sr.name,
	                                    "file_name": ["like", f"%-{digest[:12]}.%"]}, "file_url")
	if held:
		return {"txn_id": sr.name, "sha256": digest, "file_url": held, "duplicate": True}
	file = frappe.get_doc({"doctype": "File", "file_name": f"{sr.name}-{slug}-{digest[:12]}.{'png' if png else 'jpg'}",
	                       "attached_to_doctype": "Service Request", "attached_to_name": sr.name, "is_private": 1, "content": content})
	file.insert(ignore_permissions=True)
	doc = frappe.get_doc("Service Request", sr.name)
	doc.append("documents", {"document_name": kind, "file": file.file_url})
	doc.flags.from_steps = True
	doc.save(ignore_permissions=True)
	return {"txn_id": sr.name, "sha256": digest, "file_url": file.file_url, "duplicate": False}


# ---------------------------------------------------------------- the supervisor's review (v1.8.0, Smart Field spec section 17)
REVIEW_ACTIONS = ("approve", "correct", "return")
THUMB_SIDE, THUMB_MAX = 320, 25 * 1024
EXPORT_REGISTER = "KWH_EXPORT"


def _thumb_b64(file_name) -> str | None:
	"""A small JPEG of a photo (320 px on the long side, under 25 KB), kept in the cache for a day."""
	if not file_name:
		return None
	key = f"ums_review_thumb|{frappe.local.site}|{file_name}"
	held = frappe.cache.get_value(key)
	if held:
		return held
	from PIL import Image  # noqa: PLC0415

	try:
		import io  # noqa: PLC0415

		img = Image.open(io.BytesIO(frappe.get_doc("File", file_name).get_content())).convert("RGB")
		img.thumbnail((THUMB_SIDE, THUMB_SIDE))
		out = b""
		for quality in (70, 55, 40, 30):
			buf = io.BytesIO()
			img.save(buf, "JPEG", quality=quality, optimize=True)
			out = buf.getvalue()
			if len(out) <= THUMB_MAX:
				break
	except Exception:
		return None
	b64 = base64.b64encode(out).decode()
	frappe.cache.set_value(key, b64, expires_in_sec=86400)
	return b64


def _reading_photos(r) -> list[dict]:
	"""The photos of the reading's last phone session (or the reading's own photo): [{id, kind, register}], id being the File."""
	rows, seen = [], set()
	if r.field_reading:
		for ph in frappe.get_all("Phone Reading Photo", filters={"parent": r.field_reading, "parenttype": "Phone Reading Session"},
		                         fields=["kind", "register_id", "photo"], order_by="idx"):
			f = frappe.db.get_value("File", {"file_url": ph.photo, "attached_to_doctype": "Phone Reading Session",
			                                 "attached_to_name": r.field_reading}, "name")
			if f and f not in seen:
				seen.add(f)
				rows.append({"id": f, "kind": ph.kind, "register": ph.register_id})
	if r.photo and not rows:
		f = frappe.db.get_value("File", {"file_url": r.photo}, "name")
		if f:
			rows.append({"id": f, "kind": "Display", "register": None})
	return rows


def _registers(r) -> list[dict]:
	main = "KWH_IMPORT" if cint(r.net_metering) else "KWH_TOTAL"
	known = flt(r.expected_high) > 0  # no range worked out: none sent, rather than 0 to 0
	out = [{"register": main, "value": flt(r.present_reading) if r.present_reading is not None else None, "previous": flt(r.previous_reading),
	        "expected_low": flt(r.expected_low) if known else None, "expected_high": flt(r.expected_high) if known else None}]
	if cint(r.net_metering):
		out.append({"register": EXPORT_REGISTER, "value": flt(r.present_export_reading), "previous": flt(r.previous_export_reading),
		            "expected_low": None, "expected_high": None})
	return out


@endpoint
def review_queue(device, cycle=None, society=None, route=None, code=None):
	"""The flagged readings of the supervisor's societies, as the desk's review queue has them, for the phone (v1.8.0). Photos come as
	a small thumbnail and a list to fetch with review_photo: the phone's token doesn't open private file links."""
	from utility_billing.utility_billing import reading_review  # noqa: PLC0415

	_need(device, "review")
	q = reading_review.queue(cycle=cycle, society=society, route=route, code=code)
	if not q.get("cycle"):
		return {"cycle": None, "rows": [], "can_decide": rights.can("readings.review")}
	extra = {x.name: x for x in frappe.get_all("Meter Reading", filters={"name": ["in", [r.name for r in q["rows"]] or [""]]},
	                                            fields=["name", "net_metering", "present_export_reading", "previous_export_reading"])}
	captured = dict(frappe.get_all("Phone Reading Session", filters={"name": ["in", [r.field_reading for r in q["rows"] if r.field_reading] or [""]]},
	                               fields=["name", "captured_at"], as_list=True))
	rows = []
	for r in q["rows"]:
		r.update(extra.get(r.name) or {})
		photos = _reading_photos(r)
		display = next((ph for ph in photos if ph["kind"] == "Display"), photos[0] if photos else None)
		rows.append({
			"name": r.name, "consumer": r.connection, "consumer_name": r.consumer_name, "house": r.house, "meter": r.meter, "route": r.route,
			"status": r.status, "values": _registers(r), "units": flt(r.units), "flag": r.flag,
			"flags": [x.strip() for x in cstr(r.checks).split("\n") if x.strip()], "exception_code": r.exception_code, "severity": r.severity,
			"reader": r.reader, "captured_at": str(captured.get(r.field_reading) or r.reading_date or "") or None,
			"consequence": r.consequence, "photo_thumb_b64": _thumb_b64(display["id"]) if display else None, "photos": photos,
		})
	return {"cycle": q["cycle"], "society": q["society"], "month_label": q["month_label"], "counts": q["counts"], "routes": q["routes"],
	        "codes": q["codes"], "can_decide": q["can_decide"], "rows": rows}


@endpoint
def review_photo(device, name=None, photo_id=None):
	"""One photo of a flagged reading in full, as base64 (v1.8.0)."""
	_need(device, "review")
	if not rights.can("readings.view"):
		frappe.throw(_("You can't review readings."), frappe.PermissionError)
	if not name or not frappe.db.exists("Meter Reading", name):
		frappe.throw(_("This reading is no longer in the queue."), frappe.DoesNotExistError)
	r = frappe.db.get_value("Meter Reading", name, ["name", "society", "connection", "field_reading", "photo"], as_dict=True)
	from utility_billing.utility_billing import access  # noqa: PLC0415

	access.check_society(r.society)
	if access.blocks_of(society=r.society) and r.connection not in access.allowed_connections([r.connection]):
		frappe.throw(_("This reading isn't in your blocks."), frappe.PermissionError)
	if photo_id not in {ph["id"] for ph in _reading_photos(r)}:
		frappe.throw(_("This photo isn't one of the reading's."), frappe.DoesNotExistError)
	f = frappe.get_doc("File", photo_id)
	return {"file_name": f.file_name, "content_b64": base64.b64encode(f.get_content()).decode()}


@endpoint
def review_action(device, name=None, action=None, reason=None, value=None, register=None, note=None, client_id=None):
	"""The supervisor's decision on a flagged reading from the phone (v1.8.0): approve (an optional note), correct (value, and the
	register when the reading has more than one; a reason) or return for a re-read (a reason; the meter goes back on the reader's
	list). The desk's own decisions are used, so the rules and the review log are the same. The same client_id gets the same answer."""
	_need(device, "review")
	client_id = cstr(client_id).strip()[:100]
	if not TXN.fullmatch(client_id):
		frappe.throw(_("The decision has no valid client ID."))
	key = f"ums_review_action|{frappe.local.site}|{device.user}|{client_id}"
	held = frappe.cache.get_value(key)
	if held:
		return held
	if action not in REVIEW_ACTIONS:
		frappe.throw(_("Choose approve, correct or return."))
	if not name or not frappe.db.exists("Meter Reading", name):
		frappe.throw(_("This reading is no longer in the queue."), frappe.DoesNotExistError)
	reason = cstr(reason).strip()
	if action == "approve":
		readings.approve_reading(name, cstr(note).strip() or reason or _("Approved on the phone"))
	elif action == "return":
		if len(reason) < 5:
			frappe.throw(_("Say why the meter must be read again (at least 5 characters)."))
		readings.request_reread(name, reason)
	else:
		if value in (None, ""):
			frappe.throw(_("Give the corrected reading."))
		r = frappe.db.get_value("Meter Reading", name, ["net_metering", "present_reading", "previous_reading", "present_export_reading",
		                                                "previous_export_reading", "expected_low", "expected_high"], as_dict=True)
		ids = [x["register"] for x in _registers(r)]
		if not register and len(ids) > 1:
			frappe.throw(_("Say which register is corrected: {0}.").format(", ".join(ids)))
		register = register or ids[0]
		if register not in ids:
			frappe.throw(_("This reading has no register {0}.").format(register))
		readings.correct_reading(name, flt(value), reason, field="present_export_reading" if register == EXPORT_REGISTER else "present_reading")
	out = {"name": name, "status": frappe.db.get_value("Meter Reading", name, "status")}
	frappe.cache.set_value(key, out, expires_in_sec=7 * 86400)
	return out


# ---------------------------------------------------------------- field jobs (increment 89)
def _photo_bytes(content_b64, sha256=None):
	"""One photograph from the phone, checked the same way as a reading's: JPEG or PNG, at most PHOTO_MAX, arrived whole."""
	upload = frappe.request.files.get("file") if getattr(frappe.local, "request", None) is not None and frappe.request.files else None
	content = upload.stream.read() if upload else (base64.b64decode(content_b64) if content_b64 else b"")
	if not content or len(content) > PHOTO_MAX:
		frappe.throw(_("Send one photograph of at most {0} MB.").format(PHOTO_MAX // (1024 * 1024)))
	if content[:3] != b"\xff\xd8\xff" and content[:8] != b"\x89PNG\r\n\x1a\n":
		frappe.throw(_("The photograph must be a JPEG or PNG image."))
	digest = hashlib.sha256(content).hexdigest()
	if sha256 and cstr(sha256).lower() != digest:
		frappe.throw(_("The photograph arrived damaged; it will be sent again."))
	return content, digest


def _list(value) -> list:
	value = frappe.parse_json(value) if isinstance(value, str) and value.strip() else (value or [])
	return value if isinstance(value, list) else []


@endpoint
def jobs(device, held=None):
	"""The person's open jobs, most urgent first, and for each job id in `held` (the ones the phone still shows) that left the list,
	why: done, cancelled, returned or given to someone else."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	held = frappe.parse_json(held) if isinstance(held, str) else (held or [])
	return {**fieldjobs.list_for(device.user, held), "api_version": VERSION, "policy": policy(), "tabs": device.tabs}


@endpoint
def job_step(device, job=None, action=None, event_id=None, at=None, latitude=None, longitude=None, note=None, fix=None, reason=None,
             meter_no=None, meter_reading=None, checks=None, parts=None, minutes=None, running_hours=None, final_reading=None,
             final_export=None, old_unreadable=0, new_meter_serial=None, new_first_reading=None, new_first_export=None):
	"""One step of a job: action accept, on_the_way, arrived, done or cant_complete, under the phone's own event_id (the same id
	again gets the same answer). Done needs the after photo sent first, a fix or a note, and the meter reading where the job asks for
	it; cant_complete needs one of the job's return_reasons. Answers the job as `jobs` lists it.

	A job on an asset (1.5.0; its `asset` and `checklist` come with the job) takes with Done: `checks`, a list of
	{idx, answer, value, note} answering the checklist (answer "Done", "Yes"/"No" or text; value for a number); `parts`, a list of
	{part, qty} from the `parts` list `jobs` sends; `minutes` spent; and `running_hours`, the hour meter's reading.

	A job that `jobs` sends with `meter_change` (1.8.4: the visit that puts a meter on the account) takes with Done:
	`new_meter_serial` and `new_first_reading` (and `new_first_export` when `net_metering`); for kind "replace" also the old meter's
	`final_reading` (and `final_export`), or `old_unreadable` 1 when it can't be read. `meter_reading` may then be left out.
	`meter_change` also gives `old_previous` (and `old_previous_export` for a net meter), the old meter's last reading (1.8.5)."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	return fieldjobs.apply_step(cstr(job), device.user, cstr(action), event_id, at=at, latitude=latitude, longitude=longitude, note=note,
	                            fix=fix, reason=reason, meter_no=meter_no, meter_reading=meter_reading, device=device.name,
	                            extra={"checks": _list(checks), "parts": _list(parts), "minutes": minutes, "running_hours": running_hours,
	                                   "final_reading": final_reading, "final_export": final_export, "old_unreadable": old_unreadable,
	                                   "new_meter_serial": new_meter_serial, "new_first_reading": new_first_reading,
	                                   "new_first_export": new_first_export})


@endpoint
def job_photo(device, job=None, kind="After", sha256=None, content_b64=None):
	"""The before or after photo of a job (multipart field `file`, or content_b64). The same photo again is acknowledged once."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	if not job or not frappe.db.exists("Field Job", job):
		frappe.throw(_("No job {0}.").format(job), frappe.DoesNotExistError)
	content, digest = _photo_bytes(content_b64, sha256)
	return fieldjobs.attach_photo(job, device.user, cstr(kind), content, digest)


@endpoint
def job_attachment(device, job=None):
	"""The resident's photo of a job's complaint, as base64, for a job on the person's list."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	doc = frappe.get_doc("Field Job", job) if job and frappe.db.exists("Field Job", job) else None
	if not doc or not fieldjobs.mine(doc, device.user):
		frappe.throw(_("This job is no longer on your list."), fieldjobs.Gone)
	if not doc.resident_photo:
		return {"job": doc.name, "content_b64": None}
	f = frappe.get_doc("File", {"file_url": doc.resident_photo})
	return {"job": doc.name, "file_name": f.file_name, "content_b64": base64.b64encode(f.get_content()).decode()}


@endpoint
def done_jobs(device, before=None, limit=None):
	"""The person's ended jobs of the last 62 days, newest first (1.9.0): done, returned by them, or cancelled by the office while
	theirs. `limit` jobs a page (30; at most 100); when `more` is true, send `next_before` back as `before` for the next page.

	Each job has what `jobs` sent that still matters (id, kind, source, source_status, title, priority, department, house_no, block,
	location_note, latitude, longitude, instructions, accepted_on, arrived_on, has_before_photo, has_after_photo) and the result:
	`final_status` (Done, Returned or Cancelled), `ended_on`, `ended_reason` (why it was returned or cancelled), `done_on`, `fix`,
	`result_note`, `meter_no`, `meter_reading`, `meter_mismatch`, `minutes`, `parts_used` [{name, qty, unit}] and, for a done visit
	that put a meter on the account, `meter_change` {kind, net_metering, new_meter, new_first_reading, new_first_export, old_meter,
	old_meter_unreadable, old_final_reading, old_final_export}. `resident_name` and `resident_mobile` come for 7 days after the
	job ended, then null. The photos come one at a time from `done_job_photo`."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	return {**fieldjobs.history(device.user, before, limit), "api_version": VERSION}


@endpoint
def done_job_photo(device, job=None, kind="After"):
	"""The Before or After photo of a job in the person's history (1.9.0), as base64; content_b64 null when the job has none."""
	from utility_billing.utility_billing import fieldjobs  # noqa: PLC0415

	_need(device, "jobs")
	return fieldjobs.ended_photo(cstr(job), device.user, cstr(kind))


# ---------------------------------------------------------------- the person's own password (1.9.0)
def _password_tries_key(user) -> str:
	return f"ums_field_pwd|{frappe.local.site}|{user}"


def _password_reasons(user, old, new) -> list[str]:
	"""Why a new password is refused, in plain words; empty when it may be used. The site's password policy (System Settings) is
	applied as at the desk; at least PASSWORD_MIN characters are asked for whatever the policy."""
	if new == old:
		return [_("The new password must be different from the current one.")]
	if len(new) < PASSWORD_MIN:
		return [_("Use at least {0} characters.").format(PASSWORD_MIN)]
	if len(new) > PASSWORD_MAX:
		return [_("Use at most {0} characters.").format(PASSWORD_MAX)]
	from frappe.core.doctype.user.user import test_password_strength  # noqa: PLC0415

	data = frappe.db.get_value("User", user, ["first_name", "middle_name", "last_name", "email", "birth_date"])
	feedback = (test_password_strength(new, user_data=data) or {}).get("feedback") or {}
	if not feedback or feedback.get("password_policy_validation_passed"):
		return []
	reasons = [cstr(x).strip() for x in [feedback.get("warning"), *(feedback.get("suggestions") or [])] if cstr(x).strip()]
	return [_("This password is too easy to guess."), *[r if r.endswith(".") else r + "." for r in reasons]]


@endpoint
def change_password(device, old_password=None, new_password=None):
	"""The signed-in person changes their own password (1.9.0). Send `old_password` and `new_password`.

	A wrong current password answers 403 "The current password is wrong."; after 5 wrong tries in 10 minutes the answer is 429 until
	the 10 minutes are over. A new password the site's password policy refuses (or one under 8 characters, or the same as the old
	one) answers 417 with the reasons in the message.

	On success the password is changed, the person is signed out everywhere else (their other phones and any browser session) and
	this phone gets a new `token` with a new `expires_on`: the old token stops working at once, so the app keeps the new one before
	anything else. If the answer is lost on the way, the phone's next call says "Sign in again", and the new password signs in."""
	from frappe.utils.password import update_password  # noqa: PLC0415

	user, old, new = device.user, cstr(old_password), cstr(new_password)
	if not old or not new:
		frappe.throw(_("Send the current password and the new password."))
	key, log = _password_tries_key(user), frappe.logger("field_api", allow_site=True)
	if cint(frappe.cache.get_value(key)) >= PASSWORD_TRIES:
		frappe.throw(_("Too many wrong tries. Wait {0} minutes, then try again.").format(PASSWORD_WINDOW // 60), RateLimited)
	try:
		check_password(user, old)
	except frappe.AuthenticationError:
		frappe.cache.set_value(key, cint(frappe.cache.get_value(key)) + 1, expires_in_sec=PASSWORD_WINDOW)
		log.info(f"change_password refused: wrong current password; user={user} phone={device.name}")
		frappe.clear_last_message()
		frappe.throw(_("The current password is wrong."), frappe.PermissionError)
	reasons = _password_reasons(user, old, new)
	if reasons:
		frappe.throw(" ".join(reasons), title=_("Choose another password"))
	update_password(user, new, logout_all_sessions=True)
	frappe.db.set_value("User", user, {"last_password_reset_date": frappe.utils.today(), "reset_password_key": None}, update_modified=False)
	others = frappe.get_all("Reader Phone", filters={"user": user, "name": ["!=", device.name], "status": "Active"}, pluck="name")
	for name in others:
		frappe.db.set_value("Reader Phone", name, {"status": "Signed Out", "token_hash": None, "push_token": None})
	token, expires = frappe.generate_hash(length=48), add_days(now_datetime(), settings().token_days or 30)
	frappe.db.set_value("Reader Phone", device.name, {"token_hash": _hash(token), "expires_on": expires, "last_seen": now_datetime()})
	frappe.cache.delete_value(key)
	frappe.get_doc("User", user).add_comment("Info", _("Password changed from the phone app ({0}).").format(device.device_id))
	log.info(f"change_password done; user={user} phone={device.name} other_phones_signed_out={len(others)}")
	return {"ok": True, "token": token, "expires_on": str(expires), "signed_out_elsewhere": len(others), "server_time": str(now_datetime()),
			"api_version": VERSION}


# ---------------------------------------------------------------- the gate (1.6.0; GATE-03 to 05)
@endpoint
def gate_sync(device, society=None):
	"""What a guard's phone keeps so the gate works without internet: `passes` of today and tomorrow (each with its `code`, the
	`qr` text "UMSGP:<society>:<code>", the visitor, the window, `recurring` with its `days`), the `blocked` list, the society's
	`houses` (for a visitor without a pass) and who is still `inside`. Ask again every few minutes while there is a signal."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	_need(device, "gate")
	return {**gate.sync(device.user, society), "api_version": VERSION, "tabs": device.tabs}


@endpoint
def gate_events(device, events=None, society=None):
	"""Entries and exits, each under the phone's own event_id (the same id again answers "duplicate"). An entry: {event_id,
	action "in", at, code} for a pass, or {event_id, action "in", at, house, visitor_name, visitor_phone, vehicle_no, kind, request}
	for a visitor without one (`request` is the id `gate_ask` answered). An exit: {event_id, action "out", at, entry_event_id}.
	Answers one result per event: status recorded, duplicate or error, with a `warning` to show the guard (a blocked visitor, a
	pass that wasn't valid)."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	_need(device, "gate")
	s = gate.society_of_guard(device.user, society)
	return {"results": [gate.record(device.user, s, e) for e in _list(events)[:200] if isinstance(e, dict)]}


@endpoint
def gate_ask(device, event_id=None, house=None, visitor_name=None, visitor_phone=None, vehicle_no=None, kind=None, society=None):
	"""Ask a house about a visitor without a pass. The house's residents get a notice; `residents_told` 0 means nobody there has the
	app, so the guard decides. Then ask `gate_answers` until the status is no longer Waiting (it turns to "No answer" by itself)."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	_need(device, "gate")
	return gate.ask(device.user, gate.society_of_guard(device.user, society), event_id, house, visitor_name, visitor_phone, vehicle_no, kind)


@endpoint
def gate_answers(device, requests=None, society=None):
	"""Where the questions in `requests` (their ids) stand: Waiting, Allowed, Refused or No answer."""
	from utility_billing.utility_billing import gate  # noqa: PLC0415

	_need(device, "gate")
	return {"requests": gate.answers(gate.society_of_guard(device.user, society), _list(requests))}
