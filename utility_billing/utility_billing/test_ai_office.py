# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.5: AI help for the office: complaint triage (FS-AI-01) and the second look at meter photos (FS-AI-04). The model is a fake
client, as in test_ai.py; nothing leaves the machine."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import now_datetime

from utility_billing.utility_billing import ai, ai_office, licensing, reading_review, servicedash
from utility_billing.utility_billing.test_ai import FakeClient, text
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_complaints import ComplaintCase
from utility_billing.utility_billing.test_field_jobs import JPEG
from utility_billing.utility_billing.testing import BILLING_OFFICER, COMPLAINT_OFFICER, licence_modules


def answer(**kw):
	return text("Here it is:\n```json\n" + json.dumps(kw) + "\n```")


class UnitTestOfficeAIRules(UnitTestCase):
	def test_the_models_answer_is_read_as_json_wherever_it_sits(self):
		self.assertEqual(ai_office.json_of('{"type": "A", "priority": "High"}'), {"type": "A", "priority": "High"})
		self.assertEqual(ai_office.json_of('Sure.\n```json\n{"readable": true, "reading": "0123.4"}\n```'), {"readable": True, "reading": "0123.4"})
		self.assertEqual((ai_office.json_of("no json here"), ai_office.json_of("{broken"), ai_office.json_of("[1, 2]")), ({}, {}, {}))

	def test_a_second_look_is_for_typed_and_unsure_values_and_compares_as_entered(self):
		v = lambda **kw: frappe._dict({"value": 1234, "raw_value": "1234", "source": "OCR", "ocr_confidence": 0.95, "confidence": None, "decimals": 0, **kw})  # noqa: E731
		self.assertEqual([ai_office.wants_look(x) for x in (v(), v(ocr_confidence=0.6), v(ocr_confidence=62), v(source="Manual"), v(value=None, raw_value=None))],
		                 [False, True, True, True, False])
		self.assertEqual([ai_office.compare(read, v(value=1234.5, decimals=1)) for read in ("1234.5", "1,234.5", "01234", "1235.5", "12E", "")],
		                 ["Agrees", "Agrees", "Agrees", "Differs", "Unreadable", "Unreadable"])
		self.assertEqual(set(ai.OFFICE_FEATURES), {ai_office.TRIAGE, ai_office.PHOTO_CHECK})
		self.assertEqual(set(ai.SWITCHES), set(frappe.get_meta("AI Log").get_field("feature").options.split("\n")))
		self.assertEqual(frappe.get_meta("Complaint").get_field("triage_outcome").options.split("\n")[1:], [ai_office.ACCEPTED, ai_office.NOT_ACCEPTED])


