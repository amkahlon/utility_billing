// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.

const RDG = "utility_billing.utility_billing.readings";

frappe.ui.form.on("Reading Cycle", {
	refresh(frm) {
		if (frm.doc.status === "Closed") {
			frm.disable_form(); // closed cycles are locked; the server refuses changes too
			frm.dashboard.set_headline_alert(__("Closed: readings in this cycle can't change."), "gray");
		}
		if (frm.doc.status === "Closed") photo_archive_buttons(frm);
		if (frm.is_new() || frm.doc.status !== "Open") return;
		frm.add_custom_button(__("Create Reading Sheet"), () =>
			utility_billing.run_job("reading_sheet", { cycle: frm.doc.name }, __("Creating the reading sheet")).then((r) => {
				frappe.show_alert({ message: __("{0} readings added ({1} in total)", [r.created, r.total]), indicator: "green" });
				frm.reload_doc();
			})
		);
		// increment 70: one step for the phones. The reading sheet is what a phone fetches; the dialog shows which phones have it.
		frm.add_custom_button(__("Send to Readers' Phones"), () =>
			utility_billing.run_job("reading_sheet", { cycle: frm.doc.name }, __("Preparing the meter lists")).then((r) => {
				frappe.show_alert({ message: __("{0} readings added ({1} in total)", [r.created, r.total]), indicator: "green" });
				frm.reload_doc();
				phone_delivery(frm);
			})
		);
		frm.add_custom_button(__("Phones' Status"), () => phone_delivery(frm));
		// increment 47: every account of the cycle on one screen, only the reading typed
		frm.add_custom_button(__("Reading Entry"), () => {
			frappe.route_options = { society: frm.doc.society, cycle: frm.doc.name };
			frappe.set_route("ub-reading-entry");
		});
		frm.add_custom_button(__("Upload Readings"), () => {
			// where the file is from decides what it may do: only the meter data system's readings are taken for smart meters
			frappe.prompt(
				[{ fieldname: "source", fieldtype: "Select", label: __("The file is from"), reqd: 1, default: "Import",
				   options: [{ value: "Import", label: __("An office spreadsheet") }, { value: "Mobile", label: __("The mobile reading app") },
				             { value: "MDM", label: __("The meter data system (smart meters)") }],
				   description: __("Columns: Reference No or Meter No, Present Reading, and if needed Reading Date, Exception Code, MDI, Export Reading, Mute. Excel, CSV or text.") }],
				(v) => upload_readings(frm, v.source),
				__("Upload readings"),
				__("Choose the File")
			);
		});
		frm.add_custom_button(__("Open Readings"), () =>
			frappe.set_route("List", "Meter Reading", { reading_cycle: frm.doc.name })
		);
		frm.add_custom_button(__("Review Queue"), () =>
			frappe.set_route("List", "Meter Reading", { reading_cycle: frm.doc.name, status: "Flagged" })
		);
		frm.add_custom_button(
			__("Estimate Unread"),
			() =>
				frappe.confirm(__("Estimate every reading that is still pending or not read?"), () =>
					utility_billing.run_job("estimate_unread", { cycle: frm.doc.name }, __("Estimating unread meters")).then((r) => {
						frappe.show_alert({ message: __("{0} readings estimated", [r.estimated]), indicator: "orange" });
						frm.reload_doc();
					})
				),
			__("Close")
		);
		frm.add_custom_button(
			__("Close Cycle"),
			() =>
				frappe.confirm(__("Close this reading cycle? Its readings can't be changed afterwards."), () =>
					frappe.call({ method: `${RDG}.close_cycle`, args: { cycle: frm.doc.name } }).then(() => frm.reload_doc())
				),
			__("Close")
		);
	},
});

function upload_readings(frm, source) {
	new frappe.ui.FileUploader({
		doctype: frm.doctype,
		docname: frm.doc.name,
		restrictions: { allowed_file_types: [".xlsx", ".csv", ".txt"] },
		on_success(file) {
			utility_billing
				.run_job("upload_readings", { cycle: frm.doc.name, file_url: file.file_url, source: source || "Import" }, __("Uploading readings"))
				.then((r) => {
					const n = (v) => format_number(v || 0, null, 0);
					const SHOWN = 50; // a file can have hundreds of rows that weren't applied: the first are listed, the rest counted
					const rows = (r.errors || []).slice(0, SHOWN)
						.map((e) => `<tr><td>${e.row}</td><td>${frappe.utils.escape_html(e.reference_no)}</td><td>${frappe.utils.escape_html(e.error)}</td></tr>`)
						.join("");
					const more = (r.errors || []).length - SHOWN;
					// what to do next (the user, 2026-11-24: after the success message "what is the next step? i pressed save button but it
					// says no change in data"): the readings are in the cycle already, so nothing is saved here
					const next = [];
					const one = (count, single, many) => (count === 1 ? single : __(many, [n(count)]));
					if (r.flagged) next.push(one(r.flagged, __("Review the 1 flagged reading: Reading Entry (tick Show exceptions only) or Review Queue."),
						"Review the {0} flagged readings: Reading Entry (tick Show exceptions only) or Review Queue."));
					if (r.to_enter) next.push(one(r.to_enter, __("1 account has no reading yet: upload or type it, or leave it for Estimate Unread."),
						"{0} accounts have no reading yet: upload or type them, or leave them for Estimate Unread."));
					if (r.not_read) next.push(one(r.not_read, __("1 is marked as not read: Estimate Unread works out its units."),
						"{0} are marked as not read: Estimate Unread works out their units."));
					next.push(r.to_enter || r.not_read ? __("Then, under Close: Estimate Unread, and Close Cycle.") : __("Then, under Close: Close Cycle."));
					frappe.msgprint({
						title: __("Readings uploaded"),
						indicator: r.errors.length ? "orange" : "green",
						message:
							`<p><b>${r.updated === 1 ? __("1 reading applied.") : __("{0} readings applied.", [n(r.updated)])}</b> ${__("They are in the cycle now; there is nothing to save.")}</p>` +
							(rows
								? `<p>${r.errors.length === 1 ? __("1 row was not applied:") : __("{0} rows were not applied:", [n(r.errors.length)])}</p><table class="table table-bordered"><tr><th>${__("Row")}</th><th>${__("Reference No")}</th><th>${__("Reason")}</th></tr>${rows}</table>` +
								  (more > 0 ? `<p>${__("…and {0} more, for the same kinds of reason.", [n(more)])}</p>` : "")
								: "") +
							`<p><b>${__("What to do next")}</b></p><ol>${next.map((x) => `<li>${x}</li>`).join("")}</ol>`,
					});
					frm.reload_doc();
				});
		},
	});
}

