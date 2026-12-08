# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 65: the field API for the meter readers' phone app (Universal AI Meter Reading Platform, MVP acceptance criteria).

A reader signs in on a phone, downloads the route (assignments, previous readings, meter profiles), reads offline and sends each
reading session under its own transaction ID. A session sent twice makes one reading; every value keeps its source (OCR or
Manual); a reading belongs to the reader it is assigned to; a blocked phone is cut off."""

import base64
import io
import os
import hashlib

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, cstr, flt, now_datetime, nowdate
from frappe.utils.password import update_password

from utility_billing.api import field_v1
from utility_billing.install import create_default_exception_codes, create_default_meter_profiles, create_default_utilities
from utility_billing.utility_billing import phone_app, photo_archive, readings

SOC = "TST-FLD"
READER, OTHER_READER, CLERK = "tst.field.reader@example.com", "tst.field.reader2@example.com", "tst.field.clerk@example.com"
PWD = "Fld-Reader-9x!Kq"
MONTH = nowdate()[:8] + "01"
NOT_A_JPEG = b"\xff\xd8\xff\xe0" + b"field-photo" * 20  # starts like a JPEG, isn't one


def _jpeg() -> bytes:
	from io import BytesIO  # noqa: PLC0415

	from PIL import Image  # noqa: PLC0415

	buf = BytesIO()
	Image.new("RGB", (48, 24), (40, 90, 40)).save(buf, "JPEG")
	return buf.getvalue()


JPEG = _jpeg()


class IntegrationTestFieldAPI(IntegrationTestCase):
	def setUp(self):
		# tearDown isn't run when setUp fails: roll back in a cleanup too, or the next test finds this one's meters (v1.4.7 regression)
		self.addCleanup(frappe.db.rollback)
		from utility_billing.utility_billing.testing import licence_modules  # noqa: PLC0415

		licence_modules("Meter Reading App")  # the readers' app is a module of the licence (increment 87)
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		create_default_utilities()
		create_default_exception_codes()
		create_default_meter_profiles()
		for email, role in ((READER, "Meter Reader"), (OTHER_READER, "Meter Reader"), (CLERK, "Billing Officer")):
			if not frappe.db.exists("User", email):
				u = frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0})
				u.insert(ignore_permissions=True)
				u.add_roles(role)
			update_password(email, PWD)
		if not frappe.db.exists("Society", SOC):
			frappe.get_doc({"doctype": "Society", "society_name": "Field Test Society", "short_name": SOC}).insert()
		if not frappe.db.exists("Consumer Category", "Electricity-TST FLD"):
			frappe.get_doc({"doctype": "Consumer Category", "category_name": "TST FLD", "utility": "Electricity"}).insert()
		self.consumer = frappe.get_doc({"doctype": "Consumer", "consumer_name": "Field Consumer"}).insert().name
		self.plain = self.account("TST-FLD-M1", "F 1", 3641)
		self.solar = self.account("TST-FLD-N1", "F 2", 500, meter_type="Net Metering")
		self.tou = self.account("TST-FLD-T1", "F 3", 12450, meter_type="TOU", digits=6)
		self.theirs = self.account("TST-FLD-M2", "F 4", 100)
		route = frappe.get_doc({"doctype": "Reading Route", "society": SOC, "utility": "Electricity", "route_code": "R1", "enabled": 1, "reader": READER,
		                        "stops": [{"stop_type": "Connection", "connection": c} for c in (self.plain, self.solar, self.tou)]}).insert()
		route2 = frappe.get_doc({"doctype": "Reading Route", "society": SOC, "utility": "Electricity", "route_code": "R2", "enabled": 1,
		                         "reader": OTHER_READER, "stops": [{"stop_type": "Connection", "connection": self.theirs}]}).insert()
		self.cycle = frappe.get_doc({"doctype": "Reading Cycle", "society": SOC, "utility": "Electricity", "billing_month": MONTH,
		                             "route_assignments": [{"route": route.name, "reader": READER}, {"route": route2.name, "reader": OTHER_READER}]}).insert().name
		readings.create_reading_sheet(self.cycle)
		self.token = self.sign_in()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def account(self, serial, house, start, **meter):
		m = frappe.get_doc({"doctype": "Meter", "serial_no": serial, "society": SOC, "utility": "Electricity", "digits": 5, "multiplier": 1, **meter}).insert().name
		prop = frappe.get_doc({"doctype": "Property", "society": SOC, "property_no": house, "latitude": 31.4504, "longitude": 74.2786}).insert().name
		return frappe.get_doc({"doctype": "Connection", "society": SOC, "property": prop, "consumer": self.consumer, "utility": "Electricity",
		                       "consumer_category": "Electricity-TST FLD", "status": "Active",
		                       "meters": [{"meter": m, "installed_on": add_days(MONTH, -200), "start_reading": start}]}).insert().name

	def reading(self, conn):
		return frappe.get_doc("Meter Reading", {"reading_cycle": self.cycle, "connection": conn})

	def sign_in(self, user=READER, device="PHONE-1", pwd=PWD):
		frappe.set_user("Guest")
		try:
			return field_v1.login(usr=user, pwd=pwd, device_id=device, device_name="Test phone", app_version="0.1.0")["token"]
		finally:
			frappe.set_user("Administrator")

	def call(self, fn, token=None, **kw):
		frappe.set_user("Guest")
		try:
			return fn(field_token=token or self.token, **kw)
		finally:
			frappe.set_user("Administrator")

	def session(self, conn, txn, values=None, **more):
		r = self.reading(conn)
		return {"txn_id": txn, "reading": r.name, "captured_at": str(now_datetime()), "profile_id": "GENERIC-1P", "profile_version": 1,
		        "values": values if values is not None else [{"register_id": "KWH_TOTAL", "raw_value": "03905.0", "value": 3905, "unit": "kWh",
		                                                    "source": "OCR", "confidence": 0.97, "previous_value": 3641, "consumption": 264}],
		        "latitude": 31.4505, "longitude": 74.2787, "gps_accuracy_m": 8, "app_version": "0.1.0", **more}

	# ---- signing in
	def test_only_a_meter_reader_with_the_right_password_signs_in(self):
		self.assertRaises(frappe.AuthenticationError, self.sign_in, pwd="wrong-password")
		self.assertRaises(frappe.AuthenticationError, self.sign_in, user="nobody@example.com")
		self.assertRaises(frappe.PermissionError, self.sign_in, user=CLERK)
		self.assertRaises(frappe.AuthenticationError, self.call, field_v1.sync_down, token="not-a-token")
		device = frappe.get_doc("Reader Phone", {"user": READER, "device_id": "PHONE-1"})
		self.assertEqual(device.status, "Active")
		self.assertNotIn(self.token, frappe.as_json(device.as_dict()))  # only the token's hash is kept

	def test_a_blocked_phone_is_cut_off_and_can_not_sign_in_again(self):
		self.call(field_v1.sync_down)
		frappe.db.set_value("Reader Phone", {"user": READER, "device_id": "PHONE-1"}, "status", "Revoked")
		self.assertRaises(frappe.AuthenticationError, self.call, field_v1.sync_down)
		self.assertRaises(frappe.PermissionError, self.sign_in)
		self.assertTrue(self.sign_in(device="PHONE-2"))  # the reader's other phone is not affected

	def test_a_refusal_of_the_whole_phone_says_so_and_a_readings_own_refusal_doesnt(self):
		"""Fix after increment 87: the app keeps its queued readings on PhoneRefused, and treats any other 403 as final for the one
		reading. So the licence, the reader's role and a blocked phone raise PhoneRefused; a reading of another reader does not."""
		from utility_billing.utility_billing import licensing

		self.assertTrue(issubclass(field_v1.PhoneRefused, frappe.PermissionError))
		self.assertEqual(field_v1.PhoneRefused.http_status_code, 403)
		# no Meter Reading App on the licence: sign-in and every call
		licensing.store_ai_modules([], source="test")
		with self.assertRaises(field_v1.PhoneRefused) as raised:
			self.call(field_v1.sync_down)
		self.assertIn("isn't part of this site's licence", str(raised.exception))
		self.assertRaises(field_v1.PhoneRefused, self.sign_in, device="PHONE-9")
		licensing.store_ai_modules([{"module": "Meter Reading App", "plan": "Suspended", "from_date": "2026-01-01"}], source="test")
		with self.assertRaises(field_v1.PhoneRefused) as raised:
			self.call(field_v1.sync_down)
		self.assertIn("suspended", str(raised.exception))
		licensing.store_ai_modules([{"module": "Meter Reading App", "plan": "Subscribed", "from_date": "2026-01-01"}], source="test")
		self.call(field_v1.sync_down)
		# the user isn't, or is no longer, a meter reader
		self.assertRaises(field_v1.PhoneRefused, self.sign_in, user=CLERK)
		frappe.get_doc("User", READER).remove_roles("Meter Reader")
		self.assertRaises(field_v1.PhoneRefused, self.call, field_v1.sync_down)
		frappe.get_doc("User", READER).add_roles("Meter Reader")
		self.call(field_v1.sync_down)
		# a blocked phone can't sign in again
		frappe.db.set_value("Reader Phone", {"user": READER, "device_id": "PHONE-1"}, "status", "Revoked")
		self.assertRaises(field_v1.PhoneRefused, self.sign_in)
		# what isn't about the whole phone stays as it was: a wrong password, an expired sign-in
		self.assertNotIsInstance(self.raised(self.sign_in, pwd="wrong-password"), field_v1.PhoneRefused)
		self.assertNotIsInstance(self.raised(self.call, field_v1.sync_down), field_v1.PhoneRefused)

	def raised(self, fn, *args, **kw):
		try:
			fn(*args, **kw)
		except Exception as e:  # noqa: BLE001
			return e
		self.fail("nothing was raised")

	def test_signing_out_ends_the_token(self):
		self.call(field_v1.logout)
		self.assertRaises(frappe.AuthenticationError, self.call, field_v1.sync_down)

	# ---- the route
	def test_the_reader_gets_only_their_own_route_with_profiles_and_previous_readings(self):
		out = self.call(field_v1.sync_down)
		by_ref = {a["reference_no"]: a for a in out["assignments"]}
		self.assertEqual(set(by_ref), {self.plain, self.solar, self.tou})
		a = by_ref[self.plain]
		self.assertEqual((a["meter_no"], a["previous"]["present_reading"], a["profile_id"], a["digits"], a["status"]),
		                 ("TST-FLD-M1", 3641.0, "GENERIC-1P", 5, "Pending"))
		self.assertEqual((by_ref[self.solar]["profile_id"], by_ref[self.tou]["profile_id"]), ("GENERIC-NET", "GENERIC-3P-TOU"))
		self.assertEqual(a["latitude"], 31.4504)
		profiles = {p["id"]: p for p in out["profiles"]}
		tou = profiles["GENERIC-3P-TOU"]
		self.assertEqual({r["id"]: r["mapsTo"] for r in tou["registers"]}["MDI_KW"], "mdi_kw")
		self.assertEqual(tou["relations"][0]["total"], "KWH_TOTAL")
		self.assertIn("No Access", [c["code"] for c in out["exception_codes"]])
		self.assertIn("gps_tolerance_m", out["policy"])

	def test_the_expected_range_and_earlier_registers_come_with_the_route(self):
		"""The route is read a cycle at a time (increment 65 performance); what each meter gets must be what the reading rules say."""
		from utility_billing.utility_billing import reading_engine as engine  # noqa: PLC0415

		# last month: an actual reading of 300 units on the plain meter, and a phone session on the TOU meter with its peak register
		prev = add_days(MONTH, -20)[:8] + "01"
		cycle = frappe.get_doc({"doctype": "Reading Cycle", "society": SOC, "utility": "Electricity", "billing_month": prev}).insert().name
		readings.create_reading_sheet(cycle)
		old = frappe.get_doc("Meter Reading", {"reading_cycle": cycle, "connection": self.plain})
		old.present_reading, old.reading_date = 3641, add_days(prev, 5)
		old.save()
		frappe.db.set_value("Meter Reading", old.name, {"units": 300, "status": "Valid", "consumption_type": "Actual"})
		old_tou = frappe.get_doc("Meter Reading", {"reading_cycle": cycle, "connection": self.tou})
		frappe.get_doc({"doctype": "Phone Reading Session", "meter_reading": old_tou.name, "connection": self.tou, "meter": "TST-FLD-T1", "result": "Applied",
		                "reader": READER, "captured_at": add_days(prev, 5), "values": [{"register_id": "KWH_PEAK", "value": 3200, "source": "Manual"}]}
		               ).insert(ignore_permissions=True, set_name="ffffffff-aaaa-4bbb-8ccc-000000000001")
		frappe.db.set_value("Reading Cycle", cycle, "status", "Closed")
		out = {a["reference_no"]: a for a in self.call(field_v1.sync_down)["assignments"]}
		r = self.reading(self.plain)
		rng = engine.expected_range(readings.monthly_history(self.plain, r.billing_month, 3), readings.same_month_last_year(self.plain, r.billing_month), 50)
		self.assertEqual(out[self.plain]["expected"], {"low": float(rng[1]), "high": float(rng[2])})
		self.assertEqual((out[self.plain]["expected"]["low"], out[self.plain]["expected"]["high"]), (150.0, 450.0))
		self.assertIsNone(out[self.solar]["expected"])  # no history
		self.assertEqual(out[self.tou]["previous_registers"], {"KWH_PEAK": 3200.0})
		self.assertEqual(out[self.plain]["previous_registers"], {})

	def test_a_meter_with_no_history_is_checked_against_its_categorys_typical_use(self):
		# v1.7.9, Smart Field test: 99,999 against 500 on a new meter passed unquestioned; now the category's typical use sets a top
		extra = self.account("TST-FLD-M3", "F 5", 100)
		prev = add_days(MONTH, -20)[:8] + "01"
		cycle = frappe.get_doc({"doctype": "Reading Cycle", "society": SOC, "utility": "Electricity", "billing_month": prev}).insert().name
		readings.create_reading_sheet(cycle)
		for conn, units in ((self.plain, 300), (self.theirs, 200), (extra, 400)):
			name = frappe.db.get_value("Meter Reading", {"reading_cycle": cycle, "connection": conn})
			if not name:
				name = frappe.get_doc({"doctype": "Meter Reading", "reading_cycle": cycle, "connection": conn, "society": SOC, "billing_month": prev}).insert().name
			frappe.db.set_value("Meter Reading", name, {"units": units, "status": "Valid", "consumption_type": "Actual"})
		frappe.db.set_value("Reading Cycle", cycle, "status", "Closed")
		out = {a["reference_no"]: a for a in self.call(field_v1.sync_down)["assignments"]}
		self.assertEqual(out[self.tou]["expected"], {"low": 0.0, "high": 900.0, "basis": "category"})  # median 300, three times
		self.assertNotIn("basis", out[self.plain]["expected"])  # its own history still decides
		self.assertIsNone(out[self.solar]["expected"])  # a net meter's units don't compare

	def test_an_administrator_adds_a_profile_without_code_and_changing_it_raises_the_version(self):
		p = frappe.get_doc({"doctype": "Meter Profile", "profile_id": "TST-ACME-X1", "manufacturer": "Acme", "model": "X1", "category": "Single Phase",
		                    "status": "Published", "registers": [{"register_id": "kwh total", "label": "Total kWh", "unit": "kWh", "integer_digits": 6,
		                                                          "decimals": 2, "required": 1, "maps_to": "Present Reading"}]}).insert()
		self.assertEqual((p.registers[0].register_id, p.version), ("KWH_TOTAL", 1))
		frappe.db.set_value("Meter", "TST-FLD-M1", "meter_profile", p.name)
		out = self.call(field_v1.sync_down)
		self.assertEqual({a["reference_no"]: a["profile_id"] for a in out["assignments"]}[self.plain], "TST-ACME-X1")
		p.registers[0].decimals = 1
		p.save()
		self.assertEqual(p.version, 2)
		p.append("registers", {"register_id": "KWH_2", "label": "Second", "unit": "kWh", "integer_digits": 6, "maps_to": "Present Reading"})
		self.assertRaises(frappe.ValidationError, p.save)  # two registers can't feed one field

	# ---- readings
	def test_a_reading_is_applied_once_however_often_it_is_sent(self):
		s = self.session(self.plain, "0f8fad5b-d9cb-469f-a165-70867728950e")
		out = self.call(field_v1.submit_reading, reading=frappe.as_json(s))
		self.assertEqual((out["status"], out["units"]), ("Valid", 264.0))
		r = self.reading(self.plain)
		self.assertEqual((r.present_reading, r.source, r.field_reading, r.owner != READER), (3905.0, "Mobile", s["txn_id"], True))
		self.assertEqual(self.call(field_v1.submit_reading, reading=frappe.as_json(s)), out)  # the retry: same answer
		self.assertEqual(frappe.db.count("Phone Reading Session", {"meter_reading": r.name}), 1)
		fr = frappe.get_doc("Phone Reading Session", s["txn_id"])
		self.assertEqual((fr.reader, fr.values[0].source, fr.values[0].confidence, fr.values[0].raw_value), (READER, "OCR", 0.97, "03905.0"))
		self.assertEqual((fr.connection, fr.meter, fr.device, fr.result), (self.plain, "TST-FLD-M1", frappe.db.get_value("Reader Phone", {"user": READER}), "Applied"))
		self.assertLess(fr.distance_m, 30)
		changed = {**s, "values": [{**s["values"][0], "value": 3999}]}
		self.assertRaises(field_v1.Conflict, self.call, field_v1.submit_reading, reading=frappe.as_json(changed))  # the ID can't carry another reading

	def test_a_typed_correction_keeps_what_the_camera_read(self):
		v = [{"register_id": "KWH_TOTAL", "raw_value": "3905", "value": 3905, "source": "Manual", "ocr_value": "3985", "confidence": 0.62}]
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "11111111-aaaa-4bbb-8ccc-000000000001", values=v))
		row = frappe.get_doc("Phone Reading Session", "11111111-aaaa-4bbb-8ccc-000000000001").values[0]
		self.assertEqual((row.source, row.ocr_value, row.value), ("Manual", "3985", 3905.0))

	def test_export_and_demand_go_to_their_own_fields_by_the_profile(self):
		v = [{"register_id": "KWH_IMPORT", "value": 800, "source": "Manual"}, {"register_id": "KWH_EXPORT", "value": 1200, "source": "Manual"}]
		out = self.call(field_v1.submit_reading, reading=self.session(self.solar, "22222222-aaaa-4bbb-8ccc-000000000002", values=v, profile_id="GENERIC-NET"))
		r = self.reading(self.solar)
		self.assertEqual((out["units"], r.present_export_reading, r.export_units), (300.0, 1200.0, 1200.0))  # export above import is fine
		v = [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.95}, {"register_id": "KWH_PEAK", "value": 3350, "source": "OCR"},
		     {"register_id": "KWH_OFFPEAK", "value": 9540, "source": "OCR"}, {"register_id": "MDI_KW", "value": 19.2, "source": "Manual"}]
		self.call(field_v1.submit_reading, reading=self.session(self.tou, "33333333-aaaa-4bbb-8ccc-000000000003", values=v, profile_id="GENERIC-3P-TOU"))
		r = self.reading(self.tou)
		self.assertEqual((r.present_reading, r.mdi_kw, r.units), (12890.0, 19.2, 440.0))
		self.assertEqual(len(frappe.get_doc("Phone Reading Session", "33333333-aaaa-4bbb-8ccc-000000000003").values), 4)  # peak and off-peak kept as evidence

	def test_a_meter_that_could_not_be_read_is_reported_with_its_reason(self):
		s = self.session(self.plain, "44444444-aaaa-4bbb-8ccc-000000000004", values=[], exception_code="Locked", remarks="Gate locked, nobody home")
		out = self.call(field_v1.submit_reading, reading=s)
		r = self.reading(self.plain)
		self.assertEqual((out["status"], r.exception_code, r.source), ("Pending", "Locked", "Mobile"))
		self.assertRaises(frappe.ValidationError, self.call, field_v1.submit_reading,
		                  reading=self.session(self.solar, "44444444-aaaa-4bbb-8ccc-000000000005", values=[], exception_code="No Such Reason"))

	def test_a_reading_the_dial_can_not_show_is_refused_and_nothing_is_kept(self):
		v = [{"register_id": "KWH_TOTAL", "value": 1234567, "source": "Manual"}]
		self.assertRaises(frappe.ValidationError, self.call, field_v1.submit_reading, reading=self.session(self.plain, "55555555-aaaa-4bbb-8ccc-000000000005", values=v))
		self.assertRaises(frappe.ValidationError, self.call, field_v1.submit_reading, reading=self.session(self.plain, "55555555-aaaa-4bbb-8ccc-000000000006", values=[]))

	def test_an_unusual_reading_is_taken_and_flagged_not_refused(self):
		v = [{"register_id": "KWH_TOTAL", "value": 3600, "source": "Manual"}]  # lower than the previous 3,641
		out = self.call(field_v1.submit_reading, reading=self.session(self.plain, "66666666-aaaa-4bbb-8ccc-000000000006", values=v))
		self.assertEqual(out["status"], "Flagged")
		self.assertIn("Lower than previous reading", out["checks"])

	def test_another_readers_meter_and_a_settled_reading_are_refused(self):
		self.assertRaises(field_v1.Conflict, self.call, field_v1.submit_reading, reading=self.session(self.theirs, "77777777-aaaa-4bbb-8ccc-000000000007"))
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "77777777-aaaa-4bbb-8ccc-000000000008"))
		frappe.db.set_value("Meter Reading", self.reading(self.plain).name, "status", "Approved")
		self.assertRaises(field_v1.Conflict, self.call, field_v1.submit_reading, reading=self.session(self.plain, "77777777-aaaa-4bbb-8ccc-000000000009"))

	def test_every_refusal_comes_with_its_reason_for_a_production_server(self):
		"""A production server (developer_mode off) answers an error raised the plain way with its type only, and the reader saw
		"HTTP 409". Through frappe.throw the reason goes in the message log, which is sent as `_server_messages` either way."""
		def reason(fn, *args, **kw):
			frappe.local.message_log = []
			self.raised(fn, *args, **kw)
			said = [m.get("message") if isinstance(m, dict) else frappe.parse_json(m).get("message") for m in frappe.local.message_log]
			return " ".join(cstr(m) for m in said)

		self.assertIn("Wrong user ID or password", reason(self.sign_in, pwd="wrong-password"))
		self.assertIn("Sign in again", reason(self.call, field_v1.sync_down, token="not-a-token"))
		self.assertIn("given to another reader", reason(self.call, field_v1.submit_reading, reading=self.session(self.theirs, "88888888-aaaa-4bbb-8ccc-000000000001")))
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "88888888-aaaa-4bbb-8ccc-000000000002"))
		frappe.db.set_value("Meter Reading", self.reading(self.plain).name, "status", "Approved")
		self.assertIn("already settled in the office", reason(self.call, field_v1.submit_reading, reading=self.session(self.plain, "88888888-aaaa-4bbb-8ccc-000000000003")))
		self.assertIn("Send the reading before its photographs", reason(self.call, field_v1.upload_photo, txn_id="88888888-aaaa-4bbb-8ccc-000000000004", content_b64="AA=="))
		frappe.local.message_log = []

	def test_a_second_session_replaces_the_first_and_keeps_it_as_history(self):
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "88888888-aaaa-4bbb-8ccc-000000000001"))
		v = [{"register_id": "KWH_TOTAL", "value": 3910, "source": "Manual"}]
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "88888888-aaaa-4bbb-8ccc-000000000002", values=v))
		self.assertEqual(frappe.db.get_value("Phone Reading Session", "88888888-aaaa-4bbb-8ccc-000000000001", "result"), "Superseded")
		self.assertEqual((self.reading(self.plain).present_reading, self.reading(self.plain).field_reading), (3910.0, "88888888-aaaa-4bbb-8ccc-000000000002"))

	def test_a_wrong_phone_clock_is_not_believed(self):
		s = self.session(self.plain, "99999999-aaaa-4bbb-8ccc-000000000001", captured_at="2031-01-01 10:00:00")
		out = self.call(field_v1.submit_reading, reading=s)
		self.assertEqual(out["reading_date"], nowdate())
		self.assertIn("server's time was used", out["clock_note"])

	# ---- photographs
	def test_a_photo_is_stored_once_checked_against_its_hash_and_shown_on_the_reading(self):
		txn = "aaaaaaaa-aaaa-4bbb-8ccc-000000000001"
		b64, digest = base64.b64encode(JPEG).decode(), hashlib.sha256(JPEG).hexdigest()
		self.assertRaises(frappe.DoesNotExistError, self.call, field_v1.upload_photo, txn_id=txn, content_b64=b64)  # the reading comes first
		self.call(field_v1.submit_reading, reading=self.session(self.plain, txn))
		self.assertRaises(frappe.ValidationError, self.call, field_v1.upload_photo, txn_id=txn, content_b64=b64, sha256="0" * 64)
		self.assertRaises(frappe.ValidationError, self.call, field_v1.upload_photo, txn_id=txn, content_b64=base64.b64encode(b"not an image").decode())
		self.assertRaises(frappe.ValidationError, self.call, field_v1.upload_photo, txn_id=txn, content_b64=base64.b64encode(NOT_A_JPEG).decode())
		out = self.call(field_v1.upload_photo, txn_id=txn, kind="Display", sha256=digest, content_b64=b64)
		self.assertEqual((out["sha256"], out["duplicate"]), (digest, False))
		self.assertTrue(self.call(field_v1.upload_photo, txn_id=txn, kind="Display", sha256=digest, content_b64=b64)["duplicate"])
		self.assertEqual(len(frappe.get_doc("Phone Reading Session", txn).photos), 1)
		self.assertEqual(self.reading(self.plain).photo, out["file_url"])
		other = self.sign_in(user=OTHER_READER, device="PHONE-9")
		self.assertRaises(frappe.PermissionError, self.call, field_v1.upload_photo, token=other, txn_id=txn, content_b64=b64)

	def test_the_screens_read_plainly(self):
		"""Increment 68: a session shows the phone by its name, a profile's display type is in words (the phone still gets the code),
		and a session shows its photographs."""
		self.assertEqual(frappe.get_meta("Reader Phone").show_title_field_in_link, 1)
		self.assertEqual(frappe.get_meta("Reader Phone").title_field, "device_name")
		self.assertTrue(frappe.get_meta("Phone Reading Session").get_field("photos_preview"))
		options = frappe.get_meta("Meter Profile").get_field("display_technology").options.split("\n")
		self.assertEqual(options, ["LCD seven-segment", "LED seven-segment", "LCD dot matrix", "Mechanical dial"])
		profiles = {p["id"]: p for p in self.call(field_v1.sync_down)["profiles"]}
		self.assertEqual(profiles["GENERIC-1P"]["display"]["technology"], "LCD_7SEG")
		p = frappe.get_doc("Meter Profile", "GENERIC-1P")
		p.display_technology = "Mechanical dial"
		p.save()
		self.assertEqual(field_v1.profile_view(p)["display"]["technology"], "MECHANICAL")
		for old in ("Field Reading", "Field Device", "Field App Settings", "Field Reading Value", "Field Reading Photo"):
			self.assertFalse(frappe.db.exists("DocType", old), old)

	# ---- increment 70: hands-off operation
	def settings(self, **values):
		s = frappe.get_doc("Phone App Settings")
		s.update(values)
		s.save(ignore_permissions=True)

	def test_a_confirmed_meter_number_mismatch_goes_to_the_review_queue(self):
		out = self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-mismatch-0001", serial_check="Mismatch confirmed by reader",
		                                                           serial_seen="XX-999"))
		self.assertEqual(out["status"], "Flagged")
		r = self.reading(self.plain)
		self.assertIn("XX-999", r.checks)
		self.assertEqual(r.units, 264)  # the reading is taken; a person looks at it
		# a re-read without the problem clears the note
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		out = self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-mismatch-0002", serial_check="Matched", serial_seen="TST-FLD-M1"))
		self.assertEqual(out["status"], "Valid")
		self.assertFalse(self.reading(self.plain).phone_review_note)

	def test_the_review_rules_are_the_societys_choice(self):
		self.settings(flag_serial_mismatch=0, flag_far_from_property=0)
		out = self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-rules-000001", serial_check="Mismatch confirmed by reader",
		                                                           serial_seen="XX-999", latitude=31.4604, longitude=74.2786))
		self.assertEqual(out["status"], "Valid")
		self.assertEqual(frappe.db.get_value("Phone Reading Session", "txn-rules-000001", "serial_check"), "Mismatch confirmed by reader")  # still on record

	def test_a_reading_taken_far_from_the_property_goes_to_the_review_queue(self):
		far = self.session(self.plain, "txn-far-00000001", latitude=31.4604, longitude=74.2786, gps_accuracy_m=10)  # about 1.1 km north
		out = self.call(field_v1.submit_reading, reading=far)
		self.assertEqual(out["status"], "Flagged")
		self.assertIn("m from the property", self.reading(self.plain).checks)
		# near enough, and no location at all, are both ordinary readings
		self.assertEqual(self.call(field_v1.submit_reading, reading=self.session(self.solar, "txn-near-0000001", profile_id="GENERIC-NET", values=[
			{"register_id": "KWH_IMPORT", "value": 650, "source": "Manual"}, {"register_id": "KWH_EXPORT", "value": 20, "source": "Manual"}]))["status"], "Valid")
		nowhere = self.session(self.tou, "txn-nogps-000001", profile_id="GENERIC-3P-TOU", latitude=None, longitude=None,
		                       values=[{"register_id": "KWH_TOTAL", "value": 12890, "source": "Manual"}])
		self.assertEqual(self.call(field_v1.submit_reading, reading=nowhere)["status"], "Valid")

	def test_the_phone_gets_its_settings_and_the_office_sees_which_phones_have_the_list(self):
		self.settings(refresh_hours=2, photo_keep_days=45, photos_wifi_only=1, photo_max_side=99999)
		p = self.call(field_v1.sync_down)["policy"]
		self.assertEqual((p["refresh_hours"], p["photo_keep_days"], p["photos_wifi_only"], p["serial_check_required"]), (2, 45, True, False))
		self.assertEqual((p["photo_max_side"], p["photo_quality"]), (4000, 88))  # kept within what a phone can do; never saved = the default
		phone = frappe.db.get_value("Reader Phone", {"user": READER}, ["last_list_at", "last_list_count"], as_dict=True)
		self.assertTrue(phone.last_list_at)
		self.assertEqual(phone.last_list_count, 3)
		d = phone_app.delivery(self.cycle)
		by = {r["reader"]: r for r in d["readers"]}
		self.assertTrue(by[READER]["has_list"])
		self.assertEqual((by[READER]["meters"], by[READER]["done"]), (3, 0))
		self.assertFalse(by[OTHER_READER]["has_list"])  # that reader has never signed in on a phone
		self.assertEqual(by[OTHER_READER]["phones"], [])
		frappe.set_user(READER)
		self.assertRaises(frappe.PermissionError, phone_app.delivery, self.cycle)  # the office's view, not a reader's
		frappe.set_user("Administrator")

	def test_a_typed_value_has_no_confidence_of_its_own(self):
		typed = [{"register_id": "KWH_TOTAL", "raw_value": "3905", "value": 3905, "source": "Manual", "confidence": 0.52, "ocr_value": "3906"}]
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-typed-conf-01", values=typed))
		v = frappe.get_doc("Phone Reading Session", "txn-typed-conf-01").values[0]
		self.assertFalse(v.confidence)
		self.assertEqual(v.ocr_confidence, 0.52)  # an app before 0.2 sends the camera's confidence in `confidence`
		read = [{"register_id": "KWH_IMPORT", "value": 650, "source": "OCR", "confidence": 0.97, "ocr_value": "650"},
		        {"register_id": "KWH_EXPORT", "value": 20, "source": "Manual", "ocr_confidence": 0.4, "ocr_value": "28"}]
		self.call(field_v1.submit_reading, reading=self.session(self.solar, "txn-typed-conf-02", profile_id="GENERIC-NET", values=read))
		a, b = frappe.get_doc("Phone Reading Session", "txn-typed-conf-02").values
		self.assertEqual((a.confidence, a.ocr_confidence, b.confidence, b.ocr_confidence), (0.97, 0.97, 0.0, 0.4))

	# ---- increment 71: any meter, no model to choose
	def new_app(self):
		frappe.set_user("Guest")
		try:
			return field_v1.login(usr=READER, pwd=PWD, device_id="PHONE-NEW", device_name="New phone", app_version="0.3.0")["token"]
		finally:
			frappe.set_user("Administrator")

	def test_a_meter_without_a_profile_gets_the_one_for_every_meter_with_what_its_type_needs(self):
		token = self.new_app()
		out = self.call(field_v1.sync_down, token=token)
		by_ref = {a["reference_no"]: a for a in out["assignments"]}
		self.assertEqual({by_ref[c]["profile_id"] for c in (self.plain, self.solar, self.tou)}, {"UNIVERSAL"})
		# increment 76: by default the total, MDI, and a net meter's total export; nothing else is on the phone
		# v1.1 (user, 2026-12-04: "Yes, optional"): a single-phase meter is offered MDI but not made to give it
		self.assertEqual(frappe.db.get_value("Meter", frappe.db.get_value("Connection", self.plain, "current_meter"), "meter_type") or "Single Phase",
		                 "Single Phase")
		self.assertEqual((by_ref[self.plain]["required_registers"], by_ref[self.plain]["offered_registers"]), (["KWH_TOTAL"], ["KWH_TOTAL", "MDI_KW"]))
		self.assertEqual(by_ref[self.solar]["required_registers"], ["KWH_TOTAL", "KWH_EXPORT", "MDI_KW"])
		self.assertEqual(by_ref[self.tou]["required_registers"], ["KWH_TOTAL", "MDI_KW"])
		for c in (self.solar, self.tou):
			self.assertEqual(by_ref[c]["offered_registers"], by_ref[c]["required_registers"])
		for c in (self.plain, self.solar, self.tou):
			self.assertEqual(by_ref[c]["kind"], "consumer")
		# increment 72's readings, where the society switches them on: peak and off-peak, a net meter's in both directions
		self.settings(read_tou=1, read_kvarh=1)
		more = {a["reference_no"]: a for a in self.call(field_v1.sync_down, token=token)["assignments"]}
		self.assertEqual(more[self.solar]["required_registers"],
		                 ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "KWH_EXPORT", "KWH_EXPORT_PEAK", "KWH_EXPORT_OFFPEAK", "MDI_KW"])
		self.assertEqual(more[self.tou]["required_registers"], ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "MDI_KW"])
		self.assertEqual(more[self.tou]["offered_registers"], ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "KVARH_TOTAL", "MDI_KW"])
		self.assertEqual(more[self.plain]["offered_registers"], ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "KVARH_TOTAL", "MDI_KW"])
		self.settings(read_tou=0, read_kvarh=0)
		u = {p["id"]: p for p in out["profiles"]}["UNIVERSAL"]
		total = next(r for r in u["registers"] if r["id"] == "KWH_TOTAL")
		self.assertEqual((total["decimals"], total["maxDecimals"], total["mapsTo"]), (0, 3, "present_reading"))
		# a phone with the older app keeps the generic profile of the meter's type, which it understands
		old = {a["reference_no"]: a["profile_id"] for a in self.call(field_v1.sync_down)["assignments"]}
		self.assertEqual((old[self.plain], old[self.tou]), ("GENERIC-1P", "GENERIC-3P-TOU"))
		# ...until it is updated: the new version comes with its next call, no new sign-in
		updated = {a["reference_no"]: a["profile_id"] for a in self.call(field_v1.sync_down, app_version_header="0.3.0")["assignments"]}
		self.assertEqual(updated[self.plain], "UNIVERSAL")
		self.assertEqual(frappe.db.get_value("Reader Phone", {"user": READER, "device_id": "PHONE-1"}, "app_version"), "0.3.0")

	def test_two_decimals_are_taken_and_the_meter_remembers_what_it_showed(self):
		token = self.new_app()
		v = [{"register_id": "KWH_TOTAL", "raw_value": "04180.55", "value": 4180.55, "source": "OCR", "confidence": 0.97, "ocr_value": "04180.55"}]
		out = self.call(field_v1.submit_reading, token=token, reading=self.session(self.plain, "txn-any-meter-001", values=v, profile_id="UNIVERSAL"))
		self.assertEqual(out["status"], "Valid")
		self.assertEqual(self.reading(self.plain).present_reading, 4180.55)
		self.assertEqual(frappe.parse_json(frappe.db.get_value("Meter", "TST-FLD-M1", "display_format")), {"KWH_TOTAL": 2})
		a = {x["reference_no"]: x for x in self.call(field_v1.sync_down, token=token)["assignments"]}[self.plain]
		self.assertEqual(a["display_format"], {"KWH_TOTAL": 2})
		# a value typed without decimals says nothing about the display; one with a point updates it
		frappe.db.set_value("Meter Reading", self.reading(self.plain).name, "status", "Re-read Requested")
		self.call(field_v1.submit_reading, token=token, reading=self.session(self.plain, "txn-any-meter-002", profile_id="UNIVERSAL",
		                                                                values=[{"register_id": "KWH_TOTAL", "raw_value": "4181", "value": 4181, "source": "Manual"}]))
		self.assertEqual(frappe.parse_json(frappe.db.get_value("Meter", "TST-FLD-M1", "display_format")), {"KWH_TOTAL": 2})

	def test_the_profile_for_every_meter_feeds_export_and_demand_by_identifier(self):
		token = self.new_app()
		v = [{"register_id": "KWH_TOTAL", "raw_value": "650.5", "value": 650.5, "source": "Manual"},
		     {"register_id": "KWH_EXPORT", "raw_value": "20.25", "value": 20.25, "source": "Manual"}]
		self.call(field_v1.submit_reading, token=token, reading=self.session(self.solar, "txn-any-meter-003", values=v, profile_id="UNIVERSAL"))
		r = self.reading(self.solar)
		self.assertEqual((r.present_reading, r.present_export_reading), (650.5, 20.25))
		self.assertEqual(frappe.parse_json(frappe.db.get_value("Meter", "TST-FLD-N1", "display_format")), {"KWH_EXPORT": 2, "KWH_TOTAL": 1})

	def test_required_for_meter_types_is_checked_and_versions_the_profile(self):
		p = frappe.get_doc("Meter Profile", "UNIVERSAL")
		p.registers[1].required_for = "TOU, Bogus"
		self.assertRaises(frappe.ValidationError, p.save)
		p.reload()
		before = p.version
		p.registers[4].required_for = "Three Phase,TOU"
		p.save()
		self.assertEqual((p.version, p.registers[4].required_for), (before + 1, "Three Phase, TOU"))

	# ---- increment 72
	def test_a_net_meter_reading_keeps_import_and_export_by_peak_and_off_peak_and_bills_the_totals(self):
		token = self.new_app()
		v = [{"register_id": rid, "raw_value": raw, "value": float(raw), "source": "Manual"} for rid, raw in (
			("KWH_TOTAL", "650.5"), ("KWH_PEAK", "150.25"), ("KWH_OFFPEAK", "500.25"),
			("KWH_EXPORT", "20.5"), ("KWH_EXPORT_PEAK", "15.5"), ("KWH_EXPORT_OFFPEAK", "5.0"), ("MDI_KW", "4.2"))]
		out = self.call(field_v1.submit_reading, token=token, reading=self.session(self.solar, "txn-net-tou-0001", values=v, profile_id="UNIVERSAL"))
		self.assertEqual(out["status"], "Valid")
		r = self.reading(self.solar)
		self.assertEqual((r.present_reading, r.present_export_reading, r.mdi_kw), (650.5, 20.5, 4.2))  # billing takes the totals and MDI
		kept = {x.register_id: x.value for x in frappe.get_doc("Phone Reading Session", "txn-net-tou-0001").values}
		self.assertEqual((kept["KWH_EXPORT_PEAK"], kept["KWH_EXPORT_OFFPEAK"], kept["KWH_PEAK"]), (15.5, 5.0, 150.25))
		# next month the phone gets every register's previous value, peak and off-peak included
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		a = {x["reference_no"]: x for x in self.call(field_v1.sync_down, token=token)["assignments"]}[self.solar]
		self.assertEqual(a["display_format"]["KWH_EXPORT_PEAK"], 1)

	def test_the_profile_for_every_meter_is_brought_up_to_date_on_an_existing_site(self):
		from utility_billing.patches.v0_1 import universal_profile_mdi_and_net_tou as patch  # noqa: PLC0415

		p = frappe.get_doc("Meter Profile", "UNIVERSAL")
		# the shape increment 71 left on a site: no export peak/off-peak, MDI for TOU only, peak/off-peak for TOU only
		p.registers = [r for r in p.registers if r.register_id not in ("KWH_EXPORT_PEAK", "KWH_EXPORT_OFFPEAK")]
		for r in p.registers:
			if r.register_id in ("KWH_PEAK", "KWH_OFFPEAK", "MDI_KW"):
				r.required_for = "TOU"
		p.extra = '{"relations": [{"type": "SUM", "total": "KWH_TOTAL", "parts": ["KWH_PEAK", "KWH_OFFPEAK"], "tolerance": 1.0}]}'
		p.registers[0].label = "My own label"  # an administrator's change stays
		p.save()
		version = p.version
		patch.execute()
		p.reload()
		self.assertEqual([r.register_id for r in p.registers][:6],
		                 ["KWH_TOTAL", "KWH_PEAK", "KWH_OFFPEAK", "KWH_EXPORT", "KWH_EXPORT_PEAK", "KWH_EXPORT_OFFPEAK"])
		req = {r.register_id: r.required_for for r in p.registers}
		self.assertEqual((req["MDI_KW"], req["KWH_PEAK"], req["KWH_EXPORT_OFFPEAK"]), ("All", "TOU, Net Metering", "Net Metering"))
		self.assertEqual(len(frappe.parse_json(p.extra)["relations"]), 2)
		self.assertEqual((p.registers[0].label, p.version), ("My own label", version + 1))
		patch.execute()  # a second run changes nothing
		p.reload()
		self.assertEqual((len(p.registers), p.version), (8, version + 1))

	def test_mdi_becomes_optional_on_single_phase_meters_on_an_existing_site(self):
		"""v1.1: a site whose profile still requires MDI of every meter gets the new rule; a rule an administrator chose stays."""
		from utility_billing.install import MDI_REQUIRED_FOR, UNIVERSAL  # noqa: PLC0415
		from utility_billing.patches.v0_1 import mdi_optional_single_phase as patch  # noqa: PLC0415

		p = frappe.get_doc("Meter Profile", UNIVERSAL)
		mdi = next(r for r in p.registers if r.register_id == "MDI_KW")
		self.assertEqual(mdi.required_for, MDI_REQUIRED_FOR)  # a new site has it already
		mdi.required_for = "All"
		p.save()
		version = p.version
		patch.execute()
		p.reload()
		self.assertEqual((next(r for r in p.registers if r.register_id == "MDI_KW").required_for, p.version), (MDI_REQUIRED_FOR, version + 1))
		next(r for r in p.registers if r.register_id == "MDI_KW").required_for = "TOU"
		p.save()
		patch.execute()
		p.reload()
		self.assertEqual(next(r for r in p.registers if r.register_id == "MDI_KW").required_for, "TOU")

	# ---- increment 73: the bill's snaps
	def jpeg(self, colour):
		from io import BytesIO  # noqa: PLC0415

		from PIL import Image  # noqa: PLC0415

		buf = BytesIO()
		Image.new("RGB", (48, 24), colour).save(buf, "JPEG")
		return buf.getvalue()

	def upload(self, token, txn, register, colour):
		content = self.jpeg(colour)
		return self.call(field_v1.upload_photo, token=token, txn_id=txn, kind="Display", register_id=register,
		                 sha256=hashlib.sha256(content).hexdigest(), content_b64=base64.b64encode(content).decode())

	def test_the_bill_gets_the_snaps_of_total_import_and_total_export_and_the_rest_are_kept(self):
		token = self.new_app()
		v = [{"register_id": rid, "raw_value": raw, "value": float(raw), "source": "Manual"} for rid, raw in (
			("KWH_TOTAL", "650"), ("KWH_PEAK", "150"), ("KWH_OFFPEAK", "500"), ("KWH_EXPORT", "20"), ("KWH_EXPORT_PEAK", "15"),
			("KWH_EXPORT_OFFPEAK", "5"), ("MDI_KW", "4.2"))]
		self.call(field_v1.submit_reading, token=token, reading=self.session(self.solar, "txn-snaps-000001", values=v, profile_id="UNIVERSAL"))
		urls = {reg: self.upload(token, "txn-snaps-000001", reg, colour)["file_url"] for reg, colour in (
			("KWH_TOTAL", (200, 10, 10)), ("KWH_EXPORT", (10, 200, 10)), ("MDI_KW", (10, 10, 200)), ("KWH_PEAK", (200, 200, 10)))}
		r = self.reading(self.solar)
		self.assertEqual((r.photo, r.export_photo), (urls["KWH_TOTAL"], urls["KWH_EXPORT"]))  # MDI, taken last, isn't the bill's snap
		self.assertEqual(len(frappe.get_doc("Phone Reading Session", "txn-snaps-000001").photos), 4)  # every snap kept for the record
		# a retake of the total replaces the bill's snap
		again = self.upload(token, "txn-snaps-000001", "KWH_TOTAL", (120, 10, 10))["file_url"]
		self.assertEqual(self.reading(self.solar).photo, again)

	def test_a_photo_without_a_register_or_from_a_model_profile_still_goes_on_the_bill(self):
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-snaps-000002"))  # old app, GENERIC-1P
		url = self.upload(self.token, "txn-snaps-000002", None, (90, 90, 90))["file_url"]
		self.assertEqual(self.reading(self.plain).photo, url)
		v = [{"register_id": "KWH_IMPORT", "value": 800, "source": "Manual"}, {"register_id": "KWH_EXPORT", "value": 900, "source": "Manual"}]
		self.call(field_v1.submit_reading, reading=self.session(self.solar, "txn-snaps-000003", values=v, profile_id="GENERIC-NET"))
		imp = self.upload(self.token, "txn-snaps-000003", "KWH_IMPORT", (91, 90, 90))["file_url"]
		exp = self.upload(self.token, "txn-snaps-000003", "KWH_EXPORT", (92, 90, 90))["file_url"]
		self.assertEqual((self.reading(self.solar).photo, self.reading(self.solar).export_photo), (imp, exp))

	# ---- increment 75: the photo archive and server retention
	def archived_cycle(self):
		"""Two read meters with photographs (a net meter's four snaps, a plain meter's one), the cycle closed."""
		token = self.new_app()
		v = [{"register_id": rid, "raw_value": raw, "value": float(raw), "source": "Manual"} for rid, raw in (
			("KWH_TOTAL", "650"), ("KWH_PEAK", "150"), ("KWH_OFFPEAK", "500"), ("KWH_EXPORT", "20"), ("KWH_EXPORT_PEAK", "15"),
			("KWH_EXPORT_OFFPEAK", "5"), ("MDI_KW", "4.2"))]
		self.call(field_v1.submit_reading, token=token, reading=self.session(self.solar, "txn-archive-0001", values=v, profile_id="UNIVERSAL"))
		for reg, colour in (("KWH_TOTAL", (200, 1, 1)), ("KWH_EXPORT", (1, 200, 1)), ("MDI_KW", (1, 1, 200)), ("KWH_PEAK", (200, 200, 1))):
			self.upload(token, "txn-archive-0001", reg, colour)
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-archive-0002"))
		self.upload(self.token, "txn-archive-0002", None, (9, 9, 9))
		frappe.db.set_value("Reading Cycle", self.cycle, "status", "Closed")
		return frappe.get_doc("Reading Cycle", self.cycle)

	def zip_of(self, file_url):
		import zipfile  # noqa: PLC0415

		path = frappe.get_doc("File", {"file_url": file_url}).get_full_path()
		return zipfile.ZipFile(path)

	def test_a_closed_cycles_photographs_are_archived_with_an_index_and_fingerprints(self):
		frappe.db.set_value("Reading Cycle", self.cycle, "status", "Open")
		self.assertRaises(frappe.ValidationError, photo_archive.build, self.cycle)  # readings not final yet
		self.archived_cycle()
		out = photo_archive.build(self.cycle)
		self.assertEqual((out["photos"], out["problems"]), (5, 0))
		z = self.zip_of(out["file_url"])
		names = z.namelist()
		month = MONTH[:7]
		self.assertIn(f"TST-FLD/{month}/index.csv", names)
		self.assertIn(f"TST-FLD/{month}/README.txt", names)
		photos = [n for n in names if n.endswith(".jpg")]
		self.assertEqual(len(photos), 5)
		self.assertTrue(all(n.startswith(f"TST-FLD/{month}/R1/") for n in photos))  # by route
		self.assertTrue(any("TST-FLD-N1_" in n and "_Display_KWH_EXPORT_" in n for n in photos))
		import csv  # noqa: PLC0415
		import hashlib as h  # noqa: PLC0415

		rows = list(csv.DictReader(io.StringIO(z.read(f"TST-FLD/{month}/index.csv").decode())))
		self.assertEqual({r["check"] for r in rows}, {"OK"})
		for r in rows:  # the fingerprint in the index is the file's in the archive
			self.assertEqual(h.sha256(z.read(r["archive_path"])).hexdigest(), r["sha256"])
		c = frappe.get_doc("Reading Cycle", self.cycle)
		self.assertEqual((c.archive_status, c.archive_photos, c.archive_problems), ("Built", 5, 0))
		path = frappe.get_doc("File", {"file_url": out["file_url"]}).get_full_path()
		with open(path, "rb") as f:
			self.assertEqual(h.sha256(f.read()).hexdigest(), c.archive_sha256)
		folder = os.path.dirname(path)  # one archive file on the server, not a copy beside it
		self.assertEqual([n for n in os.listdir(folder) if n.startswith(os.path.basename(path)[:-4])], [os.path.basename(path)])
		frappe.set_user(READER)
		self.assertRaises(frappe.PermissionError, photo_archive.build, self.cycle)  # the office's work
		frappe.set_user("Administrator")

	def test_a_changed_or_missing_photograph_is_reported_and_its_cycle_keeps_its_photographs(self):
		self.archived_cycle()
		url = self.reading(self.plain).photo
		with open(frappe.get_doc("File", {"file_url": url}).get_full_path(), "ab") as f:
			f.write(b"tampered")
		out = photo_archive.build(self.cycle)
		self.assertEqual(out["problems"], 1)
		photo_archive.mark_saved(self.cycle)
		frappe.db.set_value("Reading Cycle", self.cycle, "billing_month", add_days(MONTH, -1000))
		self.settings(server_photo_months=1)
		photo_archive.daily()
		self.assertEqual(frappe.db.get_value("Reading Cycle", self.cycle, "archive_status"), "Saved")  # not removed
		self.assertTrue(frappe.db.exists("File", {"file_url": url}))

	def test_photographs_leave_the_server_only_after_the_archive_is_saved_and_the_months_have_passed(self):
		self.archived_cycle()
		self.assertRaises(frappe.ValidationError, photo_archive.mark_saved, self.cycle)  # nothing archived yet
		out = photo_archive.build(self.cycle)
		self.settings(server_photo_months=24)
		photo_archive.daily()  # built but not saved: nothing goes
		self.assertTrue(frappe.db.exists("File", {"file_url": out["file_url"]}))
		saved = photo_archive.mark_saved(self.cycle)
		self.assertTrue(saved["remove_after"])
		photo_archive.daily()  # saved, but the cycle is recent and the ZIP a day old: nothing goes
		self.assertEqual(frappe.db.get_value("Reading Cycle", self.cycle, "archive_status"), "Saved")
		self.assertTrue(self.reading(self.solar).photo)
		# a week later the ZIP goes; years later the photographs
		frappe.db.set_value("Reading Cycle", self.cycle, {"archive_saved_on": add_days(now_datetime(), -8), "billing_month": add_days(MONTH, -1000)})
		before = [p.photo for p in frappe.get_doc("Phone Reading Session", "txn-archive-0001").photos]
		paths = [frappe.get_doc("File", {"file_url": u}).get_full_path() for u in [out["file_url"], *before]]
		photo_archive.daily()
		self.assertEqual([p for p in paths if os.path.exists(p)], [])  # off the disk, the ZIP included
		c = frappe.get_doc("Reading Cycle", self.cycle)
		self.assertEqual((c.archive_status, c.archive_file), ("Photos Removed", None))
		self.assertTrue(c.archive_sha256)  # kept, to check the office copy
		self.assertFalse(frappe.db.exists("File", {"file_url": out["file_url"]}))
		for url in before:
			self.assertFalse(frappe.db.exists("File", {"file_url": url}))
		s = frappe.get_doc("Phone Reading Session", "txn-archive-0001")
		self.assertEqual(len(s.photos), 4)  # the records stay, with their fingerprints
		self.assertTrue(all(p.sha256 and not p.photo for p in s.photos))
		self.assertFalse(self.reading(self.solar).photo)
		self.assertRaises(frappe.ValidationError, photo_archive.build, self.cycle)  # nothing left to archive

	def test_the_society_may_keep_the_photographs_on_the_server(self):
		self.archived_cycle()
		photo_archive.build(self.cycle)
		self.settings(server_photo_months=0)
		self.assertIsNone(photo_archive.mark_saved(self.cycle)["remove_after"])
		frappe.db.set_value("Reading Cycle", self.cycle, "billing_month", add_days(MONTH, -1000))
		photo_archive.daily()
		self.assertEqual(frappe.db.get_value("Reading Cycle", self.cycle, "archive_status"), "Saved")
		self.assertTrue(self.reading(self.solar).photo)

	def test_a_place_with_no_location_learns_it_from_a_good_gps_reading(self):
		# v1.8.0: Smart Field's route map. A good fix fills an empty location once; a poor fix or a set location changes nothing
		prop = frappe.db.get_value("Connection", self.plain, "property")
		frappe.db.set_value("Property", prop, {"latitude": 0, "longitude": 0})
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-loc-poor-0001", gps_accuracy_m=45, latitude=31.5, longitude=74.3))
		self.assertEqual(flt(frappe.db.get_value("Property", prop, "latitude")), 0)
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-loc-good-0001", gps_accuracy_m=12, latitude=31.4511, longitude=74.2799))
		self.assertEqual(tuple(flt(x) for x in frappe.db.get_value("Property", prop, ["latitude", "longitude"])), (31.4511, 74.2799))
		self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Property", "reference_name": prop, "content": ["like", "%txn-loc-good-0001%"]}))
		self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-loc-again-001", gps_accuracy_m=5, latitude=31.46, longitude=74.29))
		self.assertEqual(flt(frappe.db.get_value("Property", prop, "latitude")), 31.4511)  # never overwritten
		# a transformer with no location learns it the same way
		tx, check = self.transformer()
		frappe.db.set_value("Transformer", tx, {"latitude": 0, "longitude": 0})
		self.call(field_v1.submit_reading, reading={"txn_id": "txn-loc-tx-00001", "kind": "transformer", "reading": check, "captured_at": str(now_datetime()),
		                                            "profile_id": "UNIVERSAL", "profile_version": 3, "latitude": 31.4521, "longitude": 74.2801,
		                                            "gps_accuracy_m": 20, "app_version": "0.4.0",
		                                            "values": [{"register_id": "KWH_TOTAL", "value": 5100, "source": "Manual"}]})
		self.assertEqual(tuple(flt(x) for x in frappe.db.get_value("Transformer", tx, ["latitude", "longitude"])), (31.4521, 74.2801))

	# ---- v1.8.0: meter replacement on the round
	def replace(self, client_id="client-replace-0001", **more):
		args = {"reading": self.reading(self.plain).name, "old_meter": "TST-FLD-M1", "final_reading": 3950, "new_meter_serial": "TST-FLD-NEW1",
		        "new_first_reading": 0, "reason": "Burnt", "latitude": 31.4505, "longitude": 74.2787, "accuracy_m": 9,
		        "captured_at": str(add_days(now_datetime(), -1)), "client_id": client_id, **more}
		return self.call(field_v1.meter_replacement, **args)

	def test_a_meter_replaced_on_the_round_changes_once_the_office_approves(self):
		from utility_billing.utility_billing import servicereq  # noqa: PLC0415

		self.assertRaises(field_v1.Conflict, self.replace, old_meter="SOMETHING-ELSE")  # the account's meter changed since the list
		self.assertRaises(frappe.ValidationError, self.replace, reason="Lost")
		self.assertRaises(frappe.ValidationError, self.replace, reason="Other")  # Other needs the note
		out = self.replace()
		self.assertEqual(out["status"], "Waiting approval")
		self.assertEqual(self.replace(), out)  # sent again from the outbox: the same request
		self.assertRaises(field_v1.Conflict, self.replace, client_id="client-replace-0002")  # one open meter change per account
		sr = frappe.get_doc("Service Request", out["name"])
		swap_day = add_days(nowdate(), -1)
		self.assertEqual((sr.kind, sr.connection, sr.new_meter, sr.old_meter_reading, str(sr.effective_date)),
		                 ("Meter change", self.plain, "TST-FLD-NEW1", 3950.0, str(swap_day)))
		self.assertEqual(frappe.db.get_value("Meter", "TST-FLD-NEW1", ["meter_type", "status"]), ("Single Phase", "In Store"))
		self.assertEqual([s.status for s in sr.steps], ["Pending", "Done"])
		# the phone sees it on the account and sends no second one
		down = self.call(field_v1.sync_down)
		self.assertTrue(down["can_replace_meter"])
		mine = next(a for a in down["assignments"] if a["reference_no"] == self.plain)
		self.assertEqual(mine["open_meter_change"], {"name": sr.name, "status": "Waiting approval"})
		# its photos go to the request
		content = self.jpeg((90, 30, 30))
		b64, digest = base64.b64encode(content).decode(), hashlib.sha256(content).hexdigest()
		photo = self.call(field_v1.upload_photo, txn_id=sr.name, kind="Old meter display", sha256=digest, content_b64=b64)
		self.assertFalse(photo["duplicate"])
		self.assertTrue(self.call(field_v1.upload_photo, txn_id=sr.name, kind="Old meter display", sha256=digest, content_b64=b64)["duplicate"])
		self.assertIn("Old meter display", [d.document_name for d in frappe.get_doc("Service Request", sr.name).documents])
		self.assertRaises(frappe.PermissionError, self.call, field_v1.upload_photo, token=self.sign_in(user=OTHER_READER, device="PHONE-9"),
		                  txn_id=sr.name, kind="New meter display", content_b64=b64)
		# the Billing Manager approves: the old meter closes at its final reading on the day of the swap and the new one starts
		servicereq.advance(sr.name, 1, remarks="Approved")
		self.assertEqual(frappe.db.get_value("Service Request", sr.name, "status"), "Completed")
		rows = {m.meter: m for m in frappe.get_doc("Connection", self.plain).meters}
		self.assertEqual((str(rows["TST-FLD-M1"].removed_on), flt(rows["TST-FLD-M1"].end_reading)), (str(swap_day), 3950.0))
		self.assertEqual((str(rows["TST-FLD-NEW1"].installed_on), flt(rows["TST-FLD-NEW1"].start_reading)), (str(swap_day), 0.0))
		self.assertIsNone(next(a for a in self.call(field_v1.sync_down)["assignments"] if a["reference_no"] == self.plain)["open_meter_change"])

	def test_a_meter_in_use_elsewhere_is_not_taken(self):
		self.assertRaises(field_v1.Conflict, self.replace, new_meter_serial=frappe.db.get_value("Connection", self.solar, "current_meter"))
		self.assertRaises(frappe.ValidationError, self.replace, final_reading=None)  # the final reading, or "couldn't be read"
		out = self.replace(final_reading=None, old_unreadable=1, client_id="client-replace-0003")
		self.assertEqual(frappe.db.get_value("Service Request", out["name"], "old_meter_unreadable"), 1)

	# ---- v1.8.0: the supervisor's review on the phone
	def cid(self, n):
		# a decision's client ID is remembered in the cache, which outlives each test's rollback: one per test run
		if not hasattr(self, "_cid"):
			self._cid = frappe.generate_hash(length=10)
		return f"client-review-{self._cid}-{n}"

	def boss(self):
		boss = "tst.field.boss@example.com"
		if not frappe.db.exists("User", boss):
			u = frappe.get_doc({"doctype": "User", "email": boss, "first_name": "Field Boss", "send_welcome_email": 0}).insert(ignore_permissions=True)
			u.add_roles("Billing Manager")
		update_password(boss, PWD)
		frappe.set_user("Guest")
		try:
			return field_v1.login(usr=boss, pwd=PWD, device_id="PHONE-BOSS", device_name="Boss phone", app_version="1.4.0")
		finally:
			frappe.set_user("Administrator")

	def test_a_supervisor_decides_flagged_readings_on_the_phone(self):
		boss = self.boss()
		self.assertTrue(boss["tabs"]["review"])
		self.assertFalse(self.call(field_v1.sync_down)["tabs"]["review"])  # a reader doesn't review
		far = {"latitude": 31.4604, "longitude": 74.2786, "gps_accuracy_m": 10}  # about 1.1 km from the house: flagged
		self.assertEqual(self.call(field_v1.submit_reading, reading=self.session(self.plain, "txn-review-plain01", **far))["status"], "Flagged")
		self.upload(self.token, "txn-review-plain01", "KWH_TOTAL", (120, 40, 40))
		self.assertEqual(self.call(field_v1.submit_reading, reading=self.session(self.solar, "txn-review-solar01", profile_id="GENERIC-NET", values=[
			{"register_id": "KWH_IMPORT", "value": 650, "source": "Manual"}, {"register_id": "KWH_EXPORT", "value": 20, "source": "Manual"}], **far))["status"],
			"Flagged")
		self.assertEqual(self.call(field_v1.submit_reading, reading=self.session(self.tou, "txn-review-tou0001", profile_id="GENERIC-3P-TOU",
		                                                                       values=[{"register_id": "KWH_TOTAL", "value": 12890, "source": "Manual"}],
		                                                                       **far))["status"], "Flagged")
		self.assertRaises(frappe.PermissionError, self.call, field_v1.review_queue)  # not for a reader
		q = self.call(field_v1.review_queue, token=boss["token"], cycle=self.cycle)
		rows = {r["consumer"]: r for r in q["rows"]}
		self.assertTrue(q["can_decide"])
		plain = rows[self.plain]
		self.assertEqual([v["register"] for v in plain["values"]], ["KWH_TOTAL"])
		self.assertEqual(plain["values"][0]["value"], 3905.0)
		self.assertTrue(plain["flags"] and plain["photo_thumb_b64"] and plain["consequence"])
		self.assertLessEqual(len(base64.b64decode(plain["photo_thumb_b64"])), 25 * 1024)
		self.assertEqual([p["kind"] for p in plain["photos"]], ["Display"])
		full = self.call(field_v1.review_photo, token=boss["token"], name=plain["name"], photo_id=plain["photos"][0]["id"])
		self.assertTrue(base64.b64decode(full["content_b64"]).startswith(b"\xff\xd8\xff"))
		self.assertRaises(frappe.DoesNotExistError, self.call, field_v1.review_photo, token=boss["token"], name=plain["name"], photo_id="not-a-file")
		self.assertEqual([v["register"] for v in rows[self.solar]["values"]], ["KWH_IMPORT", "KWH_EXPORT"])
		# approve, with the same answer when the phone sends it again
		ok = self.call(field_v1.review_action, token=boss["token"], name=plain["name"], action="approve", client_id=self.cid(1))
		self.assertEqual(ok, {"name": plain["name"], "status": "Approved"})
		self.assertEqual(self.call(field_v1.review_action, token=boss["token"], name=plain["name"], action="approve", client_id=self.cid(1)), ok)
		# correct: a net meter's reading needs the register
		solar = rows[self.solar]["name"]
		self.assertRaises(frappe.ValidationError, self.call, field_v1.review_action, token=boss["token"], name=solar, action="correct", value=25,
		                  reason="Export misread on site", client_id=self.cid(2))
		self.call(field_v1.review_action, token=boss["token"], name=solar, action="correct", value=25, register="KWH_EXPORT",
		          reason="Export misread on site", client_id=self.cid(3))
		self.assertEqual(flt(frappe.db.get_value("Meter Reading", solar, "present_export_reading")), 25.0)
		self.assertEqual(flt(frappe.db.get_value("Meter Reading", solar, "present_reading")), 650.0)
		# return for a re-read needs the reason; the meter is back on the reader's list
		tou = rows[self.tou]["name"]
		self.assertRaises(frappe.ValidationError, self.call, field_v1.review_action, token=boss["token"], name=tou, action="return",
		                  client_id=self.cid(4))
		back = self.call(field_v1.review_action, token=boss["token"], name=tou, action="return", reason="Read the meter again, please",
		                 client_id=self.cid(5))
		self.assertEqual(back["status"], "Re-read Requested")
		self.assertEqual(next(a for a in self.call(field_v1.sync_down)["assignments"] if a["reading"] == tou)["status"], "Re-read Requested")

	# ---- increment 76: transformer meters
	def transformer(self):
		"""A transformer with its check meter, put on the reader's route and into the cycle."""
		feeder = frappe.get_doc({"doctype": "Feeder", "society": SOC, "feeder_code": "F1", "feeder_name": "Feeder 1", "enabled": 1}).insert().name
		meter = frappe.get_doc({"doctype": "Meter", "serial_no": "TST-FLD-TX1", "society": SOC, "utility": "Electricity", "digits": 6, "multiplier": 40,
		                        "meter_type": "Bulk / Check Meter", "start_reading": 5000}).insert().name
		tx = frappe.get_doc({"doctype": "Transformer", "society": SOC, "transformer_code": "TX1", "feeder": feeder, "kva_rating": 200,
		                     "location": "Block F corner", "check_meter": meter, "enabled": 1, "latitude": 31.4504, "longitude": 74.2786}).insert().name
		route = frappe.get_doc("Reading Route", {"society": SOC, "route_code": "R1"})
		route.append("stops", {"stop_type": "Check Meter", "meter": meter})
		route.save()
		readings.create_reading_sheet(self.cycle)
		return tx, frappe.db.get_value("Check Meter Reading", {"reading_cycle": self.cycle, "meter": meter})

	def test_transformer_meters_come_as_their_own_kind_to_an_app_that_knows_them(self):
		tx, check = self.transformer()
		self.assertTrue(check)
		frappe.set_user("Guest")
		token = field_v1.login(usr=READER, pwd=PWD, device_id="PHONE-04", device_name="New phone", app_version="0.4.0")["token"]
		frappe.set_user("Administrator")
		rows = self.call(field_v1.sync_down, token=token)["assignments"]
		self.assertEqual(sorted(a["kind"] for a in rows), ["consumer", "consumer", "consumer", "transformer"])
		t = next(a for a in rows if a["kind"] == "transformer")
		self.assertEqual((t["reading"], t["meter_no"], t["reference_no"], t["profile_id"], t["digits"], t["multiplier"]),
		                 (check, "TST-FLD-TX1", tx, "UNIVERSAL", 6, 40.0))
		self.assertIn("Transformer", t["consumer_name"])
		self.assertEqual((t["previous"]["present_reading"], t["required_registers"], t["offered_registers"], t["address"]),
		                 (5000.0, ["KWH_TOTAL"], ["KWH_TOTAL", "MDI_KW"], "Block F corner"))
		# an older app would send it as a consumer's reading: it doesn't get it (0.3.x here)
		self.assertEqual({a["kind"] for a in self.call(field_v1.sync_down, token=self.new_app())["assignments"]}, {"consumer"})
		self.assertEqual({a.get("kind", "consumer") for a in self.call(field_v1.sync_down)["assignments"]}, {"consumer"})

	def test_a_transformer_meters_reading_goes_to_its_check_meter_reading(self):
		tx, check = self.transformer()
		s = {"txn_id": "txn-transformer-01", "kind": "transformer", "reading": check, "captured_at": str(now_datetime()), "profile_id": "UNIVERSAL",
		     "profile_version": 3, "latitude": 31.4505, "longitude": 74.2787, "gps_accuracy_m": 8, "app_version": "0.4.0", "serial_check": "Matched",
		     "values": [{"register_id": "KWH_TOTAL", "raw_value": "005120.5", "value": 5120.5, "source": "OCR", "confidence": 0.95, "ocr_value": "005120.5"},
		                {"register_id": "MDI_KW", "raw_value": "3.2", "value": 3.2, "source": "Manual"}]}
		out = self.call(field_v1.submit_reading, reading=s)
		self.assertEqual((out["status"], out["units"]), ("Read", 4820.0))  # (5120.5 - 5000) x 40
		c = frappe.get_doc("Check Meter Reading", check)
		self.assertEqual((c.present_reading, c.mdi_kw, c.source, c.field_reading, c.status), (5120.5, 3.2, "Mobile", "txn-transformer-01", "Read"))
		self.assertEqual(self.call(field_v1.submit_reading, reading=s), out)  # sent twice: one reading
		fr = frappe.get_doc("Phone Reading Session", "txn-transformer-01")
		self.assertEqual((fr.check_meter_reading, fr.meter_reading, fr.meter, len(fr.values)), (check, None, "TST-FLD-TX1", 2))
		self.assertLess(fr.distance_m, 30)
		url = self.upload(self.token, "txn-transformer-01", "KWH_TOTAL", (7, 70, 7))["file_url"]
		self.upload(self.token, "txn-transformer-01", "MDI_KW", (70, 7, 7))
		self.assertEqual(frappe.db.get_value("Check Meter Reading", check, "photo"), url)  # the total's snap; MDI's is kept on the session
		self.assertEqual(frappe.parse_json(frappe.db.get_value("Meter", "TST-FLD-TX1", "display_format")), {"KWH_TOTAL": 1, "MDI_KW": 1})
		# the consumers' readings are untouched, and another reader can't send this meter's
		self.assertEqual(self.reading(self.plain).status, "Pending")
		other = self.sign_in(OTHER_READER, device="PHONE-9")
		self.assertRaises(field_v1.Conflict, self.call, field_v1.submit_reading, token=other, reading={**s, "txn_id": "txn-transformer-02"})
		# the cycle's archive takes its photographs too
		frappe.db.set_value("Reading Cycle", self.cycle, "status", "Closed")
		self.assertEqual(photo_archive.build(self.cycle)["photos"], 2)

	def test_a_transformer_meter_that_could_not_be_read_or_reads_lower_says_why(self):
		tx, check = self.transformer()
		base = {"kind": "transformer", "reading": check, "captured_at": str(now_datetime()), "profile_id": "UNIVERSAL", "profile_version": 3, "app_version": "0.4.0"}
		out = self.call(field_v1.submit_reading, reading={**base, "txn_id": "txn-transformer-03", "values": [], "exception_code": "Locked", "remarks": "Substation locked"})
		c = frappe.get_doc("Check Meter Reading", check)
		self.assertEqual((out["status"], c.status), ("Pending", "Pending"))
		self.assertIn("Not read: Locked", c.remarks)
		low = {**base, "txn_id": "txn-transformer-04", "confirmations": "LOWER_THAN_PREVIOUS(KWH_TOTAL) 5000",
		       "values": [{"register_id": "KWH_TOTAL", "raw_value": "4990", "value": 4990, "source": "Manual"}]}
		self.assertEqual(self.call(field_v1.submit_reading, reading=low)["status"], "Read")  # taken, with what the reader confirmed as the reason
		self.assertIn("LOWER_THAN_PREVIOUS", frappe.db.get_value("Check Meter Reading", check, "remarks"))

	def test_nobody_edits_a_field_reading_by_hand(self):
		meta = frappe.get_meta("Phone Reading Session")
		self.assertFalse([p.role for p in meta.permissions if p.write or p.create or p.delete])


