# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Default records created when the app is installed on a site."""

import frappe

# name, unit of measure, reference code (first digit of consumer reference numbers)
UTILITIES = [  # name, unit, reference code, metered
	("Electricity", "kWh", 1, 1),
	("Water", "m³", 2, 1),
	("Gas", "m³", 3, 1),
	("Maintenance", "month", 4, 0),  # billed without a meter: fixed, per area or by plot size (increment 22)
]


# Why a meter couldn't be read (FS-RDG-06): code, description, billing treatment
EXCEPTION_CODES = [
	("Defective", "Meter is faulty or not recording", "Defective meter"),  # FS-WF-08 (increment 22)
	("Burnt", "Meter is burnt", "Defective meter"),
	("Stuck", "Dial or register is stuck", "Estimate"),
	("Display Off", "Display is blank or unreadable", "Estimate"),
	("Reversed", "Meter runs backwards", "Estimate"),
	("Tampered", "Signs of tampering; refer to revenue protection", "Estimate"),
	("No Access", "Reader couldn't reach the meter", "Estimate"),
	("Locked", "Premises or meter box locked", "Estimate"),
	("Meter Missing", "No meter found at the premises", "Estimate"),
	("Vacant", "Premises vacant and supply unused", "Bill zero"),
	("Other", "Other reason; explain in the review note", "Estimate"),
]


# Why money was reversed or waived (FS-CFG-26): code, description, used for
REASON_CODES = [
	("SUR-WAIVE", "Surcharge waived by management", "Waiver / Adjustment"),
	("BILL-ERROR", "Billing error corrected", "Waiver / Adjustment"),
	("READ-ERROR", "Wrong meter reading corrected", "Waiver / Adjustment"),
	("GOODWILL", "Goodwill adjustment approved by management", "Waiver / Adjustment"),
	("CHQ-BOUNCE", "Cheque or pay order dishonoured", "Payment Reversal"),
	("WRONG-ACC", "Payment entered on the wrong account", "Payment Reversal"),
	("WRONG-AMT", "Payment entered with the wrong amount", "Payment Reversal"),
	("DUP-PAY", "Payment entered twice", "Payment Reversal"),
	("CHANNEL-REV", "Reversed by the payment channel (bank, 1Link, Kuickpay) the same day", "Payment Reversal"),
	("FEE-ERROR", "Fee charged in error", "Fee Reversal"),
	("NON-PAY", "Disconnected for non-payment", "Disconnection"),
	("CONS-REQ", "Disconnected at the consumer's request", "Disconnection"),
	("SAFETY", "Disconnected for safety", "Disconnection"),
	("IRRECOV", "Irrecoverable after recovery steps", "Write-off"),
	("REFUND-CLOSE", "Credit refunded on closing the account", "Refund"),
	("REFUND-EXCESS", "Excess payment refunded", "Refund"),
	("READ-WRONG", "Meter reading was wrong", "Revised Bill"),
	("CAT-WRONG", "Wrong consumer category", "Revised Bill"),
	("EXT-HARDSHIP", "Due date extended: hardship", "Due Date Extension"),
	("EXT-BANK-DELAY", "Due date extended: bank or channel delay", "Due Date Extension"),
	("OUTAGE-COMP", "Compensation for a long outage", "Bulk Adjustment"),
	("BULK-CORRECTION", "Group correction approved by management", "Bulk Adjustment"),
	("DISPUTE", "Bill disputed by the consumer", "Bill Dispute"),
	("METER-TEST", "Meter found fast or slow when tested", "Waiver / Adjustment"),
	("DETECTION", "Detection bill: theft or tampering assessed", "Waiver / Adjustment"),
]


# Journal export layouts (FS-GL-03): name, format, date format, columns, notes. The accounting
# software's import screen can usually map columns, but check them with the society's accountant.
EXPORT_LAYOUTS = [
	("Standard CSV", "CSV", "dd-mm-yyyy",
	 [("Journal No", "Journal No"), ("Date", "Date"), ("Account Code", "Account Code"), ("Account Name", "Account Name"),
	  ("Debit", "Debit"), ("Credit", "Credit"), ("Narration", "Narration")],
	 "One row per journal line; debit and credit in separate columns."),
	("Standard Excel", "Excel", "dd-mm-yyyy",
	 [("Journal No", "Journal No"), ("Date", "Date"), ("Account Code", "Account Code"), ("Account Name", "Account Name"),
	  ("Debit", "Debit"), ("Credit", "Credit"), ("Narration", "Narration")],
	 "Same as Standard CSV, as an Excel file."),
	("QuickBooks journal (CSV)", "CSV", "mm/dd/yyyy",
	 [("Journal No", "Journal No"), ("Journal Date", "Date"), ("Account", "Account Name"), ("Debits", "Debit"),
	  ("Credits", "Credit"), ("Description", "Narration")],
	 "For QuickBooks' journal entry import. QuickBooks matches accounts by name: the account names here must match its chart of accounts."),
	("Sage 50 / Peachtree general journal (CSV)", "CSV", "mm/dd/yyyy",
	 [("Date", "Date"), ("Reference", "Journal No"), ("Number of Distributions", "Line Count"), ("GL Account", "Account Code"),
	  ("Description", "Narration"), ("Amount", "Amount (debit +, credit -)")],
	 "For Sage 50 (Peachtree) General Journal import: one amount per line, debits positive and credits negative. Check the field order in Sage's import template."),
]


