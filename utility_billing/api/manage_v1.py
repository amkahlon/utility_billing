# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Management API, version 1 (v1.7, FS-MGT-01 to 08): the staff app's management mode.
Path: /api/method/utility_billing.api.manage_v1.<method>.

A manager signs in to Smart Field as everyone does (field_v1.login; with the authenticator code where two-factor sign-in is on
for their role) and gets the `manage` tab. Every method here takes the phone's token in X-Field-Token, runs as that user and needs
the tab. Nothing is worked out here for the phone alone: the figures are the dashboard's (kept warm, so they open at once), the
lists are the desk's reports run with the user's rights, the approvals go through the desk's approval rules (levels, amount
limits, maker-checker), Insights and Ask are the AI add-on's with its switches and limits.

- `home`: the society's key figures, what needs attention and how many approvals wait for the user.
- `list`: the rows behind a figure (one of the desk's reports), 50 at a time.
- `insights`, `suggestions`, `ask`: the dashboard's Insights card and Ask your data. Voice is the phone's own dictation.
- `approvals`, `approval`, `approve`, `reject`, `send_back`: the user's approval inbox. There is no offline queue: an approval
  needs the server's answer.
- `alerts_get`, `alerts_set`: what the user wants to be told about (mgmt_alerts.py).
- `board_packs`, `board_pack`, `board_pack_make`: the monthly board packs (boardpack.py); one comes as a PDF in base64.

A Board Member (role) reads the figures, Insights and the board packs. They get no lists (those name consumers), no Ask, no
approvals and can change nothing but their own alert choices.

Changes stay backward compatible within v1."""

import base64
import functools
import json

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_last_day, getdate, nowdate

from utility_billing.api import field_v1

PAGE = 50
# the desk's reports a figure may open on the phone (the user still needs the report's own roles)
LISTS = ("bill_register", "billing_summary", "collection_vs_billing", "collections", "arrears_ageing", "defaulters", "line_losses",
         "loss_ranking", "estimated_bills", "pending_approvals", "credit_balances", "service_requests")
SUMMARY_TYPES = {"Data", "Select", "Link", "Dynamic Link", "Date", "Datetime", "Currency", "Float", "Int", "Percent", "Small Text", "Text", "Check"}
SUMMARY_SKIP = {"naming_series", "amended_from", "workflow_state", "society", "requested_by", "requested_on", "approved_by", "approved_on",
                "rejection_reason", "changes_since_last_submission", "submitted_snapshot", "title"}
SUMMARY_ROWS = 16


def endpoint(fn):
	"""A management method: the phone's token, the call run as the user (field_v1.endpoint), and the manage tab."""

	@functools.wraps(fn)
	def inner(device, **kwargs):
		field_v1._need(device, "manage")
		return fn(device, **kwargs)

	return field_v1.endpoint(inner)


# ---------------------------------------------------------------- who and where
def board_only(user=None) -> bool:
	"""Of the management roles the user holds only Board Member: read the figures, Insights and board packs, nothing else."""
	roles = set(frappe.get_roles(user or frappe.session.user))
	return roles & set(field_v1.MANAGE_ROLES) == {field_v1.BOARD_ROLE}


def _not_board(what):
	if board_only():
		frappe.throw(_("A board member reads the figures, Insights and the board packs. This part of the app ({0}) is for the managers.").format(what), frappe.PermissionError)


def _societies() -> list:
	from utility_billing.utility_billing import access  # noqa: PLC0415

	return access.visible_societies(order_by="creation desc")


def _society(society=None) -> str:
	"""The society asked for, or the user's default; refused when it isn't theirs or they are limited to some of its blocks."""
	from utility_billing.utility_billing import access, dashboard  # noqa: PLC0415

	societies = _societies()
	if not societies:
		frappe.throw(_("No society is set up for you."), frappe.PermissionError)
	society = cstr(society).strip() or dashboard.default_society(societies)
	access.check_society(society)
	if not frappe.db.exists("Society", society):
		frappe.throw(_("Society {0} not found.").format(society))
	blocks = access.blocks_of(society=society)
	if blocks:  # every figure here is for the whole society, as on the dashboard
		frappe.throw(_("These figures are for the whole society, and you work on blocks {0}.").format(", ".join(blocks)), frappe.PermissionError)
	return society


def _report_keys() -> dict:
	"""{report name: key} for the reports the phone may open and the user's roles can run."""
	from utility_billing.utility_billing import mis  # noqa: PLC0415

	if board_only():
		return {}
	roles = set(frappe.get_roles())
	return {mis.REPORTS[k]["name"]: k for k in LISTS if k in mis.REPORTS and (set(mis.REPORTS[k]["roles"]) & roles or "System Manager" in roles)}


def _plain(value):
	return json.loads(frappe.as_json(value))


# ---------------------------------------------------------------- the figures (FS-MGT-02)
@endpoint
def home(device, society=None, month=None):
	"""The society's figures for a month (the latest billed month when none is given), as on the desk's dashboard."""
	from utility_billing.utility_billing import ai, boardpack, dashboard, mis  # noqa: PLC0415

	society = _society(society)
	month = mis.month_start(month or dashboard.latest_billing_month(society))
	today = getdate(nowdate())
	fig = dashboard.figures_for(society, month, allow_stale=True)
	keys = _report_keys()

	def card(c):
		return {"key": c.get("key") or c.get("icon"), "label": c["label"], "value": c["value"], "note": c.get("sub") or c.get("note") or "",
		        "tone": c.get("tone"), "raw": c.get("raw"), "delta": c.get("delta"), "vs": c.get("vs") if c.get("delta") else None,
		        "spark": c.get("spark"), "list": keys.get(c.get("drill"))}

	def needs(a):
		route = a.get("route") or []
		return {"tone": a["tone"], "title": a["title"], "detail": a["detail"],
		        "list": keys.get(route[1]) if len(route) > 1 and route[0] == "query-report" else None}

	board = board_only()
	return _plain({
		"society": society, "society_name": frappe.db.get_value("Society", society, "society_name"),
		"societies": dashboard.picker(_societies(), society),
		"month": str(month), "month_label": getdate(month).strftime("%B %Y"),
		"months": [{"value": str(m), "label": getdate(m).strftime("%B %Y")} for m in mis.last_months(month if month > today else today, 13)][::-1],
		"headline": [card(c) for c in fig["headline"]], "kpis": [card(c) for c in fig["kpis"]],
		"attention": [needs(a) for a in fig["attention"]],
		"ageing": fig["ageing"], "series": fig["series"], "feeders": fig["feeders"], "channels": fig["channels"],
		"approvals_waiting": None if board else len(_inbox(society)),
		"updated": fig["updated"], "stale": bool(fig.get("stale")),
		"can": {"lists": not board, "approve": not board, "ask": not board and ai.is_on(society, "Ask"),
		        "insights_summary": ai.is_on(society, "Insights"), "make_board_pack": bool(set(frappe.get_roles()) & set(boardpack.MAKERS))},
		"api_version": field_v1.VERSION, "tabs": device.tabs,
	})


@endpoint
def list(device, society=None, key=None, month=None, start=0):  # noqa: A001 - the API's name for it
	"""The rows behind a figure: one of the desk's reports, with the user's rights (and their masking of phone and CNIC numbers)."""
	from utility_billing.utility_billing import dashboard, mis  # noqa: PLC0415

	_not_board(_("the lists"))
	society = _society(society)
	names = {v: k for k, v in _report_keys().items()}
	if key not in names:
		frappe.throw(_("This list isn't available to you."), frappe.PermissionError)
	spec = mis.REPORTS[key]
	month = mis.month_start(month or dashboard.latest_billing_month(society))
	last = getdate(get_last_day(month))
	# what is owed is read as it stands today for the latest billed month (its bills fall due after the month ends)
	latest = mis.month_start(dashboard.latest_billing_month(society))
	as_of = getdate(nowdate()) if month >= latest else min(last, getdate(nowdate()))
	given = {"society": society, "month": str(month), "billing_month": str(month), "from_date": str(month), "to_date": str(last), "as_of": str(as_of)}
	filters = {f["fieldname"]: given[f["fieldname"]] for f in spec["filters"] if f["fieldname"] in given}
	columns, data, message, _chart, summary = mis.run(key, filters)
	rows = [r for r in data or [] if isinstance(r, dict)]
	start = max(cint(start), 0)
	shown = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows[start:start + PAGE]]
	return _plain({"key": key, "title": _(spec["name"]), "society": society, "month": str(month),
	               "columns": [{"key": c["fieldname"], "label": c["label"], "type": c.get("fieldtype") or "Data"} for c in columns or [] if isinstance(c, dict)],
	               "rows": shown, "total": len(rows), "start": start, "next": start + PAGE if start + PAGE < len(rows) else None,
	               "summary": [{"label": s.get("label"), "value": s.get("value")} for s in summary or []],
	               "note": frappe.utils.strip_html(cstr(message)) or None})


