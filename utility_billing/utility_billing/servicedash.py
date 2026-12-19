# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The Customer Services Dashboard (increment 90; DSH-01 to 03, PKG-03, AT-17, AT-20): complaints, customer services and field work.

Every figure is counted from the records through the user's own list permissions (frappe.get_list), and carries the list filter
that shows the same records, so opening a figure gives a list that adds up to it (AT-17) whoever looks. A complaint is one record
whatever its channel, so it counts once (AT-20). Averages and shares open the records they are worked out from.
"""

from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, get_first_day, getdate, now_datetime, time_diff_in_hours

from utility_billing.utility_billing import access, complaints, dashboard, licensing, rights

OPEN_SR = ("Open", "In Progress")
ACTIVE_JOB = ("Open", "Accepted", "On the Way", "Arrived")
TOP_BLOCKS = 5


def tile(key, label, value, note=None, drill=None, tone=None):
	return {"key": key, "label": label, "value": value, "note": note, "drill": drill, "tone": tone}


def drill(doctype, **filters):
	"""The list behind a figure: a doctype and list filters, as the list's address takes them."""
	def days(v):  # v1.9.1: the list's date filter takes days; with times it refused its own saved filter ("must be in format dd-mm-yyyy")
		return ["between", [str(x)[:10] for x in v[1]]] if isinstance(v, list) and len(v) == 2 and v[0] == "between" else v

	return {"doctype": doctype, "filters": {k: days(v) for k, v in filters.items() if v is not None}}


def between(a, b):
	return ["between", [str(a), str(b)]]


def readable(doctype) -> bool:
	return bool(frappe.has_permission(doctype, "read"))


def rows_of(doctype, filters, fields):
	"""The records the user may see (their permissions and blocks): the same ones the drill list will show. None for a record type
	the user's role doesn't open; hide_unreadable then shows its figures as not available."""
	if not readable(doctype):
		return []
	return frappe.get_list(doctype, filters=filters, fields=fields, limit_page_length=0)


def hide_unreadable(out):
	"""Figures about records the user's role doesn't open (a complaint officer and service requests or payments) are shown as "–" with
	the reason, and their tables left out, rather than refusing the whole tab."""
	for t in out["tiles"]:
		dt = (t.get("drill") or {}).get("doctype")
		if dt and not readable(dt):
			t.update({"value": "–", "note": _("Not shown: your role doesn't open {0} records").format(_(dt)), "drill": None, "tone": None})
	out["tables"] = [tb for tb in out["tables"] if all(readable((r.get("drill") or {}).get("doctype") or "Complaint") for r in tb["rows"])
	                 and readable(tb.get("doctype") or "Complaint")]
	return out


def hours_text(hours):
	if hours is None:
		return "–"
	if hours < 1:
		return _("{0} min").format(max(round(hours * 60), 0))
	return _("{0} h").format(round(hours, 1)) if hours < 48 else _("{0} days").format(round(hours / 24, 1))


def pct_text(part, whole):
	return f"{round(100 * part / whole)}%" if whole else "–"


