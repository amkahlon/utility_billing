# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Alerts for managers on their phones (v1.7, FS-MGT-05).

Each manager chooses, in the staff app's management mode, what to be told (Management Alert Setting, one per user): complaints that
reached the General Manager's level, outages, approvals that have waited for them, line losses above a level and collection below
a share of last month's by the same day. An alert is a bell on the desk and a push to the manager's Smart Field phones.

Only managers who use the management mode are told: a user with a management role and an active Smart Field sign-in. Until they
save their own choices the defaults apply (complaints, outages and approvals on; the two levels off).
"""

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, getdate, nowdate

CHOICES = {"escalated_complaints": 1, "outages": 1, "approvals_waiting": 1, "approvals_after_days": 2, "losses_above": 0.0, "collection_below": 0.0}
SWITCHES = ("escalated_complaints", "outages", "approvals_waiting")
TITLE = "Management alert"
QUIET_DAYS = 4  # collection isn't compared before the 5th: the first days of a month say little


def manage_roles() -> tuple:
	from utility_billing.api import field_v1  # noqa: PLC0415

	return field_v1.MANAGE_ROLES


def choices_of(user) -> dict:
	"""The user's choices, the defaults where they never saved any."""
	row = frappe.db.get_value("Management Alert Setting", user, list(CHOICES), as_dict=True) or {}
	out = {}
	for key, default in CHOICES.items():
		value = row.get(key) if row else default
		out[key] = flt(value, 1) if isinstance(default, float) else cint(value)
	return out


def save_choices(user, values) -> dict:
	"""Save the choices sent (others stay). Returns them all."""
	doc = frappe.get_doc("Management Alert Setting", user) if frappe.db.exists("Management Alert Setting", user) else frappe.get_doc(
		{"doctype": "Management Alert Setting", "user": user, **CHOICES})
	for key, default in CHOICES.items():
		if key in values and values[key] is not None:
			doc.set(key, flt(values[key]) if isinstance(default, float) else cint(values[key]))
	for key in SWITCHES:
		doc.set(key, 1 if cint(doc.get(key)) else 0)
	doc.flags.ignore_permissions = True
	doc.save()
	return choices_of(user)


def users_of_the_mode() -> list[str]:
	"""Enabled users with a management role who are signed in on Smart Field."""
	now = frappe.utils.now_datetime()
	phones = frappe.get_all("Reader Phone", filters={"status": "Active"}, fields=["user", "expires_on"])
	signed_in = {p.user for p in phones if not p.expires_on or frappe.utils.get_datetime(p.expires_on) >= now}
	if not signed_in:
		return []
	with_role = set(frappe.get_all("Has Role", filters={"role": ["in", list(manage_roles())], "parenttype": "User", "parent": ["in", list(signed_in)]},
	                               pluck="parent"))
	enabled = set(frappe.get_all("User", filters={"name": ["in", list(with_role)], "enabled": 1}, pluck="name")) if with_role else set()
	return sorted(enabled)


def subscribers(society, choice) -> list[str]:
	"""Who is told about `choice` in the society: users of the mode who may work there and have it on."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	out = []
	for u in users_of_the_mode():
		mine = access.societies_of(u)
		if (mine is None or society in mine) and choices_of(u).get(choice):
			out.append(u)
	return out


def tell(users, doc, subject, data=None) -> list[str]:
	"""A bell and a push for each user, once per wording. `doc`: what the bell opens."""
	from utility_billing.utility_billing import access, staff_push  # noqa: PLC0415

	users = [u for u in dict.fromkeys(users) if u]
	if not users:
		return []
	fresh = [u for u in users if not frappe.db.exists("Notification Log", {"for_user": u, "document_type": doc.doctype, "document_name": doc.name,
	                                                                        "subject": subject[:140]})]
	access._notify(fresh, doc, subject[:140])
	staff_push.queue_notice(fresh, TITLE, subject, {"doctype": doc.doctype, "name": doc.name, **(data or {})})
	return fresh


# ---------------------------------------------------------------- events
def complaint_escalated(c, level, subject, told=()):
	"""A complaint reached the General Manager's level (complaints.check_time_limits)."""
	if cint(level) < 3:
		return []
	return tell([u for u in subscribers(c.society, "escalated_complaints") if u not in set(told or ())], c, subject, {"list": "complaints"})


