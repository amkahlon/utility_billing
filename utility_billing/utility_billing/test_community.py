# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.6: facility booking (FAC-01 to 06) and gate passes (GATE-01 to 06), through the resident app's and the guard's APIs."""

import json
from datetime import timedelta

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_days, add_months, get_datetime, getdate, now_datetime, nowdate
from frappe.utils.password import update_password

from utility_billing.api import field_v1
from utility_billing.api import resident_v1 as api
from utility_billing.utility_billing import facilities, gate
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_resident_app import ResidentCase
from utility_billing.utility_billing.testing import COMPLAINT_OFFICER, FIELD_STAFF, GATE_GUARD, make_users

DUE = 1104  # what the house owes before anything here
PWD = "Gate-Guard-Pass-26!"


class UnitTestCommunityRules(UnitTestCase):
	def test_the_records_and_the_rules_agree(self):
		self.assertEqual(tuple(frappe.get_meta("Facility Booking").get_field("status").options.split("\n")), facilities.STATUSES)
		self.assertEqual(tuple(frappe.get_meta("Gate Pass").get_field("kind").options.split("\n")), gate.KINDS)
		self.assertEqual(tuple(frappe.get_meta("Gate Pass").get_field("status").options.split("\n")), (gate.ACTIVE, gate.USED, gate.CANCELLED, gate.EXPIRED))
		self.assertEqual(tuple(frappe.get_meta("Gate Request").get_field("status").options.split("\n")),
		                 (gate.WAITING, gate.ALLOWED, gate.REFUSED, gate.NO_ANSWER))
		self.assertEqual((field_v1.GUARD_ROLE, gate.GUARD_ROLE, field_v1.VERSION, api.VERSION), ("Gate Guard", "Gate Guard", "1.9.0", "1.10.0"))
		self.assertTrue(all(frappe.get_meta("Facility").has_field(d) for d in facilities.DAYS))

	def test_phones_vehicles_and_days_are_cleaned(self):
		self.assertEqual((gate.clean_phone("0300-123 4567"), gate.clean_phone("+92 300 1234567"), gate.clean_phone("12")), ("03001234567", "23001234567", ""))
		self.assertEqual(gate.clean_vehicle("lea-1234 "), "LEA1234")
		self.assertEqual((gate._days("mon, Friday,xx"), gate._days("Mon,Tue,Wed,Thu,Fri,Sat,Sun"), gate._days("")), (["Mon", "Fri"], [], []))
		self.assertEqual((facilities.minutes("09:30:00"), facilities.hhmm(570)), (570, "09:30"))


