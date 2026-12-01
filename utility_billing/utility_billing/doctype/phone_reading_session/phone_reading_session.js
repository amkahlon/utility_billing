// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// A phone reading session shows its photographs, so a supervisor can compare what the reader saw with what was entered.

frappe.ui.form.on("Phone Reading Session", {
	refresh(frm) {
		const wrap = frm.fields_dict.photos_preview && frm.fields_dict.photos_preview.$wrapper;
		if (!wrap) return;
		const rows = (frm.doc.photos || []).filter((p) => p.photo);
		if (!rows.length) {
			wrap.html(`<p class="text-muted">${__("No photographs were sent with this session.")}</p>`);
			return;
		}
		const card = (p) => {
			const url = encodeURI(p.photo);
			const caption = [__(p.kind || ""), p.register_id, p.taken_at ? frappe.datetime.str_to_user(p.taken_at) : null]
				.filter(Boolean).map((x) => frappe.utils.escape_html(String(x))).join(" · ");
			return `<a href="${url}" target="_blank" rel="noopener" style="display:inline-block;margin:0 12px 12px 0;text-decoration:none;width:220px">
				<img src="${url}" alt="${frappe.utils.escape_html(__(p.kind || "Photograph"))}" loading="lazy"
					style="width:220px;height:150px;object-fit:cover;border-radius:8px;border:1px solid var(--border-color)">
				<div class="text-muted small" style="margin-top:4px">${caption}</div></a>`;
		};
		wrap.html(`<div>${rows.map(card).join("")}</div>`);
	},
});
