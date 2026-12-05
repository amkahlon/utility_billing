# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Link searches for the app's own lists (hooks.standard_queries).

Utility Type (v1.4.3; user, 2026-12-05: "i want to remove Gas from the drop down list"): every utility list shows only the enabled
utilities, and the meter screens only the metered ones (Maintenance is billed without a meter, so it is never read)."""

import frappe

# forms whose utility is always a metered one
METER_DOCTYPES = frozenset({"Reading Route", "Reading Cycle", "Meter", "Check Meter Reading", "Meter Store Movement"})


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def utility_query(doctype, txt, searchfield, start, page_len, filters, as_dict=False, reference_doctype=None, **kwargs):
	conditions = [["enabled", "=", 1]]
	if reference_doctype in METER_DOCTYPES:
		conditions.append(["is_metered", "=", 1])
	if isinstance(filters, dict):
		conditions += [[k, "=", v] if not isinstance(v, (list, tuple)) else [k, *v] for k, v in filters.items()]
	elif isinstance(filters, list):
		conditions += [f[1:] if len(f) == 4 else f for f in filters]
	or_filters = [["name", "like", f"%{txt}%"], ["utility_name", "like", f"%{txt}%"]] if txt else None
	return frappe.get_all("Utility Type", filters=conditions, or_filters=or_filters, fields=["name"], order_by="name",
	                      limit_start=start, limit=page_len, as_list=not as_dict)
