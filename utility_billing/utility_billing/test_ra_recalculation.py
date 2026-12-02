# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Increment 83 (AI-RA-03): RA-12, a posted bill worked out again by the billing engine and compared with what was posted.
On the billing test case (house N 2308): September and October posted by real bill runs."""

import frappe

from utility_billing.utility_billing import revenue_assurance as ra
from utility_billing.utility_billing.test_billing import SOC, BillingCase

OCT = "2026-10-01"


class IntegrationTestBillRecalculation(BillingCase):
	def october(self):
		self.september_posted_with_arrears()
		self.month_reading(OCT, 3905)
		self.fpa(OCT, 1.30)
		return self.bill(self.post(self.make_run(OCT, "2026-11-01")))

	def found(self):
		return frappe.get_all("RA Finding", filters={"society": SOC, "check_type": ra.RECALCULATION},
		                      fields=["name", "subject", "connection", "score", "amount_at_risk", "details", "evidence", "billing_month"])

	def test_a_bill_that_still_matches_is_not_a_finding(self):
		bill = self.october()
		self.assertGreater(bill.arrears, 0)  # its arrears and its taxes don't make a difference
		ra.run_checks(SOC, OCT)
		ra.run_checks(SOC, "2026-09-01")
		self.assertEqual(self.found(), [])

	def test_a_bill_posted_below_what_the_tariff_gives_is_found(self):
		bill = self.october()
		line = next(l for l in bill.lines if l.charge_type == "TST Service")
		frappe.db.set_value("Bill Line", line.name, "amount", line.amount - 700, update_modified=False)  # as if posted with 1,000 for 1,700
		frappe.db.set_value("Utility Bill", bill.name, "current_amount", bill.current_amount - 700, update_modified=False)
		out = ra.run_checks(SOC, OCT)
		(f,) = self.found()
		self.assertEqual((f.subject, f.connection, f.amount_at_risk, out["by_check"][ra.RECALCULATION]), (bill.name, self.conn, 700, {"new": 1}))
		self.assertIn("Service Charges: 1,000.00 posted, 1,700.00 now", f.details)
		self.assertEqual(frappe.parse_json(f.evidence)["recalculated"], bill.current_amount)
		# a difference within the society's tolerance is left alone
		frappe.db.delete("RA Finding", {"society": SOC})
		frappe.db.set_value("Society", SOC, "ra_recalc_tolerance", 1000)
		frappe.clear_document_cache("Society", SOC)
		ra.run_checks(SOC, OCT)
		self.assertEqual(self.found(), [])

	def test_a_tariff_changed_after_posting_shows_as_a_difference(self):
		bill = self.october()
		frappe.db.set_value("Tariff", bill.tariff, "flat_rate", 72, update_modified=False)  # Rs 2 more a unit than the bill was made with
		frappe.clear_document_cache("Tariff", bill.tariff)
		ra.run_checks(SOC, OCT)
		(f,) = self.found()
		self.assertEqual(f.amount_at_risk, round(2 * bill.units, 2))
		self.assertIn("Energy Charges", f.details)

	def test_the_check_on_trial_or_off(self):
		bill = self.october()
		frappe.db.set_value("Utility Bill", bill.name, "current_amount", bill.current_amount - 700, update_modified=False)
		s = frappe.get_doc("Society", SOC)
		s.set("ra_checks", [{"check_type": ra.RECALCULATION, "mode": "Off"}])
		s.save()
		ra.run_checks(SOC, OCT)
		self.assertEqual(self.found(), [])