# KPI dictionary (FS-RPT-45): code, name, area, what it means, formula, data source, refresh, split by, drill-down, report
KPIS = [
	("BILLED", "Billed", "Billing", "Current bills issued for a billing month, before arrears and surcharge.",
	 "Sum of Current Bill of posted utility bills", "Utility Bill", "Live", "Month, category, block, charge type",
	 "Management Dashboard → Billing Summary by Cycle → Bill Register", "Billing Summary by Cycle"),
	("PAYABLE", "Payable within due date", "Billing", "What the bills issued for a month ask consumers to pay by the due date (current bill plus arrears).",
	 "Sum of Payable Within Due Date of posted utility bills", "Utility Bill", "Live", "Month, category, block",
	 "Bill Register", "Bill Register"),
	("COLLECTED", "Collected", "Collections", "Money received in a period, on any bill, at the counter or through a bank or channel. Reversed receipts are not counted.",
	 "Sum of Amount of posted payment receipts, by payment date", "Payment Receipt", "Live", "Day, counter, cashier, payment mode, channel, category, block",
	 "Collections → Cashier Closing", "Collections"),
	("COLLECTION_RATE", "Collection rate", "Collections", "How much of what was asked for in a month was received in that month. Above 100% means arrears were recovered.",
	 "Collected in the month ÷ Payable within due date of the bills issued that month × 100", "Payment Receipt, Utility Bill", "Live",
	 "Month, category, block", "Management Dashboard → Collection vs Billing by Category and Block", "Collection vs Billing by Category and Block"),
	("OWED", "Total owed", "Receivables", "What all consumers owe now: current bills, arrears, surcharge and fees, accounts in credit left out.",
	 "Sum of the balance of every account whose balance is above zero", "Customer Ledger Entry (latest entry of each account)", "Live",
	 "Block, category", "Arrears Ageing → Defaulters", "Arrears Ageing"),
	("ARREARS", "Arrears, surcharge and fees", "Receivables", "What is owed beyond the current bill.",
	 "Sum of the arrears, surcharge and fees balances of all accounts", "Customer Ledger Entry", "Live", "Block, category",
	 "Arrears Ageing", "Arrears Ageing"),
	("ACCOUNTS_IN_ARREARS", "Accounts in arrears", "Receivables", "Number of accounts that owe money from before their current bill.",
	 "Count of accounts with an arrears balance above zero", "Customer Ledger Entry", "Live", "Block, category", "Defaulters", "Defaulters"),
	("CREDIT_HELD", "Credit held", "Receivables", "Money consumers have paid in advance or in excess, to be used by their next bills.",
	 "Sum of the credit balance of all accounts", "Customer Ledger Entry", "Live", "Block, category", "Credit Balances and Advance Payments",
	 "Credit Balances and Advance Payments"),
	("AGEING", "Owed by age", "Receivables", "What is owed, grouped by how many days past the due date it is: 0-30, 31-60, 61-90, 91-180, over 180.",
	 "Balance of each account allocated to its newest charges (payments clear the oldest first), aged from the charge's due date or posting date",
	 "Customer Ledger Entry, Utility Bill", "Live", "Block, category", "Arrears Ageing → Defaulters", "Arrears Ageing"),
	("AVG_RATE", "Average rate per unit", "Billing", "What consumers paid per unit of energy on average.",
	 "Energy charge ÷ units billed", "Utility Bill, Bill Line", "Live", "Category, tariff", "Sales by Category and Tariff", "Sales by Category and Tariff"),
	("SURCHARGE_NET", "Net surcharge", "Receivables", "Late payment surcharge actually kept: levied less waived and reversed.",
	 "Levied − waived by credit note − reversed because paid in time", "Customer Ledger Entry", "Live", "Month", "Surcharge Register",
	 "Surcharge Register"),
	("READING_COMPLETION", "Reading completion", "Readings", "Share of meters in a reading cycle with an accepted reading.",
	 "Valid, approved or estimated readings ÷ meters in the cycle × 100", "Meter Reading", "Live", "Route, reader", "Reading Completion by Route and Reader → Reading Exceptions",
	 "Reading Completion by Route and Reader"),
	("ESTIMATED_RUNNING", "Consumers estimated 2+ months running", "Readings", "Consumers billed on an estimate for two or more months in a row, who need a real reading.",
	 "Count of connections with consecutive estimated readings ending in the month, 2 or more", "Meter Reading", "Live", "Block", "Estimated Bills",
	 "Estimated Bills"),
	("CASH_DIFFERENCE", "Cash difference", "Control", "Cash counted when a cashier closes the day against the cash expected.",
	 "Cash counted − (opening cash + cash received − cash reversed)", "Cashier Day", "Live", "Counter, cashier", "Cashier Closing", "Cashier Closing"),
	("LINE_LOSS", "Line loss", "Losses", "Units that entered the society (the DISCO's bulk meter) and weren't billed, as a share of those that came in.",
	 "(Input kWh − billed kWh) ÷ input kWh × 100", "DISCO Bill, Utility Bill", "Live", "Month, feeder, transformer", "Line Losses by Feeder and Transformer",
	 "Line Losses by Feeder and Transformer"),
	("BILLING_EFFICIENCY", "Billing efficiency", "Losses", "How much of the energy that entered the society was billed to consumers.",
	 "Billed kWh ÷ input kWh × 100", "DISCO Bill, Utility Bill", "Live", "Month", "AT&C Losses", "AT&C Losses"),
	("COLLECTION_EFFICIENCY", "Collection efficiency", "Losses", "How much of what a month's bills asked for was collected in that month, never more than 100%: old arrears don't make up for losing this month's revenue.",
	 "Collected in the month ÷ payable within the due date on that month's bills, capped at 100%", "Payment Receipt, Utility Bill", "Live", "Month",
	 "AT&C Losses", "AT&C Losses"),
	("ATC", "AT&C losses", "Losses", "Aggregate technical and commercial losses: energy lost, and revenue not collected on what was billed.",
	 "1 − (billing efficiency × collection efficiency)", "DISCO Bill, Utility Bill, Payment Receipt", "Live", "Month", "Management Dashboard → AT&C Losses → Highest-Loss Feeders and Loss Trend",
	 "AT&C Losses"),
	("TRANSFORMER_LOADING", "Transformer loading", "Losses", "Sanctioned load on a transformer against what it can carry. An upper bound: peak load isn't metered.",
	 "Sanctioned kW of active connections ÷ (kVA rating × 0.9) × 100", "Transformer, Connection", "Live", "Feeder, transformer", "Transformer Loading",
	 "Transformer Loading"),
	("DISCO_MARGIN", "Margin over the DISCO's bill", "Billing", "What the society billed residents for electricity less what the DISCO billed the society.",
	 "Electricity-group bill lines (energy, FPA, QTA, per-unit add-ons) − total payable on the DISCO's bill", "DISCO Bill, Utility Bill", "Live", "Month",
	 "DISCO Bill vs Resident Billing", "DISCO Bill vs Resident Billing"),
	("FPA_RECOVERY", "FPA recovered from residents", "Billing", "How much of the FPA the DISCO charged the society was billed to residents.",
	 "FPA billed to residents ÷ FPA on the DISCO's bill × 100", "DISCO Bill, Utility Bill, Tariff Adjustment", "Live", "Month",
	 "DISCO Bill vs Resident Billing", "DISCO Bill vs Resident Billing"),
	("APPROVAL_WAIT", "Days waiting for approval", "Control", "How long a tariff, adjustment, bill run or credit/debit note has waited for its approver.",
	 "Today − date submitted for approval", "Tariff, Tariff Adjustment, Bill Run, Account Adjustment", "Live", "Transaction type", "Pending Approvals",
	 "Pending Approvals"),
]


