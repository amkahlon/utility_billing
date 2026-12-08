# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Bill print (FS-BIL-08, 16, 17; FS-RUN-08, 09; FS-CLT-03; FS-CFG-19).

Every bill carries a print snapshot: the society's branding, notices and bank details, the consumer
and connection details, the meter reading and the bill history, as they were when the bill was
calculated and again when it was posted. Printing reads only the snapshot and the bill's own stored
lines and totals, so a past bill reprints exactly as issued even after the society changes its logo,
notices or bank accounts, or the consumer's details change (FS-RUN-09).
"""

import base64
import contextlib
import io
import json
import mimetypes
import re
import urllib.parse

import frappe
from frappe import _
from frappe.utils import cint, flt, formatdate, getdate, now_datetime

SNAPSHOT_VERSION = 2  # 2: barcode, QR content and second language (bills with version 1 print as before)
DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 24
MAX_BILLS_PER_PDF = 500  # bulk print: larger runs are printed block by block or route by route
PDF_OPTIONS = {"page-size": "A4", "margin-top": "6mm", "margin-bottom": "6mm", "margin-left": "8mm",
               "margin-right": "8mm", "encoding": "UTF-8"}
MEASURED = ("Per Unit", "Per Area")  # lines printed as quantity x rate
TITLES = {"Electricity": "Electricity Bill", "Water": "Water Bill", "Gas": "Gas Bill"}


# ---------------------------------------------------------------- snapshot
def history_months(society) -> int:
	months = cint(society.get("bill_history_months"))
	return min(months, MAX_HISTORY_MONTHS) if months > 0 else DEFAULT_HISTORY_MONTHS


def bill_history(connection, month, months, until=None):
	"""The connection's earlier posted bills, newest first, each with what was paid against it: the
	payments received from its issue date up to the next bill's issue date (the last one up to
	`until`, this bill's issue date). Reversed payments don't count."""
	from utility_billing.utility_billing import runcache  # noqa: PLC0415

	# a bill run reads the history of a group of accounts together (the performance step); an account with fewer bills in the group's
	# window than asked for, and older ones behind it, is read on its own as before
	group = runcache.primed(connection)
	if group and (group.month != getdate(month) or group.months != months or (
			len(group.bills.get(connection, ())) < months and connection in group.older)):
		group = None
	if group:
		rows = group.bills.get(connection, [])[:months]
		payments = group.payments.get(connection, []) if rows else []
	else:
		rows = frappe.get_all(
			"Utility Bill",
			filters={"connection": connection, "docstatus": 1, "billing_month": ["<", getdate(month)]},
			fields=["billing_month", "issue_date", "units", "current_amount", "payable_within_due"],
			order_by="billing_month desc", limit=months,
		)
		payments = frappe.get_all(
			"Payment Receipt", filters={"connection": connection, "docstatus": 1},
			fields=["payment_date", "amount"], order_by="payment_date",
		) if rows else []
	out, end = [], getdate(until) if until else None
	for r in rows:
		start = getdate(r.issue_date)
		paid = [p for p in payments if getdate(p.payment_date) >= start and (end is None or getdate(p.payment_date) < end)]
		out.append({"month": str(r.billing_month), "units": flt(r.units), "billed": flt(r.payable_within_due),
		            "current": flt(r.current_amount),
		            "paid_on": str(max(p.payment_date for p in paid)) if paid else None,
		            "paid": sum(flt(p.amount) for p in paid) if paid else None})
		end = start
	if len(out) < months:  # the months before the first bill here, as the previous system billed them (migration, increment 29)
		before = getdate(out[-1]["month"]) if out else getdate(month)
		legacy = [r for r in group.legacy.get(connection, []) if getdate(r.billing_month) < before][:months - len(out)] if group else frappe.get_all(
			"Legacy Bill", filters={"connection": connection, "billing_month": ["<", before]},
			fields=["billing_month", "units", "current_amount", "arrears", "bill_amount", "paid_on", "paid_amount"],
			order_by="billing_month desc", limit=months - len(out))
		for r in legacy:
			out.append({"month": str(r.billing_month), "units": flt(r.units),
			            "billed": flt(r.bill_amount) or flt(r.current_amount) + flt(r.arrears), "current": flt(r.current_amount),
			            "paid_on": str(r.paid_on) if r.paid_on else None, "paid": flt(r.paid_amount) if r.paid_on or flt(r.paid_amount) else None,
			            "legacy": 1})
	return out


def build_snapshot(bill) -> dict:
	"""Snapshot for a bill (a Utility Bill document or the dict build_bill returns)."""
	g = bill.get
	society = frappe.get_cached_doc("Society", g("society"))
	from utility_billing.utility_billing import runcache  # noqa: PLC0415

	group = runcache.primed(g("connection"))  # a bill run reads its accounts and their consumers a group at a time (the performance step)
	conn = group.connections[g("connection")] if group else frappe.get_cached_doc("Connection", g("connection"))

	prop_fields = ["property_no", "block", "sector", "area", "area_unit"]
	props = runcache.bulk(("snapshot properties", g("society")), lambda: {  # a bill run reads them once (FS-RUN-07)
		p.name: p for p in frappe.get_all("Property", filters={"society": g("society")}, fields=["name", *prop_fields])})
	prop = (props.get(conn.property) if props is not None else None) or frappe.db.get_value("Property", conn.property, prop_fields,
	                                                                                        as_dict=True) or {}
	# the bill's own consumer: on a final bill the outgoing holder, not the account's holder now (increment 22)
	consumer = (group.consumers.get(g("consumer") or conn.consumer) if group else None) or frappe.db.get_value(
		"Consumer", g("consumer") or conn.consumer, ["consumer_name", "mobile_no", "address", "id_number", "tax_no", "tax_status"], as_dict=True) or {}
	reading_fields = ["meter", "previous_reading", "previous_reading_date", "present_reading", "reading_date", "multiplier",
	                  "consumption_type", "status", "photo", "export_photo", "net_metering", "previous_export_reading", "present_export_reading", "export_units"]
	cycle = runcache.tariff(("cycle", g("bill_run")), lambda: frappe.db.get_value("Bill Run", g("bill_run"), "reading_cycle")) \
		if g("bill_run") and runcache.active() else None
	run_readings = runcache.bulk(("snapshot readings", cycle), lambda: {
		r.name: r for r in frappe.get_all("Meter Reading", filters={"reading_cycle": cycle}, fields=["name", *reading_fields])}) if cycle else None
	reading = None
	if g("meter_reading"):
		reading = (run_readings or {}).get(g("meter_reading")) or frappe.db.get_value("Meter Reading", g("meter_reading"), reading_fields,
		                                                                              as_dict=True)
	category = frappe.get_cached_value("Consumer Category", g("consumer_category"), "category_name") if g("consumer_category") else ""
	return {
		"version": SNAPSHOT_VERSION,
		"captured_on": str(now_datetime()),
		"society": society_snapshot(society, g("issue_date")),
		"consumer": {"name": consumer.get("consumer_name") or g("consumer_name"), "mobile": consumer.get("mobile_no"),
		             "address": consumer.get("address"), "id_number": consumer.get("id_number"), "tax_no": consumer.get("tax_no"),
		             "tax_status": consumer.get("tax_status")},
		"connection": {
			"reference_no": conn.reference_no, "property_no": prop.get("property_no"), "block": prop.get("block"),
			"sector": prop.get("sector"), "area": flt(prop.get("area")), "area_unit": prop.get("area_unit"),
			"category": category, "sanctioned_load_kw": flt(conn.sanctioned_load_kw), "phase": conn.phase,
			"route": conn.route, "connection_date": str(conn.get("connection_date") or "") or None,
			# the previous system's account number, printed while the society still accepts old numbers on the issue date (increment 29)
			"legacy_account_no": conn.get("legacy_account_no") if conn.get("legacy_account_no") and conn.get("legacy_account_no") != conn.reference_no
			and legacy_accepted(g("society"), g("issue_date")) else None,
		},
		"reading": dict(reading, previous_reading_date=str(reading.previous_reading_date or ""),
		                reading_date=str(reading.reading_date or "")) if reading else None,
		"history": bill_history(g("connection"), g("billing_month"), history_months(society), g("issue_date")),
		# the society's approved Bill Template in force on the issue date (increment 27); none: the fixed layout
		"template": template_for(g),
		# the month's solar rebate notice, as approved with the pool (increment 28)
		"solar_notice": frappe.db.get_value("Solar Rebate Pool", g("solar_pool"), "notice") if g("solar_pool") else None,
	}


def legacy_accepted(society, on):
	from utility_billing.utility_billing import legacy  # noqa: PLC0415

	return legacy.accepted(society, on)


def template_for(g):
	"""The approved Bill Template a bill prints with (increment 27), looked up once per society, utility, category and date in a run."""
	from utility_billing.utility_billing import bill_designer, runcache  # noqa: PLC0415

	key = (g("society"), g("utility"), g("consumer_category"), str(g("issue_date")))
	find = lambda: bill_designer.choose_template(*key)  # noqa: E731
	return runcache.tariff(("bill template", *key), find) if runcache.active() else find()


def society_snapshot(society, on=None) -> dict:
	"""The society part of a print snapshot: branding in force on the issue date (FS-CLT-09), notices, banks and print switches."""
	from utility_billing.utility_billing import branding  # noqa: PLC0415

	brand = branding.effective(society, on)
	return {
		"name": society.society_name, "short_name": society.short_name, "address": society.address,
		"phone": society.phone, "email": society.email, "website": society.website,
		"office_hours": society.office_hours, "ntn": society.ntn, "strn": society.strn_vat,
		"logo": brand["logo"], "colour": brand["colour"],
		"letterhead": brand["letterhead"], "footer": brand["footer"],
		"signatory": branding.signatory(society, "Bill", on),  # FS-CLT-07
		"notices": [n.strip() for n in (society.bill_notices or "").splitlines() if n.strip()],
		"payment_instructions": society.payment_instructions,
		"banks": [{"bank": b.bank_name, "title": b.account_title, "account": b.account_number, "iban": b.iban,
		           "channel": b.biller_channel, "biller_code": b.biller_code}
		          for b in society.bank_accounts if b.print_on_bill],
		"office_copy": bool(cint(society.print_office_copy)),
		"group_subtotals": bool(cint(society.get("bill_group_subtotals"))),  # increment 30 (FS-BIL-18)
		"show_qr": bool(cint(society.show_qr_code)),
		# increment 21 (gap 12, FS-LOC): barcode and QR each on or off, what the QR holds, a second language
		"show_barcode": bool(cint(society.get("show_barcode"))),
		"show_meter_photo": bool(cint(society.get("show_meter_photo"))),  # user's request 2026-11-16
		"qr_content": society.get("qr_content") or "Reference number",
		"merchant_qr": society.get("merchant_qr") or None,  # increment 90: the bank or wallet QR the bill is printed with
		"resident_app": not _resident_app_refused(society.name),  # increment 91: the bill prints its app code
		"qr_link_template": society.get("qr_link_template"),
		"second_language": society.get("second_language") or None,
		"notices_second": [n.strip() for n in (society.get("bill_notices_second") or "").splitlines() if n.strip()],
		"payment_instructions_second": society.get("payment_instructions_second"),
	}


def snapshot_of(bill) -> dict:
	if bill.get("print_snapshot"):
		snap = bill.print_snapshot
		return json.loads(snap) if isinstance(snap, str) else snap
	return build_snapshot(bill)  # bills calculated before increment 6


# ---------------------------------------------------------------- rendering helpers
def money(v):
	v = flt(v)
	text = f"{abs(v):,.0f}"
	return f"-{text}" if v < 0 else text


def qty(v):
	v = flt(v)
	return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"


def rate(v):
	"""Whole rates as they are (70); others with at least 2 decimals (1.30, 1.305)."""
	v = flt(v)
	if not v:
		return ""
	if v == int(v):
		return f"{v:,.0f}"
	text = f"{v:,.4f}".rstrip("0")
	return text if len(text.split(".")[1]) >= 2 else text + "0"


def date(v):
	return formatdate(v) if v else ""


def percent(factor) -> str:
	"""A credit factor as a percentage with three decimals, trailing zeros dropped: 0.308921 → "30.892". Three decimals, not two,
	so that exports × the printed percentage gives the credit the bill shows (908 × 30.89% = 280.48 would round to 280; the
	credit is 908 × 126,089 ÷ 408,159 = 280.50 → 281)."""
	text = f"{flt(factor) * 100:.3f}".rstrip("0").rstrip(".")
	return text or "0"


def solar_steps(bill, reading=None) -> dict | None:
	"""How a solar consumer's credit and billed units were worked out, one line per step with its own sum, so the bill can be checked
	with a calculator (increment 77, user 2026-12-01: "units calculation for solar consumers should be more user friendly" and
	"reading should be in the same pattern/format ... just need more user friendly presentation of net metering credit"). The readings
	stay in the bill's reading table; these lines only explain the credit.

	{"rows": [{"label", "sum", "value", "strong"}], "footnote"}: labels are English keys for the bill's labeller; a step that is zero
	and changes nothing (credit brought forward, credit carried forward) is left out. None for a bill without net metering."""
	method = bill.get("nm_method")
	if not method:
		return None
	from utility_billing.utility_billing import netmeter  # noqa: PLC0415

	imp, exp = flt(bill.get("import_units")), flt(bill.get("export_units"))
	rows, footnote = [], ""
	if method == netmeter.BUYBACK:
		rows.append({"label": "Solar credit", "sum": _("{0} exported × Rs {1}").format(qty(exp), rate(bill.get("buyback_rate"))),
		             "value": f"Rs {money(bill.get('buyback_credit'))}", "strong": 1})
		return {"rows": rows, "footnote": footnote}
	credited, cin, out = flt(bill.get("credited_units")), flt(bill.get("units_carried_in")), flt(bill.get("units_carried_out"))
	if method == netmeter.POOL:
		pct = percent(bill.get("nm_credit_factor"))
		exact = exp * flt(bill.get("nm_credit_factor"))
		credit_sum = _("{0} exported × {1}%").format(qty(exp), pct)
		if credited == int(credited) and round(exact, 2) != credited:  # the share before rounding, so the rounding is seen
			credit_sum += " = " + f"{exact:,.1f}".rstrip("0").rstrip(".")
		pool = frappe.db.get_value("Solar Rebate Pool", bill.get("solar_pool"), ["pool_units", "residents_export_units"], as_dict=True) \
			if bill.get("solar_pool") else None
		if pool and flt(pool.residents_export_units):
			footnote = _("{0}% is this month's society rebate: the {1} units the DISCO did not bill the society, shared over the {2} units "
			             "all solar houses exported.").format(pct, qty(pool.pool_units), qty(pool.residents_export_units))
	else:
		credit_sum = _("all {0} exported").format(qty(exp))
	rows.append({"label": "Units credited", "sum": credit_sum, "value": qty(credited), "strong": 0})
	if cin:
		rows.append({"label": "Credit from your last bill", "sum": "", "value": f"+ {qty(cin)}", "strong": 0})
	credit = _("{0} credited").format(qty(credited)) if not cin else _("{0} credit").format(qty(credited + cin))
	billed_sum = _("{0} imported − {1}").format(qty(imp), credit) + (_(", not below 0") if credited + cin > imp else "")
	rows.append({"label": "Units billed", "sum": billed_sum, "value": qty(bill.get("units")), "strong": 1})
	if out:
		rows.append({"label": "Credit carried forward", "sum": f"{qty(credited + cin)} − {qty(imp)}", "value": qty(out), "strong": 1})
	return {"rows": rows, "footnote": footnote}


def month_name(v, short=False):
	return getdate(v).strftime("%b %Y" if short else "%B %Y") if v else ""


def qr_data_uri(text: str, error: str = "M") -> str:
	import pyqrcode

	return "data:image/png;base64," + pyqrcode.create(text, error=error).png_as_base64_str(scale=4, quiet_zone=2)


def logo_data_uri(file_url):
	"""Embed the logo, so the PDF engine never has to fetch it over HTTP."""
	if not file_url:
		return None
	name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not name:
		return None
	try:
		content = frappe.get_doc("File", name).get_content()
	except Exception:
		return None
	if isinstance(content, str):
		content = content.encode()
	mime = mimetypes.guess_type(file_url)[0] or "image/png"
	return f"data:{mime};base64,{base64.b64encode(content).decode()}"


def meter_photo_of(bill, snap, field="photo"):
	"""The reading's photo (field "photo": the total / import snap; "export_photo": a net meter's total export snap), scaled down
	and embedded (a phone photo of several MB would swell every bill PDF). Bills issued before the photo was kept in the snapshot
	take it from their reading."""
	reading = snap.get("reading") or {}
	if field == "export_photo" and not cint(reading.get("net_metering")):
		return None
	url = reading.get(field)
	if not url and field not in reading and bill.get("meter_reading"):
		url = frappe.db.get_value("Meter Reading", bill.meter_reading, field)
	return image_data_uri(url, max_px=480) if url else None


def image_data_uri(file_url, max_px=480):
	"""An attached image as a small JPEG data URI, or None if it can't be read."""
	import io  # noqa: PLC0415

	name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not name:
		return None
	try:
		content = frappe.get_doc("File", name).get_content()
		from PIL import Image, ImageOps  # noqa: PLC0415

		img = ImageOps.exif_transpose(Image.open(io.BytesIO(content if isinstance(content, bytes) else content.encode())))
		img.thumbnail((max_px, max_px))
		out = io.BytesIO()
		img.convert("RGB").save(out, "JPEG", quality=72, optimize=True)
	except Exception:  # noqa: BLE001 - a missing or broken photo leaves the bill without it
		return None
	return f"data:image/jpeg;base64,{base64.b64encode(out.getvalue()).decode()}"


