# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Consumer reference numbers (FS-MST-05).

Default format: 10 digits = 1-digit utility code + 8-digit serial + 1 Luhn check digit. A society may choose 6 to 10 serial digits
and no check digit for its new numbers (FS-CFG-20).
Example: utility 1 (electricity), serial 1 -> "100000001" + check digit 6 -> "1000000016".
The check digit lets banks, 1Link and wallets reject a mistyped number before it is posted.
"""

SERIAL_DIGITS = 8


def luhn_check_digit(digits: str) -> int:
	"""Luhn (mod 10) check digit for a string of digits."""
	if not digits.isdigit():
		raise ValueError("Only digits are allowed.")
	total = 0
	# Double every second digit from the right, starting with the rightmost payload digit.
	for i, ch in enumerate(reversed(digits)):
		d = int(ch)
		if i % 2 == 0:
			d *= 2
			if d > 9:
				d -= 9
		total += d
	return (10 - total % 10) % 10


LUHN, NO_CHECK = "Luhn (mod 10)", "None"
MIN_DIGITS, MAX_DIGITS = 6, 10


def make_reference(utility_code: int, serial: int, digits: int = SERIAL_DIGITS, check: bool = True) -> str:
	"""`digits` and `check` are the society's format (FS-CFG-20, v1.5); the defaults are the format every number had before."""
	if not 1 <= int(utility_code) <= 9:
		raise ValueError("Utility code must be a single digit from 1 to 9.")
	if not 1 <= int(serial) < 10**digits:
		raise ValueError(f"Serial must be between 1 and {10**digits - 1}.")
	payload = f"{int(utility_code)}{int(serial):0{digits}d}"
	return payload + (str(luhn_check_digit(payload)) if check else "")


def is_valid_reference(ref: str, digits: int = SERIAL_DIGITS, check: bool = True) -> bool:
	ref = (ref or "").strip()
	if len(ref) != 1 + digits + (1 if check else 0) or not ref.isdigit() or ref[0] == "0":
		return False
	return not check or luhn_check_digit(ref[:-1]) == int(ref[-1])


def format_of(society) -> tuple[int, bool]:
	"""(serial digits, has a check digit) for a society's new reference numbers."""
	import frappe  # noqa: PLC0415

	row = frappe.get_cached_value("Society", society, ["reference_serial_digits", "reference_check_digit"], as_dict=True) if society else None
	digits = int(row.reference_serial_digits or 0) if row else 0
	return (digits if MIN_DIGITS <= digits <= MAX_DIGITS else SERIAL_DIGITS), not (row and row.reference_check_digit == NO_CHECK)
