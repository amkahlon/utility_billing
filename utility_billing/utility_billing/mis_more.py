# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""More reports (increment 20; FS-RPT-03, 12, 22, 25, 28, 36, 38, 43). Registered in the same registry as mis.py (imported at its end)."""

import statistics
from collections import OrderedDict, defaultdict

import frappe
from frappe import _
from frappe.utils import add_months, cint, date_diff, flt, getdate, nowdate

from utility_billing.utility_billing.mis import (
	BILLING, BLOCK, EXEC, FINANCE, RECOVERY, col, month_start, pct, report, society_of, sql, total_row,
)

PERIOD = [dict(fieldname="society", label="Society", fieldtype="Link", options="Society"),
          dict(fieldname="from_date", label="From", fieldtype="Date", default="@month_start"),
          dict(fieldname="to_date", label="To", fieldtype="Date", default="@today")]


def _period(f):
	return getdate(f.get("from_date") or month_start(nowdate())), getdate(f.get("to_date") or nowdate())


# ---------------------------------------------------------------- installment plans (RPT-25)
@report("installment_plans", "Installment Plans", RECOVERY + ["Billing Officer"],
        [PERIOD[0], dict(fieldname="plan_status", label="Status", fieldtype="Select", options="\nActive\nCompleted\nWithdrawn\nDefaulted\nCancelled")],
        "Every approved plan: amount, down payment, installments billed, paid and missed, and what is still to come.", ref_doctype="Installment Plan")
def installment_plans(f):
	s = society_of(f)
	cond, values = ["p.society = %(s)s", "p.docstatus = 1"], {"s": s}
	if f.get("plan_status"):
		cond.append("p.plan_status = %(st)s")
		values["st"] = f.plan_status
	data = []
	for p in sql(f"""select p.name, p.connection, p.consumer_name, p.plan_status, p.amount_to_split, p.down_payment, p.installments, p.installment_amount,
	                        p.first_month, p.approved_by from `tabInstallment Plan` p where {' and '.join(cond)} order by p.creation""", values):
		rows = frappe.get_all("Installment Row", filters={"parent": p.name}, fields=["status", "amount"])
		count = defaultdict(int)
		left = 0.0
		for r in rows:
			count[r.status] += 1
			if r.status in ("Scheduled", "Billed"):
				left += flt(r.amount)
		data.append({**p, "billed": count["Billed"] + count["Paid"] + count["Missed"], "paid": count["Paid"], "missed": count["Missed"], "to_come": round(left, 2)})
	by = defaultdict(int)
	for d in data:
		by[d["plan_status"]] += 1
	summary = [{"value": by[k], "label": _(k), "datatype": "Int", "indicator": "Red" if k == "Defaulted" else "Blue"}
	           for k in ("Active", "Completed", "Withdrawn", "Cancelled")]
	return {"columns": [col("Plan", "name", "Link", 120, "Installment Plan"), col("Account", "connection", "Link", 110, "Connection"),
	                    col("Consumer", "consumer_name", width=150), col("Status", "plan_status", width=100), col("Amount", "amount_to_split", "Currency", 110),
	                    col("Down Payment", "down_payment", "Currency", 110), col("Installments", "installments", "Int", 100),
	                    col("Each", "installment_amount", "Currency", 100), col("Billed", "billed", "Int", 70), col("Paid", "paid", "Int", 70),
	                    col("Missed", "missed", "Int", 70), col("Still to Come", "to_come", "Currency", 110), col("Approved By", "approved_by", width=150)],
	        "data": data, "summary": summary}


# ---------------------------------------------------------------- consumer movement (RPT-36) and disconnections (RPT-28)
MOVEMENT = ("New connection", "Temporary connection", "Disconnection", "Reconnection", "Permanent disconnection", "Change of category",
            "Load change", "Change of name or ownership", "Tenant moving in", "Tenant leaving", "Meter change", "Net-metering connection")


@report("consumer_movement", "Consumer Movement", BILLING + ["Society Admin"], PERIOD,
        "New connections, disconnections, reconnections, closures, category, load, owner and tenant changes completed in the period.",
        ref_doctype="Service Request")
def consumer_movement(f):
	s = society_of(f)
	a, z = _period(f)
	rows = sql("""select kind, count(*) n from `tabService Request` where society = %(s)s and status = 'Completed' and date(completed_on) between %(a)s and %(z)s
	              and kind in %(k)s group by kind""", {"s": s, "a": a, "z": z, "k": MOVEMENT})
	got = {r.kind: cint(r.n) for r in rows}
	direct = cint(sql("""select count(*) n from `tabConnection` c where c.society = %(s)s and c.connection_date between %(a)s and %(z)s
	                     and not exists (select 1 from `tabService Request` r where r.connection = c.name and r.kind in ('New connection', 'Temporary connection'))""",
	                  {"s": s, "a": a, "z": z})[0].n)
	active = cint(sql("select count(*) n from `tabConnection` where society = %(s)s and status = 'Active'", {"s": s})[0].n)
	data = [{"movement": _(k), "count": got.get(k, 0)} for k in MOVEMENT]
	data.append({"movement": _("Connections entered directly (not through a request)"), "count": direct})
	data = [d for d in data if d["count"]]
	summary = [{"value": got.get("New connection", 0) + got.get("Temporary connection", 0) + direct, "label": _("Joined"), "datatype": "Int", "indicator": "Green"},
	           {"value": got.get("Disconnection", 0) + got.get("Permanent disconnection", 0), "label": _("Disconnected or closed"), "datatype": "Int", "indicator": "Red"},
	           {"value": active, "label": _("Active now"), "datatype": "Int", "indicator": "Blue"}]
	return {"columns": [col("Movement", "movement", width=320), col("Count", "count", "Int", 100)], "data": data, "summary": summary}


@report("disconnections_register", "Disconnections and Reconnections", RECOVERY, PERIOD,
        "Every disconnection, reconnection and closure requested in the period: why, when it took effect, its status and the account's balance.",
        ref_doctype="Service Request")
def disconnections_register(f):
	from utility_billing.utility_billing import account  # noqa: PLC0415

	s = society_of(f)
	a, z = _period(f)
	data = []
	for r in sql("""select name, kind, connection, consumer_name, status, requested_on, effective_date, completed_on, disconnection_reason, result_note
	               from `tabService Request` where society = %(s)s and kind in ('Disconnection', 'Reconnection', 'Permanent disconnection')
	               and requested_on between %(a)s and %(z)s order by requested_on, name""", {"s": s, "a": a, "z": z}):
		data.append({**r, "kind": _(r.kind), "owes": round(account.balance(r.connection), 2) if r.connection else None})
	return {"columns": [col("Request", "name", "Link", 120, "Service Request"), col("What", "kind", width=170), col("Account", "connection", "Link", 110, "Connection"),
	                    col("Consumer", "consumer_name", width=150), col("Why", "disconnection_reason", width=120), col("Status", "status", width=100),
	                    col("Requested", "requested_on", "Date", 100), col("Takes Effect", "effective_date", "Date", 100),
	                    col("Done On", "completed_on", "Datetime", 140), col("Owes Now", "owes", "Currency", 110)], "data": data,
	        "message": _("The notices before a disconnection are in the Recovery Notices Register.")}


# ---------------------------------------------------------------- no-dues certificates (RPT-43)
@report("nodues_certificates", "No-Dues Certificates Issued", BILLING + ["Society Admin"], PERIOD,
        "Certificates issued in the period with their number and verification code.", ref_doctype="Service Request")
def nodues_certificates(f):
	s = society_of(f)
	a, z = _period(f)
	data = sql("""select certificate_no, verification_code, connection, consumer_name, date(completed_on) issued_on, name request
	              from `tabService Request` where society = %(s)s and kind = 'No-dues certificate' and status = 'Completed'
	              and date(completed_on) between %(a)s and %(z)s order by completed_on""", {"s": s, "a": a, "z": z})
	return {"columns": [col("Certificate", "certificate_no", width=150), col("Verification Code", "verification_code", width=130),
	                    col("Account", "connection", "Link", 110, "Connection"), col("Consumer", "consumer_name", width=170),
	                    col("Issued On", "issued_on", "Date", 100), col("Request", "request", "Link", 120, "Service Request")], "data": data}


