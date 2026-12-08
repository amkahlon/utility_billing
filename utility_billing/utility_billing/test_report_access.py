# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.7.8 (UI sweep of 2026-12-08): a report in a role's menu must open for that role. The desk refuses a report unless the role
may report on the records behind it (its ref_doctype), so every role a report lists needs that right."""
import json
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

APP = Path(frappe.get_app_path("utility_billing", "utility_billing"))


def doctype_report_roles(doctype: str) -> set[str]:
	path = next((APP / "doctype").glob(f"{frappe.scrub(doctype)}/{frappe.scrub(doctype)}.json"), None)
	if not path:
		return set()
	d = json.loads(path.read_text())
	return {p["role"] for p in d.get("permissions", []) if p.get("report") or (d.get("issingle") and p.get("read"))}


class TestReportAccess(IntegrationTestCase):
	def test_every_report_role_may_report_on_its_records(self):
		wrong = []
		for f in sorted((APP / "report").glob("*/*.json")):
			r = json.loads(f.read_text())
			if r.get("disabled") or not r.get("ref_doctype"):
				continue
			allowed = doctype_report_roles(r["ref_doctype"])
			if not allowed:  # a platform DocType: rights live outside this app
				continue
			missing = sorted({x["role"] for x in r.get("roles", [])} - allowed - {"System Manager"})
			if missing:
				wrong.append(f"{r['name']} ({r['ref_doctype']}): {', '.join(missing)}")
		self.assertEqual(wrong, [], "roles that see a report but may not open it:\n" + "\n".join(wrong))

	def test_society_admin_has_no_payment_reports(self):
		for name in ("Settlement Exceptions", "Suspense Payments"):
			self.assertNotIn("Society Admin", frappe.get_all("Has Role", filters={"parent": name, "parenttype": "Report"}, pluck="role"))
