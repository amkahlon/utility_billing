# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Unit tests for meter reading calculations (no database)."""

from decimal import Decimal

from frappe.tests import UnitTestCase

from utility_billing.utility_billing.reading_engine import (
	AVG_3,
	AVG_6,
	FLAG_HIGH,
	FLAG_LOW,
	FLAG_LOWER,
	FLAG_NEGATIVE_TRUE_UP,
	FLAG_ROLLOVER,
	FLAG_ZERO,
	SAME_MONTH,
	estimate,
	evaluate,
	expected_range,
	raw_units,
)

D = Decimal


class TestReadingEngine(UnitTestCase):
	def test_case_1_units(self):
		"""Spec test case 1, house N 2308: 3,905 - 3,641 = 264 units."""
		r = evaluate(3641, 3905)
		self.assertEqual(r.units, D(264))
		self.assertEqual(r.flags, [])
		self.assertFalse(r.needs_review)

	def test_multiplier(self):
		self.assertEqual(evaluate(1100, 1200, multiplier=40).units, D(4000))

	def test_rollover_is_normal_use(self):
		r = evaluate(99950, 123, digits=5)
		self.assertEqual(r.units, D(173))
		self.assertTrue(r.rolled_over)
		self.assertIn(FLAG_ROLLOVER, r.flags)
		self.assertFalse(r.needs_review)  # roll-over is information only

	def test_lower_reading_is_flagged_not_rollover(self):
		# taken as the same reading: no units, never units below zero (increment 50; it was -1,000 before)
		units, rolled, lower = raw_units(5000, 4000, 5, 1)
		self.assertEqual((units, rolled, lower), (D(0), False, True))
		r = evaluate(5000, 4000)
		self.assertEqual((r.flags, r.units, r.raw_units, r.needs_review), ([FLAG_LOWER], D(0), D(0), True))  # and not "Zero use" as well

	def test_a_reading_is_written_in_full_in_messages(self):
		from utility_billing.utility_billing.reading_engine import plain  # noqa: PLC0415

		self.assertEqual([plain(v) for v in (1234567, 1234567.0, 3905, 1241.18, 0, 100000, "21121")],
		                 ["1234567", "1234567", "3905", "1241.18", "0", "100000", "21121"])

	def test_a_previous_reading_the_dial_cant_show_is_not_a_roll_over(self):
		# the pilot, 2026-11-24: 123,456 then 23,556 on a dial taken as 5 digits came to -99,900 units and passed as a valid roll-over
		self.assertEqual(raw_units(123456, 23556, 5, 1), (D(0), False, True))
		self.assertEqual(raw_units(123456, 123556, 6, 1), (D(100), False, False))
		self.assertEqual(raw_units(999950, 30, 6, 1), (D(80), True, False))  # a 6-digit dial going round
		# a dial's digits when the meter doesn't say: 6
		self.assertEqual(raw_units(99950, 123, None, 1), (D(0), False, True))
		self.assertEqual(raw_units(999950, 123, None, 1), (D(173), True, False))
		for prev, pres, digits in ((123456, 23556, 5), (5000, 4000, 5), (99950, 123, 6), (10, 0, 5)):
			self.assertGreaterEqual(evaluate(prev, pres, digits=digits).units, 0)

	def test_zero_use(self):
		r = evaluate(3905, 3905)
		self.assertIn(FLAG_ZERO, r.flags)
		self.assertTrue(r.needs_review)

	def test_expected_range(self):
		self.assertEqual(expected_range([250, 270, 260], tolerance_percent=50), (D(260), D(130), D(390)))
		self.assertEqual(expected_range([250, 270, 260], same_month_last_year=300)[0], D(270))
		self.assertIsNone(expected_range([]))

	def test_the_range_allows_for_the_season(self):
		# increment 49: 330 units a month in summer, 90 last November. A November reading of 90 is expected; so is one like the
		# recent months; one far above both, or far below both, isn't.
		summer, last_november = [180, 330, 340], 90
		avg, low, high = expected_range(summer, same_month_last_year=last_november, tolerance_percent=50)
		self.assertEqual((avg, low, high), (D(235), D(45), D(425)))  # from half of last November to half as much again as the recent average
		for units, flag in ((90, None), (300, None), (46, None), (720, "Above expected range"), (40, "Below expected range")):
			r = evaluate(1000, 1000 + units, history=summer, same_month_last_year=last_november)
			self.assertEqual([f for f in r.flags if "range" in f], [flag] if flag else [], units)
		# with only one of the two known, the range is round what is known, as before
		self.assertEqual(expected_range([], same_month_last_year=90), (D(90), D(45), D(135)))
		self.assertEqual(expected_range([100, 100, 100]), (D(100), D(50), D(150)))

	def test_out_of_range_flags(self):
		hist = [250, 270, 260]
		self.assertIn(FLAG_HIGH, evaluate(1000, 1400, history=hist).flags)
		self.assertIn(FLAG_LOW, evaluate(1000, 1100, history=hist).flags)
		self.assertEqual(evaluate(1000, 1264, history=hist).flags, [])

	def test_no_history_no_range_check(self):
		self.assertEqual(evaluate(0, 5000).flags, [])

	def test_estimates(self):
		hist = [300, 200, 250, 100, 100, 100]
		self.assertEqual(estimate(AVG_3, hist), D(250))
		self.assertEqual(estimate(AVG_6, hist), D(175))
		self.assertEqual(estimate(SAME_MONTH, hist, same_month_last_year=320), D(320))
		self.assertEqual(estimate(SAME_MONTH, hist), D(250))  # falls back to 3-month average
		self.assertIsNone(estimate(AVG_3, []))
		with self.assertRaises(ValueError):
			estimate("Guess", hist)

	def test_true_up_after_estimates(self):
		# Last actual 1,000; two months estimated at 200 each; actual now 1,500 -> 500 used, 100 still to bill.
		r = evaluate(1000, 1500, estimated_since=400)
		self.assertEqual((r.raw_units, r.units), (D(500), D(100)))
		over = evaluate(1000, 1300, estimated_since=400)
		self.assertEqual(over.units, D(-100))
		self.assertIn(FLAG_NEGATIVE_TRUE_UP, over.flags)

	def test_meter_changed_in_cycle(self):
		# Old meter used 150 up to its removal; new meter 0 -> 50.
		self.assertEqual(evaluate(0, 50, old_meter_units=150).units, D(200))