def create_default_kpis():
	for code, name, area, definition, formula, source, refresh, dims, drill, report in KPIS:
		if not frappe.db.exists("KPI Definition", code):
			frappe.get_doc({"doctype": "KPI Definition", "kpi_code": code, "kpi_name": name, "area": area, "definition": definition,
			                "formula": formula, "data_source": source, "refresh": refresh, "dimensions": dims, "drill_down": drill,
			                "report": report if frappe.db.exists("Report", report) else None}).insert(ignore_permissions=True)


def after_install():
	ensure_roles_and_workflows()
	create_default_utilities()
	create_default_exception_codes()
	create_default_reason_codes()
	create_default_export_layouts()
	create_default_kpis()
	create_default_flags()
	allow_superseded_bill_print()
	apply_product_identity()
	complete_platform_setup()
	no_email_link_sign_in()
	hide_unused_roles()
	# a new site has the indexes from the start (found 2026-12-05: they were made only at the first migrate, so a fresh site, CI's
	# among them, read every table in full until then)
	ensure_indexes()


# The platform's own first-time setup screens are never shown: they name the platform (user, 2026-11-21: "user should not know what
# platform ... we have used") and a fresh site opened on them (control.softverx.com, 2026-12-04). A new site is set up here with
# Pakistan's defaults; the society's own settings are made in UMS.
SITE_DEFAULTS = {"country": "Pakistan", "time_zone": "Asia/Karachi", "currency": "PKR", "language": "en", "date_format": "dd-mm-yyyy",
                 "time_format": "HH:mm", "number_format": "#,###.##", "first_day_of_the_week": "Monday"}


