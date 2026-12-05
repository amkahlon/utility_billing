# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Maintenance Plan (FS-AST-02): the work an asset gets at an interval (days, months or running hours), with its checklist. The
rules are in utility_billing/utility_billing/maintenance.py."""

from frappe.model.document import Document

from utility_billing.utility_billing import maintenance


class MaintenancePlan(Document):
	def validate(self):
		maintenance.check_plan(self)
