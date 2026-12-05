# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""SoftVerx's own billing of the societies that use the software (gap 14, FS-SAS-02, 03; increment 24).

User decisions 2026-11-16: SoftVerx charges **per active account per month** (with a monthly minimum), and invoices from **one control
site**. The same app runs on both kinds of site; Licence Settings says which this one is.

- A society's site counts, for each month, the accounts active on any day of it (per society and utility), keeps that as a Licence
  Usage and sends it to the control site with the site's licence key. It tries again every day until the control site accepts it.
- The control site finds the client by the key (only its hash is stored), keeps the usage, raises the month's invoice from the
  client's invoice day (accounts × rate, the monthly minimum, tax), takes payments against the oldest invoices first and marks
  invoices overdue. Usage that hasn't arrived is listed, so nobody is forgotten."""

import hashlib
import secrets
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, get_last_day, getdate, now_datetime, nowdate
from utility_billing.utility_billing import rights

SITE, CONTROL = "A society's site", "The SoftVerx control site"
KEY_HEADER = "X-UMS-Licence-Key"
COUNTED_STATUSES = ("Active", "Disconnected", "Closed")


def settings():
	# A test writes the licence's rows without committing them, and the shared cache isn't rolled back: another process on the same
	# site (a background job queued by migrate, rendering the site's pages) can fill it with the saved rows meanwhile, and the test
	# then reads a licence without its modules. So a test reads the document in its own transaction (v1.4.7 regression, 2026-12-05).
	if frappe.flags.in_test:
		return frappe.get_doc("Licence Settings")
	return frappe.get_cached_doc("Licence Settings")


def is_control() -> bool:
	return settings().mode == CONTROL


def month_start(d):
	return getdate(d).replace(day=1)


def key_hash(key: str) -> str:
	return hashlib.sha256((key or "").strip().encode()).hexdigest()


def require_manager():
	if not rights.can("licence.manage"):
		raise frappe.PermissionError(_("Only a Licence Manager does this."))


# ---------------------------------------------------------------- a society's site: counting and sending
def count_usage(month) -> list[dict]:
	"""[{society, utility, accounts}]: accounts active on any day of the month (connected by its end, not disconnected before its start)."""
	start, end = month_start(month), get_last_day(month)
	rows = frappe.db.sql(
		"""select society, utility, count(*) n from `tabConnection`
		where status in %(st)s and (connection_date is null or connection_date <= %(end)s)
		and (disconnected_on is null or disconnected_on >= %(start)s)
		group by society, utility order by society, utility""", {"st": COUNTED_STATUSES, "start": start, "end": end}, as_dict=True)
	return [{"society": r.society, "utility": r.utility, "accounts": cint(r.n)} for r in rows if cint(r.n)]


def record_usage(month):
	"""This site's Licence Usage for the month, counted again unless the control site has already accepted it."""
	month = month_start(month)
	name = frappe.db.get_value("Licence Usage", {"month": month, "client": ["is", "not set"]})
	doc = frappe.get_doc("Licence Usage", name) if name else frappe.new_doc("Licence Usage")
	if doc.status == "Accepted":
		return doc
	lines = count_usage(month)
	ai_calls, ai_cost = ai_usage(month)
	doc.update({"month": month, "status": doc.status or "Counted", "accounts": sum(x["accounts"] for x in lines),
	            "ai_calls": ai_calls, "ai_cost_usd": ai_cost})
	doc.set("lines", lines)
	doc.flags.ignore_permissions = True
	doc.save()
	return doc


def send_usage(usage):
	"""Send a Licence Usage to the control site. Returns True when it was accepted."""
	import requests  # noqa: PLC0415

	s = settings()
	key = s.get_password("licence_key", raise_exception=False) if s.licence_key else None
	if not (s.control_url and key):
		return False
	payload = {"month": str(usage.month), "site": frappe.local.site,
	           "lines": [{"society": x.society, "utility": x.utility, "accounts": cint(x.accounts)} for x in usage.lines],
	           "ai_calls": cint(usage.ai_calls), "ai_cost_usd": flt(usage.ai_cost_usd)}
	url = s.control_url.rstrip("/") + "/api/method/utility_billing.utility_billing.licensing.receive_usage"
	try:
		r = requests.post(url, json=payload, headers={KEY_HEADER: key}, timeout=30)
		reply = (r.json() or {}).get("message") or {} if r.headers.get("content-type", "").startswith("application/json") else {}
	except Exception as e:  # noqa: BLE001
		r, reply = None, {"error": str(e)[:300]}
	accepted = bool(r is not None and r.status_code == 200 and reply.get("accepted"))
	usage.db_set({"status": "Accepted" if accepted else "Sent", "sent_on": now_datetime(),
	              "response": frappe.as_json(reply)[:1000] if reply else (r.text[:500] if r is not None else "")})
	frappe.db.set_single_value("Licence Settings", {"last_error": None if accepted else (reply.get("error") or f"HTTP {getattr(r, 'status_code', '-')}"),
	                                                 **({"last_sent_month": usage.month} if accepted else {})})
	frappe.clear_document_cache("Licence Settings", "Licence Settings")
	if accepted and "ai_modules" in reply:
		store_ai_modules(reply["ai_modules"], key=reply.get("ai_key"))
	return accepted