def complete_platform_setup():
	"""Mark the platform's setup done, with the site defaults where none is set yet."""
	if frappe.is_setup_complete():
		return
	for field, value in SITE_DEFAULTS.items():
		if not frappe.db.get_single_value("System Settings", field):
			frappe.db.set_single_value("System Settings", field, value)
	frappe.db.sql("update `tabInstalled Application` set is_setup_complete = 1")
	frappe.db.set_default("desktop:home_page", "")
	frappe.clear_cache()


def no_email_link_sign_in():
	"""No "Login with Email Link" (user, 2026-12-04: "we should remove the option of login with email link"): it needs outgoing
	e-mail, which a society's server may not have."""
	frappe.db.set_single_value("System Settings", "login_with_email_link", 0)


# v1.4.1 (user: "There is long list of roles, irrelevant default roles needs to be removed"): the platform's sample business roles,
# which nothing in Smart UMS uses. Where ERPNext is installed they are its own roles and stay.
UNUSED_PLATFORM_ROLES = ("Accounts Manager", "Accounts User", "Sales Manager", "Sales Master Manager", "Sales User", "Purchase Manager",
                         "Purchase Master Manager", "Purchase User", "Maintenance Manager", "Maintenance User", "Marketing Manager",
                         "Newsletter Manager", "Knowledge Base Contributor", "Knowledge Base Editor", "Translator", "Blogger")
# On the control site the society roles have nothing to do; these of ours do
CONTROL_ROLES = ("Licence Manager", "Access Manager", "API Integration")


def hide_unused_roles() -> list[str]:
	"""Disable the roles above, so the Roles list and the user's role picker show only what is used. A role still given to a user
	stays: disabling a role takes it away from everyone. Returns the roles disabled."""
	import json  # noqa: PLC0415
	import os  # noqa: PLC0415

	names = [] if "erpnext" in frappe.get_installed_apps() else list(UNUSED_PLATFORM_ROLES)
	from utility_billing.utility_billing import licensing  # noqa: PLC0415

	if licensing.is_control():
		ours = [r["name"] for r in json.load(open(os.path.join(os.path.dirname(__file__), "setup_data", "roles.json")))]
		names += [r for r in ours if r not in CONTROL_ROLES]
	held = set(frappe.db.sql_list("""select distinct hr.role from `tabHas Role` hr join `tabUser` u on u.name = hr.parent
	                                 where hr.parenttype = 'User' and u.enabled = 1 and u.name not in ('Administrator', 'Guest')"""))
	done = []
	for name in names:
		if name in held or not frappe.db.get_value("Role", name, "disabled") == 0:
			continue
		role = frappe.get_doc("Role", name)
		role.disabled = 1
		role.save(ignore_permissions=True)
		done.append(name)
	return done


# The product is "Smart UMS" (user, 2026-12-04: "Yes, Smart UMS"); it was "Utility Management System" from 2026-11-15.
PRODUCT_NAME = "Smart UMS"


def apply_product_identity():
	"""Users land straight in the app and don't see the platform's name (user, 2026-11-21: "Every user should directly land in the
	utility management system's home page or as per his access rights" and "user should not know what platform or open source tool
	we have used to build this application"). Our app is the default app, so login skips the apps screen even where another app
	(ERPNext) is installed; the product name is the desk's title; the platform's own line under every e-mail is left out.
	The favicon and loading screen come from hooks.website_context; the About dialog and the landing page from ub_desk.js and boot.py."""
	wanted = {"default_app": "utility_billing", "app_name": PRODUCT_NAME, "disable_standard_email_footer": 1}
	changed = False
	for field, value in wanted.items():
		if frappe.db.get_single_value("System Settings", field) != value:
			frappe.db.set_single_value("System Settings", field, value)
			changed = True
	if frappe.db.get_single_value("Website Settings", "app_name") != PRODUCT_NAME:
		frappe.db.set_single_value("Website Settings", "app_name", PRODUCT_NAME)
		changed = True
	if changed:
		frappe.clear_cache()


