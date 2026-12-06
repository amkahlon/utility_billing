# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.6: the residents' web portal (WEB-01 to 06). The page is a shell over the resident API, which has its own tests; here: the
page is served without a sign-in and names no platform, and the two QR pictures it can't draw itself."""

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from utility_billing.api import resident_v1 as api
from utility_billing.utility_billing import gate
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_resident_app import ResidentCase
from utility_billing.utility_billing.testing import licence_modules


class UnitTestPortalPage(UnitTestCase):
	def test_the_page_is_served_to_anyone_and_names_no_platform(self):
		user = frappe.session.user
		frappe.set_user("Guest")
		try:
			set_request(method="GET", path="portal")
			response = get_response()
		finally:
			frappe.set_user(user)
		html = frappe.safe_decode(response.get_data())
		self.assertEqual(response.status_code, 200)
		self.assertIn("/assets/utility_billing/js/ub_portal.js?v=", html)
		self.assertIn('product: "Smart UMS"', html)
		for word in ("frappe", "erpnext"):
			self.assertNotIn(word, html.lower())
		# v1.6.1: the header is never bare: the product's emblem until a society's logo is known
		self.assertIn('<img id="logo" alt="" src="/assets/utility_billing/images/smart-ums-emblem.png">', html)

	def test_the_portal_shows_the_makers_logo_and_falls_back_to_the_emblem(self):
		js = open(frappe.get_app_path("utility_billing", "public", "js", "ub_portal.js"), encoding="utf-8").read()
		self.assertIn('h("img", { src: MAKER_LOGO, alt: "SoftVerx" })', js)
		self.assertIn("logo.src = card.logo || EMBLEM", js)
		for name in ("smart-ums-emblem.png", "softverx-logo.png"):
			self.assertIn(name, js)
			self.assertTrue(frappe.get_app_path("utility_billing", "public", "images", name))
		# one address for every provider: the page never builds the provider's form itself any more
		self.assertIn("s.open_url || s.url", js)
		self.assertNotIn("form.submit()", js)

	def test_the_bill_code_page_leads_to_the_portal(self):
		user = frappe.session.user
		frappe.set_user("Guest")
		try:
			set_request(method="GET", path="resident")
			response = get_response()
		finally:
			frappe.set_user(user)
		html = frappe.safe_decode(response.get_data())
		self.assertEqual(response.status_code, 200)
		self.assertIn('<a class="portal" href="/portal">', html)  # a plain link: nothing of this page's address goes with it
		self.assertIn('<meta name="referrer" content="no-referrer">', html)
		for word in ("frappe", "erpnext"):
			self.assertNotIn(word, html.lower())

	def test_the_script_keeps_to_the_resident_api_and_sends_no_cookies(self):
		js = open(frappe.get_app_path("utility_billing", "public", "js", "ub_portal.js"), encoding="utf-8").read()
		self.assertIn('const API = "/api/method/utility_billing.api.resident_v1.";', js)
		self.assertIn('credentials: "omit"', js)
		self.assertEqual(js.count("fetch("), 1)
		# every call the page makes is a method the API has
		import re  # noqa: PLC0415

		for name in sorted(set(re.findall(r'\bapi\("([a-z_]+)"', js))):
			self.assertTrue(callable(getattr(api, name, None)), name)


class IntegrationTestPortalPictures(ResidentCase):
	def setUp(self):
		super().setUp()
		licence_modules("Resident App", society=SOC)
		frappe.db.set_value("Society", SOC, "enable_gate_passes", 1)
		self.token = self.sign_up()["token"]

	def test_the_bills_qr_is_a_picture_of_what_the_app_draws(self):
		out = self.call(api.pay_qr, self.token, bill=self.bill_name)
		self.assertEqual(out["bill"], self.bill_name)
		self.assertTrue(out["image"].startswith("data:image/"))
		self.assertEqual(api._qr_text_of(frappe._dict(resident=frappe.db.get_value("Resident Phone", {"device_id": "PHONE-R1"}, "resident")), self.bill_name),
		                 self.call(api.pay_info, self.token, bill=self.bill_name)["qr"])

	def test_a_pass_qr_is_only_for_its_own_house(self):
		p = self.call(api.new_gate_pass, self.token, house=self.prop, kind="Visitor", name="Bilal Ahmed", app_id="TST-PORTAL-PASS-1")
		out = self.call(api.gate_pass_qr, self.token, gate_pass=p["id"])
		self.assertTrue(out["image"].startswith("data:image/"))
		self.assertEqual(gate.qr_text(frappe.db.get_value("Gate Pass", p["id"], ["society", "code"], as_dict=True)), f"UMSGP:{SOC}:{p['code']}")
		other = frappe.db.get_value("Connection", {"name": ["!=", self.conn], "property": ["!=", self.prop]}, "name")
		frappe.db.set_value("Gate Pass", p["id"], "connection", other)
		self.assertRaises(frappe.PermissionError, self.call, api.gate_pass_qr, self.token, gate_pass=p["id"])
		self.assertRaises(frappe.PermissionError, self.call, api.gate_pass_qr, self.token, gate_pass="GP-NONE")
