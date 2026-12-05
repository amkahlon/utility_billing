# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 24 part A: SoftVerx bills the societies per active account per month from a control site (user decisions 2026-11-16).

House N 2308 (spec test case 1) is one active electricity account of the test society."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_months, getdate, nowdate

from utility_billing.utility_billing import licensing, mis
from utility_billing.utility_billing.test_billing import SOC, BillingCase

LAST_MONTH = add_months(getdate(nowdate()).replace(day=1), -1)


class IntegrationTestLicensing(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Licence Settings", {"mode": licensing.SITE, "control_url": "https://licence.example.test", "invoice_day": 5,
		                                                 "seller_name": "SoftVerx", "last_sent_month": None, "last_error": None})
		s = frappe.get_doc("Licence Settings")
		s.licence_key = "will-be-replaced"
		s.save()
		frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def control_mode(self):
		frappe.db.set_single_value("Licence Settings", "mode", licensing.CONTROL)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def site_mode(self):
		frappe.db.set_single_value("Licence Settings", "mode", licensing.SITE)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")

	def client(self, **kw):
		c = frappe.get_doc({"doctype": "Licence Client", "client_name": "TST Client", "rate_per_account": 25, "monthly_minimum": 0, "currency": "PKR",
		                    "tax_percent": 16, "payment_days": 15, "start_date": "2026-01-01", **kw}).insert()
		key = licensing.new_key(c.name)["key"]
		s = frappe.get_doc("Licence Settings")
		s.licence_key = key
		s.save()
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		return c.name, key

	def fake_control(self, key):
		"""requests.post as the control site would answer it, in the same database."""
		def post(url, json=None, headers=None, timeout=None):
			self.control_mode()
			frappe.flags.licence_key = headers[licensing.KEY_HEADER]
			try:
				reply = licensing.licence_status(**(json or {})) if url.endswith("licence_status") else licensing.receive_usage(**json)
				status = 200
			except frappe.AuthenticationError as e:
				reply, status = {"error": str(e)}, 401
			finally:
				frappe.flags.licence_key = None
				frappe.set_user("Administrator")
				self.site_mode()
			r = MagicMock(status_code=status, headers={"content-type": "application/json"})
			r.json.return_value = {"message": reply}
			return r
		return patch("requests.post", side_effect=post)

	def test_active_accounts_are_counted_per_society_and_utility(self):
		lines = [x for x in licensing.count_usage(LAST_MONTH) if x["society"] == SOC]
		self.assertEqual(lines, [{"society": SOC, "utility": "Electricity", "accounts": 1}])
		frappe.db.set_value("Connection", self.conn, {"status": "Disconnected", "disconnected_on": LAST_MONTH})
		self.assertEqual([x["accounts"] for x in licensing.count_usage(LAST_MONTH) if x["society"] == SOC], [1])  # active on the 1st
		frappe.db.set_value("Connection", self.conn, {"disconnected_on": add_months(LAST_MONTH, -1)})
		self.assertEqual([x for x in licensing.count_usage(LAST_MONTH) if x["society"] == SOC], [])  # gone before the month

	def test_usage_reaches_the_control_site_and_is_invoiced_and_paid(self):
		client, key = self.client(monthly_minimum=0)
		with self.fake_control(key):
			licensing.daily()
		usage = frappe.get_doc("Licence Usage", {"month": LAST_MONTH, "client": ["is", "not set"]})
		self.assertEqual(usage.status, "Accepted")
		received = frappe.get_doc("Licence Usage", {"month": LAST_MONTH, "client": client})
		self.assertEqual((received.status, received.accounts), ("Received", usage.accounts))
		self.assertEqual(getdate(frappe.db.get_single_value("Licence Settings", "last_sent_month")), LAST_MONTH)
		self.control_mode()
		# the rest happens on the invoice day: run after the due date, the invoice was "Overdue" at once and the test failed
		# in the last days of every month (found 2026-11-24)
		on_the_6th = patch.object(licensing, "nowdate", return_value=str(getdate(nowdate()).replace(day=6)))
		on_the_6th.start()
		self.addCleanup(on_the_6th.stop)
		self.assertEqual(licensing.raise_invoices(getdate(nowdate()).replace(day=4)), [])  # before the invoice day
		(inv,) = licensing.raise_invoices(getdate(nowdate()).replace(day=6))
		inv = frappe.get_doc("Licence Invoice", inv)
		net = usage.accounts * 25
		self.assertEqual((inv.accounts, inv.amount, inv.tax_amount, inv.total, inv.status), (usage.accounts, net, round(net * 0.16, 2), round(net * 1.16, 2), "Unpaid"))
		self.assertEqual(licensing.raise_invoices(getdate(nowdate()).replace(day=7)), [])  # once a month
		html = licensing.invoice_html(inv.name)
		for text in ("SoftVerx", "TST Client", inv.name):
			self.assertIn(text, html)
		self.assertNotIn(">Utility<", html)  # v1.4.2: no table of accounts per society and utility ("not required on the invoice")
		p = frappe.get_doc({"doctype": "Licence Payment", "client": client, "amount": inv.total + 100, "reference": "BANK-1"}).insert()
		p.submit()
		inv.reload()
		self.assertEqual((inv.status, inv.outstanding, p.unallocated), ("Paid", 0, 100))
		self.assertRaises(frappe.ValidationError, inv.cancel)  # paid: the payment goes first
		p.cancel()
		inv.reload()
		self.assertEqual((inv.status, inv.outstanding), ("Unpaid", inv.total))
		licensing.mark_overdue(inv.due_date + __import__("datetime").timedelta(days=1))
		self.assertEqual(frappe.db.get_value("Licence Invoice", inv.name, "status"), "Overdue")
		_c, data, *_x = mis.run("licence_receivables", {"as_of": inv.due_date + __import__("datetime").timedelta(days=40)})
		row = next(r for r in data if r["client"] == client)
		self.assertEqual((row["outstanding"], row["d60"]), (inv.total, inv.total))

	def test_the_monthly_minimum_and_a_wrong_key(self):
		client, key = self.client(monthly_minimum=50000)
		self.control_mode()
		frappe.flags.licence_key = "ums_not-the-key"
		self.assertRaises(frappe.AuthenticationError, licensing.receive_usage, month=str(LAST_MONTH), lines=[])
		frappe.flags.licence_key = key
		self.assertRaises(frappe.ValidationError, licensing.receive_usage, month=nowdate(), lines=[])  # a month not yet over
		licensing.receive_usage(month=str(LAST_MONTH), site="tst", lines=[{"society": SOC, "utility": "Electricity", "accounts": 120}])
		frappe.flags.licence_key = None
		frappe.set_user("Administrator")
		(inv,) = licensing.raise_invoices(getdate(nowdate()).replace(day=6))
		inv = frappe.get_doc("Licence Invoice", inv)
		self.assertEqual((inv.amount, inv.minimum_applied, inv.net_amount, inv.total), (3000, 1, 50000, 58000))
		self.assertEqual(licensing.missing_usage(LAST_MONTH), [c for c in licensing.missing_usage(LAST_MONTH) if c != client])

	# ---------------------------------------------------------------- v1.4.1, the control site's fixes (user, 2026-12-05)
	def test_a_hand_made_invoice_takes_the_reported_accounts_its_currency_and_a_clear_subtotal(self):
		client, key = self.client(monthly_minimum=50000, tax_percent=5)
		self.control_mode()
		frappe.flags.licence_key = key
		licensing.receive_usage(month=str(LAST_MONTH), site="tst", lines=[{"society": SOC, "utility": "Electricity", "accounts": 120}])
		frappe.flags.licence_key = None
		frappe.set_user("Administrator")
		usage = frappe.db.get_value("Licence Usage", {"client": client, "month": LAST_MONTH})
		self.assertEqual(licensing.usage_for(client, str(LAST_MONTH)), {"usage": usage, "accounts": 120})
		# "populated by default with the total no of active consumers ... however editing may be allowed"
		inv = frappe.get_doc({"doctype": "Licence Invoice", "client": client, "month": str(LAST_MONTH), "invoice_date": nowdate()}).insert()
		self.assertEqual((inv.accounts, inv.usage, inv.net_amount, inv.tax_amount, inv.total), (120, usage, 50000, 2500, 52500))
		html = licensing.invoice_html(inv.name)
		# "tax will be applied to grand amount": the amounts add up to the subtotal the tax is taken on; both logos are embedded
		for part in ("3,000.00, below the monthly minimum", "not charged", "Subtotal", "% on 50,000.00", "2,500.00", "PKR 52,500.00",
		             'alt="SoftVerx"', 'alt="Smart UMS"', "data:image/png;base64,"):
			self.assertIn(part, html, part)
		inv.submit()
		self.assertEqual(frappe.db.get_value("Licence Usage", usage, "status"), "Invoiced")
		# v1.4.3: when nothing can be filled in, the form is told why
		self.assertIn(f"already invoiced: {inv.name}", licensing.usage_for(client, str(LAST_MONTH))["note"])
		self.assertIn("isn't over yet", licensing.usage_for(client, nowdate())["note"])
		self.assertIn("No usage report", licensing.usage_for(client, str(add_months(LAST_MONTH, -1)))["note"])
		inv.cancel()
		typed = frappe.get_doc({"doctype": "Licence Invoice", "client": client, "month": str(LAST_MONTH), "invoice_date": nowdate(),
		                        "accounts": 99}).insert()
		self.assertEqual((typed.accounts, typed.usage), (99, usage))  # a number typed in stays
		typed.submit()
		# "Currency is selected as PKR but license receivables page ... is showing $ sign"
		cols, data, _m, _c, summary, *_x = mis.run("licence_receivables", {"as_of": nowdate()})
		row = next(r for r in data if r["client"] == client)
		self.assertEqual(row["currency"], "PKR")
		self.assertEqual({c["fieldname"]: c.get("options") for c in cols}["outstanding"], "currency")
		self.assertTrue(all(s["currency"] == "PKR" for s in summary))
		_c, rev, *_x = mis.run("licence_revenue", {"from_date": str(LAST_MONTH), "to_date": str(LAST_MONTH)})
		self.assertEqual([(r["currency"], r["invoiced"] >= typed.total) for r in rev], [("PKR", True)])

	def test_an_address_set_on_the_control_site_stays_when_the_society_sends_its_own(self):
		client, _key = self.client(site_url="https://client.example.test")
		self.control_mode()
		licensing.keep_directory(client, [{"society": SOC, "society_name": "Test", "site_url": "https://old.example.test"}])
		entry = frappe.get_doc("Society Directory Entry", {"client": client, "society": SOC})
		entry.site_url = "https://new.example.test/"
		entry.save()
		self.assertEqual((entry.site_url, entry.address_set_here), ("https://new.example.test", 1))
		licensing.keep_directory(client, [{"society": SOC, "society_name": "Test", "site_url": "https://old.example.test"}])
		self.assertEqual(frappe.db.get_value("Society Directory Entry", {"client": client, "society": SOC}, ["site_url", "address_set_here"]),
		                 ("https://new.example.test", 1))
		entry = frappe.get_doc("Society Directory Entry", {"client": client, "society": SOC})
		entry.site_url = ""  # cleared: the society's own address comes back
		entry.save()
		self.assertEqual((entry.site_url, entry.address_set_here), ("https://client.example.test", 0))
		licensing.keep_directory(client, [{"society": SOC, "society_name": "Test", "site_url": "https://old.example.test"}])
		self.assertEqual(frappe.db.get_value("Society Directory Entry", {"client": client, "society": SOC}, "site_url"), "https://old.example.test")

	def test_unused_roles_are_hidden_unless_a_user_has_them(self):
		from utility_billing import install  # noqa: PLC0415

		for name in ("UB Unused Role", "UB Held Role"):
			if not frappe.db.exists("Role", name):
				frappe.get_doc({"doctype": "Role", "role_name": name, "desk_access": 1}).insert()
		frappe.get_doc({"doctype": "User", "email": "ub-held-role@example.test", "first_name": "Held", "send_welcome_email": 0,
		                "roles": [{"role": "UB Held Role"}]}).insert()
		if "erpnext" in frappe.get_installed_apps():
			# on the ERPNext test site the platform roles are ERPNext's own and stay (v1.4.2: pretending ERPNext away here made its
			# own hooks fail when a role was saved)
			with patch.object(install, "UNUSED_PLATFORM_ROLES", ("UB Unused Role", "UB Held Role")):
				self.assertEqual(install.hide_unused_roles(), [])
			return
		with patch.object(install, "UNUSED_PLATFORM_ROLES", ("UB Unused Role", "UB Held Role")):
			self.assertEqual(install.hide_unused_roles(), ["UB Unused Role"])
			self.assertEqual(install.hide_unused_roles(), [])  # once
			self.control_mode()  # on the control site the society roles go too, never the control site's own
			hidden = install.hide_unused_roles()
		self.assertFalse(set(hidden) & set(install.CONTROL_ROLES))
		self.assertEqual(frappe.db.get_value("Role", "UB Unused Role", "disabled"), 1)
		self.assertEqual(frappe.db.get_value("Role", "UB Held Role", "disabled"), 0)
		with patch("frappe.get_installed_apps", return_value=["frappe", "erpnext", "utility_billing"]):
			self.site_mode()
			self.assertEqual(install.hide_unused_roles(), [])  # beside ERPNext they are its own roles (nothing is saved here)