# ---------------------------------------------------------------- detection bills and abnormal consumption (RPT-12)
# ---------------------------------------------------------------- monthly units, with the previous system's bills (increment 64)
DELIVERED = "case when ifnull(b.nm_method, '') != '' then b.import_units else b.units end"  # what the meter recorded: imports for solar accounts


def first_billed_month(society):
	"""The society's first billing month in this system; the previous system's bills (Legacy Bill) cover the months before it."""
	m = frappe.db.sql("select min(billing_month) from `tabUtility Bill` where society = %s and docstatus = 1", society)[0][0]
	return getdate(m) if m else None


def monthly_units(society, first, last, connections=None) -> dict:
	"""{connection: {month: units}} for the months first..last: the units on the posted bills (imports for solar accounts) and, for months
	without one, the units billed by the previous system. Without the migrated history every account would look new for a year."""
	first, last = month_start(first), month_start(last)
	cond = " and b.connection in %(c)s" if connections else ""
	v = {"s": society, "a": first, "z": last, "c": tuple(connections or ())}
	out = defaultdict(dict)
	for r in sql(f"""select b.connection, b.billing_month m, sum({DELIVERED}) u from `tabUtility Bill` b where b.society = %(s)s and b.docstatus = 1
	                and b.billing_month between %(a)s and %(z)s {cond} group by b.connection, b.billing_month""", v):
		out[r.connection][getdate(r.m)] = flt(r.u)
	solar = solar_accounts(society)
	for r in sql(f"""select b.connection, b.billing_month m, sum(b.units) u from `tabLegacy Bill` b force index (ub_legacy_conn) where b.society = %(s)s
	                and b.billing_month between %(a)s and %(z)s {cond} group by b.connection, b.billing_month""", v):
		if r.connection not in solar:
			out[r.connection].setdefault(getdate(r.m), flt(r.u))
	return out


def solar_accounts(society) -> set:
	"""Accounts billed under net metering here. The previous system's units for them are net (imports less exports, often negative), not
	what the meter imported, so their history starts with their first bill here."""
	return set(frappe.db.sql_list("""select distinct connection from `tabUtility Bill` where society = %s and docstatus = 1
	                                 and ifnull(nm_method, '') != ''""", society))


@report("detection_bills", "Detection Bills", BILLING + ["Recovery Officer"], PERIOD,
        "Detection bills requested in the period: the units and amount assessed, and where each request stands.",
        ref_doctype="Service Request")
def detection_bills(f):
	a, z = _period(f)
	data = sql("""select name request, date(requested_on) requested_on, connection, consumer_name, assessed_units units, assessed_amount amount,
	              status, adjustment from `tabService Request` where society = %(s)s and kind = 'Detection bill'
	              and date(requested_on) between %(a)s and %(z)s order by requested_on, name""", {"s": society_of(f), "a": a, "z": z})
	for d in data:
		d.status = _(d.status)
	return {"columns": [col("Request", "request", "Link", 130, "Service Request"), col("Requested On", "requested_on", "Date", 110),
	                    col("Account", "connection", "Link", 120, "Connection"), col("Consumer", "consumer_name", width=170),
	                    col("Units Assessed", "units", "Float", 110), col("Amount", "amount", "Currency", 120), col("Status", "status", width=110),
	                    col("Billed By", "adjustment", width=140)],
	        "data": data,
	        "summary": [{"value": len(data), "label": _("Detection bills"), "datatype": "Int", "indicator": "Blue"},
	                    {"value": round(sum(flt(d.units) for d in data), 2), "label": _("Units assessed"), "datatype": "Float", "indicator": "Blue"},
	                    {"value": round(sum(flt(d.amount) for d in data), 2), "label": _("Amount assessed"), "datatype": "Currency", "indicator": "Orange"}]}


ABNORMAL_LOW, ABNORMAL_HIGH = 0.5, 2.0
SEASON_MIN_ACCOUNTS = 20  # fewer accounts with history than this: no seasonal adjustment


def season_factor(pairs) -> float:
	"""How the society's use moved from the months compared with to this month: the units now of the accounts with history over their
	average before. Summer to winter halves everyone's use; dividing it out leaves what is unusual for the account itself."""
	pairs = [(flt(now), flt(avg)) for now, avg in pairs if flt(avg) > 0]
	if len(pairs) < SEASON_MIN_ACCOUNTS:
		return 1.0
	before = sum(a for _n, a in pairs)
	return sum(n for n, _a in pairs) / before if before else 1.0


@report("abnormal_consumption", "Abnormal Consumption", BILLING + ["Recovery Officer"],
        [PERIOD[0], dict(fieldname="month", label="Billing Month", fieldtype="Date", default="@month_start"),
         dict(fieldname="show", label="Show", fieldtype="Select", options="\nUnusually low\nUnusually high")],
        "The month's bills whose units are less than half or more than twice what the account's own last 3 months lead to expect, "
        "allowing for the change of season (the previous system's bills count for the months before go-live).")
def abnormal_consumption(f):
	s = society_of(f)
	month = month_start(f.get("month") or nowdate())
	bills = sql(f"""select b.name bill, b.connection, b.consumer_name, {DELIVERED} units, {BLOCK} block
	               from `tabUtility Bill` b left join `tabProperty` p on p.name = b.property
	               where b.society = %(s)s and b.docstatus = 1 and b.billing_month = %(m)s""", {"s": s, "m": month})
	before = [getdate(add_months(month, -i)) for i in (1, 2, 3)]
	hist = monthly_units(s, before[-1], before[0])
	compared = []
	for b in bills:
		h = [hist[b.connection][m] for m in before if m in hist.get(b.connection, {})]
		if len(h) >= 2 and sum(h) > 0:
			compared.append((b, sum(h) / len(h), len(h)))
	factor = season_factor((b.units, avg) for b, avg, _n in compared)
	data = []
	for b, avg, n in compared:
		expected = avg * factor
		ratio = flt(b.units) / expected if expected > 0 else 0
		if ABNORMAL_LOW <= ratio <= ABNORMAL_HIGH:
			continue
		kind = _("Unusually low") if ratio < ABNORMAL_LOW else _("Unusually high")
		if f.get("show") and _(f.show) != kind:
			continue
		data.append({"kind": kind, "connection": b.connection, "consumer_name": b.consumer_name, "block": b.block, "bill": b.bill,
		             "units": flt(b.units), "average": round(avg, 1), "expected": round(expected, 1), "percent": round(ratio * 100), "months": n})
	data.sort(key=lambda r: (r["kind"] != _("Unusually low"), r["percent"] if r["kind"] == _("Unusually low") else -r["percent"]))
	low = sum(1 for r in data if r["kind"] == _("Unusually low"))
	return {"columns": [col("What", "kind", width=120), col("Account", "connection", "Link", 120, "Connection"), col("Consumer", "consumer_name", width=170),
	                    col("Block", "block", width=90), col("Bill", "bill", "Link", 140, "Utility Bill"), col("Units", "units", "Float", 90),
	                    col("Average Before", "average", "Float", 110), col("Expected Now", "expected", "Float", 110),
	                    col("% of Expected", "percent", "Int", 100), col("Months Averaged", "months", "Int", 110)],
	        "data": data,
	        "summary": [{"value": low, "label": _("Unusually low"), "datatype": "Int", "indicator": "Orange"},
	                    {"value": len(data) - low, "label": _("Unusually high"), "datatype": "Int", "indicator": "Red"}],
	        "message": _("Expected now = the account's average of the 3 months before (at least 2 billed) × how the whole society's use moved since "
	                     "({0}%), so the change of season isn't counted as unusual. Units are what the meter recorded (imports, for solar accounts).").format(
	                         round(factor * 100))}


