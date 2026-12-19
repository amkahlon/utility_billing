# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 91: the resident app's server side. Sign-in with the bill's house code or through the desk (APP-02, 03; OFF-04),
houses, bills and payments (APP-04 to 07, 11), complaints and services from the app (APP-08 to 10, SRV-01 to 04), notices and push
(APP-12, NTF-01 to 05), leaving (APP-15), the module (PKG-06) and the society directory on the control site (APP-01).
On the billing test case: house N 2308 with its electricity account and its posted September bill."""

import base64
import io
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from PIL import Image

from utility_billing.api import resident_v1 as api
from utility_billing.api.field_v1 import PhoneRefused
from utility_billing.utility_billing import (bill_print, complaints, licensing, notify, notify_engine, push, resident_notices, residents,
                                             servicereq)
from utility_billing.utility_billing import account
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, COMPLAINT_OFFICER, FIELD_STAFF, licence_modules

PIN = "4826"


def jpeg_b64():
	buf = io.BytesIO()
	Image.new("RGB", (16, 16), "white").save(buf, "JPEG")
	return base64.b64encode(buf.getvalue()).decode()


class UnitTestResidentRules(UnitTestCase):
	def test_the_house_code_is_eight_readable_characters_and_differs_by_bill(self):
		a, b = residents.house_code("BILL-A"), residents.house_code("BILL-B")
		self.assertRegex(a, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
		self.assertEqual(a, residents.house_code("BILL-A"))
		self.assertNotEqual(a, b)
		self.assertFalse(set(residents.clean_code(a)) & set("01OI"))
		self.assertEqual(residents.clean_code(" ab cd-ef 12 "), "ABCDEF12")

	def test_pins_are_kept_as_salted_hashes(self):
		h = residents.hash_pin(PIN)
		self.assertNotIn(PIN, h)
		self.assertTrue(residents.pin_fits(h, PIN))
		self.assertFalse(residents.pin_fits(h, "4827"))
		self.assertNotEqual(h, residents.hash_pin(PIN))
		for bad in ("12", "1234567", "abcd", "1111", "1234", "9876"):
			with self.subTest(pin=bad):
				self.assertRaises(frappe.ValidationError, residents.check_pin_form, bad)

	def test_the_app_channel_and_what_residents_may_turn_off(self):
		self.assertEqual(notify_engine.PUSH, "App")
		self.assertTrue(notify_engine.accepts("App", {"notify_app": 1, "app_installed": 1}))
		self.assertFalse(notify_engine.accepts("App", {"notify_app": 1, "app_installed": 0}))
		self.assertNotIn("outage.notice", resident_notices.MUTABLE)
		self.assertIn("reminder.due", resident_notices.MUTABLE)
		self.assertEqual(api.VERSION, "1.11.0")


class ResidentCase(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Property", self.prop, "block", "N")
		frappe.db.set_value("Consumer", frappe.db.get_value("Connection", self.conn, "consumer"), "mobile_no", "03001234567")
		# no quiet hours, so messages go whatever the time the tests run (they failed in the evening, 2026-12-04)
		frappe.db.set_value("Society", SOC, {"quiet_hours_start": "00:00:00", "quiet_hours_end": "00:00:00"})
		frappe.clear_document_cache("Society", SOC)
		licence_modules(licensing.RESIDENT_APP, licensing.COMPLAINTS)
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		for kind, what in (("device", "PHONE-R1"), ("device", "PHONE-R2"), ("device", "PHONE-R3"), ("pin", "03001112233"), ("account", self.ref)):
			residents.clear_tries(kind, what)
		self.bill_name = self.bill(self.september_posted_with_arrears()).name
		self.code = residents.house_code(self.bill_name)

	@property
	def ref(self):
		return frappe.db.get_value("Connection", self.conn, "reference_no")

	def guest(self, fn, **kw):
		frappe.set_user("Guest")
		try:
			return fn(**kw)
		finally:
			frappe.set_user("Administrator")

	def sign_up(self, device="PHONE-R1", mobile="03001112233", pin=PIN, code=None):
		return self.guest(api.link_with_code, reference_no=self.ref, house_code=code or self.code, device_id=device, full_name="Ayesha Khan",
		                  mobile_no=mobile, pin=pin, agreed=1, device_name="Test phone", platform="android")

	def call(self, fn, token, **kw):
		frappe.set_user("Guest")
		try:
			return fn(resident_token=token, **kw)
		finally:
			frappe.set_user("Administrator")


class IntegrationTestSignIn(ResidentCase):
	def test_the_bills_code_links_the_house_and_wrong_codes_lock(self):
		self.assertRaises(residents.Refused, self.guest, api.link_with_code, reference_no="1999999990", house_code=self.code, device_id="PHONE-R1")
		frappe.clear_messages()
		self.assertRaises(residents.Refused, self.sign_up, code="ZZZZ-ZZZZ")
		# the reason goes in the reply's messages, so it reaches the app on a served site too (found by QA-117)
		self.assertTrue(any("doesn't match" in str(m) for m in frappe.local.message_log))
		residents.clear_tries("device", "PHONE-R1")
		residents.clear_tries("account", self.ref)
		for _i in range(residents.MAX_TRIES):
			self.assertRaises(residents.Refused, self.sign_up, code="ZZZZ-ZZZZ")
		with self.assertRaises(residents.Refused) as locked:
			self.sign_up()  # the right code, but locked for now
		self.assertIn("Too many wrong tries", str(locked.exception))
		residents.clear_tries("device", "PHONE-R1")
		residents.clear_tries("account", self.ref)
		self.assertRaises(frappe.ValidationError, self.guest, api.link_with_code, reference_no=self.ref, house_code=self.code, device_id="PHONE-R1",
		                  full_name="Ayesha", mobile_no="03001112233", pin=PIN)  # not agreed to what the app collects (SEC-08)
		out = self.sign_up(code=self.code.lower().replace("-", " "))  # typed loosely
		self.assertTrue(out["token"].startswith("res_"))
		(house,) = out["houses"]
		self.assertEqual((house["house_no"], house["status"], house["society"]), ("N 2308", "Linked", SOC))
		r = frappe.get_doc("Resident", out["resident"]["id"])
		self.assertEqual((r.full_name, r.mobile_no, r.status, bool(r.consent_on)), ("Ayesha Khan", "03001112233", "Active", True))
		self.assertNotIn(PIN, r.pin_hash)
		self.assertFalse(frappe.db.exists("Resident Phone", {"token_hash": out["token"]}))  # only the token's hash is kept

	def test_a_new_phone_finds_the_account_by_mobile_and_pin_and_a_forgotten_pin_is_replaced_with_the_bill(self):
		first = self.sign_up()
		again = self.sign_up(device="PHONE-R2")
		self.assertEqual(again["resident"]["id"], first["resident"]["id"])
		self.assertTrue(frappe.db.exists("Resident Notice", {"resident": first["resident"]["id"], "title": "Signed in on a new phone"}))
		# a forgotten PIN: the bill's code for a house already on the account sets the new one
		third = self.sign_up(device="PHONE-R3", pin="7391")
		self.assertEqual(third["resident"]["id"], first["resident"]["id"])
		self.assertTrue(residents.pin_fits(frappe.db.get_value("Resident", first["resident"]["id"], "pin_hash"), "7391"))

	def test_signing_in_again_with_the_mobile_or_the_reference_and_the_pin(self):
		first = self.sign_up()
		rid = first["resident"]["id"]
		self.call(api.sign_out, first["token"])
		for login in ("0300-111-2233", "92 300 1112233", self.ref):  # the mobile however typed, or the house's reference number
			with self.subTest(login=login):
				out = self.guest(api.sign_in, login=login, pin=PIN, device_id="PHONE-R1", platform="android")
				self.assertEqual(out["resident"]["id"], rid)
				self.assertTrue(out["token"].startswith("res_"))
				self.assertEqual([h["status"] for h in out["houses"]], ["Linked"])
		# the same phone signing in again is not a new phone; another phone is, and the account's phones are told
		self.assertEqual(frappe.db.count("Resident Notice", {"resident": rid, "title": "Signed in on a new phone"}), 0)
		self.guest(api.sign_in, login="03001112233", pin=PIN, device_id="PHONE-R2")
		self.assertEqual(frappe.db.count("Resident Notice", {"resident": rid, "title": "Signed in on a new phone"}), 1)
		self.assertEqual(frappe.db.count("Resident Phone", {"resident": rid, "status": "Active"}), 2)
		self.assertRaises(frappe.ValidationError, self.guest, api.sign_in, login="", pin=PIN, device_id="PHONE-R3")
		self.assertRaises(frappe.ValidationError, self.guest, api.sign_in, login="03001112233", pin="", device_id="PHONE-R3")

	def test_a_wrong_pin_locks_the_login_and_the_phone_and_says_nothing_of_the_account(self):
		self.sign_up()
		frappe.clear_messages()
		self.assertRaises(residents.Refused, self.guest, api.sign_in, login="03009998877", pin=PIN, device_id="PHONE-R2")  # no such account
		self.assertTrue(any("don't match an app account" in str(m) for m in frappe.local.message_log))
		residents.clear_tries("pin", "03009998877")
		residents.clear_tries("device", "PHONE-R2")
		for _i in range(residents.MAX_TRIES):
			self.assertRaises(residents.Refused, self.guest, api.sign_in, login="03001112233", pin="7391", device_id="PHONE-R2")
		with self.assertRaises(residents.Refused) as locked:
			self.guest(api.sign_in, login="03001112233", pin=PIN, device_id="PHONE-R3")  # the right PIN, from another phone: the login is locked
		self.assertIn("Too many wrong tries", str(locked.exception))
		self.assertRaises(residents.Refused, self.guest, api.sign_in, login=self.ref, pin=PIN, device_id="PHONE-R2")  # and that phone is
		residents.clear_tries("pin", "03001112233")
		residents.clear_tries("device", "PHONE-R2")

	def test_a_blocked_or_deleted_account_cant_sign_in_and_one_reference_serves_several_residents(self):
		first = self.sign_up()
		other = self.sign_up(device="PHONE-R2", mobile="03004445566", pin="5917")
		self.assertNotEqual(other["resident"]["id"], first["resident"]["id"])
		self.addCleanup(residents.clear_tries, "pin", self.ref)
		self.assertEqual(self.guest(api.sign_in, login=self.ref, pin="5917", device_id="PHONE-R3")["resident"]["id"], other["resident"]["id"])
		self.assertEqual(self.guest(api.sign_in, login=self.ref, pin=PIN, device_id="PHONE-R3")["resident"]["id"], first["resident"]["id"])
		residents.block_resident(first["resident"]["id"])
		self.assertRaises(PhoneRefused, self.guest, api.sign_in, login="03001112233", pin=PIN, device_id="PHONE-R3")
		self.call(api.delete_account, other["token"], pin="5917")
		self.assertRaises(residents.Refused, self.guest, api.sign_in, login=self.ref, pin="5917", device_id="PHONE-R3")

	def test_a_house_linked_again_sends_no_second_notice(self):
		out = self.sign_up()
		rid = out["resident"]["id"]
		self.assertEqual(frappe.db.count("Resident Notice", {"resident": rid, "title": "House linked"}), 1)
		self.call(api.link_with_code, out["token"], reference_no=self.ref, house_code=self.code, device_id="PHONE-R1")
		self.sign_up(device="PHONE-R2")
		self.assertEqual(frappe.db.count("Resident Notice", {"resident": rid, "title": "House linked"}), 1)

	def test_without_the_bill_the_desk_approves_or_refuses(self):
		out = self.guest(api.ask_desk, reference_no=self.ref, full_name="Bilal Ahmed", mobile_no="0300 999 8877", cnic_last4="4321", pin="5917",
		                 device_id="PHONE-R2", note="I am the tenant", agreed=1)
		(house,) = out["houses"]
		self.assertEqual(house["status"], "Pending")
		self.assertTrue(frappe.get_all("Notification Log", filters={"for_user": COMPLAINT_OFFICER, "document_name": house["id"]}))
		self.assertRaises(frappe.PermissionError, self.call, api.home, out["token"], house=self.prop)  # not linked yet
		frappe.set_user(FIELD_STAFF)
		self.assertRaises(frappe.PermissionError, residents.approve, house["id"])  # the desk's step
		frappe.set_user(COMPLAINT_OFFICER)
		self.assertRaises(frappe.ValidationError, residents.refuse, house["id"], "")
		residents.approve(house["id"], role="Owner")
		frappe.set_user("Administrator")
		h = frappe.get_doc("Resident House", house["id"])
		self.assertEqual((h.status, h.role, h.via, h.cnic_last4, h.decided_by), ("Linked", "Owner", "Desk", "4321", COMPLAINT_OFFICER))
		self.assertEqual(self.call(api.home, out["token"], house=self.prop)["accounts"][0]["account"], self.conn)
		# a form can't link or change a house
		h.status = "Refused"
		h.save()
		self.assertEqual(frappe.db.get_value("Resident House", h.name, "status"), "Linked")
		self.assertRaises(frappe.ValidationError, frappe.get_doc({"doctype": "Resident House", "resident": h.resident, "connection": self.conn}).insert)

	def test_a_new_holder_ends_the_previous_holders_links_but_not_an_owners(self):
		out = self.sign_up()
		other = self.guest(api.ask_desk, reference_no=self.ref, full_name="Owner Sahib", mobile_no="03007770000", cnic_last4="1111", pin="5917",
		                   device_id="PHONE-R2", agreed=1)
		frappe.set_user(COMPLAINT_OFFICER)
		residents.approve(other["houses"][0]["id"], role="Owner")
		frappe.set_user("Administrator")
		conn = frappe.get_doc("Connection", self.conn)
		conn.consumer = frappe.get_doc({"doctype": "Consumer", "consumer_name": "New Tenant"}).insert().name
		conn.save()
		self.assertEqual(frappe.db.get_value("Resident House", out["houses"][0]["id"], ["status", "ended_reason"]), ("Ended", "The account's holder changed"))
		self.assertEqual(frappe.db.get_value("Resident House", other["houses"][0]["id"], "status"), "Linked")
		self.assertRaises(frappe.PermissionError, self.call, api.home, out["token"], house=self.prop)

	def test_blocked_signed_out_deleted_and_no_module(self):
		out = self.sign_up()
		token = out["token"]
		self.call(api.houses, token)
		frappe.set_user(COMPLAINT_OFFICER)
		residents.block_phone(out["phone"])
		frappe.set_user("Administrator")
		self.assertRaises(PhoneRefused, self.call, api.houses, token)
		second = self.sign_up(device="PHONE-R2")
		self.call(api.sign_out, second["token"])
		self.assertRaises(PhoneRefused, self.call, api.houses, second["token"])
		third = self.sign_up(device="PHONE-R3")
		self.assertRaises(residents.Refused, self.call, api.delete_account, third["token"], pin="0000")
		self.call(api.delete_account, third["token"], pin=PIN)
		r = frappe.get_doc("Resident", third["resident"]["id"])
		self.assertEqual((r.status, r.full_name, r.mobile_no, r.pin_hash), ("Deleted", residents.FORMER, None, None))
		self.assertEqual(frappe.db.get_value("Resident House", {"resident": r.name}, "status"), "Ended")
		self.assertTrue(frappe.db.exists("Connection", self.conn))  # the house's billing is untouched
		# without the module the society's houses are refused, with the licence's reason
		fresh = self.sign_up(device="PHONE-R1", mobile="03005550000", pin="6082")
		licensing.store_ai_modules([{"module": licensing.COMPLAINTS, "plan": "Subscribed", "from_date": "2026-01-01"}], source="test")
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		with self.assertRaises(PhoneRefused) as refused:
			self.call(api.home, fresh["token"], house=self.prop)
		self.assertIn("Resident App", str(refused.exception))
		self.assertRaises(PhoneRefused, self.sign_up, device="PHONE-R2", mobile="03004440000", pin="6083")


class IntegrationTestSimplerSignIn(ResidentCase):
	"""v1.4.6 (user, 2026-12-05: "Yes, A, B and C"): the code is checked first, the name comes from the account, one QR signs in."""

	def test_the_code_is_checked_before_anything_is_typed(self):
		out = self.guest(api.check_code, reference_no=self.ref, house_code=self.code, device_id="PHONE-R1")
		prop = frappe.db.get_value("Property", self.prop, ["property_no", "block"], as_dict=True)
		holder = frappe.db.get_value("Consumer", frappe.db.get_value("Connection", self.conn, "consumer"), "consumer_name")
		self.assertEqual((out["house_no"], out["block"], out["house"]), (prop.property_no, "N", f"{prop.property_no}, N"))
		self.assertEqual((out["society"], out["account_holder"]), (SOC, holder))
		self.assertIn(frappe.db.get_value("Connection", self.conn, "utility"), out["accounts"])
		self.assertFalse({"mobile", "mobile_no", "balance", "amount", "cnic"} & set(out))  # only what the bill prints
		self.assertFalse(frappe.db.exists("Resident Phone", {"device_id": "PHONE-R1"}))  # nothing signed in yet
		# a wrong code: the same refusal as linking, and it counts towards the lock
		frappe.clear_messages()
		self.assertRaises(residents.Refused, self.guest, api.check_code, reference_no=self.ref, house_code="ZZZZ-ZZZZ", device_id="PHONE-R2")
		self.assertTrue(any("doesn't match" in str(m) for m in frappe.local.message_log))
		for _i in range(residents.MAX_TRIES - 1):
			self.assertRaises(residents.Refused, self.guest, api.check_code, reference_no=self.ref, house_code="ZZZZ-ZZZZ", device_id="PHONE-R2")
		self.assertRaises(residents.Refused, self.guest, api.check_code, reference_no=self.ref, house_code=self.code, device_id="PHONE-R2")
		residents.clear_tries("device", "PHONE-R2")
		residents.clear_tries("account", self.ref)

	def test_a_new_account_without_a_name_takes_the_account_holders(self):
		out = self.guest(api.link_with_code, reference_no=self.ref, house_code=self.code, device_id="PHONE-R3", pin=PIN, agreed=1,
		                 platform="android")
		holder = frappe.db.get_value("Consumer", frappe.db.get_value("Connection", self.conn, "consumer"), "consumer_name")
		self.assertEqual(out["resident"]["name"], holder)
		self.assertIsNone(out["resident"]["mobile"])

	def test_the_bill_carries_one_qr_with_the_reference_and_the_code(self):
		from urllib.parse import parse_qs, urlparse

		link = bill_print.app_signin_link(self.ref, self.code)
		u = urlparse(link)
		self.assertEqual((u.path, parse_qs(u.query)), ("/resident", {"ref": [self.ref], "code": [self.code]}))
		html = bill_print.document_html([self.bill_name], False)
		self.assertIn("Scan in Utility Smart", html)
		self.assertIn(self.code, html)
		self.assertTrue(bill_print.bill_context(frappe.get_doc("Utility Bill", self.bill_name))["app_qr"].startswith("data:image/png;base64,"))
		# the page a phone's own camera opens says to use the app, and shows neither the reference nor the code
		from frappe.website.serve import get_response

		frappe.set_user("Guest")
		try:
			frappe.local.form_dict = frappe._dict(ref=self.ref, code=self.code)
			page = get_response("resident").get_data(as_text=True)
		finally:
			frappe.set_user("Administrator")
		self.assertIn("Open Utility Smart on your phone", page)
		self.assertNotIn(self.code, page)


class IntegrationTestHouseAndBills(ResidentCase):
	def test_home_bills_pdf_receipts_and_paying(self):
		token = self.sign_up()["token"]
		home = self.call(api.home, token, house=self.prop)
		(acc,) = home["accounts"]
		bill = frappe.get_doc("Utility Bill", self.bill_name)
		self.assertEqual((acc["reference_no"], acc["bill"]["id"], acc["bill"]["payable_by_due_date"], acc["bill"]["paid"], acc["owed_now"]),
		                 (self.ref, bill.name, bill.payable_within_due, False, 1104))
		# v1.7: what is payable now (Rs 1,104 is left of the bill), not the bill's printed amount
		self.assertEqual((acc["bill"]["payable_today"], acc["due_now"]), (1104, {"amount": 1104, "why": "changed", "down_payment": 0}))
		self.assertGreater(bill_print.payable_on(bill), 1104)
		self.assertTrue(acc["last_payment"]["receipt"])
		self.assertEqual([b["id"] for b in self.call(api.bills, token, account=self.conn)["bills"]], [bill.name])
		pdf = base64.b64decode(self.call(api.bill_pdf, token, bill=bill.name)["content_b64"])
		self.assertTrue(pdf.startswith(b"%PDF"))
		# v1.7.9 (S1): the issued PDF is kept; the next opening returns it without making it again, and is still recorded
		with patch.object(bill_print, "pdf_of", side_effect=AssertionError("made again")):
			self.assertEqual(base64.b64decode(self.call(api.bill_pdf, token, bill=bill.name)["content_b64"]), pdf)
		# a change to the bill makes a new one
		frappe.db.set_value("Utility Bill", bill.name, "modified", frappe.utils.add_to_date(bill.modified, seconds=5), update_modified=False)
		with patch.object(bill_print, "pdf_of", return_value=b"%PDF-new") as made:
			self.assertEqual(base64.b64decode(self.call(api.bill_pdf, token, bill=bill.name)["content_b64"]), b"%PDF-new")
		made.assert_called_once()
		(rec,) = self.call(api.receipts, token, account=self.conn)["receipts"]
		self.assertTrue(base64.b64decode(self.call(api.receipt_pdf, token, receipt=rec["id"])["content_b64"]).startswith(b"%PDF"))
		pay = self.call(api.pay_info, token, bill=bill.name)
		self.assertEqual((pay["reference_no"], pay["qr"], pay["amount_today"], pay["down_payment"]), (self.ref, self.ref, 1104, 0))
		# another house's bill and account are refused (SEC-01)
		other = frappe.get_doc({"doctype": "Connection", "society": SOC, "consumer": frappe.get_doc({"doctype": "Consumer", "consumer_name": "Neighbour"}).insert().name,
		                        "property": frappe.get_doc({"doctype": "Property", "society": SOC, "property_no": "N 2309"}).insert().name,
		                        "utility": "Electricity", "consumer_category": self.cat, "status": "Applied"}).insert()
		self.assertRaises(frappe.PermissionError, self.call, api.bills, token, account=other.name)
		self.assertRaises(frappe.PermissionError, self.call, api.home, token, house=other.property)
		self.assertEqual(self.call(api.outages, token, house=self.prop), {"outages": []})
		self.assertEqual(self.call(api.contacts, token)["society"], SOC)
		frappe.db.set_value("Society", SOC, "logo", "/files/tst-logo.png")
		self.assertEqual(self.call(api.contacts, token)["logo"], "/files/tst-logo.png")  # a path: the app adds the address it reached

	def test_the_bill_prints_the_house_code_where_the_society_had_the_app_and_keeps_it(self):
		bill = frappe.get_doc("Utility Bill", self.bill_name)
		self.assertEqual(bill_print.app_code_of(bill), self.code)
		issued = bill_print.document_html([bill.name], False)
		self.assertIn(self.code, issued)
		# switching the module off later changes no issued bill: a reprint is the bill as issued (FS-RUN-09; found by the regression, QA-90)
		licensing.store_ai_modules([], source="test")
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		self.assertEqual(bill_print.app_code_of(bill), self.code)
		self.assertEqual(bill_print.document_html([bill.name], False), issued)
		# a bill made without the module (or before increment 91) prints none; a draft none
		self.assertIsNone(bill_print.app_code_of(bill, {"resident_app": False}))
		self.assertIsNone(bill_print.app_code_of(frappe._dict(name="X", docstatus=0, society=SOC)))


class IntegrationTestWithdrawalsFromTheApp(ResidentCase):
	"""v1.7.4 (API 1.8.0; user, 2026-12-07): "if a resident requests withdrawal from the app, System should auto withdraw remaining
	installment amount or deferred by court or society amount and the revised due amount should be available for payment on
	resident app and to all other payment channels". The plan's own case is in test_arrangements."""

	def test_a_resident_makes_an_amount_on_hold_payable_and_only_on_their_own_account(self):
		for code, name in (("RA-1200", "Customer receivables"), ("RA-1250", "Held receivables")):
			if not frappe.db.exists("Ledger Account", code):
				frappe.get_doc({"doctype": "Ledger Account", "account_code": code, "account_name": name, "account_type": "Receivable"}).insert()
		frappe.db.set_value("Society", SOC, {"receivables_account": "RA-1200", "held_receivables_account": "RA-1250"})
		frappe.clear_document_cache("Society", SOC)
		ha = frappe.get_doc({"doctype": "Held Amount", "connection": self.conn, "consumer_name": "Test consumer", "society": SOC, "status": "Held", "amount": 500,
		                     "held_on": "2026-10-01", "court_order": "EC 9/2026", "hold_type": "Society decision"}).insert()
		token = self.sign_up()["token"]
		before = self.call(api.installments, token, house=self.prop)["accounts"][0]
		self.assertEqual(([(h["id"], h["amount"], h["placed_by"], h["reference"]) for h in before["held"]], before["plan"]),
		                 ([(ha.name, 500, "Society decision", "EC 9/2026")], None))
		self.assertRaises(frappe.PermissionError, self.call, api.held_withdraw, token, house=self.prop, account="SOMEONE-ELSE", held=ha.name, app_id="APP-HELD-0001")
		self.assertRaises(frappe.ValidationError, self.call, api.held_withdraw, token, house=self.prop, account=self.conn, held=ha.name, amount=501, app_id="APP-HELD-0001")
		self.assertRaises(frappe.ValidationError, self.call, api.plan_withdraw, token, house=self.prop, account=self.conn, app_id="APP-PLAN-0001")  # no plan
		out = self.call(api.held_withdraw, token, house=self.prop, account=self.conn, held=ha.name, amount=200, app_id="APP-HELD-0002")
		self.assertEqual((out["withdrawn"], out["still_held"], out["payable"], [h["amount"] for h in out["held"]]), (200, 300, before["payable"] + 200, [300]))
		again = self.call(api.held_withdraw, token, house=self.prop, account=self.conn, held=ha.name, amount=200, app_id="APP-HELD-0002")
		self.assertEqual((again["withdrawal"], again["still_held"]), (out["withdrawal"], 300))  # sent twice, applied once
		w = frappe.get_doc("Withdraw Deferred Amount", out["withdrawal"])
		resident = frappe.db.get_value("Resident House", {"connection": self.conn, "status": "Linked"}, "resident")
		self.assertEqual((w.docstatus, w.workflow_state, w.source, w.resident, w.revised_bill), (1, "Approved", "App", resident, out["revised_bill"]))
		self.assertEqual(frappe.db.get_value("Utility Bill", w.revised_bill, ["revises", "payable_within_due", "court_held"]), (self.bill_name, out["payable"], 300))
		# the same figure on the app's home screen and for every channel
		self.assertEqual(self.call(api.home, token, house=self.prop)["accounts"][0]["due_now"]["amount"], out["payable"])
		self.assertEqual(account.payable_now(self.conn), out["payable"])