class IntegrationTestAIAddOn(IntegrationTestLicensing):
	"""Increment 78: SoftVerx lists a client's AI Add-on (one bundle, per society, monthly or annual); the client's site reads it every
	day; subscribed rows are invoiced, trials are free."""

	def prices(self, monthly=5000, discount=15):
		s = frappe.get_doc("Licence Settings")
		s.ai_monthly_fee, s.ai_annual_discount = monthly, discount
		s.save()
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		return s

	def test_the_price_list_fills_a_rows_fee(self):
		self.assertEqual(self.prices().ai_annual_fee, 51000)
		client, _key = self.client(ai_modules=[{"society": "A", "plan": "Subscribed", "billing": "Monthly", "from_date": "2026-01-01"},
		                                       {"society": "B", "plan": "Subscribed", "billing": "Annual", "from_date": "2026-01-01"},
		                                       {"society": "C", "plan": "Subscribed", "billing": "Annual", "from_date": "2026-01-01", "fee": 45000}])
		c = frappe.get_doc("Licence Client", client)
		self.assertEqual([(r.module, r.society, r.fee) for r in c.ai_modules], [("AI Add-on", "A", 5000), ("AI Add-on", "B", 51000), ("AI Add-on", "C", 45000)])

	def test_the_sites_add_on_comes_from_the_control_site_without_the_fees(self):
		from utility_billing.utility_billing import ai  # noqa: PLC0415

		self.prices()
		client, key = self.client(ai_modules=[{"society": SOC, "plan": "Subscribed", "billing": "Annual", "from_date": "2026-01-01"},
		                                      {"society": "OTHER", "plan": "Trial", "from_date": "2026-01-01", "to_date": "2099-12-31"}])
		ai.log(SOC, "Ask", "Answered", question="q", cost_usd=0.25)
		frappe.db.sql("update `tabAI Log` set creation = %s where society = %s", (LAST_MONTH, SOC))
		with self.fake_control(key):
			licensing.daily()
		s = frappe.get_doc("Licence Settings")
		self.assertEqual([(r.module, r.society, r.plan, r.billing, r.fee) for r in s.ai_modules],
		                 [("AI Add-on", SOC, "Subscribed", "Annual", 0), ("AI Add-on", "OTHER", "Trial", "Monthly", 0)])
		self.assertIn("control site", s.ai_source)
		self.assertEqual((licensing.ai_entitlement(SOC)["state"], licensing.ai_entitlement("OTHER")["state"], licensing.ai_entitlement("THIRD")["state"]),
		                 ("Active", "Trial", "Not subscribed"))
		received = frappe.get_doc("Licence Usage", {"month": LAST_MONTH, "client": client})
		self.assertEqual((received.ai_calls, received.ai_cost_usd), (1, 0.25))  # the month's AI use travels with the accounts
		# the client stops paying: SoftVerx suspends it, and within a day the add-on stops on its site
		frappe.db.set_value("Licence Client", client, "status", "Suspended")
		with self.fake_control(key):
			self.assertTrue(licensing.fetch_ai_modules())
		self.assertEqual(licensing.ai_entitlement(SOC)["state"], "Suspended")
		self.assertIn("suspended", licensing.ai_refusal(SOC))
		with patch("requests.post", side_effect=OSError("no route")):  # the control site can't be reached: what the site has stays
			self.assertFalse(licensing.fetch_ai_modules())
		self.assertEqual(len(frappe.get_doc("Licence Settings").ai_modules), 2)

	def test_a_sites_first_check_lists_its_society_in_the_directory(self):
		"""v1.1 (found on staging, 2026-12-04): the directory lists a society once its Resident App module arrives, on the first
		check, not a day later. The entries depend on the module, which the site only learns from the same check."""
		client, key = self.client(ai_modules=[{"module": licensing.RESIDENT_APP, "society": SOC, "plan": "Subscribed", "from_date": "2026-01-01"}])
		licensing.store_ai_modules([], source="test")  # a new site: no modules yet, so nothing to list
		self.assertEqual(licensing.directory_entries(), [])
		with self.fake_control(key):
			self.assertTrue(licensing.fetch_ai_modules())
		self.assertEqual(frappe.get_all("Society Directory Entry", filters={"client": client}, pluck="society"), [SOC])

	def test_monthly_rows_are_charged_each_month_annual_ones_once_a_year_and_trials_never(self):
		self.prices()
		start = LAST_MONTH.replace(day=10)
		client, key = self.client(monthly_minimum=50000, ai_modules=[
			{"society": "A", "plan": "Subscribed", "billing": "Monthly", "from_date": "2026-01-01"},
			{"society": "B", "plan": "Subscribed", "billing": "Annual", "from_date": str(start)},  # its year starts last month
			{"society": "C", "plan": "Subscribed", "billing": "Annual", "from_date": str(add_months(start, -1))},  # mid-year: nothing this month
			{"society": "D", "plan": "Trial", "from_date": "2026-01-01", "to_date": "2099-12-31"}])
		self.control_mode()
		frappe.flags.licence_key = key
		reply = licensing.receive_usage(month=str(LAST_MONTH), site="tst", lines=[{"society": SOC, "utility": "Electricity", "accounts": 120}])
		frappe.flags.licence_key = None
		frappe.set_user("Administrator")
		self.assertNotIn("fee", reply["ai_modules"][0])
		(inv,) = licensing.raise_invoices(getdate(nowdate()).replace(day=6))
		inv = frappe.get_doc("Licence Invoice", inv)
		self.assertEqual([(x.society, x.billing, x.fee) for x in inv.ai_lines], [("A", "Monthly", 5000), ("B", "Annual", 51000)])
		# the accounts 3,000 under the 50,000 minimum, plus 5,000 and 51,000; 16% tax
		self.assertEqual((inv.amount, inv.minimum_applied, inv.ai_amount, inv.net_amount, inv.total), (3000, 1, 56000, 106000, 122960))
		html = licensing.invoice_html(inv.name)
		for part in ("AI Add-on for A, monthly", "AI Add-on for B, annual", "51,000.00", "122,960.00"):
			self.assertIn(part, html, part)
		self.assertNotIn("for D", html)
		self.assertNotIn("for C", html)

	def test_a_module_is_priced_flat_or_per_account_and_printed_under_its_own_name(self):
		"""v1.4.7 (user: "Invoice should print module wise breakup of prices", then "flat and per consumer both options should be
		available"): a per-account row is charged on its society's accounts from the usage report, or with no society on the invoice's
		accounts; an annual one 12 months of the rate. Each module prints under its own name."""
		self.prices()
		start = LAST_MONTH.replace(day=10)
		self.assertRaises(frappe.ValidationError, self.client, client_name="TST No Rate",  # per account needs its rate
		                  ai_modules=[{"module": licensing.METER_APP, "plan": "Subscribed", "pricing": "Per account", "from_date": "2026-01-01"}])
		client, key = self.client(ai_modules=[
			{"module": licensing.METER_APP, "society": SOC, "plan": "Subscribed", "pricing": "Per account", "rate_per_account": 2, "from_date": "2026-01-01"},
			{"module": licensing.RESIDENT_APP, "plan": "Subscribed", "pricing": "Per account", "rate_per_account": 1, "from_date": "2026-01-01"},
			{"module": licensing.COMPLAINTS, "society": "B", "plan": "Subscribed", "billing": "Annual", "pricing": "Per account",
			 "rate_per_account": 3, "from_date": str(start)},
			{"society": SOC, "plan": "Subscribed", "from_date": "2026-01-01"}])  # the AI Add-on, a flat fee from the price list
		self.assertEqual([(r.pricing, r.fee) for r in frappe.get_doc("Licence Client", client).ai_modules],
		                 [("Per account", 0), ("Per account", 0), ("Per account", 0), ("Flat fee", 5000)])
		self.control_mode()
		frappe.flags.licence_key = key
		reply = licensing.receive_usage(month=str(LAST_MONTH), site="tst", lines=[
			{"society": SOC, "utility": "Electricity", "accounts": 120}, {"society": SOC, "utility": "Water", "accounts": 30},
			{"society": "B", "utility": "Electricity", "accounts": 50}])
		frappe.flags.licence_key = None
		frappe.set_user("Administrator")
		self.assertFalse({"fee", "rate_per_account", "pricing"} & set(reply["ai_modules"][0]))  # prices stay on the control site
		(inv,) = licensing.raise_invoices(getdate(nowdate()).replace(day=6))
		inv = frappe.get_doc("Licence Invoice", inv)
		self.assertEqual([(x.module, x.pricing, x.accounts, x.fee) for x in inv.ai_lines],
		                 [(licensing.METER_APP, "Per account", 150, 300), (licensing.RESIDENT_APP, "Per account", 200, 200),
		                  (licensing.COMPLAINTS, "Per account", 50, 1800), (licensing.ADD_ON, "Flat fee", 0, 5000)])
		# 200 accounts at 25 = 5,000, plus 300 + 200 + 1,800 + 5,000; 16% tax
		self.assertEqual((inv.amount, inv.ai_amount, inv.net_amount, inv.total), (5000, 7300, 12300, 14268))
		html = licensing.invoice_html(inv.name)
		for part in ("Billing: active accounts in", f"Meter Reading App for {SOC}, monthly", "Resident App for every society, monthly",
		             "Complaints and Field Jobs for B, annual", "3.00 × 12", "1,800.00", f"AI Add-on for {SOC}, monthly", "5,000.00", "14,268.00"):
			self.assertIn(part, html, part)
		# a hand-made invoice for a month without a usage report: a society's accounts aren't known, every society's are the invoice's
		inv = frappe.get_doc({"doctype": "Licence Invoice", "client": client, "month": str(add_months(LAST_MONTH, -1)), "invoice_date": nowdate(),
		                      "accounts": 10}).insert()
		lines = {x.module: x for x in inv.ai_lines}
		self.assertEqual((lines[licensing.METER_APP].accounts, lines[licensing.METER_APP].fee), (0, 0))
		self.assertIn("no usage report", lines[licensing.METER_APP].note)
		self.assertEqual((lines[licensing.RESIDENT_APP].accounts, lines[licensing.RESIDENT_APP].fee), (10, 10))

	def test_a_row_cant_end_before_it_starts_or_overlap_another_for_the_same_society(self):
		self.assertRaises(frappe.ValidationError, self.client,
		                  ai_modules=[{"plan": "Trial", "from_date": "2026-12-10", "to_date": "2026-12-01"}])
		self.assertRaises(frappe.ValidationError, self.client,
		                  ai_modules=[{"society": "A", "plan": "Trial", "from_date": "2026-01-01", "to_date": "2026-03-31"},
		                              {"society": "A", "plan": "Subscribed", "from_date": "2026-03-01"}])
		self.client(client_name="TST Client 2", ai_modules=[{"society": "A", "plan": "Trial", "from_date": "2026-01-01", "to_date": "2026-02-28"},
		                                                    {"society": "A", "plan": "Subscribed", "from_date": "2026-03-01"}])  # one after the other