class OfficeAICase(ComplaintCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("AI Settings", {"society": SOC})
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		licence_modules("AI Add-on", society=SOC)
		s = frappe.get_doc({"doctype": "AI Settings", "society": SOC, "enable_triage": 1, "enable_photo_check": 1, "monthly_call_limit": 100})
		s.api_key = "sk-ant-test-not-a-real-key"
		s.insert()
		self.settings = s.name
		types = {t.type_name: t for t in frappe.get_all("Complaint Type", filters={"society": SOC}, fields=["name", "type_name", "department", "priority"])}
		self.sparks = next(t for n, t in types.items() if t.priority == "Emergency" and t.department == self.electricity)
		self.other = next(t for n, t in types.items() if t.department == self.electricity and t.name not in (self.no_supply, self.sparks.name)
		                  and t.priority != "Emergency")

	def logs(self, feature):
		return frappe.get_all("AI Log", filters={"society": SOC, "feature": feature}, fields=["status", "question", "answer"], order_by="creation")

	def desk(self, fn, *args, user=COMPLAINT_OFFICER, **kw):
		frappe.set_user(user)
		try:
			return fn(*args, **kw)
		finally:
			frappe.set_user("Administrator")


class IntegrationTestTriage(OfficeAICase):
	def test_the_desk_gets_a_type_and_priority_from_the_words_and_the_outcome_is_kept(self):
		fake = FakeClient(answer(type=self.sparks.name, priority="Emergency", reason="Sparks at the meter are a danger."))
		with patch.object(ai, "client_for", return_value=fake):
			out = self.desk(ai_office.suggest, SOC, description="Meter se chingariyan nikal rahi hain", connection=self.conn)
		s = out["suggestion"]
		self.assertEqual((out["ai"], s["complaint_type"], s["priority"], s["department"], s["reason"]),
		                 (True, self.sparks.name, "Emergency", self.electricity, "Sparks at the meter are a danger."))
		sent = fake.sent[0]
		self.assertIn("Roman Urdu", sent["system"])
		self.assertIn("chingariyan", sent["messages"][0]["content"][0]["text"])
		self.assertIn(self.sparks.name, sent["messages"][0]["content"][0]["text"])  # the society's own types are the choices
		self.assertNotIn("N 2308", json.dumps(sent))  # no house, name or number goes with it
		self.assertEqual([(x.status, x.question) for x in self.logs("Triage")], [("Answered", "Meter se chingariyan nikal rahi hain")])
		# taken: the complaint carries the suggestion and its outcome
		c = self.register(self.sparks.name, description="Meter se chingariyan nikal rahi hain", triage_type=s["complaint_type"],
		                  triage_priority=s["priority"], triage_reason=s["reason"])
		self.assertEqual((c.triage_outcome, c.priority, bool(c.triage_on)), ("Accepted", "Emergency", True))
		# not taken: the desk chose another problem
		frappe.db.set_value("Complaint", c.name, "status", "Closed")
		c2 = self.register(self.other.name, description="Something else is wrong", triage_type=self.sparks.name, triage_priority="Emergency", triage_reason="x")
		self.assertEqual((c2.triage_outcome, c2.priority), ("Not accepted", self.other.priority))
		self.assertRaises(frappe.ValidationError, self.register, self.no_supply, triage_type=self.sparks.name, triage_priority="Urgent!")
		tiles = {t["key"]: t for t in servicedash.complaints_tab(SOC, now_datetime())["tiles"]}
		self.assertEqual((tiles["triage"]["value"], tiles["triage"]["note"]), ("50%", "1 of 2 decided this month"))

	def test_an_answer_naming_no_type_of_the_society_is_not_a_suggestion_and_off_means_no_call(self):
		fake = FakeClient(answer(type="NOT-A-TYPE", priority="High", reason="?"), answer(type=self.other.name, priority="Whenever", reason="ok"))
		with patch.object(ai, "client_for", return_value=fake):
			out = self.desk(ai_office.suggest, SOC, description="Light flickers", connection=self.conn)
			self.assertEqual((out["suggestion"], bool(out["error"])), (None, True))
			again = self.desk(ai_office.suggest, SOC, description="Light flickers", connection=self.conn)
			self.assertEqual(again["suggestion"]["priority"], self.other.priority)  # an unknown priority falls back to the type's
			self.assertRaises(frappe.PermissionError, self.desk, ai_office.suggest, SOC, description="x", user=BILLING_OFFICER)
			frappe.db.set_value("AI Settings", self.settings, "enable_triage", 0)
			off = self.desk(ai_office.suggest, SOC, description="Light flickers", connection=self.conn, department=self.electricity)
		self.assertEqual((off["ai"], off["suggestion"], len(fake.sent)), (False, None, 2))
		self.assertEqual([x.status for x in self.logs("Triage")], ["Failed", "Answered"])

	def test_a_photo_goes_with_the_words(self):
		f = frappe.get_doc({"doctype": "File", "file_name": "burnt-meter.jpg", "is_private": 1, "content": JPEG}).insert()
		fake = FakeClient(answer(type=self.sparks.name, priority="Emergency", reason="The photo shows a burnt meter."))
		with patch.object(ai, "client_for", return_value=fake):
			self.desk(ai_office.suggest, SOC, description="", photo=f.file_url, connection=self.conn)
		image = fake.sent[0]["messages"][0]["content"][1]
		self.assertEqual((image["type"], image["source"]["media_type"], image["source"]["type"]), ("image", "image/jpeg", "base64"))
		self.assertIsNone(ai_office.image_block("/private/files/no-such-file.jpg"))

	def test_the_rules_flag_a_second_complaint_from_the_house_and_a_cluster_in_the_block(self):
		first = self.register()
		flags = ai_office.flags_for(SOC, self.electricity, first.property)
		self.assertEqual((flags["duplicate_of"], flags["cluster"]), (first.name, None))
		self.assertIn(first.name, flags["text"])
		self.assertEqual(ai_office.flags_for(SOC, self.electricity, first.property, exclude=first.name)["duplicate_of"], None)
		# two more houses of block N report within two hours: with this one, three
		for n in range(2):
			c = frappe.copy_doc(first)
			c.app_complaint_id = None
			c.flags.allow_duplicate = True
			self.desk(c.insert)
			frappe.db.set_value("Complaint", c.name, {"property": None, "connection": None}, update_modified=False)
		flags = ai_office.flags_for(SOC, self.electricity, None, block=first.block)
		self.assertEqual((flags["cluster"]["count"], flags["cluster"]["block"]), (4, first.block))
		self.assertIn("one fault", flags["text"])
		frappe.get_doc({"doctype": "Outage", "society": SOC, "scope": "Whole Society", "cause": "Feeder tripped", "department": self.electricity,
		                "utility": frappe.db.get_value("Complaint Department", self.electricity, "utility")}).insert()
		if frappe.db.exists("Outage", {"society": SOC, "status": "Active", "department": self.electricity}):
			self.assertIsNone(ai_office.flags_for(SOC, self.electricity, None, block=first.block)["cluster"])  # the fault is known

	def test_a_complaint_from_the_app_gets_its_suggestion_and_the_desk_decides(self):
		c = self.register(self.no_supply, description="Bijli nahi hai aur meter se dhuan aa raha hai", source="App")
		self.assertEqual((c.triage_type, c.triage_outcome), (None, None))
		fake = FakeClient(answer(type=self.sparks.name, priority="Emergency", reason="Smoke from the meter is a danger."))
		with patch.object(ai, "client_for", return_value=fake):
			ai_office.triage_complaint(c.name)
		c.reload()
		self.assertEqual((c.triage_type, c.triage_priority, c.triage_outcome, c.complaint_type), (self.sparks.name, "Emergency", None, self.no_supply))
		self.assertRaises(frappe.PermissionError, self.desk, ai_office.decide, c.name, 1, user=BILLING_OFFICER)
		self.desk(ai_office.decide, c.name, 1)
		c.reload()
		self.assertEqual((c.complaint_type, c.priority, c.triage_outcome, c.safety_advice), (self.sparks.name, "Emergency", "Accepted",
		                 frappe.db.get_value("Complaint Type", self.sparks.name, "safety_advice")))
		self.assertIn("Problem changed", [e.action for e in c.events])
		self.assertRaises(frappe.ValidationError, self.desk, ai_office.decide, c.name, 0)  # decided once
		# a suggestion that agrees with the resident's choice needs no decision; one refused is kept as not accepted
		frappe.db.set_value("Complaint", c.name, "status", "Closed")
		same = self.register(self.no_supply, description="No light since morning", source="App")
		keep = FakeClient(answer(type=self.no_supply, priority=same.priority, reason="A supply failure."),
		                  answer(type=self.other.name, priority=self.other.priority, reason="Sounds like another problem."))
		with patch.object(ai, "client_for", return_value=keep):
			ai_office.triage_complaint(same.name)
			self.assertEqual(frappe.db.get_value("Complaint", same.name, "triage_outcome"), "Accepted")
			frappe.db.set_value("Complaint", same.name, "status", "Closed")
			third = self.register(self.no_supply, description="Something else", source="App")
			ai_office.triage_complaint(third.name)
		self.desk(ai_office.decide, third.name, 0)
		third.reload()
		self.assertEqual((third.triage_outcome, third.complaint_type), ("Not accepted", self.no_supply))

	def test_without_the_add_on_or_the_switch_nothing_is_asked(self):
		fake = FakeClient()
		licensing.store_ai_modules([{"module": licensing.COMPLAINTS, "plan": "Subscribed", "from_date": "2026-01-01"}], source="test")
		with patch.object(ai, "client_for", return_value=fake):
			self.assertFalse(ai.is_on(SOC, "Triage"))
			out = self.desk(ai_office.suggest, SOC, description="No light", connection=self.conn, department=self.electricity)
			c = self.register(self.no_supply, description="No light", source="App")
			ai_office.queue_triage(c)
		self.assertEqual((out["ai"], out["suggestion"], fake.sent, frappe.db.get_value("Complaint", c.name, "triage_type")), (False, None, [], None))


class IntegrationTestPhotoSecondLook(OfficeAICase):
	def reading(self, values, photos=True):
		"""A flagged meter reading with a phone session behind it."""
		self.month_reading("2026-08-01", 2830)
		cycle = self.month_reading("2026-09-01", 3641, close=False)
		r = frappe.get_doc("Meter Reading", {"reading_cycle": cycle, "connection": self.conn})
		f = frappe.get_doc({"doctype": "File", "file_name": "display.jpg", "is_private": 1, "content": JPEG}).insert()
		session = frappe.get_doc({"doctype": "Phone Reading Session", "name": frappe.generate_hash(length=20), "meter_reading": r.name, "connection": r.connection, "society": SOC, "meter": r.meter,
		                          "result": "Applied", "values": values, "photos": [{"kind": "Display", "photo": f.file_url}] if photos else []})
		session.flags.ignore_validate = session.flags.ignore_mandatory = session.flags.ignore_links = True
		session.insert(ignore_permissions=True)
		frappe.db.set_value("Meter Reading", r.name, {"field_reading": session.name, "status": "Flagged"}, update_modified=False)
		return r.name, session.name

	def test_the_model_reads_the_photo_of_a_typed_value_and_the_reading_never_changes(self):
		name, session = self.reading([{"register_id": "KWH_TOTAL", "raw_value": "3641", "value": 3641, "source": "Manual", "ocr_value": "3647", "ocr_confidence": 0.55}])
		before = frappe.db.get_value("Meter Reading", name, ["present_reading", "units", "status", "modified"])
		fake = FakeClient(answer(readable=True, reading="03647", note="clear LCD"))
		with patch.object(ai, "client_for", return_value=fake):
			out = ai_office.second_look(name)
		self.assertEqual(out["values"], [{"register": "KWH_TOTAL", "entered": "3641", "read": "03647", "result": "Differs", "note": "clear LCD"}])
		self.assertEqual(fake.sent[0]["messages"][0]["content"][1]["type"], "image")
		self.assertIn("Do not guess", fake.sent[0]["system"])
		self.assertEqual(frappe.db.get_value("Meter Reading", name, ["present_reading", "units", "status", "modified"]), before)
		shown = reading_review.phone_values([session])[session][0]
		self.assertEqual((shown["wants_look"], shown["second_look"], shown["second_look_value"]), (True, "Differs", "03647"))
		self.assertEqual([x.status for x in self.logs("Photo check")], ["Answered"])
		self.assertTrue(reading_review.queue(cycle=frappe.db.get_value("Meter Reading", name, "reading_cycle"))["photo_check"])

	def test_agreement_an_unreadable_photo_and_no_photo(self):
		name, session = self.reading([{"register_id": "KWH_TOTAL", "raw_value": "3641", "value": 3641, "source": "OCR", "ocr_confidence": 0.62}])
		with patch.object(ai, "client_for", return_value=FakeClient(answer(readable=True, reading="3641", note=""), answer(readable=False, reading=None, note="glare"))):
			self.assertEqual(ai_office.second_look(name)["values"][0]["result"], "Agrees")
			self.assertEqual(ai_office.second_look(name)["values"][0]["result"], "Unreadable")
		frappe.db.set_value("Phone Reading Photo", {"parent": session}, "photo", None)
		frappe.db.set_value("Meter Reading", name, "photo", None)
		fake = FakeClient()
		with patch.object(ai, "client_for", return_value=fake):
			out = ai_office.second_look(name)
		self.assertEqual((out["values"][0]["result"], fake.sent), ("Unreadable", []))  # nothing to send
		self.assertIn("No photo", out["values"][0]["note"])

	def test_a_sure_camera_reading_or_the_switch_off_asks_nothing(self):
		name, _session = self.reading([{"register_id": "KWH_TOTAL", "raw_value": "3641", "value": 3641, "source": "OCR", "ocr_confidence": 0.97}])
		fake = FakeClient()
		with patch.object(ai, "client_for", return_value=fake):
			self.assertRaises(frappe.ValidationError, ai_office.second_look, name)  # nothing typed or unsure
			frappe.db.set_value("AI Settings", self.settings, "enable_photo_check", 0)
			self.assertRaises(frappe.ValidationError, ai_office.second_look, name)
			frappe.set_user(COMPLAINT_OFFICER)  # not a reviewer of readings
			try:
				self.assertRaises(frappe.PermissionError, ai_office.second_look, name)
			finally:
				frappe.set_user("Administrator")
		self.assertEqual(fake.sent, [])