@frappe.whitelist(methods=["POST"])
def send_now(month: str | None = None):
	"""The Send Usage Now button: last month (or the given one) counted and sent."""
	if is_control():
		frappe.throw(_("The control site receives usage; it doesn't send any."))
	if not rights.can("licence.settings"):
		raise frappe.PermissionError(_("Only a Society Admin sends the licence usage."))
	usage = record_usage(month or add_months(month_start(nowdate()), -1))
	return {"usage": usage.name, "accepted": send_usage(usage)}


# ---------------------------------------------------------------- the control site: receiving
@frappe.whitelist(allow_guest=True, methods=["POST"])
def _calling_client():
	"""The Licence Client whose key the calling site sent, or an error."""
	if not is_control():
		frappe.throw(_("This isn't the SoftVerx control site."), frappe.PermissionError)
	key = frappe.get_request_header(KEY_HEADER) if frappe.request else frappe.flags.licence_key  # (tests pass the key in a flag)
	client = frappe.db.get_value("Licence Client", {"key_hash": key_hash(key)}, ["name", "status"], as_dict=True) if (key or "").strip() else None
	if not client:
		frappe.throw(_("Unknown licence key."), frappe.AuthenticationError)
	return client


@frappe.whitelist(allow_guest=True, methods=["POST"])
def licence_status(directory=None):
	"""Called every day by a society's site with its licence key: the client's status and the AI modules it may use. The site also
	sends its societies that offer the resident app, for the app's society directory (increment 91)."""
	client = _calling_client()
	if directory is not None:
		keep_directory(client.name, directory)
	return {"status": client.status, **licence_reply(client.name)}


def directory_entries() -> list[dict]:
	"""A society's site: its societies that offer the resident app, as the app's directory shows them (APP-01)."""
	site = frappe.utils.get_url()
	return [{"society": s.name, "society_name": s.society_name, "address": s.address, "site_url": site}
	        for s in frappe.get_all("Society", fields=["name", "society_name", "address"]) if module_on(RESIDENT_APP, s.name)]