# ---------------------------------------------------------------- complaints (DSH-01)
def complaints_tab(society, now):
	today, month = getdate(now), get_first_day(now)
	day = between(f"{today} 00:00:00", f"{today} 23:59:59")
	in_month = between(f"{month} 00:00:00", f"{today} 23:59:59")
	open_rows = rows_of("Complaint", {"society": society, "status": ["in", complaints.WORKABLE]},
	                    ["name", "department_name", "department", "type_name", "complaint_type", "priority", "status", "due_by", "escalation_level", "block"])
	overdue = [r for r in open_rows if r.status != complaints.ON_HOLD and r.due_by and get_datetime(r.due_by) < now]
	new_today = rows_of("Complaint", {"society": society, "registered_on": day}, ["name"])
	resolved_today = rows_of("Complaint", {"society": society, "resolved_on": day}, ["name"])
	resolved_month = rows_of("Complaint", {"society": society, "resolved_on": in_month}, ["name", "registered_on", "resolved_on", "due_by", "held_minutes"])
	in_time = [r for r in resolved_month if not r.due_by or get_datetime(r.resolved_on) <= get_datetime(r.due_by)]
	spent = [time_diff_in_hours(r.resolved_on, r.registered_on) - flt(r.held_minutes) / 60 for r in resolved_month if r.registered_on]
	escalated = [r for r in open_rows if r.escalation_level]
	reopened = rows_of("Complaint", {"society": society, "reopened_on": in_month}, ["name"])
	month_rows = rows_of("Complaint", {"society": society, "registered_on": in_month}, ["name", "block"])
	outages = rows_of("Outage", {"society": society, "status": "Active"}, ["name", "houses_count"])
	workable = ["in", list(complaints.WORKABLE)]
	tiles = [
		tile("open", _("Open complaints"), len(open_rows), _("Not yet fixed"), drill("Complaint", society=society, status=workable)),
		tile("new", _("New today"), len(new_today), None, drill("Complaint", society=society, registered_on=day)),
		tile("resolved", _("Resolved today"), len(resolved_today), None, drill("Complaint", society=society, resolved_on=day)),
		tile("overdue", _("Overdue now"), len(overdue), _("Past the time limit, not on hold"),
		     drill("Complaint", society=society, name=["in", [r.name for r in overdue] or ["-"]]), "red" if overdue else None),
		tile("in_time", _("Resolved within the time limit"), pct_text(len(in_time), len(resolved_month)),
		     _("{0} of {1} resolved this month").format(len(in_time), len(resolved_month)), drill("Complaint", society=society, resolved_on=in_month)),
		tile("avg", _("Average time to resolve"), hours_text(sum(spent) / len(spent) if spent else None), _("This month, time on hold left out"),
		     drill("Complaint", society=society, resolved_on=in_month)),
		tile("escalated", _("Escalated, still open"), len(escalated), None,
		     drill("Complaint", society=society, status=workable, escalation_level=[">", 0]), "amber" if escalated else None),
		tile("reopened", _("Reopened this month"), len(reopened), _("The resident said it wasn't fixed"), drill("Complaint", society=society, reopened_on=in_month)),
		tile("outages", _("Current outages"), len(outages), _("{0} houses affected").format(sum(cint(o.houses_count) for o in outages)),
		     drill("Outage", society=society, status="Active"), "red" if outages else None),
	]

	def table(title, key, label_key, filt):
		counts = Counter((r[label_key] or _("Not set"), r[key]) for r in open_rows)
		rows = [{"cells": [label, n], "drill": drill("Complaint", society=society, status=workable, **{key: value})}
		        for (label, value), n in counts.most_common()]
		return {"title": title, "sub": _("Open complaints"), "columns": [filt, _("Open")], "rows": rows}

	from utility_billing.utility_billing import ai_office  # noqa: PLC0415

	taken, decided = ai_office.accepted_share(society, f"{month} 00:00:00")
	if decided:  # v1.5 (FS-AI-01): how often staff took the AI's type and priority
		tiles.append(tile("triage", _("AI suggestions accepted"), pct_text(taken, decided), _("{0} of {1} decided this month").format(taken, decided),
		                  drill("Complaint", society=society, registered_on=in_month, triage_outcome="Accepted")))
	order = {p: i for i, p in enumerate(complaints.PRIORITIES)}
	by_priority = table(_("By priority"), "priority", "priority", _("Priority"))
	by_priority["rows"].sort(key=lambda r: order.get(r["drill"]["filters"]["priority"], 9))
	blocks = Counter(r.block for r in month_rows if r.block).most_common(TOP_BLOCKS)
	return {
		"tiles": tiles,
		"tables": [
			table(_("By department"), "department", "department_name", _("Department")),
			table(_("By complaint type"), "complaint_type", "type_name", _("Type")),
			by_priority,
			{"title": _("Blocks with the most complaints"), "sub": _("Registered this month"), "columns": [_("Block"), _("Complaints")],
			 "rows": [{"cells": [b, n], "drill": drill("Complaint", society=society, block=b, registered_on=in_month)} for b, n in blocks]},
		],
	}


