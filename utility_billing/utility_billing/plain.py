"""Dates, times and house names as residents read them in notices and messages: "8 Dec 2026", "9:00 am", "12, C" (v1.7.9, resident
app test S2 and S3: messages said "08-12-2026", "09:00" and "House 12" while the app shows the same things this way)."""

from frappe.utils import cstr, get_datetime, getdate


def day(d) -> str:
	if not d:
		return ""
	d = getdate(d)
	return f"{d.day} {d.strftime('%b %Y')}"


def clock(t) -> str:
	"""A time (a time, a timedelta, "HH:MM[:SS]" or a datetime) as "9:00 am"."""
	if t is None or t == "":
		return ""
	if hasattr(t, "hour"):
		h, m = t.hour, t.minute
	elif hasattr(t, "total_seconds"):
		s = int(t.total_seconds())
		h, m = (s // 3600) % 24, (s % 3600) // 60
	else:
		h, m = (int(x) for x in cstr(t).split(":")[:2])
	return f"{(h % 12) or 12}:{m:02d} {'am' if h < 12 else 'pm'}"


def when(dt) -> str:
	if not dt:
		return ""
	dt = get_datetime(dt)
	return f"{day(dt)}, {clock(dt)}"


def house(house_no=None, block=None, fallback=None) -> str:
	return ", ".join(x for x in (cstr(house_no).strip(), cstr(block).strip()) if x) or cstr(fallback)
