# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Access (FS-ACC-01, 06, 07, 11, 12): where each user works, the approval inbox with bulk actions, reminders and escalation of waiting
approvals, delegation during leave, and hiding CNIC and phone numbers from roles that don't need them.

- User Access saves the user's societies and cash counters as Frappe User Permissions, so every list, report and link only shows those
  societies' records (a head-office user can be given all societies).
- Approval Delegation lends the approver roles of someone away to another user for the dates; maker-checker still applies.
- Personal data: CNIC and phone fields are on permission level 1; roles without it see them masked in pages and reports.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, date_diff, getdate, nowdate

APPROVER_ROLES = ("Billing Manager", "General Manager", "Management")
ADMINS = {"System Manager", "Society Admin"}
APPROVAL_DOCTYPES = ("Tariff", "Tariff Adjustment", "Bill Run", "Account Adjustment", "Refund", "Bill Revision", "Bulk Adjustment",
                     "Installment Plan", "Write Off", "Security Deposit", "Bill Template", "Solar Rebate Pool",
                     "Migration Batch", "Court Hold", "Withdraw Installment Plan", "Withdraw Deferred Amount")


# ---------------------------------------------------------------- where users work (FS-ACC-01)
def sync_user_permissions(ua):
	"""Make the user's User Permissions for Society and Cash Counter match their User Access."""
	wanted = set()
	if not cint(ua.all_societies):
		wanted |= {("Society", r.society) for r in ua.societies}
	wanted |= {("Cash Counter", r.cash_counter) for r in ua.counters}
	have = {(p.allow, p.for_value): p.name for p in frappe.get_all("User Permission", filters={"user": ua.user, "allow": ["in", ["Society", "Cash Counter"]]},
	                                                                fields=["name", "allow", "for_value"])}
	for key, name in have.items():
		if key not in wanted:
			frappe.delete_doc("User Permission", name, ignore_permissions=True)
	for allow, value in wanted - set(have):
		frappe.get_doc({"doctype": "User Permission", "user": ua.user, "allow": allow, "for_value": value, "apply_to_all_doctypes": 1}).insert(
			ignore_permissions=True)
	frappe.clear_cache(user=ua.user)


def societies_of(user=None) -> list[str] | None:
	"""The societies a user is limited to, or None when not limited."""
	user = user or frappe.session.user
	rows = frappe.get_all("User Permission", filters={"user": user, "allow": "Society"}, pluck="for_value")
	return rows or None


def check_society(society, user=None):
	"""A user limited to some societies (User Access) can't read or act on another society's data, whatever a screen or a
	request sends (review 2026-11-16: reports and pages trusted the society in the request)."""
	if not society:
		return
	mine = societies_of(user)
	wanted = list(society) if isinstance(society, (list, tuple, set)) else [society]
	refused = [s for s in wanted if s and mine is not None and s not in mine]
	if refused:
		raise frappe.PermissionError(_("You don't have access to society {0}.").format(", ".join(refused)))


def visible_societies(fields=("name", "society_name"), order_by="society_name", limit=200):
	"""The societies this user may see, for a page's society picker."""
	mine = societies_of()
	filters = {"name": ["in", mine]} if mine is not None else {}
	return frappe.get_all("Society", filters=filters, fields=list(fields), order_by=order_by, limit=limit)


def check_record_society(doctype, name):
	"""The society of a record looked up by name, checked as above."""
	if name and frappe.get_meta(doctype).has_field("society"):
		check_society(frappe.db.get_value(doctype, name, "society"))