def allow_superseded_bill_print():
	"""Frappe's print view refuses every cancelled document unless Print Settings allow it. It is allowed, and the app's before_print
	check (bill_print.guard_cancelled_print) refuses every cancelled document except a bill superseded by a revised bill (user, 2026-11-21)."""
	if not frappe.db.get_single_value("Print Settings", "allow_print_for_cancelled"):
		frappe.db.set_single_value("Print Settings", "allow_print_for_cancelled", 1)
		frappe.clear_document_cache("Print Settings", "Print Settings")


def create_default_flags():
	from utility_billing.utility_billing import flags  # noqa: PLC0415

	flags.create_default_flags()


def after_migrate():
	"""Defaults added by later increments reach sites that were installed before them."""
	create_default_utilities()  # Maintenance, billed without a meter (increment 22)
	create_default_flags()
	create_default_reason_codes()
	create_default_meter_profiles()  # the meter readers' app (increment 65)
	save_phone_app_defaults()  # increment 70
	from utility_billing.utility_billing import servicereq  # noqa: PLC0415

	for society in frappe.get_all("Society", pluck="name"):
		servicereq.ensure_types(society)  # the standard service request types (FS-WF-00)
	ensure_indexes()
	ensure_roles_and_workflows()
	allow_superseded_bill_print()
	apply_product_identity()


def ensure_roles_and_workflows():
	"""The app's roles and approval workflows, and the starting roles of each action right: created where missing and never
	changed afterwards, so what a society sets on the Role, Workflow and Role Rights screens stays (increment 25). A change to a
	default that must reach existing sites is a patch."""
	import json  # noqa: PLC0415
	import os  # noqa: PLC0415

	folder = os.path.join(os.path.dirname(__file__), "setup_data")
	for row in json.load(open(os.path.join(folder, "roles.json"))):
		if not frappe.db.exists("Role", row["name"]):
			doc = {k: v for k, v in row.items() if k not in ("modified", "docstatus")}
			frappe.get_doc(doc).insert(ignore_permissions=True)
		# A role for the apps only (Board Member) has no desk. The platform's default is desk access, and on a new site or an
		# upgrade the platform itself makes the role first (a DocType's permission row names it), so "created where missing" never
		# sees it (found by CI on the v1.7 merge). So the desk is taken away once per site, whoever made the role; after that what
		# the society sets on the Role screen stays.
		key = f"ub_app_only_role:{row['name']}"  # read from the table: the cache of defaults can be stale
		if not row.get("desk_access") and not frappe.db.exists("DefaultValue", {"parent": "__global", "defkey": key}):
			if frappe.db.get_value("Role", row["name"], "desk_access"):
				frappe.db.set_value("Role", row["name"], "desk_access", 0)
			frappe.db.set_global(key, "1")
	workflows =json.load(open(os.path.join(folder, "workflows.json")))
	# On a new site this runs before the app's fixtures are loaded, so the states and actions the workflows name aren't there yet
	# (found by the first CI run, 2026-11-18: the install failed on a fresh site). The fixtures fill in their styles afterwards.
	for row in workflows:
		for state in {r.get(k) for t, keys in (("states", ("state",)), ("transitions", ("state", "next_state"))) for r in row.get(t) or [] for k in keys}:
			if state and not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state}).insert(ignore_permissions=True)
		for action in {r.get("action") for r in row.get("transitions") or []}:
			if action and not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(ignore_permissions=True)
	for row in workflows:
		if not frappe.db.exists("Workflow", row["name"]):
			doc = {k: v for k, v in row.items() if k not in ("modified", "docstatus")}
			for table in ("states", "transitions"):
				doc[table] = [{k: v for k, v in r.items() if k not in ("name", "parent", "modified", "creation")} for r in doc.get(table) or []]
			frappe.get_doc(doc).insert(ignore_permissions=True)
	from utility_billing.utility_billing import rights  # noqa: PLC0415

	rights.ensure_defaults()


# Database indexes for the lookups made per account (increment 23, FS-RUN-07 and FS-NFR-02): without them every bill, ledger and reading
# lookup reads the whole table, which grows by tens of thousands of rows a month.
INDEXES = (
	("Utility Bill", ("connection", "billing_month")),
	("Customer Ledger Entry", ("society", "posted_on")),
	("Customer Ledger Entry", ("voucher_no",)),
	("Meter Reading", ("reading_cycle", "connection")), ("Meter Reading", ("connection", "billing_month")),
	("Payment Receipt", ("connection", "payment_date")), ("Payment Receipt", ("billing_account",)),
	("Fee Charge", ("connection",)), ("Security Deposit", ("connection",)), ("Service Request", ("connection",)),
	("Installment Plan", ("connection",)), ("Former Occupant Balance", ("connection",)), ("Message Log", ("connection",)),
	("Account Adjustment", ("connection",)), ("Check Meter Reading", ("meter", "billing_month")),
	("Unique Key", ("key_group", "key_value")), ("Unique Key", ("ref_doctype", "ref_name")),
	# the performance step, part 2 (2026-11-19): each was read once for every account loaded or meter installed, with no index, so a
	# migration of 20,000 accounts slowed down as it went
	("Connection Meter", ("meter",)), ("Meter", ("current_connection",)), ("Consumer", ("id_number",)),
	("Connection", ("consumer",)), ("Connection", ("property",)), ("Legacy Bill", ("migration_batch",)),
)