# ---------------------------------------------------------------- channel fees (RPT-22)
def channel_fee(amount, rule):
	fee = flt(amount) * flt(rule.fee_percent) / 100 + flt(rule.fixed_fee)
	return round(min(fee, flt(rule.cap)) if flt(rule.cap) > 0 else fee, 2)


@report("channel_fees", "Channel Fees and Commissions", FINANCE, PERIOD,
        "What each payment channel charges the society for the payments it collected in the period, from the fees set on the Society.",
        ref_doctype="Payment Receipt")
def channel_fees(f):
	s = society_of(f)
	a, z = _period(f)
	rules = {r.mode: r for r in frappe.get_cached_doc("Society", s).get("channel_fees") or []}
	acc = OrderedDict()
	for p in sql("""select mode, amount from `tabPayment Receipt` where society = %(s)s and docstatus = 1 and status != 'Reversed'
	               and payment_date between %(a)s and %(z)s order by mode""", {"s": s, "a": a, "z": z}):
		row = acc.setdefault(p.mode, {"mode": _(p.mode), "payments": 0, "collected": 0.0, "fees": 0.0, "rule": ""})
		row["payments"] += 1
		row["collected"] += flt(p.amount)
		rule = rules.get(p.mode)
		if rule:
			row["fees"] += channel_fee(p.amount, rule)
			row["rule"] = _("{0}% + Rs {1}{2}").format(flt(rule.fee_percent), flt(rule.fixed_fee), _(", at most Rs {0}").format(flt(rule.cap)) if flt(rule.cap) else "")
	data = []
	for row in acc.values():
		row["fees"] = round(row["fees"], 2)
		row["net"] = round(row["collected"] - row["fees"], 2)
		row["rate"] = pct(row["fees"], row["collected"])
		data.append(row)
	if data:
		data.append(total_row("mode", _("Total"), data, ("payments", "collected", "fees", "net")))
	return {"columns": [col("Channel", "mode", width=140), col("Payments", "payments", "Int", 90), col("Collected", "collected", "Currency", 130),
	                    col("Fees", "fees", "Currency", 110), col("Net Received", "net", "Currency", 130), col("Fees %", "rate", "Percent", 80),
	                    col("Fee Rule", "rule", width=200)], "data": data,
	        "message": _("Set each channel's fee on the Society (Channel fees and commissions); channels without a fee show no fee.")}


# ---------------------------------------------------------------- revenue against target (RPT-38)
@report("revenue_vs_target", "Revenue against Target", FINANCE,
        [PERIOD[0], dict(fieldname="year", label="Year", fieldtype="Int")],
        "Billing and collection each month against the society's revenue targets, with the difference and the year to date.", ref_doctype="Revenue Target")
def revenue_vs_target(f):
	s = society_of(f)
	year = cint(f.get("year")) or getdate(nowdate()).year
	budget = defaultdict(lambda: [0.0, 0.0])
	for r in sql("""select m.month, m.billed, m.collected from `tabTarget Month` m join `tabRevenue Target` b on b.name = m.parent
	               where b.society = %(s)s and b.target_year = %(y)s""", {"s": s, "y": year}):
		budget[str(month_start(r.month))][0] += flt(r.billed)
		budget[str(month_start(r.month))][1] += flt(r.collected)
	billed = {str(r.m): flt(r.v) for r in sql("""select billing_month m, sum(current_amount) v from `tabUtility Bill` where society = %(s)s and docstatus = 1
	                                             and status = 'Posted' and billing_month between %(a)s and %(z)s group by billing_month""",
	                                         {"s": s, "a": f"{year}-01-01", "z": f"{year}-12-31"})}
	collected = {str(r.m): flt(r.v) for r in sql("""select date_format(payment_date, '%%Y-%%m-01') m, sum(amount) v from `tabPayment Receipt`
	                                                where society = %(s)s and docstatus = 1 and status != 'Reversed' and year(payment_date) = %(y)s group by 1""",
	                                             {"s": s, "y": year})}
	data, ytd = [], [0.0] * 4
	for m in range(1, 13):
		k = f"{year}-{m:02d}-01"
		bb, bc = budget[k] if k in budget else (0.0, 0.0)
		ab, ac = billed.get(k, 0.0), collected.get(k, 0.0)
		if not (bb or bc or ab or ac):
			continue
		for i, v in enumerate((bb, ab, bc, ac)):
			ytd[i] += v
		data.append({"month": getdate(k).strftime("%b %Y"), "budget_billed": bb, "billed": ab, "billed_diff": round(ab - bb, 2), "billed_pct": pct(ab, bb) if bb else None,
		             "budget_collected": bc, "collected": ac, "collected_diff": round(ac - bc, 2), "collected_pct": pct(ac, bc) if bc else None})
	if data:
		data.append({"month": _("Year to date"), "budget_billed": ytd[0], "billed": ytd[1], "billed_diff": round(ytd[1] - ytd[0], 2),
		             "billed_pct": pct(ytd[1], ytd[0]) if ytd[0] else None, "budget_collected": ytd[2], "collected": ytd[3],
		             "collected_diff": round(ytd[3] - ytd[2], 2), "collected_pct": pct(ytd[3], ytd[2]) if ytd[2] else None})
	return {"columns": [col("Month", "month", width=110), col("Billing Target", "budget_billed", "Currency", 120), col("Billed", "billed", "Currency", 120),
	                    col("Difference", "billed_diff", "Currency", 110), col("% of Target", "billed_pct", "Percent", 100),
	                    col("Collection Target", "budget_collected", "Currency", 130), col("Collected", "collected", "Currency", 120),
	                    col("Difference", "collected_diff", "Currency", 110), col("% of Target", "collected_pct", "Percent", 100)], "data": data,
	        "message": _("Billed is the current bills of the billing month; collected is the payments received in the month. The DISCO margin is in DISCO Bill vs Resident Billing.")}


# ---------------------------------------------------------------- consumption analytics (RPT-03)
@report("consumption_analytics", "Consumption Analytics", BILLING + ["Recovery Officer"],
        [PERIOD[0], dict(fieldname="month", label="Month", fieldtype="Date", default="@month_start"),
         dict(fieldname="show", label="Show", fieldtype="Select", options="Unusual Consumption\nSeasonality\nRevenue Forecast", default="Unusual Consumption")],
        "Rule-based analytics: accounts whose use dropped sharply or is far below similar properties, the seasonal pattern, and a revenue forecast.")
def consumption_analytics(f):
	s = society_of(f)
	month = month_start(f.get("month") or nowdate())
	show = f.get("show") or "Unusual Consumption"
	if show == "Seasonality":
		return _seasonality(s, month)
	if show == "Revenue Forecast":
		return _forecast(s, month)
	return _unusual(s, month)