# ---------------------------------------------------------------- Insights and Ask (FS-MGT-03)
@endpoint
def insights(device, society=None, month=None):
	"""What changed this month: the rule-based facts always; the written summary where the society has Insights on."""
	from utility_billing.utility_billing import ai  # noqa: PLC0415

	society = _society(society)
	out = ai.insights_for(society, month or None)
	return _plain({"society": society, "month": out["month"], "facts": [{"n": f["n"], "text": f["text"]} for f in out["facts"]],
	               "summary": out.get("summary"), "ai": bool(out.get("ai")), "error": out.get("error")})


@endpoint
def suggestions(device, society=None):
	from utility_billing.utility_billing import ai  # noqa: PLC0415

	_not_board(_("Ask your data"))
	society = _society(society)
	return {"society": society, "on": ai.is_on(society, "Ask"), "questions": ai.suggestions(society) if ai.is_on(society, "Ask") else []}


@endpoint
def ask(device, society=None, question=None):
	"""Ask your data, with the desk's limits and switches. The answer quotes the reports it ran."""
	from utility_billing.utility_billing import ai  # noqa: PLC0415

	_not_board(_("Ask your data"))
	society = _society(society)
	return _plain(ai.ask(society, cstr(question)))


# ---------------------------------------------------------------- approvals (FS-MGT-04)
def _inbox(society=None) -> list:
	from utility_billing.utility_billing import access, approval  # noqa: PLC0415

	rows = [r for r in access.inbox() if not society or r.get("society") in (society, None)]
	for r in rows:
		field = approval.AMOUNT_FIELD.get(r["doctype"])
		r["amount"] = flt(frappe.db.get_value(r["doctype"], r["name"], field)) if field else None
		r["kind"] = _(r["doctype"])
		r["requested_by_name"] = frappe.db.get_value("User", r["requested_by"], "full_name") or r["requested_by"]
	return rows