class IntegrationTestNotices(ResidentCase):
	def test_messages_reach_the_app_first_and_push_says_only_what_kind(self):
		out = self.sign_up()
		resident = out["resident"]["id"]
		self.call(api.register_push, out["token"], push_token="fcm-token-1", platform="android")
		# v1.4.5: an address belongs to one phone record; an older record holding it (the phone signed in as someone else) loses it
		older = frappe.copy_doc(frappe.get_doc("Resident Phone", {"push_token": "fcm-token-1"}))
		older.update({"device_id": "OLDER-PHONE", "token_hash": None})
		older.insert(ignore_permissions=True)
		self.call(api.register_push, out["token"], push_token="fcm-token-1", platform="android")
		self.assertIsNone(frappe.db.get_value("Resident Phone", older.name, "push_token"))
		self.assertEqual(frappe.db.count("Resident Phone", {"push_token": "fcm-token-1"}), 1)
		self.assertEqual(notify.consumer_of(self.conn).app_installed, 1)
		(name,) = notify.notify("payment.received", self.conn, {"amount": "100", "receipt": "R-1", "balance": "0"})
		log = frappe.get_doc("Message Log", name)
		self.assertEqual((log.channel, log.recipient), ("App", "Resident app"))
		self.assertEqual(notify.send_log(name), "Sent")
		n = frappe.get_doc("Resident Notice", {"resident": resident, "message_log": name})
		self.assertEqual((n.title, n.push_status, n.connection), ("Payment received", "Queued", self.conn))
		self.assertTrue(n.body.startswith("We received Rs 100"), n.body)  # no "Dear <account holder>": anyone linked may read it
		sent = []
		with patch.object(push, "send", side_effect=lambda token, title, body, data=None: sent.append((token, title, body)) or (push.SENT, "msg-1")):
			resident_notices.send_pushes()
		self.assertEqual(sent, [("fcm-token-1", "Payment received", resident_notices.PUSH_BODY)])  # NTF-04: no amount, no name
		self.assertEqual(frappe.db.get_value("Resident Notice", n.name, "push_status"), "Sent")
		# without a push key the notice is still in the app
		self.assertEqual(push.send("x", "t", "b")[0], push.NOT_SET_UP)
		# with a key: the message names the app's Android channel and carries the notice (v1.4.4)
		posted = []
		ok = type("R", (), {"status_code": 200, "text": "", "json": lambda self: {"name": "m1"}})()
		with patch.object(push, "service_account", return_value={"project_id": "p"}), patch.object(push, "access_token", return_value="a"), \
		     patch("requests.post", side_effect=lambda url, json=None, **k: posted.append(json) or ok):
			self.assertEqual(push.send("tok", "t", "b", {"notice": "N1"}), (push.SENT, "m1"))
		msg = posted[0]["message"]
		self.assertEqual((msg["android"]["notification"]["channel_id"], msg["data"]), ("default", {"notice": "N1"}))
		# an urgent message also goes by SMS (NTF-02)
		names = notify.notify("outage.notice", self.conn, {"message": "Supply off in block N"})
		self.assertEqual([frappe.db.get_value("Message Log", x, "channel") for x in names], ["App", "SMS"])
		# reminders turned off: no push, still in the list (NTF-05); an outage can't be turned off
		self.call(api.update_profile, out["token"], muted=["reminder.due", "outage.notice"])
		self.assertEqual(self.call(api.profile, out["token"])["muted"], ["reminder.due"])
		self.assertEqual(frappe.db.get_value("Resident Notice", resident_notices.notice(resident, "reminder.due", None, "Due soon"), "push_status"), "Turned off")
		listed = self.call(api.notices, out["token"])
		self.assertGreaterEqual(listed["unread"], 3)
		self.call(api.notice_read, out["token"], notice=listed["notices"][0]["id"])
		self.assertEqual(self.call(api.notices, out["token"])["unread"], listed["unread"] - 1)
		self.assertRaises(frappe.PermissionError, resident_notices.mark_read, "RES-NOT-ME", listed["notices"][0]["id"])

	def test_a_resident_without_the_app_still_gets_sms(self):
		(name,) = notify.notify("payment.received", self.conn, {"amount": "100", "receipt": "R-1", "balance": "0"})
		self.assertEqual(frappe.db.get_value("Message Log", name, "channel"), "SMS")

	def test_a_new_bill_reaches_the_app_and_its_opening_is_recorded(self):
		out = self.sign_up()
		link = "https://example.test/bill?token=SECRET-1"
		(name,) = notify.notify("bill.issued", self.conn, {"amount": "1", "amount_after_due": "2", "bill_month": "Sep", "due_date": "x", "link": link},
		                        reference=("Utility Bill", self.bill_name))
		# v1.7.3: the app opens the bill from the notice, so its text has no link and the token isn't shown on screen
		log = frappe.get_doc("Message Log", name)
		self.assertEqual(log.channel, "App")
		self.assertNotIn("SECRET-1", log.body)
		self.assertNotIn("Bill:", log.body)
		self.assertEqual(log.bill_link, link)
		# if the app can't take it, the SMS that follows still carries the link
		sms = frappe.get_doc("Message Log", notify._fallback(log))
		self.assertEqual(sms.channel, "SMS")
		self.assertTrue(sms.body.endswith(f"Bill: {link}"), sms.body)
		sms.delete(ignore_permissions=True)
		# the revised bill's notice too (found on staging, 2026-12-07)
		(rev,) = notify.notify("bill.revised", self.conn, {"amount": "5", "bill_month": "Sep", "due_date": "x", "link": link},
		                       reference=("Utility Bill", self.bill_name))
		self.assertNotIn("SECRET-1", frappe.db.get_value("Message Log", rev, "body"))
		frappe.delete_doc("Message Log", rev, ignore_permissions=True)
		notify.send_log(name)
		n = frappe.db.get_value("Resident Notice", {"resident": out["resident"]["id"], "reference_name": self.bill_name}, ["name", "read_on"], as_dict=True)
		self.assertIsNone(n.read_on)
		self.call(api.bill_pdf, out["token"], bill=self.bill_name)
		self.assertTrue(frappe.db.get_value("Resident Notice", n.name, "read_on"))
		self.assertEqual(frappe.db.get_value("Utility Bill", self.bill_name, "delivery_status"), "Sent by Message")