def _unusual(s, month):
	bills = sql(f"""select b.connection, b.consumer_name, {DELIVERED} units, b.consumer_category cat, ifnull(p.plot_size_class, '') size, {BLOCK} block
	               from `tabUtility Bill` b left join `tabProperty` p on p.name = b.property
	               where b.society = %(s)s and b.docstatus = 1 and b.billing_month = %(m)s""", {"s": s, "m": month})
	peers = defaultdict(list)
	for b in bills:
		peers[(b.cat, b.size)].append(flt(b.units))
	medians = {k: statistics.median(v) for k, v in peers.items() if len(v) >= 5}
	hist = monthly_units(s, add_months(month, -6), add_months(month, -1))
	own_of = {}
	for b in bills:
		h = list(hist.get(b.connection, {}).values())
		own_of[b.connection] = sum(h) / len(h) if len(h) >= 3 else None
	factor = season_factor((b.units, own_of[b.connection]) for b in bills if own_of[b.connection])
	data = []
	for b in bills:
		reasons = []
		own = own_of[b.connection]
		expected = own * factor if own else None
		if expected and expected > 0 and flt(b.units) < expected * 0.5:
			reasons.append(_("dropped to {0}% of what its own 6-month average ({1}) leads to expect this season").format(
				round(flt(b.units) / expected * 100), round(own)))
		median = medians.get((b.cat, b.size))
		if median and median > 0 and flt(b.units) < median * 0.3:
			reasons.append(_("{0}% of the median of similar properties ({1})").format(round(flt(b.units) / median * 100), round(median)))
		if reasons:
			data.append({"connection": b.connection, "consumer_name": b.consumer_name, "block": b.block, "units": flt(b.units),
			             "own_average": round(own) if own else None, "peer_median": round(median) if median else None, "why": "; ".join(reasons)})
	data.sort(key=lambda r: r["units"])
	return {"columns": [col("Account", "connection", "Link", 110, "Connection"), col("Consumer", "consumer_name", width=160), col("Block", "block", width=90),
	                    col("Units", "units", "Float", 90), col("Own Average", "own_average", "Float", 100), col("Similar Median", "peer_median", "Float", 110),
	                    col("Why Suspected", "why", width=380)], "data": data,
	        "message": _("A lead for inspection, not a finding: units below half of what the account's own 6-month average leads to expect "
	                     "once the society's change of season ({0}%) is allowed for (the previous system's bills count), or below 30% of the median of at "
	                     "least 5 properties of the same category and plot size. Solar accounts are judged on their imports.").format(round(factor * 100))}


def _seasonality(s, month):
	cutoff = first_billed_month(s) or add_months(month, 1)
	rows = sql(f"""select month(m) m, avg(u) u, count(*) n from (
	                 select b.billing_month m, {DELIVERED} u from `tabUtility Bill` b where b.society = %(s)s and b.docstatus = 1
	                 and b.billing_month between %(f)s and %(t)s
	                 union all
	                 select billing_month, units from `tabLegacy Bill` where society = %(s)s and billing_month between %(f)s and %(t)s
	                 and billing_month < %(c)s and connection not in %(solar)s) x group by month(m) order by 1""",
	           {"s": s, "f": add_months(month, -23), "t": month, "c": cutoff, "solar": tuple(solar_accounts(s)) or ("",)})
	overall = statistics.mean([flt(r.u) for r in rows]) if rows else 0
	data = [{"month": getdate(f"2000-{int(r.m):02d}-01").strftime("%B"), "avg_units": round(flt(r.u), 1), "bills": cint(r.n),
	         "index": round(flt(r.u) / overall * 100) if overall else None} for r in rows]
	return {"columns": [col("Month", "month", width=120), col("Average Units per Bill", "avg_units", "Float", 160), col("Bills", "bills", "Int", 80),
	                    col("Season Index (100 = average)", "index", "Int", 200)], "data": data,
	        "chart": {"data": {"labels": [d["month"] for d in data], "datasets": [{"name": _("Season index"), "values": [d["index"] or 0 for d in data]}]},
	                  "type": "bar"} if data else None,
	        "message": _("The last 24 months of bills by calendar month, the previous system's included. Units are what the meter recorded.")}


def _forecast(s, month):
	billed = {str(r.m): flt(r.v) for r in sql("""select billing_month m, sum(current_amount) v from `tabUtility Bill` where society = %(s)s
	                                             and docstatus = 1 and status = 'Posted' group by billing_month""", {"s": s})}
	for r in sql("""select billing_month m, sum(current_amount) v from `tabLegacy Bill` where society = %(s)s and billing_month < %(c)s
	               group by billing_month""", {"s": s, "c": first_billed_month(s) or add_months(month, 1)}):
		billed.setdefault(str(r.m), flt(r.v))
	val = lambda d: billed.get(str(month_start(d)), 0.0)  # noqa: E731
	recent = [val(add_months(month, -i)) for i in range(0, 3)]
	year_ago = [val(add_months(month, -12 - i)) for i in range(0, 3)]
	both = [(r, y) for r, y in zip(recent, year_ago) if r and y]  # only months billed in both years
	growth = (sum(r for r, _y in both) / sum(y for _r, y in both)) if len(both) == 3 else None
	data = []
	for i in range(1, 4):
		m = add_months(month, i)
		last_year = val(add_months(m, -12))
		if growth and last_year:
			fc, how = last_year * growth, _("same month last year × recent growth ({0}%)").format(round((growth - 1) * 100, 1))
		else:
			nonzero = [x for x in recent if x]
			fc, how = (sum(nonzero) / len(nonzero) if nonzero else 0), _("average of the last 3 months")
		data.append({"month": getdate(m).strftime("%b %Y"), "forecast": round(fc, 2), "basis": how})
	return {"columns": [col("Month", "month", width=110), col("Forecast Billing", "forecast", "Currency", 150), col("How", "basis", width=320)],
	        "data": data if any(d["forecast"] for d in data) else [], "message": _("A simple forecast of billing from the society's own history, the previous system's bills included.")}



# ---------------------------------------------------------------- revenue assurance (FS-RA-09; increment 21)
@report("revenue_assurance", "Revenue Assurance Findings", EXEC + ["Recovery Officer"],
        [PERIOD[0], dict(fieldname="from_month", label="From Month", fieldtype="Date"), dict(fieldname="to_month", label="To Month", fieldtype="Date"),
         dict(fieldname="view", label="Show", fieldtype="Select", options="By Check\nBy Officer\nBy Age\nBy Month\nOpen Findings", default="By Check")],
        "Revenue assurance findings: how many each check raised, how many are open or closed, the revenue at risk and what was recovered; "
        "the open findings by age; the findings month by month with the false alarms; or the open findings to work.",
        ref_doctype="RA Finding")
