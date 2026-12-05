// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Generated from utility_billing/utility_billing/mis.py by build_mis.py; edit the filters there.

frappe.query_reports["Configuration Changes"] = {
	filters: [
 {
  "fieldname": "society",
  "label": "Society",
  "fieldtype": "Link",
  "options": "Society"
 },
 {
  "fieldname": "from_date",
  "label": "From",
  "fieldtype": "Date",
  "default": frappe.datetime.month_start()
 },
 {
  "fieldname": "to_date",
  "label": "To",
  "fieldtype": "Date",
  "default": frappe.datetime.get_today()
 },
 {
  "fieldname": "user",
  "label": "User (email)",
  "fieldtype": "Data"
 },
 {
  "fieldname": "doctype",
  "label": "Setting",
  "fieldtype": "Select",
  "options": "\nSociety\nTariff\nTariff Adjustment\nTax\nCharge Type\nConsumer Category\nFee Type\nUtility Type\nReason Code\nLedger Account\nBill Template\nJournal Export Layout\nKPI Definition\nAI Settings\nMeter Profile\nReading Exception Code\nNotification Template\nMessaging Provider\nComplaint Department\nComplaint Type\nComplaint Team\nService Request Type\nPhone App Settings\nField App Settings\nMaintenance Plan\nConnection Flag Type\nCash Counter"
 }
],
};