# ---------------------------------------------------------------- customer services (DSH-02)
def services_tab(society, now):
	today, month = getdate(now), get_first_day(now)
	in_month = between(month, today)
	open_rows = rows_of("Service Request", {"society": society, "status": ["in", OPEN_SR]}, ["name", "request_type", "kind", "status", "due_by"])
	overdue = [r for r in open_rows if r.due_by and getdate(r.due_by) < today]
	done = rows_of("Service Request", {"society": society, "status": "Completed", "completed_on": between(f"{month} 00:00:00", f"{today} 23:59:59")},
	               ["name", "requested_on", "completed_on"])
	days = [(getdate(r.completed_on) - getdate(r.requested_on)).days for r in done if r.requested_on and r.completed_on]
	rated = rows_of("Complaint", {"society": society, "rating": [">", 0], "closed_on": between(f"{month} 00:00:00", f"{today} 23:59:59")}, ["name", "rating"])
	paid = rows_of("Payment Receipt", {"society": society, "docstatus": 1, "payment_date": in_month}, ["mode", "amount"])
	by_mode = defaultdict(float)
	for p in paid:
		by_mode[p.mode or _("Not set")] += flt(p.amount)
	names = {t.name: t.type_name for t in frappe.get_all("Service Request Type", filters={"society": society}, fields=["name", "type_name"])}
	counts = Counter((r.request_type, r.status) for r in open_rows)
	tiles = [
		tile("open", _("Open requests"), len(open_rows), None, drill("Service Request", society=society, status=["in", list(OPEN_SR)])),
		tile("overdue", _("Overdue requests"), len(overdue), _("Past the days allowed"),
		     drill("Service Request", society=society, name=["in", [r.name for r in overdue] or ["-"]]), "red" if overdue else None),
		tile("completed", _("Completed this month"), len(done), None,
		     drill("Service Request", society=society, status="Completed", completed_on=between(f"{month} 00:00:00", f"{today} 23:59:59"))),
		tile("days", _("Average days to complete"), round(sum(days) / len(days), 1) if days else "–", _("Requests completed this month"),
		     drill("Service Request", society=society, status="Completed", completed_on=between(f"{month} 00:00:00", f"{today} 23:59:59"))),
		tile("rating", _("Residents' rating"), f"{round(sum(r.rating for r in rated) / len(rated), 1)} / 5" if rated else "–",
		     _("{0} closed complaints rated this month").format(len(rated)),
		     drill("Complaint", society=society, rating=[">", 0], closed_on=between(f"{month} 00:00:00", f"{today} 23:59:59"))),
		tile("app", _("Residents on the app"), "–", _("Not in use yet: comes with the resident app"), None),
	]
	return {
		"tiles": tiles,
		"tables": [
			{"title": _("Open requests by type"), "sub": _("And where they are"), "columns": [_("Type"), _("Status"), _("Requests")], "doctype": "Service Request",
			 "rows": [{"cells": [names.get(t, t), _(s), n], "drill": drill("Service Request", society=society, request_type=t, status=s)}
			          for (t, s), n in counts.most_common()]},
			{"title": _("Payments by channel"), "sub": _("This month"), "columns": [_("Channel"), _("Amount"), _("Share")], "doctype": "Payment Receipt",
			 "rows": [{"cells": [_(m), dashboard.rs(a), pct_text(a, sum(by_mode.values()))],
			           "drill": drill("Payment Receipt", society=society, docstatus=1, mode=m, payment_date=in_month)}
			          for m, a in sorted(by_mode.items(), key=lambda x: -x[1])]},
		],
	}