class CommunityCase(ResidentCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Society", SOC, {"enable_facility_booking": 1, "enable_gate_passes": 1, "gate_log_months": 12})
		frappe.clear_document_cache("Society", SOC)
		self.addCleanup(frappe.clear_document_cache, "Society", SOC)
		self.token = self.sign_up()["token"]
		self.resident = frappe.db.get_value("Resident Phone", {"device_id": "PHONE-R1"}, "resident")
		self.n = 0

	def society(self, **values):
		frappe.db.set_value("Society", SOC, values)
		frappe.clear_document_cache("Society", SOC)

	def owed(self):
		return frappe.db.get_value("Customer Ledger Entry", {"connection": self.conn}, "balance", order_by="creation desc, name desc")

	def as_user(self, user, fn, *args, **kw):
		frappe.set_user(user)
		try:
			return fn(*args, **kw)
		finally:
			frappe.set_user("Administrator")

	def notices(self, event):
		return frappe.get_all("Resident Notice", filters={"resident": self.resident, "event": event}, pluck="body", order_by="creation")

	def app_id(self, kind="ID"):
		self.n += 1
		return f"TST-{kind}-{self.n:06d}"


class IntegrationTestFacilityBooking(CommunityCase):
	def setUp(self):
		super().setUp()
		for fee in ("Hall booking", "Hall deposit"):
			if not frappe.db.exists("Fee Type", f"{SOC}-{fee}"):
				frappe.get_doc({"doctype": "Fee Type", "fee_name": fee, "society": SOC, "amount": 1, "enabled": 1}).insert()
		self.day = add_days(getdate(nowdate()), 3)

	def facility(self, **kw):
		doc = frappe.get_doc({"doctype": "Facility", "facility_name": "TST Community Hall", "society": SOC, "enabled": 1, "capacity": 1, "open_from": "09:00:00",
		                      "open_to": "22:00:00", "slot_minutes": 60, "max_slots": 4, "needs_approval": 0, "days_ahead": 30, "fee": 2000,
		                      "fee_type": f"{SOC}-Hall booking", "deposit": 5000, "deposit_fee_type": f"{SOC}-Hall deposit", "free_cancel_hours": 24, **kw})
		doc.insert()
		return doc.name

	def book(self, fac, **kw):
		return self.call(api.book_facility, self.token, **{"house": self.prop, "facility": fac, "date": str(self.day), "from_time": "10:00", "slots": 2,
		                                                    "app_id": self.app_id("BOOK"), **kw})

	def test_free_slots_are_booked_once_and_the_fee_and_deposit_are_charged(self):
		fac = self.facility()
		o = self.call(api.facilities, self.token, house=self.prop)
		self.assertEqual((o["on"], [(f["name"], f["fee"], f["deposit"], f["needs_approval"]) for f in o["facilities"]]),
		                 (True, [("TST Community Hall", 2000, 5000, False)]))
		day = self.call(api.facility_slots, self.token, house=self.prop, facility=fac, date=str(self.day))
		self.assertEqual((day["open"], len(day["slots"]), day["slots"][0], {s["free"] for s in day["slots"]}), (True, 13, {"from": "09:00", "to": "10:00", "free": 1}, {1}))
		b = self.book(fac, guests=20, purpose="Birthday", app_id="TST-BOOK-SAME-1")
		self.assertEqual((b["status"], b["from"], b["to"], b["fee"], b["deposit"], b["can_cancel"]), ("Approved", "10:00", "12:00", 2000, 5000, True))
		self.assertEqual(self.owed(), DUE + 7000)  # FAC-04: on the house's account, so on the next bill or paid before
		doc = frappe.get_doc("Facility Booking", b["id"])
		self.assertEqual((doc.source, doc.resident, doc.connection, bool(doc.fee_charge), bool(doc.deposit_charge)), ("App", self.resident, self.conn, True, True))
		self.assertEqual((self.book(fac, app_id="TST-BOOK-SAME-1")["id"], self.owed()), (b["id"], DUE + 7000))  # sent twice, booked once
		day = self.call(api.facility_slots, self.token, house=self.prop, facility=fac, date=str(self.day))
		self.assertEqual({s["from"]: s["free"] for s in day["slots"][:4]}, {"09:00": 1, "10:00": 0, "11:00": 0, "12:00": 1})
		self.assertRaises(frappe.ValidationError, self.book, fac, from_time="11:00", slots=1)  # taken
		self.assertEqual(self.book(fac, from_time="12:00", slots=1)["status"], "Approved")
		self.assertIn("confirmed", self.notices("booking.updated")[0])
		self.assertEqual([x["id"] for x in self.call(api.bookings, self.token)["bookings"]][-1], b["id"])

	def test_the_facilitys_rules_are_kept(self):
		fac = self.facility(per_month=2, max_guests=50, fee=0, deposit=0, fee_type=None, deposit_fee_type=None)
		self.assertRaises(frappe.ValidationError, self.book, fac, from_time="21:00", slots=2)  # past closing
		self.assertRaises(frappe.ValidationError, self.book, fac, from_time="10:30", slots=1)  # not on a slot
		self.assertRaises(frappe.ValidationError, self.book, fac, slots=5)  # longer than the longest booking
		self.assertRaises(frappe.ValidationError, self.book, fac, guests=51)
		self.assertRaises(frappe.ValidationError, self.book, fac, date=str(add_days(getdate(nowdate()), -1)))
		self.assertRaises(frappe.ValidationError, self.book, fac, date=str(add_days(getdate(nowdate()), 31)))
		doc = frappe.get_doc("Facility", fac)
		doc.append("blocked_dates", {"from_date": self.day, "reason": "Society function"})
		doc.set(facilities.DAYS[add_days(self.day, 1).weekday()], 0)
		doc.save()
		closed = self.call(api.facility_slots, self.token, house=self.prop, facility=fac, date=str(self.day))
		self.assertEqual((closed["open"], closed["reason"], closed["slots"]), (False, "Society function", []))
		self.assertRaises(frappe.ValidationError, self.book, fac)
		self.assertRaises(frappe.ValidationError, self.book, fac, date=str(add_days(self.day, 1)))  # closed on that weekday
		other = str(add_days(self.day, 2))
		first = self.book(fac, date=other)
		self.assertEqual((first["status"], self.owed()), ("Approved", DUE))  # no fee: nothing charged
		self.book(fac, date=other, from_time="14:00")
		self.assertRaises(frappe.ValidationError, self.book, fac, date=other, from_time="18:00")  # two a month
		frappe.db.set_value("Facility", fac, "who_may_book", facilities.OWNERS_ONLY)
		frappe.clear_document_cache("Facility", fac)
		frappe.db.set_value("Facility", fac, "per_month", 0)
		frappe.clear_document_cache("Facility", fac)
		self.assertRaises(frappe.ValidationError, self.book, fac, date=other, from_time="18:00")  # a tenant, not the owner
		self.society(enable_facility_booking=0)
		self.assertEqual(self.call(api.facilities, self.token, house=self.prop), {"on": False, "facilities": []})
		self.assertRaises(frappe.ValidationError, self.book, fac, date=other, from_time="18:00")

	def test_the_office_approves_refuses_and_marks_done_and_cancelling_follows_the_rule(self):
		fac = self.facility(needs_approval=1)
		a = self.book(fac)
		self.assertEqual((a["status"], self.owed()), ("Requested", DUE))  # nothing charged until approved
		self.assertRaises(frappe.PermissionError, self.as_user, FIELD_STAFF, facilities.approve, a["id"])
		self.assertEqual(self.as_user(COMPLAINT_OFFICER, facilities.approve, a["id"]), "Approved")
		self.assertEqual(self.owed(), DUE + 7000)
		self.assertIn("approved", self.notices("booking.updated")[-1])
		# cancelled three days before: inside the free time, so the fee and the deposit come off (FAC-05)
		c = self.call(api.cancel_booking, self.token, booking=a["id"])
		self.assertEqual((c["status"], c["fee_kept"], self.owed()), ("Cancelled", False, DUE))
		# a booking for tomorrow, cancelled inside 48 hours: the fee stays, the deposit comes off
		frappe.db.set_value("Facility", fac, "free_cancel_hours", 48)
		frappe.clear_document_cache("Facility", fac)
		b = self.book(fac, date=str(add_days(getdate(nowdate()), 1)))
		self.as_user(COMPLAINT_OFFICER, facilities.approve, b["id"])
		c = self.call(api.cancel_booking, self.token, booking=b["id"])
		self.assertEqual((c["status"], c["fee_kept"], self.owed()), ("Cancelled", True, DUE + 2000))
		self.assertIn("the fee stays", self.notices("booking.updated")[-1])
		# refused with a reason
		r = self.book(fac, from_time="15:00")
		self.assertRaises(frappe.ValidationError, self.as_user, COMPLAINT_OFFICER, facilities.refuse, r["id"], "")
		self.as_user(COMPLAINT_OFFICER, facilities.refuse, r["id"], "Hall under repair")
		self.assertIn("Hall under repair", self.notices("booking.updated")[-1])
		# used, then marked done: the deposit goes back; kept only with a reason
		d = self.book(fac, from_time="18:00")
		self.as_user(COMPLAINT_OFFICER, facilities.approve, d["id"])
		self.assertRaises(frappe.ValidationError, self.as_user, COMPLAINT_OFFICER, facilities.done, d["id"])  # its time hasn't come
		frappe.db.set_value("Facility Booking", d["id"], "starts_on", now_datetime() - timedelta(hours=3))
		self.assertRaises(frappe.ValidationError, self.as_user, COMPLAINT_OFFICER, facilities.done, d["id"], keep_deposit=1)
		self.assertEqual(self.as_user(COMPLAINT_OFFICER, facilities.done, d["id"]), "Done")
		self.assertEqual(self.owed(), DUE + 2000 + 2000)
		self.assertRaises(frappe.ValidationError, self.call, api.cancel_booking, self.token, booking=d["id"])
		# a reminder the day before; a request nobody decided closes after its day
		e = self.book(fac, date=str(add_days(getdate(nowdate()), 1)), from_time="20:00")
		self.as_user(COMPLAINT_OFFICER, facilities.approve, e["id"])
		late = self.book(fac, date=str(add_days(getdate(nowdate()), 2)), from_time="09:00")
		frappe.db.set_value("Facility Booking", late["id"], "booking_date", add_days(getdate(nowdate()), -1))
		facilities.daily()
		facilities.daily()
		self.assertEqual(len([n for n in self.notices("booking.updated") if n.startswith("Reminder")]), 1)
		self.assertEqual(frappe.db.get_value("Facility Booking", late["id"], "status"), "Refused")


class IntegrationTestGate(CommunityCase):
	def setUp(self):
		super().setUp()
		make_users()
		update_password(GATE_GUARD, PWD)
		frappe.db.delete("Reader Phone", {"user": GATE_GUARD})
		# v1.6.1: the guard is set to this society in User Access, as an office does it. Without it the guard's society is "the only
		# one with gate passes on", and another society left switched on at the site (found on qa.localhost) failed three tests here.
		frappe.db.delete("User Permission", {"user": GATE_GUARD, "allow": "Society"})
		frappe.get_doc({"doctype": "User Permission", "user": GATE_GUARD, "allow": "Society", "for_value": SOC}).insert(ignore_permissions=True)
		frappe.set_user("Guest")
		try:
			self.guard = field_v1.login(usr=GATE_GUARD, pwd=PWD, device_id="PHONE-G1", device_name="Gate phone", app_version="1.1.0")
		finally:
			frappe.set_user("Administrator")

	def gate(self, fn, **kw):
		frappe.set_user("Guest")
		try:
			return fn(field_token=self.guard["token"], **kw)
		finally:
			frappe.set_user("Administrator")

	def events(self, *events):
		return self.gate(field_v1.gate_events, events=json.dumps(list(events)))["results"]

	def new_pass(self, **kw):
		return self.call(api.new_gate_pass, self.token, **{"house": self.prop, "kind": "Visitor", "name": "Bilal Ahmed", "app_id": self.app_id("PASS"), **kw})

	def test_a_pass_opens_the_gate_once_and_the_house_is_told(self):
		self.assertEqual(self.guard["tabs"], {"readings": False, "jobs": False, "gate": True, "manage": False, "review": False})
		p = self.new_pass(mobile="0300-123 4567", vehicle="lea-1234", app_id="TST-PASS-SAME-1")
		self.assertRegex(p["code"], r"^\d{6}$")
		self.assertEqual((p["qr"], p["status"], p["vehicle"], p["phone"], p["recurring"]), (f"UMSGP:{SOC}:{p['code']}", "Active", "LEA1234", "03001234567", False))
		self.assertEqual(self.new_pass(app_id="TST-PASS-SAME-1")["id"], p["id"])  # sent twice, made once
		self.assertEqual([x["id"] for x in self.call(api.gate_passes, self.token, house=self.prop)["passes"]], [p["id"]])
		sync = self.gate(field_v1.gate_sync)
		self.assertEqual((sync["society"], [x["code"] for x in sync["passes"]], sync["blocked"], sync["inside"]), (SOC, [p["code"]], [], []))
		self.assertIn(self.prop, [h["house"] for h in sync["houses"]])
		# the guard lets the visitor in: an entry, the pass is used up, the house is told (GATE-03, 04)
		r = self.events({"event_id": "TST-GATE-IN-0001", "action": "in", "code": p["code"]})[0]
		self.assertEqual((r["status"], r["warning"]), ("recorded", None))
		e = frappe.get_doc("Gate Entry", r["entry"])
		self.assertEqual((e.entry_type, e.visitor_name, e.vehicle_no, e.property, e.guard, e.time_out), ("Pass", "Bilal Ahmed", "LEA1234", self.prop, GATE_GUARD, None))
		self.assertEqual(frappe.db.get_value("Gate Pass", p["id"], ["status", "uses"]), ("Used", 1))
		self.assertIn("Bilal Ahmed came in", self.notices("gate.arrival")[0])
		self.assertEqual(self.events({"event_id": "TST-GATE-IN-0001", "action": "in", "code": p["code"]})[0]["status"], "duplicate")  # uploaded twice
		self.assertEqual(frappe.db.count("Gate Entry", {"gate_pass": p["id"]}), 1)
		self.assertEqual(len(self.gate(field_v1.gate_sync)["inside"]), 1)
		out = self.events({"event_id": "TST-GATE-OUT-001", "action": "out", "entry_event_id": "TST-GATE-IN-0001"})[0]
		self.assertEqual(out["status"], "recorded")
		self.assertTrue(frappe.db.get_value("Gate Entry", r["entry"], "time_out"))
		log = self.call(api.gate_log, self.token, house=self.prop)["entries"]
		self.assertEqual([(x["name"], x["let_in_by"], bool(x["out"])) for x in log], [("Bilal Ahmed", "Pass", True)])
		# a used pass shown again is recorded with a warning for the guard and the office
		again = self.events({"event_id": "TST-GATE-IN-0002", "action": "in", "code": p["code"]})[0]
		self.assertIn("already used", again["warning"])
		self.assertEqual(self.events({"event_id": "TST-GATE-IN-0003", "action": "in", "code": "000000x"})[0]["status"], "error")
		# cancelled by the resident: it leaves the guard's list
		q = self.new_pass(name="Sana Tariq")
		self.assertEqual(self.call(api.cancel_gate_pass, self.token, gate_pass=q["id"])["status"], "Cancelled")
		self.assertEqual(self.gate(field_v1.gate_sync)["passes"], [])

	def test_a_visitor_without_a_pass_is_asked_about_and_a_blocked_one_is_flagged(self):
		frappe.get_doc({"doctype": "Blocked Visitor", "society": SOC, "vehicle_no": "abc 123", "reason": "Banned by the committee"}).insert()
		self.assertRaises(frappe.ValidationError, self.new_pass, vehicle="ABC-123")  # GATE-05: no pass for a blocked visitor
		self.assertEqual(self.gate(field_v1.gate_sync)["blocked"], [{"name": None, "phone": None, "vehicle": "ABC123", "reason": "Banned by the committee"}])
		asked = self.gate(field_v1.gate_ask, event_id="TST-GATE-ASK-001", house=self.prop, visitor_name="Courier Ali", kind="Delivery")
		self.assertEqual((asked["status"], asked["residents_told"], asked["kind"]), ("Waiting", 1, "Delivery"))
		self.assertEqual(self.gate(field_v1.gate_ask, event_id="TST-GATE-ASK-001", house=self.prop, visitor_name="Courier Ali")["id"], asked["id"])
		self.assertIn("Courier Ali is at the gate", self.notices("gate.ask")[0])
		waiting = self.call(api.gate_questions, self.token)["questions"]
		self.assertEqual([(w["id"], w["name"]) for w in waiting], [(asked["id"], "Courier Ali")])
		self.assertEqual(self.call(api.gate_answer, self.token, question=asked["id"], allow=1)["status"], "Allowed")
		self.assertEqual(self.call(api.gate_answer, self.token, question=asked["id"], allow=0)["status"], "Allowed")  # the first answer counts
		self.assertEqual(self.gate(field_v1.gate_answers, requests=json.dumps([asked["id"]]))["requests"][0]["status"], "Allowed")
		self.assertEqual(self.call(api.gate_questions, self.token)["questions"], [])
		r = self.events({"event_id": "TST-GATE-IN-0010", "action": "in", "house": self.prop, "visitor_name": "Courier Ali", "kind": "Delivery",
		                 "request": asked["id"]},
		                {"event_id": "TST-GATE-IN-0011", "action": "in", "house": self.prop, "visitor_name": "Unknown Driver", "vehicle_no": "ABC 123"},
		                {"event_id": "TST-GATE-IN-0012", "action": "in", "house": "NO-SUCH-HOUSE", "visitor_name": "X Y"})
		self.assertEqual([x["status"] for x in r], ["recorded", "recorded", "error"])
		self.assertEqual(frappe.db.get_value("Gate Entry", r[0]["entry"], ["entry_type", "kind"]), ("Resident's answer", "Delivery"))
		self.assertEqual(frappe.db.get_value("Gate Entry", r[1]["entry"], "entry_type"), "Walk-in")
		self.assertIn("Blocked visitor: Banned by the committee", r[1]["warning"])
		# nobody answers: the question closes by itself
		late = self.gate(field_v1.gate_ask, event_id="TST-GATE-ASK-002", house=self.prop, visitor_name="Late Visitor")
		frappe.db.set_value("Gate Request", late["id"], "asked_on", now_datetime() - timedelta(minutes=gate.ANSWER_MINUTES + 1))
		self.assertEqual(self.gate(field_v1.gate_answers, requests=json.dumps([late["id"]]))["requests"][0]["status"], "No answer")
		self.assertEqual(self.call(api.gate_answer, self.token, question=late["id"], allow=1)["status"], "No answer")

	def test_regular_passes_the_limits_and_the_nightly_cleaning(self):
		now = now_datetime()
		self.assertRaises(frappe.ValidationError, self.new_pass, valid_to=str(now + timedelta(days=8)))  # a one-time pass: a week at most
		self.assertRaises(frappe.ValidationError, self.new_pass, valid_to=str(now - timedelta(hours=1)))
		self.assertRaises(frappe.ValidationError, self.new_pass, name="A")
		m = self.new_pass(kind="Service worker", name="Shazia Bibi", recurring=1, days=json.dumps(["Mon", "Wed"]), valid_to=str(now + timedelta(days=90)))
		self.assertEqual((m["recurring"], m["days"], m["kind"]), (True, ["Mon", "Wed"], "Service worker"))
		p = frappe.get_doc("Gate Pass", m["id"])
		monday = get_datetime(f"{add_days(getdate(nowdate()), 7 - getdate(nowdate()).weekday())} 10:00:00")
		self.assertEqual((gate.valid_at(p, monday), bool(gate.valid_at(p, monday + timedelta(days=1)))), (None, True))
		r = self.events({"event_id": "TST-GATE-IN-0020", "action": "in", "code": m["code"]})[0]
		self.assertEqual((r["status"], frappe.db.get_value("Gate Pass", m["id"], "status")), ("recorded", "Active"))  # a regular pass isn't used up
		# the log older than the society's months goes; a pass past its time ends (GATE-06)
		frappe.db.set_value("Gate Entry", r["entry"], "time_in", add_months(now, -13))
		one = self.new_pass(name="One Time")
		frappe.db.set_value("Gate Pass", one["id"], "valid_to", now - timedelta(minutes=5))
		gate.daily()
		self.assertFalse(frappe.db.exists("Gate Entry", r["entry"]))
		self.assertEqual(frappe.db.get_value("Gate Pass", one["id"], "status"), "Expired")
		# other staff and other houses are refused; off for the society, the app hides it
		frappe.db.set_value("Gate Pass", one["id"], "connection", None)
		self.assertRaises(frappe.PermissionError, self.call, api.cancel_gate_pass, self.token, gate_pass=one["id"])
		self.society(enable_gate_passes=0)
		self.assertEqual(self.call(api.gate_passes, self.token, house=self.prop)["on"], False)
		self.assertRaises(frappe.ValidationError, self.new_pass)
		# the guard's society has no gate now: the phone is refused. Where no society on the site has one, at the door
		# (PhoneRefused); where another does (a shared test site), at the society check ("aren't switched on for your society")
		self.assertRaises((field_v1.PhoneRefused, frappe.ValidationError), self.gate, field_v1.gate_sync)