class IntegrationTestComplaintsAndServices(ResidentCase):
	def test_a_complaint_from_the_app_is_counted_once_followed_and_closed(self):
		complaints.create_starting_list(SOC)
		token = self.sign_up()["token"]
		deps = {d["name"]: d for d in self.call(api.complaint_types, token, house=self.prop)["departments"]}
		# v1.1 (found on staging): the starting list's order, "Other" last in every department
		self.assertEqual(deps["Electricity"]["types"][0]["name"], "Sparking, live wire or fire")
		for d in deps.values():
			self.assertEqual(d["types"][-1]["name"], complaints.OTHER, d["name"])
		# 1.11.0: "Other" asks for a description (and the server refuses it without one); no fault is known for the house
		last = deps["Electricity"]["types"][-1]
		self.assertEqual((last["needs_note"], deps["Electricity"]["types"][0]["needs_note"]), (True, False))
		self.assertIsNone(self.call(api.complaint_types, token, house=self.prop)["outage"])
		self.assertRaises(frappe.ValidationError, self.call, api.new_complaint, token, house=self.prop, complaint_type=last["id"], app_id="APP-CMP-0000")
		voltage = next(t["id"] for t in deps["Electricity"]["types"] if t["name"] == "Low or high voltage")
		c = self.call(api.new_complaint, token, house=self.prop, complaint_type=voltage, note="Lights dim", photo_b64=jpeg_b64(), app_id="APP-CMP-0001")
		again = self.call(api.new_complaint, token, house=self.prop, complaint_type=voltage, app_id="APP-CMP-0001")
		self.assertEqual((again["id"], again["duplicate"]), (c["id"], True))
		doc = frappe.get_doc("Complaint", c["id"])
		self.assertEqual((doc.source, doc.connection, doc.reporter_name, bool(doc.photo)), ("App", self.conn, "Ayesha Khan", True))
		self.assertEqual([x["id"] for x in self.call(api.complaints, token)["complaints"]], [c["id"]])
		frappe.set_user(COMPLAINT_OFFICER)
		complaints.resolve(c["id"], "Loose connection fixed.")
		frappe.set_user("Administrator")
		self.assertTrue(self.call(api.complaint, token, name=c["id"])["can_confirm"])
		self.assertEqual(self.call(api.not_fixed, token, name=c["id"], reason="Still dim")["status"], "Reopened")
		frappe.set_user(COMPLAINT_OFFICER)
		complaints.resolve(c["id"], "Transformer tap changed.")
		frappe.set_user("Administrator")
		done = self.call(api.confirm, token, name=c["id"], rating=5)
		self.assertEqual((done["status"], done["rating"]), ("Closed", 5))
		# v1.1 (user, 2026-12-04: "No, not after rating"): no "Not fixed" once the resident confirmed it; the office still can
		self.assertFalse(done["can_reopen"])
		self.assertRaises(api.R.Refused, self.call, api.not_fixed, token, name=c["id"], reason="Again")
		self.assertEqual(frappe.db.get_value("Complaint", c["id"], "status"), "Closed")
		# CMP-14: only the notes meant for the resident; no staff names (found in the app's emulator run)
		self.assertEqual({h["action"] for h in done["history"] if h["note"]} - complaints.PUBLIC_NOTES, set())
		self.assertIn("Loose connection fixed.", [h["note"] for h in done["history"]])
		# a common area needs where it is; its resident hears directly
		light = next(t["id"] for t in deps["Streets and Lighting"]["types"] if t["name"] == "Street light out")
		self.assertRaises(frappe.ValidationError, self.call, api.new_complaint, token, house=self.prop, complaint_type=light, common_area=1, app_id="APP-CMP-0002")
		street = self.call(api.new_complaint, token, house=self.prop, complaint_type=light, common_area=1, location_note="Park gate", app_id="APP-CMP-0003")
		self.assertIsNone(frappe.db.get_value("Complaint", street["id"], "connection"))
		self.assertTrue(frappe.db.exists("Resident Notice", {"reference_name": street["id"], "event": "complaint.updated"}))
		self.assertRaises(frappe.PermissionError, self.call, api.complaint, self.sign_up(device="PHONE-R2", mobile="03006660000", pin="6084")["token"], name="CMP-NOT-MINE")

	def test_a_service_request_from_the_app_with_documents_and_the_offices_question(self):
		servicereq.ensure_types(SOC)
		token = self.sign_up()["token"]
		offered = {s["kind"]: s for s in self.call(api.services, token, house=self.prop)["services"]}
		disc = offered["Disconnection"]
		sr = self.call(api.new_request, token, house=self.prop, request_type=disc["id"], note="Moving out", app_id="APP-SR-00001",
		               disconnection_reason="Consumer request", documents=[{"name": "CNIC copy", "photo_b64": jpeg_b64()}])
		self.assertEqual(self.call(api.new_request, token, house=self.prop, request_type=disc["id"], app_id="APP-SR-00001")["id"], sr["id"])
		doc = frappe.get_doc("Service Request", sr["id"])
		self.assertEqual((doc.resident is not None, doc.connection), (True, self.conn))
		self.assertTrue(any(d.file for d in doc.documents))
		frappe.set_user(BILLING_OFFICER)
		self.assertRaises(frappe.PermissionError, servicereq.ask_info, sr["id"], "x")  # not this step's role
		frappe.set_user(BILLING_MANAGER)
		servicereq.ask_info(sr["id"], "Send the latest paid bill.")
		frappe.set_user("Administrator")
		todo = self.call(api.request, token, name=sr["id"])["to_do"]
		self.assertIn({"kind": "answer", "question": "Send the latest paid bill."}, todo)
		self.call(api.answer_request, token, name=sr["id"], answer="Attached", documents=[{"name": "Paid bill", "photo_b64": jpeg_b64()}],
		          app_id="APP-ANS-00001")
		again = self.call(api.answer_request, token, name=sr["id"], answer="Attached again", app_id="APP-ANS-00001")
		self.assertTrue(again["duplicate"])  # sent again from the offline queue: counted once
		doc.reload()
		self.assertEqual((doc.info_requested, doc.info_answer), (0, "Attached"))
		self.assertTrue(frappe.get_all("Notification Log", filters={"for_user": BILLING_MANAGER, "document_name": sr["id"], "subject": ["like", "%answered%"]}))