# v1.4, the dashboard's speed (user, 2026-12-04: "even 19 seconds are too much"): each bill keeps a printed copy of itself (about 5 KB), so
# the bills table is larger than the database's memory and every sum over bills read it from disk (9 s for the 12-month series on 64,000
# bills). These indexes hold every column the dashboard and its reports read, so those sums read the index alone (0.2 s). Each starts
# with the columns of the narrower index it replaces (SUPERSEDED), which is dropped: the database kept choosing the narrow one.
COVERING = (
	("Utility Bill", "ub_dash_bills", ("society", "billing_month", "docstatus", "connection", "consumer_category", "units", "current_amount",
	                                   "payable_within_due", "nm_method", "import_units", "export_units", "surcharge_status")),
	("Utility Bill", "ub_dash_age", ("society", "docstatus", "issue_date", "connection", "due_date", "current_amount")),
	("Utility Bill", "ub_bill_run_docstatus", ("bill_run", "docstatus")),
	("Bill Line", "ub_dash_lines", ("parent", "parenttype", "label", "amount")),
	# each account's latest entry: society-wide (the totals) and per account (the account rows)
	("Customer Ledger Entry", "ub_dash_latest", ("society", "connection", "seq", "posting_date")),
	("Customer Ledger Entry", "ub_connection_seq_date", ("connection", "seq", "posting_date", "society")),
	("Legacy Bill", "ub_dash_legacy", ("society", "billing_month", "connection", "current_amount", "surcharge")),
	("Payment Receipt", "ub_dash_paid", ("society", "docstatus", "payment_date", "mode", "amount")),
	("Meter Reading", "ub_society_month", ("society", "billing_month", "status", "consumption_type", "connection")),
	# the dashboard's check for changes reads the latest change of each table it depends on
	("Utility Bill", "ub_modified", ("modified",)), ("Meter Reading", "ub_modified", ("modified",)),
	("Payment Receipt", "ub_modified", ("modified",)), ("Connection", "ub_modified", ("modified",)), ("Meter", "ub_modified", ("modified",)),
	("Service Request", "ub_modified", ("modified",)),
	# v1.7.8, the UI and performance test of 2026-12-08 (real-size copy, 64,000 bills, 247,000 previous-system bills):
	# - the previous system's units per account and month, for a year of history (consumption reports, unusual consumption scores): the
	#   month-first index made the database sort every row of the year (3-4 s); account-first reads them in order (0.3 s). The queries
	#   name it (force index), because the database kept choosing ub_dash_legacy.
	("Legacy Bill", "ub_legacy_conn", ("society", "connection", "billing_month", "units")),
	# - posted bills by month (Revenue against Target, Tax Register): status wasn't in an index, so every bill row was read (2-3 s)
	("Utility Bill", "ub_posted", ("society", "docstatus", "status", "billing_month", "connection", "issue_date", "current_amount")),
	# - each account's payments (Defaulters, Tax Register, recovery): 0.4 s to 0.03 s
	("Customer Ledger Entry", "ub_cle_payments", ("society", "entry_type", "connection", "posting_date", "reversed_by", "amount")),
)
SUPERSEDED = (("Utility Bill", "ub_society_billing_month"), ("Utility Bill", "ub_bill_run"), ("Legacy Bill", "ub_society_billing_month"),
              ("Customer Ledger Entry", "ub_connection_seq"))


def ensure_indexes():
	for doctype, fields in INDEXES:
		meta = frappe.get_meta(doctype)
		if all(meta.has_field(f) for f in fields):
			frappe.db.add_index(doctype, list(fields), index_name="ub_" + "_".join(fields))
	for doctype, name, fields in COVERING:
		frappe.db.add_index(doctype, list(fields), index_name=name)
	for doctype, name in SUPERSEDED:
		if frappe.db.has_index(f"tab{doctype}", name):
			frappe.db.sql_ddl(f"alter table `tab{doctype}` drop index `{name}`")


