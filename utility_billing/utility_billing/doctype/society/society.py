# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Society: one client (housing society, compound or estate) with its profile, branding,
bulk supply, billing parameters and bill layout (FS-CLT-01..08, FS-CFG-01, 15, 16, 17, 19)."""

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from utility_billing.utility_billing import recovery_engine


from utility_billing.utility_billing import opmodel, reference  # noqa: E402

class Society(Document):
	def before_insert(self):
		# The ID comes from short_name and is set before validate(), so normalise it here.
		self.normalise_short_name()

	def normalise_short_name(self):
		self.short_name = (self.short_name or "").strip().upper()

	def validate(self):
		check_ra_checks(self)
		opmodel.check_society(self)
		if not reference.MIN_DIGITS <= cint(self.get("reference_serial_digits") or reference.SERIAL_DIGITS) <= reference.MAX_DIGITS:
			frappe.throw(_("Reference Numbers: Serial Digits must be from {0} to {1}.").format(reference.MIN_DIGITS, reference.MAX_DIGITS))
		if self.get("qr_content") == "Bank or wallet merchant QR" and self.get("show_qr_code"):  # increment 90
			from utility_billing.utility_billing import emvqr  # noqa: PLC0415

			self.merchant_qr = (self.merchant_qr or "").strip()
			emvqr.check(self.merchant_qr)
		# The form can send numbers as text (for example a default of "10"), so convert first.
		self.normalise_short_name()
		self.normalise_website()
		if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,19}", self.short_name):
			frappe.throw(_("Short Name: 2 to 20 letters, digits or hyphens, for example DHA-LHR."))
		if not any(
			cint(v) for v in (self.enable_electricity, self.enable_water, self.enable_gas, self.enable_fixed_charges)
		):
			frappe.throw(_("Turn on at least one module."))
		if cint(self.days_to_due_date) < 1:
			frappe.throw(_("Days from Issue to Due Date must be at least 1."))
		if cint(self.grace_days) < 0 or cint(self.reading_window_days) < 0:
			frappe.throw(_("Grace days and reading window can't be negative."))
		if self.surcharge_basis == "Percentage of current bill" and not 0 <= flt(self.surcharge_rate) <= 100:
			frappe.throw(_("Surcharge Rate must be between 0 and 100%."))
		if self.surcharge_basis == "Fixed amount" and flt(self.surcharge_fixed_amount) <= 0:
			frappe.throw(_("Enter the fixed Surcharge Amount."))
		if flt(self.surcharge_cap) < 0:
			frappe.throw(_("Surcharge cap can't be negative."))
		if not 1 <= cint(self.bill_history_months) <= 24:
			frappe.throw(_("Months of History on Bill must be from 1 to 24."))
		watch, high = flt(self.loss_watch_percent), flt(self.loss_high_percent)
		if not 0 < watch < high <= 100:
			frappe.throw(_("Line loss alert levels: Watch must be above 0 and below High loss, and High loss at most 100%."))
		self.validate_old_bill_due_dates()
		self.validate_recovery_rules()
		self.validate_notifications()
		self.validate_logo()
		from utility_billing.utility_billing import branding  # signatories and branding history (FS-CLT-07, 09)

		branding.validate_society(self)

	def validate_old_bill_due_dates(self):
		"""The previous system's due day, and the months that differed (increment 69; user, 2026-12-01: "due date should be configurable
		for each cycle with a default date")."""
		if self.old_bill_due_day in (None, ""):
			self.old_bill_due_day = 20
		if not 1 <= cint(self.old_bill_due_day) <= 28:
			frappe.throw(_("Old Bills Fell Due On Day: a day from 1 to 28 (every month has it)."))
		seen = set()
		for r in self.get("old_bill_due_dates") or []:
			month = getdate(r.billing_month).replace(day=1)
			r.billing_month = month  # kept as the 1st, whatever day was picked
			if month in seen:
				frappe.throw(_("Old bills' due dates: {0} is listed twice.").format(month.strftime("%B %Y")))
			seen.add(month)
			if getdate(r.due_date) < month:
				frappe.throw(_("Old bills' due dates: the {0} bill can't fall due before its month.").format(month.strftime("%B %Y")))

	def validate_notifications(self):
		seen = set()
		for r in self.notification_rules:
			if r.event in seen:
				frappe.throw(_("Event rules: {0} is listed twice.").format(r.event))
			seen.add(r.event)
			chans = [c for c in (r.channel_1, r.channel_2, r.channel_3) if c]
			if len(set(chans)) != len(chans):
				frappe.throw(_("Event rules: {0} repeats a channel.").format(r.event))
			if cint(r.enabled) and not chans:
				frappe.throw(_("Event rules: choose at least one channel for {0}, or turn it off.").format(r.event))
		if cint(self.reminder_days_before_due) < 0:
			frappe.throw(_("Reminder days can't be negative."))

	def validate_recovery_rules(self):
		if flt(self.defaulter_min_amount) < 0 or cint(self.defaulter_min_days) < 0:
			frappe.throw(_("Defaulter amount and days can't be negative."))
		problem = recovery_engine.check_rules([(r.stage, r.days_overdue, r.channel) for r in self.recovery_stages])
		if problem:
			frappe.throw(_("Recovery stages: {0}").format(problem))

	def normalise_website(self):
		# Frappe's URL check needs a scheme; staff usually type "www.example.com".
		site = (self.website or "").strip()
		if site and not re.match(r"^https?://", site, re.I):
			site = "https://" + site
		self.website = site

	def validate_logo(self):
		if self.logo and not re.search(r"\.(png|svg|jpe?g|webp)$", self.logo.split("?")[0], re.I):
			frappe.throw(_("Logo must be a PNG, SVG, JPG or WebP image."))


def check_ra_checks(doc):
	"""A revenue assurance check is listed once (increment 82)."""
	seen = set()
	for r in doc.get("ra_checks") or []:
		if r.check_type in seen:
			frappe.throw(frappe._("Revenue assurance checks: {0} is listed twice.").format(r.check_type))
		seen.add(r.check_type)