def block_limits(user=None) -> dict:
	"""{society: [blocks]} the user is limited to. Only in the societies that chose to limit users to their blocks (Society, "Limit
	Users to Their Blocks"; user, 2026-12-02: optional, off unless the society sets it up, so that it can't hold work up), and only
	for a user with blocks entered in User Access. Empty: not limited anywhere."""
	user = user or frappe.session.user
	if user == "Administrator" or not frappe.db.exists("User Access", user):
		return {}
	rows = frappe.get_all("Access Block", filters={"parent": user, "parenttype": "User Access"}, fields=["society", "block"], order_by="idx")
	if not rows:
		return {}
	using = set(frappe.get_all("Society", filters={"use_block_limits": 1, "name": ["in", list({r.society for r in rows if r.society})]}, pluck="name"))
	out = {}
	for r in rows:
		if r.society in using and r.block:
			out.setdefault(r.society, []).append(r.block)
	return out


def blocks_of(user=None, society=None) -> list[str] | None:
	"""The blocks a user is limited to (in one society, or in all), or None when not limited."""
	limits = block_limits(user)
	if society:
		return limits.get(society) or None
	return [b for blocks in limits.values() for b in blocks] or None


# ---- block limits in the lists and records (increment 86): the documents of an account, by the field that names the account
BLOCK_FIELDS = {
	"Property": None, "Connection": "property",
	"Utility Bill": "connection", "Meter Reading": "connection", "Payment Receipt": "connection", "Customer Ledger Entry": "connection",
	"Account Adjustment": "connection", "Bill Dispute": "connection", "Bill Revision": "connection", "Court Hold": "connection",
	"Due Date Extension": "connection", "Fee Charge": "connection", "Former Occupant Balance": "connection", "Held Amount": "connection",
	"Installment Plan": "connection", "Legacy Bill": "connection", "Message Log": "connection", "Phone Reading Session": "connection",
	"RA Finding": "connection", "Recovery Case": "connection", "Recovery Notice": "connection", "Refund": "connection",
	"Security Deposit": "connection", "Service Agreement": "connection", "Service Request": "connection", "Write Off": "connection",
	"Withdraw Installment Plan": "connection", "Withdraw Deferred Amount": "connection",
	"Meter": "current_connection", "Suspense Payment": "matched_connection",
}


def _property_condition(limits, alias) -> str:
	"""SQL over a Property table: in one of the user's blocks, or in a society where the user isn't limited."""
	esc = frappe.db.escape
	parts = [f"({alias}.society = {esc(s)} and {alias}.block in ({', '.join(esc(b) for b in blocks)}))" for s, blocks in limits.items()]
	parts.append(f"{alias}.society not in ({', '.join(esc(s) for s in limits)})")
	return "(" + " or ".join(parts) + ")"


def block_query(user=None, doctype=None):
	"""permission_query_conditions for the DocTypes in BLOCK_FIELDS: a user limited to some blocks lists, searches and picks only
	the records of those blocks. A record with no account (a meter in the store, a finding about a feeder) is not theirs to see in a
	society where they are limited."""
	limits = block_limits(user)
	if not limits or doctype not in BLOCK_FIELDS:
		return ""
	table = f"`tab{doctype}`"
	if doctype == "Property":
		return _property_condition(limits, table)
	props = f"select p.name from `tabProperty` p where {_property_condition(limits, 'p')}"
	if doctype == "Connection":
		return f"{table}.property in ({props})"
	field = BLOCK_FIELDS[doctype]
	conns = f"select c.name from `tabConnection` c join `tabProperty` p on p.name = c.property where {_property_condition(limits, 'p')}"
	meta = frappe.get_meta(doctype)
	parts = [f"{table}.`{field}` in ({conns})"]
	if meta.has_field("property"):  # raised for a house before it has an account (a new connection request)
		parts.append(f"(ifnull({table}.`{field}`, '') = '' and {table}.property in ({props}))")
	if meta.has_field("society"):  # with no account, and of a society where the user isn't limited
		parts.append(f"(ifnull({table}.`{field}`, '') = '' and {table}.society not in ({', '.join(frappe.db.escape(s) for s in limits)}))")
	return "(" + " or ".join(parts) + ")"