def revenue_assurance(f):
	s = society_of(f)
	cond, values = ["society = %(s)s", "ifnull(trial, 0) = 0"], {"s": s}  # findings of a check on trial are in Check Accuracy only
	if f.get("from_month"):
		cond.append("(billing_month is null or billing_month >= %(fm)s)")
		values["fm"] = month_start(f.from_month)
	if f.get("to_month"):
		cond.append("(billing_month is null or billing_month <= %(tm)s)")
		values["tm"] = month_start(f.to_month)
	where = " and ".join(cond)
	view = f.get("view") or "By Check"
	if view == "Open Findings":
		data = sql(f"""select name, check_type, billing_month, subject, connection, score, amount_at_risk, status, assigned_to, details
		               from `tabRA Finding` where {where} and status != 'Closed' order by score desc, amount_at_risk desc""", values)
		return {"columns": [col("Finding", "name", "Link", 100, "RA Finding"), col("Check", "check_type", width=200), col("Month", "billing_month", "Date", 95),
		                    col("Subject", "subject", width=130), col("Account", "connection", "Link", 110, "Connection"), col("Score", "score", "Int", 65),
		                    col("At Risk", "amount_at_risk", "Currency", 100), col("Status", "status", width=95), col("Assigned To", "assigned_to", width=150),
		                    col("Details", "details", width=380)], "data": data}
	if view == "By Age":  # increment 83 (AI-RA-07): how long the open findings have waited
		from utility_billing.utility_billing.mis import BANDS, band_of  # noqa: PLC0415

		# the age counts from the site's today, not the database clock's (which can be on another date near midnight)
		rows = sql(f"""select status, amount_at_risk, creation from `tabRA Finding` where {where} and status != 'Closed'""", values)
		for r in rows:
			r.age = date_diff(nowdate(), getdate(r.creation))
		by = OrderedDict((b, {"band": _("{0} days").format(b), "findings": 0, "not_acknowledged": 0, "in_hand": 0, "escalated": 0, "at_risk": 0.0}) for b in BANDS)
		for r in rows:
			d = by[band_of(r.age)]
			d["findings"] += 1
			d["not_acknowledged" if r.status == "Open" else "escalated" if r.status == "Escalated" else "in_hand"] += 1
			d["at_risk"] += flt(r.amount_at_risk)
		data = list(by.values()) if rows else []
		chart = {"data": {"labels": [d["band"] for d in data], "datasets": [{"name": _("Open findings"), "values": [d["findings"] for d in data]}]},
		         "type": "bar"} if data else None
		if data:
			data.append(total_row("band", _("Total"), data, ("findings", "not_acknowledged", "in_hand", "escalated", "at_risk")))
		return {"columns": [col("Raised", "band", width=150), col("Open Findings", "findings", "Int", 140), col("Not Acknowledged", "not_acknowledged", "Int", 165),
		                    col("In Hand", "in_hand", "Int", 100), col("Escalated", "escalated", "Int", 110), col("At Risk", "at_risk", "Currency", 130)],
		        "data": data, "chart": chart,
		        "message": _("Open findings by the days since they were raised. In hand: acknowledged, assigned or being investigated."),
		        "summary": [{"value": len(rows), "label": _("Open findings"), "datatype": "Int", "indicator": "Orange"},
		                    {"value": sum(1 for r in rows if r.status == "Open"), "label": _("Not acknowledged"), "datatype": "Int", "indicator": "Red"},
		                    {"value": sum(1 for r in rows if r.status == "Escalated"), "label": _("Escalated"), "datatype": "Int", "indicator": "Purple"},
		                    {"value": max(cint(r.age) for r in rows), "label": _("Oldest, days"), "datatype": "Int"}] if rows else []}
	if view == "By Month":  # increment 83 (AI-RA-07): the trend, and how many of each month's findings proved right
		if not f.get("from_month"):
			where += " and ifnull(billing_month, date(creation)) >= %(since)s"
			values["since"] = add_months(month_start(nowdate()), -11)
		data = sql(f"""select date_format(ifnull(billing_month, creation), '%%Y-%%m-01') m, count(*) raised, sum(status != 'Closed') open,
		                      sum(status = 'Closed' and result not in ('No issue', 'Other') and ifnull(result, '') != '') confirmed,
		                      sum(status = 'Closed' and result = 'No issue') false_alarm,
		                      sum(case when status != 'Closed' then amount_at_risk else 0 end) at_risk, sum(amount_recovered) recovered
		               from `tabRA Finding` where {where} group by m order by m""", values)
		for d in data:
			for k in ("raised", "open", "confirmed", "false_alarm"):
				d[k] = cint(d[k])
			d["month"] = getdate(d.pop("m")).strftime("%b %Y")
			d["false_alarm_pct"] = pct(d["false_alarm"], d["confirmed"] + d["false_alarm"]) if (d["confirmed"] + d["false_alarm"]) else None
		chart = {"data": {"labels": [d["month"] for d in data],
		                  "datasets": [{"name": _("Raised"), "values": [d["raised"] for d in data]},
		                               {"name": _("Confirmed"), "values": [d["confirmed"] for d in data]},
		                               {"name": _("False alarms"), "values": [d["false_alarm"] for d in data]}]}, "type": "bar"} if data else None
		decided = sum(d["confirmed"] + d["false_alarm"] for d in data)
		return {"columns": [col("Month", "month", width=110), col("Raised", "raised", "Int", 80), col("Open", "open", "Int", 70),
		                    col("Confirmed", "confirmed", "Int", 115), col("False Alarms", "false_alarm", "Int", 130),
		                    col("False Alarms %", "false_alarm_pct", "Percent", 145), col("At Risk (open)", "at_risk", "Currency", 145),
		                    col("Recovered", "recovered", "Currency", 120)],
		        "data": data, "chart": chart,
		        "message": _("Each finding counts in its own month (the month it was raised, for a finding about records). Confirmed: closed with a "
		                     "result other than No issue or Other. False alarms %: of those decided either way. Without a From Month, the last 12 months."),
		        "summary": [{"value": sum(d["raised"] for d in data), "label": _("Raised"), "datatype": "Int"},
		                    {"value": pct(sum(d["false_alarm"] for d in data), decided) if decided else 0, "label": _("False alarms, % of those decided"),
		                     "datatype": "Percent", "indicator": "Orange"},
		                    {"value": sum(flt(d["recovered"]) for d in data), "label": _("Recovered"), "datatype": "Currency", "indicator": "Green"}] if data else []}
	key = "check_type" if view == "By Check" else "ifnull(assigned_to, 'Not assigned')"
	data = sql(f"""select {key} item, count(*) findings, sum(status != 'Closed') open, sum(status = 'Closed') closed,
	                      sum(status = 'Closed' and result = 'No issue') no_issue, sum(case when status != 'Closed' then amount_at_risk else 0 end) at_risk,
	                      sum(amount_recovered) recovered
	               from `tabRA Finding` where {where} group by {key} order by {key}""", values)
	for d in data:
		for k in ("findings", "open", "closed", "no_issue"):
			d[k] = cint(d[k])
		d["hit_rate"] = pct(d["closed"] - d["no_issue"], d["closed"]) if d["closed"] else None
	if data:
		data.append(total_row("item", _("Total"), data, ("findings", "open", "closed", "no_issue", "at_risk", "recovered")))
	summary = [{"value": sum(cint(d["open"]) for d in data[:-1]), "label": _("Open findings"), "datatype": "Int", "indicator": "Orange"},
	           {"value": sum(flt(d["at_risk"]) for d in data[:-1]), "label": _("Revenue at risk (open)"), "datatype": "Currency", "indicator": "Red"},
	           {"value": sum(flt(d["recovered"]) for d in data[:-1]), "label": _("Recovered"), "datatype": "Currency", "indicator": "Green"},
	           {"value": pct(data[-1]["no_issue"], data[-1]["closed"]) if data[-1]["closed"] else 0, "label": _("False alarms, % of closed"),
	            "datatype": "Percent"}] if data else []
	return {"columns": [col("Check" if view == "By Check" else "Officer", "item", width=240), col("Findings", "findings", "Int", 85),
	                    col("Open", "open", "Int", 70), col("Closed", "closed", "Int", 70), col("No Issue", "no_issue", "Int", 80),
	                    col("Confirmed %", "hit_rate", "Percent", 100), col("At Risk (open)", "at_risk", "Currency", 120),
	                    col("Recovered", "recovered", "Currency", 120)], "data": data, "summary": summary}


# ---------------------------------------------------------------- increment 82: how often each check was right (AI spec 9.2, 10.2)
RIGHT_OUTCOMES = ("Confirmed issue", "Data error", "Meter replaced or reset")  # the flag pointed at something real
FALSE_ALARM = "Valid unusual use"


def accuracy(right, false_alarm):
	"""Right as a share of the decided findings that say either way, or None with none."""
	return round(100.0 * right / (right + false_alarm), 1) if (right + false_alarm) else None


def reading_check_accuracy(society, from_month=None, to_month=None) -> list[dict]:
	"""Per kind of reading check: how many readings it sent to review and what the reviewers found. A reading flagged for several
	things counts under each. `flagged_for` keeps the checks after a correction cleared them."""
	from utility_billing.utility_billing import reading_review, readings  # noqa: PLC0415

	cond, values = ["society = %(s)s", "(ifnull(flagged_for, '') != '' or (status in ('Flagged', 'Approved') and ifnull(checks, '') != ''))"], {"s": society}
	if from_month:
		cond.append("billing_month >= %(fm)s")
		values["fm"] = month_start(from_month)
	if to_month:
		cond.append("billing_month <= %(tm)s")
		values["tm"] = month_start(to_month)
	out = OrderedDict()
	for r in sql(f"""select status, review_outcome, ifnull(nullif(flagged_for, ''), checks) flagged from `tabMeter Reading`
	                 where {" and ".join(cond)}""", values):
		for kind in {readings._kind(x) for x in (r.flagged or "").split("\n") if x.strip()}:
			row = out.setdefault(kind, {"source": _("Reading check"), "item": reading_review.short_flag(kind) or kind, "mode": "On", "raised": 0, "waiting": 0,
			                            "right": 0, "false_alarm": 0, "other": 0, "not_recorded": 0, "recovered": None})
			row["raised"] += 1
			if r.status in ("Flagged", "Re-read Requested"):
				row["waiting"] += 1
			elif r.review_outcome in RIGHT_OUTCOMES:
				row["right"] += 1
			elif r.review_outcome == FALSE_ALARM:
				row["false_alarm"] += 1
			elif r.review_outcome:
				row["other"] += 1
			else:
				row["not_recorded"] += 1
	return sorted(out.values(), key=lambda x: (-x["raised"], x["item"]))