class UnitTestSeverityAndReaderScore(UnitTestCase):
	"""Increment 80: how much a reading's checks matter; a reader's score."""

	def test_the_highest_line_decides(self):
		from utility_billing.utility_billing import reading_engine as e  # noqa: PLC0415

		self.assertIsNone(e.severity(None))
		self.assertEqual(e.severity("Zero use"), "Low")
		self.assertEqual(e.severity("Above expected range"), "Medium")
		self.assertEqual(e.severity("Phone: the camera was only 61% sure of Total kWh."), "Medium")
		self.assertEqual(e.severity("Zero use\nPhone: the camera read 3985 for Total kWh (93% sure); the reader typed 3905."), "High")
		self.assertEqual(e.severity("Lower than previous reading (120 entered): taken as the same reading, 0 units"), "High")
		self.assertEqual(e.severity("Phone: peak and off-peak units (300) don't add up to the total's units (440)."), "High")
		self.assertEqual(e.severity("Phone: Total kWh was typed by the reader with no camera reading."), "Low")
		self.assertTrue(e.RULES_VERSION)

	def test_reader_score(self):
		from utility_billing.utility_billing import mis  # noqa: PLC0415

		self.assertEqual(mis.reader_score({"readings": 0}), (0, ""))
		self.assertEqual(mis.reader_score({"readings": 100, "typed": 8})[0], 2)  # some typing is normal
		score, why = mis.reader_score({"readings": 100, "corrected": 10, "camera_changed": 12, "typed": 60, "far": 2, "mismatch": 0})
		self.assertEqual(score, 49)  # 20 + 12 + 15 + 2
		self.assertTrue(why.startswith("corrected in the office 10%"))
		self.assertEqual(mis.reader_score({"readings": 10, "corrected": 10, "camera_changed": 10, "typed": 10, "far": 10, "mismatch": 10})[0], 100)
