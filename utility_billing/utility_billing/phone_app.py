# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The office's view of the meter readers' phones (increment 70): which reader's phone has this cycle's meter list.

A phone fetches its list by itself (when the app opens, after it sends readings, and every few hours: Phone App Settings); the
server can't push to a phone that is off or out of coverage. So "sent" here means: the list is ready, and this is when each
phone took it."""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime


@frappe.whitelist()
def delivery(cycle: str) -> dict:
	"""Per reader of the cycle: meters to read by phone, how many are done, and when each of the reader's phones last fetched
	the list. `has_list` is true when a phone fetched it after the newest of the reader's readings in this cycle was created."""
	frappe.has_permission("Reading Cycle", "write", cycle, throw=True)  # the office's view: a reader can read a cycle, not change it
	rows = frappe.db.sql(
		"""select assigned_reader reader, count(*) meters, max(creation) newest,
		          sum(case when reading_date is not null or ifnull(exception_code, '') != '' then 1 else 0 end) done
		   from `tabMeter Reading`
		   where reading_cycle = %s and ifnull(assigned_reader, '') != '' and (smart_meter = 0 or smart_meter_mute = 1)
		   group by assigned_reader order by assigned_reader""", cycle, as_dict=True)
	unassigned = frappe.db.sql(
		"""select count(*) from `tabMeter Reading` where reading_cycle = %s and ifnull(assigned_reader, '') = ''
		   and (smart_meter = 0 or smart_meter_mute = 1)""", cycle)[0][0]
	readers = [r.reader for r in rows]
	names = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", readers or [""]]}, fields=["name", "full_name"])}
	phones = {}
	for p in frappe.get_all("Reader Phone", filters={"user": ["in", readers or [""]], "status": "Active"},
	                        fields=["user", "device_name", "app_version", "last_seen", "last_list_at", "last_list_count"], order_by="last_seen desc"):
		phones.setdefault(p.user, []).append(p)
	out = []
	for r in rows:
		mine = phones.get(r.reader, [])
		fetched = max((get_datetime(p.last_list_at) for p in mine if p.last_list_at), default=None)
		out.append({
			"reader": r.reader, "reader_name": names.get(r.reader) or r.reader, "meters": cint(r.meters), "done": cint(r.done),
			"phones": [{"device_name": p.device_name or _("Phone"), "app_version": p.app_version, "last_seen": str(p.last_seen) if p.last_seen else None,
			            "last_list_at": str(p.last_list_at) if p.last_list_at else None, "last_list_count": cint(p.last_list_count)} for p in mine],
			"last_list_at": str(fetched) if fetched else None,
			"has_list": bool(fetched and fetched >= get_datetime(r.newest)),
		})
	from utility_billing.api.field_v1 import settings  # noqa: PLC0415

	return {"readers": out, "unassigned": cint(unassigned), "refresh_hours": settings().refresh_hours}
