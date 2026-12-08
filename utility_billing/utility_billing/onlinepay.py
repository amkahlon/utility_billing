# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Online payment from the resident app and the portal (v1.6; Customer Services spec PAY-01 to 10).

A society offers card and wallet payment through its own merchant accounts (Payment Gateway); the money goes straight to the
society and never through SoftVerx (PAY-03). A resident's try at paying is an Online Payment:

1. `start` works out the amount (the amount due, or another amount where the society allows it), the convenience fee shown before
   confirming (PAY-08), and where to send the resident: the provider's own page, where the card is typed (PAY-04).
2. The provider confirms straight to UMS (`confirm`, through api/pay_v1.notify). Only then a receipt posts, as for any channel
   payment (PAY-05, 06). The provider's reference is the receipt's transaction ID, so a confirmation that comes twice posts once
   (PAY-07). A failed, cancelled or expired try leaves the bill unpaid and tells the resident why in plain words.
3. A confirmed payment that can't be posted to the account (it closed meanwhile, the amount differs) is never lost: it becomes a
   Suspense Payment for the accounts office (status Held).
4. `refund` asks the provider and reverses the receipt with a reason (PAY-10).

Providers are small adapters below. **Sandbox** is a stand-in payment page on this site, for tests and demos. The card gateway,
Easypaisa and JazzCash adapters keep each provider's field names in one LAYOUT; **confirm each layout against the provider's own
sandbox when a society's merchant account arrives**, as for 1Link and Kuickpay (api/channels.py). Nothing else changes then.
"""

import hashlib
import hmac
import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, cstr, flt, fmt_money, get_datetime, get_url, now_datetime, nowdate

STARTED, PAID, FAILED, CANCELLED, EXPIRED, HELD, REFUNDED = "Started", "Paid", "Failed", "Cancelled", "Expired", "Held", "Refunded"
OPEN_MINUTES = 30
CARD, EASYPAISA, JAZZCASH = "Card", "Easypaisa", "JazzCash"
METHOD_FIELDS = {CARD: "offer_card", EASYPAISA: "offer_easypaisa", JAZZCASH: "offer_jazzcash"}
RECEIPT_MODE = {CARD: "Card", EASYPAISA: "Wallet", JAZZCASH: "Wallet"}
ADDED_FEE = "The resident, as a convenience fee"
RESULT_PAID, RESULT_FAILED, RESULT_CANCELLED, RESULT_PENDING = "paid", "failed", "cancelled", "pending"
WHY = {RESULT_FAILED: "The payment did not go through. No money was taken for this bill; it is still unpaid.",
       RESULT_CANCELLED: "The payment was cancelled. The bill is still unpaid.",
       EXPIRED: "The payment was not completed in time. The bill is still unpaid; start again when you are ready."}


class BadSignature(frappe.PermissionError):
	http_status_code = 403


# ---------------------------------------------------------------- providers
def _secret(gw) -> str:
	return gw.get_password("secret_key", raise_exception=False) or ""


def sign(secret: str, fields: dict, skip=("signature",)) -> str:
	"""HMAC-SHA256 over the fields in name order, as name=value joined by &."""
	text = "&".join(f"{k}={cstr(fields[k])}" for k in sorted(fields) if k not in skip and fields[k] not in (None, ""))
	return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


class Provider:
	name = ""
	methods: tuple = ()

	def start(self, gw, pay) -> dict:
		raise NotImplementedError

	def read(self, gw, data) -> dict:
		"""{payment, provider_ref, amount, result, message} from a confirmation, or BadSignature."""
		raise NotImplementedError

	def refund(self, gw, pay) -> str | None:
		"""The provider's refund reference, or None when the refund is made in the provider's merchant portal."""
		return None


class Sandbox(Provider):
	"""A stand-in on this site: the page /pay-sandbox shows the amount with Pay, Fail and Cancel. It signs its confirmation with
	the gateway's secret key exactly as a provider would."""

	name = "Sandbox"
	methods = (CARD, EASYPAISA, JAZZCASH)

	def token(self, gw, payment) -> str:
		return hmac.new(_secret(gw).encode(), f"page|{payment}".encode(), hashlib.sha256).hexdigest()[:32]

	def start(self, gw, pay):
		return {"url": get_url(f"/pay-sandbox?p={pay.name}&t={self.token(gw, pay.name)}"), "http": "GET", "fields": {}}

	def confirmation(self, gw, pay, result, amount=None, ref=None) -> dict:
		data = {"order": pay.name, "reference": ref or f"SBX-{pay.name}", "amount": f"{flt(pay.total if amount is None else amount):.2f}", "status": result}
		data["signature"] = sign(_secret(gw), data)
		return data

	def read(self, gw, data):
		if not _secret(gw) or not hmac.compare_digest(cstr(data.get("signature")), sign(_secret(gw), data)):
			raise BadSignature(_("The confirmation's signature is wrong."))
		return {"payment": cstr(data.get("order")), "provider_ref": cstr(data.get("reference")), "amount": flt(data.get("amount")),
		        "result": data.get("status") if data.get("status") in (RESULT_PAID, RESULT_FAILED, RESULT_CANCELLED) else RESULT_PENDING,
		        "message": cstr(data.get("message"))[:200]}

	def refund(self, gw, pay):
		return f"SBX-RF-{pay.name}"


