# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 24 part B: AI analytics (insights, ask your data, unusual consumption explained) - off by default, explainable, logged, limited.
The Claude API is never called here: a fake client returns scripted responses, so these tests check what is sent and what is done
with the answer. House N 2308 (spec test case 1) owes Rs 1,104 after September."""

import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_months, getdate

from utility_billing.utility_billing import ai, anomaly, licensing
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, CASHIER


def text(t, stop="end_turn"):
	return NS(content=[NS(type="text", text=t)], stop_reason=stop, model="claude-opus-5-5", usage=NS(input_tokens=1000, output_tokens=200))


def tool_call(report, filters):
	return NS(content=[NS(type="tool_use", id="tu1", name="run_report", input={"report": report, "filters": filters})], stop_reason="tool_use",
	          model="claude-opus-5-5", usage=NS(input_tokens=2000, output_tokens=100))


class FakeClient:
	def __init__(self, *responses):
		self.responses, self.sent = list(responses), []
		self.beta = NS(messages=NS(create=self.create))

	def create(self, **kw):
		self.sent.append(json.loads(json.dumps(kw, default=lambda o: getattr(o, "__dict__", str(o)))))
		return self.responses.pop(0)


class UnitTestUnusualConsumptionRules(UnitTestCase):
	def hist(self, units, statuses=None):
		start = getdate("2026-01-01")
		return [(add_months(start, i), u, (statuses or {}).get(i, "Valid")) for i, u in enumerate(units)]

	def test_each_rule(self):
		self.assertEqual(anomaly.reasons_for(self.hist([300] * 9 + [90, 80, 100]))[0], 30)  # a fall to under half
		self.assertEqual(anomaly.reasons_for(self.hist([300] * 9 + [0, 0, 0]))[0], 55)  # the fall, and stuck at zero
		self.assertEqual(anomaly.reasons_for(self.hist([200, 210, 150, 150, 150, 150]))[0], 20)  # flat
		self.assertEqual(anomaly.reasons_for(self.hist([200] * 12), peer_median=800)[0], 45)  # flat and far below similar properties
		score, why = anomaly.reasons_for(self.hist([210, 190, 205, 220, 180, 200], {3: "Estimated", 4: "Estimated", 5: "Estimated"}))
		self.assertEqual((score, len(why)), (15, 1))
		self.assertEqual(anomaly.reasons_for(self.hist([210, 190, 205, 220, 180, 200]))[0], 0)  # an ordinary account


class IntegrationTestAI(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("AI Settings", {"society": SOC})
		frappe.cache.delete_keys("ub-insights:")  # the cache isn't rolled back between tests
		self.licence()  # no AI module on the site's licence until a test lists one
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")

	def licence(self, *rows):
		"""The site's AI Add-on rows (increment 78): (society or None, plan, from, to) each."""
		licensing.store_ai_modules([{"module": "AI Add-on", "society": soc, "plan": p, "from_date": a, "to_date": b} for soc, p, a, b in rows],
		                           source="test")

	def switch_on(self, licensed=True, **kw):
		if licensed:
			self.licence((SOC, "Subscribed", "2026-01-01", None))
		s = frappe.get_doc({"doctype": "AI Settings", "society": SOC, "enable_insights": 1, "enable_ask": 1, "enable_anomaly": 1,
		                    "monthly_call_limit": 100, **kw})  # the model is the field's default (Sonnet 5.5) unless a test sets one
		s.api_key = "sk-ant-test-not-a-real-key"
		s.insert()
		return s

	def logs(self, feature):
		return frappe.get_all("AI Log", filters={"society": SOC, "feature": feature}, fields=["status", "question", "answer", "reports_used"],
		                      order_by="creation")

	def test_off_by_default_nothing_is_sent(self):
		self.september_posted_with_arrears()
		fake = FakeClient()
		with patch.object(ai, "client_for", return_value=fake):
			r = ai.insights(SOC, "2026-09-01")
			self.assertTrue(r["facts"])
			self.assertEqual((r["ai"], r["summary"]), (False, None))
			self.assertRaises(frappe.ValidationError, ai.ask, SOC, "What is owed in total?")
		self.assertEqual(fake.sent, [])

	def test_insights_are_written_from_the_numbered_facts_only(self):
		self.september_posted_with_arrears()
		self.switch_on()
		fake = FakeClient(text("Collection was strong in September [2]."))
		with patch.object(ai, "client_for", return_value=fake):
			r = ai.insights(SOC, "2026-09-01")
			self.assertEqual(r["summary"], "Collection was strong in September [2].")
			ai.insights(SOC, "2026-09-01")  # the same facts: kept, not asked again
		self.assertEqual(len(fake.sent), 1)
		sent = fake.sent[0]
		self.assertIn("only the numbered facts", sent["system"])
		self.assertIn("[1] ", sent["messages"][0]["content"])
		self.assertEqual((sent["fallbacks"], sent["output_config"]), ("default", {"effort": "low"}))
		(log,) = self.logs("Insights")
		self.assertEqual(log.status, "Answered")

	def test_ask_runs_a_report_with_the_users_rights_and_keeps_names_out(self):
		self.september_posted_with_arrears()
		self.switch_on(send_names=0)
		fake = FakeClient(tool_call("Defaulters", {"as_of": "2026-12-31"}), text("One account owes Rs 1,104."))
		frappe.set_user(BILLING_MANAGER)
		try:
			with patch.object(ai, "client_for", return_value=fake):
				r = ai.ask(SOC, "Who owes us money?")
		finally:
			frappe.set_user("Administrator")
		self.assertEqual((r["answer"], [u["report"] for u in r["reports"]]), ("One account owes Rs 1,104.", ["Defaulters"]))
		tool_result = fake.sent[1]["messages"][-1]["content"][0]
		read = json.loads(tool_result["content"])
		self.assertEqual(read["filters"]["society"], SOC)  # always the asker's society
		self.assertNotIn("House N 2308 Owner", tool_result["content"])  # no names unless the society allows them
		(log,) = self.logs("Ask")
		self.assertIn("Defaulters", log.reports_used)

	def test_a_report_the_user_cant_open_is_refused_to_the_model(self):
		self.switch_on()
		fake = FakeClient(tool_call("Management Dashboard", {}), text("I can't see that report."))
		frappe.set_user(CASHIER)
		try:
			with patch.object(ai, "client_for", return_value=fake):
				r = ai.ask(SOC, "How are we doing this month?")
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(r["reports"], [])
		result = fake.sent[1]["messages"][-1]["content"][0]
		self.assertTrue(result["is_error"])
		self.assertNotIn("Management Dashboard", [t for t in fake.sent[0]["tools"][0]["input_schema"]["properties"]["report"]["enum"]])

	def test_refusals_and_the_monthly_limit_are_logged(self):
		self.september_posted_with_arrears()
		self.switch_on(monthly_call_limit=1)
		with patch.object(ai, "client_for", return_value=FakeClient(text("", stop="refusal"))):
			r = ai.insights(SOC, "2026-09-01")
		self.assertIn("declined", r["error"])
		with patch.object(ai, "client_for", return_value=FakeClient(text("x"))):
			self.assertRaises(frappe.ValidationError, ai.ask, SOC, "What is owed in total?")
		self.assertEqual([x.status for x in self.logs("Insights") + self.logs("Ask")], ["Refused", "Limit reached"])

	def test_a_score_is_explained_from_its_reasons(self):
		self.switch_on()
		fake = FakeClient(text("Units fell sharply; check the meter seal."))
		row = {"connection": self.conn, "category": self.cat, "score": 55, "reasons": ["No units for the last 3 months while active"], "history": "300, 0, 0, 0"}
		with patch.object(ai, "client_for", return_value=fake), patch.object(anomaly, "score_account", return_value=row):
			r = ai.explain_account(SOC, self.conn.name if hasattr(self.conn, 'name') else self.conn)
		self.assertEqual(r["explanation"], "Units fell sharply; check the meter seal.")
		self.assertIn("not proof", fake.sent[0]["system"])
		self.assertIn("No units for the last 3 months", fake.sent[0]["messages"][0]["content"])
		self.assertRaises(frappe.ValidationError, ai.explain_account, "Some Other Society", self.conn)