class IntegrationTestReadingIntelligence(IntegrationTestFieldAPI):
	"""Increment 80 (AI-MTR-03, 05, 07, 08): what the phone's own data says about a reading reaches the reviewer."""

	def send(self, conn, n, values, **more):
		txn = f"80000000-aaaa-4bbb-8ccc-{n:012d}"
		out = self.call(field_v1.submit_reading, reading=self.session(conn, txn, values=values, **more))
		return out, self.reading(conn)

	def test_a_sure_camera_reading_is_valid_and_an_unsure_one_goes_to_review(self):
		out, r = self.send(self.plain, 1, [{"register_id": "KWH_TOTAL", "value": 3905, "source": "OCR", "confidence": 0.97}])
		self.assertEqual((out["status"], r.severity, r.checks_version), ("Valid", None, None))
		out, r = self.send(self.tou, 3, [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 61}], profile_id="GENERIC-3P-TOU")
		self.assertEqual(out["status"], "Flagged")  # 61 (a percentage) is under the 80 set
		self.assertIn("the camera was only 61% sure", r.checks)
		self.assertEqual((r.severity, r.checks_version), ("Medium", "2026.12"))

	def test_a_sure_camera_reading_changed_by_the_reader_is_high_and_an_unsure_one_is_not_flagged(self):
		typed = {"register_id": "KWH_TOTAL", "raw_value": "3905", "value": 3905, "source": "Manual", "ocr_value": "3985"}
		out, r = self.send(self.plain, 4, [{**typed, "confidence": 0.93}])
		self.assertEqual((out["status"], r.severity), ("Flagged", "High"))
		self.assertIn("the camera read 3985", r.checks)
		self.assertIn("the reader typed 3905", r.checks)
		# the same on a camera that wasn't sure: typing is the proper fallback
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		out, r = self.send(self.plain, 5, [{**typed, "confidence": 0.55}])
		self.assertEqual((out["status"], r.checks), ("Valid", None))  # the re-read cleared the earlier note

	def test_the_settings_switch_each_signal(self):
		typed = [{"register_id": "KWH_TOTAL", "raw_value": "3905", "value": 3905, "source": "Manual"}]
		out, r = self.send(self.plain, 6, typed)
		self.assertEqual(out["status"], "Valid")  # typed with no camera reading: not sent to review unless the society says so
		s = frappe.get_doc("Phone App Settings")
		s.update({"flag_typed_reading": 1, "flag_low_confidence": 0, "min_confidence_percent": 90})
		s.save()
		frappe.clear_document_cache("Phone App Settings", "Phone App Settings")
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		out, r = self.send(self.plain, 7, typed)
		self.assertEqual((out["status"], r.severity), ("Flagged", "Low"))
		self.assertIn("typed by the reader with no camera reading", r.checks)
		out, r = self.send(self.tou, 8, [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.5}], profile_id="GENERIC-3P-TOU")
		self.assertEqual(out["status"], "Valid")  # the unsure-camera rule is switched off

	def test_maximum_demand_is_never_judged_by_the_cameras_confidence(self):
		v = [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.95},
		     {"register_id": "MDI_KW", "value": 19.2, "source": "OCR", "confidence": 0.5}]  # the phone never rates a kW page highly
		out, r = self.send(self.tou, 20, v, profile_id="GENERIC-3P-TOU")
		self.assertEqual((out["status"], r.mdi_kw, r.checks), ("Valid", 19.2, None))

	def test_maximum_demand_above_the_sanctioned_load_goes_to_review(self):
		from utility_billing.utility_billing import reading_review  # noqa: PLC0415

		frappe.db.set_value("Connection", self.tou, "sanctioned_load_kw", 15)
		frappe.clear_cache(doctype="Connection")
		v = lambda kw: [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.95},  # noqa: E731
		                {"register_id": "MDI_KW", "value": kw, "source": "Manual"}]
		out, r = self.send(self.tou, 21, v(14.5), profile_id="GENERIC-3P-TOU")
		self.assertEqual((out["status"], r.checks), ("Valid", None))  # within the sanctioned 15 kW
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		out, r = self.send(self.tou, 22, v(19.2), profile_id="GENERIC-3P-TOU")
		self.assertEqual((out["status"], r.severity), ("Flagged", "Medium"))
		self.assertIn("Maximum demand 19.2 kW is above the sanctioned load of 15.0 kW.", r.checks)
		self.assertEqual(reading_review.queue(cycle=self.cycle)["rows"][0]["flag"], "MDI above sanctioned load")
		readings.approve_reading(r.name, "Load extension request raised", "Confirmed issue")
		r.reload()
		self.assertEqual((r.status, r.review_outcome, r.units), ("Approved", "Confirmed issue", 440.0))  # billed as read; the load is followed up

	def test_peak_and_off_peak_that_dont_add_up(self):
		v = lambda peak: [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.95, "consumption": 440},  # noqa: E731
		                  {"register_id": "KWH_PEAK", "value": 3350, "source": "OCR", "consumption": peak},
		                  {"register_id": "KWH_OFFPEAK", "value": 9540, "source": "OCR", "consumption": 300}]
		out, r = self.send(self.tou, 9, v(140), profile_id="GENERIC-3P-TOU")
		self.assertEqual(out["status"], "Valid")  # 140 + 300 = 440
		frappe.db.set_value("Meter Reading", r.name, "status", "Re-read Requested")
		out, r = self.send(self.tou, 10, v(40), profile_id="GENERIC-3P-TOU")
		self.assertEqual((out["status"], r.severity), ("Flagged", "High"))
		self.assertIn("don't add up", r.checks)

	def test_the_reviewer_sees_how_it_was_read_and_records_what_was_found(self):
		from utility_billing.utility_billing import mis, reading_review  # noqa: PLC0415

		typed = [{"register_id": "KWH_TOTAL", "raw_value": "3905", "value": 3905, "source": "Manual", "ocr_value": "3985", "confidence": 0.93}]
		_out, r = self.send(self.plain, 11, typed)
		_out, r2 = self.send(self.tou, 12, [{"register_id": "KWH_TOTAL", "value": 12890, "source": "OCR", "confidence": 0.6}], profile_id="GENERIC-3P-TOU")
		q = reading_review.queue(cycle=self.cycle)
		self.assertEqual([x["severity"] for x in q["rows"]], ["High", "Medium"])  # the most serious first
		first = q["rows"][0]
		self.assertEqual([x["flag"] for x in q["rows"]], ["Camera reading changed", "Camera unsure"])  # a few words; the sentence is beside it
		self.assertEqual(reading_review.short_flag("Zero use\nLower than previous reading (120 entered): taken as the same reading, 0 units"),
		                 "Lower than previous reading (120 entered): taken as the same reading, 0 units"[:60])  # the most serious line
		self.assertEqual(first["camera"], [{"register": "KWH_TOTAL", "value": "3905", "source": "Manual", "sure": 93, "camera_read": "3985",
		                                    "wants_look": True, "second_look": None, "second_look_value": None, "second_look_note": None}])  # v1.5: the AI's second look
		self.assertEqual(q["rows"][1]["camera"][0]["sure"], 60)
		self.assertNotIn("Data error", q["outcomes"])
		self.assertRaises(frappe.ValidationError, readings.approve_reading, r2.name, "Checked the photo", "Not an outcome")
		readings.approve_reading(r2.name, "Checked the photo: the reading is right", "Valid unusual use")
		readings.correct_reading(r.name, 3985, "The photo shows 3985")
		r.reload(), r2.reload()
		self.assertEqual((r.review_outcome, r2.review_outcome, r2.status), ("Data error", "Valid unusual use", "Approved"))
		# next month's queue tells the reviewer this account was corrected before
		self.assertEqual(reading_review.earlier_corrections([self.plain], frappe.utils.add_months(MONTH, 1)), {self.plain: 1})
		# what each was flagged for stays after the correction cleared the checks, so the checks' accuracy can be counted (increment 82)
		self.assertEqual((r.checks, r.status), (None, "Valid"))
		self.assertIn("the reader typed 3905", r.flagged_for)
		from utility_billing.utility_billing import mis_more  # noqa: PLC0415

		acc = {x["item"]: x for x in mis_more.reading_check_accuracy(SOC)}
		self.assertEqual({k: (v["raised"], v["right"], v["false_alarm"], v["waiting"]) for k, v in acc.items()},
		                 {"Camera reading changed": (1, 1, 0, 0), "Camera unsure": (1, 0, 1, 0)})
		self.assertEqual(mis_more.reading_check_accuracy(SOC, from_month=frappe.utils.add_months(MONTH, 1)), [])
		# the reader's figures (part of the AI Add-on)
		_c, data, msg, *_x = mis.run("reader_quality", {"society": SOC, "reading_cycle": self.cycle})
		self.assertEqual(data, [])
		self.assertIn("AI Add-on", msg)
		from utility_billing.utility_billing import licensing  # noqa: PLC0415

		licensing.store_ai_modules([{"module": "AI Add-on", "society": SOC, "plan": "Trial", "from_date": "2026-01-01", "to_date": "2099-12-31"},
		                            {"module": "Meter Reading App", "plan": "Subscribed", "from_date": "2026-01-01"}], source="test")
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		_c, data, _msg, *_x = mis.run("reader_quality", {"society": SOC, "reading_cycle": self.cycle})
		(row,) = data
		self.assertEqual((row["reader"], row["readings"], row["typed"], row["camera_changed"], row["corrected"], row["flagged"], row["sure"]),
		                 (READER, 2, 1, 1, 1, 2, 60.0))
		self.assertEqual(row["score"], 78)  # corrected 50% -> 40, camera changed 50% -> 25, typed 50% -> 12.5: 77.5, rounded
		self.assertIn("corrected in the office 50%", row["why"])
