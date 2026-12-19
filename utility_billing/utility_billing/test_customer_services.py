# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 90: who gets a complaint or a visit (CMP-05), the alerts that were missing (section 6.3), the Customer Services
Dashboard (DSH-01 to 03, AT-17, AT-20) and the bill's payment QR (QR-01 to 05)."""

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from utility_billing.utility_billing import access, bill_print, complaints, emvqr, progress, servicedash, servicereq
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_complaints import ComplaintCase
from utility_billing.utility_billing.test_field_jobs import JobCase
from utility_billing.utility_billing.testing import (
	BILLING_MANAGER,
	BILLING_OFFICER,
	COMPLAINT_OFFICER,
	COMPLAINT_SUPERVISOR,
	FIELD_STAFF,
	FIELD_STAFF_2,
)


def merchant_qr(**over):
	"""A merchant QR in the layout, as a bank would issue it (fixed: no amount, field 01 = 11)."""
	f = emvqr.field
	fields = {"00": "01", "01": "11", "26": f("00", "pk.raast.p2m") + f("01", "PK0000000012345"), "52": "0000", "53": "586", "58": "PK",
	          "59": "TEST SOCIETY", "60": "LAHORE", "62": f("07", "T1"), **over}
	body = "".join(f(t, v) for t, v in fields.items()) + "6304"
	return body + emvqr.crc16(body)


def told(user, doc, words):
	return frappe.get_all("Notification Log", filters={"for_user": user, "document_type": doc.doctype, "document_name": doc.name,
	                                                   "subject": ["like", f"%{words}%"]}, pluck="subject")


class UnitTestPaymentQr(UnitTestCase):
	def test_the_check_characters_are_the_standard_ones(self):
		self.assertEqual(emvqr.crc16("123456789"), "29B1")  # CRC-16/CCITT-FALSE's published check value

	def test_a_bills_qr_carries_its_amount_and_reference_and_stays_valid(self):
		out = emvqr.for_bill(merchant_qr(), 4850, "TST0001234")
		fields = dict(emvqr.check(out))  # its own check characters are right
		self.assertEqual((fields["00"], fields["01"], fields["54"], fields["53"], fields["59"]), ("01", "12", "4850.00", "586", "TEST SOCIETY"))
		self.assertEqual(emvqr.parse(fields["62"]), [("01", "TST0001234"), ("07", "T1")])  # the merchant's own sub-fields kept
		self.assertEqual(fields["26"], emvqr.field("00", "pk.raast.p2m") + emvqr.field("01", "PK0000000012345"))
		self.assertTrue(out.endswith(emvqr.crc16(out[:-4])))
		# a bill made again from its own QR doesn't stack fields
		self.assertEqual(emvqr.for_bill(out, 4850, "TST0001234"), out)
		self.assertEqual(dict(emvqr.parse(emvqr.for_bill(merchant_qr(), 99.5, "R" * 40)[:-8]))["54"], "99.50")

	def test_text_that_isnt_a_merchant_qr_is_refused(self):
		good = merchant_qr()
		for bad in ("https://pay.example.pk/?ref=1", good[:-1] + ("0" if good[-1] != "0" else "1"), good[6:], good[:-8], "", "0002010102"):
			with self.subTest(bad=bad[:20]):
				self.assertRaises(frappe.ValidationError, emvqr.check, bad)

	def test_the_amount_payable_on_a_day(self):
		bill = frappe._dict(due_date="2026-12-10", payable_within_due=1000, payable_after_due=1080)
		self.assertEqual(bill_print.payable_on(bill, "2026-12-10"), 1000)
		self.assertEqual(bill_print.payable_on(bill, "2026-12-11"), 1080)
		self.assertEqual(bill_print.payable_on(frappe._dict(due_date=None, payable_within_due=500, payable_after_due=0), "2027-01-01"), 500)

	def test_the_routing_choices_fit_the_records(self):
		for doctype in ("Complaint Type", "Service Request Type"):
			self.assertEqual(tuple(frappe.get_meta(doctype).get_field("send_to").options.split("\n")), complaints.SEND_TO)
		self.assertIn("QR", frappe.get_meta("Payment Receipt").get_field("mode").options.split("\n"))
		self.assertIn("Bank or wallet merchant QR", frappe.get_meta("Society").get_field("qr_content").options.split("\n"))


