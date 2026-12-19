# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 88: the complaint's clock, holds, escalation, emergency alerts and safety advice (CMP-07 to 10), outages (OUT-01 to
04) and what staff are told (specification 6.3). On the billing test case: house N 2308 in block N."""

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_to_date, get_datetime, now_datetime

from utility_billing.api import resident_v1
from utility_billing.utility_billing import complaints, outages
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_complaints import ComplaintCase
from utility_billing.utility_billing.testing import (
	BILLING_OFFICER,
	COMPLAINT_OFFICER,
	COMPLAINT_SUPERVISOR,
	FIELD_STAFF,
	FIELD_STAFF_2,
	GENERAL_MANAGER,
	MANAGEMENT,
)


class UnitTestClock(UnitTestCase):
	def test_the_clock_leaves_out_the_time_on_hold(self):
		at = lambda h, m=0: get_datetime(f"2026-12-01 {h:02d}:{m:02d}:00")  # noqa: E731
		c = frappe._dict(status="Assigned", registered_on=at(8), due_by=at(12), held_minutes=0, held_on=None, resolved_on=None, closed_on=None)
		self.assertEqual(complaints.clock(c, now=at(9, 30)), {"used": 90, "left": 150, "on_hold": False, "overdue": False})
		self.assertEqual(complaints.clock(c, now=at(13)), {"used": 300, "left": -60, "on_hold": False, "overdue": True})
		# put on hold at 9:00; at 11:00 the clock still reads as at 9:00
		c.update(status="On Hold", held_on=at(9))
		self.assertEqual(complaints.clock(c, now=at(11)), {"used": 60, "left": 180, "on_hold": True, "overdue": False})
		self.assertEqual(complaints.clock(c, now=at(15)), {"used": 60, "left": 180, "on_hold": True, "overdue": False})  # never overdue on hold
		# resumed at 11:00: two hours don't count, and the expected time moves on by them
		self.assertEqual(complaints.end_hold(c, now=at(11)), 120)
		c.status = "Assigned"
		self.assertEqual((c.held_minutes, c.due_by, c.held_on), (120, at(14), None))
		self.assertEqual(complaints.clock(c, now=at(12)), {"used": 120, "left": 120, "on_hold": False, "overdue": False})
		# resolved: the time used stops; no limit: nothing is left to count
		c.update(status="Resolved", resolved_on=at(13))
		self.assertEqual(complaints.clock(c, now=at(20))["used"], 180)
		self.assertIsNone(complaints.clock(frappe._dict(status="Assigned", registered_on=at(8), due_by=None, held_minutes=0), now=at(9))["left"])

	def test_the_queue_puts_overdue_first_then_by_priority(self):
		rank = lambda **kw: complaints.rank_of(frappe._dict({"status": "Assigned", "priority": "Medium", "escalation_level": 0, **kw}))  # noqa: E731
		self.assertEqual([rank(priority=p) for p in ("Emergency", "High", "Medium", "Normal", "Low")], [1, 2, 3, 4, 5])
		self.assertEqual(rank(priority="Low", escalation_level=1), 0)
		self.assertEqual(rank(priority="Low", escalation_level=1, status="On Hold"), 5)  # waiting isn't overdue
		self.assertEqual([rank(status=s) for s in ("Resolved", "Closed", "Rejected", "Duplicate")], [9, 9, 9, 9])

	def test_durations_read_plainly(self):
		self.assertEqual([complaints.duration(m) for m in (0, 59, 60, 150, 2879, 2880, 4320)],
		                 ["0 min", "59 min", "1 h 0 min", "2 h 30 min", "47 h 59 min", "2.0 days", "3.0 days"])

	def test_the_starting_list_has_advice_for_dangers_and_marks_supply_faults(self):
		names = {t[0] for _u, types in complaints.STARTING_LIST.values() for t in types}
		self.assertLessEqual(set(complaints.SAFETY), names)
		self.assertLessEqual(set(complaints.OUTAGE_TYPES), names)
		for advice in complaints.SAFETY.values():
			self.assertNotIn("touch the", advice.lower().replace("do not touch", ""))  # nobody is told to handle anything live


class ClockCase(ComplaintCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Complaint Department", self.electricity, {"supervisor": COMPLAINT_SUPERVISOR, "manager": MANAGEMENT, "duty_officer": FIELD_STAFF_2})
		frappe.db.set_value("Society", SOC, "complaint_final_escalation", GENERAL_MANAGER)
		frappe.clear_document_cache("Society", SOC)
		for user, mobile in ((COMPLAINT_SUPERVISOR, "03110000001"), (FIELD_STAFF_2, "03110000002")):
			frappe.db.set_value("User", user, "mobile_no", mobile)
		frappe.db.delete("Notification Log", {"document_type": "Complaint"})

	def told(self, user, c):
		return frappe.get_all("Notification Log", filters={"for_user": user, "document_type": "Complaint", "document_name": c.name},
		                      pluck="subject", order_by="creation")

	def messages(self, doctype, name, **filters):
		return frappe.get_all("Message Log", filters={"reference_doctype": doctype, "reference_name": name, **filters},
		                      fields=["body", "recipient", "connection", "critical", "event", "channel"], order_by="creation")

	def backdate(self, c, minutes, *fields):
		"""Move a complaint's times into the past, as if that long had gone by."""
		c.reload()
		frappe.db.set_value("Complaint", c.name, {f: add_to_date(get_datetime(c.get(f)), minutes=-minutes) for f in fields if c.get(f)},
		                    update_modified=False)
		c.reload()