def _place_of(doc):
	"""(society, block, known) of the house a record belongs to."""
	if doc.doctype == "Property":
		return doc.get("society"), doc.get("block"), True
	field = BLOCK_FIELDS[doc.doctype]
	prop = doc.get("property") if doc.doctype == "Connection" else None
	if doc.doctype != "Connection":
		conn = doc.get(field)
		prop = frappe.db.get_value("Connection", conn, "property") if conn else doc.get("property")
	if not prop:
		return doc.get("society"), None, False
	society, block = frappe.db.get_value("Property", prop, ["society", "block"]) or (doc.get("society"), None)
	return society, block, True


def block_permission(doc, ptype=None, user=None, **kwargs):
	"""has_permission for the DocTypes in BLOCK_FIELDS: a record of another block is closed to a user limited to some blocks,
	to read and to save. A new record with its account not yet chosen is let through; it is checked when it is saved with one."""
	limits = block_limits(user)
	if not limits or not doc or isinstance(doc, str) or doc.doctype not in BLOCK_FIELDS:
		return True
	society, block, known = _place_of(doc)
	if society not in limits:
		return True
	if not known:
		return bool(doc.is_new())
	return block in limits[society]


def connection_allowed(connection, user=None) -> bool:
	"""False when the account is in a block the user is limited away from."""
	limits = block_limits(user)
	if not limits or not connection:
		return True
	prop = frappe.db.get_value("Connection", connection, "property")
	society, block = (frappe.db.get_value("Property", prop, ["society", "block"]) if prop else None) or (frappe.db.get_value("Connection", connection, "society"), None)
	return society not in limits or block in limits[society]


def allowed_connections(connections, user=None):
	"""Those of the accounts given that the user may see (all of them for a user who isn't limited)."""
	limits = block_limits(user)
	names = [c for c in connections if c]
	if not limits or not names:
		return set(names)
	rows = frappe.db.sql("""select c.name, c.society, p.block from `tabConnection` c left join `tabProperty` p on p.name = c.property
	                        where c.name in %s""", (names,), as_dict=True)
	return {r.name for r in rows if r.society not in limits or r.block in limits[r.society]}


def check_connection(connection, user=None):
	if not connection_allowed(connection, user):
		raise frappe.PermissionError(_("Account {0} isn't in your blocks.").format(connection))


# ---------------------------------------------------------------- personal data (FS-ACC-11)
PERSONAL_FIELDS = ("mobile_no", "phone", "id_number", "cnic")


