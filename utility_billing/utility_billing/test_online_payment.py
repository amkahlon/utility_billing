# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.6: online payment from the resident app (Customer Services spec PAY-01 to 10) and payment notifications from the other
digital channels (Raast, wallets, bank transfers). The provider is the Sandbox gateway; nothing leaves the machine.
On the billing test case: house N 2308 owes Rs 1,104 (the arrears its September bill carries)."""

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_to_date, now_datetime, nowdate

from utility_billing.api import notify_v1, pay_v1
from utility_billing.api import resident_v1 as api
from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import onlinepay
from utility_billing.utility_billing.test_api import integration_user
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_resident_app import ResidentCase
from utility_billing.utility_billing.testing import ACCOUNTS_OFFICER, BILLING_MANAGER

DUE = 1104
BANK_USER = "tst.raast.bank@example.com"


class UnitTestOnlinePaymentRules(UnitTestCase):
	def test_the_fee_is_the_societys_or_added_with_a_cap(self):
		gw = frappe._dict(fee_handling="The society", fee_percent=2, fee_fixed=10, fee_cap=0)
		self.assertEqual(onlinepay.fee_for(gw, 10000), 0)
		gw.fee_handling = onlinepay.ADDED_FEE
		self.assertEqual(onlinepay.fee_for(gw, 10000), 210)
		gw.fee_cap = 150
		self.assertEqual(onlinepay.fee_for(gw, 10000), 150)
		self.assertEqual(onlinepay.fee_for(gw, 1000), 30)

	def test_signatures_follow_the_fields_and_the_key(self):
		a = onlinepay.sign("key", {"order": "OP-1", "amount": "10.00", "signature": "x"})
		self.assertEqual(a, onlinepay.sign("key", {"amount": "10.00", "order": "OP-1"}))  # order of the fields doesn't matter; the signature isn't signed
		self.assertNotEqual(a, onlinepay.sign("key", {"order": "OP-1", "amount": "11.00"}))
		self.assertNotEqual(a, onlinepay.sign("other", {"order": "OP-1", "amount": "10.00"}))

	def test_every_provider_names_its_methods_and_wallets_post_as_wallet(self):
		self.assertEqual(set(onlinepay.PROVIDERS), set(frappe.get_meta("Payment Gateway").get_field("provider").options.split("\n")))
		self.assertEqual(set(onlinepay.METHOD_FIELDS), set(frappe.get_meta("Online Payment").get_field("method").options.split("\n")))
		modes = frappe.get_meta("Payment Receipt").get_field("mode").options.split("\n")
		self.assertTrue(set(onlinepay.RECEIPT_MODE.values()) <= set(modes) and "Raast" in modes)
		statuses = frappe.get_meta("Online Payment").get_field("status").options.split("\n")
		self.assertEqual(set(statuses), {onlinepay.STARTED, onlinepay.PAID, onlinepay.FAILED, onlinepay.CANCELLED, onlinepay.EXPIRED, onlinepay.HELD,
		                                 onlinepay.REFUNDED})

	def test_a_signed_form_provider_builds_and_reads_its_own_layout(self):
		class Gw(frappe._dict):
			def get_password(self, field, raise_exception=True):
				return {"secret_key": "salt", "merchant_password": "pw"}.get(field)

		gw = Gw(name="PGW-T", merchant_id="MC1", page_url="https://pay.example/page")
		pay = frappe._dict(name="OP-26-0000001", total=1234.5, reference_no="1000000016", method="JazzCash", expires_on=now_datetime())
		jazz = onlinepay.PROVIDERS["JazzCash"]
		go = jazz.start(gw, pay)
		self.assertEqual((go["url"], go["http"], go["fields"]["pp_Amount"], go["fields"]["pp_TxnRefNo"], go["fields"]["pp_Password"]),
		                 ("https://pay.example/page", "POST", "123450", "OP-26-0000001", "pw"))  # paisa
		back = {"pp_TxnRefNo": pay.name, "pp_Amount": "123450", "pp_ResponseCode": "000", "pp_RetreivalReferenceNo": "JC-77"}
		back["pp_SecureHash"] = jazz._hash(gw, back)
		self.assertEqual(jazz.read(gw, back), {"payment": pay.name, "provider_ref": "JC-77", "amount": 1234.5, "result": "paid", "message": ""})
		self.assertRaises(onlinepay.BadSignature, jazz.read, gw, dict(back, pp_Amount="100"))
		easy = onlinepay.PROVIDERS["Easypaisa"]
		back = {"orderRefNum": pay.name, "amount": "1234.50", "responseCode": "0002", "transactionRefNumber": "EP-1"}
		back["merchantHashedReq"] = easy._hash(gw, back)
		self.assertEqual(easy.read(gw, back)["result"], "cancelled")


class OnlinePaymentCase(ResidentCase):
	def setUp(self):
		super().setUp()
		create_default_reason_codes()
		frappe.db.set_value("Society", SOC, {"enable_online_payment": 1, "online_other_amount": 0, "online_minimum": 0})
		frappe.clear_document_cache("Society", SOC)
		self.gw = frappe.get_doc({"doctype": "Payment Gateway", "gateway_title": "TST Sandbox", "society": SOC, "provider": "Sandbox", "enabled": 1,
		                          "offer_card": 1, "offer_easypaisa": 1, "secret_key": "tst-secret-key"}).insert()
		self.token = self.sign_up()["token"]
		self.resident = frappe.db.get_value("Resident Phone", {"device_id": "PHONE-R1"}, "resident")

	def society(self, **values):
		frappe.db.set_value("Society", SOC, values)
		frappe.clear_document_cache("Society", SOC)

	def start(self, **kw):
		return self.call(api.pay_start, self.token, **{"bill": self.bill_name, "method": "Card", **kw})

	def provider_says(self, payment, result, **kw):
		pay = frappe.get_doc("Online Payment", payment)
		data = onlinepay.PROVIDERS["Sandbox"].confirmation(frappe.get_doc("Payment Gateway", pay.gateway), pay, result, **kw)
		return self.guest(pay_v1.notify, gateway=pay.gateway, **data)

	def owed(self):
		return frappe.db.get_value("Customer Ledger Entry", {"connection": self.conn}, "balance", order_by="creation desc, name desc")


class IntegrationTestOnlinePayment(OnlinePaymentCase):
	def test_the_options_show_the_methods_the_amount_and_the_fee(self):
		o = self.call(api.pay_options, self.token, bill=self.bill_name)
		self.assertEqual((o["on"], o["amount_due"], o["reference_no"], o["other_amount"]), (True, DUE, self.ref, False))
		self.assertEqual({m["method"]: (m["fee"], m["fee_added"], m["test"]) for m in o["methods"]}, {"Card": (0, False, True), "Easypaisa": (0, False, True)})
		frappe.db.set_value("Payment Gateway", self.gw.name, {"fee_handling": onlinepay.ADDED_FEE, "fee_percent": 1.5, "fee_cap": 10})
		frappe.clear_document_cache("Payment Gateway", self.gw.name)
		o = self.call(api.pay_options, self.token, bill=self.bill_name)
		self.assertEqual(o["methods"][0]["fee"], 10)  # 1.5% of 1,104 is 16.56, capped (PAY-08)
		self.society(enable_online_payment=0)
		o = self.call(api.pay_options, self.token, bill=self.bill_name)
		self.assertEqual((o["on"], o["methods"]), (False, []))
		self.assertRaises(frappe.ValidationError, self.start)

	def test_a_confirmed_payment_becomes_a_receipt_once(self):
		s = self.start()
		self.assertEqual((s["status"], s["amount"], s["fee"], s["total"], s["http"]), ("Started", DUE, 0, DUE, "GET"))
		self.assertIn("/pay-sandbox?p=" + s["payment"], s["url"])
		st = self.call(api.pay_status, self.token, payment=s["payment"])
		self.assertTrue(st["in_process"] and not st["paid"])  # PAY-05: nothing counts until the provider confirms
		self.assertEqual(self.owed(), DUE)
		self.assertFalse(frappe.db.exists("Payment Receipt", {"connection": self.conn, "mode": "Card"}))
		self.assertEqual(self.provider_says(s["payment"], "paid")["status"], "Paid")
		pay = frappe.get_doc("Online Payment", s["payment"])
		r = frappe.get_doc("Payment Receipt", pay.receipt)
		self.assertEqual((r.docstatus, r.amount, r.mode, r.payment_channel, r.channel_txn_id, r.balance_after),
		                 (1, DUE, "Card", "Bank / Channel", f"SBX-{pay.name}", 0))  # PAY-06
		self.assertEqual(self.owed(), 0)
		self.assertEqual(self.provider_says(s["payment"], "paid")["status"], "Paid")  # PAY-07: the confirmation again
		self.assertEqual(frappe.db.count("Payment Receipt", {"connection": self.conn, "mode": "Card"}), 1)
		st = self.call(api.pay_status, self.token, payment=s["payment"])
		self.assertEqual((st["status"], st["paid"], st["in_process"], st["receipt"]), ("Paid", True, False, r.name))
		self.assertEqual([p["payment"] for p in self.call(api.pay_history, self.token)], [s["payment"]])
		self.assertIn(r.name, [x["id"] for x in self.call(api.receipts, self.token, account=self.conn)["receipts"]])
		self.assertRaises(frappe.ValidationError, self.start)  # nothing is due any more

	def test_a_wrong_signature_is_refused_and_changes_nothing(self):
		s = self.start()
		pay = frappe.get_doc("Online Payment", s["payment"])
		data = onlinepay.PROVIDERS["Sandbox"].confirmation(self.gw, pay, "paid")
		self.assertRaises(onlinepay.BadSignature, self.guest, pay_v1.notify, gateway=self.gw.name, **dict(data, amount="1.00"))
		self.assertRaises(onlinepay.BadSignature, self.guest, pay_v1.notify, gateway=self.gw.name, **dict(data, signature="0" * 64))
		self.assertRaises(onlinepay.BadSignature, self.guest, pay_v1.notify, gateway="PGW-none", **data)
		self.assertEqual((frappe.db.get_value("Online Payment", pay.name, "status"), self.owed()), ("Started", DUE))

	def test_failed_cancelled_and_expired_leave_the_bill_unpaid_and_tell_the_resident(self):
		a = self.start()
		self.assertEqual(self.provider_says(a["payment"], "failed")["status"], "Failed")
		b = self.start(method="Easypaisa")
		self.assertEqual(self.provider_says(b["payment"], "cancelled")["status"], "Cancelled")
		c = self.start()
		frappe.db.set_value("Online Payment", c["payment"], "expires_on", add_to_date(now_datetime(), minutes=-1))
		onlinepay.expire()
		st = self.call(api.pay_status, self.token, payment=c["payment"])
		self.assertEqual((st["status"], st["in_process"], st["paid"]), ("Expired", False, False))
		self.assertIn("still unpaid", st["message"])
		self.assertEqual(self.owed(), DUE)
		self.assertFalse(frappe.db.exists("Payment Receipt", {"connection": self.conn, "mode": ["in", ["Card", "Wallet"]]}))
		notices = frappe.get_all("Resident Notice", filters={"resident": self.resident, "event": "payment.failed"}, pluck="body")
		self.assertEqual(len(notices), 3)
		self.assertTrue(all("unpaid" in n for n in notices))
		# the provider confirms after all, late: the money came, so it posts
		self.assertEqual(self.provider_says(c["payment"], "paid")["status"], "Paid")
		self.assertEqual(self.owed(), 0)

	def test_a_new_try_closes_the_one_left_open_and_only_the_amount_due_is_taken(self):
		a = self.start()
		b = self.start()
		self.assertEqual(frappe.db.get_value("Online Payment", a["payment"], "status"), "Cancelled")
		self.assertEqual(frappe.db.get_value("Online Payment", b["payment"], "status"), "Started")
		self.assertRaises(frappe.ValidationError, self.start, amount=600)  # only the amount due (PAY-01)
		# v1.7 (user, 2026-12-06: "partial payment must not be allowed"): the old switch no longer opens another amount
		self.society(online_other_amount=1, online_minimum=500)
		self.assertRaises(frappe.ValidationError, self.start, amount=600)
		o = self.call(api.pay_options, self.token, bill=self.bill_name)
		self.assertEqual((o["amount_due"], o["other_amount"], o["minimum"], o["down_payment"]), (DUE, False, 0, 0))
		self.assertEqual(self.start(amount=DUE)["amount"], DUE)  # the amount due, sent or not
		self.assertRaises(frappe.ValidationError, self.start, method="JazzCash")  # not offered by this society

	def test_a_convenience_fee_is_charged_on_top_and_never_credited(self):
		frappe.db.set_value("Payment Gateway", self.gw.name, {"fee_handling": onlinepay.ADDED_FEE, "fee_percent": 1, "fee_fixed": 5})
		frappe.clear_document_cache("Payment Gateway", self.gw.name)
		s = self.start()
		self.assertEqual((s["amount"], s["fee"], s["total"]), (DUE, 16.04, DUE + 16.04))
		self.provider_says(s["payment"], "paid")
		pay = frappe.get_doc("Online Payment", s["payment"])
		self.assertEqual((pay.status, frappe.db.get_value("Payment Receipt", pay.receipt, "amount"), self.owed()), ("Paid", DUE, 0))

	def test_money_that_cannot_be_posted_is_held_in_suspense(self):
		s = self.start()
		self.assertEqual(self.provider_says(s["payment"], "paid", amount=900)["status"], "Held")  # the provider took another amount
		pay = frappe.get_doc("Online Payment", s["payment"])
		sus = frappe.get_doc("Suspense Payment", pay.suspense)
		self.assertEqual((sus.amount, sus.status, sus.mode, sus.society, sus.channel_txn_id), (900, "Held", "Card", SOC, f"SBX-{pay.name}"))
		self.assertEqual(self.owed(), DUE)
		st = self.call(api.pay_status, self.token, payment=s["payment"])
		self.assertTrue(st["paid"] and "office" in st["message"])
		self.assertEqual(self.provider_says(s["payment"], "paid", amount=900)["status"], "Held")
		self.assertEqual(frappe.db.count("Suspense Payment", {"channel_txn_id": f"SBX-{pay.name}"}), 1)

	def test_a_refund_reverses_the_receipt_with_a_reason(self):
		s = self.start()
		self.provider_says(s["payment"], "paid")
		frappe.set_user(ACCOUNTS_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, onlinepay.refund, s["payment"], "WRONG-AMT", "Paid twice by mistake")
		finally:
			frappe.set_user("Administrator")
		frappe.set_user(BILLING_MANAGER)
		try:
			self.assertRaises(frappe.ValidationError, onlinepay.refund, s["payment"], "WRONG-AMT", "")
			out = onlinepay.refund(s["payment"], "WRONG-AMT", "Paid twice by mistake")
		finally:
			frappe.set_user("Administrator")
		pay = frappe.get_doc("Online Payment", s["payment"])
		self.assertEqual((out["status"], pay.refund_ref, pay.refunded_by, pay.refund_reason), ("Refunded", f"SBX-RF-{pay.name}", BILLING_MANAGER, "WRONG-AMT"))
		self.assertEqual((frappe.db.get_value("Payment Receipt", pay.receipt, "docstatus"), self.owed()), (2, DUE))
		frappe.set_user(BILLING_MANAGER)
		try:
			self.assertRaises(frappe.ValidationError, onlinepay.refund, s["payment"], "WRONG-AMT", "again")
		finally:
			frappe.set_user("Administrator")

	def test_a_resident_pays_only_their_own_bills_and_sees_only_their_own_payments(self):
		s = self.start()
		other = self.guest(api.link_with_code, reference_no=self.ref, house_code=self.code, device_id="PHONE-R2", full_name="Bilal Ahmed",
		                   mobile_no="03004445566", pin="5917", agreed=1, device_name="Other phone", platform="android")
		self.assertRaises(frappe.PermissionError, self.call, api.pay_status, other["token"], payment=s["payment"])
		self.assertEqual(self.call(api.pay_history, other["token"]), [])
		self.assertRaises(frappe.PermissionError, self.call, api.pay_options, self.token, bill="NO-SUCH-BILL")

	def test_one_address_opens_every_provider_and_the_relay_page_sends_the_form(self):
		# v1.6.1: a phone app's browser tab can open an address but can't send a form
		s = self.start()
		self.assertEqual((s["http"], s["open_url"]), ("GET", s["url"]))  # the Sandbox page is a plain address already
		self.assertIsNone(onlinepay.relay(s["payment"], onlinepay.go_key(self.gw, s["payment"])))  # nothing to relay
		jazz = frappe.get_doc({"doctype": "Payment Gateway", "gateway_title": "TST Jazz", "society": SOC, "provider": "JazzCash", "enabled": 1,
		                       "offer_jazzcash": 1, "secret_key": "tst-jazz-salt", "merchant_password": "tst-pw", "merchant_id": "MC1",
		                       "page_url": "https://pay.example/page"}).insert()
		s = self.start(method="JazzCash")
		key = onlinepay.go_key(jazz, s["payment"])
		self.assertEqual((s["http"], s["url"]), ("POST", "https://pay.example/page"))
		self.assertTrue(s["open_url"].endswith(f"/pay-go?p={s['payment']}&k={key}"), s["open_url"])
		self.assertNotIn(self.token, s["open_url"])  # never the resident's sign-in
		self.assertEqual(len(key), 40)
		go = onlinepay.relay(s["payment"], key)
		self.assertEqual((go["url"], go["fields"], go["society"], go["total"], go["method"]), (s["url"], s["fields"], SOC, DUE, "JazzCash"))
		# a wrong key, another payment's key, another gateway's key: nothing
		for bad in ("", "0" * 40, onlinepay.go_key(jazz, "OP-NONE"), onlinepay.go_key(self.gw, s["payment"])):
			self.assertIsNone(onlinepay.relay(s["payment"], bad))
		self.assertIsNone(onlinepay.relay("OP-NONE", key))
		# the page itself, to a guest: the society, the amount, the form with every field, and the provider never gets this address
		html = self.relay_page(s["payment"], key)
		self.assertIn('<form id="go" method="POST" action="https://pay.example/page">', html)
		for name in s["fields"]:  # (the return address and so the hash follow the address the page is asked on)
			self.assertIn(f'<input type="hidden" name="{name}" value="', html)
		for name in ("pp_TxnRefNo", "pp_Amount", "pp_MerchantID", "pp_BillReference"):
			self.assertIn(f'<input type="hidden" name="{name}" value="{s["fields"][name]}">', html)
		self.assertIn(frappe.db.get_value("Society", SOC, "society_name"), html)
		self.assertIn('<meta name="referrer" content="no-referrer">', html)
		self.assertIn("softverx-logo.png", html)
		for word in ("frappe", "erpnext"):
			self.assertNotIn(word, html.lower())
		self.assertNotIn("<form", self.relay_page(s["payment"], "0" * 40))
		# once the payment is no longer open the address is dead: past its time, then closed
		frappe.db.set_value("Online Payment", s["payment"], "expires_on", add_to_date(now_datetime(), minutes=-1))
		self.assertIsNone(onlinepay.relay(s["payment"], key))
		frappe.db.set_value("Online Payment", s["payment"], {"expires_on": add_to_date(now_datetime(), minutes=10), "status": onlinepay.CANCELLED})
		self.assertIsNone(onlinepay.relay(s["payment"], key))
		self.assertNotIn("<form", self.relay_page(s["payment"], key))

	def relay_page(self, payment, key):
		from frappe.utils import set_request  # noqa: PLC0415
		from frappe.website.serve import get_response  # noqa: PLC0415

		frappe.set_user("Guest")
		try:
			set_request(method="GET", path="pay-go", query_string={"p": payment, "k": key})
			frappe.local.form_dict = frappe._dict(p=payment, k=key)
			response = get_response()
		finally:
			frappe.set_user("Administrator")
			frappe.local.form_dict = frappe._dict()
		self.assertEqual(response.status_code, 200)
		return frappe.safe_decode(response.get_data())

	def test_the_payment_page_sends_the_app_back_only_to_its_own_link(self):
		# v1.7.9, D16: the app sends app_return; the page sends the phone to umsresident://payment/<payment> once the payment ends
		s = self.start(app_return="umsresident://payment")
		back = f"umsresident://payment/{s['payment']}"
		self.assertEqual(frappe.db.get_value("Online Payment", s["payment"], "app_return"), onlinepay.APP_RETURN)
		html = self.sandbox_page(s["url"])
		self.assertIn(f'href="{back}"', html)
		self.assertIn(f"window.location.href = {frappe.as_json(back)}", html)
		self.assertNotIn("You can go back to the app now.", html)
		# a provider's own page brings the browser back to notify: a browser of the app goes back to the app, a server call gets JSON
		self.assertIsNone(self.provider_returns(s["payment"], "paid", accept="text/html"))
		self.assertEqual((frappe.local.response.get("type"), frappe.local.response.get("location")), ("redirect", back))
		frappe.local.response = frappe._dict()
		self.assertEqual(self.provider_returns(s["payment"], "paid", accept="application/json")["status"], "Paid")
		# anything else is never stored: no open redirect; older apps and the portal keep the page as it was
		for other in ("https://evil.example/x", "umsresident://paymentx", "javascript:alert(1)", None):
			self.assertIsNone(onlinepay.app_return_of(other))
		self.assertEqual(onlinepay.app_return_of("umsresident://payment/OP-1"), onlinepay.APP_RETURN)

	def test_a_page_without_app_return_stays_as_it_was(self):
		s = self.start(app_return="https://evil.example/")
		self.assertIsNone(frappe.db.get_value("Online Payment", s["payment"], "app_return"))
		html = self.sandbox_page(s["url"])
		self.assertIn("You can go back to the app now.", html)
		self.assertNotIn("umsresident://", html)
		self.assertNotIn("evil.example", html)
		self.assertEqual(self.provider_returns(s["payment"], "paid", accept="text/html")["status"], "Paid")

	def provider_returns(self, payment, result, accept):
		from frappe.utils import set_request  # noqa: PLC0415

		pay = frappe.get_doc("Online Payment", payment)
		data = onlinepay.PROVIDERS["Sandbox"].confirmation(frappe.get_doc("Payment Gateway", pay.gateway), pay, result)
		set_request(method="GET", path="api/method/utility_billing.api.pay_v1.notify", headers={"Accept": accept})
		try:
			return self.guest(pay_v1.notify, gateway=pay.gateway, **data)
		finally:
			frappe.local.request = None

	def sandbox_page(self, url):
		from urllib.parse import parse_qs, urlparse  # noqa: PLC0415

		from frappe.utils import set_request  # noqa: PLC0415
		from frappe.website.serve import get_response  # noqa: PLC0415

		q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
		frappe.set_user("Guest")
		try:
			set_request(method="GET", path="pay-sandbox", query_string=q)
			frappe.local.form_dict = frappe._dict(q)
			response = get_response()
		finally:
			frappe.set_user("Administrator")
			frappe.local.form_dict = frappe._dict()
			frappe.local.request = None
		self.assertEqual(response.status_code, 200)
		return frappe.safe_decode(response.get_data())

	def test_a_gateway_needs_its_key_and_one_gateway_takes_a_method(self):
		make = lambda **kw: frappe.get_doc({"doctype": "Payment Gateway", "gateway_title": "TST 2", "society": SOC, "provider": "JazzCash", **kw})  # noqa: E731
		self.assertRaises(frappe.ValidationError, make(enabled=1, offer_jazzcash=1, merchant_id="M", page_url="https://x.example").insert)  # no key
		self.assertRaises(frappe.ValidationError, make(enabled=1, offer_card=1, secret_key="k", merchant_id="M", page_url="https://x.example").insert)
		self.assertRaises(frappe.ValidationError, make(enabled=1, offer_jazzcash=1, secret_key="k").insert)  # no merchant ID or page
		g = make(enabled=1, offer_jazzcash=1, secret_key="k", merchant_id="M", page_url="https://x.example").insert()
		self.assertIn("pay_v1.notify?gateway=" + g.name, g.notify_url)
		self.assertNotEqual(frappe.db.get_value("Payment Gateway", g.name, "secret_key"), "k")  # stored encrypted
		self.assertRaises(frappe.ValidationError, frappe.get_doc({"doctype": "Payment Gateway", "gateway_title": "TST 3", "society": SOC, "provider": "Sandbox",
		                                                          "enabled": 1, "offer_card": 1, "secret_key": "k"}).insert)  # cards already taken
		self.assertEqual(set(onlinepay.gateways(SOC)), {"Card", "Easypaisa", "JazzCash"})
		self.provider_says(self.start()["payment"], "paid")
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Payment Gateway", self.gw.name)


class IntegrationTestPaymentNotifications(OnlinePaymentCase):
	def setUp(self):
		super().setUp()
		self.client = frappe.get_doc({"doctype": "API Client", "client_name": "TST Raast Bank", "user": integration_user(BANK_USER), "enabled": 1,
		                              "rate_limit": 100, "channel": "Raast", "payment_mode": "Raast", "scope_payment_write": 1,
		                              "societies": [{"society": SOC}]}).insert()

	def bank(self, fn, **kw):
		frappe.set_user(BANK_USER)
		try:
			return fn(**kw)
		finally:
			frappe.set_user("Administrator")

	def test_a_known_reference_posts_at_once_for_whatever_was_paid(self):
		out = self.bank(notify_v1.payment_notification, transaction_id="RAAST-0001", amount=1000, reference_no=self.ref, payer_name="AYESHA KHAN")
		self.assertEqual((out["status"], out["amount"], out["balance_after"]), ("posted", 1000, DUE - 1000))
		r = frappe.get_doc("Payment Receipt", out["receipt"])
		self.assertEqual((r.mode, r.channel_txn_id, r.docstatus, str(r.payment_date)), ("Raast", "RAAST-0001", 1, nowdate()))
		again = self.bank(notify_v1.payment_notification, transaction_id="RAAST-0001", amount=1000, reference_no=self.ref)
		self.assertEqual((again["status"], again["receipt"]), ("duplicate", r.name))
		self.assertEqual(frappe.db.count("Payment Receipt", {"channel_txn_id": "RAAST-0001"}), 1)
		self.assertEqual(self.bank(notify_v1.payment_status, transaction_id="RAAST-0001")["status"], "posted")
		self.assertEqual(self.bank(notify_v1.payment_status, transaction_id="RAAST-none")["status"], "not_found")

	def test_an_unknown_reference_is_held_never_refused(self):
		out = self.bank(notify_v1.payment_notification, transaction_id="RAAST-0002", amount=4500, reference_no="1999999990", payer_name="SOMEONE",
		                payer_account="****1234")
		self.assertEqual(out["status"], "held")
		s = frappe.get_doc("Suspense Payment", out["suspense"])
		self.assertEqual((s.amount, s.status, s.mode, s.society, s.channel_txn_id), (4500, "Held", "Raast", SOC, "RAAST-0002"))
		self.assertIn("1999999990", s.reference_text)
		none = self.bank(notify_v1.payment_notification, transaction_id="RAAST-0003", amount=100)
		self.assertEqual(none["status"], "held")
		self.assertEqual(self.bank(notify_v1.payment_notification, transaction_id="RAAST-0002", amount=4500)["status"], "duplicate")
		self.assertEqual(self.bank(notify_v1.payment_status, transaction_id="RAAST-0002")["status"], "held")
		self.assertEqual(self.owed(), DUE)

	def test_bad_messages_and_switched_off_channels_are_refused(self):
		self.assertRaises(frappe.ValidationError, self.bank, notify_v1.payment_notification, transaction_id="", amount=10, reference_no=self.ref)
		self.assertRaises(frappe.ValidationError, self.bank, notify_v1.payment_notification, transaction_id="R-9", amount=0, reference_no=self.ref)
		self.assertRaises(frappe.ValidationError, self.bank, notify_v1.payment_notification, transaction_id="R-9", amount=10, reference_no=self.ref,
		                  paid_on="2099-01-01")
		frappe.db.set_value("API Client", self.client.name, "scope_payment_write", 0)
		frappe.clear_document_cache("API Client", self.client.name)
		self.assertRaises(frappe.PermissionError, self.bank, notify_v1.payment_notification, transaction_id="R-9", amount=10, reference_no=self.ref)
		frappe.db.set_value("API Client", self.client.name, "scope_payment_write", 1)
		frappe.clear_document_cache("API Client", self.client.name)
		self.society(enable_payment_channels=0)  # FS-CFG-01: the society's own switch covers every payment channel
		self.assertRaises(frappe.PermissionError, self.bank, notify_v1.payment_notification, transaction_id="R-9", amount=10)
		self.assertFalse(frappe.db.exists("Payment Receipt", {"channel_txn_id": "R-9"}))
