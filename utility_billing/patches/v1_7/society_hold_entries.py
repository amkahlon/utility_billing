# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""v1.7.6 (user, 2026-12-07: "Yes, fix it"): a hold by the society's decision posted before v1.7.6 reads "Held by court order" in the
customer ledger. Its entry is relabelled "Held by society decision"; amounts and journals are unchanged (both kinds post alike)."""

import frappe


def execute():
	frappe.db.sql("""update `tabCustomer Ledger Entry` cle join `tabCourt Hold` ch on ch.name = cle.voucher_no
		set cle.entry_type = 'Held by society decision'
		where cle.voucher_type = 'Court Hold' and cle.entry_type = 'Held by court order' and ch.hold_type = 'Society decision'""")
