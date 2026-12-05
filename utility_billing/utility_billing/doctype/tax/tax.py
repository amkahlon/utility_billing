# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Tax: a tax or duty a society charges on its bills (FS-CFG-14): the utilities whose bills carry it (user, 2026-11-15: for example
on electricity but not on water or gas), rate, the charges it applies to, included or added, calculation
order and tax on tax, categories and exemptions, rates by tax status, rounding, account and effective dates. Several can be in
force at once; none is the default. Use *Impact Preview* before switching one on: it shows what it would have added to last
cycle's bills."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, getdate, now_datetime

from utility_billing.utility_billing import rights


class Tax(Document):
	def validate(self):
		if not 0 <= flt(self.rate) <= 100:
			frappe.throw(_("The rate must be between 0 and 100%."))
		for r in self.status_rates:
			if not 0 <= flt(r.rate) <= 100:
				frappe.throw(_("Row {0}: the rate must be between 0 and 100%.").format(r.idx))
		if len({r.tax_status for r in self.status_rates}) != len(self.status_rates):
			frappe.throw(_("Rate by Tax Status: each status can be listed once."))
		self.tax_code = (self.tax_code or "").strip().upper()
		# One code, one tax at a time: versions of a tax share the code and follow each other in time (FS-CFG-31, v1.5).
		for o in frappe.get_all("Tax", {"society": self.society, "tax_code": self.tax_code, "name": ["!=", self.name or ""]},
		                        ["name", "effective_from", "effective_to"]):
			if overlap((self.effective_from, self.effective_to), (o.effective_from, o.effective_to)):
				frappe.throw(_("{0} already uses the code {1}.").format(o.name, self.tax_code))
		if self.effective_from and self.effective_to and getdate(self.effective_to) < getdate(self.effective_from):
			frappe.throw(_("Effective To is before Effective From."))
		utilities = [r.utility for r in self.utilities if r.utility]
		if not utilities:
			frappe.throw(_("Choose the utilities whose bills carry this tax (for example Electricity)."))
		if len(set(utilities)) != len(utilities):
			frappe.throw(_("Utilities: each utility can be listed once."))
		if self.applies_to == "Charge groups" and not any(r.charge_group for r in self.charge_rows):
			frappe.throw(_("List the charge groups this tax applies to."))
		if self.applies_to == "Charge types" and not any(r.charge_type for r in self.charge_rows):
			frappe.throw(_("List the charge types this tax applies to."))
		for r in self.on_taxes:
			t = frappe.db.get_value("Tax", r.tax, ["society", "calculation_order"], as_dict=True)
			if r.tax == self.name or not t or t.society != self.society:
				frappe.throw(_("Row {0}: choose another tax of this society.").format(r.idx))
			if cint(t.calculation_order) >= cint(self.calculation_order):
				frappe.throw(_("Row {0}: {1} must be calculated before this tax (a lower calculation order).").format(r.idx, r.tax))
		both = {c.consumer_category for c in self.categories} & {c.consumer_category for c in self.exempt_categories}
		if both:
			frappe.throw(_("A category can't be both included and exempt: {0}.").format(", ".join(sorted(both))))
		self.tax_title = f"{self.tax_name} {flt(self.rate):g}%" + (" (included)" if cint(self.inclusive) else "")
		self.version = cint(self.version) or 1
		self.set_approval()
		self.check_locked()

	def set_approval(self):
		"""Switching a tax on approves it, and only a person with that right may (FS-CFG-31)."""
		before = None if self.is_new() else self.get_doc_before_save()
		if cint(self.enabled) and not (before and cint(before.enabled)):
			if not rights.can("tax.approve"):
				frappe.throw(_("Only a person with the right to approve taxes can switch a tax on. Save it switched off; it stays a draft until approved."))
			self.approved_by, self.approved_on = frappe.session.user, now_datetime()
		self.approval_status = "Approved" if cint(self.enabled) else ("Withdrawn" if self.approved_on else "Draft")

	def check_locked(self):
		"""An approved tax that posted bills carry isn't overwritten: it gets a new version from a date (FS-CFG-29, 31)."""
		before = None if self.is_new() else self.get_doc_before_save()
		if not before or not cint(before.enabled) or self.flags.ending_version or signature(before) == signature(self) or not used(self.name):
			return
		frappe.throw(_("Posted bills carry this tax, so its rate and rules can't be changed. Use New Version: it starts the changed tax from a date and ends this one the day before."))


LOCKED = ("rate", "inclusive", "calculation_order", "rounding_rule", "applies_to", "effective_from", "tax_name", "tax_code")
LOCKED_TABLES = {"charge_rows": ("charge_group", "charge_type"), "on_taxes": ("tax",), "categories": ("consumer_category",),
                 "exempt_categories": ("consumer_category",), "status_rates": ("tax_status", "rate"), "utilities": ("utility",)}


def signature(doc) -> tuple:
	plain = tuple(str(getdate(doc.get(f))) if f == "effective_from" and doc.get(f) else (flt(doc.get(f)) if f == "rate" else str(doc.get(f) or "")) for f in LOCKED)
	tables = tuple(tuple(sorted(tuple(str(r.get(c) or "") for c in cols) for r in doc.get(t) or [])) for t, cols in LOCKED_TABLES.items())
	return plain, tables


def used(name) -> bool:
	return bool(frappe.db.sql("select 1 from `tabBill Tax` t join `tabUtility Bill` b on b.name = t.parent where t.tax = %s and b.docstatus = 1 limit 1", name))


def overlap(a, b) -> bool:
	far_past, far_future = getdate("1900-01-01"), getdate("2999-12-31")
	a0, a1 = getdate(a[0] or far_past), getdate(a[1] or far_future)
	b0, b1 = getdate(b[0] or far_past), getdate(b[1] or far_future)
	return a0 <= b1 and b0 <= a1


@frappe.whitelist(methods=["POST"])
def new_version(name: str, effective_from: str):
	"""The next version of a tax, as a draft from `effective_from`; this one ends the day before. Returns the new tax's name."""
	doc = frappe.get_doc("Tax", name)
	doc.check_permission("write")
	start = getdate(effective_from)
	if doc.effective_from and start <= getdate(doc.effective_from):
		frappe.throw(_("The new version must start after this one ({0}).").format(frappe.format(doc.effective_from, "Date")))
	if frappe.db.exists("Tax", {"previous_version": name}):
		frappe.throw(_("This tax already has a newer version."))
	new = frappe.copy_doc(doc)
	new.update({"version": cint(doc.version or 1) + 1, "previous_version": doc.name, "effective_from": start, "effective_to": doc.effective_to,
	            "enabled": 0, "approval_status": "Draft", "approved_by": None, "approved_on": None})
	doc.flags.ending_version = True
	doc.effective_to = add_days(start, -1)
	doc.save()
	new.insert()
	frappe.msgprint(_("Version {0} is a draft from {1}. Change what differs, then have it approved (switched on) before that date; this version ends on {2}.").format(
		new.version, frappe.format(start, "Date"), frappe.format(doc.effective_to, "Date")), indicator="blue")
	return new.name