class SignedForm(Provider):
	"""A provider whose page takes a signed form and which confirms with a signed message. LAYOUT names its fields.
	amount_unit is 100 where the provider counts in paisa."""

	LAYOUT: dict = {}

	def _hash(self, gw, fields):
		L = self.LAYOUT
		return sign(_secret(gw), fields, skip=(L["hash"],))

	def start(self, gw, pay):
		L = self.LAYOUT
		fields = {L["merchant"]: gw.merchant_id, L["order"]: pay.name, L["amount"]: self._amount_out(pay.total), L["return"]: notify_url(gw.name),
		          L["bill"]: pay.reference_no, **L.get("fixed", {}), **({L["method"]: L["methods"][pay.method]} if L.get("method") else {})}
		if L.get("password"):
			fields[L["password"]] = gw.get_password("merchant_password", raise_exception=False) or ""
		if L.get("expiry"):
			fields[L["expiry"]] = get_datetime(pay.expires_on).strftime("%Y%m%d%H%M%S")
		fields[L["hash"]] = self._hash(gw, fields)
		return {"url": gw.page_url, "http": "POST", "fields": fields}

	def _amount_out(self, amount):
		unit = self.LAYOUT.get("amount_unit", 1)
		return str(int(round(flt(amount) * unit))) if unit != 1 else f"{flt(amount):.2f}"

	def read(self, gw, data):
		L = self.LAYOUT
		if not _secret(gw) or not hmac.compare_digest(cstr(data.get(L["hash"])).lower(), self._hash(gw, data).lower()):
			raise BadSignature(_("The confirmation's signature is wrong."))
		code = cstr(data.get(L["result"])).strip()
		result = (RESULT_PAID if code in L["paid"] else RESULT_CANCELLED if code in L.get("cancelled", ()) else
		          RESULT_PENDING if code in L.get("pending", ()) else RESULT_FAILED)
		return {"payment": cstr(data.get(L["order"])), "provider_ref": cstr(data.get(L["ref"])), "amount": flt(data.get(L["amount"])) / L.get("amount_unit", 1),
		        "result": result, "message": cstr(data.get(L.get("message", "")))[:200]}


class CardGateway(SignedForm):
	name = "Card gateway"
	methods = (CARD,)
	LAYOUT = {"merchant": "merchant_id", "order": "order_id", "amount": "amount", "return": "callback_url", "bill": "description", "hash": "signature",
	          "ref": "transaction_id", "result": "status", "message": "message", "paid": ("PAID", "SUCCESS", "00"), "cancelled": ("CANCELLED",),
	          "pending": ("PENDING",), "fixed": {"currency": "PKR"}}