def create_default_export_layouts():
	for name, file_format, date_format, columns, notes in EXPORT_LAYOUTS:
		if not frappe.db.exists("Journal Export Layout", name):
			frappe.get_doc({"doctype": "Journal Export Layout", "layout_name": name, "file_format": file_format,
			                "date_format": date_format, "include_header": 1, "description": notes,
			                "columns": [{"header": h, "source": s} for h, s in columns]}).insert(ignore_permissions=True)


def create_default_reason_codes():
	for code, description, used_for in REASON_CODES:
		if not frappe.db.exists("Reason Code", code):
			frappe.get_doc({"doctype": "Reason Code", "code": code, "description": description,
			                "applies_to": used_for, "enabled": 1}).insert(ignore_permissions=True)


def create_default_exception_codes():
	for code, description, treatment in EXCEPTION_CODES:
		if not frappe.db.exists("Reading Exception Code", code):
			frappe.get_doc(
				{"doctype": "Reading Exception Code", "code": code, "description": description,
				 "billing_treatment": treatment, "enabled": 1}
			).insert(ignore_permissions=True)


def create_default_utilities():
	for name, uom, code, metered in UTILITIES:
		if not frappe.db.exists("Utility Type", name):
			frappe.get_doc(
				{
					"doctype": "Utility Type",
					"utility_name": name,
					"unit_of_measure": uom,
					"is_metered": metered,
					"reference_code": code,
					# v1.4.3 (user, 2026-12-05: "i want to remove Gas from the drop down list"): few societies supply gas,
					# so a new site starts with it off; the society admin ticks Enabled on Utility Type to offer it
					"enabled": 0 if name == "Gas" else 1,
				}
			).insert(ignore_permissions=True)
		elif not frappe.db.get_value("Utility Type", name, "reference_code"):
			frappe.db.set_value("Utility Type", name, "reference_code", code)


# Generic meter profiles for the meter readers' app (increment 65): a starting point per meter type, not a claim that any
# particular model is supported. A society's real models get their own profiles, tested on photographs of those meters.
def _reg(register_id, label, label_ur, obis, digits, decimals, feeds=None, required=1, **more):
	return {"register_id": register_id, "label": label, "label_ur": label_ur, "obis": obis, "unit": "kWh", "kind": "Cumulative",
	        "integer_digits": digits, "decimals": decimals, "required": required, "maps_to": feeds, **more}


# Increment 71: the profile for every meter that has none of its own. Registers are found by what the display shows beside the
# value (OBIS code or label), never by a model; limits are wide (the meter's dial digits come from its record, decimals up to 3);
# which registers a reading needs comes from the meter's type. Phones learn each meter's decimals from its own readings.
UNIVERSAL = "UNIVERSAL"
# MDI is asked of every meter but required only where the meter shows it: not on single-phase house meters (user, 2026-12-04, after
# the field app's first test on staging: "Yes, optional"; until then every meter required it, user 2026-12-01)
MDI_REQUIRED_FOR = "Three Phase, TOU, Net Metering, Bulk / Check Meter"
# increment 72 (user, 2026-12-01): "MDI will be recorded for every meter"; "Net metering connections have import/export peak and off
# peak readings separately". Billing still takes the totals (import, export) and MDI; peak and off-peak are kept with the session.
UNIVERSAL_TOU_ROWS = [
	_reg("KWH_PEAK", "Peak kWh (import)", "پیک یونٹ (درآمد)", "1.8.1", 8, 0, direction="Import", tou_band="PEAK", display_ids="T1", max_decimals=3,
	     required_for="TOU, Net Metering"),
	_reg("KWH_OFFPEAK", "Off-peak kWh (import)", "آف پیک یونٹ (درآمد)", "1.8.2", 8, 0, direction="Import", tou_band="OFFPEAK", display_ids="T2",
	     max_decimals=3, required_for="TOU, Net Metering"),
	_reg("KWH_EXPORT_PEAK", "Peak kWh (export)", "پیک یونٹ (برآمد)", "2.8.1", 8, 0, direction="Export", tou_band="PEAK", max_decimals=3,
	     required_for="Net Metering"),
	_reg("KWH_EXPORT_OFFPEAK", "Off-peak kWh (export)", "آف پیک یونٹ (برآمد)", "2.8.2", 8, 0, direction="Export", tou_band="OFFPEAK", max_decimals=3,
	     required_for="Net Metering"),
]
UNIVERSAL_EXTRA = ('{"relations": [{"type": "SUM", "total": "KWH_TOTAL", "parts": ["KWH_PEAK", "KWH_OFFPEAK"], "tolerance": 1.0}, '
                   '{"type": "SUM", "total": "KWH_EXPORT", "parts": ["KWH_EXPORT_PEAK", "KWH_EXPORT_OFFPEAK"], "tolerance": 1.0}]}')
