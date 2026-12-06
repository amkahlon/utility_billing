# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Integration tests for v1.5's configuration controls: module switches per society (FS-CFG-01), the reference number format
(FS-CFG-20), the Configuration Changes report (FS-CFG-29), tax and tariff versions and tax approval (FS-CFG-31), and the operating
model's licence (FS-CFG-39). House N 2308 (spec test case 1) is the account."""

import json

from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

from utility_billing.api import channels, v1
from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import mis, notify, opmodel, reference
from utility_billing.utility_billing.doctype.tax.tax import new_version
from utility_billing.utility_billing.test_api import API_USER, integration_user
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, act


class IntegrationTestConfigControls(BillingCase):
	def setUp(self):
		super().setUp()
		create_default_reason_codes()

	def society(self, **kw):
		s = frappe.get_doc("Society", SOC)
		s.update(kw)
		s.save()
		return s

	def tax(self, **kw):
		values = {"doctype": "Tax", "society": SOC, "tax_name": "Society Duty", "tax_code": "SOC", "rate": 10, "applies_to": "Charge groups",
		          "charge_rows": [{"charge_group": "Society"}], "enabled": 1, "utilities": [{"utility": "Electricity"}], **kw}
		return frappe.get_doc(values).insert()

	def october(self):
		self.september_posted_with_arrears()
		self.month_reading("2026-10-01", 3905)
		self.fpa("2026-10-01", 1.30)
		return self.post(self.make_run("2026-10-01", "2026-11-01"))

	# ---- FS-CFG-20
	def test_reference_numbers_follow_the_societys_format(self):
		self.assertEqual(reference.make_reference(1, 1), "1000000016")  # the format every number had before
		self.assertEqual(reference.make_reference(1, 42, digits=6, check=False), "1000042")
		self.assertTrue(reference.is_valid_reference("1000042", digits=6, check=False))
		self.assertFalse(reference.is_valid_reference("1000042"))
		with self.assertRaises(ValueError):
			reference.make_reference(1, 10**6, digits=6)
		self.assertEqual(reference.format_of(SOC), (8, True))
		old = self.conn
		self.society(reference_serial_digits=6, reference_check_digit="None")
		self.assertEqual(reference.format_of(SOC), (6, False))
		c = frappe.copy_doc(frappe.get_doc("Connection", self.conn))
		ref = c.new_reference_no()
		self.assertEqual((len(ref), ref[0]), (7, old[0]))
		self.assertTrue(frappe.db.exists("Connection", old))  # existing numbers stay
		for bad in (5, 11):
			with self.assertRaises(frappe.ValidationError):
				self.society(reference_serial_digits=bad)

	# ---- FS-CFG-01
	def test_a_society_switches_the_payment_channels_and_the_customer_api_off(self):
		self.september_posted_with_arrears()
		channel = frappe.get_doc({"doctype": "API Client", "client_name": "TST 1Link", "user": integration_user(API_USER), "enabled": 1, "rate_limit": 100,
		                          "scope_account_read": 1, "scope_bill_read": 1, "scope_payment_write": 1, "channel": "1Link", "payment_mode": "1Link",
		                          "societies": [{"society": SOC}]}).insert()
		frappe.set_user(API_USER)
		try:
			self.assertEqual(channels._connection(channel, self.conn), (self.conn, None))
			frappe.db.set_value("Society", SOC, "enable_payment_channels", 0)
			frappe.clear_document_cache("Society", SOC)
			self.assertEqual(channels._connection(channel, self.conn), (None, channels.CODES["not_found"]))
			frappe.db.set_value("API Client", channel.name, "channel", "")  # another system, not a payment channel
			frappe.clear_document_cache("API Client", channel.name)
			self.assertEqual(v1.account_enquiry(reference_no=self.conn)["reference_no"], self.conn)
			frappe.db.set_value("Society", SOC, "enable_customer_api", 0)
			frappe.clear_document_cache("Society", SOC)
			with self.assertRaises(frappe.PermissionError):
				v1.account_enquiry(reference_no=self.conn)
		finally:
			frappe.set_user("Administrator")

	def test_a_society_switches_sms_to_consumers_off(self):
		soc = frappe.get_doc("Society", SOC)
		self.assertEqual(notify.sms_off(soc), ())
		soc.enable_sms = 0
		self.assertEqual(notify.sms_off(soc), ("SMS",))
		consumer = {"mobile_no": "0300-1234567", "email": "a@example.com", "notify_sms": 1, "notify_email": 1}
		on = notify.engine.usable_channels(("SMS", "Email"), consumer)
		off = notify.engine.usable_channels(("SMS", "Email"), consumer, switched_off=notify.sms_off(soc))
		self.assertEqual((on, off), (["SMS", "Email"], ["Email"]))

	# ---- FS-CFG-31
	def test_switching_a_tax_on_approves_it_and_needs_the_right(self):
		t = self.tax(enabled=0)
		self.assertEqual((t.approval_status, t.version, t.approved_by), ("Draft", 1, None))
		frappe.set_user(BILLING_OFFICER)
		try:
			with self.assertRaises(frappe.ValidationError):
				d = frappe.get_doc("Tax", t.name)
				d.flags.ignore_permissions = True
				d.enabled = 1
				d.save()
		finally:
			frappe.set_user("Administrator")
		frappe.set_user(BILLING_MANAGER)
		try:
			d = frappe.get_doc("Tax", t.name)
			d.flags.ignore_permissions = True
			d.enabled = 1
			d.save()
		finally:
			frappe.set_user("Administrator")
		self.assertEqual((d.approval_status, d.approved_by), ("Approved", BILLING_MANAGER))
		d.enabled = 0
		d.save()
		self.assertEqual(d.approval_status, "Withdrawn")

	def test_a_tax_that_bills_carry_is_not_overwritten_but_versioned(self):
		t = self.tax()
		self.october()
		t.reload()
		t.notes = "A note may still change."
		t.save()
		t.rate = 12
		with self.assertRaises(frappe.ValidationError) as cm:
			t.save()
		self.assertIn("New Version", str(cm.exception))
		t.reload()
		with self.assertRaises(frappe.ValidationError):
			new_version(t.name, "1999-01-01") if t.effective_from else frappe.throw("no start date to be before")
		v2 = frappe.get_doc("Tax", new_version(t.name, "2026-12-01"))
		t.reload()
		self.assertEqual((str(t.effective_to), t.enabled, v2.version, v2.previous_version, str(v2.effective_from), v2.approval_status, v2.enabled, v2.tax_code),
		                 ("2026-11-30", 1, 2, t.name, "2026-12-01", "Draft", 0, "SOC"))
		v2.rate = 12  # the draft is changed freely, then approved
		v2.enabled = 1
		v2.save()
		self.assertEqual(v2.approval_status, "Approved")
		with self.assertRaises(frappe.ValidationError):
			new_version(t.name, "2027-01-01")  # it already has a newer version
		with self.assertRaises(frappe.ValidationError):
			self.tax(tax_name="Clash")  # the same code with dates that overlap

	def test_tariffs_are_numbered_per_category(self):
		first = frappe.get_all("Tariff", {"society": SOC, "docstatus": 1}, ["name", "utility", "consumer_category", "version"], order_by="creation", limit=1)[0]
		t = frappe.copy_doc(frappe.get_doc("Tariff", first.name))
		t.effective_from, t.effective_to = "2031-01-01", None
		t.docstatus, t.workflow_state = 0, None
		t.insert()
		self.assertEqual(t.version, 1 + frappe.db.count("Tariff", {"society": SOC, "utility": first.utility, "consumer_category": first.consumer_category,
		                                                           "docstatus": ["<", 2], "name": ["!=", t.name]}))

	# ---- FS-CFG-39
	def test_the_operating_model_is_switched_off(self):
		"""v1.6: no licence is asked for and nothing is checked; the values are still kept."""
		self.assertFalse(opmodel.ENABLED)
		self.society(operating_model="Resale", licence_no="", licence_valid_to=None)  # saved without a licence
		self.society(licence_no="NEPRA-77", licence_valid_to="2026-01-31")  # long expired
		self.assertEqual(frappe.db.get_value("Society", SOC, ["operating_model", "licence_no"]), ("Resale", "NEPRA-77"))
		self.assertEqual(opmodel.licence_state(SOC, "2026-12-16"), (opmodel.OK, None))
		opmodel.check_bill_run(SOC, "2026-12-16")  # no refusal
		self.assertTrue(all(frappe.get_meta("Society").get_field(f).hidden for f in ("operating_section", "operating_model", "licence_no", "licence_valid_to", "licence_document")))

	@patch.object(opmodel, "ENABLED", True)
	def test_licensed_models_need_a_licence_and_an_expired_one_stops_the_bill_run(self):
		"""The feature as built in v1.5, for the day it is switched on again."""
		with self.assertRaises(frappe.ValidationError):
			self.society(operating_model="Resale", licence_no="", licence_valid_to=None)
		self.society(operating_model="Cost allocation", licence_no="", licence_valid_to=None)  # no licence needed
		self.assertEqual(opmodel.licence_state(SOC)[0], opmodel.OK)
		self.society(operating_model="Resale", licence_no="NEPRA-77", licence_valid_to="2026-12-15")
		self.assertEqual(opmodel.licence_state(SOC, "2026-09-01")[0], opmodel.OK)
		self.assertEqual(opmodel.licence_state(SOC, "2026-11-01")[0], opmodel.WARN)
		state, text = opmodel.licence_state(SOC, "2026-12-16")
		self.assertEqual(state, opmodel.EXPIRED)
		self.assertIn("NEPRA-77", text)
		self.month_reading("2026-08-01", 2830)
		self.month_reading("2026-09-01", 3641)
		self.fpa("2026-09-01", 0)
		run = self.make_run("2026-09-01", "2026-10-01")  # issued while the licence runs: approved with a warning at most
		act(run, "Submit for Approval", BILLING_OFFICER)
		self.society(licence_valid_to="2026-09-30")  # it ran out before the issue date
		with self.assertRaises(frappe.ValidationError) as cm:
			act(run, "Approve", BILLING_MANAGER)
		self.assertIn("licence", str(cm.exception).lower())
		self.society(licence_valid_to="2027-12-31")
		act(run, "Approve", BILLING_MANAGER)
		run.reload()
		self.assertEqual(run.workflow_state, "Approved")

	def test_configuration_changes_names_a_record_by_its_title(self):
		# v1.6.1: a tax's ID is an internal code; the report shows its title, and the ID beside it as the link
		tax = self.tax()
		self.assertTrue(tax.tax_title and tax.tax_title != tax.name, tax.tax_title)
		data = json.dumps({"changed": [["rate", 5, 6]]})
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Tax", "docname": tax.name, "data": data}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Society", "docname": SOC, "data": json.dumps({"changed": [["surcharge_rate", 8, 10]]})}).insert(ignore_permissions=True)
		today = nowdate()
		cols, rows, *_ = mis.run("config_changes", {"from_date": today, "to_date": today})
		self.assertEqual([c["label"] for c in cols][2:5], ["Setting", "Record", "Record ID"])
		self.assertIn((tax.tax_title, tax.name), {(r["record"], r["docname"]) for r in rows if r["ref_doctype"] == "Tax"})
		soc_title = frappe.db.get_value("Society", SOC, frappe.get_meta("Society").title_field) if frappe.get_meta("Society").title_field else SOC
		self.assertIn((soc_title or SOC, SOC), {(r["record"], r["docname"]) for r in rows if r["ref_doctype"] == "Society"})


	# ---- FS-CFG-29
	def test_configuration_changes_lists_each_value_changed(self):
		data = json.dumps({"changed": [["surcharge_rate", 8, 10], ["modified", "a", "b"]],
		                   "added": [["bank_accounts", {"bank_name": "MBL", "iban": "PK00MEZN"}]], "removed": [],
		                   "row_changed": [["approval_levels", 0, "x", [["up_to_amount", 1000, 5000]]]]})
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Society", "docname": SOC, "data": data}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Utility Bill", "docname": "X", "data": data}).insert(ignore_permissions=True)
		today = nowdate()
		cols, rows, *_ = mis.run("config_changes", {"from_date": today, "to_date": today, "doctype": "Society"})
		mine = [(r["field"], r["old_value"], r["new_value"]) for r in rows if r["docname"] == SOC]
		self.assertIn(("Surcharge Rate", "8", "10"), mine)
		self.assertTrue(any(f.endswith("row 1: Up To (Rs)") and (o, n) == ("1000", "5000") for f, o, n in mine), mine)
		self.assertTrue(any(f.endswith("row added") and "MBL" in n for f, o, n in mine), mine)
		self.assertFalse(any(f == "modified" for f, o, n in mine))
		other = frappe.get_doc({"doctype": "Society", "society_name": "Other Society", "short_name": "TST-OTH", "energy_charge_type": "TST Energy"}).insert()
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Society", "docname": other.name, "data": data}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Version", "ref_doctype": "Reason Code", "docname": frappe.db.get_value("Reason Code", {}, "name"),
		                "data": json.dumps({"changed": [["description", "a", "b"]]})}).insert(ignore_permissions=True)
		of_mine = mis.run("config_changes", {"from_date": today, "to_date": today, "society": SOC})[1]
		self.assertEqual({r["docname"] for r in of_mine if r["ref_doctype"] == "Society"}, {SOC})  # a society chosen: its own records only
		self.assertFalse(any(r["ref_doctype"] == "Reason Code" for r in of_mine))  # not the settings every society shares
		everything = mis.run("config_changes", {"from_date": today, "to_date": today})[1]
		self.assertTrue({"Reason Code", "Society"} <= {r["ref_doctype"] for r in everything})
		self.assertTrue({SOC, other.name} <= {r["docname"] for r in everything})
		self.assertTrue(all(r["ref_doctype"] in mis.CONFIG for r in everything))  # a bill isn't a setting
		self.assertEqual(mis.run("config_changes", {"from_date": add_days(today, 5), "to_date": add_days(today, 6)})[1], [])
