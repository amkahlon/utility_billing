# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The monthly board pack (v1.7, FS-RPT-48, FS-MGT-06): one PDF a society's board reads, made from the figures the dashboard and
the reports already work out. Nothing in it is a new calculation.

Contents: the month's headline figures; billed against collected for the last 12 months; what consumers owe by age; losses by
feeder; complaints received and closed in time; field work; the ten largest defaulters (account, house and amount: no names or
phone numbers); what changed (the dashboard's rule-based facts) and, where the society has the AI add-on's Insights on, its
written summary.

A job makes last month's pack from the 5th of each month (hooks: daily, so a day the server was off is caught up). A manager can
make a month's pack again: the PDF is replaced, the record stays.
"""

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, get_last_day, getdate, now_datetime, nowdate

MAKERS = ("Billing Manager", "General Manager", "Society Admin", "System Manager")
FROM_DAY = 5
PDF = {"page-size": "A4", "margin-top": "12mm", "margin-bottom": "12mm", "margin-left": "11mm", "margin-right": "11mm", "encoding": "UTF-8"}
OPEN_COMPLAINTS = ("Registered", "Assigned", "In Progress", "On Hold", "Reopened")


def month_of(value):
	return getdate(get_first_day(getdate(value)))


def key_of(month) -> str:
	return month_of(month).strftime("%Y-%m")


def name_of(society, month) -> str | None:
	return frappe.db.get_value("Board Pack", {"society": society, "billing_month": month_of(month)})


# ---------------------------------------------------------------- the figures
def complaints_of(society, month) -> dict:
	a, b = month_of(month), f"{get_last_day(month_of(month))} 23:59:59"
	got = frappe.db.sql("""select count(*) received,
			sum(resolved_on is not null) resolved,
			sum(resolved_on is not null and (due_by is null or resolved_on <= due_by)) in_time
		from `tabComplaint` where society = %s and registered_on between %s and %s and status not in ('Rejected', 'Duplicate')""",
	                    (society, a, b), as_dict=True)[0]
	received, resolved, in_time = cint(got.received), cint(got.resolved), cint(got.in_time)
	still = frappe.db.count("Complaint", {"society": society, "status": ["in", list(OPEN_COMPLAINTS)]})
	return {"received": received, "resolved": resolved, "in_time": in_time,
	        "in_time_pct": round(in_time / resolved * 100, 1) if resolved else None, "open_now": still}


def field_work_of(society, month) -> dict:
	a, b = month_of(month), f"{get_last_day(month_of(month))} 23:59:59"
	done = frappe.db.sql("""select count(*) n, sum(due_by is null or done_on <= due_by) in_time from `tabField Job`
	                        where society = %s and status = 'Done' and done_on between %s and %s""", (society, a, b), as_dict=True)[0]
	open_now = frappe.db.count("Field Job", {"society": society, "status": ["in", ["Open", "Accepted", "On the Way", "Arrived"]]})
	return {"done": cint(done.n), "in_time": cint(done.in_time), "open_now": open_now}


def defaulters_of(society, month, limit=10) -> list[dict]:
	"""The largest defaulters at the month's end (60 days or more overdue): account, house, block, amount, days. No names."""
	from utility_billing.utility_billing import mis  # noqa: PLC0415

	as_of = min(getdate(get_last_day(month_of(month))), getdate(nowdate()))
	rows = mis.REPORTS["defaulters"]["fn"](frappe._dict({"society": society, "as_of": str(as_of), "min_days": 60, "min_amount": 1}))["data"]
	rows = [r for r in rows if r.get("connection") and r["connection"] != _("Total")]
	return [{"connection": r["connection"], "property_no": r.get("property_no"), "block": r.get("block"), "owed": flt(r["owed"]),
	         "oldest": cint(r["oldest"]), "stage": r.get("last_stage")} for r in rows[:limit]]


def figures(society, month) -> dict:
	"""Everything the pack prints."""
	from utility_billing.utility_billing import ai, dashboard, mis  # noqa: PLC0415

	month = month_of(month)
	fig = dashboard.figures_for(society, month, refresh=True)
	series = mis.monthly_series(society, mis.last_months(month, 12))
	insight = ai.insights_for(society, month)
	soc = frappe.get_cached_doc("Society", society)
	return {"society": society, "society_name": soc.society_name, "month": str(month), "month_label": month.strftime("%B %Y"),
	        "headline": [{"label": h["label"], "value": h["value"], "sub": h.get("sub") or "",
	                      "change": (h.get("delta") or {}).get("text"), "vs": h.get("vs") if h.get("delta") else ""} for h in fig["headline"]],
	        "series": series, "ageing": fig["ageing"], "feeders": fig["feeders"], "feeders_have_input": fig["feeders_have_input"],
	        "channels": fig["channels"], "complaints": complaints_of(society, month), "field_work": field_work_of(society, month),
	        "defaulters": defaulters_of(society, month), "facts": [f["text"] for f in insight["facts"]][:10],
	        "summary": insight.get("summary"), "made_on": str(now_datetime())[:16]}


def summary_of(data) -> str:
	return "\n".join(f"{h['label']}: {h['value']}" + (f" ({h['change']} {h['vs']})" if h["change"] else "") for h in data["headline"])


# ---------------------------------------------------------------- the PDF
def html(society, month, data=None) -> str:
	from utility_billing.utility_billing import account_print, dashboard  # noqa: PLC0415

	data = data or figures(society, month)
	top = max([max(flt(m["billed"]), flt(m["collected"])) for m in data["series"]] or [0]) or 1
	return frappe.render_template("utility_billing/templates/boardpack/pack.html", {
		"d": data, "soc": account_print.society_header(society, get_last_day(month_of(month))), "rs": dashboard.rs, "top": top, "_": _})


def make(society, month, by=None):
	"""Make (or make again) the month's pack: the record, its PDF as a private file, its key figures as text."""
	from frappe.utils.file_manager import save_file  # noqa: PLC0415

	from utility_billing import pdf as ubpdf  # noqa: PLC0415
	from utility_billing.utility_billing import account_print  # noqa: PLC0415

	month = month_of(month)
	if month > month_of(nowdate()):
		frappe.throw(_("{0} hasn't started yet.").format(month.strftime("%B %Y")))
	if not frappe.db.exists("Utility Bill", {"society": society, "billing_month": month, "docstatus": 1}):
		frappe.throw(_("{0} has no posted bills for {1}, so there is nothing for a board pack.").format(
			frappe.db.get_value("Society", society, "society_name"), month.strftime("%B %Y")))
	data = figures(society, month)
	content = ubpdf.render(account_print.wrap(html(society, month, data), _("Board pack")), options=dict(PDF))
	name = name_of(society, month)
	if name:
		doc = frappe.get_doc("Board Pack", name)
	else:
		doc = frappe.get_doc({"doctype": "Board Pack", "society": society, "billing_month": month, "month_key": key_of(month)})
		doc.flags.from_boardpack = True
		doc.flags.ignore_permissions = True
		doc.insert()
	for old in frappe.get_all("File", filters={"attached_to_doctype": "Board Pack", "attached_to_name": doc.name}, pluck="name"):
		frappe.delete_doc("File", old, ignore_permissions=True, force=True)
	f = save_file(f"board-pack-{society}-{key_of(month)}.pdf", content, "Board Pack", doc.name, is_private=1)
	doc.db_set({"pdf": f.file_url, "made_on": now_datetime(), "made_by": by or frappe.session.user, "summary": summary_of(data),
	            "pack_title": _("{0}: board pack for {1}").format(data["society_name"], data["month_label"])})
	return doc


def content_of(name) -> tuple[str, bytes]:
	"""(file name, the PDF's bytes) of a pack."""
	doc = frappe.get_doc("Board Pack", name)
	files = frappe.get_all("File", filters={"attached_to_doctype": "Board Pack", "attached_to_name": name, "file_url": doc.pdf}, pluck="name", limit=1)
	if not files:
		frappe.throw(_("This board pack has no PDF. Make it again."))
	f = frappe.get_doc("File", files[0])
	return f.file_name, f.get_content()


def monthly(as_of=None) -> list[str]:
	"""From the 5th: last month's pack for every society that billed that month and has none yet. Returns those made."""
	today = getdate(as_of or nowdate())
	if today.day < FROM_DAY:
		return []
	month = month_of(add_months(today, -1))
	made = []
	for society in frappe.get_all("Society", pluck="name"):
		if name_of(society, month) or not frappe.db.exists("Utility Bill", {"society": society, "billing_month": month, "docstatus": 1}):
			continue
		try:
			made.append(make(society, month, by="Administrator").name)
			if not frappe.flags.in_test:
				frappe.db.commit()  # nosemgrep: one society's pack stands whatever happens to the next
		except Exception:  # noqa: BLE001 - one society's failure doesn't stop the others; it is logged for the office
			if frappe.flags.in_test:
				raise
			frappe.db.rollback()
			frappe.log_error(title=f"Board pack for {society} {key_of(month)} failed")
	return made


@frappe.whitelist(methods=["POST"])
def make_again(society: str, month: str):
	"""Make a month's board pack (again) now. A Billing Manager, General Manager or Society Admin of the society."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	if not set(frappe.get_roles()) & set(MAKERS):
		raise frappe.PermissionError(_("A Billing Manager or a General Manager makes a board pack."))
	access.check_society(society)
	return make(society, month).name