METER_PROFILES = [
	{"profile_id": UNIVERSAL, "manufacturer": "Any", "model": "Any meter: registers found by what the display shows", "category": "Multifunction",
	 "cycling": 1, "extra": UNIVERSAL_EXTRA,
	 "registers": [
		_reg("KWH_TOTAL", "kWh (total / import)", "کل / درآمد یونٹ", "1.8.0", 8, 0, "Present Reading", direction="Import", display_ids="IMP",
		     max_decimals=3, required_for="All"),
		*UNIVERSAL_TOU_ROWS[:2],
		_reg("KWH_EXPORT", "Export kWh", "برآمد یونٹ", "2.8.0", 8, 0, "Export Reading", direction="Export", display_ids="EXP", max_decimals=3,
		     required_for="Net Metering"),
		*UNIVERSAL_TOU_ROWS[2:],
		_reg("KVARH_TOTAL", "kVArh", "kVArh", "3.8.0", 8, 0, required=0, unit="kVArh", max_decimals=3),
		_reg("MDI_KW", "MDI (kW)", "ایم ڈی آئی", "1.6.0", 4, 0, "Maximum Demand (kW)", unit="kW", kind="Demand", display_ids="MD", max_decimals=3,
		     required_for=MDI_REQUIRED_FOR)]},
	{"profile_id": "GENERIC-1P", "manufacturer": "Generic", "model": "Single-phase static meter, one kWh register", "category": "Single Phase",
	 "registers": [_reg("KWH_TOTAL", "Total kWh", "کل یونٹ", "1.8.0", 5, 1, "Present Reading", direction="Import")]},
	{"profile_id": "GENERIC-3P-TOU", "manufacturer": "Generic", "model": "Three-phase LT TOU meter with OBIS identifiers", "category": "LT TOU", "cycling": 1,
	 "extra": '{"relations": [{"type": "SUM", "total": "KWH_TOTAL", "parts": ["KWH_PEAK", "KWH_OFFPEAK"], "tolerance": 1.0}]}',
	 "registers": [_reg("KWH_TOTAL", "Total kWh", "کل یونٹ", "1.8.0", 6, 2, "Present Reading", direction="Import"),
	               _reg("KWH_PEAK", "Peak kWh", "پیک یونٹ", "1.8.1", 6, 2, direction="Import", tou_band="PEAK", display_ids="T1"),
	               _reg("KWH_OFFPEAK", "Off-peak kWh", "آف پیک یونٹ", "1.8.2", 6, 2, direction="Import", tou_band="OFFPEAK", display_ids="T2"),
	               _reg("KVARH_TOTAL", "Total kVArh", "کل kVArh", "3.8.0", 6, 2, required=0, unit="kVArh"),
	               _reg("MDI_KW", "MDI (kW)", "ایم ڈی آئی", "1.6.0", 3, 2, "Maximum Demand (kW)", unit="kW", kind="Demand")]},
	{"profile_id": "GENERIC-NET", "manufacturer": "Generic", "model": "Bidirectional (net-metering) meter with OBIS identifiers", "category": "Bidirectional",
	 "cycling": 1,
	 "registers": [_reg("KWH_IMPORT", "Import kWh", "درآمد یونٹ", "1.8.0", 6, 1, "Present Reading", direction="Import", display_ids="IMP"),
	               _reg("KWH_EXPORT", "Export kWh", "برآمد یونٹ", "2.8.0", 6, 1, "Export Reading", direction="Export", display_ids="EXP")]},
]


def save_phone_app_defaults():
	"""Phone App Settings: a setting added by an upgrade, never saved on this site, is saved with its default, so the form shows
	what the phones are actually told (field_v1.settings already treats a never-saved value as its default)."""
	saved = {r[0] for r in frappe.db.sql("select field from `tabSingles` where doctype = 'Phone App Settings'")}
	for f in frappe.get_meta("Phone App Settings").fields:
		if f.fieldtype in ("Check", "Int") and f.default not in (None, "") and f.fieldname not in saved:
			frappe.db.set_single_value("Phone App Settings", f.fieldname, f.default, update_modified=False)


def create_default_meter_profiles():
	for p in METER_PROFILES:
		if not frappe.db.exists("Meter Profile", p["profile_id"]):
			frappe.get_doc({"doctype": "Meter Profile", "status": "Published", **p}).insert(ignore_permissions=True)
	if not frappe.db.get_single_value("Phone App Settings", "token_days"):
		s = frappe.get_doc("Phone App Settings")  # its defaults, saved once so the policy has values
		s.update({"photo_for_manual": 1, "photo_for_abnormal": 1, "gps_tolerance_m": 150, "token_days": 30, "offline_days": 7})
		s.save(ignore_permissions=True)