@report("check_accuracy", "Check Accuracy", EXEC + ["Recovery Officer"],
        [PERIOD[0], dict(fieldname="from_month", label="From Month", fieldtype="Date"), dict(fieldname="to_month", label="To Month", fieldtype="Date")],
        "How often each check was right: for every revenue assurance check (also those on trial) and every kind of reading check, what it "
        "raised and what the people who looked found. Right % counts only the cases decided either way.", ref_doctype="RA Finding")
def check_accuracy(f):
	s = society_of(f)
	cond, values = ["society = %(s)s"], {"s": s}
	if f.get("from_month"):
		cond.append("(billing_month is null or billing_month >= %(fm)s)")
		values["fm"] = month_start(f.from_month)
	if f.get("to_month"):
		cond.append("(billing_month is null or billing_month <= %(tm)s)")
		values["tm"] = month_start(f.to_month)
	data = sql(f"""select check_type item, ifnull(trial, 0) trial, count(*) raised, sum(status != 'Closed') waiting,
	                      sum(status = 'Closed' and result not in ('No issue', 'Other') and ifnull(result, '') != '') right_n,
	                      sum(status = 'Closed' and result = 'No issue') false_alarm, sum(status = 'Closed' and result = 'Other') other,
	                      sum(amount_recovered) recovered
	               from `tabRA Finding` where {" and ".join(cond)} group by check_type, ifnull(trial, 0) order by check_type, ifnull(trial, 0)""", values)
	for d in data:
		d.update({"source": _("Revenue assurance"), "mode": _("Trial") if cint(d.pop("trial")) else _("On"), "right": cint(d.pop("right_n")),
		          "not_recorded": 0})
		for k in ("raised", "waiting", "false_alarm", "other"):
			d[k] = cint(d[k])
	data += reading_check_accuracy(s, f.get("from_month"), f.get("to_month"))
	for d in data:
		d["right_pct"] = accuracy(d["right"], d["false_alarm"])
	decided = sum(d["right"] + d["false_alarm"] for d in data)
	return {"columns": [col("From", "source", width=140), col("Check", "item", width=260), col("Mode", "mode", width=70),
	                    col("Raised", "raised", "Int", 80), col("Waiting", "waiting", "Int", 80), col("Right", "right", "Int", 70),
	                    col("False Alarm", "false_alarm", "Int", 100), col("Other", "other", "Int", 70),
	                    col("No Outcome Recorded", "not_recorded", "Int", 150), col("Right %", "right_pct", "Percent", 90),
	                    col("Recovered", "recovered", "Currency", 120)],
	        "data": data,
	        "message": _("Right: a finding closed with a result other than No issue, or a reading reviewed as a confirmed issue, a data error or a "
	                     "replaced meter. False alarm: No issue, or valid unusual use. Right % leaves out what is waiting or has no outcome."),
	        "summary": [{"value": sum(d["raised"] for d in data), "label": _("Raised"), "datatype": "Int"},
	                    {"value": sum(d["waiting"] for d in data), "label": _("Waiting"), "datatype": "Int", "indicator": "Orange"},
	                    {"value": accuracy(sum(d["right"] for d in data), sum(d["false_alarm"] for d in data)) if decided else 0,
	                     "label": _("Right % of those decided"), "datatype": "Percent", "indicator": "Green"}] if data else []}


# ---------------------------------------------------------------- increment 22: defective meters (FS-WF-08), former occupants (SC-13)
@report("defective_meters", "Defective Meters", BILLING + ["Recovery Officer"], [PERIOD[0]],
        "Meters marked defective and still installed: since when, months billed on averages against the society's limit, and the meter "
        "change request. Those over the limit are billed fixed charges only until replaced.", ref_doctype="Meter")
def defective_meters(f):
	from utility_billing.utility_billing import defective  # noqa: PLC0415

	data = defective.still_defective(society_of(f))
	over = sum(1 for d in data if d["over_limit"])
	return {"columns": [col("Meter", "meter", "Link", 130, "Meter"), col("Account", "connection", "Link", 110, "Connection"),
	                    col("Defective Since", "defective_since", "Date", 110), col("Days", "days", "Int", 70),
	                    col("Months Averaged", "months_averaged", "Int", 120), col("Limit", "limit", "Int", 70),
	                    col("Over the Limit", "over_limit", "Check", 100), col("Meter Change Request", "request", "Link", 150, "Service Request"),
	                    col("Request Status", "request_status", width=120)],
	        "data": data,
	        "summary": [{"value": len(data), "label": _("Defective meters"), "datatype": "Int", "indicator": "Orange"},
	                    {"value": over, "label": _("Over the averaging limit"), "datatype": "Int", "indicator": "Red"}]}


@report("former_occupant_balances", "Former Occupant Balances", RECOVERY, [PERIOD[0],
        dict(fieldname="status", label="Status", fieldtype="Select", options="\nOpen\nSettled", default="Open")],
        "What outgoing tenants and owners still owe after their final bills, and who answers for it (the former holder, or the owner "
        "when the tenancy made the owner liable).", ref_doctype="Former Occupant Balance")
def former_occupant_balances(f):
	filters = {"society": society_of(f)}
	if f.get("status"):
		filters["status"] = f.status
	data = frappe.get_all("Former Occupant Balance", filters=filters, order_by="change_date desc",
	                      fields=["name", "connection", "consumer", "consumer_name", "liable_consumer", "change_date", "final_bill", "amount",
	                              "surcharge", "paid", "outstanding", "status"])
	for d in data:
		d["liable_name"] = frappe.db.get_value("Consumer", d.liable_consumer, "consumer_name") if d.liable_consumer else None
	if data:
		data.append(total_row("consumer_name", _("Total"), data, ("amount", "surcharge", "paid", "outstanding")))
	return {"columns": [col("Balance", "name", "Link", 100, "Former Occupant Balance"), col("Account", "connection", "Link", 110, "Connection"),
	                    col("Former Holder", "consumer_name", width=160), col("Who Pays", "liable_name", width=160), col("Left On", "change_date", "Date", 100),
	                    col("Final Bill", "final_bill", "Link", 140, "Utility Bill"), col("Owed at the Change", "amount", "Currency", 130),
	                    col("Surcharge", "surcharge", "Currency", 100), col("Paid", "paid", "Currency", 100),
	                    col("Outstanding", "outstanding", "Currency", 110), col("Status", "status", width=90)],
	        "data": data}


# ---------------------------------------------------------------- meter store (gap 13, increment 23)
@report("meter_stock", "Meter Stock", BILLING, [PERIOD[0], dict(fieldname="utility", label="Utility", fieldtype="Link", options="Utility Type")],
        "Meters on hand by utility and type: in the store, issued to installers, installed, defective, removed and scrapped.", ref_doctype="Meter")
