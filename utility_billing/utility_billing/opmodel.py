# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The society's operating model and what billing may do under it (FS-CFG-39; v1.5).

A society allocates cost, distributes internally, resells or charges a management fee. Internal distribution and resale are
licensed activities: such a society records its licence or exemption number and the date it runs to. A bill run can't be approved
once that date has passed, and the people approving are warned from 60 days before. A society with no model recorded bills as
before.

**Switched off since v1.6** (user, 2026-12-06: "Leave this feature Off for now, currently not required for Pakistani societies,
once we have got any such requirement, then we will implement it accordingly"): ENABLED is False, the section is hidden on the
Society form, and nothing here checks or warns. The fields and their values stay."""

import frappe
from frappe import _
from frappe.utils import date_diff, formatdate, getdate, nowdate

NEEDS_LICENCE = ("Internal distribution", "Resale")
WARN_DAYS = 60
OK, WARN, EXPIRED = "ok", "warn", "expired"
ENABLED = False  # off since v1.6; set True (and unhide the Society section) when a client needs it


def check_society(doc):
	if not ENABLED:
		return
	if doc.get("operating_model") in NEEDS_LICENCE and not ((doc.get("licence_no") or "").strip() and doc.get("licence_valid_to")):
		frappe.throw(_("Operating model {0} needs the licence or exemption number and the date it is valid to.").format(doc.operating_model))


def licence_state(society, on=None) -> tuple[str, str | None]:
	"""(ok, warn or expired, the sentence to show) for the society's licence on a date."""
	if not ENABLED:
		return OK, None
	s = frappe.get_cached_value("Society", society, ["operating_model", "licence_no", "licence_valid_to"], as_dict=True)
	if not s or s.operating_model not in NEEDS_LICENCE or not s.licence_valid_to:
		return OK, None
	left = date_diff(s.licence_valid_to, getdate(on or nowdate()))
	if left < 0:
		return EXPIRED, _("The society's licence {0} for {1} ended on {2}. Record the renewed licence on the society before billing.").format(
			s.licence_no or "", s.operating_model.lower(), formatdate(s.licence_valid_to))
	if left <= WARN_DAYS:
		return WARN, _("The society's licence {0} ends on {1}, in {2} days.").format(s.licence_no or "", formatdate(s.licence_valid_to), left)
	return OK, None


def check_bill_run(society, on=None):
	state, text = licence_state(society, on)
	if state == EXPIRED:
		frappe.throw(text, title=_("Licence expired"))
	if state == WARN:
		frappe.msgprint(text, indicator="orange", alert=True)