def _approval_doc(doctype, name):
	from utility_billing.utility_billing import access  # noqa: PLC0415

	if doctype not in access.APPROVAL_DOCTYPES:
		frappe.throw(_("{0} isn't approved here.").format(cstr(doctype)), frappe.PermissionError)
	doc = frappe.get_doc(doctype, cstr(name))
	doc.check_permission("read")
	access.check_society(doc.get("society"))
	return doc


def _summary(doc) -> list:
	"""The document's main fields as label and text, without the consumers' phone and CNIC numbers."""
	from utility_billing.utility_billing import access  # noqa: PLC0415

	rows = []
	for f in doc.meta.fields:
		if f.fieldtype not in SUMMARY_TYPES or cint(f.hidden) or cint(f.permlevel) or f.fieldname in SUMMARY_SKIP or f.fieldname in access.PERSONAL_FIELDS:
			continue
		value = doc.get(f.fieldname)
		if value in (None, "", 0, 0.0):
			continue
		if f.fieldtype in ("Small Text", "Text") or cint(f.in_list_view) or cint(f.reqd) or cint(f.bold) or f.fieldtype == "Currency":
			text = (f"Rs {flt(value):,.2f}" if f.fieldtype == "Currency" else _("Yes") if f.fieldtype == "Check" else
			        f"{flt(value):,.2f}" if f.fieldtype in ("Float", "Percent") else frappe.utils.strip_html(cstr(value)))
			rows.append({"label": _(f.label), "value": text[:400]})
		if len(rows) >= SUMMARY_ROWS:
			break
	return rows


@endpoint
def approvals(device, society=None):
	"""What waits for the user's approval now, longest wait first (the desk's Approval Inbox)."""
	_not_board(_("approving"))
	if cstr(society).strip():
		society = _society(society)
	return _plain({"society": society or None, "rows": _inbox(society or None)})


@endpoint
def approval(device, doctype=None, name=None):
	"""One document waiting for approval: its main fields, what changed since it was last sent, and whose turn it is."""
	from frappe.model.workflow import get_transitions  # noqa: PLC0415

	from utility_billing.utility_billing import approval as rules  # noqa: PLC0415

	_not_board(_("approving"))
	doc = _approval_doc(doctype, name)
	pending = doc.get("workflow_state") == rules.PENDING
	actions = sorted({t.action for t in get_transitions(doc)} & {"Approve", "Reject"}) if pending else []
	turn = rules.level_state(doc)
	mine = pending and "Approve" in actions and (doc.get("requested_by") or doc.owner) != frappe.session.user and not (
		turn["in_turn"] and (turn["next_role"] not in frappe.get_roles() or frappe.session.user in {d["user"] for d in turn["done"]}))
	field = rules.AMOUNT_FIELD.get(doc.doctype)
	return _plain({
		"doctype": doc.doctype, "kind": _(doc.doctype), "name": doc.name, "title": doc.get_title() or doc.name, "society": doc.get("society"),
		"state": doc.get("workflow_state"), "amount": flt(doc.get(field)) if field else None,
		"requested_by": doc.get("requested_by") or doc.owner,
		"requested_by_name": frappe.db.get_value("User", doc.get("requested_by") or doc.owner, "full_name"),
		"requested_on": doc.get("requested_on"), "fields": _summary(doc),
		"changes": [x for x in cstr(doc.get("changes_since_last_submission")).splitlines() if x.strip()][:20],
		"levels": turn if turn["in_turn"] else None, "can_act": bool(mine), "actions": actions if mine else [],
	})