class Easypaisa(SignedForm):
	name = "Easypaisa"
	methods = (EASYPAISA,)
	LAYOUT = {"merchant": "storeId", "order": "orderRefNum", "amount": "amount", "return": "postBackURL", "bill": "billReference", "hash": "merchantHashedReq",
	          "ref": "transactionRefNumber", "result": "responseCode", "message": "responseDesc", "paid": ("0000",), "cancelled": ("0002",),
	          "pending": ("0001",), "expiry": "expiryDate", "fixed": {"paymentMethod": "MA_PAYMENT_METHOD"}}


class JazzCash(SignedForm):
	name = "JazzCash"
	methods = (JAZZCASH,)
	LAYOUT = {"merchant": "pp_MerchantID", "password": "pp_Password", "order": "pp_TxnRefNo", "amount": "pp_Amount", "amount_unit": 100,
	          "return": "pp_ReturnURL", "bill": "pp_BillReference", "hash": "pp_SecureHash", "ref": "pp_RetreivalReferenceNo", "result": "pp_ResponseCode",
	          "message": "pp_ResponseMessage", "paid": ("000",), "pending": ("124", "157"), "expiry": "pp_TxnExpiryDateTime",
	          "fixed": {"pp_Version": "1.1", "pp_TxnType": "MWALLET", "pp_Language": "EN", "pp_TxnCurrency": "PKR"}}

	def _hash(self, gw, fields):
		# JazzCash: the secret (integrity salt), then every pp_ value that isn't empty, in field-name order, joined by &
		secret = _secret(gw)
		values = [cstr(fields[k]) for k in sorted(fields) if k.startswith("pp_") and k != "pp_SecureHash" and fields[k] not in (None, "")]
		return hmac.new(secret.encode(), "&".join([secret, *values]).encode(), hashlib.sha256).hexdigest()


PROVIDERS = {p.name: p for p in (Sandbox(), CardGateway(), Easypaisa(), JazzCash())}


def provider_of(name) -> Provider:
	return PROVIDERS[name]


def notify_url(gateway) -> str:
	return get_url(f"/api/method/utility_billing.api.pay_v1.notify?gateway={gateway}")


# ---------------------------------------------------------------- the relay page (v1.6.1)
# A phone app opens the payment in an in-app browser tab, which can open an address but can't send a form. The card gateway, Easypaisa
# and JazzCash take a form. So every try also gets one address to open (`open_url`): the provider's own page where a plain address
# does (Sandbox), otherwise /pay-go on this site, which shows the society's name and logo and sends the provider's form by itself.
# Its key is made for that one payment and works only while the payment is open (OPEN_MINUTES at most). It is never the resident's
# sign-in token, so no sign-in token is ever in an address or a server log. The page shows nothing the resident's own app didn't get
# from pay_start.
def go_key(gw, payment) -> str:
	from frappe.utils.password import get_encryption_key  # noqa: PLC0415

	secret = f"ums-pay-go:{get_encryption_key()}:{_secret(gw)}"
	return hmac.new(secret.encode(), f"go|{gw.name}|{payment}".encode(), hashlib.sha256).hexdigest()[:40]


def open_url(gw, pay, go) -> str:
	if go["http"] != "POST":
		return go["url"]
	return get_url(f"/pay-go?p={pay.name}&k={go_key(gw, pay.name)}")


def relay(payment, key) -> dict | None:
	"""What /pay-go sends on: {url, fields, society, method, total} for a payment that is still open and whose key is right."""
	pay = frappe.db.get_value("Online Payment", cstr(payment), ["name", "gateway", "status", "society", "method", "total", "expires_on", "reference_no"],
	                          as_dict=True)
	if not pay or pay.status != STARTED or (pay.expires_on and get_datetime(pay.expires_on) < now_datetime()):
		return None
	gw = frappe.get_doc("Payment Gateway", pay.gateway)
	if not hmac.compare_digest(cstr(key), go_key(gw, pay.name)):
		return None
	go = provider_of(gw.provider).start(gw, frappe.get_doc("Online Payment", pay.name))
	if go["http"] != "POST":
		return None
	return {"url": go["url"], "fields": go["fields"], "society": pay.society, "method": pay.method, "total": flt(pay.total),
	        "reference_no": pay.reference_no, "test": gw.environment != "Live"}


