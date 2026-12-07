# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Court holds after go-live (increment 36). User's decisions, 2026-11-20: "on hold will be a separate transaction just like the
installments or bill correction or due date extension. it would also generate a revised bill", and the held amount "is part of total
receivables but it is not part of payable amount unless its withdrawn".

House N 2308 (spec test case 1): the October bill is 22,260 current + 1,104 arrears = 23,364, issued 01-11-2026, due 15-11-2026;
the surcharge is 8% of the current bill (1,781)."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe

from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import account, approval, bill_print, corrections, gl, held, mis
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import BILLING_MANAGER, BILLING_OFFICER, GENERAL_MANAGER, act

REC, HELD = "CH-1200", "CH-1250"


@contextmanager
def today(date):
	with patch.object(corrections, "nowdate", return_value=date), patch.object(account, "nowdate", return_value=date), \
			patch.object(held, "nowdate", return_value=date):
		yield


class IntegrationTestCourtHold(BillingCase):
	def setUp(self):
		super().setUp()
		create_default_reason_codes()
		for code, name in ((REC, "Customer receivables"), (HELD, "Held receivables")):
			if not frappe.db.exists("Ledger Account", code):
				frappe.get_doc({"doctype": "Ledger Account", "account_code": code, "account_name": name, "account_type": "Receivable"}).insert()
		frappe.db.set_value("Society", SOC, {"surcharge_rule": "Nothing paid by the due date", "grace_days": 0,
		                                     "receivables_account": REC, "held_receivables_account": HELD})
		frappe.clear_document_cache("Society", SOC)
		self.september_posted_with_arrears()
		self.month_reading("2026-10-01", 3905)
		self.fpa("2026-10-01", 1.30)
		self.october = self.bill(self.post(self.make_run("2026-10-01", "2026-11-01")))
		self.assertEqual((self.october.current_amount, self.october.arrears, self.october.payable_within_due), (22_260, 1_104, 23_364))

	def hold(self, amount, maker=BILLING_OFFICER, **kw):
		frappe.set_user(maker)
		doc = frappe.get_doc({"doctype": "Court Hold", "connection": self.conn, "amount": amount, "court_order": "WP 4471/2025 (LHC)",
		                      "court_order_date": "2026-11-05", "remarks": "The court set the disputed detection charges aside", **kw}).insert()
		frappe.set_user("Administrator")
		return doc

	def approved(self, doc, maker=BILLING_OFFICER, approver=BILLING_MANAGER):
		act(doc, "Submit for Approval", maker)
		act(doc, "Approve", approver)
		doc.reload()
		return doc

	def test_a_hold_on_the_arrears_reissues_the_bill_without_it(self):
		with today("2026-11-10"):
			doc = self.hold(1_000)
			self.assertEqual((doc.owed_now, doc.surcharge_reversed, doc.held_from_arrears, doc.held_from_current, doc.payable_after),
			                 (23_364, 0, 1_000, 0, 22_364))
			self.assertEqual((doc.bill, str(doc.new_due_date), doc.consumer_name, doc.society), (self.october.name, "2026-11-15", doc.consumer_name, SOC))
			self.approved(doc)
			info = account.enquiry(self.conn)
		# out of what is owed, into the held amounts: part of the receivable, not payable
		e = frappe.get_doc("Customer Ledger Entry", doc.ledger_entry)
		self.assertEqual((e.entry_type, e.amount, e.d_arrears, e.voucher_type, e.voucher_no), ("Held by court order", -1_000, -1_000, "Court Hold", doc.name))
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn)), (22_364, 1_000))
		self.assertEqual(gl.lines_for(e.name), [(HELD, 1_000, 0), (REC, 0, 1_000)])
		ha = frappe.get_doc("Held Amount", doc.held_amount)
		self.assertEqual((ha.status, ha.amount, ha.court_order, ha.court_hold, ha.hold_entry, str(ha.held_on)),
		                 ("Held", 1_000, "WP 4471/2025 (LHC)", doc.name, e.name, "2026-11-10"))
		# the revised bill: same charges, the held amount taken off, the same due date (user, 2026-11-21); the earlier version stays, Superseded
		new, old = frappe.get_doc("Utility Bill", doc.revised_bill), frappe.get_doc("Utility Bill", self.october.name)
		self.assertEqual((new.revises, new.revision_no, new.court_hold, new.connection, str(new.issue_date), str(new.due_date)),
		                 (old.name, 2, doc.name, self.conn, "2026-11-10", "2026-11-15"))
		self.assertEqual((new.current_amount, new.arrears, new.held_deducted, new.other_since_issue, new.payable_within_due,
		                  new.surcharge_amount, new.payable_after_due, new.court_held, new.ledger_entry),
		                 (22_260, 1_104, 1_000, 0, 22_364, 1_781, 24_145, 1_000, old.ledger_entry))
		self.assertEqual((old.status, old.docstatus, old.superseded_by), ("Superseded", 2, new.name))
		self.assertEqual((info["bill"], info["payable_within_due"]), (new.name, 22_364))  # payment channels ask for the revised amount
		html = bill_print.bill_html(new.name)
		for text in ("Revised, version 2", "Less: amount on hold", "On hold, not payable: Rs 1,000", "22,364"):
			self.assertIn(text, html)

	def test_a_part_paid_bill_past_its_due_date_is_still_revised(self):
		with today("2026-11-20"):
			account.apply_surcharges(as_of="2026-11-20", society=SOC)
			self.october.reload()
			surcharge = frappe.get_doc("Customer Ledger Entry", self.october.surcharge_entry)
			self.assertEqual(surcharge.amount, 1_781)
			self.pay(5_000, "2026-11-20")  # owes 23,364 + 1,781 - 5,000 = 20,145
			doc = self.hold(3_000)
			# the latest bill's surcharge is reversed (the revised bill has its own); 1,104 from the arrears, 1,896 from the current bill
			self.assertEqual((doc.owed_now, doc.surcharge_reversed, doc.held_from_arrears, doc.held_from_current, doc.payable_after),
			                 (20_145, 1_781, 1_104, 1_896, 15_364))
			self.approved(doc, maker=BILLING_MANAGER, approver=GENERAL_MANAGER)
		self.assertTrue(frappe.db.get_value("Customer Ledger Entry", surcharge.name, "reversed_by"))
		new = frappe.get_doc("Utility Bill", doc.revised_bill)
		# the 5,000 paid shows as an entry since the earlier version; the surcharge is 8% of the current bill still payable (15,364)
		self.assertEqual((new.held_deducted, new.other_since_issue, new.payable_within_due, new.surcharge_amount, str(new.due_date),
		                  new.surcharge_status, new.surcharge_entry), (3_000, -5_000, 15_364, 1_229, "2026-11-15", "Not due yet", None))
		self.assertEqual(account.balance(self.conn), 15_364)
		# the due date is unchanged and already past, so the next daily run charges the revised bill's own, lower surcharge
		self.assertEqual(account.apply_surcharges(as_of="2026-11-21", society=SOC), 1)
		new.reload()
		self.assertEqual((new.surcharge_status, frappe.db.get_value("Customer Ledger Entry", new.surcharge_entry, "amount")), ("Posted", 1_229))
		self.assertEqual(account.balance(self.conn), 15_364 + 1_229)

	def test_released_it_comes_back_into_the_arrears(self):
		with today("2026-11-10"):
			doc = self.approved(self.hold(1_000))
			frappe.set_user(BILLING_MANAGER)
			ha = frappe.get_doc("Held Amount", doc.held_amount)
			self.assertEqual(ha.release("The court dismissed the petition"), "Released")
		frappe.set_user("Administrator")
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn)), (23_364, 0))

	# ---- v1.7.4: a hold by the society; Withdraw Deferred Amount
	def test_the_society_holds_an_amount_by_its_own_decision(self):
		with today("2026-11-10"):
			doc = self.approved(self.hold(1_000, hold_type="Society decision", court_order="EC 14/2026"))
		ha = frappe.get_doc("Held Amount", doc.held_amount)
		self.assertEqual((ha.hold_type, ha.court_order, ha.status), ("Society decision", "EC 14/2026", "Held"))
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn)), (22_364, 1_000))
		# v1.7.6: the ledger says who held it; the journal is the same as for a court order
		e = frappe.get_doc("Customer Ledger Entry", doc.ledger_entry)
		self.assertEqual((e.entry_type, e.amount, e.remarks), ("Held by society decision", -1_000, "Held by the society's decision EC 14/2026"))
		self.assertEqual(gl.lines_for(e.name), [(HELD, 1_000, 0), (REC, 0, 1_000)])
		# the patch for holds posted before v1.7.6 relabels such an entry and leaves a court order's alone
		from utility_billing.patches.v1_7 import society_hold_entries  # noqa: PLC0415

		frappe.db.set_value("Customer Ledger Entry", e.name, "entry_type", "Held by court order", update_modified=False)
		society_hold_entries.execute()
		self.assertEqual(frappe.db.get_value("Customer Ledger Entry", e.name, "entry_type"), "Held by society decision")
		new = frappe.get_doc("Utility Bill", doc.revised_bill)
		self.assertIn("society", new.reissue_reason)
		self.assertIn("On hold, not payable: Rs 1,000", bill_print.bill_html(new.name))
		court = frappe.get_doc("Court Hold", self.approved(self.hold(100)).name)
		self.assertEqual(court.hold_type, "Court order")  # the default
		society_hold_entries.execute()
		self.assertEqual(frappe.db.get_value("Customer Ledger Entry", court.ledger_entry, "entry_type"), "Held by court order")

	def withdrawal(self, held_amount, amount=None, maker=BILLING_OFFICER):
		frappe.set_user(maker)
		try:
			return frappe.get_doc({"doctype": "Withdraw Deferred Amount", "held_amount": held_amount, "amount": amount,
			                       "reason": "The consumer agreed to pay this part"}).insert()
		finally:
			frappe.set_user("Administrator")

	def test_part_of_a_held_amount_is_withdrawn_for_payment_and_the_bill_is_revised(self):
		"""User, 2026-12-07: "partial withdrawal should also be allowed (for recovery purpose)"; "revised bill will be issued"."""
		with today("2026-11-10"):
			hold = self.approved(self.hold(1_000))
			w = self.withdrawal(hold.held_amount, 400)
			self.assertEqual((w.held_now, w.amount, w.remaining_held, w.bill, str(w.due_date), w.hold_type, w.connection, w.workflow_state),
			                 (1_000, 400, 600, hold.revised_bill, "2026-11-15", "Court order", self.conn, "Draft"))
			with self.assertRaises(frappe.ValidationError) as cm:
				self.withdrawal(hold.held_amount, 100)
			self.assertIn("already open", str(cm.exception))
			act(w, "Submit for Approval", BILLING_OFFICER)
			self.assertEqual(held.held_of(self.conn), 1_000)  # nothing happens before approval
			with self.assertRaises(Exception):
				act(w, "Approve", BILLING_OFFICER)
			act(w, "Approve", BILLING_MANAGER)
			w.reload()
			info = account.enquiry(self.conn)
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn)), (22_764, 600))
		part, rest = frappe.get_doc("Held Amount", w.released_part), frappe.get_doc("Held Amount", hold.held_amount)
		self.assertEqual((part.status, part.amount, part.split_from, part.ledger_entry, part.court_hold, rest.status, rest.amount),
		                 ("Released", 400, rest.name, w.ledger_entry, hold.name, "Held", 600))
		e = frappe.get_doc("Customer Ledger Entry", w.ledger_entry)
		self.assertEqual((e.entry_type, e.amount, e.d_arrears, e.voucher_type, e.voucher_no), ("Hold released", 400, 400, "Held Amount", part.name))
		self.assertEqual(gl.lines_for(e.name), [(REC, 400, 0), (HELD, 0, 400)])
		new = frappe.get_doc("Utility Bill", w.revised_bill)
		self.assertEqual((new.revises, new.payable_within_due, new.court_held, str(new.due_date), str(new.issue_date), w.remaining_held),
		                 (hold.revised_bill, 22_764, 600, "2026-11-15", "2026-11-10", 600))
		self.assertEqual((info["bill"], info["payable_within_due"]), (new.name, 22_764))  # payment channels ask for the revised amount
		self.assertIn("On hold, not payable: Rs 600", bill_print.bill_html(new.name))
		# the reports of a day before the withdrawal still show the whole amount held
		self.assertEqual((held.held_as_of(SOC, "2026-11-10")[self.conn], held.held_as_of(SOC, frappe.utils.nowdate())[self.conn]), (1_000, 600))

	def test_all_of_a_held_amount_is_withdrawn_and_no_more_than_is_held(self):
		with today("2026-11-10"):
			hold = self.approved(self.hold(1_000))
			with self.assertRaises(frappe.ValidationError) as cm:
				self.withdrawal(hold.held_amount, 1_001)
			self.assertIn("is held", str(cm.exception))
			w = self.approved(self.withdrawal(hold.held_amount))  # no amount: all of it
		self.assertEqual((w.amount, w.remaining_held, w.released_part), (1_000, 0, hold.held_amount))
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn), frappe.db.get_value("Held Amount", hold.held_amount, "status")), (23_364, 0, "Released"))
		self.assertEqual(frappe.db.get_value("Utility Bill", w.revised_bill, "payable_within_due"), 23_364)
		with self.assertRaises(frappe.ValidationError):
			self.withdrawal(hold.held_amount)
		with self.assertRaises(frappe.ValidationError):
			w.cancel()

	def test_a_resident_asks_from_the_app_and_the_held_amount_is_payable_at_once(self):
		"""User, 2026-12-07: a resident's request is applied by the system, and the revised amount is payable on every channel."""
		from utility_billing.utility_billing import planrequests, withdrawals  # noqa: PLC0415

		with today("2026-11-10"):
			hold = self.approved(self.hold(1_000, hold_type="Society decision", court_order="EC 14/2026"))
			v = planrequests.view(self.conn)
			self.assertEqual(([(h["id"], h["amount"], h["placed_by"], h["reference"]) for h in v["held"]], v["payable"]),
			                 ([(hold.held_amount, 1_000, "Society decision", "EC 14/2026")], 22_364))
			with self.assertRaises(frappe.ValidationError):
				withdrawals.resident_withdraw_held("NOT-THIS-ACCOUNT", None, hold.held_amount, app_id="APP-WDA-0000")
			w = withdrawals.resident_withdraw_held(self.conn, None, hold.held_amount, amount=250, source="App", app_id="APP-WDA-0001")
			again = withdrawals.resident_withdraw_held(self.conn, None, hold.held_amount, amount=250, source="App", app_id="APP-WDA-0001")
			v = planrequests.view(self.conn)
		w.reload()
		self.assertEqual((w.docstatus, w.workflow_state, w.source, w.amount, w.remaining_held, again.name), (1, "Approved", "App", 250, 750, w.name))
		self.assertEqual(([(h["id"], h["amount"]) for h in v["held"]], v["payable"], account.balance(self.conn)), ([(hold.held_amount, 750)], 22_614, 22_614))

	def test_the_next_bill_shows_the_held_amount_for_information_only(self):
		with today("2026-11-10"):
			self.approved(self.hold(1_000))
		self.pay(22_364, "2026-11-12")
		self.month_reading("2026-11-01", 4100)
		self.fpa("2026-11-01", 1.30)
		nov = self.bill(self.post(self.make_run("2026-11-01", "2026-12-01")))
		self.assertEqual((nov.court_held, nov.arrears, nov.payable_within_due), (1_000, 0, nov.current_amount))
		self.assertIn("On hold, not payable: Rs 1,000", bill_print.bill_html(nov.name))

	def test_the_receivables_reports_add_the_held_amount(self):
		with today("2026-11-10"):
			self.approved(self.hold(1_000))
		total = mis.arrears_ageing(frappe._dict(society=SOC, as_of="2026-11-10"))["data"][-1]
		self.assertEqual((total["held"], total["receivable"]), (1_000, round(total["total"] + 1_000, 2)))
		self.assertEqual(round(total["total"], 2), 22_364)
		dash = mis.dashboard(frappe._dict(society=SOC, month="2026-11-10"))
		values = {s["label"]: s["value"] for s in dash["summary"]}
		self.assertEqual(values["On hold (not payable)"], 1_000)
		self.assertEqual(values["Total receivable (owed + held)"], round(values["Total owed by consumers"] + 1_000, 2))

	def test_the_defaulters_report_shows_the_held_amount_beside_what_is_owed(self):
		"""Increment 39 (user, 2026-11-21): the held amount is shown, but only what is payable decides who is a defaulter."""
		with today("2026-11-10"):
			self.approved(self.hold(1_000))  # the revised bill keeps the due date, 15-11-2026
		f = frappe._dict(society=SOC, as_of="2026-12-10", min_amount=1, min_days=1)
		row = [r for r in mis.defaulters(f)["data"] if r.get("connection") == self.conn][0]
		self.assertEqual((row["owed"], row["held"], row["receivable"]), (22_364, 1_000, 23_364))
		total = mis.defaulters(f)["data"][-1]
		self.assertEqual((total["held"], total["receivable"]), (1_000, round(total["owed"] + 1_000, 2)))
		self.assertFalse([r for r in mis.defaulters(frappe._dict(f, min_amount=22_365))["data"] if r.get("connection") == self.conn])  # held isn't counted

	def test_the_defaulters_and_recovery_page_shows_the_held_amount(self):
		"""Increment 40 (user, 2026-11-21): beside what is owed on each account, and in a summary card; not recovered."""
		from utility_billing.utility_billing import recovery  # noqa: PLC0415

		frappe.db.set_value("Society", SOC, {"defaulter_min_amount": 1, "defaulter_min_days": 1})
		frappe.clear_document_cache("Society", SOC)
		with today("2026-11-10"):
			self.approved(self.hold(1_000))
		row = [r for r in recovery.accounts(SOC, "2026-12-10", include_all=True) if r["connection"] == self.conn][0]
		self.assertEqual((row["owed"], row["held"]), (22_364, 1_000))
		page = recovery.get_recovery(society=SOC, as_of="2026-12-10", show="all")
		self.assertEqual((page["cards"]["held"], page["cards"]["held_accounts"]), (1_000, 1))
		self.assertEqual([r["held"] for r in page["rows"] if r["connection"] == self.conn], [1_000])

	def test_the_mis_reports_show_the_held_amount(self):
		"""Increment 41 (user, 2026-11-21: "add held amounts to the MIS reports too")."""
		with today("2026-11-10"):
			doc = self.approved(self.hold(1_000))
		with today("2026-11-25"), patch.object(held, "now_datetime", return_value=frappe.utils.get_datetime("2026-11-25 11:00:00")):
			frappe.set_user(BILLING_MANAGER)
			frappe.get_doc("Held Amount", doc.held_amount).release("The court dismissed the petition")
			frappe.set_user("Administrator")
		# the register: still held on the 20th, released by the 30th
		reg = lambda as_of, **kw: mis.held_register(frappe._dict(society=SOC, as_of=as_of, **kw))  # noqa: E731
		r = [x for x in reg("2026-11-20")["data"] if x.get("name") == doc.held_amount][0]
		self.assertEqual((r["connection"], r["amount"], r["status"], r["still_held"], r["days"], r["source"], r["decided_on"]),
		                 (self.conn, 1_000, "Held", 1_000, 10, f"Court hold {doc.name}", None))
		cards = {c["label"]: c["value"] for c in reg("2026-11-20")["summary"]}
		self.assertEqual((cards["Still held (part of the receivable, not payable)"], cards["Accounts with an amount held"]), (1_000, 1))
		later = reg("2026-11-30")
		r = [x for x in later["data"] if x.get("name") == doc.held_amount][0]
		self.assertEqual((r["status"], r["still_held"], r["days"], str(r["decided_on"])), ("Released", 0, 15, "2026-11-25"))
		self.assertEqual({c["label"]: c["value"] for c in later["summary"]}["Released into the arrears"], 1_000)
		self.assertFalse(reg("2026-11-30", status="Held")["data"])
		self.assertFalse(reg("2026-11-09")["data"])  # not yet held
		# the corrections register: the court hold and its release
		# the register dates a court hold by when it was entered, which in a test is the real day: reach up to today
		cr = mis.corrections_register(frappe._dict(society=SOC, from_date="2026-11-01", to_date=max("2026-11-30", frappe.utils.nowdate())))["data"]
		self.assertEqual(sorted((x["kind"], x["amount"]) for x in cr if x["kind"] in ("Court hold", "Hold released")),
		                 [("Court hold", -1_000), ("Hold released", 1_000)])
		# the consumer statement: held, beside what is owed on all accounts, while it is held
		consumer = frappe.db.get_value("Connection", self.conn, "consumer")
		st = lambda to: {c["label"]: c["value"] for c in mis.consumer_statement(frappe._dict(consumer=consumer, to_date=to))["summary"]}  # noqa: E731
		on_20th = st("2026-11-20")
		self.assertEqual((on_20th["On hold (not payable)"], on_20th["Total receivable (owed + held)"]),
		                 (1_000, round(on_20th["Owed on all accounts"] + 1_000, 2)))
		self.assertNotIn("On hold (not payable)", st("2026-11-30"))

	def test_no_dues_counts_the_amount_on_hold(self):
		"""v1.7.7: the ledger is cleared but Rs 1,000 is on hold: dues are not clear, so no no-dues certificate."""
		from utility_billing.utility_billing import servicereq  # noqa: PLC0415

		with today("2026-11-10"):
			self.approved(self.hold(1_000))
			self.pay(account.balance(self.conn), "2026-11-10")
		self.assertEqual((account.balance(self.conn), servicereq.dues(self.conn)), (0, 1_000))
		with self.assertRaisesRegex(frappe.ValidationError, "1,000.00 of it on hold"):
			servicereq.check_no_dues(frappe._dict(connection=self.conn))

	def test_what_is_refused(self):
		with today("2026-11-10"):
			self.assertRaises(frappe.ValidationError, self.hold, 30_000)  # more than is owed
			self.assertRaises(frappe.ValidationError, self.hold, 1_000, court_order=" ")
			doc = self.hold(1_000)
			self.assertRaises(frappe.ValidationError, self.hold, 500)  # one open hold per account
			act(doc, "Submit for Approval", BILLING_OFFICER)
			self.assertRaises(Exception, act, doc, "Approve", BILLING_OFFICER)  # a Billing Officer doesn't approve
			doc.reload()
			self.assertEqual(doc.workflow_state, "Pending Approval")
			act(doc, "Approve", BILLING_MANAGER)
			doc.reload()
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, doc.cancel)  # released or written off on the Held Amount, never undone

	# ---- increment 45: a dispute that goes to court is taken over by a court hold (user, 2026-11-21 and 2026-11-24)
	def dispute(self, amount=1_000):
		frappe.set_user(BILLING_OFFICER)
		d = frappe.get_doc({"doctype": "Bill Dispute", "connection": self.conn, "bill": self.october.name, "disputed_amount": amount,
		                    "reason": "Detection charges the consumer denies"}).insert()
		frappe.set_user("Administrator")
		return d

	def test_a_dispute_taken_to_court_closes_when_its_hold_is_approved(self):
		from utility_billing.utility_billing import consumer360  # noqa: PLC0415

		alerts = lambda: [a["text"] for a in consumer360.overview(self.conn)["alerts"]]  # noqa: E731
		with today("2026-11-10"):
			d = self.dispute()
			doc = self.hold(1_000, bill_dispute=d.name)
			act(doc, "Submit for Approval", BILLING_OFFICER)
			d.reload()
			self.assertEqual((d.status, d.court_hold), ("Open", None))  # still the society's dispute until the hold is approved
			self.assertIn(f"Bill dispute {d.name}", alerts())
			act(doc, "Approve", BILLING_MANAGER)
		d.reload()
		doc.reload()
		self.assertEqual((d.status, d.court_hold, d.resolved_by), ("Referred to court", doc.name, BILLING_MANAGER))
		self.assertEqual(d.resolution, f"Taken to court (order WP 4471/2025 (LHC)). Rs 1,000 set aside by court hold {doc.name}.")
		self.assertTrue(d.resolved_on)
		self.assertEqual((account.balance(self.conn), held.held_of(self.conn)), (22_364, 1_000))
		self.assertNotIn(f"Bill dispute {d.name}", alerts())  # a decided dispute is no longer an alert on Consumer 360
		# decided: it can't be decided again, and no second hold can follow it
		frappe.set_user(BILLING_MANAGER)
		self.assertRaisesRegex(frappe.ValidationError, "already decided", d.resolve, "Withdrawn", "The consumer withdrew it")
		frappe.set_user("Administrator")
		with today("2026-11-11"):
			self.assertRaisesRegex(frappe.ValidationError, "already decided", self.hold, 500, bill_dispute=d.name)

	def test_a_rejected_hold_leaves_its_dispute_open_and_a_wrong_dispute_is_refused(self):
		with today("2026-11-10"):
			d = self.dispute()
			doc = self.hold(1_000, bill_dispute=d.name)
			act(doc, "Submit for Approval", BILLING_OFFICER)
			frappe.set_user(BILLING_MANAGER)
			approval.set_rejection_reason(doc.doctype, doc.name, "The order isn't on file yet")
			frappe.set_user("Administrator")
			act(doc, "Reject", BILLING_MANAGER)
			d.reload()
			self.assertEqual((d.status, d.court_hold), ("Open", None))
			# the Billing Manager then decides it the usual way
			frappe.set_user(BILLING_MANAGER)
			self.assertEqual(d.resolve("Withdrawn", "The consumer withdrew it"), "Withdrawn")
		frappe.set_user("Administrator")

	def test_a_dispute_of_another_account_is_refused(self):
		other = self.dispute(500)
		frappe.db.set_value("Bill Dispute", other.name, "connection", "0000000000")  # as if it were another account's
		with today("2026-11-10"):
			self.assertRaisesRegex(frappe.ValidationError, "isn't a dispute of account", self.hold, 500, bill_dispute=other.name)

	def test_the_held_receivables_account_is_needed(self):
		frappe.db.set_value("Society", SOC, "held_receivables_account", None)
		frappe.clear_document_cache("Society", SOC)
		with today("2026-11-10"):
			doc = self.hold(1_000)
			act(doc, "Submit for Approval", BILLING_OFFICER)
			self.assertRaises(Exception, act, doc, "Approve", BILLING_MANAGER)
		self.assertEqual(account.balance(self.conn), 23_364)
