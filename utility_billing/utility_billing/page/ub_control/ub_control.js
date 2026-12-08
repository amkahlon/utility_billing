// The SoftVerx control site's overview (user, 2026-12-04: "control site should have only its relevant menu options"; "go with the
// proposed control site menu"): clients, their modules, what is owed to SoftVerx, usage received and the society directory.
frappe.pages["ub-control"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Overview"), single_column: true });
	$(wrapper).addClass("ub-page");
	const $root = $('<div class="ub-root"></div>').appendTo($(wrapper).find(".layout-main-section"));
	const e = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const money = (v, cur) => format_currency(v || 0, cur || "PKR");
	const tile = (label, value, note, route) => `<div class="ub-card" ${route ? `data-route="${e(route)}" style="cursor:pointer"` : ""}>
		<div class="text-muted" style="font-size:12px">${e(label)}</div><div style="font-size:26px;font-weight:600;margin:4px 0">${value}</div>
		<div class="text-muted" style="font-size:12px">${e(note || "")}</div></div>`;
	frappe.xcall("utility_billing.utility_billing.licensing.control_overview").then((r) => {
		const mods = r.modules.map((m) => `<tr><td>${e(__(m.module))}</td><td class="num">${m.societies}</td><td class="num">${m.trial}</td><td class="num">${m.suspended}</td></tr>`).join("");
		$root.html(`
			<div class="ub-head"><div><div class="ub-hello">${__("SoftVerx Control Site")}</div><h1>${__("Overview")}</h1>
				<p>${__("Clients, their modules, what is owed to SoftVerx and the society directory.")}</p></div></div>
			<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;margin-bottom:12px">
				${tile(__("Active clients"), r.clients.active, __("{0} suspended, {1} ended", [r.clients.suspended, r.clients.ended]), "List/Licence Client")}
				${tile(__("Societies with modules"), r.societies, __("Across all clients"), "List/Licence Client")}
				${tile(__("Owed to SoftVerx"), money(r.invoices.outstanding, r.currency), __("{0} invoices unpaid, {1} overdue", [r.invoices.unpaid, r.invoices.overdue]), "List/Licence Invoice")}
				${tile(__("Usage received"), r.usage.months, __("Latest month: {0}", [r.usage.latest || "-"]), "List/Licence Usage")}
				${tile(__("Society directory"), r.directory, __("Societies the resident app can find"), "List/Society Directory Entry")}
			</div>
			<section class="ub-card"><div class="ub-cardhead"><h2>${__("Modules")}</h2></div>
				<table class="table table-sm"><thead><tr><th>${__("Module")}</th><th class="num">${__("Societies")}</th><th class="num">${__("On trial")}</th><th class="num">${__("Suspended")}</th></tr></thead>
				<tbody>${mods || `<tr><td colspan="4" class="text-muted">${__("No modules yet.")}</td></tr>`}</tbody></table></section>`);
		$root.find("[data-route]").on("click", function () { frappe.set_route($(this).data("route")); });
	}).catch((err) => {
		let msg = __("This overview is only on the SoftVerx control site.");
		try { msg = JSON.parse(JSON.parse(err._server_messages)[0]).message || msg; } catch (x) { /* keep the default */ }
		const put = (m) => $root.html(`<div class="ub-card ub-empty">${frappe.utils.escape_html($("<div>").html(String(m)).text())}</div>`);
		put(msg);
		// the desk shows the server's own message in a dialog just after this: move it onto the page
		setTimeout(() => {
			const shown = $(".modal:visible .msgprint").last().text().trim();
			if (shown) put(shown);
			$(".modal:visible .btn-modal-close").click();
		}, 400);
	});
};