def keep_directory(client, entries):
	"""The control site keeps what a client's site sent, in place of what it sent before."""
	rows = frappe.parse_json(entries) if isinstance(entries, str) else (entries or [])
	# an address the SoftVerx admin set on the control site stays (v1.4.1)
	kept = {r.society: r.site_url for r in frappe.get_all("Society Directory Entry", filters={"client": client, "address_set_here": 1},
	                                                      fields=["society", "site_url"])}
	frappe.db.delete("Society Directory Entry", {"client": client})
	for x in rows[:200]:
		if not isinstance(x, dict) or not x.get("society"):
			continue
		society = str(x["society"])[:140]
		frappe.get_doc({"doctype": "Society Directory Entry", "client": client, "society": society,
		                "society_name": str(x.get("society_name") or x["society"])[:140], "address": str(x.get("address") or "")[:500] or None,
		                "site_url": kept.get(society) or str(x.get("site_url") or frappe.db.get_value("Licence Client", client, "site_url") or "")[:200],
		                "address_set_here": 1 if kept.get(society) else 0, "updated_on": now_datetime()}).insert(ignore_permissions=True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def directory(q=None):
	"""The resident app's society search (APP-01), on the control site: societies of active clients matching the words, with the
	address of their site. Only names, addresses and site addresses are public."""
	if not is_control():
		frappe.throw(_("The society directory is on the SoftVerx control site."))
	active = frappe.get_all("Licence Client", filters={"status": "Active"}, pluck="name")
	filters = {"client": ["in", active or ["-"]]}
	words = (q or "").strip()
	or_filters = {"society_name": ["like", f"%{words}%"], "society": ["like", f"%{words}%"]} if words else None
	rows = frappe.get_all("Society Directory Entry", filters=filters, or_filters=or_filters, fields=["society", "society_name", "address", "site_url"],
	                      order_by="society_name", limit=30)
	return {"societies": rows}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def receive_usage(month=None, site=None, lines=None, ai_calls=0, ai_cost_usd=0):
	"""Called by a society's site with its licence key in the X-UMS-Licence-Key header."""
	client = _calling_client()
	lines = frappe.parse_json(lines) if isinstance(lines, str) else (lines or [])
	month = month_start(month)
	if month >= month_start(nowdate()):
		frappe.throw(_("Usage is reported for a finished month."))
	clean = [{"society": str(x.get("society") or "")[:140], "utility": str(x.get("utility") or "")[:140], "accounts": max(cint(x.get("accounts")), 0)}
	         for x in lines]
	frappe.set_user("Administrator")  # the key is the caller's identity; nothing else is reachable from here
	name = frappe.db.get_value("Licence Usage", {"client": client.name, "month": month})
	doc = frappe.get_doc("Licence Usage", name) if name else frappe.new_doc("Licence Usage")
	reply = licence_reply(client.name)
	if doc.status == "Invoiced":
		return {"accepted": True, "usage": doc.name, "note": "already invoiced", **reply}
	doc.update({"client": client.name, "month": month, "status": "Received", "sent_on": now_datetime(),
	            "accounts": sum(x["accounts"] for x in clean), "response": f"from {site or '-'}",
	            "ai_calls": max(cint(ai_calls), 0), "ai_cost_usd": max(flt(ai_cost_usd), 0)})
	doc.set("lines", clean)
	doc.flags.ignore_permissions = True
	doc.save()
	return {"accepted": True, "usage": doc.name, "accounts": doc.accounts, **reply}


@frappe.whitelist(methods=["POST"])
def new_key(client: str):
	"""A new licence key for a client, shown once; only its hash is kept. The site's old key stops working."""
	require_manager()
	key = "ums_" + secrets.token_urlsafe(32)
	frappe.db.set_value("Licence Client", client, {"key_hash": key_hash(key), "key_hint": key[-4:], "key_made_on": now_datetime()})
	return {"key": key}


# ---------------------------------------------------------------- the control site: invoices and payments
def raise_invoices(as_of=None) -> list[str]:
	"""From the invoice day on, an invoice for every active client whose usage for last month has arrived and isn't invoiced."""
	as_of = getdate(as_of or nowdate())
	if as_of.day < (cint(settings().invoice_day) or 1):
		return []
	month = add_months(month_start(as_of), -1)
	made = []
	for u in frappe.get_all("Licence Usage", filters={"month": month, "status": "Received", "client": ["is", "set"]}, fields=["name", "client", "accounts"]):
		if frappe.db.get_value("Licence Client", u.client, "status") != "Active":
			continue
		if frappe.db.exists("Licence Invoice", {"client": u.client, "month": month, "docstatus": ["<", 2]}):
			continue
		inv = frappe.get_doc({"doctype": "Licence Invoice", "client": u.client, "month": month, "usage": u.name, "accounts": u.accounts,
		                      "invoice_date": as_of})
		inv.flags.ignore_permissions = True
		inv.insert()
		inv.submit()
		made.append(inv.name)
	return made


@frappe.whitelist()
def usage_for(client=None, month=None) -> dict:
	"""The active accounts a client's site reported for a month, not yet invoiced: what a new invoice starts from (v1.4.1)."""
	require_manager()
	if not client or not month:
		return {}
	month = month_start(month)
	u = frappe.db.get_value("Licence Usage", {"client": client, "month": month, "status": "Received"}, ["name", "accounts"], as_dict=True)
	if u:
		return {"usage": u.name, "accounts": cint(u.accounts)}
	# v1.4.3 (user: "active accounts should be auto populated"; then "1, 2 now"): when there is nothing to take, say why
	label = month.strftime("%B %Y")
	if month >= month_start(nowdate()):
		return {"note": _("{0} isn't over yet: a client's site reports a month after it ends.").format(label)}
	invoiced = frappe.db.get_value("Licence Invoice", {"client": client, "month": month, "docstatus": 1}, "name")
	if invoiced:
		return {"note": _("{0} is already invoiced: {1}.").format(label, invoiced)}
	return {"note": _("No usage report from this client for {0} yet; enter the active accounts.").format(label)}


def missing_usage(month) -> list[str]:
	"""Active clients whose usage for the month hasn't arrived."""
	month = month_start(month)
	have = set(frappe.get_all("Licence Usage", filters={"month": month, "client": ["is", "set"]}, pluck="client"))
	return [c for c in frappe.get_all("Licence Client", filters={"status": "Active", "start_date": ["<=", get_last_day(month)]}, pluck="name")
	        if c not in have]


def invoice_status(outstanding, total, due_date, as_of=None) -> str:
	if flt(outstanding) <= 0.005:
		return "Paid"
	if getdate(due_date) < getdate(as_of or nowdate()):
		return "Overdue"
	return "Part Paid" if flt(outstanding) < flt(total) - 0.005 else "Unpaid"


def mark_overdue(as_of=None):
	for inv in frappe.get_all("Licence Invoice", filters={"docstatus": 1, "status": ["in", ["Unpaid", "Part Paid"]], "due_date": ["<", getdate(as_of or nowdate())]},
	                          pluck="name"):
		frappe.db.set_value("Licence Invoice", inv, "status", "Overdue", update_modified=False)


def outstanding_invoices(client):
	return frappe.get_all("Licence Invoice", filters={"client": client, "docstatus": 1, "outstanding": [">", 0.005]},
	                      fields=["name", "outstanding"], order_by="invoice_date, name")


def apply_to_invoice(invoice, amount):
	"""Add (or, negative, take back) a payment on an invoice."""
	inv = frappe.db.get_value("Licence Invoice", invoice, ["total", "paid_amount", "due_date"], as_dict=True)
	paid = round(flt(inv.paid_amount) + flt(amount), 2)
	out = round(flt(inv.total) - paid, 2)
	frappe.db.set_value("Licence Invoice", invoice, {"paid_amount": paid, "outstanding": out,
	                                                 "status": invoice_status(out, inv.total, inv.due_date)}, update_modified=False)


def daily(as_of=None):
	"""Scheduler: a society's site reports last month; the control site invoices and marks overdue invoices."""
	if not frappe.db.exists("DocType", "Licence Settings"):  # (a single DocType has no table of its own)
		return
	if is_control():
		raise_invoices(as_of)
		mark_overdue(as_of)
		return
	s = settings()
	fetch_ai_modules()  # every day, so a trial that was extended or a module that was suspended takes effect within a day
	last = add_months(month_start(as_of or nowdate()), -1)
	if not s.control_url or (s.last_sent_month and getdate(s.last_sent_month) >= last):
		return
	send_usage(record_usage(last))


# ---------------------------------------------------------------- the AI add-on (increment 78)
# The AI features are sold apart from the product (user, 2026-12-02: the rule-based checks stay in the core; "keep AI paid"). They are
# one bundle, the AI Add-on (Insights, Ask Your Data, the written explanations), at a flat fee per society, billed monthly or annually
# with a discount, at the society's choice. SoftVerx lists a client's add-on rows (one per society, or one for every society on the
# site) on its Licence Client; the client's site reads them every day and keeps them in its Licence Settings, which only a System
# Manager or Licence Manager can change. A society without a usable row has no AI; one with it switches each feature on or off in its
# AI Settings.
ADD_ON = "AI Add-on"
OLD_MODULES = ("Insights", "Ask", "Explanations")  # the first version listed the features apart; read as the bundle
# The product is one package whose parts SoftVerx switches on per society, on the same rows as the AI Add-on (user, 2026-12-02:
# "Softverx admin may have the options to set-up modules for a society just like the option of AI modules"; increment 87). Billing
# is the product itself and is always on. A module without a usable row is off: its menu entries go, and its screens and services
# refuse; its records stay and are there again when it comes back.
METER_APP, COMPLAINTS, RESIDENT_APP = "Meter Reading App", "Complaints and Field Jobs", "Resident App"
MODULES = (ADD_ON, METER_APP, COMPLAINTS, RESIDENT_APP)
TRIAL, SUBSCRIBED, SUSPENDED = "Trial", "Subscribed", "Suspended"
MONTHLY, ANNUAL = "Monthly", "Annual"
NOT_SUBSCRIBED, NOT_STARTED, EXPIRED, ACTIVE = "Not subscribed", "Not started", "Expired", "Active"
AI_FIELDS = ("module", "society", "plan", "billing", "from_date", "to_date", "pricing", "rate_per_account", "fee", "key_source", "cost_cap_usd", "note")
FLAT_FEE, PER_ACCOUNT = "Flat fee", "Per account"  # v1.4.7 (user: "flat and per consumer both options should be available")
OWN_KEY, SOFTVERX_KEY = "Society's own key", "SoftVerx key"  # (user, 2026-12-02: "offer both ... for clients ease"; increment 79)
RANK = {ACTIVE: 5, TRIAL: 4, SUSPENDED: 3, NOT_STARTED: 2, EXPIRED: 1, NOT_SUBSCRIBED: 0}


def ai_state(plan, from_date, to_date, on=None) -> str:
	"""Trial, Active, Suspended, Not started or Expired for one add-on row on a day."""
	on = getdate(on or nowdate())
	if plan == SUSPENDED:
		return SUSPENDED
	if from_date and getdate(from_date) > on:
		return NOT_STARTED
	if to_date and getdate(to_date) < on:
		return EXPIRED
	return TRIAL if plan == TRIAL else ACTIVE


def ai_entitlement(society=None, on=None) -> dict:
	"""{"state", "to_date", "billing", "key_source", "cost_cap_usd"} of the AI Add-on for a society: the best of its own rows and the
	site's rows for every society (a row usable now wins over one that ended)."""
	best = {"state": NOT_SUBSCRIBED, "to_date": None, "billing": None, "key_source": OWN_KEY, "cost_cap_usd": 0}
	for r in settings().get("ai_modules") or []:
		if (r.module or ADD_ON) != ADD_ON or (r.society and r.society != society):
			continue
		state = ai_state(r.plan, r.from_date, r.to_date, on)
		if RANK[state] > RANK[best["state"]]:
			best = {"state": state, "to_date": r.to_date, "billing": r.billing, "key_source": r.key_source or OWN_KEY,
			        "cost_cap_usd": flt(r.cost_cap_usd)}
	return best


def ai_refusal(society=None, on=None) -> str | None:
	"""Why a society can't use the AI Add-on today, or None when it can."""
	if cint(frappe.conf.get("ub_ai_off")):
		return _("AI is switched off on this site.")
	e = ai_entitlement(society, on)
	if e["state"] in (ACTIVE, TRIAL):
		return None
	if e["state"] == EXPIRED:
		return _("The AI Add-on ended on {0}.").format(frappe.utils.formatdate(e["to_date"]))
	if e["state"] == SUSPENDED:
		return _("The AI Add-on is suspended.")
	if e["state"] == NOT_STARTED:
		return _("The AI Add-on hasn't started yet.")
	return _("The AI Add-on isn't part of this society's licence.")


# ---- the other modules (increment 87)
def module_entitlement(module, society=None, on=None) -> dict:
	"""{"state", "to_date"} of a module for a society: the best of its own rows and the site's rows for every society. With no society
	named (the menu, a phone signing in), the best of any row of the module on the site."""
	best = {"state": NOT_SUBSCRIBED, "to_date": None}
	for r in settings().get("ai_modules") or []:
		if (r.module or ADD_ON) != module or (society and r.society and r.society != society):
			continue
		state = ai_state(r.plan, r.from_date, r.to_date, on)
		if RANK[state] > RANK[best["state"]]:
			best = {"state": state, "to_date": r.to_date}
	return best


def module_refusal(module, society=None, on=None) -> str | None:
	"""Why a module can't be used today (for a society, or anywhere on the site), or None when it can."""
	e = module_entitlement(module, society, on)
	if e["state"] in (ACTIVE, TRIAL):
		return None
	name = _(module)
	if e["state"] == EXPIRED:
		return _("{0} ended on {1}. Ask SoftVerx to renew it.").format(name, frappe.utils.formatdate(e["to_date"]))
	if e["state"] == SUSPENDED:
		return _("{0} is suspended. Ask SoftVerx.").format(name)
	if e["state"] == NOT_STARTED:
		return _("{0} hasn't started yet.").format(name)
	return _("{0} isn't part of this society's licence. Ask SoftVerx to switch it on.").format(name) if society else _(
		"{0} isn't part of this site's licence. Ask SoftVerx to switch it on.").format(name)


def module_on(module, society=None) -> bool:
	return module_refusal(module, society) is None


def require_module(module, society=None):
	refused = module_refusal(module, society)
	if refused:
		raise frappe.PermissionError(refused)


@frappe.whitelist()
def my_modules(society: str | None = None) -> list[dict]:
	"""What a society has: each module with its state and end date, for the Society screen. Society staff see it and can't change it."""
	out = [{"module": _("Billing"), "state": ACTIVE, "to_date": None, "note": _("Always on")}]
	for m in MODULES:
		e = ai_entitlement(society) if m == ADD_ON else module_entitlement(m, society)
		out.append({"module": _(m), "state": e["state"], "to_date": str(e["to_date"]) if e["to_date"] else None, "note": None})
	return out


def ai_usage(month) -> tuple[int, float]:
	"""(calls, cost in USD) the site's AI Log recorded in a month."""
	start = month_start(month)
	row = frappe.db.sql("""select count(*), ifnull(sum(cost_usd), 0) from `tabAI Log`
	                       where creation >= %s and creation < %s and status in ('Answered', 'Refused', 'Failed')""",
	                    (start, add_months(start, 1)))[0]
	return cint(row[0]), round(flt(row[1]), 2)


def ai_modules_of(client) -> list[dict]:
	"""A client's add-on rows as its site receives them: without the fees, and all suspended while the client isn't active."""
	c = frappe.get_doc("Licence Client", client)
	return [{"module": r.module if r.module in MODULES else ADD_ON, "society": r.society or None,
	         "plan": r.plan if c.status == "Active" else SUSPENDED, "billing": r.billing,
	         "from_date": str(r.from_date), "to_date": str(r.to_date) if r.to_date else None, "key_source": r.key_source or OWN_KEY,
	         "cost_cap_usd": flt(r.cost_cap_usd), "note": r.note} for r in c.get("ai_modules") or []]


def ai_key_of(client) -> str | None:
	"""The SoftVerx key a client's site gets: only while the client is active and one of its rows is on the SoftVerx key."""
	c = frappe.get_doc("Licence Client", client)
	if c.status != "Active" or not any((r.key_source or OWN_KEY) == SOFTVERX_KEY and (r.module or ADD_ON) == ADD_ON for r in c.get("ai_modules") or []):
		return None
	return c.get_password("ai_api_key", raise_exception=False) if c.ai_api_key else None


def licence_reply(client) -> dict:
	return {"ai_modules": ai_modules_of(client), "ai_key": ai_key_of(client)}


UNCHANGED = object()


def store_ai_modules(rows, source=None, key=UNCHANGED):
	"""Keep what the control site sent as this site's AI Add-on rows, and the SoftVerx key with them (None takes it away)."""
	clean = [{"module": x["module"] if x.get("module") in MODULES else ADD_ON, "society": (x.get("society") or "")[:140] or None,
	          "plan": x.get("plan"), "billing": x.get("billing") or MONTHLY,
	          "from_date": x.get("from_date"), "to_date": x.get("to_date") or None, "key_source": x.get("key_source") or OWN_KEY,
	          "cost_cap_usd": flt(x.get("cost_cap_usd")), "note": (x.get("note") or "")[:140] or None}
	         for x in rows or [] if x.get("module") in (*MODULES, *OLD_MODULES) and x.get("plan") in (TRIAL, SUBSCRIBED, SUSPENDED) and x.get("from_date")]
	s = frappe.get_doc("Licence Settings")
	s.set("ai_modules", clean)
	s.ai_source = source or _("From the control site, {0}").format(frappe.utils.format_datetime(now_datetime()))
	if key is not UNCHANGED:
		s.ai_api_key = key or None
	s.flags.ignore_permissions = True
	s.save()
	if key is not UNCHANGED and not key:
		from frappe.utils.password import remove_encrypted_password  # noqa: PLC0415

		remove_encrypted_password("Licence Settings", "Licence Settings", "ai_api_key")
	frappe.clear_document_cache("Licence Settings", "Licence Settings")
	frappe.cache.delete_value("bootinfo")  # a module switched on or off changes every user's menu


def softverx_key() -> str | None:
	"""The SoftVerx key this site received, or None."""
	s = settings()
	return s.get_password("ai_api_key", raise_exception=False) if s.ai_api_key else None


def fetch_ai_modules() -> bool:
	"""Read this site's AI Add-on rows from the control site. What the site has stays when the control site can't be reached: a row's
	own end date still stops it."""
	import requests  # noqa: PLC0415

	s = settings()
	key = s.get_password("licence_key", raise_exception=False) if s.licence_key else None
	if not (s.control_url and key):
		return False
	url = s.control_url.rstrip("/") + "/api/method/utility_billing.utility_billing.licensing.licence_status"
	sent = directory_entries()
	try:
		r = requests.post(url, json={"directory": sent}, headers={KEY_HEADER: key}, timeout=30)
		reply = (r.json() or {}).get("message") or {} if r.status_code == 200 else {}
	except Exception:  # noqa: BLE001
		return False
	if "ai_modules" not in reply:
		return False
	store_ai_modules(reply["ai_modules"], key=reply.get("ai_key"))
	# the entries depend on the modules just received: a site's first check (or a module switched on) sent the old list, so send the
	# new one now rather than leave the resident app's society search out of date until tomorrow (found on staging, 2026-12-04)
	now = directory_entries()
	if now != sent:
		try:
			requests.post(url, json={"directory": now}, headers={KEY_HEADER: key}, timeout=30)
		except Exception:  # noqa: BLE001
			pass  # the next daily check sends it
	return True


@frappe.whitelist(methods=["POST"])
def fetch_ai_now():
	"""The Read AI Add-on Now button on a society's site."""
	if is_control():
		frappe.throw(_("The control site keeps each client's AI Add-on on its Licence Client."))
	if not (rights.can("licence.settings") or rights.can("licence.manage")):
		raise frappe.PermissionError(_("Only a Society Admin reads the licence from the control site."))
	return {"received": fetch_ai_modules()}


# ---- prices and charges (control site)
def annual_fee(monthly, discount) -> float:
	"""Twelve months' fees less the annual discount, to whole currency units."""
	return float(round(flt(monthly) * 12 * (1 - flt(discount) / 100)))


def default_fee(billing) -> float:
	s = settings()
	return annual_fee(s.ai_monthly_fee, s.ai_annual_discount) if billing == ANNUAL else flt(s.ai_monthly_fee)


def year_starting_in(from_date, to_date, month):
	"""For an annual row: the start of the subscription year that begins in this month (from_date or an anniversary of it), or None."""
	start, end = month_start(month), get_last_day(month)
	first = getdate(from_date)
	if first > end:
		return None
	years = (start.year - first.year) * 12 + (start.month - first.month)
	if years < 0 or years % 12:
		return None
	begins = add_months(first, years)
	if to_date and getdate(begins) > getdate(to_date):
		return None
	return getdate(begins)


def accounts_of(usage, society=None, accounts=0) -> int | None:
	"""The active accounts a per-account module is charged on: a society's from the month's usage report, or with no society the
	invoice's accounts. None when a society's count isn't known (no usage report)."""
	if not society:
		return cint(accounts)
	if not usage:
		return None
	lines = frappe.get_all("Licence Usage Line", filters={"parent": usage, "parenttype": "Licence Usage"}, fields=["society", "accounts"])
	return sum(cint(x.accounts) for x in lines if x.society == society)


def ai_lines_for(client, month, accounts=0, usage=None) -> list[dict]:
	"""The module charges of a client for a month. Monthly: subscribed on any day of the month. Annual: the year's charge on the invoice
	of the month a subscription year starts. Trials and suspended rows are free. v1.4.7: a row is a flat fee, or a rate per active
	account (of its society, or of every society), 12 months of it on an annual row."""
	start, end = month_start(month), get_last_day(month)
	out = []
	for r in frappe.get_doc("Licence Client", client).get("ai_modules") or []:
		per_account = r.pricing == PER_ACCOUNT
		if r.plan != SUBSCRIBED or flt(r.rate_per_account if per_account else r.fee) <= 0:
			continue
		who = _("for {0}").format(r.society) if r.society else _("for every society")
		if r.billing == ANNUAL:
			begins = year_starting_in(r.from_date, r.to_date, month)
			if not begins:
				continue
			period = _("annual, {0} to {1}").format(frappe.utils.formatdate(begins, "MMM yyyy"),
			                                       frappe.utils.formatdate(add_days(add_months(begins, 12), -1), "MMM yyyy"))
		else:
			if getdate(r.from_date) > end or (r.to_date and getdate(r.to_date) < start):
				continue
			period = _("monthly, {0}").format(frappe.utils.formatdate(start, "MMMM yyyy"))
		line = {**{f: r.get(f) for f in AI_FIELDS}, "pricing": r.pricing or FLAT_FEE, "note": f"{who}, {period}"}
		if per_account:
			n = accounts_of(usage, r.society, accounts)
			if n is None:
				line["note"] += ", " + _("no usage report for this society")
				frappe.msgprint(_("{0} for {1} is priced per account, but there is no usage report for {2} to count its accounts: "
				                  "it is charged on 0 accounts.").format(_(r.module or ADD_ON), r.society, frappe.utils.formatdate(start, "MMMM yyyy")),
				                indicator="orange", alert=True)
			line["accounts"] = cint(n)
			line["fee"] = round(cint(n) * flt(r.rate_per_account) * (12 if r.billing == ANNUAL else 1), 2)
		out.append(line)
	return out


# ---------------------------------------------------------------- invoice PDF
def invoice_html(name) -> str:
	inv = frappe.get_doc("Licence Invoice", name)
	return frappe.render_template("utility_billing/templates/bill/licence_invoice.html", {
		"inv": inv, "client": frappe.get_doc("Licence Client", inv.client), "seller": settings(),
		"usage": frappe.get_doc("Licence Usage", inv.usage) if inv.usage else None,
		"month": getdate(inv.month).strftime("%B %Y"), "money": lambda v: f"{flt(v):,.2f}",
		"date": lambda d: getdate(d).strftime("%d-%m-%Y") if d else "",
		# v1.4.1 (user: "Softverx logo should appear before the name, UMS logo should appear in the center"): embedded, so the PDF
		# engine never fetches them over HTTP
		"softverx_logo": app_image("softverx-logo.png"), "ums_logo": app_image("smart-ums-logo.png")})


def app_image(filename) -> str | None:
	"""One of the app's own images (public/images) as a data URI."""
	import base64  # noqa: PLC0415

	try:
		with open(frappe.get_app_path("utility_billing", "public", "images", filename), "rb") as f:
			return "data:image/png;base64," + base64.b64encode(f.read()).decode()
	except OSError:
		return None


@frappe.whitelist()
def download_invoice(name: str):
	frappe.get_doc("Licence Invoice", name).check_permission("print")
	from utility_billing import pdf as ubpdf  # noqa: PLC0415

	from utility_billing.utility_billing import bill_print  # noqa: PLC0415

	html = '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>' + invoice_html(name) + "</body></html>"
	bill_print.send_pdf(ubpdf.render(html, options=dict(bill_print.PDF_OPTIONS)), f"{name}.pdf")


def receivables(as_of=None) -> list[dict]:
	"""Per client and invoice currency: invoiced, paid, outstanding, by age of the due date (Licence Receivables report). Each row
	carries its currency, so the amounts show in it (v1.4.1, user: "Currency is selected as PKR but ... showing $ sign")."""
	as_of = getdate(as_of or nowdate())
	out = defaultdict(lambda: {"invoiced": 0.0, "paid": 0.0, "outstanding": 0.0, "current": 0.0, "d30": 0.0, "d60": 0.0, "d90": 0.0})
	for i in frappe.get_all("Licence Invoice", filters={"docstatus": 1}, fields=["client", "currency", "total", "paid_amount", "outstanding", "due_date"]):
		row = out[(i.client, i.currency or default_currency())]
		row["invoiced"] += flt(i.total)
		row["paid"] += flt(i.paid_amount)
		row["outstanding"] += flt(i.outstanding)
		late = (as_of - getdate(i.due_date)).days
		bucket = "current" if late <= 0 else "d30" if late <= 30 else "d60" if late <= 60 else "d90"
		row[bucket] += flt(i.outstanding)
	return [{"client": c, "currency": cur, **{k: round(v, 2) for k, v in r.items()}} for (c, cur), r in sorted(out.items())]


def default_currency() -> str:
	"""A licence client's currency when none is set: the site's default, else PKR (the control site has no company, so the platform
	would otherwise show amounts in dollars)."""
	return frappe.db.get_default("currency") or "PKR"


def due_date_for(invoice_date, client) -> object:
	return add_days(invoice_date, cint(frappe.db.get_value("Licence Client", client, "payment_days")) or 15)


# ---------------------------------------------------------------- the control site's overview (v1.2; user, 2026-12-04)
@frappe.whitelist()
def control_overview() -> dict:
	"""Clients, their modules, what is owed to SoftVerx, usage received and the society directory, for the control site's Overview."""
	if not is_control():
		frappe.throw(_("This is the SoftVerx control site's overview."))
	require_manager()
	status = {s: frappe.db.count("Licence Client", {"status": s}) for s in ("Active", "Suspended", "Ended")}
	rows = frappe.get_all("Licence AI Module", filters={"parenttype": "Licence Client"}, fields=["module", "society", "plan"])
	modules = []
	for m in MODULES:
		mine = [r for r in rows if r.module == m]
		modules.append({"module": m, "societies": len({r.society for r in mine if r.plan in (SUBSCRIBED, TRIAL)}),
		                "trial": len([r for r in mine if r.plan == TRIAL]), "suspended": len([r for r in mine if r.plan == SUSPENDED])})
	open_inv = frappe.get_all("Licence Invoice", filters={"status": ["in", ["Unpaid", "Part Paid", "Overdue"]]}, fields=["status", "outstanding"])
	latest = frappe.get_all("Licence Usage", fields=["month"], order_by="month desc", limit=1)
	return {"clients": {"active": status["Active"], "suspended": status["Suspended"], "ended": status["Ended"]},
	        "societies": len({r.society for r in rows if r.society and r.plan in (SUBSCRIBED, TRIAL)}), "modules": modules,
	        "invoices": {"unpaid": len(open_inv), "overdue": len([i for i in open_inv if i.status == "Overdue"]),
	                     "outstanding": sum(flt(i.outstanding) for i in open_inv)},
	        "usage": {"months": frappe.db.count("Licence Usage"), "latest": str(latest[0].month)[:7] if latest else None},
	        "directory": frappe.db.count("Society Directory Entry"), "currency": "PKR"}
