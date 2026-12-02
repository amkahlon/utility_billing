// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// AI Settings: the society's AI Add-on licence, each feature's switch, and this month's use against the society's limits (increment 78).
frappe.ui.form.on("AI Settings", {
	refresh(frm) {
		const $w = frm.get_field("licence_html").$wrapper.empty();
		if (!frm.doc.society) return;
		const e = frappe.utils.escape_html;
		const LABEL = { Insights: __("Insights summary"), Ask: __("Ask your data"), Anomaly: __("Written explanations") };
		const COLOUR = { Active: "green", Trial: "blue", Suspended: "red", Expired: "red", "Not started": "orange", "Not subscribed": "gray" };
		frappe.xcall("utility_billing.utility_billing.ai.status", { society: frm.doc.society }).then((r) => {
			const l = r.licence;
			const usable = ["Active", "Trial"].includes(l.state);
			const until = l.to_date && usable ? " " + __("until {0}", [frappe.datetime.str_to_user(l.to_date)]) : "";
			const billing = l.billing && l.state === "Active" ? ` · ${e(__(l.billing))}` : "";
			// the key (increment 79): SoftVerx's, inside the add-on up to its cap, or the society's own entered below
			const softverx = r.key_source === "SoftVerx key";
			frm.toggle_display("api_key", !softverx);
			const key = !usable ? "" : softverx
				? `<div class="text-muted small" style="margin-top:4px">${__("AI use is included in the add-on (SoftVerx key), up to USD {0} a month.", [(l.cost_cap_usd || 0).toFixed(2)])}${l.has_key ? "" : " " + __("The key hasn't reached this site yet.")}</div>`
				: `<div class="text-muted small" style="margin-top:4px">${__("The society pays the AI provider with its own key, entered below.")}</div>`;
			const rows = r.features.map((f) => {
				const note = !usable ? "—" : f.on ? __("In use") : f.switched_on ? (softverx ? __("Waiting for the SoftVerx key") : __("Needs the API key")) : __("Switched off below");
				return `<tr><td>${LABEL[f.feature]}</td><td class="text-muted">${note}</td></tr>`;
			}).join("");
			const limit = (used, cap) => (cap ? __("{0} of {1}", [used, cap]) : used);
			$w.html(`<div class="ub-ai-licence" style="margin-bottom:12px">
				<div style="margin-bottom:8px"><b>${__("AI Add-on")}</b> &nbsp;<span class="indicator-pill ${COLOUR[l.state] || "gray"}">${e(__(l.state))}${e(until)}</span>${billing}
					${l.refusal ? `<div class="text-muted small" style="margin-top:4px">${e(l.refusal)}</div>` : ""}${key}</div>
				<table class="table table-bordered" style="margin-bottom:6px"><tbody>${rows}</tbody></table>
				<div class="text-muted small">${__("This month")}: ${__("{0} calls", [limit(r.calls, r.call_limit)])} · USD ${limit(r.cost_usd.toFixed(2), r.cost_limit ? r.cost_limit.toFixed(2) : 0)}</div>
				${r.warning ? `<div class="alert alert-warning" style="margin:8px 0 0">${e(r.warning)}</div>` : ""}</div>`);
		});
	},
});