# ---------------------------------------------------------------- what a society offers (PAY-01, 02, 08)
def is_on(society) -> bool:
	return bool(society) and bool(cint(frappe.get_cached_value("Society", society, "enable_online_payment")))


def gateways(society) -> dict:
	"""{method: Payment Gateway doc} of the society's gateways in use."""
	if not is_on(society):
		return {}
	out = {}
	for name in frappe.get_all("Payment Gateway", filters={"society": society, "enabled": 1}, order_by="creation", pluck="name"):
		gw = frappe.get_cached_doc("Payment Gateway", name)
		for method, field in METHOD_FIELDS.items():
			if cint(gw.get(field)):
				out.setdefault(method, gw)
	return out


def fee_for(gw, amount) -> float:
	if gw.fee_handling != ADDED_FEE:
		return 0.0
	fee = flt(amount) * flt(gw.fee_percent) / 100 + flt(gw.fee_fixed)
	if flt(gw.fee_cap) > 0:
		fee = min(fee, flt(gw.fee_cap))
	return flt(fee, 2)


def options(society, amount_due) -> dict:
	# v1.7: only the amount due is taken; the two keys stay for apps made before it
	return {"on": bool(gateways(society)), "amount_due": flt(amount_due, 2), "other_amount": False, "minimum": 0.0,
	        "methods": [{"method": m, "fee": fee_for(gw, amount_due), "fee_added": gw.fee_handling == ADDED_FEE, "fee_percent": flt(gw.fee_percent),
	                     "fee_fixed": flt(gw.fee_fixed), "fee_cap": flt(gw.fee_cap), "test": gw.environment != "Live"} for m, gw in gateways(society).items()]}


# ---------------------------------------------------------------- a try at paying
APP_RETURN = "umsresident://payment"  # v1.7.9, D16: the only link a payment page sends the phone back to (never an open redirect)


def app_return_of(value) -> str | None:
	value = cstr(value).strip()
	return APP_RETURN if value == APP_RETURN or value.startswith(APP_RETURN + "/") else None


def back_link(pay) -> str | None:
	"""Where the payment page sends the phone once the payment has ended: the app's own link with the payment's name, or None
	(older apps and the web portal: the page stays as it was)."""
	return f"{APP_RETURN}/{pay.name}" if pay.get("app_return") == APP_RETURN else None


def start(resident, society, reference_no, bill, amount_due, method, amount=None, source="App", down_payment=0, app_return=None):
	"""Open an Online Payment and say where to send the resident. `reference_no` is the account's reference number, or a billing
	account's number; the caller has checked it is the resident's. The amount is the amount due, or the down payment of an
	installment plan that waits for it."""
	gw = gateways(society).get(method)
	if not gw:
		frappe.throw(_("{0} isn't offered for this society.").format(_(method or "This method")))
	amount_due = flt(amount_due, 2)
	amount = amount_due if amount in (None, "") else flt(amount, 2)
	if amount != amount_due and not (flt(down_payment) > 0 and amount == flt(down_payment, 2)):  # v1.7: full payment only (user, 2026-12-06)
		frappe.throw(_("Pay the amount due, {0}.").format(fmt_money(amount_due, currency="PKR")))
	if amount <= 0:
		frappe.throw(_("Nothing is due on this bill."))
	from utility_billing.utility_billing import account, billaccounts  # noqa: PLC0415

	connection = account.connection_of(reference_no)
	ba = None if connection else billaccounts.account_of(reference_no)
	if not connection and not ba:
		frappe.throw(_("No account with reference number {0}.").format(reference_no))
	# an earlier try of the same person on the same account, never taken to the end, is closed: one open try at a time
	for old in frappe.get_all("Online Payment", filters={"resident": resident, "reference_no": reference_no, "status": STARTED}, pluck="name"):
		frappe.db.set_value("Online Payment", old, {"status": CANCELLED, "message": _("Replaced by a newer try.")})
	fee = fee_for(gw, amount)
	now = now_datetime()
	pay = frappe.get_doc({"doctype": "Online Payment", "status": STARTED, "society": society, "reference_no": reference_no, "connection": connection,
	                      "billing_account": ba, "bill": bill, "resident": resident, "source": source if source in ("App", "Portal") else "App",
	                      "method": method, "gateway": gw.name, "amount": amount, "fee": fee, "total": flt(amount + fee, 2), "started_on": now,
	                      "expires_on": add_to_date(now, minutes=OPEN_MINUTES), "app_return": app_return_of(app_return)})
	pay.insert(ignore_permissions=True)
	go = provider_of(gw.provider).start(gw, pay)
	return {**view(pay), "expires_on": str(pay.expires_on),
	        "url": go["url"], "http": go["http"], "fields": go["fields"], "test": gw.environment != "Live",
	        "open_url": open_url(gw, pay, go)}  # v1.6.1: one address to open, whatever the provider takes


