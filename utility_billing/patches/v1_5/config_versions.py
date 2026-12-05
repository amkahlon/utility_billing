"""v1.5 (FS-CFG-31): taxes that are switched on become Approved; every tax is version 1; each category's tariffs are numbered in
order of their dates."""
import frappe


def execute():
	if frappe.db.table_exists("Unique Key"):
		# versions of a tax share its code (they follow each other in time), so Tax checks its own code from now on
		frappe.db.delete("Unique Key", {"key_group": "Tax code"})
	frappe.db.sql("update `tabTax` set version = 1 where ifnull(version, 0) = 0")
	frappe.db.sql("""update `tabTax` set approval_status = if(enabled = 1, 'Approved', 'Draft'),
	                 approved_on = if(enabled = 1 and approved_on is null, modified, approved_on),
	                 approved_by = if(enabled = 1 and approved_by is null, modified_by, approved_by)""")
	seen = {}
	for t in frappe.db.sql("""select name, society, utility, consumer_category from `tabTariff` where docstatus < 2
	                          order by effective_from, creation""", as_dict=True):
		key = (t.society, t.utility, t.consumer_category)
		seen[key] = seen.get(key, 0) + 1
		frappe.db.set_value("Tariff", t.name, "version", seen[key], update_modified=False)
