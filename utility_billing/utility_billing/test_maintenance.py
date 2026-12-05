# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.5: asset maintenance (FS-AST-01 to 08): the asset register's new fields, maintenance plans and their due jobs, the checklist on
the phone, results with parts from the store, the asset's history, the dashboard's tiles and corrective jobs."""

import frappe
from frappe.utils import add_days, add_months, getdate, nowdate

from utility_billing.api import field_v1
from utility_billing.utility_billing import complaints, fieldjobs, licensing, maintenance, servicedash
from utility_billing.utility_billing.test_billing import SOC
from utility_billing.utility_billing.test_field_jobs import JobCase
from utility_billing.utility_billing.testing import BILLING_OFFICER, COMPLAINT_OFFICER, FIELD_STAFF, licence_modules


class MaintenanceCase(JobCase):
	def setUp(self):
		super().setUp()
		self.pump = self.asset("Pump 1")

	def asset(self, name, kind="Pump", **kw):
		return frappe.get_doc({"doctype": "Network Asset", "society": SOC, "asset_name": name, "asset_type": kind, "status": "In service",
		                       "block": "N", **kw}).insert()

	def plan(self, **kw):
		values = {"doctype": "Maintenance Plan", "society": SOC, "plan_name": "Pump service", "applies_to": "Asset kind", "asset_type": "Pump",
		          "interval_kind": "Months", "every": 3, "first_due": add_days(nowdate(), 5), "days_ahead": 7, "team": self.crew,
		          "instructions": "Service the pump.", "checklist": [
			          {"task": "Grease the bearings", "answer_kind": "Done", "required": 1},
			          {"task": "Motor current", "answer_kind": "Number", "unit": "A", "required": 1, "min_value": 4, "max_value": 9},
			          {"task": "Any leak?", "answer_kind": "Yes or No", "required": 1},
			          {"task": "Remarks", "answer_kind": "Text", "required": 0}], **kw}
		return frappe.get_doc(values).insert()

	def part(self, code="BRG-6204", name="Bearing 6204", cost=850, stock=10):
		p = frappe.get_doc({"doctype": "Store Part", "society": SOC, "part_code": code, "part_name": name, "unit": "Nos"}).insert()
		if stock:
			frappe.get_doc({"doctype": "Store Part Movement", "part": p.name, "movement_type": "Received", "qty": stock, "unit_cost": cost}).insert()
		return frappe.get_doc("Store Part", p.name)

	def job(self, name):
		return frappe.get_doc("Field Job", name)

	ANSWERS = [{"idx": 1, "answer": "Done"}, {"idx": 2, "value": 11.5}, {"idx": 3, "answer": "No"}, {"idx": 4, "answer": "Runs warm"}]


class IntegrationTestAssetRegister(MaintenanceCase):
	def test_an_asset_is_part_of_another_of_its_society_and_never_of_itself(self):
		motor = self.asset("Pump 1 motor", kind="Other", parent_asset=self.pump.name, criticality="High", location_note="Pump house", running_hours=120)
		self.assertEqual((motor.parent_asset, motor.criticality, motor.block, motor.running_hours), (self.pump.name, "High", "N", 120))
		self.pump.parent_asset = motor.name  # a loop
		self.assertRaises(frappe.ValidationError, self.pump.save)
		self.pump.reload()
		self.pump.parent_asset = self.pump.name
		self.assertRaises(frappe.ValidationError, self.pump.save)
		motor.running_hours = -1
		self.assertRaises(frappe.ValidationError, motor.save)

	def test_a_plan_needs_its_asset_kind_or_asset_and_a_sound_checklist(self):
		self.assertRaises(frappe.ValidationError, self.plan, every=0)
		self.assertRaises(frappe.ValidationError, self.plan, asset_type=None)
		self.assertRaises(frappe.ValidationError, self.plan, applies_to="One asset")
		self.assertRaises(frappe.ValidationError, self.plan, checklist=[{"task": "Current", "answer_kind": "Number", "min_value": 9, "max_value": 4}])
		p = self.plan(applies_to="One asset", asset=self.pump.name)
		self.assertEqual((p.asset_type, p.department), (None, self.electricity))  # the team brings its department


class IntegrationTestDueJobs(MaintenanceCase):
	def test_a_due_plan_makes_one_job_per_asset_with_its_checklist(self):
		other = self.asset("Pump 2")
		self.asset("Old pump", status="Retired")
		self.asset("Streetlight 9", kind="Streetlight")
		plan = self.plan()
		made = maintenance.make_due_jobs(SOC)
		self.assertEqual(len(made), 2)  # the two pumps in service: not the retired one, not the streetlight
		job = self.job(frappe.db.get_value("Field Job", {"asset": self.pump.name, "name": ["in", made]}))
		self.assertEqual((job.job_kind, job.source_doctype, job.source_name, job.maintenance_plan, job.team, job.status, job.block),
		                 ("Maintenance", "Network Asset", self.pump.name, plan.name, self.crew, "Open", "N"))
		self.assertEqual(getdate(job.due_by), getdate(add_days(nowdate(), 5)))
		self.assertEqual([(c.task, c.answer_kind, c.unit) for c in job.checks][:2], [("Grease the bearings", "Done", None), ("Motor current", "Number", "A")])
		self.assertEqual(maintenance.make_due_jobs(SOC), [])  # one job at a time per asset and plan
		self.assertEqual(self.step_office(maintenance.make_jobs_now, plan.name), {"made": []})  # the office's button: the same rule
		frappe.set_user(BILLING_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, maintenance.make_jobs_now, plan.name)
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(getdate(frappe.db.get_value("Network Asset", other.name, "next_maintenance")), getdate(add_days(nowdate(), 5)))

	def test_a_plan_not_yet_due_or_switched_off_or_without_the_module_makes_none(self):
		later = self.plan(first_due=add_days(nowdate(), 30))
		self.assertEqual(maintenance.make_due_jobs(SOC), [])
		self.assertEqual(len(maintenance.make_due_jobs(SOC, today=add_days(nowdate(), 23))), 1)
		frappe.db.delete("Field Job", {"maintenance_plan": later.name})
		frappe.db.set_value("Maintenance Plan", later.name, {"first_due": nowdate(), "enabled": 0})
		self.assertEqual(maintenance.make_due_jobs(SOC), [])
		frappe.db.set_value("Maintenance Plan", later.name, "enabled", 1)
		licensing.store_ai_modules([], source="test")  # the module is off
		self.assertEqual(maintenance.make_due_jobs(SOC), [])
		licence_modules(licensing.COMPLAINTS)
		self.assertEqual(len(maintenance.make_due_jobs(SOC)), 1)

	def test_a_plan_by_running_hours_falls_due_on_the_hour_meter(self):
		plan = self.plan(interval_kind="Running hours", every=500, applies_to="One asset", asset=self.pump.name)
		self.assertEqual(maintenance.make_due_jobs(SOC), [])
		frappe.db.set_value("Network Asset", self.pump.name, "running_hours", 520)
		(name,) = maintenance.make_due_jobs(SOC)
		self.assertIsNone(self.job(name).due_by)
		self.step_office(maintenance.record_result, name, checks=self.ANSWERS, running_hours=530, note="Serviced")
		self.assertEqual(frappe.db.get_value("Network Asset", self.pump.name, "running_hours"), 530)
		self.assertEqual(maintenance.make_due_jobs(SOC), [])  # next at 1,030 hours
		frappe.db.set_value("Network Asset", self.pump.name, "running_hours", 1031)
		self.assertEqual(len(maintenance.make_due_jobs(SOC)), 1)
		self.assertEqual(maintenance.due_of(plan, frappe.get_doc("Network Asset", self.pump.name)).hours, 1030)


class IntegrationTestResults(MaintenanceCase):
	def test_the_phone_gets_the_checklist_and_done_takes_answers_parts_and_time(self):
		plan = self.plan()
		bearing = self.part()
		(name,) = maintenance.make_due_jobs(SOC)
		got = self.jobs()
		mine = next(j for j in got["jobs"] if j["id"] == name)
		self.assertEqual((mine["kind"], mine["asset"]["id"], mine["asset"]["name"], mine["asset"]["kind"]), ("Maintenance", self.pump.name, "Pump 1", "Pump"))
		self.assertEqual([(c["idx"], c["task"], c["answer_kind"], c["required"]) for c in mine["checklist"]][1:3],
		                 [(2, "Motor current", "Number", True), (3, "Any leak?", "Yes or No", True)])
		self.assertEqual((mine["checklist"][1]["unit"], mine["checklist"][1]["min_value"], mine["checklist"][1]["max_value"]), ("A", 4, 9))
		self.assertEqual([(p["id"], p["code"]) for p in got["parts"]], [(bearing.name, "BRG-6204")])
		self.step(name, "accept")
		self.photo(name)
		# a required task left out, a number that isn't one, a part the store doesn't have
		self.assertRaises(frappe.ValidationError, self.step, name, "done", checks=[{"idx": 1, "answer": "Done"}])
		self.assertRaises(frappe.ValidationError, self.step, name, "done", checks=[*self.ANSWERS[:1], {"idx": 2, "value": "high"}, *self.ANSWERS[2:]])
		self.assertRaises(frappe.ValidationError, self.step, name, "done", checks=self.ANSWERS, parts=[{"part": "NO-SUCH", "qty": 1}])
		done = self.step(name, "done", checks=frappe.as_json(self.ANSWERS), parts=[{"part": bearing.name, "qty": 2}], minutes=45, running_hours=1210.5)
		self.assertEqual(done["status"], "Done")
		job = self.job(name)
		self.assertEqual([(c.answer, c.out_of_range) for c in job.checks], [("Done", 0), ("11.5 A", 1), ("No", 0), ("Runs warm", 0)])
		self.assertEqual((job.minutes_spent, job.running_hours, job.parts_cost, job.result_note), (45, 1210.5, 1700, None))
		self.assertEqual([(p.part, p.qty, p.unit_cost, p.amount) for p in job.parts], [(bearing.name, 2, 850, 1700)])
		# the store and the asset (AST-05)
		self.assertEqual(frappe.db.get_value("Store Part", bearing.name, "stock_qty"), 8)
		mv = frappe.get_doc("Store Part Movement", job.parts[0].movement)
		self.assertEqual((mv.movement_type, mv.asset, mv.field_job, mv.balance_after), ("Issued", self.pump.name, name, 8))
		pump = frappe.get_doc("Network Asset", self.pump.name)
		self.assertEqual((pump.maintenance_cost, pump.running_hours, len(pump.maintenance)), (1700, 1210.5, 1))
		row = pump.maintenance[0]
		self.assertEqual((row.kind, row.cost, getdate(row.next_due)), ("Preventive", 1700, getdate(add_months(nowdate(), 3))))
		self.assertEqual(getdate(pump.next_maintenance), getdate(add_months(nowdate(), 3)))
		self.assertIn("Checklist completed", row.notes)
		# done: no new job until the next one falls due
		self.assertEqual(maintenance.make_due_jobs(SOC), [])
		self.assertEqual(len(maintenance.make_due_jobs(SOC, today=add_months(nowdate(), 3))), 1)
		self.assertEqual(maintenance.due_of(plan, pump).date, getdate(add_months(nowdate(), 3)))

	def test_the_office_records_a_result_without_a_photo_and_only_with_the_right(self):
		self.plan(checklist=[])
		(name,) = maintenance.make_due_jobs(SOC)
		frappe.set_user(BILLING_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, maintenance.record_result, name, note="Done")
		finally:
			frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, self.step_office, maintenance.record_result, name)  # nothing said and no checklist
		self.assertRaises(frappe.ValidationError, self.step_office, maintenance.record_result, name, note="Done", minutes=-5)
		out = self.step_office(maintenance.record_result, name, note="Serviced on site", minutes=30)
		job = self.job(name)
		self.assertEqual((out["status"], job.status, job.result_note, job.minutes_spent, job.events[-1].by), ("Done", "Done", "Serviced on site", 30, COMPLAINT_OFFICER))
		self.assertRaises(frappe.ValidationError, self.step_office, maintenance.record_result, name, note="Again")
		c = self.register()  # a complaint's job is finished through its complaint
		self.step_office(complaints.assign, c.name, team=self.crew)
		self.assertRaises(frappe.ValidationError, self.step_office, maintenance.record_result, self.job_of(c), note="x")

	def test_a_returned_job_waits_and_goes_out_again(self):
		self.plan()
		(name,) = maintenance.make_due_jobs(SOC)
		self.step(name, "accept")
		self.step(name, "cant_complete", reason="Part or material needed", note="No grease")
		self.assertEqual(self.job(name).status, "Returned")
		self.assertEqual(maintenance.make_due_jobs(SOC), [])  # it waits for the office
		again = self.step_office(fieldjobs.assign, name, team=self.crew)["name"]
		new = self.job(again)
		self.assertNotEqual(again, name)
		self.assertEqual((new.status, new.job_kind, len(new.checks), new.maintenance_plan), ("Open", "Maintenance", 4, self.job(name).maintenance_plan))
		self.assertRaises(frappe.ValidationError, self.step_office, fieldjobs.assign, name, team=self.crew)  # already out again


class IntegrationTestStore(MaintenanceCase):
	def test_stock_moves_only_through_movements_which_are_never_changed(self):
		p = self.part(stock=0)
		self.assertEqual(p.stock_qty, 0)
		p.stock_qty = 50  # not by typing
		p.save()
		self.assertEqual(p.stock_qty, 0)
		move = lambda kind, qty, **kw: frappe.get_doc({"doctype": "Store Part Movement", "part": p.name, "movement_type": kind, "qty": qty, **kw}).insert()  # noqa: E731
		r = move("Received", 10, unit_cost=900)
		self.assertEqual((r.balance_after, r.amount, r.society), (10, 9000, SOC))
		self.assertRaises(frappe.ValidationError, move, "Issued", 11)  # more than the store has
		self.assertRaises(frappe.ValidationError, move, "Received", 0)
		self.assertRaises(frappe.ValidationError, move, "Adjusted", -1)  # an adjustment says why
		i = move("Issued", 4, asset=self.pump.name)
		a = move("Adjusted", -1, note="Counted one short")
		p.reload()
		self.assertEqual((i.balance_after, i.unit_cost, i.amount, a.balance_after, p.stock_qty, p.unit_cost), (6, 900, 3600, 5, 5, 900))
		self.assertEqual(frappe.db.get_value("Network Asset", self.pump.name, "maintenance_cost"), 3600)
		i.qty = 1
		self.assertRaises(frappe.ValidationError, i.save)
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Store Part Movement", r.name)
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Store Part", p.name)
		self.assertRaises(frappe.ValidationError, self.part)  # the code again in this society


class IntegrationTestCorrectiveAndHistory(MaintenanceCase):
	def corrective(self, **kw):
		return self.step_office(maintenance.corrective_job, self.pump.name, **kw)["name"]

	def test_a_corrective_job_is_raised_on_an_asset_from_a_complaint_or_an_outage(self):
		self.assertRaises(frappe.ValidationError, self.step_office, maintenance.corrective_job, self.pump.name)  # what is wrong?
		frappe.set_user(BILLING_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, maintenance.corrective_job, self.pump.name, what="Noisy")
		finally:
			frappe.set_user("Administrator")
		own = self.job(self.corrective(what="Noisy bearing", team=self.crew))
		self.assertEqual((own.job_kind, own.priority, own.asset, own.team, own.origin_name, own.instructions), ("Corrective", "High", self.pump.name, self.crew, None, "Noisy bearing"))
		c = self.register()
		from_c = self.job(self.corrective(source_doctype="Complaint", source_name=c.name, team=self.crew))
		c.reload()
		self.assertEqual((from_c.origin_doctype, from_c.origin_name, from_c.priority, from_c.department), ("Complaint", c.name, c.priority, c.department))
		self.assertIn(c.complaint_title, from_c.instructions)
		self.assertEqual((c.events[-1].action, c.events[-1].internal), ("Corrective job", 1))
		o = self.step_office(lambda: frappe.get_doc({"doctype": "Outage", "society": SOC, "scope": "Whole Society", "cause": "Pump tripped"}).insert())
		from_o = self.job(self.corrective(source_doctype="Outage", source_name=o.name, team=self.crew))
		self.assertEqual((from_o.origin_doctype, from_o.origin_name), ("Outage", o.name))
		self.assertIn("Pump tripped", from_o.instructions)
		self.assertRaises(frappe.ValidationError, self.corrective, source_doctype="Property", source_name="x")
		# the phone works it like any job; with no checklist it needs a note
		self.step(own.name, "accept")
		self.photo(own.name)
		self.assertRaises(frappe.ValidationError, self.step, own.name, "done")
		self.step(own.name, "done", note="Bearing changed")
		pump = frappe.get_doc("Network Asset", self.pump.name)
		self.assertEqual((pump.maintenance[-1].kind, pump.maintenance[-1].next_due), ("Repair", None))
		# history (AST-06) and the dashboard (AST-07): three corrective jobs in 90 days
		h = maintenance.history(self.pump.name)
		self.assertEqual((len(h["jobs"]), h["faults"], [x["name"] for x in h["complaints"]], [x["name"] for x in h["outages"]]), (3, 3, [c.name], [o.name]))
		d = maintenance.dashboard(SOC)
		self.assertEqual([(a.name, a.faults) for a in d.repeats], [(self.pump.name, 3)])
		tab = servicedash.field_tab(SOC, frappe.utils.now_datetime())
		tiles = {t["key"]: t["value"] for t in tab["tiles"]}
		self.assertEqual((tiles["repeated_faults"], tiles["maintenance_overdue"], tiles["maintenance_soon"]), (1, 0, 0))
		self.assertEqual(tab["tables"][-1]["rows"][0]["cells"][:4], ["Pump 1", "Pump", "", 3])

	def test_the_dashboard_counts_maintenance_overdue_and_coming_up(self):
		self.plan(first_due=add_days(nowdate(), -3))
		self.asset("Pump 2")
		made = maintenance.make_due_jobs(SOC)
		frappe.db.set_value("Field Job", made[1], "due_by", f"{add_days(nowdate(), 4)} 23:59:59")
		d = maintenance.dashboard(SOC)
		self.assertEqual((d.overdue, d.soon), ([made[0]], [made[1]]))
		h = maintenance.history(self.pump.name)
		self.assertEqual([(p["plan"], p["due"], p["last"]) for p in h["plans"]], [("Pump service", add_days(nowdate(), -3), None)])
		frappe.set_user(FIELD_STAFF)  # field staff read an asset; the history follows the asset's own permission
		try:
			self.assertEqual(len(maintenance.history(self.pump.name)["jobs"]), 1)
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(field_v1.VERSION, "1.5.0")