def sees_personal(user=None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return 1 in frappe.get_meta("Consumer").get_permlevel_access("read", user=user)


def mask(value) -> str | None:
	"""35202-1234567-1 → 35202-*******-1; 0300-1234567 → 0300-***4567."""
	if not value:
		return value
	s = str(value)
	digits = [i for i, ch in enumerate(s) if ch.isdigit()]
	if len(digits) <= 4:
		return "*" * len(s)
	keep = set(digits[:4] + digits[-3:]) if len(digits) > 10 else set(digits[-4:])
	return "".join(ch if (not ch.isdigit() or i in keep) else "*" for i, ch in enumerate(s))


def mask_rows(rows, user=None):
	"""Mask personal fields in report rows (dicts) for users who don't see them."""
	if sees_personal(user):
		return rows
	for r in rows or []:
		if isinstance(r, dict):
			for k in PERSONAL_FIELDS:
				if r.get(k):
					r[k] = mask(r[k])
	return rows


# ---------------------------------------------------------------- approval inbox (FS-ACC-06)
def _pending(doctype):
	if not frappe.db.table_exists(doctype) or not frappe.get_meta(doctype).has_field("workflow_state"):
		return []
	if not frappe.has_permission(doctype, "read"):  # v1.7: what a user can't read they can't approve (an error before, for an Accounts Officer)
		return []
	fields = ["name", "modified", "owner"] + [f for f in ("society", "requested_by", "requested_on") if frappe.get_meta(doctype).has_field(f)]
	title = frappe.get_meta(doctype).title_field
	if title:
		fields.append(title)
	return [(doctype, r, title) for r in frappe.get_list(doctype, filters={"workflow_state": "Pending Approval", "docstatus": 0}, fields=fields,
	                                                      order_by="modified asc", limit=500)]


@frappe.whitelist()
def inbox():
	"""What the user can approve now: pending documents of the societies they work in where Approve is open to them."""
	from frappe.model.workflow import get_transitions  # noqa: PLC0415

	out = []
	for dt in APPROVAL_DOCTYPES:
		for doctype, r, title in _pending(dt):
			doc = frappe.get_doc(doctype, r.name)
			actions = sorted({t.action for t in get_transitions(doc)} & {"Approve", "Reject"})
			if "Approve" not in actions or (r.get("requested_by") or r.owner) == frappe.session.user:
				continue
			from utility_billing.utility_billing import approval  # noqa: PLC0415

			turn = approval.level_state(doc)
			if turn["in_turn"] and (turn["next_role"] not in frappe.get_roles() or frappe.session.user in {d["user"] for d in turn["done"]}):
				continue  # approvals in turn: not this user's level yet (or already approved by them)
			since = r.get("requested_on") or r.modified
			out.append({"doctype": doctype, "name": r.name, "title": r.get(title) if title else r.name, "society": r.get("society"),
			            "requested_by": r.get("requested_by") or r.owner, "since": str(since), "days": date_diff(nowdate(), getdate(since)), "actions": actions})
	return sorted(out, key=lambda x: -x["days"])


@frappe.whitelist(methods=["POST"])
def bulk(items: str, action: str, reason: str | None = None):
	"""Approve or reject (return to the maker) several documents at once; each is checked on its own and a refusal doesn't stop the rest."""
	from frappe.model.workflow import apply_workflow  # noqa: PLC0415

	from utility_billing.utility_billing import approval  # noqa: PLC0415

	if action not in ("Approve", "Reject"):
		frappe.throw(_("Choose Approve or Reject."))
	if action == "Reject" and len((reason or "").strip()) < 5:
		frappe.throw(_("Give the reason for rejecting (it goes back to whoever made it)."))
	done, failed = [], []
	for it in frappe.parse_json(items) or []:
		frappe.db.savepoint("bulk_item")
		try:
			doc = frappe.get_doc(it["doctype"], it["name"])
			if action == "Reject":
				approval.set_rejection_reason(doc.doctype, doc.name, reason)
				doc.reload()
			if action == "Approve":
				approval.approve(doc)  # at the next level when the society approves in turn
			else:
				apply_workflow(doc, action)
			done.append(it["name"])
		except Exception as e:  # each document stands alone
			frappe.db.rollback(save_point="bulk_item")
			failed.append({"name": it.get("name"), "error": frappe.utils.strip_html(str(e))[:200]})
			frappe.clear_messages()
	return {"done": done, "failed": failed}


# ---------------------------------------------------------------- reminders and escalation (FS-ACC-07)
def staff_with_role(role, society=None) -> list[str]:
	"""Enabled users with a role who may work in a society (not limited to other societies)."""
	from utility_billing.utility_billing import approval  # noqa: PLC0415

	out = []
	for u in approval.users_with_role(role):
		mine = societies_of(u)
		if (not society or mine is None or society in mine) and cint(frappe.db.get_value("User", u, "enabled")):
			out.append(u)
	return out


def _notify(users, doc, subject):
	for u in users:
		if frappe.db.exists("Notification Log", {"for_user": u, "document_type": doc.doctype, "document_name": doc.name, "subject": subject}):
			continue
		frappe.get_doc({"doctype": "Notification Log", "for_user": u, "type": "Alert", "document_type": doc.doctype, "document_name": doc.name,
		                "subject": subject, "from_user": "Administrator"}).insert(ignore_permissions=True)


def remind_and_escalate(as_of=None):
	"""Daily: remind the approvers of items waiting longer than the society's reminder days, and tell the escalation role after more days."""
	from utility_billing.utility_billing import approval  # noqa: PLC0415

	as_of = getdate(as_of or nowdate())
	counts = {"reminded": 0, "escalated": 0}
	for dt in APPROVAL_DOCTYPES:
		if not frappe.db.table_exists(dt) or not frappe.get_meta(dt).has_field("workflow_state"):
			continue
		for name in frappe.get_all(dt, filters={"workflow_state": "Pending Approval", "docstatus": 0}, pluck="name"):
			doc = frappe.get_doc(dt, name)
			society = doc.get("society")
			soc = frappe.get_cached_doc("Society", society) if society else None
			since = getdate(doc.get("requested_on") or doc.modified)
			days = date_diff(as_of, since)
			remind, escalate = cint(soc.remind_after_days if soc else 2) or 2, cint(soc.escalate_after_days if soc else 5) or 5
			title = doc.get(frappe.get_meta(dt).title_field or "name") or doc.name
			if days >= escalate:
				role = (soc.escalate_to_role if soc else None) or "Management"
				_notify(approval.users_with_role(role), doc, _("Escalated: {0} {1} has waited {2} days for approval").format(_(dt), title, days))
				counts["escalated"] += 1
			elif days >= remind:
				roles = approval.required_roles(doc) or [approval.DEFAULT_APPROVER.get(dt, "General Manager")]
				_notify(approval.users_with_role(roles[0]), doc, _("Reminder: {0} {1} is waiting for your approval ({2} days)").format(_(dt), title, days))
				counts["reminded"] += 1
	return counts


# ---------------------------------------------------------------- delegation (FS-ACC-07)
def approver_roles() -> list[str]:
	"""The roles that approve something on any active workflow (lent during a delegation), as the Workflow screens say."""
	rows = frappe.db.sql("""select distinct t.allowed from `tabWorkflow Transition` t join `tabWorkflow` w on w.name = t.parent
	                       where w.is_active = 1 and t.action = 'Approve'""")
	return [r[0] for r in rows] or list(APPROVER_ROLES)


def roles_of(user):
	return set(frappe.get_roles(user))


def start_delegation(d):
	lend = [r for r in approver_roles() if r in roles_of(d.delegator) and r not in roles_of(d.delegate)]
	user = frappe.get_doc("User", d.delegate)
	for r in lend:
		user.append("roles", {"role": r})
	user.flags.ignore_permissions = True
	user.save()
	d.db_set({"status": "Active", "roles_lent": json.dumps(lend)})


def end_delegation(d, status="Ended"):
	lent = json.loads(d.roles_lent or "[]")
	if lent:
		user = frappe.get_doc("User", d.delegate)
		keep = [r for r in user.roles if r.role not in lent or other_delegation_lends(d, r.role)]
		user.set("roles", keep)
		user.flags.ignore_permissions = True
		user.save()
	d.db_set({"status": status})


def other_delegation_lends(d, role):
	for o in frappe.get_all("Approval Delegation", filters={"delegate": d.delegate, "status": "Active", "name": ["!=", d.name]}, fields=["roles_lent"]):
		if role in json.loads(o.roles_lent or "[]"):
			return True
	return False


def run_delegations(as_of=None):
	"""Daily: start the delegations whose first day has come and end those past their last day."""
	as_of = getdate(as_of or nowdate())
	for name in frappe.get_all("Approval Delegation", filters={"status": "Scheduled", "from_date": ["<=", as_of], "to_date": [">=", as_of]}, pluck="name"):
		start_delegation(frappe.get_doc("Approval Delegation", name))
	for name in frappe.get_all("Approval Delegation", filters={"status": "Active", "to_date": ["<", as_of]}, pluck="name"):
		end_delegation(frappe.get_doc("Approval Delegation", name))


@frappe.whitelist(methods=["POST"])
def cancel_delegation(name: str):
	d = frappe.get_doc("Approval Delegation", name)
	d.check_permission("write")
	if d.status == "Active":
		end_delegation(d, "Cancelled")
	elif d.status == "Scheduled":
		d.db_set("status", "Cancelled")
	return d.status


def daily():
	remind_and_escalate()
	run_delegations()
