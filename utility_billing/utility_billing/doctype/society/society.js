// Copyright (c) 2026, SoftVerx and contributors
// For license information, please see license.txt

// Society: the go-live checklist (FS-CLT-10) is one click away.
frappe.ui.form.on("Society", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Onboarding Checklist"), () =>
			frappe
				.call({ method: "utility_billing.utility_billing.onboarding.open_for", args: { society: frm.doc.name } })
				.then((r) => frappe.set_route("Form", "Society Onboarding", r.message))
		);
		// What the society's licence includes (increment 87): shown here, switched only by SoftVerx.
		frappe.call({ method: "utility_billing.utility_billing.licensing.my_modules", args: { society: frm.doc.name } }).then((r) => {
			const esc = frappe.utils.escape_html;
			const colour = { Active: "green", Trial: "blue", Suspended: "red", Expired: "red", "Not started": "orange", "Not subscribed": "gray" };
			const rows = (r.message || []).map((m) => `<tr><td>${esc(m.module)}</td>
				<td><span class="indicator-pill ${colour[m.state] || "gray"}">${esc(__(m.state))}</span></td>
				<td class="text-muted">${m.to_date ? esc(__("until {0}", [frappe.datetime.str_to_user(m.to_date)])) : esc(m.note || "")}</td></tr>`).join("");
			frm.fields_dict.modules_html.$wrapper.html(`<table class="table table-bordered" style="max-width:640px"><tbody>${rows}</tbody></table>`);
		});
	},
});