class IntegrationTestDirectory(ResidentCase):
	def test_the_control_site_keeps_each_sites_societies_and_answers_the_search(self):
		self.assertEqual([e["society"] for e in licensing.directory_entries() if e["society"] == SOC], [SOC])
		client = frappe.get_doc({"doctype": "Licence Client", "client_name": "TST Directory Client", "status": "Active", "site_url": "https://soc.example.pk",
		                         "start_date": "2026-01-01", "rate_per_account": 1}).insert(ignore_permissions=True)
		licensing.keep_directory(client.name, [{"society": "SNO", "society_name": "Sui Gas Society", "site_url": "https://soc.example.pk"}, "junk"])
		licensing.keep_directory(client.name, [{"society": "SNO", "society_name": "Sui Northern Officers Society"}])  # replaces
		frappe.db.set_single_value("Licence Settings", "mode", licensing.CONTROL)
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		frappe.set_user("Guest")
		try:
			found = licensing.directory(q="northern")["societies"]
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(found, [{"society": "SNO", "society_name": "Sui Northern Officers Society", "address": None, "site_url": "https://soc.example.pk"}])
		frappe.db.set_value("Licence Client", client.name, "status", "Suspended")
		self.assertEqual(licensing.directory(q="northern")["societies"], [])


class IntegrationTestAppRequestsOfDecember4(ResidentCase):
	"""The server side of the resident app requests of 2026-12-04, decided by the user in the app's session."""

	def test_a_house_billed_together_shows_one_monthly_bill(self):
		"""User: "Most of the societies issue a single bill for all utilities ... it should be aligned with the society bill"."""
		from utility_billing.utility_billing import billaccounts

		token = self.sign_up()["token"]
		self.assertIsNone(self.call(api.home, token, house=self.prop)["combined"])  # billed separately: no monthly bill card
		consumer = frappe.db.get_value("Connection", self.conn, "consumer")
		ba = frappe.get_doc({"doctype": "Billing Account", "society": SOC, "consumer": consumer, "bill_mode": "One combined bill",
		                     "connections": [{"connection": self.conn}]}).insert()
		cb = billaccounts.refresh(ba.name, "2026-09-01")
		card = self.call(api.home, token, house=self.prop)["combined"]
		bill = frappe.get_doc("Utility Bill", self.bill_name)
		self.assertEqual((card["account"], card["reference_no"], card["bill"]["id"], card["bill"]["payable_by_due_date"], card["owed_now"]),
		                 (ba.name, ba.account_no, cb, bill.payable_within_due, 1104))
		self.assertEqual(card["lines"], [{"item": "Electricity", "item_ur": "بجلی", "amount": bill.payable_within_due}])  # v1.7.9: Urdu beside
		self.assertEqual([b["id"] for b in self.call(api.bills, token, account=ba.name)["bills"]], [cb])
		# its receipts too: those of its services (found missing in the app's retest)
		self.assertEqual([r["id"] for r in self.call(api.receipts, token, account=ba.name)["receipts"]],
		                 [r["id"] for r in self.call(api.receipts, token, account=self.conn)["receipts"]])
		self.assertTrue(self.call(api.receipts, token, account=ba.name)["receipts"])
		self.assertTrue(base64.b64decode(self.call(api.bill_pdf, token, bill=cb)["content_b64"]).startswith(b"%PDF"))
		pay = self.call(api.pay_info, token, bill=cb)
		self.assertEqual((pay["bill"], pay["reference_no"]), (cb, ba.account_no))
		other = self.sign_up(device="PHONE-R2", mobile="03008880000", pin="6085")  # the same house: allowed
		self.assertEqual(self.call(api.home, other["token"], house=self.prop)["combined"]["account"], ba.name)
		frappe.db.set_value("Resident House", {"resident": other["resident"]["id"]}, "status", "Ended")
		self.assertRaises(frappe.PermissionError, self.call, api.bill_pdf, other["token"], bill=cb)
		self.assertRaises(frappe.PermissionError, self.call, api.bills, other["token"], account=ba.name)

	def test_a_renumbered_house_shows_its_new_number(self):
		"""v1.1 (found on staging, 2026-12-04): the app shows the house's number and block as they are now, not as at linking."""
		token = self.sign_up()["token"]
		frappe.db.set_value("Property", self.prop, {"property_no": "12", "block": "C"})
		h = next(x for x in self.call(api.houses, token)["houses"] if x["house"] == self.prop)
		self.assertEqual((h["house_no"], h["block"]), ("12", "C"))

	def test_other_is_in_every_department_and_a_patch_adds_it(self):
		"""User: "Report a problem should have last option as 'Other' if there is no listed category relates to a problem"."""
		from utility_billing.patches.v0_1 import other_complaint_type

		complaints.create_starting_list(SOC)
		deps = frappe.get_all("Complaint Department", filters={"society": SOC}, pluck="name")
		for dep in deps:
			self.assertTrue(frappe.db.exists("Complaint Type", {"department": dep, "type_name": complaints.OTHER}), dep)
		# a department whose starting list had no "Other" of its own (Administration has one; the regression found the test read whichever
		# department came first, 2026-12-04)
		elec = frappe.db.get_value("Complaint Department", {"society": SOC, "department_name": "Electricity"}, "name")
		t = frappe.db.get_value("Complaint Type", {"department": elec, "type_name": complaints.OTHER}, ["priority", "common_area", "enabled"], as_dict=True)
		self.assertEqual((t.priority, t.common_area, t.enabled), ("Normal", 1, 1))
		frappe.db.delete("Complaint Type", {"department": elec, "type_name": complaints.OTHER})  # a list made before 2026-12-04
		other_complaint_type.execute()
		self.assertTrue(frappe.db.exists("Complaint Type", {"department": elec, "type_name": complaints.OTHER}))

	def test_service_requests_keep_the_few_details_as_data_and_load_paperwork_is_optional(self):
		"""User: "Keep all asking details for such service requests simple and to the point ... only mandatory details"."""
		from utility_billing.patches.v0_1 import load_details_optional

		servicereq.ensure_types(SOC)
		token = self.sign_up()["token"]
		kinds = {s["kind"]: s for s in self.call(api.services, token, house=self.prop)["services"]}
		self.assertEqual(kinds["Load change"]["documents"], [{"name": "Load details", "required": 0}])
		owner = self.call(api.new_request, token, house=self.prop, request_type=kinds["Change of name or ownership"]["id"], app_id="APP-SR-OWN-01",
		                  new_holder_name="Bilal Ahmed", new_holder_cnic="35202-1234567-1", note="New owner's phone: 0300")
		doc = frappe.get_doc("Service Request", owner["id"])
		self.assertEqual((doc.new_holder_name, doc.new_holder_cnic, doc.new_consumer), ("Bilal Ahmed", "35202-1234567-1", None))  # the office adds the consumer
		self.assertRaises(frappe.ValidationError, servicereq.change_holder, frappe.get_doc("Connection", self.conn), doc.new_consumer, "2026-12-04", "Owner")
		# a change of category: the resident gives the new use; the office sets the tariff category and date before approving
		cat = self.call(api.new_request, token, house=self.prop, request_type=kinds["Change of category"]["id"], app_id="APP-SR-CAT-01", new_use="Shop",
		                documents=[{"name": "Proof of new use", "photo_b64": jpeg_b64()}])
		cat_doc = frappe.get_doc("Service Request", cat["id"])
		self.assertEqual((cat_doc.new_use, cat_doc.new_category), ("Shop", None))
		from utility_billing.utility_billing.doctype.service_request.service_request import missing

		self.assertEqual(missing(cat_doc), [])
		self.assertEqual(set(missing(cat_doc, at_approval=True)), {"new_category", "effective_date"})
		by_role = {"Billing Officer": BILLING_OFFICER, "Billing Manager": BILLING_MANAGER}
		for _i in range(5):  # walk to the approval step, each step by its role
			cat_doc.reload()
			step = next(x for x in cat_doc.steps if x.idx == cat_doc.current_step)
			frappe.set_user(by_role.get(step.role, "Administrator"))
			try:
				if step.step_kind == "Approval":
					with self.assertRaises(frappe.ValidationError) as refused:
						servicereq.advance(cat_doc.name, step.idx, remarks="ok")
					self.assertIn("Fill in", str(refused.exception))
					break
				servicereq.advance(cat_doc.name, step.idx, remarks="ok")
			finally:
				frappe.set_user("Administrator")
		else:
			self.fail("no approval step")
		self.assertRaises(frappe.ValidationError, self.call, api.new_request, token, house=self.prop, request_type=kinds["Merge accounts"]["id"],
		                  app_id="APP-SR-MRG-01", merge_reference="1999999990")
		frappe.db.sql("""update `tabService Document Template` set mandatory = 1 where document_name = 'Load details' and parenttype = 'Service Request Type'""")
		load_details_optional.execute()
		self.assertEqual(frappe.db.get_value("Service Document Template", {"document_name": "Load details", "parent": kinds["Load change"]["id"]}, "mandatory"), 0)