def guard_cancelled_print(doc, method=None, *args, **kwargs):
	"""Before every print (all doctypes): a cancelled document can't be printed, except a bill superseded by a revised bill, which reprints
	as it was issued, marked SUPERSEDED (user's request, 2026-11-21). Print Settings > Allow Print for Cancelled is kept on so that
	Frappe's print view lets these through to this check (install.allow_superseded_bill_print)."""
	if doc.meta.is_submittable and doc.docstatus == 2 and not (doc.doctype == "Utility Bill" and doc.get("status") == "Superseded"):
		frappe.throw(_("Not allowed to print cancelled documents"), frappe.PermissionError)


def watermark_of(bill, duplicate):
	if bill.docstatus == 2:  # a version replaced by a revised bill is superseded, not cancelled (increment 37)
		return _("SUPERSEDED") if bill.get("status") == "Superseded" else _("CANCELLED")
	if bill.docstatus == 0:
		return _("DRAFT")
	return _("DUPLICATE") if duplicate else None


def qr_text(soc, bill, ref) -> str:
	"""What the QR code holds: the reference number, the society's payment link with the bill's values filled in, or the society's
	bank or wallet merchant QR with the bill's amount and reference number (increment 90; a printed bill carries the amount payable
	by the due date)."""
	if soc.get("qr_content") == "Bank or wallet merchant QR" and (soc.get("merchant_qr") or "").strip():
		from utility_billing.utility_billing import emvqr  # noqa: PLC0415

		return emvqr.for_bill(soc.get("merchant_qr"), flt(bill.payable_within_due), ref)
	template = (soc.get("qr_link_template") or "").strip()
	if soc.get("qr_content") != "Payment link" or not template:
		return ref
	values = {"{reference_no}": ref, "{amount}": f"{flt(bill.payable_within_due):.0f}", "{due_date}": str(bill.due_date or ""), "{bill}": bill.name}
	for k, v in values.items():
		template = template.replace(k, urllib.parse.quote(str(v), safe=""))
	return template