class IntegrationTestRouting(ComplaintCase):
	def setUp(self):
		super().setUp()
		self.block_team = self.team("Electricity", "Block N crew", [FIELD_STAFF], ["N"])
		self.whole = self.team("Electricity", "Society crew", [FIELD_STAFF_2])
		self.meters = self.team("Electricity", "Meter shop", [FIELD_STAFF, FIELD_STAFF_2], ["Q"])

	def send(self, complaint_type, send_to, team=None, person=None):
		t = frappe.get_doc("Complaint Type", complaint_type)
		t.update({"send_to": send_to, "default_team": team, "default_person": person})
		t.save()
		return t

	def test_by_default_the_blocks_team_then_the_society_wide_team(self):
		self.assertEqual(frappe.db.get_value("Complaint Type", self.voltage, "send_to"), complaints.BLOCK_TEAM)
		self.assertEqual(self.register(self.voltage).team, self.block_team)
		frappe.db.set_value("Property", self.prop, "block", "Z")  # no team lists block Z
		self.assertEqual(self.register(self.no_supply).team, self.whole)

	def test_the_society_wide_team_by_choice(self):
		self.send(self.voltage, complaints.WHOLE_TEAM)
		c = self.register(self.voltage)
		self.assertEqual((c.team, c.assigned_to, c.status), (self.whole, None, "Assigned"))

	def test_a_chosen_team_and_person(self):
		self.send(self.voltage, complaints.CHOSEN_TEAM, self.meters, FIELD_STAFF_2)
		c = self.register(self.voltage)
		self.assertEqual((c.team, c.assigned_to, c.status), (self.meters, FIELD_STAFF_2, "Assigned"))
		self.assertIn("Meter shop", c.events[-1].note)
		self.assertTrue(told(FIELD_STAFF_2, c, "is yours"))
		self.assertFalse(told(FIELD_STAFF, c, "for your team"))  # given by name: the rest of the team isn't told
		job = frappe.get_doc("Field Job", frappe.db.get_value("Complaint", c.name, "field_job"))
		self.assertEqual((job.team, job.assigned_to), (self.meters, FIELD_STAFF_2))
		# the chosen team switched off: the block's team again
		frappe.db.set_value("Complaint Team", self.meters, "enabled", 0)
		self.assertEqual(self.register(self.no_supply).team, self.block_team)

	def test_the_choice_must_fit_the_department(self):
		water = self.team("Water", "Plumbers 90", [FIELD_STAFF])
		self.assertRaises(frappe.ValidationError, self.send, self.voltage, complaints.CHOSEN_TEAM, water)
		self.assertRaises(frappe.ValidationError, self.send, self.voltage, complaints.CHOSEN_TEAM, None)
		self.assertRaises(frappe.ValidationError, self.send, self.voltage, complaints.CHOSEN_TEAM, self.block_team, FIELD_STAFF_2)  # not a member
		self.assertRaises(frappe.ValidationError, self.send, self.voltage, complaints.BLOCK_TEAM, None, COMPLAINT_OFFICER)  # in no team
		t = self.send(self.voltage, complaints.BLOCK_TEAM, self.meters, FIELD_STAFF)
		self.assertIsNone(t.default_team)  # a team only means something for "A chosen team"

	def test_a_person_outside_the_team_found_isnt_given_it(self):
		self.send(self.voltage, complaints.BLOCK_TEAM, None, FIELD_STAFF_2)  # a member of other teams, not of block N's
		c = self.register(self.voltage)
		self.assertEqual((c.team, c.assigned_to), (self.block_team, None))

	def test_nobody_found_the_desk_is_told(self):
		for t in (self.block_team, self.whole, self.meters):
			frappe.db.set_value("Complaint Team", t, "enabled", 0)
		c = self.register(self.voltage)
		self.assertEqual((c.status, c.team, c.assigned_to), ("Registered", None, None))
		self.assertTrue(told(COMPLAINT_OFFICER, c, "has no team"))
		self.assertIn(COMPLAINT_OFFICER, complaints.desk_users(SOC))
		self.assertNotIn(FIELD_STAFF, complaints.desk_users(SOC))

	def test_a_request_types_chosen_team_and_person_get_its_visits(self):
		servicereq.ensure_types(SOC)
		rt = frappe.get_doc("Service Request Type", f"{SOC}-DISC")
		rt.update({"send_to": complaints.CHOSEN_TEAM, "default_team": self.meters, "default_person": FIELD_STAFF})
		rt.save()
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": rt.name, "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user(BILLING_MANAGER)
		servicereq.advance(sr.name, 1, remarks="Approved")
		frappe.set_user("Administrator")
		job = frappe.db.get_value("Field Job", {"source_name": sr.name, "status": "Open"}, ["team", "assigned_to", "department"], as_dict=True)
		self.assertEqual((job.team, job.assigned_to, job.department), (self.meters, FIELD_STAFF, self.electricity))
		rt.default_team = frappe.get_all("Complaint Team", filters={"society": ["!=", SOC]}, pluck="name", limit=1)[0] if frappe.db.count(
			"Complaint Team", {"society": ["!=", SOC]}) else None
		if rt.default_team:
			self.assertRaises(frappe.ValidationError, rt.save)  # another society's team