class IntegrationTestHoldsAndEscalation(ClockCase):
	def test_a_hold_stops_the_clock_and_the_resident_is_told_why(self):
		c = self.register()
		review = add_to_date(now_datetime(), days=2)
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_OFFICER, complaints.hold, c.name, "Part ordered.", str(review))  # a supervisor's step
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.hold, c.name, " ", str(review))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.hold, c.name, "Part ordered.", str(add_to_date(now_datetime(), hours=-1)))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.hold, c.name, "Part ordered.", None)
		due = get_datetime(c.due_by)
		self.assertEqual(self.step(COMPLAINT_SUPERVISOR, complaints.hold, c.name, "A new cut-out is on order", str(review))["status"], "On Hold")
		c.reload()
		self.assertEqual((c.status_before_hold, c.hold_reason, bool(c.held_on), c.priority_rank), ("Registered", "A new cut-out is on order", True, 2))
		self.assertIn("is waiting: A new cut-out is on order.", self.messages("Complaint", c.name)[-1].body)
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.hold, c.name, "Again.", str(review))
		# 90 minutes go by on hold
		self.backdate(c, 90, "held_on")
		self.assertEqual(complaints.clock(c)["on_hold"], True)
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_OFFICER, complaints.resume, c.name)
		self.step(COMPLAINT_SUPERVISOR, complaints.resume, c.name, "Part arrived.")
		c.reload()
		self.assertEqual((c.status, c.held_minutes, c.held_on, c.status_before_hold), ("Registered", 90, None, None))
		self.assertEqual(round((get_datetime(c.due_by) - due).total_seconds() / 60), 90)  # the expected time moved on by the hold
		self.assertEqual([e.action for e in c.events], ["Registered", "On hold", "Resumed"])
		self.assertIn("After 1 h 30 min on hold.", c.events[-1].note)
		self.assertEqual(c.hold_reason, "A new cut-out is on order")  # why it waited stays on the record
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.resume, c.name)

	def test_resolving_from_a_hold_ends_it(self):
		c = self.register()
		self.step(COMPLAINT_SUPERVISOR, complaints.hold, c.name, "Waiting for the resident.", str(add_to_date(now_datetime(), days=1)))
		self.backdate(c, 30, "held_on")
		self.step(COMPLAINT_OFFICER, complaints.resolve, c.name, "The resident called: it works.")
		c.reload()
		self.assertEqual((c.status, c.held_minutes, c.held_on), ("Resolved", 30, None))

	def test_past_its_time_limit_a_complaint_goes_up_level_by_level(self):
		crew = self.team("Electricity", "Line crew", [FIELD_STAFF])
		c = self.register()  # High, 4 hours
		due = get_datetime(c.due_by)
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(due, minutes=-1)), {"escalated": 0, "reviews": 0})
		self.assertEqual(self.told(COMPLAINT_SUPERVISOR, c), [])
		# at the limit: the supervisor, and the team that has it
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(due, minutes=1))["escalated"], 1)
		c.reload()
		self.assertEqual((c.escalation_level, c.priority_rank, c.team, c.status), (1, 0, crew, "Assigned"))  # told, not taken away
		self.assertEqual(len(self.told(COMPLAINT_SUPERVISOR, c)), 1)
		self.assertIn(f"Overdue by 1 min: complaint {c.name}", self.told(COMPLAINT_SUPERVISOR, c)[0])
		self.assertTrue(any("Overdue" in s for s in self.told(FIELD_STAFF, c)))
		self.assertEqual((self.told(MANAGEMENT, c), self.told(GENERAL_MANAGER, c)), ([], []))
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(due, minutes=30))["escalated"], 0)  # not again at the same level
		# at 150% of the four hours: the manager; at 200%: the General Manager
		complaints.check_time_limits(society=SOC, now=add_to_date(due, hours=2, minutes=1))
		self.assertEqual((len(self.told(MANAGEMENT, c)), self.told(GENERAL_MANAGER, c)), (1, []))
		complaints.check_time_limits(society=SOC, now=add_to_date(due, hours=4, minutes=1))
		c.reload()
		self.assertEqual((c.escalation_level, len(self.told(GENERAL_MANAGER, c))), (3, 1))
		self.assertEqual([e.action for e in c.events if e.action == "Escalated"], ["Escalated"] * 3)
		self.assertTrue(all(e.internal for e in c.events if e.action == "Escalated"))
		self.assertNotIn("Escalated", [e["action"] for e in complaints.public_timeline(c.name)])  # the resident isn't shown it
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(due, days=3))["escalated"], 0)
		# "Not fixed" starts the levels again
		self.step(FIELD_STAFF, complaints.resolve, c.name, "Reset.")
		self.step(COMPLAINT_OFFICER, complaints.reopen, c.name, "Off again.")
		self.assertEqual(frappe.db.get_value("Complaint", c.name, ["escalation_level", "priority_rank"]), (0, 2))

	def test_a_long_overdue_complaint_reaches_everyone_at_once_and_the_society_sets_the_steps(self):
		frappe.db.set_value("Society", SOC, {"complaint_escalate_manager_percent": 125, "complaint_escalate_gm_percent": 300})
		frappe.clear_document_cache("Society", SOC)
		c = self.register()
		due = get_datetime(c.due_by)
		self.assertEqual(complaints.escalation_times(c), [due, add_to_date(due, hours=1), add_to_date(due, hours=8)])
		complaints.check_time_limits(society=SOC, now=add_to_date(due, hours=9))
		self.assertEqual(frappe.db.get_value("Complaint", c.name, "escalation_level"), 3)
		self.assertEqual([len(self.told(u, c)) for u in (COMPLAINT_SUPERVISOR, MANAGEMENT, GENERAL_MANAGER)], [1, 1, 1])

	def test_a_complaint_on_hold_isnt_escalated_and_its_review_is_brought_up_once(self):
		c = self.register()
		review = add_to_date(now_datetime(), days=1)
		self.step(COMPLAINT_SUPERVISOR, complaints.hold, c.name, "Transformer on order.", str(review))
		out = complaints.check_time_limits(society=SOC, now=add_to_date(get_datetime(c.due_by), hours=20))
		self.assertEqual((out, frappe.db.get_value("Complaint", c.name, "escalation_level")), ({"escalated": 0, "reviews": 0}, 0))
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(review, minutes=1))["reviews"], 1)
		self.assertIn("Review the hold", self.told(COMPLAINT_SUPERVISOR, c)[-1])
		self.assertEqual(complaints.check_time_limits(society=SOC, now=add_to_date(review, hours=5))["reviews"], 0)

	def test_a_department_with_nobody_set_still_records_the_escalation(self):
		frappe.db.set_value("Complaint Department", self.electricity, {"supervisor": None, "manager": None})
		c = self.register()
		complaints.check_time_limits(society=SOC, now=add_to_date(get_datetime(c.due_by), minutes=5))
		c.reload()
		self.assertEqual(c.escalation_level, 1)
		self.assertIn("nobody is set", c.events[-1].note)