# ---------------------------------------------------------------- field work (DSH-03)
def field_tab(society, now):
	today, month = getdate(now), get_first_day(now)
	in_month = between(f"{month} 00:00:00", f"{today} 23:59:59")
	jobs = rows_of("Field Job", {"society": society, "creation": in_month, "assigned_to": ["is", "set"]},
	               ["name", "assigned_to", "status", "creation", "arrived_on", "done_on", "returned_on"])
	active = rows_of("Field Job", {"society": society, "status": ["in", ACTIVE_JOB], "assigned_to": ["is", "set"]}, ["name", "assigned_to", "due_by"])
	overdue = defaultdict(list)
	for j in active:
		if j.due_by and get_datetime(j.due_by) < now:
			overdue[j.assigned_to].append(j.name)
	per = defaultdict(list)
	for j in jobs:
		per[j.assigned_to].append(j)
	people = sorted(set(per) | set(overdue))
	full = {u: frappe.db.get_value("User", u, "full_name") or u for u in people}
	rows = []
	for u in sorted(people, key=lambda x: full[x].lower()):
		js = per.get(u, [])
		arrive = [time_diff_in_hours(j.arrived_on, j.creation) for j in js if j.arrived_on]
		finish = [time_diff_in_hours(j.done_on, j.creation) for j in js if j.done_on]
		done = [j for j in js if j.status == "Done"]
		back = [j for j in js if j.status == "Returned"]
		rows.append({"cells": [full[u], len(js), len(done), len(overdue.get(u, [])), len(back),
		                       hours_text(sum(arrive) / len(arrive) if arrive else None), hours_text(sum(finish) / len(finish) if finish else None)],
		             "drill": drill("Field Job", society=society, assigned_to=u, creation=in_month)})
	all_done = [j for j in jobs if j.status == "Done"]
	all_back = [j for j in jobs if j.status == "Returned"]
	late = [n for names in overdue.values() for n in names]
	tiles = [
		tile("assigned", _("Jobs this month"), len(jobs), _("Given to a person"), drill("Field Job", society=society, creation=in_month, assigned_to=["is", "set"])),
		tile("done", _("Done"), len(all_done), None, drill("Field Job", society=society, creation=in_month, status="Done")),
		tile("overdue", _("Overdue now"), len(late), _("Still open past the time limit"),
		     drill("Field Job", society=society, name=["in", late or ["-"]]), "red" if late else None),
		tile("returned", _("Returned"), len(all_back), _("Couldn't be completed"), drill("Field Job", society=society, creation=in_month, status="Returned"),
		     "amber" if all_back else None),
	]
	tables = [{
		"title": _("Jobs per field staff member"), "sub": _("Jobs given this month; overdue counts every open job"),
		"columns": [_("Field staff"), _("Assigned"), _("Done"), _("Overdue"), _("Returned"), _("To arrive"), _("To complete")], "rows": rows}]
	# asset maintenance (v1.5, FS-AST-07): planned work overdue and coming up, and assets that keep failing
	from utility_billing.utility_billing import maintenance  # noqa: PLC0415

	m = maintenance.dashboard(society, now)
	faulty = [a.name for a in m.repeats]
	tiles += [
		tile("maintenance_overdue", _("Maintenance overdue"), len(m.overdue), _("Planned work past its date"),
		     drill("Field Job", society=society, name=["in", m.overdue or ["-"]]), "red" if m.overdue else None),
		tile("maintenance_soon", _("Maintenance due in 7 days"), len(m.soon), None, drill("Field Job", society=society, name=["in", m.soon or ["-"]])),
		tile("repeated_faults", _("Assets with repeated faults"), len(faulty), _("3 or more corrective jobs in 90 days"),
		     drill("Network Asset", society=society, name=["in", faulty or ["-"]]), "amber" if faulty else None),
	]
	if m.repeats:
		tables.append({
			"title": _("Assets with repeated faults"), "sub": _("Corrective jobs raised in the last 90 days"),
			"columns": [_("Asset"), _("Kind"), _("Criticality"), _("Faults"), _("Maintenance cost")],
			"rows": [{"cells": [a.asset_name, _(a.asset_type or ""), _(a.criticality or ""), a.faults, frappe.format(a.maintenance_cost, "Currency")],
			          "drill": drill("Field Job", society=society, asset=a.name, job_kind="Corrective")} for a in m.repeats]})
	return {"tiles": tiles, "tables": tables}


# ---------------------------------------------------------------- the page
TABS = {"complaints": complaints_tab, "services": services_tab, "field": field_tab}


def default_society(societies):
	mine = access.societies_of()
	filters = {"society": ["in", mine]} if mine is not None else {}
	return frappe.db.get_value("Complaint", filters, "society", order_by="creation desc") or societies[0].name


@frappe.whitelist()
def get(society: str | None = None, tab: str | None = None):
	if not (rights.can("complaints.desk") or rights.can("complaints.supervise") or rights.can("complaints.all")):
		raise frappe.PermissionError(_("You don't have access to the customer services dashboard."))
	societies = access.visible_societies(order_by="creation desc")
	if not societies:
		return {"empty": True, "message": _("Create a society first.")}
	access.check_society(society)
	society = society or default_society(societies)
	refused = licensing.module_refusal(licensing.COMPLAINTS, society)
	if refused:
		return {"empty": True, "message": refused, "society": society, "societies": dashboard.picker(societies, society)}
	tab = tab if tab in TABS else "complaints"
	now = now_datetime()
	return {"society": society, "society_name": frappe.db.get_value("Society", society, "society_name"),
	        "societies": dashboard.picker(societies, society), "data_label": dashboard.data_label(society), "tab": tab,
	        "updated": now.strftime("%d-%m-%Y %H:%M"), "month_label": getdate(now).strftime("%B %Y"), **hide_unreadable(TABS[tab](society, now))}