class IntegrationTestAlerts(ComplaintCase):
	def test_a_request_waiting_at_the_office_tells_the_steps_role(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user("Administrator")
		step = next(s for s in sr.steps if s.idx == sr.current_step)
		self.assertEqual(step.role, "Billing Manager")
		self.assertTrue(told(BILLING_MANAGER, sr, "waits for you"))
		self.assertFalse(told(BILLING_OFFICER, sr, "waits for you"))  # not the step's role
		sr.save(ignore_permissions=True)  # no move: no second alert
		self.assertEqual(len(told(BILLING_MANAGER, sr, "waits for you")), 1)

	def test_the_desk_hears_of_an_app_complaint_and_is_never_nobody(self):
		# v1.9.1 (staging test): a complaint from the app that went straight to a team told nobody at the office
		self.team("Electricity", "Line crew 191", [FIELD_STAFF])
		typed = self.register(self.voltage)
		self.assertFalse(told(COMPLAINT_OFFICER, typed, "from the app"))  # the desk typed this one itself
		sent = self.register(self.no_supply, source="App")
		self.assertEqual(sent.status, "Assigned")
		self.assertTrue(told(COMPLAINT_OFFICER, sent, f"New complaint {sent.name} from the app"))
		# a society with no Complaint Officer: its Society Admin is the desk, for complaints and for a request's office step
		roles = lambda role, society=None: [BILLING_MANAGER] if role == "Society Admin" else []  # noqa: E731
		with patch.object(access, "staff_with_role", side_effect=roles):
			self.assertEqual(complaints.desk_users(SOC), [BILLING_MANAGER])
			servicereq.ensure_types(SOC)  # v191
			frappe.set_user(BILLING_OFFICER)
			sr = frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-METER", "connection": self.conn, "meter_reason": "Burnt"}).insert()
			frappe.set_user("Administrator")
			self.assertTrue(told(BILLING_MANAGER, sr, "waits for you"))

	def test_other_needs_a_few_words_and_a_tile_opens_its_list_by_day(self):
		other = self.type("Administration", complaints.OTHER)
		self.assertRaises(frappe.ValidationError, self.register, other)
		self.assertRaises(frappe.ValidationError, self.register, other, description="   ")
		self.assertEqual(self.register(other, description="Noise from the hall at night").status, "Registered")
		# the list's date filter refused the tile's own times when it came back saved ("must be in format dd-mm-yyyy")
		new = next(t for t in servicedash.complaints_tab(SOC, now_datetime())["tiles"] if t["key"] == "new")
		self.assertEqual(new["drill"]["filters"]["registered_on"], ["between", [nowdate(), nowdate()]])

	def test_an_outage_tells_the_complaint_desk(self):
		frappe.set_user(COMPLAINT_SUPERVISOR)
		try:
			o = frappe.get_doc({"doctype": "Outage", "society": SOC, "scope": "Block", "block": "N", "department": self.electricity,
			                    "cause": "cable fault", "expected_restoration": add_to_date(now_datetime(), hours=3)}).insert()
		finally:
			frappe.set_user("Administrator")
		self.assertTrue(told(COMPLAINT_OFFICER, o, "started"))
		self.assertFalse(told(COMPLAINT_SUPERVISOR, o, "started"))  # who recorded it isn't told it

	def test_long_work_that_ended_tells_who_started_it(self):
		frappe.cache.delete_value(progress.key(progress.JOB, "print_bills:TST-RUN-90"))
		progress.tell(progress.JOB, "print_bills:TST-RUN-90", "Queued", by=COMPLAINT_OFFICER, title="Printing the bills of TST-RUN-90")
		progress.tell(progress.JOB, "print_bills:TST-RUN-90", "Done", by=COMPLAINT_OFFICER, title="Printing the bills of TST-RUN-90")
		self.assertFalse(frappe.db.exists("Notification Log", {"for_user": COMPLAINT_OFFICER, "subject": ["like", "%TST-RUN-90%"]}))  # watched on screen
		old = str(add_to_date(now_datetime(), minutes=-5))
		frappe.cache.set_value(progress.key(progress.JOB, "print_bills:TST-RUN-90"), {"state": "Running", "since": old}, expires_in_sec=60)
		progress.tell(progress.JOB, "print_bills:TST-RUN-90", "Done", by=COMPLAINT_OFFICER, title="Printing the bills of TST-RUN-90")
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": COMPLAINT_OFFICER, "subject": "Finished: Printing the bills of TST-RUN-90"}))
		progress.tell(progress.JOB, "print_bills:TST-RUN-90", "Done", by=COMPLAINT_OFFICER)  # told once
		self.assertEqual(frappe.db.count("Notification Log", {"for_user": COMPLAINT_OFFICER, "subject": ["like", "%TST-RUN-90%"]}), 1)
		progress.tell(progress.JOB, "print_bills:TST-RUN-91", "Queued", by=COMPLAINT_OFFICER)
		progress.tell(progress.JOB, "print_bills:TST-RUN-91", "Failed", error="No bills.", by=COMPLAINT_OFFICER)  # a failure: at once
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": COMPLAINT_OFFICER, "subject": ["like", "Stopped: Print bills. No bills.%"]}))


class DashboardChecks:
	def figures(self, tab, user=COMPLAINT_OFFICER):
		frappe.set_user(user)
		try:
			return servicedash.get(society=SOC, tab=tab)
		finally:
			frappe.set_user("Administrator")

	def listed(self, target, user=COMPLAINT_OFFICER):
		frappe.set_user(user)
		try:
			return frappe.get_list(target["doctype"], filters=target["filters"], pluck="name", limit_page_length=0)
		finally:
			frappe.set_user("Administrator")

	def check_adds_up(self, d, user=COMPLAINT_OFFICER):
		"""AT-17: every count opens a list of exactly that many records."""
		for t in d["tiles"]:
			if isinstance(t["value"], int) and t["drill"]:
				with self.subTest(tile=t["key"]):
					self.assertEqual(len(self.listed(t["drill"], user)), t["value"])
		for table in d["tables"]:
			for r in table["rows"]:
				if isinstance(r["cells"][-1], int):
					with self.subTest(table=table["title"], row=r["cells"][0]):
						self.assertEqual(len(self.listed(r["drill"], user)), r["cells"][-1])


class IntegrationTestDashboard(DashboardChecks, ComplaintCase):
	def test_complaints_figures_add_up_and_count_each_complaint_once(self):
		self.team("Electricity", "Line crew", [FIELD_STAFF])
		desk = self.register(self.voltage)
		app = self.register(self.no_supply, source="App")  # AT-20: from the app and the desk, one series, each counted once
		self.register(self.street_light, connection=None, society=SOC, location_note="Street 4")
		late = self.register(self.type("Water", "Leakage or low pressure"))
		frappe.db.set_value("Complaint", late.name, "due_by", add_to_date(now_datetime(), hours=-2))
		self.step(COMPLAINT_OFFICER, complaints.resolve, desk.name, "Fuse replaced.")
		self.assertEqual(int(app.name.rsplit("-", 1)[1]), int(desk.name.rsplit("-", 1)[1]) + 1)
		d = self.figures("complaints")
		tiles = {t["key"]: t for t in d["tiles"]}
		self.assertEqual((tiles["open"]["value"], tiles["new"]["value"], tiles["resolved"]["value"], tiles["overdue"]["value"]), (3, 4, 1, 1))
		self.assertEqual(tiles["in_time"]["value"], "100%")
		self.check_adds_up(d)
		self.assertEqual(sum(r["cells"][1] for r in d["tables"][0]["rows"]), 3)  # by department: the open ones once each
		# a current outage's houses are a whole number ("1 houses affected", not "1.0"; found making the deck, 2026-12-04)
		self.step(COMPLAINT_SUPERVISOR, lambda: frappe.get_doc({"doctype": "Outage", "society": SOC, "scope": "Block", "block": "N",
		                                                         "department": self.electricity, "cause": "transformer fault"}).insert())
		self.assertEqual({t["key"]: t for t in self.figures("complaints")["tiles"]}["outages"]["note"], "1 houses affected")

	def test_the_other_tabs_and_who_may_see_them(self):
		servicereq.ensure_types(SOC)
		frappe.set_user(BILLING_OFFICER)
		frappe.get_doc({"doctype": "Service Request", "request_type": f"{SOC}-DISC", "connection": self.conn, "disconnection_reason": "Safety"}).insert()
		frappe.set_user("Administrator")
		for tab in ("services", "field"):
			self.check_adds_up(self.figures(tab, "Administrator"), "Administrator")
		services = {t["key"]: t["value"] for t in self.figures("services", "Administrator")["tiles"]}
		# the complaint desk may not open service requests or payments: those figures say so, the rest still shows (found by QA-116)
		desk = self.figures("services", COMPLAINT_OFFICER)
		self.check_adds_up(desk)
		if not frappe.has_permission("Service Request", "read", user=COMPLAINT_OFFICER):
			self.assertEqual({t["key"]: t["value"] for t in desk["tiles"]}["open"], "–")
		self.assertEqual(services["open"], 1)
		self.assertEqual(services["app"], "–")
		frappe.set_user(BILLING_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, servicedash.get, SOC)
		finally:
			frappe.set_user("Administrator")


class IntegrationTestFieldDashboard(DashboardChecks, JobCase):
	def test_jobs_per_field_staff_member(self):
		c = self.register()
		job = frappe.db.get_value("Complaint", c.name, "field_job")
		self.step(job, "accept")
		self.step(job, "arrived")
		self.photo(job)
		self.step(job, "done", fix="Fuse replaced")
		other = frappe.db.get_value("Complaint", self.register(self.voltage).name, "field_job")
		self.step(other, "accept", token=self.token2)
		self.step(other, "cant_complete", token=self.token2, reason="House locked")
		d = self.figures("field", "Administrator")
		tiles = {t["key"]: t["value"] for t in d["tiles"]}
		self.assertEqual((tiles["assigned"], tiles["done"], tiles["returned"]), (2, 1, 1))
		rows = {r["cells"][0]: r["cells"] for r in d["tables"][0]["rows"]}
		mine = next(v for k, v in rows.items() if k == (frappe.db.get_value("User", FIELD_STAFF, "full_name") or FIELD_STAFF))
		self.assertEqual(mine[1:5], [1, 1, 0, 0])
		self.check_adds_up(d, "Administrator")


class IntegrationTestBillQr(ComplaintCase):
	def test_the_society_checks_its_merchant_qr_and_bills_carry_it(self):
		frappe.clear_document_cache("Society", SOC)  # the set-up changes the society directly
		soc = frappe.get_doc("Society", SOC)
		soc.update({"show_qr_code": 1, "qr_content": "Bank or wallet merchant QR", "merchant_qr": "https://pay.example.pk/x"})
		with self.assertRaises(frappe.ValidationError) as refused:
			soc.save()
		self.assertIn("isn't the text of a bank or wallet QR", str(refused.exception))
		soc = frappe.get_doc("Society", SOC)
		soc.update({"show_qr_code": 1, "qr_content": "Bank or wallet merchant QR", "merchant_qr": "  " + merchant_qr() + "\n"})
		soc.save()
		self.assertEqual(soc.merchant_qr, merchant_qr())
		bill = frappe._dict(name="TST-BILL", payable_within_due=3210, payable_after_due=3400, due_date=add_days(nowdate(), 5))
		text = bill_print.qr_text(soc, bill, "TSTREF90")
		fields = dict(emvqr.check(text))
		self.assertEqual((fields["54"], emvqr.parse(fields["62"])[0]), ("3210.00", ("01", "TSTREF90")))
		soc.qr_content = "Reference number"
		self.assertEqual(bill_print.qr_text(soc, bill, "TSTREF90"), "TSTREF90")  # QR-05: without a merchant account, as before

	def test_a_bill_made_after_the_society_sets_its_merchant_qr_prints_it(self):
		"""The bill prints from its own snapshot, so the merchant QR must be in it (found while fixing increment 91: it wasn't)."""
		frappe.clear_document_cache("Society", SOC)
		soc = frappe.get_doc("Society", SOC)
		soc.update({"show_qr_code": 1, "qr_content": "Bank or wallet merchant QR", "merchant_qr": merchant_qr()})
		soc.save()
		bill = frappe.get_doc("Utility Bill", self.bill(self.september_posted_with_arrears()).name)
		snap = bill_print.snapshot_of(bill)["society"]
		self.assertEqual(snap["merchant_qr"], merchant_qr())
		fields = dict(emvqr.check(bill_print.qr_text(snap, bill, "TSTREF91")))
		self.assertEqual(fields["54"], f"{bill.payable_within_due:.2f}")
