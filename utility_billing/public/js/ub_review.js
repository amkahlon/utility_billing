// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Reading review (FS-RDG-06 to 09), designed after the mock-up "Reading review" (2026-11-16): the cycle's flagged readings as one queue,
// filtered by route and exception, and the chosen reading beside it: photo, reader, when it was taken, what the checks found and what
// approving it will do; approve, correct or send for a re-read. Data: utility_billing.utility_billing.reading_review.

window.UtilityBillingReadingReview = class UtilityBillingReadingReview {
	constructor(wrapper) {
		this.$root = $('<div class="ub-root ub-rv"></div>').appendTo($(wrapper).find(".layout-main-section"));
		this.d = null;
		this.sel = null;
		this.q = { cycle: null, route: "", code: "" };
		const root = this.$root;
		root.on("change", ".ub-rv-f", (e) => {
			const f = $(e.target).attr("data-f");
			this.q[f] = e.target.value;
			// each filter narrows the next: a new cycle or route offers only its own exception types (and routes)
			if (f === "cycle") Object.assign(this.q, { route: "", code: "" });
			if (f === "route") this.q.code = "";
			this.load();
		});
		root.on("click", ".ub-rv-row", (e) => {
			this.sel = $(e.currentTarget).attr("data-n");
			this.paint();
		});
		root.on("click", ".ub-rv-approve", () => this.decide("approve"));
		root.on("click", ".ub-rv-correct", () => this.decide("correct"));
		root.on("click", ".ub-rv-reread", () => this.decide("reread"));
		root.on("click", ".ub-rv-many", () => this.approve_many());
		// v1.5 (FS-AI-04): a vision model reads the photo of a typed or unsure value; the reading itself never changes
		root.on("click", ".ub-rv-look", () => frappe.call({ method: "utility_billing.utility_billing.ai_office.second_look", args: { reading: this.sel },
			freeze: true, freeze_message: __("Reading the photo…") }).then(() => this.load(this.q.cycle)));
		root.on("click", ".ub-link", (e) => {
			const [dt, name] = $(e.currentTarget).attr("data-go").split("|");
			frappe.set_route(name ? ["Form", dt, name] : ["List", dt]);
		});
		document.addEventListener("keydown", (e) => {
			if (frappe.get_route_str() !== "ub-review" || !this.d || ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
			const rows = this.d.rows;
			const i = rows.findIndex((r) => r.name === this.sel);
			if (e.key === "ArrowDown" || e.key === "j") this.pick(rows[Math.min(i + 1, rows.length - 1)]);
			if (e.key === "ArrowUp" || e.key === "k") this.pick(rows[Math.max(i - 1, 0)]);
		});
	}

	esc(v) {
		return frappe.utils.escape_html(v == null ? "" : String(v));
	}
	n(v) {
		return v === null || v === undefined || v === "" ? "—" : Math.round(Number(v)).toLocaleString("en-US");
	}

	pick(r) {
		if (!r) return;
		this.sel = r.name;
		this.paint();
	}

	load(cycle) {
		if (cycle) this.q.cycle = cycle;
		frappe.xcall("utility_billing.utility_billing.reading_review.queue", this.q).then((d) => {
			this.d = d;
			this.q.cycle = d.cycle;
			if (!d.rows || !d.rows.some((r) => r.name === this.sel)) this.sel = d.rows && d.rows.length ? d.rows[0].name : null;
			this.paint();
		});
	}

	paint() {
		const d = this.d;
		if (!d.cycle) return this.$root.html(`<div class="ub-card ub-empty">${__("No reading cycle yet.")}</div>`);
		// the colour says how much the checks matter (increment 80): High red, Medium amber, Low grey
		const tone = (r) => ({ High: "red", Medium: "amber", Low: "gray" }[r.severity] || (r.exception_code ? "amber" : "red"));
		const cycles = d.cycles.map((c) => `<option value="${this.esc(c.name)}" ${c.name === d.cycle ? "selected" : ""}>${this.esc(c.utility)} ${this.esc(moment(c.billing_month).format("MMMM YYYY"))}${c.status === "Closed" ? " (" + __("closed") + ")" : ""}</option>`).join("");
		const list = d.rows.length
			? `<div style="overflow-x:auto"><table class="ub-tbl ub-rv-list"><thead><tr><th>${__("House / meter")}</th><th>${__("Flag")}</th><th class="num">${__("Previous")}</th>
				<th class="num">${__("Present")}</th><th class="num">${__("Units")}</th><th class="num">${__("Expected")}</th></tr></thead><tbody>${d.rows
					.map((r) => `<tr class="ub-rv-row ${r.name === this.sel ? "on" : ""}" data-n="${this.esc(r.name)}">
						<td><b>${this.esc(r.house)}</b><div class="sub">${this.esc(r.meter || "")} · ${this.esc(r.route || "")}</div></td>
						<td><span class="ub-pill ${tone(r)}">${this.esc(r.flag)}</span></td><td class="num">${this.n(r.previous_reading)}</td>
						<td class="num">${r.present_reading ? this.n(r.present_reading) : "—"}</td><td class="num">${r.present_reading ? this.n(r.units) : "—"}</td>
						<td class="num">${r.expected_high ? `${this.n(r.expected_low)}–${this.n(r.expected_high)}` : "—"}</td></tr>`)
					.join("")}</tbody></table></div>`
			: `<div class="ub-allgood">${window.ub_icon ? window.ub_icon("check") : ""} ${__("Nothing waiting for review in this cycle.")}</div>`;
		this.$root.html(`
			<div class="ub-head"><div><h1>${__("Reading review")}</h1>
				<p>${__("{0} cycle · {1} of {2} read · {3} flagged readings waiting", [this.esc(d.month_label), d.counts.done, d.counts.total, d.counts.waiting])}</p></div>
				<div class="ub-tools"><select class="ub-select ub-rv-f" data-f="cycle">${cycles}</select>
					<select class="ub-select ub-rv-f" data-f="route"><option value="">${__("All routes")}</option>${d.routes.map((r) => `<option ${r === d.route ? "selected" : ""}>${this.esc(r)}</option>`).join("")}</select>
					<select class="ub-select ub-rv-f" data-f="code"><option value="">${__("All exception types")}</option>${d.codes.map((c) => `<option ${c === d.code ? "selected" : ""}>${this.esc(c)}</option>`).join("")}</select>
						${d.can_decide && d.status !== "Closed" && d.counts.waiting ? `<button class="ub-btn ub-rv-many">${__("Approve many…")}</button>` : ""}</div></div>
			<div class="ub-rv-grid"><section class="ub-card">${list}</section><div class="ub-rv-side">${this.detail()}</div></div>`);
	}

	detail() {
		const r = this.d.rows.find((x) => x.name === this.sel);
		if (!r) return "";
		const can = this.d.can_decide;
		return `<section class="ub-card">
			<div class="ub-cardhead"><h2>${this.esc(r.house)} · ${__("meter")} ${this.esc(r.meter || "")}</h2><span class="ub-pill ${{ High: "red", Medium: "amber", Low: "gray" }[r.severity] || "amber"}">${r.severity ? this.esc(__(r.severity)) + " · " : ""}${this.esc(r.flag)}</span></div>
			${r.photo ? `<a href="${this.esc(r.photo)}" target="_blank"><img class="ub-rv-photo" src="${this.esc(r.photo)}" alt="${__("Meter photo")}"></a>`
				: `<div class="ub-rv-nophoto">${__("No photo with this reading")}</div>`}
			<dl class="ub-c360-dl">
				<dt>${__("Account")}</dt><dd><a class="ub-link" data-go="Connection|${this.esc(r.connection)}">${this.esc(r.connection)}</a> · ${this.esc(r.consumer_name || "")}</dd>
				<dt>${__("Reader")}</dt><dd>${this.esc(r.reader || __("not assigned"))}${r.route ? ", " + __("route {0}", [this.esc(r.route)]) : ""}</dd>
				<dt>${__("Taken")}</dt><dd>${r.reading_date ? this.esc(moment(r.reading_date).format("D MMM YYYY")) : "—"} · ${this.esc(__(r.source || ""))}</dd>
				<dt>${__("Usual")}</dt><dd>${r.expected_average ? __("about {0} units ({1}–{2})", [this.n(r.expected_average), this.n(r.expected_low), this.n(r.expected_high)]) : "—"}</dd>
				${r.camera && r.camera.length ? `<dt>${__("How it was read")}</dt><dd>${r.camera.map((v) => this.esc(v.source === "OCR"
					? __("{0}: {1} by the camera{2}", [v.register, v.value, v.sure != null ? " (" + __("{0}% sure", [v.sure]) + ")" : ""])
					: __("{0}: {1} typed{2}", [v.register, v.value, v.camera_read ? " (" + __("the camera read {0}", [v.camera_read]) + (v.sure != null ? ", " + __("{0}% sure", [v.sure]) : "") + ")" : ""]))).join("<br>")}</dd>` : ""}
				${(r.camera || []).some((v) => v.second_look) ? `<dt>${__("Second look (AI)")}</dt><dd>${r.camera.filter((v) => v.second_look).map((v) => this.esc(
					v.second_look === "Unreadable" ? __("{0}: the photo couldn't be read{1}", [v.register, v.second_look_note ? " (" + v.second_look_note + ")" : ""])
					: v.second_look === "Agrees" ? __("{0}: the photo shows {1}, as entered", [v.register, v.second_look_value])
					: __("{0}: the photo shows {1}, not {2}", [v.register, v.second_look_value, v.value]))).join("<br>")}</dd>` : ""}
				${this.d.photo_check && (r.camera || []).some((v) => v.wants_look && !v.second_look) ? `<dt></dt><dd><button class="ub-btn ub-rv-look">${__("Second look at the photo (AI)")}</button></dd>` : ""}
				${r.earlier_corrections ? `<dt>${__("Earlier corrections")}</dt><dd>${this.esc(__("{0} of this account's readings in the 6 months before were corrected in the office", [r.earlier_corrections]))}</dd>` : ""}
				${r.checks ? `<dt>${__("Checks found")}</dt><dd>${this.esc(r.checks).replace(/\n/g, "<br>")}</dd>` : ""}
				${r.review_note ? `<dt>${__("Note")}</dt><dd>${this.esc(r.review_note)}</dd>` : ""}
			</dl>
			<div class="ub-te-example">${this.esc(r.consequence)}</div>
			${can ? `<div class="ub-te-fields" style="grid-template-columns:1fr">
				<label>${__("Corrected reading (if the reader made an error)")}<input class="ub-select ub-rv-value" type="number" step="1" placeholder="${this.esc(r.present_reading || "")}"></label>
				<label>${__("Why (kept with the reading)")}<input class="ub-select ub-rv-note" placeholder="${__("For example: confirmed with the consumer by phone")}"></label>
					<label>${__("What you found (when approving)")}<select class="ub-select ub-rv-outcome"><option value="">${__("Choose…")}</option>${(this.d.outcomes || []).map((o) => `<option value="${this.esc(o)}" ${r.exception_code && o === "Estimated" ? "selected" : ""}>${this.esc(__(o))}</option>`).join("")}</select></label></div>
				<div class="ub-cash-actions"><button class="ub-btn ub-rv-reread">${__("Send for re-read")}</button><button class="ub-btn ub-rv-correct">${__("Save correction")}</button>
					<button class="ub-btn ub-btn-primary ub-rv-approve">${r.exception_code ? __("Approve as {0}", [this.esc(r.exception_code)]) : __("Approve as read")}</button></div>
				<div class="ub-kpi-note">${__("↑ ↓ move through the queue")}</div>` : ""}
			</section>`;
	}

	// Many flagged readings approved with one reason and one finding (increment 81; user, 2026-12-02: "bulk approval of the all types
	// of identified blockers should also be available to avoid delays"): one kind of flag, with or without the readings that carry
	// other flags too, or everything that is left, for those allowed. The route chosen on the page keeps it to that route.
	approve_many() {
		const RDG = "utility_billing.utility_billing.readings.";
		const route = this.q.route || null;
		frappe.xcall(RDG + "flag_kinds", { cycle: this.q.cycle, route }).then((k) => {
			if (!k.flagged) return frappe.msgprint(__("No flagged readings are waiting here."));
			const ALL = "*";
			const options = k.kinds.map((x) => ({ value: x.kind, label: `${x.label} (${x.only + x.with_others})` }));
			if (k.can_approve_all) options.push({ value: ALL, label: __("All flagged readings, whatever their flags ({0})", [k.flagged]) });
			const of = (kind) => k.kinds.find((x) => x.kind === kind) || { only: 0, with_others: 0 };
			const d = new frappe.ui.Dialog({
				title: route ? __("Approve many flagged readings on route {0}", [route]) : __("Approve many flagged readings"),
				fields: [
					{ fieldname: "kind", fieldtype: "Select", label: __("Which readings"), reqd: 1, options,
					  change: () => {
						const v = d.get_value("kind");
						const x = of(v);
						d.set_df_property("include_others", "hidden", v === ALL || !x.with_others ? 1 : 0);
						d.set_df_property("include_others", "label", __("Also the {0} readings that carry other flags too", [x.with_others]));
						d.set_df_property("info", "options", v === ALL
							? `<div class="text-muted small">${__("Every flagged reading here is approved as it stands, including the most serious. Look at those marked High first.")}</div>`
							: `<div class="text-muted small">${__("{0} readings carry only this flag.", [x.only])}</div>`);
					  } },
					{ fieldname: "info", fieldtype: "HTML" },
					{ fieldname: "include_others", fieldtype: "Check", label: __("Also the readings that carry other flags too"), hidden: 1 },
					{ fieldname: "outcome", fieldtype: "Select", label: __("What you found"), reqd: 1, options: k.outcomes.filter((o) => o !== "Data error") },
					{ fieldname: "note", fieldtype: "Small Text", label: __("Why these readings are accepted"), reqd: 1,
					  description: __("Kept on each reading with your name, the time and what you found.") },
				],
				primary_action_label: __("Approve as Read"),
				primary_action: (v) => {
					const x = of(v.kind);
					const total = v.kind === ALL ? k.flagged : x.only + (v.include_others ? x.with_others : 0);
					if (!total) return frappe.msgprint(__("No reading carries only this flag. Tick the box to include those with other flags too."));
					d.hide();
					frappe.confirm(__("Approve {0} flagged readings as read?", [total]), () => this.approve_run(RDG, { ...v, route }, total));
				},
			});
			d.show();
		});
	}

	approve_run(RDG, v, total) {
		const title = __("Approving the readings");
		let done = 0;
		const end = (message, indicator) => {
			frappe.hide_progress();
			frappe.show_alert({ message, indicator }, 8);
			this.load();
		};
		const next = () =>
			frappe.xcall(RDG + "approve_kind", { cycle: this.q.cycle, kind: v.kind, note: v.note, outcome: v.outcome, include_others: v.include_others ? 1 : 0,
				route: v.route, limit: 200 }).then(
				(r) => {
					done += r.approved;
					frappe.show_progress(title, done, Math.max(total, done), __("{0} of {1}", [done, Math.max(total, done)]));
					if (r.remaining && r.approved) return next();
					end(done === 1 ? __("1 reading approved.") : __("{0} readings approved.", [done]), "green");
				},
				() => end(__("{0} readings approved before it stopped.", [done]), "orange")
			);
		frappe.show_progress(title, 0, total, __("Starting"));
		return next();
	}

	decide(what) {
		const r = this.d.rows.find((x) => x.name === this.sel);
		const note = this.$root.find(".ub-rv-note").val() || "";
		const base = "utility_billing.utility_billing.readings.";
		let call;
		if (what === "approve") {
			const outcome = this.$root.find(".ub-rv-outcome").val();
			if (!outcome) return frappe.msgprint(__("Choose what you found, so it can be counted."));
			call = frappe.xcall(base + "approve_reading", { name: r.name, note, outcome });
		}
		if (what === "reread") call = frappe.xcall(base + "request_reread", { name: r.name, note });
		if (what === "correct") {
			const value = this.$root.find(".ub-rv-value").val();
			if (!value) return frappe.msgprint(__("Enter the corrected reading."));
			call = frappe.xcall(base + "correct_reading", { name: r.name, present_reading: value, reason: note });
		}
		call.then(() => {
			frappe.show_alert({ message: __("Done: {0}", [r.house]), indicator: "green" });
			const i = this.d.rows.findIndex((x) => x.name === r.name);
			const next = this.d.rows[i + 1] || this.d.rows[i - 1];
			this.sel = next ? next.name : null;
			this.load();
		});
	}
};
