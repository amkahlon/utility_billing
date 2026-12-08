# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Tests for v1.7's management mode in the staff app (FS-MGT-01 to 08, FS-RPT-48): the manage tab and its second sign-in step,
the figures and their lists, approvals from the phone, the managers' alerts, the board pack and the Board Member role.

On the billing test case: house N 2308 with September posted and Rs 1,104 left unpaid."""

import base64
from unittest.mock import patch

import frappe
import pyotp
from frappe import twofactor
from frappe.tests import UnitTestCase
from frappe.utils.password import update_password

from utility_billing.api import field_v1, manage_v1
from utility_billing.install import create_default_reason_codes
from utility_billing.utility_billing import boardpack, mgmt_alerts, staff_push
from utility_billing.utility_billing.test_billing import SOC, BillingCase
from utility_billing.utility_billing.testing import (
	ACCOUNTS_OFFICER,
	BILLING_MANAGER,
	BILLING_OFFICER,
	BOARD_MEMBER,
	FIELD_STAFF,
	GENERAL_MANAGER,
	act,
)

PWD = "Mgmt-Mode-4k!Zr8w"


class UnitTestManagementRules(UnitTestCase):
	def test_the_roles_and_the_records_agree(self):
		self.assertEqual(field_v1.VERSION, "1.8.0")
		self.assertEqual(field_v1.MANAGE_ROLES[-1], field_v1.BOARD_ROLE)
		self.assertTrue(all(frappe.db.exists("Role", r) for r in field_v1.MANAGE_ROLES))
		self.assertEqual(frappe.db.get_value("Role", "Board Member", "desk_access"), 0)  # no desk for a board member
		meta = frappe.get_meta("Management Alert Setting")
		self.assertTrue(all(meta.has_field(k) for k in mgmt_alerts.CHOICES))
		self.assertEqual({k: v for k, v in mgmt_alerts.CHOICES.items() if k in mgmt_alerts.SWITCHES}, {"escalated_complaints": 1, "outages": 1, "approvals_waiting": 1})
		from utility_billing.utility_billing import mis

		self.assertTrue(all(k in mis.REPORTS for k in manage_v1.LISTS))
		self.assertIn("utility_billing.utility_billing.mgmt_alerts.daily", frappe.get_hooks("scheduler_events")["daily"])
		self.assertIn("utility_billing.utility_billing.boardpack.monthly", frappe.get_hooks("scheduler_events")["daily"])


class ManagementCase(BillingCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)  # also when setUp itself fails, so the next test starts clean
		super().setUp()
		if not frappe.db.exists("Has Role", {"parent": BOARD_MEMBER, "parenttype": "User", "role": "Board Member"}):  # the database, not the cache
			frappe.get_doc("User", BOARD_MEMBER).add_roles("Board Member")
		create_default_reason_codes()
		self.september_posted_with_arrears()
		for u in (GENERAL_MANAGER, BILLING_MANAGER, BILLING_OFFICER, ACCOUNTS_OFFICER, BOARD_MEMBER, FIELD_STAFF):
			update_password(u, PWD)
		self.month = frappe.db.get_value("Utility Bill", {"society": SOC, "docstatus": 1}, "billing_month", order_by="billing_month desc")
		self.gm = self.sign_in(GENERAL_MANAGER, "PHONE-GM")
		self.board = self.sign_in(BOARD_MEMBER, "PHONE-BOARD")

	def sign_in(self, user, device, **kw):
		frappe.set_user("Guest")
		try:
			return field_v1.login(usr=user, pwd=PWD, device_id=device, device_name="Test phone", app_version="1.2.0", **kw)
		finally:
			frappe.set_user("Administrator")

	def call(self, fn, token, **kw):
		frappe.set_user("Guest")
		try:
			return fn(field_token=token["token"], **kw)
		finally:
			frappe.set_user("Administrator")

	def credit_note(self, amount=100, by=BILLING_OFFICER):
		note = frappe.get_doc({"doctype": "Account Adjustment", "note_type": "Credit Note", "connection": self.conn, "bucket": "Current bill",
		                       "amount": amount, "reason_code": "BILL-ERROR", "remarks": "Arrears charged twice"})
		frappe.set_user(by)
		try:
			note.insert()
		finally:
			frappe.set_user("Administrator")
		act(note, "Submit for Approval", by)
		note.reload()
		return note


class IntegrationTestManageTab(ManagementCase):
	def test_the_manage_tab_is_for_the_management_roles(self):
		self.assertEqual(self.gm["tabs"], {"readings": False, "jobs": False, "gate": False, "manage": True, "review": True})  # a manager needs no field role
		self.assertEqual(self.board["tabs"]["manage"], True)
		self.assertEqual(self.gm["api_version"], "1.8.0")
		with self.assertRaises(frappe.PermissionError):  # a manager has no jobs tab
			self.call(field_v1.jobs, self.gm)
		with self.assertRaises(field_v1.PhoneRefused):  # an officer isn't a manager, a reader or field staff
			self.sign_in(BILLING_OFFICER, "PHONE-BO")

	def test_field_staff_get_no_management_figures(self):
		from utility_billing.utility_billing import licensing
		from utility_billing.utility_billing.testing import licence_modules

		licence_modules(licensing.COMPLAINTS)
		self.addCleanup(frappe.clear_document_cache, "Licence Settings", "Licence Settings")
		staff = self.sign_in(FIELD_STAFF, "PHONE-FS")
		self.assertEqual(staff["tabs"]["manage"], False)
		for fn in (manage_v1.home, manage_v1.approvals, manage_v1.board_packs, manage_v1.alerts_get, manage_v1.insights):
			with self.assertRaises(frappe.PermissionError):
				self.call(fn, staff)

	def test_the_second_sign_in_step_where_two_factor_is_on(self):
		keep = patch.object(frappe.db, "commit")  # the platform's two-factor helpers commit; a test must leave nothing behind
		keep.start()
		self.addCleanup(keep.stop)
		frappe.db.set_single_value("System Settings", "enable_two_factor_auth", 1)
		frappe.db.set_value("Role", "General Manager", "two_factor_auth", 1)
		frappe.clear_cache()
		self.addCleanup(frappe.clear_cache)
		self.assertTrue(field_v1.second_factor_on(GENERAL_MANAGER))
		self.assertFalse(field_v1.second_factor_on(BOARD_MEMBER))
		with self.assertRaises(field_v1.PhoneRefused) as cm:  # never set the authenticator up at the desk
			self.sign_in(GENERAL_MANAGER, "PHONE-GM2", otp="123456")
		self.assertIn("authenticator app first", str(cm.exception))
		twofactor.set_default(GENERAL_MANAGER + "_otplogin", 1)
		secret = twofactor.get_otpsecret_for_(GENERAL_MANAGER)
		first = self.sign_in(GENERAL_MANAGER, "PHONE-GM2")
		self.assertEqual((first.get("otp_needed"), first.get("token")), (True, None))  # the password alone gives no token
		wrong = "000000" if pyotp.TOTP(secret).now() != "000000" else "111111"
		with self.assertRaises(frappe.AuthenticationError):
			self.sign_in(GENERAL_MANAGER, "PHONE-GM2", otp=wrong)
		signed = self.sign_in(GENERAL_MANAGER, "PHONE-GM2", otp=pyotp.TOTP(secret).now()[:3] + " " + pyotp.TOTP(secret).now()[3:])  # typed with a space
		self.assertTrue(signed["token"] and signed["tabs"]["manage"])
		self.assertTrue(self.sign_in(BOARD_MEMBER, "PHONE-BOARD2")["token"])  # a role without two-factor signs in as before


class IntegrationTestFiguresAndLists(ManagementCase):
	def test_home_gives_the_dashboard_figures_and_what_the_user_may_open(self):
		h = self.call(manage_v1.home, self.gm, society=SOC, month=str(self.month))
		self.assertEqual((h["society"], h["month"], len(h["headline"])), (SOC, str(self.month), 4))
		self.assertEqual([c["key"] for c in h["headline"]], ["billed", "efficiency", "losses", "receivable"])
		by = {c["key"]: c for c in h["headline"]}
		self.assertEqual((by["billed"]["list"], by["receivable"]["list"]), ("bill_register", "arrears_ageing"))
		self.assertGreater(by["billed"]["raw"], 0)
		self.assertEqual(len(h["series"]), 12)
		self.assertEqual((h["approvals_waiting"], h["can"]["lists"], h["can"]["approve"], h["can"]["ask"]), (0, True, True, False))
		self.assertTrue(any(s["name"] == SOC for s in h["societies"]))
		b = self.call(manage_v1.home, self.board, society=SOC, month=str(self.month))
		self.assertEqual([c["value"] for c in b["headline"]], [c["value"] for c in h["headline"]])  # the same figures
		self.assertTrue(all(c["list"] is None for c in b["headline"] + b["kpis"] + b["attention"]))
		self.assertEqual((b["approvals_waiting"], b["can"]["lists"], b["can"]["approve"], b["can"]["make_board_pack"]), (None, False, False, False))

	def test_a_list_is_the_desks_report_with_the_users_rights(self):
		out = self.call(manage_v1.list, self.gm, society=SOC, key="arrears_ageing", month=str(self.month))
		self.assertEqual((out["key"], out["title"], out["start"], out["next"]), ("arrears_ageing", "Arrears Ageing", 0, None))
		self.assertTrue(out["rows"] and out["columns"] and out["total"] == len(out["rows"]))
		self.assertTrue(all({"key", "label", "type"} <= set(c) for c in out["columns"]))
		for key in ("audit_log", "users_rights", "nope"):  # not a list the phone opens
			with self.assertRaises(frappe.PermissionError):
				self.call(manage_v1.list, self.gm, society=SOC, key=key)
		with self.assertRaises(frappe.PermissionError):  # the lists name consumers
			self.call(manage_v1.list, self.board, society=SOC, key="arrears_ageing")
		ao = self.sign_in(ACCOUNTS_OFFICER, "PHONE-AO")
		with self.assertRaises(frappe.PermissionError):  # the Bill Register isn't an Accounts Officer's... it is; pending approvals isn't
			self.call(manage_v1.list, ao, society=SOC, key="pending_approvals")
		with self.assertRaises(frappe.ValidationError):
			self.call(manage_v1.home, self.gm, society="NO-SUCH-SOCIETY")
		self.assertEqual(self.call(manage_v1.home, ao, society=SOC)["approvals_waiting"], 0)  # no error where a document type isn't theirs

	def test_insights_for_all_and_ask_for_the_managers(self):
		out = self.call(manage_v1.insights, self.gm, society=SOC, month=str(self.month))
		self.assertTrue(out["facts"] and out["facts"][0]["n"] == 1 and out["summary"] is None and out["ai"] is False)
		self.assertEqual(self.call(manage_v1.insights, self.board, society=SOC, month=str(self.month))["facts"], out["facts"])
		self.assertEqual(self.call(manage_v1.suggestions, self.gm, society=SOC), {"society": SOC, "on": False, "questions": []})
		for fn, kw in ((manage_v1.ask, {"question": "Who owes the most?"}), (manage_v1.suggestions, {})):
			with self.assertRaises(frappe.PermissionError):
				self.call(fn, self.board, society=SOC, **kw)


class IntegrationTestApprovalsOnThePhone(ManagementCase):
	def test_approve_reject_and_the_desks_rules(self):
		note = self.credit_note()
		rows = self.call(manage_v1.approvals, self.gm, society=SOC)["rows"]
		row = next(r for r in rows if r["name"] == note.name)
		self.assertEqual((row["doctype"], row["amount"], row["requested_by"], row["actions"]), ("Account Adjustment", 100, BILLING_OFFICER, ["Approve", "Reject"]))
		self.assertEqual(self.call(manage_v1.home, self.gm, society=SOC)["approvals_waiting"], len(rows))
		one = self.call(manage_v1.approval, self.gm, doctype="Account Adjustment", name=note.name)
		self.assertEqual((one["state"], one["can_act"], one["amount"], one["actions"]), ("Pending Approval", True, 100, ["Approve", "Reject"]))
		self.assertIn("Arrears charged twice", [f["value"] for f in one["fields"]])
		with self.assertRaises(frappe.ValidationError):  # a reason is needed
			self.call(manage_v1.reject, self.gm, doctype="Account Adjustment", name=note.name, reason=" ")
		back = self.call(manage_v1.send_back, self.gm, doctype="Account Adjustment", name=note.name, reason="Attach the consumer's letter")
		self.assertEqual((back["done"], back["state"]), (True, "Rejected"))
		self.assertEqual(frappe.db.get_value("Account Adjustment", note.name, "rejection_reason"), "Attach the consumer's letter")
		with self.assertRaises(frappe.ValidationError):  # nothing is pending now
			self.call(manage_v1.approve, self.gm, doctype="Account Adjustment", name=note.name)

		second = self.credit_note(150)
		before = frappe.db.get_value("Customer Ledger Entry", {"connection": self.conn}, "balance", order_by="seq desc")
		done = self.call(manage_v1.approve, self.gm, doctype="Account Adjustment", name=second.name)
		self.assertEqual((done["state"], frappe.db.get_value("Account Adjustment", second.name, "docstatus")), ("Approved", 1))
		self.assertEqual(frappe.db.get_value("Customer Ledger Entry", {"connection": self.conn}, "balance", order_by="seq desc"), before - 150)

	def test_who_may_not_approve_from_the_phone(self):
		note = self.credit_note(by=BILLING_MANAGER)
		bm = self.sign_in(BILLING_MANAGER, "PHONE-BM")  # nobody approves their own request
		self.assertNotIn(note.name, [r["name"] for r in self.call(manage_v1.approvals, bm, society=SOC)["rows"]])
		one = self.call(manage_v1.approval, bm, doctype="Account Adjustment", name=note.name)
		self.assertEqual((one["can_act"], one["actions"]), (False, []))
		with self.assertRaises(frappe.ValidationError):
			self.call(manage_v1.approve, bm, doctype="Account Adjustment", name=note.name)
		ao = self.sign_in(ACCOUNTS_OFFICER, "PHONE-AO")  # a credit note isn't an Accounts Officer's to approve
		self.assertNotIn(note.name, [r["name"] for r in self.call(manage_v1.approvals, ao, society=SOC)["rows"]])
		with self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
			self.call(manage_v1.approve, ao, doctype="Account Adjustment", name=note.name)
		self.assertEqual(frappe.db.get_value("Account Adjustment", note.name, "workflow_state"), "Pending Approval")
		self.assertIn(note.name, [r["name"] for r in self.call(manage_v1.approvals, self.gm, society=SOC)["rows"]])
		for fn, kw in ((manage_v1.approvals, {}), (manage_v1.approval, {"doctype": "Account Adjustment", "name": note.name}),
		               (manage_v1.approve, {"doctype": "Account Adjustment", "name": note.name})):
			with self.assertRaises(frappe.PermissionError):  # a board member approves nothing
				self.call(fn, self.board, **kw)
		with self.assertRaises(frappe.PermissionError):  # only the documents of the approval inbox
			self.call(manage_v1.approve, self.gm, doctype="User", name=GENERAL_MANAGER)


class IntegrationTestAlerts(ManagementCase):
	def test_choices_are_the_users_own(self):
		got = self.call(manage_v1.alerts_get, self.gm)
		self.assertEqual((got["choices"], got["approvals"]), (dict(mgmt_alerts.CHOICES), True))
		saved = self.call(manage_v1.alerts_set, self.gm, outages=0, losses_above="12.5", approvals_after_days=3)["choices"]
		self.assertEqual((saved["outages"], saved["losses_above"], saved["approvals_after_days"], saved["escalated_complaints"]), (0, 12.5, 3, 1))
		self.assertEqual(self.call(manage_v1.alerts_get, self.gm)["choices"], saved)
		with self.assertRaises(frappe.ValidationError):
			self.call(manage_v1.alerts_set, self.gm, collection_below=500)
		b = self.call(manage_v1.alerts_set, self.board, approvals_waiting=1, collection_below=80)
		self.assertEqual((b["choices"]["approvals_waiting"], b["choices"]["collection_below"], b["approvals"]), (0, 80, False))
		self.assertEqual(mgmt_alerts.choices_of(BILLING_MANAGER), dict(mgmt_alerts.CHOICES))  # never saved: the defaults

	def test_only_managers_who_use_the_mode_are_told(self):
		self.assertEqual(set(mgmt_alerts.users_of_the_mode()) & {GENERAL_MANAGER, BOARD_MEMBER, BILLING_MANAGER, FIELD_STAFF}, {GENERAL_MANAGER, BOARD_MEMBER})
		self.assertIn(GENERAL_MANAGER, mgmt_alerts.subscribers(SOC, "outages"))
		self.call(manage_v1.alerts_set, self.gm, outages=0)
		self.assertNotIn(GENERAL_MANAGER, mgmt_alerts.subscribers(SOC, "outages"))
		self.assertIn(GENERAL_MANAGER, mgmt_alerts.subscribers(SOC, "escalated_complaints"))
		soc = frappe._dict(doctype="Society", name=SOC, society=SOC)  # stands for a complaint of the society
		self.assertEqual(mgmt_alerts.complaint_escalated(soc, 2, "Overdue: a complaint at the manager's level"), [])  # only the General Manager's level
		told = mgmt_alerts.complaint_escalated(soc, 3, "Overdue by 2 h: complaint C-1, No power, N 2308 (High)")
		self.assertIn(GENERAL_MANAGER, told)
		self.assertEqual(mgmt_alerts.complaint_escalated(soc, 3, "Overdue by 2 h: complaint C-1, No power, N 2308 (High)"), [])  # once per wording
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": GENERAL_MANAGER, "document_type": "Society", "document_name": SOC,
		                                                      "subject": ["like", "Overdue by 2 h%"]}))

	def test_the_daily_look(self):
		note = self.credit_note()
		frappe.db.set_value("Account Adjustment", note.name, "requested_on", "2026-10-01 09:00:00")
		self.call(manage_v1.alerts_set, self.gm, losses_above=10, collection_below=90, approvals_after_days=2)
		self.call(manage_v1.alerts_set, self.board, losses_above=10)

		def mine(like):
			return frappe.get_all("Notification Log", filters={"for_user": GENERAL_MANAGER, "subject": ["like", like]}, pluck="subject")

		with patch("utility_billing.utility_billing.losses.society_loss", return_value={"loss_pct": 14.2}), \
		     patch.object(mgmt_alerts, "collection_to_date", return_value=(50_000.0, 100_000.0)):
			early = mgmt_alerts.daily("2026-12-03")  # collection isn't compared in a month's first days
			self.assertEqual(early["collection"], 0)
			self.assertGreaterEqual(early["approvals"], 1)
			self.assertGreaterEqual(early["losses"], 2)  # the General Manager and the board member
			out = mgmt_alerts.daily("2026-12-10")
			self.assertGreaterEqual(out["collection"], 1)
			self.assertEqual(out["losses"], 0)  # the month's loss was told already
			again = mgmt_alerts.daily("2026-12-10")
			self.assertEqual((again["approvals"], again["losses"], again["collection"]), (0, 0, 0))
		self.assertTrue(any("have waited 2 days or more" in s or "has waited 2 days or more" in s for s in mine("%waited%")))
		self.assertTrue(any("14.2%" in s and "your level is 10%" in s for s in mine("Line losses%")))
		self.assertTrue(any("50% of last month" in s for s in mine("Collection to%")))
		self.assertFalse(frappe.get_all("Notification Log", filters={"for_user": BOARD_MEMBER, "subject": ["like", "%waited%"]}))  # approves nothing

	def test_a_push_reaches_the_managers_phone(self):
		phone = frappe.db.get_value("Reader Phone", {"token_hash": field_v1._hash(self.gm["token"])})
		frappe.db.set_value("Reader Phone", phone, "push_token", "fcm-gm-1")
		sent = []
		with patch("utility_billing.utility_billing.push.send", side_effect=lambda *a, **k: (sent.append(a) or ("Sent", "m1"))):
			out = staff_push.notice([GENERAL_MANAGER, BOARD_MEMBER], mgmt_alerts.TITLE, "Line losses for Nov 2026 are 14.2%", {"list": "line_losses"})
		self.assertEqual(out, {phone: "Sent"})
		self.assertEqual((sent[0][0], sent[0][1], sent[0][3]), ("fcm-gm-1", "Management alert", {"kind": "manage", "list": "line_losses"}))


class IntegrationTestBoardPack(ManagementCase):
	def test_the_pack_is_made_kept_and_read_on_the_phone(self):
		data = boardpack.figures(SOC, self.month)
		self.assertEqual((len(data["headline"]), len(data["series"]), data["complaints"]["received"], data["summary"]), (4, 12, 0, None))
		page = boardpack.html(SOC, self.month, data)
		for part in ("Board Pack", "Billing Test Society", "Billed and collected, last 12 months", "What consumers owe, by age", "Names and phone numbers are left out"
		             if data["defaulters"] else "Largest defaulters"):
			self.assertIn(part, page)
		self.assertNotIn(frappe.db.get_value("Connection", self.conn, "consumer_name") or "no-name-on-file", page)  # no consumer is named

		with self.assertRaises(frappe.ValidationError):  # made by the system only
			frappe.get_doc({"doctype": "Board Pack", "society": SOC, "billing_month": self.month}).insert()
		self.assertEqual(boardpack.monthly("2026-10-03"), [])  # from the 5th
		after = frappe.utils.add_months(self.month, 1).replace(day=6)
		made = boardpack.monthly(str(after))
		name = boardpack.name_of(SOC, self.month)
		self.assertIn(name, made)
		self.addCleanup(self.remove_pack, name)
		self.assertNotIn(name, boardpack.monthly(str(after)))  # one a month
		doc = frappe.get_doc("Board Pack", name)
		self.assertTrue(doc.pdf.startswith("/private/files/") and doc.made_by == "Administrator" and "Billed this cycle" in doc.summary)
		self.assertEqual(boardpack.content_of(name)[1][:4], b"%PDF")

		rows = self.call(manage_v1.board_packs, self.board, society=SOC)["rows"]
		self.assertEqual([(r["name"], r["month"]) for r in rows], [(name, str(self.month))])
		got = self.call(manage_v1.board_pack, self.board, name=name)
		self.assertEqual((got["mime"], base64.b64decode(got["content_b64"])[:4], got["size"] > 1000), ("application/pdf", b"%PDF", True))
		with self.assertRaises(frappe.PermissionError):  # a board member reads; a manager makes
			self.call(manage_v1.board_pack_make, self.board, society=SOC, month=str(self.month))
		frappe.set_user(BILLING_OFFICER)
		try:
			self.assertRaises(frappe.PermissionError, boardpack.make_again, SOC, str(self.month))
		finally:
			frappe.set_user("Administrator")
		again = self.call(manage_v1.board_pack_make, self.gm, society=SOC, month=str(self.month))
		self.assertEqual(again["name"], name)  # the same record, a new PDF
		self.assertEqual((frappe.db.get_value("Board Pack", name, "made_by"), frappe.db.count("File", {"attached_to_doctype": "Board Pack", "attached_to_name": name})),
		                 (GENERAL_MANAGER, 1))
		with self.assertRaises(frappe.ValidationError):
			boardpack.make(SOC, "2019-01-01")  # nothing was billed

	def remove_pack(self, name):
		for f in frappe.get_all("File", filters={"attached_to_doctype": "Board Pack", "attached_to_name": name}, pluck="name"):
			frappe.delete_doc("File", f, force=True, ignore_permissions=True)
		frappe.db.delete("Board Pack", {"name": name})