class UnitTestAILicence(UnitTestCase):
	"""Increment 78: the add-on's state on a day; the annual fee and the months an annual subscription is charged."""

	def test_states(self):
		on = "2026-12-10"
		for plan, a, b, state in (("Trial", "2026-12-01", "2026-12-31", "Trial"), ("Trial", "2026-11-01", "2026-12-09", "Expired"),
		                          ("Trial", "2026-12-10", "2026-12-10", "Trial"), ("Subscribed", "2026-01-01", None, "Active"),
		                          ("Subscribed", "2026-12-11", None, "Not started"), ("Subscribed", "2026-01-01", "2026-11-30", "Expired"),
		                          ("Suspended", "2026-01-01", None, "Suspended")):
			self.assertEqual(licensing.ai_state(plan, a, b, on), state, (plan, a, b))

	def test_annual_fee_and_the_year_it_is_charged(self):
		self.assertEqual(licensing.annual_fee(5000, 15), 51000)  # 60,000 less 15%: about two months free
		self.assertEqual(licensing.annual_fee(5000, 0), 60000)
		y = licensing.year_starting_in
		self.assertEqual(y("2026-03-15", None, "2026-03-01"), getdate("2026-03-15"))  # the first year, in the month it starts
		self.assertIsNone(y("2026-03-15", None, "2026-04-01"))  # not the months in between
		self.assertEqual(y("2026-03-15", None, "2027-03-01"), getdate("2027-03-15"))  # each anniversary
		self.assertIsNone(y("2026-03-15", "2027-03-01", "2027-03-01"))  # stopped before the second year begins
		self.assertIsNone(y("2026-03-15", None, "2026-02-01"))


