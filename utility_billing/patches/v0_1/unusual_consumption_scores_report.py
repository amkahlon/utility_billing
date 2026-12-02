"""The Theft Suspicion report is now Unusual Consumption Scores (increment 83; AI specification AI-RA-10: no screen says "theft"
without evidence). The sync brings the new record; the old one goes, with any background runs kept for it."""
import frappe

OLD = "Theft Suspicion"


def execute():
	if frappe.db.exists("Report", OLD):
		frappe.db.delete("Prepared Report", {"report_name": OLD})
		frappe.delete_doc("Report", OLD, force=True, ignore_permissions=True)
