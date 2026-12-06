// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Facility Booking (v1.6): the office approves, refuses, cancels and marks done; a new booking shows the day's free slots.
const FB = "utility_billing.utility_billing.facilities";

function fb_step(frm, method, args) {
	return frappe.call({ method: `${FB}.${method}`, args: { name: frm.doc.name, ...args }, freeze: true }).then(() => frm.reload_doc());
}

function fb_slots(frm) {
	if (!frm.doc.facility || !frm.doc.booking_date) return frm.set_intro("");
	frappe.call({ method: `${FB}.day`, args: { facility: frm.doc.facility, date: frm.doc.booking_date } }).then((r) => {
		const d = r.message;
		if (!d.open) return frm.set_intro(frappe.utils.escape_html(d.reason), "orange");
		const free = d.slots.filter((s) => s.free).map((s) => s.from);
		frm.set_intro(free.length ? __("Free from: {0}", [free.join(", ")]) : __("No free slot on this day."), free.length ? "blue" : "orange");
	});
}

frappe.ui.form.on("Facility Booking", {
	setup(frm) {
		frm.set_query("facility", () => ({ filters: { enabled: 1 } }));
	},
	facility: fb_slots,
	booking_date: fb_slots,
	refresh(frm) {
		if (frm.is_new()) return fb_slots(frm);
		frm.set_intro("");
		const reason = (title, label, fn, more = []) => frappe.prompt([{ fieldname: "reason", label, fieldtype: "Small Text", reqd: 1 }, ...more], fn, title);
		if (frm.doc.status === "Requested") {
			frm.add_custom_button(__("Approve"), () => fb_step(frm, "approve")).addClass("btn-primary");
			frm.add_custom_button(__("Refuse"), () => reason(__("Refuse This Booking"), __("Why (the resident reads this)"), (v) => fb_step(frm, "refuse", v)));
		}
		if (["Requested", "Approved"].includes(frm.doc.status)) {
			const more = frm.doc.fee_charge ? [{ fieldname: "refund_fee", label: __("Take the fee off the account"), fieldtype: "Check", default: 1,
				description: __("Untick to keep the fee, for a late cancellation.") }] : [];
			frm.add_custom_button(__("Cancel Booking"), () => reason(__("Cancel This Booking"), __("Why"), (v) => fb_step(frm, "cancel", v), more));
		}
		if (frm.doc.status === "Approved") {
			frm.add_custom_button(__("Mark Done"), () => {
				if (!frm.doc.deposit_charge) return fb_step(frm, "done");
				frappe.prompt([{ fieldname: "keep_deposit", label: __("Keep the deposit"), fieldtype: "Check",
					description: __("Unticked: the deposit is taken off the house's account.") },
					{ fieldname: "note", label: __("Why it is kept"), fieldtype: "Small Text", depends_on: "keep_deposit", mandatory_depends_on: "keep_deposit" }],
					(v) => fb_step(frm, "done", v), __("Mark This Booking Done"));
			});
		}
	},
});