class IntegrationTestEmergenciesAndStaffAlerts(ClockCase):
	def test_an_emergency_alerts_the_duty_officer_and_supervisor_at_once_also_by_sms(self):
		sparking = self.type("Electricity", "Sparking, live wire or fire")
		c = self.register(sparking, description="Smoke from the meter")
		self.assertEqual((c.priority, c.time_limit_hours, c.priority_rank), ("Emergency", 1, 1))
		for user in (COMPLAINT_SUPERVISOR, FIELD_STAFF_2):
			(subject,) = self.told(user, c)
			self.assertIn(f"EMERGENCY {c.name}: Sparking, live wire or fire, house N 2308", subject)
		sms = [m for m in self.messages("Complaint", c.name) if not m.connection]  # to staff, not to an account
		self.assertEqual(sorted(m.recipient for m in sms), ["03110000001", "03110000002"])
		self.assertTrue(all(m.critical and m.channel == "SMS" for m in sms))  # at night too
		# the resident is given the safety advice before anything else (CMP-10)
		(to_resident,) = [m for m in self.messages("Complaint", c.name) if m.connection]
		self.assertTrue(to_resident.body.split(", ", 1)[1].startswith("Stay well away"), to_resident.body)
		self.assertIn(c.name, to_resident.body)
		self.assertEqual(c.safety_advice, complaints.SAFETY["Sparking, live wire or fire"])
		# an ordinary complaint sends no SMS to staff and no advice
		plain = self.register(self.voltage)
		self.assertEqual([m for m in self.messages("Complaint", plain.name) if not m.connection], [])
		self.assertIsNone(plain.safety_advice)

	def test_the_queue_lists_emergencies_and_overdue_complaints_first(self):
		low = self.register(self.street_light, connection=None, society=SOC, location_note="Street 2")
		high = self.register()
		emergency = self.register(self.type("Electricity", "Sparking, live wire or fire"))
		order = lambda: frappe.get_all("Complaint", filters={"society": SOC}, pluck="name", order_by="priority_rank asc, due_by asc")  # noqa: E731
		self.assertEqual(order(), [emergency.name, high.name, low.name])
		complaints.check_time_limits(society=SOC, now=add_to_date(get_datetime(low.due_by), minutes=1))  # everything is overdue by then
		self.step(COMPLAINT_OFFICER, complaints.resolve, emergency.name, "Made safe.")
		self.assertEqual(order()[-1], emergency.name)  # what is done goes last
		self.assertEqual(frappe.get_meta("Complaint").sort_field, "priority_rank")

	def test_staff_are_told_what_concerns_them(self):
		crew = self.team("Electricity", "Line crew", [FIELD_STAFF])
		c = self.register()
		self.assertIn(f"New complaint {c.name} for your team", self.told(FIELD_STAFF, c)[0])
		self.step(COMPLAINT_OFFICER, complaints.assign, c.name, user=FIELD_STAFF_2)
		self.assertIn(f"Complaint {c.name} is yours", self.told(FIELD_STAFF_2, c)[-1])
		self.step(COMPLAINT_OFFICER, complaints.assign, c.name, team=crew, user=FIELD_STAFF)
		self.assertIn("was given to someone else", self.told(FIELD_STAFF_2, c)[-1])
		self.assertIn("is yours", self.told(FIELD_STAFF, c)[-1])
		self.step(FIELD_STAFF, complaints.resolve, c.name, "Fuse replaced.")
		self.step(COMPLAINT_OFFICER, complaints.reopen, c.name, "Dark again.")
		for user in (COMPLAINT_SUPERVISOR, FIELD_STAFF):  # the supervisor, and whoever resolved it
			self.assertIn("Not fixed", self.told(user, c)[-1])
		self.assertEqual(self.told(BILLING_OFFICER, c), [])

	def test_a_list_made_before_gets_the_advice_and_supply_faults_where_nothing_was_set(self):
		gas = self.type("Gas", "Smell of gas")
		self.assertIn("1199", frappe.db.get_value("Complaint Type", gas, "safety_advice"))
		self.assertEqual(frappe.db.get_value("Complaint Type", self.no_supply, "outage_related"), 1)
		frappe.db.set_value("Complaint Type", gas, "safety_advice", None)
		frappe.db.set_value("Complaint Type", self.no_supply, "outage_related", 0)
		frappe.db.set_value("Complaint Type", self.type("Security", "Theft"), "safety_advice", "Call the society's guard room.")
		complaints.create_starting_list(SOC)
		self.assertIn("1199", frappe.db.get_value("Complaint Type", gas, "safety_advice"))
		self.assertEqual(frappe.db.get_value("Complaint Type", self.no_supply, "outage_related"), 1)
		self.assertEqual(frappe.db.get_value("Complaint Type", self.type("Security", "Theft"), "safety_advice"), "Call the society's guard room.")  # the society's own stays