def _resident_app_refused(society):
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	return residents.module_refusal(society)


def app_signin_link(ref, code) -> str:
	"""The sign-in QR's content (v1.4.6): a link on this site, so a phone's own camera opens a page that says to use the app, and
	the app's scanner reads the reference and the code from it."""
	from urllib.parse import urlencode  # noqa: PLC0415

	return f"{frappe.utils.get_url()}/resident?{urlencode({'ref': ref, 'code': code})}"


def app_code_of(bill, soc=None) -> str | None:
	"""The house code for the resident app (increment 91, APP-02). Printed when the bill's snapshot says the society had the Resident
	App when the bill was made, so a reprint is the bill as issued (FS-RUN-09): a superseded bill keeps it, a bill made before keeps
	none, and switching the module off later changes no issued bill. A draft has none."""
	from utility_billing.utility_billing import residents  # noqa: PLC0415

	if not bill.get("name") or bill.get("docstatus") not in (1, 2):
		return None
	soc = soc if soc is not None else (snapshot_of(bill).get("society") or {})
	return residents.house_code(bill.name) if soc.get("resident_app") else None


def payable_on(bill, day=None) -> float:
	"""What a bill asks for on a day (QR-03): the amount by the due date, and after it the amount with the late payment surcharge."""
	from frappe.utils import getdate, nowdate  # noqa: PLC0415

	if bill.due_date and getdate(day or nowdate()) > getdate(bill.due_date) and flt(bill.payable_after_due):
		return flt(bill.payable_after_due)
	return flt(bill.payable_within_due)


