# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Meter Profile: how one manufacturer / model / display variant shows its registers. The meter readers' app reads meters by
these profiles; a new model is added here, not in the app's code."""

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

CONTENT = ("manufacturer", "model", "category", "display_technology", "cycling", "high_confidence", "medium_confidence", "extra")


class MeterProfile(Document):
	def validate(self):
		seen, feeds = set(), set()
		for r in self.registers:
			r.register_id = (r.register_id or "").strip().upper().replace(" ", "_")
			if not re.fullmatch(r"[A-Z0-9_]+", r.register_id):
				frappe.throw(_("Row {0}: Register ID may hold only letters, digits and underscores.").format(r.idx))
			if r.register_id in seen:
				frappe.throw(_("Register ID {0} is used twice.").format(r.register_id))
			seen.add(r.register_id)
			if not 1 <= cint(r.integer_digits) <= 12 or not 0 <= cint(r.decimals) <= 6 or not 0 <= cint(r.max_decimals) <= 6:
				frappe.throw(_("Row {0}: digits must be 1 to 12 and decimals 0 to 6.").format(r.idx))
			if r.required_for:
				types = [t.strip() for t in r.required_for.split(",") if t.strip()]
				known = set(frappe.get_meta("Meter").get_field("meter_type").options.split("\n"))
				wrong = [t for t in types if t != "All" and t not in known]
				if wrong:
					frappe.throw(_("Row {0}: {1} isn't a meter type. Use All, or: {2}.").format(r.idx, ", ".join(wrong), ", ".join(sorted(known))))
				r.required_for = ", ".join(types)
			if r.maps_to:
				if r.maps_to in feeds:
					frappe.throw(_("Two registers feed {0}; only one can.").format(r.maps_to))
				feeds.add(r.maps_to)
		if not 0 < flt(self.medium_confidence) <= flt(self.high_confidence) <= 1:
			frappe.throw(_("Confidence limits must be between 0 and 1, medium not above high."))
		if self.extra:
			extra = frappe.parse_json(self.extra)
			for rel in (extra.get("relations") or []):
				if not {rel.get("total"), *(rel.get("parts") or [])} <= seen:
					frappe.throw(_("A relation names a register this profile doesn't have."))
		self.bump_version()

	def bump_version(self):
		"""A published profile that changes gets the next version number, so phones know to fetch it."""
		before = self.get_doc_before_save()
		if not before:
			self.version = cint(self.version) or 1
			return
		if before.status != "Published":
			return
		rows = lambda d: [[r.get(k) for k in ("register_id", "label", "label_ur", "obis", "display_ids", "unit", "kind", "direction", "tou_band",  # noqa: E731
		                                     "integer_digits", "decimals", "max_decimals", "required", "required_for", "maps_to")] for d_ in [d] for r in d_.registers]
		if any(before.get(k) != self.get(k) for k in CONTENT) or rows(before) != rows(self):
			self.version = cint(before.version) + 1