class IntegrationTestOutages(ClockCase):
	def outage(self, user=COMPLAINT_SUPERVISOR, **kw):
		values = {"doctype": "Outage", "society": SOC, "scope": "Block", "block": "N", "department": self.electricity, "cause": "transformer fault", **kw}
		return self.step(user, lambda: frappe.get_doc(values).insert())

	def test_an_outage_finds_its_houses_tells_them_and_links_their_supply_complaints(self):
		before = self.register(description="No light")
		other = self.register(self.voltage)  # a separate problem at the same house
		self.assertRaises(frappe.PermissionError, self.outage, user=BILLING_OFFICER)
		self.assertRaises(frappe.PermissionError, self.outage, user=FIELD_STAFF)
		o = self.outage(expected_restoration=str(add_to_date(now_datetime(), hours=3)))
		self.assertEqual((o.status, o.houses_count, [(h.property, h.house_no, h.connection) for h in o.houses], o.utility),
		                 ("Active", 1, [(self.prop, "N 2308", self.conn)], "Electricity"))
		self.assertTrue(o.name.startswith(f"OUT-{SOC}-"))
		self.assertEqual(o.outage_title, "block N, transformer fault")
		before.reload()
		other.reload()
		self.assertEqual((before.outage, before.events[-1].action, other.outage), (o.name, "Linked to outage", None))
		self.assertEqual(frappe.db.get_value("Outage", o.name, ["complaints_linked", "notices_sent"]), (1, 1))
		(notice,) = self.messages("Outage", o.name)
		self.assertEqual((notice.connection, notice.event, notice.critical), (self.conn, "outage.notice", 1))
		self.assertIn("Electricity is off in your area (transformer fault). We are working on it. Expected back by", notice.body)
		# the desk is told the fault is known; the resident can still report it, and it is linked from the start (OUT-04)
		self.step(COMPLAINT_OFFICER, complaints.reject, before.name, "Registered twice by mistake.")
		known = self.step(COMPLAINT_OFFICER, complaints.house, connection=self.conn)["outage"]
		self.assertEqual(known["outage"], o.name)
		self.assertIn("already known", known["text"])
		again = self.register()
		self.assertEqual((again.outage, [e.action for e in again.events]), (o.name, ["Registered", "Linked to outage"]))
		self.assertIn("already known", self.messages("Complaint", again.name)[0].body)
		# the expected time changes: the houses are told
		later = add_to_date(now_datetime(), hours=6)
		self.assertRaises(frappe.PermissionError, self.step, FIELD_STAFF, outages.update_expected, o.name, str(later))
		self.step(COMPLAINT_SUPERVISOR, outages.update_expected, o.name, str(later), "Cable joint failed again.")
		self.assertIn("still off", self.messages("Outage", o.name)[-1].body)
		# supply is back: everyone is told, the linked complaint is resolved and its resident asked; the other complaint is untouched
		out = self.step(COMPLAINT_SUPERVISOR, outages.restore, o.name, "Transformer replaced.")
		self.assertEqual((out["status"], out["complaints_resolved"]), ("Restored", 1))
		again.reload()
		self.assertEqual((again.status, again.resolution_note, again.events[-1].by), ("Resolved", f"Supply restored (outage {o.name}).", "Administrator"))
		self.assertIn("is back in your area", self.messages("Outage", o.name)[-1].body)
		self.assertEqual(self.status(other), "Registered")
		self.assertEqual(len(self.messages("Outage", o.name)), 3)
		self.assertIsNone(outages.known(self.prop))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, outages.restore, o.name)
		self.assertTrue(self.register(self.type("Electricity", "No supply in the street or block")).outage is None)  # a new fault after it

	def test_a_complaint_behind_a_known_outage_waits_for_it_without_a_team(self):
		# v1.9.1 (staging test): it was linked, yet still got a team, a field job and a time of its own
		crew = self.team("Electricity", "Outage crew", [FIELD_STAFF])
		self.assertEqual(self.register(self.voltage).team, crew)
		o = self.outage()
		(notice,) = self.messages("Outage", o.name)
		self.assertTrue(notice.body.startswith("House N 2308, block N: Electricity is off in your area"), notice.body)  # which house it is about
		frappe.db.delete("Notification Log", {"document_type": "Complaint"})
		c = self.register()
		self.assertEqual((c.outage, c.status, c.team, c.assigned_to, [e.action for e in c.events]),
		                 (o.name, "Registered", None, None, ["Registered", "Linked to outage"]))
		self.assertIsNone(frappe.db.get_value("Complaint", c.name, "field_job"))
		self.assertEqual(self.told(COMPLAINT_OFFICER, c) + self.told(FIELD_STAFF, c), [])  # nobody is sent: the outage has it
		self.assertIn("already known", resident_v1._complaint_out(c.name)["outage_text"])
		# recorded by mistake and cancelled: an ordinary complaint again, with its team and a visit
		self.step(COMPLAINT_SUPERVISOR, outages.cancel, o.name, "Recorded by mistake.")
		c.reload()
		self.assertEqual((c.outage, c.status, c.team, bool(c.field_job)), (None, "Assigned", crew, True))
		self.assertIn("for your team", self.told(FIELD_STAFF, c)[-1])
		self.assertIsNone(resident_v1._complaint_out(c.name)["outage_text"])

	def test_where_an_outage_reaches(self):
		o = self.outage(scope="Whole Society", block="ignored", department=None, utility=None)
		self.assertEqual((o.houses_count, o.block, o.outage_title), (1, None, "the whole society, transformer fault"))
		self.assertRaises(frappe.ValidationError, self.outage, block="ZZ")  # nobody behind it
		self.assertRaises(frappe.ValidationError, self.outage, block=None)
		self.assertRaises(frappe.ValidationError, self.outage, scope="Feeder")
		# a transformer's outage names it by its code (Transformer has no name field; found making the deck's sample data, 2026-12-04)
		feeder = frappe.get_doc({"doctype": "Feeder", "society": SOC, "feeder_code": "F-CLK", "feeder_name": "Clock feeder"}).insert().name
		tx = frappe.get_doc({"doctype": "Transformer", "society": SOC, "transformer_code": "TX-CLK", "feeder": feeder, "kva_rating": 200}).insert().name
		frappe.db.set_value("Connection", self.conn, {"feeder": feeder, "transformer": tx})
		o = self.outage(scope="Transformer", transformer=tx, block=None)
		self.assertEqual((o.houses_count, o.outage_title), (1, "transformer TX-CLK, transformer fault"))
		self.assertEqual(self.step(COMPLAINT_OFFICER, outages.preview, SOC, "Block", block="n")["houses"], 1)
		self.assertEqual(outages.affected(frappe._dict(society=SOC, scope="Block", block="N", utility="Water")), [])  # another utility's accounts

	def test_a_planned_shutdown_is_announced_then_starts_by_itself_and_can_be_cancelled(self):
		at = add_to_date(now_datetime(), days=1)
		o = self.outage(starts_on=str(at), expected_restoration=str(add_to_date(at, hours=4)), cause="cable work")
		self.assertEqual((o.status, o.planned), ("Planned", 1))
		self.assertIn("will be off on", self.messages("Outage", o.name)[0].body)
		self.assertIsNone(outages.known(self.prop))  # nothing is off yet
		c = self.register()
		self.assertIsNone(c.outage)
		self.assertEqual(outages.tick(society=SOC, now=add_to_date(at, minutes=-5)), 0)
		self.assertEqual(outages.tick(society=SOC, now=add_to_date(at, minutes=1)), 1)
		o.reload()
		self.assertEqual((o.status, o.complaints_linked, frappe.db.get_value("Complaint", c.name, "outage")), ("Active", 1, o.name))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, outages.cancel, o.name, "")
		self.step(COMPLAINT_SUPERVISOR, outages.cancel, o.name, "Recorded for the wrong block.")
		self.assertEqual((frappe.db.get_value("Outage", o.name, "status"), frappe.db.get_value("Complaint", c.name, ["outage", "status"])),
		                 ("Cancelled", (None, "Registered")))  # an ordinary complaint again
		second = self.outage(starts_on=str(at), cause="cable work")
		self.step(COMPLAINT_SUPERVISOR, outages.cancel, second.name, "Postponed.")
		self.assertIn("is cancelled", self.messages("Outage", second.name)[-1].body)

	def test_an_outage_changes_only_through_its_steps_and_is_never_deleted(self):
		o = self.outage()
		frappe.set_user(COMPLAINT_SUPERVISOR)
		doc = frappe.get_doc("Outage", o.name)
		doc.status, doc.block, doc.cause = "Restored", "Q", "cable fault"
		doc.save()
		doc.reload()
		self.assertEqual((doc.status, doc.block, doc.cause), ("Active", "N", "cable fault"))
		doc.houses = []
		self.assertRaises(frappe.ValidationError, doc.save)
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Outage", o.name)

	def test_without_the_module_outages_refuse(self):
		from utility_billing.utility_billing import licensing

		o = self.outage()
		licensing.store_ai_modules([], source="test")
		self.assertRaises(frappe.PermissionError, self.outage)
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_SUPERVISOR, outages.restore, o.name)
		self.assertEqual((outages.tick(), complaints.check_time_limits()), (0, {"escalated": 0, "reviews": 0}))