def labeller(language):
	"""t("Due date") -> the English label, and the second language's beside it when the society prints one."""
	from markupsafe import Markup, escape  # noqa: PLC0415

	from utility_billing.utility_billing import bill_labels  # noqa: PLC0415

	code = bill_labels.LANG_CODE.get(language or "")

	def t(label):
		english = escape(_(label))
		other = bill_labels.second(label, language)
		if not other:
			return Markup(english)
		# left-to-right marks around the right-to-left words keep what follows (a date in brackets) in its place (found in the PDF check)
		return Markup(f'{english} ‎<span class="l2" dir="rtl" lang="{code}">{escape(other)}</span>‎')

	return t


LATIN_RUN = re.compile(r"[0-9A-Za-z][0-9A-Za-z.,:/+\-]*")


def rtl_text(text):
	"""Second-language text for the PDF: escaped, with each run of digits or Latin letters in a left-to-right span. wkhtmltopdf
	otherwise lays out a right-to-left line that mixes them too wide for its box (found in the PDF check, 2026-11-15)."""
	from markupsafe import Markup, escape  # noqa: PLC0415

	text, out, pos = str(text or ""), [], 0
	for m in LATIN_RUN.finditer(text):  # escape each piece on its own, so an entity such as &lt; is never split
		out.append(str(escape(text[pos:m.start()])))
		out.append(f'<span dir="ltr">{escape(m.group(0))}</span>')
		pos = m.end()
	out.append(str(escape(text[pos:])))
	return Markup("".join(out))


