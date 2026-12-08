import datetime

from frappe.tests import UnitTestCase

from utility_billing.utility_billing import plain


class UnitTestPlain(UnitTestCase):
	"""v1.7.9, resident app test S2/S3: messages read dates, times and houses the way the app shows them."""

	def test_day_clock_when_house(self):
		self.assertEqual(plain.day("2026-12-08"), "8 Dec 2026")
		self.assertEqual(plain.day(None), "")
		self.assertEqual([plain.clock(t) for t in ("00:30", "09:00", "12:00", "13:05:00", "22:00")], ["12:30 am", "9:00 am", "12:00 pm", "1:05 pm", "10:00 pm"])
		self.assertEqual(plain.clock(datetime.timedelta(hours=18)), "6:00 pm")
		self.assertEqual(plain.when("2026-12-09 18:00:00"), "9 Dec 2026, 6:00 pm")
		self.assertEqual((plain.house("12", "C"), plain.house("12", None), plain.house(None, None, "CON-1")), ("12, C", "12", "CON-1"))