def view(pay) -> dict:
	"""What the app shows of a try (PAY-05, 07): 'in process' until the provider has spoken."""
	return {"payment": pay.name, "status": pay.status, "in_process": pay.status == STARTED, "paid": pay.status in (PAID, HELD),
	        "amount": flt(pay.amount), "fee": flt(pay.fee), "total": flt(pay.total), "method": pay.method, "reference_no": pay.reference_no,
	        "bill": pay.bill, "receipt": pay.receipt, "started_on": str(pay.started_on or ""), "message": (
		        # a held payment's own message is the office's note of why; the resident reads only that the money came
		        _("Payment received. The office is recording it on your account.") if pay.status == HELD else pay.message or (
		        _("Payment in process. The bill shows as paid once the bank confirms.") if pay.status == STARTED else None))}


def _tell(pay, text):
	if not pay.resident:
		return
	from utility_billing.utility_billing import resident_notices  # noqa: PLC0415

	resident_notices.notice(pay.resident, "payment.failed", None, text, reference=("Online Payment", pay.name), society=pay.society,
	                        connection=pay.connection)


def _post_receipt(pay, provider_ref):
	r = frappe.get_doc({"doctype": "Payment Receipt", "reference_no": pay.reference_no, "payment_channel": "Bank / Channel", "payment_date": nowdate(),
	                    "amount": flt(pay.amount), "mode": RECEIPT_MODE[pay.method], "channel_txn_id": provider_ref,
	                    "remarks": _("Paid online by {0} ({1})").format(pay.method, pay.name)})
	r.flags.api_client = "Online payment"  # no desk user: the provider's signed confirmation is the authority
	r.flags.ignore_permissions = True
	r.flags.money_taken = True  # v1.7: the provider has charged it; a charge added since the payment was opened can't refuse it
	r.insert()
	r.submit()
	return r


def confirm(gateway, data) -> dict:
	"""A provider's confirmation (PAY-05 to 07). Safe to receive any number of times."""
	if not frappe.db.exists("Payment Gateway", gateway):
		raise BadSignature(_("Unknown gateway."))
	gw = frappe.get_doc("Payment Gateway", gateway)
	got = provider_of(gw.provider).read(gw, data)
	name = frappe.db.get_value("Online Payment", {"name": got["payment"], "gateway": gw.name}, "name", for_update=True)
	if not name:
		frappe.throw(_("No such payment for this gateway."), frappe.DoesNotExistError)
	pay = frappe.get_doc("Online Payment", name)
	if pay.status in (PAID, HELD, REFUNDED):
		return {"payment": pay.name, "status": pay.status, "repeat": True}
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		if got["result"] == RESULT_PAID:
			_paid(pay, got)
		elif got["result"] in (RESULT_FAILED, RESULT_CANCELLED) and pay.status in (STARTED, EXPIRED):
			pay.db_set({"status": FAILED if got["result"] == RESULT_FAILED else CANCELLED, "provider_ref": got["provider_ref"] or None,
			            "confirmed_on": now_datetime(), "message": _(WHY[got["result"]])})
			_tell(pay, _(WHY[got["result"]]))
	finally:
		frappe.set_user(user)
	return {"payment": pay.name, "status": pay.status}