def meter_stock(f):
	statuses = ("In Store", "Issued", "Installed", "Defective", "Removed", "Scrapped")
	cond = " and utility = %(u)s" if f.get("utility") else ""
	rows = sql(f"""select utility, ifnull(meter_type, '') meter_type, status, count(*) n from `tabMeter` where society = %(s)s {cond}
	               group by utility, meter_type, status""", {"s": society_of(f), "u": f.get("utility")})
	table = OrderedDict()
	for r in sorted(rows, key=lambda r: (r.utility, r.meter_type)):
		row = table.setdefault((r.utility, r.meter_type), {"utility": r.utility, "meter_type": r.meter_type or _("Not set"), **{s: 0 for s in statuses}})
		row[r.status] = row.get(r.status, 0) + cint(r.n)
	data = list(table.values())
	for row in data:
		row["on_hand"] = row["In Store"] + row["Issued"]
		row["total"] = sum(row[s] for s in statuses)
	totals = {s: sum(r[s] for r in data) for s in statuses}
	return {"columns": [col("Utility", "utility", width=110), col("Type", "meter_type", width=140)]
	                   + [col(s, s, "Int", 95) for s in statuses] + [col("On Hand", "on_hand", "Int", 90), col("Total", "total", "Int", 80)],
	        "data": data,
	        "summary": [{"value": totals["In Store"], "label": _("In the store"), "datatype": "Int", "indicator": "Blue"},
	                    {"value": totals["Issued"], "label": _("With installers"), "datatype": "Int", "indicator": "Orange"},
	                    {"value": totals["Defective"], "label": _("Defective"), "datatype": "Int", "indicator": "Red"},
	                    {"value": totals["Scrapped"], "label": _("Scrapped"), "datatype": "Int", "indicator": "Grey"}]}


@report("meter_movements", "Meter Store Movements", BILLING, PERIOD,
        "Meters received, issued to installers, returned and scrapped in the period, meter by meter.", ref_doctype="Meter Store Movement")
def meter_movements(f):
	from_date, to_date = _period(f)
	data = sql("""select m.name movement, m.posting_date, m.movement_type, m.issued_to, m.reference, i.meter, i.serial_no, i.meter_type,
	              i.status_before, i.status_after
	              from `tabMeter Store Movement` m join `tabMeter Store Item` i on i.parent = m.name
	              where m.society = %(s)s and m.docstatus = 1 and m.posting_date between %(f)s and %(t)s
	              order by m.posting_date, m.name, i.idx""", {"s": society_of(f), "f": from_date, "t": to_date})
	by = defaultdict(int)
	for r in data:
		by[r.movement_type] += 1
	return {"columns": [col("Movement", "movement", "Link", 140, "Meter Store Movement"), col("Date", "posting_date", "Date", 100),
	                    col("Type", "movement_type", width=90), col("Meter", "meter", "Link", 130, "Meter"), col("Serial No", "serial_no", width=120),
	                    col("Meter Type", "meter_type", width=110), col("From", "status_before", width=90), col("To", "status_after", width=90),
	                    col("Issued To", "issued_to", width=140), col("Reference", "reference", width=130)],
	        "data": data,
	        "summary": [{"value": by[k], "label": _(k), "datatype": "Int", "indicator": "Blue"} for k in ("Received", "Issued", "Returned", "Scrapped")]}


# ---------------------------------------------------------------- SoftVerx licence billing, on the control site (increment 24)
@report("licence_receivables", "Licence Receivables", ["Licence Manager"],
        [dict(fieldname="as_of", label="As Of", fieldtype="Date", default="@today")],
        "What each client has been invoiced, has paid and still owes, by how long past the due date.", ref_doctype="Licence Invoice")
def licence_receivables(f):
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	data = licensing.receivables(f.get("as_of"))
	# amounts in each client's own currency (v1.4.1: the control site has no default currency, so they showed in dollars); one pair
	# of cards per currency, named by it only when there is more than one
	currencies = sorted({r["currency"] for r in data}) or [licensing.default_currency()]
	summary = []
	for cur in currencies:
		mine = [r for r in data if r["currency"] == cur]
		suffix = f" ({cur})" if len(currencies) > 1 else ""
		summary += [{"value": round(sum(r["outstanding"] for r in mine), 2), "label": _("Outstanding") + suffix, "datatype": "Currency",
		             "currency": cur, "indicator": "Blue"},
		            {"value": round(sum(r["d30"] + r["d60"] + r["d90"] for r in mine), 2), "label": _("Past due") + suffix,
		             "datatype": "Currency", "currency": cur, "indicator": "Red"}]

	def money(label, field, width):
		return col(label, field, "Currency", width, "currency")

	return {"columns": [col("Client", "client", "Link", 180, "Licence Client"), money("Invoiced", "invoiced", 120),
	                    money("Paid", "paid", 120), money("Outstanding", "outstanding", 120),
	                    money("Not Yet Due", "current", 110), money("1-30 Days Late", "d30", 120),
	                    money("31-60 Days Late", "d60", 120), money("Over 60 Days Late", "d90", 130),
	                    col("Currency", "currency", "Link", 80, "Currency")],
	        "data": data,
	        "summary": summary}


@report("licence_revenue", "Licence Revenue", ["Licence Manager"],
        [dict(fieldname="from_date", label="From Month", fieldtype="Date", default="@month_start"),
         dict(fieldname="to_date", label="To Month", fieldtype="Date", default="@today")],
        "Active accounts, invoiced and collected per month, with the clients whose usage report hasn't arrived.", ref_doctype="Licence Invoice")
def licence_revenue(f):
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	start = month_start(f.get("from_date") or add_months(month_start(nowdate()), -11))
	end = month_start(f.get("to_date") or nowdate())
	# one row per month and invoice currency (v1.4.1): amounts in different currencies are never added together
	by_month = {}
	for r in sql("""select month, currency, count(*) clients, sum(accounts) accounts, sum(total) invoiced, sum(paid_amount) paid
	                from `tabLicence Invoice` where docstatus = 1 and month between %(a)s and %(b)s group by month, currency order by currency""",
	             {"a": start, "b": end}):
		by_month.setdefault(r.month, []).append(r)
	data, m = [], start
	while m <= end:
		missing = licensing.missing_usage(m) if m < month_start(nowdate()) else []
		rows = by_month.get(m) or ([{}] if missing else [])  # a month with nothing invoiced and nobody missing isn't listed
		for i, r in enumerate(rows):
			data.append({"month": m.strftime("%B %Y"), "clients": cint(r.get("clients")), "accounts": cint(r.get("accounts")),
			             "invoiced": flt(r.get("invoiced")), "paid": flt(r.get("paid")),
			             "currency": r.get("currency") or licensing.default_currency(), "missing": ", ".join(missing) if i == 0 else ""})
		m = add_months(m, 1)
	return {"columns": [col("Month", "month", width=120), col("Clients Invoiced", "clients", "Int", 120), col("Active Accounts", "accounts", "Int", 120),
	                    col("Invoiced", "invoiced", "Currency", 130, "currency"), col("Collected", "paid", "Currency", 130, "currency"),
	                    col("Currency", "currency", "Link", 80, "Currency"), col("Usage Not Received From", "missing", width=260)],
	        "data": data,
	        "chart": {"data": {"labels": [d["month"] for d in data], "datasets": [{"name": _("Invoiced"), "values": [d["invoiced"] for d in data]},
	                                                                         {"name": _("Collected"), "values": [d["paid"] for d in data]}]},
	                  "type": "bar"}}


# ---------------------------------------------------------------- unusual consumption scores (AI analytics 3, increment 24; named so since 83)
@report("unusual_consumption_scores", "Unusual Consumption Scores", sorted(set(RECOVERY + ["Billing Officer", "Billing Manager"])),
        [PERIOD[0], dict(fieldname="month", label="Month", fieldtype="Date", default="@month_start"),
         dict(fieldname="min_score", label="Lowest Score", fieldtype="Int", default="30")],
        "Accounts whose readings stand out (a fall, stuck or flat units, far below similar properties, repeated estimates, a fall after "
        "a meter change), scored by rules. A reason to inspect, not proof.", ref_doctype="Connection")