class IntegrationTestMinimumAppVersion(IntegrationTestCase):
	"""M2 (v1.8.0): an app older than the server's oldest allowed version is told to update (426, UpdateRequired); a call without the
	header is never refused; society_info gives the minimum so the app can check it before signing in."""

	def setUp(self):
		frappe.db.set_single_value("Phone App Settings", "resident_min_app_version", "1.16")
		frappe.clear_document_cache("Phone App Settings", "Phone App Settings")
		self.addCleanup(frappe.clear_document_cache, "Phone App Settings", "Phone App Settings")

	def test_versions_compare_number_by_number(self):
		self.assertEqual(api._version("1.16"), (1, 16, 0))
		self.assertEqual(api._version("v1.16.2 (18)"), (1, 16, 2))
		self.assertLess(api._version("1.9"), api._version("1.16"))
		self.assertEqual(api._version(""), ())
		self.assertEqual(api.UpdateRequired.http_status_code, 426)

	def test_an_older_app_is_told_to_update(self):
		for old in ("1.15", "1.15.9", "1.9.0"):
			with self.assertRaises(api.UpdateRequired):
				api.check_version(old)
		for ok in ("1.16", "1.16.0", "1.17.1", "2.0", "", "unknown"):
			api.check_version(ok)  # nothing raised; no header or an unreadable one is never refused
		api.check_version()  # outside a request: nothing to compare
		self.assertEqual(api.society_info(device_id="PHONE-M2")["min_app_version"], "1.16")

	def test_no_minimum_allows_every_version(self):
		frappe.db.set_single_value("Phone App Settings", "resident_min_app_version", "")
		frappe.clear_document_cache("Phone App Settings", "Phone App Settings")
		api.check_version("0.1")
		self.assertIsNone(api.society_info(device_id="PHONE-M2")["min_app_version"])


