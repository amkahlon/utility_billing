# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 89: field jobs from complaints and service requests, the office's assign and cancel, and the phone's job methods
(JOB-01 to 10, SRV-05). On the billing test case: house N 2308 in block N."""

import base64
import hashlib
import io
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import flt
from frappe.utils.password import update_password
from PIL import Image

from utility_billing.api import field_v1
from utility_billing.utility_billing import complaints, fieldjobs, licensing, push, readings, servicereq, staff_push
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_complaints import ComplaintCase
from utility_billing.utility_billing.testing import (
	BILLING_MANAGER,
	BILLING_OFFICER,
	COMPLAINT_OFFICER,
	COMPLAINT_SUPERVISOR,
	FIELD_STAFF,
	FIELD_STAFF_2,
	RECOVERY_OFFICER,
	licence_modules,
)

PWD = "Fld-Staff-7q!Lm2x"


def _jpeg(colour):
	buf = io.BytesIO()
	Image.new("RGB", (16, 16), colour).save(buf, "JPEG")
	return buf.getvalue()


JPEG = _jpeg("white")


class UnitTestFieldJobRules(UnitTestCase):
	def test_the_records_and_the_rules_agree(self):
		meta = frappe.get_meta("Field Job")
		self.assertEqual(tuple(meta.get_field("status").options.split("\n")), fieldjobs.STATUSES)
		self.assertEqual(set(fieldjobs.STEPS), {"accept", "on_the_way", "arrived", "done", "cant_complete"})
		self.assertEqual([fieldjobs.ORDER[s] for s in fieldjobs.ACTIVE], [0, 1, 2, 3])
		self.assertIn("House locked", fieldjobs.RETURN_REASONS)
		self.assertEqual(fieldjobs.Gone.http_status_code, 409)
		self.assertEqual((field_v1.ROLE, field_v1.FIELD_ROLE, field_v1.VERSION), ("Meter Reader", "Field Staff", "1.9.1"))
		self.assertTrue(set(complaints.COMMON_FIXES) <= set(complaints.STARTING_LIST))


class JobCase(ComplaintCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Complaint Department", self.electricity, "supervisor", COMPLAINT_SUPERVISOR)
		self.crew = self.team("Electricity", "Line crew", [FIELD_STAFF, FIELD_STAFF_2])
		for u in (FIELD_STAFF, FIELD_STAFF_2):
			update_password(u, PWD)
		frappe.db.delete("Reader Phone", {"user": ["in", [FIELD_STAFF, FIELD_STAFF_2]]})
		self.token = self.sign_in(FIELD_STAFF, "PHONE-F1")
		self.token2 = self.sign_in(FIELD_STAFF_2, "PHONE-F2")
		self.n = 0

	def sign_in(self, user, device):
		frappe.set_user("Guest")
		try:
			return field_v1.login(usr=user, pwd=PWD, device_id=device, device_name="Test phone", app_version="0.5.0")
		finally:
			frappe.set_user("Administrator")

	def call(self, fn, token, **kw):
		frappe.set_user("Guest")
		try:
			return fn(field_token=token["token"], **kw)
		finally:
			frappe.set_user("Administrator")

	def jobs(self, token=None, held=None):
		return self.call(field_v1.jobs, token or self.token, held=held)

	def step(self, job, action, token=None, event_id=None, **kw):
		self.n += 1
		return self.call(field_v1.job_step, token or self.token, job=job, action=action, event_id=event_id or f"EVT-{self.n:04d}-{action}", **kw)

	def photo(self, job, kind="After", token=None, content=JPEG):
		return self.call(field_v1.job_photo, token or self.token, job=job, kind=kind, content_b64=base64.b64encode(content).decode(),
		                 sha256=hashlib.sha256(content).hexdigest())

	def job_of(self, c):
		return frappe.db.get_value("Complaint", c.name, "field_job")

	def step_office(self, fn, *args, **kw):
		frappe.set_user(COMPLAINT_OFFICER)
		try:
			return fn(*args, **kw)
		finally:
			frappe.set_user("Administrator")


	def meter_change_job(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-METER", "connection": self.conn, "meter_reason": "Burnt"}).insert()
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		return sr, frappe.db.get_value("Field Job", {"source_name": sr.name, "status": "Open"}, "name")


class IntegrationTestSignIn(JobCase):
	def test_field_staff_sign_in_for_jobs_and_readers_for_readings(self):
		self.assertEqual(self.token["tabs"], {"readings": False, "jobs": True, "gate": False, "manage": False, "review": False})
		self.assertEqual(self.token["policy"]["jobs_refresh_minutes"], 5)
		# field staff don't read meters: the readings methods refuse them
		self.assertRaises(frappe.PermissionError, self.call, field_v1.sync_down, self.token)
		# a meter reader with the Meter Reading App but not field staff has readings only
		licence_modules(licensing.METER_APP)
		frappe.get_doc("User", FIELD_STAFF_2).add_roles("Meter Reader")
		self.assertEqual(self.sign_in(FIELD_STAFF_2, "PHONE-F3")["tabs"], {"readings": True, "jobs": True, "gate": False, "manage": False, "review": False})
		self.assertEqual(self.jobs(self.token2)["tabs"], {"readings": True, "jobs": True, "gate": False, "manage": False, "review": False})
		# without the Complaints and Field Jobs module a field staff member is refused as a whole phone, with the licence's reason
		licensing.store_ai_modules([{"module": licensing.METER_APP, "plan": "Subscribed", "from_date": "2026-01-01"}], source="test")
		with self.assertRaises(field_v1.PhoneRefused) as raised:
			self.sign_in(FIELD_STAFF, "PHONE-F4")
		self.assertIn("Complaints and Field Jobs", str(raised.exception))
		self.assertRaises(field_v1.PhoneRefused, self.jobs)
		self.assertEqual(self.sign_in(FIELD_STAFF_2, "PHONE-F5")["tabs"], {"readings": True, "jobs": False, "gate": False, "manage": False, "review": False})  # still reads meters
		# someone who is neither
		with self.assertRaises(field_v1.PhoneRefused) as raised:
			frappe.set_user("Guest")
			update_password(COMPLAINT_OFFICER, PWD)
			field_v1.login(usr=COMPLAINT_OFFICER, pwd=PWD, device_id="PHONE-X")
		frappe.set_user("Administrator")
		self.assertIn("isn't a meter reader or field staff", str(raised.exception))


class IntegrationTestComplaintJobs(JobCase):
	def test_a_complaint_given_to_a_team_appears_on_its_members_phones_and_is_worked_to_resolved(self):
		c = self.register()
		job = self.job_of(c)
		self.assertTrue(job and job.startswith(f"JOB-{SOC}-"), job)
		j = frappe.get_doc("Field Job", job)
		self.assertEqual((j.status, j.team, j.assigned_to, j.priority, j.house_no, j.block, j.connection, j.resident_mobile),
		                 ("Open", self.crew, None, "High", "N 2308", "N", self.conn, "03001234567"))
		for token in (self.token, self.token2):  # on both members' lists until one takes it
			(listed,) = self.jobs(token)["jobs"]
			self.assertEqual((listed["id"], listed["title"], listed["needs_meter"], listed["source_status"]), (job, "No supply at the house, N 2308", False, "Assigned"))
			self.assertIn("Fuse replaced", listed["fixes"])
		# accepted by the first: theirs alone, and the complaint is in progress with them
		out = self.step(job, "accept", latitude=31.45, longitude=74.27)
		self.assertEqual(out["status"], "Accepted")
		self.assertEqual(frappe.db.get_value("Complaint", c.name, ["status", "assigned_to"]), ("In Progress", FIELD_STAFF))
		theirs = self.jobs(self.token2, held=[job])
		self.assertEqual((theirs["jobs"], theirs["gone"]), ([], [{"id": job, "reason": "Given to someone else"}]))
		self.step(job, "on_the_way")
		self.step(job, "arrived")
		# done needs the after photo, a fix or a note
		self.assertRaises(frappe.ValidationError, self.step, job, "done", fix="Fuse replaced")
		self.photo(job, "Before", content=_jpeg("black"))
		self.assertEqual(self.photo(job)["duplicate"], False)
		self.assertEqual(self.photo(job)["duplicate"], True)  # the same photo twice is kept once
		# v1.1 (found on staging, 2026-12-04): each photo is one file, not a copy made when the job is saved
		self.assertEqual(frappe.db.count("File", {"attached_to_doctype": "Field Job", "attached_to_name": job}), 2)
		self.assertRaises(frappe.ValidationError, self.step, job, "done")
		out = self.step(job, "done", fix="Fuse replaced", note="Cut-out at the pole.")
		self.assertEqual(out["status"], "Done")
		c.reload()
		self.assertEqual((c.status, c.resolution_note, c.resolved_by, bool(c.resolution_photo)),
		                 ("Resolved", "Fuse replaced. Cut-out at the pole.", FIELD_STAFF, True))
		j.reload()
		self.assertEqual([e.action for e in j.events], ["Created", "Accepted", "On the way", "Arrived", "Before photo", "After photo", "Done"])
		self.assertTrue(all(j.get(f) for f in ("accepted_on", "on_the_way_on", "arrived_on", "done_on", "before_photo", "after_photo")))
		self.assertEqual(j.events[1].latitude, 31.45)
		self.assertEqual(self.jobs(held=[job])["gone"], [{"id": job, "reason": "Done"}])
		# "Not fixed": a new job for the team
		self.step_office(complaints.reopen, c.name, "Off again.")
		new = self.job_of(c)
		self.assertNotEqual(new, job)
		self.assertEqual(frappe.db.get_value("Field Job", new, "status"), "Open")

	def test_a_step_sent_twice_counts_once_and_steps_may_arrive_together(self):
		job = self.job_of(self.register())
		first = self.step(job, "arrived", event_id="EVT-SAME-0001")  # accept and on the way implied
		again = self.step(job, "arrived", event_id="EVT-SAME-0001")
		self.assertEqual((first["status"], again["status"], again["duplicate"]), ("Arrived", "Arrived", True))
		late = self.step(job, "accept")  # an earlier step arriving after: already past it
		self.assertEqual((late["status"], late["duplicate"]), ("Arrived", True))
		j = frappe.get_doc("Field Job", job)
		self.assertEqual([e.action for e in j.events], ["Created", "Arrived"])
		self.assertTrue(j.accepted_on and j.on_the_way_on)
		self.assertRaises(frappe.ValidationError, self.step, job, "fly")
		self.assertRaises(frappe.ValidationError, self.step, job, "accept", event_id="short")
		other = self.job_of(self.register(self.voltage))
		self.assertRaises(frappe.ValidationError, self.step, other, "accept", event_id="EVT-SAME-0001")  # an event id is one job's

	def test_the_offices_change_stands_over_a_phone_offline(self):
		c = self.register()
		job = self.job_of(c)
		self.step(job, "accept")
		# the desk gives it to the other member while the first phone is offline
		self.step_office(complaints.assign, c.name, user=FIELD_STAFF_2)
		self.assertEqual(self.job_of(c), job)  # the same job, moved
		j = frappe.get_doc("Field Job", job)
		self.assertEqual((j.assigned_to, j.status, j.events[-1].action), (FIELD_STAFF_2, "Open", "Reassigned"))
		# the first phone comes back and sends what it did: kept for review, not applied
		with self.assertRaises(fieldjobs.Gone) as gone:
			self.step(job, "arrived", event_id="EVT-OFFLINE-001", note="I was there")
		self.assertIn("no longer on your list", str(gone.exception))
		self.assertRaises(fieldjobs.Gone, self.step, job, "arrived", event_id="EVT-OFFLINE-001")  # the same answer again
		j.reload()
		self.assertEqual((j.status, j.events[-1].action, j.events[-1].applied, j.events[-1].note), ("Open", "Not applied: arrived", 0, "I was there"))
		self.assertEqual(self.jobs(held=[job])["gone"], [{"id": job, "reason": "Given to someone else"}])
		self.assertEqual([x["id"] for x in self.jobs(self.token2)["jobs"]], [job])
		self.assertRaises(fieldjobs.Gone, self.photo, job)
		self.assertTrue(any("was given to someone else" in s for s in frappe.get_all(
			"Notification Log", filters={"for_user": FIELD_STAFF, "document_name": c.name}, pluck="subject")))

	def test_gone_comes_with_its_reason_for_a_production_server(self):
		"""A production server (developer_mode off) answers an error raised the plain way with its type only; the phone then
		could not say why the job left. Through frappe.throw the reason is in the message log, sent as `_server_messages`."""
		def said(fn, *args, **kw):
			frappe.local.message_log = []
			with self.assertRaises(fieldjobs.Gone):
				fn(*args, **kw)
			return " ".join(frappe.utils.cstr(m.get("message") if isinstance(m, dict) else frappe.parse_json(m).get("message"))
			                for m in frappe.local.message_log)

		c = self.register()
		job = self.job_of(c)
		self.step(job, "accept")
		self.step_office(complaints.assign, c.name, user=FIELD_STAFF_2)
		self.assertIn("no longer on your list", said(self.step, job, "arrived", event_id="EVT-WORDS-001"))
		self.assertIn("no longer on your list", said(self.step, job, "arrived", event_id="EVT-WORDS-001"))  # the same event again
		self.assertIn("no longer on your list", said(self.photo, job))
		frappe.local.message_log = []

	def test_cant_complete_returns_the_complaint_to_its_teams_queue(self):
		c = self.register()
		job = self.job_of(c)
		self.step(job, "arrived")
		self.assertRaises(frappe.ValidationError, self.step, job, "cant_complete", reason="Bored")
		out = self.step(job, "cant_complete", reason="House locked", note="Nobody answered twice.")
		self.assertEqual(out["status"], "Returned")
		c.reload()
		self.assertEqual((c.status, c.assigned_to, c.team, c.field_job, c.events[-1].action), ("Assigned", None, self.crew, None, "Returned from the field"))
		self.assertIn("House locked. Nobody answered twice.", c.events[-1].note)
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": COMPLAINT_SUPERVISOR, "document_name": c.name, "subject": ["like", "%returned%"]}))
		self.step_office(complaints.assign, c.name, user=FIELD_STAFF_2)  # the desk sends it out again: a new job
		self.assertNotEqual(self.job_of(c), job)

	def test_the_office_cancels_and_closing_the_complaint_ends_its_job(self):
		c = self.register()
		job = self.job_of(c)
		frappe.set_user(FIELD_STAFF)
		self.assertRaises(frappe.PermissionError, fieldjobs.cancel, job, "x")  # the office's step
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, self.step_office, fieldjobs.cancel, job, "")
		self.step_office(fieldjobs.cancel, job, "Sent to the wrong crew.")
		self.assertEqual(frappe.db.get_value("Field Job", job, ["status", "ended_reason"]), ("Cancelled", "Sent to the wrong crew."))
		self.assertEqual(self.jobs(held=[job])["gone"], [{"id": job, "reason": "Cancelled: Sent to the wrong crew."}])
		self.assertIsNone(self.job_of(c))
		self.step_office(complaints.assign, c.name, team=self.crew)
		again = self.job_of(c)
		self.step_office(complaints.reject, c.name, "The house's own wiring.")
		self.assertEqual(frappe.db.get_value("Field Job", again, ["status", "ended_reason"]), ("Cancelled", "Complaint rejected"))
		# a job assigned through the job screen goes through its complaint
		# v1.1: a job whose complaint the office resolved reads as closed by the office, not cancelled (field app test on staging)
		fourth_c = self.register(self.type("Electricity", "Meter burnt, stopped or display off"))  # another problem at the same house
		fourth = self.job_of(fourth_c)
		self.step(fourth, "accept")
		self.step_office(complaints.resolve, fourth_c.name, "Fixed from the substation.")
		self.assertEqual(self.jobs(held=[fourth])["gone"], [{"id": fourth, "reason": "Closed by the office: Resolved at the office"}])
		third = self.job_of(self.register(self.voltage))
		self.step_office(fieldjobs.assign, third, user=FIELD_STAFF_2)
		self.assertEqual(frappe.db.get_value("Field Job", third, "assigned_to"), FIELD_STAFF_2)
		self.assertEqual(frappe.db.get_value("Complaint", {"field_job": third}, "assigned_to"), FIELD_STAFF_2)

	def test_a_meter_job_asks_for_the_reading_and_notes_a_different_meter(self):
		meter_type = self.type("Electricity", "Meter burnt, stopped or display off")
		self.assertEqual(frappe.db.get_value("Complaint Type", meter_type, "asks_meter_reading"), 1)
		job = self.job_of(self.register(meter_type))
		self.photo(job)
		self.assertRaises(frappe.ValidationError, self.step, job, "done", fix="Meter replaced")
		self.step(job, "done", fix="Meter replaced", meter_no="NOT-THE-SAME", meter_reading=4012.5)
		j = frappe.get_doc("Field Job", job)
		self.assertEqual((j.meter_reading, j.meter_no, j.meter_mismatch, bool(j.meter_no_expected)), (4012.5, "NOT-THE-SAME", 1, True))

	def test_the_form_cant_change_a_job_and_it_is_never_deleted(self):
		job = self.job_of(self.register())
		frappe.set_user(COMPLAINT_OFFICER)
		doc = frappe.get_doc("Field Job", job)
		doc.status, doc.assigned_to = "Done", FIELD_STAFF_2
		doc.save()
		doc.reload()
		self.assertEqual((doc.status, doc.assigned_to), ("Open", None))
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Field Job", job)
		self.assertRaises(frappe.ValidationError, frappe.get_doc({"doctype": "Field Job", "society": SOC, "title": "x"}).insert)

	def test_staff_see_their_teams_jobs_and_the_desk_sees_all(self):
		job = self.job_of(self.register())
		water = self.job_of(self.register(self.type("Water", "Leakage or low pressure")))  # no team: no job
		self.assertIsNone(water)
		def listed(user):
			frappe.set_user(user)
			return frappe.get_list("Field Job", filters={"society": SOC}, pluck="name")

		try:
			self.assertEqual((listed(FIELD_STAFF), listed(COMPLAINT_OFFICER)), ([job], [job]))
			self.assertEqual(listed(BILLING_OFFICER), [])  # not a desk, department or team of complaints
		finally:
			frappe.set_user("Administrator")


class IntegrationTestRequestJobs(JobCase):
	def test_a_requests_field_step_becomes_a_job_and_its_done_completes_the_step(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Field Job", {"source_name": sr.name}))  # the approval comes first, at the office
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		sr.reload()
		step = next(s for s in sr.steps if s.idx == sr.current_step)
		self.assertEqual(step.step_kind, "Field")
		job = frappe.db.get_value("Field Job", {"source_name": sr.name, "status": "Open"}, "name")
		j = frappe.get_doc("Field Job", job)
		self.assertEqual((j.job_kind, j.source_step, j.team, j.department, j.needs_meter), ("Service request", step.idx, self.crew, self.electricity, 1))
		self.assertIn("Supply disconnected", j.title)
		self.assertIn(job, [x["id"] for x in self.jobs()["jobs"]])
		# done from the phone: the step is done as the field staff member, without the step's role, with the reading and the photo
		self.photo(job)
		self.assertRaises(frappe.ValidationError, self.step, job, "done", note="Cut at the pole")  # the reading
		self.step(job, "done", note="Cut at the pole", meter_reading=3990, latitude=31.45, longitude=74.27)
		sr.reload()
		done = next(s for s in sr.steps if s.idx == step.idx)
		self.assertEqual((done.status, done.done_by, done.reading, bool(done.photo), done.latitude), ("Done", FIELD_STAFF, 3990, True, 31.45))
		self.assertEqual((sr.status, frappe.db.get_value("Connection", self.conn, "status")), ("Completed", "Disconnected"))
		self.assertEqual(frappe.db.get_value("Field Job", job, "status"), "Done")

	def test_a_returned_request_job_waits_and_is_sent_out_again_and_office_work_ends_it(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		job = frappe.db.get_value("Field Job", {"source_name": sr.name, "status": "Open"}, "name")
		self.step(job, "cant_complete", reason="Unsafe to work")
		sr.reload()
		sr.save(ignore_permissions=True)  # any later save of the request doesn't send a returned job out by itself
		self.assertFalse(frappe.db.exists("Field Job", {"source_name": sr.name, "status": "Open"}))
		again = self.step_office(fieldjobs.assign, job, user=FIELD_STAFF_2)["name"]
		self.assertNotEqual(again, job)
		self.assertEqual(frappe.db.get_value("Field Job", again, ["status", "assigned_to"]), ("Open", FIELD_STAFF_2))
		# the office does the step itself: the job ends
		frappe.set_user(RECOVERY_OFFICER)
		servicereq.advance(sr.name, sr.current_step, remarks="Done by the office", reading=3991)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Field Job", again, ["status", "ended_reason"]), ("Cancelled", "The request moved on at the office"))

	def test_a_meter_change_job_takes_the_new_meter_and_its_done_changes_the_meter(self):
		"""v1.8.4, phone-test defect: Done on a meter change job was refused with "Choose the new meter"; the phone had no way to
		give it."""
		sr, job = self.meter_change_job()
		old = fieldjobs.meter_of(self.conn)
		listed = next(x for x in self.jobs()["jobs"] if x["id"] == job)
		change = listed["meter_change"]
		self.assertEqual({k: change[k] for k in ("kind", "old_meter", "net_metering", "old_previous_export")}, {"kind": "replace", "old_meter": old,
		                 "net_metering": False, "old_previous_export": None})
		self.assertEqual(change["old_previous"], flt(readings.reading_context(self.conn, frappe.utils.nowdate()).previous_reading))
		self.photo(job)
		self.assertRaisesRegex(frappe.ValidationError, "first reading", self.step, job, "done", fix="Meter replaced", new_meter_serial="NM-88410")
		self.assertRaisesRegex(frappe.ValidationError, "final reading", self.step, job, "done", fix="Meter replaced", new_meter_serial="NM-88410",
		                       new_first_reading=0)
		self.assertRaisesRegex(frappe.ValidationError, "old meter", self.step, job, "done", fix="Meter replaced", new_meter_serial=old.lower(),
		                       new_first_reading=0, final_reading=4100)
		self.step(job, "done", fix="Meter replaced", new_meter_serial="nm-88410", new_first_reading=2, final_reading=4100.5)
		sr.reload()
		self.assertEqual((sr.status, sr.new_meter, sr.new_meter_reading, sr.old_meter_reading), ("Completed", "NM-88410", 2, 4100.5))
		conn = frappe.get_doc("Connection", self.conn)
		gone = next(r for r in conn.meters if r.meter == old)
		now = next(r for r in conn.meters if not r.removed_on)
		self.assertEqual((gone.end_reading, now.meter, now.start_reading), (4100.5, "NM-88410", 2))
		self.assertEqual(frappe.db.get_value("Meter", "NM-88410", ["society", "utility"]), tuple(frappe.db.get_value("Meter", old, ["society", "utility"])))
		j = frappe.get_doc("Field Job", job)
		self.assertEqual((j.status, j.meter_no, j.meter_reading, j.meter_mismatch), ("Done", old, 4100.5, 0))
		self.assertEqual(next(s for s in sr.steps if s.idx == j.source_step).reading, 4100.5)

	def test_an_unreadable_old_meter_and_a_meter_from_the_store(self):
		sr, job = self.meter_change_job()
		old = frappe.get_doc("Meter", fieldjobs.meter_of(self.conn))
		frappe.get_doc({"doctype": "Meter", "serial_no": "ST-55101", "society": SOC, "utility": old.utility, "meter_type": old.meter_type,
		                "status": "In Store"}).insert(ignore_permissions=True)
		self.photo(job)
		self.step(job, "done", note="Display dead", new_meter_serial="ST-55101", new_first_reading=0, old_unreadable=1)
		sr.reload()
		self.assertEqual((sr.status, sr.new_meter, sr.old_meter_unreadable, sr.old_meter_reading), ("Completed", "ST-55101", 1, 0))
		self.assertEqual(frappe.db.count("Meter", {"serial_no": "ST-55101"}), 1)

	def test_a_net_meters_change_asks_for_the_export_readings(self):
		"""v1.8.5, found in the end-to-end test of Smart Field 1.4.3: a Meter change request on a net meter said net_metering false,
		so the phone asked for no export readings."""
		old = fieldjobs.meter_of(self.conn)
		frappe.db.set_value("Meter", old, "meter_type", "Net Metering")
		sr, job = self.meter_change_job()
		change = next(x for x in self.jobs()["jobs"] if x["id"] == job)["meter_change"]
		self.assertEqual((change["kind"], change["net_metering"]), ("replace", True))
		self.assertIsInstance(change["old_previous_export"], float)
		self.photo(job)
		self.assertRaisesRegex(frappe.ValidationError, "export", self.step, job, "done", fix="Meter replaced", new_meter_serial="NX-20001",
		                       new_first_reading=0, final_reading=4200)
		self.step(job, "done", fix="Meter replaced", new_meter_serial="NX-20001", new_first_reading=0, new_first_export=0, final_reading=4200,
		          final_export=310)
		sr.reload()
		self.assertEqual((sr.status, sr.new_meter, sr.old_meter_export_reading), ("Completed", "NX-20001", 310))
		self.assertEqual(frappe.db.get_value("Meter", "NX-20001", "meter_type"), "Net Metering")

	def test_other_request_jobs_ask_for_no_new_meter(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		job = frappe.db.get_value("Field Job", {"source_name": sr.name, "status": "Open"}, "name")
		self.assertIsNone(next(x for x in self.jobs()["jobs"] if x["id"] == job)["meter_change"])

	def test_without_the_module_requests_get_no_jobs(self):
		licensing.store_ai_modules([], source="test")
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Field Job", {"source_name": sr.name}))


class IntegrationTestStaffPush(JobCase):
	"""v1.4.5 (JOB-09; user, 2026-12-05: "build field app push on Opus 5.5 after this"): staff alerts reach Smart Field by push."""

	def phone(self, token):
		return frappe.db.get_value("Reader Phone", {"token_hash": field_v1._hash(token["token"])}, ["name", "push_token", "platform"], as_dict=True)

	def test_the_phone_registers_its_push_address_and_signing_out_clears_it(self):
		out = self.call(field_v1.register_push, self.token, push_token="fcm-staff-1", platform="android")
		self.assertIn("push", out)
		self.assertIn("push", self.jobs()["policy"])  # the app learns whether the server can push
		p = self.phone(self.token)
		self.assertEqual((p.push_token, p.platform), ("fcm-staff-1", "android"))
		# the same phone signed in as someone else takes its address along: one copy, never the earlier person's alerts
		self.call(field_v1.register_push, self.token2, push_token="fcm-staff-1", platform="android")
		self.assertIsNone(frappe.db.get_value("Reader Phone", p.name, "push_token"))
		self.assertEqual(self.phone(self.token2).push_token, "fcm-staff-1")
		self.call(field_v1.register_push, self.token, push_token="fcm-staff-1b", platform="android")
		self.call(field_v1.logout, self.token)
		self.assertIsNone(frappe.db.get_value("Reader Phone", p.name, "push_token"))

	def test_an_alert_is_pushed_to_the_staff_phones_that_have_an_address(self):
		self.call(field_v1.register_push, self.token2, push_token="fcm-staff-2", platform="android")
		c = self.register()
		job = self.job_of(c)
		# the office gives the complaint to FIELD_STAFF_2: the alert goes to the push queue too
		with patch.object(staff_push, "queue") as queued:
			self.step_office(complaints.assign, c.name, user=FIELD_STAFF_2)
		told = [call.args for call in queued.call_args_list]
		self.assertTrue(any(FIELD_STAFF_2 in users and doc.name == c.name and "is yours" in subject for users, doc, subject in told), told)
		# sending it: only phones with an address; the push names the job to open
		sent = []
		with patch.object(push, "send", side_effect=lambda token, title, body, data=None: sent.append((token, title, body, data)) or (push.SENT, "m")):
			out = staff_push.send([FIELD_STAFF, FIELD_STAFF_2], "Complaint", c.name, f"Complaint {c.name} is yours")
		self.assertEqual(len(out), 1)
		self.assertEqual(sent, [("fcm-staff-2", "Complaint update", f"Complaint {c.name} is yours",
		                         {"kind": "complaint", "doctype": "Complaint", "name": c.name, "job": job})])
		# a job alert opens the job itself
		sent.clear()
		with patch.object(push, "send", side_effect=lambda token, title, body, data=None: sent.append(data) or (push.SENT, "m")):
			staff_push.send([FIELD_STAFF_2], "Field Job", job, "New job")
		self.assertEqual(sent, [{"kind": "job", "doctype": "Field Job", "name": job, "job": job}])

	def test_a_revoked_or_removed_app_gets_no_more_pushes(self):
		self.call(field_v1.register_push, self.token2, push_token="fcm-staff-2", platform="android")
		p = self.phone(self.token2)
		with patch.object(push, "send", return_value=(push.GONE, "gone")):
			staff_push.send([FIELD_STAFF_2], "Field Job", "JOB-X", "New job")
		self.assertIsNone(frappe.db.get_value("Reader Phone", p.name, "push_token"))  # the app was removed
		frappe.db.set_value("Reader Phone", p.name, {"push_token": "fcm-staff-2", "status": "Revoked"})
		self.assertEqual(staff_push.phones_of([FIELD_STAFF_2]), [])
		with patch.object(push, "send") as never:
			self.assertEqual(staff_push.send([FIELD_STAFF_2], "Field Job", "JOB-X", "New job"), {})
		never.assert_not_called()


class IntegrationTestHistoryAndPassword(JobCase):
	"""v1.9.0 (phone test, 2026-12-19): a done job left the phone for good, and the app had no way to change the password."""

	def history(self, token=None, **kw):
		return self.call(field_v1.done_jobs, token or self.token, **kw)

	def done_complaint_job(self, **kw):
		job = self.job_of(self.register())
		self.step(job, "accept")
		self.photo(job, "Before", content=_jpeg("black"))
		self.photo(job)
		self.step(job, "done", fix="Fuse replaced", note="Cut-out at the pole.", **kw)
		return job

	def test_the_persons_ended_jobs_of_two_months_newest_first(self):
		self.assertEqual((self.history()["jobs"], self.history()["more"]), ([], False))
		first = self.done_complaint_job()
		frappe.db.set_value("Field Job", first, "done_on", frappe.utils.add_days(frappe.utils.now_datetime(), -3))
		second = self.job_of(self.register(self.voltage))
		self.step(second, "accept")
		self.step(second, "cant_complete", reason="House locked", note="Nobody answered.")
		out = self.history()
		self.assertEqual(([j["id"] for j in out["jobs"]], out["more"], out["next_before"], out["history_days"], out["api_version"]),
						 ([second, first], False, None, 62, field_v1.VERSION))
		done = out["jobs"][1]
		self.assertEqual({k: done[k] for k in ("kind", "final_status", "ended_reason", "fix", "result_note", "house_no", "block", "source_status",
												"has_before_photo", "has_after_photo", "meter_change", "parts_used", "minutes", "resident_mobile")},
						 {"kind": "Complaint", "final_status": "Done", "ended_reason": None, "fix": "Fuse replaced", "result_note": "Cut-out at the pole.",
						  "house_no": "N 2308", "block": "N", "source_status": "Resolved", "has_before_photo": True, "has_after_photo": True,
						  "meter_change": None, "parts_used": [], "minutes": None, "resident_mobile": "03001234567"})
		self.assertTrue(done["done_on"] and done["ended_on"] == done["done_on"] and done["title"])
		back = out["jobs"][0]
		self.assertEqual((back["final_status"], back["done_on"], back["fix"]), ("Returned", None, None))
		self.assertIn("House locked", back["ended_reason"])
		# nobody else's history has them, and the list of open jobs is as before
		self.assertEqual(self.history(self.token2)["jobs"], [])
		self.assertNotIn(first, [j["id"] for j in self.jobs()["jobs"]])
		# a page at a time
		page = self.history(limit=1)
		self.assertEqual(([j["id"] for j in page["jobs"]], page["more"]), ([second], True))
		rest = self.history(limit=1, before=page["next_before"])
		self.assertEqual(([j["id"] for j in rest["jobs"]], rest["more"], rest["next_before"]), ([first], False, None))
		self.assertRaises(frappe.ValidationError, self.history, before="not a date")
		# after a week the resident's name and mobile are gone; after two months the job is
		frappe.db.set_value("Field Job", first, "done_on", frappe.utils.add_days(frappe.utils.now_datetime(), -8))
		old = next(j for j in self.history()["jobs"] if j["id"] == first)
		self.assertEqual((old["resident_name"], old["resident_mobile"], old["fix"]), (None, None, "Fuse replaced"))
		frappe.db.set_value("Field Job", first, "done_on", frappe.utils.add_days(frappe.utils.now_datetime(), -63))
		self.assertEqual([j["id"] for j in self.history()["jobs"]], [second])
		self.assertRaises(fieldjobs.Gone, self.call, field_v1.done_job_photo, self.token, job=first)

	def test_a_done_jobs_photos_come_to_its_owner_only(self):
		job = self.done_complaint_job()
		after = self.call(field_v1.done_job_photo, self.token, job=job)
		self.assertEqual((after["kind"], base64.b64decode(after["content_b64"])), ("After", JPEG))
		before = self.call(field_v1.done_job_photo, self.token, job=job, kind="Before")
		self.assertEqual(base64.b64decode(before["content_b64"]), _jpeg("black"))
		self.assertRaises(fieldjobs.Gone, self.call, field_v1.done_job_photo, self.token2, job=job)
		self.assertRaises(fieldjobs.Gone, self.call, field_v1.done_job_photo, self.token, job="JOB-NONE")
		# an open job isn't history yet
		open_job = self.job_of(self.register(self.voltage))
		self.step(open_job, "accept")
		self.assertRaises(fieldjobs.Gone, self.call, field_v1.done_job_photo, self.token, job=open_job)
		# a job the office cancelled while it was the person's is in the history, with the reason
		self.step_office(fieldjobs.cancel, open_job, "Entered twice")
		cancelled = self.history()["jobs"][0]
		self.assertEqual((cancelled["id"], cancelled["final_status"], cancelled["ended_reason"], cancelled["has_after_photo"]),
						 (open_job, "Cancelled", "Entered twice", False))
		self.assertEqual(self.call(field_v1.done_job_photo, self.token, job=open_job)["content_b64"], None)

	def test_a_meter_changes_history_has_the_new_meter_and_the_readings(self):
		_sr, job = self.meter_change_job()
		old = fieldjobs.meter_of(self.conn)
		self.photo(job)
		self.step(job, "done", fix="Meter replaced", new_meter_serial="nm-88411", new_first_reading=2, final_reading=4100.5)
		(listed,) = self.history()["jobs"]
		self.assertEqual((listed["id"], listed["kind"], listed["source_status"], listed["meter_no"], listed["meter_reading"]),
						 (job, "Service request", "Completed", old, 4100.5))
		self.assertEqual(listed["meter_change"], {"kind": "replace", "net_metering": False, "new_meter": "NM-88411", "new_first_reading": 2.0,
						 "new_first_export": None, "old_meter": old, "old_meter_unreadable": False, "old_final_reading": 4100.5,
						 "old_final_export": None})

	def test_an_unreadable_old_meter_in_the_history(self):
		_sr, job = self.meter_change_job()
		self.photo(job)
		self.step(job, "done", note="Display dead", new_meter_serial="NM-88412", new_first_reading=0, old_unreadable=1)
		change = self.history()["jobs"][0]["meter_change"]
		self.assertEqual((change["old_meter_unreadable"], change["old_final_reading"], change["new_meter"], change["new_first_reading"]),
						 (True, None, "NM-88412", 0.0))

	def change(self, old, new, token=None):
		return self.call(field_v1.change_password, token or self.token, old_password=old, new_password=new)

	def test_the_person_changes_their_password_and_stays_signed_in_on_this_phone_only(self):
		new = "Plumber-9x!Rk4mw"
		other = self.sign_in(FIELD_STAFF, "PHONE-F1B")  # the same person's second phone
		self.assertRaises(frappe.ValidationError, self.change, "", new)
		with self.assertRaises(frappe.PermissionError) as raised:
			self.change("not-the-password", new)
		self.assertNotIsInstance(raised.exception, field_v1.PhoneRefused)  # a refusal of this change, not of the whole phone
		self.assertIn("current password is wrong", str(raised.exception))
		self.assertRaisesRegex(frappe.ValidationError, "different", self.change, PWD, PWD)
		self.assertRaisesRegex(frappe.ValidationError, "at least 8", self.change, PWD, "Ab1!xyz")
		self.assertEqual(self.jobs()["jobs"], [])  # nothing changed so far: the phone is still signed in
		out = self.change(PWD, new)
		self.assertEqual((out["ok"], out["signed_out_elsewhere"], out["api_version"], len(out["token"])), (True, 1, field_v1.VERSION, 48))
		# the old token is dead, the new one works, the second phone is signed out
		self.assertRaises(frappe.AuthenticationError, self.jobs)
		self.assertEqual(self.jobs(out)["jobs"], [])
		self.assertRaises(frappe.AuthenticationError, self.jobs, other)
		self.assertEqual(frappe.db.get_value("Reader Phone", {"user": FIELD_STAFF, "device_id": "PHONE-F1B"}, ["status", "token_hash"]), ("Signed Out", None))
		# sign-in takes the new password, not the old one; the other person's phone and password are untouched
		frappe.set_user("Guest")
		self.assertRaises(frappe.AuthenticationError, field_v1.login, usr=FIELD_STAFF, pwd=PWD, device_id="PHONE-F1")
		self.assertTrue(field_v1.login(usr=FIELD_STAFF, pwd=new, device_id="PHONE-F1")["token"])
		frappe.set_user("Administrator")
		self.assertEqual(self.jobs(self.token2)["jobs"], [])
		self.assertEqual(str(frappe.db.get_value("User", FIELD_STAFF, "last_password_reset_date")), frappe.utils.today())
		comment = frappe.get_all("Comment", filters={"reference_doctype": "User", "reference_name": FIELD_STAFF, "content": ["like", "%phone app%"]},
								 pluck="content")
		self.assertTrue(comment and new not in comment[0] and PWD not in comment[0])

	def test_wrong_tries_are_limited_and_the_sites_policy_is_applied(self):
		frappe.cache.delete_value(field_v1._password_tries_key(FIELD_STAFF))
		for _n in range(field_v1.PASSWORD_TRIES):
			self.assertRaises(frappe.PermissionError, self.change, "wrong-one", "Plumber-9x!Rk4mw")
		with self.assertRaises(field_v1.RateLimited):
			self.change(PWD, "Plumber-9x!Rk4mw")  # even the right password waits now
		self.assertEqual(self.jobs()["jobs"], [])  # the phone itself isn't cut off
		frappe.cache.delete_value(field_v1._password_tries_key(FIELD_STAFF))
		# the site's password policy, in plain words
		frappe.db.set_single_value("System Settings", {"enable_password_policy": 1, "minimum_password_score": 3})
		frappe.clear_cache(doctype="System Settings")
		self.addCleanup(frappe.clear_cache, doctype="System Settings")
		with self.assertRaises(frappe.ValidationError) as raised:
			self.change(PWD, "password1")
		self.assertIn("too easy to guess", str(raised.exception))
		self.assertNotIn("<", str(raised.exception))
		self.assertTrue(self.change(PWD, "Plumber-9x!Rk4mw")["ok"])
		# a meter reader or a manager changes theirs the same way: the call needs no jobs tab
		self.assertEqual(self.change(PWD, "Lineman-3v!Tz8qp", token=self.token2)["signed_out_elsewhere"], 0)


class IntegrationTestHoldAndRevisit(JobCase):
	"""v1.9.1 (staging test, 2026-12-19): a hold at the office didn't show on the phone, and a reopened complaint's job looked new."""

	def supervisor(self, fn, *args):
		frappe.set_user(COMPLAINT_SUPERVISOR)
		try:
			return fn(*args)
		finally:
			frappe.set_user("Administrator")

	def mine(self, job):
		return next(j for j in self.jobs()["jobs"] if j["id"] == job)

	def test_a_held_complaints_job_says_so_and_takes_no_step(self):
		c = self.register()
		job = self.job_of(c)
		self.step(job, "accept")
		self.assertEqual((self.mine(job)["on_hold"], self.mine(job)["revisit"]), (None, None))
		review = frappe.utils.add_days(frappe.utils.now_datetime(), 2)
		self.supervisor(complaints.hold, c.name, "Waiting for a cable", str(review))
		held = self.mine(job)  # still on the list, as it was, and marked
		self.assertEqual((held["status"], held["source_status"], held["on_hold"]["reason"], held["on_hold"]["review_on"]),
		                 ("Accepted", "On Hold", "Waiting for a cable", str(frappe.db.get_value("Complaint", c.name, "hold_review_on"))))
		self.assertTrue(frappe.get_all("Notification Log", filters={"for_user": FIELD_STAFF, "document_name": c.name, "subject": ["like", "%is on hold: Waiting for a cable.%"]}))
		with self.assertRaises(fieldjobs.OnHold) as refused:
			self.step(job, "on_the_way")
		self.assertIn("on hold: Waiting for a cable.", str(refused.exception))
		self.assertEqual((fieldjobs.OnHold.http_status_code, frappe.db.get_value("Field Job", job, "status")), (423, "Accepted"))
		self.supervisor(complaints.resume, c.name)
		self.assertIsNone(self.mine(job)["on_hold"])
		self.assertEqual(self.step(job, "on_the_way")["status"], "On the Way")
		# while it waits the job can still be given back
		self.supervisor(complaints.hold, c.name, "Resident away", str(review))
		self.assertEqual(self.step(job, "cant_complete", reason="House locked")["status"], "Returned")

	def test_the_job_after_not_fixed_is_a_revisit_with_what_was_said_and_done(self):
		c = self.register()
		first = self.job_of(c)
		self.step(first, "accept")
		self.photo(first, "Before", content=_jpeg("black"))
		self.photo(first)
		self.step(first, "done", fix="Fuse replaced", note="Cut-out at the pole.")
		self.step_office(complaints.reopen, c.name, "The light went off again")
		second = self.job_of(c)
		self.assertNotIn(second, (None, first))
		visit = self.mine(second)["revisit"]
		self.assertEqual((visit["times"], visit["reason"], visit["earlier_job"], visit["earlier_fix"], visit["earlier_note"], bool(visit["earlier_done_on"])),
		                 (1, "The light went off again", first, "Fuse replaced", "Cut-out at the pole.", True))
		# a request's job has neither
		_sr, visit_job = self.meter_change_job()
		out = fieldjobs.payload(frappe.get_doc("Field Job", visit_job))
		self.assertEqual((out["on_hold"], out["revisit"]), (None, None))