def charge_groups(lines) -> list:
	"""The bill's lines gathered under their charge groups, in the order the groups first appear, each with its subtotal
	(FS-BIL-18; the Valancia sample bill of 2026-11-19: electricity, society charges, government charges). A line of zero stays in
	its group, so a group can total zero."""
	groups = {}
	for l in lines:
		g = groups.setdefault(l["group"] or _("Other"), {"group": l["group"] or _("Other"), "lines": [], "total": 0.0})
		g["lines"].append(l)
		g["total"] += flt(l["amount_raw"])
	for g in groups.values():
		g["subtotal"] = money(g["total"])
	return list(groups.values())


@contextlib.contextmanager
def walk_print():
	"""Inside, bills are drawn for a run's bulk print: each shows its route and walk place."""
	before = frappe.flags.get("ub_walk_print")
	frappe.flags.ub_walk_print = True
	try:
		yield
	finally:
		frappe.flags.ub_walk_print = before


def walk_label(bill) -> str:
	if not bill.get("connection") or not frappe.db.exists("Connection", bill.connection):
		return ""
	from utility_billing.utility_billing import walk  # noqa: PLC0415

	w = walk.of(bill.connection)
	return w.label if w else ""


def bill_context(bill, duplicate=0) -> dict:
	snap = snapshot_of(bill)
	soc = snap["society"]
	lines = sorted(bill.lines, key=lambda l: (cint(l.line_order), l.idx))
	ref = snap["connection"].get("reference_no") or ""
	duplicate = cint(duplicate) if bill.docstatus == 1 else 0
	from utility_billing.utility_billing import barcode, bill_labels  # noqa: PLC0415

	language = soc.get("second_language")
	return {
		"bill": bill, "snap": snap, "soc": soc, "con": snap["connection"], "consumer": snap["consumer"],
		"reading": snap.get("reading"), "history": snap.get("history") or [],
		"lines": (shown := [{"label": l.label, "quantity": qty(l.quantity) if l.basis in MEASURED else "",
		                     "rate": rate(l.rate) if l.basis in MEASURED else "", "amount": money(l.amount), "note": l.note,
		                     "group": l.get("charge_group") or "", "amount_raw": flt(l.amount)}
		                    for l in lines]),
		"charge_groups": charge_groups(shown),  # FS-BIL-18: the lines under their groups, each with its total
		"title": _(TITLES.get(bill.utility, f"{bill.utility} Bill" if bill.utility else "Utility Bill")),
		"month": month_name(bill.billing_month), "issue_date": date(bill.issue_date), "due_date": date(bill.due_date),
		"logo": logo_data_uri(soc.get("logo")),
		"signatory": soc.get("signatory"), "signature": logo_data_uri((soc.get("signatory") or {}).get("signature")),
		"qr": qr_data_uri(qr_text(soc, bill, ref)) if soc.get("show_qr") and ref else None,
		"house_code": (code := app_code_of(bill, soc)),
		"app_qr": qr_data_uri(app_signin_link(ref, code), error="L") if code and ref else None,  # v1.4.6: one scan signs in; level L
		# keeps the long link to fewer, larger dots at 17 mm
		"barcode": barcode.png_data_uri(ref) if soc.get("show_barcode") and ref else None,
		"meter_photo": meter_photo_of(bill, snap) if soc.get("show_meter_photo", True) else None,
		"export_photo": meter_photo_of(bill, snap, "export_photo") if soc.get("show_meter_photo", True) else None,
		"t": labeller(language), "lang2": bill_labels.LANG_CODE.get(language or ""), "rtl": rtl_text,
		"notices_second": soc.get("notices_second") or [], "payment_instructions_second": soc.get("payment_instructions_second"),
		"watermark": watermark_of(bill, duplicate),
		"duplicate": duplicate,
		# increment 60: the account's route and place for the distributor ("Route 07 · 123"), on a run's bulk print only. It is read
		# from the routes now, not the snapshot (it says how to deliver this print, not what was billed), so a bill downloaded or
		# reprinted on its own leaves it out and still matches what was issued (QA-90)
		"walk": walk_label(bill) if frappe.flags.get("ub_walk_print") else "",
		"money": money, "qty": qty, "date": date, "month_name": month_name,
		"solar_steps": solar_steps,  # increment 77: called in the template, after a preview has made its sample bill a solar one
	}


