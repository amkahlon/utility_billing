// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Unsaved changes (v1.6; user, 2026-12-06: "if some field/value has been changed on a page e.g. on society page, and user clicks on
// another page without saving it, system should popup a warning message and confirmation message"). The desk keeps quiet when a
// form with unsaved changes is left for another page; the browser only asks when the tab is closed or reloaded. Here every move
// away from such a form (a link, the menu, the search bar, the browser's Back and Forward) first asks: stay, or leave without
// saving. Leaving drops the changes, so the form shows the saved record when it is opened again.
(function () {
	if (!window.frappe || !frappe.router || !frappe.session || frappe.session.user === "Guest") return;
	const SETTLE_MS = 1500;  // a new form's own scripts fill defaults as it opens: those aren't the user's changes
	const seen = {};      // "DocType/name" -> when the form was first on screen
	const touched = {};   // "DocType/name" -> the user changed something
	let form_url = null;  // the address of the form on screen, to put back when Back is pressed
	let asking = false;
	let let_through = false;

	const key = (frm) => `${frm.doctype}/${frm.docname}`;

	function on_screen() {
		const frm = window.cur_frm;
		const r = frappe.get_route ? frappe.get_route() : [];
		if (!frm || !frm.doc || !r || r[0] !== "Form" || r[1] !== frm.doctype || String(r[2]) !== String(frm.docname)) return null;
		return frm;
	}

	/** The form on screen, when it holds changes the user made and hasn't saved. */
	function unsaved() {
		const frm = on_screen();
		if (!frm || !frm.doc.__unsaved || frm.is_saving) return null;
		// a new record is "unsaved" from the start: it counts once the user has put something in it
		if (frm.doc.__islocal && !touched[key(frm)]) return null;
		return frm;
	}

	function note() {
		const frm = on_screen();
		if (!frm) { form_url = null; return; }
		form_url = window.location.pathname + window.location.search;
		if (!seen[key(frm)]) seen[key(frm)] = Date.now();
	}
	frappe.router.on("change", note);

	$(document).on("dirty", () => {
		const frm = on_screen();
		if (!frm) return;
		const k = key(frm);
		form_url = window.location.pathname + window.location.search;
		if (!seen[k]) seen[k] = Date.now();
		else if (Date.now() - seen[k] > SETTLE_MS) touched[k] = true;
	});
	$(document).on("input change paste", ".form-layout input, .form-layout textarea, .form-layout select, .form-layout [contenteditable]", () => {
		const frm = on_screen();
		if (frm) touched[key(frm)] = true;
	});

	function drop(frm) {
		const k = key(frm);
		delete touched[k]; delete seen[k];
		removeEventListener("beforeunload", frm.beforeUnloadListener, { capture: true });
		frappe.model.remove_from_locals(frm.doctype, frm.docname);
	}

	function ask(frm, leave, stay) {
		if (asking) return;
		asking = true;
		let left = false;
		const d = new frappe.ui.Dialog({
			title: __("Unsaved changes"),
			indicator: "orange",
			fields: [{ fieldtype: "HTML", options: `<p>${__("You have changed this page and haven't saved it.")}</p><p class="text-muted">${
				__("If you leave now, your changes will be lost.")}</p>` }],
			primary_action_label: __("Stay on this page"),
			primary_action: () => d.hide(),
			secondary_action_label: __("Leave without saving"),
			secondary_action: () => { left = true; d.hide(); },
		});
		d.onhide = () => {
			asking = false;
			if (left) { drop(frm); leave(); } else stay && stay();
		};
		d.$wrapper.addClass("ub-leave-dialog");
		d.show();
	}

	// links, the menu, the search bar, buttons: everything inside the desk goes through here
	const push_state = frappe.router.push_state;
	frappe.router.push_state = function (path, query_params = "") {
		const frm = let_through ? null : unsaved();
		if (!frm || (this.path_on_screen() === path && window.location.search === query_params)) return push_state.call(this, path, query_params);
		const flags = Object.assign({}, frappe.route_flags), options = frappe.route_options;
		frappe.route_options = null;  // they were for the page that isn't being opened yet
		ask(frm, () => {
			frappe.route_flags = flags; frappe.route_options = options;
			let_through = true;
			try { push_state.call(this, path, query_params); } finally { let_through = false; frappe.route_flags = {}; }
		});
	};

	// the browser's Back and Forward: the address has already changed when the desk is told to draw it, so the form's address is
	// put back and the question asked. `route` is where the desk draws whatever the address says, whoever changed it.
	const route = frappe.router.route;
	frappe.router.route = function () {
		const frm = let_through ? null : unsaved();
		const here = window.location.pathname + window.location.search;
		if (!frm || !form_url || here === form_url) return route.apply(this, arguments);
		const path = window.location.pathname, query = window.location.search;
		history.pushState(null, null, form_url);
		ask(frm, () => {
			let_through = true;
			try { push_state.call(this, path, query); } finally { let_through = false; }
		});
		return Promise.resolve();
	};

	frappe.ub_leave = { unsaved, touched };  // for the tests
})();
