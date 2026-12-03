// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// Office pop-ups (increment 90; user, 2026-12-03: "along with in-app push notifications, we should also send push notifications
// (like a popup) for desktop UMS users"). Every new alert in the bell also slides in at the bottom right; when UMS is in a
// background tab or the window is minimised it shows as a Windows notification too, once the browser has been allowed to.
// It listens on the live channel the bell already uses, so nothing new runs on the server.
(function () {
	if (!frappe.session || frappe.session.user === "Guest") return;
	const ASKED = "ub_alerts_desktop_asked";
	const SHOW_MS = 9000;
	let since = null;  // the newest alert already in the bell when the page opened: only later ones pop up
	let busy = false;

	const store = {
		get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
		set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window: ask again next time */ } },
	};
	const plain = (html) => { const d = document.createElement("div"); d.innerHTML = html || ""; return (d.textContent || "").trim(); };
	const can_desktop = () => "Notification" in window;

	function style() {
		if (document.getElementById("ub-alerts-style")) return;
		const s = document.createElement("style");
		s.id = "ub-alerts-style";
		s.textContent = `
			.ub-alerts { position: fixed; right: 16px; bottom: 16px; z-index: 1060; display: flex; flex-direction: column; gap: 8px; max-width: min(380px, calc(100vw - 32px)); }
			.ub-alert { background: var(--card-bg, #fff); color: var(--text-color, #1f272e); border: 1px solid var(--border-color, #e2e6e9);
				border-left: 4px solid var(--primary, #2490ef); border-radius: 8px; box-shadow: var(--shadow-lg, 0 8px 24px rgba(0,0,0,.15));
				padding: 10px 12px; font-size: 13px; animation: ub-alert-in .2s ease-out; }
			.ub-alert-title { font-weight: 600; margin-bottom: 2px; }
			.ub-alert-text { color: var(--text-muted, #6c7680); overflow-wrap: anywhere; }
			.ub-alert-actions { display: flex; gap: 12px; margin-top: 8px; flex-wrap: wrap; }
			.ub-alert-actions a { cursor: pointer; font-weight: 500; }
			@keyframes ub-alert-in { from { transform: translateY(12px); opacity: 0; } to { transform: none; opacity: 1; } }
			@media (prefers-reduced-motion: reduce) { .ub-alert { animation: none; } }`;
		document.head.appendChild(s);
	}

	function box() {
		let b = document.querySelector(".ub-alerts");
		if (!b) { b = document.createElement("div"); b.className = "ub-alerts"; b.setAttribute("role", "status"); b.setAttribute("aria-live", "polite"); document.body.appendChild(b); }
		return b;
	}

	function open(n) {
		if (n && n.document_type && n.document_name) frappe.set_route("Form", n.document_type, n.document_name);
		else frappe.set_route("List", "Notification Log");
	}

	function toast(title, text, n) {
		style();
		const el = document.createElement("div");
		el.className = "ub-alert";
		el.innerHTML = `<div class="ub-alert-title"></div><div class="ub-alert-text"></div><div class="ub-alert-actions"></div>`;
		el.querySelector(".ub-alert-title").textContent = title;
		el.querySelector(".ub-alert-text").textContent = text;
		const acts = el.querySelector(".ub-alert-actions");
		const link = (label, fn) => { const a = document.createElement("a"); a.textContent = label; a.onclick = () => { fn(); el.remove(); }; acts.appendChild(a); };
		link(__("Open"), () => open(n));
		link(__("Dismiss"), () => {});
		if (can_desktop() && Notification.permission === "default" && !store.get(ASKED)) {
			link(__("Turn on desktop notifications"), () => { store.set(ASKED, "1"); Notification.requestPermission(); });
		}
		box().appendChild(el);
		setTimeout(() => el.remove(), SHOW_MS);
	}

	function desktop(title, text, n) {
		if (!can_desktop() || Notification.permission !== "granted" || !document.hidden) return;
		try {
			const d = new Notification(title, { body: text, tag: n ? n.name : "ub-alerts" });  // one per alert, even with several tabs open
			d.onclick = () => { window.focus(); open(n); d.close(); };
		} catch (e) { /* some browsers only allow it from a service worker: the pop-up inside UMS still shows */ }
	}

	async function check() {
		if (busy || !since) return;
		busy = true;
		try {
			const rows = await frappe.db.get_list("Notification Log", {
				filters: { for_user: frappe.session.user, creation: [">", since] },
				fields: ["name", "subject", "document_type", "document_name", "creation"],
				order_by: "creation asc", limit: 20,
			});
			if (!rows.length) return;
			since = rows[rows.length - 1].creation;
			const app = __("Utility Management");
			if (rows.length > 3) {
				toast(app, __("{0} new alerts", [rows.length]), null);
				desktop(app, __("{0} new alerts", [rows.length]), null);
				return;
			}
			for (const n of rows) {
				const text = plain(n.subject);
				toast(app, text, n);
				desktop(app, text, n);
			}
		} catch (e) {
			/* the bell still has it */
		} finally {
			busy = false;
		}
	}

	frappe.db.get_list("Notification Log", { filters: { for_user: frappe.session.user }, fields: ["creation"], order_by: "creation desc", limit: 1 })
		.then((r) => { since = r.length ? r[0].creation : "2000-01-01 00:00:00"; })
		.catch(() => { since = "2000-01-01 00:00:00"; });
	frappe.realtime.on("notification", () => setTimeout(check, 300));
	window.utility_billing_alerts = { check };
})();
