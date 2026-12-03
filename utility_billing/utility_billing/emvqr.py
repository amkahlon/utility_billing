# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Payment QR codes in the layout bank and wallet apps read (increment 90; QR-01, 02, 05).

The society pastes the text of the fixed merchant QR its bank or wallet provider gave it. Each bill's QR is that text with the
bill's amount (field 54) and reference number (field 62, part 01) put in, marked as a one-off payment (field 01 = 12), and the
check digits (field 63, CRC-16/CCITT-FALSE over everything before them, "6304" included) worked out again. Every field is a
two-digit tag, a two-digit length and the value; the merchant's own fields are kept as the provider issued them.
"""

import frappe
from frappe import _

AMOUNT, ADDITIONAL, BILL_NO, POINT, CRC = "54", "62", "01", "01", "63"
MAX_REF = 25


def crc16(text: str) -> str:
	"""CRC-16/CCITT-FALSE (polynomial 0x1021, start 0xFFFF), as four upper-case hex digits. "123456789" gives 29B1."""
	crc = 0xFFFF
	for byte in text.encode("utf-8"):
		crc ^= byte << 8
		for _i in range(8):
			crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
			crc &= 0xFFFF
	return f"{crc:04X}"


def parse(text: str) -> list[tuple[str, str]]:
	"""The fields in order, as (tag, value). Refuses text that isn't in the layout."""
	out, i = [], 0
	while i < len(text):
		tag, size = text[i:i + 2], text[i + 2:i + 4]
		if len(tag) < 2 or not tag.isdigit() or not size.isdigit() or i + 4 + int(size) > len(text):
			raise ValueError(i)
		out.append((tag, text[i + 4:i + 4 + int(size)]))
		i += 4 + int(size)
	return out


def field(tag: str, value: str) -> str:
	if len(value) > 99:
		raise ValueError(tag)
	return f"{tag}{len(value):02d}{value}"


def check(text: str) -> list[tuple[str, str]]:
	"""The merchant QR as pasted: in the layout, starting with its format field, ending with its check digits, and those digits right."""
	text = (text or "").strip()
	try:
		fields = parse(text)
	except ValueError:
		frappe.throw(_("This isn't the text of a bank or wallet QR code. Read the society's merchant QR with a QR reader and paste exactly what it shows."))
	if not fields or fields[0] != ("00", "01") or fields[-1][0] != CRC or len(fields[-1][1]) != 4:
		frappe.throw(_("This isn't the text of a bank or wallet QR code: it must start with 000201 and end with 6304 and four check characters."))
	if crc16(text[:-4]) != fields[-1][1].upper():
		frappe.throw(_("The QR text's check characters don't match: part of it may be missing. Paste it again exactly as the QR reader shows it."))
	return fields


def for_bill(merchant_qr: str, amount: float, reference: str) -> str:
	"""The bill's QR text: the merchant's fields, with this bill's amount and reference number, and new check digits."""
	fields = [f for f in check(merchant_qr) if f[0] != CRC]
	extra = []
	for tag, value in fields:
		if tag == ADDITIONAL:
			extra = [s for s in parse(value) if s[0] != BILL_NO]
	reference = (reference or "")[:MAX_REF]
	sub = field(BILL_NO, reference) + "".join(field(t, v) for t, v in extra)
	values = {t: v for t, v in fields}
	values[POINT] = "12"  # a one-off payment: the amount can't be changed in the app
	values[AMOUNT] = f"{max(float(amount or 0), 0):.2f}"
	values[ADDITIONAL] = sub
	body = "".join(field(t, values[t]) for t in sorted(values, key=int))
	body += CRC + "04"
	return body + crc16(body)