def outage(o, subject, told=()):
	"""An outage started, changed, ended or was cancelled (outages.announce)."""
	return tell([u for u in subscribers(o.society, "outages") if u not in set(told or ()) and u != frappe.session.user], o, subject, {"list": "outages"})


# ---------------------------------------------------------------- the daily look
def collection_to_date(society, day) -> tuple[float, float]:
	"""(collected this month up to `day`, collected last month up to the same day of that month)."""
	day = getdate(day)
	before = add_months(day, -1)

	def collected(a, b):
		return flt(frappe.db.sql("""select sum(amount) from `tabPayment Receipt` where society = %s and docstatus = 1
		                            and payment_date between %s and %s""", (society, a, b))[0][0])

	return collected(get_first_day(day), day), collected(get_first_day(before), before)


def waiting_for(user, society, days) -> int:
	"""Approvals in the society that have waited at least `days` days for one of the user's roles (not their own requests)."""
	from utility_billing.utility_billing import mis  # noqa: PLC0415

	roles = set(frappe.get_roles(user))
	rows = mis.REPORTS["pending_approvals"]["fn"](frappe._dict({"society": society, "older_than": cint(days)}))["data"]
	return sum(1 for r in rows if r["waiting_for"] in roles and r.get("requested_by") != user)


def daily(as_of=None) -> dict:
	"""Once a day: approvals that have waited, losses above the user's level (once per month and figure) and collection below it."""
	from utility_billing.utility_billing import access, dashboard, losses  # noqa: PLC0415

	today = getdate(as_of or nowdate())
	out = {"approvals": 0, "losses": 0, "collection": 0}
	users = users_of_the_mode()
	if not users:
		return out
	from utility_billing.api import field_v1  # noqa: PLC0415

	board_only = {u for u in users if set(frappe.get_roles(u)) & set(manage_roles()) == {field_v1.BOARD_ROLE}}  # they approve nothing
	for society in frappe.get_all("Society", pluck="name"):
		soc = frappe.get_cached_doc("Society", society)
		loss = collected = None
		for u in users:
			mine = access.societies_of(u)
			if mine is not None and society not in mine:
				continue
			ch = choices_of(u)
			if ch["approvals_waiting"] and u not in board_only:
				n = waiting_for(u, society, ch["approvals_after_days"])
				if n:
					subject = (_("1 approval has waited {1} days or more for you ({2}, {3})") if n == 1 else
					           _("{0} approvals have waited {1} days or more for you ({2}, {3})")).format(n, ch["approvals_after_days"], soc.society_name, today)
					out["approvals"] += len(tell([u], soc, subject, {"list": "approvals", "society": society}))
			if ch["losses_above"] > 0:
				if loss is None:
					month = dashboard.latest_billing_month(society)
					loss = (month, losses.society_loss(society, month) or {})
				month, found = loss
				if found and flt(found.get("loss_pct")) > ch["losses_above"]:
					subject = _("Line losses for {0} are {1}% ({2}; your level is {3}%)").format(
						getdate(month).strftime("%b %Y"), f"{flt(found['loss_pct']):.1f}", soc.society_name, f"{ch['losses_above']:g}")
					out["losses"] += len(tell([u], soc, subject, {"list": "line_losses", "society": society}))
			if ch["collection_below"] > 0 and today.day > QUIET_DAYS:
				if collected is None:
					collected = collection_to_date(society, today)
				now, before = collected
				if before > 0 and now / before * 100 < ch["collection_below"]:
					subject = _("Collection to {0} is {1}% of last month's by the same day ({2}; your level is {3}%)").format(
						today.strftime("%-d %b"), f"{now / before * 100:.0f}", soc.society_name, f"{ch['collection_below']:g}")
					out["collection"] += len(tell([u], soc, subject, {"list": "collections", "society": society}))
	return out

