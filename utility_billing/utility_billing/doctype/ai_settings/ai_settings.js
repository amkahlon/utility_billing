// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// AI Settings: what the site's licence allows for each feature, and this month's use against the society's limits (increment 78).
frappe.ui.form.on("AI Settings", {
	refresh(frm) {
		const $w = frm.get_field("licence_html").$wrapper.empty();
		if (!frm.doc.society) return;
		const e = frappe.utils.escape_html;
		const LABEL = { Insights: __("Insights summary"), Ask: __("Ask your data"), Anomaly: __("Written explanations") };
		const COLOUR = { Active: "green", Trial: "blue", Suspended: "red", Expired: "red", "Not started": "orange", "Not subscribed": "gray" };
		frappe.xcall("utility_billing.utility_billing.ai.status", { society: frm.doc.society }).then((r) => {
			const rows = r.features.map((f) => {
				const until = f.to_date && ["Active", "Trial"].includes(f.state) ? " " + __("until {0}", [frappe.datetime.str_to_user(f.to_date)]) : "";
				const note = f.refusal ? e(f.refusal) : f.on ? __("In use") : f.switched_on ? __("Needs the API key") : __("Licensed; switched off below");
				return `<tr><td>${LABEL[f.feature]}</td><td><span class="indicator-pill ${COLOUR[f.state] || "gray"}">${e(__(f.state))}${e(until)}</span></td><td class="text-muted">${note}</td></tr>`;
			}).join("");
			const limit = (used, cap) => (cap ? __("{0} of {1}", [used, cap]) : used);
			$w.html(`<div class="ub-ai-licence" style="margin-bottom:12px">
				<table class="table table-bordered" style="margin-bottom:6px"><thead><tr><th>${__("AI add-on")}</th><th>${__("Licence")}</th><th></th></tr></thead><tbody>${rows}</tbody></table>
				<div class="text-muted small">${__("This month")}: ${__("{0} calls", [limit(r.calls, r.call_limit)])} · USD ${limit(r.cost_usd.toFixed(2), r.cost_limit ? r.cost_limit.toFixed(2) : 0)}</div>
				${r.warning ? `<div class="alert alert-warning" style="margin:8px 0 0">${e(r.warning)}</div>` : ""}</div>`);
		});
	},
});