class IntegrationTestAILicence(IntegrationTestAI):
	"""Increment 78: the three features are one paid AI Add-on per society; the society's own cost and per-user limits."""

	def state(self):
		r = ai.status(SOC)
		return r["licence"]["state"], [f["on"] for f in r["features"]]

	def test_without_the_add_on_nothing_is_sent(self):
		self.september_posted_with_arrears()
		self.switch_on(licensed=False)  # the society switched everything on and entered its key
		fake = FakeClient()
		with patch.object(ai, "client_for", return_value=fake):
			r = ai.insights(SOC, "2026-09-01")
			self.assertEqual((r["ai"], r["summary"], bool(r["facts"])), (False, None, True))  # the rule facts stay
			with self.assertRaises(frappe.ValidationError) as e:
				ai.ask(SOC, "What is owed in total?")
			self.assertIn("isn't part of this society's licence", str(e.exception))
		self.assertEqual(fake.sent, [])
		self.assertEqual([x.status for x in self.logs("Ask")], ["Not licensed"])
		self.assertEqual(self.state(), ("Not subscribed", [False, False, False]))
		self.assertEqual(ai.month_usage(SOC)[0], 0)  # a refused call isn't counted against the society's limit

	def test_one_add_on_turns_on_all_three_for_its_society_only(self):
		self.switch_on(licensed=False)
		self.licence(("ANOTHER SOCIETY", "Subscribed", "2026-01-01", None))
		self.assertEqual(self.state()[0], "Not subscribed")  # another society's row isn't this one's
		self.licence((SOC, "Subscribed", "2026-01-01", None))
		self.assertEqual(self.state(), ("Active", [True, True, True]))
		self.licence((None, "Trial", "2026-01-01", "2099-12-31"))  # a row for every society on the site
		self.assertEqual(self.state(), ("Trial", [True, True, True]))

	def test_a_trial_runs_to_its_end_date_and_a_suspended_add_on_stops(self):
		from frappe.utils import add_days, nowdate  # noqa: PLC0415

		self.switch_on(licensed=False)
		self.licence((SOC, "Trial", add_days(nowdate(), -14), nowdate()))  # the trial's last day
		self.assertEqual(self.state(), ("Trial", [True, True, True]))
		with patch.object(ai, "client_for", return_value=FakeClient(text("Nothing is owed."))):
			self.assertEqual(ai.ask(SOC, "What is owed in total?")["answer"], "Nothing is owed.")
		self.licence((SOC, "Trial", add_days(nowdate(), -30), add_days(nowdate(), -1)))
		self.assertEqual(self.state(), ("Expired", [False, False, False]))
		self.assertIn("ended on", ai.licence_refusal("Ask", SOC))
		self.licence((SOC, "Suspended", "2026-01-01", None))
		self.assertIn("suspended", ai.licence_refusal("Ask", SOC))
		with self.assertRaises(frappe.ValidationError) as e:  # also for an account where nothing stands out (found by QA-106)
			ai.explain_account(SOC, self.conn.name if hasattr(self.conn, "name") else self.conn)
		self.assertIn("suspended", str(e.exception))
		# an old trial and a subscription after it: the row in force wins
		self.licence((SOC, "Trial", "2026-01-01", "2026-01-31"), (SOC, "Subscribed", "2026-02-01", None))
		self.assertEqual(self.state()[0], "Active")

	def test_the_site_wide_switch_stops_everything(self):
		self.switch_on()
		self.assertTrue(ai.is_on(SOC, "Ask"))
		with patch.dict(frappe.local.conf, {"ub_ai_off": 1}):
			self.assertEqual([ai.is_on(SOC, f) for f in ai.FEATURES], [False, False, False])
			fake = FakeClient()
			with patch.object(ai, "client_for", return_value=fake):
				self.assertRaises(frappe.ValidationError, ai.ask, SOC, "What is owed in total?")
			self.assertEqual(fake.sent, [])

	def test_the_cost_limit_the_warning_and_the_longest_answer(self):
		# one answered question costs (1000 x 4 + 200 x 20) / 1,000,000 = USD 0.008
		self.switch_on(monthly_cost_limit=0.01, warn_at_percent=50, max_tokens_per_call=500)
		self.assertIsNone(ai.usage_warning(SOC))
		fake = FakeClient(text("First."), text("Second."), text("Third."))
		with patch.object(ai, "client_for", return_value=fake):
			r = ai.ask(SOC, "What is owed in total?")
			self.assertIn("USD 0.01 of 0.01", r["warning"])  # 0.008 of 0.01 is past the 50% set
			self.assertEqual(fake.sent[0]["max_tokens"], 500)
			ai.ask(SOC, "And last month?")  # 0.008 is still under the limit
			with self.assertRaises(frappe.ValidationError) as e:
				ai.ask(SOC, "And the month before?")
			self.assertIn("cost limit", str(e.exception))
		self.assertEqual(len(fake.sent), 2)
		self.assertEqual([x.status for x in self.logs("Ask")], ["Answered", "Answered", "Limit reached"])

	def test_each_user_has_a_daily_number_of_calls(self):
		self.switch_on(daily_calls_per_user=1)
		fake = FakeClient(text("One."), text("Two."))
		with patch.object(ai, "client_for", return_value=fake):
			frappe.set_user(BILLING_MANAGER)
			try:
				ai.ask(SOC, "What is owed in total?")
				with self.assertRaises(frappe.ValidationError) as e:
					ai.ask(SOC, "And last month?")
				self.assertIn("today's 1 AI calls", str(e.exception))
			finally:
				frappe.set_user("Administrator")
			self.assertEqual(ai.ask(SOC, "What is owed in total?")["answer"], "Two.")  # another user has their own


