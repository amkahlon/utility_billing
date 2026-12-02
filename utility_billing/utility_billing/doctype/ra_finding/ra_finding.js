// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// RA Finding: open the account or subject, acknowledge, escalate, and close with a result (FS-RA-09; increment 83).
frappe.ui.form.on("RA Finding", {
	refresh(frm) {
		if (frm.doc.connection) {
			frm.add_custom_button(__("Open Account"), () => frappe.set_route("Form", "Connection", frm.doc.connection));
		}
		if (frm.doc.status === "Open" && !frm.is_new()) {
			frm.add_custom_button(__("Acknowledge"), () => {
				frm.set_value("status", "Acknowledged");
				frm.save();
			});
		}
		if (!["Closed", "Escalated"].includes(frm.doc.status) && !frm.is_new()) {
			frm.add_custom_button(__("Escalate"), () => {
				frappe.prompt([
					{ fieldname: "escalated_to", fieldtype: "Link", label: __("Escalate To"), options: "User", reqd: 1 },
					{ fieldname: "escalation_reason", fieldtype: "Small Text", label: __("Why"), reqd: 1 },
				], (v) => {
					frm.set_value({ ...v, status: "Escalated" });
					frm.save();
				}, __("Escalate the finding"), __("Escalate"));
			});
		}
		if (frm.doc.status !== "Closed" && !frm.is_new()) {
			frm.add_custom_button(__("Close with Result"), () => {
				frappe.prompt([
					{ fieldname: "result", fieldtype: "Select", label: __("Result"), reqd: 1,
					  options: "Detection bill\nBill revision\nCorrection\nMaster data fixed\nNo issue\nOther" },
					{ fieldname: "result_doctype", fieldtype: "Link", label: __("Settled By (Type)"), options: "DocType" },
					{ fieldname: "result_document", fieldtype: "Dynamic Link", label: __("Settled By"), options: "result_doctype" },
					{ fieldname: "amount_recovered", fieldtype: "Currency", label: __("Amount Recovered") },
					{ fieldname: "notes", fieldtype: "Small Text", label: __("What was done") },
				], (v) => {
					frm.set_value({ ...v, status: "Closed", notes: [frm.doc.notes, v.notes].filter(Boolean).join("\n") });
					frm.save();
				}, __("Close the finding"), __("Close"));
			});
		}
	},
});
