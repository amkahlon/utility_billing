# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Store Part (FS-AST-05): a spare part kept in the society's store. Its stock changes only through Store Part Movements."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class StorePart(Document):
	def validate(self):
		self.part_code = (self.part_code or "").strip().upper()
		if frappe.db.exists("Store Part", {"society": self.society, "part_code": self.part_code, "name": ["!=", self.name or ""]}):
			frappe.throw(_("Part code {0} is already used in this society.").format(self.part_code))
		if flt(self.unit_cost) < 0 or flt(self.reorder_level) < 0:
			frappe.throw(_("Cost and the reorder level can't be negative."))
		before = None if self.is_new() else self.get_doc_before_save()
		if not self.flags.from_movement:
			self.stock_qty = flt(before.stock_qty) if before else 0  # stock moves through receipts, issues and adjustments

	def on_trash(self):
		if frappe.db.exists("Store Part Movement", {"part": self.name}):
			frappe.throw(_("This part has stock movements. Switch it off instead."))
