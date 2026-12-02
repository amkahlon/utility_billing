// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Generated from utility_billing/utility_billing/mis.py by build_mis.py; edit the filters there.

frappe.query_reports["Check Accuracy"] = {
	filters: [
 {
  "fieldname": "society",
  "label": "Society",
  "fieldtype": "Link",
  "options": "Society"
 },
 {
  "fieldname": "from_month",
  "label": "From Month",
  "fieldtype": "Date"
 },
 {
  "fieldname": "to_month",
  "label": "To Month",
  "fieldtype": "Date"
 }
],
};