class IntegrationTestAIKeyChoice(IntegrationTestAIAddOn):
	"""Increment 79: the SoftVerx key travels with the licence only to a client that has a row on it, and stops with the client."""

	def test_the_softverx_key_reaches_only_a_client_on_it(self):
		self.prices()
		self.assertRaises(frappe.ValidationError, self.client, client_name="TST No Cap",  # the cap SoftVerx carries is needed
		                  ai_modules=[{"society": SOC, "plan": "Subscribed", "from_date": "2026-01-01", "key_source": "SoftVerx key"}])
		self.assertRaises(frappe.ValidationError, self.client, client_name="TST No Key",  # and the key itself
		                  ai_modules=[{"society": SOC, "plan": "Subscribed", "from_date": "2026-01-01", "key_source": "SoftVerx key", "cost_cap_usd": 20}])
		client, key = self.client(ai_api_key="sk-ant-softverx-client", ai_modules=[
			{"society": SOC, "plan": "Subscribed", "from_date": "2026-01-01", "key_source": "SoftVerx key", "cost_cap_usd": 20}])
		with self.fake_control(key):
			self.assertTrue(licensing.fetch_ai_modules())
		self.assertEqual(licensing.softverx_key(), "sk-ant-softverx-client")
		e = licensing.ai_entitlement(SOC)
		self.assertEqual((e["key_source"], e["cost_cap_usd"]), ("SoftVerx key", 20))
		# the client moves its society to its own key: the SoftVerx key leaves the site
		c = frappe.get_doc("Licence Client", client)
		c.ai_modules[0].key_source = "Society's own key"
		c.save()
		with self.fake_control(key):
			self.assertTrue(licensing.fetch_ai_modules())
		self.assertIsNone(licensing.softverx_key())
		# back on it, then the client is suspended: the key leaves again
		c.reload()
		c.ai_modules[0].key_source = "SoftVerx key"
		c.save()
		with self.fake_control(key):
			licensing.fetch_ai_modules()
		self.assertEqual(licensing.softverx_key(), "sk-ant-softverx-client")
		frappe.db.set_value("Licence Client", client, "status", "Suspended")
		with self.fake_control(key):
			licensing.fetch_ai_modules()
		self.assertIsNone(licensing.softverx_key())