def unusual_consumption_scores(f):
	from utility_billing.utility_billing import anomaly  # noqa: PLC0415

	month = month_start(f.get("month") or add_months(month_start(nowdate()), -1))
	data = anomaly.scores(society_of(f), month, min_score=cint(f.get("min_score") or 30))
	for r in data:
		r["reasons"] = "; ".join(r["reasons"])
	return {"columns": [col("Account", "connection", "Link", 120, "Connection"), col("Consumer", "consumer_name", width=160),
	                    col("Category", "category", "Link", 140, "Consumer Category"), col("Score", "score", "Int", 70),
	                    col("Why", "reasons", width=420), col("Units, Last 12 Months", "history", width=220)],
	        "data": data,
	        "summary": [{"value": len(data), "label": _("Accounts to look at"), "datatype": "Int", "indicator": "Orange"},
	                    {"value": sum(1 for r in data if r["score"] >= 60), "label": _("Scored 60 or more"), "datatype": "Int", "indicator": "Red"}]}


# ---------------------------------------------------------------- net metering register (increment 28; FS-BIL-13)
@report("net_metering_register", "Net Metering Register", BILLING + ["Accounts Officer"],
        [PERIOD[0], dict(fieldname="month", label="Billing Month", fieldtype="Date", default="@month_start")],
        "Solar (net-metering) accounts of a month: imported, exported and credited units, units brought and carried forward, the units billed "
        "and any buyback credit.")
def net_metering_register(f):
	s = society_of(f)
	month = month_start(f.get("month") or nowdate())
	data = sql("""select b.connection, b.consumer_name, b.name bill, b.nm_method method, b.import_units, b.export_units, b.credited_units,
	                     b.nm_credit_factor credit_factor, b.units_carried_in, b.units_set_off, b.units_carried_out, b.units units_billed,
	                     b.buyback_credit, b.docstatus
	              from `tabUtility Bill` b where b.society = %(s)s and b.billing_month = %(m)s and b.docstatus < 2
	              and ifnull(b.nm_method, '') != '' and ifnull(b.superseded_by, '') = '' order by b.connection""", {"s": s, "m": month})
	for d in data:
		d["state"] = _("Posted") if d.pop("docstatus") == 1 else _("Draft")
	tot = lambda k: round(sum(flt(d[k]) for d in data), 2)  # noqa: E731
	summary = [{"value": len(data), "label": _("Solar accounts"), "datatype": "Int", "indicator": "Blue"},
	           {"value": tot("export_units"), "label": _("Units exported"), "datatype": "Float", "indicator": "Green"},
	           {"value": tot("credited_units"), "label": _("Units credited"), "datatype": "Float", "indicator": "Green"},
	           {"value": tot("units_carried_out"), "label": _("Units carried forward"), "datatype": "Float", "indicator": "Orange"},
	           {"value": tot("buyback_credit"), "label": _("Buyback credit"), "datatype": "Currency", "indicator": "Blue"}]
	return {"columns": [col("Account", "connection", "Link", 110, "Connection"), col("Consumer", "consumer_name", width=150),
	                    col("Bill", "bill", "Link", 140, "Utility Bill"), col("State", "state", width=70), col("Method", "method", width=140),
	                    col("Imported", "import_units", "Float", 90), col("Exported", "export_units", "Float", 90), col("Credited", "credited_units", "Float", 90),
	                    col("Factor", "credit_factor", "Float", 80), col("Brought Forward", "units_carried_in", "Float", 110),
	                    col("Set Off", "units_set_off", "Float", 80), col("Carried Forward", "units_carried_out", "Float", 110),
	                    col("Units Billed", "units_billed", "Float", 90), col("Buyback Credit", "buyback_credit", "Currency", 110)],
	        "data": data, "summary": summary}


# ---------------------------------------------------------------- the gate log and facility bookings (v1.6; GATE-06, FAC-06)
COMMUNITY = EXEC + ["Society Admin"]


@report("gate_log", "Gate Log", COMMUNITY,
        [*PERIOD, dict(fieldname="property", label="House", fieldtype="Link", options="Property"),
         dict(fieldname="guard", label="Guard's Name", fieldtype="Data")],
        "Who came in and went out at the gate, by day, house and guard, with any warning the guard saw.", ref_doctype="Gate Entry")
def gate_log(f):
	s, (a, b) = society_of(f), _period(f)
	cond, values = ["society = %(s)s", "date(time_in) between %(a)s and %(b)s"], {"s": s, "a": a, "b": b}
	if f.get("property"):
		cond.append("property = %(property)s")
		values["property"] = f.get("property")
	if (f.get("guard") or "").strip():
		cond.append("guard_name like %(guard)s")
		values["guard"] = f"%{f.get('guard').strip()}%"
	data = sql(f"""select name, date(time_in) day, time(time_in) time_in, time(time_out) time_out, house_no, kind, visitor_name, visitor_phone, vehicle_no,
	                      entry_type, guard_name, warning from `tabGate Entry` where {' and '.join(cond)} order by time_in desc""", values)
	inside = sum(1 for d in data if not d.time_out)
	summary = [{"value": len(data), "label": _("Entries"), "datatype": "Int", "indicator": "Blue"},
	           {"value": inside, "label": _("No exit recorded"), "datatype": "Int", "indicator": "Orange"},
	           {"value": sum(1 for d in data if d.warning), "label": _("With a warning"), "datatype": "Int", "indicator": "Red"}]
	return {"columns": [col("Entry", "name", "Link", 130, "Gate Entry"), col("Day", "day", "Date", 100), col("In", "time_in", "Time", 80),
	                    col("Out", "time_out", "Time", 80), col("House", "house_no", width=90), col("Who", "kind", width=110),
	                    col("Name", "visitor_name", width=150), col("Phone", "visitor_phone", width=110), col("Vehicle", "vehicle_no", width=100),
	                    col("Let In By", "entry_type", width=130), col("Guard", "guard_name", width=130), col("Warning", "warning", width=220)],
	        "data": data, "summary": summary}


@report("facility_bookings", "Facility Bookings", COMMUNITY,
        [*PERIOD, dict(fieldname="facility", label="Facility", fieldtype="Link", options="Facility"),
         dict(fieldname="status", label="Status", fieldtype="Select", options="\nRequested\nApproved\nRefused\nCancelled\nDone")],
        "Bookings of the society's facilities in a period, with the fee and deposit charged and what was kept.", ref_doctype="Facility Booking")
def facility_bookings(f):
	s, (a, b) = society_of(f), _period(f)
	cond, values = ["k.society = %(s)s", "k.booking_date between %(a)s and %(b)s"], {"s": s, "a": a, "b": b}
	for key in ("facility", "status"):
		if f.get(key):
			cond.append(f"k.{key} = %({key})s")
			values[key] = f.get(key)
	data = sql(f"""select k.name, k.booking_date, k.from_time, k.to_time, fa.facility_name, k.house_no, k.consumer_name, k.status, k.source,
	                      if(k.fee_charge is null, 0, k.fee) fee, if(k.deposit_charge is null, 0, k.deposit) deposit, k.fee_kept, k.deposit_kept
	               from `tabFacility Booking` k join `tabFacility` fa on fa.name = k.facility where {' and '.join(cond)}
	               order by k.booking_date, k.from_time""", values)
	if data:
		data.append(total_row("name", _("Total"), data, ("fee", "deposit")))
	return {"columns": [col("Booking", "name", "Link", 120, "Facility Booking"), col("Date", "booking_date", "Date", 100), col("From", "from_time", "Time", 80),
	                    col("To", "to_time", "Time", 80), col("Facility", "facility_name", width=160), col("House", "house_no", width=90),
	                    col("Account Holder", "consumer_name", width=150), col("Status", "status", width=100), col("Booked From", "source", width=100),
	                    col("Fee Charged", "fee", "Currency", 110), col("Deposit Charged", "deposit", "Currency", 120),
	                    col("Fee Kept", "fee_kept", "Check", 80), col("Deposit Kept", "deposit_kept", "Check", 100)], "data": data}