def bill_html(name, duplicate=0) -> str:
	"""HTML of one bill: in the Bill Template its snapshot names (increment 27), otherwise the fixed layout (consumer copy, and the
	office copy if the society prints one)."""
	bill = frappe.get_doc("Utility Bill", name)
	settings = template_of(bill)
	if settings:
		from utility_billing.utility_billing import bill_designer  # noqa: PLC0415

		return bill_designer.render_bill(bill, settings, duplicate)
	return frappe.render_template("utility_billing/templates/bill/utility_bill.html", bill_context(bill, duplicate))


def template_of(bill):
	"""The page settings and layout of the template a bill was issued with, or None for the fixed layout."""
	name = snapshot_of(bill).get("template")
	if not name or not frappe.db.exists("Bill Template", name):
		return None
	from utility_billing.utility_billing import bill_designer  # noqa: PLC0415

	return bill_designer.template_settings(name)


def utility_bill_html(name):
	"""Jinja method for the "Utility Bill" print format (the desk's Print and PDF)."""
	return bill_html(name)


def wrap_pages(bodies) -> str:
	pages = "".join(f'<div class="ub-page">{b}</div>' for b in bodies)
	return ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>Bills</title>'
	        "<style>.ub-page{page-break-after:always}.ub-page:last-child{page-break-after:auto}</style>"
	        f"</head><body>{pages}</body></html>")


def document_html(names, duplicate=0) -> str:
	return wrap_pages(bill_html(n, duplicate) for n in names)


def pdf_options_for(names) -> dict:
	"""Paper size and margins of the first bill's template (a run's bills share one; one PDF has one paper size)."""
	settings = template_of(frappe.get_doc("Utility Bill", names[0])) if names else None
	if settings:
		from utility_billing.utility_billing import bill_designer  # noqa: PLC0415

		return bill_designer.pdf_options(settings)
	return dict(PDF_OPTIONS)


def pdf_of(names, duplicate=0) -> bytes:
	from utility_billing import pdf as ubpdf  # noqa: PLC0415

	return ubpdf.render(document_html(names, duplicate), options=pdf_options_for(names))


def kept_pdf(key: str, parts, make) -> bytes:
	"""A posted bill's PDF, made once and kept (v1.7.9, resident app test S1: making it took 6 s on every opening). parts are the
	(doctype, name) documents it is made from; a change to any of them, or a new app version, makes a new one. Kept as a plain file
	in the site's private folder, one per key; the older one of the same key is removed when a new one is made."""
	import hashlib  # noqa: PLC0415
	import os  # noqa: PLC0415

	import utility_billing  # noqa: PLC0415

	stamps = [f"{dt}:{n}:{frappe.db.get_value(dt, n, 'modified')}" for dt, n in parts if n]
	digest = hashlib.sha1("|".join([utility_billing.__version__, key, *stamps]).encode()).hexdigest()[:16]
	safe = re.sub(r"[^A-Za-z0-9_-]", "_", key)
	folder = frappe.get_site_path("private", "bill-pdf")
	path = os.path.join(folder, f"{safe}-{digest}.pdf")
	if os.path.exists(path):
		with open(path, "rb") as f:
			return f.read()
	content = make()
	os.makedirs(folder, exist_ok=True)
	for old in os.listdir(folder):
		if old.startswith(f"{safe}-") and old.endswith(".pdf"):
			with contextlib.suppress(OSError):
				os.remove(os.path.join(folder, old))
	tmp = f"{path}.{os.getpid()}.tmp"
	with open(tmp, "wb") as f:
		f.write(content)
	os.replace(tmp, path)
	return content


def bill_parts(name) -> list:
	"""The documents a bill's PDF is made from: the bill, its society and its template."""
	bill = frappe.get_doc("Utility Bill", name)
	return [("Utility Bill", bill.name), ("Society", bill.society), ("Bill Template", snapshot_of(bill).get("template"))]


def send_pdf(content: bytes, filename: str):
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = content
	frappe.local.response.type = "pdf"


# ---------------------------------------------------------------- endpoints
def readable_bill(name):
	bill = frappe.get_doc("Utility Bill", name)
	bill.check_permission("print")
	return bill


@frappe.whitelist()
def download_bill(name: str, duplicate: int = 0):
	"""PDF of one bill, for print, WhatsApp, email and the apps (FS-BIL-16). A reprint of a posted
	bill is identical to the original (FS-RUN-09); a duplicate is marked DUPLICATE (FS-BIL-17) and
	must have been issued first with issue_duplicate, which records it."""
	bill = readable_bill(name)
	duplicate = cint(duplicate)
	if duplicate:
		if bill.docstatus != 1:
			frappe.throw(_("Only a posted bill can have a duplicate."))
		if duplicate > cint(bill.duplicate_count):
			frappe.throw(_("Issue the duplicate first."))
	send_pdf(pdf_of([bill.name], duplicate), f"{bill.name}{'-duplicate' if duplicate else ''}.pdf")


@frappe.whitelist(methods=["POST"])
def issue_duplicate(name: str):
	"""Record a duplicate bill for a consumer who lost theirs (FS-BIL-17), and charge the society's
	duplicate bill fee to the account if it has one (FS-CFG-24)."""
	bill = readable_bill(name)
	if bill.docstatus != 1:
		frappe.throw(_("Only a posted bill can have a duplicate."))
	count = cint(bill.duplicate_count) + 1
	frappe.db.set_value("Utility Bill", bill.name, {"duplicate_count": count, "last_duplicate_on": now_datetime()},
	                    update_modified=False)
	fee = charge_duplicate_fee(bill)
	note = _(" Fee {0} charged to the account.").format(fee) if fee else ""
	bill.add_comment("Info", _("Duplicate bill {0} issued by {1}.").format(count, frappe.session.user) + note)
	return count


