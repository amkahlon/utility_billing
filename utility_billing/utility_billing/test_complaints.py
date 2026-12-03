# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 87: the licence's modules (PKG-06 to 08) and the complaint desk (CMP-01 to 06, 11 to 16; OFF-01 to 03, 05).
On the billing test case: house N 2308 in block N, with its electricity account."""

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_days, get_datetime, getdate, now_datetime

import utility_billing.menu as menu
from utility_billing.utility_billing import complaints, licensing
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import (
	BILLING_OFFICER,
	COMPLAINT_OFFICER,
	COMPLAINT_SUPERVISOR,
	FIELD_STAFF,
	FIELD_STAFF_2,
	GENERAL_MANAGER,
	licence_modules,
)

CMP = licensing.COMPLAINTS


class UnitTestComplaintRules(UnitTestCase):
	def test_the_starting_list_fits_the_records(self):
		meta = frappe.get_meta("Complaint")
		self.assertEqual(tuple(meta.get_field("status").options.split("\n")), complaints.STATUSES)
		self.assertEqual(tuple(frappe.get_meta("Complaint Type").get_field("priority").options.split("\n")), complaints.PRIORITIES)
		self.assertEqual(tuple(meta.get_field("source").options.split("\n")), complaints.SOURCES)
		for dep, (_utility, types) in complaints.STARTING_LIST.items():
			for name, priority, hours, common, billing in types:
				with self.subTest(dep=dep, type=name):
					self.assertIn(priority, complaints.PRIORITIES)
					self.assertGreater(hours, 0)
					self.assertIn(common, (0, 1))
					self.assertIn(billing, (0, 1))
		# every society service, not only the utilities (user, 2026-12-02)
		self.assertGreaterEqual(set(complaints.STARTING_LIST), {"Electricity", "Water", "Security", "Sanitation", "Parks and Horticulture", "Administration"})

	def test_a_module_that_is_off_leaves_the_menu(self):
		link = lambda dt: {"type": "Link", "link_type": "DocType", "link_to": dt, "child": 1}  # noqa: E731
		items = [{"type": "Link", "link_type": "Page", "link_to": "ub-dashboard", "child": 0},
		         {"type": "Section Break", "label": "Meter Readings"}, link("Meter Reading"), link("Reader Phone"), link("Phone App Settings"),
		         {"type": "Section Break", "label": "Complaints"}, link("Complaint"), link("Complaint Team"),
		         {"type": "Section Break", "label": "Corrections"}, link("Bill Dispute")]
		left = lambda off: [i.get("link_to") or i.get("label") for i in menu.without_modules(items, off)]  # noqa: E731
		self.assertEqual(len(menu.without_modules(items, set())), len(items))
		self.assertEqual(left({CMP}), ["ub-dashboard", "Meter Readings", "Meter Reading", "Reader Phone", "Phone App Settings", "Corrections", "Bill Dispute"])
		self.assertEqual(left({licensing.METER_APP}), ["ub-dashboard", "Meter Readings", "Meter Reading", "Complaints", "Complaint", "Complaint Team",
		                                                "Corrections", "Bill Dispute"])

	def test_the_modules_are_the_package(self):
		self.assertEqual(licensing.MODULES, ("AI Add-on", "Meter Reading App", "Complaints and Field Jobs", "Resident App"))
		self.assertEqual(tuple(frappe.get_meta("Licence AI Module").get_field("module").options.split("\n")), licensing.MODULES)


class ComplaintCase(BillingCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Property", self.prop, "block", "N")
		frappe.db.set_value("Consumer", frappe.db.get_value("Connection", self.conn, "consumer"), "mobile_no", "03001234567")
		licence_modules(CMP)
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		complaints.create_starting_list(SOC)
		self.electricity = self.dep("Electricity")
		self.no_supply = self.type("Electricity", "No supply at the house")
		self.voltage = self.type("Electricity", "Low or high voltage")
		self.street_light = self.type("Streets and Lighting", "Street light out")

	def dep(self, name):
		return frappe.db.get_value("Complaint Department", {"society": SOC, "department_name": name}, "name")

	def type(self, dep, name):
		return frappe.db.get_value("Complaint Type", {"department": self.dep(dep), "type_name": name}, "name")

	def team(self, dep, name, members=(), blocks=()):
		return frappe.get_doc({"doctype": "Complaint Team", "department": self.dep(dep), "team_name": name,
		                       "members": [{"user": u} for u in members], "blocks": [{"block": b} for b in blocks]}).insert().name

	def register(self, complaint_type=None, user=COMPLAINT_OFFICER, **kw):
		frappe.set_user(user)
		try:
			values = {"doctype": "Complaint", "complaint_type": complaint_type or self.no_supply, "connection": self.conn, **kw}
			return frappe.get_doc(values).insert()
		finally:
			frappe.set_user("Administrator")

	def step(self, who, fn, *args, **kw):
		frappe.set_user(who)
		try:
			return fn(*args, **kw)
		finally:
			frappe.set_user("Administrator")

	def status(self, c):
		return frappe.db.get_value("Complaint", c.name, "status")


class IntegrationTestModules(ComplaintCase):
	def test_without_the_module_the_complaint_desk_refuses_and_its_records_stay(self):
		c = self.register()
		licensing.store_ai_modules([], source="test")
		self.assertIn("isn't part of this society's licence", licensing.module_refusal(CMP, SOC))
		self.assertRaises(frappe.PermissionError, self.register, self.voltage)
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_OFFICER, complaints.reject, c.name, "no")
		self.assertRaises(frappe.PermissionError, complaints.create_starting_list, SOC)
		self.assertRaises(frappe.PermissionError, frappe.get_doc("Complaint Department", self.electricity).save)
		self.assertEqual(complaints.daily(), 0)
		self.assertEqual(menu.modules_off(), {CMP, licensing.METER_APP, licensing.RESIDENT_APP})
		self.assertTrue(frappe.db.exists("Complaint", c.name))  # kept, and there again when the module comes back
		licence_modules(CMP)
		self.assertEqual(self.step(COMPLAINT_OFFICER, complaints.reject, c.name, "A test.")["status"], "Rejected")
		self.assertEqual(menu.modules_off(), {licensing.METER_APP, licensing.RESIDENT_APP})

	def test_a_module_is_per_society_with_trial_expiry_and_suspension(self):
		for rows, state in (
			([{"module": CMP, "society": "OTHER", "plan": "Subscribed", "from_date": "2026-01-01"}], "Not subscribed"),
			([{"module": CMP, "society": SOC, "plan": "Trial", "from_date": "2026-01-01", "to_date": "2099-01-01"}], "Trial"),
			([{"module": CMP, "society": SOC, "plan": "Trial", "from_date": "2026-01-01", "to_date": "2026-02-01"}], "Expired"),
			([{"module": CMP, "plan": "Suspended", "from_date": "2026-01-01"}], "Suspended"),
			([{"module": CMP, "plan": "Subscribed", "from_date": "2099-01-01"}], "Not started"),
			([{"module": "AI Add-on", "plan": "Subscribed", "from_date": "2026-01-01"}], "Not subscribed"),  # another module's row
			([{"module": CMP, "plan": "Subscribed", "from_date": "2026-01-01"}], "Active"),
		):
			with self.subTest(state=state):
				licensing.store_ai_modules(rows, source="test")
				self.assertEqual(licensing.module_entitlement(CMP, SOC)["state"], state)
				self.assertEqual(licensing.module_on(CMP, SOC), state in ("Active", "Trial"))
		# the AI Add-on's own state doesn't read the other modules' rows
		self.assertEqual(licensing.ai_entitlement(SOC)["state"], "Not subscribed")
		shown = {m["module"]: m["state"] for m in licensing.my_modules(SOC)}
		self.assertEqual(shown, {"Billing": "Active", "AI Add-on": "Not subscribed", "Meter Reading App": "Not subscribed",
		                         "Complaints and Field Jobs": "Active", "Resident App": "Not subscribed"})

	def test_a_society_has_one_row_of_a_module_at_a_time_and_staff_cant_change_them(self):
		s = frappe.get_doc("Licence Settings")
		s.set("ai_modules", [{"module": CMP, "society": SOC, "plan": "Subscribed", "from_date": "2026-01-01"},
		                     {"module": licensing.METER_APP, "society": SOC, "plan": "Subscribed", "from_date": "2026-01-01"},
		                     {"module": "AI Add-on", "society": SOC, "plan": "Trial", "from_date": "2026-01-01", "to_date": "2026-12-31"}])
		s.save()  # three modules for one society: fine
		s.append("ai_modules", {"module": CMP, "society": SOC, "plan": "Trial", "from_date": "2026-06-01"})
		self.assertRaises(frappe.ValidationError, s.save)
		for user in (COMPLAINT_OFFICER, GENERAL_MANAGER):  # PKG-08: society staff don't switch modules
			self.assertFalse(frappe.has_permission("Licence Settings", "write", user=user), user)

	def test_the_control_site_sends_each_module_and_charges_the_fee_typed(self):
		client = frappe.get_doc({"doctype": "Licence Client", "client_name": "TST Modules Client", "site_url": "https://tst.example", "status": "Active",
		                         "rate_per_account": 10, "ai_modules": [
			                         {"module": CMP, "society": SOC, "plan": "Subscribed", "billing": "Monthly", "from_date": "2026-01-01", "fee": 7000},
			                         {"module": licensing.RESIDENT_APP, "society": SOC, "plan": "Trial", "from_date": "2026-01-01", "to_date": "2026-03-31"},
		                         ]}).insert()
		self.assertEqual([(r.module, frappe.utils.flt(r.fee), r.key_source) for r in client.ai_modules],
		                 [(CMP, 7000, "Society's own key"), (licensing.RESIDENT_APP, 0, "Society's own key")])  # no AI price list fee
		sent = licensing.ai_modules_of(client.name)
		self.assertEqual([(r["module"], r["plan"]) for r in sent], [(CMP, "Subscribed"), (licensing.RESIDENT_APP, "Trial")])
		self.assertEqual([(line["module"], line["fee"]) for line in licensing.ai_lines_for(client.name, "2026-02-01")], [(CMP, 7000)])
		licensing.store_ai_modules(sent, source="test")  # what the society's site keeps
		self.assertEqual((licensing.module_on(CMP, SOC), licensing.module_entitlement(licensing.RESIDENT_APP, SOC, on="2026-02-01")["state"]),
		                 (True, "Trial"))

	def test_the_readers_app_needs_its_module_and_a_site_using_it_keeps_it(self):
		from utility_billing.api import field_v1
		from utility_billing.patches.v0_1 import meter_app_in_use_stays_licensed

		frappe.db.delete("Reader Phone")
		frappe.db.delete("Phone Reading Session")
		licence_modules(CMP)
		licensing.store_ai_modules([r.as_dict() for r in frappe.get_doc("Licence Settings").ai_modules if r.module == CMP], source="test")
		self.assertRaises(frappe.PermissionError, field_v1._require_module)
		meter_app_in_use_stays_licensed.execute()  # no phones on this site: nothing to keep
		self.assertFalse(licensing.module_on(licensing.METER_APP))
		frappe.get_doc({"doctype": "Reader Phone", "user": FIELD_STAFF, "device_id": "tst-87", "status": "Active"}).insert(ignore_permissions=True)
		meter_app_in_use_stays_licensed.execute()
		frappe.clear_document_cache("Licence Settings", "Licence Settings")
		self.assertTrue(licensing.module_on(licensing.METER_APP))
		field_v1._require_module()
		self.assertTrue(licensing.module_on(CMP, SOC))  # the row that was there stays
		meter_app_in_use_stays_licensed.execute()
		self.assertEqual(len([r for r in frappe.get_doc("Licence Settings").ai_modules if r.module == licensing.METER_APP]), 1)


class IntegrationTestComplaintDesk(ComplaintCase):
	def test_the_starting_list_is_made_once_with_gas_off(self):
		self.assertEqual(complaints.create_starting_list(SOC), {"departments": 0, "types": 0})
		self.assertEqual(frappe.db.count("Complaint Department", {"society": SOC}), len(complaints.STARTING_LIST))
		self.assertEqual(frappe.db.count("Complaint Type", {"society": SOC}), sum(len(t) + (0 if any(x[0] == complaints.OTHER for x in t) else 1) for _u, t in complaints.STARTING_LIST.values()))  # each with "Other" (2026-12-04)
		self.assertEqual(frappe.db.get_value("Complaint Department", self.dep("Gas"), "enabled"), 0)
		self.assertEqual(frappe.db.get_value("Complaint Department", self.electricity, ["enabled", "utility"]), (1, "Electricity"))
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_OFFICER, complaints.create_starting_list, SOC)  # setting up isn't the desk's

	def test_a_complaint_is_numbered_from_one_series_and_takes_its_type(self):
		before = now_datetime()
		a = self.register(description="Since the morning", source="Phone")
		b = self.register(self.voltage, source="Walk-in")
		c = frappe.get_doc({"doctype": "Complaint", "complaint_type": self.street_light, "society": SOC, "location_note": "Park gate, block N",
		                    "source": "App"})
		c.flags.from_app = True  # the residents' app (increment 91) registers without the desk's right
		self.step(BILLING_OFFICER, c.insert, ignore_permissions=True)
		yy = getdate().strftime("%y")
		prefix = f"CMP-{SOC}-{yy}-"
		self.assertTrue(a.name.startswith(prefix), a.name)
		numbers = [int(x.name.rsplit("-", 1)[1]) for x in (a, b, c)]
		self.assertEqual(numbers, [numbers[0], numbers[0] + 1, numbers[0] + 2])  # one series, whatever it came through (PKG-02)
		self.assertEqual((a.society, a.property, a.house_no, a.block, a.department, a.priority, a.time_limit_hours, a.status),
		                 (SOC, self.prop, "N 2308", "N", self.electricity, "High", 4, "Registered"))
		self.assertEqual((a.reporter_name, a.reporter_mobile, a.registered_by), (frappe.db.get_value("Connection", self.conn, "consumer_name"),
		                                                                         "03001234567", COMPLAINT_OFFICER))
		self.assertEqual(round((get_datetime(a.due_by) - get_datetime(a.registered_on)).total_seconds() / 3600), 4)
		self.assertGreaterEqual(get_datetime(a.registered_on), before.replace(microsecond=0))
		self.assertEqual([(e.action, e.to_status, e.by) for e in a.events], [("Registered", "Registered", COMPLAINT_OFFICER)])
		self.assertEqual(a.complaint_title, "No supply at the house, N 2308")
		self.assertEqual((c.property, c.complaint_title, c.priority), (None, "Street light out, Park gate, block N", "Low"))
		# the resident is told the number and the expected time at once (CMP-02)
		(message,) = frappe.get_all("Message Log", filters={"reference_doctype": "Complaint", "reference_name": a.name}, fields=["body", "connection", "event"])
		self.assertEqual((message.connection, message.event), (self.conn, "complaint.updated"))
		self.assertIn(a.name, message.body)
		self.assertIn("Expected by", message.body)

	def test_the_same_complaint_twice_shows_the_open_one(self):
		a = self.register()
		with self.assertRaises(complaints.DuplicateComplaint) as raised:
			self.register()
		self.assertIn(a.name, str(raised.exception))
		b = self.register(self.voltage)  # another problem at the same house is its own complaint
		self.assertEqual(int(b.name.rsplit("-", 1)[1]), int(a.name.rsplit("-", 1)[1]) + 1)  # the refused one took no number
		self.assertEqual(complaints.find_open(SOC, self.no_supply, self.prop), a.name)
		self.step(COMPLAINT_OFFICER, complaints.resolve, a.name, "Fuse replaced.")
		self.assertRaises(complaints.DuplicateComplaint, self.register)  # resolved, not yet confirmed: answer that one
		self.step(COMPLAINT_OFFICER, complaints.confirm, a.name, 4)
		self.assertTrue(self.register().name)  # closed: a new fault is a new complaint
		# two people may report two street lights: without a house nothing is a duplicate
		for where in ("Street 4", "Street 9"):
			self.assertTrue(self.register(self.street_light, connection=None, society=SOC, location_note=where).name)

	def test_a_house_is_needed_unless_it_is_about_a_common_area(self):
		self.assertRaises(frappe.ValidationError, self.register, connection=None, society=SOC)
		self.assertRaises(frappe.ValidationError, self.register, self.street_light, connection=None, society=SOC)  # nowhere said
		pinned = self.register(self.street_light, connection=None, society=SOC, latitude=31.4697, longitude=74.2728)
		self.assertEqual(pinned.complaint_title, "Street light out")
		frappe.db.set_value("Complaint Type", self.voltage, "enabled", 0)
		frappe.clear_document_cache("Complaint Type", self.voltage)
		self.assertRaises(frappe.ValidationError, self.register, self.voltage)

	def test_a_complaint_goes_to_the_team_of_the_houses_block(self):
		none = self.register(self.voltage)
		self.assertEqual((none.status, none.team), ("Registered", None))  # no team yet: it waits at the desk
		rest = self.team("Electricity", "Line crew", [FIELD_STAFF_2])
		block_n = self.team("Electricity", "Block N crew", [FIELD_STAFF], ["n"])
		self.team("Water", "Plumbers", [FIELD_STAFF])
		a = self.register()
		self.assertEqual((a.status, a.team), ("Assigned", block_n))
		self.assertEqual([(e.action, e.to_status) for e in a.events], [("Registered", "Registered"), ("Assigned", "Assigned")])
		frappe.db.set_value("Property", self.prop, "block", "Q")
		self.step(COMPLAINT_OFFICER, complaints.reject, a.name, "Test.")
		self.assertEqual(self.register().team, rest)
		self.assertEqual(complaints.team_for(self.dep("Water"), "Q"), frappe.db.get_value("Complaint Team", {"team_name": "Plumbers"}))
		self.assertIsNone(complaints.team_for(self.dep("Security"), "Q"))

	def test_from_registered_to_closed_with_every_step_kept(self):
		crew = self.team("Electricity", "Line crew", [FIELD_STAFF])
		c = self.register()
		self.assertRaises(frappe.PermissionError, self.step, FIELD_STAFF, complaints.assign, c.name, crew)  # the desk assigns
		self.assertEqual(self.step(COMPLAINT_OFFICER, complaints.assign, c.name, user=FIELD_STAFF, note="Nearest")["assigned_to"], FIELD_STAFF)
		self.assertEqual(self.step(FIELD_STAFF, complaints.start, c.name)["status"], "In Progress")
		self.assertRaises(frappe.ValidationError, self.step, FIELD_STAFF, complaints.resolve, c.name, " ")
		self.step(FIELD_STAFF, complaints.resolve, c.name, "Loose neutral tightened at the pole.", "/files/after.jpg")
		self.assertRaises(frappe.PermissionError, self.step, FIELD_STAFF, complaints.confirm, c.name, 5)  # the resident's answer comes through the desk
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_OFFICER, complaints.confirm, c.name, 9)
		self.step(COMPLAINT_OFFICER, complaints.confirm, c.name, 5, "Quick.")
		c.reload()
		self.assertEqual((c.status, c.rating, c.rating_note, c.closed_reason, c.resolved_by, c.resolution_photo),
		                 ("Closed", 5, "Quick.", "Confirmed by the resident", FIELD_STAFF, "/files/after.jpg"))
		self.assertEqual([(e.action, e.from_status, e.to_status, e.by) for e in c.events], [
			("Registered", None, "Registered", COMPLAINT_OFFICER), ("Assigned", "Registered", "Assigned", "Administrator"),
			("Reassigned", "Assigned", "Assigned", COMPLAINT_OFFICER), ("Started", "Assigned", "In Progress", FIELD_STAFF),
			("Resolved", "In Progress", "Resolved", FIELD_STAFF), ("Closed", "Resolved", "Closed", COMPLAINT_OFFICER)])
		self.assertTrue(all(c.get(f) for f in ("registered_on", "assigned_on", "started_on", "resolved_on", "closed_on")))
		self.assertRaises(frappe.ValidationError, self.step, FIELD_STAFF, complaints.start, c.name)  # closed is closed
		told = frappe.get_all("Message Log", filters={"reference_doctype": "Complaint", "reference_name": c.name}, pluck="body", order_by="creation")
		self.assertEqual(len(told), 3)  # registered (with its team already), started, resolved
		self.assertIn("Loose neutral tightened", told[-1])

	def test_not_fixed_reopens_with_the_whole_history(self):
		crew = self.team("Electricity", "Line crew", [FIELD_STAFF])
		c = self.register()
		self.step(FIELD_STAFF, complaints.resolve, c.name, "Reset the breaker.")
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_OFFICER, complaints.reopen, c.name, "")
		self.step(COMPLAINT_OFFICER, complaints.reopen, c.name, "Tripped again within the hour.")
		c.reload()
		self.assertEqual((c.status, c.reopen_count, c.team, c.resolved_on, c.close_after), ("Reopened", 1, crew, None, None))
		self.assertEqual(c.resolution_note, "Reset the breaker.")  # what was tried stays on the record
		self.assertEqual([e.action for e in c.events], ["Registered", "Assigned", "Resolved", "Reopened"])
		self.step(FIELD_STAFF, complaints.start, c.name)
		self.step(FIELD_STAFF, complaints.resolve, c.name, "Breaker replaced.")
		self.step(COMPLAINT_OFFICER, complaints.confirm, c.name)
		self.step(COMPLAINT_OFFICER, complaints.reopen, c.name, "Off again.")  # also after it was closed
		self.assertEqual(frappe.db.get_value("Complaint", c.name, ["status", "reopen_count", "closed_on", "rating"]), ("Reopened", 2, None, 0))

	def test_rejected_duplicate_and_moved_with_reasons_never_deleted(self):
		first, second, third = self.register(), self.register(self.voltage), self.register(self.type("Electricity", "Meter burnt, stopped or display off"))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_OFFICER, complaints.reject, first.name, None)
		self.step(COMPLAINT_OFFICER, complaints.reject, first.name, "The house's own wiring.")
		self.assertEqual(frappe.db.get_value("Complaint", first.name, ["status", "reject_reason", "closed_reason"]),
		                 ("Rejected", "The house's own wiring.", "Rejected"))
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_OFFICER, complaints.mark_duplicate, second.name, second.name)
		self.step(COMPLAINT_OFFICER, complaints.mark_duplicate, second.name, third.name)
		self.assertEqual(frappe.db.get_value("Complaint", second.name, ["status", "duplicate_of"]), ("Duplicate", third.name))
		# filed under the wrong department: the supervisor moves it, and it takes the new type's priority and team
		plumbers = self.team("Water", "Plumbers", [FIELD_STAFF_2])
		frappe.db.set_value("Complaint Department", self.electricity, "supervisor", COMPLAINT_SUPERVISOR)
		no_water = self.type("Water", "No water, or dirty water")
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_OFFICER, complaints.transfer, third.name, self.dep("Water"), no_water)
		self.assertRaises(frappe.ValidationError, self.step, COMPLAINT_SUPERVISOR, complaints.transfer, third.name, self.dep("Water"), self.voltage)
		self.step(COMPLAINT_SUPERVISOR, complaints.transfer, third.name, self.dep("Water"), no_water, "It is the water pump's supply.")
		third.reload()
		self.assertEqual((third.department, third.complaint_type, third.priority, third.time_limit_hours, third.team, third.status),
		                 (self.dep("Water"), no_water, "High", 12, plumbers, "Assigned"))
		self.assertEqual(third.events[-1].action, "Moved")
		self.assertEqual(third.complaint_title, "No water, or dirty water, N 2308")
		for c in (first, second, third):
			self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Complaint", c.name)
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Complaint Department", self.electricity)  # it has complaints

	def test_the_form_cant_move_a_complaint_on_or_rewrite_its_history(self):
		c = self.register()
		self.step(COMPLAINT_OFFICER, complaints.add_note, c.name, "Caller was upset.", 1)
		frappe.set_user(COMPLAINT_OFFICER)
		doc = frappe.get_doc("Complaint", c.name)
		doc.status, doc.rating, doc.priority, doc.due_by, doc.description = "Closed", 5, "Low", None, "Corrected by the desk"
		doc.save()
		doc.reload()
		self.assertEqual((doc.status, doc.rating, doc.priority, doc.description), ("Registered", 0, "High", "Corrected by the desk"))
		self.assertTrue(doc.due_by)
		doc.events[1].note = "Rewritten"
		self.assertRaises(frappe.ValidationError, doc.save)
		doc.reload()
		doc.events = doc.events[:1]
		self.assertRaises(frappe.ValidationError, doc.save)
		frappe.set_user("Administrator")

	def test_internal_notes_never_reach_the_resident(self):
		c = self.register()
		self.step(COMPLAINT_OFFICER, complaints.add_note, c.name, "Third call this week; check the transformer.", 1)
		self.assertRaises(frappe.PermissionError, self.step, FIELD_STAFF, complaints.add_note, c.name, "Not my team's.", 0)
		self.step(COMPLAINT_OFFICER, complaints.add_note, c.name, "A crew will come after 4 pm.", 0)
		public = complaints.public_timeline(c.name)
		self.assertEqual([(e["action"], e["note"]) for e in public][1:], [("Note", "A crew will come after 4 pm.")])
		self.assertNotIn("transformer", str(public))
		self.assertNotIn("by", public[0])  # no staff names either
		self.assertEqual(len(frappe.get_doc("Complaint", c.name).events), 3)

	def test_each_department_sees_its_own_and_the_desk_sees_all(self):
		frappe.db.set_value("Complaint Department", self.dep("Water"), "supervisor", COMPLAINT_SUPERVISOR)
		frappe.db.set_value("Complaint Department", self.electricity, "supervisor", None)
		self.team("Electricity", "Line crew", [FIELD_STAFF])
		power = self.register()
		water = self.register(self.type("Water", "Leakage or low pressure"))
		light = self.register(self.street_light, connection=None, society=SOC, location_note="Street 4")
		seen = lambda user: sorted(self.step(user, frappe.get_list, "Complaint", filters={"society": SOC}, pluck="name"))  # noqa: E731
		self.assertEqual(seen(COMPLAINT_OFFICER), sorted([power.name, water.name, light.name]))
		self.assertEqual(seen(GENERAL_MANAGER), sorted([power.name, water.name, light.name]))
		self.assertEqual(seen(COMPLAINT_SUPERVISOR), [water.name])  # the supervisor of Water
		self.assertEqual(seen(FIELD_STAFF), [power.name])  # a member of Electricity's crew
		self.assertEqual(seen(FIELD_STAFF_2), [])
		self.step(COMPLAINT_OFFICER, complaints.assign, light.name, user=FIELD_STAFF_2)
		self.assertEqual(seen(FIELD_STAFF_2), [light.name])  # given to them by name
		# also when the number is typed
		self.assertRaises(frappe.PermissionError, self.step, FIELD_STAFF_2, complaints.start, power.name)
		self.assertRaises(frappe.PermissionError, self.step, COMPLAINT_SUPERVISOR, frappe.get_doc("Complaint", power.name).check_permission, "read")
		self.assertEqual(self.step(FIELD_STAFF_2, complaints.start, light.name)["status"], "In Progress")
		self.assertRaises(frappe.PermissionError, seen, BILLING_OFFICER)  # not a complaint role at all
		self.assertRaises(frappe.PermissionError, self.register, user=BILLING_OFFICER)

	def test_a_resolved_complaint_closes_by_itself_after_the_societys_days(self):
		frappe.db.set_value("Society", SOC, "complaint_auto_close_days", 5)
		frappe.clear_document_cache("Society", SOC)
		c = self.register()
		self.step(COMPLAINT_OFFICER, complaints.resolve, c.name, "Done.")
		after = get_datetime(frappe.db.get_value("Complaint", c.name, "close_after"))
		self.assertEqual((after.date() - getdate()).days, 5)
		self.assertEqual(complaints.daily(society=SOC, now=add_days(now_datetime(), 4)), 0)
		self.assertEqual(self.status(c), "Resolved")
		open_one = self.register(self.voltage)
		self.assertEqual(complaints.daily(society=SOC, now=add_days(now_datetime(), 6)), 1)
		c.reload()
		self.assertEqual((c.status, c.closed_reason, c.events[-1].action, c.events[-1].by), ("Closed", "No reply from the resident", "Closed", "Administrator"))
		self.assertEqual(self.status(open_one), "Registered")  # only a resolved one closes by itself
		self.step(COMPLAINT_OFFICER, complaints.reopen, c.name, "Still off.")  # the resident can still say so afterwards
		self.assertEqual(self.status(c), "Reopened")

	def test_the_desk_finds_the_house_by_reference_mobile_house_or_name(self):
		name = frappe.db.get_value("Connection", self.conn, "consumer_name")
		for text in (self.conn[-6:], "0300123", "N 2308", name[:5]):
			with self.subTest(text=text):
				rows = self.step(COMPLAINT_OFFICER, complaints.house, text=text, society=SOC)
				self.assertIn(self.conn, [r["connection"] for r in rows])
		self.assertEqual(self.step(COMPLAINT_OFFICER, complaints.house, text="zz", society=SOC), [])
		got = self.step(COMPLAINT_OFFICER, complaints.house, connection=self.conn)
		self.assertEqual((got["property"], got["society"], got["house"], got["block"], got["mobile"]), (self.prop, SOC, "N 2308", "N", "03001234567"))
		self.assertRaises(frappe.PermissionError, self.step, BILLING_OFFICER, complaints.house, text="N 2308")

	def test_a_billing_complaint_can_carry_its_bill_dispute(self):
		c = self.register(self.type("Billing", "Wrong bill or reading"))
		self.assertEqual((c.billing_matter, c.department_name), (1, "Billing"))
		self.assertEqual(frappe.get_doc("Complaint", self.register(self.voltage).name).billing_matter, 0)