class IntegrationTestPrivacyPage(ResidentCase):
	"""APP-19, M5 (v1.8.0): /resident-privacy is public, English then Urdu, the app's own text, with the offices of the societies that
	offer the resident app at the foot."""

	def test_the_policy_page_is_public_and_bilingual(self):
		from frappe.utils import set_request  # noqa: PLC0415
		from frappe.website.serve import get_response  # noqa: PLC0415

		from utility_billing.utility_billing import resident_policy  # noqa: PLC0415

		self.assertEqual(len(resident_policy.EN), len(resident_policy.UR))
		frappe.db.set_value("Society", SOC, "phone", "042-1111111")
		frappe.set_user("Guest")
		try:
			set_request(method="GET", path="resident-privacy")
			response = get_response()
		finally:
			frappe.set_user("Administrator")
			frappe.local.request = None
		self.assertEqual(response.status_code, 200)
		html = frappe.safe_decode(response.get_data())
		for title, _body in resident_policy.EN + resident_policy.UR:
			self.assertIn(frappe.utils.escape_html(title), html)
		self.assertIn('dir="rtl"', html)
		self.assertIn("Anthropic", html)
		self.assertIn(frappe.db.get_value("Society", SOC, "society_name"), html)
		self.assertIn("042-1111111", html)