def charge_duplicate_fee(bill):
	"""The society's duplicate bill fee, if it set one (FS-BIL-17, FS-CFG-24)."""
	fee_type = frappe.db.get_value("Society", bill.society, "duplicate_bill_fee")
	if not fee_type:
		return None
	fee = frappe.get_doc({"doctype": "Fee Charge", "connection": bill.connection, "fee_type": fee_type,
	                      "source_type": "Utility Bill", "source_name": bill.name,
	                      "remarks": _("Duplicate of bill {0}").format(bill.name)})
	fee.flags.ignore_permissions = True
	fee.insert()
	fee.submit()
	return fee.name


def run_bills(run, block=None, route=None):
	"""A run's bills in delivery order (FS-RUN-08): increment 60, the walk order: route by route, each in its route's order; the
	accounts on no route after them, by block and property number."""
	conditions, values = ["b.bill_run = %(run)s", "b.docstatus < 2"], {"run": run}
	if block:
		conditions.append("ifnull(p.block, '') = %(block)s")
		values["block"] = "" if block == "(none)" else block
	if route:
		conditions.append("ifnull(c.route, '') = %(route)s")
		values["route"] = "" if route == "(none)" else route
	return frappe.db.sql(
		f"""select b.name, ifnull(p.block, '') as block, ifnull(c.route, '') as route, p.property_no, s.sequence as position,
			r.name as route_name
		from `tabUtility Bill` b
		left join `tabProperty` p on p.name = b.property
		left join `tabConnection` c on c.name = b.connection
		left join `tabReading Route` r on r.society = c.society and r.utility = c.utility and r.route_code = c.route and r.enabled = 1
		left join `tabRoute Stop` s on s.parent = r.name and s.parenttype = 'Reading Route' and s.connection = c.name
		where {' and '.join(conditions)}
		order by ifnull(c.route, '') = '', length(ifnull(c.route, '')), ifnull(c.route, ''), ifnull(s.sequence, 999999999),
			ifnull(p.block, ''), length(p.property_no), p.property_no, b.name""",
		values, as_dict=True,
	)


def readable_run(run):
	doc = frappe.get_doc("Bill Run", run)
	doc.check_permission("read")
	if not frappe.has_permission("Utility Bill", "print"):
		raise frappe.PermissionError(_("You can't print bills."))
	return doc


@frappe.whitelist()
def run_print_groups(run: str):
	"""Blocks and routes in a run, with bill counts, for the bulk print dialog."""
	readable_run(run)
	blocks, routes, pairs, routed = {}, {}, {}, 0
	for b in run_bills(run):
		routed += 1 if b.route_name else 0
		block, route = b.block or "(none)", b.route or "(none)"
		blocks[block] = blocks.get(block, 0) + 1
		routes[route] = routes.get(route, 0) + 1
		pairs.setdefault(block, {})[route] = pairs.get(block, {}).get(route, 0) + 1
	# pairs: the routes of each block, so choosing a block offers only its routes (user's request 2026-11-16)
	# routed: bills on a route in use, which print in walk order with a cover sheet per route (increment 60)
	return {"total": sum(blocks.values()), "blocks": blocks, "routes": routes, "pairs": pairs, "limit": MAX_BILLS_PER_PDF,
	        "routed": routed}


@frappe.whitelist()
def print_run_bills(run: str, block: str | None = None, route: str | None = None):
	"""One PDF of a run's bills in delivery order, optionally for one block or route (FS-RUN-08)."""
	doc = readable_run(run)
	bills = run_bills(doc.name, block or None, route or None)
	if not bills:
		frappe.throw(_("No bills to print."))
	if len(bills) > MAX_BILLS_PER_PDF:
		frappe.throw(_("{0} bills is too many for one PDF; print one block or route at a time (up to {1}).").format(
			len(bills), MAX_BILLS_PER_PDF))
	with walk_print():
		content = pdf_of([b.name for b in bills])
	send_pdf(content, _run_pdf_name(doc.name, block, route))


def _run_pdf_name(run, block=None, route=None) -> str:
	suffix = "".join(f"-{'no-' + kind if x == '(none)' else frappe.scrub(x)}" for kind, x in (("block", block), ("route", route)) if x)
	return f"{run}{suffix}.pdf"


PRINT_GROUP = 50  # bills drawn at a time, so the progress bar moves while a run is printed