def _act(doctype, name, action, reason=None):
	from utility_billing.utility_billing import access  # noqa: PLC0415

	_not_board(_("approving"))
	doc = _approval_doc(doctype, name)
	out = access.bulk(json.dumps([{"doctype": doc.doctype, "name": doc.name}]), action, reason)
	if out["failed"]:
		frappe.throw(out["failed"][0]["error"] or _("This couldn't be done."), frappe.ValidationError)
	return {"done": True, "doctype": doc.doctype, "name": doc.name, "state": frappe.db.get_value(doc.doctype, doc.name, "workflow_state"),
	        "waiting": len(_inbox())}


@endpoint
def approve(device, doctype=None, name=None):
	"""Approve as the user: at their level where approvals go in turn. The desk's rules decide (levels, amount limits, maker-checker)."""
	return _act(doctype, name, "Approve")


@endpoint
def reject(device, doctype=None, name=None, reason=None):
	"""Reject with a reason: the document goes back to whoever made it, who can correct it and send it again."""
	return _act(doctype, name, "Reject", cstr(reason))


@endpoint
def send_back(device, doctype=None, name=None, reason=None):
	"""The same as `reject`: in this system a rejected document returns to its maker with the reason."""
	return _act(doctype, name, "Reject", cstr(reason))


# ---------------------------------------------------------------- alerts (FS-MGT-05)
@endpoint
def alerts_get(device):
	from utility_billing.utility_billing import mgmt_alerts  # noqa: PLC0415

	return {"choices": mgmt_alerts.choices_of(frappe.session.user), "push": field_v1._push_ready(), "approvals": not board_only()}


@endpoint
def alerts_set(device, **choices):
	"""Save the user's own alert choices: escalated_complaints, outages, approvals_waiting (1 or 0), approvals_after_days,
	losses_above, collection_below (percentages; 0 turns one off). Those not sent stay."""
	from utility_billing.utility_billing import mgmt_alerts  # noqa: PLC0415

	values = {k: choices[k] for k in mgmt_alerts.CHOICES if k in choices}
	if board_only():
		values["approvals_waiting"] = 0  # a board member approves nothing
	return {"choices": mgmt_alerts.save_choices(frappe.session.user, values), "push": field_v1._push_ready(), "approvals": not board_only()}


# ---------------------------------------------------------------- board packs (FS-MGT-06)
@endpoint
def board_packs(device, society=None):
	"""The board packs of the user's societies (or of one), newest first."""
	mine = [s.name for s in _societies()]
	if cstr(society).strip():
		mine = [_society(society)]
	rows = frappe.get_all("Board Pack", filters={"society": ["in", mine]}, order_by="billing_month desc", limit=60,
	                      fields=["name", "society", "billing_month", "pack_title", "made_on", "summary"]) if mine else []
	return _plain({"rows": [{"name": r.name, "society": r.society, "month": r.billing_month, "month_label": getdate(r.billing_month).strftime("%B %Y"),
	                         "title": r.pack_title, "made_on": r.made_on, "summary": r.summary} for r in rows]})


@endpoint
def board_pack(device, name=None):
	"""One board pack's PDF, in base64."""
	from utility_billing.utility_billing import access, boardpack  # noqa: PLC0415

	society = frappe.db.get_value("Board Pack", cstr(name), "society")
	if not society:
		raise frappe.DoesNotExistError(_("No such board pack."))
	access.check_society(society)
	file_name, content = boardpack.content_of(name)
	return {"name": name, "file_name": file_name, "mime": "application/pdf", "size": len(content), "content_b64": base64.b64encode(content).decode()}


@endpoint
def board_pack_make(device, society=None, month=None):
	"""Make a month's board pack (again) now: a Billing Manager, General Manager or Society Admin."""
	from utility_billing.utility_billing import boardpack  # noqa: PLC0415

	_not_board(_("making a board pack"))
	return {"name": boardpack.make_again(_society(society), cstr(month))}
