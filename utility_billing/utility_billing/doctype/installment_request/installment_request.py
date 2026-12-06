# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Installment Request (v1.7): a consumer who can't pay in full asks to pay the arrears in installments, from the app, the portal
or at the office. The office answers with an Installment Plan (its terms, approval and down payment are the plan's own rules) or
declines with a reply. See planrequests.py."""

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from utility_billing.utility_billing import planrequests


class InstallmentRequest(Document):
	def validate(self):
		conn = frappe.db.get_value("Connection", self.connection, ["consumer_name", "society"], as_dict=True)
		self.consumer_name, self.society = conn.consumer_name, conn.society
		if self.is_new():
			self.requested_on = self.requested_on or now_datetime()
			planrequests.check_can_ask(self.connection)
			self.owed_arrears = planrequests.owed(self.connection)

	def after_insert(self):
		planrequests.tell_office(self)
