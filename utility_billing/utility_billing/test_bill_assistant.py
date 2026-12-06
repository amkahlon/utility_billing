# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.6: the bill assistant (FS-AI-02). The model is a fake client, as in test_ai.py; nothing leaves the machine. House N 2308
owes Rs 1,104."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from utility_billing.api import resident_v1 as api
from utility_billing.utility_billing import ai, ai_resident
from utility_billing.utility_billing.test_ai import FakeClient, text
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_resident_app import ResidentCase
from utility_billing.utility_billing.testing import licence_modules


class UnitTestBillAssistantRules(UnitTestCase):
	def test_the_feature_is_one_of_the_ai_switches(self):
		self.assertEqual(ai.SWITCHES[ai_resident.FEATURE], "enable_bill_assistant")
		self.assertTrue(frappe.get_meta("AI Settings").has_field("enable_bill_assistant"))
		self.assertIn(ai_resident.FEATURE, frappe.get_meta("AI Log").get_field("feature").options.split("\n"))
		self.assertEqual(set(ai.SWITCHES), set(frappe.get_meta("AI Log").get_field("feature").options.split("\n")))


class IntegrationTestBillAssistant(ResidentCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("AI Settings", {"society": SOC})
		licence_modules("AI Add-on", society=SOC)
		self.token = self.sign_up()["token"]
		self.resident = frappe.db.get_value("Resident Phone", {"device_id": "PHONE-R1"}, "resident")
		frappe.cache.delete_value(ai_resident._key(self.resident))  # the cache isn't rolled back between tests
		self.addCleanup(frappe.cache.delete_value, ai_resident._key(self.resident))

	def switch_on(self, **kw):
		s = frappe.get_doc({"doctype": "AI Settings", "society": SOC, "enable_bill_assistant": 1, "monthly_call_limit": 100, **kw})
		s.api_key = "sk-ant-test-not-a-real-key"
		s.insert()
		return s

	def ask(self, question, *answers):
		fake = FakeClient(*[text(a) for a in answers])
		with patch.object(ai, "client_for", return_value=fake):
			return self.call(api.ask_bill, self.token, house=self.prop, question=question), fake

	def logs(self):
		return frappe.get_all("AI Log", filters={"society": SOC, "feature": ai_resident.FEATURE}, fields=["status", "question", "answer", "figures_not_found", "reports_used"],
		                      order_by="creation")

	def test_it_is_off_until_switched_on(self):
		self.assertEqual(self.call(api.bill_assistant, self.token, house=self.prop)["on"], False)
		self.assertRaises(frappe.ValidationError, self.call, api.ask_bill, self.token, house=self.prop, question="How much do I owe?")
		self.assertEqual(self.logs(), [])

	def test_it_answers_from_the_houses_own_data_and_nothing_else_is_sent(self):
		self.switch_on()
		self.assertEqual(self.call(api.bill_assistant, self.token, house=self.prop), {"on": True, "left_today": 10, "question_max": 500})
		out, fake = self.ask("Mera bill kitna hai?", "Aap ke zimme aaj 1,104 rupay hain.")
		self.assertEqual(out, {"answer": "Aap ke zimme aaj 1,104 rupay hain.", "refused": False, "left_today": 9})
		sent = fake.sent[0]
		body = sent["messages"][0]["content"]
		facts = json.loads(body.split("The house's accounts:\n")[1].split("\n\nThe resident's question:")[0])
		self.assertEqual([(a["reference_no"], a["owed_today"]) for a in facts], [(self.ref, 1104)])
		self.assertEqual(facts[0]["bills"][0]["bill_no"], self.bill_name)
		self.assertTrue(facts[0]["bills"][0]["charges"])
		self.assertIn("<question>\nMera bill kitna hai?\n</question>", body)
		# no name, phone or address of anyone goes to the model
		for private in ("Ayesha", "03001112233", "03001234567", frappe.db.get_value("Connection", self.conn, "consumer_name")):
			self.assertNotIn(private, json.dumps(sent))
		self.assertNotIn("tools", sent)
		log = self.logs()[0]
		self.assertEqual((log.status, log.question, log.reports_used), ("Answered", "Mera bill kitna hai?", f"Resident {self.resident}"))

	def test_an_answer_with_a_figure_the_system_did_not_return_is_not_shown(self):
		self.switch_on()
		out, _fake = self.ask("Why is my bill high?", "Your bill is 9,876 rupees because of a new tariff of 55.5 per unit.")
		self.assertEqual((out["refused"], "office" in out["answer"], "9,876" in out["answer"]), (True, True, False))
		log = self.logs()[0]
		self.assertEqual((log.status, log.figures_not_found), ("Refused", "9,876, 55.5"))
		out, _fake = self.ask("What do I owe?", "")
		self.assertTrue(out["refused"])

	def test_each_resident_has_a_number_of_questions_a_day(self):
		self.switch_on(resident_daily_questions=2, daily_calls_per_user=1)  # the staff's own daily limit doesn't count residents
		for left in (1, 0):
			out, _fake = self.ask("What do I owe today?", "You owe 1,104 rupees today.")
			self.assertEqual((out["refused"], out["left_today"]), (False, left))
		self.assertRaises(frappe.ValidationError, self.ask, "And tomorrow?", "x")
		self.assertEqual(len(self.logs()), 2)
		self.assertEqual(self.call(api.bill_assistant, self.token, house=self.prop)["left_today"], 0)
		self.assertRaises(frappe.ValidationError, self.call, api.ask_bill, self.token, house=self.prop, question="?")
		self.assertRaises(frappe.PermissionError, self.call, api.ask_bill, self.token, house="NOT-MY-HOUSE", question="What do I owe?")