class IntegrationTestAIKey(IntegrationTestAI):
	"""Increment 79 (user, 2026-12-02: "offer both i.e. society's own key as well as SoftVerx key"): which key a call uses, and the
	monthly cap SoftVerx carries on its key."""

	def softverx(self, cap=0.01, key="sk-ant-softverx-test"):
		licensing.store_ai_modules([{"module": "AI Add-on", "society": SOC, "plan": "Subscribed", "from_date": "2026-01-01",
		                             "key_source": "SoftVerx key", "cost_cap_usd": cap}], source="test", key=key)

	def test_the_societys_own_key_by_default_and_sonnet_by_default(self):
		self.switch_on()
		calls = []
		fake = FakeClient(text("Nothing is owed."))
		with patch.object(ai, "client_for", side_effect=lambda key: calls.append(key) or fake):
			ai.ask(SOC, "What is owed in total?")
		self.assertEqual(calls, ["sk-ant-test-not-a-real-key"])
		self.assertEqual(fake.sent[0]["model"], "claude-sonnet-5-5")
		self.assertEqual(ai.status(SOC)["key_source"], "Society's own key")

	def test_the_softverx_key_needs_no_key_of_the_societys_and_stops_at_the_cap(self):
		self.switch_on(licensed=False, monthly_cost_limit=0)
		frappe.db.set_value("AI Settings", {"society": SOC}, "api_key", None)
		from frappe.utils.password import remove_encrypted_password  # noqa: PLC0415

		remove_encrypted_password("AI Settings", frappe.db.get_value("AI Settings", {"society": SOC}), "api_key")
		self.softverx(cap=0.01)
		r = ai.status(SOC)
		self.assertEqual((r["key_source"], r["licence"]["has_key"], r["cost_limit"], r["features"][1]["on"]), ("SoftVerx key", True, 0.01, True))
		calls = []
		fake = FakeClient(text("One."), text("Two."))
		with patch.object(ai, "client_for", side_effect=lambda key: calls.append(key) or fake):
			ai.ask(SOC, "What is owed in total?")  # USD 0.008
			ai.ask(SOC, "And last month?")  # 0.016: past the cap from now on
			with self.assertRaises(frappe.ValidationError) as e:
				ai.ask(SOC, "And the month before?")
		self.assertIn("included in the AI Add-on (USD 0.01) is used up", str(e.exception))
		self.assertEqual(calls, ["sk-ant-softverx-test", "sk-ant-softverx-test"])
		# the society's own lower limit still counts
		frappe.db.set_value("AI Settings", {"society": SOC}, "monthly_cost_limit", 0.005)
		self.assertEqual(ai.cost_limit(SOC), (0.005, "society"))

	def test_without_the_softverx_key_on_the_site_nothing_is_sent(self):
		self.switch_on(licensed=False)
		self.softverx(key=None)
		self.assertFalse(ai.is_on(SOC, "Ask"))
		fake = FakeClient()
		with patch.object(ai, "client_for", return_value=fake):
			with self.assertRaises(frappe.ValidationError) as e:
				ai.ask(SOC, "What is owed in total?")
		self.assertIn("hasn't received it yet", str(e.exception))
		self.assertEqual(fake.sent, [])