def print_parts(total: int) -> int:
	"""How many PDFs of at most MAX_BILLS_PER_PDF bills a selection of `total` bills is printed in."""
	return max(1, -(-cint(total) // MAX_BILLS_PER_PDF))


def print_run_bills_to_file(run: str, block: str | None = None, route: str | None = None, part: int | str | None = None,
                            covers: int | str | None = 1) -> dict:
	"""Print Bills from a background job (increments 55, 56): the run's bills in delivery order, drawn 50 at a time with the count
	shown, kept as private files on the run (an earlier copy of the same PDF is replaced).

	A selection of more than MAX_BILLS_PER_PDF bills is printed in parts of that many, in delivery order (increment 56: the demo
	society has one block and no routes, so 21,446 bills couldn't be printed at all): `part` is one part's number, or empty for all of
	them. Returns {"files": [{file_url, file_name, part, first, last, bills}], "bills", "parts", "file_url" (the first file)}.

	Increment 60: `covers` puts a cover sheet before each route's bills (and at the top of a part that starts inside a route), with
	the route, its distributor and its bill count, so each pile is handed out as it comes off the printer."""
	from utility_billing.utility_billing import delivery, progress, rights  # noqa: PLC0415

	doc = readable_run(run)
	bills = run_bills(doc.name, block or None, route or None)
	if not bills:
		frappe.throw(_("No bills to print."))
	names = [b.name for b in bills]
	parts = print_parts(len(names))
	chosen = range(1, parts + 1) if not cint(part) else [cint(part)]
	if not 1 <= chosen[0] <= parts or not 1 <= chosen[-1] <= parts:
		frappe.throw(_("There are {0} parts of up to {1} bills; choose one of them, or all.").format(parts, MAX_BILLS_PER_PDF))
	base = _run_pdf_name(doc.name, block, route)[:-4]
	todo = sum(len(names[(n - 1) * MAX_BILLS_PER_PDF:n * MAX_BILLS_PER_PDF]) for n in chosen)
	files, drawn = [], 0
	for n in chosen:
		first = (n - 1) * MAX_BILLS_PER_PDF
		these = names[first:first + MAX_BILLS_PER_PDF]
		file_name = f"{base}.pdf" if parts == 1 else f"{base}-part-{n:02d}-of-{parts:02d}.pdf"
		# the earlier copy goes; its file leaves the disk only at the commit, so the new one may be given a code ("…0352468391.pdf",
		# "…03546518c6.pdf"), which the next print recognises too (a block's or route's PDF has "-block-"/"-route-" and doesn't match;
		# a part is matched whatever the number of parts was then)
		earlier = re.compile(re.escape(base) + (r"[0-9a-f]*\.pdf" if parts == 1 else rf"-part-{n:02d}-of-\d+[0-9a-f]*\.pdf"))
		for old in frappe.get_all("File", filters={"attached_to_doctype": "Bill Run", "attached_to_name": doc.name}, fields=["name", "file_name"]):
			if earlier.fullmatch(old.file_name or ""):
				frappe.delete_doc("File", old.name, ignore_permissions=True)
		sheets = route_covers(doc, bills, first, len(these)) if cint(covers) else None
		with walk_print():
			content = _draw(these, lambda k, drawn=drawn: progress.step(
				_("Drawing the bills") if parts == 1 else _("Part {0} of {1}: drawing the bills").format(n, parts), drawn + k, todo), sheets)
		drawn += len(these)
		f = frappe.get_doc({"doctype": "File", "file_name": file_name, "is_private": 1, "content": content,
		                    "attached_to_doctype": "Bill Run", "attached_to_name": doc.name}).insert(ignore_permissions=True)
		if doc.docstatus == 1 and rights.can("delivery.record"):  # FS-RUN-10: these bills are printed (not the rest of the selection)
			delivery.record(these, delivery.PRINTED, keep_stronger=True)
		files.append({"file_url": f.file_url, "file_name": file_name, "part": n, "first": first + 1, "last": first + len(these), "bills": len(these)})
		if len(chosen) > 1 and not frappe.flags.in_test:
			frappe.db.commit()  # a part made is kept even if a later part fails
	progress.step(_("Drawing the bills"), todo, todo)
	return {"files": files, "bills": todo, "parts": parts, "file_url": files[0]["file_url"], "file_name": files[0]["file_name"]}


def route_covers(run, bills, first, count) -> dict:
	"""Cover sheets for the bills[first:first + count] of a print: {place in that part: HTML} before the first bill of each route,
	and before the part's first bill when the part starts inside a route (increment 60)."""
	routes = {}
	for b in bills:
		if b.route_name:
			g = routes.setdefault(b.route_name, {"bills": 0, "from": b.position, "to": b.position})
			g["bills"] += 1
			g["to"] = b.position
	if not routes:
		return {}
	info = {r.name: r for r in frappe.get_all("Reading Route", filters={"name": ["in", list(routes)]},
	                                         fields=["name", "route_code", "description", "distributor", "reader"])}
	society = frappe.db.get_value("Society", run.society, "society_name") if run.get("society") else ""
	out, previous = {}, bills[first - 1].route_name if first else None
	for k in range(count):
		b = bills[first + k]
		if b.route_name and (b.route_name != previous or k == 0):
			r, g = info.get(b.route_name), routes[b.route_name]
			out[k] = frappe.render_template("utility_billing/templates/bill/route_cover.html", {
				"route": r, "bills": g["bills"], "from": cint(g["from"]), "to": cint(g["to"]), "continued": b.route_name == previous,
				"starts_at": cint(b.position), "run": run.name, "month": month_name(run.get("billing_month")) if run.get("billing_month") else "",
				"society": society or run.get("society") or ""})
		previous = b.route_name
	return out


def _draw(names, tell, covers=None) -> bytes:
	"""One PDF of these bills, drawn PRINT_GROUP at a time; tell(k) says how many are drawn so far. `covers`: {place: HTML of a
	cover sheet printed before the bill at that place}."""
	from pypdf import PdfReader, PdfWriter  # noqa: PLC0415

	from utility_billing import pdf as ubpdf  # noqa: PLC0415

	covers = covers or {}
	options = pdf_options_for(names)
	writer = PdfWriter()
	cuts = sorted({0, len(names), *(k for k in covers if 0 <= k < len(names))})
	for a, z in zip(cuts, cuts[1:], strict=False):
		if a in covers:
			writer.append(PdfReader(io.BytesIO(ubpdf.render(wrap_pages([covers[a]]), options=options))))
		for k in range(a, z, PRINT_GROUP):
			tell(k)
			writer.append(PdfReader(io.BytesIO(ubpdf.render(document_html(names[k:min(k + PRINT_GROUP, z)]), options=options))))
	out = io.BytesIO()
	writer.write(out)
	return out.getvalue()
