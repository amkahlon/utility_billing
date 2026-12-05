# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Store Part Movement (FS-AST-05): parts received, issued or adjusted. It is the record of the stock, so it is never changed or
deleted: a mistake is corrected by an adjustment."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from utility_billing.utility_billing import maintenance


class StorePartMovement(Document):
	def validate(self):
		if not self.is_new():
			frappe.throw(_("A stock movement isn't changed. Record an adjustment."))
		part = frappe.db.get_value("Store Part", self.part, ["society", "unit_cost", "stock_qty", "enabled"], as_dict=True)
		self.society = part.society
		qty = flt(self.qty)
		if self.movement_type == "Adjusted":
			if not qty:
				frappe.throw(_("Give the quantity to add, or a negative quantity to take off."))
			if not (self.note or "").strip():
				frappe.throw(_("Say why the stock is adjusted."))
		elif qty <= 0:
			frappe.throw(_("The quantity must be more than 0."))
		if self.movement_type != "Issued":
			self.asset = None
		elif self.asset and frappe.db.get_value("Network Asset", self.asset, "society") != part.society:
			frappe.throw(_("{0} isn't an asset of this society.").format(self.asset))
		if self.movement_type == "Issued" and not self.flags.from_job and qty > flt(part.stock_qty):
			frappe.throw(_("Only {0} in store.").format(frappe.format(flt(part.stock_qty), "Float")))
		if flt(self.unit_cost) < 0:
			frappe.throw(_("Cost can't be negative."))
		if self.movement_type != "Received" or not flt(self.unit_cost):
			self.unit_cost = flt(part.unit_cost)
		self.amount = flt(abs(qty) * flt(self.unit_cost), 2)
		self.balance_after = flt(part.stock_qty) + (-qty if self.movement_type == "Issued" else qty)

	def after_insert(self):
		part = frappe.get_doc("Store Part", self.part)
		part.flags.from_movement = True
		part.stock_qty = self.balance_after
		if self.movement_type == "Received" and flt(self.unit_cost):
			part.unit_cost = self.unit_cost
		part.save(ignore_permissions=True)
		if self.asset:
			maintenance.refresh_asset(self.asset)

	def on_trash(self):
		if not self.flags.allow_delete:
			frappe.throw(_("A stock movement is never deleted. Record an adjustment."))