function phone_delivery(frm) {
	frappe.call({ method: "utility_billing.utility_billing.phone_app.delivery", args: { cycle: frm.doc.name } }).then((res) => {
		const d = res.message;
		const e = frappe.utils.escape_html;
		const when = (t) => (t ? frappe.datetime.str_to_user(t) : "");
		const rows = d.readers.map((r) => {
			const phones = r.phones.length
				? r.phones.map((p) => `${e(p.device_name)}${p.last_list_at ? " · " + when(p.last_list_at) + " · " + __("{0} meters on the phone, all open cycles", [p.last_list_count]) : " · " + __("not fetched yet")}`).join("<br>")
				: `<span class="text-danger">${__("No phone signed in")}</span>`;
			const state = r.has_list
				? `<span class="indicator-pill green">${__("On the phone")}</span>`
				: `<span class="indicator-pill orange">${r.phones.length ? __("Waiting for the phone") : __("Reader must sign in")}</span>`;
			return `<tr><td>${e(r.reader_name)}</td><td class="text-right">${r.meters}</td><td class="text-right">${r.done}</td><td>${phones}</td><td>${state}</td></tr>`;
		});
		const none = `<tr><td colspan="5" class="text-muted">${__("No meter of this cycle is given to a reader. Set readers on the reading routes, then send again.")}</td></tr>`;
		frappe.msgprint({
			title: __("Readers' phones"),
			wide: true,
			message:
				`<table class="table table-bordered"><thead><tr><th>${__("Reader")}</th><th class="text-right">${__("Meters")}</th><th class="text-right">${__("Read")}</th><th>${__("Phone, list fetched")}</th><th></th></tr></thead><tbody>${rows.join("") || none}</tbody></table>` +
				(d.unassigned ? `<p class="text-danger">${d.unassigned === 1 ? __("1 meter has no reader: no phone will get it.") : __("{0} meters have no reader: no phone will get them.", [d.unassigned])}</p>` : "") +
				`<p class="text-muted">${d.refresh_hours
					? __("A phone fetches its list by itself: when the app is opened, after it sends readings, and every {0} hours. A phone that is off or out of coverage gets it when it is next online.", [d.refresh_hours])
					: __("A phone fetches its list when the app is opened and after it sends readings. A phone that is off or out of coverage gets it when it is next online.")}</p>`,
		});
	});
}

// increment 75: a closed cycle's meter photographs, archived to the office computer
function photo_archive_buttons(frm) {
	const AR = "utility_billing.utility_billing.photo_archive";
	const g = __("Archive");
	if (frm.doc.archive_status !== "Photos Removed") {
		frm.add_custom_button(__("Archive Photographs"), () =>
			utility_billing.run_job("photo_archive", { cycle: frm.doc.name }, __("Archiving the photographs")).then((r) => {
				frm.reload_doc();
				const e = frappe.utils.escape_html;
				frappe.msgprint({
					title: __("Photographs archived"),
					message:
						`<p>${__("{0} photographs in one file of {1} MB.", [r.photos, r.size_mb])}</p>` +
						(r.problems ? `<p class="text-danger">${__("{0} photographs are missing or no longer match the fingerprint the phone sent: see the check column in index.csv. This cycle's photographs will stay on the server.", [r.problems])}</p>` : "") +
						`<p><a class="btn btn-primary btn-sm" href="${e(r.file_url)}" target="_blank" download>${__("Download the archive")}</a></p>` +
						`<p>${__("Save it on the office computer and keep a second copy (another disk or a cloud folder). Then press Archive Saved.")}</p>` +
						`<p class="text-muted small">${__("Fingerprint (SHA-256)")}: <code>${e(r.sha256)}</code></p>`,
				});
			}),
		g);
	}
	if (frm.doc.archive_file) frm.add_custom_button(__("Download Archive"), () => window.open(frm.doc.archive_file), g);
	if (frm.doc.archive_status === "Built") {
		frm.add_custom_button(__("Archive Saved"), () =>
			frappe.confirm(
				__("Is the archive saved on the office computer, and a second copy kept elsewhere? Once confirmed, the server removes its own copies of these photographs when the time set in Phone App Settings has passed. This can't be undone."),
				() => frappe.call({ method: `${AR}.mark_saved`, args: { cycle: frm.doc.name } }).then((r) => {
					frm.reload_doc();
					frappe.show_alert({ indicator: "green", message: r.message.remove_after
						? __("Saved. The server keeps its copies until {0}.", [frappe.datetime.str_to_user(r.message.remove_after)])
						: __("Saved. The server keeps its copies (Phone App Settings: keep them).") });
				})
			),
		g);
	}
}
