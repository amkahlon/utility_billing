// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Customer Services Dashboard (increment 90; DSH-01 to 03). Every figure comes from utility_billing.utility_billing.servicedash.get,
// worked out from the records the user may see, and opens the list behind it (AT-17): click a tile or a row.
(() => {
	const e = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const TABS = [["complaints", __("Complaints")], ["services", __("Customer services")], ["field", __("Field work")]];

	window.UtilityBillingServiceDashboard = class UtilityBillingServiceDashboard {
		constructor(wrapper) {
			this.$root = $('<div class="ub-root ub-dash ub-svc"></div>').appendTo($(wrapper).find(".layout-main-section"));
			this.society = null;
			this.tab = "complaints";
			this.data = null;
			const $r = this.$root;
			$r.on("change", ".ub-society", (ev) => { this.society = ev.target.value; this.load(); });
			$r.on("click", "[data-tab]", (ev) => { this.tab = $(ev.currentTarget).attr("data-tab"); this.load(); });
			$r.on("click", ".ub-refresh", () => this.load());
			$r.on("click keydown", "[data-open]", (ev) => {
				if (ev.type === "keydown" && ev.key !== "Enter" && ev.key !== " ") return;
				this.open(JSON.parse($(ev.currentTarget).attr("data-open")));
			});
		}

		load() {
			if (!this.data) this.$root.html('<div class="ub-card ub-dcard"><div class="ub-skeleton s-line"></div><div class="ub-skeleton s-line"></div></div>');
			else this.$root.find(".ub-refresh").addClass("is-busy");
			const asked = (this.asked = (this.asked || 0) + 1);
			frappe.xcall("utility_billing.utility_billing.servicedash.get", { society: this.society, tab: this.tab })
				.then((d) => {
					if (asked !== this.asked) return;
					this.data = d;
					this.society = d.society || this.society;
					this.$root.html(this.render(d));
				})
				.catch(() => this.$root.html(`<div class="ub-card ub-empty">${__("The dashboard could not be loaded.")}</div>`));
		}

		open(target) {
			// the list's own filters, so the records shown are the ones counted
			const filters = Object.entries(target.filters || {}).map(([k, v]) => (Array.isArray(v) ? [target.doctype, k, v[0], v[1]] : [target.doctype, k, "=", v]));
			frappe.route_options = null;
			frappe.set_route("List", target.doctype).then(() => {
				const lv = cur_list;
				if (!lv || lv.doctype !== target.doctype) return;
				lv.filter_area.clear(false).then(() => lv.filter_area.add(filters));
			});
		}

		render(d) {
			const opt = (d.societies || []).map((s) => `<option value="${e(s.name)}" ${s.name === d.society ? "selected" : ""}>${e(s.label)}</option>`).join("");
			const head = `<header class="ub-dh">
				<div class="ub-dh-title">
					<div class="ub-dh-eyebrow">${e(d.society_name || d.society || "")}${d.data_label ? ` <span class="ub-badge">${e(d.data_label)}</span>` : ""}</div>
					<h1>${__("Customer services")}</h1>
					<p>${d.month_label ? __("Today and {0}", [e(d.month_label)]) : ""}</p>
				</div>
				<div class="ub-dh-tools">
					${opt ? `<label class="ub-slicer"><span>${__("Society")}</span><select class="ub-select ub-society">${opt}</select></label>` : ""}
					<button class="ub-btn ub-btn-ghost ub-refresh" title="${__("Count again")}">${__("Updated {0}", [e(d.updated || "")])}</button>
				</div>
			</header>
			<div class="ub-seg ub-svc-tabs" role="tablist">${TABS.map(([k, label]) => `<button role="tab" aria-selected="${k === this.tab}" data-tab="${k}" class="${k === this.tab ? "on" : ""}">${e(label)}</button>`).join("")}</div>`;
			if (d.empty) return `${head}<div class="ub-card ub-empty">${e(d.message)}</div>`;
			return `${head}
			<div class="ub-svc-tiles">${(d.tiles || []).map((t) => this.tile(t)).join("")}</div>
			<div class="ub-svc-tables">${(d.tables || []).map((t) => this.table(t)).join("")}</div>`;
		}

		tile(t) {
			const go = t.drill ? ` data-open='${e(JSON.stringify(t.drill))}' role="button" tabindex="0"` : "";
			return `<article class="ub-card ub-svc-tile ${t.drill ? "is-link" : "is-flat"} ${t.tone ? `tone-${e(t.tone)}` : ""}"${go} aria-label="${e(t.label)}: ${e(t.value)}">
				<div class="ub-svc-label">${e(t.label)}</div>
				<div class="ub-svc-value">${e(t.value)}</div>
				${t.note ? `<div class="ub-svc-note">${e(t.note)}</div>` : ""}
			</article>`;
		}

		table(t) {
			const cols = t.columns || [];
			const rows = (t.rows || []).length
				? t.rows.map((r) => `<tr data-open='${e(JSON.stringify(r.drill))}' tabindex="0" role="button">${r.cells
						.map((c, i) => `<td class="${i ? "num" : ""}">${e(c)}</td>`).join("")}</tr>`).join("")
				: `<tr><td colspan="${cols.length}" class="muted">${__("Nothing to show.")}</td></tr>`;
			return `<section class="ub-card ub-dcard ub-svc-table">
				<div class="ub-dcard-head"><div><h2>${e(t.title)}</h2>${t.sub ? `<div class="ub-dsub">${e(t.sub)}</div>` : ""}</div></div>
				<div class="ub-tblwrap"><table class="ub-dtbl"><thead><tr>${cols.map((c, i) => `<th class="${i ? "num" : ""}">${e(c)}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>
			</section>`;
		}
	};
})();
