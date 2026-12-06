# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Payment notifications from every digital channel (v1.6; user, 2026-12-05: "we should build APIs for all digital channels to
avoid manual operations").

1Link and Kuickpay ask before they take a payment (api/channels.py). The other channels tell afterwards: the acquiring bank for a
Raast or merchant QR payment, a wallet's merchant account, a bank for a transfer into the society's account. Each is an API Client
(channel Raast, Wallet or Bank) with the payment.write scope, and calls `payment_notification` as the money arrives.

The money has already been paid, so a notification is never turned away for a business reason:
- a reference number we know posts a receipt at once, for whatever amount was paid;
- anything else (an unknown reference, a closed account) becomes a Suspense Payment for the accounts office;
- a transaction ID seen before answers "duplicate" with what it became the first time.
`payment_status` answers what a transaction became. Confirm each bank's own message layout when it signs up: a small mapping in
front of this method is then all that is needed."""

import frappe
from frappe import _
from frappe.utils import cstr, flt, getdate, nowdate

from utility_billing.api import v1
from utility_billing.api.guard import check_society, endpoint, societies_of
from utility_billing.utility_billing import account, billaccounts, settlement

POSTED, HELD, DUPLICATE, NOT_FOUND = "posted", "held", "duplicate", "not_found"


def _society_of(client, society):
	allowed = societies_of(client)
	if society:
		check_society(client, society)
		return society
	if allowed and len(allowed) == 1:
		society = next(iter(allowed))
		check_society(client, society)
		return society
	frappe.throw(_("Send the society: this client serves more than one."))


def _earlier(txn):
	r = frappe.db.get_value("Payment Receipt", {"channel_txn_id": txn}, ["name", "docstatus"], as_dict=True)
	if r:
		return {"status": DUPLICATE, "receipt": r.name, "reversed": r.docstatus == 2}
	s = frappe.db.get_value("Suspense Payment", {"channel_txn_id": txn}, ["name", "status", "payment_receipt"], as_dict=True)
	if s:
		return {"status": DUPLICATE, "suspense": s.name, "receipt": s.payment_receipt}
	return None


@endpoint("payment.write", post_only=True,
          summary="A payment the channel has already received (Raast or merchant QR, a wallet, a bank transfer). Never refused for an unknown reference: "
          "such a payment is held in suspense. The transaction ID is recorded once.",
          params=[("transaction_id", "string", True, "The channel's own transaction ID (recorded once)."), ("amount", "number", True, "Amount received, in rupees."),
                  ("reference_no", "string", False, "The consumer reference number the payer gave (from the bill or its QR)."),
                  ("paid_on", "string", False, "Date paid, YYYY-MM-DD. Today when empty."), ("payer_name", "string", False, "Name on the payer's account."),
                  ("payer_account", "string", False, "The payer's account or wallet number, masked."), ("society", "string", False, "Needed when the client serves several societies.")],
          returns={"status": "posted", "receipt": "BNK-2026-00001", "reference_no": "1000000016", "amount": 23364.0},
          response_code=lambda r: r.get("status"))
def payment_notification(client, transaction_id, amount, reference_no=None, paid_on=None, payer_name=None, payer_account=None, society=None):
	txn = cstr(transaction_id).strip()
	amount = flt(amount, 2)
	if not txn or len(txn) > v1.TXN_MAX:
		frappe.throw(_("Send the channel's transaction ID (at most {0} characters).").format(v1.TXN_MAX))
	if amount <= 0:
		frappe.throw(_("The amount must be more than zero."))
	paid_on = getdate(paid_on) if paid_on else getdate(nowdate())
	if paid_on > getdate(nowdate()):
		frappe.throw(_("The payment date can't be in the future."))
	earlier = _earlier(txn)
	if earlier:
		return earlier
	mode = client.payment_mode or "Bank Transfer"
	ref = cstr(reference_no).strip()
	target = account.connection_of(ref) or billaccounts.account_of(ref) if ref else None
	target_society = None
	if target:
		target_society = frappe.db.get_value("Connection" if frappe.db.exists("Connection", target) else "Billing Account", target, "society")
		try:
			check_society(client, target_society)
		except frappe.PermissionError:
			target = None  # another society's account: not this client's to post to
	why = _("No account with reference {0}").format(ref or "-")
	if target:
		frappe.db.savepoint("notified_payment")
		try:
			r = frappe.get_doc({"doctype": "Payment Receipt", "reference_no": ref, "payment_channel": "Bank / Channel", "payment_date": str(paid_on),
			                    "amount": amount, "mode": mode, "channel_txn_id": txn,
			                    "remarks": _("Notified by {0}").format(client.name) + (f"; {cstr(payer_name)[:60]}" if payer_name else "")})
			r.flags.api_client = client.name
			r.flags.ignore_permissions = True
			r.flags.money_taken = True  # v1.7: the bank or wallet has already taken it
			r.insert()
			r.submit()
			return {"status": POSTED, "receipt": r.name, "reference_no": ref, "amount": amount,
			        "balance_after": flt(frappe.db.get_value("Payment Receipt", r.name, "balance_after"))}
		except frappe.ValidationError as e:
			frappe.db.rollback(save_point="notified_payment")
			frappe.clear_messages()
			why = cstr(e)[:200]
	held_for = target_society if target else _society_of(client, society)
	text = "; ".join(x for x in (ref and _("Reference {0}").format(ref), cstr(payer_name)[:60], cstr(payer_account)[:30], why) if x)[:140]
	s = settlement.new_suspense(held_for, amount, str(paid_on), mode, txn, reference_text=text)
	return {"status": HELD, "suspense": s.name, "reference_no": ref or None, "amount": amount, "reason": why}


@endpoint("payment.write", summary="What a notified transaction became: a receipt, a held (suspense) payment, or not found.",
          params=[("transaction_id", "string", True, "The channel's transaction ID.")],
          returns={"status": "posted", "receipt": "BNK-2026-00001"}, response_code=lambda r: r.get("status"))
def payment_status(client, transaction_id):
	found = _earlier(cstr(transaction_id).strip())
	if not found:
		return {"status": NOT_FOUND}
	doctype, name = ("Payment Receipt", found["receipt"]) if found.get("receipt") and not found.get("suspense") else ("Suspense Payment", found["suspense"])
	check_society(client, frappe.db.get_value(doctype, name, "society"))
	return dict(found, status=HELD if found.get("suspense") and not found.get("receipt") else POSTED)