def _paid(pay, got):
	from utility_billing.utility_billing import settlement  # noqa: PLC0415

	ref = got["provider_ref"] or f"{pay.gateway}-{pay.name}"
	earlier = frappe.db.get_value("Payment Receipt", {"channel_txn_id": ref}, "name")
	if earlier:  # the same reference already made a receipt (PAY-07)
		pay.db_set({"status": PAID, "receipt": earlier, "provider_ref": ref, "confirmed_on": now_datetime(), "message": None})
		return
	reason = None
	if abs(flt(got["amount"]) - flt(pay.total)) > 0.009:
		reason = _("The provider confirmed {0}; {1} was asked for.").format(fmt_money(got["amount"], currency="PKR"), fmt_money(pay.total, currency="PKR"))
	else:
		frappe.db.savepoint("online_receipt")
		try:
			r = _post_receipt(pay, ref)
			pay.db_set({"status": PAID, "receipt": r.name, "provider_ref": ref, "confirmed_on": now_datetime(), "message": None})
			return
		except frappe.ValidationError as e:
			frappe.db.rollback(save_point="online_receipt")
			frappe.clear_messages()
			reason = cstr(e)[:300]
	# the money arrived but can't be put on the account: held for the accounts office, never dropped
	sus = settlement.new_suspense(pay.society, flt(got["amount"]) or flt(pay.total), nowdate(), RECEIPT_MODE[pay.method], ref,
	                              reference_text=_("{0}, online payment {1}: {2}").format(pay.reference_no, pay.name, reason)[:140])
	pay.db_set({"status": HELD, "suspense": sus.name, "provider_ref": ref, "confirmed_on": now_datetime(), "message": reason})


def expire(now=None):
	"""Tries nobody finished (PAY-07). A provider's late confirmation still counts: `confirm` posts it."""
	for name in frappe.get_all("Online Payment", filters={"status": STARTED, "expires_on": ["<", now or now_datetime()]}, pluck="name", limit=500):
		pay = frappe.get_doc("Online Payment", name)
		pay.db_set({"status": EXPIRED, "message": _(WHY[EXPIRED])})
		_tell(pay, _(WHY[EXPIRED]))


# ---------------------------------------------------------------- refund (PAY-10)
@frappe.whitelist()
def refund(payment: str, reason_code: str, remarks: str, done_in_portal: int | str = 0):
	"""Refund a paid online payment through its provider and reverse its receipt."""
	from utility_billing.utility_billing import account, rights  # noqa: PLC0415

	if not rights.can("payments.reverse"):
		raise frappe.PermissionError(_("Only a Billing Manager can refund an online payment."))
	pay = frappe.get_doc("Online Payment", payment)
	frappe.has_permission("Online Payment", "read", pay, throw=True)
	if pay.status != PAID or not pay.receipt:
		frappe.throw(_("Only a paid online payment is refunded here."))
	if not cstr(remarks).strip():
		frappe.throw(_("Explain the refund."))
	account.check_reason(reason_code, "Payment Reversal")
	gw = frappe.get_doc("Payment Gateway", pay.gateway)
	ref = provider_of(gw.provider).refund(gw, pay)
	if not ref and not cint(done_in_portal):
		frappe.throw(_("{0} refunds are made in the provider's merchant portal. Refund {1} there, then tick 'Refunded in the provider's portal' here.").format(
			_(gw.provider), pay.provider_ref))
	doc = frappe.get_doc("Payment Receipt", pay.receipt)
	doc.flags.reversal = {"reason_code": reason_code, "remarks": cstr(remarks).strip()}
	doc.flags.ignore_permissions = True
	doc.cancel()
	pay.db_set({"status": REFUNDED, "refund_ref": ref or _("In the provider's portal"), "refund_reason": reason_code, "refund_remarks": cstr(remarks).strip(),
	            "refunded_by": frappe.session.user, "refunded_on": now_datetime()})
	_tell(pay, _("Your online payment of {0} was refunded. The bill is unpaid again.").format(fmt_money(pay.amount, currency="PKR")))
	return {"payment": pay.name, "status": pay.status, "refund_ref": pay.refund_ref}


def as_json(data) -> str:
	return json.dumps(data, default=str)
