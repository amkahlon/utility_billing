// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Stable loader (as the home dashboard's): the code lives in public/js/ub_service_dashboard.js, fetched with the server's UI version.
frappe.pages["ub-service-dashboard"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Customer Services Dashboard"), single_column: true });
	$(wrapper).addClass("ub-page");
	$.ajax({ url: `/assets/utility_billing/js/ub_service_dashboard.js?v=${frappe.boot.ub_ui_version || ""}`, dataType: "script", cache: true }).done(() => {
		wrapper.ub_service = new window.UtilityBillingServiceDashboard(wrapper);
		wrapper.ub_service.load();
	});
};

frappe.pages["ub-service-dashboard"].on_page_show = function (wrapper) {
	wrapper.ub_service && wrapper.ub_service.load();
};
